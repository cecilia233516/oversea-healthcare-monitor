"""跨境平台公开动态采集：Google News RSS / 标准 RSS，无需 API 密钥。

只更新公开新闻与产品动态，不根据标题自动升级核心功能或上线状态，也不触碰
单独标注的演示投放/使用指标。RSS 摘要不当作已核实事实扩写；保留出版方、日期
和可点击来源。失败平台保留上一份数据，并在 meta 中记录异常。
"""

import argparse
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, urlencode

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
CST = timezone(timedelta(hours=8))
DATA_PATH = ROOT / "data" / "cross-border-platforms.json"
CONFIG_PATH = ROOT / "config" / "cross_border.yaml"


class CrossBorderError(RuntimeError):
    pass


def atomic_write(payload: Dict[str, Any]) -> None:
    temp = DATA_PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(DATA_PATH)


def _clean(text: Any, limit: int = 600) -> str:
    # RSS description 可能带 HTML；XML 已解析实体，这里只去标签，不生成额外事实。
    import re
    value = unescape(re.sub(r"<[^>]+>", " ", str(text or "")))
    return " ".join(value.split())[:limit]


def _date(value: Any, now: datetime) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(str(value))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def _rss_url(query: str, platform_cfg: Dict[str, Any]) -> str:
    params = urlencode({
        "q": query, "hl": platform_cfg.get("hl", "zh-CN"),
        "gl": platform_cfg.get("gl", "CN"), "ceid": platform_cfg.get("ceid", "CN:zh-Hans"),
    })
    return "https://news.google.com/rss/search?" + params


