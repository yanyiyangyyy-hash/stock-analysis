# 量化方法说明（阶段3：技术指标与量化分析引擎）

本文件记录 Stock-Analysis 2.0 在阶段3固定下来的指标公式、初始化/预热约定、缺失值处理、五维因子定义与标准化、市场状态规则、结论要素与测试覆盖。代码实现位于 `core/indicators.py`、`core/factors.py`、`core/regime.py`、`core/compose.py`（`_enrich_conclusion`），离线测试位于 `tests/test_indicators_v3.py`。

统一原则：

- **缺失值保持 `None`，绝不填 0**；数据不足、窗口含缺失或分母为 0 时返回 `None`，由上层显式提示，不猜测数值。
- K 线字段为 `date/open/high/low/close/vol/amount`；`core.factors` 与 `core.regime` 会先过滤 `open/high/low/close` 任一缺失的行并按日期排序；`summarize` 同样先过滤 OHLC 缺失行，过滤后为空则返回 `{}`。
- 指标是确定性公式，不是收益预测；报告中的评分不是未来收益概率，未经统计校准不输出成功概率。

## 1. 技术指标（`core/indicators.py`）

| 指标 | 公式与约定 | 缺失/边界处理 |
| --- | --- | --- |
| SMA(n) | `MA_t = sum(close[t-n+1..t]) / n`，简单移动平均 | 前 `n-1` 个位置为 `None`；`n<=0` 或长度不足返回全 `None` |
| EMA(n) | `k=2/(n+1)`，`EMA_0=close_0`，`EMA_t=k*close_t+(1-k)*EMA_{t-1}`；**以首值为初值，不使用 SMA 预热** | 序列非空时所有位置有值；空序列返回 `[]` |
| MACD(12,26,9) | `DIF=EMA12-EMA26`；`DEA=EMA(DIF,9)`（同样首值起算）；`MACD柱=2*(DIF-DEA)` | 自首根起有值；前 `slow+signal-1=34` 根属于不充分预热期，仅供观察，不应当作稳定信号 |
| RSI(n=14) | Wilder 平滑：首个均值取前 `n` 个涨跌幅的简单均值，之后 `avg=(avg*(n-1)+d)/n`；`RSI=100-100/(1+avg_gain/avg_loss)` | 不足 `n+1` 根全 `None`；`avg_loss==0` 时：有上涨→`100`，全平盘（`avg_gain==0` 且 `avg_loss==0`）→`50`（中性，避免误报超买）；全下跌→`0` |
| BOLL(n=20,k=2) | 中轨=`SMA20`；上/下轨=`中轨±k*总体标准差`，标准差用 `pstdev`（**ddof=0**） | 数据不足或窗口含 `None` 时该点三轨均为 `None`；`n<=0` 全 `None` |
| KDJ(9,3,3) | `RSV=(close-LLV(low,9))/(HHV(high,9)-LLV(low,9))*100`；`K=2/3*K_prev+1/3*RSV`；`D=2/3*D_prev+1/3*K`；`J=3K-2D`；**K/D 初值 50** | `HHV==LLV` 时 RSV 取 `50`；窗口含缺失高/低/收盘时该点 `None`（并跳过该点状态更新）；长度不足 `n` 全 `None`；空输入返回三个空列表 |
| ATR(n=14) | `TR=max(high-low, abs(high-prev_close), abs(low-prev_close))`；首个 ATR 为前 `n` 个 TR 的均值，位于索引 `n`；之后 `ATR=(ATR_prev*(n-1)+TR_t)/n`（Wilder） | 需 `n+1` 根 K 线，否则全 `None` |
| ADX(n=14) | `+DM=up`（当 `up>0` 且 `up>dn`，否则 0）；`-DM=dn`（当 `dn>0` 且 `dn>up`，否则 0）；TR/+DM/-DM 做 Wilder 平滑和；`DI±=100*平滑DM/平滑TR`；`DX=100*abs(DI+-DI-)/(DI++DI-)`；首个 ADX 为前 `n` 个 DX（索引 `n..2n-1`）的均值，位于索引 `2n-1`，之后 Wilder 平滑 | 少于 `2n` 根 K 线时 ADX/+DI/-DI 全 `None`；`TR 平滑和==0` 时 DI 为 `None`；返回 `(adx, +DI, -DI)` |
| OBV | 首值 `0`；收盘较前一日上涨加当日成交量，下跌减当日成交量，平盘不变 | 成交量 `None` 时该日贡献 0（视为未交易），OBV 继续沿用前值；空输入返回 `[]` |
| VWAP(n=None) | 典型价 `(high+low+close)/3` 按成交量加权；`n=None` 为自起始日累计 VWAP，`n` 为最近 `n` 根滚动 VWAP | 成交量 `None` 或 `<=0` 的 K 线不参与加权；窗口内无有效成交量返回 `None`；典型价有缺失时用可用价格的均值 |
| ROC(n=20) | `(close_t/close_{t-n}-1)*100` | 前 `n` 个位置 `None`；基期或当期缺失/基期 0 时为 `None` |
| returns | 日简单收益率 `(close_t/close_{t-1}-1)*100` | 首值 `None`；缺失或前值 0 时为 `None` |
| hist_vol(n=20, annual=252) | 对 `n` 个对数收益率 `ln(close_t/close_{t-1})` 求**样本标准差（ddof=1）**，再 `*sqrt(annual)*100`（年化 %） | 需要 `n` 个有效对数收益率（即 `n+1` 个收盘价）且窗口无缺失；`n<2` 不可算，返回 `None` |
| drawdown_series | 运行峰值回撤：`(close_t/running_peak-1)*100`，`<=0` | 缺失值跳过；峰值前无数据的位置为 `None` |
| max_drawdown(n=None) | 返回 `{max_dd_pct, peak_idx, trough_idx, peak}`；`n` 指定时只看最后 `n` 根，索引为原序列绝对索引 | 无有效收盘价返回 `None`；空序列返回 `None` |
| pct_change(closes,n) | 近 `n` 日涨跌幅 `(close[-1]/close[-n-1]-1)*100` | 长度不足或基期缺失/为 0 返回 `None` |
| vol_ratio(vols,n=5) | 今量 / 前 `n` 日均量 | 需 `n+1` 根；窗口含 `None` 或均量为 0 时返回 `None` |
| position_pct(vals) | 当前值在有效序列中的分位：`count(valid<=last)/len(valid)*100` | 序列为空或末值为 `None` 时返回 `None`（不做除零） |
| trend_state(closes) | 均线多空排列：`MA5>MA10>MA20` 多头排列(+2)；反向空头排列(-2)；`MA5>MA20` 震荡偏多(+1)；`MA5<MA20` 震荡偏空(-1)；其余纠缠(0) | 均线不足时返回 `("数据不足", None)` |

