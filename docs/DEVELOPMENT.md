# 开发与运行指南（DEVELOPMENT）

> 适用版本：v2.0.0（2026-12-16）
>
> 本文面向维护者、贡献者，以及需要在本机复现研报、回测、Web 或自动化结果的用户。
> 内容以当前仓库的代码、测试与 CI 配置为准；若文档与实现不一致，应视为文档缺陷，提交修复时同步更新本文与相关文档。

## 1. 环境与依赖

### 1.1 基本要求

| 项目 | 要求 |
| --- | --- |
| Python | 3.10 及以上；本地运行时验证使用 3.12，CI 矩阵覆盖 3.10 / 3.11 / 3.12 |
| 第三方依赖 | 仅 `python-docx>=1.1`、`Pillow>=10.0`（见根目录 `requirements.txt`） |
| 操作系统 | macOS / Windows / Linux；CI 使用 `ubuntu-latest` |
| 数据库 | SQLite，通过 Python 标准库 `sqlite3` 访问；不需要数据库服务 |
| 网络 | 真实行情、快照与部分新闻能力需要访问公开行情接口；离线测试不需要网络 |
| 可选环境 | 导出 PDF 需要本机 LibreOffice/WPS 或外部转换工具；外部 AI 需要显式配置环境变量；可选新闻 CLI 不在本仓库内 |

项目不使用 pytest、NumPy/Pandas、前端构建链或后端框架。Web 层使用标准库 HTTP 服务与原生 HTML/CSS/JS，图表由 Pillow 或浏览器 Canvas 生成。

### 1.2 可选的运行依赖与能力

- **中文字体**：Word 报告中的图表依赖系统字体。程序会探测 macOS/Windows/Linux 常见字体，缺失时回退 Pillow 默认字体，可能显示方块。
- **PDF 转换**：项目本身生成 `.docx`。转 PDF 可执行 `soffice --headless --convert-to pdf <file.docx>`，或使用 WPS 等工具。
- **外部新闻工具**：`news.cli` 指向外部脚本，需支持 `newsfeed/1` JSON 输出。仓库不附带该脚本。
- **外部 AI**：仅在 `desk.py ai --provider env` 且设置 `STOCK_AI_*` 环境变量时启用；默认 `offline`。

### 1.3 环境自检

在仓库根目录执行：

```bash
python3 --version
python3 -c "import docx, PIL; print('dependencies ok')"
```

Windows 下将示例中的 `python3` 换成 `python` 即可。

## 2. 安装

### 2.1 获取代码与安装依赖

```bash
cd stock-analysis
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -r requirements.txt
```

仓库没有 `pyproject.toml`、`setup.py`、`setup.cfg` 或锁文件，当前也不是可通过 `pip install -e .` 安装的打包项目。模块按顶层包组织（如 `core`、`data`、`backtest`），请从仓库根目录运行 `python3 desk.py ...`；测试脚本通过 `tests/_bootstrap.py` 与 `tests/run_all.py` 将仓库根注入 `sys.path`。

### 2.2 依赖变更约定

- 不新增第三方依赖是当前阶段的硬约束；新能力优先用标准库实现。
- 如确需新增依赖，必须同时修改 `requirements.txt`、CI 安装步骤、本文与 `CHANGELOG.md`，并确认测试仍可离线运行。
- `requirements.txt` 只使用版本下限，没有锁定小版本或哈希；依赖兼容性由 CI 的 Python 矩阵验证。

## 3. 初始化配置与首次运行

### 3.1 生成个人配置

```bash
cp config.example.json config.json
# 按需修改 watchlist / portfolio / theme_board_map 等
```

`config.json` 与本地数据库、报告、日志、备份均被 `.gitignore` 排除，不应提交到版本库。仓库只保留不含个人数据的 `config.example.json`，它同时也是测试和 CI 的默认配置来源。

配置读取代码主要在 `data/database.py` 的 `cfg_path()` 中完成；`core.store` 作为兼容门面保留同名入口。`core.compose` 在模块导入时读取配置，因此**修改配置文件后应重新启动 CLI 或服务进程**。Web 服务编辑自选股/持仓时会同步内存中的配置，但其他配置键不应假定能在线热更新。

### 3.2 主要配置键

- `watchlist.etf` / `watchlist.stock`：观察池，元素为 `{code, name, theme}`。
- `watchlist.compare`：对比组，例如 `{"etf:510300": ["510500"]}`。
- `portfolio`：持仓列表 `[{code, name, cost, shares, note}]`。
- `horizon_default` / `depth_default`：默认展望交易日数与报告深度。
- `theme_board_map`：主题到东财板块代码列表的映射。
- `rule_weights`：`calibrate --apply` 生成的可应用规则权重，也可手工调整。
- `news`：外部新闻 CLI 配置，默认关闭。
- `automation`：阶段 8 自动化配置，默认整体关闭且六类任务均关闭；旧配置缺少的键会在加载时补齐默认值。

