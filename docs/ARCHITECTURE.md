# Stock Analysis 系统架构

- 适用版本：2.0.0（仓库根 `VERSION`）
- 代码基线：当前工作副本（2026-12-16）
- 配套文档：[README](../README.md)、[数据字典](DATA_DICTIONARY.md)、[回测指南](BACKTEST_GUIDE.md)、[策略验证](STRATEGY_VALIDATION.md)、[开发指南](DEVELOPMENT.md)、[测试说明](testing.md)、[量化模块说明](quant-methods.md)、[项目审计](PROJECT_AUDIT.md)
- 本文只描述当前代码中已有实现；未实现或与旧文档不一致的地方集中列在第 8 节。

## 1. 项目定位与架构原则

Stock Analysis 是一个**本地运行的 A 股 / ETF 投研工作台**：把行情、资金、板块、事件等数据收进本地 SQLite，按统一的结构化 facts 装配，用确定性规则生成可解释的判断和 docx 研报，并提供本地 Web 界面、回测、事件账本、规则校准、可选 AI 辅助和本地自动化任务。

定位与安全边界：

- **研究辅助工具**，不连接交易账户，不下单，不预测收益概率；规则引擎输出的是“倾向 + 评分 + 成立条件 + 反证”。
- **本地优先**：数据与状态均在本地；Web 只允许绑定 `127.0.0.1` / `localhost`；自动化默认关闭。
- **PDF 不由项目生成**：项目只生成 docx，PDF 需外部转换（如 office 工具或 WPS）。
- **AI 可选且默认离线**：外部 AI 只在显式启用时调用，并在证据校验失败时自动降级。

架构原则：

1. **编排集中**：`core/compose.py` 的 `collect()` 是分析目标装配 facts 的唯一入口；CLI、Web、自动化都复用它。
2. **数字单一来源**：渲染（`render/`）、规则判断（`judge*`）、账本与结论补充都只从 facts 中取数，避免多处重复计算。
3. **缓存优先、显式降级**：读取优先用 SQLite 缓存；缺失/过期再走数据源网关。每次尝试、质量评分和来源切换都写入 `quality_reports` / `fetch_log`，并在 `facts["errors"]` 和 `data_quality` 中提示。缺失值保留 `None`，不补 0。
4. **确定性规则优先**：判断规则可读、可复现；规则权重可由历史账本校准后写回 `config.rule_weights`。
5. **可选 AI 必须过证据关**：AI 输出只能生成带证据 ID 和逐字引文的 `claims`；校验失败即丢弃并退回离线结果。
6. **本地、可复现、可迁移**：SQLite 使用 WAL 与版本化幂等迁移；测试通过 `STOCK_CONFIG` 隔离配置；版本号在 `VERSION`。
7. **向后兼容**：`core/store.py`、`core/data.py`、`core/sources.py` 保留旧调用入口，实际实现下沉到 `data/` 与 `data/providers/`。

## 2. 分层总览

