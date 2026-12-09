# 海外医疗集团动态监测 · 二代

纯静态监测页，包含海外医疗新闻、跨境就医平台、Google Trends 相对搜索热度和具体院区患者口碑。新闻主流程仍沿用 Firecrawl、阿里云百炼和可选飞书写入；本版移除了跨境平台、搜索热度和患者口碑对 **SerpApi** 的依赖。

## 数据源与费用边界

| 板块 | 当前采集方式 | 密钥 | 更新与失败策略 |
|---|---|---|---|
| 跨境平台公开动态 | Google News RSS、标准 RSS/XML | 不需要 | 每日尝试；来源失败保留对应平台旧公开资料 |
| 搜索热度 | Google Trends 网页公开端点，项目内直接实现协议解析 | 不需要 | 7 个低频批次、429/网络错误退避；失败保留上一期真实指数 |
| 患者口碑 | Google 官方 Places API (New)，Text Search + Place Details | `GOOGLE_PLACES_API_KEY` | 每日任务运行，院区按约 48 小时间隔轮换；失败保留旧真实评分和评论 |
| 海外投放、线索、活跃用户 | 原有演示 JSON | 不适用 | **仍是演示数据，不会由上述采集器变成真实经营指标** |

Trends 公开端点不是 Google 官方 API，没有稳定性或额度承诺，GitHub Actions 等云端 IP 可能遇到 429。本项目不绕过限流，也不把旧数据伪装成新数据。Places API 需要 Google Cloud 项目启用 Places API (New) 和结算；免费额度按 SKU、字段和账期计算，应在 Google Cloud 控制台设置用量配额与预算提醒。免费额度不是超额自动停用的保证。

## 跨境平台公开动态

配置在 `config/cross_border.yaml`，采集器为 `src/cross_border.py`。每个平台使用精确平台名和产品关键词查询 RSS，自动条目保留标题、发布日期、出版方、摘要和链接。

- 自动条目与人工核验资料合并，按 URL 和标题去重。
- RSS 标题不会自动把“规划／试点”升级为“已上线”，不会改写核心功能矩阵。
- 采集器不修改 `demo` 字段；投放、线索和活跃用户继续明确标注为演示。
- Google News 的跳转链接会如实保留；出版方名称来自 RSS `source`，使用前应打开链接复核完整报道。
- 全部来源失败时不推进 `meta.asOf`，页面显示“更新失败保留旧值”。

单独运行：

```bash
python src/cross_border.py
```

## 搜索热度

配置在 `config/search_heat.yaml`，采集器为 `src/search_heat.py`，无第三方 Python 包依赖。

- 默认全球、网页搜索、`today 1-m`，可用 `HEAT_GEO`、`HEAT_DATE_RANGE` 覆盖。
- 每批 4 家机构加 1 个共同锚点，按锚点完整窗口均值校准为 100；数值不是实际搜索次数，也可能超过 100。
- 剔除不完整数据日，历史写入 `data/search-heat-history.json`。
- 默认批次间隔 8 秒，429/网络失败最多尝试 3 次并递增退避；不并发轰击接口。
- 任一批次最终失败，旧 `items`、日期和历史保持不变，仅记录 `collection_status=failed`、`last_attempt_at` 和不含凭据的错误摘要。

```bash
HEAT_REQUIRED=1 python -c 'import sys; sys.path.insert(0,"src"); import search_heat; search_heat.main()'
# 或直接运行
python src/search_heat.py
```

## 患者口碑：Places API (New)

配置在 `config/review_targets.yaml`，目前对应 26 个实体和 32 个具体院区。集团或品牌没有单一地点时保持 `group_only`，不生成虚构评分。

### 一次性配置

1. 在 Google Cloud 启用 **Places API (New)** 和结算，创建受限 API Key。
2. 在 GitHub 仓库 **Settings → Secrets and variables → Actions** 新增 `GOOGLE_PLACES_API_KEY`。
3. 确保 `.github/workflows/daily.yml` 的主任务及重试任务包含：

```yaml
CROSS_BORDER_ENABLED: "1"
HEAT_REQUIRED: "1"
REVIEWS_REQUIRED: "1"
GOOGLE_PLACES_API_KEY: ${{ secrets.GOOGLE_PLACES_API_KEY }}
```

4. 不再需要在 Actions 注入 `SERPAPI_API_KEY`。`DASHSCOPE_API_KEY` 仅用于可选评论翻译和原新闻富化。

密钥只用于服务端请求头，不进入 HTML、JSON、日志摘要或 Git 历史。

### 请求量与缓存

- 首次或查询配置变化时，Text Search 按名称和地址核验候选并缓存 `place_id`。
- 后续每个院区一次 Place Details，字段掩码只包含地点、评分、评论数和公开评论正文等必要字段，不请求作者信息。
- 默认 `refresh_interval_hours: 48`。每日工作流仍运行，但缓存有效院区不重复请求；页面显示“缓存有效”和原采集日期。
- 同日重试复用已提交缓存；评分变化始终对比当前日期之前的最近快照。
- Place Details 返回的评论数量有限，项目不分页绕过限制。旧 SerpApi 评论迁移时按院区、发布日期和正文去重。

### 隐私与失败策略

- 不保存或展示评论作者姓名、头像、个人主页等身份字段。
- 单院区失败保留旧值并标为 `stale`；全部失败、密钥缺失或地点无法核验时不生成演示评分。
- 评论翻译只发送公开正文，不发送作者信息；未配置翻译密钥时保留原文并明确标注。
- 使用、保存和公开展示前，应核对 Google Maps Platform 最新条款、配额、归因和隐私要求。

```bash
# 仅从本机环境读取密钥，不要把密钥写进命令历史或仓库
python src/patient_reviews.py
```

## 本地构建与离线测试

```bash
python src/test_search_heat.py
python src/test_patient_reviews.py
python src/test_cross_border.py
python src/selfcheck.py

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

完整每日任务仍通过 `python src/run.py` 运行。公开页面只包含可公开聚合数据，不包含 API 密钥、用户级数据、联系方式或病历。
