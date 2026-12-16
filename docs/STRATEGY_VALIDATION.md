# 策略样本外验证指南

> 适用：Stock Analysis v2.0.0。  
> 依据：`backtest/validation.py`、`backtest/engine.py`、`desk.py`、`core/data.py`、`core/calibrate.py`、`core/compose.py`、`tests/test_backtest.py`、`tests/test_calibration_v5.py`、`docs/quant-backtest.md`、`docs/quant-calibration.md`。命令与参数以代码与 `--help` 为准。  
> 风险声明：样本外验证是在历史数据上的模拟，不是对未来收益的预测，也不构成投资建议。本文不宣称、也不能保证策略有效或获得任何收益。

## 1. 目标与边界

### 1.1 本仓库里存在两套不同的“验证”

| 机制 | 对象 | 实现 | 作用 |
|---|---|---|---|
| 回测样本外验证 | `buy_hold` / `ma_cross` 等回测策略 | `backtest/validation.py`；CLI `desk.py backtest --validation ...` | 在历史数据上按时间切分或滚动运行策略，输出各区间/各折指标，用于人工判断，不是自动晋级 |
| 历史账本校准 | `desk.py run` 产生的分析判断（方向性结论和规则） | `core/data.py` 的 `ledger_add`/`ledger_settle`；`core/calibrate.py`；CLI `desk.py review`、`calibrate` | 按到期日收盘价结算历史判断，统计方向准确率和规则状态，并用贝叶斯收缩生成分析规则权重；**不输出策略参数，也不评价回测策略** |

两者不能互相替代：回测的 Walk-forward 结果不能证明分析规则有效；账本命中率也不能证明某个交易策略在样本外有效。本指南分别说明。

### 1.2 边界

- 回测策略只支持日线、单标的、只做多；验证的约束与费用、滑点、T+1、涨跌停、整手、成交量参与率等假设与普通回测完全相同，详见 `docs/BACKTEST_GUIDE.md`。
- 代码中没有显著性检验（如 t 检验、bootstrap）、置信区间、多重检验校正、Purge/Embargo、滚动再训练模型、自动策略晋级/降级、参数漂移监控或交易接口。
- 代码中不存在名为“promote/晋级”的 mode、参数、命令或字段；`--validation {none,time_series,walk_forward}` 是验证模式，不是晋级模式。全仓库检索未见策略晋级实现。
- 验证只产生文件与内存结果，不会自动改写策略配置。唯一会“应用”结果的命令是 `desk.py calibrate --apply`，它只把分析规则权重写入 `config.json`（详见第 4 节），不影响回测策略和验证切分。
- 验证结果由人阅读；人类看到测试结果后反复改参数，代码不会阻止，也不会留下“这是第几次尝试”的记录。这属于纪律问题，不是本工具能够证明的部分。

### 1.3 “测试通过”与“策略有效”不是一回事

| 判定 | 它说明什么 | 本仓库中的证据 |
|---|---|---|
| 测试套件通过 | 代码在当前断言下行为正确：指标公式、费用、边界、时序隔离、切分、报告生成等 | `tests/test_backtest.py` 26 条、`tests/test_calibration_v5.py` 19 条等；这是软件回归证据 |
| 样本外回测结果存在 | 在历史数据上按某个切分得到了一组收益/回撤数字 | 报告第 11 节或 CLI `--json` 的 `validation` 字段；这是历史模拟证据 |
| 策略有效 | 在独立于选参过程的未来数据、真实成本、流动性和容量约束下，策略仍能持续达到预期，且效应不能只归因于偶然 | **本工具不能单独证明**；需要外部事先锁定的保留集、长期纸面/实盘跟踪和独立评审 |
| 分析规则权重可用 | 历史账本中有足够的方向样本，经贝叶斯收缩得到权重 | `calibrate` 的 `suggested_weights` / `applicable_weights`；仅限 `judge_sector` 规则，不代表策略有效 |

结论：**测试通过 ≠ 策略有效，回测存在样本外结果也不等于策略有效。** 本文档的目标是说明如何获得可审计的历史验证证据，以及如何避免把“有结果”误读为“有效”。

## 2. 数据与时间切分

### 2.1 输入数据与顺序

- 验证函数接收一组已清洗的 `Bar` 序列，按传入顺序切成时间连续的子序列；`time_series_split` 和 `walk_forward_splits` 都假定序列已按日期升序排列。
- 一般应先通过 `backtest.engine.prepare_bars` / `load_bars` 清洗数据：缺失 OHLC 的记录被跳过、重复日期保留最后一条、非正价格跳过、复权口径混用直接报错；清洗规则与 `docs/BACKTEST_GUIDE.md` 第 2 节相同。
- 切分按**可用 bar 数量**进行，不按自然日或交易日历长度；停牌/缺数据会使各区间的时间跨度不相等。
- CLI 的验证数据来自 `load_bars(..., n=args.n)`；`--start`、`--end` **不会**限制验证使用的 bars（只影响主回测）。因此如需按日期限定验证数据，必须在 API 层自行裁切 `bars`。
- 基准数据在可用时传入验证回测；基准缺失只会使基准比较缺失，不会自动成为“验证通过”。`--no-benchmark` 可关闭基准比较。

### 2.2 时间序列切分（`time_series_split`）

函数：`backtest/validation.py:19`

```python
time_series_split(bars, train_ratio=0.6, validation_ratio=0.2)
```

