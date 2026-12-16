# 投研分析台 · Stock Analysis

[English](README.md) | **简体中文**

> 按需触发的 A 股 ETF / 个股 / 大盘 / 板块 / 主题短线研报生成器（默认视界 5 个交易日）。
> On-demand A-share research desk: multi-source public market data → SQLite → deterministic rule engine + historical backtest engine + optional evidence-bound AI assistant → Word/PDF report. No future-return claims, **not investment advice**.

数据来自东方财富 / 腾讯 / 新浪公开行情接口，本地 SQLite 落库；规则引擎给出「倾向 / 成立条件 / 反证风险」，不构成投资建议。默认 CLI，另带一个仅监听本机的可选 Web 研究界面（标准库 HTTP 服务与原生 JS，不新增依赖）以及本地可控、默认关闭的自动化任务与监控（阶段8）；无第三方数据库，依赖仍仅 `python-docx` 与 `Pillow`。

## 项目功能

- **八类目标**：`etf:159801`（ETF）、`stock:600584`（个股）、`idx:sh000001`（指数）、`market`（大盘）、`sector:网络安全`（行业/概念板块）、`theme:量子科技`（主题，多板块覆盖）、`portfolio`（持仓透视）、`compare:etf:159801`（同类对比）
- **三档深度**：`quick`（只用本地库，约 5 秒）/ `standard`（+实时盘口/资金/公告，约 15-75 秒）/ `deep`（+涨跌停池/相似形态/历史统计，约 2-4 分钟）
- **提速与预算**：网络装配并行化（涨跌停池∥外围指数、目标行情 3 路、五大宽基 5 线程、主题板块去重后 4 线程）；盘口 60 秒缓存；公共网络层路径级熔断 + 镜像主机轮换 + 指数退避（`common/http.py`）；`run`/`facts` 支持 `--budget 秒`（默认 quick=15 / standard=30 / deep=45），预算耗尽即快速降级。实测 market deep 冷启动 100.6s→23.1s
- **报告内容**：结论卡（结论+评分 / 支持依据 / 风险因素 / 成立条件 / 反证风险 / 数据质量 / 口径=截止·基准·来源）→ 市场温度（情绪评分仪表+涨跌分布，盘中成交额折算全天口径）→ 市场状态（上升/下降/震荡/高波动，可解释规则）→ 五维因子评分（趋势/动量/成交量/资金/风险，等权 Z 分）→ 指数全景/市场结构（大盘）→ 目标行情与技术（盘口、MA/RSI/MACD/BOLL/KDJ、K线图）→ 板块全景+成分股结构（板块/主题）→ 主题板块相对强弱 → 资金流 → 最新公告 → 事件时间线（事件库匹配+主题事后表现）→ 同类对比 → 外围市场（大盘）→ 历史相似形态统计（deep）→ 持仓透视（portfolio）→ 口径脚注 → 免责
- **选股器**（`screen`）：板块内按 预算/板块权限/一手金额/流动性 过滤，按 3 因子综合动量排序（今日×0.2 + 5日×0.5 + 20日×0.3；缺5日用今日替代，缺20日按0），并展示 RSI14、换手率、PE、总市值、主力净流入等指标（这5项当前仅展示、不参与评分；8因子打分尚未实现，列为已知限制）。成本口径=一手 100 股 + 佣金（万2.5 最低5元）+ 过户费，可出 JSON/CSV/选股报告 docx
- **事件层**（`event`）：登记/查询事件（幂等），报告自动匹配近 90 天相关事件并回测主题板块事后 5 日表现
- **新闻与舆情（可选外部工具）**：`run`/`facts` 可调用一个实现 `newsfeed/1` JSON 契约的外部新闻 CLI（`config.json` 的 `news` 节点）；报告呈现「新闻与舆情」小节 ≤8 条；`--news FILE|-` 手动注入覆盖自动调用，`--no-news` 关闭，`quick` 深度不调用；外部工具缺失/失败/无结果一律降级（灰字说明），绝不中断、绝不进入规则评分。**默认关闭**（`config.example.json` 中 `news.enabled=false`）
- **事件联动**（`event from-news`）：把新闻输出（`newsfeed/1` JSON）的指定条目登记进事件库，复用事件幂等（同 ts+title 去重）
- **规则校准**（`calibrate`）：账本按结算日收盘价结算（不用 review 时最新价），区分未触发/已触发正确/已触发错误/尚未到期/数据缺失/无法判断六状态；命中率分母包含错误、不把未结算当失败；按决策时点市场状态分组；Beta(4,4) 先验、n0=8 的贝叶斯收缩，低样本标注；`--apply` 只写入样本数 n>=8 的规则权重，无可应用规则时不覆盖配置。详见 `docs/quant-calibration.md`
- **AI 投研辅助**（`ai/`，阶段6，可选）：新闻抽取式摘要与事件分类、公告分析、公告正文/结构化财务指标抽取（8 项主要指标，缺失不填 0）、公司概况整理、研究报告文字辅助；默认离线，只读 facts/新闻/公告/财务/概况，不写行情库、不改规则结论；外部 AI 仅在 `--provider env` 且配置 `STOCK_AI_*` 环境变量时启用，输出须通过证据 ID + 逐字引文校验，非法输出、失败或交易指令自动拒收/降级；独立 `desk.py ai` 报告，详见 `docs/quant-ai.md`
- **本地可视化研究台**（`web/`，阶段7，可选）：`desk.py web` 启动仅监听 `127.0.0.1` 的本地界面，含市场总览 / 股票搜索 / 个股分析 / 技术指标图 / 多因子评分 / 市场环境 / 自选股 / 持仓分析 / 策略回测 / 历史报告 10 个视图；所有分析统一调用 `compose.collect`、`core.indicators`、`backtest` 等既有模块，不重复实现算法；不调用 `run`/账本，自选与持仓只写 `config.json`，不调用 AI/新闻外部工具；详见 `docs/quant-web.md`
- **自动化与监控**（`automation/`，阶段8，默认关闭）：本地 `desk.py automate` 支持每日收盘后行情更新、自选股定时分析、数据源健康检查、数据异常通知、分析报告自动生成与回测任务队列管理；独立 SQLite 状态库记录运行、互斥锁、通知发件箱与回测任务，支持失败重试、日志、运行键去重与 `--dry-run`；通知仅写本地发件箱（`dry_run`），不自动安装系统定时器、不发送真实外部通知、无任何交易动作；详见 `docs/quant-automation.md`
- **跨资产对照**（`cross`）：金/银、金/BTC 比率与 20 日相关性、美元指数、美债 10Y（东财不可用时显式降级）
- **数据层**（`data/`）：三大数据源适配（东财/腾讯/新浪）→ 网关多源降级（显式状态 `ok / ok_fallback / empty / failed / format_error` 与尝试轨迹）→ 统一标准化 → SQLite 仓储/迁移 → 质量检查。K 线统一 `source / adjustment / fetched_at`（默认前复权 qfq，切换口径先清旧序列，不同口径不混算）；缺失值保持 None，绝不填 0；旧库自动迁移（`PRAGMA user_version`）
- **数据质量**（`data/quality.py`）：0–100 分显式公式（完整性 35 + 时效性 20 + 一致性 25 + 来源可靠性 20），覆盖缺失、OHLC 关系、异常涨跌幅、成交量异常、日期连续性、来源冲突、更新时间；评分与问题落 `quality_reports`，降级/来源切换落 `fetch_log`，并在 facts.errors 与报告「数据质量与来源」节显式呈现；低质量(C/D)不静默进入分析
- **口径标记**（`core/quality.py`）：所有 facts 带 asof/source/basis 标记；盘中成交额折算全天口径
- **技术指标与统计**（`core/indicators.py`）：MA / EMA / MACD / RSI(Wilder) / BOLL(总体标准差) / KDJ / ATR / ADX(+DI/-DI) / OBV / VWAP / ROC / 日收益率 / 历史波动率 / 最大回撤与回撤序列；全部为纯函数，窗口含缺失或数据不足时返回 None（不填 0）；公式与初始化约定见 `docs/quant-methods.md`
- **五维因子**（`core/factors.py`）：趋势 / 动量 / 成交量 / 资金 / 风险，`S=Σ(w_i×Z_i)`；初期等权，缺失因子不计分且权重在可用因子间均分，Z 分按最近窗口计算并缩尾 ±3；输出各因子原值/公式/来源/周期/方向/缺失处理/标准化方式/覆盖度，以及因子相关性与高相关提示（避免重复计分）；**动态权重未启用，仅允许历史验证后调整**
- **市场状态**（`core/regime.py`）：用 MA20/MA60、ADX14、+DI/-DI、HV20、ATR% 的可解释规则识别上升趋势 / 下降趋势 / 震荡市场 / 高波动市场（少于 60 根 K 线为数据不足）；不引入机器学习
- **历史回测引擎**（`backtest/`，阶段4）：日线单标的只做多；T 日收盘信号、T+1 交易日开盘执行；支持可配置的佣金/印花税/过户费（按资产类型与生效日期）、滑点、整手、资金不足、成交量参与率、T+1、涨跌停与停牌约束；支持时间序列切分与 Walk-forward 样本外验证（训练段预热、验证段评分选参，测试折不参与），并生成固定 14 节回测报告；详见 `docs/quant-backtest.md` 与 `docs/BACKTEST_GUIDE.md`
- **账本复盘**：每次 run 自动登记判断（倾向+条件+规则明细+参考价+结算日+决策时点市场状态），`review` 按结算日收盘价到期结算，缺价时保持 `open/data_missing` 等待补数；六状态结果兼容旧中文账本，供 `calibrate` 回测；**账本仅保存在本地 SQLite，不随仓库分发**
- **数据落库**：K线/每日全市场快照/盘口/板块日线/板块成分/概念标签/事件/选股记录 存 SQLite（`data/market.db`，首次运行自动建库）

