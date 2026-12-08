"""患者口碑离线测试：不访问网络、不写正式数据。"""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import patient_reviews as pr

SOURCES = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
BASE_CFG = yaml.safe_load((ROOT / "config" / "review_targets.yaml").read_text(encoding="utf-8"))
BASE_CFG["settings"].update({"request_delay_seconds": 0, "translate_reviews": False})
DAY1 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
DAY2 = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)


class FakeSerpApi:
    def __init__(self, cfg, rating=4.2, count=100, new=False, fail=False, edited=False):
        self.cfg = cfg
        self.rating = rating
        self.count = count
        self.new = new
        self.fail = fail
        self.edited = edited
        self.calls = []

    def __call__(self, params, cfg, api_key):
        assert api_key == "offline-test-key"
        self.calls.append(dict(params))
        if self.fail and params["engine"] == "google_maps_reviews":
            raise pr.ReviewCollectionError("模拟评论接口失败")
        if params["engine"] == "google_maps":
            location = next(
                loc for target in self.cfg["targets"] for loc in target.get("locations", [])
                if loc["query"] == params["q"] or params["q"] in (loc.get("fallback_queries") or [])
            )
            title = location["title"] if location.get("select_first") else location["query"]
            return {"place_results": {
                "title": title,
                "address": location["address"].split("|")[0],
                "data_id": "data:" + location["query"],
                "place_id": "place:" + location["query"],
                "link": "https://maps.example/place",
                "rating": self.rating,
                "reviews": self.count,
            }}
        assert params["engine"] == "google_maps_reviews"
        query = params["data_id"].removeprefix("data:")
        location = next(loc for target in self.cfg["targets"] for loc in target.get("locations", []) if loc["query"] == query)
        old_review = {
            "review_id": "old-1", "rating": 2 if self.edited else 4, "iso_date": "2026-12-02T08:00:00Z",
            "snippet": "Rude staff and long wait after billing correction" if self.edited else "Friendly staff and clean room",
            "iso_date_of_last_edit": "2026-12-04T07:00:00Z" if self.edited else None,
            "link": "https://maps.example/review/old-1",
        }
        new_review = {
            "review_id": "new-1", "rating": 1, "iso_date": "2026-12-04T08:00:00Z",
            "snippet": "Long wait and confusing bill", "link": "https://maps.example/review/new-1",
        }
        return {
            "place_info": {
                "title": location["title"] if location.get("select_first") else location["query"],
                "address": location["address"].split("|")[0],
                "rating": self.rating, "reviews": self.count,
            },
            "search_metadata": {"google_maps_reviews_url": "https://maps.example/reviews"},
            "reviews": [new_review, old_review] if self.new else [old_review],
        }


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("✅", message)


