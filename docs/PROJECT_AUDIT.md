# Stock Analysis 2.0 · 第一阶段源码审计报告 (PROJECT_AUDIT)

> **阅读说明**：第 0–11 节为 2026-12-15 阶段1源码审计的历史快照，保留原文与当时行号；阶段2–10 的修复与闭环状态见文末 **§12**（2026-12-16 复核）。

- 审计日期：2026-12-15
- 审计对象：`stock-analysis/` 工作副本（本地发布前复核；原件保留，无 `.git` 元数据；本机绝对路径已脱敏）
- 规模：32 个文件、Python 4746 行
- 运行环境：Python 3.12.14（bundled）、python-docx 1.2.0、Pillow 12.3.0
- 审计方式：逐文件通读全部 Python 源码 + 依赖/CI/文档/配置检查 + 离线测试基线 + 针对疑点的隔离复现。**本阶段不修改任何功能代码、不联网取数、不伪造数据。**
- 标注约定：
  - **已复现**：本机运行最小复现脚本得到确定结果。
  - **代码证据**：由源码逐行推导，逻辑确定，但未做端到端动态复现。
  - **风险待验证**：逻辑上可能出现，受外部条件影响，未做动态复现。
- 优先级采用任务书定义：P0 严重错误（错误分析或数据损坏）；P1 重要问题（影响核心功能）；P2 一般问题（体验/可维护性）；P3 长期优化。

---

## 0. 结论摘要

系统能离线通过 21 个自动化测试，整体分层清晰；但审计发现 **2 个 P0**、**11 个 P1**、**11 个 P2**、**4 个 P3**：

| 编号 | 级别 | 问题 | 状态 |
| --- | --- | --- | --- |
| P0-1 | P0 | `etf/stock/idx` 目标的 `run/facts` 必然崩溃：主线程 SQLite 连接被传入工作线程 | **已复现** |
| P0-2 | P0 | 规则校准永不生效：结算写入 `对/错/中性`，校准只认 `hit` | **已复现** |
| P1-1 | P1 | `judge()` 在历史样本不足时 `KeyError: 'win_rate'` | **已复现** |
| P1-2 | P1 | 空 K 线使 `summarize()` 抛 `IndexError`，报告整份崩溃 | **已复现** |
| P1-3 | P1 | 口径元信息写错字段：`stamp` 写 `meta`，docx 读 `stamp` → 报告口径恒为默认值 | 代码证据 |
| P1-4 | P1 | 外围市场美债 10Y 恒失效（把 token 当 URL、查询串当 params） | **已复现** |
| P1-5 | P1 | 现价刷新异常未捕获，会中止整个 `collect`/报告 | 代码证据 |
| P1-6 | P1 | 大盘温度/情绪评分口径缺陷（陈旧快照、涨跌停近似、缺失当 0、评分单向偏置） | 代码证据 |
| P1-7 | P1 | 板块列表/成员缓存"部分当全量"，污染后续 1 小时查询 | 代码证据 |
| P1-8 | P1 | 账本结算语义问题 + 规则覆盖不足（仅板块 judge 产出 rules） | 代码证据 |
| P1-9 | P1 | 选股宣称 8 因子，实际评分只用 3 个动量因子 | 代码证据 |
| P1-10 | P1 | `fetch_kline` 静默吞刷新异常，事实错误不进入 `errors` | 代码证据 |
| P1-11 | P1 | 测试与用户 `config.json` 耦合，改配置后测试可能失败 | 风险待验证 |

**最紧急**：P0-1 是 C-2 并行化引入的回归，导致最常见的个股/ETF/指数研报全部不可用；P0-2 使"规则校准"这项已宣称功能事实上空转。按任务书"发现严重回归或重大逻辑错误，暂停后续开发优先修复"的要求，建议在进入第二阶段前修复这两项。

---

## 1. 当前项目架构

### 1.1 分层与目录

```
stock-analysis/
├── desk.py                     CLI 入口（414 行）：run/facts/archive/probe/event/screen/cross/review/calibrate
├── core/
│   ├── store.py                SQLite 连接与建表、配置路径（data/market.db、config.json）
│   ├── data.py                 行情/快照/账本持久化、K 线缓存与刷新、结算
│   ├── webutil.py              东财接口薄封装（实际委托 common/http）
│   ├── sources.py              数据源适配：东财(行情/K线/资金/涨停池/公告)、腾讯(K线/行情/指数)、新浪(期货)、ttfund
│   ├── analysis.py             市场温度、板块 RS、相似窗口统计
│   ├── indicators.py           SMA/EMA/RSI/MACD/BOLL/KDJ/ATR/趋势/量比
│   ├── compose.py              数据装配 + 条件化判断（market/etf/stock/idx/sector/theme/compare/portfolio）
│   ├── quality.py              口径标记、交易时段、成交额折算、单位校验、超时
│   ├── events.py               事件录入、匹配、主题板块事后表现
│   ├── screen.py               板块成分股筛选与成本估算
│   ├── cross.py                跨资产：黄金/白银/BTC/DXY/美债 10Y
│   ├── newsclient.py           可选外部新闻 CLI 的调用、校验、超时
│   ├── calibrate.py            账本结算记录 → 规则命中率与权重建议
│   └── __init__.py
├── render/
│   ├── charts.py               Pillow 绘图：K 线、分布、仪表、条形、资金流、折线
│   ├── docx_builder.py         Word 报告生成（正文/表格/图片/版式/脚注）
│   └── __init__.py
├── common/
│   ├── http.py                 通用 HTTP 内核：重试、退避、熔断、限速、预算、异常族
│   ├── __init__.py
│   └── README.md               （原工作区四工具公共层说明，已过时）
├── scripts/
│   ├── v2_sector.py            输出行业板块 RS JSON（供外部日报调用）
│   └── warm_v2.py              预热指定板块缓存（BK0655/BK0710 硬编码）
├── tests/test_v2.py            21 个离线用例 + 自运行器
├── docs/v2.0-冻结方案.md/.pdf   历史设计文档
├── config.example.json         脱敏示例配置
├── README.md / LICENSE / requirements.txt
└── .github/workflows/ci.yml    单版本测试
```

### 1.2 存储（`core/store.py`）

- 数据库路径：`<repo>/data/market.db`；配置：`config.json`，缺失时回退 `config.example.json`。
- 表（`_SCHEMA`）：`kline`、`snapshot`、`quote`、`ledger`、`cache`、`meta`、`sector_daily`、`sector_members`、`concept_tags`、`events`、`event_reactions`、`screen_runs`。
- 连接：`sqlite3.connect(str(db))`，默认 `check_same_thread=True`，未设置 WAL/busy_timeout。
- 迁移：`connect()` 只检查并 `ALTER TABLE ledger ADD COLUMN rules`；没有 schema 版本号，其余表/列变更无迁移机制。

### 1.3 数据流

```
config.json ─┐
             ├─ desk.py run/facts
target spec ─┘        │
                      ▼
            core.compose.resolve_target
                      │
                      ▼
            core.compose.collect(depth)
        ┌─────────────┼──────────────────────────────┐
        ▼             ▼                              ▼
   sources.*      data.update_quote / fetch_kline  analysis.*
   (HTTP 取数)     (SQLite 缓存/落库)               (温度/RS/历史)
        │             │                              │
        └─────────────┴──────────┬───────────────────┘
                                 ▼
                        quality.stamp/check
                                 ▼
                     events / newsclient（可选）
                                 ▼
                        judge_market / judge_sector / judge
                                 ▼
              render.charts（PNG）→ render.docx_builder（docx）
                                 ▼
                     desk.py 登记账本（ledger_add）
                                 ▼
                        Word 文档（可选转 PDF）
```

### 1.4 依赖关系（模块级）

- `common/http.py` ← `core/webutil.py`、`core/sources.py`、`core/data.py`、`core/screen.py`、`core/cross.py`、`core/events.py`（统一网络层）
- `core/webutil.py` ← `core/sources.py`、`core/cross.py`、`core/analysis.py`（东财字段封装、`em_secid`、`_f`）
- `core/sources.py` ← `core/data.py`、`core/analysis.py`、`core/compose.py`、`core/events.py`、`core/screen.py`
- `core/data.py` ← `core/compose.py`、`desk.py`、`core/events.py`
- `core/analysis.py` ← `core/compose.py`（`indicators` 仅 `core/compose.py` 直接使用）
- `core/quality.py` ← `core/compose.py`
- `core/events.py` ← `core/compose.py`、`desk.py`
- `core/newsclient.py` ← `core/compose.py`、`desk.py`
- `core/calibrate.py` ← `desk.py`
- `render/charts.py` ← `render/docx_builder.py`
- `render/docx_builder.py` ← `desk.py`
- `scripts/*` ← `core/sources.py`、`core/data.py`（领域逻辑的旁路调用，独立脚本）
- 循环依赖：无（compose → data → sources → webutil → common/http 为单向）。

### 1.5 目标类型

`resolve_target` 支持：`market`、`portfolio`、`compare:<typ>:<code>`、`sector:<名>`、`theme:<名>`、`<typ>:<code>`（`etf/stock/idx`）。`_parse_target`（desk.py）另用于 review/probe 的极简解析。`_find_name` 中 `idx` 名称表缺少 `sh000300`（沪深300 显示为代码）。