## 系统架构

```text
用户命令 / 本机浏览器 / 本地定时入口（默认不安装定时器）
                    │
        ┌───────────┼────────────────┐
        ▼           ▼                ▼
     desk.py CLI  web/server.py   automation/runner.py
        └───────────┼────────────────┘
                    ▼
       core.compose 采集装配 + 确定性规则引擎
       core/indicators · factors · regime · analysis · screen · events · calibrate
                    │
        ┌───────────┼──────────────────────┐
        ▼           ▼                      ▼
  common/http → data/ 数据层         backtest/ 回测与样本外验证
  东财/腾讯/新浪   标准化·质量·仓储         ai/ 可选、证据约束
        │           │                      │
        │           ▼                      ├── render/ 图表 → docx
        │      data/market.db              └── automation/ 状态库 data/automation.db
```

- **入口层**：`desk.py` 提供研究、事实、回测、AI、Web、自动化等子命令；`web/` 是仅本机可访问的研究台；`automation/` 在默认关闭的前提下提供可演练的定时任务与回测队列。
- **核心分析层**：`core/compose.py` 串联数据装配与规则判断；指标、因子、市场状态、板块相对强弱、选股、事件与校准均为可测试的确定性模块。指标公式、评分口径与证据边界见 `docs/quant-methods.md` 与 `docs/quant-calibration.md`。
- **数据层**：`common/http.py` 提供重试/熔断/限速/预算；`data/` 负责多源网关、字段规范化、质量评分、SQLite 仓储与迁移。行情库为 `data/market.db`，自动化状态独立存于 `data/automation.db`。
- **回测与验证层**：`backtest/` 包含策略协议、次日开盘执行、费用、组合、绩效指标、样本外切分与回测报告；AI、Web、自动化均不重复实现其公式。
- **输出与隔离**：`render/` 用 Pillow 生成图表并写入 Word 报告；AI 仅作可选辅助且须通过证据回查；自动化通知默认只写本地发件箱、无交易能力。