`summarize(kline)` 一次性输出：`last/ma5/ma10/ma20/ma60/pct_1d/pct_5d/pct_20d/pct_60d/rsi6/rsi14/boll_up/boll_mid/boll_lo/boll_pos/dif/dea/hist/k/d/j/atr/atr_pct/vol_ratio/high_60/low_60/pos_60/rsi_pos/trend/trend_score`，以及阶段3新增字段 `adx/di_plus/di_minus/vwap20/hv20/mdd60/roc5/roc20`。其中 `mdd60` 为最近 60 日最大回撤（%），`hv20` 为 20 日年化历史波动率（%），`vwap20` 为 20 日滚动 VWAP。

## 2. 五维因子体系（`core/factors.py`）

### 2.1 因子定义

每个因子在代码中均带 `formula/source/period/direction/missing` 字段，并在结果中给出 `standardization`、`window`、`min_obs`。

| 维度 | 因子键 | 公式（值越高越偏多） | 数据来源 | 周期 | 信号方向 | 缺失处理 |
| --- | --- | --- | --- | --- | --- | --- |
| 趋势 | `trend` | `(MA20-MA60)/MA60*100` | 日 K 收盘价 | MA20/MA60（60 日） | 正向：MA20 在 MA60 上方为正 | 收盘不足 60 根→缺失，不计分，权重在可用因子间均分 |
| 动量 | `momentum` | `ROC20=(close_t/close_{t-20}-1)*100` | 日 K 收盘价 | 20 日 | 正向：20 日涨幅越高越强 | 不足 21 根→缺失，权重均分 |
| 成交量 | `volume` | `(OBV_t-OBV_{t-20})/Σvol[t-19..t]*100` | 日 K 收盘价 + 成交量 | 20 日 | 正向：资金累积型放量 | 成交量缺失或 20 日量不足→缺失，权重均分 |
| 资金 | `fund` | `Σ5日主力净流入/Σ5日成交额*100` | 东财资金流 `fflow` + 日 K 成交额 | 5 日 | 正向：主力净流入占比越高越强 | `fflow` 有效记录不足 5 日，或对应成交额缺失→缺失，权重均分 |
| 风险 | `risk` | `-(HV20年化% + 0.5*abs(近60日最大回撤%))` | 日 K 收盘价 | 20 日 / 60 日 | 正向：值越高表示波动/回撤越小（风险越低） | 波动率或回撤不可算→缺失，权重均分 |