```mermaid
flowchart TB
  subgraph 入口
    CLI["desk.py CLI"]
    WEB["web/server.py + web/service.py"]
    AUTO["automation/runner.py + tasks.py"]
  end

  subgraph 编排与业务
    COMPOSE["core/compose.py\n(facts / judge)"]
    BT["backtest/\n(engine / validation / report)"]
    AI["ai/\n(evidence / analyzers / assistant)"]
    CAL["core/calibrate.py\ncore/screen.py / core/cross.py"]
  end

  subgraph 分析与规则
    ANALYSIS["core/analysis.py / indicators.py\nfactors.py / regime.py / events.py"]
    QUAL["core/quality.py"]
  end

  subgraph 数据层
    DATA["core/data.py / core/sources.py\n(兼容门面)"]
    REPO["data/repository.py\n缓存 / 质量 / 日志"]
    GW["data/providers/gateway.py"]
    PROV["eastmoney / tencent / sina"]
  end

  subgraph 存储与输出
    DB[("SQLite\ndata/market.db\ndata/automation.db")]
    RENDER["render/charts.py + docx_builder.py"]
    FILES["reports/ · reports/automation/ · logs/"]
  end

  HTTP["common/http.py\n重试 / 退避 / 限速 / 熔断 / 预算"]

  CLI --> COMPOSE
  CLI --> BT
  CLI --> AI
  CLI --> CAL
  CLI --> RUNNER["automation"]
  WEB --> COMPOSE
  WEB --> BT
  WEB --> RENDER
  AUTO --> COMPOSE
  AUTO --> BT
  AUTO --> RENDER
  COMPOSE --> ANALYSIS
  COMPOSE --> QUAL
  COMPOSE --> DATA
  COMPOSE --> REPO
  COMPOSE --> GW
  BT --> DB
  DATA --> REPO
  REPO --> DB
  REPO --> GW
  GW --> PROV
  PROV --> HTTP
  COMPOSE --> RENDER
  RENDER --> DB
  RENDER --> FILES
  AUTO --> DB
  AUTO --> FILES
```

依赖方向固定为“入口 → 编排/业务 → 分析与规则 → 数据层 → 数据源/存储”，`data/` 不反向依赖 `core/`、`render/`、`web/` 或 `automation/`。AI 模块是旁路能力，只被 `desk.py ai` 调用，不参与 `compose.collect()` 与主报告生成。

## 3. 模块职责

### 3.1 CLI（`desk.py`）

`desk.py` 是唯一命令行入口，用 `argparse` 分发子命令：

| 子命令 | 职责 | 主要产出 |
|---|---|---|
| `run` | 装配 facts 并生成研究 docx；登记账本 | `reports/报告-{target}-{YYYYMMDD-HHMM}.docx`、图表 |
| `archive` | 归档全市场快照 | `snapshot` 表、质量报告、`meta.last_snapshot` |
| `review` | 结算到期账本 | `ledger` 行更新、结算统计 |
| `probe` | 原始数据探测（行情/K线/资金流/公告/涨停池/外围/新闻） | 终端输出 |
| `facts` | 输出结构化 facts JSON（统一契约） | 标准输出或 `--out` 文件 |
| `ai` | 可选 AI 辅助（默认离线） | Markdown 与/或 JSON |
| `web` | 启动本地 Web（默认 127.0.0.1:8765） | HTTP 服务 |
| `backtest` | 单标的历史回测 + 可选样本外验证 | docx 报告、可选 JSON 摘要 |
| `screen` | 预算内可买标的筛选 | 表格/JSON/CSV/docx |
| `event add/list/from-news` | 事件库登记与查询 | `events` 表 |
| `calibrate` | 用已结算账本校准规则命中率 | 表格/JSON；`--apply` 写权重 |
| `cross` | 金/银、金/BTC、DXY、美债 10Y 跨资产对照 | 表格/JSON |
| `automate run/tick/list/history/outbox/cron-template` | 自动化任务执行、调度、历史、发件箱、定时模板 | 日志、状态库、产物 |
| `automate backtest submit/list/run/cancel` | 回测任务队列 | `backtest_jobs`、回测产物 |

CLI 在网络访问外包 `common.http.budget()`：默认预算 quick=15s、standard=30s、deep=45s。

### 3.2 Web（`web/`）

- `web/server.py`：标准库 HTTP 服务，只允许本机地址，带安全响应头；JSON API 统一返回 `{ok: true, data}` 或 `{ok: false, error}`。
- `web/service.py`：业务服务层，复用 `core.compose`、`backtest`、`render`。功能覆盖市场总览、搜索、个股/ETF 分析、技术指标图、多因子、市场环境、自选股、持仓、回测、历史报告浏览/预览/下载。
- `web/static/`：无构建步骤的前端静态资源（原生 JS/CSS）。
- 配置由 Web 编辑时写入 `config.json`；报告生成到 `reports/`（Web 回测报告命名 `回测-web-{typ}-{code}-{stamp}.docx`）。
- Web 分析只装配 facts、不登记账本；Web 无登录、无 TLS、无多用户隔离，属于本机单用户工具。

