# 阶段9–10：测试、文档与质量门禁

阶段 9 的目标是补齐全链条测试、固定回归基线并增强 CI；阶段 10 在此基础上追加文档与版本一致性校验。两阶段均不引入新依赖、不改变阶段 1–8 的业务口径。所有测试均为离线测试：不访问行情接口、不发送外部通知、不安装系统定时器、不包含任何真实交易入口。

## 1. 统一入口

```bash
python tests/run_all.py
```

入口脚本只用 Python 标准库，执行两段：

1. 以独立子进程运行阶段 1–8 的 8 套既有测试，保留原有输出格式，并从输出中汇总“通过/总数”；
2. 用 `unittest` 自动发现 `tests/unit`、`tests/integration`、`tests/regression`、`tests/backtest` 四层测试。

任一既有套件失败、任一新增用例失败、或未发现任何分层用例时，入口返回非零退出码。当前完整结果为：

| 范围 | 套件/层级 | 通过数 |
| --- | --- | ---: |
| 阶段1–8 既有测试 | 8 套 | 158/158 |
| 阶段9 分层测试 | unit / integration / regression / backtest | 32/32 |
| 阶段10 文档与版本校验 | unit/test_docs.py | 6/6 |
| 合计 | 统一入口 | 196/196 |

单套既有测试仍可独立运行，例如 `python tests/test_backtest.py`；分层测试可运行 `python -m unittest discover -s tests/unit -t . -v`。

## 2. 分层与用例覆盖

### 2.1 unit（20 条）

- `tests/unit/test_analysis.py`（10 条）：市场温度评分公式与 0–100 截断、温度标签阈值、`market_temperature` 快照聚合与空数据、`board_rs` 排名/z/5日涨幅、`history_stats` 样本不足与相似统计、`trend_state` 多空/纠缠/不足、`similar_windows` 排序与长度、`theme_reactions` 缓存K线路径与未知主题。
- `tests/unit/test_config.py`（4 条）：`resolve_path` 相对/绝对路径、`safe_name` 非法字符、`STOCK_CONFIG` 相对/绝对路径、测试引导默认指向 `config.example.json`。
- `tests/unit/test_docs.py`（6 条，阶段10）：八份指定文档存在且非空、README 包含项目功能/系统架构/环境要求/安装方法/使用方式/配置方式/数据来源/测试方法/风险提示九项、README 文档索引覆盖全部必选文档、文档含一级标题与最低内容量、`VERSION` 与 `CHANGELOG.md` 版本一致、架构与数据字典覆盖核心术语。

### 2.2 integration（2 条）

文件：`tests/integration/test_collect.py`。

- 用临时 SQLite 预置 5 个指数（120 根）、自选 ETF（60 根）和板块快照/K线，mock `core.store.connect` 指向临时库，并让网关 `kline` 抛错以证明没有联网；
- `etf:510300` quick 路径验证 `compose.collect` 装配、市场温度、主题相对强弱、无错误，并调用 `render.docx_builder.build_docx` 生成含图表的报告；
- `market` quick 路径验证五个指数全景、各 120 根 K 线、温度与 `errors=[]`。

### 2.3 regression（10 条）

- `tests/regression/test_targets.py`（6 条）：合法/非法目标解析、`desk._parse_target` 边界、`event` 必填子命令、`probe` 非法目标、`run` 非法目标的 CLI 退出码与无 traceback 输出；
- `tests/regression/test_charts_docx.py`（4 条）：K线/分布/水平条/资金流/多序列折线的空输入占位图、K线单点、资金流零轴随全范围定位、docx 中文序号 1–1019。

### 2.4 backtest（6 条）

文件：`tests/backtest/test_metrics_edges.py`。

- `compute_metrics` 空曲线结构、非正 `annual_days` 报错、三点净值曲线、已平仓交易、换手率、基准与区间峰谷日期；
- `bars_from_rows` 排序/重复日期/缺日期/坏 OHLC/负成交量/成交量倍数；
- `load_fee_schedule` 临时 JSON 规则、买卖费用、零成交额、无匹配规则与空 rules 报错。

## 3. 配置与网络隔离

- `tests/_bootstrap.py` 在导入时把 `STOCK_CONFIG` 设为仓库内 `config.example.json`，并且不覆盖外部已显式设置的 `STOCK_CONFIG`。
- 8 套既有测试在文件顶部导入 `_bootstrap`；统一入口再为所有子进程设置 `STOCK_CONFIG`、`PYTHONPATH`、`PYTHONIOENCODING`。
- `data/database.py` 的 `cfg_path()` 支持 `STOCK_CONFIG` 环境变量；未设置时仍保持原行为（优先本地 `config.json`，其次 `config.example.json`），因此生产使用方式不变。
- 集成测试使用 `tempfile` 临时数据库与 mock 连接；mock 网关 K 线函数一旦被调用即抛 `AssertionError`，用于证明测试没有访问行情接口。
- 测试不写用户配置、不写真实数据库文件；`config.example.json` 保持默认关闭自动化的状态。

