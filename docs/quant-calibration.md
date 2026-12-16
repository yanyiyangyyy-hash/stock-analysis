# 阶段5方法说明：规则校准与历史账本

本文对应阶段5（任务书第 7 节）：规则校准与历史账本。目标是让每一条历史判断可对应到明确的结算时点与可复算的结算价，只使用当时已经可得的信息统计规则命中率，并用可解释的收缩方法给出参考权重。校准结果是本工具自身样本的历史统计，**不是未来收益概率，也不构成投资建议**。

涉及文件：`core/data.py`（入账/结算/结果枚举）、`core/calibrate.py`（六状态统计与贝叶斯收缩）、`data/database.py`（schema v3 与旧库迁移）、`desk.py`（`review` / `calibrate` 子命令）。

## 1. 账本生命周期

### 1.1 入账 `data.ledger_add(conn, target, facts, horizon, now=None)`

- 只登记有方向倾向的判断：`偏多` → `看多`，`偏空` → `看空`，`中性` → `中性`；`数据不足` 或未知倾向不登记（返回 `None`）。
- `target` 需含 `typ` 与 `code`。写入 `symbol = "typ:code"`。
- 参考价优先取 `facts["target"]["quote"]["price"]`，参考日取 `quote.fetched_at` 的日期；盘口缺失时回退到最后一根有 `close` 的 K 线及其日期；两者都没有时保持 `None`，不填 0。
- 创建时间 `created` 由 `now` 生成，格式 `YYYY-MM-DD HH:MM:SS`。`settle_date` 为 `created` 日期之后第 `horizon` 个交易日：优先用 `idx:sh000001` 交易日历；日历不可用时按“跳过周末”近似。实际交易日历不完整时可能落到非交易日，这是已知限制。
- 同时写入当时已经存在的 `conditions`、`invalidation`、`rules`（规则明细，元素为 `{name, side, ...}`）以及决策时点的 `regime`（来自阶段3市场状态）；`settle_state` 初始为 `pending`。这些字段不会在结算时被当前市场状态覆盖。
- `horizon` 会被限制为至少 1。`ledger_add` 本身不按“同日同标的”去重；`desk.py run` 在登记前会检查同日未结算记录并跳过重复登记。

### 1.2 到期结算 `data.ledger_settle(conn, limit=50, as_of=None, allow_refresh=False)`

1. 截止日 `cutoff`：`as_of` 指定时取其日期；否则取 `repository.expected_trade_date(conn)`（最近一个应有收盘的交易日）。
2. 只扫描 `status='open'`、`settle_date IS NOT NULL`、`settle_date <= cutoff` 的记录，按结算日、id 排序，默认每批最多 50 条。
3. 结算价**只取结算日当天收盘价**：
   - 先查 `kline` 中 `symbol=target AND date=settle_date` 的 `close`，来源记为 `kline_close`；
   - 板块/行业目标若 K 线缺失，回退 `sector_daily` 当日 `close`，来源记为 `sector_daily_close`；
   - 不使用 `review` 当日最新价、实时盘口或未来价格。`allow_refresh=True` 时，只有本地缺结算日 K 线才按需联网补 K 线，补完仍只读结算日收盘价；刷新异常不抛出，保持数据缺失。
4. 缺结算日收盘价：写 `settle_state='data_missing'` 与说明，保持 `status='open'`，以后可重试；不当作失败、不填 0。
5. 参考价缺失或为 0：写 `result='data_missing'`、`status='settled'`，收益率为 `NULL`，不制造 0 收益。
6. 否则 `ret_pct = (settle_price / ref_price - 1) * 100`，结果：
   - `stance='看多'` 且 `ret_pct>0` → `hit`；`ret_pct<0` → `miss`；
   - `stance='看空'` 且 `ret_pct<0` → `hit`；`ret_pct>0` → `miss`；
   - `|ret_pct| <= 1e-9` → `flat`；
   - `stance='中性'` → `neutral`；
   - 其他 stance → `undetermined`。
7. 更新语句带 `WHERE id=? AND status='open'` 且只在 `rowcount` 成立时写入结果；重复执行不会重复结算或改写历史结果。
8. 关闭 `status='settled'`，记录 `settled_at`、`settle_source`、`settle_state='settled'` 与 `note`。
9. 返回 `(明细[], stats)`。`stats` 的 `settled` 含可判定的 `hit/miss`、`flat/neutral/undetermined` 以及参考价缺失的 `data_missing`；`judged` 仅含 `hit/miss`；`hit_rate` 为 `hits / judged * 100`（无方向样本时为 `None`）。`data_missing` 单独计数。