- 参数比例要求：`train_ratio > 0`、`validation_ratio >= 0`、`train_ratio + validation_ratio < 1`，否则抛 `比例非法：需 train>0, validation>=0, train+validation<1`。
- 数量：`n_train = int(n * train_ratio)`，`n_val = int(round(n * validation_ratio))`；测试集为剩余部分。若 `n_train <= 0`、`n_val < 0` 或 `n_train + n_val >= n`，抛 `样本数量不足，无法切分训练/验证/测试`；测试集为空时抛 `测试集为空`。
- 三段严格按时间顺序相邻：`train = bars[:n_train]`、`validation = bars[n_train:n_train+n_val]`、`test = bars[n_train+n_val:]`。
- 默认 0.6/0.2/0.2；例如 500 根样本切为 300 / 100 / 100。
- **没有间隔（gap/purge/embargo）**：训练、验证、测试边界直接相邻；对日线频率策略没有额外的标签清洗期。

### 2.3 Walk-forward 切分（`walk_forward_splits`）

函数：`backtest/validation.py:51`

```python
walk_forward_splits(bars, train_size, test_size, validation_size=0,
                    step_size=None, expanding=False)
```

- 参数约束：`train_size`、`test_size` 必须为正，`validation_size` 不能为负；`step_size` 缺省等于 `test_size`，必须为正。不满足时抛出相应 `ValueError`。
- 每折窗口（`start` 为当前折的验证起点）：
  - 训练：扩张模式为 `bars[:start]`（从样本开头开始），滚动模式为 `bars[start-train_size:start]`；
  - 验证：`bars[start:start+validation_size]`；
  - 测试：`bars[start+validation_size:start+validation_size+test_size]`。
- 当 `test_end > n` 时停止；一折都构造不出来时抛 `样本数量不足，无法构造任何 Walk-forward 折`。
- 返回每折的 `fold` 编号、`train`/`validation`/`test` 数据及 `ranges`（每个区间的 `start`、`end`、`n_bars`）。
- CLI 默认：`--train-size 120`、`--validation-size 20`、`--test-size 20`、`--step-size` 缺省等于测试窗口、默认滚动（不加 `--expanding`）。
- 默认场景的窗口示意（步长=测试窗口）：

```text
滚动（rolling）
折1： [训练 120][验证 20][测试 20]
折2：          [训练 120][验证 20][测试 20]
折3：                   [训练 120][验证 20][测试 20]
...

扩张（--expanding）
折1： [训练 120][验证 20][测试 20]
折2： [训练 140][验证 20][测试 20]
折3： [训练 160][验证 20][测试 20]
...
```

- 同样没有 gap/purge/embargo。若 `--step-size` 小于 `--test-size`，相邻折的测试窗口会重叠；这会重复计算同一段行情，也会让 `aggregate_test_return` 的复利汇总失真。默认步长等于测试窗口，不重叠。
- 窗口按 bar 数划分，停牌/缺数据不会自动补足日历长度；各折的实际日历跨度可以不同。

## 3. Walk-forward / 滚动验证

### 3.1 两种评估方式

`evaluate_time_series`（`backtest/validation.py:146`）和 `evaluate_walk_forward`（`:212`）都返回每个区间的独立回测结果。

**时间序列评估（单次切分，固定参数）**

- 先切分 train / validation / test。
- 训练段：仅用 train bars 运行，交易窗口覆盖 train。
- 验证段（若存在）：`history = train + validation`，交易窗口覆盖 validation；train 只作为预热历史。
- 测试段：`history = train + validation + test`，交易窗口覆盖 test；之前的段只作为预热历史。
- **不执行参数优化**：三个区间都使用 `strategy_factory()` 的同一组参数；代码没有把训练结果反馈到参数选择。
- 返回 `method`、`ratios`、`ranges`、`segments`、`results`、`split`。CLI JSON 只输出其中的 `method`、`ratios`、`segments`（每个 segment 含 `name`、`start`、`end`、`n_bars`、`metrics`）。

**Walk-forward 评估（多折滚动）**

- 按第 2.3 节切出每一折。
- 测试回测的 `history` 为“日期 ≤ 本折测试结束日的全部 bars”（实际按日期截取）；交易窗口严格为本折 test 区间的首尾日期。因此训练/验证数据只作为测试策略的预热/历史，绩效从 test 起点开始计算。
- 若提供 `param_grid`，每折独立调用 `select_parameters` 在该折的训练/验证上选择参数，再用选中参数运行本折测试；若未提供参数网格，所有折都用 `strategy_factory()` 的固定参数，`selection` 为 `None`。
- 返回 `method`、`config`、`folds`、`results`、`aggregate`。每折记录 `fold`、`ranges`、`params`、`selection`、`metrics`。
- CLI 只有加 `--optimize` 才会传入参数网格，且校验为 `--strategy ma_cross` 与 `--validation walk_forward`；否则 `--optimize` 报错。时间序列模式永远不选参。
- 使用 `param_grid` 但某折验证集为空时报 `使用 param_grid 时必须提供 validation 集`。默认 `--validation-size 20`，一般不会触发；若显式设为 0 需注意。

### 3.2 参数选择到底用哪段数据

函数：`select_parameters`（`backtest/validation.py:101`），签名要点：

```python
select_parameters(
    strategy_factory, param_grid, train_bars, validation_bars,
    instrument=None, config=None, benchmark_bars=None, calendar=None,
    metric="sharpe", metric_fn=None,
)
```

