"""
仓库自检:导入所有模块、校验关键签名、校验配置完整性。
放 src/selfcheck.py,单独跑一个 workflow,或本地 python src/selfcheck.py。
不调任何外部 API,几秒出结果。一次性暴露文件版本不同步问题。
"""
import sys, importlib, inspect
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

ROOT = Path(__file__).resolve().parent.parent
ok = True

def check(name, cond, detail=""):
    global ok
    print(f"  {'✅' if cond else '❌'} {name}" + (f"  {detail}" if detail and not cond else ""))
    if not cond: ok = False

print("=" * 56); print("1. 模块导入"); print("=" * 56)
mods = ["firecrawl_client","normalize","llm","filter","enrich",
        "pipeline","probe_fetch","probe_pipeline","probe_feishu","search_heat","patient_reviews"]
loaded = {}
for m in mods:
    try:
        loaded[m] = importlib.import_module(m)
        check(m, True)
    except Exception as e:
        check(m, False, f"{type(e).__name__}: {e}")

try:
    from sinks import feishu, site
    check("sinks.feishu / sinks.site", True)
except Exception as e:
    check("sinks", False, f"{type(e).__name__}: {e}")

print("=" * 56); print("2. 关键函数签名(版本同步检查)"); print("=" * 56)
if "normalize" in loaded:
    sig = str(inspect.signature(loaded["normalize"].AliasIndex.build))
    check("AliasIndex.build 支持 core_keywords(弱别名)",
          "core_keywords" in sig, f"实际: {sig}")

print("=" * 56); print("3. 配置完整性"); print("=" * 56)
import yaml
S = yaml.safe_load((ROOT/"config"/"sources.yaml").read_text(encoding="utf-8"))
F = yaml.safe_load((ROOT/"config"/"filters.yaml").read_text(encoding="utf-8"))
H = yaml.safe_load((ROOT/"config"/"search_heat.yaml").read_text(encoding="utf-8"))
R = yaml.safe_load((ROOT/"config"/"review_targets.yaml").read_text(encoding="utf-8"))
check("sources: 26 实体", len(S["entities"])==26, f"实际 {len(S['entities'])}")
check("热度: 查询词与 26 实体一一对应",
      set(H["queries"]) == {e["name"] for e in S["entities"]})
check("热度: 共同锚点有效", H["anchor_entity"] in H["queries"])
check("热度: 每批最多 4 家机构 + 锚点", 1 <= H["batch_size"] <= 4)
check("sources: boards 板块", "boards" in S and len(S["boards"])==10)
check("sources: 有弱别名(Fortis/Apollo/Pantai)",
      any(e.get("weak_aliases") for e in S["entities"]))
check("filters: 11 事件类型", len(F["event_types"])==11)
check("filters: 域名黑名单", len(F.get("blocked_domains",[]))>0)
check("filters: 行业动态通道", F.get("industry_channel",{}).get("enabled"))
check("filters: 地区门槛", "scope_regions" in F.get("industry_channel",{}))

entities = {e["name"] for e in S["entities"]}
targets = R.get("targets", [])
target_names = [t.get("entity") for t in targets]
locations = [loc for t in targets for loc in t.get("locations", [])]
check("口碑: 目标与 26 实体一一对应",
      len(target_names) == len(set(target_names)) and set(target_names) == entities)
check("口碑: 32 个具体院区", len(locations) == 32, f"实际 {len(locations)}")
check("口碑: 3 个集团／品牌不生成评分",
      sum(t.get("mode") == "group_only" for t in targets) == 3)
check("口碑: 每个具体院区均有查询词和双重校验词",
      all(loc.get("query") and loc.get("title") and loc.get("address") for loc in locations))
check("口碑: 集团模式不包含院区",
      all(not t.get("locations") for t in targets if t.get("mode") == "group_only"))
bangkok = next(t for t in targets if t.get("entity") == "Bangkok Hospital Group")
check("口碑: Bangkok Hospital Group 覆盖曼谷 4 个医院实体",
      len(bangkok.get("locations", [])) == 4
      and all(loc.get("address") == "bangkok" for loc in bangkok["locations"]))
check("口碑: 首候选模式必须指定完整候选名称",
      all(loc.get("title") and loc["title"].strip() == loc["title"] for loc in locations if loc.get("select_first")))
workflow = (ROOT/".github"/"workflows"/"daily.yml").read_text(encoding="utf-8")
check("每日任务: 主任务与两次重试均启用口碑采集",
      workflow.count('REVIEWS_REQUIRED: "1"') == 3)

print("=" * 56); print("4. 模板"); print("=" * 56)
for f in ["style.css","app.js"]:
    p = ROOT/"templates"/f
    check(f"templates/{f}", p.exists() and p.stat().st_size>0)

print()
print("=" * 56)
print("✅ 全部通过 —— 文件版本同步,可以跑真实流水线" if ok else "❌ 有问题 —— 见上面 ❌ 项,补齐对应文件")
print("=" * 56)
sys.exit(0 if ok else 1)
