# -*- coding: utf-8 -*-
"""阶段8 任务执行器：失败重试、日志记录、重复执行保护。

执行模型：
- claim：独立 SQLite 中原子领取（任务、run_key），活动锁互斥；
- 同一 run_key 成功后默认不再执行（force=True 才可重跑）；
- 同一 run_key 失败耗尽后 tick 不再自动重跑，手动 retry_failed=True 才重跑；
- 每次尝试失败按配置退避重试，全过程写入日志文件；
- dry_run 只打印计划，不写状态库与日志。
"""
from dataclasses import dataclass
import os
import socket
import time
import traceback
import uuid
from pathlib import Path

from core import store as core_store

from .config import ROOT, load_config, resolve_path
from .schedule import parse_now, schedule_info
from .store import AutomationStore


class RunLog:
    """追加式运行日志（UTF-8，逐行 flush）。"""

    def __init__(self, path, task, run_key):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")
        self._prefix = f"{task}:{run_key}"

    def _write(self, level, msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{level}] [{self._prefix}] {msg}\n"
        self._fh.write(line)
        self._fh.flush()

    def info(self, msg):
        self._write("INFO", msg)

    def warning(self, msg):
        self._write("WARN", msg)

    def error(self, msg):
        self._write("ERROR", msg)

    def close(self):
        try:
            self._fh.close()
        except Exception:  # noqa: BLE001
            pass


@dataclass
class AutomationContext:
    config: dict
    config_path: Path
    root: Path
    store: AutomationStore
    log_dir: Path
    out_dir: Path

    def task_config(self, name):
        auto = self.config.get("automation") or {}
        return ((auto.get("tasks") or {}).get(name)) or {}

    def automation_config(self):
        return self.config.get("automation") or {}


def build_context(config_path=None, state_path=None, log_dir=None, out_dir=None):
    cfg_path = Path(config_path) if config_path else Path(core_store.cfg_path())
    config = load_config(cfg_path)
    auto = config.get("automation") or {}
    root = Path(ROOT)
    state = resolve_path(state_path, auto.get("state_db", "data/automation.db"), root=root)
    logs = resolve_path(log_dir, auto.get("log_dir", "logs/automation"), root=root)
    reports = resolve_path(out_dir, auto.get("out_dir", "reports/automation"), root=root)
    return AutomationContext(config=config, config_path=cfg_path, root=root,
                             store=AutomationStore(state), log_dir=logs, out_dir=reports)


from .tasks import TASKS  # noqa: E402  任务注册表（放末尾避免循环导入）


def run_task(ctx, task_name, run_key=None, *, force=False, retry_failed=False,
             dry_run=False, sleeper=time.sleep, now=None, owner=None):
    """执行单个任务；返回结果 dict（含 status/attempts/summary/error/log_path）。"""
    if task_name not in TASKS:
        raise ValueError(f"未知任务: {task_name}（可用: {', '.join(TASKS)}）")
    spec = TASKS[task_name]
    now_dt = parse_now(now)
    if not run_key:
        run_key = f"manual-{now_dt.strftime('%Y%m%d-%H%M%S')}"
    auto = ctx.automation_config()
    task_cfg = ctx.task_config(task_name)
    retries = task_cfg.get("retries", auto.get("retries", 2))
    try:
        retries = max(0, int(retries))
    except (TypeError, ValueError):
        retries = 0
    try:
        backoff = max(0.0, float(task_cfg.get("retry_backoff_seconds",
                                              auto.get("retry_backoff_seconds", 30))))
    except (TypeError, ValueError):
        backoff = 0.0
    lock_ttl = float(auto.get("lock_ttl_seconds", 7200))
    total_attempts = 1 + retries
    log_path = ctx.log_dir / f"{task_name}-{now_dt.date().isoformat()}.log"
    base = {"task": task_name, "run_key": run_key, "log_path": str(log_path)}

    if dry_run:
        return {**base, "status": "dry_run", "attempts": 0,
                "would_attempts": total_attempts,
                "summary": None, "error": None,
                "message": f"演练：将最多尝试 {total_attempts} 次，不写状态库"}

    owner = owner or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    status, row = ctx.store.claim(
        task_name, run_key, time.time(), owner, total_attempts, lock_ttl,
        force=force, retry_failed=retry_failed)
    if status != "claimed":
        run = row if "lock" not in (row or {}) else {}
        message = {
            "locked": "任务正在被其他执行器持有活动锁",
            "duplicate": "该运行键已成功执行，跳过（如需重跑请加 --force）",
            "exhausted": "该运行键上次失败已耗尽重试，跳过（如需重跑请加 --retry-failed）",
        }.get(status, status)
        return {**base, "status": status, "attempts": (run or {}).get("attempts", 0),
                "summary": (run or {}).get("summary"), "error": (run or {}).get("error"),
                "message": message}

    log = RunLog(log_path, task_name, run_key)
    log.info(f"开始执行（owner={owner}, 最多尝试 {total_attempts} 次）")
    started = time.time()
    summary = None
    errors = []
    attempts = 0
    success = False
    try:
        for idx in range(1, total_attempts + 1):
            attempts = idx
            log.info(f"尝试 {idx}/{total_attempts}")
            try:
                summary = spec.handler(ctx, task_cfg, log, run_key, now_dt)
                success = True
                log.info(f"第 {idx} 次尝试成功")
                break
            except Exception as exc:  # noqa: BLE001  留待重试
                partial = getattr(exc, "summary", None)
                if partial is not None:
                    summary = partial
                msg = f"{type(exc).__name__}: {exc}"
                errors.append(msg)
                log.error(f"尝试 {idx} 失败: {msg}")
                # traceback 只写日志文件，避免污染结构化返回
                for line in traceback.format_exc().rstrip().splitlines():
                    log.error(line)
                if idx < total_attempts:
                    log.warning(f"{backoff:g} 秒后重试")
                    if backoff > 0:
                        try:
                            sleeper(backoff)
                        except Exception as sleep_exc:  # noqa: BLE001
                            log.error(f"重试等待被中断: {type(sleep_exc).__name__}: {sleep_exc}")
                            break
        duration_ms = int((time.time() - started) * 1000)
        final_status = "success" if success else "failed"
        error_text = None if success else (errors[-1] if errors else "未知错误")
        if success:
            log.info("执行成功")
        else:
            log.error(f"执行失败（共尝试 {attempts} 次）")
        ctx.store.finish(task_name, run_key, owner, final_status, attempts,
                         time.strftime("%Y-%m-%d %H:%M:%S"),
                         duration_ms=duration_ms, summary=summary,
                         error=error_text, log_path=str(log_path))
        return {**base, "status": final_status, "attempts": attempts,
                "summary": summary, "error": error_text,
                "duration_ms": duration_ms}
    finally:
        log.close()