- 必须提供非空的训练集与验证集、非空的 `param_grid`。
- 对每个候选参数：把 `train_bars + validation_bars` 拼成连续序列运行回测，`trade_start = validation_bars[0].date`、`trade_end = validation_bars[-1].date`。
- 因此**训练段的回测仅作为策略预热历史；候选参数的评分只来自验证区间**。测试区间未进入 `select_parameters`。
- 评分默认取 `metrics.get(metric)`；传入 `metric_fn` 时可以自定义评分函数。CLI 只支持 `--metric` 指定 metrics 字段名，不支持自定义函数。
- 代码直接取评分的最大值，不判断指标方向；`metric` 应为“越大越好”的字段（如 `sharpe`、`total_return`、`calmar`）。所有候选都没有可用指标时抛 `没有候选参数得到可用的验证指标`。
- 注意旧文档中“只在训练+验证集选参”的表述容易被理解为对两段合并区间的绩效评分；按代码实际，训练段仅用于预热，验证段才是评分区间。这一差异也写在第 11 节。

### 3.3 汇总方式

- `evaluate_walk_forward` 的 `aggregate`：
  - `folds`：折数；
  - `positive_folds`：测试 `total_return > 0` 的折数；
  - `aggregate_test_return`：各折测试 `total_return` 的复利连乘减 1（仅对非空收益）。
- 汇总不按时间或资金权重，也不是“把各折拼成一条净值曲线”；它只是各折测试收益的复利。若测试窗口重叠，会重复计入同一行情。
- 时间序列模式没有 `aggregate` 字段，应查看各 segment 的指标。
- 两者都不提供显著性检验、标准误或置信区间；`positive_folds` 只是计数，不能替代统计推断。

### 3.4 CLI 入口与代表性命令

```bash
# 时间序列：固定参数，不选参
python3 desk.py backtest \
  --target etf:510300 --n 500 --no-fetch \
  --validation time_series --train-ratio 0.6 --val-ratio 0.2

# Walk-forward：固定参数
python3 desk.py backtest \
  --target etf:510300 --n 800 --no-fetch \
  --validation walk_forward \
  --train-size 120 --validation-size 20 --test-size 20 --step-size 20

# Walk-forward：每折在验证窗口选参（仅 ma_cross）
python3 desk.py backtest \
  --target stock:600000 --n 800 --no-fetch \
  --validation walk_forward \
  --train-size 120 --validation-size 20 --test-size 20 \
  --optimize --fast-grid 3,5,10 --slow-grid 20,40,60 --metric sharpe \
  --out reports/ --json
```

- `--fast-grid`/`--slow-grid` 的候选组合只保留 `slow > fast > 0`。
- `--validation none` 时不做验证；报告第 11 节会显示未执行样本外验证的提示。
- `--start`/`--end` 仅用于主回测；验证函数使用的数据范围由 `--n` 及 API 传入的 bars 决定。
- 回测 CLI 的完整参数、数据要求和费用规则见 `docs/BACKTEST_GUIDE.md`。

## 4. 参数校准与历史账本

### 4.1 历史账本是什么

- 历史账本是 `desk.py run` 生成的**分析判断记录**，不是策略回测的折记录，也不是交易记录。它记录目标、方向倾向、条件、失效条件、规则明细和市场状态，并在未来第 horizon 个交易日按收盘价对方向结算。
- 账本存放在 SQLite 的 `ledger` 表；只保存在本地数据库，不随仓库分发。
- 主要函数：`core/data.py:ledger_add`（`:227`）、`core/data.py:ledger_settle`（`:272`）、`core/calibrate.py:calibrate`（`:206`）。
- **它不是策略参数寻优记录，也不与 Walk-forward 的 `select_parameters` 相连。**

### 4.2 入账：`ledger_add` 与 `desk.py run`

调用关系：`desk.py run` 生成分析结果后调用 `data.ledger_add(conn, target, facts, horizon, now=None)`；`run --horizon` 默认 5。

| 项目 | 行为（以代码为准） |
|---|---|
| 入账条件 | 只登记有方向倾向的判断：`偏多 → 看多`、`偏空 → 看空`、`中性 → 中性`；数据不足、倾向无法映射或缺少目标时返回 `None`，不登记 |
| 同日重复 | `desk.py run` 在登记前检查同日未结算重复（`ledger_open`）；同目标同日已有 open 记录则跳过 |
| `created` | 登记时间戳，格式 `YYYY-MM-DD HH:MM:SS`；可以由 `now` 传入，否则当前时间 |
| `target` | `typ:code`，如 `stock:600000`、`etf:510300`；索引/市场、板块/主题可映射为相应代码 |
| `stance` | 看多 / 看空 / 中性 |
| `conditions` / `invalidation` | 判断的条件与失效条件，保存为 JSON |
| `rules` | 本次判断涉及的规则及方向（条件/反驳），保存为 JSON |
| `regime` | 决策时点的市场状态标签；取不到时为“未知” |
| `ref_price` / `ref_date` | 参考价格和参考日；参考价优先取快照报价，否则回退最近收盘价（具体取价见 `_ledger_ref_price`） |
| `horizon` | 展望交易日数；无效值按 5 解析，至少为 1 |
| `settle_date` | `created` 日期后的第 horizon 个交易日（优先使用 `idx:sh000001` 交易日历，日历不足时退化为跳过周末） |
| `status` / `settle_state` | 初始为 `open` / `pending` |

### 4.3 结算：`ledger_settle` 与 `desk.py review`