### 3.3 数据层（`data/`、`common/http.py`）

| 模块 | 职责 |
|---|---|
| `data/database.py` | SQLite 连接（WAL、忙等待）、建表、幂等迁移、`SCHEMA_VERSION=3`、配置路径解析 |
| `data/normalization.py` | 代码/日期/复权口径统一，K 线/盘口/快照标准化与问题清单 |
| `data/quality.py` | K 线、盘口、快照的数据质量评分（完整性/及时性/一致性/可靠性）与 A–D 等级 |
| `data/repository.py` | 高层仓储：缓存优先取数、写库、质量报告、抓取日志、板块列表/成分缓存、快照归档 |
| `data/providers/gateway.py` | 多数据源链式降级与统一状态（`ok` / `ok_fallback` / `failed` / `empty` / `format_error`） |
| `data/providers/{eastmoney,tencent,sina}.py` | 具体数据源适配；`util.py` 为公共异常与工具 |
| `common/http.py` | 公共请求内核：重试退避（0.8×2^n 封顶 4s + 抖动）、路径级熔断（连续 2 次连接失败冻结 60s）、同主机限速（默认 200ms）、全局网络预算、编码链与体积上限 |

### 3.4 分析层（`core/`）

| 模块 | 职责 |
|---|---|
| `core/indicators.py` | 技术指标计算：均线、涨跌幅、RSI、BOLL、MACD、KDJ、ADX、ATR、量比、VWAP20、HV20、最大回撤、ROC、趋势状态等；`summarize(kline)` 输出指标字典 |
| `core/analysis.py` | 市场温度与情绪评分、板块相对强弱（board_rs）、历史相似形态统计（history_stats） |
| `core/factors.py` | 五维因子（trend / momentum / volume / fund / risk）标准化、可用性、相关性与贡献 |
| `core/regime.py` | 市场状态规则：高波动、上升趋势、下降趋势、震荡、数据不足 |
| `core/events.py` | 事件登记/查询、按目标匹配事件、主题板块反应（由缓存 K 线即时计算） |
| `core/screen.py` | 选股器：预算与手续费约束、板块成分筛选、按动量打分、写 `screen_runs` |
| `core/cross.py` | 跨资产比值与相关性（黄金/白银、黄金/BTC、美元指数、美债 10Y） |
| `core/newsclient.py` | 外部新闻工具 CLI 适配：生成查询词、调用、读取 `newsfeed/1`，失败只降级不阻塞 |

### 3.5 规则、校准与账本

- **规则引擎**：`core/compose.py` 的 `judge`（ETF/个股/指数/对比）、`judge_market`、`judge_sector` 输出 `{lean, score, conditions, refutes}`；板块/主题规则还输出 `rules=[{name, side, weight}]`，规则权重从 `config.rule_weights` 读取，缺省 1.0，最终评分截断在 ±6，方向阈值为 ±2（`数据不足` 除外）。
- **结论补充**：`_enrich_conclusion` 基于指标、regime、data_quality、history 等生成 `facts["conclusion"]`（判断、支持依据、风险因素、成立条件、反证、数据质量提示、口径注记）。
- **决策账本**（`ledger` 表，读写位于 `core/data.py`）：`run` 对方向性判断登记；参考价、结算日、结算结果、规则明细一次性记录；`review` 结算到期项；命中/错/平盘/中性/数据缺失/无法判断分开统计。`market` 目标登记为 `idx:sh000001`，板块/主题登记为 `board:代码`；`portfolio`、`compare` 不登记；同一目标同日不重复登记。
- **校准**（`core/calibrate.py`）：只用已结算账本统计规则命中；基于 Beta 先验（α=β=4、最小样本 8）计算收缩准确率与建议权重，权重范围 0.5–2.0；`desk.py calibrate --apply` 将满足最小样本的权重写入配置。