---

## 2. 已有功能清单（以代码为准）

| 功能 | 入口 | 说明/状态 |
| --- | --- | --- |
| 研报运行 | `desk.py run --target ... [--depth quick/standard/deep] [--horizon N] [--out DIR] [--news FILE|--no-news] [--budget 秒]` | 8 类目标；`quick` 仅库/缓存，`standard` 叠加实时盘口/资金，`deep` 再叠加涨停池与相似窗口；生成 docx |
| 事实输出 | `desk.py facts ... [--pretty] [--out FILE]` | 输出 facts JSON（target/asof/basis/source/errors/data） |
| 归档 | `desk.py archive` | 全市场快照（股票/ETF/板块）upsert + `meta.last_snapshot` |
| 接口探针 | `desk.py probe <代码>` | 现价/K线/资金/公告/涨停池/外围/新闻可用性 |
| 盘后复盘 | `desk.py review [--target]` | 账本到期结算 + 未结列表（日历按周末近似） |
| 规则校准 | `desk.py calibrate [--apply]` | 读已结算账本计算规则命中率/建议权重；**因 P0-2 实际空转** |
| 事件 | `desk.py event add/list/from-news` | 人工录入（幂等）、匹配、从新闻 JSON 抽取 |
| 选股 | `desk.py screen --sector ... [--budget N]` | 板块成分股筛选、整手成本估算、评分；因子数与宣称不符（P1-9） |
| 跨资产 | `desk.py cross [--pair GOLD/BTC]` | 黄金/白银/BTC/DXY/美债10Y；美债因 P1-4 恒缺失 |
| 行情与指标 | — | 东财/腾讯 K 线、行情；SMA/EMA/RSI/MACD/BOLL/KDJ/ATR/趋势/量比/历史分位 |
| 市场分析 | — | 市场温度、板块 RS、主题相对强弱、涨停梯队、成分股结构 |
| 报告 | — | Word 报告（多节：温度/指数/结构/目标技术面/板块/资金/公告/新闻/事件/同类/外围/历史/持仓），Pillow 图表 |
| 测试 | `python tests/test_v2.py` | 21 离线用例，当前全通过 |
| CI | GitHub Actions | push main/PR，Ubuntu + Python 3.12 跑测试 |
| 任务书要求但**尚未实现** | — | 历史回测引擎、样本外验证、AI 投研、Web 可视化、自动化监控、完整架构/数据字典/回测/开发文档（阶段 3–10 内容） |

---

## 3. 核心执行流程（`collect` 与 `run`）

1. `desk.py run` 解析 target → 设定预算（quick 15s/standard 30s/deep 45s，`common.http.budget()`）→ `compose.collect(target, depth, horizon, news_fetch)`。
2. `collect` 内：
   1. **大盘**：`deep` 时并行取涨停池与腾讯外围指数；`market_temperature` 读最新快照；`market` 目标额外装配 5 个指数（`sh000001/sz399001/sz399006/sh000688/sh000300`）的行情、K 线、资金、涨跌停统计，并按盘中已交易分钟折算成交额。
   2. **目标**：`etf/stock/idx` 用 `ThreadPoolExecutor(3)`：K 线刷新/读取、实时行情更新、资金流；再算指标。`sector/theme` 走 `_sector_view`（板块查找、成分股、K 线、观点）。`market/portfolio/compare` 的 `facts["target"]` 为空。
   3. **主题 RS**：`_theme_rs` 并行取 17 个主题映射的板块 K 线，计算 RS/涨跌/领涨。
   4. **口径与质量**：`quality.stamp(facts)`；K 线单位量级检查；事件匹配。
   5. **新闻**：公告（ETF 走基金公告），可选外部新闻 CLI。
   6. **历史**（仅 deep）：相似窗口统计（`history_stats`）。
   7. **持仓透视**（仅 portfolio）。
   8. **判断**：`market → judge_market`，`sector/theme → judge_sector`（带 rules 与权重），其余 `judge`（规则分）。
3. `desk.py` 渲染图表与 Word 报告（`render`），并登记账本（`data.ledger_add`；`market → idx:sh000001`，`sector/theme → board:<code>`；同日同目标仅一次 open 登记）。
4. `desk.py facts` 输出事实 JSON；`probe/archive/review/calibrate/event/screen/cross` 各自直接调用对应模块。

---

## 4. 已发现 Bug 与逻辑风险

> 下列每条给出位置、验证状态、问题、复现/证据、影响、建议方向。

### P0-1 [已复现] 主线程 SQLite 连接跨线程使用 → `etf/stock/idx` 报告崩溃

- 位置：`core/compose.py:133`（`f_kl = ex.submit(data.fetch_kline, conn, typ, code, ...)`，137 行 `kline = f_kl.result()`）；`core/store.py:100`（`sqlite3.connect(str(db))`，默认 `check_same_thread=True`）。
- 复现：
  ```python
  import sqlite3, threading
  c = sqlite3.connect(":memory:")
  threading.Thread(target=lambda: c.execute("select 1")).start()  # 挂起/主线程等待
  ```
  对 `store.connect()` 连接做同样操作得到：
  `ProgrammingError: SQLite objects created in a thread can only be used in that same thread. The object was created in thread id 8351949184 and this is thread id 6178910208.`
- 证据：第 2 步对 `target["typ"] in ("etf", "stock", "idx")` 的所有目标都会进入该线程池；`conn` 由 `collect` 主线程 `store.connect()` 创建。`tests/test_v2.py` 21 个用例没有任何用例调用 `compose.collect()`，因此 CI 未发现。
- 影响：任何个股/ETF/指数研报 `run`/`facts` 在 `f_kl.result()` 处抛异常终止，属核心功能全挂；`market` 目标不受影响（不走该分支），这可能解释了此前以 `market` 口径做的验收未能暴露该回归。
- 建议：像 `_do_quote` 一样为 K 线工作线程新建 `wconn = store.connect()` 并在 `finally` 关闭（`data.fetch_kline` 全部读写用该连接）；全面排查其它把主线程 `conn` 传给工作线程的调用（`_market_idx_rows`、`_theme_rs` 已各自新建连接，抽查确认）；补一个"真实线程 + 文件型 SQLite"回归测试（monkeypatch 网络为离线数据）。

### P0-2 [已复现] 规则校准与结算结果枚举不一致 → 校准恒为空转

- 位置：`core/data.py` `ledger_settle()` 写入结果 `"对"/"错"/"中性"/"无参考价"`；`core/calibrate.py:13-35` 要求 `result == "hit"`（`if result != "hit": continue`），且 `sgn = 1 if stance == "看多" else -1`（把"中性"当看空），并 `if result == "hit": hit_tot += 1`（因此 hit_rate 恒为 1.0）。
- 复现：向临时账本写入 4 条已结算记录 `对/错/中性/hit`（都带 rules 与看多方向），运行 `calibrate()` 得到 `rows=1, hit_rate=1.0, per_rule rsi n=1` —— 真实的三条结算结果被完全忽略。现有测试 `test_calibrate_shrink` 直接插入 `"hit"` 记录，掩盖了枚举不一致。
- 影响：`desk.py calibrate`（含 `--apply` 写回 `config.json` 的 `rule_weights`）在真实数据上不产生任何权重变化；README 声称的规则校准能力实际不可用；`review` 展示四类结果而校准只理解其中一类。
- 建议：统一枚举（建议 `hit/miss/neutral/no_ref`，在 `data.py` 写入，`desk review` 和 README 同步）；为既有账本提供迁移（`UPDATE ledger SET result='hit' WHERE result='对'` 等）；`中性` 不得当作看空方向；补"结算→校准"端到端测试；移除测试中直接构造 `hit` 的"绕过"写法（或保留但另加端到端用例）。

### P1-1 [已复现] `judge()` 缺少 "win_rate" 保护 → `KeyError`

- 位置：`core/analysis.py:128-133`（`if len(rows) < win + horizon + 20: return {"n": len(rows), "similar": []}`，无 `win_rate`）；`core/compose.py:530-537`（`if h and h.get("similar") is not None: if h["win_rate"] >= 60: ...`）。
- 复现：`judge` 传入 `history={"n": 50, "similar": []}` 且指标非空 → `KeyError 'win_rate'`。触发条件：`deep` 深度 + etf/stock + 历史不足 35 根，或相似窗口筛不出样本（价格横盘/方差为 0 等）。
- 影响：数据装配完成后在判断阶段崩溃；降级设计失效。
- 建议：`judge` 用 `h.get("win_rate") is not None`（与 `judge_market`/`judge_sector` 对齐）；`history_stats` 在早退与无样本分支也返回显式 `win_rate: None`；补测试覆盖空样本/短历史。

### P1-2 [已复现] 空 K 线使指标汇总崩溃

- 位置：`core/indicators.py` `summarize()` 直接 `closes[-1]`；调用点：`compose.py` 目标行情块（`summarize(kline)`）、`_market_idx_rows`、板块 `_sector_view`（部分已判空，目标行情块未判空）。
- 复现：`summarize([])` → `IndexError: list index out of range`。
- 影响：数据源失败/新标的无历史时整份报告崩溃，而非按 `errors` 降级。
- 建议：`summarize` 对空/不足输入返回 `None` 或空结构；调用方统一处理并写入 `facts["errors"]`；补测试。