- `desk.py review` 用法要点：`--as-of`（截止日）、`--refresh`（只在本地缺结算日 K 线时尝试补数据）；默认不刷新。`--target` **只影响显示过滤，不改变当次批量结算的记录集合**。
- `ledger_settle(conn, limit=50, as_of=None, allow_refresh=False)` 只处理 `status='open'`、`settle_date` 不晚于截止日的记录，默认单次最多 50 条；可重复调用继续处理剩余到期记录（幂等）。
- 结算价只取**结算日当天收盘价**：优先 K 线收盘；板块/行业目标可回退板块/行业日线收盘。不会用 `review` 时点的最新价或盘口价冒充历史结算价。
- 到期但缺结算日收盘价：记录保持 `open`，`settle_state='data_missing'`，note 说明“结算日缺少收盘价”；以后数据补齐可重试。`--refresh` 只在缺价时按需联网刷新，仍只使用结算日收盘价。
- 缺少参考价：记录会变为 `settled`、`result='data_missing'`、`ret_pct=NULL`、`settle_state='data_missing'`。
- 正常结算：`status='settled'`，写入 `settle_price`、`result`、`ret_pct`、`settle_source`、`settled_at`；`settle_state='settled'`。
- 幂等：只在 `status='open'` 时更新，重复执行不会重复计数。旧账本结果别名（如“对/错/平盘/中性/无参考价”）有兼容映射。
- `review` 输出的 `stats` 字段：`settled`、`judged`、`hits`、`misses`、`flat`、`neutral`、`data_missing`、`attempted`、`cutoff`、`hit_rate`（百分比）。方向准确率只用 `hit` 和 `miss` 计算；`flat`、`neutral`、`data_missing` 不计入方向准确率的分母。

方向结果判定：

| 结果 | 条件 |
|---|---|
| `hit` / `miss` | 看多：收益率 > 0 为 hit、< 0 为 miss；看空相反 |
| `flat` | 方向判断的收益率近似为 0 |
| `neutral` | 中性判断 |
| `undetermined` | 无法确定方向（如其它 stance 或旧数据结构无法判定） |
| `data_missing` | 缺结算价、缺参考价或其它无法判定的数据缺失情形 |

注意：`core/data.py:321` 的入账结算用 `abs(ret_pct) < 1e-9` 判 `flat`，而 `core/calibrate.py:111` 在六状态归类时用 `abs(pct) <= 1e-9`；两者在恰好等于 `1e-9` 的极端边界上口径不同，见第 11 节。

### 4.4 校准：`calibrate`

`desk.py calibrate` 用法要点：

- `--as-of`：截止日，默认今天；只统计 `created` 日期不晚于该日的记录，并用于判断哪些结算日尚未到期（未来的结算日按 pending 处理）。
- `--min-ts`：按 `created` 过滤的最小时间戳；长度为 10 时按日期比较，否则按完整字符串比较。
- `--json`：打印校准结果 JSON；不带时打印文本表。
- 校准本身不修改账本。

六状态定义（实现于 `core/calibrate.py`）：

- `not_triggered`：判断未涉及该规则；对规则级统计而言，记录中没有该规则时也归此状态。
- `pending`：`settle_date` 晚于 `--as-of`。
- `data_missing`：已到期但缺数据、状态未结算或结果为 `data_missing`。
- `undetermined`：结果为中性/平盘/无法确定，或方向信息不足以判定。
- `hit` / `miss`：有方向且收益率绝对值和方向可用时，按实际涨跌判断规则是否成立。

规则级判定使用**实际涨跌**，而不是记录当时的 stance：规则方向为 `cond` 时，需要实际收益率为正；为 `refute` 时，需要实际收益率为负；否则计 miss。规则方向缺失或记录状态为无法判定时归为 `undetermined`；记录状态为 pending/data_missing 等时向规则状态传播；记录未包含该规则时为 `not_triggered`。

校准输出字段（`calibrate()` 返回）：

| 字段 | 含义 |
|---|---|
| `rows` | 方向性已结算样本数（hit+miss） |
| `hit_rate` | 方向命中率（hit/rows，空样本为 None） |
| `states` | 六状态计数 |
| `per_rule[name]` | 每规则：`n`、`correct`、`wrong`、`accuracy`、`shrunk`、`weight`、`states` |
| `suggested_weights` | 所有 `n>0` 规则的收缩权重（含低样本） |
| `applicable_weights` | 排除低样本（`n < 8`）后的可用权重 |
| `low_sample` | 低样本规则名列表 |
| `by_regime` | 按决策时点市场状态分组的同结构结果 |
| `prior` | 先验参数 `{alpha: 4.0, beta: 4.0, n0: 8.0}` |
| `as_of`、`min_ts`、`legacy_rows`、`total` | 截止日、最小时间戳、旧账本记录数、参与统计的记录数 |

贝叶斯收缩公式：

- 先验 Beta(4, 4)，`n0 = 8`；
- `shrunk = (correct + 4) / (n + 8)`；
- `weight = clip(1 + 2 × (shrunk − 0.5), 0.5, 2.0)`；
- `n < 8` 的规则列入 `low_sample`，其权重只在 `suggested_weights` 中，不进入 `applicable_weights`。

`--apply` 的行为：

- 没有可应用权重时打印“无满足最小样本的规则，未写入 rule_weights（低样本仅作提示）。”，不写配置。
- 有可用权重时，把 `applicable_weights` 写入配置的 `rule_weights` 字段。
- **实现细节**：配置通过 `store.cfg_path()` 读取（可能受 `STOCK_CONFIG` 环境变量影响），但写入路径固定为 `Path(__file__).parent / "config.json"`（仓库根 `config.json`）。若使用 `STOCK_CONFIG` 指向其它配置文件，可能出现“读 A、写 B”的情况，见第 11 节。
- 这些权重只被 `core/compose.py` 的 `judge_sector` 使用（它读取 `rule_weights` 给规则名加权，缺省 1.0）。当前只有板块/主题规则引擎产出 `rules` 明细。
- 再次强调：`rule_weights` 是**分析规则权重**，不是策略参数；不参与 `select_parameters`，也不影响 `--optimize`。

