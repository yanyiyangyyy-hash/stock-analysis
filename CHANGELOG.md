# 更新日志

> 本文件记录投研分析台（Stock Analysis）的版本级变更。当前版本为 **v2.0.0**，发布日期 **2026-12-16**；机器可读版本号见根目录 `VERSION`。
>
> 版本号采用 `MAJOR.MINOR.PATCH` 形式。每个发布版本应同时更新 `VERSION`、README 的版本说明、本文件与版本一致性测试。
>
> **关于 v1.x**：v1.x 原有版本维护，仓库未保留详细的版本发布记录。v2.0.0 是全新条目，汇总阶段 1–10 有报告或文件依据的升级；本文件不补写、不虚构 v1.x 的具体历史。条目中的功能、缺陷与测试基线均来自对应阶段报告与仓库实现；测试通过不代表没有缺陷，也不构成投资建议或收益保证。

## v2.0.0（2026-12-16）

本版本汇总 2026-12-15 至 2026-12-16 完成的阶段 1–10 工作：从源码审计出发，建立独立数据层、补全指标与因子、落地历史回测、账本校准、AI 辅助、本地 Web 研究台、自动化与监控、分层测试与 CI，最后完成文档和版本管理。以下按变更类型分组，条目保留阶段编号以便对照各阶段报告。

### Added（新增）

- **数据层（阶段 2）**：新增 `data/` 包与 `providers/` 多源适配（东财、腾讯、新浪）及统一网关；新增字段规范化、质量检查与 0–100 评分、SQLite schema/迁移与仓储层。引入统一来源状态 `ok / ok_fallback / empty / failed / format_error`、取数轨迹与复权口径隔离，缺失值统一为 `None` 而非 0。
- **数据质量报告与取数记录（阶段 2）**：数据库新增 `quality_reports`、`fetch_log` 等表与来源、复权、抓取时间字段；报告增加「数据质量与来源」节，显式区分请求失败、空数据、过期与格式异常。
- **技术指标与量化引擎（阶段 3）**：在既有指标基础上补充 ATR、ADX（+DI/-DI）、OBV、VWAP、ROC、历史波动率与回撤序列等；新增五维因子（趋势/动量/成交量/资金/风险，等权 Z 分）、可解释市场状态识别与结论要素。新增 `core/factors.py`、`core/regime.py` 与 `docs/quant-methods.md`。
- **历史回测引擎（阶段 4）**：新增 `backtest/` 包，覆盖策略协议（`buy_hold` / `ma_cross`）、组合与 T+1、次日开盘执行、A 股交易约束、费用规则、绩效指标、时间序列/Walk-forward 验证与 docx 报告；新增 `desk.py backtest` 命令与 `docs/quant-backtest.md`。
- **账本与规则校准升级（阶段 5）**：账本 schema 升至 v3，新增 `rules`、`ref_date`、`regime`、`ret_pct`、`settle_source`、`settled_at`、`settle_state` 等结算与审计字段；校准采用六状态（`hit` / `miss` / `flat` / `neutral` / `data_missing` / `undetermined`）与 Beta(4,4) 收缩，并只对样本数达到门槛的规则自动应用权重。新增 `tests/test_calibration_v5.py` 与 `docs/quant-calibration.md`。
- **AI 投研辅助（阶段 6）**：新增 `ai/` 包，包含证据集与逐字引文校验、新闻摘要与事件分类、公告分类与结构化财务指标抽取、公司概况整理、报告文字辅助和可选外部模型 provider；新增独立 `desk.py ai` 命令与 Markdown/JSON 输出。默认离线，外部服务仅在显式配置 `STOCK_AI_*` 并以 `--provider env` 启用时调用。
- **本地 Web 研究台（阶段 7）**：新增 `web/` 包，以标准库 HTTP 服务与原生 JS/Canvas 实现仅本机访问的研究界面，提供市场总览、股票搜索、个股分析、技术指标图、多因子评分、市场环境、自选股、持仓分析、策略回测与历史报告等视图；分析统一复用既有 `compose`、指标与回测模块。新增 `desk.py web`、`web/static/` 与 `docs/quant-web.md`。
- **自动化与监控（阶段 8）**：新增 `automation/` 包，默认关闭，状态独立存入 `data/automation.db`；支持 `market_update`、`watchlist_analysis`、`data_health`、`anomaly_alert`、`report_generation`、`backtest_dispatch` 六类任务，提供运行键去重、互斥锁、重试、日志、本地通知发件箱、回测任务队列与 cron/launchd 模板。新增 `desk.py automate` 与 `docs/quant-automation.md`。
- **测试与配置隔离基础设施（阶段 9）**：新增 `tests/run_all.py` 统一入口、`tests/_bootstrap.py` 与 unit/integration/regression/backtest 四层测试目录；`data/database.py:cfg_path()` 支持 `STOCK_CONFIG` 环境变量覆盖，测试默认强制使用 `config.example.json`。
- **版本元数据（阶段 10）**：新增根目录 `VERSION`（`2.0.0`）与 `CHANGELOG.md`；新增文档与版本一致性测试 `tests/unit/test_docs.py`，并在 CI 中单独运行。