### P1-3 [代码证据] 口径元信息字段错位

- 位置：`core/quality.py:7-12` 的 `stamp()` 写 `facts.setdefault("meta", {})["asof"/"basis"/"source"]`；`render/docx_builder.py:134` 与 `:461` 读 `facts.get("stamp")`，取不到时回退为 `meta.ts`、`收盘`、`东财+腾讯`。
- 影响：报告头部与脚注的"数据截至/口径/来源"始终显示默认值，即使实际 basis 是盘中或来源是降级后的腾讯；`asof` 用的是运行时间而非数据最新交易日；`quality.stamp` 的 `asof` 参数在报告中不可见。口径可追溯承诺未兑现。
- 建议：统一字段（docx 改读 `facts["meta"]`，或在 `stamp()` 里同时写 `facts["stamp"]`；建议后者并让 `meta` 含 `last_data_date`）；加一个 basis 非默认值时的 docx 文本断言测试。

### P1-4 [已复现] 美债 10Y 跨资产恒失效

- 位置：`core/cross.py:39-41`：
  ```python
  params = "?secid=100.UST10Y&fields=f43,f58,f169,f170&invt=2&fltt=2"
  ... webutil.em_get_json(webutil.UT_PUSH2, params=params, host_pool=KLINE_HOSTS, tries=2)
  ```
  `UT_PUSH2` 是 token 字符串（`fa5fd1943c7b386f172d6893dbfba10b`）而非 URL，`params` 是字符串；`common/http.py` 中 `urllib.parse.urlencode(params)` 对字符串抛 `TypeError: not a valid non-string sequence or mapping object`，异常被 `except` 吞掉后返回 `None`。
- 影响：`cross` 报告与事实中 `us10y` 恒为缺失；错误不进入 errors/日志。属静默功能失效。
- 建议：改为 `em_get_json(url="https://push2.eastmoney.com/api/qt/stock/get", params={...}, host_pool=..., tries=2)`；补离线解析测试；失败时在 facts/输出中显式标记。

### P1-5 [代码证据] 现价刷新异常未被捕获

- 位置：`core/compose.py:138` `q = f_q.result() if f_q else {}` 无 try；`_do_quote` 调 `data.update_quote`，当东财与腾讯均失败时 `sources.fetch_quote_em` 抛出。
- 影响：`standard/deep` 的个股/ETF/指数报告在实时行情不可得时直接中止，而不是回退到库内最新价并记录错误；与 `quick` 的降级行为不一致。
- 建议：捕获异常 → `facts["errors"].append(...)` → `q` 回退 `{}` 或库内 quote；文档/README 的降级说明同步。

### P1-6 [代码证据] 大盘温度/情绪评分的口径缺陷

- 位置：`core/analysis.py` `market_temperature()`、`temperature_score()`；`core/quality.py` `relabel_market_temp()`。
- 问题：
  1. 使用 `SELECT MAX(date) FROM snapshot`，不校验该日期是否为当前交易日；`quick`/`facts` 下快照可以是陈旧或盘中不完整数据，报告不提示，温度标签却按"当日"呈现。
  2. 涨跌停用涨跌幅区间近似：`limit_up = 9.6%–10.6%` 与 `19.6%–20.6%`，`limit_down` 同理；遗漏 ST 5%、北交所 30%、新股无涨跌幅等；仅按涨幅近似，不能区分真正封板与盘中触及。
  3. 缺失与 0 混同：`main_in = sum(r[2] for r in rows if r[2]) or 0`（`relabel` 中 `or 0` 同理）；缺数据时报告显示"主力净流出 0 亿"。
  4. 评分全部为非负项：`40×(up_ratio/100) + 30×max(0, 涨停−跌停)/120 + 20×min(1, 成交额/25000) + 10×max(0, 主力流入/600)`。空头信号只表现为不加分、不扣分，情绪分系统性偏多；权重与阈值（25000 亿、600 亿、120）无来源、不可配置、未做分位校准。
  5. `quick` 下成交额是快照原始值（若为盘中快照则偏低）；只有 `live` 时用 `session_elapsed` 折算（`quality.relabel_market_temp`），且折算口径依赖本机时钟（午休/节假日处理见 `session_elapsed`：11:31–12:59 固定 120 分钟）。
- 影响：温度分/市场标签的可信度存疑；可能影响 `judge_market` 的方向与报告结论。
- 建议：引入交易日历并对快照日期做一致性校验/显式警示；涨跌停由昨收与板块规则计算（ST 名称前缀判定 5%、创业板/科创板 20%、北交所 30%、新股上市初期无涨跌幅）；缺失返回 `None` 并显式标注；评分改为对称扣分或分位标准化，参数公开在配置并留版本号与回测校准（阶段 5）；补边界测试（全平/缺失/涨停/ST/新股）。

### P1-7 [代码证据] 板块缓存"部分当全量"污染

- 位置：`core/sources.py`：
  - `fetch_board_list()`（约 345–371 行）：键 `board_list_full:{typ}`，写入 TTL 3600；无缓存时 `pz = min(topn or 100, 100)`，若 `topn`（如 `scripts/v2_sector.py` 默认 3）远小于 100，只拿到 topn 条却按"全量榜单"缓存 1 小时。
  - `fetch_board_members()`（约 376–409 行）：键 `board_members:{code}`，TTL 3600（docstring 写 900s）；首页失败 raise、后续页失败 `break` 后用部分 rows 写入缓存 3600 秒。
  - `board_lookup()` 使用另一键 `board_list:{typ}`，约 460 行读取 `board_list_full:industry` 时 TTL 600，与写入时的 3600 不一致。
- 影响：一次小 topn 调用（如外部脚本/`screen` 旁路）可让后续"行业板块查找"1 小时内只有 3 个行业；成分股结构/领涨股统计基于截断的成员列表；缓存行为随调用顺序变化，结果不可复现。
- 建议：按 topn 区分缓存键（或仅在 `topn` 为空/≥100 时写全量键）；成员列表只在 5 页完整抓取或确认 total 达成时写缓存，部分结果短 TTL 并标 `partial`；统一缓存键与 TTL 常量，文档写清。

### P1-8 [代码证据] 账本结算与规则覆盖的逻辑缺口

- 位置：`core/data.py` `ledger_add`/`_next_trading_day`/`ledger_settle`；`core/compose.py` `judge()`/`judge_market()`（不产出 rules，仅 `judge_sector` 产出）；`core/calibrate.py`；`desk.py` 账本登记。
- 问题：
  1. `ledger_settle()` 用 review 时点的实时价（`fetch_quote_em` 或库内当日 quote）作为 `settle_price`，而非结算日收盘；晚于结算日运行会用"现在"的价格错判。
  2. `_next_trading_day()` 只跳周末，无节假日日历 → 到期日可能是假期。
  3. 平盘判定：`ok = (stance=="看多") == (pct >= 0)`；`pct == 0` 时"看多"和"看空"都判"对"，命中率虚高。
  4. "中性/无参考价"同样被置为 `settled`；中性记录会被校准当作看空方向（`sgn=-1`）。
  5. `judge()`/`judge_market()` 不产出 rules → 个股、指数、大盘账本无法按规则归因；校准只能覆盖 `judge_sector` 的规则。
  6. `judge` 返回"数据不足"时 `ledger_add` 的 stance 映射仍会落入"中性"并入账（噪声判断入账）。
  7. 结算记录不保存原始涨跌幅（只有 `settle_price` 与文本 note），复核/回测不便。
- 建议：结算价改为按 `settle_date` 取 K 线收盘（需同时处理非交易日）；引入交易日历；用对称区间判定（>+ε 对、<−ε 错、|pct|≤ε 记平局，不计入命中率分母）；中性不入账或单独状态；所有 judge 产出规则明细（打分项→rule/value/side）；账本增加 `ret_pct`、`judge_snapshot` 等审计字段并考虑 schema 版本迁移；加"结算-校准-权重"端到端测试。

### P1-9 [代码证据] 选股因子宣称与实现不一致

- 位置：`core/screen.py` `screen()` 评分循环只使用 3 个动量因子：`score = pct×0.2 + (pct5 or pct)×0.5 + (pct20 or 0)×0.3`；`README.md` 与 `render/docx_builder.py` 的筛选条件表称"8 因子（今日涨幅/5日/20日/RSI14/换手率/PE/总市值/主力净流入）"。
- 影响：报告"筛选条件"与实际排序不符，用户无法复核；缺失 `pct5/pct20` 时分别以 `pct`/0 替代，会系统性压低缺数据标的或扭曲排序。
- 建议：补齐 8 因子（权重可配置）或修改文档为 3 因子；明确缺失值处理策略（剔除/中性/惩罚）并写入输出；加因子计算单元测试。

### P1-10 [代码证据] K 线刷新异常被静默吞掉

- 位置：`core/data.py` `fetch_kline()` 中 `try: update_kline(...) except Exception: pass`；随后可能返回旧缓存或空。
- 影响：报告基于过期/空 K 线而不在 `facts["errors"]` 留痕（与 `errors` 聚合的降级设计相悖）；`judge` 在空 K 线上可能崩溃（见 P1-2）。
- 建议：`fetch_kline` 返回错误信息或回调 `errors`；记录 `last_date`/`stale` 标记供报告与 judge 使用；加"网络失败→降级但不崩溃"测试。

