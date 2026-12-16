# Stock Analysis 数据字典

- 适用版本：2.0.0（仓库根 `VERSION`）
- 依据：`data/database.py`（`_SCHEMA`、`_MIGRATIONS`、`SCHEMA_VERSION=3`）、`automation/store.py`、`config.example.json`、`data/normalization.py`、`data/repository.py`、`core/compose.py`、`backtest/engine.py`、`ai/*.py` 等当前代码。
- 与旧文档冲突或代码缺口集中在文末第 8 节。

## 1. 通用约定

### 1.1 日期与时间

| 形式 | 位置/用途 |
|---|---|
| `YYYY-MM-DD` | `kline.date`、`snapshot.date`、`quote.date`、`sector_daily.date`、`ledger.settle_date`、`ledger.ref_date` |
| `YYYY-MM-DD HH:MM:SS` | `ledger.created` / `settled_at`、`quality_reports.ts`、`fetch_log.ts`、`screen_runs.ts`、`runs.*`、`backtest_jobs.created` / `started` / `finished`、`meta` 中的内容日期 |
| 事件时间 | `events.ts`，CLI 约定 `YYYY-MM-DD HH:MM`（来自新闻工具时可能只有日期或其他形式） |
| 文件名时间戳 | 研报 `%Y%m%d-%H%M`；回测报告 `%Y%m%d-%H%M%S`；日志 `{task}-{YYYY-MM-DD}.log` |
| 调度 `run_key` | `manual-YYYYMMDD-HHMMSS`、`interval-<时间片>` 或日期 `YYYY-MM-DD`（按调度配置） |

日期标准化函数 `norm_date()` 将 `YYYY/MM/DD`、`YYYY.MM.DD`、带时间字符串等归一为 `YYYY-MM-DD`；无法解析返回 `None`。

### 1.2 代码、symbol 与目标

- `code6(code)`：转小写，去掉 `sh/sz/bj` 指数前缀或 `600519.SH` 后缀；指数保留 `sh/sz/bj` 前缀。
- `symbol_of(typ, code)`：指数为 `idx:sh000001`（无前缀时按首位判断：`0` 开头补 `sh`，其余补 `sz`）；其他类型为 `{typ}:{code6}`，如 `etf:510300`、`stock:600519`、`board:BK0473`。
- 数据库类型值：
  - `kline.symbol` 的 `typ` 可为 `etf`、`stock`、`idx`、`board`。
  - `snapshot.type`、`quote.type` 为 `stock`、`etf`、`board`。
  - `ledger.target` 为 `typ:code`，其中也可出现 `idx:sh000001` 和 `board:BKxxxx`。
- CLI 目标写法（`resolve_target`）：`etf:510300`、`stock:600519`、`idx:sh000001`、`market`、`portfolio`、`sector:网络安全`、`theme:量子科技`、`compare:etf:510300`。
- `events.actors`、`events.themes` 及 `theme_board_map` 使用逗号分隔/映射名称；主题名建议与 `config.theme_board_map` 的键一致。

### 1.3 复权口径

- `adjustment` 取值：`qfq`（前复权，默认）、`hfq`（后复权）、`none`（不复权）；别名：`前复权→qfq`、`后复权→hfq`、`不复权→none`、`0→none`、`1→qfq`、`2→hfq`。
- 不同口径**不做换算**，只原样标注；调用方不得混用。
- `kline` 同一 `symbol` 只保留一种复权口径；`write_kline()` 发现口径变化会先删除旧序列再写入。
- 网关 K 线备用源（腾讯）只支持 `qfq`/`none`；板块 K 线仅东财。
- 回测 `load_bars()` 要求同一标的口径一致，否则报错。

### 1.4 单位

| 数据 | 单位/口径 |
|---|---|
| 价格：`open/high/low/close/price/prev_close/iopv/ref_price/settle_price/limit_up/limit_down` | 元（ETF 为元/份） |
| 涨跌幅：`pct`、`ret_pct`、`premium`、`turnover` | 百分点（如 `1.23` 表示 +1.23%） |
| 成交额：`kline.amount`、`snapshot.amount`、`quote.data.amount`、`quote.size`、`mktcap`、`nmc`、`main_inflow`、`fflow` 各字段、`sector_daily.amount`、`main5d.main` | 亿元（东财原始值 `/1e8`；腾讯 K 线 `amount` 为 `None`） |
| 成交量：`kline.vol`、`snapshot.volume`、`quote.data.vol` | 保留数据源口径（东财为“手”）；回测 `load_bars()` 默认 `volume_multiplier=100`，把库内“手”转成 `Bar.volume` 的“股” |
| `pe`、`pb` | 倍 |
| `weight`（成分股） | 权重（源口径） |
| 回测金额/价格 | 元；`qty` 为股；`lot_size` 默认 100 股 |
| 回测收益/波动/回撤/夏普/Calmar/胜率等指标 | 小数比率（`win_rate` 为 0–1 比例；收益率 0.05 表示 5%），报告中通常按百分比展示 |
| `history.win_rate`、`market.temperature.up_ratio` 等分析字段 | 百分比（0–100） |
| 选股：`budget`、`buy_cost`、`rest` | 元；“手”=100 股；`min_amount` CLI 参数为亿元 |
| 规则评分 `judge.score` | 规则得分；板块/主题截断在 ±6，方向阈值 ±2 |
| `temperature` 评分 | 0–100（`temperature_score` 公式后截断） |
| 因子 `raw`/`z`/`score` | `raw` 保留因子原始量纲，`z` 为标准化值，`score` 为可用因子加权后的综合分 |

### 1.5 状态枚举

| 字段/对象 | 取值 | 含义 |
|---|---|---|
| 质量报告 `status` | `ok`、`ok_fallback`、`stale`、`empty`、`failed`、`format_error`（部分过滤逻辑同时兼容 `format`） | 成功、主源失败后备用源成功、陈旧、空、失败、格式错误 |
| 质量 `grade` | `A`、`B`、`C`、`D`（`grade_label` 为中文标签） | 阈值：A≥85、B≥70、C≥55、D<55 |
| `quality_reports.scope` | `kline`、`quote`、`snapshot`（代码预留其他 scope） | 质量报告作用域 |
| K 线运行元数据 `status` | `cached`、`ok`、`ok_fallback`、`empty`、`failed`、`format_error`；`stale` 为布尔 | 见 `core/data.fetch_kline` / `data/repository.fetch_kline` |
| `ledger.status` | `open`、`settled` | 未结算、已结算 |
| `ledger.settle_state` | `pending`、`settled`、`data_missing`（历史行可能为空串） | 结算处理状态 |
| `ledger.result` | `hit`、`miss`、`flat`、`neutral`、`data_missing`、`undetermined` | 命中、未命中、平盘、中性、数据缺失、无法判断；兼容旧中文值 |
| `ledger.stance` | `看多`、`看空`、`中性` | 方向倾向；`偏多/看多`→`看多`，`偏空/看空`→`看空` |
| 自动化 `runs.status` | `running`、`success`、`failed` | 任务运行状态 |
| 自动化 `backtest_jobs.status` | `pending`、`running`、`success`、`failed`、`cancelled` | 回测队列状态 |
| 自动化 `outbox.status` / `channel` | `dry_run` | 本地演练发件箱，不发送 |
| 新闻客户端 `status` | `ok`、`empty`、`failed`、`off`；`via` 为 `file`、`cli`、`none` | 新闻源状态 |
| AI 服务 `service.overall` | `off`、`used`、`degraded` | 未启用/至少一个模块用上外部 AI/降级 |
| AI provider 结果 `status` | `off`、`used`、`failed`（按代码路径；无有效 claim 时保持失败/降级） | 外部 AI 调用与证据校验结果 |
| 目标 `depth` | `quick`、`standard`、`deep` | 数据装配深度 |
| 目标 `typ` | `etf`、`stock`、`idx`、`market`、`sector`、`theme`、`portfolio`、`compare` | 支持的目标类型 |