### Changed（变更）

- **数据访问统一到网关（阶段 2 起）**：`core/sources.py`、`core/store.py`、`core/data.py`、`core/quality.py` 保留为兼容门面，旧函数名与返回结构不变，内部委托 `data/` 的数据源网关与仓储；K 线、盘口、快照、板块等请求统一经过标准化的来源链与质量记录，失败与缺失显式暴露。
- **缺失语义统一**：指标、因子、市场判断、质量报告与账本结算中，数据不足或缺失不再以 0 参与计算；无法计算的字段返回 `None` 或显式状态，因子缺失维度按可用维度重新分配权重，市场判断中缺失的成交额/资金流不参与评分。
- **schema 演进**：SQLite schema 由 v2 演进至 v3，使用 `PRAGMA user_version` 管理并通过迁移补齐字段；旧数据库可原地升级，旧账本中文结果标签只读兼容，不批量改写历史行。
- **账本结算口径**：`review` 按 `settle_date` 当日收盘价（缺失时回退板块日线）结算，不再使用 review 时点的实时价；`settle_date` 优先按指数交易日历计算，缺失日历才退化为跳过周末。到期缺价保持未结算状态并可重试。
- **回测时序与样本外语义**：策略只看到截至当前 K 线的历史，T 日收盘信号在 T+1 开盘执行；Walk-forward 选参只使用训练与验证区间，最终测试区间不参与选参。样本外模式支持 `time_series` 与 `walk_forward`，`--optimize` 仅允许 `ma_cross` + `walk_forward`。
- **AI 的定位**：AI 作为独立可选层接入 `desk.py ai`，不改写确定性规则结论、不写行情库或账本；默认离线，离线摘要、分类与财务指标抽取由规则和正则实现；外部模型输出必须通过证据回查与安全校验，非法输出、失败或交易指令会被拒收或降级。
- **Web 写入边界**：研究台不调用 `run`、账本结算、校准、AI 或外部新闻工具；自选股与持仓编辑只写根 `config.json`；仅允许绑定 `127.0.0.1` / `localhost`，并增加静态文件白名单、报告下载路径校验、CSP 与 HTML 转义。
- **自动化默认关闭**：`automation.enabled` 与六类任务在默认配置下均为关闭；旧配置缺少 `automation` 时加载合并默认值但不回写配置文件。通知模式仅支持 `dry_run`，只写本地发件箱，不发送邮件/IM/Webhook；`cron-template` 只打印模板，不安装系统定时器。
- **命令行入口扩展与收紧**：保留既有 `run`、`facts`、`screen`、`event`、`review`、`calibrate`、`cross`、`probe` 等命令，新增 `backtest`、`ai`、`web`、`automate`；`event` 必须带 `add` / `list` / `from-news` 子命令；目标解析、参数校验与异常出口统一收紧，错误信息更明确。
- **工程与测试方式**：测试脚本由分散执行改为统一入口优先；CI 增加 Python 3.10 / 3.11 / 3.12 矩阵与 `compileall` 步骤；文档与版本一致性测试接入 CI 与统一入口。项目仍不新增第三方依赖，不使用 pytest、覆盖率工具或 lint 配置。