### P1-11 [风险待验证] 测试对用户配置敏感

- 位置：`tests/test_v2.py` 的 `test_judge_sector_synthetic` 等依赖 `CFG`；`core/compose.py` 在模块导入时执行 `CFG = json.loads(Path(store.cfg_path()).read_text(...))`，而 `store.cfg_path()` 优先 `config.json`。
- 影响：用户按 README 复制 `config.json` 并修改 `rule_weights`/`watchlist` 后，测试期望值（如 score=6、rules 数=9）可能失败；CI 无 `config.json` 所以通过，本地会"假失败"。本阶段未验证失败实例（副本无 config.json）。
- 建议：测试隔离配置（临时目录 + 显式传入权重，或将 CFG 变为可注入参数）；测试启动时强制加载 `config.example.json`；同步在 CI 增加"有 config.json"场景或明确测试前置约束。

### P2 级问题

| 编号 | 问题 | 位置 | 影响 / 建议 |
| --- | --- | --- | --- |
| P2-1 | schema 无版本号，仅 `ledger.rules` 一列有迁移；无 WAL/busy_timeout；连接创建方分散 | `core/store.py`、`core/data.py`、`desk.py` | 结构升级无迁移方案；并发写入有锁风险。建议版本化迁移（阶段 2） |
| P2-2 | 数据源无统一字段模型；回退源字段不齐；`_f()` 缺失默认 0；`fetch_kline_em` 的 `tries` 被硬编码忽略 | `sources.py`、`webutil.py` | 缺失信号丢失、降级结果不可比。统一适配层 + 缺失语义（阶段 2） |
| P2-3 | 缓存 TTL/键口径不一（读 600s vs 写 3600s；`board_list` 另键） | `core/sources.py` | 缓存命中行为不可预测（部分已在 P1-7）。统一常量与键（阶段 2） |
| P2-4 | 事件模块日期语义未实现：`match_events(days)` 未生效、仅扫描最近 100 条、`theme_reactions` 用当前最新窗口而非事件日期后、`from_news` 缺时间时用 1970-01-01 | `core/events.py` | 事件研究结论不可复核。补齐日期窗与排序（阶段 3/4） |
| P2-5 | 指标约定不统一：EMA 以首值为种子无预热期、RSI 全平序列返回 100、BOLL 用总体标准差、ATR 初始化细节；`indicators.py` 无测试 | `core/indicators.py` | 早期值系统性偏差；补基准值测试与文档（阶段 3） |
| P2-6 | 图表与 docx 边界：空序列无保护、`flow_bar_chart` 零轴 `y0` 用循环末值、docx 节号最多 9 个中文数字 | `render/charts.py`、`render/docx_builder.py` | 极端数据/多节报告崩溃或错图。补空值保护与多节编号（阶段 3/9） |
| P2-7 | 文档漂移：README 的 8 因子/校准/口径标记/速度口径、`common/README.md` 旧四工具说明、`docs/v2.0-冻结方案.md` 路径与现状不符、`_find_name` 缺 `sh000300` | 文档、`core/compose.py` | 用户按文档操作会产生错误预期。阶段 10 统一更新 |
| P2-8 | 测试/CI/依赖：自研 runner、无覆盖率、CI 仅 Python 3.12、无 lint/类型检查、依赖无锁定/哈希 | `tests/test_v2.py`、`.github/workflows/ci.yml`、`requirements.txt` | 回归防线不足（阶段 9） |
| P2-9 | 无日志系统与运行指标（只有 print + `errors` list），无健康检查 | 全局 | 阶段 8 可观测性建设 |
| P2-10 | `compose.py` 759 行混杂装配/指标/判断/板块/主题/持仓；`judge` 与取数强耦合 | `core/compose.py` | 可测试性与可维护性差（阶段 2/3 拆分） |
| P2-11 | CLI 边界校验薄弱：`resolve_target` 对 `compare:` 少段抛 `IndexError`、`event` 子命令非必选、`probe` 无异常保护 | `core/compose.py`、`desk.py` | 输入错误产生 traceback；改为友好报错（阶段 9） |

### P3 级问题

| 编号 | 问题 | 位置 | 说明 |
| --- | --- | --- | --- |
| P3-1 | `scripts/warm_v2.py` 硬编码 BK0655/BK0710；`v2_sector.py` 为一次性 JSON 脚本 | `scripts/` | 改为参数化/公共接口（长期） |
| P3-2 | 重复/死代码：`webutil` 未使用常量 `_CONN_ERRORS/_conn_level`；`common/http.py` `_decode` latin-1 回退几乎不可达；`cross.py` 死变量 | `core/webutil.py`、`common/http.py`、`core/cross.py` | 清理（长期） |
| P3-3 | 本地卫生：桌面副本含 `.dsh-project-memory/`（116K，本地记忆）与 `.DS_Store`；`.gitignore` 未覆盖前者 | 仓库根 | **交付/上传前必须剔除**，非功能问题 |
| P3-4 | 长期能力：统一数据源容错矩阵、交易日历、结果版本化/回测可复现性、监控告警、Web UI、AI 模块 | — | 对应任务书阶段 6–8 |

---

## 5. 数据质量问题汇总

| 编号 | 问题 | 位置 | 影响 |
| --- | --- | --- | --- |
| DQ-1 | 快照时效不校验、陈旧当当期（`MAX(date)`） | `analysis.market_temperature` | 大盘温度可能基于过期/盘中快照 |
| DQ-2 | 涨跌停以涨跌幅区间近似，遗漏 ST 5%、北交所 30%、新股无涨跌幅 | `analysis.market_temperature` | 涨跌停家数、连板/情绪评分偏差 |
| DQ-3 | 缺失值当 0（`main_inflow`、涨跌停、涨跌幅、相似收益等） | `analysis`、`quality.relabel_market_temp`、`screen` | 报告中"0"与"无数据"不可区分 |
| DQ-4 | 温度评分单项非负、无负向扣分、参数无出处 | `analysis.temperature_score` | 情绪分系统性偏多，不可校准 |
| DQ-5 | 板块列表/成员缓存部分当全量 | `sources.fetch_board_list/fetch_board_members` | 板块/成分股结果随时间/调用顺序变化 |
| DQ-6 | 腾讯回退缺字段：K 线无 `amount`、首根 `pct=None`；行情无 `limit_up/down`、`iopv/premium`、`main5d` | `sources.fetch_kline_tencent/fetch_quote_tencent` | 降级时报告字段缺失且不提示 |
| DQ-7 | K 线刷新异常静默、stale 判定仅跳周末 | `data.fetch_kline`、`data._last_trading_day` | 旧数据冒充新数据；节假日误判 |
| DQ-8 | 结算价用 review 现价、无交易日历、平盘全算对 | `data.ledger_settle` | 账本命中率失真 |
| DQ-9 | 事件主题"事后 5 日"实际按最新窗口计算；`match_events(days)` 未生效 | `events.theme_reactions/match_events` | 事件研究口径不成立 |
| DQ-10 | 缓存读写 TTL 不一致（同一键读 600s、写 3600s），且 `board_lookup` 使用另一缓存键 | `sources.fetch_board_list`、`sources.board_lookup` | 行为不可预测 |
| DQ-11 | `sources._f` 默认 0.0，字段缺失被记 0 | `core/webutil._f` | 数据缺失信号丢失（见 DQ-3） |

---

## 6. 安全审计

| 项 | 结果 | 说明/建议 |
| --- | --- | --- |
| 个人密钥/密码 | 未发现 | 全仓无 `.env`、无 password/secret 字段、无 `config.json`（仅 example） |
| 公开 Token | 发现 2 处硬编码 | `core/webutil.py:24` `UT_PUSH2="fa5fd1943c7b386f172d6893dbfba10b"`；`core/sources.py:456` searchapi `"token": "44c9d251add88e27b65ed86506f6e5da"`。均为东财网页公开参数，README 已声明；建议改为常量集中管理并在 README 再次说明可替换，避免被误认为密钥（也便于数据源切换） |
| 数据文件 | 未入库 | `.gitignore` 已忽略 `/data/*.db`、`/reports/`、`/config.json`、`/backups/`、`.DS_Store` |
| 本地元数据 | 副本含 `.dsh-project-memory/`（116K） | 本地记忆库（`watch.json` 曾含本地绝对路径），**非交付物，不得上传 GitHub**；`.gitignore` 未覆盖该目录，建议添加或确认不在提交范围 |
| 命令执行边界 | `core/newsclient.py` 以 `[sys.executable, cli, "fetch", ...]` 列表方式 subprocess 调用外部 CLI（由配置 `news.cli` 指向） | 未发现 shell 注入（列表参数、无 shell=True 证据）；配置可控即等价本地信任，建议 README 注明"news.cli 指向的脚本拥有本机用户权限" |
| 依赖供应链 | `python-docx>=1.1`、`Pillow>=10.0` 无锁定、无哈希 | CI 会执行 `pip install -r requirements.txt`；建议上界/锁文件（`pip-compile`/`uv lock`）并审阅依赖 |
| CI 密钥 | 无 secrets | 安全 |
| 个人信息 | 仓库内容未发现 | 代码与文档中的 510300/159801/600584 等为公开示例；本机副本含 `.DS_Store`（不上传） |

