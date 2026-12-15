# 投研分析台 · Stock Analysis

> 按需触发的 A 股 ETF / 个股 / 大盘 / 板块 / 主题短线研报生成器（默认视界 5 个交易日）。
> On-demand A-share research desk: multi-source public market data → SQLite → deterministic rule engine → Word/PDF report. Rule-based, no backtested return claims, **not investment advice**.

数据来自东方财富 / 腾讯 / 新浪公开行情接口，本地 SQLite 落库；规则引擎给出「倾向 / 成立条件 / 反证风险」，不构成投资建议。纯 Python 脚本，无服务、无前端、无第三方数据库，依赖仅 `python-docx` 与 `Pillow`。

## 功能

- **八类目标**：`etf:159801`（ETF）、`stock:600584`（个股）、`idx:sh000001`（指数）、`market`（大盘）、`sector:网络安全`（行业/概念板块）、`theme:量子科技`（主题，多板块覆盖）、`portfolio`（持仓透视）、`compare:etf:159801`（同类对比）
- **三档深度**：`quick`（只用本地库，约 5 秒）/ `standard`（+实时盘口/资金/公告，约 15-75 秒）/ `deep`（+涨跌停池/相似形态/历史统计，约 2-4 分钟）
- **提速与预算**：网络装配并行化（涨跌停池∥外围指数、目标行情 3 路、五大宽基 5 线程、主题板块去重后 4 线程）；盘口 60 秒缓存；公共网络层路径级熔断 + 镜像主机轮换 + 指数退避（`common/http.py`）；`run`/`facts` 支持 `--budget 秒`（默认 quick=15 / standard=30 / deep=45），预算耗尽即快速降级。实测 market deep 冷启动 100.6s→23.1s
- **报告内容**：结论卡（结论+评分 / 成立条件 / 反证风险 / 口径=截止·基准·来源）→ 市场温度（情绪评分仪表+涨跌分布，盘中成交额折算全天口径）→ 指数全景/市场结构（大盘）→ 目标行情与技术（盘口、MA/RSI/MACD/BOLL/KDJ、K线图）→ 板块全景+成分股结构（板块/主题）→ 主题板块相对强弱 → 资金流 → 最新公告 → 事件时间线（事件库匹配+主题事后表现）→ 同类对比 → 外围市场（大盘）→ 历史相似形态统计（deep）→ 持仓透视（portfolio）→ 口径脚注 → 免责
- **选股器**（`screen`）：板块内按 预算/板块权限/一手金额/流动性 过滤，8 因子动量打分（今日、5日、20日、RSI14、换手、PE、市值、主力净流入），成本口径=一手 100 股 + 佣金（万2.5 最低5元）+ 过户费，可出 JSON/CSV/选股报告 docx
- **事件层**（`event`）：登记/查询事件（幂等），报告自动匹配近 90 天相关事件并回测主题板块事后 5 日表现
- **新闻与舆情（可选外部工具）**：`run`/`facts` 可调用一个实现 `newsfeed/1` JSON 契约的外部新闻 CLI（`config.json` 的 `news` 节点）；报告呈现「新闻与舆情」小节 ≤8 条；`--news FILE|-` 手动注入覆盖自动调用，`--no-news` 关闭，`quick` 深度不调用；外部工具缺失/失败/无结果一律降级（灰字说明），绝不中断、绝不进入规则评分。**默认关闭**（`config.example.json` 中 `news.enabled=false`）
- **事件联动**（`event from-news`）：把新闻输出（`newsfeed/1` JSON）的指定条目登记进事件库，复用事件幂等（同 ts+title 去重）
- **规则校准**（`calibrate`）：用已结算账本回测每条规则的真实命中率，贝叶斯收缩（prior=0.5, n0=8，低样本标注），输出建议权重写入 `config.json` `rule_weights`
- **跨资产对照**（`cross`）：金/银、金/BTC 比率与 20 日相关性、美元指数、美债 10Y（东财不可用时显式降级）
- **口径与校验**（`core/quality.py`）：所有 facts 带 asof/source/basis 标记；K 线价格/成交额单位校验；盘中成交额折算全天口径通用
- **账本复盘**：每次 run 自动登记判断（倾向+条件+规则明细+参考价+结算日），`review` 到期结算，供 `calibrate` 回测；**账本仅保存在本地 SQLite，不随仓库分发**
- **数据落库**：K线/每日全市场快照/盘口/板块日线/板块成分/概念标签/事件/选股记录 存 SQLite（`data/market.db`，首次运行自动建库）