## 2. SQLite 数据库

### 2.1 `data/market.db`

- 路径：`<项目根>/data/market.db`；`DB_PATH` 由 `data/database.py` 定义。
- `SCHEMA_VERSION = 3`，连接时执行 `PRAGMA user_version` 对齐；WAL 模式、`busy_timeout=5000`、连接 `timeout=30`。
- 建表使用 `CREATE TABLE IF NOT EXISTS`；**除主键自动生成的唯一索引外，当前 schema 没有额外业务索引**（见第 6 节）。
- 所有表在连接时自动创建并幂等迁移。

#### 2.1.1 `kline`

主键 `(symbol, date)`；日 K 线缓存。

| 列 | 类型 | 约束/默认 | 说明 |
|---|---|---|---|
| `symbol` | TEXT | NOT NULL，PK | `{typ}:{code}`，如 `etf:510300`、`idx:sh000001`、`board:BK0473` |
| `date` | TEXT | NOT NULL，PK | 交易日期 `YYYY-MM-DD` |
| `open` | REAL | | 开盘价 |
| `close` | REAL | | 收盘价 |
| `high` | REAL | | 最高价 |
| `low` | REAL | | 最低价 |
| `vol` | REAL | | 成交量（源口径，东财为手） |
| `amount` | REAL | | 成交额（亿元；腾讯备用源为 `None`） |
| `pct` | REAL | | 涨跌幅（%） |
| `source` | TEXT | DEFAULT `''` | `eastmoney` / `tencent` / `sina` / `legacy` 等 |
| `adjustment` | TEXT | DEFAULT `'qfq'` | `qfq` / `hfq` / `none` |
| `fetched_at` | TEXT | DEFAULT `''` | 抓取时间 `YYYY-MM-DD HH:MM:SS` |

写入：`data.repository.write_kline()`（`INSERT OR REPLACE`）；读取：`read_kline()`。DB 列名与标准化对象的映射：`date↔trade_date`、`vol↔volume`。

#### 2.1.2 `snapshot`

主键 `(date, type, code)`；每日全市场快照归档（`desk.py archive`）。

| 列 | 类型 | 约束/默认 | 说明 |
|---|---|---|---|
| `date` | TEXT | NOT NULL，PK | 快照日期 |
| `type` | TEXT | NOT NULL，PK | `stock` / `etf` / `board` |
| `code` | TEXT | NOT NULL，PK | 6 位代码（指数前缀不适用） |
| `name` | TEXT | | 名称 |
| `price` | REAL | | 价格 |
| `pct` | REAL | | 涨跌幅（%） |
| `volume` | REAL | | 成交量（源口径） |
| `amount` | REAL | | 成交额（亿元） |
| `turnover` | REAL | | 换手率（%） |
| `pe` | REAL | | 市盈率 |
| `pb` | REAL | | 市净率 |
| `mktcap` | REAL | | 总市值（亿元） |
| `nmc` | REAL | | 流通市值（亿元） |
| `main_inflow` | REAL | | 主力净流入（亿元） |
| `extra` | TEXT | | 源扩展字段（JSON 字符串，如板块成分附加信息） |
| `source` | TEXT | DEFAULT `''` | 数据源 |
| `fetched_at` | TEXT | DEFAULT `''` | 抓取时间 |

写入后 `meta.last_snapshot` 记录最近一次归档日期。`facts.market.temperature` 与 `core/screen.py` 使用该表的股票/板块快照。

#### 2.1.3 `quote`

主键 `(date, type, code)`；单标的盘口落库。

| 列 | 类型 | 约束/默认 | 说明 |
|---|---|---|---|
| `date` | TEXT | NOT NULL，PK | 日期 |
| `type` | TEXT | NOT NULL，PK | `stock` / `etf` / `board` |
| `code` | TEXT | NOT NULL，PK | 代码 |
| `name` | TEXT | | 名称 |
| `price` | REAL | | 最新价 |
| `prev_close` | REAL | | 昨收 |
| `open` | REAL | | 今开 |
| `high` | REAL | | 最高 |
| `low` | REAL | | 最低 |
| `pct` | REAL | | 涨跌幅（%） |
| `iopv` | REAL | | ETF 参考净值（IOPV） |
| `premium` | REAL | | ETF 溢价（%） |
| `size` | REAL | | 规模（亿元） |
| `data` | TEXT | | JSON：`main5d`（`[{date, main}]`，近 5 日主力，单位亿元）、`limit_up`、`limit_down`、`vol`、`amount`、`turnover` |
| `ts` | TEXT | | 数据源行情时间 |
| `source` | TEXT | DEFAULT `''` | 数据源 |
| `fetched_at` | TEXT | DEFAULT `''` | 抓取时间 |

#### 2.1.4 `ledger`

主键 `id`（自增）；决策账本。

| 列 | 类型 | 约束/默认 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK AUTOINCREMENT | 账本编号 |
| `created` | TEXT | NOT NULL | 登记时间（`YYYY-MM-DD HH:MM:SS`） |
| `horizon` | TEXT | | 展望交易日数（写入整数） |
| `target` | TEXT | NOT NULL | `typ:code`，如 `etf:510300`、`idx:sh000001`、`board:BK0473` |
| `stance` | TEXT | NOT NULL | `看多` / `看空` / `中性` |
| `conditions` | TEXT | | 成立条件 JSON 数组（来自 `judge.conditions`） |
| `invalidation` | TEXT | | 失效/反证条件 JSON 数组（来自 `judge.refutes`） |
| `ref_price` | REAL | | 参考价（决策时点的盘口价或收盘价）；可能为 `NULL` |
| `settle_date` | TEXT | | 结算日 `YYYY-MM-DD`（创建日后第 `horizon` 个交易日） |
| `status` | TEXT | DEFAULT `'open'` | `open` / `settled` |
| `settle_price` | REAL | | 结算日收盘价 |
| `result` | TEXT | | `hit` / `miss` / `flat` / `neutral` / `data_missing` / `undetermined` |
| `note` | TEXT | | 结算说明或错误说明 |
| `rules` | TEXT | | 规则明细 JSON：`[{name, side, weight}]`（仅板块/主题规则引擎产出） |
| `ref_date` | TEXT | | 参考价所属交易日 |
| `regime` | TEXT | | 决策时市场状态标签（来自 `facts.regime.label`，缺省 `未知`） |
| `ret_pct` | REAL | | 结算收益率（%）=（结算价/参考价 − 1）×100 |
| `settle_source` | TEXT | | `kline_close` 或 `sector_daily_close` |
| `settled_at` | TEXT | | 实际结算处理时间 |
| `settle_state` | TEXT | DEFAULT `''` | `pending` / `settled` / `data_missing` |