### 3.3 首次归档

首次使用建议先归档全市场快照（约 10 分钟，需要联网）：

```bash
python3 desk.py archive
```

`archive` 仅使用东财快照，失败时打印错误并以退出码 2 结束。首次运行会按需创建 `data/`、`reports/`、`logs/` 等目录；这些目录及 `*.db` 均被 `.gitignore` 排除。

### 3.4 启用自动化（默认关闭）

`config.example.json` 中 `automation.enabled` 为 `false`，六类任务均未启用。确认已阅读 `docs/quant-automation.md` 后，可显式开启总开关及所需任务，例如：

```json
{
  "automation": {
    "enabled": true,
    "tasks": {
      "market_update": {"enabled": true}
    }
  }
}
```

只开启需要的任务。自动化不安装系统定时器、不发送真实外部通知、不提供交易接口；变更前请先用 `--dry-run` 预览。

### 3.5 外部 AI 配置（可选）

AI 默认离线。需要调用外部 OpenAI 兼容服务时，仅通过环境变量提供配置：

```bash
export STOCK_AI_API_KEY="..."
export STOCK_AI_BASE_URL="https://example.invalid/v1"
export STOCK_AI_MODEL="..."
export STOCK_AI_TIMEOUT="30"   # 可选，默认 30 秒
```

不要把密钥写入 `config.json`、文档、日志或测试夹具。缺少必要变量时 `--provider env` 会给出提示并按离线路径降级。

## 4. 配置隔离：STOCK_CONFIG

### 4.1 机制

`data/database.py` 的 `cfg_path()` 按以下顺序选择配置文件：

1. 读取环境变量 `STOCK_CONFIG`；取首尾空白后非空即视为已设置。
2. 已设置时，若值为绝对路径则直接使用；否则相对路径按**仓库根目录**解析（不是当前工作目录）。
3. 未设置时，使用仓库根的 `config.json`（若存在），否则回退到 `config.example.json`。

`STOCK_CONFIG` 不检查目标文件是否存在；指向不存在的文件时，配置加载会直接报错。`core.compose` 在导入时固化了配置，因此隔离环境必须在启动进程前设置环境变量。

### 4.2 测试中的隔离

- `tests/_bootstrap.py` 调用 `os.environ.setdefault("STOCK_CONFIG", str(ROOT / "config.example.json"))`。
- `tests/run_all.py` 为子进程强制覆盖 `STOCK_CONFIG=<repo>/config.example.json`，并设置 `PYTHONPATH=<repo>`、`PYTHONIOENCODING=utf-8`、`PYTHONDONTWRITEBYTECODE=1`。
- 集成测试使用临时数据库与 mock 网关；测试不应读写开发者的 `config.json` 或正式 `data/market.db`。

单独执行分层 unittest 时，`_bootstrap` 只做 `setdefault`，不会覆盖调用方已有的 `STOCK_CONFIG`。需要严格隔离时请显式指定：

```bash
STOCK_CONFIG="$PWD/config.example.json" python3 -m unittest discover -s tests/unit -t . -v
```

### 4.3 当前隔离边界（重要）

`STOCK_CONFIG` 目前**不是全仓库统一的配置隔离机制**，以下入口存在写入或读取根 `config.json` 的行为：

| 入口 | 行为 |
| --- | --- |
| `core.newsclient.load_cfg()`、`_watch_meta()` | 直接读取仓库根 `config.json`，不存在才回退 `config.example.json`，忽略 `STOCK_CONFIG` |
| `web/service.py` | 默认配置路径固定为仓库根 `config.json`；服务未提供命令行 `--config`；自选股/持仓编辑写该文件 |
| `desk.py calibrate --apply` | 从 `data.database.cfg_path()` 读取校准输入，但写入路径固定为仓库根 `config.json` |
| `automation` 子命令 | 提供 `--config`、`--state`、`--log-dir`、`--out-dir`，可用显式参数隔离；默认仍走 `cfg_path()` 与默认状态路径 |

因此，在使用 `STOCK_CONFIG` 指向临时配置时，不要执行 `calibrate --apply`，也不要在依赖这层隔离的自动化场景中启动会写配置的 Web 实例；如需修改这些代码，应优先让上述入口统一使用 `cfg_path()` 或显式注入的配置路径，并补充对应测试。

