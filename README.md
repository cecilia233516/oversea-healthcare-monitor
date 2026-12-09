# 海外医疗集团动态监测 · 二代

纯静态监测页，包含海外医疗新闻、跨境就医平台、Google Trends 相对搜索热度和具体院区患者口碑。新闻主流程仍沿用 Firecrawl、阿里云百炼和可选飞书写入；跨境平台、搜索热度和患者口碑均不依赖 **SerpApi**，患者口碑也不需要 Google 账号、Google Cloud、Places API 或结算。

## 数据源与费用边界

| 板块 | 当前采集方式 | 密钥 | 更新与失败策略 |
|---|---|---|---|
| 跨境平台公开动态 | Google News RSS、标准 RSS/XML | 不需要 | 每日尝试；来源失败保留对应平台旧公开资料 |
| 搜索热度 | Google Trends 网页公开端点，项目内直接实现协议解析 | 不需要 | 7 个低频批次、429/网络错误退避；失败保留上一期真实指数 |
| 患者口碑 | Google Maps 公开网页 + 固定版本开源 `google-maps-scraper-kit` | 不需要 | 每院区约 48 小时轮换；访问受限立即停止；失败保留旧真实评分和评论 |
| 海外投放、线索、活跃用户 | 原有演示 JSON | 不适用 | **仍是演示数据，不会由上述采集器变成真实经营指标** |

Trends 公开端点不是 Google 官方 API，没有稳定性或额度承诺，GitHub Actions 等云端 IP 可能遇到 429。患者口碑使用的公开网页同样可能变化、缺字段或限制数据中心 IP。项目不绕过验证码、异常流量页面或限流，也不把旧数据伪装成新数据。公开网页方案不等同于官方 API 的稳定性或许可保证；使用、保存和公开展示前，应核对来源网站的最新条款、归因和隐私要求。

## 跨境平台公开动态

配置在 `config/cross_border.yaml`，采集器为 `src/cross_border.py`。每个平台使用精确平台名和产品关键词查询 RSS，自动条目保留标题、发布日期、出版方、摘要和链接。

- 自动条目与人工核验资料合并，按 URL 和标题去重。
- RSS 标题不会自动把“规划／试点”升级为“已上线”，不会改写核心功能矩阵。
- 采集器不修改 `demo` 字段；投放、线索和活跃用户继续明确标注为演示。
- Google News 的跳转链接会如实保留；出版方名称来自 RSS `source`，使用前应打开链接复核完整报道。
- 全部来源失败时不推进 `meta.asOf`，页面显示“更新失败保留旧值”。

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
python src/search_heat.py
```

## 患者口碑：公开网页 + 开源引擎

配置在 `config/review_targets.yaml`，目前对应 26 个实体和 32 个具体院区。集团或品牌没有单一地点时保持 `group_only`，不生成虚构评分。

### 无需账号或密钥

- 不需要 Google 账号、Google Cloud、Places API、API Key、结算或第三方抓取平台账号。
- 每日任务只需保留 `REVIEWS_REQUIRED: "1"`。旧的 `SERPAPI_API_KEY` 或 `GOOGLE_PLACES_API_KEY` 环境变量即使存在也不会被新采集器使用，可以删除，但不是运行前提。
- `DASHSCOPE_API_KEY` 仍只用于可选评论翻译和原新闻富化；不配置时保留评论原文并标注翻译未配置。
- 运行环境需要 Git 和 Chrome。首次运行时，采集器把开源引擎下载到临时目录并启动本地服务；没有 Chrome 时由引擎按自身固定版本与校验值处理浏览器安装。

### 开源引擎与版本

- 引擎：[Mahanaicoach/google-maps-scraper-kit](https://github.com/Mahanaicoach/google-maps-scraper-kit)。
- 固定 commit：`afd698eb24e510a1a07accaf6fd42fb9a9d78b6c`。
- 引擎许可证：AGPL-3.0。项目通过子进程调用未修改的 CLI，不把引擎源码复制进本仓库；引擎自身条款以其仓库为准。
- 引擎只监听本机服务；项目只调用地点查询，不启用邮箱、社交账号、代理或网站联系方式采集。

### 请求量、缓存与隐私

- 每个到期院区执行一次公开查询，默认读取最多 3 条公开评论；查询间隔 8 秒，不并发请求。
- 首次或查询配置变化时按名称和地址核验候选并缓存 `place_id`；缓存有效期默认 48 小时。
- 每日工作流仍运行，但缓存有效院区不重复请求；页面显示“缓存有效”和原采集日期。
- 同日重试复用已提交缓存；评分变化始终对比当前日期之前的最近快照。
- 公开评论可能只有“几天前／几个月前”等相对时间，页面原样展示，不推算成精确日期。
- 公开网页不提供评论 ID 时按院区和规范化正文去重；不保存或展示作者姓名、头像、个人主页等身份字段。
- 无正文且无法可靠去重的匿名评分不纳入评论明细；评分和评论总数仍按地点公开数据记录。
- 出现验证码、异常流量、HTTP 429 或类似限制时，本次立即停止后续请求并保留旧文件，不切换代理、不伪造浏览器交互、不尝试绕过。

### 失败策略

- 单院区普通失败保留旧值并标为 `stale`；全部失败时不生成演示评分。
- 评论翻译只发送公开正文，不发送作者信息；未配置翻译密钥时保留原文并明确标注。
- 旧 SerpApi 或 Places 评论迁移时，优先按日期和正文去重；新公开页没有精确日期时，只对足够长的相同正文进行迁移去重，并保留旧数据中已有的真实日期。

```bash
# 不需要设置任何 Google 密钥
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
