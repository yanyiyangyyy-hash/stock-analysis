# 回测使用指南

> 适用：Stock Analysis v2.0.0 的 `backtest` 子系统。  
> 依据：`desk.py`、`backtest/`、`tests/test_backtest.py`、`docs/quant-backtest.md`、`docs/quant-methods.md`。命令与默认值以代码和 `python3 desk.py backtest --help` 为准。  
> 风险声明：回测是在历史数据上进行的情景模拟，不是对未来收益的预测，也不构成投资建议。本文不宣称、也不能保证任何收益率或盈利概率。

## 1. 目标与边界

### 1.1 回测用来做什么

- 在日线数据上，按“**T 日收盘产生目标仓位、T+1 交易日开盘执行**”的事件驱动方式，模拟单标的、只做多的交易过程。
- 检查一个策略在给定的费用、滑点、整手、涨跌停、成交量和 T+1 约束下，历史上会产生怎样的订单、成交、净值和回撤。
- 通过时间序列切分或 Walk-forward 验证，给出样本外区间的历史模拟结果，作为人工评审的输入之一。
- 生成 Word 报告和机器可读 JSON 摘要，便于存档与复现。

### 1.2 明确不做什么

| 边界 | 说明 |
|---|---|
| 标的外 | 只支持可交易的 A 股股票（`stock:`）和场内 ETF（`etf:`）；指数只能作为基准，不能作为回测标的；不支持板块/主题直接作为回测标的。 |
| 交易方向 | 单标的、只做多、目标仓位限制在 0~1；不支持做空、融资融券、杠杆和多标的组合。 |
| 频率 | 仅日线；不模拟分钟、盘口深度、排队、日内成交和盘中撤销。 |
| 公司行为 | 不模拟分红、送转、配股、退市和停复牌制度变化；行情复权不是严格 point-in-time 数据。 |
| 组合与风控 | 没有组合优化、行业约束、止损/止盈框架、风险预算等内置机制。 |
| 统计推断 | 不计算显著性检验、置信区间、多重检验校正或“策略有效”的概率；报告中的样本外数字仍只是历史模拟。 |
| 实盘 | 不连接任何交易接口，不自动下单，不代客理财。 |
| 策略面 | CLI 只内置 `buy_hold` 与 `ma_cross` 两种策略；五维因子、市场状态（regime）和 AI 分析属于分析层，不在回测引擎的策略实现内。 |

### 1.3 与“分析层”“规则校准”的关系

- `core/factors.py`、`core/regime.py`、`core/compose.py` 等模块服务于评分、市场状态和结论生成，回测引擎不读取这些因子作为交易信号。
- `core/calibrate.py` 的“校准”是用历史判断账本校准**分析规则权重**（`rule_weights`），不是校准回测策略参数。`desk.py calibrate --apply` 也不会修改回测策略或验证切分。
- 策略参数选择由 `backtest/validation.py:select_parameters` 在验证窗口做网格搜索完成；样本外验证方法与样本外切分详见 `docs/STRATEGY_VALIDATION.md`。

## 2. 数据要求

### 2.1 数据来源与读取

- 回测从本地 SQLite 数据库读取日线 K 线（`store.connect()`；数据库结构以 `data/database.py`、`docs/DATA_DICTIONARY.md` 为准）。
- CLI 不加 `--no-fetch` 时，会先调用 `core.data.fetch_kline(conn, typ, code, n=args.n)` 尝试补齐/刷新行情，再由 `backtest.engine.load_bars` 读取本地库；`--no-fetch` 表示完全离线、只读本地缓存。
- 可回测标的格式为 `etf:510300`、`stock:600000`。`backtest` 命令会对非 ETF/股票目标直接报错：
  `backtest 仅支持可交易的 etf / stock 标的；指数、板块、主题请作为基准使用`。
- `--n` 默认 500，表示读取最近 N 根 K 线；`--start`、`--end` 用于限定最终展示的回测区间。**注意：`--start`、`--end` 不会改变样本外验证使用的数据范围**（见第 7 节和第 12 节）。

### 2.2 数据清洗与质量

`load_bars` 先经 `prepare_bars` 清洗（`backtest/engine.py:132`、`:215`），不会把缺失值补成 0：

| 情况 | 处理 |
|---|---|
| 缺少日期或 OHLC | 跳过该记录，记入 `issues`（`missing_date` / `missing_ohlc`） |
| 价格非正或 OHLC 关系非法 | 跳过该记录（`invalid_price` / `invalid_ohlc`） |
| 成交量缺失或为负 | 成交量负值按缺失处理（`invalid_volume` / `missing_volume`），量记为 `None` |
| 同一日期重复 | 保留最后一条（`duplicate_date`） |
| 复权口径混用 | 直接抛错，`价格复权口径不一致：{adjustments}` |

- 每条被跳过的记录会形成 issue；`data_meta.issues` 保存问题明细，Word 报告只展示前 5 条问题并给出总数。
- 缺失 K 线不会被当作“当日价格 0”；某日没有交易 bar 时，不产生该日的收盘价成交（在存在外生日历时则按停牌处理）。
- 数据质量会显著影响结论：至少应检查 `data_meta` 的 `n_invalid`、`issues`、`volume_missing_rows`、`sources`、`adjustments`。

### 2.3 成交量单位

