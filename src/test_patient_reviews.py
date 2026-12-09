"""公开 Maps 患者口碑离线测试：不启动浏览器、不访问网络、不写正式数据。"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import patient_reviews as pr

SOURCES = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
BASE_CFG = yaml.safe_load((ROOT / "config" / "review_targets.yaml").read_text(encoding="utf-8"))
BASE_CFG["settings"].update({"request_delay_seconds": 0, "translate_reviews": False, "refresh_interval_hours": 0})
DAY1 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
DAY2 = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)


class FakePublicMaps:
    def __init__(self, cfg, rating=4.2, count=100, new=False, fail=False, blocked=False):
        self.cfg, self.rating, self.count = cfg, rating, count
        self.new, self.fail, self.blocked, self.calls = new, fail, blocked, []

    def location(self, query):
        return next(loc for target in self.cfg["targets"] for loc in target.get("locations", []) if loc["query"] == query)

    def row(self, location):
        old_review = {
            "Rating": 4, "When": "2 days ago",
            "Description": "Friendly staff and clean room",
            "authorName": "must-not-be-stored", "authorPhoto": "must-not-be-stored",
        }
        new_review = {"Rating": 1, "When": "1 day ago", "Description": "Long wait and confusing bill"}
        return {
            "place_id": "place:" + location["query"],
            "title": location["title"] if location.get("select_first") else location["query"],
            "address": location["address"].split("|")[0],
            "link": "https://maps.example/place",
            "review_rating": self.rating, "review_count": self.count,
            "user_reviews": [new_review, old_review] if self.new else [old_review],
        }

    def __call__(self, operation, params, cfg, api_key):
        assert operation == "publicSearch" and api_key == ""
        self.calls.append((operation, dict(params)))
        if self.blocked:
            raise pr.ReviewAccessBlocked("模拟验证码")
        if self.fail:
            raise pr.ReviewCollectionError("模拟公开网页失败")
        location = self.location(params["textQuery"])
        return {"places": [pr._engine_place(self.row(location))]}


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("✅", message)


def main():
    first_api = FakePublicMaps(BASE_CFG)
    first = pr.collect(SOURCES, deepcopy(BASE_CFG), {}, fetcher=first_api, write=False, now=DAY1)
    check(len(first["items"]) == 26 and len(first["locations"]) == 32, "26 个实体、32 个具体院区全部保留")
    check(all(params["searchArea"] != params["textQuery"] for _, params in first_api.calls), "地理编码使用城市／地区而非整段医院检索词")
    check(len(next(item for item in first["items"] if item["entity"] == "Bangkok Hospital Group")["locations"]) == 4, "Bangkok Hospital Group 覆盖曼谷 4 个医院实体")
    check(sum(item["mode"] == "group_only" for item in first["items"]) == 3, "集团／品牌不生成虚构评分")
    check(first["provider"] == "google_maps_public_web_opensource" and first["baseline"] and not first["is_demo"], "公开网页真实基线明确标注")
    check(all(item["ratingDelta"] is None for item in first["items"]), "首次基线没有虚假的日变化")
    check(all("author" not in str(review).lower() and "must-not-be-stored" not in str(review) for review in first["reviews"]), "不保存作者身份、头像或个人主页")
    check(all(review["publishedAt"] is None and review["relativeDate"] for review in first["reviews"]), "公开页相对时间不伪造成精确日期")
    check(first["engine"]["commit"] == BASE_CFG["settings"]["engine_commit"], "开源引擎固定版本写入来源元数据")
    legacy = {
        "id": "legacy:1", "reviewId": "serp-old", "locationKey": first["reviews"][0]["locationKey"],
        "publishedAt": "2026-12-02T08:00:00Z", "text": first["reviews"][0]["text"],
        "firstSeenAt": "2026-12-01T00:00:00+00:00",
    }
    migrated = pr.merge_reviews([deepcopy(first["reviews"][0])], [legacy], DAY2, BASE_CFG["settings"])
    check(len(migrated) == 1 and migrated[0]["reviewId"] == "serp-old", "旧评论迁移到公开网页时按长正文去重")
    check(migrated[0]["publishedAt"] == legacy["publishedAt"], "迁移时保留已有的真实精确日期")

    second_api = FakePublicMaps(BASE_CFG, rating=4.3, count=101, new=True)
    second = pr.collect(SOURCES, deepcopy(BASE_CFG), first, fetcher=second_api, write=False, now=DAY2)
    check(len(second_api.calls) == 32, "缓存到期后每院区只执行一次公开查询")
    bumrungrad = next(item for item in second["items"] if item["entity"] == "Bumrungrad International Hospital")
    check(bumrungrad["rating"] == 4.3 and bumrungrad["ratingDelta"] == 0.1, "评分变化计算正确")
    check(bumrungrad["reviewCountDelta"] == 1 and bumrungrad["newReviewCount"] == 1, "评论数变化与新增评论计算正确")
    check(bumrungrad["lowRatingNewCount"] == 1, "新增低星评论可识别")
    entity_reviews = [r for r in second["reviews"] if r["entity"] == bumrungrad["entity"]]
    check(len(entity_reviews) == 2 and sum(bool(r["isNew"]) for r in entity_reviews) == 1, "无评论 ID 时按院区与正文去重")

    third = pr.collect(SOURCES, deepcopy(BASE_CFG), second, fetcher=FakePublicMaps(BASE_CFG, rating=4.4, count=102, new=True), write=False, now=DAY2.replace(hour=3))
    same_day = next(item for item in third["items"] if item["entity"] == "Bumrungrad International Hospital")
    check(same_day["ratingDelta"] == 0.2 and same_day["reviewCountDelta"] == 2, "同日重试仍对比前一日期快照")

    try:
        pr.collect(SOURCES, deepcopy(BASE_CFG), first, fetcher=FakePublicMaps(BASE_CFG, fail=True), write=False, now=DAY2)
    except pr.ReviewCollectionError as exc:
        check("保留旧文件" in str(exc), "全部刷新失败时终止，不覆盖旧数据")
    else:
        raise AssertionError("全部失败必须抛出异常")

    blocked_api = FakePublicMaps(BASE_CFG, blocked=True)
    try:
        pr.collect(SOURCES, deepcopy(BASE_CFG), first, fetcher=blocked_api, write=False, now=DAY2)
    except pr.ReviewCollectionError as exc:
        check("停止后续请求" in str(exc) and len(blocked_api.calls) == 1, "验证码或限流出现时立即停止，不绕过")
    else:
        raise AssertionError("访问受限必须终止")

    cache_cfg = deepcopy(BASE_CFG)
    cache_cfg["settings"]["refresh_interval_hours"] = 48
    cache_api = FakePublicMaps(cache_cfg)
    cached = pr.collect(SOURCES, cache_cfg, first, fetcher=cache_api, write=False, now=DAY1 + timedelta(hours=24))
    check(not cache_api.calls and cached["refresh"]["cached"] == 32, "48 小时内复用缓存，不重复请求公开页面")
    check(all(loc["status"] == "cached" for loc in cached["locations"]), "缓存地点明确标注，不冒充新采集")

    translated_cfg = deepcopy(BASE_CFG)
    translated_cfg["settings"]["translate_reviews"] = True
    translated = pr.collect(SOURCES, translated_cfg, {}, fetcher=FakePublicMaps(translated_cfg), translator=lambda texts: ["中文：" + text for text in texts], write=False, now=DAY1)
    check(all(review["textZh"].startswith("中文：") for review in translated["reviews"]), "新评论可批量生成中文翻译")

    singapore = next(loc for target in BASE_CFG["targets"] for loc in target.get("locations", []) if loc["name"] == "Singapore General Hospital")
    duplicate = {"places": [pr._engine_place({
        "place_id": "first", "title": "Singapore General Hospital", "address": "Outram Road, Singapore",
        "review_rating": 4.1, "review_count": 1234,
    }), pr._engine_place({
        "place_id": "second", "title": "Singapore General Hospital", "address": "Outram Road, Singapore",
    })]}
    selected = pr.fetch_public_location("Singapore General Hospital", singapore, {}, BASE_CFG, lambda op, params, cfg, key: duplicate)
    check(selected["place_id"] == "first" and selected["rating"] == 4.1, "同名候选按配置选择第一个并保留真实评分")

    apollo = next(loc for target in BASE_CFG["targets"] for loc in target.get("locations", []) if loc["name"] == "Apollo Hospitals（Greams Road, Chennai）")
    calls = []
    def fallback(operation, params, cfg, key):
        calls.append(params["textQuery"])
        if len(calls) == 1:
            raise pr.ReviewCollectionError("模拟首次查询失败")
        return {"places": [pr._engine_place({
            "place_id": "apollo-chennai", "title": "Apollo Hospitals", "address": "Greams Road, Chennai, India",
            "review_rating": 4.6, "review_count": 2000,
        })]}
    recovered = pr.fetch_public_location("Apollo Hospitals", apollo, {}, BASE_CFG, fallback)
    check(len(calls) == 2 and recovered["place_id"] == "apollo-chennai", "普通查询失败后使用备用查询恢复")
    print("\n患者口碑公开网页离线测试全部通过。")


if __name__ == "__main__":
    main()
