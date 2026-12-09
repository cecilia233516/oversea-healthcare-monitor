"""跨境 RSS 离线测试；不访问网络，不写正式数据。"""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import json, sys, yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import cross_border as cb

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)
OLD = json.loads((ROOT / "data/cross-border-platforms.json").read_text(encoding="utf-8"))
CFG = yaml.safe_load((ROOT / "config/cross_border.yaml").read_text(encoding="utf-8"))
CFG["settings"]["request_delay_seconds"] = 0
RSS = b'''<?xml version="1.0"?><rss><channel><item><title>Example App launches overseas service</title><link>https://example.com/news/1</link><pubDate>Mon, 07 Dec 2026 02:00:00 GMT</pubDate><source url="https://example.com">Example News</source><description>Public launch report.</description></item></channel></rss>'''

items = cb.parse_feed(RSS, {"id": "ant-afu"}, NOW)
assert len(items) == 1 and items[0]["type"] == "APP／产品进展" and items[0]["source"] == "Example News"
old = deepcopy(OLD)
old_features = deepcopy(old["features"])
old_demo = deepcopy(old["platforms"][0]["demo"])
result = cb.collect(old=old, cfg=CFG, fetcher=lambda url, cfg: RSS, write=False, now=NOW)
assert result["features"] == old_features, "RSS 不得自动修改核心功能状态"
assert result["platforms"][0]["demo"] == old_demo, "RSS 不得触碰演示经营指标"
assert result["meta"]["publicProvider"].startswith("Google News RSS")
assert any(n.get("collection") == "public_rss" for n in result["platforms"][0]["news"])
again = cb.collect(old=result, cfg=CFG, fetcher=lambda url, cfg: RSS, write=False, now=NOW)
assert len(again["platforms"][0]["news"]) == len(result["platforms"][0]["news"]), "RSS 条目应按 URL 去重"
print("跨境 RSS 离线测试通过：解析、去重、状态分层与演示指标隔离均符合预期")
failed = cb.collect(old=deepcopy(OLD), cfg=CFG, fetcher=lambda url, cfg: (_ for _ in ()).throw(cb.CrossBorderError("offline RSS failure")), write=False, now=NOW)
assert failed["meta"]["collectionStatus"] == "stale" and failed["meta"]["asOf"] == OLD["meta"]["asOf"], "全部 RSS 失败不得伪造资料截止日期"
print("跨境 RSS 全失败回退测试通过：保留旧资料日期")