说明：

- 结算方向：`看多` 时 `ret_pct>0` 为 `hit`、`<0` 为 `miss`；`看空` 时方向相反；`中性` 结算为 `neutral`；`|ret_pct|` 极小时为 `flat`；无法判断为 `undetermined`；缺数据为 `data_missing`。
- `review` 只结算 `status='open'` 且 `settle_date <= 截止日` 的记录；`settle_state='data_missing'` 的记录仍保持 `open`，待下次尝试。
- 同一目标同日不重复登记；`market` 登记为 `idx:sh000001`，板块/主题登记为主板块 `board:代码`；`portfolio`、`compare` 不登记。

#### 2.1.5 `cache`

主键 `key`；键值缓存（JSON 文本 + 秒级时间戳）。

| 列 | 类型 | 说明 |
|---|---|---|
| `key` | TEXT PK | 缓存键，如 `quote:{typ}:{code}:{date}`、板块列表/成分相关键 |
| `value` | TEXT | JSON 序列化值 |
| `ts` | REAL | 写入时间（Unix 秒）；`cache_get(conn, key, ttl=...)` 按 TTL 判断过期 |

缓存内容不生成独立文件；缓存来源包括盘口、板块列表/成分等。

#### 2.1.6 `meta`

| 列 | 类型 | 说明 |
|---|---|---|
| `key` | TEXT PK | 元数据键；当前使用 `last_snapshot`（最近快照日期） |
| `value` | TEXT | 值（字符串） |

#### 2.1.7 `sector_daily`

主键 `(sector_code, date)`；板块每日快照。

| 列 | 类型 | 说明 |
|---|---|---|
| `sector_code` | TEXT NOT NULL，PK | `BKxxxx` |
| `name` | TEXT | 板块名称 |
| `typ` | TEXT | `industry` / `concept` |
| `date` | TEXT NOT NULL，PK | 日期 |
| `open`、`high`、`low`、`close` | REAL | 板块指数 OHLC |
| `pct` | REAL | 涨跌幅（%） |
| `amount` | REAL | 成交额（亿元） |
| `turnover` | REAL | 换手率（%，优先取板块列表值，否则盘口值） |
| `main_inflow` | REAL | 主力净流入（亿元） |
| `up_cnt`、`down_cnt` | INTEGER | 上涨/下跌家数 |
| `leader`、`leader_code`、`leader_pct`、`leader_lbc` | TEXT/TEXT/REAL/INTEGER | 领涨股名称/代码/涨幅/连板数 |

写入方：`core/compose.py` 的 `_sector_view()`，在实时（非 quick）分析板块/主题目标时，用当日盘口与板块列表 upsert 当前日期一行；目前不做历史回填自动任务。

#### 2.1.8 `sector_members`

主键 `(sector_code, stock_code)`；板块成分（当前为**预留表**，代码中没有写入路径；成分股在分析时实时获取）。

| 列 | 类型 | 说明 |
|---|---|---|
| `sector_code` | TEXT NOT NULL，PK | 板块代码 |
| `stock_code` | TEXT NOT NULL，PK | 股票代码 |
| `name` | TEXT | 名称 |
| `weight` | REAL | 权重 |
| `in_date` | TEXT | 纳入日期 |
| `out_date` | TEXT | 剔除日期 |

#### 2.1.9 `concept_tags`

主键 `(stock_code, tag)`；概念标签（**预留表，当前无写入路径**）。

| 列 | 类型 | 说明 |
|---|---|---|
| `stock_code` | TEXT NOT NULL，PK | 股票代码 |
| `tag` | TEXT NOT NULL，PK | 概念标签 |
| `source` | TEXT | 来源 |
| `confidence` | REAL | 置信度 |
| `updated_at` | TEXT | 更新时间 |

#### 2.1.10 `events`

主键 `id`（自增）；事件库。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 事件 ID |
| `ts` | TEXT NOT NULL | 事件时间 |
| `title` | TEXT | 标题（`ts + title` 在代码层做幂等） |
| `url` | TEXT | 链接 |
| `source` | TEXT | 来源（`manual`、新闻工具等） |
| `actors` | TEXT | 主体（逗号分隔） |
| `themes` | TEXT | 主题（逗号分隔） |
| `polarity` | INTEGER | 情感极性：-1 利空 / 0 中性 / +1 利好 |
| `confidence` | REAL | 置信度 0–1 |
| `summary` | TEXT | 摘要 |
| `created_at` | TEXT | 入库时间 |

表无唯一索引，幂等由 `core/events.add_event()` 在代码中检查（相同 `ts` + `title` 跳过）。

#### 2.1.11 `event_reactions`

主键 `(event_id, theme)`；事件主题反应（**预留表，当前无写入路径**；`topic` 反应由 `core/events.theme_reactions()` 用缓存 K 线即时计算）。

| 列 | 类型 | 说明 |
|---|---|---|
| `event_id` | INTEGER NOT NULL，PK | 事件 ID |
| `theme` | TEXT NOT NULL，PK | 主题 |
| `window` | INTEGER | 观察窗口（交易日） |
| `avg_pct` | REAL | 平均涨跌幅（%） |
| `hit_rate` | REAL | 上涨占比 |
| `sample_n` | INTEGER | 样本数 |

#### 2.1.12 `screen_runs`

主键 `id`（自增）；选股运行记录。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 记录 ID |
| `ts` | TEXT | 运行时间 |
| `params_json` | TEXT | 参数 JSON：`sector`、`board_code`、`board_name`、`budget`、`boards`、`topn`、`min_amount`、`n_pool` |
| `result_json` | TEXT | 选股结果数组 JSON（行结构见第 4.4 节） |

#### 2.1.13 `quality_reports`

主键 `id`（自增）；数据质量评分报告。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 报告 ID |
| `ts` | TEXT NOT NULL | 生成时间 |
| `scope` | TEXT NOT NULL | `kline` / `quote` / `snapshot` 等 |
| `target` | TEXT NOT NULL | 规范 symbol（K线/盘口）或 `{typ}:{date}`（快照、板块） |
| `status` | TEXT | 质量状态（见 1.5） |
| `score` | REAL | 0–100 分 |
| `grade` | TEXT | A/B/C/D |
| `source` | TEXT | 数据源 |
| `adjustment` | TEXT | 复权口径（K 线相关） |
| `payload` | TEXT | 评分明细 JSON：`components`（完整性/及时性/一致性/可靠性）、`issues`、`grade_label`；K 线还含 `n`、`checks`、`stale_days`、`completeness` 等，运行上下文可能附加 `attempts/provider` |

