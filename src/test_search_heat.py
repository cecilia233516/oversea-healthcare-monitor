"""search_heat 的离线契约测试；不访问外部 API，也不写正式数据文件。"""

from datetime import datetime, timezone

import search_heat


def response_for(queries, offset=0):
    dates = [1770000000, 1770086400, 1770172800]
    timeline = []
    for index, timestamp in enumerate(dates):
        values = []
        for query_index, query in enumerate(queries):
            # 锚点均值为 20；其他机构使用可预测的非零值。
            raw = 20 if query_index == 0 else (query_index + offset + index + 1) * 5
            values.append({"query": query, "query_index": query_index, "extracted_value": raw})
        timeline.append({
            "timestamp": timestamp,
            "partial_data": index == 2,
            "values": values,
        })
    return {
        "search_metadata": {"id": f"test-{offset}"},
        "interest_over_time": {"timeline_data": timeline},
    }


def main():
    sources = {"entities": [
        {"name": "Anchor"},
        {"name": "Alpha"},
        {"name": "Beta"},
        {"name": "Gamma"},
        {"name": "Delta"},
        {"name": "Epsilon"},
    ]}
    cfg = {
        "queries": {name: name for name in ["Anchor", "Alpha", "Beta", "Gamma", "Delta", "Epsilon"]},
        "anchor_entity": "Anchor",
        "geo": "",
        "date_range": "today 1-m",
        "search_property": "",
    }
    responses = [
        (["Anchor", "Alpha", "Beta"], response_for(["Anchor", "Alpha", "Beta"])),
        (["Anchor", "Gamma", "Delta"], response_for(["Anchor", "Gamma", "Delta"], 2)),
        (["Anchor", "Epsilon"], response_for(["Anchor", "Epsilon"], 4)),
    ]
    current, history = search_heat.build_payload(
        sources, cfg, responses, fetched_at=datetime(2026, 2, 2, tzinfo=timezone.utc)
    )
    assert current["is_demo"] is False
    assert current["date"] == "2026-02-03"  # 最后一个不完整日已剔除
    assert len(current["items"]) == 6
    assert len(current["requests"]) == 3
    assert len(history["days"]) == 2
    alpha = next(item for item in current["items"] if item["entity"] == "Alpha")
    assert alpha["value"] == 75.0  # 最近完整日原始值 15 × 锚点校准 5
    assert alpha["delta"] == 25.0
    assert current["fetched_at"] == "2026-02-02T00:00:00+00:00"
    assert all("api_key" not in str(request).lower() for request in current["requests"])

    # 锚点全零必须失败，禁止生成貌似真实的排行榜。
    bad = response_for(["Anchor", "Alpha"])
    for point in bad["interest_over_time"]["timeline_data"]:
        point["values"][0]["extracted_value"] = 0
    try:
        search_heat.build_payload(
            {"entities": [{"name": "Anchor"}, {"name": "Alpha"}]},
            {**cfg, "queries": {"Anchor": "Anchor", "Alpha": "Alpha"}},
            [(["Anchor", "Alpha"], bad)],
        )
    except search_heat.HeatCollectionError:
        pass
    else:
        raise AssertionError("锚点全零未被拒绝")

    print("search_heat 离线测试通过：校准、历史、日环比、partial 数据与失败策略均符合预期")


if __name__ == "__main__":
    main()
