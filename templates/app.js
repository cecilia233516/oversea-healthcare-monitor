(() => {
  "use strict";
  const data = JSON.parse(document.getElementById("monitor-data").textContent);
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const state = { summaryMode: "country", showEmpty: false, heatExpanded: false, range: "today", country: "", group: "", type: "", query: "", entity: "", visible: 20 };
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
    const stale = !heat.isDemo && heat.date && heat.date < data.today;
    $("#heat-status").textContent = heat.isDemo ? "演示数据" : stale ? "真实指数 · 非当日" : heat.status === "partial" ? "真实指数 · 部分低量" : "真实指数";
    $("#heat-status").classList.toggle("stale", Boolean(stale));
    $("#heat-method").textContent = heat.isDemo ? "0–100 演示相对热度，不代表真实搜索指数或实际搜索次数。" : "最近完整数据日的相对搜索兴趣；共同锚点均值=100，其他机构可超过100，不代表实际搜索次数。";
    $("#heat-note").textContent = heat.isDemo
      ? `当前数值仅用于展示信息结构与交互，并非真实搜索指数。样例日期：${heat.date || "未标注"}。在仓库配置 SERPAPI_API_KEY 后，每日任务才会采集真实数据。`
      : `数据日期：${heat.date || "未标注"}；采集时间：${heat.fetchedAt || "未标注"}；地区：${heat.geoLabel}；窗口：${heat.dateRange}；锚点：${heat.anchorEntity}。来源：${heat.source}。${stale ? "最近任务可能未成功更新，请检查 GitHub Actions。" : ""}`;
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

  populateFilters();
  renderSummary();
  renderHeat();
  renderEvents();
})();