详见 `docs/ARCHITECTURE.md`（模块职责与数据流）与 `docs/DATA_DICTIONARY.md`（数据库表、配置键与字段约定）。

## 环境要求

- **Python**：3.10 及以上；本地验证环境为 3.12，CI 覆盖 3.10 / 3.11 / 3.12。
- **第三方依赖**：仅 `python-docx>=1.1` 与 `Pillow>=10.0`（见 `requirements.txt`），不使用 pytest、数据库服务或前端构建链。
- **操作系统**：macOS / Windows / Linux；图表中文显示依赖系统字体，缺失时回退 Pillow 默认字体。
- **可选能力**：导出 PDF 需本机 LibreOffice/WPS 或外部转换工具；外部 AI 需显式配置 `STOCK_AI_*` 环境变量；真实行情需要网络访问公开接口。
- **本地安全边界**：Web 仅监听 `127.0.0.1`/`localhost`；通知默认只写本地库；不包含任何真实交易接口或下单权限。

## 安装方法

```bash
# 1. 依赖：Python 3.10+（开发环境 3.12），仅两个第三方库
pip install -r requirements.txt

# 2. 生成本地配置（仓库不含个人配置；首次启动前复制）
cp config.example.json config.json
# 按需修改 config.json 的 watchlist / portfolio / theme_board_map
```

首次运行会在 `data/`、`reports/`、`logs/` 等目录按需创建本地数据与产物；仓库不包含个人配置、密钥或数据库。

## 使用方式

```bash
# 1. 首次使用先归档全市场快照（约 10 分钟，需联网；之后每日收盘后跑一次即可）
python3 desk.py archive

# 2. 生成研报（docx 输出到 reports/）
python3 desk.py run --target etf:159801 --depth standard --horizon 5 [--budget 30]
python3 desk.py run --target market --depth deep
python3 desk.py run --target sector:网络安全 --depth deep
python3 desk.py run --target theme:量子科技 --depth deep

# 3. 结构化数据（供外部工具接入，v2 统一契约）
python3 desk.py facts --target sector:网络安全 --depth standard --pretty

# 4. 选股器（预算 2000、主板权限、前 8 名）
python3 desk.py screen --sector 网络安全 --budget 2000 --boards main --topn 8 --csv out.csv

# 5. 事件库
python3 desk.py event add --ts "2026-12-03 09:00" --title "AI 密码学事件" --themes "网络安全,量子科技" --polarity 1
python3 desk.py event list --date 2026-12-03
python3 desk.py event from-news --file news.json --index 0 --themes "网络安全" --polarity -1

# 6. 规则校准（先 review 结算；--apply 只写 n>=8 的规则权重）
python3 desk.py review
python3 desk.py calibrate --apply

# 7. 跨资产对照 / 账本结算 / 数据探测
python3 desk.py cross --json
python3 desk.py review
python3 desk.py probe --target etf:159801

# 8. 新闻注入（默认关闭自动调用；可选覆盖）
python3 desk.py run --target stock:600584 --news /tmp/news.json   # 指定 newsfeed/1 文件（- 为 stdin）
python3 desk.py run --target stock:600584 --no-news               # 完全关闭

# 9. 阶段4历史回测（本地已有 K 线时可加 --no-fetch）
python3 desk.py backtest --target etf:510300 --n 500 \
  --strategy ma_cross --fast 5 --slow 20 \
  --validation walk_forward --train-size 120 --test-size 20 --validation-size 20 \
  --out reports/回测-510300.docx

# 10. 阶段6 AI 辅助（默认离线；外部 AI 仅从环境变量启用）
python3 desk.py facts --target stock:600519 --depth standard --no-news --out reports/facts-600519.json
python3 desk.py ai --facts reports/facts-600519.json --news reports/news.json \
  --out reports/AI-600519.md --json-out reports/AI-600519.json
# 可选外部 AI：export STOCK_AI_API_KEY=... STOCK_AI_BASE_URL=https://example.invalid/v1 STOCK_AI_MODEL=...
python3 desk.py ai --facts reports/facts-600519.json --provider env --out reports/AI-600519.md

# 11. 阶段7 本地可视化研究台（仅本机访问；Ctrl+C 停止）
python3 desk.py web --port 8765
# 浏览器打开 http://127.0.0.1:8765/

# 12. 阶段8 自动化（默认全部关闭；先预览再执行）
python3 desk.py automate list
python3 desk.py automate tick --dry-run --now "2026-12-16 16:30"
python3 desk.py automate run market_update --run-key 2026-12-16
python3 desk.py automate backtest submit --target etf:510300 --n 500
python3 desk.py automate cron-template --platform all   # 仅打印模板，不会自动安装

# 13. 统一离线测试（八套既有 158 条 + 分层测试 38 条 = 196 条，无需 pytest）
python3 tests/run_all.py
```

