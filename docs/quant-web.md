# 阶段 7：本地可视化研究台

日期：2026-12-16

本模块是 v2.0 的本地 Web 研究界面，用统一的核心分析链路展示市场、个股、指标、因子、市场状态、自选/持仓、回测和历史报告。它不替代 CLI；页面不重新实现任何指标、因子、规则评分或回测公式。

## 1. 设计选型

任务书建议“优先使用 Streamlit 和 Plotly”，同时项目约束要求“无必要不增加依赖”。本项目原有依赖仅 `python-docx` 与 `Pillow`，属于离线优先的纯 Python 工具；引入 Streamlit/Plotly 会增加大型依赖、前端构建链和启动方式变化，也不利于 CI 离线运行。因此阶段 7 采用：

- Python 标准库 `http.server.ThreadingHTTPServer` 提供仅监听本机的 JSON API 与静态文件服务；
- 原生 HTML/CSS/JavaScript 单页界面，浏览器 Canvas 绘图；
- 分析统一调用阶段 1–6 的 `core.compose.collect`、`core.indicators`、`factors`/`regime` 既有输出、`backtest` 引擎；
- 不新增依赖、不运行 Node、不引入数据库服务。

默认访问方式：

```bash
python3 desk.py web --port 8765
# 浏览器打开 http://127.0.0.1:8765/
```

也可直接运行 `python3 -m web.server --host 127.0.0.1 --port 8765`。`--host` 只接受 `127.0.0.1` / `localhost`，其他地址会启动失败；端口范围 `0~65535`（`0` 由系统分配，主要用于测试）。

## 2. 模块结构

| 文件 | 作用 |
| --- | --- |
| `web/service.py` | `WebService`：统一分析、搜索、自选/持仓配置读写、回测参数校验、报告列表/预览/路径校验 |
| `web/server.py` | 标准库线程 HTTP 服务、路由、静态资源白名单、CSP/安全头、JSON 请求体限制 |
| `web/static/index.html` | 10 个视图、表单与静态 DOM |
| `web/static/style.css` | 响应式界面样式 |
| `web/static/app.js` | 前端路由、API 调用、表格/卡片渲染、Canvas K 线与收益/回撤曲线 |
| `desk.py` | 新增 `web` 子命令；原有 CLI 命令不变 |
| `tests/test_web.py` | 12 条离线服务/路由/配置/回测接口测试 |

## 3. 统一分析链

分析请求的调用路径固定为：

```text
浏览器 → /api/*（web/server.py）
       → WebService（web/service.py）
       → compose.collect / core.indicators / backtest.engine
       → 既有数据层缓存与核心算法
```

具体约束：

1. `/api/analysis` 直接调用 `compose.resolve_target()` 和 `compose.collect()`；页面拿到的是与 `desk.py facts` 同源的 `facts`，不在前端或服务层重算规则、因子或市场状态。
2. `/api/indicators` 调用 `core.indicators` 的 `sma`、`rsi`、`macd`、`boll`；JSON 中同时返回 MA5/MA20/MA60、RSI14、MACD DIF/DEA/HIST、BOLL 上中下轨和对应 K 线。前端只负责把 `null` 画成断线。
3. `/api/backtest` 调用阶段 4 的 `load_bars`、`run_backtest`、`evaluate_time_series`、`evaluate_walk_forward` 与 `build_backtest_docx`；参数校验和 walk-forward 选参规则沿用阶段 4。
4. 页面不调用 `desk.py run`，不新增规则评分、账本登记、结算、校准或买卖指令。
5. 页面不调用 AI / 新闻外部工具，不读取 `STOCK_AI_*` 环境变量。

**重要边界**：`WebService.analysis()` 使用 `compose.collect()`。`compose` 所在的数据链会按阶段 2 的既有策略读取或刷新本地行情缓存，因此 Web 请求可能触发 `data/market.db` 中行情缓存的正常更新（例如 `fetch_kline`）。Web 层没有新增行情库写入逻辑；它不写 `ledger`、不改变规则权重，也不执行 `run` 的账本/报告流程。若要求严格离线，应先确认数据缓存足够，或只在专用只读副本上运行；本阶段不改变数据层契约。

## 4. 10 个视图