def fetch_feed(url: str, cfg: Dict[str, Any]) -> bytes:
    settings = cfg.get("settings", {})
    try:
        response = requests.get(
            url, timeout=int(settings.get("timeout_seconds", 35)),
            headers={"User-Agent": settings.get("user_agent", "OverseaHealthcareMonitor/2.0"), "Accept": "application/rss+xml, application/xml, text/xml"},
        )
    except requests.RequestException as exc:
        raise CrossBorderError(f"RSS 网络请求失败：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise CrossBorderError(f"RSS HTTP {response.status_code}")
    if len(response.content) > 5_000_000:
        raise CrossBorderError("RSS 响应超过 5MB 安全上限")
    return response.content


def parse_feed(content: bytes, platform: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise CrossBorderError("RSS 不是合法 XML") from exc
    items = []
    for node in list(root.findall(".//item")) + list(root.findall(".//{http://www.w3.org/2005/Atom}entry")):
        title = _clean(node.findtext("title") or node.findtext("{http://www.w3.org/2005/Atom}title"), 300)
        link = _clean(node.findtext("link") or "", 1000)
        if not link:
            atom_link = node.find("{http://www.w3.org/2005/Atom}link")
            link = atom_link.get("href", "") if atom_link is not None else ""
        published = _date(
            node.findtext("pubDate") or node.findtext("published")
            or node.findtext("{http://www.w3.org/2005/Atom}published")
            or node.findtext("{http://www.w3.org/2005/Atom}updated"), now,
        )
        if not title or not link.startswith(("https://", "http://")) or not published:
            continue
        source_node = node.find("source")
        source = _clean(source_node.text if source_node is not None else "", 120) or "Google News RSS"
        description = _clean(node.findtext("description") or node.findtext("{http://www.w3.org/2005/Atom}summary"))
        lowered = title.casefold()
        news_type = "APP／产品进展" if any(word in lowered for word in ["app", "上线", "发布", "推出", "版本", "international", "launch"]) else "平台新闻"
        items.append({
            "date": published.astimezone(CST).strftime("%Y-%m-%d"),
            "displayDate": published.astimezone(CST).strftime("%Y-%m-%d"),
            "type": news_type, "title": title,
            "summary": description or "该条由公开 RSS 自动收录；请打开来源复核完整报道，未据此推断功能上线或经营表现。",
            "source": source, "url": link, "collection": "public_rss",
        })
    return items


def _identity(item: Dict[str, Any]) -> str:
    return (item.get("url") or "").rstrip("/") or " ".join((item.get("title") or "").casefold().split())


def merge_platform(platform: Dict[str, Any], incoming: List[Dict[str, Any]], cfg: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    settings = cfg.get("settings", {})
    cutoff = now - timedelta(days=int(settings.get("max_news_age_days", 240)))
    old = platform.get("news") or []
    fresh = []
    for item in incoming:
        parsed = _parse_date(item.get("date"))
        if parsed and parsed >= cutoff:
            fresh.append(item)
    # 人工核验条目优先保留；自动条目按 URL/标题去重，最多新增配置数量。
    merged = list(old)
    known = {_identity(item) for item in merged}
    known_titles = {" ".join((item.get("title") or "").casefold().split()) for item in merged}
    added = 0
    fresh.sort(key=lambda item: item.get("date") or "", reverse=True)
    for item in fresh:
        title_key = " ".join((item.get("title") or "").casefold().split())
        if _identity(item) in known or title_key in known_titles:
            continue
        merged.append(item)
        known.add(_identity(item))
        known_titles.add(title_key)
        added += 1
        if added >= int(settings.get("max_new_per_platform", 4)):
            break
    automatic = sorted((item for item in merged if item.get("collection") == "public_rss"), key=lambda item: item.get("date") or "", reverse=True)
    curated = [item for item in merged if item.get("collection") != "public_rss"]
    keep_auto = automatic[:max(8, int(settings.get("max_new_per_platform", 4)))]
    result = {**platform, "news": curated + keep_auto}
    dates = [item.get("date") for item in result["news"] if item.get("date")]
    if dates:
        result["updated"] = max(dates)
    return result


def _parse_date(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except (TypeError, ValueError):
        return None


def collect(
    old: Optional[Dict[str, Any]] = None, cfg: Optional[Dict[str, Any]] = None,
    fetcher: Callable = fetch_feed, write: bool = True, now: datetime = None,
) -> Dict[str, Any]:
    old = old if old is not None else json.loads(DATA_PATH.read_text(encoding="utf-8"))
    cfg = cfg if cfg is not None else yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    now = now or datetime.now(UTC)
    platforms = {platform["id"]: platform for platform in old.get("platforms", [])}
    errors = []
    successful = 0
    for platform_id, platform_cfg in (cfg.get("platforms") or {}).items():
        platform = platforms.get(platform_id)
        if not platform:
            errors.append({"platform": platform_id, "error": "配置在现有数据中找不到对应平台"})
            continue
        incoming = []
        platform_errors = []
        for query in platform_cfg.get("queries") or []:
            try:
                incoming.extend(parse_feed(fetcher(_rss_url(query, platform_cfg), cfg), platform, now))
            except Exception as exc:
                platform_errors.append(str(exc)[:300])
            time.sleep(float(cfg.get("settings", {}).get("request_delay_seconds", 2)))
        if incoming:
            platforms[platform_id] = merge_platform(platform, incoming, cfg, now)
            successful += 1
        if platform_errors:
            errors.append({"platform": platform_id, "error": "；".join(platform_errors)})
    payload = {**old, "platforms": list(platforms.values())}
    meta = dict(old.get("meta") or {})
    meta.update({
        "lastAttemptAt": now.isoformat(),
        "publicProvider": "Google News RSS · 无需密钥",
        "collectionStatus": "ok" if not errors else "partial" if successful else "stale",
        "collectionErrors": errors,
        "publicNote": "公开动态由 RSS 与人工核验资料合并；自动条目请打开来源复核。核心功能与上线状态不凭标题自动变更。",
    })
    if successful:
        meta["asOf"] = now.astimezone(CST).strftime("%Y-%m-%d")
        meta["fetchedAt"] = now.isoformat()
    payload["meta"] = meta
    if write:
        atomic_write(payload)
    return payload


def mark_collection_failure(error: Exception, now: datetime = None) -> Dict[str, Any]:
    now = now or datetime.now(UTC)
    old = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    meta = dict(old.get("meta") or {})
    meta.update({"collectionStatus": "stale", "lastAttemptAt": now.isoformat(), "collectionErrors": [{"platform": "全部", "error": str(error)[:400]}]})
    old["meta"] = meta
    atomic_write(old)
    return old


def main() -> None:
    argparse.ArgumentParser(description="无需密钥的跨境平台 RSS 更新").parse_args()
    result = collect()
    print(f"跨境平台：{len(result['platforms'])} 个平台，状态 {result['meta']['collectionStatus']}，异常 {len(result['meta']['collectionErrors'])}")


if __name__ == "__main__":
    main()