PDF 交付：docx 生成后用 LibreOffice（`soffice --headless --convert-to pdf`）或 WPS 导出 PDF。

## 本地可视化研究台（阶段 7）

`desk.py web` 启动一个仅监听 `127.0.0.1` 的本地研究界面（默认端口 8765，`--host` 只接受 `127.0.0.1`/`localhost`）：

- **10 个视图**：市场总览、股票搜索、个股分析、技术指标图、多因子评分、市场环境、自选股、持仓分析、策略回测、历史报告。
- **统一分析链**：页面的分析请求直接调用 `core.compose.collect`、`core.indicators`、`factors`/`regime` 的既有输出以及 `backtest` 引擎；Web 层不重复实现指标、因子、规则或回测公式，也不修改规则评分。
- **写入边界**：服务不调用 `run`/账本/校准；分析链仍按既有数据层缓存策略读取或刷新本地数据；自选股、持仓编辑只写 `config.json`；不调用 AI/新闻外部工具。
- **无新依赖**：使用 Python 标准库 `http.server`、原生 HTML/CSS/JS 与浏览器 Canvas 绘图；不引入 Streamlit/Plotly/前端构建链。
- **本地安全边界**：仅回环监听、静态文件白名单、报告下载路径校验、CSP 与 HTML 转义；单用户、无登录、无 TLS，不应通过反向代理暴露到公网。
- **快速验证**：`tests/test_web.py` 覆盖配置写入、统一分析调用、回测接口、报告路径安全与 HTTP 路由；完整说明见 `docs/quant-web.md`。

## 自动化与监控（阶段 8）

`desk.py automate` 提供本地、默认关闭的定时任务框架，状态独立存放于 `data/automation.db`，不修改行情库表结构：

- **六类任务**：`market_update`（收盘后强制刷新指数与自选 K 线）、`watchlist_analysis`（自选股分析并落盘 JSON/index）、`data_health`（网关探针与数据新鲜度）、`anomaly_alert`（异常入本地发件箱，按记录去重）、`report_generation`（读取分析索引生成 docx + Markdown）、`backtest_dispatch`（执行本地回测队列）。
- **可靠执行**：按 `run_key` 去重、任务互斥锁、默认失败重试 2 次（退避 30 秒）、每次运行状态与摘要入库、逐行追加日志到 `logs/automation/`；支持 `--dry-run`、`--force` 与 `--retry-failed`。
- **本地通知**：`notify.mode` 仅支持 `dry_run`，异常与健康问题写本地 `outbox` 表；不发送邮件/IM/Webhook，配置其他模式会显式报错。
- **回测队列**：`automate backtest submit/list/run/cancel` 校验并规范化参数、按指纹去重，通过子进程调用既有 `desk.py backtest`，不联网提交任务。
- **定时器边界**：`automate cron-template` 只打印 crontab / launchd 模板，程序不会安装系统定时器；启用前需人工确认配置并自行安装。默认配置下总开关与六个任务均为关闭。
- **无交易**：阶段8 不包含任何交易接口或下单逻辑。

## CLI 参考

