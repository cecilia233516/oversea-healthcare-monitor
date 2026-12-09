"""二代网页 sink：每日要点、跨境平台、搜索热度、患者口碑与结构化事件表。

沿用一代的 articles.json 与 sources.yaml，不增加新的新闻抓取依赖。
搜索热度从 data/search-heat.json 读取；患者评分与评论从 data/patient-reviews.json 读取。
跨境平台公开动态与演示指标从 data/cross-border-platforms.json 读取，两种口径分层展示。
患者口碑没有真实文件时只显示未配置状态，不生成演示评分或评论。
"""

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

UTC = timezone.utc
CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent.parent
TPL_DIR = ROOT / "templates"
TABS = [("today", "今日", 1), ("last3days", "近3天", 3), ("lastweek", "近7天", 7)]
COUNTRY_CODES = {
    "新加坡": "SG", "马来西亚": "MY", "泰国": "TH", "印尼": "ID",
    "越南": "VN", "菲律宾": "PH", "印度": "IN", "土耳其": "TR",
    "跨市场": "GL", "其他": "OT",
}


def _entity_of(item: Dict[str, Any], emap: Dict[str, Any]) -> str:
    """沿用一代的严格实体匹配，避免把仅由查询召回的行业新闻误归集团。"""
    candidate = item.get("matched_entity") or ""
    return candidate if candidate in emap else ""


def _split_summary(item: Dict[str, Any]) -> tuple[str, str]:
    """将中文摘要拆成事件补充与分析判断，避免表格两列完全重复。"""
    summary = (item.get("summary_zh") or "").strip()
    parts = [p.strip() for p in re.findall(r"[^。！？]+[。！？]?", summary) if p.strip()]
    detail = parts[0] if parts else ""
    analysis = "".join(parts[1:]).strip() if len(parts) > 1 else ""
    if not analysis:
        analysis = (item.get("_model_reason") or "建议结合原文与后续公告持续复核。").strip()
    return detail, analysis


def _source_of(url: str) -> str:
    domain = urlparse(url or "").netloc.lower()
    return domain[4:] if domain.startswith("www.") else domain or "来源未标注"

def _normalize(items: List[Dict[str, Any]], sources: Dict[str, Any]) -> List[Dict[str, Any]]:
    emap = {e["name"]: e for e in sources["entities"]}
    rows = []
    for index, item in enumerate(items):
        if not item.get("published_at"):
            continue
        entity_name = _entity_of(item, emap)
        entity = emap.get(entity_name, {})
        group = entity.get("group") or entity_name or "行业动态"
        country = entity.get("country") or "跨市场"
        detail, analysis = _split_summary(item)
        dt = datetime.fromisoformat(item["published_at"]).astimezone(CST)
        rows.append({
            "id": f"event-{index + 1}",
            "title": item.get("title_zh") or item.get("title") or "未命名事件",
            "originalTitle": item.get("title") or "",
            "detail": detail,
            "analysis": analysis,
            "url": item.get("url") or "",
            "source": _source_of(item.get("url") or ""),
            "publishedAt": item["published_at"],
            "timestamp": int(dt.timestamp()),
            "date": dt.strftime("%Y-%m-%d"),
            "dateShort": dt.strftime("%m-%d"),
            "time": dt.strftime("%H:%M"),
            "eventType": item.get("event_type") or "行业新闻",
            "entity": entity_name or "行业动态",
            "group": group,
            "country": country,
            "countryCode": COUNTRY_CODES.get(country, "OT"),
            "needsReview": bool(item.get("needs_review")),
        })
    rows.sort(key=lambda row: row["publishedAt"], reverse=True)
    return rows