### Fixed（修复）

- **MySQL/SQLite 线程连接问题（阶段 2，审计 P0-1）**：目标行情采集在线程内改用独立 SQLite 连接，修复主线程连接跨线程使用的问题；目标盘口/资金流失败改为显式降级，不再中断整份报告。
- **缺失数据被当作 0（阶段 2）**：修复市场温度、`judge_market` 等把缺失成交额或资金流按 0 参与计算的问题；目标/指数 K 线的失败原因写入 `errors`，`facts` 汇总数据质量降级。
- **指标与空数据边界（阶段 2–3）**：修复 `summarize([])` 的 `IndexError`；指标在数据不足或窗口含缺失时返回 `None`，不填充 0；BOLL 等指标补齐缺失处理。
- **质量评分口径（阶段 2）**：修复 K 线完整性被按行平均后可能大于 1、以及存在交易日历时缺失率未正确扣分的问题。
- **跨资产数据源缺陷（阶段 2）**：修复美债 10Y 接口把字段 token 当作 URL 使用的问题，改走统一网关。
- **ST 股票涨跌停错误（阶段 4）**：修复 `Instrument.effective_limit_pct` 优先判断 ST 名称、导致创业板/科创板 ST 股票误用主板 5% 涨跌停的问题；现在按创业板 20%、科创板 20%、北交所 30% 判断，仅主板 ST 取 5%。
- **账本结果枚举错配（阶段 5，审计 P0-2）**：旧账本写入中文「对/错/中性」而校准只识别 `hit`，且把中性当看空；统一为 `hit/miss/flat/neutral/data_missing/undetermined`，旧中文标签只读兼容，历史行不改写。
- **结算时点与方向判定（阶段 5，审计 P1-8）**：修复晚结算使用 review 实时价（未来价格）的问题；改为按 `settle_date` 收盘结算，平局单独记为 `flat`，中性计入 `neutral` 而非看空；缺参考价/结算价保持未结算或 `data_missing`，不制造 0 收益。
- **AI 报告字段误用（阶段 6）**：修复 `regime.label` 与 `regime.label_name` 语义混用导致报告把判定对象显示成市场状态的问题，以及 CLI 把 facts 外层包装的标的字符串当作标的名的问题。
- **Web 交互与响应问题（阶段 7）**：修复初始资金/成本价表单的 `step` 校验阻止提交、前端因子页表格无法渲染字符串行、`app.js` 语法错误、HEAD 响应 `Content-Length` 为 0、监听地址残留无效 `::1` 等问题；移除不安全的监听地址组合。
- **边界与错误处理（阶段 9）**：修复 `trend_state` 空输入触发 `IndexError`；图表空 K 线/分布/水平条/资金流/折线输入输出占位图，单点 K 线可绘制，资金流零轴按全序列定位；docx 中文序号由固定表改为覆盖 1–9999 的转换；`resolve_target` 与 `_parse_target` 严格校验段数与字段，`probe` 捕获业务异常并返回退出码 2；`event` 缺少子命令时由 argparse 明确报错；入口统一捕获 `ValueError`。
- **文档与报告口径统一（阶段 10，审计 P1-9 等）**：README 与 `core/screen.py` 明确选股评分为“3 因子综合动量 + 5 项仅展示”，不再宣称已实现 8 因子；选股报告排序说明同步为“缺 5 日用今日兜底、缺 20 日按 0”；项目版本、更新日志、Web 版本头与文档校验测试统一为 2.0.0；`docs/v2.0-冻结方案.md` 增加 HISTORICAL 声明；`docs/PROJECT_AUDIT.md` 并入阶段 10 复核闭环状态表。

### Tests（测试）