---

## 7. 测试覆盖不足

- 现有 21 个离线用例全部通过，覆盖：成本计算、screen 离线逻辑、质量时间/折算、事件新增与新闻抽取、校准数学（人工 `hit`）、板块 judge、新闻 CLI 读入校验、行情缓存调用次数、指数并行与主题 RS 调用次数。
- **明显缺口**：
  1. `compose.collect()` 无任何用例 → P0-1（跨线程连接）、P1-5（现价异常）、P1-2（空 K 线）均未被捕获。
  2. 账本 `ledger_add/ledger_settle` 与 `calibrate` 的端到端链路无测试（P0-2 漏网）；结算用价、平盘判定、节假日均无测试。
  3. `judge()` 的历史分支（`history` 为空/短/相似）无测试（P1-1 漏网）；`judge_market` 的推导与阈值边界无测试。
  4. `core/indicators.py`、`render/charts.py`、`render/docx_builder.py`、`core/sources.py`（解析与回退）、`core/store.py`（迁移/并发）无单元测试。
  5. `core/analysis.py`（温度、RS、相似窗口）无测试；`quality.check_kline_units` 无测试。
  6. `core/screen.py` 因子权重/缺失值/真实成本边界覆盖有限；`core/events.py` 的 `days`、`theme_reactions`、时间解析无测试。
  7. `core/data.py` 的 `_last_trading_day`、K 线陈旧/刷新、行情缓存过期无测试。
  8. CLI 端到端（`desk.py run/facts/probe/review`）无 smoke 测试；`newsclient.fetch` 子进程真实路径无测试（仅单元分支）。
  9. 测试依赖用户配置（P1-11）；无 pytest/fixtures/覆盖率；CI 仅 Python 3.12 单版本、无 lint/type-check。
  10. 未对 `market` 目标做性能/预算回归测试（预算机制 `common.http.budget` 行为未测）。

---

## 8. 技术债务清单

| 编号 | 债务 | 位置 | 建议阶段 |
| --- | --- | --- | --- |
| TD-1 | `compose.py` 759 行混杂数据装配、指标、判断、板块/主题/持仓、RSI 等逻辑；`judge()` 与取数强耦合 | `core/compose.py` | 阶段 2/3（拆分 `collectors`/`judges`） |
| TD-2 | SQLite schema 无版本号，仅一处列迁移；无连接/事务策略（WAL、busy_timeout）；连接创建方分散 | `core/store.py` | 阶段 2 |
| TD-3 | 数据源适配无统一字段模型与单位元数据；`_f` 丢失缺失信息；回退源字段不齐 | `sources.py`/`webutil.py` | 阶段 2 |
| TD-4 | 缓存键/口径/ TTL 分散且不一致（`board_list_full` 600 vs 3600、`board_list`、`board_members`） | `sources.py` | 阶段 2 |
| TD-5 | 判断规则无可配置参数（除 `rule_weights`）、阈值写死、无版本 | `compose.py`、`config.example.json` | 阶段 3/5 |
| TD-6 | 指标约定不统一（EMA 以首值种子无预热、RSI 全平序列返回 100、BOLL 用总体标准差、ATR 初始化细节），且无独立测试 | `core/indicators.py` | 阶段 3 |
| TD-7 | 无回测/样本外框架；账本字段不足以复核 | `data.py`、`calibrate.py` | 阶段 4/5 |
| TD-8 | 事件模块日期语义未实现（`days` 未用、`theme_reactions` 时间窗口不对齐、`from_news` 默认 1970） | `core/events.py` | 阶段 3/4 |
| TD-9 | 文档漂移：README 的 8 因子/校准/口径标记/速度口径；`common/README.md` 仍是旧四工具说明；`docs/v2.0-冻结方案.md` 路径与现状不一致；`_find_name` 缺 `sh000300` | 文档/配置/代码 | 阶段 10（期间随手修） |
| TD-10 | 图表边界：空序列保护缺失（`kline_chart` 对 < MA 周期可能 IndexError；`hbar_chart`/`line_chart` 空输入）、`flow_bar_chart` 的零轴 `y0` 用了循环最后一个 y；docx 节号最多 9 个中文数字（节超 10 有 IndexError 风险） | `render/charts.py`、`render/docx_builder.py` | 阶段 3/9 |
| TD-11 | `sources.fetch_kline_em` 的 `tries` 参数被硬编码 `tries=2` 忽略；`webutil` 残留未使用的 `_CONN_ERRORS/_conn_level`；`common/http.py` `_decode` latin-1 回退几乎不可达 | `sources.py`、`webutil.py`、`common/http.py` | 阶段 2/清理 |
| TD-12 | `scripts/warm_v2.py` 硬编码 BK0655/BK0710；`screen.py` 因子数不一致；`resolve_target` 对畸形 spec 无校验（`compare:` 少段 IndexError）；`event` 子命令无 required | 脚本/CLI | 阶段 2/9 |
| TD-13 | 无日志系统（仅 print/errors list）；无运行耗时/来源统计；无结构化 `events` 之外的可观测性 | 全局 | 阶段 8 |
| TD-14 | 测试框架自研、无 pytest/覆盖率；CI 单版本、无 lint/类型检查/依赖锁定/缓存 | tests/CI | 阶段 9 |
| TD-15 | 副本含 `.dsh-project-memory/` 与 `.DS_Store`，上传前需剔除；`.gitignore` 仅忽略 `.DS_Store` | 仓库卫生 | 立即（提交前） |

---

## 9. 优化优先级建议

### 9.1 立即修复（进入第二阶段前，建议作为一个小的 1.1 修复批次）

1. **P0-1**：K 线工作线程使用独立连接；加 `collect` 线程回归测试（最高优先，阻断核心功能）。
2. **P0-2**：统一账本结果枚举 + 旧数据迁移；`calibrate` 中性不参与方向；补"结算→校准"端到端测试。
3. **P1-1/P1-2/P1-5**：`judge` 空值保护、`summarize` 空保护、`f_q.result()` 降级入 errors（防崩溃三连）。
4. **P1-3**：口径字段统一（`stamp`/`meta`）并验证报告展示。
5. **P1-4**：修复美债接口地址/参数，并显式标记失败。
6. **P1-7**：缓存键/TTL 治理（避免顺序相关结果）。
7. **P1-10**：K 线刷新错误上浮到 `facts.errors`。

### 9.2 与任务书阶段对齐

| 阶段 | 对应审计项 | 优先级说明 |
| --- | --- | --- |
| 阶段 2 · 数据层优化 | P1-6、P1-7、P1-10、P2-2（字段/回退）、P2-1（schema 版本迁移、连接策略）、DQ-1/2/3/5/6/7 | 统一数据模型、交易日历、缓存治理、缺失语义、口径字段；补齐迁移方案 |
| 阶段 3 · 技术指标与量化分析引擎 | P1-2（空数据）、P3-1 指标约定/测试、TD-6、TD-7 前置 | 指标可测试、有基准值；统一预热期与边界；因子体系可配置 |
| 阶段 4 · 历史回测引擎 | P1-8 的账本字段/时间语义、DQ-8、DQ-9、TD-7 | 账本语义先正确，再做回测与样本外 |
| 阶段 5 · 规则校准与历史账本 | P0-2、P1-8、rules 覆盖到所有 judge、P1-11 测试隔离 | 先修枚举与结算口径，再谈权重校准 |
| 阶段 6 · AI 投研能力 | 无直接漏洞；先保证事实层可靠（本仓库 2.0 待实现） | AI 不应替代数据与规则正确性 |
| 阶段 7 · 可视化界面 | 当前无 Web；P1-3 口径展示、P2-4 文档 | 按任务书新建 |
| 阶段 8 · 自动化与监控 | TD-13、P1-10、CI 增强 | 日志、指标、健康检查 |
| 阶段 9 · 测试与质量保障 | P1-11、全部测试缺口、CI 矩阵/lint | 覆盖率门槛、回归集 |
| 阶段 10 · 文档与版本管理 | TD-9、TD-15、README/docs 与实现对齐 | 架构、数据字典、回测指南、验证方法、开发说明 |

### 9.3 排序原则

- 先**防崩溃、防错误结论**（P0-1/P0-2 → P1 崩溃与口径），再**数据质量**（阶段 2），再**指标/回测/校准**（阶段 3–5），最后**AI/界面/自动化/文档**（阶段 6–10）。
- 所有修复遵循任务书纪律：不删除已有功能、不新增不必要依赖、验证后宣称、逐阶段报告。

---

## 10. 阶段 1 执行记录（可复现）

```bash
# 环境
PY=python3   # 本机验证使用 Python 3.12.14；请替换为可用解释器
B="$(pwd)"   # 在项目根目录执行

# 离线测试基线（21 用例）
cd "$B" && PYTHONDONTWRITEBYTECODE=1 "$PY" tests/test_v2.py     # 21/21 通过
```

动态复现（只读、临时库，不改仓库）：