| 命令 | 作用 |
| --- | --- |
| `desk.py archive` | 全市场快照归档（首次运行 / 每日收盘后） |
| `desk.py run --target T --depth D [--horizon N] [--budget S] [--news F \| --no-news] [--out DIR]` | 生成研报 docx（默认 `reports/`） |
| `desk.py facts --target T --depth D [--pretty] [--out FILE]` | 输出结构化 facts JSON（同一采集装配链路） |
| `desk.py probe --target T` | 原始数据探测（排查数据源/字段） |
| `desk.py screen --sector S --budget B [--boards main,chinext,star,bse] [--topn N] [--json] [--csv FILE] [--report FILE.docx]` | 选股器 |
| `desk.py event add\|list\|from-news ...` | 事件库登记/查询/从新闻导入 |
| `desk.py calibrate [--apply] [--as-of DATE] [--min-ts TS] [--json]` | 六状态规则校准、贝叶斯收缩与建议权重；`--apply` 只写 n>=8 的可应用规则 |
| `desk.py review [--target T] [--as-of DATE] [--refresh]` | 按结算日收盘价结算到期账本；缺价保持待补数据，默认只读本地 |
| `desk.py cross [--pair ...] [--json]` | 跨资产对照 |
| `desk.py backtest --target T [--strategy ma_cross\|buy_hold] [--fast N] [--slow N] [--validation none\|time_series\|walk_forward] [--out FILE]` | 阶段4历史回测、样本外验证并生成回测报告（仅 `etf:`/`stock:` 可交易标的） |
| `desk.py ai --facts FILE [--news FILE] [--announcements FILE] [--financials FILE] [--profile FILE] [--provider offline\|env] [--out FILE] [--json-out FILE]` | 阶段6可选 AI 辅助报告；默认离线，只读取输入 JSON，不写行情库、不生成买卖指令 |
| `desk.py web [--host 127.0.0.1\|localhost] [--port 8765]` | 阶段7本地可视化研究台；仅本机访问，分析统一调用既有核心模块 |
| `desk.py automate list \| tick [--dry-run] \| run TASK [--run-key K] [--force] [--retry-failed] \| history \| outbox \| cron-template [--platform cron\|launchd\|all]` | 阶段8任务查看/到期执行/单任务执行/历史/本地发件箱/定时器模板（不自动安装） |
| `desk.py automate backtest submit \| list \| run \| cancel ...` | 阶段8本地回测任务队列：参数校验、指纹去重、子进程执行与结果记录 |

`--target` 取值：`etf:<code>`、`stock:<code>`、`idx:<sh000001>`、`market`、`sector:<名称>`、`theme:<名称>`、`portfolio`、`compare:<typ>:<code>`；`--depth` 取值 `quick|standard|deep`。

## 目录结构

```
.
├── desk.py                 # CLI 入口
├── VERSION                 # 版本号（2.0.0）
├── CHANGELOG.md            # 版本更新日志
├── config.example.json     # 配置模板（复制为 config.json 使用）
├── requirements.txt        # python-docx / Pillow
├── common/                 # 公共 HTTP 层（重试/熔断/限速/编码处理）
├── data/                   # 数据层（阶段2新增）
│   ├── providers/          # 数据源适配（eastmoney/tencent/sina/util）与网关 gateway
│   ├── normalization.py    # 字段/复权/日期统一与缺失值处理
│   ├── database.py         # SQLite schema/迁移/连接/缓存
│   ├── repository.py       # K线/盘口/快照读写、质量报告与取数轨迹
│   └── quality.py          # 数据质量检查与 0–100 评分
├── core/
│   ├── webutil.py          # 东财接口封装（镜像主机/重试）
│   ├── sources.py          # 数据源适配（行情/K线/资金/涨跌停/公告/板块/成分/外围/净值）
│   ├── store.py            # SQLite 存储层（迁移/缓存/元信息）
│   ├── data.py             # 落库/读库/账本
│   ├── indicators.py       # 技术指标与统计（MA/EMA/MACD/RSI/BOLL/KDJ/ATR/ADX/OBV/VWAP/ROC/HV/回撤）
│   ├── factors.py          # 五维因子（趋势/动量/成交量/资金/风险，等权 Z 分）
│   ├── regime.py           # 市场状态识别（可解释规则）
│   ├── analysis.py         # 市场温度/板块RS/历史统计
│   ├── compose.py          # 编排：facts 装配 + 规则引擎 judge/judge_market/judge_sector
│   ├── screen.py           # 选股器
│   ├── events.py           # 事件层
│   ├── newsclient.py       # 可选外部新闻 CLI 客户端（newsfeed/1，失败降级）
│   ├── quality.py          # 口径标记/单位校验/成交额折算
│   ├── calibrate.py        # 规则回测与低样本收缩
│   └── cross.py            # 跨资产对照
├── backtest/               # 历史回测引擎（阶段4）
│   ├── engine.py           # K线清洗、回测主循环、基准对齐、run_backtest
│   ├── strategy.py         # 策略协议与 buy_hold / ma_cross 示例
│   ├── portfolio.py        # 现金、持仓、T+1 冻结、平仓记录
│   ├── execution.py        # 次日开盘执行、整手/资金/涨跌停/停牌/流动性
│   ├── costs.py            # 佣金/印花税/过户费（按资产与生效日期可配置）
│   ├── metrics.py          # 收益、年化、夏普、回撤、胜率、盈亏比、换手、超额
│   ├── validation.py       # 时间序列/Walk-forward 切分与训练+验证选参
│   └── report.py           # 回测报告 docx
├── ai/                     # 可选 AI 投研辅助（阶段6）
│   ├── evidence.py         # 证据集、引文回查、claims 校验、安全降级
│   ├── provider.py         # STOCK_AI_* 环境变量与 OpenAI 兼容最小客户端
│   ├── prompts.py          # 系统护栏与新闻/公告/报告提示词
│   ├── news_analyzer.py    # 抽取式新闻摘要与事件分类
│   ├── announcement_analyzer.py  # 公告分析、财务指标抽取/结构化
│   └── report_assistant.py # facts 分层报告与文字辅助草稿
├── web/                    # 本地可视化研究台（阶段7）
│   ├── service.py          # 统一分析链的 JSON 服务与 config.json 自选/持仓读写
│   ├── server.py           # 标准库 HTTP 服务、路由、静态资源与报告下载
│   └── static/             # index.html / style.css / app.js（原生 JS + Canvas）
├── automation/             # 自动化与监控（阶段8，默认关闭）
│   ├── config.py           # 默认配置、深度合并、路径解析与安全文件名
│   ├── schedule.py         # 时间解析、到期判断、运行键、cron/launchd 模板
│   ├── store.py            # 独立状态库：runs / locks / outbox / backtest_jobs
│   ├── notify.py           # 本地通知发件箱（dry_run）
│   ├── runner.py           # 执行器：领取、重试、日志、互斥与 tick
│   ├── tasks.py            # 六类内置任务
│   └── backtest_jobs.py    # 回测参数校验、入队去重与队列执行
├── render/
│   ├── charts.py           # Pillow 图表（K线/分布/仪表/条形/柱状/多序列折线）
│   └── docx_builder.py     # docx 渲染
├── scripts/                # 辅助脚本（预热/板块快照）
├── tests/                  # 八套既有测试（158 条）+ 分层测试（unit 20 / integration 2 / regression 10 / backtest 6），统一入口为 run_all.py
├── docs/                   # 架构、数据字典、回测/验证指南、开发说明、阶段说明、测试、审计与冻结方案
├── data/                   # 本地 SQLite（.gitignore；首次运行自动创建；自动化状态 data/automation.db）
├── logs/                   # 自动化任务日志（.gitignore）
└── reports/                # 研报与自动化产物输出（.gitignore）
```