| 视图 | 内容与数据来源 | 关键交互 |
| --- | --- | --- |
| 市场总览 | 宽基指数行情/指标、市场温度、五维因子、市场状态、数据质量；`/api/overview` | 刷新；点击指数进入分析或指标图 |
| 股票搜索 | `config.json` 自选、本地 `quote`/`snapshot`/`kline` 缓存中出现过的名称、内置指数；支持 6 位代码直达 | 搜索结果直接进入分析/指标/回测 |
| 个股分析 | `facts` 的结论 7 要素、规则依据、目标行情、五因子、市场状态、数据质量；`/api/analysis` | 支持 `etf` / `stock` / `idx` / `market` / `portfolio` |
| 技术指标图 | 由 `/api/indicators` 返回的 MA、RSI、MACD、BOLL 序列与 K 线 | Canvas 绘制价格/成交量/RSI/MACD 子图；缺失断线 |
| 多因子评分 | `facts["factors"]`：五因子贡献、Z 值、权重、相关性与覆盖率 | 可查看各因子方向与缺失原因 |
| 市场环境 | `facts["regime"]`：趋势/震荡/高波动/数据不足、规则与证据 | 展示 MA20/MA60、ADX14、±DI、HV20、ATR% |
| 自选股 | `config.json` 的 `watchlist` | 添加/移除并保存配置；不写行情库 |
| 持仓分析 | `config.json` 的 `portfolio`；组合页逐只持仓调用 `/api/analysis`（即统一的 `compose.collect`），不另造组合评分 | 添加/移除 ETF 成本价与股数；成本价必须大于 0 |
| 策略回测 | `/api/backtest` 返回收益曲线、回撤、交易、指标、基准与验证结果 | 固定参数或 walk-forward；可选保存 docx 报告 |
| 历史报告 | `reports/` 下 docx / pdf / md / json / csv / txt / png | 列表、服务端文本预览、下载 |

## 5. JSON API

响应统一为 `{"ok": true, "data": ...}` 或 `{"ok": false, "error": "..."}`。GET 用查询参数，POST 必须使用 `Content-Type: application/json` 且请求体不超过 1,000,000 字节。

### 5.1 GET

| 路径 | 参数 | 数据 |
| --- | --- | --- |
| `/api/health` | 无 | 版本、阶段、配置来源、报告数 |
| `/api/overview` | `depth=quick\|standard\|deep` | 市场/指数/因子/状态/数据质量摘要 |
| `/api/search` | `q` | 本地候选项（最多 24 条）和 6 位代码直达结果 |
| `/api/analysis` | `target`、`depth`、`horizon` | 原始 `facts`（同 `desk.py facts`） |
| `/api/indicators` | `target`、`depth` | MA/RSI/MACD/BOLL 序列、K 线、摘要与 errors |
| `/api/watchlist` | 无 | 配置自选股及来源 |
| `/api/portfolio` | 无 | 配置持仓及来源 |
| `/api/reports` | 无 | `reports/` 文件列表 |
| `/api/reports/preview` | `name` | 文本预览（最多 8000 字符；PDF 不抽取文本） |
| `/api/reports/download` | `name` | 文件下载（扩展名白名单 + 目录边界校验） |

### 5.2 POST

| 路径 | JSON 字段 | 说明 |
| --- | --- | --- |
| `/api/watchlist` | `action=add\|remove`、`typ=etf\|stock\|idx`、`code`、可选 `name`、`theme` | 只写 `config.json`，原子替换并同步 `compose.CFG` |
| `/api/portfolio` | `action=add\|remove`、`code`、`cost`、`shares`、可选 `name` | 仅 ETF；代码 6 位；`cost > 0`、`shares >= 1` |
| `/api/backtest` | 见下 | 校验后调用阶段 4 引擎；可返回指标、曲线和验证结果 |

回测请求主要字段：

```text
target               etf:510300 或 stock:600519
strategy             ma_cross | buy_hold
fast, slow           MA 参数（slow > fast）
n                    读取最后 N 根 K 线，默认 500，范围 30~5000
initial_cash         默认 100000，最小 100
slippage_bps         默认 5，范围 0~500
benchmark            默认 idx:sh000300；""/null/"none" 表示无基准
validation           none | time_series | walk_forward
train_ratio, val_ratio, train_size, test_size, validation_size, step_size, expanding, metric
optimize             true 时仅允许 ma_cross + walk_forward，且必须提供有效网格
fast_grid, slow_grid  例如 "3,5,10" / "20,40,60"；仅训练+验证折选参
start, end           YYYY-MM-DD，可空
save_report          true 时在 reports/ 写入 docx
name                 标的显示名，可空
```

参数错误、网格为空、slow ≤ fast、optimize 与 validation 不匹配等返回 HTTP 400；不会静默改成默认策略。

## 6. 写入与安全边界

### 6.1 配置写入