## 5. 运行方式

### 5.1 目标与深度

`desk.py` 支持的目标形式：

| 目标 | 示例 |
| --- | --- |
| ETF | `etf:159801` |
| 个股 | `stock:600584` |
| 指数 | `idx:sh000001` |
| 大盘 | `market` |
| 行业/概念板块 | `sector:网络安全` |
| 主题 | `theme:量子科技` |
| 持仓 | `portfolio` |
| 对比 | `compare:etf:159801` |

深度为 `quick` / `standard` / `deep`。未显式传入 `--budget` 时，`run` 与 `facts` 的网络时间预算依次为 15 / 30 / 45 秒。报告默认输出到 `reports/`。

### 5.2 CLI 示例

```bash
# 全市场快照归档
python3 desk.py archive

# 生成研报（docx）
python3 desk.py run --target etf:159801 --depth standard --horizon 5
python3 desk.py run --target market --depth deep
python3 desk.py run --target sector:网络安全 --depth deep

# 结构化 facts JSON（供外部工具接入）
python3 desk.py facts --target sector:网络安全 --depth standard --pretty
python3 desk.py facts --target stock:600519 --no-news --out reports/facts-600519.json

# 选股器
python3 desk.py screen --sector 网络安全 --budget 2000 --boards main --topn 8 --csv out.csv

# 事件库（无子参数会报错；先 add/list/from-news 之一）
python3 desk.py event add --ts "2026-12-03 09:00" --title "AI 密码学事件" \
  --themes "网络安全,量子科技" --polarity 1
python3 desk.py event list --date 2026-12-03
python3 desk.py event from-news --file news.json --index 0 --themes "网络安全" --polarity -1

# 账本结算与规则校准（可选刷新缺失的结算日 K 线）
python3 desk.py review
python3 desk.py review --refresh
python3 desk.py calibrate --apply

# 跨资产对照与原始数据探测
python3 desk.py cross --json
python3 desk.py probe --target etf:159801
```

说明：

- `run --out` 指定输出目录；`facts --out` 指定输出文件。`run` 还支持 `--news FILE` 与 `--no-news`。
- `event from-news` 需要已存在的 `newsfeed/1` JSON 文件，示例中的 `news.json` 需自行准备。
- `review --refresh` 会在本地缺少结算日 K 线时联网刷新，使用收盘价而非实时价；不加该参数时只用本地数据。
- `calibrate --apply` 只写入样本数达到门槛的规则权重；低样本规则不会自动应用。写入位置见第 4.3 节。
- 无效目标或参数通常由 argparse 以退出码 2 结束；`archive` 失败显式退出 2；`probe` 会捕获 `ValueError`/`RuntimeError` 并打印失败信息。脚本调用方应按退出码判断，不要只解析 stdout。

### 5.3 本地 Web 研究台

```bash
python3 desk.py web --port 8765
# 浏览器打开 http://127.0.0.1:8765/
```

- 默认只监听 `127.0.0.1`，`--host` 仅接受 `127.0.0.1` 或 `localhost`。
- 提供市场总览、股票搜索、个股分析、技术指标图、多因子评分、市场环境、自选股、持仓分析、策略回测、历史报告等视图。
- Web 分析统一调用 `core.compose`、`core.indicators`、`backtest` 等既有模块，不重复实现算法。
- 自选股、持仓编辑只写根 `config.json`；不调用 `run`/账本结算/校准，不调用 AI 或外部新闻工具。
- 单用户、无登录、无权限控制、无 TLS，只能本机使用，禁止通过反向代理暴露到公网。
- 页面分析会复用阶段 2 数据层的缓存/刷新策略，`quick` 也未必完全离线。

### 5.4 AI 辅助

```bash
python3 desk.py ai --facts reports/facts-600519.json \
  --news reports/news.json --out reports/AI-600519.md --json-out reports/AI-600519.json

# 可选外部模型（需已配置 STOCK_AI_*）
python3 desk.py ai --facts reports/facts-600519.json --provider env --out reports/AI-600519.md
```

默认 `offline`；仅处理输入的 facts、新闻、公告、财务与概况 JSON，不写行情库、账本或规则评分。外部输出必须通过证据 ID 与逐字引文校验，非法输出、失败或交易指令会拒收或降级。`news.json` 不存在时应先准备输入文件。详见 `docs/quant-ai.md`。

### 5.5 历史回测

```bash
python3 desk.py backtest --target etf:510300 --n 500 \
  --strategy ma_cross --fast 5 --slow 20 \
  --validation walk_forward --train-size 120 --test-size 20 --validation-size 20 \
  --out reports/回测-510300.docx
```