### 3.6 回测与样本外验证（`backtest/`）

| 模块 | 职责 |
|---|---|
| `engine.py` | `Bar` / `BacktestConfig` / `BacktestResult`，K 线加载与清洗、回测主循环、基准对齐、假设与局限 |
| `strategy.py` | 策略实现：`ma_cross`（默认）、`buy_hold`；输出目标仓位信号 |
| `execution.py` | 交易日 T+1 开盘成交、滑点、涨跌停/停牌/成交量参与率、手数、拒单原因 |
| `costs.py` | 费用规则（佣金、最低佣金、过户费、印花税，按生效日期） |
| `portfolio.py` | 持仓、现金、已平仓交易、权益快照 |
| `metrics.py` | 绩效指标计算（收益、年化、波动、夏普、回撤、Calmar、胜率、换手、暴露、基准/超额等） |
| `validation.py` | 时间序列切分、walk-forward 切分、训练+验证选参、样本外评估与汇总 |
| `report.py` | 回测 docx 报告（结论、参数、数据区间与来源、成交、权益/回撤、指标、基准、风险、样本外、局限、复现） |

回测是**单标的、日线、只做多**：T 日收盘出信号、T+1 开盘成交，默认 `initial_cash=100000`、滑点 5bp、费用规则从 2015 年起；默认不做样本外验证（`--validation none`），可显式选择 `time_series` 或 `walk_forward`；`--optimize` 时参数选择只使用训练+验证段。

### 3.7 AI 可选能力（`ai/`）

- `ai/provider.py`：从环境变量 `STOCK_AI_API_KEY`、`STOCK_AI_BASE_URL`、`STOCK_AI_MODEL`（可选 `STOCK_AI_TIMEOUT`，默认 30s）加载外部模型；未配置则离线。
- `ai/evidence.py`：`EvidenceSet` 生成稳定证据 ID；`safe_provider_claims` 校验 claim 类型（fact/inference）、证据 ID 存在性、fact 必须带逐字引文且回查原文；失败/非法输出全部降级。
- `ai/news_analyzer.py`、`ai/announcement_analyzer.py`：确定性的新闻摘要/事件分类与公告/财务抽取；缺失指标不补 0。
- `ai/report_assistant.py`：把 facts 摘要、新闻/公告分析、财务数据组合为辅助结果，含 claims、证据、service 状态、uncertainties、`markdown`。
- 入口只有 `desk.py ai`：默认 `--provider offline`，可用 `--provider env` 显式启用外部 AI；不写决策账本，也不自动嵌入主报告。

### 3.8 渲染与 docx（`render/`）

- `render/charts.py`：Pillow 绘图（红涨绿跌），生成 K 线/均线、涨跌分布、情绪仪表、板块 RS、资金流等 PNG。
- `render/docx_builder.py`：`build_docx(facts, out_path, chart_dir)` 生成研究 docx（结论、市场温度/状态、目标指标、五维因子、板块/主题、资金流、公告/事件、对比、外围、历史、持仓、口径脚注、免责声明等，按目标按需出现）；`build_screen_docx` 生成选股报告。
- 项目不包含 docx→PDF 转换。

### 3.9 自动化与监控（`automation/`）

| 模块 | 职责 |
|---|---|
| `config.py` | 自动化默认配置、深度合并、路径解析、`safe_name`；内置数据源探针（上证指数日线、510300 日线、510300 盘口） |
| `store.py` | 独立状态库 `data/automation.db`：运行记录、租约锁、发件箱、回测任务队列 |
| `schedule.py` | 按 `at`/`days`/`interval_minutes` 判定到期并生成 `run_key`；打印 cron/launchd 模板，不自动安装 |
| `runner.py` | 单任务执行：锁、重试（默认 2 次、退避 30s）、日志、重复执行保护、`tick()` 调度 |
| `tasks.py` | 六类任务：`market_update`、`watchlist_analysis`、`data_health`、`anomaly_alert`、`report_generation`、`backtest_dispatch` |
| `notify.py` | 本地通知发件箱，仅 `dry_run`/`file` 演练；不发送任何外部消息 |
| `backtest_jobs.py` | 回测任务队列执行（pending → running → success/failed/cancelled），单进程不并发 |