写入：`data.repository.save_quality()`；`quality_summary(conn, since_ts)` 会把 C/D 级报告汇总成 `warnings`。

#### 2.1.14 `fetch_log`

主键 `id`（自增）；数据源尝试日志。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 日志 ID |
| `ts` | TEXT NOT NULL | 时间 |
| `scope` | TEXT | `kline` / `quote` / `snapshot` / `fflow` 等 |
| `target` | TEXT | 目标 |
| `provider` | TEXT | 数据源名称 |
| `status` | TEXT | 单次尝试状态（`ok`、`ok_fallback`、`failed`、`empty`、`format_error` 等） |
| `detail` | TEXT | 错误/降级明细 |

`facts.data_quality.fetches` 只保留失败/空/格式错误/来源切换相关记录。

### 2.2 `data/automation.db`

自动化独立状态库（`automation/store.py` 建表，`CREATE TABLE IF NOT EXISTS`）。当前没有 `user_version` 或 schema 版本字段；只存在一个显式索引：`idx_backtest_jobs_fp(fingerprint, status)`。

#### 2.2.1 `runs`

主键 `(task, run_key)`；一次任务运行记录。

| 列 | 类型 | 说明 |
|---|---|---|
| `task` | TEXT NOT NULL，PK | 任务名（如 `market_update`） |
| `run_key` | TEXT NOT NULL，PK | 重复执行保护键（调度日/手动时间戳/interval 时间片） |
| `status` | TEXT NOT NULL | `running` / `success` / `failed` |
| `attempts` | INTEGER NOT NULL DEFAULT 0 | 尝试次数 |
| `created` | TEXT NOT NULL | 创建时间 |
| `started`、`finished` | TEXT | 开始/结束时间 |
| `duration_ms` | INTEGER | 耗时（毫秒） |
| `summary` | TEXT | 结果摘要（文本/JSON） |
| `error` | TEXT | 错误信息 |
| `log_path` | TEXT | 日志文件路径 |

#### 2.2.2 `locks`

主键 `task`；任务互斥租约。

| 列 | 类型 | 说明 |
|---|---|---|
| `task` | TEXT PK | 任务名 |
| `run_key` | TEXT NOT NULL | 持锁的 run_key |
| `owner` | TEXT NOT NULL | 持有者标识（进程/主机相关） |
| `pid` | INTEGER | 进程号 |
| `acquired` | REAL NOT NULL | 获取时间（Unix 秒） |
| `expires` | REAL NOT NULL | 过期时间（Unix 秒），默认租约 7200 秒（可配置） |

#### 2.2.3 `outbox`

主键 `id`（自增）；本地通知发件箱（仅演练）。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 通知 ID |
| `ts` | TEXT NOT NULL | 生成时间 |
| `kind` | TEXT NOT NULL | 通知类型（任务自定义） |
| `severity` | TEXT NOT NULL | 严重度，如 `warning` / `error` |
| `title` | TEXT NOT NULL | 标题 |
| `body` | TEXT | 正文 |
| `channel` | TEXT NOT NULL | 当前固定 `dry_run` |
| `status` | TEXT NOT NULL | 当前固定 `dry_run` |
| `dedupe_key` | TEXT UNIQUE | 去重键；重复不会重复入箱 |
| `payload` | TEXT | 附加 JSON |

#### 2.2.4 `backtest_jobs`

主键 `id`（自增）；回测任务队列。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 任务 ID |
| `fingerprint` | TEXT NOT NULL | 参数指纹，用于同参数去重 |
| `params` | TEXT NOT NULL | 回测参数 JSON |
| `status` | TEXT NOT NULL | `pending` / `running` / `success` / `failed` / `cancelled` |
| `created` | TEXT NOT NULL | 创建时间 |
| `started`、`finished` | TEXT | 开始/结束时间 |
| `exit_code` | INTEGER | 回测进程/调用退出码 |
| `result` | TEXT | 结果摘要 JSON 或错误文本 |
| `error` | TEXT | 失败原因 |
| `log_path` | TEXT | 日志路径 |

索引：`CREATE INDEX IF NOT EXISTS idx_backtest_jobs_fp ON backtest_jobs(fingerprint, status)`。提交时相同 `fingerprint` 且仍在队列中的任务会按实现去重（`--force` 可强制入队）；队列单进程执行、不并发、不做交易。

## 3. 配置文件 `config.json`

- 定位顺序见 1.2 和第 6 节：`STOCK_CONFIG` 环境变量（相对路径按项目根解析）→ 根目录 `config.json` → `config.example.json`。
- 下列默认值取自 `config.example.json`（2026-12-16 版本）；配置没有 schema 版本号字段。
- `core/compose.py` 在导入时加载配置为 `CFG`；配置变更需重启进程。
- `news` 节点在 `core/newsclient.py` 中另有代码级默认（`enabled=True` 等），但示例配置为 `false`，即示例默认不抓新闻。

### 3.1 顶层键

| 键 | 默认值 | 说明 |
|---|---|---|
| `watchlist.etf` | `[{code:"510300",name:"沪深300ETF",theme:"宽基"}, {code:"510500",name:"中证500ETF",theme:"宽基"}]` | ETF 自选（Web/自动化使用；`theme` 用于新闻查询） |
| `watchlist.stock` | `[{code:"600519",name:"贵州茅台",theme:"白酒"}, {code:"688981",name:"中芯国际",theme:"半导体"}]` | 股票自选 |
| `watchlist.compare` | `{"etf:510300":["510500"]}` | 同类对比映射：键 `typ:code` → 对比代码列表 |
| `portfolio` | `[]` | 持仓数组；元素实际读取 `code`、`name`、`cost`、`shares`（已按 ETF 处理） |
| `horizon_default` | `5` | 默认展望交易日数 |
| `depth_default` | `"standard"` | 默认装配深度（CLI 默认同为 standard） |
| `news.enabled` | `false` | 是否调用外部新闻工具 |
| `news.cli` | `"news/news.py"` | 新闻 CLI 路径（相对项目根） |
| `news.timeout` | `25` | 子进程超时（秒） |
| `news.n` | `8` | 最大新闻条数 |
| `news.max_queries` | `2` | 最大查询词数 |
| `news.source` | `"all"` | 传给新闻工具的 source 参数 |
| `theme_board_map` | 17 个主题 → BK 代码列表（见下） | 主题到东财板块的映射 |
| `rule_weights` | `{}` | 规则名 → 权重；`calibrate --apply` 写入，`judge_sector` 读取，缺省 1.0 |

`theme_board_map` 键：`半导体`、`券商`、`银行`、`军工`、`医药`、`白酒`、`光伏`、`通信`、`计算机`、`传媒`、`汽车`、`软件`、`消费电子`、`机器人`、`人工智能`、`网络安全`、`量子科技`。值为板块代码数组，例如 `半导体: ["BK1036","BK1325","BK1326","BK1330","BK1331"]`、`银行: ["BK0475","BK1283"]`。

### 3.2 `automation` 节点

