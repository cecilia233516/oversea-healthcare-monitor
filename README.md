# 海外医疗集团动态监测 · 二代

沿用一代的每日抓取、筛选、中文富化、飞书写入与 GitHub Pages 部署流程，新增：

- 按国家／集团切换的每日要点总结，并可联动筛选事件。
- 全部监测机构的每日搜索热度榜。仓库内当前 `data/search-heat.json` 仍明确为演示数据；配置 `SERPAPI_API_KEY` 后，每日任务会采集真实 Google Trends 数据并自动替换该文件。
- 结构化新闻事件表：日期、事件类型、集团、事件要点、分析判断、来源与原文链接。
- 患者口碑：监测具体院区的 Google Maps 评分、评论数变化、新收录评论与低星评论；支持筛选、中文翻译和 CSV 导出。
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
(root / 'index.html').write_bytes((root / 'site/index.html').read_bytes())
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

工作流仍为 UTC 01:00（北京时间 09:00）每日执行，也支持手动触发。成功顺序为：真实热度采集 → 患者口碑采集 → 新闻抓取与富化 → 页面生成 → 提交数据 → 部署 `gh-pages`。保存预览版本不等于推送 GitHub 或发布公网。

单独采集真实热度：

```bash
SERPAPI_API_KEY="你的密钥" python src/search_heat.py
```

无密钥运行测试不会访问网络，也不会修改正式数据：

```bash
python src/test_search_heat.py
```

## 患者评分与评论

### 数据来源与监测范围

- 来源：Google Maps，通过 SerpApi 的 Google Maps 与 Google Maps Reviews 接口获取具体院区的公开评分、评论总数和公开评论；项目不直接抓取 Google 页面，也不绕过验证码、登录或访问限制。
- `config/review_targets.yaml` 与 `config/sources.yaml` 的 26 个监测实体一一对应。目前配置 32 个具体院区；IHH Healthcare、Parkway Pantai、BDMS 三个集团／品牌没有单一地图点位，标记为 `group_only`，不生成虚构评分。
- Bangkok Hospital Group 覆盖官网列出的曼谷 4 个医院实体：Bangkok Hospital Headquarter、Bangkok Heart Hospital、Bangkok Cancer Hospital、Bangkok International Hospital（Brain x Bone）；不混入芭提雅等异地院区。
- 多院区实体的汇总评分按有评分院区的评论数加权，页面明确标注“非集团官方评分”。患者评分不等于医疗质量、临床疗效或官方评级。
- 首次采集会要求地点名称与地址校验词唯一匹配，并缓存已核验的 `data_id`。后续复用缓存；修改查询词或校验词后会重新核验。经人工确认的少数同名或改名院区可设置 `select_first: true`，但仍要求完整候选名称一致；其他地点无法唯一匹配时标记异常，不猜测医院。
- Apollo Chennai 等偶发接口失败可通过 `fallback_queries` 使用备用查询词。评论页缺少评分时，使用同一已核验搜索候选返回的真实评分与评论数兜底；两者都缺失时仍显示“—”，不编造数值。
- 正式使用前应根据首次运行结果核对 32 个院区的名称和地址；若发生错配或漏配，修改对应 `query`、`title`、`address`，必要时用 `|` 添加地址别名。

### 启用每日采集

`.github/workflows/daily.yml` 的主任务和两次重试均已设置：

```yaml
REVIEWS_REQUIRED: "1"
SERPAPI_API_KEY: ${{ secrets.SERPAPI_API_KEY }}
DASHSCOPE_API_KEY: ${{ secrets.DASHSCOPE_API_KEY }}
```

- 患者评分与评论复用现有 `SERPAPI_API_KEY`，不需要另加 Secret；它与 Google Trends 使用同一个密钥，但消耗不同接口的搜索额度。
- 只有明确设置 `REVIEWS_REQUIRED=1` 或 `REVIEWS_ENABLED=1` 才会采集，避免仅配置 Trends 密钥就意外消耗评论接口额度。
- 评论中文翻译复用 `DASHSCOPE_API_KEY`。只发送公开评论正文，不发送作者信息；不需要翻译时可在 `config/review_targets.yaml` 设置 `translate_reviews: false`。
- 数据写入 `data/patient-reviews.json`，由现有每日提交和页面生成流程一并发布。密钥只用于服务端采集，不进入 HTML、JSON 或 Git 历史。

单独采集：

```bash
SERPAPI_API_KEY="你的密钥" DASHSCOPE_API_KEY="你的密钥" python src/patient_reviews.py
```

### 首次基线、变化与评论口径

- 首次运行按 `initial_pages` 建立有限的近期评论基线；此时不计算虚假的日变化。“新收录”表示本项目首次看到，不一定表示评论恰好在当天发表。
- 后续运行按 `newestFirst` 获取最新评论，遇到已知评论后停止翻页；评分和评论数变化对比当前日期之前的最近快照，同一天重复运行不会误用当日较早快照。
- 评论按“院区 + review_id”去重，保存首次发现、最近发现和编辑状态。正文或星级变化会标记“内容有更新”，并重新翻译正文。
- 4–5 星归为正面，1–2 星归为负面，3 星或无评分归为中性；等候时间、服务态度、费用与账单等主题由明确关键词规则生成。
- 默认保留 120 天评分快照、180 天评论，最多保存 2500 条评论；可在配置中调整。
- 默认首次每个院区最多请求 2 页评论，日常遇到已知评论即停，达到每日翻页上限时会明确标记可能未完整收录。首次 32 个院区最多产生 32 次地点查询和 64 次评论页请求；备用查询只在主查询失败时追加，应据此评估 SerpApi 额度。

### 隐私、条款与失败策略

- 不保存或展示评论作者姓名、头像、个人主页等身份字段；页面统一显示“Google 用户（已脱敏）”。
- 使用、保存和公开展示前，需自行确认 SerpApi 与数据来源平台的条款允许相应方式，并遵守适用的隐私与数据保护要求。
- 单个院区失败时保留旧值并标记 `stale`；部分成功时页面显示“真实数据 · 部分失败”。全部院区失败、缺少密钥或地点无法核验时，不会用演示评分或评论覆盖正式数据。
- 没有正式数据文件时，页面保持“尚未有真实患者口碑数据”，统计值显示“—”，不会填充演示数据。

完全离线的采集、去重、评分变化、评论编辑与翻译测试：

```bash
python src/test_patient_reviews.py
python src/selfcheck.py
```