## 示例产出

下面是 2026-12-15 用本工具生成的 159582（半导体 ETF 博时）标准深度研报首页，命令：

```bash
python3 desk.py run --target etf:159582 --depth standard --horizon 5
```

![示例研报首页](docs/sample-159582.png)

> 示例仅展示报告格式，数据为生成时点的公开行情，不构成投资建议。

## 快速开始

```bash
# 1. 依赖：Python 3.10+（开发环境 3.12），仅两个第三方库
pip install -r requirements.txt

# 2. 生成本地配置（仓库不含个人配置；首次启动前复制）
cp config.example.json config.json
# 按需修改 config.json 的 watchlist / portfolio / theme_board_map

# 3. 首次使用先归档全市场快照（约 10 分钟，需联网；之后每日收盘后跑一次即可）
python3 desk.py archive

# 4. 生成研报（docx 输出到 reports/）
python3 desk.py run --target etf:159801 --depth standard --horizon 5 [--budget 30]
python3 desk.py run --target market --depth deep
python3 desk.py run --target sector:网络安全 --depth deep
python3 desk.py run --target theme:量子科技 --depth deep

# 5. 结构化数据（供外部工具接入，v2 统一契约）
python3 desk.py facts --target sector:网络安全 --depth standard --pretty

# 6. 选股器（预算 2000、主板权限、前 8 名）
python3 desk.py screen --sector 网络安全 --budget 2000 --boards main --topn 8 --csv out.csv

# 7. 事件库
python3 desk.py event add --ts "2026-12-03 09:00" --title "AI 密码学事件" --themes "网络安全,量子科技" --polarity 1
python3 desk.py event list --date 2026-12-03
python3 desk.py event from-news --file news.json --index 0 --themes "网络安全" --polarity -1

# 8. 规则校准（样本积累后定期执行；--apply 写入 config.json）
python3 desk.py calibrate --apply

# 9. 跨资产对照 / 账本结算 / 数据探测
python3 desk.py cross --json
python3 desk.py review
python3 desk.py probe --target etf:159801

# 10. 新闻注入（默认关闭自动调用；可选覆盖）
python3 desk.py run --target stock:600584 --news /tmp/news.json   # 指定 newsfeed/1 文件（- 为 stdin）
python3 desk.py run --target stock:600584 --no-news               # 完全关闭

# 11. 回归测试（21 条纯逻辑用例，离线、无 pytest 亦可）
python3 tests/test_v2.py
```

PDF 交付：docx 生成后用 LibreOffice（`soffice --headless --convert-to pdf`）或 WPS 导出 PDF。

## CLI 参考

| 命令 | 作用 |
| --- | --- |
| `desk.py archive` | 全市场快照归档（首次运行 / 每日收盘后） |
| `desk.py run --target T --depth D [--horizon N] [--budget S] [--news F \| --no-news] [--out DIR]` | 生成研报 docx（默认 `reports/`） |
| `desk.py facts --target T --depth D [--pretty] [--out FILE]` | 输出结构化 facts JSON（同一采集装配链路） |
| `desk.py probe --target T` | 原始数据探测（排查数据源/字段） |
| `desk.py screen --sector S --budget B [--boards main,chinext,star,bse] [--topn N] [--json] [--csv FILE] [--report FILE.docx]` | 选股器 |
| `desk.py event add\|list\|from-news ...` | 事件库登记/查询/从新闻导入 |
| `desk.py calibrate [--apply]` | 账本回测规则命中率 |
| `desk.py review [--target T]` | 结算到期账本条目 |
| `desk.py cross [--pair ...] [--json]` | 跨资产对照 |

`--target` 取值：`etf:<code>`、`stock:<code>`、`idx:<sh000001>`、`market`、`sector:<名称>`、`theme:<名称>`、`portfolio`、`compare:<typ>:<code>`；`--depth` 取值 `quick|standard|deep`。

## 目录结构