def _heat_payload(sources: Dict[str, Any]) -> Dict[str, Any]:
    path = ROOT / "data" / "search-heat.json"
    if not path.exists():
        return {"date": None, "isDemo": True, "status": "unconfigured", "source": "尚未接入搜索指数", "items": []}
    raw = json.loads(path.read_text(encoding="utf-8"))
    emap = {e["name"]: e for e in sources["entities"]}
    values = {x["entity"]: x for x in raw.get("items", [])}
    rows = []
    for entity in sources["entities"]:
        value = values.get(entity["name"], {})
        rows.append({
            "entity": entity["name"],
            "group": entity.get("group") or entity["name"],
            "country": entity["country"],
            "countryCode": COUNTRY_CODES.get(entity["country"], "OT"),
            "value": value.get("value"),
            "delta": value.get("delta"),
            "trend": value.get("trend") or [],
            "status": value.get("status") or "unknown",
            "query": value.get("query") or "",
            "rawValue": value.get("raw_value"),
        })
    rows.sort(key=lambda row: (row["value"] is not None, row["value"] or -1), reverse=True)
    return {
        "date": raw.get("date"),
        "isDemo": bool(raw.get("is_demo", True)),
        "status": raw.get("status") or ("demo" if raw.get("is_demo", True) else "unknown"),
        "source": raw.get("source") or "来源未标注",
        "fetchedAt": raw.get("fetched_at"),
        "geoLabel": raw.get("geo_label") or "未标注",
        "dateRange": raw.get("date_range") or "未标注",
        "anchorEntity": raw.get("anchor_entity") or "",
        "calibration": raw.get("calibration") or "",
        "collectionStatus": raw.get("collection_status") or "ok",
        "lastAttemptAt": raw.get("last_attempt_at"),
        "collectionError": raw.get("collection_error") or "",
        "items": rows,
    }


def _reviews_payload(sources: Dict[str, Any]) -> Dict[str, Any]:
    """把真实口碑数据对齐到 26 个实体；没有文件时保持明确的未配置状态。"""
    path = ROOT / "data" / "patient-reviews.json"
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    values = {item.get("entity"): item for item in raw.get("items", [])}
    rows = []
    for entity in sources["entities"]:
        value = values.get(entity["name"], {})
        rows.append({
            "entity": entity["name"],
            "group": entity.get("group") or entity["name"],
            "country": entity["country"],
            "countryCode": COUNTRY_CODES.get(entity["country"], "OT"),
            "mode": value.get("mode") or "unknown",
            "status": value.get("status") or "unconfigured",
            "note": value.get("note") or "",
            "rating": value.get("rating"),
            "reviewCount": value.get("reviewCount"),
            "ratingDelta": value.get("ratingDelta"),
            "reviewCountDelta": value.get("reviewCountDelta"),
            "newReviewCount": value.get("newReviewCount"),
            "lowRatingNewCount": value.get("lowRatingNewCount"),
            "aggregation": value.get("aggregation") or "",
            "locations": value.get("locations") or [],
        })
    configured = bool(raw.get("locations"))
    reviews = raw.get("reviews", []) if isinstance(raw.get("reviews", []), list) else []
    # 页面只需要公开评论字段，不传递采集器未来可能增加的用户字段。
    public_reviews = [{
        "id": review.get("id"),
        "entity": review.get("entity"),
        "location": review.get("location"),
        "locationKey": review.get("locationKey"),
        "rating": review.get("rating"),
        "publishedAt": review.get("publishedAt"),
        "relativeDate": review.get("relativeDate") or "",
        "lastEditedAt": review.get("lastEditedAt"),
        "text": review.get("text") or "",
        "textZh": review.get("textZh") or "",
        "sentiment": review.get("sentiment") or "neutral",
        "themes": review.get("themes") or [],
        "url": review.get("url") or "",
        "source": review.get("source") or "Google Maps",
        "firstSeenAt": review.get("firstSeenAt"),
        "isNew": bool(review.get("isNew")),
        "isUpdated": bool(review.get("isUpdated")),
    } for review in reviews]
    return {
        "configured": configured,
        "date": raw.get("date"),
        "fetchedAt": raw.get("fetched_at"),
        "status": raw.get("status") or "unconfigured",
        "source": raw.get("source") or "尚未采集",
        "method": raw.get("method") or "完成真实采集后显示具体院区评分与评论",
        "baseline": bool(raw.get("baseline", False)),
        "translationStatus": raw.get("translation_status") or "unconfigured",
        "collectionStatus": raw.get("collection_status") or "ok",
        "lastAttemptAt": raw.get("last_attempt_at"),
        "collectionError": raw.get("collection_error") or "",
        "refresh": raw.get("refresh") or {},
        "reviewLimit": raw.get("reviewLimit"),
        "engine": raw.get("engine") or {},
        "errors": raw.get("errors") or [],
        "items": rows,
        "reviews": public_reviews,
        "stats": {
            "locations": len(raw.get("locations", [])) if configured else None,
            "entities": sum(1 for row in rows if row["mode"] != "group_only" and row["status"] != "unconfigured") if configured else None,
            "newReviews": sum(row.get("newReviewCount") or 0 for row in rows) if configured else None,
            "lowRatings": sum(row.get("lowRatingNewCount") or 0 for row in rows) if configured else None,
        },
    }