| 键 | 默认值 | 说明 |
|---|---|---|
| `enabled` | `false` | 总开关；关闭时非 dry-run 的 tick 不执行任务 |
| `state_db` | `"data/automation.db"` | 状态库路径（相对项目根解析） |
| `log_dir` | `"logs/automation"` | 日志目录 |
| `out_dir` | `"reports/automation"` | 产物目录 |
| `retries` | `2` | 失败重试次数（不含首次） |
| `retry_backoff_seconds` | `30` | 重试退避（秒） |
| `lock_ttl_seconds` | `7200` | 任务租约锁 TTL（秒） |
| `backtest_timeout_seconds` | `1800` | 回测队列任务超时（秒） |
| `notify.enabled` | `true` | 是否写发件箱 |
| `notify.mode` | `"dry_run"` | 仅 `dry_run`/`file` 允许，其他值显式报错 |
| `notify.lookback_hours` | `24` | 通知回看窗口（小时） |

#### 任务默认配置（`automation.tasks.*`）

| 任务 | 默认配置 |
|---|---|
| `market_update` | `enabled:false`、`at:"16:10"`、`days:"mon-fri"`、`trading_day_only:true`、`n:120`、`index_codes:["sh000001","sh000300"]`、`include_snapshot:false` |
| `watchlist_analysis` | `enabled:false`、`at:"16:30"`、`days:"mon-fri"`、`trading_day_only:true`、`depth:"quick"`、`horizon:5`、`budget:30.0` |
| `data_health` | `enabled:false`、`interval_minutes:60`、`check_freshness:true`、`notify_on_failure:true` |
| `anomaly_alert` | `enabled:false`、`at:"16:45"`、`days:"mon-fri"`、`trading_day_only:true`、`min_grade:"C"`、`stale_days:1`、`lookback_hours:24` |
| `report_generation` | `enabled:false`、`at:"17:00"`、`days:"mon-fri"`、`trading_day_only:true` |
| `backtest_dispatch` | `enabled:false`、`interval_minutes:30`、`limit:1` |

代码级默认探针 `DEFAULT_PROBES`（配置没有 `probes` 键时生效）：

1. `kline` 上证指数 `idx:sh000001`，`n=5`，`critical=true`；
2. `kline` 沪深300ETF `etf:510300`，`n=5`，`critical=false`；
3. `quote` 沪深300ETF `etf:510300`，`tries=2`，`critical=false`。

合并规则：`automation` 与默认值深度合并；`tasks.<task>` 逐项合并；用户若提供 `probes` 则整体覆盖默认探针。`auto_common` 的 `--config` 可指定配置文件；未指定时使用 `cfg_path()`。

## 4. 核心数据对象

### 4.1 K 线行与元数据

| 形态 | 字段 |
|---|---|
| SQLite 行（`kline`） | `symbol, date, open, close, high, low, vol, amount, pct, source, adjustment, fetched_at` |
| 标准化行（`normalize_kline_row`） | `symbol, trade_date, open, high, low, close, volume, amount, pct, source, adjustment, fetched_at` |
| 回测 `Bar` | `date, open, high, low, close, volume, amount, pct, source, adjustment, limit_up, limit_down` |
| `kline_meta`（运行期） | `status, provider, note, quality, attempts, refreshed, stale`；`quality` 为最近一次质量报告字典；读取缓存时有 `status="cached"`，失败时保留旧数据并 `stale=true`，引擎拒绝/异常时给出状态说明 |

`normalize_kline` 的 issue code：`missing_date`、`duplicate_date`、`missing_ohlc`、`bad_ohlc`、`missing_close`、`invalid_volume` 等（以代码为准）。无效 OHLC 行在回测中跳过，不以 0 填充。

### 4.2 盘口与快照对象

- **盘口规范对象**（`normalize_quote` 输出，`quote` 表列是其拆分存储）：
  `code, name, price, prev_close, open, high, low, pct, vol, amount, turnover, limit_up, limit_down, iopv, premium, size, main5d[{date,main}], ts, source, fetched_at`。
  `size`/`main5d.main` 单位为亿元；`premium` 为百分比。
- **快照规范行**（`normalize_snapshot_row` 输出，对应 `snapshot` 表列）：
  `type, code, name, price, pct, volume, amount, turnover, pe, pb, mktcap, nmc, main_inflow, extra, source, fetched_at`；`extra` 为 JSON 字符串。

### 4.3 facts 对象（`desk.py facts` / `compose.collect`）

外壳（`desk.py facts` 输出）：

```json
{
  "target": "etf:510300",
  "asof": "2026-12-16 15:05:00",
  "basis": "close",
  "source": "eastmoney+tencent",
  "errors": [],
  "data": {"...": "collect() 返回的 facts"}
}
```

外壳字段由 `desk.py` 拼装：`target` 为用户输入，`asof=facts.meta.ts`，`basis`/`source` 为固定字符串；`facts.json` 接口消费这个外层（`ai.unpack_facts` 也兼容内层）。`data` 顶层：

| 键 | 字段/说明 |
|---|---|
| `meta` | `typ, code, name`（`compare` 还含 `sub`）、`depth, horizon, ts`；`quality.stamp` 额外写入 `asof, basis, source`；盘口返回名称时可能补 `title` |
| `stamp` | `{asof, basis, source}`；`basis` 目前固定 `close`，`source` 固定 `eastmoney+tencent` |
| `errors` | 字符串数组：接口异常、降级/失败、单位校验、板块数据不足等 |
| `market` | `{temperature, label, indices, zt_pools}`；`depth=deep` 且 market 目标时还有 `idx_rows, zt_stats`；实时市场目标可能有 `amount_live, amount_est` |
| `target` | 仅 `etf/stock/idx`：`{kline[], kline_meta{}, quote{}, indicators{}, fflow[], premium}`；`market/portfolio/compare` 为 `{}` |
| `sector` | 仅 `sector/theme`：`{code, name, btyp, kline[], quote{}, indicators{}, fflow[], list{}, members[], zt{}, theme_boards[], sh_pct?}` |
| `factors` | 五维因子对象或 `null` |
| `regime` | 市场状态对象或 `null` |
| `theme` | `{rows: [{name, pct, pct5, boards, detail[]}]}`：按 `theme_board_map` 聚合的主题强弱 |
| `news` | `{target:[], market:[]}`，若调用新闻客户端还会并入 `items[], status, providers[], note, asof, query[], via` 等 |
| `compare` | `{rows: [{code, name, pct, premium, pct5, pct20}]}` |
| `history` | 历史相似形态统计或 `null`（仅 deep） |
| `portfolio` | 持仓透视对象或 `null`（仅 `portfolio` 目标） |
| `events` | 匹配到的事件行数组（`events` 表结构） |
| `event_reactions` | 主题反应即时计算结果数组（`theme, boards, sample, avg_pct, min, max` 等） |
| `judge` | 规则判断 `{lean, score, conditions[], refutes[]}`；`judge_sector` 还含 `rules[]`；补齐后含 `basis, risks, valid_conditions, data_quality_note, note` |
| `conclusion` | `{judgement, support[], risks[], conditions[], refutes[], data_quality[], note}` |
| `data_quality` | `{reports:[{scope,target,status,score,grade,source,issues}], warnings[], fetches:[{scope,target,provider,status,detail}], min_score, n_reports}` |