## 配置方式（`config.json`）

- `watchlist.etf` / `watchlist.stock`：观察池，元素为 `{code, name, theme}`；`theme` 用于新闻查询词与板块映射
- `watchlist.compare`：对比组，如 `{"etf:510300": ["510500"]}`
- `portfolio`：持仓列表 `[{code, name, cost, shares, note}]`（用于 `portfolio` 目标透视与账本复盘）
- `news`：外部新闻 CLI 配置（默认 `enabled=false`）；`cli` 为可执行脚本路径，需支持 `newsfeed/1` JSON 输出
- `theme_board_map`：主题名 → 东财板块代码列表（报告的主题板块相对强弱会使用）
- `rule_weights`：`calibrate --apply` 写入的可应用规则权重（仅 n>=8 的规则；低样本不自动写入），可手工调整
- `horizon_default` / `depth_default`：默认视界与深度
- `automation`：阶段8 自动化配置，默认 `enabled=false` 且六类任务均关闭；`state_db`/`log_dir`/`out_dir`、`retries`、`retry_backoff_seconds`、`lock_ttl_seconds`、`backtest_timeout_seconds`、`notify`（仅 `dry_run`）与 `tasks.*` 的 `at`/`days`/`interval_minutes`/`limit` 等均可调；旧配置缺省时自动补齐默认值

## 数据来源与合规声明

- 行情/资金/公告数据来自东方财富、腾讯、新浪的**公开网页接口**（非官方 API），随时可能变更、限流或失效；工具内置降级与显式报错，但不保证实时性与准确性。
- 代码中出现的 token 为东财网页公开字段（非个人凭证）；仓库不包含任何个人密钥、账号凭据、持仓或本地数据库。
- 本项目**仅供学习与研究使用，不构成任何投资建议**。据此操作，风险自负。
- 请遵守数据提供方的使用条款，控制请求频率，勿用于商业分发或大规模抓取。

## 测试方法

推荐使用统一入口（不依赖 pytest、无需联网）：

```bash
python3 tests/run_all.py
```

- **阶段1–8 既有测试 158 条**：`test_v2.py`（21）、`test_data_layer.py`（15）、`test_indicators_v3.py`（32）、`test_backtest.py`（26）、`test_calibration_v5.py`（19）、`test_ai_assist.py`（16）、`test_web.py`（12）、`test_automation.py`（17）。统一入口以独立子进程逐套运行，保留其原始断言与输出格式。
- **阶段9 分层测试 32 条**（标准库 `unittest`）：`tests/unit`（14，分析/事件/配置）、`tests/integration`（2，临时 SQLite → collect → docx）、`tests/regression`（10，目标/CLI、图表、docx 序号）、`tests/backtest`（6，指标/K线清洗/费用配置）。
- **阶段10 文档与版本校验 6 条**：`tests/unit/test_docs.py` 检查八份指定文档（README、CHANGELOG 与 6 份 docs）、README 九项内容与文档索引、文档最低内容量、`VERSION` 与 `CHANGELOG.md`/Web 服务版本一致，以及架构/数据字典的核心术语。
- **隔离原则**：`tests/_bootstrap.py` 与 `tests/run_all.py` 通过 `STOCK_CONFIG` 强制使用 `config.example.json`，避免读写开发者本地配置；集成测试使用临时数据库与 mock 网关，不访问行情接口、不发送通知、不安装定时器。
- **合计 196 条**。`.github/workflows/ci.yml` 在 Python 3.10 / 3.11 / 3.12 矩阵上安装依赖，先执行 `compileall` 语法检查，再显式运行文档与版本校验并运行统一入口（不访问行情接口）。测试不依赖联网；生成研报与回测报告需要联网或本地已有数据缓存。

