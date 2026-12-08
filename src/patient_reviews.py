"""Google Maps 患者评分与评论监测（通过 SerpApi）。

只绑定配置中经过名称、地址校验的具体医院／院区；集团没有单一地点时不生成评分。
评分历史用于日变化，评论按地点 + review_id 去重。不会保存作者头像或个人主页。
真实模式缺少密钥或全部地点失败时终止，不用演示数据覆盖旧数据。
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
    title_terms = str(location.get("title") or "").split("|")
    address_terms = str(location.get("address") or "").split("|")
    return (
        any(term and _norm(term) in title for term in title_terms)
        and any(term and _norm(term) in address for term in address_terms)
    )


def _selected_first(candidate: Dict[str, Any], location: Dict[str, Any]) -> bool:
    """用户指定首候选时，仍要求完整候选名称一致，避免误选其他机构。"""
    expected = _norm(location.get("candidate_title") or location.get("title"))
    actual = _norm(candidate.get("title") or candidate.get("name"))
    return bool(expected) and actual == expected


def _place_matches(candidate: Dict[str, Any], location: Dict[str, Any]) -> bool:
    return _selected_first(candidate, location) if location.get("select_first") else _matches(candidate, location)


def _location_key(entity: str, location: Dict[str, Any]) -> str:
    raw = f"{entity}|{location['name']}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _safe_error(exc: Exception, api_key: str = "") -> str:
    message = str(exc)
    if api_key:
        message = message.replace(api_key, "[已隐藏]")
    return message[:500]


def request_json(params: Dict[str, Any], cfg: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    """只把密钥放在服务端请求参数中；异常信息不得带回完整 URL。"""
    if not api_key:
        raise ReviewCollectionError("缺少 SERPAPI_API_KEY；患者口碑真实模式不会使用演示数据兜底")
    try:
        response = requests.get(
            "https://serpapi.com/search.json",
            params={**params, "api_key": api_key},
            timeout=int(cfg.get("settings", {}).get("timeout_seconds", 60)),
        )
    except requests.RequestException as exc:
        raise ReviewCollectionError(f"SerpApi 网络请求失败：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise ReviewCollectionError(f"SerpApi HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ReviewCollectionError("SerpApi 未返回合法 JSON") from exc
    if payload.get("error"):
        raise ReviewCollectionError(f"SerpApi 返回错误：{_safe_error(ReviewCollectionError(str(payload['error'])), api_key)}")
    return payload


def resolve_location(
    entity: str,
    location: Dict[str, Any],
    cached: Dict[str, Any],
    cfg: Dict[str, Any],
    api_key: str,
    fetcher: Callable,
) -> Dict[str, Any]:
    signature = hashlib.sha256(json.dumps(location, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    if cached.get("data_id") and cached.get("query_signature") == signature:
        return {**cached, "query_signature": signature}

    settings = cfg.get("settings", {})
    queries = [location["query"], *(location.get("fallback_queries") or [])]
    last_error = None
    for query in queries:
        try:
            payload = fetcher({
                "engine": "google_maps",
                "type": "search",
                "q": query,
                "hl": settings.get("language", "en"),
                **({"gl": location["gl"]} if location.get("gl") else {}),
            }, cfg, api_key)
        except Exception as exc:
            last_error = exc
            continue
        candidates = []
        if payload.get("place_results"):
            candidates.append(payload["place_results"])
        candidates.extend(payload.get("local_results") or [])
        titles = [str(c.get("title") or c.get("name") or "未命名") for c in candidates[:5]]
        if location.get("select_first"):
            # 仅在配置明确授权时，选择该完整名称的第一个候选；仍不绕过名称核验。
            matched = [candidate for candidate in candidates if _selected_first(candidate, location)]
            if matched:
                place = matched[0]
                break
        else:
            matched = [candidate for candidate in candidates if _matches(candidate, location)]
            if len(matched) == 1:
                place = matched[0]
                break
        last_error = ReviewCollectionError(
            f"{entity} / {location['name']} 地点核验失败：唯一匹配数={len(matched)}；候选={titles}"
        )
    else:
        raise ReviewCollectionError(_safe_error(last_error or ReviewCollectionError("没有可用地图候选"), api_key))

    data_id = place.get("data_id")
    place_id = place.get("place_id")
    if not data_id and not place_id:
        raise ReviewCollectionError(f"{entity} / {location['name']} 缺少 data_id 和 place_id")
    return {
        "data_id": data_id,
        "place_id": place_id,
        "title": place.get("title") or place.get("name") or location["name"],
        "address": place.get("address") or place.get("formatted_address") or "",
        "maps_url": place.get("link") or place.get("gps_coordinates", {}).get("link") or "",
        # 评论接口偶尔缺少评分字段；保留搜索候选中的真实评分和评论数作为同源兜底。
        "rating": place.get("rating"),
        "reviews": place.get("reviews"),
        "query_signature": signature,
    }


def _reviews_params(resolved: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    identity = {"data_id": resolved["data_id"]} if resolved.get("data_id") else {"place_id": resolved["place_id"]}
    return {
        "engine": "google_maps_reviews",
        **identity,
        "hl": settings.get("language", "en"),
        "sort_by": "newestFirst",
    }


def fetch_location_reviews(
    resolved: Dict[str, Any],
    known_ids: set,
    cfg: Dict[str, Any],
    api_key: str,
    fetcher: Callable,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """按最新排序翻页；遇到已知评论后可停止，首次仅建立有限基线。"""
    settings = cfg.get("settings", {})
    initial = not known_ids
    max_pages = int(settings.get("initial_pages", 2) if initial else settings.get("max_daily_pages", 10))
    params = _reviews_params(resolved, settings)
    reviews: List[Dict[str, Any]] = []
    place_info: Dict[str, Any] = {}
    meta: Dict[str, Any] = {}
    reached_known = False
    has_more = False
    pages = 0

    for page in range(max_pages):
        payload = fetcher(params, cfg, api_key)
        pages += 1
        if page == 0:
            place_info = payload.get("place_info") or {}
            meta = payload.get("search_metadata") or {}
            if not place_info:
                raise ReviewCollectionError("评论响应缺少 place_info")
        batch = payload.get("reviews") or []
        if not isinstance(batch, list):
            raise ReviewCollectionError("评论响应 reviews 不是列表")
        for review in batch:
            if not review.get("review_id"):
                continue
            reviews.append(review)
        if not initial and any(review.get("review_id") in known_ids for review in batch):
            reached_known = True
            break
        token = (payload.get("serpapi_pagination") or {}).get("next_page_token")
        has_more = bool(token)
        if not token:
            break
        params = {**params, "next_page_token": token, "num": 20}
        if page + 1 < max_pages:
            time.sleep(float(settings.get("request_delay_seconds", 0.4)))
    truncated = not initial and not reached_known and has_more
    return place_info, reviews, {"pages": pages, "truncated": truncated, "maps_url": meta.get("google_maps_reviews_url") or ""}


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
    tags = [label for label, words in themes if any(_norm(word) in normalized for word in words)]
    return tags[:4]


def normalize_review(review: Dict[str, Any], entity: str, location: Dict[str, Any], key: str) -> Dict[str, Any]:
    text = str(review.get("snippet") or (review.get("extracted_snippet") or {}).get("original") or "").strip()
    rating = review.get("rating")
    try:
        rating = float(rating) if rating is not None else None
    except (TypeError, ValueError):
        rating = None
    return {
        "id": f"{key}:{review['review_id']}",
        "reviewId": review["review_id"],
        "entity": entity,
        "location": location["name"],
        "locationKey": key,
        "rating": rating,
        "publishedAt": review.get("iso_date"),
        "lastEditedAt": review.get("iso_date_of_last_edit"),
        "text": text,
        "textZh": "",
        "sentiment": "positive" if rating is not None and rating >= 4 else "negative" if rating is not None and rating <= 2 else "neutral",
        "themes": _theme_tags(text),
        "url": review.get("link") or "",
        "source": "Google Maps",
    }


def merge_reviews(
    incoming: List[Dict[str, Any]],
    old_reviews: List[Dict[str, Any]],
    now: datetime,
    settings: Dict[str, Any],
) -> List[Dict[str, Any]]:
    old_by_id = {review["id"]: review for review in old_reviews if review.get("id")}
    merged: Dict[str, Dict[str, Any]] = {}
    for review in old_reviews:
        if review.get("id"):
            merged[review["id"]] = {**review, "isNew": False, "isUpdated": False}
    for review in incoming:
        previous = old_by_id.get(review["id"], {})
        first_seen = previous.get("firstSeenAt") or now.isoformat()
        changed = bool(previous) and (
            previous.get("rating") != review.get("rating") or previous.get("text") != review.get("text")
        )
        merged[review["id"]] = {
            **review,
            "textZh": "" if changed else previous.get("textZh") or "",
            "firstSeenAt": first_seen,
            "lastSeenAt": now.isoformat(),
            "isNew": not bool(previous),
            "isUpdated": changed,
        }
    cutoff = now - timedelta(days=int(settings.get("review_retention_days", 180)))
    kept = []
    for review in merged.values():
        published = _parse_date(review.get("publishedAt"))
        first_seen = _parse_date(review.get("firstSeenAt"))
        # 无日期的评论只按首次发现时间保留，避免永久累积。
        relevant = published or first_seen
        if relevant and relevant >= cutoff:
            kept.append(review)
    kept.sort(key=lambda r: r.get("publishedAt") or r.get("firstSeenAt") or "", reverse=True)
    return kept[:int(settings.get("max_stored_reviews", 2500))]


def update_snapshots(
    old_snapshots: List[Dict[str, Any]],
    rating: Optional[float],
    review_count: Optional[int],
    day: str,
    settings: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Optional[float], Optional[int], Optional[str]]:
    previous_days = sorted((s for s in old_snapshots if s.get("date") and s["date"] < day), key=lambda s: s["date"])
    previous = previous_days[-1] if previous_days else None
    rating_delta = round(rating - previous["rating"], 2) if rating is not None and previous and previous.get("rating") is not None else None
    count_delta = review_count - previous["reviewCount"] if review_count is not None and previous and previous.get("reviewCount") is not None else None
    current = {"date": day, "rating": rating, "reviewCount": review_count}
    snapshots = [s for s in old_snapshots if s.get("date") != day] + [current]
    snapshots.sort(key=lambda s: s["date"])
    retention = int(settings.get("snapshot_retention_days", 120))
    return snapshots[-retention:], rating_delta, count_delta, previous.get("date") if previous else None


def translate_new_reviews(reviews: List[Dict[str, Any]], settings: Dict[str, Any], translator: Optional[Callable] = None) -> Optional[str]:
    """只翻译尚无中文且有正文的评论；不发送作者信息。失败由调用方标记为部分成功。"""
    if not settings.get("translate_reviews", True):
        return "disabled"
    pending = [
        r for r in reviews
        if r.get("text") and not r.get("textZh") and (r.get("isNew") or r.get("isUpdated"))
    ]
    if not pending:
        return "current"
    if translator is None:
        if not os.environ.get("DASHSCOPE_API_KEY"):
            return "unconfigured"
        import llm

        def translator(texts: List[str]) -> List[str]:
            prompt = (
                "把以下公开医院评论逐条翻译成自然、忠实的中文，不添加评论中没有的事实。"
                "只返回 JSON：{\"translations\":[\"……\"]}，数组顺序和数量必须与输入一致。\n"
                + json.dumps(texts, ensure_ascii=False)
            )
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


def collect(
    sources: Optional[Dict[str, Any]] = None,
    cfg: Optional[Dict[str, Any]] = None,
    old: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
    fetcher: Callable = request_json,
    translator: Optional[Callable] = None,
    write: bool = True,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    sources = sources or yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    cfg = cfg or yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    old = load_json(DATA_PATH) if old is None else old
    api_key = os.environ.get("SERPAPI_API_KEY", "") if api_key is None else api_key
    if not api_key:
        raise ReviewCollectionError("缺少 SERPAPI_API_KEY；患者口碑真实模式不会使用演示数据兜底")
    now = now or datetime.now(UTC)
    day = now.astimezone(CST).strftime("%Y-%m-%d")
    settings = cfg.get("settings", {})
    emap = {entity["name"]: entity for entity in sources["entities"]}
    targets = cfg.get("targets") or []
    names = [target.get("entity") for target in targets]
    if len(names) != len(set(names)) or set(names) != set(emap):
        raise ReviewCollectionError("review_targets.yaml 必须与 sources.yaml 的 26 个实体一一对应且不重复")

    old_locations = {location.get("key"): location for location in old.get("locations", []) if location.get("key")}
    old_reviews = old.get("reviews", []) if isinstance(old.get("reviews", []), list) else []
    incoming: List[Dict[str, Any]] = []
    output_locations: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    successful = 0
    expected = 0

    for target in targets:
        entity_name = target["entity"]
        for location in target.get("locations", []) or []:
            expected += 1
            key = _location_key(entity_name, location)
            cached = old_locations.get(key, {})
            known_ids = {
                review.get("reviewId") for review in old_reviews
                if review.get("locationKey") == key and review.get("reviewId")
            }
            try:
                resolved = resolve_location(entity_name, location, cached, cfg, api_key, fetcher)
                place, raw_reviews, request_meta = fetch_location_reviews(resolved, known_ids, cfg, api_key, fetcher)
                if not _place_matches(place, location):
                    raise ReviewCollectionError(f"返回地点未通过名称／地址复核：{place.get('title') or '未命名'}")
                rating = _numeric(place.get("rating") if place.get("rating") is not None else resolved.get("rating"))
                review_count = _integer(place.get("reviews") if place.get("reviews") is not None else resolved.get("reviews"))
                snapshots, rating_delta, count_delta, previous_date = update_snapshots(
                    cached.get("snapshots", []), rating, review_count, day, settings
                )
                normalized = [normalize_review(review, entity_name, location, key) for review in raw_reviews]
                incoming.extend(normalized)
                output_locations.append({
                    "key": key,
                    "entity": entity_name,
                    "name": location["name"],
                    "query": location["query"],
                    "data_id": resolved.get("data_id"),
                    "place_id": resolved.get("place_id"),
                    "query_signature": resolved.get("query_signature"),
                    "title": place.get("title") or resolved.get("title"),
                    "address": place.get("address") or resolved.get("address") or "",
                    "mapsUrl": request_meta.get("maps_url") or resolved.get("maps_url") or "",
                    "rating": rating,
                    "reviewCount": review_count,
                    "ratingDelta": rating_delta,
                    "reviewCountDelta": count_delta,
                    "previousDate": previous_date,
                    "snapshots": snapshots,
                    "pages": request_meta.get("pages"),
                    "status": "partial" if request_meta.get("truncated") else "ok",
                    "error": "达到每日翻页上限，可能仍有较早的新评论未收录" if request_meta.get("truncated") else "",
                })
                successful += 1
                if request_meta.get("truncated"):
                    errors.append({"entity": entity_name, "location": location["name"], "error": "达到每日翻页上限"})
            except Exception as exc:
                message = _safe_error(exc, api_key)
                errors.append({"entity": entity_name, "location": location["name"], "error": message})
                if cached:
                    output_locations.append({
                        **cached,
                        "entity": entity_name,
                        "name": location["name"],
                        "status": "stale",
                        "error": message,
                    })
                else:
                    output_locations.append({
                        "key": key,
                        "entity": entity_name,
                        "name": location["name"],
                        "query": location["query"],
                        "rating": None,
                        "reviewCount": None,
                        "ratingDelta": None,
                        "reviewCountDelta": None,
                        "snapshots": [],
                        "status": "error",
                        "error": message,
                    })
            time.sleep(float(settings.get("request_delay_seconds", 0.4)))

    if expected and successful == 0:
        raise ReviewCollectionError("所有院区的患者口碑采集均失败；保留旧文件，不写入伪新数据：" + (errors[0]["error"] if errors else "未知错误"))

    reviews = merge_reviews(incoming, old_reviews, now, settings)
    translation_status = "disabled"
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
        total_count = sum(location.get("reviewCount") or 0 for location in locations)
        rated_count = sum(location.get("reviewCount") or 0 for location in rated)
        rating = None
        if len(rated) == 1:
            rating = rated[0]["rating"]
        elif len(rated) > 1 and rated_count > 0:
            rating = round(sum(location["rating"] * (location.get("reviewCount") or 0) for location in rated) / rated_count, 2)
        count_deltas = [location.get("reviewCountDelta") for location in locations if location.get("reviewCountDelta") is not None]
        rating_deltas = [location.get("ratingDelta") for location in locations if location.get("ratingDelta") is not None]
        entity_reviews = [review for review in reviews if review.get("entity") == entity_name]
        items.append({
            "entity": entity_name,
            "group": source.get("group") or entity_name,
            "country": source["country"],
            "mode": mode,
            "note": target.get("note") or "",
            "status": "not_applicable" if mode == "group_only" else "partial" if any(location.get("status") != "ok" for location in locations) else "ok",
            "rating": rating,
            "reviewCount": total_count if locations else None,
            "ratingDelta": rating_deltas[0] if len(locations) == 1 and rating_deltas else None,
            "reviewCountDelta": sum(count_deltas) if count_deltas else None,
            "newReviewCount": sum(1 for review in entity_reviews if str(review.get("firstSeenAt", "")).startswith(day)),
            "lowRatingNewCount": sum(1 for review in entity_reviews if str(review.get("firstSeenAt", "")).startswith(day) and review.get("rating") is not None and review["rating"] <= 2),
            "aggregation": "已监测院区按评论数加权，非集团官方评分" if len(locations) > 1 else "具体院区评分" if locations else "无单一地点评分",
            "locations": locations,
        })

    status = "partial" if errors else "ok"
    payload = {
        "schema_version": 1,
        "provider": "serpapi",
        "source": "Google Maps · SerpApi",
        "is_demo": False,
        "status": status,
        "date": day,
        "fetched_at": now.isoformat(),
        "baseline": not bool(old.get("locations") or old.get("reviews")),
        "translation_status": translation_status,
        "method": "具体院区评分；多条评论按 review_id 去重；日变化对比当前日期之前的最近快照",
        "items": items,
        "locations": output_locations,
        "reviews": reviews,
        "errors": errors,
    }
    if write:
        atomic_write_json(DATA_PATH, payload)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="采集 Google Maps 医院评分与最新评论")
    parser.parse_args()
    try:
        result = collect()
    except ReviewCollectionError as exc:
        raise SystemExit(f"患者口碑采集失败：{exc}") from exc
    print(
        f"患者口碑：{result['date']}，{len(result['locations'])} 个院区，"
        f"{len(result['reviews'])} 条留存评论，状态 {result['status']}"
    )


if __name__ == "__main__":
    main()