自动化总开关 `automation.enabled` 与各任务开关默认均为 `false`；调度中的交易日判断仅按周一至周五近似，不等同交易所日历。产物写到 `reports/automation/`，日志写到 `logs/automation/`。

### 3.10 测试与 CI

- `tests/run_all.py` 是统一入口：先以子进程逐套运行既有测试（`test_v2`、`test_data_layer`、`test_indicators_v3`、`test_backtest`、`test_calibration_v5`、`test_ai_assist`、`test_web`、`test_automation`），再 `unittest discover` 运行 `tests/unit`、`tests/integration`、`tests/regression`、`tests/backtest`。
- 测试通过 `STOCK_CONFIG` 强制使用 `config.example.json`，使用临时 SQLite 和 mock 网络，不访问真实接口。
- `tests/unit/test_docs.py` 固化文档契约：要求 `CHANGELOG.md`、`docs/PROJECT_AUDIT.md`、`docs/ARCHITECTURE.md`、`docs/DATA_DICTIONARY.md`、`docs/BACKTEST_GUIDE.md`、`docs/STRATEGY_VALIDATION.md`、`docs/DEVELOPMENT.md` 存在且均超过 1000 字节、一级标题、内容超过 2000 字符；README 必须含指定章节并索引全部文档；`VERSION` 必须为 `2.0.0`，`CHANGELOG.md` 必须有 `## v2.0.0（2026-12-16）`；架构文档必须含 `SQLite`、`compose`、`automation`、`回测`，数据字典必须含 `market.db`、`automation.db`、`kline`、`snapshot`、`ledger`。
- `.github/workflows/ci.yml`：push(main)/PR 在 Ubuntu 上以 Python 3.10/3.11/3.12 矩阵执行依赖安装、`compileall`、文档测试和 `run_all.py`；不访问网络数据源。

## 4. 关键端到端数据流

### 4.1 `desk.py run` 研报生成

1. 解析目标：`resolve_target()` 支持 `etf:代码`、`stock:代码`、`idx:代码`、`market`、`portfolio`、`sector:名称`、`theme:名称`、`compare:种类:代码`。
2. 进入 `http.budget()`；`compose.collect(target, depth, horizon, news_fetch)`：
   - 大盘温度来自最新全市场股票快照；`deep` 时额外并行拉取涨停池、外围/指数。
   - ETF/个股/指数：并行取 K 线（缓存优先）、盘口、近 10 日资金流；生成 `target.indicators`。
   - 板块/主题：板块名 → 板块代码（缓存/网关）→ K 线、盘口、资金流、板块列表与成分股；每次实时运行把板块当日快照 upsert 到 `sector_daily`。
   - 用同一 K 线计算五维因子与市场状态（regime）。
   - 主题强弱：按 `theme_board_map` 聚合板块 RS；新闻（外部 CLI 或 `--news` 文件）；同类对比；`deep` 时增加历史相似形态；`portfolio` 目标生成持仓透视。
   - 打口径标记 `stamp`；匹配事件与主题反应；运行规则引擎；汇总 `data_quality`；补充 `conclusion`。
3. 若目标属于 `etf/stock/idx/market/sector/theme`，把有方向的判断写入 `ledger`（同日同目标去重；`market` 用上证指数、板块/主题用主板块）；`portfolio`、`compare` 不登记。
4. `render.docx_builder.build_docx` 生成图表和 docx；图表写到输出目录的 `charts/`。
5. 终端打印错误、判断、账本登记情况和报告路径。