#### 4.3.1 市场温度 `market.temperature`（`market_temperature` 返回值）

`date, total, up, down, flat, up_ratio, limit_up, limit_down, limit_up_main, limit_up20, limit_down_main, limit_down20, total_amount, main_inflow, missing{pct,amount,main_inflow}, buckets, score, max_lbc, zb_rate`。

- `up_ratio` 为百分比；`total_amount`/`main_inflow` 单位为亿元（来自 `snapshot` 股票行）。
- `missing` 统计缺主要字段的行数；`buckets` 为 2% 涨跌幅分桶；`score` 由 `temperature_score()` 计算（0–100）。
- 温度标签 `temperature_label(score)`：≥75 过热、≥60 偏热、≥40 中性、≥25 偏冷、否则冰点。
- 市场目标实时运行时，会用上证/深证指数成交额折算全天口径并重算 `label`，附加 `amount_live`、`amount_est`。

#### 4.3.2 指标对象 `indicators`（`core.indicators.summarize`）

`last, ma5, ma10, ma20, ma60, pct_1d, pct_5d, pct_20d, pct_60d, rsi6, rsi14, boll_up, boll_mid, boll_lo, boll_pos, dif, dea, hist, k, d, j, atr, vol_ratio, high_60, low_60, pos_60, rsi_pos, trend, trend_score, adx, di_plus, di_minus, vwap20, hv20, mdd60, roc5, roc20, atr_pct`。

百分比类字段（`pct_*`、`atr_pct`、`boll_pos`、`pos_60`、`rsi_pos` 等）为百分点/百分比；无数据返回 `{}` 或 `None`。

#### 4.3.3 五维因子对象 `factors`（`core.factors.compute`）

```text
{label, asof, n_rows, score,
 coverage{available, total, missing[{factor,name,reason}]},
 factors{key: {name, formula, source, period, direction, missing, raw, z,
              available, sample, window, min_obs, standardization, weight, contribution}},
 corr[{a,b,r}], high_corr, weights, method, z_window, min_obs}
```

因子键：`trend`（趋势）、`momentum`（动量）、`volume`（量能）、`fund`（资金）、`risk`（风险）。可用因子按可用数量加权，缺失因子不填 0；`high_corr` 为 `|r|≥0.8` 的高相关组合。该对象是分析展示/评分素材，不直接参与回测信号。

#### 4.3.4 市场状态对象 `regime`（`core.regime.detect`）

`{label, trend, label_name, metrics{close, ma20, ma60, adx, di_plus, di_minus, hv20, atr_pct}, rule, evidence[]}`；`label` ∈ `高波动市场`、`上升趋势`、`下降趋势`、`震荡市场`、`震荡`（不含数据不足时为 `数据不足`），`trend` ∈ `未知/波动/上升/下降/震荡`（以代码常量为准）。阈值：高波动为 HV20≥40% 或 ATR%≥5%；趋势需 ADX14≥20、MA20 与 MA60 关系、收盘与 MA20 关系、DI 方向；K 线不足 60 根为数据不足。

#### 4.3.5 历史相似形态 `history`（`core.analysis.history_stats`）

`{n, similar[{corr, fwd_pct}], fwd_avg, fwd_median, win_rate, worst, best, pct5_dist{mean,p50,p90,p10}}`；样本不足时仅 `{n, similar: []}`。`win_rate` 为百分比。仅 `deep` 深度的 ETF/个股/指数/板块/主题提供。

#### 4.3.6 持仓对象 `portfolio`

```text
{rows: [{code, name, cost, price, mv, pnl, pnl_pct}],
 total_cost, total_mv, pnl?, pnl_pct?}
```

`total_cost/total_mv` 为汇总成本/市值（价格缺失时市值为 `None`，汇总按 0 计）；只有在 `total_cost` 非 0 时返回 `pnl`、`pnl_pct`。

#### 4.3.7 判断结论 `judge` / `conclusion`

- `judge` 初始由规则引擎产出：`lean` ∈ `偏多/偏空/中性/数据不足`、`score`、`conditions[]`、`refutes[]`；`judge_sector` 另有 `rules=[{name, side, weight}]`（`side` ∈ `cond/refute`）。
- `_enrich_conclusion` 给 `judge` 追加 `basis`（=conditions）、`risks`、`valid_conditions`、`data_quality_note[]`、`note`，并生成 `conclusion` 对象：
  - `judgement`：`{lean}（评分 {score}）`
  - `support`：规则支持依据
  - `risks`：regime/波动/回撤/RSI/溢价/历史等风险提示（最多 5 条）
  - `conditions`：成立/观察条件（按多空与阈值生成）
  - `refutes`：反证条件
  - `data_quality`：质量报告数量、最低分、降级提示
  - `note`：非概率声明与历史统计口径说明

### 4.4 选股对象（`core/screen.py`）

`screen()` 返回 `(rows, params)`；结果行是快照字段与计算字段的合并：

- 来自快照：`type, code, name, price, pct, volume, amount, turnover, pe, pb, mktcap, nmc, main_inflow, extra, source, fetched_at`；
- 计算字段：`board`（主板/创业板/科创板/北交所判断）、`buy_total`（一手买入总成本，元）、`pct5`、`pct20`、`rsi`（腾讯 K 线因子）、`score`、`lots`（可买手数）、`buy_cost`（买入成本，元）、`rest`（剩余预算）。
- 实际打分公式：`score = pct*0.2 + pct5*0.5 + pct20*0.3`（未使用 RSI/换手/PE/市值/主力净流入；README 已在阶段10更正为“3 因子综合动量排序”）。
- `params`：`sector, board_code, board_name, budget, boards, topn, min_amount, n_pool`；运行记录写入 `screen_runs`。

### 4.5 回测对象（`backtest/`）

#### 4.5.1 `BacktestConfig`

| 字段 | 默认 | 说明 |
|---|---|---|
| `initial_cash` | `100000.0` | 初始资金（元） |
| `slippage_bps` | `5.0` | 滑点（基点） |
| `fee_schedule` | `None` | 费用规则对象；`None` 时使用 `FeeSchedule()`（佣金、最低佣金、过户费、印花税，按生效日期） |
| `lot_size` | `100` | 每手股数 |
| `max_participation` | `0.1` | 单日成交量最大参与率 |
| `require_volume` | `True` | 缺成交量时是否拒单 |
| `risk_free_rate` | `0.0` | 年化无风险利率（小数） |
| `annual_days` | `252` | 年化交易日数 |

#### 4.5.2 `BacktestResult.to_dict()` 字段

