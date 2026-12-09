"""Places API 患者口碑离线测试：不访问网络、不消耗额度、不写正式数据。"""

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


class FakePlaces:
    def __init__(self, cfg, rating=4.2, count=100, new=False, fail=False, edited=False):
        self.cfg, self.rating, self.count = cfg, rating, count
        self.new, self.fail, self.edited, self.calls = new, fail, edited, []

    def location(self, query):
        return next(loc for target in self.cfg["targets"] for loc in target.get("locations", []) if loc["query"] == query)

    def place(self, location):
        return {
            "id": "place:" + location["query"],
            "displayName": {"text": location["title"] if location.get("select_first") else location["query"]},
            "formattedAddress": location["address"].split("|")[0],
            "googleMapsUri": "https://maps.example/place",
            "rating": self.rating, "userRatingCount": self.count,
        }

    def __call__(self, operation, params, cfg, api_key):
        assert api_key == "offline-test-key"
        self.calls.append((operation, dict(params)))
        if operation == "searchText":
            location = self.location(params["textQuery"])
            return {"places": [self.place(location)]}
        assert operation == "details"
        if self.fail:
            raise pr.ReviewCollectionError("模拟 Places Details 失败")
        location = self.location(params["place_id"].removeprefix("place:"))
        old_review = {
            "name": "places/test/reviews/old-1", "rating": 2 if self.edited else 4,
            "publishTime": "2026-12-02T08:00:00Z",
            "originalText": {"text": "Rude staff and long wait after billing correction" if self.edited else "Friendly staff and clean room"},
        }
        new_review = {
            "name": "places/test/reviews/new-1", "rating": 1, "publishTime": "2026-12-04T08:00:00Z",
            "originalText": {"text": "Long wait and confusing bill"},
        }
        return {**self.place(location), "reviews": [new_review, old_review] if self.new else [old_review]}


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("✅", message)