### 4.2 facts JSON（供外部工具/日报接入）

`desk.py facts --target ... [--depth] [--horizon] [--pretty] [--out FILE]` 输出统一外壳：

```json
{
  "target": "etf:510300",
  "asof": "2026-12-16 15:05:00",
  "basis": "close",
  "source": "eastmoney+tencent",
  "errors": [],
  "data": { "meta": {}, "market": {}, "target": {}, "...": "..." }
}
```

`data` 内部结构见 [DATA_DICTIONARY.md](DATA_DICTIONARY.md)。外壳的 `basis`/`source` 是固定标记，实际数据来源明细在 `data.data_quality.fetches` 与各对象的 `source` 字段中。

### 4.3 Web 分析

浏览器 → `web/server.py` 路由 → `web/service.py` → 复用 `compose`（与 CLI 相同装配）/ `backtest` / `render` → JSON 响应或 docx 文件。Web 分析不登记账本；报告与回测产物写入 `reports/`。

### 4.4 回测

`load_bars()` 从 SQLite 读取 K 线（库内 `vol` 单位为“手”，默认 ×100 转为“股”），校验 OHLC、日期、复权口径；策略产生信号；`ExecutionModel` 在 T+1 开盘按滑点、涨跌停、停牌、参与率、手数和费用规则撮合；`Portfolio` 记录成交与权益；`compute_metrics` 汇总指标；可选 `validation` 进行样本外评估；`backtest/report.py` 生成 docx。

### 4.5 可选 AI

`desk.py ai --facts FILE [--news FILE] [--announcements FILE] [--financials FILE] [--profile FILE] [--provider offline|env]` → 加载 facts → 调用新闻/公告分析（离线规则抽取 + 可选外部 claims）→ `assist_report` 汇总 → 终端/Markdown/JSON 输出。外部 AI 失败时服务状态为降级，输出仍可用。

### 4.6 自动化

`automation tick`（或 `run`）读取配置与状态库 → 按调度判断到期任务 → 加锁执行（失败重试、写日志与 `runs`）→ 任务自身写产物/发件箱 → 释放锁。`report_generation` 读取最新 `analyses/*/index.json` 生成 docx 与 Markdown 日报；`anomaly_alert` 从质量报告/失败日志/K 线陈旧写本地 outbox；`backtest_dispatch` 执行 `backtest_jobs` 中的 pending 任务。

## 5. 存储与数据文件

| 路径 | 内容 |
|---|---|
| `data/market.db` | 主数据库：`kline`、`snapshot`、`quote`、`ledger`、`cache`、`meta`、`sector_daily`、`sector_members`、`concept_tags`、`events`、`event_reactions`、`screen_runs`、`quality_reports`、`fetch_log`（详见数据字典） |
| `data/automation.db` | 自动化状态库：`runs`、`locks`、`outbox`、`backtest_jobs` |
| `config.json` | 个人配置；不存在时回退 `config.example.json`；可用 `STOCK_CONFIG` 指定 |
| `reports/` | 研报、回测报告、历史报告；`reports/charts/` 为图表输出目录 |
| `reports/automation/` | 自动化产物：`analyses/{run_key}/`（facts JSON + index.json）、`health/{run_key}.json`、`reports/{run_key}/`（docx + Markdown 日报） |
| `logs/automation/` | 自动化运行日志 `{task}-{YYYY-MM-DD}.log` |
| 命令行指定路径 | `facts --out`、`ai --out/--json-out`、`screen --csv/--report` 等 |

缓存（行情、板块列表/成分等）保存在 `market.db` 的 `cache` 表，不生成独立缓存文件；SQLite 采用 WAL 模式（可能伴随 `-wal`/`-shm` 临时文件）。

## 6. 配置与数据源

### 6.1 配置