### 4.5 账本与回测验证不能互相替代

- 账本记录的是“分析判断的方向是否兑现”，没有仓位、费用、滑点、T+1、资金约束，也没有 Walk-forward 训练/验证/测试的概念。
- 回测记录的是策略在模拟交易约束下的绩效，不包含分析层的规则权重，也不能为规则统计提供样本。
- 若要评估“分析规则”本身，只能依赖账本和 `calibrate`；若要评估“交易策略”，只能依赖回测和 `evaluate_*`。任何“账本命中率高所以策略有效”或“回测夏普高所以规则可靠”的推论都不成立。

## 5. 过拟合防范

### 5.1 代码提供的基础保护

- **测试集不进入参数选择**：`select_parameters` 只把训练和验证拼在一起，评分窗口限定为验证区间；最终测试数据没有进入评分。
- **分折独立选参**：Walk-forward 每折用该折自己的训练/验证数据选参，再在该折测试窗口评估；不把后面折的数据或未来折的测试结果用于前面折的选参。
- **预热只用过去数据**：测试段回测的 `history` 截断到测试结束日，交易窗口从测试首日开始；不会用测试结束日之后的数据产生信号。
- **账本按到期日结算**：结算只取结算日收盘价；未到期的记录保持 pending；`calibrate --as-of` 排除截止日之后的记录，避免把未来信息计入历史统计。
- **入账时冻结事实**：`conditions`、`invalidation`、`rules`、`regime` 在登记时写入，后续不会因行情变化而重写。
- **缺失与无效单列**：`data_missing`、`flat`、`neutral`、`undetermined` 都不计入方向准确率分母；避免把缺数据当成命中或失败。
- **幂等结算**：重复运行 `review` 不会重复更新已结算记录。

### 5.2 代码没有提供的保护

- 没有 Purge/Embargo 或标签重叠隔离；默认切分边界相邻。
- 没有多重检验校正；参数网格搜索的每个候选都相当于一次试验，但代码不会记录试验总数或做显著性调整。
- 没有“测试集锁定”或试验登记：测试集可以被反复评估，代码不会阻止或记录。
- 没有自动数据泄漏检测（自定义策略若使用未来数据，验证框架不会识别）。
- 没有参数稳定性、滚动再训练、置信区间、bootstrap 或显著性检验。
- 没有自动策略晋级、降级、淘汰或“通过阈值”配置。
- 账本校准只对外部分析规则生效；不解决回测策略的过拟合问题。

### 5.3 使用者的纪律要求

- 在查看测试集结果前，先固定数据快照、策略逻辑、参数网格、验证窗口、指标和评价标准；固定后不再根据测试结果修改。
- 保留一次未用于任何探索的保留集（例如用 API 把最后一段 bars 留出，仅做一次固定参数评估）；不要把它混进 `--optimize` 的验证窗口。
- 记录所有尝试过的参数/窗口/策略，包括失败尝试；只报告“最漂亮的一次”属于选择性报告。
- 如果必须根据测试结果继续迭代，应承认已失去无偏样本外证据，并重新留出真正未看过的未来数据。
- 同时报告费用/滑点敏感性和数据质量问题；不要只挑一个有利的指标值。

## 6. 稳健性检查（使用现有能力，人工执行）

代码没有内置自动化稳健性套件。以下检查可以使用现有 CLI/API 完成，但必须由人工预先定义并记录；看到结果后再改检查标准会削弱证据价值。

1. **多种验证方式**：分别运行 `--validation time_series` 与 `--validation walk_forward`。时间序列只有一次切分；Walk-forward 给出多折结果，二者结论不同要解释。
2. **窗口敏感性**：预先登记并使用不同的 `--train-size`/`--validation-size`/`--test-size`（或不同的 `--train-ratio`/`--val-ratio`），观察测试区间和汇总是否稳定。不要在看到结果后无限增加窗口直到“好看”。
3. **费用与滑点敏感性**：用 `--slippage-bps` 改变滑点；用 `--fee-config` 替换费用规则（自定义规则会整体替换内置表，需完整覆盖日期）；用 API 调整 `lot_size`、`max_participation`、`require_volume`。观察扣除成本后结论是否仍成立。
4. **资金规模**：用 `--initial-cash` 或 API 改变初始资金；整手和资金约束会使小额资金难以按目标权重成交。
5. **基准与简单策略对照**：比较 `--no-benchmark` 与带 `--benchmark idx:sh000300` 的结果，并单独运行 `--strategy buy_hold`；确认收益并非仅来自市场整体上涨。
6. **参数稳定性**：在 Walk-forward 的 `folds` 中查看每折选出的 `params` 是否频繁跳变；查看 `selection.candidates` 的候选数量。频繁跳变提示对数据敏感，但这只是观察，代码不做稳定性检验。
7. **拒绝与数据质量**：检查报告中的拒单原因统计、`data_meta` 的 `n_invalid`、`issues`、`volume_missing_rows`。拒单过多或数据质量差的折，其绩效不应被当作强证据。
8. **多次试验的完整性**：保存所有试验的 JSON/报告与参数；由于代码不自动记录试验次数，需要人工台账，以便认识多重比较风险。
9. **账本侧稳健性（与回测独立）**：查看 `low_sample`、`by_regime` 与六状态计数；低样本规则不应实际应用权重（`applicable_weights` 已排除 `n<8`）；`--as-of` 回放时不得使用之后才登记的数据。

