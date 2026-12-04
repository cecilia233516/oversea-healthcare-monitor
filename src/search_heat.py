"""采集并校准 Google Trends 机构热度。

通过 SerpApi 的 google_trends 接口获取真实日序列。每个批次都包含共同锚点，
以锚点在完整窗口内的均值校准为 100；校准值不是搜索次数，也可能高于 100。
任何批次失败都终止采集，不覆盖上一份数据，更不会回退到演示值。
"""

import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
CST = timezone(timedelta(hours=8))
CURRENT_PATH = ROOT / "data" / "search-heat.json"
HISTORY_PATH = ROOT / "data" / "search-heat-history.json"


class HeatCollectionError(RuntimeError):
    pass


def load_config() -> Dict[str, Any]:
    path = ROOT / "config" / "search_heat.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["geo"] = os.environ.get("HEAT_GEO", cfg.get("geo", ""))
    cfg["date_range"] = os.environ.get("HEAT_DATE_RANGE", cfg.get("date_range", "today 1-m"))
    cfg["anchor_entity"] = os.environ.get("HEAT_ANCHOR", cfg["anchor_entity"])
    return cfg


def fetch_batch(queries: List[str], cfg: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    if not api_key:
        raise HeatCollectionError("缺少 SERPAPI_API_KEY；真实热度模式不会使用演示数据兜底")
    try:
        response = requests.get(
            "https://serpapi.com/search.json",
            params={
                "engine": "google_trends",
                "q": ",".join(queries),
                "date": cfg["date_range"],
                "geo": cfg.get("geo") or "",
                "tz": cfg.get("timezone", -480),
                "cat": cfg.get("category", 0),
                "property": cfg.get("search_property") or "",
                "data_type": "TIMESERIES",
                "api_key": api_key,
            },
            timeout=cfg.get("timeout_seconds", 60),
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise HeatCollectionError(f"SerpApi 请求失败：{exc}") from exc
    if payload.get("error"):
        raise HeatCollectionError(f"SerpApi 返回错误：{payload['error']}")
    if not payload.get("interest_over_time", {}).get("timeline_data"):
        raise HeatCollectionError("SerpApi 未返回 interest_over_time.timeline_data")
    return payload


def parse_timeline(payload: Dict[str, Any], queries: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """按 query_index 对齐返回列，避免依赖供应商对查询词的回显。"""
    series = {query: [] for query in queries}
    for point in payload["interest_over_time"]["timeline_data"]:
        timestamp = int(point["timestamp"])
        date = datetime.fromtimestamp(timestamp, UTC).astimezone(CST).strftime("%Y-%m-%d")
        values = point.get("values") or []
        for index, query in enumerate(queries):
            cell = next((v for v in values if int(v.get("query_index", -1)) == index), None)
            if cell is None or cell.get("extracted_value") is None:
                raise HeatCollectionError(f"时间序列缺少查询列：{query} / {date}")
            try:
                value = float(cell["extracted_value"])
            except (TypeError, ValueError) as exc:
                raise HeatCollectionError(f"热度值不是数字：{query} / {date}") from exc
            series[query].append({
                "date": date,
                "timestamp": timestamp,
                "raw": value,
                "partial": bool(point.get("partial_data")),
            })
    return series


def _complete_points(points: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [point for point in points if not point["partial"]]


def build_payload(
    sources: Dict[str, Any],
    cfg: Dict[str, Any],
    responses: List[Tuple[List[str], Dict[str, Any]]],
    fetched_at: datetime = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    entities = sources["entities"]
    names = [entity["name"] for entity in entities]
    anchor = cfg["anchor_entity"]
    if anchor not in names:
        raise HeatCollectionError(f"锚点不在监测机构中：{anchor}")
    if not responses:
        raise HeatCollectionError("没有可处理的 Trends 响应")

    query_to_entity = {cfg["queries"][name]: name for name in names}
    calibrated: Dict[str, Dict[str, Dict[str, float]]] = {}
    anchor_scale = None
    request_meta = []

    for queries, response in responses:
        parsed = parse_timeline(response, queries)
        anchor_query = cfg["queries"][anchor]
        anchor_points = _complete_points(parsed[anchor_query])
        if len(anchor_points) < 2:
            raise HeatCollectionError("锚点的完整日数据不足，无法校准")
        anchor_mean = sum(point["raw"] for point in anchor_points) / len(anchor_points)
        if anchor_mean <= 0:
            raise HeatCollectionError("锚点在查询窗口内全为 0，请更换搜索量更高的锚点")
        scale = 100.0 / anchor_mean
        if anchor_scale is None:
            anchor_scale = scale
        request_meta.append({
            "search_id": response.get("search_metadata", {}).get("id"),
            "queries": queries,
            "anchor_mean": round(anchor_mean, 4),
            "scale": round(scale, 8),
        })

        for query in queries:
            entity = query_to_entity[query]
            # 锚点在多个批次中重复出现，只采用第一批，避免重复覆盖。
            if entity == anchor and entity in calibrated:
                continue
            entity_points = _complete_points(parsed[query])
            if len(entity_points) != len(anchor_points):
                raise HeatCollectionError(f"{entity} 与锚点的数据日期不完整")
            calibrated[entity] = {
                point["date"]: {
                    "raw": point["raw"],
                    "value": point["raw"] * scale,
                }
                for point in entity_points
            }

    missing = [name for name in names if name not in calibrated]
    if missing:
        raise HeatCollectionError(f"以下机构没有校准结果：{', '.join(missing)}")

    dates = sorted(calibrated[anchor])
    if not dates:
        raise HeatCollectionError("没有可用于展示的完整数据日")
    latest = dates[-1]
    previous = (datetime.strptime(latest, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
    items = []
    history_days = []

    for name in names:
        points = calibrated[name]
        if latest not in points:
            raise HeatCollectionError(f"{name} 缺少最近完整数据日 {latest}")
        current = points[latest]["value"]
        delta = current - points[previous]["value"] if previous in points else None
        raw_values = [point["raw"] for point in points.values()]
        items.append({
            "entity": name,
            "query": cfg["queries"][name],
            "value": round(current, 1),
            "delta": round(delta, 1) if delta is not None else None,
            "raw_value": points[latest]["raw"],
            "status": "insufficient" if all(value == 0 for value in raw_values) else "ok",
            "trend": [
                {"date": date, "value": round(points[date]["value"], 1)}
                for date in dates[-7:] if date in points
            ],
        })

    for date in dates:
        history_days.append({
            "date": date,
            "items": [
                {
                    "entity": name,
                    "raw_value": calibrated[name][date]["raw"],
                    "value": round(calibrated[name][date]["value"], 1),
                }
                for name in names if date in calibrated[name]
            ],
        })

    fetched_at = fetched_at or datetime.now(UTC)
    geo_label = cfg.get("geo") or "全球"
    common = {
        "schema_version": 1,
        "provider": "serpapi",
        "metric": "google_trends_search_term_relative_interest",
        "geo": cfg.get("geo") or "",
        "geo_label": geo_label,
        "date_range": cfg["date_range"],
        "search_property": cfg.get("search_property") or "",
        "anchor_entity": anchor,
        "anchor_query": cfg["queries"][anchor],
        "calibration": "各批次共同锚点在完整窗口内的均值=100；校准值可超过100",
        "fetched_at": fetched_at.isoformat(),
    }
    current_payload = {
        **common,
        "date": latest,
        "is_demo": False,
        "status": "ok" if all(item["status"] == "ok" for item in items) else "partial",
        "source": f"Google Trends · SerpApi（{geo_label}，网页搜索，共同锚点校准）",
        "items": items,
        "requests": request_meta,
    }
    history_payload = {**common, "days": history_days}
    return current_payload, history_payload


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def collect(fetcher: Callable = fetch_batch, write: bool = True) -> Dict[str, Any]:
    sources = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    cfg = load_config()
    names = [entity["name"] for entity in sources["entities"]]
    if set(cfg.get("queries", {})) != set(names):
        raise HeatCollectionError("search_heat.yaml 的 queries 必须与 sources.yaml 的 26 家机构一一对应")

    anchor = cfg["anchor_entity"]
    anchor_query = cfg["queries"][anchor]
    others = [name for name in names if name != anchor]
    batch_size = int(cfg.get("batch_size", 4))
    if not 1 <= batch_size <= 4:
        raise HeatCollectionError("batch_size 必须为 1–4，以便每批额外包含共同锚点")

    responses = []
    api_key = os.environ.get("SERPAPI_API_KEY", "")
    for start in range(0, len(others), batch_size):
        batch = others[start:start + batch_size]
        queries = [anchor_query] + [cfg["queries"][name] for name in batch]
        response = fetcher(queries, cfg, api_key)
        responses.append((queries, response))
        if start + batch_size < len(others):
            time.sleep(float(cfg.get("request_delay_seconds", 1.5)))

    current, history = build_payload(sources, cfg, responses)
    if write:
        atomic_write_json(CURRENT_PATH, current)
        atomic_write_json(HISTORY_PATH, history)
    return current


def main() -> None:
    parser = argparse.ArgumentParser(description="采集真实 Google Trends 机构热度")
    parser.parse_args()
    try:
        result = collect()
    except HeatCollectionError as exc:
        raise SystemExit(f"真实热度采集失败：{exc}") from exc
    print(f"真实热度：{result['date']}，{len(result['items'])} 家机构，来源 {result['source']}")


if __name__ == "__main__":
    main()
