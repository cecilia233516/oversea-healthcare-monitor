"""Google Maps 患者评分与评论监测（Google Places API New）。

只使用官方 API，不抓取 Google 页面、不绕过验证码。地点首次经名称/地址核验后
缓存 place_id；日常按 refresh_interval_hours 轮换刷新，控制免费额度消耗。
不请求或保存作者姓名、头像和个人主页。失败保留旧真实值，不生成演示评分。
"""

import argparse
import hashlib
import json
import os
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
CST = timezone(timedelta(hours=8))
DATA_PATH = ROOT / "data" / "patient-reviews.json"
CONFIG_PATH = ROOT / "config" / "review_targets.yaml"
SEARCH_FIELDS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress",
    "places.googleMapsUri", "places.rating", "places.userRatingCount",
])
DETAIL_FIELDS = ",".join([
    "id", "displayName", "formattedAddress", "googleMapsUri", "rating",
    "userRatingCount", "reviews.name", "reviews.rating", "reviews.publishTime",
    "reviews.text", "reviews.originalText",
])


class ReviewCollectionError(RuntimeError):
    pass


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReviewCollectionError(f"无法读取 {path.name}：{type(exc).__name__}") from exc
    if not isinstance(value, dict):
        raise ReviewCollectionError(f"{path.name} 必须是 JSON 对象")
    return value


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).replace("ı", "i").casefold()
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _matches(candidate: Dict[str, Any], location: Dict[str, Any]) -> bool:
    title = _norm(candidate.get("title") or candidate.get("name"))
    address = _norm(candidate.get("address") or candidate.get("formatted_address"))
    return (
        any(term and _norm(term) in title for term in str(location.get("title") or "").split("|"))
        and any(term and _norm(term) in address for term in str(location.get("address") or "").split("|"))
    )


def _selected_first(candidate: Dict[str, Any], location: Dict[str, Any]) -> bool:
    expected = _norm(location.get("candidate_title") or location.get("title"))
    actual = _norm(candidate.get("title") or candidate.get("name"))
    return bool(expected) and actual == expected


def _place_matches(candidate: Dict[str, Any], location: Dict[str, Any]) -> bool:
    return _selected_first(candidate, location) if location.get("select_first") else _matches(candidate, location)


def _location_key(entity: str, location: Dict[str, Any]) -> str:
    return hashlib.sha256(f"{entity}|{location['name']}".encode("utf-8")).hexdigest()[:16]


def _safe_error(exc: Exception, api_key: str = "") -> str:
    message = str(exc)
    if api_key:
        message = message.replace(api_key, "[已隐藏]")
    return message[:500]