## 已知限制

- 东财接口偶发限流（空响应/断连，可跌持续数十分钟）：行情/K线/板块/涨跌停池失败时自动降级腾讯接口；资金流无替代源，缺失时报告不渲染该节
- 连接级失败快速失败：同一主机连续 2 次失败即切换镜像主机并降级；东财存在「按路径封禁」：盘口与资金流被断开时其余接口仍正常
- 全市场快照仅东财可提供（失败时重试一次后显式报错，`archive` 退出码 2）；板块行情也仅东财，失败会出现在报告「数据质量与来源」与 errors
- 板块列表与成分依赖东财（`sector:`/`theme:`/`screen` 需等待恢复或先 `archive` 缓存板块数据）
- 全市场快照为盘中值：大盘报告成交额按已交易分钟折算全天口径（报告注明）；历史快照无法补
- 账本结算日为创建后第 h 个交易日（优先用指数日历，否则跳过周末）；未到期不结算；到期缺结算日收盘价时保持 `open/data_missing` 可重试；`review` 不用实时价，补 K 线需显式加 `--refresh`
- 规则引擎是确定性阈值规则，不替代基本面研究；`calibrate` 校准结果仅来自本工具自身账本样本，n<8 仅标注并收缩、不自动应用；当前只有板块/主题 `judge_sector` 产出规则明细，其他目标的规则级校准未覆盖
- 五维因子当前为等权 Z 分规则打分，未启用动态权重；相关性只做提示、不自动合并或去重，资金因子受 10 日窗口限制样本较短
- 标准深度目标 K 线只抓 60 根：趋势/风险因子需 60 根预热后再有 20 个 Z 样本，因此标准深度下通常只有动量/成交量可评分（覆盖率 2/5），`deep` 深度（120 根）才可覆盖趋势/风险；缺失按可用因子均分权重并显式标注，后续可考虑提高标准深度历史长度
- 市场状态用阈值规则而非机器学习，阈值未经大样本统计校准；结论中的“上涨占比”只是历史样本频率，评分不是未来收益概率，未经校准不输出成功概率
- 回测是日线、单标的、只做多近似：涨跌停按开盘价判断，停牌用缺 bar/成交量为 0 近似；不模拟盘中开板、排队、盘口深度、冲击成本、融资融券/做空；依赖前复权，未逐事件还原分红送转、配股、ST 变更、停复牌与制度切换
- 回测费用默认覆盖 2015-01-01 以后，更早日期或券商实际费率需用 `--fee-config` 显式提供；默认佣金万 2.5 最低 5 元，印花税与过户费按历史生效区间切换，T+1/整手/成交量参与率均为日线近似
- 时间序列/ Walk-forward 样本外验证用于降低参数泄漏与过拟合，但样本量有限，未做统计显著性或多重检验校正；回测收益不是未来收益概率，不构成投资保证
- 回测 CLI 默认联网刷新 K 线/基准，网络失败会显式 warn 并尝试回退本地缓存；离线复现请使用 `--no-fetch` 并确保阶段2本地库包含所需区间
- AI 辅助默认离线，外部 AI 仅在显式设置 `STOCK_AI_*` 环境变量和 `--provider env` 时调用；本机测试未配置真实模型服务，外部 provider 路径仅通过测试替身验证安全壳与降级，不代表任何特定模型的实际质量
- AI 摘要/事件分类/财务指标抽取是离线规则和正则启发式，可能漏分误分；只处理输入文本，不自动抓取完整公告、不做会计级单位/期间核验，输出必须人工复核
- AI 输出只通过“引文能在输入证据中逐字回查”校验，不能证明输入证据真实、完整或无误导；`desk.py ai` 是独立辅助报告，不修改 `run` 的确定性报告，不写行情库、账本或规则评分
- Web 研究台是本地单用户工具：无登录/权限、无 TLS，服务只允许绑定 `127.0.0.1`/`localhost`，不要通过反向代理暴露到公网；浏览器只访问同源资源
- Web 分析复用现有 `compose`/数据缓存路径，`quick` 也可能按阶段2的数据层策略刷新缓存，因此不能把 Web 当作离线保证；页面本身不调用 `run`/账本结算/校准，不新增行情库写入逻辑
- Web 股票搜索只覆盖 `config.json`、本地 `quote`/`snapshot`/`kline` 缓存和内置指数，并非全市场实时搜索；输入 6 位代码可直接进入分析
- Web 技术指标图展示 MA/RSI/MACD，由前端 Canvas 绘制（接口另外返回 BOLL 序列）；没有拖拽缩放、十字光标或分时图；行情不足/缺失时图表断线并显示缺口，不补 0
- Web 回测的 walk-forward 仅在填写 `fast_grid`/`slow_grid` 并勾选选参时进行训练+验证折选参；不填网格时按固定参数滚动测试并显式标注，样本不足会返回明确错误
- 图表中文显示依赖系统字体（自动探测 macOS/Windows/Linux 常见字体；缺失时退回 Pillow 默认字体，可能显示方块）
- 自动化交易日判断按周一至周五近似，不识别法定节假日；节假日运行时可能因无新数据而失败或数据陈旧，需要人工查看运行历史
- 自动化默认关闭且不安装系统定时器；`automate cron-template` 只输出模板，需人工确认配置后自行安装 crontab/launchd
- 本地通知发件箱不会主动推送；阶段8 仅支持 `dry_run`，真实外部通知未启用，配置其他模式会显式报错
- `watchlist_analysis` 复用既有 `compose.collect`，深度较高时可能访问公开行情接口；`report_generation` 依赖已有分析索引；`data_health` 新鲜度以 `idx:sh000001` K 线最大日期为基准
- 回测队列为单进程顺序执行，不提供分布式并发或资源配额；自动化模块不包含任何交易接口与下单逻辑
- 配置隔离 `STOCK_CONFIG` 已在数据层与测试链生效，但 `calibrate --apply` 仍写回根 `config.json`，`core/newsclient` 与 Web 默认路径也仍读根 `config.json`；使用自定义配置路径时须注意这些入口
- `facts.data_quality` 的质量汇总只覆盖本次运行时间窗口（`facts.meta.ts` 之后写入的 quality_reports/fetch_log），不包含历史质量趋势
- 回测报告第 3 节固定输出“训练/验证/测试集采用严格时间顺序”声明，即使 `--validation none` 也会出现；是否做了样本外验证应以命令参数与 JSON 摘要为准