- 数据库中的 `vol` 单位按“手”处理，`load_bars` 默认把成交量乘以 100 转为“股”；`data_meta.volume_unit` 会记录 `Bar.volume=股（数据库 vol=手，×100）`。
- 如果数据源已经以“股”为单位，应通过 Python API 调用 `load_bars(..., volume_multiplier=1.0)` 或在构造 `bars` 时自行换算，避免再次放大 100 倍。
- 成交量缺失的根数由 `data_meta.volume_missing_rows` 记录；默认配置下缺失成交量会拒单（见第 5 节）。

### 2.4 基准与交易日历

- CLI 的默认基准是 `idx:sh000300`；`--no-benchmark` 或 `--benchmark none` 可关闭基准比较。
- 基准同样按 `n=args.n` 读取；取不到时打印警告并继续，回测结果不带基准比较，不会因此自动中止。
- 如果传入基准且引擎没有显式交易日历，会使用基准的日期作为交易日历；这样标的本身缺 K 线的交易日也会被遍历，并可能形成“停牌/无 K 线”拒单与后续重试。
- 基准净值按权益曲线日期取“不晚于该日的最近基准收盘价”对齐；若在权益曲线起始点之前完全没有可用基准价，则不做基准对比。基准与标的的复权口径分别检查，不保证二者口径一致。
- `--start` 之前的数据只用于主回测的策略预热；预热 bar 不产生绩效，但会进入策略的 `history`。

### 2.5 费用规则的数据范围

- 内置费用规则从 2015-01-01 起覆盖 ETF 与 A 股股票；更早的成交日期会因“没有适用于该资产的费用规则”而失败。
- 需要 2015 年之前或自定义费率时，通过 `--fee-config` 指定 JSON 文件。**自定义文件会整体替换内置规则**（不是与默认规则合并），因此必须覆盖回测涉及的全部资产类型和日期区间。

## 3. 命令 / API 入口

### 3.1 CLI

入口：`python3 desk.py backtest ...`（解析器见 `desk.py:908` 起）。

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--target` | 必填 | 回测标的，如 `etf:510300` / `stock:600000` |
| `--strategy` | `ma_cross` | 策略：`ma_cross` 或 `buy_hold` |
| `--fast` | 5 | MA 短均线窗口 |
| `--slow` | 20 | MA 长均线窗口（必须大于 `fast`） |
| `--name` | 空 | 标的名称；用于识别 ST 等涨跌停规则 |
| `--n` | 500 | 读取最近 N 根 K 线 |
| `--start` | 无 | 主回测交易起始日 `YYYY-MM-DD`；此前数据只作预热 |
| `--end` | 无 | 主回测交易结束日 `YYYY-MM-DD` |
| `--initial-cash` | 100000.0 | 初始资金 |
| `--slippage-bps` | 5.0 | 单边滑点（基点） |
| `--fee-config` | 无 | 自定义费用规则 JSON |
| `--no-fetch` | 关 | 只读本地库，不联网刷新 |
| `--benchmark` | `idx:sh000300` | 基准；`none` 表示不比较 |
| `--no-benchmark` | 关 | 关闭基准比较 |
| `--validation` | `none` | 样本外验证方式：`none` / `time_series` / `walk_forward` |
| `--train-ratio` | 0.6 | 时间序列切分训练比例 |
| `--val-ratio` | 0.2 | 时间序列切分验证比例 |
| `--train-size` | 120 | Walk-forward 训练窗口 bar 数 |
| `--validation-size` | 20 | Walk-forward 验证窗口 bar 数 |
| `--test-size` | 20 | Walk-forward 测试窗口 bar 数 |
| `--step-size` | 无 | Walk-forward 步长；缺省等于 `test-size` |
| `--expanding` | 关 | 使用扩张训练窗口（默认是滚动窗口） |
| `--optimize` | 关 | 在 Walk-forward 的每个验证窗口选择参数；仅允许 `ma_cross` + `walk_forward` |
| `--fast-grid` | `3,5,10` | 待选短均线窗口列表（逗号分隔整数） |
| `--slow-grid` | `20,40,60` | 待选长均线窗口列表（逗号分隔整数） |
| `--metric` | `sharpe` | 选参指标名；按 `metrics` 字段名取值并**取最大值** |
| `--out` | `reports/回测-{typ}-{code}-{时间戳}.docx` | 报告文件路径或目录 |
| `--json` | 关 | 打印机器可读摘要 JSON |

说明：

- CLI **没有**暴露 `BacktestConfig` 中的 `lot_size`、`max_participation`、`require_volume`、`risk_free_rate`、`annual_days`；这些只能通过 Python API 设置。
- `--optimize` 的代码校验（`desk.py:330`、`:332`）：不是 `ma_cross` 报“`--optimize 仅用于 ma_cross；buy_hold 没有可优化参数`”；不是 `--validation walk_forward` 报“`--optimize 仅支持 --validation walk_forward（选参只使用训练+验证折）`”。
- 参数网格由 `fast-grid × slow-grid` 生成，只保留 `slow > fast > 0` 的组合；为空时报“`参数网格为空：需要 slow > fast > 0`”。
- `--metric` 可以是任意存在的 `metrics` 字段名（例如 `sharpe`、`total_return`、`calmar`）。代码只做数值取最大，不做“指标方向”判断，因此不要把“越大越差”的字段（如 `max_drawdown`、`average_loss`）直接当作选参指标。
- CLI 只支持 `--strategy` 的两个名字；`backtest/strategy.py:strategy_from_name` 中的别名（如 `buy-and-hold`、`sma_cross`）不会经 CLI 暴露。
- `--benchmark none` 与 `--no-benchmark` 都会关闭基准；`--no-benchmark` 优先由代码逻辑处理。

### 3.2 常用命令示例

```bash
# 1) 离线回测 ETF，无基准，生成默认报告
python3 desk.py backtest \
  --target etf:510300 --n 500 --no-fetch --no-benchmark