资金因子的实现细节：`fflow` 按日期排序，取当前交易日及之前最近 5 条有效 `date/main` 记录，对应日期需在 K 线成交额中都有值且 5 日成交额合计 `>0`；否则该点为 `None`。资金因子仅在有 `fflow` 时计算，缺失时不补 0。

### 2.2 标准化与综合评分

- 时序 Z 分：对每个因子的原始序列取最近窗口，`Z=(x_t-mean)/pstdev(窗口有效值)`（总体标准差），并**缩尾到 ±3**。
- 默认窗口：非资金因子 `z_window=60`、最小有效样本 `min_obs=20`；资金因子 `FUND_Z_WINDOW=10`、`FUND_MIN_OBS=5`（受数据源历史长度限制，样本短、噪声大，报告会标注）。
- 综合分：`S = Σ(w_i × Z_i)`。
- **初期等权**：`DEFAULT_WEIGHTS` 五因子各 0.2；若某些因子不可用（原始值缺失、样本不足或窗口标准差为 0），该因子不计分，权重 `1/可用因子数` 在可用因子间重新均分；没有可用因子时 `score=None`，每个因子 `weight=0`、`contribution=None`。
- 相关性提示：对五因子原始序列两两计算 Pearson 相关系数（至少 10 对同时有效值），`|r|>=0.8` 列入 `high_corr`，用于提示高度相关指标可能重复计分；当前只提示，不自动删因子或调整权重。
- **动态权重未启用**：`method` 中明确标注“动态权重未经历史验证，未启用”；只有在通过历史验证（校准/回测）后才允许调整权重。
- `compute(kline, fflow=None, label="", z_window=60, min_obs=20)` 返回 `label/asof/n_rows/score/coverage/factors/corr/high_corr/weights/method/z_window/min_obs`；`coverage.missing` 列出缺失因子及原因（如“样本不足（3<20）”“标准差为0”）。

## 3. 市场状态识别（`core/regime.py`）

使用可解释阈值规则，不引入机器学习。常数集中在文件头：

- `HIGH_VOL_ANN = 40.0`（HV20 年化 %）
- `HIGH_VOL_ATR = 5.0`（ATR14/收盘 %）
- `ADX_TREND = 20.0`
- `MIN_BARS = 60`

判定优先级：

1. K 线不足 60 根（过滤 OHLC 缺失并排序后）→ **数据不足**（`trend="未知"`、`metrics={}`）。
2. `HV20 >= 40%` 或 `ATR14/收盘 >= 5%` → **高波动市场**（`trend="高波动"`；高波动优先于趋势判断）。
3. `ADX14 >= 20` 且 `MA20 > MA60` 且 `收盘 >= MA20` 且 `+DI > -DI` → **上升趋势**（`trend="上升"`）。
4. `ADX14 >= 20` 且 `MA20 < MA60` 且 `收盘 <= MA20` 且 `-DI > +DI` → **下降趋势**（`trend="下降"`）。
5. 其余 → **震荡市场**（`trend="震荡"`）。

`detect(kline, label="")` 返回 `{label, trend, label_name, metrics, rule, evidence}`：`metrics` 含 `close/ma20/ma60/adx/di_plus/di_minus/hv20/atr_pct`（缺失为 `None`）；`rule` 为命中的规则文本；`evidence` 为关键数值说明。报告「市场状态」节会展示状态、规则、数值证据与阈值说明。

## 4. 结论要素（`core/compose.py` 的 `_enrich_conclusion`）

所有带 `judge` 的 facts 都会生成 `facts["conclusion"]`，并回填 `judge` 的旧字段（供旧渲染路径兜底）：