def tick(ctx, now=None, dry_run=False, sleeper=time.sleep, force=False):
    """检查所有任务是否到期并执行；默认不执行（master enabled=false）。"""
    now_dt = parse_now(now)
    auto = ctx.automation_config()
    master = bool(auto.get("enabled", False))
    rows = []
    failed = False
    for name, spec in TASKS.items():
        tcfg = ctx.task_config(name)
        info = schedule_info(tcfg, now_dt)
        item = {"task": name, "description": spec.description,
                "enabled": bool(tcfg.get("enabled", False)),
                "schedule": info["schedule"], "run_key": info["run_key"],
                "due": info["due"], "reason": info["reason"], "status": "skipped"}
        if dry_run:
            if not item["enabled"]:
                item["status"] = "disabled"
            elif not info["due"]:
                item["status"] = info["reason"]
            else:
                item["status"] = "would_run"
        elif not master:
            item["status"] = "disabled_master"
        elif not item["enabled"]:
            item["status"] = "disabled"
        elif not info["due"]:
            item["status"] = info["reason"]
        else:
            result = run_task(ctx, name, run_key=info["run_key"], force=force,
                              sleeper=sleeper, now=now_dt)
            item["status"] = result.get("status")
            item["attempts"] = result.get("attempts")
            item["summary"] = result.get("summary")
            item["error"] = result.get("error")
            item["log_path"] = result.get("log_path")
            if result.get("status") == "failed":
                failed = True
        rows.append(item)
    if not master and not dry_run:
        overall = "disabled"
    elif dry_run:
        overall = "dry_run"
    elif failed:
        overall = "partial_failure"
    else:
        overall = "ok"
    return {"status": overall, "master_enabled": master,
            "now": now_dt.strftime("%Y-%m-%d %H:%M:%S"), "tasks": rows}


def list_tasks(ctx, now=None):
    """列出任务配置、到期状态与最近一次执行记录。"""
    now_dt = parse_now(now)
    out = []
    for name, spec in TASKS.items():
        tcfg = ctx.task_config(name)
        info = schedule_info(tcfg, now_dt)
        out.append({
            "task": name, "description": spec.description,
            "enabled": bool(tcfg.get("enabled", False)),
            "schedule": info["schedule"], "due": info["due"],
            "run_key": info["run_key"], "reason": info["reason"],
            "last_run": ctx.store.last_run(name),
            "lock": ctx.store.lock_active(name, time.time()),
        })
    return {"master_enabled": bool(ctx.automation_config().get("enabled", False)),
            "now": now_dt.strftime("%Y-%m-%d %H:%M:%S"), "tasks": out}