```python
# P0-1 线程连接
import sqlite3, threading
c = sqlite3.connect(":memory:")
threading.Thread(target=lambda: c.execute("select 1")).start()  # 主线程 join 后观察 ProgrammingError
# 仓库路径：store.connect() 的返回值在 compose.collect 第 133 行被传入线程池

# P1-4
from urllib.parse import urlencode
urlencode("?secid=100.UST10Y&fields=f43,f58,f169,f170&invt=2&fltt=2")  # TypeError

# P1-2
from core import indicators
indicators.summarize([])               # IndexError

# P1-1
from core import compose
compose.judge({"target": {"kline": [{"close": 1.0}], "quote": {"price": 1.0},
                           "indicators": {"trend_score": 0, "trend": "数据不足", "last": 1.0}},
               "market": {}, "theme": {"rows": []}, "compare": {"rows": []},
               "history": {"n": 50, "similar": []}, "portfolio": None})
# KeyError 'win_rate'

# P0-2
from core import calibrate  # 用临时账本插入 result 为 对/错/中性/hit 各一条后调用：
# rows=1, hit_rate=1.0, per_rule rsi n=1  （真实 对/错 被忽略）
```

## 11. 限制与声明

- 本报告的任何修复建议均未实施；未改动仓库功能代码；未联网请求数据源（网络行为受外部环境限制，本阶段不做）；未做真实端到端 `run` 报告（因 P0-1 会阻断个股/指数路径）。
- “代码证据”项可确定逻辑但未动态复现；“已复现”项均在本机最小脚本验证；“风险待验证”项需后续动态确认。
- 报告中的行号以 2026-12-15 桌面副本为准（文件未改动）。
- 与任务书要求的差距（回测引擎、样本外、AI、Web、监控、`ARCHITECTURE.md`/`DATA_DICTIONARY.md`/`BACKTEST_GUIDE.md`/`STRATEGY_VALIDATION.md`/`DEVELOPMENT.md` 等）均属于后续阶段工作，非本阶段审计缺陷；已如实标注。


---

## 12. 阶段10 复核：阶段1审计问题闭环状态（2026-12-16）

> **快照声明**：本文件第 0–11 节是 **2026-12-15 阶段1源码审计的历史快照**，保留原文用于追溯（含当时的行号、复现方式与“未修复”结论），不再逐条回填。2026-12-16 完成的阶段 2–10 已对其中大量问题作出处理；**后续以本节为阶段1问题的闭环状态依据**，如原文与本节冲突，以本节及当前代码/README/docs 为准。本节基于阶段10末工作副本（`VERSION=2.0.0`）复核，并在 2026-12-16 GitHub 发布前复核中更新 P3-3/TD-15 状态；测试基线以 `docs/testing.md` 与阶段10统一测试记录（196/196）为准。
>
> 状态词：**已修复**＝原问题所述路径已解决；**部分修复**＝主路径已解决但仍有子项或同源残留；**仍存在**＝未处理。部分原问题已按设计转为已知限制（不再宣称“已消除”），在证据栏注明。

### 12.1 分级闭环汇总

| 级别 | 原审计条目 | 已修复 | 部分修复 | 仍存在 |
| --- | ---: | ---: | ---: | ---: |
| P0 | 2 | 2 | 0 | 0 |
| P1 | 11 | 8 | 3 | 0 |
| P2 | 11 | 4 | 5 | 2 |
| P3 | 4 | 1 | 2 | 1 |
| TD | 15 | 5 | 8 | 2 |
| DQ | 11 | 2 | 4 | 5 |
| **合计** | **54** | **22** | **22** | **10** |

说明：P1 已修复 8 条（P1-1 至 P1-5、P1-9 至 P1-11），部分修复 3 条（P1-6/P1-7/P1-8）；P1-9 通过“文档口径统一为 3 因子、8 因子列为已知限制”闭环，并非补实现了另外 5 个因子。DQ 已修复 2 条（DQ-7/DQ-8，均保留“无指数日历回退工作日”的近似限制）。2026-12-16 GitHub 发布前复核对副本做了最终清理并将 P3-3/TD-15 更新为已修复，合计相应变为 22/22/10。

### 12.2 逐编号状态表

#### P0 / P1

| 编号 | 阶段1问题要点 | 当前状态 | 证据/说明 |
| --- | --- | --- | --- |
| P0-1 | 主线程 SQLite 连接跨线程使用 | 已修复 | `core/compose.py:148-160` 的 `_do_quote`/`_do_kline` 在线程内各自 `store.connect()` 并关闭；`core/compose.py:424-446`（指数）、`:601-612`（主题）同样在 worker 内建连。存储层见 `data/database.py:162-177`（WAL、busy_timeout=5000）。 |
| P0-2 | 账本结算枚举与校准不一致导致校准空转 | 已修复 | `core/data.py:112-128` `_LEDGER_RESULT_ALIASES` 将旧“对/错/中性”规范为 `hit/miss/flat/neutral/data_missing/undetermined`；`core/data.py:272-340` 六状态结算；`core/calibrate.py:25-41` 状态标签与 Beta(4,4) 先验（`PRIOR_ALPHA=4.0`/`PRIOR_BETA=4.0`/`PRIOR_N=8.0`），`:81` `_classify`，`:179` 收缩权重，`:191` 最小样本标记。 |
| P1-1 | `judge()` 历史样本不足时 `KeyError: 'win_rate'` | 已修复 | `core/compose.py:729`、`:851`、`:950` 均先判断 `h.get("win_rate") is not None`。 |
| P1-2 | 空 K 线使 `summarize()` 抛 `IndexError` | 已修复 | `core/indicators.py:399-405` 先过滤缺 OHLC 的行，无有效行为空返回 `{}`；`tests/unit/...` 与 `tests/test_indicators_v3.py:386` 有覆盖。 |
| P1-3 | 口径字段错位（`stamp` 写 `meta`） | 已修复 | `core/quality.py:7-13` 同时写 `facts["meta"]` 与 `facts["stamp"]`；`render/docx_builder.py:171-181`、`:573-576` 读 `stamp`。 |
| P1-4 | 美债 10Y 查询恒失效 | 已修复 | `core/cross.py:36-45` 改走 `gateway.us10y()`；`data/providers/eastmoney.py:343-359` 使用 `_EM_UST10Y` + `secid=100.UST10Y` + params。 |
| P1-5 | 现价刷新异常中止整个 `collect` | 已修复 | `core/compose.py:163-175` 捕获目标盘口/资金流异常并写入 `facts["errors"]`；`:179-183` 把 K 线降级状态写入 errors，后续继续装配。 |
| P1-6 | 大盘温度/情绪口径（陈旧快照、涨跌停近似、缺失当 0、评分单向偏置） | 部分修复 | 盘中成交额折算与重算已落地：`core/quality.py` `estimate_full_amount`/`relabel_market_temp`，`core/compose.py:137-145` 调用。残留：`core/analysis.py:17` 仍直接 `MAX(date)` 不校验时效；`:29-32` 涨跌停用 9.6–10.6/19.6–20.6 近似；`:72-79` `temperature_score` 各项非负、缺失按 0。均已在 README「已知限制」列出。 |
| P1-7 | 板块列表/成员缓存“部分当全量” | 部分修复 | 成分股已只缓存完整结果（`data/repository.py:350-382`，最多 5 页且 `complete` 才写缓存）；但板块列表仍只取 `pz=100` 第一页即缓存为全量（`data/repository.py:335-347`、`data/providers/gateway.py:230-238` 未分页）。另 `core/compose.py:575` 的 `_theme_boards` 仍读 `board_list:{typ}` 旧键（当前无写入方）。 |
| P1-8 | 账本结算语义问题 + 仅板块 judge 有 rules | 部分修复 | 结算价/枚举/平盘已修（见 P0-2、`core/data.py:272-340`）；规则覆盖仍只有 `judge_sector` 产出 `rules`（`core/compose.py:864-961`），`judge`/`judge_market` 不产出（`:739`、`:861`）。README「已知限制」明示“其他目标的规则级校准未覆盖”。 |
| P1-9 | 选股宣称 8 因子、实际只用 3 个动量因子 | 已修复（口径修订） | 阶段10统一为“3 因子评分 + 8 项展示”：`README.md:14`、`core/screen.py:2-10`（docstring 明示 8 项仅展示、8 因子打分未实现列为已知限制）、`:105` 实际公式 `pct*0.2 + (pct5 or pct)*0.5 + (pct20 or 0)*0.3`。`CHANGELOG.md` 已补记该口径修订，`render/docx_builder.py:617` 的排序说明已与实现对齐（见 12.3-N-1）。 |
| P1-10 | `fetch_kline` 静默吞刷新异常 | 已修复 | `data/repository.py:189-230` 返回 `meta{status,provider,note,quality,attempts,refreshed,stale}`，失败保留旧数据并记录原因；`core/compose.py:179-183` 将 failed/empty/format_error 写入 errors。 |
| P1-11 | 测试与用户 `config.json` 耦合 | 已修复（测试主链） | `tests/_bootstrap.py:14` 设 `STOCK_CONFIG`，`tests/run_all.py:39`、`:111` 强制 config.example.json；`data/database.py:145-159` `cfg_path()` 支持环境变量。残留：非测试代码路径仍绕过该变量（见 12.3-C），属于新发现而非原问题本身。 |

#### P2 / P3