- 配置定位顺序：`STOCK_CONFIG` 环境变量 → 根目录 `config.json` → `config.example.json`（相对路径按项目根解析）。
- 配置键与默认值见 [DATA_DICTIONARY.md](DATA_DICTIONARY.md) 第 4 节；核心分区：`watchlist`、`portfolio`、`horizon_default`、`depth_default`、`news`、`theme_board_map`、`rule_weights`、`automation`。
- 注意：`core/compose.py` 在导入时读取配置并缓存为模块级 `CFG`；通过 Web 或手工修改配置后，正在运行的进程需要重启或重新启动服务才会采用新值。
- `news` 节点用于 `desk.py run/facts` 的外部新闻客户端；无网络或工具缺失时不影响报告生成。

### 6.2 数据源与降级链

| 作用域 | 主源 | 备用/说明 |
|---|---|---|
| 日 K 线 | 东方财富 | 备用腾讯（仅 `qfq`/`none`；板块仅东财）；先查本地缓存，缺失/过期/复权口径不一致才刷新 |
| 盘口 | 东方财富 | 备用腾讯 → 新浪（板块不走新浪） |
| 全市场快照 | 东方财富 | 仅东财；失败后等待 2s 重试一次 |
| 资金流 / 涨停池 / 公告 / 板块列表与成分 | 东方财富 | 无其他替代源；失败显式降级 |
| 大盘指数 / 美元指数 | 腾讯 | 外围指数接口 |
| 全球期货（黄金白银、BTC） | 新浪 | 跨资产对照 |
| 新闻 | 外部新闻工具 CLI（`news/news.py`） | `newsfeed/1` JSON 契约；缺失/超时/坏 JSON 只降级 |
| 外部 AI | 兼容 OpenAI 风格的环境变量配置 | 默认离线；证据校验失败降级 |

所有请求经 `common/http.py`：默认超时 12s、重试 2 次、体积上限 2MB、按主机 200ms 限速、路径级熔断 60s；东财多镜像按 `em_get_json` 重试策略轮询。数据质量与抓取尝试分别落入 `quality_reports`、`fetch_log`。

## 7. 扩展点

- **新目标类型**：`core/compose.resolve_target` 增加解析 → `collect` 增加装配分支（数字进入 facts）→ 对应 `judge*` → `render/docx_builder` 增加展示章节 → `_enrich_conclusion` 与账本登记规则按需扩展 → 增加目标测试。
- **新数据源**：在 `data/providers/` 实现 provider → 在 `gateway.py` 的链路中登记 → 用 `normalization.py` 统一字段 → 质量评分与失败降级沿用现有机制 → 在 `tests/integration` 加 mock 测试。
- **新策略**：实现与现有策略一致的信号接口（`backtest/strategy.py`），加入 `desk.py backtest` 的 `choices` 和队列参数校验，必要时补充费用/涨跌停规则与回测测试。
- **新自动化任务**：在 `automation/tasks.py` 注册任务说明与 handler，在 `config.py` 提供默认配置，在 `config.example.json` 增加默认值；沿用 lock/retry/log/outbox 机制。
- **新 AI 提供方**：实现 `complete(system_prompt, user_prompt)` 风格接口并在 `load_provider_from_env` 中装配；必须经过 `safe_provider_claims` 校验，不得绕过证据层。
- **新报告章节**：在 `render/docx_builder.py` 中读取 facts 新增字段并加图表函数；确保不引入 facts 之外的新数字来源。
- **新 Web API/视图**：在 `web/server.py` 路由 + `web/service.py` 业务方法；只做薄封装，复用 compose/backtest；保持本机绑定与安全头。
- **数据库字段**：新增列走 `data/database.py` 的 `_MIGRATIONS`（`ALTER TABLE ADD COLUMN`），提升 `SCHEMA_VERSION` 并保持旧库可迁移；不要直接修改历史列语义。
- **文档/测试**：新功能同步更新 README 索引、`docs/` 与对应测试；`tests/unit/test_docs.py` 会强制检查关键文档与版本一致性。

