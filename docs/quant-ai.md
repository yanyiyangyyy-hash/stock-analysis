# 阶段 6：AI 投研辅助模块

日期：2026-12-16

本模块是 v2.0 的**可选**辅助层，用来整理新闻、公告、结构化财务数据、公司概况，并生成带证据引用的研究报告草稿。它不改变阶段 1–5 的确定性行情、指标、因子、市场状态、账本、校准和回测逻辑。

## 1. 设计边界

1. **事实优先，默认离线**：未显式指定 `--provider env` 时不创建外部 AI 客户端、不发起网络请求。没有外部 AI 时仍能完成抽取式新闻摘要、关键词事件分类、公告要点和财务指标抽取、研究文字草稿。
2. **不写行情库**：`ai/` 不导入 SQLite 仓储，也不写 `data/market.db`、规则评分、历史账本或交易接口。
3. **不绕过规则引擎**：`assist_report()` 只读取 facts 中的 `judge / regime / factors / conclusion`，原样保留并标注"未被 AI 修改"；不生成买卖指令、目标价或收益概率。
4. **四层输出**：
   - 原始事实与规则引擎字段（来自输入 facts）；
   - 模型推断（`inference`，显式标注，需人工复核）；
   - 事实型 AI 摘要（`fact`，引文必须逐字回查）；
   - 离线模板生成的研究文字辅助草稿（不是交易建议）。
5. **失败降级**：外部 AI 未配置、超时、网络失败、返回非 JSON、引文无法回查或含交易指令时，只记录降级原因，不中断流程。
6. **密钥边界**：密钥只从环境变量读取，不写入配置、日志、文档或异常文本。

## 2. 模块结构

| 文件 | 作用 |
| --- | --- |
| `ai/evidence.py` | `Evidence` / `EvidenceSet`、稳定证据 ID、去重、引文校验、claims 校验、JSON 容错解析、安全调用外部提供方 |
| `ai/provider.py` | 环境变量读取、OpenAI 兼容 `chat/completions` 最小客户端，仅用标准库 `urllib` |
| `ai/prompts.py` | 系统护栏、新闻/公告/报告三类任务提示词、证据文本块构造 |
| `ai/news_analyzer.py` | 新闻去重、抽取式摘要、事件分类、可选外部 AI claims |
| `ai/announcement_analyzer.py` | 公告分类、关键句抽取、财务指标正则抽取、结构化财务标准化、缺失指标登记 |
| `ai/report_assistant.py` | 合并 facts/新闻/公告/概况/财务，生成带分层的 Markdown 研究与 JSON |
| `ai/__init__.py` | 对外导出 |

证据 ID 前缀：新闻 `N###`、公告/财务 `A###`、报告整体 `E###`。报告合并时会保留上游已有 ID，不重新编号。

## 3. 证据模型与校验

### 3.1 Evidence 字段

| 字段 | 说明 |
| --- | --- |
| `id` | 稳定证据编号，例如 `N001`、`A001`、`E001` |
| `kind` | `news` / `announcement` / `financial` / `profile` / `facts` |
| `source` | 来源；缺失时写"来源未注明"，不编造 |
| `title` | 标题；缺失时有占位，不补造新闻 |
| `published_at` | 发布时间；缺失保持 `None`，不以当前时间代替 |
| `url` | 原文链接（可空） |
| `excerpt` | 展示摘要（可截断） |
| `text` | 校验引文用的正文 |
| `meta` | 事件类型、期间、期货代码等可追溯字段 |

`EvidenceSet.add()` 按归一化后的 kind/source/time/title/text 去重；重复内容返回已有证据，保持稳定 ID。`merge()` 保留上游分析模块给出的 ID。

### 3.2 引文与 claims

`verify_quote()` 将引文和证据正文做 NFKC 与空白归一化后，要求引文是正文的逐字子串。`validate_claims()` 只接受：

- `kind=fact`：必须提供 `evidence_ids` 与非空 `quotes`，且每条引文都能在所引证据中回查；
- `kind=inference`：必须提供存在的 `evidence_ids`，显式标为推断；
- 两种 claim 都不得含直接交易指令或收益承诺词（如"买入/卖出/加仓/减仓/目标价/必涨/稳赚/保证收益"等）。

不满足条件的条目进入 `rejected` 并给出原因；新闻/公告分析最多保留 8 条有效 claims，报告辅助最多保留 6 条；引文最多 180 字，claim 最多 260 字。