- 仅 `etf:` / `stock:` 可交易标的；默认从本地库读取最近 500 根 K 线，并联网刷新 K 线与基准；离线复现加 `--no-fetch`，并确保本地有足够数据。
- 策略信号在 T 日收盘产生，T+1 开盘执行；T+1 冻结、整手、涨跌停、停牌与费用等按日线近似处理。
- `--validation time_series` 或 `walk_forward` 用于样本外验证；`--optimize` 只允许 `ma_cross` + `walk_forward`。
- `--out` 可以是文件或目录；不指定时写入 `reports/` 下的默认文件名。默认基准为 `idx:sh000300`，可用 `--benchmark` / `--no-benchmark` 控制。
- 自动化回测队列对策略和参数有额外白名单校验，目前只接受 `ma_cross` / `buy_hold`；`optimize` 同样要求 `ma_cross` + `walk_forward`。

### 5.6 自动化与监控

```bash
python3 desk.py automate list
python3 desk.py automate tick --dry-run --now "2026-12-16 16:30"
python3 desk.py automate run market_update --run-key 2026-12-16
python3 desk.py automate history
python3 desk.py automate outbox
python3 desk.py automate backtest submit --target etf:510300 --n 500
python3 desk.py automate cron-template --platform all
```

- 默认关闭；状态独立存放在 `data/automation.db`，不修改行情库表结构。
- 六类任务：`market_update`、`watchlist_analysis`、`data_health`、`anomaly_alert`、`report_generation`、`backtest_dispatch`。
- 支持运行键去重、互斥锁、失败重试、日志与 `--dry-run`。每次运行状态与摘要入库，逐行日志写到 `logs/automation/`；默认失败重试 2 次、退避 30 秒。
- 通知模式只允许 `dry_run`，异常与健康问题写入本地发件箱；配置其他模式会显式报错。
- `cron-template` 只打印 crontab/launchd 模板，不会自动安装定时器；启用前须人工确认并自行安装。
- 不含任何交易接口或下单逻辑；交易日判断按周一至周五近似，不识别法定节假日。
- 详见 `docs/quant-automation.md`。

### 5.7 辅助脚本

```bash
python3 scripts/warm_v2.py
python3 scripts/v2_sector.py --topn=3
```

- `scripts/warm_v2.py` 固定预热 `BK0655`、`BK0710` 的板块成分/K 线/盘口/资金流；退出码 0 表示全部成功，2 表示部分成功，1 表示全部失败。
- `scripts/v2_sector.py` 输出含 `asof`、`sh_pct` 与板块列表的 JSON，供外部日报等子进程调用；支持 `--topn=N`，失败时非零退出。
- 两者都是辅助入口，不属于 `desk.py` 子命令，也不在自动化六任务自动安装范围内。

## 6. 测试体系

### 6.1 统一入口

不使用 pytest，直接运行：

```bash
python3 tests/run_all.py
```

统一入口分两段执行：

1. 以独立子进程逐套运行阶段 1–8 的八套既有测试，保留其原始断言与输出；工作目录固定为仓库根，单套超时 600 秒。
2. 用标准库 `unittest` 发现并运行 `tests/unit`、`tests/integration`、`tests/regression`、`tests/backtest` 四层的 `test_*.py`；任一层未发现测试视为失败。

历史基线（阶段 9 结束时）为 190 条：八套既有测试 158 条，四层新增测试 32 条。阶段 10 又加入了文档与版本一致性校验。**当前测试总数会随文档与回归用例增加而变化，不应把历史数字当作现状**；以实际运行结果和 `docs/testing.md` 为准。

### 6.2 八套既有测试

| 脚本 | 阶段 | 重点 | 阶段 8 基线条数 |
| --- | --- | --- | --- |
| `tests/test_v2.py` | 1–2 | 选股、账本、事件、新闻解析、离线装配等 | 21 |
| `tests/test_data_layer.py` | 2 | 数据源网关、规范化、质量评分、仓储与迁移 | 15 |
| `tests/test_indicators_v3.py` | 3 | 指标、因子、市场状态、结论要素与文档输出 | 32 |
| `tests/test_backtest.py` | 4 | 回测引擎、交易约束、费用、指标、样本外与报告 | 26 |
| `tests/test_calibration_v5.py` | 5 | 结算、六状态、规则方向、Beta 收缩与旧数据兼容 | 19 |
| `tests/test_ai_assist.py` | 6 | 证据、引文回查、分类、降级与安全壳 | 16 |
| `tests/test_web.py` | 7 | 配置写入、统一分析链、回测接口、路径安全与 HTTP 路由 | 12 |
| `tests/test_automation.py` | 8 | 调度、状态库、重试、通知边界与回测队列 | 17 |

