"""Google Maps 公开网页患者评分与评论监测。

通过固定版本的开源 google-maps-scraper-kit 和本机 Chrome 读取公开页面，
不需要 Google 账号、Places API、API Key 或结算。每个院区约 48 小时轮换刷新，
每次最多读取少量公开评论。遇到验证码、异常流量页面或限流立即停止，不绕过。
不保存作者姓名、头像和个人主页；失败保留旧真实值，不生成演示评分。
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
CST = timezone(timedelta(hours=8))
DATA_PATH = ROOT / "data" / "patient-reviews.json"
CONFIG_PATH = ROOT / "config" / "review_targets.yaml"
BLOCK_PATTERN = re.compile(r"unusual[- ]traffic|captcha|http 429|too many requests|异常流量|验证码", re.I)


class ReviewCollectionError(RuntimeError):
    pass


class ReviewAccessBlocked(ReviewCollectionError):
    """公开来源出现访问限制；调用方必须停止后续请求。"""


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


def _safe_error(exc: Exception) -> str:
    return str(exc)[:500]


def _run_command(command: List[str], cwd: Path, timeout: int, runner: Callable = subprocess.run):
    try:
        result = runner(
            command, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReviewCollectionError(f"公开网页采集进程超时：{command[0]}") from exc
    except OSError as exc:
        raise ReviewCollectionError(f"无法启动公开网页采集依赖：{type(exc).__name__}") from exc
    output = f"{getattr(result, 'stderr', '')}\n{getattr(result, 'stdout', '')}"
    if BLOCK_PATTERN.search(output):
        raise ReviewAccessBlocked("公开页面出现验证码、异常流量或 429；已停止，不尝试绕过")
    if result.returncode:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        summary = " / ".join(lines[-2:])[:280] if lines else f"退出码 {result.returncode}"
        raise ReviewCollectionError(f"公开网页采集命令失败：{summary}")
    return result


def ensure_engine(cfg: Dict[str, Any], runner: Callable = subprocess.run) -> Path:
    """按固定 commit 获取并启动未修改的开源引擎；不复制进本仓库。"""
    settings = cfg.get("settings", {})
    repository = settings.get("engine_repository") or "https://github.com/Mahanaicoach/google-maps-scraper-kit.git"
    commit = str(settings.get("engine_commit") or "afd698eb24e510a1a07accaf6fd42fb9a9d78b6c")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        raise ReviewCollectionError("开源引擎 commit 配置无效")
    home = Path(os.environ.get("MAPS_SCRAPER_HOME") or settings.get("engine_home") or "/tmp/google-maps-scraper-kit")
    home.parent.mkdir(parents=True, exist_ok=True)
    if not home.exists():
        _run_command(["git", "clone", "--quiet", repository, str(home)], home.parent, 180, runner)
    if not (home / ".git").exists():
        raise ReviewCollectionError(f"开源引擎目录无效：{home}")
    current = _run_command(["git", "-C", str(home), "rev-parse", "HEAD"], home, 30, runner)
    if current.stdout.strip().lower() != commit.lower():
        _run_command(["git", "-C", str(home), "fetch", "--depth", "1", "origin", commit], home, 180, runner)
        _run_command(["git", "-C", str(home), "checkout", "--detach", commit], home, 60, runner)
    _run_command([sys.executable, "scripts/engine.py", "start"], home, int(settings.get("engine_start_timeout_seconds", 180)), runner)
    return home


def _numeric(value: Any) -> Optional[float]:
    try:
        return float(str(value).replace(",", "")) if value is not None and str(value).strip() else None
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> Optional[int]:
    number = _numeric(value)
    return int(number) if number is not None else None


def _engine_place(row: Dict[str, Any]) -> Dict[str, Any]:
    raw = row.get("user_reviews") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except ValueError:
            raw = []
    reviews = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        reviews.append({
            "rating": item.get("Rating"),
            "relativeTime": str(item.get("When") or "").strip(),
            "originalText": {"text": str(item.get("Description") or "").strip()},
        })
    return {
        "place_id": row.get("place_id") or None,
        "title": row.get("title") or "",
        "address": row.get("address") or "",
        "maps_url": row.get("link") or row.get("maps_url") or "",
        "rating": _numeric(row.get("review_rating")),
        "review_count": _integer(row.get("review_count")),
        "raw_reviews": reviews,
    }


def request_public_maps(operation: str, params: Dict[str, Any], cfg: Dict[str, Any], api_key: str = "", runner: Callable = subprocess.run) -> Dict[str, Any]:
    """调用开源 CLI 读取公开 Maps 结果；api_key 仅为兼容旧调用签名，绝不使用。"""
    del api_key
    if operation != "publicSearch":
        raise ReviewCollectionError(f"未知公开网页操作：{operation}")
    settings = cfg.get("settings", {})
    query = str(params.get("textQuery") or "").strip()
    if not query:
        raise ReviewCollectionError("公开网页查询词为空")
    home = ensure_engine(cfg, runner)
    with tempfile.TemporaryDirectory(prefix="oversea-reviews-") as directory:
        output = Path(directory) / "places.json"
        command = [
            sys.executable, "scripts/scrape.py", query,
            "--city", str(params.get("searchArea") or query),
            "--depth", "1", "--reviews", str(int(settings.get("reviews_per_location", 3))),
            "--no-email", "--no-socials", "--lang", str(settings.get("language", "en")),
            "--max-time", str(int(settings.get("job_timeout_seconds", 150))),
            "--fields", "title,address,link,place_id,review_rating,review_count,user_reviews",
            "--out", str(output),
        ]
        if params.get("regionCode"):
            command.extend(["--country", str(params["regionCode"]).lower()])
        _run_command(command, home, int(settings.get("process_timeout_seconds", 240)), runner)
        try:
            rows = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ReviewCollectionError("公开网页引擎未生成合法地点结果") from exc
    if not isinstance(rows, list):
        raise ReviewCollectionError("公开网页引擎结果不是地点列表")
    return {"places": [_engine_place(row) for row in rows if isinstance(row, dict)]}


def fetch_public_location(entity: str, location: Dict[str, Any], cached: Dict[str, Any], cfg: Dict[str, Any], fetcher: Callable) -> Dict[str, Any]:
    signature = hashlib.sha256(json.dumps(location, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    cache_match = bool((cached.get("place_id") or cached.get("mapsUrl")) and cached.get("query_signature") == signature)
    queries = [location["query"]] if cache_match else [location["query"], *(location.get("fallback_queries") or [])]
    last_error = None
    # 引擎会单独地理编码 searchArea；传城市／地区，而不是整段医院检索词。
    search_area = str(location.get("city") or location.get("address") or location["query"]).split("|")[0]
    for query in queries:
        body = {"textQuery": query, "searchArea": search_area}
        if location.get("gl"):
            body["regionCode"] = str(location["gl"]).upper()
        try:
            payload = fetcher("publicSearch", body, cfg, "")
        except ReviewAccessBlocked:
            raise
        except Exception as exc:
            last_error = exc
            continue
        candidates = payload.get("places") or []
        matched = []
        if cache_match and cached.get("place_id"):
            matched = [candidate for candidate in candidates if candidate.get("place_id") == cached.get("place_id")]
        if not matched:
            matched = [candidate for candidate in candidates if _place_matches(candidate, location)]
        if location.get("select_first"):
            matched = matched[:1]
        if len(matched) == 1:
            place = matched[0]
            if place.get("rating") is None and place.get("review_count") is None:
                raise ReviewCollectionError(f"{entity} / {location['name']} 公开页未返回评分或评论数")
            return {**place, "query_signature": signature, "query": query}
        titles = [str(c.get("title") or "未命名") for c in candidates[:5]]
        last_error = ReviewCollectionError(f"{entity} / {location['name']} 地点核验失败：唯一匹配数={len(matched)}；候选={titles}")
    raise ReviewCollectionError(_safe_error(last_error or ReviewCollectionError("没有可用地图候选")))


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


def normalize_review(review: Dict[str, Any], entity: str, location: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    text_obj = review.get("originalText") or review.get("text") or {}
    raw_text = (text_obj.get("text") if isinstance(text_obj, dict) else text_obj) or review.get("snippet") or ""
    text = str(raw_text).strip()
    rating = _numeric(review.get("rating"))
    review_id = str(review.get("name") or review.get("review_id") or "").strip()
    # 公开网页不提供评论 ID；无正文的无名评分无法可靠去重，因此不纳入评论明细。
    if not review_id and not text:
        return None
    if not review_id:
        review_id = "sha256:" + hashlib.sha256(f"{key}|{_norm(text)}".encode("utf-8")).hexdigest()[:24]
    return {
        "id": f"{key}:{review_id}", "reviewId": review_id, "entity": entity,
        "location": location["name"], "locationKey": key, "rating": rating,
        "publishedAt": review.get("publishTime") or review.get("iso_date"),
        "relativeDate": str(review.get("relativeTime") or "").strip(),
        "lastEditedAt": None, "text": text, "textZh": "",
        "sentiment": "positive" if rating is not None and rating >= 4 else "negative" if rating is not None and rating <= 2 else "neutral",
        "themes": _theme_tags(text), "url": "", "source": "Google Maps · 公开网页",
    }


def merge_reviews(incoming: List[Dict[str, Any]], old_reviews: List[Dict[str, Any]], now: datetime, settings: Dict[str, Any]) -> List[Dict[str, Any]]:
    old_by_id = {review["id"]: review for review in old_reviews if review.get("id")}
    def fingerprint(value):
        return (value.get("locationKey"), value.get("publishedAt"), _norm(value.get("text")))
    def content_fingerprint(value):
        return (value.get("locationKey"), _norm(value.get("text")))
    old_by_fingerprint = {fingerprint(review): review for review in old_reviews if review.get("id") and review.get("text")}
    old_by_content = {
        content_fingerprint(review): review for review in old_reviews
        if review.get("id") and len(_norm(review.get("text"))) >= 24
    }
    merged = {review["id"]: {**review, "isNew": False, "isUpdated": False} for review in old_reviews if review.get("id")}
    for review in incoming:
        # 跨来源迁移优先按日期和正文；公开页无精确日期时，用足够长的正文防止重复。
        legacy = old_by_fingerprint.get(fingerprint(review), {}) if review["id"] not in old_by_id else {}
        if not legacy and not review.get("publishedAt") and review["id"] not in old_by_id:
            legacy = old_by_content.get(content_fingerprint(review), {})
        if legacy:
            review = {
                **review, "id": legacy["id"], "reviewId": legacy.get("reviewId") or review["reviewId"],
                "publishedAt": legacy.get("publishedAt") or review.get("publishedAt"),
            }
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


def _cache_fresh(cached: Dict[str, Any], now: datetime, settings: Dict[str, Any]) -> bool:
    if os.environ.get("REVIEWS_FORCE_REFRESH") == "1" or not (cached.get("place_id") or cached.get("mapsUrl")):
        return False
    fetched = _parse_date(cached.get("fetchedAt"))
    return bool(fetched and now - fetched < timedelta(hours=float(settings.get("refresh_interval_hours", 48))))


def collect(
    sources: Optional[Dict[str, Any]] = None, cfg: Optional[Dict[str, Any]] = None,
    old: Optional[Dict[str, Any]] = None, api_key: Optional[str] = None,
    fetcher: Callable = request_public_maps, translator: Optional[Callable] = None,
    write: bool = True, now: Optional[datetime] = None,
) -> Dict[str, Any]:
    del api_key  # 新方案没有密钥参数；保留位置参数仅为兼容旧调用。
    sources = sources or yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    cfg = cfg or yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    old = load_json(DATA_PATH) if old is None else old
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
    successful = refreshed = cached_count = 0
    for target in targets:
        entity_name = target["entity"]
        for location in target.get("locations", []) or []:
            key = _location_key(entity_name, location)
            cached = old_locations.get(key, {})
            if _cache_fresh(cached, now, settings):
                output_locations.append({**cached, "status": "cached", "error": ""})
                successful += 1
                cached_count += 1
                continue
            try:
                place = fetch_public_location(entity_name, location, cached, cfg, fetcher)
                rating = _numeric(place.get("rating"))
                review_count = _integer(place.get("review_count"))
                snapshots, rating_delta, count_delta, previous_date = update_snapshots(cached.get("snapshots", []), rating, review_count, day, settings)
                normalized = [normalize_review(review, entity_name, location, key) for review in place.get("raw_reviews", [])]
                for review in [value for value in normalized if value]:
                    review["url"] = place.get("maps_url") or ""
                    incoming.append(review)
                output_locations.append({
                    "key": key, "entity": entity_name, "name": location["name"], "query": location["query"],
                    "place_id": place.get("place_id"), "query_signature": place.get("query_signature"),
                    "title": place.get("title"), "address": place.get("address") or "",
                    "mapsUrl": place.get("maps_url") or "", "rating": rating, "reviewCount": review_count,
                    "ratingDelta": rating_delta, "reviewCountDelta": count_delta, "previousDate": previous_date,
                    "snapshots": snapshots, "fetchedAt": now.isoformat(), "status": "ok", "error": "",
                })
                successful += 1
                refreshed += 1
            except ReviewAccessBlocked as exc:
                raise ReviewCollectionError("公开页面访问受限，本次已停止后续请求；保留旧文件：" + _safe_error(exc)) from exc
            except Exception as exc:
                message = _safe_error(exc)
                errors.append({"entity": entity_name, "location": location["name"], "error": message})
                if cached:
                    output_locations.append({**cached, "entity": entity_name, "name": location["name"], "status": "stale", "error": message})
                else:
                    output_locations.append({
                        "key": key, "entity": entity_name, "name": location["name"], "query": location["query"],
                        "rating": None, "reviewCount": None, "ratingDelta": None, "reviewCountDelta": None,
                        "snapshots": [], "status": "error", "error": message,
                    })
            time.sleep(float(settings.get("request_delay_seconds", 8)))
    if refreshed == 0 and cached_count == 0:
        raise ReviewCollectionError("所有院区的患者口碑采集均失败；保留旧文件，不写入伪新数据：" + (errors[0]["error"] if errors else "未知错误"))
    reviews = merge_reviews(incoming, old_reviews, now, settings)
    try:
        translation_status = translate_new_reviews(reviews, settings, translator)
    except Exception as exc:
        translation_status = "failed"
        errors.append({"entity": "翻译", "location": "", "error": _safe_error(exc)})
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
        "schema_version": 3, "provider": "google_maps_public_web_opensource",
        "source": "Google Maps 公开网页 · google-maps-scraper-kit",
        "engine": {
            "name": "google-maps-scraper-kit", "commit": settings.get("engine_commit"),
            "repository": settings.get("engine_repository"), "license": "AGPL-3.0",
        },
        "is_demo": False, "status": "partial" if errors else "ok", "collection_status": "ok",
        "date": day, "fetched_at": now.isoformat(), "baseline": not bool(old.get("locations") or old.get("reviews")),
        "translation_status": translation_status,
        "method": "公开网页名称与地址核验；每院区少量公开评论；无评论 ID 时按正文去重；不推算相对时间为精确日期；院区轮换刷新",
        "reviewLimit": int(settings.get("reviews_per_location", 3)),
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
        "collection_status": "failed", "last_attempt_at": now.isoformat(),
        "collection_error": _safe_error(error),
    })
    if old:
        payload["status"] = "stale"
        payload.setdefault("errors", []).append({"entity": "本次采集", "location": "", "error": _safe_error(error)})
    if write and old:
        atomic_write_json(DATA_PATH, payload)
    return payload


def main() -> None:
    argparse.ArgumentParser(description="通过开源引擎采集公开 Maps 医院评分与评论").parse_args()
    try:
        result = collect()
    except ReviewCollectionError as exc:
        mark_collection_failure(exc)
        raise SystemExit(f"患者口碑采集失败：{exc}") from exc
    print(f"患者口碑：{result['date']}，刷新 {result['refresh']['refreshed']}，缓存 {result['refresh']['cached']}，状态 {result['status']}")


if __name__ == "__main__":
    main()