## 风险提示

- **非投资建议**：本项目是个人学习与研究工具，所有模型结论、评分、研报与回测结果均不构成投资建议，也不构成对未来收益的承诺或保证；据此操作风险自负。
- **数据风险**：行情、资金、公告与新闻来自第三方公开接口，可能出现延迟、缺失、限流、口径变化或错误；内置降级与质量标记只能降低风险，不能保证数据实时或准确。
- **模型与回测风险**：规则、因子、市场状态、AI 摘要与回测均基于历史样本和有限假设，存在过拟合、幸存者偏差、未来函数与被市场结构变化推翻的风险；“测试通过”“回测收益”不等于策略有效或未来盈利。
- **自动化与 AI 风险**：自动化默认关闭，不安装系统定时器；本地通知不会主动外发；AI 输出必须经证据回查并人工复核；任何情况下本工具不包含真实交易接口或下单逻辑。
- **安全与合规风险**：请勿通过反向代理将本地 Web 暴露到公网；`news.cli` 指向的外部脚本拥有本机用户权限，须自行评估来源；遵守数据提供方条款，控制请求频率，不得用于商业分发或大规模抓取。

## 文档

- `docs/ARCHITECTURE.md`：系统分层、模块职责、关键数据流、存储与扩展边界
- `docs/DATA_DICTIONARY.md`：SQLite 数据库表/字段、配置键、数据对象与文件输出约定
- `docs/BACKTEST_GUIDE.md`：回测命令/API、数据与交易假设、费用、指标、报告解读与限制
- `docs/STRATEGY_VALIDATION.md`：样本外切分、Walk-forward、参数校准、稳健性检查与策略晋级流程
- `docs/DEVELOPMENT.md`：环境、运行、测试、CI、配置隔离、扩展方式与版本发布流程
- `docs/PROJECT_AUDIT.md`：阶段1源码审计原始记录与阶段10复核闭环
- `docs/v2.0-冻结方案.md`（附 PDF）：v2.0 的设计口径、数据结构与冻结决策记录
- `docs/quant-methods.md`：技术指标公式与初始化约定、五维因子定义/标准化/缺失处理、市场状态规则、结论要素
- `docs/quant-backtest.md`：阶段4回测时序与防偏差、A 股交易约束、费用生效规则、绩效指标公式、样本外/Walk-forward、报告与 CLI、测试覆盖与已知限制
- `docs/quant-calibration.md`：阶段5账本字段与生命周期、结算时点、六状态、准确率分母、规则方向、Beta(4,4) 收缩、应用门槛、旧数据兼容、测试与已知限制
- `docs/quant-ai.md`：阶段6 AI 辅助的证据模型/引文校验、新闻与公告分类、财务指标、报告分层、provider 环境变量与降级、CLI、测试与已知限制
- `docs/quant-web.md`：阶段7 本地研究台的设计选型、模块结构、10 个视图、JSON 接口、统一分析链、配置写入边界、安全头、测试与已知限制
- `docs/quant-automation.md`：阶段8 自动化边界、模块结构、六类任务、重试/日志/重复执行保护、回测队列、CLI、配置示例、定时器安装策略、测试与已知限制
- `docs/testing.md`：阶段9–10 测试体系（分层结构、统一入口、配置隔离、用例覆盖、缺陷回归、文档与版本校验、CI 矩阵与已知测试限制）
- `CHANGELOG.md`：v2.0.0 相对 v1.x 的升级记录与版本变更

## 版本与更新日志

- 当前版本：**v2.0.0**（2026-12-16）；机器可读版本号见 `VERSION`。
- 变更记录见 `CHANGELOG.md`；版本发布建议为：v1.x 原有版本维护，v2.0 完成主要架构与核心能力升级，后续新增需求进入 v2.x/下一版本并同步更新日志与本文件。

## 许可

MIT License（见 [LICENSE](LICENSE)）。