## 7. “晋级”流程：代码现状与人工建议

### 7.1 代码中实际存在的内容

| 动作/对象 | 实际行为 | 是否策略晋级 |
|---|---|---|
| `desk.py backtest --validation time_series` | 固定参数的训练/验证/测试切分回测 | 否，只生成结果 |
| `desk.py backtest --validation walk_forward [--optimize ...]` | 多折样本外评估；`--optimize` 每折在验证窗口选参 | 否，只生成结果 |
| `desk.py automate backtest submit/list/run/cancel` | 本地任务队列；状态只表示执行是否成功/失败/取消 | 否，且不交易 |
| `desk.py calibrate --apply` | 把满足 `n>=8` 的分析规则权重写入 `rule_weights` | 否；它只影响 `judge_sector` 的分析规则评分 |
| 配置中的 `rule_weights` | `core/compose.py:868` 读取，用于板块/主题规则判断 | 否；不进入回测策略 |
| “晋级 / promote / 晋升”命令、mode 或字段 | **不存在** | — |

因此，按当前代码，**没有可执行的自动“策略晋级”流程**。无法通过某个 flag 把策略从“候选”升级为“上线”，也没有晋级状态机或审批字段；`backtest_jobs.status` 只是任务执行状态。若旧文档或口头流程暗示存在晋级命令，应以代码为准修正。

### 7.2 建议的人工评审流程（非代码功能）

> 以下仅为人工流程建议，项目代码不实现、不记录、不强制执行；任何“上线”决定都在代码之外。

1. **事先登记假设**：策略逻辑、数据区间、参数候选网格、验证方式与窗口、评价指标、费用假设、停止条件，先写入外部评审记录。
2. **确认数据**：保存数据快照与日期，检查 `data_meta` 的数据质量、复权口径、成交量单位和基准可用性；确认验证使用的 bars 范围（不要误用 `--start`/`--end`）。
3. **执行固定验证**：首选 Walk-forward 并用 `--optimize` 做逐折选参（仅 `ma_cross`）；同时保留固定参数 Walk-forward 和时间序列结果。保存 Word 报告与 JSON 摘要。
4. **稳健性检查**：按第 6 节逐项执行并记录；检查每折参数、费用/滑点敏感性、基准与 `buy_hold` 对比、拒单与数据质量。
5. **保留集最终评估**：若需要独立保留集，应在任何调参前通过 API 留出，并以固定参数只评估一次；不要用测试集反复“最后确认”。
6. **人工评审**：由外部评审人检查报告、代码、数据、试验台账和失败尝试；记录结论、理由、日期、评审人与拒绝/接受的原因。代码没有审批或晋级字段，必须存在代码之外的记录中。
7. **部署前另行处理**：本仓库没有实盘交易接口；任何实盘接入、资金管理和风控都不在回测/验证代码范围内，且需要独立评审。

## 8. 验证记录字段

### 8.1 回测验证生成的字段

**CLI `--json` 顶层字段**（`desk.py` 的 `cmd_backtest`）：

`target`、`strategy`、`params`、`report`、`start`、`end`、`metrics`、`benchmark_symbol`、`benchmark_metrics`、`validation`。

- `metrics` 的字段定义见 `docs/BACKTEST_GUIDE.md` 第 6 节（包括 `total_return`、`annualized_return`、`sharpe`、`max_drawdown`、`calmar`、`trade_count`、`win_rate`、`turnover` 等）。
- `time_series` 验证的 `validation` 字段：`method`、`ratios`、`segments`；每个 segment 含 `name`、`start`、`end`、`n_bars`、`metrics`。
- `walk_forward` 验证的 `validation` 字段：`method`、`config`、`aggregate`、`folds`。
  - `config`：`train_size`、`validation_size`、`test_size`、`step_size`、`expanding`；
  - `aggregate`：`folds`、`positive_folds`、`aggregate_test_return`；
  - 每折 `fold`：`fold`、`ranges`、`params`、`selection`、`metrics`；
  - `selection` 为 `None` 或 `{best_score, candidates}`。
- CLI 的 `report` 字段给出报告路径；报告内含嵌入的生成命令（由 `sys.argv` 构造）。`--json` 输出到标准输出，代码本身不另存 JSON 文件；若需留档，由使用者自行重定向保存。
- 若通过 API 调用，`evaluate_time_series` 还返回 `ranges`、`results`、`split`；`evaluate_walk_forward` 还返回 `results`（`BacktestResult` 列表）。`BacktestResult.to_dict()` 的完整字段见 `docs/BACKTEST_GUIDE.md` 第 8.3 节。
- 自动化任务（若使用）的记录字段：`backtest_jobs` 表的 `id`、`fingerprint`、`params`、`status`、`created`、`started`、`finished`、`exit_code`、`result`、`error`、`log_path`（见 `automation/store.py`）。这些是任务执行记录，不是策略有效性字段。

### 8.2 历史账本与校准记录字段

**`ledger` 表字段**：

`id`、`created`、`horizon`、`target`、`stance`、`conditions`、`invalidation`、`ref_price`、`ref_date`、`settle_date`、`status`、`rules`、`regime`、`settle_state`；结算后还会写入 `settle_price`、`result`、`ret_pct`、`settle_source`、`settled_at`、`note`。