| 编号 | 阶段1问题要点 | 当前状态 | 证据/说明 |
| --- | --- | --- | --- |
| P2-1 | schema 无版本/无迁移/WAL/busy_timeout/连接分散 | 已修复 | `data/database.py:21` `SCHEMA_VERSION=3`，`:179` 起 `migrate` 与 `_MIGRATIONS`；`:162-177` `connect()` 设 `PRAGMA busy_timeout=5000` 与 `journal_mode=WAL`；`core/store.py` 保留兼容门面。 |
| P2-2 | 无统一字段模型、回退源字段不齐、`_f` 默认 0、tries 被写死 | 部分修复 | 字段规范化与统一网关已在 `data/normalization.py`、`data/providers/gateway.py`（`FetchResult`/来源状态）落地；`tries` 已透传。仍残留 `core/webutil.py:53` `_f(x, default=0.0)`，以及腾讯回退缺字段（DQ-6）。 |
| P2-3 | 缓存 TTL/键口径不一 | 部分修复 | `data/repository.py:331-347` 统一 `BOARD_LIST_TTL=600`/`BOARD_MEMBERS_TTL=900` 且只缓存完整结果；`core/compose.py:575` 仍读无写入方的旧键 `board_list:{typ}`（`ttl=3600`），`data/providers/util.py:8` 等常量分散。 |
| P2-4 | 事件模块日期语义未实现 | 仍存在 | `core/events.py:37-47` `match_events(days)` 未使用 `days` 且仅取最近 100 条；`:48-70` `theme_reactions` 用当前最新窗口；`:86` `from_news` 缺时间默认 `1970-01-01`。 |
| P2-5 | 指标约定不统一且无测试 | 已修复 | 约定写入 `core/indicators.py:5-26`（EMA 首值起算、RSI 全平=50、BOLL ddof=0、ATR 索引 n 等）；`tests/test_indicators_v3.py:142-373` 对 SMA/EMA/RSI/ADX/MACD/BOLL/KDJ/ATR/OBV/VWAP/ROC/波动率/回撤做独立参考实现校验。 |
| P2-6 | 图表/docx 边界 | 已修复 | 空输入占位、单点 K 线、资金流零轴按全序列（`render/charts.py`）；`_cn_number` 覆盖 1–9999（`render/docx_builder.py:25`）；`tests/regression/test_charts_docx.py` 回归。 |
| P2-7 | 文档漂移（8 因子/校准/口径标记/速度、common README、冻结方案路径、`_find_name`） | 部分修复 | README 已改 3 因子并补校准/口径/速度限制（`:14`、`:296-331`）；`common/README.md` 已更新；`docs/v2.0-冻结方案.md:3-6` 标 HISTORICAL。仍缺 `core/compose.py:75-78` `_find_name` 的 `sh000300`（仅 sh000001/sz399001/sz399006/sh000688）。`README.md:342` 所称“阶段10复核闭环”已随本节并入成立。 |
| P2-8 | 测试/CI/依赖 | 部分修复 | CI 已扩 3.10/3.11/3.12 并加 compileall、test_docs、统一入口（`.github/workflows/ci.yml:12-22`），测试 196 条（`docs/testing.md`）。仍无覆盖率/lint/类型检查，`requirements.txt:1-2` 未锁版本、无哈希，统一入口仍为自研 runner。 |
| P2-9 | 无日志系统与运行指标、无健康检查 | 部分修复 | 自动化已有 `runs/locks/outbox/backtest_jobs`（`automation/store.py:5-8`）、任务日志文件（`automation/runner.py:112`），Web 有 `/api/health`（`web/server.py:163`、`web/service.py:309`）。仍无全局 `logging`/指标导出/告警通道（全仓库无 `import logging`）。 |
| P2-10 | `compose.py` 混杂、judge 与取数耦合 | 仍存在 | `core/compose.py` 现 961 行，仍同时含 target 解析、collect、market/sector/theme/portfolio 装配、因子、judge 系列；未拆分。 |
| P2-11 | CLI 边界校验薄弱 | 已修复 | `core/compose.py:36-73` `resolve_target` 严格校验；`desk.py` `_parse_target` 校验、`cmd_probe` 捕获异常退出码 2、`event` 子命令 `required=True`；`docs/testing.md:62-78` 与 `tests/regression/test_targets.py` 覆盖。 |
| P3-1 | `warm_v2.py` 硬编码与一次性脚本 | 仍存在 | `scripts/warm_v2.py:14-23` 仍写死 BK0655/BK0710 的 members/kline/quote/fflow；`scripts/v2_sector.py` 仍为一次性 JSON 脚本。 |
| P3-2 | 重复/死代码 | 部分修复 | `core/webutil.py:31-38` `_CONN_ERRORS`/`_conn_level` 仅定义未被调用（`common/http.py:42,95,183` 另有实现）；`common/http.py:193-201` `_decode` 循环内 latin-1 项永不失败，末尾回退不可达；`core/cross.py:90` `mb_` 未使用。 |
| P3-3 | 本地卫生（`.dsh-project-memory`/`.DS_Store`） | 已修复 | `.gitignore:234-235` 已补 `.DS_Store` 与 `.dsh-project-memory/`；阶段10收尾已删除 `.dsh-project-memory/` 与 `.DS_Store`；2026-12-16 发布前复核再次清理隐藏文件、`__pycache__` 与 `.pyc`，并将 `data/market.db`、`data/automation.db`、`reports/回测-demo-510300.docx` 移出交付副本（备份在会话进程目录）。上传前仍需按清单复检。 |
| P3-4 | 长期能力（容错矩阵/交易日历/版本化/监控/Web/AI） | 部分修复 | 已建统一网关、指数日历、回测/样本外与报告、自动化、Web、AI；残留见本表各仍存在/部分项（无真实统计显著性、交易日历仍近似、无完整监控）。 |

#### TD

| 编号 | 当前状态 | 证据/说明 |
| --- | --- | --- |
| TD-1 | 仍存在 | `core/compose.py` 961 行仍是装配+判断+板块/主题/持仓+RSI 的大文件，未拆 `collectors`/`judges`。 |
| TD-2 | 已修复 | 同 P2-1：schema v3、迁移、WAL、busy_timeout、存储门面。 |
| TD-3 | 部分修复 | 同 P2-2：统一模型已建，`_f` 默认 0 与腾讯字段缺失仍在。 |
| TD-4 | 部分修复 | 同 P2-3：repository 内 TTL/键已统一，旧键 `board_list:{typ}` 仍被读取；板块列表仍仅首页。 |
| TD-5 | 部分修复 | `config.example.json:106` `rule_weights`、`core/calibrate.py` Beta 收缩/最小样本（`n0=8`、`:191`）已实现；但仅 `judge_sector` 产 rules，其余阈值仍写死（`core/compose.py:670-739` 等），规则无版本号。 |
| TD-6 | 已修复 | 同 P2-5：指标约定文档化 + `tests/test_indicators_v3.py` 独立参考实现。 |
| TD-7 | 已修复 | 回测/样本外框架已建（`backtest/validation.py:19` `time_series_split`、`:51` `walk_forward_splits`、`:101` `select_parameters`），账本新增 `ref_date/regime/ret_pct/settle_source/settled_at/settle_state` 与六状态；README 明示统计显著性不足。 |
| TD-8 | 仍存在 | 同 P2-4：`core/events.py` 日期语义未落地。 |
| TD-9 | 部分修复 | 同 P2-7：文档已大体对齐，`_find_name` 缺 `sh000300`，本闭环节并入前 README 索引声明超前。 |
| TD-10 | 已修复 | 同 P2-6：图表边界与中文序号修复，回归测试。 |
| TD-11 | 部分修复 | `fetch_kline_em tries` 透传已修；但 `core/webutil.py:31-38` 死常量、`common/http.py:193-201` 不可达回退仍在。 |
| TD-12 | 部分修复 | `scripts` 硬编码未改（P3-1）；screen 因子口径已在阶段10统一（见 P1-9）；`resolve_target` 与 `event required` 已修。 |
| TD-13 | 部分修复 | 自动化有 runs/日志/耗时（`automation/runner.py:112`、`automation/store.py:163-185`）与 Web `/api/health`，仍无统一 logging/指标/告警。 |
| TD-14 | 部分修复 | CI 3 版本 + 196 测试；仍无覆盖率/lint/类型检查/依赖锁定/缓存（`.github/workflows/ci.yml`、`requirements.txt`）。 |
| TD-15 | 已修复 | 同 P3-3：忽略规则已补，阶段10收尾与 2026-12-16 发布前复核已实际清理隐藏文件和本地生成物；发布前 git 模拟仅跟踪源码、文档与配置示例，未跟踪数据库、演示报告或桌面文件。 |

#### DQ