def main():
    first = pr.collect(SOURCES, deepcopy(BASE_CFG), {}, "offline-test-key", FakePlaces(BASE_CFG), write=False, now=DAY1)
    check(len(first["items"]) == 26 and len(first["locations"]) == 32, "26 个实体、32 个具体院区全部保留")
    check(len(next(item for item in first["items"] if item["entity"] == "Bangkok Hospital Group")["locations"]) == 4, "Bangkok Hospital Group 覆盖曼谷 4 个医院实体")
    check(sum(item["mode"] == "group_only" for item in first["items"]) == 3, "集团／品牌不生成虚构评分")
    check(first["provider"] == "google_places_api_new" and first["baseline"] and not first["is_demo"], "真实 Places 基线明确标注")
    check(all(item["ratingDelta"] is None for item in first["items"]), "首次基线没有虚假的日变化")
    check(all("author" not in review and "user" not in review for review in first["reviews"]), "不保存作者身份、头像或个人主页")
    legacy = {"id": "legacy:1", "reviewId": "serp-old", "locationKey": first["reviews"][0]["locationKey"], "publishedAt": first["reviews"][0]["publishedAt"], "text": first["reviews"][0]["text"], "firstSeenAt": "2026-12-01T00:00:00+00:00"}
    migrated = pr.merge_reviews([deepcopy(first["reviews"][0])], [legacy], DAY2, BASE_CFG["settings"])
    check(len(migrated) == 1 and migrated[0]["reviewId"] == "serp-old", "旧 SerpApi 评论迁移到 Places 时按内容去重")
    assert "X-Goog-Api-Key" not in str(first) and "offline-test-key" not in str(first)

    second_api = FakePlaces(BASE_CFG, rating=4.3, count=101, new=True)
    second = pr.collect(SOURCES, deepcopy(BASE_CFG), first, "offline-test-key", second_api, write=False, now=DAY2)
    check(not any(operation == "searchText" for operation, _ in second_api.calls), "次日复用已核验 place_id，不重复搜索地点")
    bumrungrad = next(item for item in second["items"] if item["entity"] == "Bumrungrad International Hospital")
    check(bumrungrad["rating"] == 4.3 and bumrungrad["ratingDelta"] == 0.1, "评分变化计算正确")
    check(bumrungrad["reviewCountDelta"] == 1 and bumrungrad["newReviewCount"] == 1, "评论数变化与新增评论计算正确")
    check(bumrungrad["lowRatingNewCount"] == 1, "新增低星评论可识别")
    entity_reviews = [r for r in second["reviews"] if r["entity"] == bumrungrad["entity"]]
    check(len(entity_reviews) == 2 and sum(bool(r["isNew"]) for r in entity_reviews) == 1, "评论按 ID 去重")

    third = pr.collect(SOURCES, deepcopy(BASE_CFG), second, "offline-test-key", FakePlaces(BASE_CFG, rating=4.4, count=102, new=True), write=False, now=DAY2.replace(hour=3))
    same_day = next(item for item in third["items"] if item["entity"] == "Bumrungrad International Hospital")
    check(same_day["ratingDelta"] == 0.2 and same_day["reviewCountDelta"] == 2, "同日重试仍对比前一日期快照")

    edited = pr.collect(SOURCES, deepcopy(BASE_CFG), first, "offline-test-key", FakePlaces(BASE_CFG, edited=True), write=False, now=DAY2)
    edited_review = next(r for r in edited["reviews"] if r["entity"] == "Bumrungrad International Hospital" and r["reviewId"].endswith("old-1"))
    check(edited_review["isUpdated"] and not edited_review["isNew"], "评论正文或星级编辑标记内容更新")

    try:
        pr.collect(SOURCES, deepcopy(BASE_CFG), first, "offline-test-key", FakePlaces(BASE_CFG, fail=True), write=False, now=DAY2)
    except pr.ReviewCollectionError as exc:
        check("保留旧文件" in str(exc), "全部刷新失败时终止，不覆盖旧数据")
    else:
        raise AssertionError("全部失败必须抛出异常")

    cache_cfg = deepcopy(BASE_CFG)
    cache_cfg["settings"]["refresh_interval_hours"] = 48
    cache_api = FakePlaces(cache_cfg)
    cached = pr.collect(SOURCES, cache_cfg, first, "offline-test-key", cache_api, write=False, now=DAY1 + timedelta(hours=24))
    check(not cache_api.calls and cached["refresh"]["cached"] == 32, "48 小时内复用缓存，不重复消耗 Places 请求")
    check(all(loc["status"] == "cached" for loc in cached["locations"]), "缓存地点明确标注，不冒充新采集")

    translated_cfg = deepcopy(BASE_CFG)
    translated_cfg["settings"]["translate_reviews"] = True
    translated = pr.collect(SOURCES, translated_cfg, {}, "offline-test-key", FakePlaces(translated_cfg), translator=lambda texts: ["中文：" + text for text in texts], write=False, now=DAY1)
    check(all(review["textZh"].startswith("中文：") for review in translated["reviews"]), "新评论可批量生成中文翻译")
    retranslated = pr.collect(SOURCES, translated_cfg, translated, "offline-test-key", FakePlaces(translated_cfg, edited=True), translator=lambda texts: ["修订中文：" + text for text in texts], write=False, now=DAY2)
    edited_translation = next(r for r in retranslated["reviews"] if r["entity"] == "Bumrungrad International Hospital" and r["reviewId"].endswith("old-1"))
    check(edited_translation["textZh"].startswith("修订中文：Rude staff"), "评论编辑后重新翻译")

    singapore = next(loc for target in BASE_CFG["targets"] for loc in target.get("locations", []) if loc["name"] == "Singapore General Hospital")
    duplicate = {"places": [
        {"id": "first", "displayName": {"text": "Singapore General Hospital"}, "formattedAddress": "Outram Road, Singapore", "rating": 4.1, "userRatingCount": 1234},
        {"id": "second", "displayName": {"text": "Singapore General Hospital"}, "formattedAddress": "Outram Road, Singapore"},
    ]}
    selected = pr.resolve_location("Singapore General Hospital", singapore, {}, BASE_CFG, "offline-test-key", lambda op, params, cfg, key: duplicate)
    check(selected["place_id"] == "first" and selected["rating"] == 4.1, "同名候选按配置选择第一个并保留真实评分")

    apollo = next(loc for target in BASE_CFG["targets"] for loc in target.get("locations", []) if loc["name"] == "Apollo Hospitals（Greams Road, Chennai）")
    calls = []
    def fallback(operation, params, cfg, key):
        calls.append(params["textQuery"])
        if len(calls) == 1:
            raise pr.ReviewCollectionError("模拟首次查询失败")
        return {"places": [{"id": "apollo-chennai", "displayName": {"text": "Apollo Hospitals"}, "formattedAddress": "Greams Road, Chennai, India", "rating": 4.6, "userRatingCount": 2000}]}
    recovered = pr.resolve_location("Apollo Hospitals", apollo, {}, BASE_CFG, "offline-test-key", fallback)
    check(len(calls) == 2 and recovered["place_id"] == "apollo-chennai", "首次失败后使用备用查询恢复")
    print("\n患者口碑离线测试全部通过。")


if __name__ == "__main__":
    main()