- `status`：`open` / `settled`；`settle_state`：`pending` / `data_missing` / `settled`。
- `result`：`hit` / `miss` / `flat` / `neutral` / `undetermined` / `data_missing`，并兼容旧别名。
- `conditions`、`invalidation`、`rules` 是 JSON 文本；`rules` 含规则名与条件/反驳方向；`regime` 是决策时点的市场状态标签。

**`review` 统计字段**：`settled`、`judged`、`hits`、`misses`、`flat`、`neutral`、`data_missing`、`attempted`、`cutoff`、`hit_rate`。

**`calibrate` 输出字段**：`rows`、`hit_rate`、`states`、`per_rule`、`suggested_weights`、`applicable_weights`、`low_sample`、`by_regime`、`prior`、`as_of`、`min_ts`、`legacy_rows`、`total`；`per_rule[name]` 含 `n`、`correct`、`wrong`、`accuracy`、`shrunk`、`weight`、`states`。

### 8.3 代码没有的字段

- 没有“策略晋级状态”“审批人”“晋级日期”“上线标记”等字段；`backtest_jobs.status` 只表示任务执行状态。
- 没有统计显著性、置信区间、多重检验校正、参数稳定性评分字段。
- 没有“验证记录”专用表；回测验证字段只存在于报告/JSON/API 返回值和自动化任务结果中；账本表记录的是分析判断，不是回测验证记录。
- 没有记录每次试验尝试次数的字段。

## 9. 局限与禁止事项

### 9.1 已知局限

- 切分按 bar 数量、默认无间隔/清洗期；测试窗口可因自定义步长重叠；无 Purge/Embargo。
- 参数网格的每个候选都参与验证评分，代码没有多重比较校正或显著性检验；`--optimize` 可能放大过拟合。
- 时间序列切分只有一次固定切分；其测试结论对起点长度敏感。
- 回测验证使用历史日线、固定滑点和简化成交假设；不能覆盖盘口、冲击成本、涨跌停排队、制度变更、退市和极端流动性。
- 样本外结果不锁定；代码不记录试验历史，使用者可以看测试结果后继续修改，从而让“样本外”变质。
- 账本：`created` 是登记时刻，不支持补造过去时点的入账快照；`--as-of` 只是过滤/回放视角，不会重建历史数据时点。事后补录的账本不能当作真实前瞻记录。
- 账本 `review`/`calibrate` 的 `--as-of` 选择不会修改已结算记录；已结算结果若来自后续补录，也不受历史时点保证。
- 结算价未做除权/复权还原（见 `docs/quant-calibration.md` 已知限制）；交易日历不完整时结算日可能退化为跳过周末；缺失数据会进入 `data_missing` 而不是自动修复。
- 账本规则明细目前只有板块/主题的 `judge_sector` 产生；其它目标虽可能入账，但没有同等的规则归因。
- `--target` 在 `review` 中只影响显示；不要误以为可按目标单独结算。
- 单次 `review` 默认最多结算 50 条到期记录；记录多时需重复执行。
- `rule_weights` 只用于分析层；不要把它当作回测策略参数或交易信号。
- 费用规则、复权口径、成交量单位、基准对齐等数据/交易假设限制详见 `docs/BACKTEST_GUIDE.md`。

### 9.2 禁止事项

- **禁止**把“测试通过”或“报告已生成”表述为“策略有效”或“可以盈利”。
- **禁止**用最终测试集调参后仍宣称该测试集是干净的样本外证据。
- **禁止**只报告成功尝试、隐藏失败参数或修改验证窗口直到指标变好。
- **禁止**用 `--start`/`--end` 误以为验证范围被限制；验证使用的是 `--n` 加载的数据，须自行核对。
- **禁止**把 `data_missing` 当作 miss 或 hit，把 `flat`/`neutral` 当作命中，或把低样本规则权重当作可靠结论；`applicable_weights` 已排除 `n<8`，不应绕过这一门槛。
- **禁止**把账本方向命中率直接当作策略胜率、把规则权重当作策略参数，或把两者混在一起宣称“验证通过”。
- **禁止**在没有数据时点记录的情况下，用 `--as-of` 伪造历史回放；`--as-of` 不能修复事后补录的数据。
- **禁止**把回测/账本结果作为收益承诺或投资建议；不保证任何收益。
- **禁止**把 `calibrate --apply` 当作策略晋级；它只写分析规则权重，且存在配置读取/写入路径可能不一致的问题（见第 11 节）。
- **禁止**忽略 `report` 中的假设、拒单统计、数据质量与限制章节后只看总收益。

## 10. 检查清单

### 10.1 验证前

- [ ] 数据已清洗，日期升序；记录数据来源、复权口径、成交量单位和缺失情况。
- [ ] 固定 `--n`、日期范围与基准；确认 `--start`/`--end` 不影响验证范围。
- [ ] 策略逻辑和参数网格事先固定；不使用测试结果决定网格。
- [ ] 明确验证方式（time_series / walk_forward）、比例或窗口大小、步长、是否需要 `--optimize`、选参指标。
- [ ] 确认 `--optimize` 只用于 `ma_cross` + `walk_forward`；确认验证集非空（`--validation-size` 不为 0 或上下文满足）。
- [ ] 明确费用、滑点和资金假设；需要时准备完整的自定义费用规则 JSON。
- [ ] 计划保留集（若有）已在任何探索前留出。

### 10.2 验证中/后

