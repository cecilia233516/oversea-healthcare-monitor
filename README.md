# 海外医疗集团动态监测 · 二代

沿用一代的每日抓取、筛选、中文富化、飞书写入与 GitHub Pages 部署流程，新增：

- 按国家／集团切换的每日要点总结，并可联动筛选事件。
- 全部监测机构的每日搜索热度榜。仓库内当前 `data/search-heat.json` 仍明确为演示数据；配置 `SERPAPI_API_KEY` 后，每日任务会采集真实 Google Trends 数据并自动替换该文件。
- 结构化新闻事件表：日期、事件类型、集团、事件要点、分析判断、来源与原文链接。
- 今日／近3天／近7天、国家、集团、类型与关键词筛选，以及当前结果 CSV 导出。
- 桌面与移动端自适应布局。

## 本地生成

```bash
python - <<'PY'
import json, yaml
from pathlib import Path
from src.sinks import site
root = Path('.')
items = json.loads((root / 'data/articles.json').read_text(encoding='utf-8'))
sources = yaml.safe_load((root / 'config/sources.yaml').read_text(encoding='utf-8'))
site.write(items, sources, root / 'site/index.html')
site.write(items, sources, root / 'index.html')
PY
```

每日任务仍通过 `python src/run.py` 运行；需要原有 Firecrawl、阿里云百炼和飞书密钥。

## 真实搜索热度

### 数据口径

- 来源：Google Trends，通过 [SerpApi Google Trends API](https://serpapi.com/google-trends-api) 获取 `TIMESERIES` 日序列。
- 默认范围：全球、网页搜索、`today 1-m`；可在 `config/search_heat.yaml` 修改，也可用 `HEAT_GEO`、`HEAT_DATE_RANGE` 环境变量覆盖。
- 展示对象：26 家机构的搜索词，不把集团旗下医院的指数直接相加为集团指数。
- 跨批次可比性：每批 4 家机构与共同锚点一起查询，按锚点在完整窗口内的均值校准为 100。其他机构可能超过 100；数值是相对搜索兴趣，不是实际搜索次数。
- 历史与变化：剔除供应商标记为 `partial_data` 的数据点，回填至 `data/search-heat-history.json`，`delta` 是最近完整数据日相对前一日的指数差，不是百分比。
- 全窗口原始值均为 0 的机构会标记为“搜索量较低”，不与接口失败混为一谈。

### 一次性配置

1. 在 GitHub 仓库进入 **Settings → Secrets and variables → Actions**，新增 Secret：`SERPAPI_API_KEY`。
2. 保持 `.github/workflows/daily.yml` 中 `HEAT_REQUIRED: "1"`。主任务与两次自动重试都已注入该密钥。
3. 手动运行一次“每日运行”工作流，确认 7 个 Trends 批次均成功，再检查页面是否显示“真实指数”。

密钥只存在于 GitHub Actions 服务端环境，不写入 HTML、JSON 或 Git 历史。真实模式下，密钥缺失、限流、返回缺列或锚点全零都会使任务失败，旧数据不会被伪装成新数据；页面会依据数据日期提示“真实指数 · 非当日”。

### 定时与手动运行

工作流仍为 UTC 01:00（北京时间 09:00）每日执行，也支持手动触发。成功顺序为：真实热度采集 → 新闻抓取与富化 → 页面生成 → 提交数据 → 部署 `gh-pages`。保存预览版本不等于推送 GitHub 或发布公网。

单独采集真实热度：

```bash
SERPAPI_API_KEY="你的密钥" python src/search_heat.py
```

无密钥运行测试不会访问网络，也不会修改正式数据：

```bash
python src/test_search_heat.py
```