## 8. 已知边界与实现差异

设计边界：

- 规则引擎输出确定性的“倾向 + 条件 + 反证”，不是未来收益概率；历史统计“上涨占比”只是样本频率。
- 账本结算以本地已有收盘价为准；`review` 默认只读本地数据（`--refresh` 才联网）。结算日为创建日后第 `horizon` 个交易日（按本地指数数据/周末近似，非交易所日历）。
- 回测为日线单标的只做多，不含分红送转/配股、日内路径、盘口深度、融资融券、ST 状态变化等；复权价格非严格 point-in-time。
- 全市场快照、资金流、板块、公告等仅东财，东财限流时会显式降级或失败；`archive` 在快照失败时以退出码 2 结束。
- 外部 AI 默认关闭，当前仅通过 `desk.py ai` 使用；主报告不依赖 AI。
- Web 仅本机单用户，无登录/TLS；自动化默认关闭，通知只写本地发件箱，不执行任何交易。
- 自动化调度与结算日的交易日判断为周一至周五近似，未接入完整交易日历。

实现与文档/表结构的已知差异（维护时需留意）：

1. **选股器因子数量**：README 已在阶段10更正为“3 因子综合动量排序”，`core/screen.py` 的实际评分只使用今日、5 日、20 日涨跌幅三项（权重 0.2/0.5/0.3）；RSI、换手、PE、市值、主力净流入仅采集展示，不参与评分。旧文档中的“8 因子”表述不再作为事实依据。
2. **未落库的表**：`concept_tags`、`sector_members`、`event_reactions` 只有建表，仓库中无写入路径；板块成分仅实时使用，主题反应由 `core/events.theme_reactions` 用缓存 K 线即时计算。README/旧文档中“概念标签、板块成分、事件反应落库”的描述与当前实现不符。
3. **校准写配置路径**：`desk.py calibrate --apply` 读取 `STOCK_CONFIG`/`cfg_path()` 的配置，但写回时固定写项目根 `config.json`，忽略环境变量指定的配置路径；在测试隔离或自定义配置场景下需注意（CLI 帮助也写的是“写入 config.json”）。
4. **新闻配置隔离**：`core/newsclient.load_cfg()` 固定读取根目录 `config.json`/`config.example.json`，不使用 `STOCK_CONFIG`；与 `data.database.cfg_path()` 的解析规则不一致。
5. **事件查询参数**：`core/events.match_events(..., days=90)` 当前只取最近 100 条事件并按名称/代码/主题过滤，`days` 未生效。
6. **facts 外壳来源标记**：`facts` 的 `basis`/`source` 固定为 `close`/`eastmoney+tencent`，即使本次实际使用了新浪/腾讯或仅用了东财；真实来源需看 `data_quality.fetches` 与各行的 `source`。
7. **版本口径**：仓库 `VERSION`、Web 服务版本头与 `CHANGELOG.md` 统一为 2.0.0；数据层注释使用 v2.x，`data/database.py` 的 `SCHEMA_VERSION` 独立于产品版本。发布时需同步 `VERSION`、`CHANGELOG.md`、`tests/unit/test_docs.py` 与 Web 版本头。
8. **测试统计口径**：阶段10已将 README、`docs/testing.md` 的测试总数统一为 196（既有 158 + 分层 32 + 文档校验 6）；后续增删测试须同步更新；最终以 `tests/run_all.py` 的实际运行结果为准。
9. **持仓配置字段**：部分文档的持仓字段示例含 `note`，而 `core/compose._portfolio_view` 与 Web 持仓写入实际只读取/校验 `code`、`name`、`cost`、`shares`；`note` 不参与计算。
10. **数据质量状态命名**：质量/抓取记录中同时存在 `format_error`（schema 注释、网关状态）与 `format`（质量汇总过滤条件）两种字符串，查询时需兼容两者。