### 6.3 四层新增测试

| 目录 | 定位 | 阶段 9 结束时的覆盖 |
| --- | --- | --- |
| `tests/unit/` | 纯函数与组件级单元测试 | 分析/事件/配置；阶段 10 增加文档与版本校验 |
| `tests/integration/` | 临时 SQLite → 装配 → docx 的集成链路 | 数据落库与报告生成 |
| `tests/regression/` | 已修复缺陷的防回归 | 目标解析/CLI、图表空输入、docx 中文序号等 |
| `tests/backtest/` | 回测指标的边界用例 | 指标、K 线清洗、费用配置 |

### 6.4 单套与分层运行

```bash
# 单套既有测试
python3 tests/test_backtest.py

# 分层测试
python3 -m unittest discover -s tests/unit -t . -v
python3 -m unittest discover -s tests/integration -t . -v
python3 -m unittest discover -s tests/regression -t . -v
python3 -m unittest discover -s tests/backtest -t . -v

# 文档与版本一致性单独运行
python3 -m unittest tests.unit.test_docs -v
```

注意：八套既有测试的自定义输出格式可被 `run_all.py` 解析，修改这些脚本时必须保留 `N/M 通过` 形式的结果行。分层测试按标准 unittest 运行，新增文件命名为 `test_*.py`。

### 6.5 隔离与离线约束

- 测试全部离线：不访问行情接口、不发送外部通知、不安装系统定时器、不进行任何交易。
- 集成测试使用临时数据库与 mock/替身；不要连接开发者的 `data/market.db`。
- `run_all.py` 强制使用 `config.example.json`；单独运行 unittest 时需按第 4.2 节手动隔离。
- 文档校验测试只读仓库文件，不写数据库、不联网。
- 当前没有覆盖率门槛、lint 或类型检查步骤；CI 也不运行真实网络、AI provider、通知发送或系统定时器。
- 本地实际验证环境为 Python 3.12；3.10/3.11 兼容性由 CI 矩阵确认。

## 7. CI

工作流文件：`.github/workflows/ci.yml`。

- 触发条件：推送到 `main` 分支，以及所有 `pull_request`。
- 运行环境：`ubuntu-latest`，Python 矩阵 `3.10`、`3.11`、`3.12`，`fail-fast: false`。
- 步骤顺序：
  1. `actions/checkout@v4`
  2. `actions/setup-python@v5`
  3. `pip install -r requirements.txt`
  4. `python -m compileall -q .`：全仓库 Python 语法检查
  5. `python -m unittest tests.unit.test_docs -v`：单独暴露文档与版本一致性问题
  6. `python tests/run_all.py`：运行全部离线测试
- 当前未配置依赖缓存、制品上传或代码检查工具，也没有 OS 矩阵；CI 不访问真实行情网络。

本地提交前建议执行与 CI 相同的命令，至少覆盖语法与统一测试入口；CI 中任一步失败都会阻断该矩阵项。由于测试总数会变化，CI 不依赖固定总数字符串，而以子进程退出码与分层 unittest 结果为准。

## 8. 代码风格与目录约定

### 8.1 代码约定

- 使用 Python 3.10+ 语法；以标准库为主，新增能力先评估是否可复用现有模块。
- 文件头保留 shebang 与编码声明（如 `#!/usr/bin/env python3`、`# -*- coding: utf-8 -*-`），模块带中文 docstring，说明职责、输入输出与边界。
- 4 空格缩进；函数与参数命名遵循 PEP 8 习惯。仓库目前没有统一的行长配置、formatter、linter 或类型检查器，不要在无讨论的情况下引入新工具链或新依赖。
- 现有模块大量使用 `from __future__ import annotations`，新文件应与所在目录风格保持一致。
- 数据缺失与失败必须显式表达：指标/因子在数据不足时返回 `None` 或状态标记，不静默填 0；网络失败应区分降级、空数据、格式错误并让旧接口抛出明确错误。
- 网络请求统一走 `common/http.py` 或数据源网关；不要在业务模块中新增裸 `urllib` 调用。
- 命令行错误应可读，目标解析、参数校验尽量在入口处失败并返回非零退出码；不要在错误路径静默返回空报告。
- 兼容层用于保留旧接口，例如 `core/sources.py` 与 `core/store.py`；修改底层实现时不要随意删除旧函数名或返回结构。

### 8.2 目录职责