| 编号 | 当前状态 | 证据/说明 |
| --- | --- | --- |
| DQ-1 | 部分修复 | 质量层会按期望交易日评价快照并进入警告/errors（`data/quality.py` `snapshot_score`、`core/compose.py:297-315`），但 `core/analysis.py:17` 的 `market_temperature` 仍用 `MAX(date)`，不主动按时效阻断/另算。 |
| DQ-2 | 仍存在 | `core/analysis.py:29-32` 涨跌停仍按涨跌幅区间近似，未区分 ST 5%、北交所 30%、新股无涨跌幅。 |
| DQ-3 | 部分修复 | 字段层已有 None 语义与 issues（`data/normalization.py`、`data/quality.py`），但温度评分仍 `(limit_up or 0)`、`max(0, main_inflow or 0)`（`core/analysis.py:72-79`），`relabel_market_temp` 也传 `or 0`；screen 对缺 20 日按 0 已文档化。 |
| DQ-4 | 仍存在 | `core/analysis.py:72-79` 评分仍为单项非负、无负向扣分，权重/阈值无出处说明。 |
| DQ-5 | 部分修复 | 同 P1-7：成分股已只缓存完整结果，板块列表仍取第一页当全量（`data/repository.py:335-347`）。 |
| DQ-6 | 仍存在 | `data/providers/tencent.py:50` K 线 `amount=None`，`:77-80` 盘口 `limit_up/limit_down/iopv/premium` 为 None、`main5d=[]`；降级字段缺失已可见但字段仍未补齐。 |
| DQ-7 | 已修复（日历近似） | `core/data.py:47-68` 捕获刷新异常并保留旧数据，`meta` 记录 status/stale/note；`core/compose.py:179-183` 写入 errors；`data/repository.py:32-40` `expected_trade_date` 优先指数 K 线日历、无数据回退工作日。回退近似仍列 README 已知限制。 |
| DQ-8 | 已修复（日历近似） | `core/data.py:272-340` 结算价改用 `settle_date` 收盘（`kline`/`sector_daily`），平盘单列 `flat`、中性 `neutral`；`_next_trading_day`（`:207-226`）优先 `repository.trade_calendar`，无日历回退跳周末。 |
| DQ-9 | 仍存在 | 同 P2-4：`core/events.py` 事件研究窗口与 `days` 语义未实现。 |
| DQ-10 | 部分修复 | `data/repository.py:331-347` 读写 TTL 已统一、`board_lookup` 已走 repository；但 `core/compose.py:575` 仍以 `ttl=3600` 读无写入方的 `board_list:{typ}`，键口径冲突仍在。 |
| DQ-11 | 仍存在 | `core/webutil.py:53` `_f(x, default=0.0)` 仍把缺失转 0；`core/sources.py:15` 仍从 webutil 兼容导入 `_f`。 |

### 12.3 阶段 9/10 新增发现（原文未覆盖）

| 编号 | 发现 | 证据/影响 | 建议 |
| --- | --- | --- | --- |
| N-1 | P1-9 口径修订的收尾 | 阶段10收尾已修复：`render/docx_builder.py:617` 排序说明改为“缺 5 日用今日兜底、缺 20 日按 0；8 因子打分未实现”，与 `README.md:14`、`core/screen.py:2-10` 一致；`CHANGELOG.md` 已补记该口径修订。 | 已执行；后续改评分公式时需同步该说明（当前仍为硬编码文本）。 |
| N-2 | 报告硬编码章节/顺序与声明 | `render/docx_builder.py` 的结论卡固定 7 行（`:174-183`）与正文章节顺序由 `build_docx` 固定；`backtest/report.py:101`、`:216` 硬编码“训练/验证/测试严格时间顺序”声明。若将来参数或口径变化，报告声明可能与实际不一致。 | 把口径声明做成版本化常量或由参数生成；文档注明报告版式固定。 |
| N-3 | `STOCK_CONFIG` 仅部分生效 | 测试链已隔离（P1-11），但 `desk.py:520-525` `calibrate --apply` 读 `store.cfg_path()` 后仍写 `Path(__file__).parent/"config.json"`；`core/newsclient.py:35`、`:63` 直读 `ROOT/config.json`；`web/service.py:37` `DEFAULT_CONFIG=ROOT/config.json`；`core/compose.py:27` 在 import 时读取 CFG。 | 统一经 `cfg_path()`；读/写路径一致；测试使用临时配置；`desk.py:978` 帮助同步。 |
| N-4 | 数据质量汇总只覆盖“本次运行小窗口” | `core/compose.py:299` 以 `facts["meta"]["ts"]` 调 `data/repository.py:119-137` `quality_summary(conn, since_ts)`，仅统计 `ts>=since_ts` 的 quality_reports/fetch_log；报告写“本次质量报告 N 份”。历史质量不会进入本次汇总。 | 在 README/数据字典标注“本次运行窗口”；如需跨运行趋势另设查询/指标。 |
| N-5 | 腾讯降级字段仍缺失 | 同 DQ-6：`data/providers/tencent.py:50`、`:77-80`。 | 文档明确“降级时字段不齐”；或补 `main5d` 等可得字段并保持 None 语义。 |
| N-6 | `_find_name` 缺 `sh000300` | `core/compose.py:75-78` 仅内置 sh000001/sz399001/sz399006/sh000688；`web/service.py` 指数名有余而 compose 无。 | 补 `sh000300`，并改为从配置/统一指数表取。 |
| N-7 | `SEARCH_TOKEN` 与行情 token 硬编码 | `data/providers/util.py:12` `SEARCH_TOKEN` 固定；`core/webutil.py:22-24` UT token 与 `data/providers/util.py:11-13` 两处并存。 | 集中到单一常量模块；文档说明为公开页 token（非密钥）。 |
| N-8 | 交付卫生 | 阶段10收尾已从副本删除 `.dsh-project-memory/`（含桌面绝对路径的 `watch.json`）与根/`common/` 的 `.DS_Store`；`.gitignore:234-235` 保留规则。 | 上传前再次检查隐藏文件、`__pycache__` 与本机路径；可加发布前检查。 |
| N-9 | 版本/文档一致性 | 阶段10新增 `tests/unit/test_docs.py`（6 条）与文档集；README:342 所称“阶段10复核闭环”在本节并入后成立。当前 `VERSION=2.0.0`、`docs/testing.md` 记录 196/196；`tests/test_data_layer.py:2` 已改 v2.x；`docs/v2.0-冻结方案.md` 已加 HISTORICAL 声明（正文历史措辞保留）。 | 保持“文档变更同步 test_docs/CHANGELOG/VERSION”的收尾检查；冻结文档只作历史引用。 |
| N-10 | 无全局日志与指标 | 全仓库无 `import logging`；自动化有 RunLog（`automation/runner.py:112`）、`runs` 表与 Web `/api/health`，但无统一日志级别/指标导出/告警。 | 列为阶段11+可观测性债务；README 已知限制注明。 |

### 12.4 发布前必须处理 / 建议处理

**必须处理（发布/上传前）**

1. 已执行：合并本节到 `docs/PROJECT_AUDIT.md`，保留第 0–11 节历史快照声明；使 `README.md:342` 的“阶段10复核闭环”索引成立。
2. 已执行：从交付副本删除 `.dsh-project-memory/` 与 `.DS_Store`；2026-12-16 发布前复核又清理了本地数据库、演示报告与缓存，并脱敏本文件中的本机绝对路径；上传前仍需复检。
3. 已执行：`render/docx_builder.py:617` 选股报告排序说明已与 `README.md:14`、`core/screen.py:105` 口径一致。
4. 修掉 `core/compose.py:575` 读取无写入方旧键 `board_list:{typ}` 的问题（否则按概念名匹配主题板块会静默为空）。
5. 统一 `STOCK_CONFIG`：`desk.py:523` `calibrate --apply` 写出路径、`core/newsclient.py:35/63`、`web/service.py:37` 至少有一致的说明/实现，避免隔离环境误写根 `config.json`。
6. 已执行：`CHANGELOG.md` 补记 P1-9 选股口径修订（3 因子/8 项展示）与本次闭环结论。

**建议处理（可随阶段10或下一阶段）**

1. 在 README 已知限制中各补一行：数据质量小窗口（N-4）、STOCK_CONFIG 仅测试链生效（N-3）、报告章节/排序声明硬编码（N-2）。
2. `core/compose.py:75-78` 补 `sh000300`；集中行情 token（N-6/N-7）。
3. `tests/test_data_layer.py:2` 的“v2.1”改为 v2.x 或去掉版本字样。
4. 板块列表分页（`data/repository.py:335-347`），避免把前 100 条当全量；同时纳入 P1-7/DQ-5 的关闭条件。
5. 事件日期语义（P2-4/TD-8/DQ-9）与温度口径残留（P1-6/DQ-1～4）继续以“已知限制”标注，不宣称闭环；后续阶段修复后再更新本表。
6. 回归/测试：补一个校验 `.gitignore` 覆盖关键本机目录且文件不存在的发布前测试；CI 增加覆盖率/lint/依赖锁定再宣称测试体系完善。
7. 可观测性：统一 logging/指标/健康检查（P2-9/TD-13/N-10）列入技术债；暂以 README 已知限制标注。
8. 评分口径声明版本化：报告结论卡/章节顺序/排序说明均由常量或参数生成（N-2）。
9. 冻结文档（`docs/v2.0-冻结方案.md`）中“8 个固定因子”等历史口径继续保留，但需在索引/正文明确为历史设计，当前口径以 README 与 CHANGELOG 为准（已完成头部 HISTORICAL，建议保留）。

**阶段10文档中的建议标注方式**：在 README「已知限制」与本节 12.2/12.3 使用统一状态词；部分修复项写明“已修/未修子项”；阶段10发布说明（`CHANGELOG.md`）以 `Known limitations` 或正文条目列出仍存在项，避免以“闭环”表述掩盖残留；后续阶段修复时同步更新本表状态与证据行号，不再回改第 0–11 节历史正文。