- **阶段 1–8 既有离线测试**：八套脚本覆盖选股/账本/事件/新闻、数据层、指标与因子、回测、校准、AI、Web 与自动化；阶段 8 结束时共有 158 条（`test_v2.py` 21、`test_data_layer.py` 15、`test_indicators_v3.py` 32、`test_backtest.py` 26、`test_calibration_v5.py` 19、`test_ai_assist.py` 16、`test_web.py` 12、`test_automation.py` 17）。
- **四层新增测试（阶段 9）**：新增 unit / integration / regression / backtest 四层共 32 条；unit 覆盖分析、事件、配置，integration 覆盖临时 SQLite → 装配 → docx，regression 覆盖目标/CLI、图表与 docx 序号，backtest 覆盖指标、K 线清洗与费用配置。阶段 9 结束的测试基线为 190 条。
- **统一入口与隔离**：`python3 tests/run_all.py` 以独立子进程运行八套既有测试，再用标准库 `unittest` 发现并运行四层测试；`tests/_bootstrap.py` 与统一入口通过 `STOCK_CONFIG` 使用 `config.example.json`，集成测试使用临时数据库与替身网关，不访问真实行情接口。
- **CI 质量门禁（阶段 9–10）**：`.github/workflows/ci.yml` 在 Ubuntu 的 Python 3.10 / 3.11 / 3.12 矩阵上安装依赖、执行 `python -m compileall -q .`、单独运行文档与版本校验，再运行统一测试入口。本地运行时验证为 Python 3.12，3.10 / 3.11 由 CI 矩阵覆盖。
- **文档与版本一致性（阶段 10）**：`tests/unit/test_docs.py` 检查必选文档存在与最低内容量、文档一级标题、README 九个必备章节与文档索引、`VERSION` 与更新日志的版本一致性，以及架构/数据字典核心术语；该测试也会由 `tests/run_all.py` 执行。文档校验测试只读文件，不联网。

> 测试条目记录的是阶段基线，不代表当前固定总数；后续新增测试请以 `tests/` 与 `docs/testing.md` 为准。

### Docs（文档）

- 阶段 1 新增 `docs/PROJECT_AUDIT.md`（源码审计与问题清单）；阶段 3–8 分别新增 `docs/quant-methods.md`、`docs/quant-backtest.md`、`docs/quant-calibration.md`、`docs/quant-ai.md`、`docs/quant-web.md`、`docs/quant-automation.md`，记录公式、口径、模块结构、CLI 与已知限制。
- 阶段 9 新增 `docs/testing.md`，记录测试体系、分层覆盖、隔离原则、阶段 9 修复的边界缺陷与 CI 说明。
- 阶段 10 新增 `docs/DEVELOPMENT.md`（环境、安装、配置隔离、运行、测试、CI、扩展步骤、调试、安全与已知限制）、本 `CHANGELOG.md`，并补齐 `docs/ARCHITECTURE.md`、`docs/DATA_DICTIONARY.md`、`docs/BACKTEST_GUIDE.md`、`docs/STRATEGY_VALIDATION.md` 等文档集的对应章节/内容，使 README 的文档索引与实现对齐。
- README 同步更新功能列表、安装与使用示例、CLI 参考、目录结构、配置说明、数据源与合规声明、测试方法、已知限制、风险提示和文档索引；新增「版本与更新日志」节，当前版本口径为 v2.0.0（2026-12-16），并指向 `VERSION` 与 `CHANGELOG.md`。
- 本版本继续保留 `docs/v2.0-冻结方案.md` / `.pdf` 作为 v2.0 范围与冻结约定；阶段文档与用户文档均声明本项目不构成投资建议、不保证数据实时准确、AI 输出需人工复核、自动化为本地默认关闭且无交易能力。

## Unreleased（待发布模板）

> 以下为后续版本填写模板，不代表当前已有变更。发布时删除说明文字，填入实际条目，并同步更新 `VERSION`、README 与版本一致性测试。

### Added

- （待填写：新功能、新模块、新文档）

### Changed

- （待填写：行为、接口、配置或口径变化）

### Fixed

- （待填写：缺陷修复与防回归说明）

### Tests

- （待填写：测试与 CI 变化）

### Docs

- （待填写：文档变化）