| 路径 | 职责 |
| --- | --- |
| `desk.py` | CLI 入口与参数解析 |
| `common/` | HTTP 重试/熔断/限速/预算与编码处理 |
| `data/` | 数据源适配与网关、规范化、质量评分、SQLite schema/迁移/仓储 |
| `core/` | 指标、因子、市场状态、装配与规则引擎、选股、事件、账本校准、新闻客户端、跨资产 |
| `backtest/` | 策略协议、组合与执行、费用、绩效、样本外验证、回测报告 |
| `render/` | Pillow 图表与 docx 渲染 |
| `ai/` | 可选 AI 辅助、证据校验、离线分析与 provider |
| `web/` | 本地研究台服务、路由与静态资源 |
| `automation/` | 自动化配置、调度、状态库、通知、执行器与回测队列 |
| `scripts/` | 预热与板块快照等辅助脚本 |
| `tests/` | 八套既有测试、统一入口与四层测试 |
| `docs/` | 架构、数据字典、验证方法、专题与开发文档 |
| `.github/workflows/` | CI 定义 |

### 8.3 生成物与版本库边界

以下内容属于本地运行时数据，不应提交：`config.json`、`data/*.db` 及其 WAL/SHM/journal 文件、`reports/`、`logs/`、`backups/`，以及 macOS 的 `.DS_Store`。`config.example.json` 必须保留，它是默认配置与测试夹具。`VERSION`、`CHANGELOG.md`、依赖文件、文档与测试属于版本管理内容。

数据库 schema 由 `PRAGMA user_version` 管理（当前为 v3）。涉及表结构或字段语义的变更必须提供迁移或兼容读取策略，并同步数据字典与测试；不要要求用户删除本地数据库作为唯一升级手段。

## 9. 扩展指南

### 9.1 新增模块

1. 明确职责和边界：放入现有分层中最接近的目录，不要跨层复制公式或建立新的循环依赖。
2. 设计稳定的数据契约，尤其是返回给 facts、Web JSON、自动化或报告调用的结构；字段使用统一名称与单位，缺失值显式表达。
3. 为纯逻辑提供可离线单测，为依赖数据层/报告/回测的链路补集成或回归测试。
4. 在入口处接线（`desk.py` 子命令、`web/service.py`、`automation/tasks.py` 等），并补充参数校验和错误信息。
5. 更新相应 `docs/` 文档、`docs/testing.md` 与 `CHANGELOG.md`；不新增依赖。

### 9.2 新增数据源

1. 在 `data/providers/` 下新增适配模块，或在现有适配器内增加抓取函数；请求必须复用 `common/http.py`。
2. 将原始响应转换为项目内部统一字段（日期、开高低收、成交量/额、复权口径、单位），并处理空值、异常与格式错误。
3. 在 `data/providers/gateway.py` 的来源链中注册；竞品源失败时应可回退到下一源，并保留来源、尝试次数与状态（`ok`/`ok_fallback`/`empty`/`failed`/`format_error`）。
4. 遵守“缺失不当 0”的约定；无替代源的数据缺失要在报告与 facts 中显式暴露。
5. 用离线夹具或 mock 测试适配器与网关回退，不把真实接口作为测试依赖；更新数据源说明与 `docs/DATA_DICTIONARY.md` 中的字段约定。

### 9.3 新增策略

策略需实现 `backtest/strategy.py` 的协议：

```python
class Strategy:
    name = "strategy"
    params = {}

    def on_bar(self, history):
        # 只使用截至当前 K 线（含当前收盘）的历史
        # 返回 0~1 的目标仓位权重；None 表示无信号/不调仓
        ...
```

- 策略不得读取未来数据；引擎将 T 日收盘信号解释为 T+1 开盘调仓。
- 参数在构造函数中校验（例如 `slow > fast`），并通过 `describe()` 暴露名称与参数。
- 在 `strategy_from_name()` 中注册别名，并同步 `desk.py backtest` 的 `choices`；若需进入自动化回测队列，还要更新 `automation/backtest_jobs.py` 的白名单与参数校验。
- 若 Web 回测需要展示新策略，同步 `web/service.py` 校验与前端选项。
- 补充策略单元测试、交易约束/无未来函数回归测试、回测报告测试，并更新 `docs/BACKTEST_GUIDE.md`、`docs/STRATEGY_VALIDATION.md` 与 `CHANGELOG.md`。

### 9.4 新增测试

