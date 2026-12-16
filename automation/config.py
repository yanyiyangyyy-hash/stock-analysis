# -*- coding: utf-8 -*-
"""阶段8 自动化配置：默认值 + 与 config.json 深度合并。

旧配置（没有 automation 字段）在加载时自动补齐默认值，全部任务默认关闭。
"""
from copy import deepcopy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_PROBES = [
    {"name": "上证指数日线", "kind": "kline", "typ": "idx", "code": "sh000001",
     "n": 5, "critical": True},
    {"name": "沪深300ETF日线", "kind": "kline", "typ": "etf", "code": "510300",
     "n": 5, "critical": False},
    {"name": "沪深300ETF盘口", "kind": "quote", "typ": "etf", "code": "510300",
     "tries": 2, "critical": False},
]

DEFAULT_AUTOMATION = {
    "enabled": False,                 # 总开关：false 时 tick 不执行任何任务
    "state_db": "data/automation.db",  # 独立状态库，不改动 data/market.db 结构
    "log_dir": "logs/automation",
    "out_dir": "reports/automation",
    "retries": 2,                     # 每次执行最多重试次数（总尝试 1+retries）
    "retry_backoff_seconds": 30,
    "lock_ttl_seconds": 7200,         # 进程崩溃后的锁过期时间
    "backtest_timeout_seconds": 1800,
    "notify": {
        "enabled": True,
        "mode": "dry_run",            # 仅支持 dry_run（本地发件箱演练）
        "lookback_hours": 24,
    },
    "tasks": {
        "market_update": {
            "enabled": False,
            "at": "16:10",
            "days": "mon-fri",
            "trading_day_only": True,
            "n": 120,
            "index_codes": ["sh000001", "sh000300"],
            "include_snapshot": False,
        },
        "watchlist_analysis": {
            "enabled": False,
            "at": "16:30",
            "days": "mon-fri",
            "trading_day_only": True,
            "depth": "quick",
            "horizon": 5,
            "budget": 30.0,
        },
        "data_health": {
            "enabled": False,
            "interval_minutes": 60,
            "probes": DEFAULT_PROBES,
            "check_freshness": True,
            "notify_on_failure": True,
        },
        "anomaly_alert": {
            "enabled": False,
            "at": "16:45",
            "days": "mon-fri",
            "trading_day_only": True,
            "min_grade": "C",
            "stale_days": 1,
            "lookback_hours": 24,
        },
        "report_generation": {
            "enabled": False,
            "at": "17:00",
            "days": "mon-fri",
            "trading_day_only": True,
        },
        "backtest_dispatch": {
            "enabled": False,
            "interval_minutes": 30,
            "limit": 1,
        },
    },
}


def _merge(base, override):
    """递归合并：override 中未出现的键沿用 base 默认值。"""
    if isinstance(base, dict) and isinstance(override, dict):
        out = deepcopy(base)
        for key, value in override.items():
            if key in out:
                out[key] = _merge(out[key], value)
            else:
                out[key] = deepcopy(value)
        return out
    return deepcopy(override)


def merge_automation(raw):
    """把任意（可能缺省的）automation 配置与默认值合并。"""
    merged = _merge(DEFAULT_AUTOMATION, raw or {})
    # 自定义 probes 列表整体覆盖默认列表，避免默认探针被合并进来
    tasks = (raw or {}).get("tasks") if isinstance(raw, dict) else None
    if isinstance(tasks, dict):
        for name, tcfg in tasks.items():
            if isinstance(tcfg, dict) and "probes" in tcfg:
                merged["tasks"][name]["probes"] = deepcopy(tcfg["probes"])
    return merged


def load_config(path=None):
    """读取项目配置并补齐 automation 默认值；不修改磁盘文件。"""
    from core import store
    p = Path(path) if path else Path(store.cfg_path())
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("配置文件顶层应为 JSON 对象")
    raw["automation"] = merge_automation(raw.get("automation"))
    return raw


def resolve_path(value, default, root=None):
    """配置/命令行路径解析：相对路径默认相对项目根目录。"""
    root = Path(root) if root else ROOT
    p = Path(value if value else default)
    return p if p.is_absolute() else root / p


def safe_name(value, limit=80):
    """把 run_key / 目标名转成安全的文件名片段。"""
    import re
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("._-")
    return (text or "run")[:limit]