| 键 | 说明 |
|---|---|
| `strategy_name`、`strategy_params` | 策略名与参数 |
| `start_date`、`end_date` | 交易起止日期 |
| `data_start`、`data_end` | 数据起止日期（含预热） |
| `n_rows`、`n_trade_days` | K 线根数、交易日数 |
| `equity_curve`、`drawdown_curve` | 逐日权益/回撤点（引擎生成） |
| `orders` | 订单字典数组（见 4.5.3） |
| `trades`、`closed_trades` | 成交数组、已平仓交易数组（成交字段见 4.5.3） |
| `positions` | 期末持仓快照数组 |
| `metrics` | 绩效指标字典（见 4.5.4） |
| `benchmark_curve`、`benchmark_metrics` | 基准权益曲线与指标，可为 `null` |
| `data_meta` | 数据元信息：`symbol, requested_n, rows, n_bars, n_invalid, issues, sources, adjustments, start, end, volume_unit, volume_multiplier, volume_missing_rows, calendar_used` |
| `assumptions` | 假设：`signal_timing`（T 日收盘出信号）、`execution`（T+1 开盘 ± 滑点）、`t_plus_1`、`lot_size`、`price_limit_pct`、`price_tick`、`max_participation`、`require_volume`、`slippage_bps`、`initial_cash`、`risk_free_rate`、`annual_days`、`benchmark_symbol`、`fee_rules`、`instrument` |
| `limitations` | 局限性字符串数组（日线/单标的、只做多、T+1 近似、成交量约束、未模拟事件、复权非 POS、基准对齐等） |

#### 4.5.3 订单/成交字段

- 订单（`Order.to_dict()`）：`order_id, symbol, decision_date, exec_date, side, qty, filled_qty, fill_price, status, reject_reason, message, target_weight, partial, reason`；有费用时附加 `fees`（费用明细字典）。
- 成交（`Trade.to_dict()`）：`order_id, symbol, date, side, qty, price, notional, commission, stamp_duty, transfer_fee, fees, cash_flow, reason`。
- 拒单原因（`reject_reason`）常见值：`limit_up`、`limit_down`、`missing_volume`、`suspended`、`insufficient_position`、`t_plus_1`、`invalid_side`、`invalid_qty` 等（以 `execution.py` 常量为准）。
- 订单 `status`：`pending`、`filled`、`partial`、`rejected` 等；`side` 为 `buy`/`sell`。

#### 4.5.4 绩效指标 `metrics`（`METRIC_KEYS`）

`start_date, end_date, n_periods, initial_cash, final_equity, total_return, annualized_return, annualized_volatility, sharpe, max_drawdown, max_drawdown_abs, max_drawdown_pct, peak_date, trough_date, calmar, trade_count, fill_count, win_rate, average_win, average_loss, average_loss_abs, profit_loss_ratio, turnover, average_exposure, benchmark_return, excess_return, risk_free_rate, annual_days`。

收益/波动/回撤/权重比等除特别说明外为小数比率；`win_rate` 为 0–1；`trade_count` 为已平仓交易数，`fill_count` 为成交笔数。

#### 4.5.5 样本外验证输出（`backtest/validation.py`）

- `time_series`：`{method:"time_series", ratios{train,validation,test}, ranges{train/validation/test:{start,end,n_bars}}, segments[{name,start,end,n_bars,metrics}], results{train,validation,test}, split}`。
- `walk_forward`：`{method:"walk_forward", config{train_size,validation_size,test_size,step_size,expanding}, folds[{fold,ranges,params,selection{best_score,candidates},metrics}], results, aggregate}`；`aggregate` 含 `folds, positive_folds, aggregate_test_return`。
- 参数选择（`--optimize`）：只在训练+验证段回测，按 `--metric`（默认 `sharpe`）选最优点；无验证段、无候选取不出指标等会报错。
- `desk.py backtest --json` 输出机器可读摘要（包含结果与验证摘要，具体字段以 `cmd_backtest` 实现为准）。

### 4.6 新闻与 AI 数据对象

- **`newsfeed/1` 输入契约**（`core/newsclient.py` 与新闻工具的唯一耦合）：允许多种键名；新闻条目有 `title`、`content`/`summary`、`date`/`published_at`/`time`、`source`/`provider`、`url`/`link`。客户端返回 `{items[], status: ok|empty|failed|off, providers[], note, asof, query[], via: file|cli|none}`；`desk.py run` 会把结果并入 `facts.news`。
- **新闻分析结果**（`analyze_news`）：`status, input_status, input_note, target, items[{evidence_id,title,published_at,source,url,summary,event_types}], events[], claims[], provider, uncertainties[], evidence[], counts{...}, method`。
- **公告分析结果**（`analyze_announcements`）：`status, input_status, target, items[], financials[], missing_metrics[], claims[], provider, uncertainties[], evidence[], counts{items,financials,with_content}, method`。公告条目来自东财，字段：`title, date, type, art_code, url`。
- **证据对象**（`Evidence.to_dict`）：`id, kind, source, title, published_at, url, excerpt, text, meta`；`kind` 常见 `news`、`announcement` 等；ID 稳定生成（CLI 统一用 `E` 前缀，模块默认 `N`/`A` 前缀）。
- **AI claim**：`{kind: fact|inference, text, evidence_ids[], ...}`；`fact` 型必须给出逐字引文（`quotes`），引文回查证据原文失败即被拒绝；被拒绝项记入 `provider.rejected`。
- **provider 结果**（`safe_provider_claims`）：`{status, note, claims[], rejected[], rejected_count, uncertainties[], provider{...}}`；失败/无提供方时保留离线结果。
- **辅助报告结果**（`assist_report`）：`target, generated_at, facts_snapshot, fundamentals, news_analysis, announcement_analysis, claims[], provider, service{overall, modules{news,announcement,report{status,...}}, note}, evidence[], uncertainties[], data_gaps[], method, markdown`；`desk.py ai` 另加 `flags{provider_mode, offline}`、`provider_setup_note`。
- **输入 facts 识别**（`unpack_facts`）：兼容 `desk.py facts` 外层（取 `data`）与内层 facts。

### 4.7 事件与账本输入

- 事件：`ts, title, url, source, actors, themes, polarity, confidence, summary`（`event add`；`event from-news` 从 `newsfeed/1` 的 `items[index]` 取 `title`、`url/summary` 等，缺标题/越界报错）。
- 账本登记（`ledger_add` 输入 facts）：目标 `typ/code`、`facts.judge.lean`、`horizon`、`judge.conditions/refutes/rules`、参考价（盘口价优先，其次 K 线收盘）、`ref_date`、`regime.label`；方向缺失（`数据不足` 或非多/空/中性）不入账。

### 4.8 自动化产物对象

- `analyses/{run_key}/index.json`：`{run_key, ts, depth, ..., items[]}`（每项对应一个目标及其 `file`、成功/失败信息；完整结构见 `automation/tasks.py` 的 `watchlist_analysis`）；每个目标 facts 写为 `analyses/{run_key}/{typ}-{code}.json`。
- `health/{run_key}.json`：数据源健康检查摘要（`ok`、`total`、`failed`、各探针结果等）。
- `reports/{run_key}/`：`报告-{spec}.docx` 与 `投研日报-{run_key}.md`。
- `runs`/`backtest_jobs` 的 `summary`/`result` 字段保存任务或回测的摘要文本/JSON。

## 5. 文件输出与目录

