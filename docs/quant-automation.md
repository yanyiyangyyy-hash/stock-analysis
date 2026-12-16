# 阶段 8：自动化与监控

阶段 8 在既有数据层、分析链、回测引擎与 Web 研究台之上，增加一套**本地可控、默认关闭**的定时任务与监控能力。
它只做数据维护、分析结果落盘、健康检查、异常入箱、报告生成与回测队列管理，**不包含任何真实交易动作**，
也不在未经用户确认的情况下安装 crontab/launchd 或发送外部通知。

## 1. 设计边界

- 总开关 `automation.enabled` 默认 `false`；`tasks.*.enabled` 默认全部 `false`。`tick` 在总开关关闭时只返回禁用状态。
- 状态库独立为 `data/automation.db`（SQLite，WAL），不改动原有 `data/market.db` 表结构。
- 通知只写本地发件箱 `outbox`，渠道固定为 `dry_run`；配置为其他模式时显式报错，不会静默外发。
- 系统级定时器只提供模板与手工安装说明（`desk.py automate cron-template`），程序不会执行 `crontab`、`launchctl` 或写 LaunchAgents。
- 回测任务通过本地子进程调用既有 `desk.py backtest`，不联网提交任务、不下单。
- 所有任务均由 CLI 显式触发或由人工确认后的系统定时器调用；不会自动进入后续阶段或自动交易。

## 2. 模块结构

```
automation/
├── config.py          # 默认配置、深度合并、路径解析、安全文件名
├── schedule.py        # 时间解析、到期判断、幂等运行键、cron/launchd 模板
├── store.py           # 独立状态库：runs / locks / outbox / backtest_jobs
├── notify.py          # 本地通知发件箱（dry_run）
├── runner.py          # 执行器：领取、失败重试、日志、重复执行保护、tick
├── tasks.py           # 六类内置任务
└── backtest_jobs.py   # 回测参数校验、入队去重、队列执行、结果记录
```

## 3. 六类内置任务

| 任务 | 作用 | 默认调度 | 失败处理 |
| --- | --- | --- | --- |
| `market_update` | 收盘后强制刷新指数与自选股 K 线（可选全市场快照） | 周一至周五 16:10 | 任一目标失败即失败；记录每个目标状态 |
| `watchlist_analysis` | 对自选股调用 `compose.collect` 装配 facts，落盘 JSON 与 `index.json` | 周一至周五 16:30 | 单目标失败写入失败 JSON；存在失败则任务报错 |
| `data_health` | 网关探针（K 线/盘口/快照/资金流）+ 本地缓存新鲜度检查 | 每 60 分钟 | 关键项失败写本地通知并任务报错 |
| `anomaly_alert` | 扫描近期质量报告、抓取失败日志与陈旧 K 线 → 本地发件箱 | 周一至周五 16:45 | 正常完成扫描；按记录去重，不重复入箱 |
| `report_generation` | 读取自选股分析索引生成 docx 与 Markdown 日报 | 周一至周五 17:00 | 全部失败报错；部分失败仍产出可用报告并携带摘要报错 |
| `backtest_dispatch` | 执行回测队列中最多 `limit` 个 pending 任务 | 每 30 分钟 | 单个回测任务结果记录在队列中，不抛出中断 |

注意事项：

- `watchlist_analysis` 调用既有分析链，按 `depth` 可能会访问公开行情接口；任务默认关闭，不会在启动时联网。
- `report_generation` 优先读取当前 `run_key` 的分析目录，不存在时回退到最新一次分析索引。
- `anomaly_alert` 只做本地通知入箱，不调用邮件/IM/Webhook。
- 交易日判断按周一至周五近似，不识别法定节假日；数据缺失由任务显式报错或陈旧检查兜底。

## 4. 失败重试、日志与重复执行保护

- **运行键 run_key**：`at` 类任务使用日期（`YYYY-MM-DD`）；`interval` 类任务使用时间桶（`interval-<桶号>`）；手动任务默认 `manual-YYYYMMDD-HHMMSS`，可用 `--run-key` 指定。
- **去重**：`runs` 表以 `(task, run_key)` 为主键。同一运行键成功后再次执行返回 `duplicate`；失败耗尽后返回 `exhausted`，需显式 `--retry-failed` 才重跑；`--force` 可强制重跑。
- **互斥锁**：`locks` 表按任务加锁，带 owner 与过期时间；活动锁不会被 `--force` 抢占；进程崩溃后过期锁可被重新领取。
- **重试**：默认重试 2 次（总尝试 3 次），退避 30 秒；每次失败写日志与 traceback，最终状态和摘要写入状态库。
- **日志**：`logs/automation/<task>-<日期>.log` 追加写入，逐行 flush；回测子进程日志为 `logs/automation/backtest-job-<id>.log`。
- **演练**：`--dry-run` 只返回计划，不写状态库、不写日志、不执行任务。

## 5. 回测任务管理

`desk.py automate backtest` 提供本地回测队列：

- `submit`：校验并补全参数，规范化后计算 SHA-256 指纹；同一指纹存在 pending/running 任务时默认去重，`--force` 方可重复入队。
- `list`：按 ID 倒序列出队列与结果。
- `run`：领取 pending 任务并通过子进程调用既有 `desk.py backtest --json`，记录退出码、日志、结果摘要与报告路径；非 pending 任务不会重复执行。
- `cancel`：仅 pending 任务可取消。