# 2) 时间序列切分（固定参数）
python3 desk.py backtest \
  --target etf:510300 --n 500 --no-fetch \
  --validation time_series --train-ratio 0.6 --val-ratio 0.2 \
  --benchmark idx:sh000300 --out reports/

# 3) Walk-forward + 每折验证窗口选参（仅 ma_cross）
python3 desk.py backtest \
  --target stock:600000 --n 800 --no-fetch \
  --validation walk_forward \
  --train-size 120 --validation-size 20 --test-size 20 \
  --optimize --fast-grid 3,5,10 --slow-grid 20,40,60 --metric sharpe \
  --out reports/ --json
```

示例中的 `--n`、起点和窗口大小应结合实际数据量调整；`--no-fetch` 假定本地库已有对应数据。`--out` 如果指向一个已存在的目录，或指向没有后缀的路径，会被当作目录并自动追加形如 `回测-etf-510300-YYYYMMDD-HHMMSS.docx` 的文件名。

### 3.3 Python API

主要入口（均在 `backtest/__init__.py` 导出）：

```python
load_bars(conn, typ, code, n=None, volume_multiplier=100.0)
prepare_bars(rows, volume_multiplier=1.0, strict=False)
bars_from_rows(rows, volume_multiplier=1.0)
run_backtest(
    bars, strategy, instrument=None, config=None, symbol=None,
    benchmark_bars=None, benchmark_symbol=None, calendar=None,
    trade_start=None, trade_end=None, data_meta=None,
)
BacktestConfig(
    initial_cash=100000.0, slippage_bps=5.0, fee_schedule=None,
    lot_size=100, max_participation=0.1, require_volume=True,
    risk_free_rate=0.0, annual_days=252,
)
```

- `BacktestEngine` 是 `run_backtest` 的类封装；`BacktestResult.to_dict()` 可导出完整结果（字段见第 8 节）。
- `BacktestConfig.__post_init__` 会校验：`initial_cash >= 0`、`slippage_bps >= 0`、`lot_size > 0`、`0 < max_participation <= 1`、`annual_days > 0`。
- `Instrument(typ, code, name="", limit_pct=None, tick=None)` 位于 `backtest/execution.py`；不用 CLI 时可以直接指定涨跌停比例或最小价位覆盖默认规则。
- 需要比 CLI 更多的费用、仓位、无风险利率、年化天数设置时，使用 API。

示例：

```python
from backtest import BacktestConfig, Instrument, load_bars, run_backtest, strategy_from_name
from core import store