- 纯函数与边界：优先放 `tests/unit/`；跨数据层与报告链路放 `tests/integration/`；已修复缺陷放 `tests/regression/`；回测指标/清洗/费用放 `tests/backtest/`。
- 文件名使用 `test_*.py`；使用标准库 `unittest`，确保 `run_all.py` 可发现。
- 测试必须离线，使用临时 SQLite 或内存连接、替身/mock 网关与临时目录；不要调用真实行情、系统定时器、外部通知或 AI 服务。
- 不得依赖开发者根 `config.json`；需要配置时使用 `config.example.json` 或显式 `STOCK_CONFIG`。
- 修复 bug 时先加防回归用例；涉及旧八套测试时保持既有输出协议与历史断言，不要只在测试中修改期望值掩盖生产问题。
- 运行目标层用例与 `python3 tests/run_all.py`；更新 `docs/testing.md` 的覆盖说明（避免写入易过时的固定总数）。

### 9.5 新增文档

- 用户操作与开发指引放 `docs/`，专题文档沿用 `docs/quant-*.md` 命名；文件名、标题与链接需与 README 索引一致。
- 文档以一级标题 `# ...` 开头；说明适用范围、真实命令、边界、已知限制与测试覆盖。不要写未验证的收益、性能或“全部通过”承诺。
- 文档中引用的命令、参数、配置键、环境变量必须能在当前代码中找到依据；代码、CI 与测试是最终事实来源。
- 同步更新 `README.md` 的文档列表、`docs/testing.md`（若测试覆盖变化）与 `CHANGELOG.md`。版本变化时还需同步 `VERSION`、README 版本口径与相关校验测试。
- 当前 `tests/unit/test_docs.py` 会检查必选文档是否存在、是否有最低内容量、README 是否包含九个必备章节和文档索引，以及 `VERSION` 与更新日志版本是否一致；新增或移动必选文档时需相应调整测试与索引。

### 9.6 新增配置键

- 在 `config.example.json` 中提供安全默认值，并让加载逻辑对旧配置合并/补齐默认值。
- 在 `data/database.py` 或对应配置加载器解析，避免绕过 `cfg_path()`；注意 `core.compose` 的导入时读取语义。
- 更新配置说明、`docs/DATA_DICTIONARY.md`、测试与 `CHANGELOG.md`。敏感信息不要放入配置文件，继续使用环境变量。

## 10. 调试与日志

### 10.1 信息渠道

- 项目没有统一配置标准库 `logging`；CLI 主要通过 stdout/stderr 与退出码反馈结果。
- 自动化运行记录写入独立状态库 `data/automation.db`，每次运行的详细日志追加到 `logs/automation/`；`desk.py automate history` 查看运行历史，`desk.py automate outbox` 查看本地通知发件箱。
- Web 服务为前台进程，终端输出启动与错误信息；不记录用户数据到额外日志。
- 测试使用 verbose 模式定位失败：`python3 -m unittest discover ... -v`；运行 `tests/run_all.py` 会展示每套测试的通过情况。

### 10.2 常用排查命令

```bash
# 查看命令与子命令帮助
python3 desk.py --help
python3 desk.py automate --help

# 原始数据探测：检查行情/资金流/板块接口与解析
python3 desk.py probe --target etf:159801

# 查看结构化 facts 与错误/数据质量字段
python3 desk.py facts --target stock:600519 --depth deep --pretty

# 查看某次自动化为空的原因（先预览，再查看运行历史/日志）
python3 desk.py automate tick --dry-run --now "2026-12-16 16:30"
python3 desk.py automate history
ls logs/automation/

# 分阶段定位测试失败
python3 -m unittest discover -s tests/unit -t . -v
python3 tests/run_all.py
```

- 数据源失败时，facts 的 errors/data_quality 与报告「数据质量与来源」会显式列出；不要只看是否生成了报告。
- `archive` 失败时退出码为 2；`probe` 对无效目标/运行期异常退出 2。脚本调用应记录 stderr 与退出码。
- 回测联网刷新失败会尝试本地缓存并给出警告；离线复现请用 `--no-fetch`。
- 外部 AI 失败、非法 JSON 或证据校验不通过会降级；如需排查，可保留输入的 facts/新闻 JSON 与 `--json-out` 输出。
- 修改 `config.json` 后重启 CLI；Web 的自选/持仓写入与根配置路径见第 4.3 节。测试中不要依赖真实根配置。

### 10.3 数据与日志安全

- 不要将个人持仓、账户、密钥或完整原始终端日志提交到仓库或贴到问题单。
- `reports/`、`logs/`、`data/` 均被忽略，但其中的持仓分析、AI 输入与报告可能含敏感信息，分享前请脱敏。
- 不要把 `STOCK_AI_API_KEY` 写进测试、配置或命令行历史；清理 shell 记录时使用不落盘的方式。

## 11. 安全、合规与已知限制

### 11.1 安全与合规边界

