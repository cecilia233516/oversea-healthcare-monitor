(() => {
  "use strict";
  const data = JSON.parse(document.getElementById("monitor-data").textContent);
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const state = { summaryMode: "country", showEmpty: false, heatExpanded: false, range: "today", country: "", group: "", type: "", query: "", entity: "", visible: 20, reputationView: "ratings", reviewCountry: "", reviewEntity: "", reviewSentiment: "", reviewQuery: "", reviewNewOnly: false, reputationVisible: 12, commentVisible: 12, crossView: "overview", crossPlatform: "", crossMetric: "spend" };
  let toastTimer;

  const esc = (value) => String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
  const inRange = (article) => Date.parse(article.publishedAt) >= Date.parse(data.cutoffs[state.range]);
  const filteredArticles = () => data.articles.filter((article) => {
    const haystack = `${article.title} ${article.originalTitle} ${article.detail} ${article.entity} ${article.group} ${article.source}`.toLowerCase();
    return inRange(article) && (!state.country || article.country === state.country) && (!state.group || article.group === state.group) && (!state.type || article.eventType === state.type) && (!state.entity || article.entity === state.entity) && (!state.query || haystack.includes(state.query.toLowerCase()));
  });

  function showToast(message) {
    const toast = $("#toast");
    toast.textContent = message;
    toast.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
  }

  function renderSummary() {
    const todayRows = data.articles.filter((article) => article.date === data.today);
    const keyOf = (article) => state.summaryMode === "country" ? article.country : article.group;
    const allKeys = state.summaryMode === "country" ? [...data.countries] : [...data.groups];
    if (todayRows.some((article) => keyOf(article) === "行业动态" || keyOf(article) === "跨市场")) allKeys.push(state.summaryMode === "country" ? "跨市场" : "行业动态");
    const keys = [...new Set(allKeys)];
    const grouped = new Map(keys.map((key) => [key, []]));
    todayRows.forEach((article) => {
      const key = keyOf(article);
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(article);
    });
    let entries = [...grouped.entries()].map(([name, rows]) => ({ name, rows }));
    entries.sort((a, b) => b.rows.length - a.rows.length || keys.indexOf(a.name) - keys.indexOf(b.name));
    if (!state.showEmpty) entries = entries.filter((entry) => entry.rows.length);
    $("#summary-grid").innerHTML = entries.length ? entries.map(({ name, rows }) => {
      const lead = rows[0];
      const code = state.summaryMode === "country" ? (rows[0]?.countryCode || ({ 新加坡: "SG", 马来西亚: "MY", 泰国: "TH", 印尼: "ID", 越南: "VN", 菲律宾: "PH", 印度: "IN", 土耳其: "TR", 跨市场: "GL" }[name] || "OT")) : "GR";
      const extra = rows.slice(1, 3);
      const points = extra.length ? extra.map((article) => `<li>${esc(article.title)}</li>`).join("") : (lead ? `<li>${esc(lead.analysis)}</li>` : "");
      return `<article class="summary-item">
        <div class="summary-top"><div class="summary-name"><span class="country-code">${esc(code)}</span><h3>${esc(name)}</h3></div><span class="summary-count">${rows.length} 条</span></div>
        ${lead ? `<p class="summary-lead">${esc(lead.title)}</p><ul class="summary-points">${points}</ul>` : `<p class="summary-empty">今日暂无新增动态，可查看近7天事件。</p>`}
        <button type="button" class="summary-action" data-summary-key="${esc(name)}" data-summary-kind="${state.summaryMode}">${rows.length ? `查看 ${rows.length} 条今日事件` : "查看近7天事件"} <span aria-hidden="true">→</span></button>
      </article>`;
    }).join("") : `<div class="no-summary">今日暂无新增事件。可切换至下方“近3天”或“近7天”查看历史动态。</div>`;
    $$('[data-summary-mode]').forEach((button) => {
      const active = button.dataset.summaryMode === state.summaryMode;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    $("#toggle-empty").textContent = state.showEmpty ? "隐藏无动态条目" : "显示无动态条目";
    $("#toggle-empty").setAttribute("aria-pressed", String(state.showEmpty));
  }

  function renderHeat() {
    const heat = data.heat;
    const stale = !heat.isDemo && ((heat.date && heat.date < data.today) || heat.status === "stale" || heat.collectionStatus === "failed");
    $("#heat-status").textContent = heat.isDemo ? "演示数据" : heat.collectionStatus === "failed" ? "真实指数 · 更新失败保留旧值" : stale ? "真实指数 · 非当日" : heat.status === "partial" ? "真实指数 · 部分低量" : "真实指数";
    $("#heat-status").classList.toggle("stale", Boolean(stale));
    $("#heat-method").textContent = heat.isDemo ? "0–100 演示相对热度，不代表真实搜索指数或实际搜索次数。" : "最近完整数据日的相对搜索兴趣；共同锚点均值=100，其他机构可超过100，不代表实际搜索次数。";
    $("#heat-note").textContent = heat.isDemo
      ? `当前数值仅用于展示信息结构与交互，并非真实搜索指数。样例日期：${heat.date || "未标注"}。每日任务会尝试通过无需密钥的 Google Trends 公开网页端点更新；该接口并非官方 API，失败时保留旧值。`
      : `数据日期：${heat.date || "未标注"}；采集时间：${heat.fetchedAt || "未标注"}；地区：${heat.geoLabel}；窗口：${heat.dateRange}；锚点：${heat.anchorEntity}。来源：${heat.source}。该公开端点无稳定性承诺，已设置低频请求、429 退避和旧值回退。${heat.collectionError ? ` 本次未更新：${heat.collectionError}` : stale ? " 最近任务可能未成功更新，请检查 GitHub Actions。" : ""}`;
    const rows = state.heatExpanded ? heat.items : heat.items.slice(0, 10);
    const maxValue = Math.max(100, ...heat.items.map((item) => typeof item.value === "number" ? item.value : 0));
    $("#heat-list").innerHTML = rows.length ? rows.map((item, index) => {
      const value = typeof item.value === "number" ? item.value : null;
      const delta = typeof item.delta === "number" ? item.delta : null;
      const deltaClass = delta > 0 ? "up" : delta < 0 ? "down" : "";
      const lowVolume = item.status === "insufficient" ? " · 搜索量较低" : "";
      return `<button type="button" class="heat-row" role="row" data-heat-entity="${esc(item.entity)}" aria-label="查看 ${esc(item.entity)} 的近7天相关事件">
        <span class="heat-rank" role="cell">${String(index + 1).padStart(2, "0")}</span>
        <span class="heat-entity" role="cell"><strong>${esc(item.entity)}</strong><small>${esc(item.country)} · ${esc(item.group)}${lowVolume}</small></span>
        <span class="heat-bar" role="cell" aria-hidden="true"><i style="width:${value === null ? 0 : Math.max(0, value / maxValue * 100)}%"></i></span>
        <span class="heat-value" role="cell">${value === null ? "—" : value.toFixed(1)}</span>
        <span class="heat-delta ${deltaClass}" role="cell">${delta === null ? "—" : `${delta > 0 ? "+" : ""}${delta.toFixed(1)}`}</span>
      </button>`;
    }).join("") : `<div class="no-summary">尚未接入搜索热度数据。</div>`;
    const more = $("#heat-more");
    more.hidden = heat.items.length <= 10;
    more.textContent = state.heatExpanded ? "收起热度榜" : `展开全部 ${heat.items.length} 家机构`;
    more.setAttribute("aria-expanded", String(state.heatExpanded));
  }

  function renderEvents() {
    const rows = filteredArticles();
    const visibleRows = rows.slice(0, state.visible);
    $("#result-count").textContent = `共 ${rows.length} 条事件 · 当前显示 ${visibleRows.length} 条`;
    $("#active-filter").innerHTML = state.entity ? `<button type="button" class="filter-chip" id="clear-entity" aria-label="清除机构筛选 ${esc(state.entity)}">${esc(state.entity)} ×</button>` : "";
    $("#event-list").innerHTML = visibleRows.map((article) => `<article class="event-row" role="row">
      <div class="event-cell event-date" role="cell" data-label="日期">${esc(article.dateShort)}<small>${esc(article.time)} · 北京时间</small></div>
      <div class="event-cell" role="cell" data-label="事件类型"><span class="event-type">${esc(article.eventType)}</span>${article.needsReview ? '<span class="review-mark">待复核</span>' : ""}</div>
      <div class="event-cell event-group" role="cell" data-label="集团"><strong>${esc(article.group)}</strong><small>${esc(article.entity)} · ${esc(article.country)}</small></div>
      <div class="event-cell event-point" role="cell" data-label="事件要点"><strong>${esc(article.title)}</strong>${article.detail && article.detail !== article.title ? `<small>${esc(article.detail)}</small>` : ""}</div>
      <div class="event-cell event-analysis" role="cell" data-label="分析判断">${esc(article.analysis)}</div>
      <div class="event-cell event-source" role="cell" data-label="来源">${esc(article.source)}</div>
      <div class="event-cell event-link" role="cell" data-label="链接">${article.url ? `<a href="${esc(article.url)}" target="_blank" rel="noopener noreferrer" aria-label="打开原文：${esc(article.title)}">查看原文 ↗</a>` : "无链接"}</div>
    </article>`).join("");
    $("#empty-state").hidden = rows.length !== 0;
    $("#load-more").hidden = rows.length === 0 || visibleRows.length >= rows.length;
    $("#load-more").textContent = `加载更多（剩余 ${Math.max(0, rows.length - visibleRows.length)} 条）`;
    syncControls();
  }

  function syncControls() {
    $("#country-filter").value = state.country;
    $("#group-filter").value = state.group;
    $("#type-filter").value = state.type;
    $("#search-input").value = state.query;
    $$('[data-range]').forEach((button) => {
      const active = button.dataset.range === state.range;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }

  function resetFilters(keepRange = false) {
    if (!keepRange) state.range = "today";
    Object.assign(state, { country: "", group: "", type: "", query: "", entity: "", visible: 20 });
    renderEvents();
  }

  function populateFilters() {
    const addOptions = (selector, values) => $(selector).insertAdjacentHTML("beforeend", values.map((value) => `<option value="${esc(value)}">${esc(value)}</option>`).join(""));
    addOptions("#country-filter", [...new Set(data.articles.map((article) => article.country))].sort((a, b) => a.localeCompare(b, "zh-CN")));
    addOptions("#group-filter", [...data.groups, "行业动态"]);
    addOptions("#type-filter", [...new Set(data.articles.map((article) => article.eventType))].sort((a, b) => a.localeCompare(b, "zh-CN")));
  }

  function scrollToEvents() {
    $("#events").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }

  function exportCsv() {
    const rows = filteredArticles();
    if (!rows.length) { showToast("当前没有可导出的事件"); return; }
    const header = ["日期", "事件类型", "集团", "机构", "国家", "事件要点", "分析判断", "来源", "链接"];
    const quote = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    const lines = [header, ...rows.map((a) => [a.date, a.eventType, a.group, a.entity, a.country, a.title, a.analysis, a.source, a.url])].map((row) => row.map(quote).join(","));
    const blob = new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `海外医疗事件_${data.today}_${state.range}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    showToast(`已导出 ${rows.length} 条事件`);
  }

  function reviewCountryOf(review) {
    return data.entities.find((entity) => entity.name === review.entity)?.country || "其他";
  }

  function filteredReputationItems() {
    if (!data.reputation.configured) return [];
    const query = state.reviewQuery.toLowerCase();
    return data.reputation.items.filter((item) => {
      const haystack = `${item.entity} ${item.group} ${item.country} ${item.locations.map((location) => `${location.name} ${location.title || ""} ${location.address || ""}`).join(" ")}`.toLowerCase();
      return (!state.reviewCountry || item.country === state.reviewCountry) && (!state.reviewEntity || item.entity === state.reviewEntity) && (!query || haystack.includes(query));
    });
  }

  function filteredReputationReviews() {
    if (!data.reputation.configured) return [];
    const query = state.reviewQuery.toLowerCase();
    return data.reputation.reviews.filter((review) => {
      const haystack = `${review.entity} ${review.location} ${review.text} ${review.textZh} ${(review.themes || []).join(" ")}`.toLowerCase();
      return (!state.reviewCountry || reviewCountryOf(review) === state.reviewCountry)
        && (!state.reviewEntity || review.entity === state.reviewEntity)
        && (!state.reviewSentiment || review.sentiment === state.reviewSentiment)
        && (!state.reviewNewOnly || review.isNew)
        && (!query || haystack.includes(query));
    });
  }

  function formatReviewDate(value) {
    if (!value) return "公开页未提供精确日期";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return String(value).slice(0, 10);
    return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" }).format(parsed);
  }

  function reviewDateLabel(review) {
    if (review.publishedAt) return formatReviewDate(review.publishedAt);
    return review.relativeDate ? `公开页时间：${review.relativeDate}` : "公开页未提供日期";
  }

  function ratingDelta(value) {
    if (typeof value !== "number") return '<span class="reputation-delta">—</span>';
    const className = value > 0 ? "up" : value < 0 ? "down" : "";
    return `<span class="reputation-delta ${className}">${value > 0 ? "+" : ""}${value.toFixed(2)}</span>`;
  }

  function renderReputation() {
    const reputation = data.reputation;
    const stale = reputation.configured && ((reputation.date && reputation.date < data.today) || reputation.status === "stale" || reputation.collectionStatus === "failed");
    const status = !reputation.configured ? "等待公开网页采集" : reputation.collectionStatus === "failed" ? "真实数据 · 更新失败保留旧值" : stale ? "真实数据 · 非当日" : reputation.status === "partial" ? "真实数据 · 部分失败" : "真实数据";
    $("#reputation-status").textContent = status;
    $("#reputation-status").classList.toggle("stale", Boolean(stale || reputation.status === "partial"));
    const stats = reputation.stats || {};
    $("#reputation-locations").textContent = stats.locations ?? "—";
    $("#reputation-entities").textContent = stats.entities ?? "—";
    $("#reputation-new").textContent = stats.newReviews ?? "—";
    $("#reputation-low").textContent = stats.lowRatings ?? "—";
    const translation = { translated: "中文翻译已生成", current: "中文翻译已是最新", unconfigured: "未配置评论翻译", disabled: "评论翻译已关闭", failed: "部分评论翻译失败" }[reputation.translationStatus] || "翻译状态未标注";
    $("#reputation-source").textContent = reputation.configured
      ? `数据日期：${reputation.date || "未标注"}；采集时间：${reputation.fetchedAt || "未标注"}；来源：${reputation.source}。${translation}。院区按约 48 小时间隔轮换刷新，缓存有效不等于失败；公开网页每次最多读取 ${reputation.reviewLimit || "少量"} 条评论，相对时间不会推算成精确日期。${reputation.baseline ? "本次为首次基线，新收录包含读取到的公开评论。" : ""}${reputation.errors?.length ? ` 有 ${reputation.errors.length} 项采集或处理异常，失败地点保留旧值并标记。` : ""}${reputation.collectionError ? ` 本次未更新：${reputation.collectionError}` : stale ? " 最近任务可能未成功，请检查每日任务。" : ""}`
      : "尚未运行患者口碑真实采集。新方案通过开源引擎读取公开网页，无需 Google 账号、API Key 或结算；运行每日任务后才会显示真实评分与评论，当前页面没有任何演示评分。";

    const ratingRows = filteredReputationItems();
    const visibleRatings = ratingRows.slice(0, state.reputationVisible);
    $("#reputation-list").innerHTML = visibleRatings.map((item) => {
      const locations = item.locations.length ? item.locations.map((location) => {
        const name = location.mapsUrl ? `<a href="${esc(location.mapsUrl)}" target="_blank" rel="noopener noreferrer">${esc(location.name)} ↗</a>` : esc(location.name);
        const failed = location.status === "error" || location.status === "stale";
        const cachedNote = location.status === "cached" ? ` · 缓存有效${location.fetchedAt ? `（${String(location.fetchedAt).slice(0, 10)} 采集）` : ""}` : "";
        const detail = failed ? `未更新：${esc(location.error || "采集失败")}` : `${location.rating ?? "—"} 分 · ${location.reviewCount ?? "—"} 条${cachedNote}`;
        return `<div class="location-line">${name}<span class="${failed ? "location-error" : ""}">${detail}</span></div>`;
      }).join("") : `<small>${esc(item.note || "集团或品牌没有单一地图评分")}</small>`;
      const countDelta = typeof item.reviewCountDelta === "number" ? `${item.reviewCountDelta > 0 ? "+" : ""}${item.reviewCountDelta}` : "—";
      return `<article class="reputation-row" role="row">
        <div class="reputation-cell reputation-entity" role="cell" data-label="机构 / 国家"><strong>${esc(item.entity)}</strong><small>${esc(item.country)} · ${esc(item.group)}</small></div>
        <div class="reputation-cell reputation-locations" role="cell" data-label="监测院区">${locations}<small>${esc(item.aggregation)}</small></div>
        <div class="reputation-cell" role="cell" data-label="当前评分"><span class="reputation-score">${typeof item.rating === "number" ? item.rating.toFixed(2) : "—"}</span>${typeof item.rating === "number" ? "<small>满分 5 分</small>" : ""}</div>
        <div class="reputation-cell" role="cell" data-label="评论总数"><span class="reputation-count">${item.reviewCount ?? "—"}</span><small>较前次 ${countDelta}</small></div>
        <div class="reputation-cell" role="cell" data-label="评分较前次">${item.locations.length > 1 ? '<span class="reputation-delta">按院区</span>' : ratingDelta(item.ratingDelta)}</div>
        <div class="reputation-cell" role="cell" data-label="今日新收录"><span class="reputation-new-count">${item.newReviewCount ?? "—"}</span>${item.lowRatingNewCount ? `<small class="low-rating-note">其中 ${item.lowRatingNewCount} 条低星</small>` : ""}</div>
      </article>`;
    }).join("");
    $("#reputation-empty").hidden = ratingRows.length !== 0;
    $("#reputation-empty strong").textContent = reputation.configured ? "没有符合条件的机构" : "尚未有真实患者口碑数据";
    $("#reputation-empty p").textContent = reputation.configured ? "尝试清除国家、机构或关键词筛选。" : "运行每日采集后显示评分与变化；不会使用演示评分填充。";
    $("#reputation-more").hidden = !ratingRows.length || visibleRatings.length >= ratingRows.length;
    $("#reputation-more").textContent = `加载更多机构（剩余 ${Math.max(0, ratingRows.length - visibleRatings.length)} 个）`;

    const comments = filteredReputationReviews();
    const visibleComments = comments.slice(0, state.commentVisible);
    $("#comment-result-count").textContent = `共 ${comments.length} 条留存评论 · 当前显示 ${visibleComments.length} 条`;
    $("#comment-list").innerHTML = visibleComments.map((review) => {
      const mainText = review.textZh || review.text || "仅评分，未留下文字评论。";
      const original = review.textZh && review.text && review.textZh !== review.text ? `<details class="comment-original"><summary>查看原文</summary><p>${esc(review.text)}</p></details>` : "";
      return `<article class="comment-item">
        <div class="comment-top"><div class="comment-place"><strong>${esc(review.entity)}</strong><small>${esc(review.location)} · Google 用户（已脱敏）</small></div><span class="comment-rating">${typeof review.rating === "number" ? `${review.rating.toFixed(1)} / 5` : "未评分"}</span></div>
        <div class="comment-meta"><span>${esc(reviewDateLabel(review))}</span>${review.isNew ? '<span class="comment-badge">本次新收录</span>' : ""}${review.isUpdated ? '<span class="comment-badge updated">内容有更新</span>' : ""}<span>Google Maps</span></div>
        <p class="comment-text">${esc(mainText)}</p>${original}
        ${review.themes?.length ? `<div class="comment-tags">${review.themes.map((tag) => `<span>${esc(tag)}</span>`).join("")}</div>` : ""}
        <div class="comment-actions">${review.url ? `<a href="${esc(review.url)}" target="_blank" rel="noopener noreferrer">查看原始评论 ↗</a>` : ""}</div>
      </article>`;
    }).join("");
    $("#comment-empty").hidden = comments.length !== 0;
    $("#comment-more").hidden = !comments.length || visibleComments.length >= comments.length;
    $("#comment-more").textContent = `加载更多评论（剩余 ${Math.max(0, comments.length - visibleComments.length)} 条）`;

    const commentsView = state.reputationView === "comments";
    $("#reputation-ratings-panel").hidden = commentsView;
    $("#reputation-comments-panel").hidden = !commentsView;
    $("#review-sentiment-wrap").hidden = !commentsView;
    $("#review-new-only").hidden = !commentsView;
    $$('[data-reputation-view]').forEach((button) => {
      const active = button.dataset.reputationView === state.reputationView;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    $("#review-country").value = state.reviewCountry;
    $("#review-entity").value = state.reviewEntity;
    $("#review-sentiment").value = state.reviewSentiment;
    $("#review-search").value = state.reviewQuery;
    $("#review-new-only").setAttribute("aria-pressed", String(state.reviewNewOnly));
    $("#export-reviews").disabled = commentsView ? !comments.length : !ratingRows.length;
  }

  function exportReputation() {
    const commentsView = state.reputationView === "comments";
    const quote = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    let header, rows;
    if (commentsView) {
      header = ["评论日期", "机构", "院区", "评分", "倾向", "中文翻译", "原文", "主题", "本次新收录", "内容更新", "来源", "链接"];
      rows = filteredReputationReviews().map((review) => [reviewDateLabel(review), review.entity, review.location, review.rating, review.sentiment, review.textZh, review.text, (review.themes || []).join(" / "), review.isNew ? "是" : "否", review.isUpdated ? "是" : "否", review.source, review.url]);
    } else {
      header = ["机构", "国家", "集团", "监测院区", "当前评分", "评论总数", "评分较前次", "评论数较前次", "今日新收录", "新增低星", "汇总口径"];
      rows = filteredReputationItems().map((item) => [item.entity, item.country, item.group, item.locations.map((location) => location.name).join(" / "), item.rating, item.reviewCount, item.ratingDelta, item.reviewCountDelta, item.newReviewCount, item.lowRatingNewCount, item.aggregation]);
    }
    if (!rows.length) { showToast("当前没有可导出的患者口碑数据"); return; }
    const csv = [header, ...rows].map((row) => row.map(quote).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `患者口碑_${commentsView ? "评论" : "评分"}_${data.reputation.date || data.today}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    showToast(`已导出 ${rows.length} 条记录`);
  }

  const crossBorder = data.crossBorder || { meta: {}, platforms: [], features: [] };
  const crossMetricMeta = {
    spend: { tab: "投放消耗", kpi: "演示投放消耗", unit: "美元" },
    clicks: { tab: "点击量", kpi: "演示点击量", unit: "次" },
    leads: { tab: "有效线索", kpi: "演示有效线索", unit: "条" },
    activeUsers: { tab: "活跃用户", kpi: "演示活跃用户", unit: "人" }
  };
  const filteredCrossPlatforms = () => crossBorder.platforms.filter((platform) => !state.crossPlatform || platform.id === state.crossPlatform);
  const crossNewsRows = (platforms) => platforms.flatMap((platform) => (platform.news || []).map((news) => ({ ...news, platform }))).sort((a, b) => b.date.localeCompare(a.date));
  const crossNumber = (value) => Number(value || 0).toLocaleString("zh-CN", { maximumFractionDigits: 1 });
  const crossMetricValue = (key, value) => `${crossNumber(value)} ${crossMetricMeta[key].unit}`;

  function renderCrossOverview(platforms) {
    return `<div class="cross-platform-grid">${platforms.map((platform) => `<article class="cross-platform-card">
      <div class="cross-card-head"><span class="cross-card-index">PLATFORM ${esc(platform.index)}</span><span class="cross-stage ${esc(platform.stageTone)}">${esc(platform.stage)}</span></div>
      <h3>${esc(platform.name)}</h3><p class="cross-company">${esc(platform.company)} / ${esc(platform.product)}</p>
      <p class="cross-card-summary">${esc(platform.summary)}</p>
      <div class="cross-tags">${(platform.highlights || []).map((tag) => `<span>${esc(tag)}</span>`).join("")}</div>
      <dl class="cross-platform-facts">
        <div><dt>平台类型</dt><dd>${esc(platform.category)}</dd></div>
        <div><dt>市场口径</dt><dd>${esc(platform.market)}</dd></div>
        <div><dt>入口形态</dt><dd>${esc(platform.channel)}</dd></div>
        <div><dt>资料更新</dt><dd>${esc(platform.updated)}</dd></div>
      </dl>
      <div class="cross-card-actions"><button type="button" data-cross-jump="news" data-cross-id="${esc(platform.id)}">查看 ${platform.news?.length || 0} 条公开动态 →</button><button type="button" data-cross-jump="ads" data-cross-id="${esc(platform.id)}">查看演示投放与使用 →</button></div>
    </article>`).join("")}</div>`;
  }

  function renderCrossNews(platforms) {
    const rows = crossNewsRows(platforms);
    return `<div class="cross-news-list">${rows.map((news) => `<article class="cross-news-item">
      <time class="cross-news-date" datetime="${esc(news.date)}">${esc(news.displayDate || news.date)}</time>
      <div><div class="cross-news-meta"><span class="cross-news-platform">${esc(news.platform.name)}</span><span class="cross-news-type">${esc(news.type)}</span><span>${esc(news.source)}</span></div>
      <h3>${esc(news.title)}</h3><p>${esc(news.summary)}</p>
      <a class="cross-source-link" href="${esc(news.url)}" target="_blank" rel="noopener noreferrer" aria-label="打开来源：${esc(news.title)}">复核原始来源 ↗</a></div>
    </article>`).join("")}</div>`;
  }

  function featureStatusClass(status) {
    if (status === "未披露") return "undisclosed";
    if (status === "已规划") return "planned";
    return "";
  }

  function renderCrossFeatures(platforms) {
    const style = `--platform-count:${platforms.length}`;
    return `<p class="cross-feature-intro">按同一功能维度对照公开口径。“未披露”不等于“不支持”；“已规划”与“已上线”分别标注。</p>
      <div class="cross-feature-matrix" style="${style}">
        <div class="cross-feature-head"><span>功能维度</span>${platforms.map((platform) => `<span>${esc(platform.shortName || platform.name)}</span>`).join("")}</div>
        ${crossBorder.features.map((feature) => `<article class="cross-feature-row">
          <h3 class="cross-feature-label">${esc(feature.label)}</h3>
          <div class="cross-feature-cells">${platforms.map((platform) => {
            const cell = feature.cells?.[platform.id] || { status: "未披露", text: "公开资料未披露。" };
            return `<div class="cross-feature-cell" data-label="${esc(platform.name)}"><span class="feature-status ${featureStatusClass(cell.status)}">${esc(cell.status)}</span><p>${esc(cell.text)}</p></div>`;
          }).join("")}</div>
        </article>`).join("")}
      </div>`;
  }

  function renderCrossAds(platforms) {
    const metric = crossMetricMeta[state.crossMetric];
    const ranked = [...platforms].sort((a, b) => (b.demo?.[state.crossMetric] || 0) - (a.demo?.[state.crossMetric] || 0));
    const maxValue = Math.max(1, ...ranked.map((platform) => platform.demo?.[state.crossMetric] || 0));
    const total = platforms.reduce((sum, platform) => sum + (platform.demo?.[state.crossMetric] || 0), 0);
    return `<div class="cross-demo-warning"><strong>演示数据 · 不代表真实投放、真实用户或真实经营表现</strong><span>演示周期：${esc(crossBorder.meta.demoPeriod || "未标注")}；币种：${esc(crossBorder.meta.demoCurrency || "美元")}。未来接入广告平台、应用商店或内部分析后再替换为真实口径。</span></div>
      <div class="cross-metric-tabs" role="group" aria-label="切换演示指标">${Object.entries(crossMetricMeta).map(([key, item]) => `<button type="button" data-cross-metric="${key}" class="${key === state.crossMetric ? "active" : ""}" aria-pressed="${key === state.crossMetric}">${esc(item.tab)}</button>`).join("")}</div>
      <div class="cross-bar-chart"><div class="cross-chart-title"><strong>${esc(metric.tab)}对比</strong><span>当前合计：${esc(crossMetricValue(state.crossMetric, total))} · 演示</span></div>
        ${ranked.map((platform) => {
          const value = platform.demo?.[state.crossMetric] || 0;
          return `<div class="cross-bar-row"><div class="cross-bar-name"><strong>${esc(platform.name)}</strong><small>${esc(platform.stage)}</small></div><div class="cross-bar-track" aria-hidden="true"><i style="width:${Math.max(0, value / maxValue * 100)}%"></i></div><div class="cross-bar-value">${esc(crossMetricValue(state.crossMetric, value))}</div></div>`;
        }).join("")}
      </div>
      <div class="cross-ads-table" role="table" aria-label="跨境平台海外投放与使用演示指标">
        <div class="cross-ads-table-header" role="row"><span>平台</span><span>消耗（美元）</span><span>点击 / CTR</span><span>线索 / CPL</span><span>活跃用户</span><span>演示渠道与区域</span></div>
        ${ranked.map((platform) => {
          const demo = platform.demo || {};
          const ctr = demo.impressions ? demo.clicks / demo.impressions * 100 : 0;
          const cpl = demo.leads ? demo.spend / demo.leads : 0;
          return `<article class="cross-ad-row" role="row">
            <div class="cross-ad-cell cross-ad-name" role="cell"><strong>${esc(platform.name)}</strong><small>${esc(platform.product)}</small></div>
            <div class="cross-ad-cell" role="cell" data-label="演示消耗（美元）"><b>${crossNumber(demo.spend)}</b><small>${crossNumber(demo.impressions)} 次展示</small></div>
            <div class="cross-ad-cell" role="cell" data-label="演示点击 / CTR"><b>${crossNumber(demo.clicks)}</b><small>CTR ${ctr.toFixed(2)}%</small></div>
            <div class="cross-ad-cell" role="cell" data-label="演示线索 / CPL"><b>${crossNumber(demo.leads)}</b><small>CPL ${cpl.toFixed(2)} 美元</small></div>
            <div class="cross-ad-cell" role="cell" data-label="演示活跃用户"><b>${crossNumber(demo.activeUsers)}</b><small>非真实用户统计</small></div>
            <div class="cross-ad-cell cross-ad-region" role="cell" data-label="演示渠道与区域">${esc(demo.region)}<br>${(demo.channels || []).map(esc).join(" · ")}</div>
          </article>`;
        }).join("")}
      </div>`;
  }

  function renderCrossBorder() {
    const meta = crossBorder.meta || {};
    const platforms = filteredCrossPlatforms();
    const newsCount = platforms.reduce((sum, platform) => sum + (platform.news || []).length, 0);
    const latest = platforms.map((platform) => platform.updated).filter(Boolean).sort().pop() || "—";
    const metric = crossMetricMeta[state.crossMetric];
    const metricTotal = platforms.reduce((sum, platform) => sum + (platform.demo?.[state.crossMetric] || 0), 0);
    $("#cross-public-status").textContent = meta.collectionStatus === "stale" ? "公开资料 · 更新失败保留旧值" : meta.collectionStatus === "partial" ? "公开资料 · 部分来源失败" : meta.publicStatus || "公开资料整理";
    $("#cross-demo-status").textContent = meta.demoStatus || "演示数据";
    const crossErrors = meta.collectionErrors?.length ? ` 本次有 ${meta.collectionErrors.length} 项 RSS 异常，对应平台保留旧公开资料。` : "";
    $("#cross-note").textContent = `${meta.note || "公开资料与演示指标分开呈现。"} ${meta.publicNote || ""}${crossErrors}`;
    $("#cross-asof").textContent = `资料截至 ${meta.asOf || "未标注"}${meta.publicProvider ? ` · ${meta.publicProvider}` : ""}`;
    $("#cross-platform-count").textContent = `${platforms.length} 个`;
    $("#cross-news-count").textContent = `${newsCount} 条`;
    $("#cross-latest").textContent = latest;
    $("#cross-kpi-label").textContent = metric.kpi;
    $("#cross-kpi-value").textContent = crossNumber(metricTotal);
    $("#cross-kpi-note").textContent = `${metric.unit} · 非真实经营指标`;
    $("#cross-platform-filter").value = state.crossPlatform;
    $("#export-cross").disabled = platforms.length === 0;
    $$('[data-cross-view]').forEach((button) => {
      const active = button.dataset.crossView === state.crossView;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    const content = $("#cross-content");
    if (!platforms.length) {
      content.innerHTML = '<div class="cross-empty"><strong>尚未配置跨境平台数据</strong><p>添加平台资料后显示总览、公开动态、功能矩阵与演示指标。</p></div>';
    } else if (state.crossView === "news") {
      content.innerHTML = renderCrossNews(platforms);
    } else if (state.crossView === "features") {
      content.innerHTML = renderCrossFeatures(platforms);
    } else if (state.crossView === "ads") {
      content.innerHTML = renderCrossAds(platforms);
    } else {
      content.innerHTML = renderCrossOverview(platforms);
    }
    $("#cross-method").textContent = meta.method || "公开资料未披露不等于平台不支持。";
  }

  function exportCrossBorder() {
    const platforms = filteredCrossPlatforms();
    const quote = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    let header, rows, viewName;
    if (state.crossView === "news") {
      header = ["日期", "平台", "公司", "动态类型", "标题", "公开资料摘要", "来源", "原始链接"];
      rows = crossNewsRows(platforms).map((news) => [news.displayDate || news.date, news.platform.name, news.platform.company, news.type, news.title, news.summary, news.source, news.url]);
      viewName = "新闻与进展";
    } else if (state.crossView === "features") {
      header = ["功能维度", "平台", "公开状态", "公开资料说明"];
      rows = crossBorder.features.flatMap((feature) => platforms.map((platform) => {
        const cell = feature.cells?.[platform.id] || {};
        return [feature.label, platform.name, cell.status || "未披露", cell.text || "公开资料未披露。"];
      }));
      viewName = "核心功能";
    } else if (state.crossView === "ads") {
      header = ["数据口径", "演示周期", "平台", "演示区域", "演示消耗（美元）", "演示展示", "演示点击", "CTR", "演示有效线索", "CPL（美元）", "演示活跃用户", "演示渠道"];
      rows = platforms.map((platform) => {
        const demo = platform.demo || {};
        return ["演示数据，非真实经营指标", demo.period, platform.name, demo.region, demo.spend, demo.impressions, demo.clicks, demo.impressions ? `${(demo.clicks / demo.impressions * 100).toFixed(2)}%` : "", demo.leads, demo.leads ? (demo.spend / demo.leads).toFixed(2) : "", demo.activeUsers, (demo.channels || []).join(" / ")];
      });
      viewName = "海外投放与使用_演示";
    } else {
      header = ["平台", "公司", "产品", "平台类型", "阶段", "市场口径", "入口形态", "资料更新", "公开资料摘要"];
      rows = platforms.map((platform) => [platform.name, platform.company, platform.product, platform.category, platform.stage, platform.market, platform.channel, platform.updated, platform.summary]);
      viewName = "平台总览";
    }
    if (!rows.length) { showToast("当前没有可导出的跨境平台数据"); return; }
    const csv = [header, ...rows].map((row) => row.map(quote).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `跨境就医平台_${viewName}_${crossBorder.meta.asOf || data.today}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    showToast(`已导出 ${rows.length} 条当前视图记录`);
  }

  $$('[data-cross-view]').forEach((button) => button.addEventListener("click", () => { state.crossView = button.dataset.crossView; renderCrossBorder(); }));
  $("#cross-platform-filter").addEventListener("change", (event) => { state.crossPlatform = event.target.value; renderCrossBorder(); });
  $("#cross-reset").addEventListener("click", () => { Object.assign(state, { crossView: "overview", crossPlatform: "", crossMetric: "spend" }); renderCrossBorder(); showToast("已重置跨境平台视图"); });
  $("#export-cross").addEventListener("click", exportCrossBorder);
  $("#cross-content").addEventListener("click", (event) => {
    const metricButton = event.target.closest("[data-cross-metric]");
    if (metricButton) { state.crossMetric = metricButton.dataset.crossMetric; renderCrossBorder(); return; }
    const jumpButton = event.target.closest("[data-cross-jump]");
    if (!jumpButton) return;
    state.crossPlatform = jumpButton.dataset.crossId;
    state.crossView = jumpButton.dataset.crossJump;
    renderCrossBorder();
  });

  $$('[data-summary-mode]').forEach((button) => button.addEventListener("click", () => { state.summaryMode = button.dataset.summaryMode; renderSummary(); }));
  $("#toggle-empty").addEventListener("click", () => { state.showEmpty = !state.showEmpty; renderSummary(); });
  $("#summary-grid").addEventListener("click", (event) => {
    const button = event.target.closest("[data-summary-key]");
    if (!button) return;
    resetFilters(false);
    state.range = button.textContent.includes("近7天") ? "lastweek" : "today";
    if (button.dataset.summaryKind === "country") state.country = button.dataset.summaryKey;
    else state.group = button.dataset.summaryKey;
    renderEvents();
    scrollToEvents();
  });
  $("#heat-more").addEventListener("click", () => { state.heatExpanded = !state.heatExpanded; renderHeat(); });
  $("#heat-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-heat-entity]");
    if (!button) return;
    resetFilters(true);
    state.range = "lastweek";
    state.entity = button.dataset.heatEntity;
    renderEvents();
    scrollToEvents();
    showToast(`已筛选 ${state.entity} 的近7天事件`);
  });
  $$('[data-range]').forEach((button) => button.addEventListener("click", () => { state.range = button.dataset.range; state.visible = 20; renderEvents(); }));
  $("#country-filter").addEventListener("change", (event) => { state.country = event.target.value; state.entity = ""; state.visible = 20; renderEvents(); });
  $("#group-filter").addEventListener("change", (event) => { state.group = event.target.value; state.entity = ""; state.visible = 20; renderEvents(); });
  $("#type-filter").addEventListener("change", (event) => { state.type = event.target.value; state.visible = 20; renderEvents(); });
  $("#search-input").addEventListener("input", (event) => { state.query = event.target.value.trim(); state.visible = 20; renderEvents(); });
  $("#reset-filters").addEventListener("click", () => { resetFilters(false); showToast("已恢复今日全部事件"); });
  $("#empty-reset").addEventListener("click", () => resetFilters(true));
  $("#load-more").addEventListener("click", () => { state.visible += 20; renderEvents(); });
  $("#export-csv").addEventListener("click", exportCsv);
  $("#active-filter").addEventListener("click", (event) => { if (event.target.closest("#clear-entity")) { state.entity = ""; renderEvents(); } });
  $$('[data-reputation-view]').forEach((button) => button.addEventListener("click", () => { state.reputationView = button.dataset.reputationView; renderReputation(); }));
  $("#review-country").addEventListener("change", (event) => { state.reviewCountry = event.target.value; state.reputationVisible = 12; state.commentVisible = 12; renderReputation(); });
  $("#review-entity").addEventListener("change", (event) => { state.reviewEntity = event.target.value; state.reputationVisible = 12; state.commentVisible = 12; renderReputation(); });
  $("#review-sentiment").addEventListener("change", (event) => { state.reviewSentiment = event.target.value; state.commentVisible = 12; renderReputation(); });
  $("#review-search").addEventListener("input", (event) => { state.reviewQuery = event.target.value.trim(); state.reputationVisible = 12; state.commentVisible = 12; renderReputation(); });
  $("#review-new-only").addEventListener("click", () => { state.reviewNewOnly = !state.reviewNewOnly; state.commentVisible = 12; renderReputation(); });
  $("#review-reset").addEventListener("click", () => { Object.assign(state, { reviewCountry: "", reviewEntity: "", reviewSentiment: "", reviewQuery: "", reviewNewOnly: false, reputationVisible: 12, commentVisible: 12 }); renderReputation(); showToast("已重置患者口碑筛选"); });
  $("#reputation-more").addEventListener("click", () => { state.reputationVisible += 12; renderReputation(); });
  $("#comment-more").addEventListener("click", () => { state.commentVisible += 12; renderReputation(); });
  $("#export-reviews").addEventListener("click", exportReputation);

  const addReviewOptions = (selector, values) => $(selector).insertAdjacentHTML("beforeend", values.map((value) => `<option value="${esc(value)}">${esc(value)}</option>`).join(""));
  addReviewOptions("#review-country", [...new Set(data.entities.map((entity) => entity.country))].sort((a, b) => a.localeCompare(b, "zh-CN")));
  addReviewOptions("#review-entity", data.entities.map((entity) => entity.name));
  $("#cross-platform-filter").insertAdjacentHTML("beforeend", crossBorder.platforms.map((platform) => `<option value="${esc(platform.id)}">${esc(platform.name)}</option>`).join(""));

  populateFilters();
  renderSummary();
  renderCrossBorder();
  renderHeat();
  renderReputation();
  renderEvents();
})();