conn = store.connect()
bars = load_bars(conn, "etf", "510300", n=500)
cfg = BacktestConfig(slippage_bps=5.0, max_participation=0.05)
result = run_backtest(
    bars,
    strategy_from_name("ma_cross", fast=5, slow=20),
    instrument=Instrument("etf", "510300"),
    config=cfg,
    trade_start="2024-01-01",
    trade_end="2025-12-31",
)
print(result.metrics)
```

### 3.4 自动化回测任务（可选）

- 项目另有本地回测队列：`python3 desk.py automate backtest submit|list|run|cancel`。它校验并规范化回测参数、按指纹去重，通过本地子进程调用既有的 `desk.py backtest`，仅记录任务日志与结果，不联网提交任务、不进行交易。
- 队列参数覆盖 `backtest` 的主参数，并支持 `--force`、`--id`、`--limit` 等；队列层细节见 `docs/quant-automation.md`。
- 队列任务状态只反映“任务执行”状态（如 pending / running / success / failed / cancelled），与策略是否有效无关。

## 4. 策略与因子

### 4.1 内置策略

| 名称 | 实现 | 信号含义 |
|---|---|---|
| `buy_hold` | `BuyAndHoldStrategy`（`backtest/strategy.py:23`） | 在拿到第一根历史 bar 后返回目标仓位 `1.0`，之后维持满仓；实际能否买到整手/足够股数受资金、成交量等约束 |
| `ma_cross` | `MovingAverageCrossStrategy(fast=5, slow=20)`（`backtest/strategy.py:33`） | `fast >= 1` 且 `slow > fast`；历史不足 `slow` 根时返回 `None`；短均线 > 长均线时返回 `1.0`，否则 `0.0` |

- 策略返回 `None` 表示维持上一目标仓位；返回 `0~1` 的数值表示新目标权重。返回 `NaN`、无穷大或超出 `[0,1]` 会抛出“策略目标仓位非法”。
- 均线使用简单平均（`fmean`），无额外阈值、无止损止盈。
- 自定义策略实现 `Strategy.on_bar(history)` 即可通过 API 使用；`history` 按时间顺序包含截至当前 bar 的历史。

### 4.2 因子在系统中的位置

- 回测引擎没有“因子选股”“多因子合成”“调仓再平衡”等内置策略；`docs/quant-methods.md` 中的 trend/momentum/volume/fund/risk 五维因子属于分析评分体系。
- 因此，若要回测某个分析结论，需要自行在 API 中把分析规则转写成 `on_bar` 策略；CLI 无法直接指定因子策略。
- 分析规则权重（`rule_weights`）只由 `core/compose.py:judge_sector` 使用，不进入回测。

## 5. 交易、撮合、费用、滑点与持仓假设

### 5.1 信号与成交时序

- 每个交易日收盘后，引擎用收盘价更新持仓估值并调用 `strategy.on_bar(history)`；信号基于当前 bar 及之前的历史生成。
- 订单在**下一个交易日**开盘执行，执行价为“开盘价 ± 滑点”并受涨跌停、日内高低价和最小价位约束；不会用信号日的收盘价成交，也不会使用未来数据。
- 最后一个交易日不生成新订单（已有持仓按最后收盘价估值）。
- 成交由 `ExecutionModel.execute` 完成，`Order` 记录决策日、执行日、数量、成交量、拒单原因等；实际成交明细记录为 `Trade`。

### 5.2 目标仓位与订单

- 目标股数按信号日收盘价折算为整手：`desired = floor(equity * target / close / lot_size) * lot_size`。
- 当目标仓位变化，或上一笔存在未完成/被拒/部分成交需要重试时，引擎会在有交易 bar 的交易日生成新的买卖需求；目标与当前持仓不足一手时可能不产生订单。
- 默认 `lot_size=100` 股；资金、成交量、资金费用估算不足时会下调或拒单，并可能记录部分成交。
- 不生成市价/限价等订单类型；委托均为按目标差额生成的市价意图，不存在盘口撮合。

### 5.3 拒单、部分成交与 T+1

`reject_reason` 可能出现的代码（来自 `backtest/execution.py`）：

| 原因码 | 含义 |
|---|---|
| `invalid_side` | 买卖方向非法 |
| `invalid_qty` | 数量非正或不是整手 |
| `limit_up` | 买单遇到开盘涨停 |
| `limit_down` | 卖单遇到开盘跌停 |
| `missing_volume` | 成交量缺失且 `require_volume=True` |
| `suspended` | 成交量为 0 或当日无 K 线（停牌） |
| `insufficient_position` | 卖出可卖数量不足 |
| `t_plus_1` | T+1 冻结未解除 |
| `invalid_price` | 滑点后价格非正 |
| `liquidity` | 成交量参与率上限向下取整后不足一手 |
| `insufficient_cash` | 资金不足以买入一手（含费用估算） |
| `invalid_proceeds` | 卖出收入扣费后为负 |

- 买单在 `open >= 涨停价 - 1e-9` 时拒单；卖单在 `open <= 跌停价 + 1e-9` 时拒单。这里只检查开盘价，未模拟盘中打开涨跌停。
- T+1：买入当日持仓冻结，下一交易日结算后才可卖；卖出不存在的仓位会被拒单。
- 被拒单、缺 bar 的停牌单或部分成交会触发后续交易日重试（重试也受 T+1、资金、成交量等约束）；最后一日不生成新订单。
- 停牌/缺 bar 的识别依赖交易日历：若提供了基准，则使用基准日期；否则主要依赖标的自身 K 线日期。没有外生日历时，缺 K 线的日期可能不会进入循环，重试只会在标的自身下一个有 bar 的交易日发生。

### 5.4 价格限制、最小价位与滑点

- `Instrument` 的默认涨跌停与最小价位（见 `backtest/execution.py`）：

| 品种/板块 | 涨跌停默认比例 | 最小价位 |
|---|---|---|
| ETF | 10% | 0.001 |
| 主板股票 | 10% | 0.01 |
| 创业板（代码 300/301） | 20% | 0.01 |
| 科创板（代码 688） | 20% | 0.01 |
| 北交所（代码 8/4/92 开头） | 30% | 0.01 |
| 主板 ST | 5% | 0.01 |
| 显式传入的 `limit_pct`/`tick` | 覆盖默认值 | 覆盖默认值 |

- 主板 ST 的识别来自 `--name`/`Instrument.name` 中是否包含 `ST`（大小写不敏感），不是自动从行情或公告数据识别。
- 涨跌停价用上一根 bar 的收盘价配合当时的最小价位计算（四舍五入）；无上一根 bar 时没有可用的涨跌停约束。
- 滑点：买单 `open × (1 + slippage_bps/10000)`，卖单 `open × (1 - slippage_bps/10000)`；随后买价不得低于卖价约束外的 `open`，并受当日最高/最低价、涨停/跌停约束。之后按最小价位向不利方向取整（买价向上、卖价向下），并再次夹在允许范围内。
- 默认单边滑点为 5bp；通过 CLI 的 `--slippage-bps` 或 API 的 `slippage_bps` 修改。

### 5.5 成交量与成交数量

- 每个交易日可用于成交的上限量受 `max_participation` 限制：`cap = floor(volume * max_participation / lot_size) * lot_size`。
- 默认 `max_participation=0.1`、`require_volume=True`；成交量缺失时拒单；`max_participation` 是单日参与率，不是盘口深度模型。
- 若 `volume` 缺失且 `require_volume=False`，则不设成交量上限（仍受资金和整手约束）。
- 实际成交量取需求与上限的较小者，并按整手调整；未成交部分记录为部分成交，并触发后续重试条件。
- 没有市场冲击成本、买卖价差、融券成本等模型；数据缺失可能让流动性假设过于理想，也可能造成拒单。

### 5.6 费用规则

内置 `DEFAULT_FEE_RULES`（`backtest/costs.py`，自 2015-01-01 起）：

| 资产与生效区间 | 佣金 | 印花税（仅卖出） | 过户费（双边） |
|---|---|---|---|
| ETF（2015-01-01 起） | 万 2.5，最低 5 元 | 0 | 0 |
| 股票（2015-01-01 至 2022-04-28） | 万 2.5，最低 5 元 | 万 10（0.1% / 10bp） | 万 0.2（0.2bp） |
| 股票（2022-04-29 至 2023-08-27） | 万 2.5，最低 5 元 | 万 10（10bp） | 万 0.1（0.1bp） |
| 股票（2023-08-28 起） | 万 2.5，最低 5 元 | 万 5（0.05% / 5bp） | 万 0.1（0.1bp） |

- 费用按每笔成交计算：`佣金 = max(min_commission, 成交额 × commission_bps / 10000)`；印花税仅在卖出方向收取；过户费按规则在两个方向收取；各项金额按四舍五入到分处理，再相加为总费用。
- 买入费用计入持仓成本；卖出费用从卖出收入中扣除；闭合交易的 `pnl` 按成本与收入（含费用）计算。
- 自定义费用 JSON 的字段（`FeeRule`）：`asset_types`（或 `asset_type`）、`effective_from`（必填）、`effective_to`（可选）、`commission_bps`、`min_commission`、`stamp_bps`、`transfer_bps`、`note`。文件根可以是 `{"rules": [...]}` 或直接是规则数组。示例：

```json
{
  "rules": [
    {
      "asset_types": ["stock"],
      "effective_from": "2010-01-01",
      "effective_to": "2014-12-31",
      "commission_bps": 2.5,
      "min_commission": 5.0,
      "stamp_bps": 10.0,
      "transfer_bps": 0.2,
      "note": "示例：请按实际券商与当时制度核对"
    }
  ]
}
```

- 请让自定义规则覆盖回测会涉及的每个交易日期和资产类型；找不到适用规则会报错。自定义文件不会自动补上 2015 年后的默认规则。

### 5.7 资金、持仓与估值

- 单一标的、只做多；现金与持仓由 `Portfolio` 管理；买入扣减现金并冻结新增股份，卖出先将已解冻股份计入可用数量。
- 成本采用持仓平均成本的方式分配；平仓时记录 `ClosedTrade`，包含成本、收入、已实现盈亏、收益率和卖出费用。
- 每日按收盘价估值并记录 `equity_curve`；最后一日的未平仓持仓按最后收盘价计入净值，但不计入“闭合交易”笔数，也不计入胜率等闭合交易指标。
- 初始资金、是否允许部分成交、成交量参与率等都会改变实际成交和绩效，务必在报告中记录。

### 5.8 运行时记录的关键假设

`BacktestResult.assumptions` 会写入信号时序、执行方式、T+1、整手、涨跌停比例、最小价位、最大参与率、成交量要求、滑点、初始资金、无风险利率、年化天数、基准、费用规则和标的属性；`limitations` 会写入 8 条引擎限制（见第 11 节）。报告中也会展示费用规则和部分假设。

## 6. 指标定义

以下口径与 `backtest/metrics.py` 一致；`equity_curve` 是每日收盘后的账户净值序列。若权益曲线为空，大多数指标为 `None`，`trade_count`/`fill_count` 为 0。

| 字段 | 定义 / 口径 |
|---|---|
| `start_date` / `end_date` | 权益曲线首尾日期 |
| `n_periods` | 权益曲线点数 − 1（`len(equity_curve) - 1`） |
| `initial_cash` | 初始资金（参数或权益曲线首值） |
| `final_equity` | 最后一日权益 |
| `total_return` | `final_equity / initial - 1` |
| `annualized_return` | `(1 + total_return) ** (annual_days / n_periods) - 1`；`n_periods <= 0` 或总收益使 `1 + total_return <= 0` 时按代码规则返回空值或 `-1.0` |
| `annualized_volatility` | 日收益率的样本标准差（`ddof=1`）× `sqrt(annual_days)`；至少 2 个日收益才计算 |
| `sharpe` | 日超额收益（日收益 − 日无风险利率）均值 / 样本标准差 × `sqrt(annual_days)`；标准差为 0 时为 `None` |
| `risk_free_rate` | 年化无风险利率，默认 0；通过 `(1 + rf) ** (1 / annual_days) - 1` 换算为日频 |
| `max_drawdown` | 基于逐日净值的最大回撤比例（负数，如 −0.25） |
| `max_drawdown_abs` | 最大回撤的绝对金额 |
| `max_drawdown_pct` | 最大回撤的百分比数值（通常为负） |
| `peak_date` / `trough_date` | 最大回撤对应的峰值日期与谷底日期 |
| `calmar` | `annualized_return / abs(max_drawdown)`；最大回撤为 0 时为 `None` |
| `trade_count` | 闭合交易（`closed_trades`）笔数；不等于订单数或成交笔数 |
| `fill_count` | 成交（`fills`）笔数 |
| `win_rate` | `pnl > 0` 的闭合交易数 / `trade_count`；无闭合交易时为 `None` |
| `average_win` | 盈利闭合交易的平均盈亏金额 |
| `average_loss` | 亏损闭合交易的平均盈亏金额（负数） |
| `average_loss_abs` | 亏损闭合交易平均盈亏的绝对值 |
| `profit_loss_ratio` | `average_win / abs(average_loss)` |
| `turnover` | 成交额合计 / 权益曲线平均净值；**未按年化处理** |
| `average_exposure` | 权益曲线中各日 `position_value / equity` 的平均值 |
| `benchmark_return` | 基准曲线首尾净值收益率；无基准时为 `None` |
| `excess_return` | `total_return - benchmark_return`；无基准时为 `None` |
| `annual_days` | 年化交易日数，默认 252 |

补充说明：

- 夏普、波动率使用日简单收益率；回测的年化收益使用的是权益曲线首尾的复利年化，不要求每日收益序列完整。
- 最大回撤的峰值/谷底日期由权益曲线计算得出；如果最大回撤为 0，报告仍显示日期字段但数值为空/0。
- 指标不包含显著性检验、置信区间或未来收益概率。
- CLI 的终端摘要会提示“交易（闭合）笔数”和“订单笔数”；看成交活跃度时同时关注 `trade_count`、`fill_count` 与订单列表，不要混用。
- 验证模式下的每个区间（训练/验证/测试或各折测试）分别运行 `compute_metrics`；`total_return` 等为该区间的结果，不是整个历史拼接的结果（Walk-forward 另有汇总字段，见第 7 节）。

## 7. 样本外验证（与本文的关系）

- `--validation none`（默认）时只做全样本回测，不给出样本外切分；报告第 11 节会明确写“未执行样本外验证”，不能据此推断样本外表现。
- `--validation time_series`：按 `train-ratio`、`val-ratio` 切分；最终测试集不参与参数优化；代码在时间序列模式下**不做参数网格选择**，使用 `--fast`/`--slow` 的固定参数。`--optimize` 与 `time_series` 不兼容。
- `--validation walk_forward`：按训练/验证/测试窗口逐折滚动；未加 `--optimize` 时每折使用固定参数；加 `--optimize` 时每折用验证窗口选参（仅 `ma_cross`）。
- 选参的实际口径：`select_parameters`（`backtest/validation.py:101`）把训练和验证拼在一起回测，但 `trade_start`/`trade_end` 设为验证窗口，因此**评分指标只来自验证区间**；训练 bar 在回测开始前作为策略预热历史。不能把它理解为“用训练集和验证集合并区间的收益选参”。
- **CLI 验证的数据范围**：`cmd_backtest` 把 `load_bars(..., n=args.n)` 得到的全部 bars 传给验证函数；`--start`、`--end` 只用于最终的全样本主回测。因此，验证期间使用的数据可能超出 `--start`/`--end`，且报告中的主回测区间与验证结果区间不是同一口径。需要按区间验证时，请调整 `--n` 或在 API 中自行裁切 bars。
- Walk-forward 汇总 `aggregate_test_return` 是各折测试收益的复利连乘结果；`positive_folds` 是测试收益为正的折数。当自定义 `--step-size` 小于 `--test-size` 时，测试窗口可以重叠，汇总结果会重复计入同一段行情，应避免这种方式。
- 更完整的切分、选参、记录字段、过拟合防范和“晋级”说明见 `docs/STRATEGY_VALIDATION.md`。

## 8. 输出文件与字段

### 8.1 Word 报告

- 默认写入 `reports/回测-{typ}-{code}-{YYYYmmdd-HHMMSS}.docx`（工具根目录下）；`--out` 的规则见第 3 节。`--json` 也会先生成报告再输出摘要。
- 生成函数：`backtest/report.py:build_backtest_docx(result, out_path, validation=None, chart_dir=None, title=None, command=None, generated_at=None)`。
- 报告固定包含：声明；0 结论摘要；1 策略说明；2 参数说明（含费用规则）；3 数据区间；4 数据来源；5 交易次数与成交记录；6 收益曲线；7 回撤曲线；8 绩效指标；9 基准对比；10 风险分析；11 样本外表现；12 回测局限性；13 复现与配置。具体章节以当前报告代码为准。
- 报告会写入生成命令字符串（`sys.argv`）；检查“复现与配置”一节可用于核对本次运行参数。报告对成交记录和闭合交易仅展示前若干条（按代码上限），完整数据应以 API 的 `BacktestResult` 或自动化任务结果为准。
- 报告中的“未执行样本外验证”“不能保证未来收益”等文字是固定免责声明；不可把报告生成成功当作策略有效。

### 8.2 `--json` 摘要

`--json` 输出结构（由 `cmd_backtest` 组装）：

```json
{
  "target": "etf:510300",
  "strategy": "ma_cross",
  "params": {"fast": 5, "slow": 20},
  "report": "/.../reports/回测-etf-510300-20261216-120000.docx",
  "start": "2024-01-02",
  "end": "2025-12-31",
  "metrics": { "...": "同第 6 节指标" },
  "benchmark_symbol": "idx:sh000300",
  "benchmark_metrics": { "...": "同第 6 节指标，可能为 null" },
  "validation": null
}
```

`validation` 非空时的结构：

- `time_series`：`{method, ratios, segments: [{name, start, end, n_bars, metrics}]}`，`name` 为 `train` / `validation` / `test`。
- `walk_forward`：`{method, config, aggregate, folds: [{fold, ranges, params, selection, metrics}]}`。其中：
  - `config` 包含训练/验证/测试窗口、步长与是否扩张；
  - `aggregate` 包含 `folds`、`positive_folds`、`aggregate_test_return`；
  - `selection` 可为 `null` 或 `{best_score, candidates}`（`candidates` 为候选数量）；
  - `ranges` 含每个区间的 `start` / `end` / `n_bars` 等信息。
- `benchmark_symbol` 为实际基准代码；无基准时为 `None`。

### 8.3 完整结果 `BacktestResult.to_dict()`

顶层字段：`strategy_name`、`strategy_params`、`start_date`、`end_date`、`data_start`、`data_end`、`n_rows`、`n_trade_days`、`equity_curve`、`drawdown_curve`、`orders`、`trades`、`closed_trades`、`positions`、`metrics`、`benchmark_curve`、`benchmark_metrics`、`data_meta`、`assumptions`、`limitations`。

- `equity_curve` 每项包含：`date`、`equity`、`cash`、`position_value`、`position_qty`、`close`、`position_ratio`。
- `drawdown_curve` 每项包含：`date`、`equity`、`peak`、`drawdown`。
- `orders`（`Order.to_dict()`）：`order_id`、`symbol`、`decision_date`、`exec_date`、`side`、`qty`、`filled_qty`、`fill_price`、`status`、`reject_reason`、`message`、`target_weight`、`partial`、`reason`，有费用时含 `fees`。
- `trades` / `closed_trades` 中的成交记录包含：`order_id`、`symbol`、`date`、`side`、`qty`、`price`、`notional`、`commission`、`stamp_duty`、`transfer_fee`、`fees`、`cash_flow`、`reason`；`closed_trades` 是 `ClosedTrade`，包含 `symbol`、`entry_date`、`exit_date`、`qty`、`entry_price`、`exit_price`、`cost_basis`、`proceeds`、`pnl`、`pnl_pct`、`exit_fees`。
- `positions` 为期末持仓列表（`Position` 字段见 `backtest/portfolio.py`）。
- `benchmark_curve` 按权益曲线日期对齐；`benchmark_metrics` 无基准时为 `None`。

### 8.4 `data_meta` 与假设字段

- `data_meta` 常见字段：`symbol`、`requested_n`、`rows`、`n_bars`、`n_invalid`、`issues`、`sources`、`adjustments`、`start`、`end`、`volume_unit`、`volume_multiplier`、`volume_missing_rows`、`calendar_used`。`items` 等附加字段以实际输出为准。
- `assumptions` 记录信号时序、执行方式、T+1、整手、涨跌停、最小价位、最大参与率、成交量要求、滑点、初始资金、无风险利率、年化天数、基准、费用规则和标的属性。
- `limitations` 是 8 条引擎限制说明的字符串列表；这些限制是报告解释的一部分，不能忽略。

## 9. 如何解读结果

1. **先看数据可信度**：检查 `n_invalid`、`issues`、`volume_missing_rows`、复权口径、基准是否可用。数据缺失越严重，拒单、错过信号越多，绩效越不可信。
2. **区分收益来源**：总收益可能来自单边行情、少量交易或未平仓头寸；同时看 `trade_count`、`fill_count`、订单拒单原因、换手率和平均仓位。闭合交易太少时，胜率和盈亏比不稳定。
3. **看回撤与风险**：最大回撤、回撤峰谷日期、波动率、卡玛比率应与收益一起判断；较高的夏普建立在少数交易日上时不能推断可持续性。
4. **对比基准与买入持有**：基准收益为空时不能声称跑赢基准；应同时比较 `buy_hold` 与基准，确认策略不是仅仅暴露了市场 beta。
5. **分离主回测与验证结果**：报告第 11 节和 JSON 的 `validation` 是独立运行的结果；主回测（`--start/--end`）与验证使用的 bars 范围可能不同。不要把验证测试段的收益与主回测收益混为一个结论。
6. **区分“选参用验证、报告用全样本”与真实样本外**：样本外数字仍然是在历史数据上得到的，且未被代码锁定；只要看过后调整参数，它就不再是干净的样本外证据。详见 `docs/STRATEGY_VALIDATION.md`。
7. **测试通过不等于策略有效**：`tests/test_backtest.py` 验证的是代码行为、指标公式、费用边界、时序隔离、报告生成等；通过 26 条测试只能说明实现符合测试断言，不能说明策略未来有效。
8. **没有收益保证**：历史模拟不包含未来信息、制度变化、流动性变化和模型外风险。

## 10. 可复现清单

- [ ] 记录代码版本/提交（或至少版本号与工作树状态）和 Python 版本（README 要求 3.10+）。
- [ ] 保存实际执行的完整命令；报告的“复现与配置”也会记录命令，但需确认使用的是同一路径和参数。
- [ ] 固定数据快照：记录 `--no-fetch`、数据库文件、数据源和 `--n`；若联网刷新，记录执行时间与刷新结果，因为行情缓存会变化。
- [ ] 固定标的与基准：`--target`、`--name`、`--benchmark`/`--no-benchmark`，确认基准数据存在且日期对齐。
- [ ] 固定费用与资金参数：`--fee-config`（或默认费用表）、`--initial-cash`、`--slippage-bps`；使用 API 时另行记录 `lot_size`、`max_participation`、`require_volume`、`risk_free_rate`、`annual_days`。
- [ ] 固定区间：`--start`、`--end`；同时确认它们对主回测和验证的不同作用。
- [ ] 固定验证配置：`--validation`、`--train-ratio`/`--val-ratio` 或窗口大小、`--step-size`、`--expanding`、`--optimize`、参数网格、`--metric`。
- [ ] 保存输出：Word 报告、`--json` 摘要（重定向到文件）、验证各折结果与拒单摘要；同时保存数据快照，避免下次刷新覆盖。
- [ ] 若使用自动化队列，保存 job id、参数、日志与结果路径；队列状态只是执行状态，不是有效性证明。
- [ ] 记录所有尝试过的参数与验证方案（包括失败尝试）；否则无法判断是否经过反复试错。

## 11. 已知限制与风险

### 11.1 代码明确写入的限制

- 日线无法刻画日内价格路径、排队、盘口、盘中开板和撤单。
- 单一标的、只做多；不做融资融券、做空、组合分散。
- T+1 和停牌按日线近似；无 K 线日是否进入循环取决于是否有外生日历；重试可能造成与真实成交的偏差。
- 成交量约束只是“日成交量 × 参与率”，无盘口深度和冲击成本。
- 未模拟新股、退市、ST 变更、停复牌、制度切换；ST 与板块归属是静态的。
- 固定基点滑点；复权价格不是严格的 point-in-time 信息。
- 基准按收盘价对齐；缺失或复权口径不一致时不比较/可能产生偏差。
- 样本外验证已实现，但没有显著性检验和多重检验校正。

### 11.2 使用层面的风险

- 允许价格限制只判断开盘价；无法捕捉盘中跌破/打开涨停等情形。
- `--start`/`--end` 与验证数据范围不等价；若误把验证输出当作限定区间的样本外结果，结论会错位。
- `--optimize` 的选参只看验证窗口，且参数网格小；存在过拟合与多重比较风险，不能因为“有样本外结果”就认定有效。
- 费用默认表是通用假设；实际佣金、最低收费、过户费、印花税和滑点可能不同，尤其 2015 年以前必须自定义。
- 复权序列可能含有使用未来除权信息；不同复权方式会改变历史价格和信号，数据口径必须披露。
- 基准价格口径（价格指数 vs 全收益指数）未被强制统一，跨品种比较需自行说明。
- CLI 暴露的配置少于 API；同一策略的命令不同可能产生不同结果。
- 未实现实盘交易、账户同步、涨跌停排队和撤单，不可把回测输出直接当作可执行交易指令。

### 11.3 与旧文档的口径差异（本次编写核对）

| 项 | 旧文档/帮助文字 | 当前代码行为 |
|---|---|---|
| 选参使用的是哪段数据 | `docs/quant-backtest.md` §7/§9 及 `desk.py:933` 帮助称“每折只在 train + validation 选参” | `select_parameters`（`backtest/validation.py:101`）把训练 bar 作为预热，`trade_start`/`trade_end` 限定在验证窗口，**评分只来自验证区间**；测试集不参与选参 |
| `--start`/`--end` 与验证 | 旧文档未说明二者关系，容易被理解为共同限定验证 | 主回测使用 `trade_start`/`trade_end`；验证函数接收 `--n` 加载的全部 bars，未应用 `--start`/`--end` |
| 时间序列是否选参 | 旧文档强调测试集不参与选参，但未明确时间序列模式是否使用参数网格 | `--optimize` 仅允许 `walk_forward` + `ma_cross`；`time_series` 始终用固定参数，不做参数网格选择 |
| CLI 配置面 | 旧文档列举了引擎配置项，但 CLI 并未全部暴露 | CLI 无 `lot_size`、`max_participation`、`require_volume`、`risk_free_rate`、`annual_days` 参数，只能通过 API |
| 报告“严格时间顺序”说明 | 报告固定写入“训练/验证/测试集采用严格时间顺序，未来数据不会进入历史信号或成交价格” | 未执行验证（`validation=none`）时也出现该句；语义上不构成未来数据使用的证明，应结合第 11 节阅读 |
| 策略参数校准 | “参数校准”一词可能被理解为策略参数 | 回测策略参数选择在 `select_parameters`；`core/calibrate.py` 校准的是分析规则权重，不是回测策略 |

> 本指南按代码现状编写。上述差异属于文档/帮助文字与实现的口径问题；本任务未修改源码或其他文档，后续若统一口径，应以明确说明或同步修改代码文档为准。

## 12. 相关文档与测试

- 旧的回测说明：`docs/quant-backtest.md`（含防偏差检查和报告章节的简版说明）。
- 数据与指标口径：`docs/quant-methods.md`、`docs/DATA_DICTIONARY.md`。
- 样本外验证、历史账本校准与“晋级”现状：`docs/STRATEGY_VALIDATION.md`。
- 回测队列：`docs/quant-automation.md`。
- 测试：`tests/test_backtest.py` 共 26 条，覆盖费用生效日期、交易约束、滑点、回撤/指标公式、引擎时序、数据清洗、切分、选参、报告生成和离线 CLI 流程。测试通过只说明这些断言成立，不构成策略有效性证明。