### 1.3 结果枚举兼容

`data.ledger_result(value)` 把新旧结果统一为：

| 稳定枚举 | 含义 | 兼容的旧值标签 |
| --- | --- | --- |
| `hit` | 已触发且方向正确 | `对`、`正确`、`命中` |
| `miss` | 已触发且方向错误 | `错`、`错误`、`未命中` |
| `flat` | 到期平盘（|收益|≈0） | `平盘` |
| `neutral` | 中性判断 | `中性` |
| `data_missing` | 缺数据 | `无参考价`、`no_ref`、`无数据` |
| `undetermined` | 无法判断 | `无法判断` |

`ledger_result_label()` 用于 CLI/报告展示；未知值原样返回。旧账本的 `hit/miss/对/错/无参考价/中性` 与 stance `偏多/偏空` 均不修改原记录，由 `core/calibrate.py` 在读取时规范化。

## 2. 六状态校准

`core/calibrate.py:calibrate(conn, min_ts=None, as_of=None)` 只纳入 `created` 日期不晚于 `as_of` 的记录；`min_ts` 可按日期或完整时间截断创建时间。结算日晚于 `as_of` 的记录即使旧库已提前写入结果，也按“尚未到期”处理，避免未来信息回灌。

每条记录按以下优先级归入六状态：

| 状态 | 中文 | 判定 |
| --- | --- | --- |
| `not_triggered` | 未触发 | stance 不是看多/看空（例如中性） |
| `pending` | 尚未到期 | `settle_date > as_of`，或未结算且结算日还未到 |
| `data_missing` | 数据缺失 | 已到期但未结算，或 `settle_state='data_missing'`，或结果/价格缺失 |
| `undetermined` | 无法判断 | 已结算但 `flat/neutral/undetermined`，或重算收益率为 0，或缺少可用的规则方向 |
| `hit` | 已触发且正确 | 有方向倾向且历史结果与实际涨跌一致 |
| `miss` | 已触发且错误 | 有方向倾向且历史结果与实际涨跌相反 |

方向准确率只使用 `hit` 与 `miss`：

- 记录级：`hit_rate = hit / (hit + miss)`，无方向样本为 `None`。
- 规则级：`accuracy = correct / (correct + wrong)`，无样本为 `None`。**所有错判都在分母中**，不会只统计命中。未触发、未到期、数据缺失、无法判断、平盘/中性都不进入方向准确率。

`failed` 类记录不会补成 0；数据不足的旧结果保持缺失语义。

### 2.1 规则正确性按实际涨跌判定

`rules` 中每条规则有 `side`：

- `cond`：规则是“支持当前方向”的条件；若记录的实际收益率为正（上涨）则为正确，否则为错误；
- `refute`：规则是“反驳当前方向”的条件；若实际收益率为负（下跌）则为正确，否则为错误。

这里不使用“规则方向是否与 stance 标签一致”这种同义反复作为验证：规则的正确性来自结算日实际价格方向，stance 只决定记录级 hit/miss。缺少 `side` 或无法得到实际方向时，规则状态为 `undetermined`。规则未出现在某条记录中时，该记录对该规则记为 `not_triggered`；结算记录本身的 `pending/data_missing/undetermined` 也会传给涉及的规则。

### 2.2 按决策时点市场状态分组

`regime` 入账时冻结，校准时按 `regime` 分组；旧数据缺失记为 `未知`。每个分组同样返回六状态、方向样本数、命中率和规则表。分组结果受样本量限制，不构成对各市场状态稳定性的统计检验。

## 3. 贝叶斯收缩与建议权重

每个规则使用相同先验：Beta(4, 4)，均值 0.5，等效样本量 8（不是把先验概率当真实胜率）。

- 先验：`p ~ Beta(α=4, β=4)`；
- 似然：二项分布，`n = correct + wrong`，`k = correct`；
- 后验：`Beta(4 + k, 4 + n - k)`；
- 收缩均值：`shrunk = (k + 4) / (n + 8)`；
- 建议权重：`weight = clip(1 + 2 * (shrunk - 0.5), 0.5, 2.0)`。

因此 `shrunk=0.5` 时权重为 1.0；`0.75` 时为 1.5；`0.667` 时为 1.333；极端样本也不会超过 0.5–2.0 的夹逼范围。`n < 8` 的规则标记为低样本；`n=0` 不产生建议权重，不参与权重写入。

输出字段：

