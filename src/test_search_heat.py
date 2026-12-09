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



def test_public_protocol_and_failure_marker(tmp_path):
    class Response:
        def __init__(self, payload, status=200):
            self.status_code = status
            self.text = ")]}'\n" + __import__("json").dumps(payload)
        def raise_for_status(self):
            if self.status_code >= 400:
                raise __import__("requests").HTTPError(str(self.status_code))
    class Session:
        def __init__(self):
            self.headers = {}
            self.calls = []
        def get(self, url, params, timeout):
            self.calls.append((url, params))
            if url.endswith("/explore"):
                return Response({"widgets": [{"id": "TIMESERIES", "token": "secret-token-not-stored", "request": {"time": "today 1-m"}}]})
            return Response({"default": {"timelineData": [{"time": "1770000000", "value": [20, 40], "hasData": [True, True], "isPartial": False}]}})
    session = Session()
    original = search_heat.requests.Session
    search_heat.requests.Session = lambda: session
    try:
        payload = search_heat.fetch_batch(["Anchor", "Alpha"], {"date_range": "today 1-m", "timezone": -480, "max_attempts": 1})
    finally:
        search_heat.requests.Session = original
    point = payload["interest_over_time"]["timeline_data"][0]
    assert point["values"][1]["extracted_value"] == 40
    assert len(session.calls) == 2 and "secret-token-not-stored" not in str(payload)

    old_path = search_heat.CURRENT_PATH
    search_heat.CURRENT_PATH = tmp_path / "heat.json"
    search_heat.CURRENT_PATH.write_text('{"date":"2026-01-01","is_demo":false,"status":"ok","items":[{"entity":"A","value":1}]}', encoding="utf-8")
    try:
        marked = search_heat.mark_collection_failure(search_heat.HeatCollectionError("HTTP 429"), now=datetime(2026, 1, 2, tzinfo=timezone.utc))
    finally:
        search_heat.CURRENT_PATH = old_path
    assert marked["date"] == "2026-01-01" and marked["items"][0]["value"] == 1
    assert marked["status"] == "stale" and marked["collection_status"] == "failed"


def main():
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as directory:
        test_public_protocol_and_failure_marker(Path(directory))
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