def main():
    cfg = deepcopy(BASE_CFG)
    first_api = FakeSerpApi(cfg)
    first = pr.collect(SOURCES, cfg, {}, "offline-test-key", first_api, write=False, now=DAY1)
    check(len(first["items"]) == 26, "26 个现有实体全部保留")
    check(len(first["locations"]) == 32, "32 个具体院区完成地点与评论采集")
    bangkok = next(item for item in first["items"] if item["entity"] == "Bangkok Hospital Group")
    check(len(bangkok["locations"]) == 4, "Bangkok Hospital Group 覆盖曼谷 4 个医院实体")
    check(sum(item["mode"] == "group_only" for item in first["items"]) == 3, "3 个集团／品牌不生成虚构评分")
    check(first["baseline"] and first["status"] == "ok" and not first["is_demo"], "首次运行明确为真实基线，不是演示数据")
    check(all(item["ratingDelta"] is None for item in first["items"]), "首次基线没有虚假的日变化")
    check(all("author" not in review and "user" not in review for review in first["reviews"]), "不保存作者身份、头像或个人主页")

    cfg2 = deepcopy(BASE_CFG)
    second_api = FakeSerpApi(cfg2, rating=4.3, count=101, new=True)
    second = pr.collect(SOURCES, cfg2, first, "offline-test-key", second_api, write=False, now=DAY2)
    check(not any(call["engine"] == "google_maps" for call in second_api.calls), "次日复用已核验 data_id，不重复搜索地点")
    bumrungrad = next(item for item in second["items"] if item["entity"] == "Bumrungrad International Hospital")
    check(bumrungrad["rating"] == 4.3 and bumrungrad["ratingDelta"] == 0.1, "评分日变化计算正确")
    check(bumrungrad["reviewCountDelta"] == 1 and bumrungrad["newReviewCount"] == 1, "评论数变化与新增评论计算正确")
    check(bumrungrad["lowRatingNewCount"] == 1, "新增低星评论可识别")
    entity_reviews = [r for r in second["reviews"] if r["entity"] == bumrungrad["entity"]]
    check(len(entity_reviews) == 2 and sum(bool(r["isNew"]) for r in entity_reviews) == 1, "评论按 ID 去重，旧评论不重复标记新增")
    check(any(r["sentiment"] == "negative" and "等候时间" in r["themes"] and "费用与账单" in r["themes"] for r in entity_reviews), "低星与主题标签生成正确")

    third_api = FakeSerpApi(cfg2, rating=4.4, count=102, new=True)
    third = pr.collect(SOURCES, cfg2, second, "offline-test-key", third_api, write=False, now=DAY2.replace(hour=3))
    same_day = next(item for item in third["items"] if item["entity"] == "Bumrungrad International Hospital")
    check(same_day["ratingDelta"] == 0.2 and same_day["reviewCountDelta"] == 2, "同日重复运行仍对比前一日期快照")

    edited_cfg = deepcopy(BASE_CFG)
    edited = pr.collect(
        SOURCES, edited_cfg, first, "offline-test-key",
        FakeSerpApi(edited_cfg, edited=True), write=False, now=DAY2,
    )
    edited_review = next(
        review for review in edited["reviews"]
        if review["entity"] == "Bumrungrad International Hospital" and review["reviewId"] == "old-1"
    )
    check(
        edited_review["isUpdated"] and not edited_review["isNew"]
        and edited_review["lastEditedAt"] == "2026-12-04T07:00:00Z",
        "评论正文或星级编辑会标记内容更新，不误记为新增",
    )

    failing = FakeSerpApi(cfg2, fail=True)
    try:
        pr.collect(SOURCES, cfg2, first, "offline-test-key", failing, write=False, now=DAY2)
    except pr.ReviewCollectionError as exc:
        check("保留旧文件" in str(exc), "全部院区失败时终止且不覆盖旧数据")
    else:
        raise AssertionError("全部失败必须抛出异常")

    translated_cfg = deepcopy(BASE_CFG)
    translated_cfg["settings"]["translate_reviews"] = True
    translated = pr.collect(
        SOURCES, translated_cfg, {}, "offline-test-key", FakeSerpApi(translated_cfg),
        translator=lambda texts: ["中文：" + text for text in texts], write=False, now=DAY1,
    )
    check(all(review["textZh"].startswith("中文：") for review in translated["reviews"]), "新评论可批量生成中文翻译")
    retranslated_cfg = deepcopy(BASE_CFG)
    retranslated_cfg["settings"]["translate_reviews"] = True
    retranslated = pr.collect(
        SOURCES, retranslated_cfg, translated, "offline-test-key",
        FakeSerpApi(retranslated_cfg, edited=True),
        translator=lambda texts: ["修订中文：" + text for text in texts], write=False, now=DAY2,
    )
    edited_translation = next(
        review for review in retranslated["reviews"]
        if review["entity"] == "Bumrungrad International Hospital" and review["reviewId"] == "old-1"
    )
    check(edited_translation["textZh"].startswith("修订中文：Rude staff"), "评论编辑后清除旧译文并重新翻译")

    singapore = next(
        loc for target in BASE_CFG["targets"] for loc in target.get("locations", [])
        if loc["name"] == "Singapore General Hospital"
    )
    duplicate_candidates = {
        "place_results": {
            "title": "Singapore General Hospital", "address": "Outram Road, Singapore",
            "data_id": "first-candidate", "rating": 4.1, "reviews": 1234,
        },
        "local_results": [{
            "title": "Singapore General Hospital", "address": "Outram Road, Singapore",
            "data_id": "second-candidate",
        }],
    }
    selected = pr.resolve_location(
        "Singapore General Hospital", singapore, {}, BASE_CFG, "offline-test-key",
        lambda params, cfg, key: duplicate_candidates,
    )
    check(selected["data_id"] == "first-candidate", "同名候选按完整名称选择第一个结果")
    check(selected["rating"] == 4.1 and selected["reviews"] == 1234, "保留搜索候选的真实评分和评论数用于兜底")

    apollo = next(
        loc for target in BASE_CFG["targets"] for loc in target.get("locations", [])
        if loc["name"] == "Apollo Hospitals（Greams Road, Chennai）"
    )
    fallback_calls = []

    def fallback_fetcher(params, cfg, key):
        fallback_calls.append(params["q"])
        if len(fallback_calls) == 1:
            raise pr.ReviewCollectionError("模拟首次地图查询失败")
        return {"place_results": {
            "title": "Apollo Hospitals", "address": "Greams Road, Chennai, India",
            "data_id": "apollo-chennai", "rating": 4.6, "reviews": 2000,
        }}

    recovered = pr.resolve_location(
        "Apollo Hospitals", apollo, {}, BASE_CFG, "offline-test-key", fallback_fetcher,
    )
    check(len(fallback_calls) == 2 and recovered["data_id"] == "apollo-chennai", "Apollo Chennai 首次失败后使用备用查询恢复")
    print("\n患者口碑离线测试全部通过。")


if __name__ == "__main__":
    main()