| 路径 | 写入方 | 内容/命名 |
|---|---|---|
| `data/market.db` | 数据层 | 主数据库（WAL 可能产生 `-wal`/`-shm`） |
| `data/automation.db` | `automation/store.py` | 自动化状态库 |
| `config.json` | 用户/Web/`calibrate --apply` | 个人配置（非版本化）；缺失时读 `config.example.json` |
| `reports/报告-{target}-{YYYYMMDD-HHMM}.docx` | `desk.py run` | 研究 docx；`target` 中的 `:` 替换为 `-`；默认 `reports/`，可用 `--out` |
| `reports/charts/`（或 `--out` 对应子目录） | `render/docx_builder` | 图表 PNG：K 线/均线、涨跌分布、情绪仪表、资金流、主题 RS 等；文件名由渲染层生成 |
| `reports/回测-{typ}-{code}-{YYYYMMDD-HHMMSS}.docx` | `desk.py backtest` | 回测报告（14 节） |
| `reports/回测-web-{typ}-{code}-{stamp}.docx` | Web 回测 | Web 触发的回测报告 |
| `reports/automation/analyses/{run_key}/{typ}-{code}.json`、`index.json` | 自动化 `watchlist_analysis` | 定时分析产物 |
| `reports/automation/health/{run_key}.json` | 自动化 `data_health` | 健康检查 |
| `reports/automation/reports/{run_key}/报告-{spec}.docx`、`投研日报-{run_key}.md` | 自动化 `report_generation` | 自动报告与日报 |
| `logs/automation/{task}-{YYYY-MM-DD}.log` | 自动化 runner | 任务日志（追加写） |
| 用户指定文件 | `desk.py facts --out`、`desk.py ai --out/--json-out`、`screen --csv/--report` | facts/AI/选股输出 |
| 库内缓存 | `cache` 表 | 不落地独立缓存文件 |

产物路径默认相对项目根；自动化配置中的 `state_db`、`log_dir`、`out_dir` 按项目根解析。项目**没有内置 PDF 转换**，docx 需外部工具转 PDF。

## 6. Schema 版本与迁移

### 6.1 `market.db`

- 当前 `SCHEMA_VERSION = 3`；每次连接执行建表脚本（`IF NOT EXISTS`）与 `migrate()`；`migrate()` 幂等，只做 `ALTER TABLE ADD COLUMN` 并更新 `PRAGMA user_version`。
- 历史库迁移补充列（`_MIGRATIONS`）：

| 表 | 新增列 |
|---|---|
| `kline` | `source TEXT DEFAULT ''`、`adjustment TEXT DEFAULT 'qfq'`、`fetched_at TEXT DEFAULT ''` |
| `snapshot` | `source TEXT DEFAULT ''`、`fetched_at TEXT DEFAULT ''` |
| `quote` | `source TEXT DEFAULT ''`、`fetched_at TEXT DEFAULT ''` |
| `ledger` | `rules TEXT`、`ref_date TEXT`、`regime TEXT`、`ret_pct REAL`、`settle_source TEXT`、`settled_at TEXT`、`settle_state TEXT DEFAULT ''` |
| `screen_runs` | `params_json TEXT` |

- 不修改历史列语义；`kline` 复权口径变化通过删除旧序列后重写实现，不是 schema 迁移。
- 本库**没有显式业务索引**；所有表只靠主键约束/隐式唯一索引。

### 6.2 `automation.db` 与配置

- `automation.db` 没有 `SCHEMA_VERSION`/`user_version` 机制；仅用 `CREATE TABLE IF NOT EXISTS` 建立 4 张表，外加 `idx_backtest_jobs_fp` 索引。新增列时需自行做幂等 `ALTER TABLE`。
- 配置 JSON 没有版本号。
- 产品版本由 `VERSION`（当前 `2.0.0`）和 `CHANGELOG.md` 维护；与数据层的 `SCHEMA_VERSION=3` 相互独立。

## 7. 数据流与写入/读取位置速查

| 数据 | 写入 | 读取 |
|---|---|---|
| `kline` | `data.repository.write_kline`（`fetch_kline` 缓存刷新/强制刷新） | `read_kline`、回测 `load_bars`、`compose` 指标/因子/regime、`history_stats` |
| `snapshot` | `archive_snapshot`（`desk.py archive`） | 市场温度、板块 RS、选股器 |
| `quote` | `update_quote` / `save_quote` | `_sector_view`、市场指数、账本参考价 |
| `ledger` | `ledger_add`（`desk.py run`） | `review`、`calibrate`、`ledger_open` |
| `cache` | `cache_set`（盘口、板块列表/成分等） | `cache_get`（带 TTL） |
| `meta` | `meta_set(last_snapshot)` | `snapshot_rows` 默认日期、`last_snapshot` |
| `sector_daily` | `_sector_view` upsert | 账本板块结算（`_ledger_close`）、读取 |
| `events` | `add_event`（`event add/from-news`） | `list_events`、`match_events`、`facts.events` |
| `screen_runs` | `screen()` upsert | 记录历史（暂无读取 UI） |
| `quality_reports`、`fetch_log` | 数据层抓取/质量评分 | `quality_summary`、`facts.data_quality` |
| `automation.db` 四表 | 自动化 runner/tasks/notify/backtest_jobs | `desk.py automate` 各子命令 |
| `data/market.db` 中的 `sector_members`、`concept_tags`、`event_reactions` | 当前无写入 | 当前无业务读取（预留） |

## 8. 已知差异与缺口

1. 项目 `VERSION` 为 `2.0.0`，数据层注释为 v2.x，`data/database.py` 的 `SCHEMA_VERSION` 独立计数（当前 3）；三者不是同一版本维度。
2. README 已在阶段10将选股更正为“3 因子综合动量排序”，实际 `core/screen.py` 只用今日/5 日/20 日涨跌幅三项打分；其他字段仅采集展示。历史“8 因子”表述不再作为事实依据。
3. `concept_tags`、`sector_members`、`event_reactions` 三张表只有 schema，没有写入代码；文档中“概念标签/板块成分/事件反应落库”的描述不成立（主题反应在 `core/events.theme_reactions` 中即时计算）。
4. `desk.py calibrate --apply` 写项目根 `config.json`，不写 `STOCK_CONFIG` 指定的配置路径（数据层 `cfg_path()` 与写回位置不一致）；`core/newsclient.load_cfg()` 也不读取 `STOCK_CONFIG`。
5. `events.match_events` 的 `days` 参数当前未生效（只按最近 100 条事件过滤）。
6. `facts` 外壳与 `quality.stamp` 的 `source` 固定为 `eastmoney+tencent`，不反映实际使用的所有数据源；真实来源看 `quality_reports.source`/`source` 字段与 `data_quality.fetches`。
7. `quality`/抓取日志中同时出现 `format_error` 与 `format` 字符串，查询兼容时需同时匹配。
8. 配置中的 `portfolio` 字段由核心逻辑只读取 `code/name/cost/shares`，部分文档示例中的 `note` 不生效。
9. 自动化调度与账本结算的交易日判断仅按周一至周五近似（未接入完整交易日历）；自动化默认关闭，发件箱仅演练。