支持参数与 `desk.py backtest` 保持一致，包括 `target`、`strategy`、`fast/slow`、`n`、`start/end`、`initial-cash`、`slippage-bps`、`no-fetch`、`benchmark/no-benchmark`、`validation`、切分比例/窗口、网格与 `optimize`、`metric`。未知参数直接拒绝，避免拼写错误被静默忽略。

## 6. CLI

```bash
# 查看任务与开关（默认全部关闭）
python3 desk.py automate list

# 预览到期任务（不执行、不写库）
python3 desk.py automate tick --dry-run --now "2026-12-16 16:30"

# 执行单个任务（失败重试、日志、防重）
python3 desk.py automate run market_update --run-key 2026-12-16
python3 desk.py automate run data_health --json

# 历史与本地通知发件箱
python3 desk.py automate history --limit 20
python3 desk.py automate outbox --limit 50

# 打印定时器模板（不会自动安装，需人工确认后复制）
python3 desk.py automate cron-template --platform cron

# 回测任务队列
python3 desk.py automate backtest submit --target etf:510300 --n 500
python3 desk.py automate backtest list
python3 desk.py automate backtest run --limit 1
python3 desk.py automate backtest cancel --id 1
```

公共参数（`run/tick/list/history/outbox/cron-template/backtest *`）：
`--config`、`--state`、`--log-dir`、`--out-dir`，可覆盖默认配置路径与产物路径。

## 7. 配置示例

`config.example.json` 已包含完整默认块，关键字段：

```json
{
  "automation": {
    "enabled": false,
    "state_db": "data/automation.db",
    "log_dir": "logs/automation",
    "out_dir": "reports/automation",
    "retries": 2,
    "retry_backoff_seconds": 30,
    "lock_ttl_seconds": 7200,
    "backtest_timeout_seconds": 1800,
    "notify": {"enabled": true, "mode": "dry_run", "lookback_hours": 24},
    "tasks": {
      "market_update": {"enabled": false, "at": "16:10", "days": "mon-fri"},
      "watchlist_analysis": {"enabled": false, "at": "16:30", "days": "mon-fri"},
      "data_health": {"enabled": false, "interval_minutes": 60},
      "anomaly_alert": {"enabled": false, "at": "16:45", "days": "mon-fri"},
      "report_generation": {"enabled": false, "at": "17:00", "days": "mon-fri"},
      "backtest_dispatch": {"enabled": false, "interval_minutes": 30, "limit": 1}
    }
  }
}
```

旧 `config.json` 没有 `automation` 字段时，加载会自动补齐全部默认值（全部关闭），不修改磁盘文件。

## 8. 定时器安装策略（需人工确认）

阶段 8 **不会自动安装**系统级定时器。需要启用时，先手工确认配置并设置 `automation.enabled=true` 与所需任务的 `enabled=true`，再执行：

```bash
python3 desk.py automate cron-template --platform all
```

将输出中的 crontab 行粘贴到 `crontab -e`，或将 launchd plist 放到 `~/Library/LaunchAgents/` 后自行加载。
模板中的 tick 每 5 分钟检查一次，各任务按自身 `at` 或 `interval_minutes` 判断是否到期，重复执行由状态库保护。

## 9. 测试

`tests/test_automation.py` 共 17 条离线用例，全部不联网、不发送真实通知、不安装定时器：

- 配置默认关闭与合并、安全文件名；
- 调度到期判断、幂等运行键、cron/launchd 模板文本；
- 状态库防重/互斥锁/过期锁/失败耗尽/通知去重/回测队列；
- 执行器失败重试、日志、`--dry-run`、`--force`、`--retry-failed` 与 `tick` 开关；
- 六类任务在 mock 网关/数据/文件系统下的成功与失败路径；
- 回测参数校验、指纹、子进程 argv、输出解析、队列执行/失败/取消；
- CLI 的 `automate list/tick/run/cron-template` 本地入口。

阶段 9 完成后，阶段 1–8 八套既有测试合计 158 条继续全部通过；加上阶段 9 分层测试 32 条，统一入口 `tests/run_all.py` 合计 190 条，分层与隔离说明见 `docs/testing.md`。

## 10. 已知限制

- 交易日只按周一至周五近似，无法识别法定节假日；节假日运行时任务可能因无新数据而失败或迟迟不更新。
- `watchlist_analysis` 依赖既有 `compose.collect`，其访问公开行情接口的行为与主程序一致；离线演练请使用本地缓存或 mock。
- `report_generation` 依赖已有自选股分析索引；没有分析结果时会显式失败。
- `data_health` 的新鲜度检查目前以 `idx:sh000001` 的 K 线最大日期为基准，非交易日会按业务期望日期回退到前一工作日。
- 本地通知发件箱不会主动推送；真实外部通知未在阶段 8 启用，配置为非 `dry_run` 模式会报错。
- 回测队列为单进程顺序执行，不提供分布式并发或资源配额；依赖既有回测 CLI 与本地数据缓存。
- 不包含任何真实交易接口与下单逻辑。