def _cross_border_payload() -> Dict[str, Any]:
    """读取跨境平台公开资料与单独标注的演示指标；缺文件时保留空状态。"""
    path = ROOT / "data" / "cross-border-platforms.json"
    if not path.exists():
        return {
            "meta": {"publicStatus": "尚未配置", "demoStatus": "无演示指标", "note": "尚未配置跨境平台监测数据。"},
            "platforms": [],
            "features": [],
        }
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        "meta": raw.get("meta") or {},
        "platforms": raw.get("platforms") if isinstance(raw.get("platforms"), list) else [],
        "features": raw.get("features") if isinstance(raw.get("features"), list) else [],
    }


def render(items: List[Dict[str, Any]], sources: Dict[str, Any], now: datetime = None) -> str:
    now = now or datetime.now(UTC)
    articles = _normalize(items, sources)
    cst_now = now.astimezone(CST)
    today = cst_now.strftime("%Y-%m-%d")
    midnight = cst_now.replace(hour=0, minute=0, second=0, microsecond=0)
    counts = {
        key: sum(datetime.fromisoformat(a["publishedAt"]).astimezone(CST) >= midnight - timedelta(days=days - 1) for a in articles)
        for key, _, days in TABS
    }
    groups = sorted({e.get("group") or e["name"] for e in sources["entities"]})
    countries = list(dict.fromkeys(e["country"] for e in sources["entities"]))
    heat = _heat_payload(sources)
    reputation = _reviews_payload(sources)
    payload = {
        "generatedAt": cst_now.isoformat(),
        "generatedLabel": cst_now.strftime("%Y年%m月%d日 %H:%M"),
        "today": today,
        "todayLabel": cst_now.strftime("%m月%d日"),
        "cutoffs": {key: (midnight - timedelta(days=days - 1)).isoformat() for key, _, days in TABS},
        "counts": counts,
        "articles": articles,
        "groups": groups,
        "countries": countries + ["跨市场"],
        "entities": [{"name": e["name"], "group": e.get("group") or e["name"], "country": e["country"]} for e in sources["entities"]],
        "stats": {"institutions": len(sources["entities"]), "groups": len(groups)},
        "heat": heat,
        "reputation": reputation,
        "crossBorder": _cross_border_payload(),
    }
    data_js = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    css = (TPL_DIR / "style.css").read_text(encoding="utf-8")
    js = (TPL_DIR / "app.js").read_text(encoding="utf-8")
    top_types = Counter(a["eventType"] for a in articles if a["date"] == today)
    focus = " · ".join(f"{name} {count}" for name, count in top_types.most_common(3)) or "今日暂无新增事件"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <meta name="theme-color" content="#12141f">
  <meta name="description" content="海外医疗集团每日要点、跨境就医平台新闻与产品进展、核心功能、海外投放使用演示及新闻事件监测。">
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' fill='%2312141f'/%3E%3Cpath d='M28 12h8v16h16v8H36v16h-8V36H12v-8h16z' fill='%2327b3a2'/%3E%3C/svg%3E">
  <title>海外医疗集团动态监测 · 二代</title>
  <style>{css}</style>