- [ ] 保存报告和 JSON；记录命令、数据快照、报告路径与环境。
- [ ] 检查 `time_series` 三段指标、`walk_forward` 每折 `ranges`/`params`/`selection`/`metrics`。
- [ ] 检查 `aggregate_test_return`、`positive_folds`；注意测试窗口是否重叠。
- [ ] 进行费用/滑点敏感性、基准与 `buy_hold` 对比、参数稳定性与数据质量检查（第 6 节）。
- [ ] 保存所有尝试记录，不只保留最佳结果。

### 10.3 账本侧

- [ ] 方向判断才入账；确认数据不足/未知倾向没有入账。
- [ ] 核对 `created`、`ref_price`、`ref_date`、`settle_date`、`rules`、`regime`。
- [ ] 用 `--as-of` 复盘时只使用当时已登记的数据；不使用未来结算日数据。
- [ ] `review` 后检查 `data_missing`/`flat`/`neutral` 是否被正确排除在方向准确率之外。
- [ ] `calibrate` 检查 `low_sample`；`--apply` 只接受 `applicable_weights`，并核对写入路径与配置来源是否一致。
- [ ] 账本校准结果不用于宣称回测策略有效。

### 10.4 晋级/上线前（若有人工流程）

- [ ] 有代码内的样本外报告与 JSON，且有代码外的评审记录。
- [ ] 有独立的保留集或未来纸面跟踪设计；不把已有测试集再次当作“最终确认”。
- [ ] 有失败尝试记录、成本敏感性记录和已知限制说明。
- [ ] 明确本仓库不存在自动晋级命令；审批与上线决定由代码外流程负责；本仓库不提供实盘交易接口。

## 11. 旧文档不一致与代码缺口（本次编写核对）

| 项 | 旧文档/帮助文字 | 当前代码行为 |
|---|---|---|
| 选参口径 | `docs/quant-backtest.md` §7/§9 与 `desk.py:933` 帮助称“只在训练+验证选参”；README 提到验证与选参 | `select_parameters` 将训练 bars 作为预热，评分窗口为验证区间（`backtest/validation.py:101`）；训练区间本身的收益不计入选参评分 |
| 验证数据范围 | 旧文档未明确 `--start`/`--end` 与验证的关系 | 验证函数使用 `--n` 加载的全部 bars；`--start`/`--end` 只覆盖主回测（`desk.py` 的 `cmd_backtest`） |
| 时间序列模式与选参 | 旧文档列有参数网格和选参说明，容易被理解为时间序列也会选参 | `--optimize` 仅允许 `walk_forward` + `ma_cross`；`evaluate_time_series` 使用固定参数，不调用 `select_parameters` |
| `calibrate --apply` 写入路径 | `docs/quant-calibration.md` 只说写 `rule_weights` 到 `config.json` | 读取通过 `store.cfg_path()`（可受 `STOCK_CONFIG` 影响），但写入固定为仓库根 `config.json`（`desk.py:523`）；存在读 A 写 B 的可能 |
| flat 边界 | `docs/quant-calibration.md` 写 `|ret_pct| <= 1e-9` | `core/data.py:321` 用 `< 1e-9`；`core/calibrate.py:111` 用 `<= 1e-9`，三处对边界处理不完全一致 |
| 报告时间顺序声明 | 报告第 3 节固定写“训练/验证/测试集采用严格时间顺序…”（`backtest/report.py:216`） | 未执行验证（`validation=none`）时该句也会出现；它不能作为已切分/已做样本外验证的证据 |
| 自动晋级流程 | 文档/测试目录可能期待存在“策略晋级”章节 | 代码中不存在策略晋级 mode/参数/命令/状态；`calibrate --apply` 只应用分析规则权重；`backtest_jobs.status` 只是任务执行状态 |
| CLI 验证配置范围 | 旧文档列出的引擎配置项多于 CLI 参数 | CLI 无 `lot_size`、`max_participation`、`require_volume`、`risk_free_rate`、`annual_days`；需使用 API |
| 测试计数 | 阶段9结束基线为“八套既有 158 + 分层 32 = 190”，阶段10新增 6 条文档校验后合计 196 | README、`docs/testing.md` 已在阶段10统一为 196（158 + 32 + 6）；后续增删测试需同步；以实际运行结果为准 |
| “参数校准”一词 | 任务/旧文档中的“参数校准”容易指向策略参数 | 仓库中的 `core/calibrate.py` 校准分析规则权重；策略参数选择在 `select_parameters`，两者不是同一机制 |

> 本指南以代码为准记录上述差异。阶段10收尾已同步或标注部分旧文档表述；未改变行为的实现差异仍保留在此表，后续应按代码结论处理。

## 12. 相关文档与测试

- 回测使用指南：`docs/BACKTEST_GUIDE.md`。
- 旧的回测/验证说明：`docs/quant-backtest.md`；历史账本说明：`docs/quant-calibration.md`；指标口径：`docs/quant-methods.md`；自动化队列：`docs/quant-automation.md`。
- 测试：`tests/test_backtest.py`（26 条）覆盖时间序列切分、Walk-forward 滚动/扩张、`select_parameters`、`evaluate_time_series` / `evaluate_walk_forward` 的选参与时序隔离；`tests/test_calibration_v5.py`（19 条）覆盖账本入账、结算幂等、六状态、规则方向判定、`as_of` 过滤、按 regime 分组、贝叶斯收缩和校准 JSON/应用。
- 测试通过只证明这些断言在测试数据上成立；**不构成策略有效或未来收益的证明**。
