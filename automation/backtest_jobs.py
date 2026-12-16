# -*- coding: utf-8 -*-
"""阶段8 回测任务管理：参数校验、入队去重、队列执行、日志与结果记录。

仅通过本地子进程调用 desk.py backtest，不联网提交、不涉及交易。
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from .config import ROOT, safe_name

DEFAULTS = {
    "target": "",
    "strategy": "ma_cross",
    "name": "",
    "fast": 5,
    "slow": 20,
    "n": 500,
    "start": None,
    "end": None,
    "initial_cash": 100000.0,
    "slippage_bps": 5.0,
    "no_fetch": False,
    "benchmark": "idx:sh000300",
    "no_benchmark": False,
    "validation": "none",
    "train_ratio": 0.6,
    "val_ratio": 0.2,
    "train_size": 120,
    "test_size": 20,
    "validation_size": 20,
    "step_size": None,
    "expanding": False,
    "optimize": False,
    "fast_grid": "3,5,10",
    "slow_grid": "20,40,60",
    "metric": "sharpe",
}
ALLOWED = set(DEFAULTS)


def _bool(value, name):
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off"):
            return False
    raise ValueError(f"参数 {name} 需要布尔值，收到 {value!r}")


def _int(value, name, minimum=1):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"参数 {name} 需要整数")
    try:
        out = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {name} 需要整数，收到 {value!r}") from exc
    if out < minimum:
        raise ValueError(f"参数 {name} 必须 >= {minimum}")
    return out


def _float(value, name):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"参数 {name} 需要数值")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {name} 需要数值，收到 {value!r}") from exc


def _date(value, name):
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"参数 {name} 需要 YYYY-MM-DD，收到 {value!r}") from exc
    if len(text) != 10:
        raise ValueError(f"参数 {name} 需要 YYYY-MM-DD，收到 {value!r}")
    return text


def _grid(value, name):
    nums = []
    for part in str(value or "").split(","):
        part = part.strip()
        if not part:
            continue
        nums.append(str(_int(part, name)))
    if not nums:
        raise ValueError(f"参数 {name} 不能为空")
    return ",".join(nums)


def normalize_params(params):
    """校验并补全回测参数；未知键直接拒绝，避免拼写错误被静默忽略。"""
    if not isinstance(params, dict):
        raise ValueError("回测参数需要 JSON 对象")
    unknown = sorted(set(params) - ALLOWED)
    if unknown:
        raise ValueError(f"未知回测参数: {', '.join(unknown)}")
    out = dict(DEFAULTS)
    out.update(params)
    target = str(out.get("target") or "").strip()
    if not target:
        raise ValueError("回测参数缺少 target")
    if ":" in target:
        typ, code = target.split(":", 1)
        typ, code = typ.strip().lower(), code.strip()
    else:
        code = target
        typ = "etf" if code.startswith("5") else "stock"
    if typ not in ("etf", "stock") or not code:
        raise ValueError(f"target 非法: {target!r}（示例 etf:510300 / stock:600519）")
    out["target"] = f"{typ}:{code}"
    out["strategy"] = str(out.get("strategy") or "ma_cross").strip().lower()
    if out["strategy"] not in ("ma_cross", "buy_hold"):
        raise ValueError(f"strategy 非法: {out['strategy']!r}")
    out["name"] = str(out.get("name") or "")
    out["fast"] = _int(out.get("fast", 5), "fast")
    out["slow"] = _int(out.get("slow", 20), "slow")
    if out["strategy"] == "ma_cross" and out["slow"] <= out["fast"]:
        raise ValueError("slow 必须大于 fast")
    out["n"] = _int(out.get("n", 500), "n")
    out["start"] = _date(out.get("start"), "start")
    out["end"] = _date(out.get("end"), "end")
    if out["start"] and out["end"] and out["start"] > out["end"]:
        raise ValueError("start 不能晚于 end")
    out["initial_cash"] = _float(out.get("initial_cash", 100000.0), "initial_cash")
    if out["initial_cash"] <= 0:
        raise ValueError("initial_cash 必须 > 0")
    out["slippage_bps"] = _float(out.get("slippage_bps", 5.0), "slippage_bps")
    if out["slippage_bps"] < 0:
        raise ValueError("slippage_bps 不能为负")
    out["no_fetch"] = _bool(out.get("no_fetch"), "no_fetch")
    out["benchmark"] = str(out.get("benchmark") or "idx:sh000300")
    out["no_benchmark"] = _bool(out.get("no_benchmark"), "no_benchmark")
    out["validation"] = str(out.get("validation") or "none").strip().lower()
    if out["validation"] not in ("none", "time_series", "walk_forward"):
        raise ValueError(f"validation 非法: {out['validation']!r}")
    out["train_ratio"] = _float(out.get("train_ratio", 0.6), "train_ratio")
    out["val_ratio"] = _float(out.get("val_ratio", 0.2), "val_ratio")
    if not (0 < out["train_ratio"] < 1) or not (0 < out["val_ratio"] < 1):
        raise ValueError("train_ratio / val_ratio 必须在 (0,1) 内")
    out["train_size"] = _int(out.get("train_size", 120), "train_size")
    out["test_size"] = _int(out.get("test_size", 20), "test_size")
    out["validation_size"] = _int(out.get("validation_size", 20), "validation_size")
    if out.get("step_size") not in (None, ""):
        out["step_size"] = _int(out["step_size"], "step_size")
    else:
        out["step_size"] = None
    out["expanding"] = _bool(out.get("expanding"), "expanding")
    out["optimize"] = _bool(out.get("optimize"), "optimize")
    if out["optimize"] and (out["strategy"] != "ma_cross"
                            or out["validation"] != "walk_forward"):
        raise ValueError("optimize 需要 strategy=ma_cross 且 validation=walk_forward")
    out["fast_grid"] = _grid(out.get("fast_grid"), "fast_grid")
    out["slow_grid"] = _grid(out.get("slow_grid"), "slow_grid")
    out["metric"] = str(out.get("metric") or "sharpe").strip()
    if not out["metric"]:
        raise ValueError("metric 不能为空")
    return out


def fingerprint(params):
    normalized = normalize_params(params)
    text = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_argv(params, out_dir):
    """构造 desk.py backtest 子进程参数（始终 --json --out）。"""
    p = normalize_params(params)
    out = Path(out_dir)
    argv = [sys.executable, str(Path(ROOT) / "desk.py"), "backtest",
            "--target", p["target"], "--strategy", p["strategy"],
            "--fast", str(p["fast"]), "--slow", str(p["slow"]), "--n", str(p["n"]),
            "--initial-cash", str(p["initial_cash"]),
            "--slippage-bps", str(p["slippage_bps"]),
            "--benchmark", p["benchmark"], "--validation", p["validation"],
            "--train-ratio", str(p["train_ratio"]), "--val-ratio", str(p["val_ratio"]),
            "--train-size", str(p["train_size"]), "--test-size", str(p["test_size"]),
            "--validation-size", str(p["validation_size"]),
            "--fast-grid", p["fast_grid"], "--slow-grid", p["slow_grid"],
            "--metric", p["metric"], "--out", str(out), "--json"]
    if p["name"]:
        argv += ["--name", p["name"]]
    if p["start"]:
        argv += ["--start", p["start"]]
    if p["end"]:
        argv += ["--end", p["end"]]
    if p["step_size"] is not None:
        argv += ["--step-size", str(p["step_size"])]
    if p["no_fetch"]:
        argv.append("--no-fetch")
    if p["no_benchmark"]:
        argv.append("--no-benchmark")
    if p["expanding"]:
        argv.append("--expanding")
    if p["optimize"]:
        argv.append("--optimize")
    return argv


def run_subprocess(argv, cwd, timeout):
    """执行子进程并捕获输出（不抛 CalledProcessError）。"""
    proc = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                          timeout=timeout, check=False)
    return {"returncode": proc.returncode, "stdout": proc.stdout or "",
            "stderr": proc.stderr or ""}


def parse_output(stdout):
    """从 backtest 输出中解析 --json 摘要；无 JSON 时回退解析报告路径。"""
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].lstrip().startswith("{"):
            try:
                obj = json.loads("\n".join(lines[i:]))
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    for line in reversed(lines):
        m = re.search(r"回测报告[:：]\s*(.+)$", line)
        if m:
            return {"report": m.group(1).strip()}
    return None


def submit(ctx, params, force=False):
    """提交回测任务（同参数 pending/running 默认去重）。"""
    normalized = normalize_params(params)
    fp = fingerprint(normalized)
    job, inserted = ctx.store.submit_job(fp, normalized,
                                         time.strftime("%Y-%m-%d %H:%M:%S"),
                                         force=bool(force))
    return {"job": job, "inserted": inserted, "fingerprint": fp}


def _append_log(log_path, text):
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(text)
        if not text.endswith("\n"):
            fh.write("\n")


def run_claimed(ctx, job, runner=None, timeout=None):
    """执行已领取（running）的回测任务，写日志并落结果。"""
    job_id = int(job["id"])
    try:
        params = normalize_params(job.get("params") or {})
    except Exception as exc:  # noqa: BLE001
        err = f"回测参数无法解析: {type(exc).__name__}: {exc}"
        ctx.store.finish_job(job_id, "failed", time.strftime("%Y-%m-%d %H:%M:%S"),
                             error=err)
        return {"job_id": job_id, "status": "failed", "error": err}
    out_dir = ctx.out_dir / "backtests" / f"job-{job_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    argv = build_argv(params, out_dir)
    log_path = ctx.log_dir / f"backtest-job-{job_id}.log"
    auto = ctx.automation_config()
    if timeout is None:
        timeout = float(auto.get("backtest_timeout_seconds", 1800))
    header = (f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] job #{job_id}\n"
              f"$ {' '.join(argv)}\n")
    started = time.time()
    try:
        result = (runner or run_subprocess)(argv, str(ctx.root), timeout)
        rc = int(result.get("returncode", -1))
        stdout = result.get("stdout") or ""
        stderr = result.get("stderr") or ""
    except Exception as exc:  # noqa: BLE001  含超时
        err = f"{type(exc).__name__}: {exc}"
        _append_log(log_path, header + f"[ERROR] {err}\n")
        ctx.store.finish_job(job_id, "failed", time.strftime("%Y-%m-%d %H:%M:%S"),
                             exit_code=-1, error=err[:2000], log_path=str(log_path))
        return {"job_id": job_id, "status": "failed", "exit_code": -1,
                "error": err, "log_path": str(log_path),
                "duration_ms": int((time.time() - started) * 1000)}
    body = header + (stdout or "")
    if stderr.strip():
        body += "\n[stderr]\n" + stderr + "\n"
    body += f"\n[exit] {rc} duration_ms={int((time.time() - started) * 1000)}\n"
    _append_log(log_path, body)
    finished = time.strftime("%Y-%m-%d %H:%M:%S")
    duration_ms = int((time.time() - started) * 1000)
    if rc != 0:
        err = (stderr.strip() or stdout.strip() or f"exit code {rc}")[-2000:]
        ctx.store.finish_job(job_id, "failed", finished, exit_code=rc,
                             error=err, log_path=str(log_path))
        return {"job_id": job_id, "status": "failed", "exit_code": rc,
                "error": err, "log_path": str(log_path), "duration_ms": duration_ms}
    parsed = parse_output(stdout)
    ctx.store.finish_job(job_id, "success", finished, exit_code=rc,
                         result=parsed, log_path=str(log_path))
    report = parsed.get("report") if isinstance(parsed, dict) else None
    return {"job_id": job_id, "status": "success", "exit_code": rc,
            "result": parsed, "report": report, "log_path": str(log_path),
            "duration_ms": duration_ms}


def run_job(ctx, job_id, runner=None):
    """领取并执行指定回测任务；非 pending 不重复执行。"""
    job, reason = ctx.store.claim_job(job_id, time.strftime("%Y-%m-%d %H:%M:%S"))
    if reason != "claimed":
        return {"job_id": int(job_id), "status": "skipped", "reason": reason,
                "job": job}
    return run_claimed(ctx, job, runner=runner)


def run_pending(ctx, limit=1, runner=None):
    """按入队顺序执行最多 limit 个 pending 回测任务。"""
    results = []
    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError):
        limit = 0
    for _ in range(limit):
        job = ctx.store.claim_next_pending_job(time.strftime("%Y-%m-%d %H:%M:%S"))
        if not job:
            break
        results.append(run_claimed(ctx, job, runner=runner))
    return results


def cancel(ctx, job_id):
    job, changed = ctx.store.cancel_job(job_id, time.strftime("%Y-%m-%d %H:%M:%S"))
    return {"job": job, "cancelled": changed}


def list_jobs(ctx, limit=100):
    return ctx.store.list_jobs(limit=limit)


def get_job(ctx, job_id):
    return ctx.store.get_job(job_id)