| 要素 | 字段 | 生成规则 |
| --- | --- | --- |
| 当前判断 | `judgement` | `"{lean}（评分 {score}）"`；`judge` 由规则引擎产生，评分是规则打分 |
| 支持依据 | `support` | 取 `judge.conditions`（规则命中的条件列表） |
| 风险因素 | `risks` | 高波动市场；`ATR14/收盘 >= 3.5%`；`近60日最大回撤 <= -15%`；`RSI14 >= 70`；ETF 溢价 `> 1.0%`；历史相似形态最差后市 `<= -10%`；数据质量警告/低分提示。列表最多展示 5 条；无命中时写明“未识别到额外风险因素（不代表无风险）” |
| 成立条件 | `conditions` | 规则评分阈值（market 为 `±3`，其他为 `±2`）、均线条件（MA20/MA60）、关键行情与资金流数据未降级/缺失；数据不足时提示等待数据恢复 |
| 可能推翻判断的反证 | `refutes` | 取 `judge.refutes`（规则引擎给出的反向条件） |
| 数据质量提示 | `data_quality` | 质量报告数量与最低分（A/B/C/D 等级）、质量警告、降级/失败记录数；未记录时明确写“本次未记录质量报告” |
| 口径说明 | `note` | “评分为规则打分，不是未来收益概率；未经统计校准，不输出成功概率。历史统计中的‘上涨占比’仅为样本频率，样本量有限。” |

报告结论卡固定 7 行展示：结论 / 支持依据 / 风险因素 / 成立条件 / 反证风险 / 数据质量 / 口径。报告另设「市场状态」「五维因子评分」两节；历史统计中的“上涨占比（历史统计）”只表示历史样本频率，不是概率预测。

## 5. 测试与验证

`tests/test_indicators_v3.py`（32 条，离线、无网络）：

- SMAs/EMA/RSI/ADX 用独立的朴素循环参考实现逐步对照；ADX 另有一组手算示例（含 +DI/-DI/DX/ADX 首值位置）。
- MACD 对照 `DIF=EMA12-EMA26`、`DEA=EMA(DIF,9)`、柱=2*(DIF-DEA)；BOLL 对照逐窗口 `pstdev`（ddof=0）并覆盖窗口含缺失；KDJ/ATR 手算与缺失窗口；OBV/VWAP/ROC/returns/hist_vol/max_drawdown/drawdown_series 手算。
- 边界：RSI 平盘=50、全涨=100、全跌=0；`position_pct` 全 `None`；`vol_ratio` 含 `None`；`summarize` 空/短序列/缺失行过滤与非 0 语义。
- 因子：五因子齐全、权重和为 1、缺失资金因子时其余各 0.25、`score=None` 场景、缺失不补 0、常数序列标准化失败、相关性范围与 `high_corr`。
- 市场状态：上升/下降/震荡/高波动/数据不足五类构造 K 线。
- 结论与渲染：`_enrich_conclusion` 必填要素、风险兜底、历史与质量风险、`build_docx` 冒烟并检查文档文本含 7 行结论卡及「市场状态」「五维因子评分」。

三套离线测试合计 **68 条**：`tests/test_v2.py` 21 条 + `tests/test_data_layer.py` 15 条 + `tests/test_indicators_v3.py` 32 条。

## 6. 已知限制

- 五维因子为等权规则打分，未做统计校准；资金因子历史受 `fflow` 接口长度限制（Z 窗口仅 10 日），噪声较大。
- 因子 Z 分要求至少 `min_obs=20` 个样本。标准深度只抓 60 根目标 K 线：趋势与风险因子从第 60 根才起算、仅 1 个样本，故标准深度报告通常只能评分动量/成交量（覆盖率 2/5）；`deep` 深度 120 根可覆盖趋势/风险（约 61 个样本）。缺失时不补 0，权重在可用因子间均分并显式标注。若需标准深度五因子齐全，应在后续阶段提高历史抓取长度（本阶段未改数据抓取契约）。
- 相关性仅作提示，不会自动去重或合并因子；`high_corr` 阈值 0.8 是工程提示值，不是统计检验结论。
- 市场状态阈值（40%/5%/20/60 根）为可解释经验阈值，未做参数敏感性分析或大样本验证；高波动判定优先于趋势。
- 指标预热期（MACD 前 34 根、ADX 前 27 根等）虽可输出数值，但稳定性有限；报告主要使用末值，应与数据长度一起解读。
- 评分、市场状态、结论均不构成未来收益预测或成功概率；没有任何统计校准结果时，不得将评分解释为上涨概率。