def request_places(operation: str, params: Dict[str, Any], cfg: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    """官方 Places API (New)；密钥仅在服务端请求头，绝不写入异常或数据文件。"""
    if not api_key:
        raise ReviewCollectionError("缺少 GOOGLE_PLACES_API_KEY；保留旧真实口碑，不使用演示数据")
    settings = cfg.get("settings", {})
    headers = {
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": SEARCH_FIELDS if operation == "searchText" else DETAIL_FIELDS,
        "Content-Type": "application/json",
    }
    try:
        if operation == "searchText":
            response = requests.post(
                "https://places.googleapis.com/v1/places:searchText",
                headers=headers, json=params, timeout=int(settings.get("timeout_seconds", 60)),
            )
        elif operation == "details":
            place_id = str(params["place_id"])
            if not place_id or "/" in place_id or place_id in {".", ".."}:
                raise ReviewCollectionError("缓存的 place_id 格式无效")
            response = requests.get(
                f"https://places.googleapis.com/v1/places/{place_id}",
                headers=headers,
                params={"languageCode": settings.get("language", "en")},
                timeout=int(settings.get("timeout_seconds", 60)),
            )
        else:
            raise ReviewCollectionError(f"未知 Places 操作：{operation}")
    except requests.RequestException as exc:
        raise ReviewCollectionError(f"Places API 网络请求失败：{type(exc).__name__}") from exc
    if response.status_code != 200:
        # 不复制响应正文，避免服务端回显请求信息；状态码足以定位配置/限流问题。
        raise ReviewCollectionError(f"Places API {operation} HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ReviewCollectionError("Places API 未返回合法 JSON") from exc
    if not isinstance(payload, dict):
        raise ReviewCollectionError("Places API 返回结构不是对象")
    return payload


def _public_place(place: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "place_id": place.get("id"),
        "title": (place.get("displayName") or {}).get("text") or "",
        "address": place.get("formattedAddress") or "",
        "maps_url": place.get("googleMapsUri") or "",
        "rating": place.get("rating"),
        "reviews": place.get("userRatingCount"),
    }


def resolve_location(
    entity: str, location: Dict[str, Any], cached: Dict[str, Any], cfg: Dict[str, Any],
    api_key: str, fetcher: Callable,
) -> Dict[str, Any]:
    signature = hashlib.sha256(json.dumps(location, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    if cached.get("place_id") and cached.get("query_signature") == signature:
        return {**cached, "query_signature": signature}
    settings = cfg.get("settings", {})
    last_error = None
    for query in [location["query"], *(location.get("fallback_queries") or [])]:
        body = {"textQuery": query, "languageCode": settings.get("language", "en"), "pageSize": 10}
        if location.get("gl"):
            body["regionCode"] = str(location["gl"]).upper()
        try:
            payload = fetcher("searchText", body, cfg, api_key)
        except Exception as exc:
            last_error = exc
            continue
        candidates = [_public_place(place) for place in payload.get("places") or []]
        matched = [candidate for candidate in candidates if _place_matches(candidate, location)]
        if location.get("select_first"):
            matched = matched[:1]
        if len(matched) == 1:
            return {**matched[0], "query_signature": signature}
        titles = [str(c.get("title") or "未命名") for c in candidates[:5]]
        last_error = ReviewCollectionError(
            f"{entity} / {location['name']} 地点核验失败：唯一匹配数={len(matched)}；候选={titles}"
        )
    raise ReviewCollectionError(_safe_error(last_error or ReviewCollectionError("没有可用地图候选"), api_key))


def fetch_location_reviews(
    resolved: Dict[str, Any], known_ids: set, cfg: Dict[str, Any], api_key: str, fetcher: Callable,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """Place Details 单次最多返回少量最新评论；没有分页或绕过限制的逻辑。"""
    del known_ids
    payload = fetcher("details", {"place_id": resolved["place_id"]}, cfg, api_key)
    place = _public_place(payload)
    if not place["title"]:
        raise ReviewCollectionError("Place Details 缺少地点名称")
    return place, payload.get("reviews") or [], {"pages": 1, "truncated": False, "maps_url": place["maps_url"]}


def _parse_date(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
    except ValueError:
        return None


def _theme_tags(text: str) -> List[str]:
    normalized = _norm(text)
    themes = [
        ("等候时间", ["wait", "queue", "delay", "等候", "排队"]),
        ("服务态度", ["staff", "nurse", "rude", "friendly", "service", "态度", "护士"]),
        ("费用与账单", ["price", "cost", "bill", "charge", "expensive", "费用", "账单"]),
        ("环境与设施", ["clean", "room", "parking", "facility", "dirty", "环境", "停车"]),
        ("医患沟通", ["explain", "communication", "information", "doctor", "沟通", "解释"]),
        ("治疗体验", ["treatment", "surgery", "operation", "recovery", "治疗", "手术"]),
    ]
    return [label for label, words in themes if any(_norm(word) in normalized for word in words)][:4]


def normalize_review(review: Dict[str, Any], entity: str, location: Dict[str, Any], key: str) -> Dict[str, Any]:
    text_obj = review.get("originalText") or review.get("text") or {}
    text = str(text_obj.get("text") or review.get("snippet") or "").strip()
    rating = _numeric(review.get("rating"))
    review_id = str(review.get("name") or review.get("review_id") or "").strip()
    if not review_id:
        review_id = "sha256:" + hashlib.sha256(f"{key}|{review.get('publishTime')}|{text}".encode("utf-8")).hexdigest()[:24]
    return {
        "id": f"{key}:{review_id}", "reviewId": review_id, "entity": entity,
        "location": location["name"], "locationKey": key, "rating": rating,
        "publishedAt": review.get("publishTime") or review.get("iso_date"),
        "lastEditedAt": None, "text": text, "textZh": "",
        "sentiment": "positive" if rating is not None and rating >= 4 else "negative" if rating is not None and rating <= 2 else "neutral",
        "themes": _theme_tags(text), "url": "", "source": "Google Maps · Places API",
    }


def merge_reviews(incoming: List[Dict[str, Any]], old_reviews: List[Dict[str, Any]], now: datetime, settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    old_by_id = {review["id"]: review for review in old_reviews if review.get("id")}
    def fingerprint(value):
        return (value.get("locationKey"), value.get("publishedAt"), _norm(value.get("text")))
    old_by_fingerprint = {fingerprint(review): review for review in old_reviews if review.get("id") and review.get("text")}
    merged = {review["id"]: {**review, "isNew": False, "isUpdated": False} for review in old_reviews if review.get("id")}
    for review in incoming:
        # SerpApi 与 Places 的评论 ID 命名不同；同一日期、地点和正文用于迁移去重。
        legacy = old_by_fingerprint.get(fingerprint(review), {}) if review["id"] not in old_by_id else {}
        if legacy:
            review = {**review, "id": legacy["id"], "reviewId": legacy.get("reviewId") or review["reviewId"]}
        previous = old_by_id.get(review["id"], {})
        changed = bool(previous) and (previous.get("rating") != review.get("rating") or previous.get("text") != review.get("text"))
        merged[review["id"]] = {
            **review, "textZh": "" if changed else previous.get("textZh") or "",
            "url": previous.get("url") or review.get("url") or "",
            "firstSeenAt": previous.get("firstSeenAt") or now.isoformat(), "lastSeenAt": now.isoformat(),
            "isNew": not bool(previous), "isUpdated": changed,
        }
    cutoff = now - timedelta(days=int(settings.get("review_retention_days", 180)))
    kept = []
    for review in merged.values():
        relevant = _parse_date(review.get("publishedAt")) or _parse_date(review.get("firstSeenAt"))
        if relevant and relevant >= cutoff:
            kept.append(review)
    kept.sort(key=lambda r: r.get("publishedAt") or r.get("firstSeenAt") or "", reverse=True)
    return kept[:int(settings.get("max_stored_reviews", 2500))]


def update_snapshots(old_snapshots: List[Dict[str, Any]], rating: Optional[float], review_count: Optional[int], day: str, settings: Dict[str, Any]):
    previous_days = sorted((s for s in old_snapshots if s.get("date") and s["date"] < day), key=lambda s: s["date"])
    previous = previous_days[-1] if previous_days else None
    rating_delta = round(rating - previous["rating"], 2) if rating is not None and previous and previous.get("rating") is not None else None
    count_delta = review_count - previous["reviewCount"] if review_count is not None and previous and previous.get("reviewCount") is not None else None
    snapshots = [s for s in old_snapshots if s.get("date") != day] + [{"date": day, "rating": rating, "reviewCount": review_count}]
    snapshots.sort(key=lambda s: s["date"])
    return snapshots[-int(settings.get("snapshot_retention_days", 120)):], rating_delta, count_delta, previous.get("date") if previous else None


def translate_new_reviews(reviews: List[Dict[str, Any]], settings: Dict[str, Any], translator: Optional[Callable] = None) -> Optional[str]:
    if not settings.get("translate_reviews", True):
        return "disabled"
    pending = [r for r in reviews if r.get("text") and not r.get("textZh") and (r.get("isNew") or r.get("isUpdated"))]
    if not pending:
        return "current"
    if translator is None:
        if not os.environ.get("DASHSCOPE_API_KEY"):
            return "unconfigured"
        import llm
        def translator(texts: List[str]) -> List[str]:
            prompt = "把以下公开医院评论逐条翻译成自然、忠实的中文，不添加事实。只返回 JSON：{\"translations\":[\"……\"]}，数量与顺序一致。\n" + json.dumps(texts, ensure_ascii=False)
            result = llm.chat_json(prompt, system="你是严谨的多语言医疗评论翻译器。", max_retries=2)
            translations = result.get("translations")
            if not isinstance(translations, list) or len(translations) != len(texts):
                raise ReviewCollectionError("评论翻译数量与输入不一致")
            return [str(text).strip() for text in translations]
    batch_size = int(settings.get("translation_batch_size", 8))
    for start in range(0, len(pending), batch_size):
        batch = pending[start:start + batch_size]
        translated = translator([r["text"] for r in batch])
        if len(translated) != len(batch):
            raise ReviewCollectionError("评论翻译数量与输入不一致")
        for review, text in zip(batch, translated):
            review["textZh"] = str(text).strip()
    return "translated"


def _numeric(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _cache_fresh(cached: Dict[str, Any], now: datetime, settings: Dict[str, Any]) -> bool:
    if os.environ.get("PLACES_FORCE_REFRESH") == "1" or not cached.get("place_id"):
        return False
    fetched = _parse_date(cached.get("fetchedAt"))
    return bool(fetched and now - fetched < timedelta(hours=float(settings.get("refresh_interval_hours", 48))))


def collect(
    sources: Optional[Dict[str, Any]] = None, cfg: Optional[Dict[str, Any]] = None,
    old: Optional[Dict[str, Any]] = None, api_key: Optional[str] = None,
    fetcher: Callable = request_places, translator: Optional[Callable] = None,
    write: bool = True, now: Optional[datetime] = None,
) -> Dict[str, Any]:
    sources = sources or yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    cfg = cfg or yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    old = load_json(DATA_PATH) if old is None else old
    api_key = os.environ.get("GOOGLE_PLACES_API_KEY", "") if api_key is None else api_key
    if not api_key:
        raise ReviewCollectionError("缺少 GOOGLE_PLACES_API_KEY；患者口碑真实模式不会使用演示数据兜底")
    now = now or datetime.now(UTC)
    day = now.astimezone(CST).strftime("%Y-%m-%d")
    settings = cfg.get("settings", {})
    emap = {entity["name"]: entity for entity in sources["entities"]}
    targets = cfg.get("targets") or []
    names = [target.get("entity") for target in targets]
    if len(names) != len(set(names)) or set(names) != set(emap):
        raise ReviewCollectionError("review_targets.yaml 必须与 sources.yaml 的实体一一对应且不重复")
    old_locations = {location.get("key"): location for location in old.get("locations", []) if location.get("key")}
    old_reviews = old.get("reviews", []) if isinstance(old.get("reviews", []), list) else []
    incoming, output_locations, errors = [], [], []
    successful = expected = refreshed = cached_count = 0
    for target in targets:
        entity_name = target["entity"]
        for location in target.get("locations", []) or []:
            expected += 1
            key = _location_key(entity_name, location)
            cached = old_locations.get(key, {})
            if _cache_fresh(cached, now, settings):
                output_locations.append({**cached, "status": "cached", "error": ""})
                successful += 1
                cached_count += 1
                continue
            try:
                resolved = resolve_location(entity_name, location, cached, cfg, api_key, fetcher)
                place, raw_reviews, request_meta = fetch_location_reviews(resolved, set(), cfg, api_key, fetcher)
                if not _place_matches(place, location):
                    raise ReviewCollectionError(f"返回地点未通过名称／地址复核：{place.get('title') or '未命名'}")
                rating = _numeric(place.get("rating") if place.get("rating") is not None else resolved.get("rating"))
                review_count = _integer(place.get("reviews") if place.get("reviews") is not None else resolved.get("reviews"))
                snapshots, rating_delta, count_delta, previous_date = update_snapshots(cached.get("snapshots", []), rating, review_count, day, settings)
                normalized = [normalize_review(review, entity_name, location, key) for review in raw_reviews]
                for review in normalized:
                    review["url"] = request_meta.get("maps_url") or resolved.get("maps_url") or ""
                incoming.extend(normalized)
                output_locations.append({
                    "key": key, "entity": entity_name, "name": location["name"], "query": location["query"],
                    "place_id": resolved.get("place_id"), "query_signature": resolved.get("query_signature"),
                    "title": place.get("title") or resolved.get("title"), "address": place.get("address") or resolved.get("address") or "",
                    "mapsUrl": request_meta.get("maps_url") or resolved.get("maps_url") or "",
                    "rating": rating, "reviewCount": review_count, "ratingDelta": rating_delta,
                    "reviewCountDelta": count_delta, "previousDate": previous_date, "snapshots": snapshots,
                    "fetchedAt": now.isoformat(), "status": "ok", "error": "",
                })
                successful += 1
                refreshed += 1
            except Exception as exc:
                message = _safe_error(exc, api_key)
                errors.append({"entity": entity_name, "location": location["name"], "error": message})
                if cached:
                    output_locations.append({**cached, "entity": entity_name, "name": location["name"], "status": "stale", "error": message})
                else:
                    output_locations.append({
                        "key": key, "entity": entity_name, "name": location["name"], "query": location["query"],
                        "rating": None, "reviewCount": None, "ratingDelta": None, "reviewCountDelta": None,
                        "snapshots": [], "status": "error", "error": message,
                    })
            time.sleep(float(settings.get("request_delay_seconds", 0.4)))
    if refreshed == 0 and cached_count == 0:
        raise ReviewCollectionError("所有院区的患者口碑采集均失败；保留旧文件，不写入伪新数据：" + (errors[0]["error"] if errors else "未知错误"))
    reviews = merge_reviews(incoming, old_reviews, now, settings)
    try:
        translation_status = translate_new_reviews(reviews, settings, translator)
    except Exception as exc:
        translation_status = "failed"
        errors.append({"entity": "翻译", "location": "", "error": _safe_error(exc, api_key)})
    items = []
    for target in targets:
        entity_name = target["entity"]
        source = emap[entity_name]
        locations = [location for location in output_locations if location.get("entity") == entity_name]
        mode = target.get("mode") or ("locations" if locations else "group_only")
        rated = [location for location in locations if location.get("rating") is not None]
        rated_count = sum(location.get("reviewCount") or 0 for location in rated)
        rating = rated[0]["rating"] if len(rated) == 1 else round(sum(location["rating"] * (location.get("reviewCount") or 0) for location in rated) / rated_count, 2) if len(rated) > 1 and rated_count else None
        count_deltas = [location.get("reviewCountDelta") for location in locations if location.get("reviewCountDelta") is not None]
        rating_deltas = [location.get("ratingDelta") for location in locations if location.get("ratingDelta") is not None]
        entity_reviews = [review for review in reviews if review.get("entity") == entity_name]
        items.append({
            "entity": entity_name, "group": source.get("group") or entity_name, "country": source["country"],
            "mode": mode, "note": target.get("note") or "",
            "status": "not_applicable" if mode == "group_only" else "partial" if any(location.get("status") in {"stale", "error"} for location in locations) else "ok",
            "rating": rating, "reviewCount": sum(location.get("reviewCount") or 0 for location in locations) if locations else None,
            "ratingDelta": rating_deltas[0] if len(locations) == 1 and rating_deltas else None,
            "reviewCountDelta": sum(count_deltas) if count_deltas else None,
            "newReviewCount": sum(1 for review in entity_reviews if str(review.get("firstSeenAt", "")).startswith(day)),
            "lowRatingNewCount": sum(1 for review in entity_reviews if str(review.get("firstSeenAt", "")).startswith(day) and review.get("rating") is not None and review["rating"] <= 2),
            "aggregation": "已监测院区按评论数加权，非集团官方评分" if len(locations) > 1 else "具体院区评分" if locations else "无单一地点评分",
            "locations": locations,
        })
    payload = {
        "schema_version": 2, "provider": "google_places_api_new", "source": "Google Maps · Google Places API (New)",
        "is_demo": False, "status": "partial" if errors else "ok", "collection_status": "ok",
        "date": day, "fetched_at": now.isoformat(), "baseline": not bool(old.get("locations") or old.get("reviews")),
        "translation_status": translation_status,
        "method": "具体院区评分；Place Details 官方接口；评论按地点与评论 ID 去重；院区按配置轮换刷新",
        "refresh": {"refreshed": refreshed, "cached": cached_count, "intervalHours": float(settings.get("refresh_interval_hours", 48))},
        "items": items, "locations": output_locations, "reviews": reviews, "errors": errors,
    }
    if write:
        atomic_write_json(DATA_PATH, payload)
    return payload


def mark_collection_failure(error: Exception, now: datetime = None, write: bool = True) -> Dict[str, Any]:
    now = now or datetime.now(UTC)
    old = load_json(DATA_PATH)
    payload = dict(old)
    payload.update({
        "collection_status": "unconfigured" if "GOOGLE_PLACES_API_KEY" in str(error) else "failed",
        "last_attempt_at": now.isoformat(), "collection_error": _safe_error(error),
    })
    if old:
        payload["status"] = "stale"
        payload.setdefault("errors", []).append({"entity": "本次采集", "location": "", "error": _safe_error(error)})
    if write and old:
        atomic_write_json(DATA_PATH, payload)
    return payload


def main() -> None:
    argparse.ArgumentParser(description="采集 Google Places 医院评分与公开评论").parse_args()
    try:
        result = collect()
    except ReviewCollectionError as exc:
        mark_collection_failure(exc)
        raise SystemExit(f"患者口碑采集失败：{exc}") from exc
    print(f"患者口碑：{result['date']}，刷新 {result['refresh']['refreshed']}，缓存 {result['refresh']['cached']}，状态 {result['status']}")


if __name__ == "__main__":
    main()