`safe_provider_claims()` 对提供方调用做统一安全壳：异常、非 JSON、无有效 claims 都返回 `off / failed / fallback` 状态与离线提示，不把原始响应或密钥写入异常文案。

## 4. 新闻摘要与事件分类

`analyze_news(payload, provider=None, evidence=None, target_label="", max_items=20)`：

- 接受 `newsfeed/1` 对象、`{items:[...]}` 或直接列表；无法识别的输入给出 `input_status=failed`；
- 每条新闻保留标题、来源、发布时间、摘要/正文、URL 和证据 ID；
- 无标题但有正文时，截取正文作标题；缺失的发布时间/来源/摘要分别进入不确定性和计数；
- 相同内容去重，最多处理 `max_items` 条；
- 事件分类按关键词命中可返回多个标签，无命中为"其他"。

事件分类：`业绩`、`重大合同`、`增减持`、`融资`、`诉讼风险`、`停复牌`、`分红`、`并购重组`、`产能项目`、`其他`。

离线摘要是从输入标题/摘要/正文直接截取的抽取式文本；它不补写新闻未提供的公司、数字、时间或原因。传入 `provider` 时再把证据块交给外部 AI，输出必须通过第 3 节的 claims 校验。

## 5. 公告与财务指标

`analyze_announcements(payload, provider=None, ...)` 支持公告列表/对象和独立的结构化财务输入。

### 5.1 公告分析

公告分类：`业绩报告`、`重大合同`、`增减持`、`再融资`、`并购重组`、`诉讼风险`、`停复牌`、`分红`、`项目/产能`、`其他`。

公告要点来自正文分句后的规则筛选；缺少正文时明确登记"未提供公告正文（不补写）"。公告的标题、日期、正文缺失均进入不确定性提示。

### 5.2 财务指标

主要指标（`PRIMARY_METRICS`）：营业收入、归母净利润、扣非净利润、经营现金流、基本每股收益、ROE、毛利率、研发费用。

支持的统一指标还包括总资产、净资产、资产负债率。字段别名见 `METRIC_ALIASES`，例如：

- 营业收入 ← 营业收入 / 营业总收入
- 归母净利润 ← 归属于上市公司股东的净利润 / 归母净利润
- ROE ← 加权平均净资产收益率 / 净资产收益率 / ROE
- 研发费用 ← 研发费用 / 研发投入

规则：

- 文本抽取只取公告原句中的指标名后的数字与单位，保留原句、期间（如可解析）、来源、发布时间、URL、`art_code`、证据 ID；
- 不把"同比/环比/增长/下降/较上年"等比较句中的数字误当作指标绝对值；
- 结构化财务输入中的 `0` 是有效值，保留；`None`/缺失不补 0；
- 找不到的指标进入 `missing_metrics`，不输出虚构值；
- 每条财务记录登记 `financial` 证据，报告中以表格展示并可回到证据清单。

## 6. 研究报告辅助

`assist_report()` 输出固定分层：

```text
## 0. 结论摘要
## 1. 原始事实与规则引擎
  1.1 行情快照 / 1.2 技术指标 / 1.3 规则引擎与五因子
  1.4 新闻 / 1.5 公告 / 1.6 财务指标 / 1.7 公司概况 / 1.8 数据缺口与不确定性
## 2. 模型推断（未经独立核验，需人工复核）
## 3. 事实型 AI 摘要（引文已逐字回查）
## 4. 研究报告文字辅助草稿（离线模板，不是投资建议）
## 5. 来源、发布时间与证据清单
## 6. 方法与限制
## 7. AI 服务状态
```

规则引擎字段（`judge / regime / factors / conclusion`）原样复制进 `facts_snapshot`；外部 AI 的 claims 单独存放在第 2/3 节，不能覆盖或绕过规则结论。

`fundamentals` 包含身份、行情快照、指标、规则字段、公司概况、财务记录、缺失指标、数据质量、错误、news/announcement 摘要和证据 ID。`data_gaps` 由输入缺失生成，至少覆盖：

- 未提供行情/技术指标/规则字段；
- 未提供新闻与公告；
- 未提供可抽取财务指标；
- 输入事实携带的 errors / 数据质量提示。

服务状态按新闻、公告、报告三个模块汇总；任一模块降级时整份报告标为 `degraded`，未启用为 `off`。

## 7. 可选外部 AI 提供方

环境变量：