- `rows` / `hit_rate`：记录级方向样本与命中率（比例，不是百分比）；
- `states`、`per_rule`、`by_regime`；
- `low_sample`：低样本规则名列表；
- `suggested_weights`：所有 `n>0` 规则的建议权重（含低样本，供观察）；
- `applicable_weights`：排除低样本后的可应用权重；`calibrate --apply` 只写这一集合；
- `as_of`、`min_ts`、`total`、`legacy_rows`、`prior`。

**应用保护**：`--apply` 若 `applicable_weights` 为空，不覆盖 `config.json`，并明确提示“未写入”；有可应用规则时只写入可应用规则。低样本权重即使显示在表中，也不自动生效。该门槛是防过拟合的保守工程约束，不是统计显著性的证明。

规则权重由 `desk.py:calibrate --apply` 写入项目根 `config.json` 的 `rule_weights`（该写入路径当前不跟随 `STOCK_CONFIG`，与读取路径可能不一致，详见 `docs/STRATEGY_VALIDATION.md`）；`core/compose.py:judge_sector` 中对规则分数与 `trend` 分数使用 `rule_weights`（缺省 1.0）。当前只有板块/主题规则引擎产出规则明细，其他目标请按“未覆盖”理解，不能把全局校准结果当作全类型有效。

## 4. 防未来信息与旧数据

- `calibrate` 默认 `as_of=今天`；`--as-of` 可回放历史视角；所有 `created` 过滤先于状态判定。
- `settle_date > as_of` 的记录固定为 `pending`，不因旧库已经写入结果而提前纳入。
- `ledger_settle` 只读结算日当天收盘价；不用 review 时的最新价或实时盘口。没有结算日价格时不猜价。
- 结算价格与参考价同时存在时优先重算 `ret_pct`；旧账本缺价时才回退旧 `ret_pct`。若旧账本有旧 `hit/miss` 但没有结算价，保留旧结果、不伪造收益。
- 旧账本没有 `settle_state`、`rules`、`regime` 时分别按兼容规则处理：状态由 status/result 推断；无规则明细则该条不产生规则样本；regime 归 `未知`。旧结果不被改写。

## 5. CLI 与运行顺序

```bash
# 结算：默认只用本地数据；到期无价格则保持 open/data_missing，可稍后重试
python3 desk.py review --as-of 2026-12-15
# 缺本地结算日 K 线时允许按需刷新（仍只取结算日收盘价）
python3 desk.py review --refresh
# 查看六状态、规则表、市场状态分组与低样本标记
python3 desk.py calibrate --as-of 2026-12-15
# 只写可应用（n>=8）规则权重；无可应用规则时不覆盖配置
python3 desk.py calibrate --apply
# JSON 输出完整字段
python3 desk.py calibrate --json
```

## 6. 测试覆盖

`tests/test_calibration_v5.py`（19 条，离线，无网络）：

- schema v3/旧库迁移幂等、结果别名与展示标签；
- 入账跳过数据不足、参考价回退、交易日历（跳过节假日的周末近似差异）、默认截止日、结算日与 regime 冻结；
- 结算只用结算日收盘、无价格时保持 open/data_missing、补数据后恢复、重复结算幂等、flat/neutral/undetermined/缺参考价、板块日线回退、`--refresh` 只拉 K 线；
- 六状态与规则状态、miss 进入分母、规则按实际涨跌判定、旧中文结果与旧 stance、`as_of`/`min_ts` 防未来、按 regime 分组；
- Beta(4,4) 手算收缩、权重 clip、低样本、无样本不给建议、`applicable_weights`、`--apply` 只写低样本保护后的权重以及无可应用规则时不覆盖配置；
- `calibrate --json` 与 `review` 离线 CLI。

## 7. 已知限制

1. 规则权重只来自本工具自己的历史账本，样本少、时间跨度短；即使 n>=8，也不能据此宣称统计显著或未来有效。
2. 当前只有 `judge_sector` 写入 `rules`，股票/ETF/指数/大盘的规则明细尚未覆盖；它们的账本仍会记录 stance/regime，但不会产生规则级校准样本。
3. 结算价只按日线收盘，未考虑除权除息事件还原、停牌顺延、复权口径变化；历史季度/年度数据未做复权因子重建。
4. `settle_date` 若交易日历不完整可能按周末近似；节假日会被视为到期但缺数据，需要后续 `--refresh` 或补数。
5. 六状态与权重公式是确定性工程规则；贝叶斯收缩只做保守收缩，不做显著性检验，不输出成功概率。
6. `review` 的 `--target` 只影响显示结果，不改变当次批量结算的记录集合；需要统计时请结合 `calibrate` 的分组输出。
7. `calibrate --apply` 只影响后续规则引擎打分，不会修改任何历史账本或已生成报告。