## 4. 阶段9修复的边界缺陷

测试编写与运行过程中暴露并修复了以下问题，均补充了回归用例：

| 位置 | 问题 | 修复 |
| --- | --- | --- |
| `core/indicators.py:354 trend_state` | 空 `closes` 时 `sma(...)[-1]` 触发 `IndexError` | 先判空并少于 20 根返回 `("数据不足", None)` |
| `render/charts.py` | 空数据在 `min()/max()`、均线窗口不足等路径崩溃；资金流零轴在旧实现中受最后一条数据影响 | 空输入统一输出占位图；单点 K 线可绘制；均线仅在窗口足够时绘制；资金流零轴按全序列 0 轴定位 |
| `render/docx_builder.py` | 固定中文序号表仅到“十九”，超过后越界 | 新增 `_cn_number`，覆盖 1–9999 的中文序号 |
| `core/compose.py resolve_target` | 缺少 `compare:` 字段、未知类型、空代码、`market:extra`、`sector:名称:extra` 等输入报错不统一或静默接受 | 统一抛 `ValueError` 并给出可用示例/支持类型 |
| `desk.py _parse_target` | 空类型/空代码/额外冒号可进入后续流程 | 统一参数校验并抛 `ValueError` |
| `desk.py cmd_probe` | 非法目标抛异常退出并打印 traceback | 捕获 `ValueError/RuntimeError`，stderr 输出“probe 失败”，退出码 2 |
| `desk.py event` | 未提供子命令时无明确提示 | `required=True`，缺少子命令由 argparse 以退出码 2 提示 |
| `desk.py main` | 目标/参数错误直接冒泡 traceback | 在入口捕获 `ValueError` 并调用 `parser.error` |
| `data/database.py cfg_path` | 测试沿用本地 `config.json`，污染/影响开发环境结果 | 增加 `STOCK_CONFIG` 环境变量覆盖；默认行为不变 |

这些修改不改变既有阶段 1–8 的公式、数据表结构与 CLI 正常路径；修复后八套既有测试仍为 158/158。

## 5. 阶段10 文档与版本一致性校验

阶段10在不新增依赖的前提下，新增 `tests/unit/test_docs.py` 6 条标准库 unittest 用例：

- 必选文档清单：`README.md`、`CHANGELOG.md`、`docs/PROJECT_AUDIT.md`、`docs/ARCHITECTURE.md`、`docs/DATA_DICTIONARY.md`、`docs/BACKTEST_GUIDE.md`、`docs/STRATEGY_VALIDATION.md`、`docs/DEVELOPMENT.md`；
- README 必须出现任务书要求的九项主题标题，并索引全部必选文档；
- 文档必须有实质内容（一级标题 + 最小长度），避免空壳文件；
- 根 `VERSION` 固定为 `2.0.0`，与 `CHANGELOG.md` 的 `v2.0.0（2026-12-16）` 条目、README 当前版本及 `web/server.py` 的 `StockAnalysisWeb/2.0.0` 响应头一致；
- 架构文档必须覆盖 SQLite/compose/automation/回测，数据字典必须覆盖 `market.db`/`automation.db`/kline/snapshot/ledger。

这些校验只读取仓库文件，不访问网络、不写数据库、不执行系统定时器，因此可在 CI 与本地完全离线运行。

## 6. CI

`.github/workflows/ci.yml` 为 Ubuntu + Python 3.10 / 3.11 / 3.12 矩阵（`fail-fast: false`），步骤为：

1. `pip install -r requirements.txt`（仍只有 `python-docx` 与 `Pillow`，未新增依赖）；
2. `python -m compileall -q .` 做全仓库语法检查；
3. `python -m unittest tests.unit.test_docs -v` 单独跑 6 条文档与版本一致性校验，便于在 CI 中明确失败项；
4. `python tests/run_all.py` 运行 196 条离线测试（统一入口也会包含上述 6 条）。

本地验证环境为 Python 3.12（Dsh 运行时内置），阶段9结束基线为 190/190；阶段10本地实跑结果为 196/196 通过；3.10/3.11 由 CI 矩阵覆盖。

## 7. 已知测试限制

- 为遵守“不新增依赖”，未引入 pytest、coverage、ruff、mypy 等工具；统一入口与断言基于标准库。
- 不覆盖真实行情接口、真实新闻/AI 服务、真实通知发送、系统 crontab/launchd 安装与浏览器端到端交互；这些属于人工演练或外部环境验证范围。
- 集成测试的数据为人工构造的确定性 K 线/快照，只验证装配和渲染链路，不代表真实市场分布。
- 回测测试覆盖指标、K 线清洗与费用配置边界；大规模参数网格的性能与内存特性未纳入离线用例。
- CI 的 Python 3.10/3.11 组合需由 GitHub Actions 执行确认；本地只实际运行了 Python 3.12。