| 变量 | 说明 |
| --- | --- |
| `STOCK_AI_API_KEY` | API Key；未设置则不启用外部 AI |
| `STOCK_AI_BASE_URL` | OpenAI 兼容服务基础地址，不含 `/chat/completions` |
| `STOCK_AI_MODEL` | 模型名 |
| `STOCK_AI_TIMEOUT` | 秒，默认 30；非法或非正数回落到 30 |

协议：`POST {BASE_URL}/chat/completions`，`temperature=0`，`stream=false`，仅用 `urllib.request`，不新增依赖。未配置、缺任一变量、网络失败、HTTP 错误、超时、非 JSON 或缺少 `choices[0].message.content` 时均保守降级。

提示词要求模型只能基于提供的证据工作，区分 `fact`/`inference`，引用证据 ID，缺失信息写"未提供/无法确认"，且不得输出交易指令或收益承诺。模型输出不直接展示为系统事实，而是先经过证据校验。

## 8. CLI

```bash
# 准备 facts 与新闻/公告/财务/概况（均为可选）
python3 desk.py facts --target stock:600519 --depth standard --no-news \
  --out reports/facts-600519.json

# 默认离线：只做证据整理
python3 desk.py ai --facts reports/facts-600519.json \
  --news reports/news.json \
  --announcements reports/announcements.json \
  --financials reports/financials.json \
  --profile reports/profile.json \
  --out reports/AI-600519.md \
  --json-out reports/AI-600519.json

# 显式启用外部 AI；密钥仅来自环境变量
export STOCK_AI_API_KEY=...            # 不写入仓库或配置文件
export STOCK_AI_BASE_URL=https://example.invalid/v1
export STOCK_AI_MODEL=your-model
python3 desk.py ai --facts reports/facts-600519.json --provider env \
  --out reports/AI-600519.md
```

输入 JSON 约定：

- `--news`：`newsfeed/1` 对象、`{items:[...]}` 或新闻列表；`-` 表示 stdin；
- `--announcements`：公告对象、`{items:[...]}` 或列表；支持正文/摘要、来源、日期、URL、`type`/`art_code`；
- `--financials`：结构化财务记录列表，数值仅来自输入，未知值不补 0；
- `--profile`：公司概况对象，写入来源与发布时间更佳；
- `--facts`：`desk.py facts` 的外层包装或内层 facts 对象；
- `--max-items`：默认 20，控制新闻/公告条数。

默认的 `--provider offline` 不会调用外部服务。`--provider env` 读取上述 `STOCK_AI_*` 变量。

## 9. 测试

`tests/test_ai_assist.py` 包含 16 条离线用例（不联网）：

- 证据未知时间、引文回查、去重与 ID 冲突；
- claims 的落空证据/无引文/交易指令拦截；
- 外部 provider 的环境变量读取、密钥不暴露、失败/非 JSON/无有效 claims 的降级；
- JSON 围栏与前后说明容错；
- 新闻事件分类、缺失时间/来源/摘要、重复条目和非法输入；
- 公告分类、正文抽取、结构化零值、缺失指标不补 0、无正文和重复记录；
- 报告空 facts、数据缺口、规则字段不被修改、离线草稿、模型推断与事实型摘要分层；
- `desk.py ai` 的离线 CLI 输出（Markdown/JSON）以及不连接数据库、数据库文件不被修改。

测试的总体验收：阶段 6 新增 16 条，阶段 1–5 的 113 条回归测试保持通过；当前共 129 条。

## 10. 已知限制

1. 本机未配置真实外部 AI 服务；外部提供方路径用测试替身验证了安全壳和降级，不代表任何特定模型的实际质量。
2. 离线摘要/事件分类为关键词与正则启发式，可能漏分、误分或取到非目标句；输出必须人工复核。
3. 公告分析只处理调用方提供的正文；不从交易所自动抓取完整公告，无法确认提供文本的完整性与最新版本。
4. 财务指标只抽取已列举的指标和常见单位；单位、期间、口径不做会计级核验，不能替代正式财报阅读。
5. claims 校验只能验证引文是否存在于提供的证据，不能证明证据本身真实、完整或不含误导；外部证据仍有信息源风险。
6. 不进行自动交易、不写行情数据库、不修改规则结论或评分；AI 草稿不是买卖建议、目标价或未来收益概率。
7. 外部 AI 为 OpenAI 兼容 Chat Completions 的最小调用；不处理流式响应、工具调用、计费/配额管理或重试队列，默认超时 30 秒。
8. 当前为独立 `desk.py ai` 报告接口，默认不改动 `run` 的既有确定性报告；这样可保证无 AI 配置时原有流程完全不受影响。