- **非投资建议**：工具输出仅供学习研究；规则、因子、AI、回测与自动化结果不构成投资建议或未来收益承诺。
- **数据来源**：行情/资金/公告来自东方财富、腾讯、新浪公开网页接口（非官方 API），可能限流、失效、口径变化或延迟；请遵守数据提供方条款、控制频率，不用于商业分发或大规模抓取。
- **本地 Web**：仅本机回环监听，无登录/权限、无 TLS；禁止反向代理暴露公网。静态文件白名单与报告下载路径校验是本地安全措施，不是多用户隔离。
- **自动化**：默认关闭，不自动安装系统定时器；通知只写本地发件箱（仅 `dry_run`），无交易接口或下单能力。开启前人工确认配置与定时器模板。
- **AI**：默认离线；只有显式 `--provider env` 与 `STOCK_AI_*` 才访问外部服务。输出必须通过证据回查并人工复核，不能证明输入证据真实、完整或无误导。
- **外部脚本**：`news.cli` 以及外部日报等脚本以本机用户权限运行，使用前需评估来源与内容；仓库不提供其实现。
- **配置与密钥**：`config.json`、`data/`、`reports/`、`logs/` 不进入版本库；AI 密钥只放在环境变量中。

### 11.2 当前已知限制（开发视角）

- **配置隔离不完整**：见第 4.3 节；`newsclient`、Web 与 `calibrate --apply` 仍固定使用根 `config.json`。
- **数据源依赖**：部分能力仅东财可提供；全市场快照归档约需 10 分钟，盘中快照成交额按已交易分钟折算全天口径；板块成分与资金流没有全量替代源。
- **自动化日期近似**：交易日按周一至周五近似，不识别法定节假日；通知模式仅 `dry_run`，不会主动外发。
- **AI 外部路径未在真实模型上验收**：默认离线路径与安全壳有测试替身覆盖，不代表特定模型质量；离线分类/摘要是规则与正则启发式。
- **测试覆盖局限**：无覆盖率门槛、无 lint/类型检查；不覆盖真实行情网络、浏览器交互、真实 AI 服务、通知发送与系统定时器。3.10/3.11 只由 CI 确认，本地验证为 3.12。
- **依赖未锁定**：`requirements.txt` 使用版本下限，无锁文件或哈希；上游兼容性变化可能影响构建。
- **无 git 元数据的工作副本**：部分交付副本不包含 `.git`，无法在该副本内完成提交、打标签或检查提交历史；发布操作需在正式 Git 仓库执行。
- **回测是日线近似**：涨跌停按开盘价判断、停牌以缺 bar/成交量为 0 近似；不模拟盘中开板、排队、盘口深度、冲击成本、融资融券/做空等，未逐事件还原分红送转与制度变化。
- **规则与校准样本有限**：规则为确定性阈值，`calibrate` 只来自本工具账本样本，低样本不自动应用；目前规则级校准未覆盖所有目标。
- **Web 与报告边界**：Web 单用户无鉴权；股票搜索只覆盖配置/本地缓存/内置指数；图表能力有限；字体缺失时中文图表可能显示方块；报告生成依赖网络或本地缓存。

完整的使用侧限制、风险提示与文档索引见根目录 `README.md`、`docs/testing.md` 与各阶段专题文档。

## 12. 相关文档

- `README.md`：产品功能、快速开始、CLI 参考、配置方式与已知限制。
- `CHANGELOG.md`：v2.0.0 更新日志。
- `docs/ARCHITECTURE.md`：系统分层、模块职责、数据流与扩展边界。
- `docs/DATA_DICTIONARY.md`：数据库表/字段、配置键与文件输出约定。
- `docs/BACKTEST_GUIDE.md`：回测命令/API、交易假设、费用、指标与报告解读。
- `docs/STRATEGY_VALIDATION.md`：样本外切分、Walk-forward、参数校准与策略验证。
- `docs/testing.md`：测试体系、覆盖范围、CI 与阶段 9 修复记录。
- `docs/quant-methods.md`、`docs/quant-backtest.md`、`docs/quant-calibration.md`、`docs/quant-ai.md`、`docs/quant-web.md`、`docs/quant-automation.md`：各能力专题。
- `docs/PROJECT_AUDIT.md`：阶段 1 源码审计与问题清单。
- `docs/v2.0-冻结方案.md` / `.pdf`：v2.0 范围与冻结约定。
- `tests/`：测试实现与统一入口；`.github/workflows/ci.yml`：CI 定义。

本文档本身由阶段 10 新增；发布或升级版本时，请同步检查第 4.3 节与第 9.5 节中的配置隔离、文档校验要求是否仍然成立。