```
.
├── desk.py                 # CLI 入口
├── config.example.json     # 配置模板（复制为 config.json 使用）
├── requirements.txt        # python-docx / Pillow
├── common/                 # 公共 HTTP 层（重试/熔断/限速/编码处理）
├── core/
│   ├── webutil.py          # 东财接口封装（镜像主机/重试）
│   ├── sources.py          # 数据源适配（行情/K线/资金/涨跌停/公告/板块/成分/外围/净值）
│   ├── store.py            # SQLite 存储层（迁移/缓存/元信息）
│   ├── data.py             # 落库/读库/账本
│   ├── indicators.py       # 技术指标（MA/RSI/MACD/BOLL/KDJ/ATR/趋势/相似窗口）
│   ├── analysis.py         # 市场温度/板块RS/历史统计
│   ├── compose.py          # 编排：facts 装配 + 规则引擎 judge/judge_market/judge_sector
│   ├── screen.py           # 选股器
│   ├── events.py           # 事件层
│   ├── newsclient.py       # 可选外部新闻 CLI 客户端（newsfeed/1，失败降级）
│   ├── quality.py          # 口径标记/单位校验/成交额折算
│   ├── calibrate.py        # 规则回测与低样本收缩
│   └── cross.py            # 跨资产对照
├── render/
│   ├── charts.py           # Pillow 图表（K线/分布/仪表/条形/柱状/多序列折线）
│   └── docx_builder.py     # docx 渲染
├── scripts/                # 辅助脚本（预热/板块快照）
├── tests/test_v2.py        # 21 条离线回归测试
├── docs/                   # v2.0 冻结方案（md/pdf）
├── data/                   # 本地 SQLite（.gitignore；首次运行自动创建）
└── reports/                # 研报输出（.gitignore）
```

## 配置说明（`config.json`）

- `watchlist.etf` / `watchlist.stock`：观察池，元素为 `{code, name, theme}`；`theme` 用于新闻查询词与板块映射
- `watchlist.compare`：对比组，如 `{"etf:510300": ["510500"]}`
- `portfolio`：持仓列表 `[{code, name, cost, shares, note}]`（用于 `portfolio` 目标透视与账本复盘）
- `news`：外部新闻 CLI 配置（默认 `enabled=false`）；`cli` 为可执行脚本路径，需支持 `newsfeed/1` JSON 输出
- `theme_board_map`：主题名 → 东财板块代码列表（报告的主题板块相对强弱会使用）
- `rule_weights`：`calibrate --apply` 写入的规则权重，可手工调整
- `horizon_default` / `depth_default`：默认视界与深度

## 数据源与合规声明

- 行情/资金/公告数据来自东方财富、腾讯、新浪的**公开网页接口**（非官方 API），随时可能变更、限流或失效；工具内置降级与显式报错，但不保证实时性与准确性。
- 代码中出现的 token 为东财网页公开字段（非个人凭证）；仓库不包含任何个人账号、密钥、持仓或本地数据库。
- 本项目**仅供学习与研究使用，不构成任何投资建议**。据此操作，风险自负。
- 请遵守数据提供方的使用条款，控制请求频率，勿用于商业分发或大规模抓取。

## 测试与 CI

```bash
python3 tests/test_v2.py       # 21 条离线用例，无需联网
```

`.github/workflows/ci.yml` 在 Python 3.12 上安装依赖并运行上述离线测试（不访问行情接口）。测试不依赖联网；生成报告需要联网与本地数据归档。

## 已知限制

- 东财接口偶发限流（空响应/断连，可跌持续数十分钟）：行情/K线/板块/涨跌停池失败时自动降级腾讯接口；资金流无替代源，缺失时报告不渲染该节
- 连接级失败快速失败：同一主机连续 2 次失败即切换镜像主机并降级；东财存在「按路径封禁」：盘口与资金流被断开时其余接口仍正常
- 板块列表与成分依赖东财（`sector:`/`theme:`/`screen` 需等待恢复或先 `archive` 缓存板块数据）
- 全市场快照为盘中值：大盘报告成交额按已交易分钟折算全天口径（报告注明）；历史快照无法补
- 账本结算日为下一交易日；需当日跑 `review` 才会结算
- 规则引擎是确定性阈值规则，不替代基本面研究；`calibrate` 校准结果仅来自本工具自身账本样本（低样本时已标注并收缩）
- 图表中文显示依赖系统字体（自动探测 macOS/Windows/Linux 常见字体；缺失时退回 Pillow 默认字体，可能显示方块）

## 文档

- `docs/v2.0-冻结方案.md`（附 PDF）：v2.0 的设计口径、数据结构与冻结决策记录

## 许可

MIT License（见 [LICENSE](LICENSE)）。