自选/持仓只修改实际配置（优先 `config.json`，不存在时使用 `config.example.json` 作为读取来源并在首次编辑时生成 `config.json`）。写入采用进程内锁 + 临时文件 + `os.replace` 原子替换；成功后把新配置同步到 `core.compose.CFG`，使后续分析立即生效。配置写入有类型/代码格式/数值范围校验，不修改数据层或规则权重。

### 6.2 HTTP 服务

- 只允许绑定 `127.0.0.1` / `localhost`；测试可通过 `port=0` 使用临时端口。
- 静态文件仅白名单：`/`、`/index.html`、`/static/style.css`、`/static/app.js`。
- 响应带 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、CSP；JSON 设置 `Cache-Control: no-store`。
- 报告下载对 `name` 做文件名归一化、扩展名白名单、`resolve()` 后的目录边界校验，拒绝路径穿越和隐藏文件。
- 服务不提供登录、权限、TLS、CSRF 防护；定位是单用户本机研究工具，不应暴露到公网或反向代理后供多人使用。

## 7. 前端实现

- 10 个视图用 `/api/*` 懒加载，市场总览和自选/持仓/报告在切换时刷新。
- 技术指标图使用浏览器 Canvas 绘制 K 线、MA、成交量、RSI 和 MACD；不引入图表库。
- 因子图展示 `score`、五因子 Z 值/权重、缺失原因、相关性和覆盖率；缺失值显示为“缺失/—”，不补 0。
- 回测结果展示总收益、年化、最大回撤、夏普、交易次数、胜率、平均盈亏、盈亏比、换手、基准收益与超额；收益曲线同时在图上叠加基准。
- 参数/数据不足时显示服务返回的错误或空状态，不伪造曲线或交易记录。

## 8. 测试

`tests/test_web.py` 共 12 条离线用例：

1. `test_health_search_local_and_direct`：健康检查、本地搜索、6 位代码直达、默认自选；
2. `test_watchlist_add_remove_writes_only_config`：添加/移除、去重、只写配置、非法代码拒绝；
3. `test_portfolio_add_remove_and_validation`：持仓增删、成本/股数校验、配置落盘；
4. `test_analysis_calls_compose_only`：analysis 传入 `compose.collect` 的参数与只读边界；
5. `test_indicator_series_uses_core_indicators`：指标序列来自 `core.indicators`、不支持的 target 拒绝；
6. `test_backtest_service_offline_and_validation`：回测接口的离线加载、参数校验与合成 walk-forward 选参；
7. `test_backtest_service_saves_docx_report`：保存回测报告；
8. `test_report_listing_preview_and_path_safety`：报告列表、预览和路径穿越拒绝；
9. `test_http_static_health_and_analysis_route`：HTTP GET/HEAD/静态资源/分析接口与安全头；
10. `test_http_post_config_error_and_report_safety`：POST 配置、400 错误、报告下载/路径安全；
11. `test_server_rejects_non_loopback_and_cli_entry`：loopback 限制、端口校验和 `desk.py web` 入口；
12. `test_create_app_is_lightweight_factory`：应用工厂轻量初始化。

此外，手工用真实浏览器（Chrome headless）验证了 10 个视图、回测提交、walk-forward 显示、自选/持仓添加与移除，并修复了初始资金/成本价表单的 step 校验问题。完整回归为阶段 1–6 六套 129 条 + Web 12 条 = 141 条。

## 9. 已知限制

1. **本地单用户工具**：无登录/权限/多租户、无 TLS、无 CSRF 防护；仅适合本机使用。
2. **分析链可能刷新缓存**：`compose.collect()` 复用阶段 2 的自动取数策略；`quick` 不等价于绝对离线，也不承诺零数据库写入。Web 页面自身不执行 `run`/ledger/校准。
3. **股票搜索范围有限**：不是全市场实时搜索；只查 `config.json`、本地 quote/snapshot/kline 缓存和内置指数，6 位代码可直达分析。
4. **图表能力有限**：Canvas 仅提供 MA/RSI/MACD；不提供拖拽缩放、十字光标、分时、多周期叠加；PDF 报告不抽取正文预览。
5. **回测仍受阶段 4 限制**：单标的、日线、只做多；前复权非 point-in-time；涨跌停/停牌为日线近似；参数网格与 walk-forward 只在训练/验证折选参；小样本、交易成本和流动性限制仍在。
6. **报告预览**：docx 提取纯文本前 8000 字符，PDF 只提示下载；大表格/图片内容不完整。
7. **浏览器兼容性**：目标是现代 Chromium/Safari/Firefox；没有端到端自动化测试（Web 测试以服务层/HTTP 层为主），界面视觉回归需人工验收。
