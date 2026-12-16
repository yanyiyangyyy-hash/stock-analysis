# common · HTTP 公共层

投研分析台的网络请求内核（重试 / 路径级熔断 / 限速 / 编码链 / 体积上限 / 网络时间预算）。
`core/webutil.py` 的东财接口封装即基于本层；仓库内所有联网请求都经由它。

## 文件

| 文件 | 功能 |
| --- | --- |
| `__init__.py` | 包标记 |
| `http.py` | HTTP 内核 + 东财接口封装 |

## API

```python
from common import http

# 基础请求（返回 bytes；with_headers=True 返回 (bytes, headers)）
http.request(url, params=None, *, timeout=12, headers=None, retries=2,
             max_bytes=2_000_000, pace_ms=200, with_headers=False)

# 文本 / JSON（编码链 utf-8 → gbk → latin-1，encoding 指定时直接解码）
http.get_text(url, params=None, *, encoding=None, timeout=12, headers=None,
              retries=2, max_bytes=2_000_000, pace_ms=200)
http.get_json(url, params=None, *, timeout=12, headers=None, retries=2, ...)

# 东财封装（镜像主机轮换 + 连接级失败快速换主机 + 指数退避）
http.em_get_json(url, params=None, tries=7, referer=None, sleep=1.0, host_pool=None)
http.em_get_text(url, params=None, tries=7, referer=None, sleep=1.0, encoding="utf-8")

# 网络时间预算（超时后所有请求立即抛 BudgetError，用于兜底提速）
with http.budget(30.0):
    ...

# 诊断
http.breaker_state()   # 各 (主机,路径) 熔断状态
```

## 行为语义

- **重试**：连接级失败与 5xx 重试（默认 2 次），指数退避 `min(4, 0.8×2^n)` + 抖动；4xx 直接抛错不重试。
- **熔断**：按 `(主机, 路径)` 维度，连续 2 次连接级失败熔断 60 秒，期间直接抛
  `ConnError`（快速降级，不空等）。进程内有效。
- **限速**：同主机最小请求间隔 `pace_ms`（默认 200ms）。
- **异常族**：`NetError`（基类）→ `ConnError`（连接/超时）、`HTTPStatusError`（4xx/5xx，
  带 `.status`）、`TooLargeError`、`BudgetError`、`JSONError`。均继承 `RuntimeError`，
  调用方现有 `except Exception/RuntimeError` 逻辑无需改动。
- **东财镜像**：`em_get_json/em_get_text` 保留原投研分析台语义——主域失败按
  `host_pool` 轮换编号子域（如 `1.push2his...`），连接级失败快速换主机，否则指数退避。

## 维护

- 新增联网功能统一走本层；不要用裸 `urllib`。
- 修改退避/熔断参数后请跑 `python3 tests/run_all.py`（统一离线测试入口，不访问网络）。