</head>
<body>
  <a class="skip-link" href="#main">跳至主要内容</a>
  <header class="topbar">
    <div class="topbar-inner">
      <a class="brand" href="#top" aria-label="返回页面顶部">
        <span class="brand-mark" aria-hidden="true"><i></i><b></b></span>
        <span><strong>海外医疗集团动态监测</strong><small>OVERSEA HEALTHCARE INTELLIGENCE</small></span>
      </a>
      <div class="live-state"><span class="live-dot" aria-hidden="true"></span>每日监测<span class="version">二代</span></div>
    </div>
    <nav class="main-nav" aria-label="页面导航">
      <a href="#daily">每日要点</a><a href="#cross-border">跨境平台</a><a href="#heat">搜索热度</a><a href="#reputation">患者口碑</a><a href="#events">新闻事件</a>
    </nav>
  </header>

  <div class="focus-ticker" aria-label="今日事件类型概览">
    <span class="ticker-label">今日焦点</span>
    <div class="ticker-window"><div class="ticker-track"><span>{focus}</span><span aria-hidden="true">{focus}</span></div></div>
    <span class="ticker-date">{cst_now.strftime('%Y.%m.%d')}</span>
  </div>

  <main id="main">
    <section class="hero" id="top" aria-labelledby="page-title">
      <div class="hero-copy">
        <p class="overline">DAILY INTELLIGENCE / ASIA PACIFIC</p>
        <h1 id="page-title">从新闻流，到每日决策要点。</h1>
        <p>以国家或集团归纳当日变化，并单独追踪跨境就医平台的新闻、产品进展与核心功能，结合机构热度、患者口碑和结构化事件表定位值得跟进的海外医疗动态。</p>
      </div>
      <dl class="hero-stats">
        <div><dt>今日事件</dt><dd id="today-total">{counts['today']}</dd></div>
        <div><dt>监测机构</dt><dd>{len(sources['entities'])}</dd></div>
        <div><dt>覆盖集团</dt><dd>{len(groups)}</dd></div>
        <div><dt>近7日事件</dt><dd>{counts['lastweek']}</dd></div>
      </dl>
      <div class="update-line"><span>数据更新</span><strong>{cst_now.strftime('%Y年%m月%d日 %H:%M')}</strong><span>北京时间</span></div>
    </section>

    <section class="section daily-section" id="daily" aria-labelledby="daily-title">
      <div class="section-heading">
        <div><h2 id="daily-title">每日要点总结</h2><p>仅提炼当日新增事件；点击条目可联动查看下方新闻。</p></div>
        <div class="segmented" role="group" aria-label="每日要点切分方式">
          <button type="button" class="active" data-summary-mode="country" aria-pressed="true">按国家</button>
          <button type="button" class="active" data-summary-mode="group" aria-pressed="false">按集团</button>
        </div>
      </div>
      <div class="briefing-meta"><span id="summary-date">{cst_now.strftime('%m月%d日')} · 今日</span><button type="button" id="toggle-empty" aria-pressed="false">显示无动态条目</button></div>
      <div id="summary-grid" class="summary-grid" aria-live="polite"></div>
    </section>

    <section class="section cross-border-section" id="cross-border" aria-labelledby="cross-border-title">
      <div class="section-heading cross-heading">
        <div><p class="cross-overline">CROSS-BORDER CARE / PLATFORM WATCH</p><h2 id="cross-border-title">跨境就医平台监测</h2><p>单独观察平台新闻、APP／产品进展、核心功能与海外投放使用；公开资料和演示指标不混用。</p></div>
        <div class="cross-statuses"><span id="cross-public-status" class="data-status"></span><span id="cross-demo-status" class="data-status demo"></span></div>
      </div>
      <div class="cross-source-note"><p id="cross-note"></p><span id="cross-asof"></span></div>
      <dl class="cross-kpis" aria-label="跨境平台监测概览">
        <div><dt>当前平台</dt><dd id="cross-platform-count">—</dd><small>按筛选范围统计</small></div>
        <div><dt>公开动态</dt><dd id="cross-news-count">—</dd><small>新闻、产品与功能资料</small></div>
        <div><dt>最近公开进展</dt><dd id="cross-latest" class="date-value">—</dd><small>按平台资料更新日</small></div>
        <div><dt id="cross-kpi-label">演示投放消耗</dt><dd id="cross-kpi-value">—</dd><small id="cross-kpi-note">非真实经营指标</small></div>
      </dl>
      <div class="cross-view-tabs" role="group" aria-label="跨境平台监测视图">
        <button type="button" class="active" data-cross-view="overview" aria-pressed="true"><span>01</span>平台总览</button>
        <button type="button" data-cross-view="news" aria-pressed="false"><span>02</span>新闻与进展</button>
        <button type="button" data-cross-view="features" aria-pressed="false"><span>03</span>核心功能</button>
        <button type="button" data-cross-view="ads" aria-pressed="false"><span>04</span>海外投放与使用</button>
      </div>
      <div class="cross-toolbar">
        <label><span>监测平台</span><select id="cross-platform-filter"><option value="">全部 4 个平台</option></select></label>
        <div class="cross-toolbar-actions"><button type="button" class="reset-button" id="cross-reset">重置视图</button><button type="button" class="export-button" id="export-cross">导出当前视图 CSV <span aria-hidden="true">↓</span></button></div>
      </div>
      <div id="cross-content" class="cross-content" aria-live="polite"></div>
      <p id="cross-method" class="cross-method"></p>
    </section>

    <section class="section heat-section" id="heat" aria-labelledby="heat-title">
      <div class="section-heading heat-heading">
        <div><h2 id="heat-title">机构每日搜索热度</h2><p id="heat-method">相对搜索兴趣，用于观察关注变化，不代表实际搜索次数。</p></div>
        <span id="heat-status" class="data-status"></span>
      </div>
      <div class="heat-note" id="heat-note"></div>
      <div class="heat-table" role="table" aria-label="机构当日搜索热度排行">
        <div class="heat-header" role="row"><span>排名</span><span>机构 / 所属集团</span><span>相对热度</span><span>指数</span><span>较前日</span></div>
        <div id="heat-list"></div>
      </div>
      <button type="button" class="text-button heat-more" id="heat-more" aria-expanded="false">展开全部机构</button>
    </section>

    <section class="section reputation-section" id="reputation" aria-labelledby="reputation-title">
      <div class="section-heading reputation-heading">
        <div><h2 id="reputation-title">患者评分与评论</h2><p>监测具体医院／院区的 Google Maps 评分、评论数变化与最新公开评论。</p></div>
        <span id="reputation-status" class="data-status">等待首次采集</span>
      </div>
      <div class="reputation-source" id="reputation-source"></div>
      <dl class="reputation-stats" aria-label="患者口碑概览">
        <div><dt>监测院区</dt><dd id="reputation-locations">—</dd><small>经过名称与地址校验</small></div>
        <div><dt>覆盖实体</dt><dd id="reputation-entities">—</dd><small>集团无单一点位时不评分</small></div>
        <div><dt>今日新收录</dt><dd id="reputation-new">—</dd><small>首次运行用于建立基线</small></div>
        <div><dt>新增低星</dt><dd id="reputation-low">—</dd><small>评分不高于 2 星</small></div>
      </dl>
      <div class="reputation-toolbar">
        <div class="time-tabs reputation-tabs" role="group" aria-label="患者口碑视图">
          <button type="button" class="active" data-reputation-view="ratings" aria-pressed="true">评分变化</button>
          <button type="button" data-reputation-view="comments" aria-pressed="false">最新评论</button>
        </div>
        <button type="button" class="export-button" id="export-reviews">导出当前视图 CSV <span aria-hidden="true">↓</span></button>
      </div>
      <div class="reputation-filters">
        <label><span class="sr-only">按国家筛选口碑</span><select id="review-country"><option value="">全部国家</option></select></label>
        <label><span class="sr-only">按机构筛选口碑</span><select id="review-entity"><option value="">全部机构</option></select></label>
        <label id="review-sentiment-wrap"><span class="sr-only">按评论倾向筛选</span><select id="review-sentiment"><option value="">全部评论倾向</option><option value="positive">正面（4–5 星）</option><option value="neutral">中性（3 星或无评分）</option><option value="negative">负面（1–2 星）</option></select></label>
        <label class="search-field"><span class="sr-only">搜索评论或院区</span><input id="review-search" type="search" placeholder="搜索机构、院区或评论内容" autocomplete="off"><span aria-hidden="true">⌕</span></label>
        <button type="button" id="review-new-only" aria-pressed="false">仅看本次新增</button>
        <button type="button" class="reset-button" id="review-reset">重置</button>
      </div>

      <div id="reputation-ratings-panel" class="reputation-panel">
        <div class="reputation-table" role="table" aria-label="医院评分与评论数变化">
          <div class="reputation-header" role="row"><span>机构 / 国家</span><span>监测院区</span><span>当前评分</span><span>评论总数</span><span>较前次</span><span>今日新收录</span></div>
          <div id="reputation-list" role="rowgroup"></div>
        </div>
        <div id="reputation-empty" class="empty-state" hidden><strong>尚未有真实患者口碑数据</strong><p>运行每日采集后显示评分与变化；不会使用演示评分填充。</p></div>
        <button type="button" class="load-more" id="reputation-more">加载更多机构</button>
      </div>

      <div id="reputation-comments-panel" class="reputation-panel" hidden>
        <div class="comment-result-line" id="comment-result-count" aria-live="polite"></div>
        <div id="comment-list" class="comment-list"></div>
        <div id="comment-empty" class="empty-state" hidden><strong>没有符合条件的评论</strong><p>可清除筛选，或等待下一次真实采集。</p></div>
        <button type="button" class="load-more" id="comment-more">加载更多评论</button>
      </div>
      <p class="reputation-disclaimer">评分反映平台用户的公开评价，不代表医疗质量、临床疗效或官方评级。评论作者信息不展示；中文翻译与主题标签仅供快速阅读，请通过原链接复核。</p>
    </section>

    <section class="section events-section" id="events" aria-labelledby="events-title">
      <div class="section-heading events-heading">
        <div><h2 id="events-title">新闻事件表</h2><p>事件要点与分析判断分栏呈现，保留原始来源与链接。</p></div>
        <button type="button" class="export-button" id="export-csv">导出当前结果 CSV <span aria-hidden="true">↓</span></button>
      </div>
      <div class="event-controls">
        <div class="time-tabs" role="group" aria-label="事件时间范围">
          <button type="button" class="active" data-range="today" aria-pressed="true">今日 <span>{counts['today']}</span></button>
          <button type="button" data-range="last3days" aria-pressed="false">近3天 <span>{counts['last3days']}</span></button>
          <button type="button" data-range="lastweek" aria-pressed="false">近7天 <span>{counts['lastweek']}</span></button>
        </div>
        <div class="filter-grid">
          <label class="search-field"><span class="sr-only">搜索事件</span><input id="search-input" type="search" placeholder="搜索机构、事件或来源" autocomplete="off"><span aria-hidden="true">⌕</span></label>
          <label><span class="sr-only">按国家筛选</span><select id="country-filter"><option value="">全部国家</option></select></label>
          <label><span class="sr-only">按集团筛选</span><select id="group-filter"><option value="">全部集团</option></select></label>
          <label><span class="sr-only">按事件类型筛选</span><select id="type-filter"><option value="">全部事件类型</option></select></label>
          <button type="button" class="reset-button" id="reset-filters">重置</button>
        </div>
      </div>
      <div class="result-line"><p id="result-count" aria-live="polite"></p><div id="active-filter"></div></div>
      <div class="event-table table-scroll" role="table" aria-label="海外医疗新闻事件">
        <div class="event-header" role="row">
          <span role="columnheader">日期</span><span role="columnheader">事件类型</span><span role="columnheader">集团</span><span role="columnheader">事件要点</span><span role="columnheader">分析判断</span><span role="columnheader">来源</span><span role="columnheader">链接</span>
        </div>
        <div id="event-list" role="rowgroup"></div>
      </div>
      <div id="empty-state" class="empty-state" hidden><strong>没有符合条件的事件</strong><p>尝试放宽时间范围或清除筛选条件。</p><button type="button" id="empty-reset">清除全部筛选</button></div>
      <button type="button" class="load-more" id="load-more">加载更多事件</button>
    </section>
  </main>

  <footer>
    <p>新闻内容沿用原项目每日抓取与中文处理结果；分析判断为自动归纳，请结合原文复核。</p>
    <p>搜索热度与患者口碑的数据状态已在对应模块明确标注；跨境平台的海外投放与使用数值均为演示数据，公开动态请通过原始链接复核。患者评价不等于医疗质量评级。页面时间均为北京时间。</p>
    <a href="#top">返回顶部 ↑</a>
  </footer>
  <div id="toast" class="toast" role="status" aria-live="polite"></div>
  <script id="monitor-data" type="application/json">{data_js}</script>
  <script>{js}</script>
</body>
</html>"""


def write(items: List[Dict[str, Any]], sources: Dict[str, Any], out_path: Path) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    page = render(items, sources)
    out_path.write_text(page, encoding="utf-8")
    return len(page)
