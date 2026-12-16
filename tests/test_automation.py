# -*- coding: utf-8 -*-
"""阶段8 / 自动化与监控离线测试（不联网、不发送通知、不安装系统定时器）。

运行：python3 tests/test_automation.py
覆盖：配置合并、调度与模板、状态库防重/锁/发件箱/回测队列、失败重试与日志、
六类任务（网关与外部调用全部 mock）、回测任务管理、CLI 入口。
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

import desk  # noqa: E402
from automation import backtest_jobs, config as auto_config, notify, runner, schedule  # noqa: E402
from automation import tasks  # noqa: E402
from automation.schedule import cron_template, parse_days, parse_now, schedule_info  # noqa: E402
from automation.store import AutomationStore  # noqa: E402
from automation.tasks import TaskError, watchlist_targets  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class _Log:
    def __init__(self):
        self.lines = []

    def info(self, msg):
        self.lines.append(("INFO", msg))

    def warning(self, msg):
        self.lines.append(("WARN", msg))

    def error(self, msg):
        self.lines.append(("ERROR", msg))


class _Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _KlineConn:
    """最小 fake market.db 连接：只响应 COUNT/MAX(date) 查询。"""

    def __init__(self, latest_by_symbol=None, count=3):
        self.latest = latest_by_symbol or {}
        self.count = count
        self.closed = False

    def execute(self, sql, params=()):
        if "COUNT(*)" in sql:
            return _Cursor((self.count,))
        if "MAX(date)" in sql:
            symbol = params[0] if params else "idx:sh000001"
            return _Cursor((self.latest.get(symbol),))
        return _Cursor((None,))

    def close(self):
        self.closed = True


def _tmp():
    return Path(tempfile.mkdtemp(prefix="automation-test-"))


def _ctx(tmp, mutate=None):
    cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    cfg["automation"]["retries"] = 0
    cfg["automation"]["retry_backoff_seconds"] = 0
    if mutate:
        mutate(cfg)
    path = tmp / "config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return runner.build_context(config_path=path, state_path=tmp / "automation.db",
                                log_dir=tmp / "logs", out_dir=tmp / "out")


# ---------------- 配置 / 调度 ----------------

def test_config_defaults_all_off_and_merge():
    cfg = auto_config.load_config(ROOT / "config.example.json")
    assert cfg["automation"]["enabled"] is False
    assert all(not t.get("enabled") for t in cfg["automation"]["tasks"].values())
    merged = auto_config.merge_automation({})
    assert merged["enabled"] is False
    assert set(merged["tasks"]) == set(tasks.TASKS)
    merged = auto_config.merge_automation(
        {"tasks": {"data_health": {"probes": [{"name": "p", "kind": "kline",
                                                "code": "sh000001"}]}}})
    assert len(merged["tasks"]["data_health"]["probes"]) == 1
    assert auto_config.safe_name("2026-12-16 16:30 / x") == "2026-12-16_16_30_x"
    assert auto_config.safe_name("") == "run"
    assert auto_config.safe_name("a" * 100, limit=10) == "a" * 10


def test_schedule_and_cron_templates():
    mon = datetime(2026, 12, 14, 16, 30)       # Monday
    info = schedule_info({"at": "16:30", "days": "mon-fri",
                          "trading_day_only": True}, mon)
    assert info["due"] is True and info["run_key"] == "2026-12-14"
    assert schedule_info({"at": "16:30", "days": "mon-fri"},
                         datetime(2026, 12, 14, 16, 29))["reason"] == "before_time"
    assert schedule_info({"at": "16:30", "days": "daily",
                          "trading_day_only": True},
                         datetime(2026, 12, 19, 16, 30))["reason"] == "not_trading_day"
    a = schedule_info({"interval_minutes": 60}, datetime(2026, 12, 14, 16, 0))
    b = schedule_info({"interval_minutes": 60}, datetime(2026, 12, 14, 16, 59))
    c = schedule_info({"interval_minutes": 60}, datetime(2026, 12, 14, 17, 0))
    assert a["due"] is True and a["run_key"] == b["run_key"]
    assert a["run_key"] != c["run_key"]
    assert parse_days("fri-mon") == {4, 5, 6, 0}
    assert parse_now("2026-12-14 16:30") == mon
    for bad in ("25:00", "abc"):
        try:
            schedule.parse_at(bad)
            raise AssertionError("parse_at 应拒绝非法时间")
        except ValueError:
            pass
    cron = cron_template("cron", "/tmp/stock")
    assert "desk.py automate tick" in cron and "crontab -e" in cron
    plist = cron_template("launchd", "/tmp/stock")
    assert "com.stock-analysis.automation.tick" in plist and "StartInterval" in plist
    both = cron_template("all", "/tmp/stock")
    assert "crontab 模板" in both and "launchd 模板" in both
    try:
        cron_template("windows", "/tmp/stock")
        raise AssertionError("未知 platform 应报错")
    except ValueError:
        pass


# ---------------- 状态库与执行器 ----------------

def test_store_run_locks_outbox_and_jobs():
    tmp = _tmp()
    s = AutomationStore(tmp / "automation.db")
    now = time.time()
    st, _row = s.claim("t", "k1", now, "o1", 3, 3600)
    assert st == "claimed"
    st, _row = s.claim("t", "k1", now + 1, "o2", 3, 3600)
    assert st == "locked"
    st, _row = s.claim("t", "k1", now + 2, "o2", 3, 3600, force=True)
    assert st == "locked"          # 活动锁不能被 force 抢占
    s.finish("t", "k1", "o1", "success", 1, "2026-12-16 16:00:00",
             summary={"a": 1}, log_path="x.log")
    st, row = s.claim("t", "k1", now + 3, "o2", 3, 3600)
    assert st == "duplicate" and row["summary"] == {"a": 1}
    st, _row = s.claim("t", "k1", now + 4, "o2", 3, 3600, force=True)
    assert st == "claimed"
    s.finish("t", "k1", "o2", "failed", 1, "2026-12-16 16:00:01", error="boom")
    st, _row = s.claim("t", "k1", now + 5, "o3", 3, 3600)
    assert st == "exhausted"
    st, _row = s.claim("t", "k1", now + 6, "o3", 3, 3600, retry_failed=True)
    assert st == "claimed"
    s.finish("t", "k1", "o3", "success", 1, "2026-12-16 16:00:02")
    # 过期锁可重领
    st, _ = s.claim("t2", "expired", now - 100, "o1", 1, 1)
    assert st == "claimed"
    st, _ = s.claim("t2", "expired2", now, "o2", 1, 3600)
    assert st == "claimed"
    assert any(r["task"] == "t" for r in s.recent_runs(limit=10))
    assert s.last_run("t")["status"] == "success"

    assert s.outbox_add("2026-12-16 16:00:00", "health", "error", "标题", "正文",
                        "dry_run", "dry_run", "d1", {"x": 1}) is True
    assert s.outbox_add("2026-12-16 16:00:00", "health", "error", "标题", "正文",
                        "dry_run", "dry_run", "d1", {"x": 1}) is False
    rows = s.outbox_list()
    assert len(rows) == 1 and rows[0]["payload"] == {"x": 1}

    job, inserted = s.submit_job("fp1", {"target": "etf:510300"}, "2026-12-16 16:00:00")
    assert inserted is True and job["status"] == "pending"
    job2, inserted2 = s.submit_job("fp1", {"target": "etf:510300"}, "2026-12-16 16:00:01")
    assert inserted2 is False and job2["id"] == job["id"]
    job3, inserted3 = s.submit_job("fp1", {"target": "etf:510300"}, "2026-12-16 16:00:02",
                                   force=True)
    assert inserted3 is True and job3["id"] != job["id"]
    claimed, reason = s.claim_job(job["id"], "2026-12-16 16:00:03")
    assert reason == "claimed" and claimed["status"] == "running"
    _job, reason = s.claim_job(job["id"], "2026-12-16 16:00:04")
    assert reason == "not_pending:running"
    s.finish_job(job["id"], "success", "2026-12-16 16:00:05",
                 exit_code=0, result={"report": "x"}, log_path="l.log")
    _job, reason = s.claim_job(job["id"], "2026-12-16 16:00:06")
    assert reason == "not_pending:success"
    _job, changed = s.cancel_job(job3["id"], "2026-12-16 16:00:07")
    assert changed is True
    _job, changed = s.cancel_job(job3["id"], "2026-12-16 16:00:08")
    assert changed is False


def test_runner_retry_log_duplicate_force_and_dry_run():
    tmp = _tmp()
    ctx = _ctx(tmp, mutate=lambda c: c["automation"].update(
        {"retries": 2, "retry_backoff_seconds": 0}))
    calls = []

    def handler(ctx_, cfg, log, run_key, now):
        calls.append(1)
        log.info(f"fake try {len(calls)}")
        if len(calls) < 3:
            raise RuntimeError(f"boom{len(calls)}")
        return {"ok": True}

    sleeps = []
    with mock.patch.dict(runner.TASKS, {"fake_retry": tasks.TaskSpec(
            "fake_retry", "测试重试", handler)}):
        res = runner.run_task(ctx, "fake_retry", run_key="k1",
                              now="2026-12-16 16:00:00", sleeper=sleeps.append)
        assert res["status"] == "success" and res["attempts"] == 3
        assert res["summary"] == {"ok": True}
        assert sleeps == []          # 退避为 0 时不调用 sleeper
        log_text = Path(res["log_path"]).read_text(encoding="utf-8")
        assert "尝试 3/3" in log_text and "RuntimeError: boom2" in log_text
        assert ctx.store.get_run("fake_retry", "k1")["status"] == "success"

        res = runner.run_task(ctx, "fake_retry", run_key="k1",
                              now="2026-12-16 16:00:01", sleeper=sleeps.append)
        assert res["status"] == "duplicate" and len(calls) == 3
        res = runner.run_task(ctx, "fake_retry", run_key="k1", force=True,
                              now="2026-12-16 16:00:02", sleeper=sleeps.append)
        assert res["status"] == "success" and res["attempts"] == 1 and len(calls) == 4
        dry = runner.run_task(ctx, "fake_retry", run_key="dry", dry_run=True,
                              now="2026-12-16 16:00:03")
        assert dry["status"] == "dry_run" and dry["would_attempts"] == 3
        assert ctx.store.get_run("fake_retry", "dry") is None


def test_runner_failure_exhausted_and_partial_summary():
    tmp = _tmp()
    ctx = _ctx(tmp, mutate=lambda c: c["automation"].update(
        {"retries": 1, "retry_backoff_seconds": 0}))
    calls = []

    def handler(ctx_, cfg, log, run_key, now):
        calls.append(1)
        raise TaskError("bad", {"partial": 1})

    with mock.patch.dict(runner.TASKS, {"fake_fail": tasks.TaskSpec(
            "fake_fail", "测试失败", handler)}):
        res = runner.run_task(ctx, "fake_fail", run_key="f1",
                              now="2026-12-16 16:00:00", sleeper=lambda _s: None)
        assert res["status"] == "failed" and res["attempts"] == 2
        assert "TaskError: bad" in res["error"]
        assert res["summary"] == {"partial": 1}
        res2 = runner.run_task(ctx, "fake_fail", run_key="f1",
                               now="2026-12-16 16:00:01", sleeper=lambda _s: None)
        assert res2["status"] == "exhausted" and len(calls) == 2
        res3 = runner.run_task(ctx, "fake_fail", run_key="f1", retry_failed=True,
                               now="2026-12-16 16:00:02", sleeper=lambda _s: None)
        assert res3["status"] == "failed" and len(calls) == 4


def test_runner_lock_and_tick_modes():
    tmp = _tmp()
    ctx = _ctx(tmp, mutate=lambda c: [t.update({"enabled": False})
                                      for t in c["automation"]["tasks"].values()])
    now = parse_now("2026-12-16 16:30:00")
    ctx.store.claim("fake_lock", "other-key", time.time(), "other", 1, 3600)
    with mock.patch.dict(runner.TASKS, {"fake_lock": tasks.TaskSpec(
            "fake_lock", "锁测试", lambda *a, **k: {"ok": True})}):
        res = runner.run_task(ctx, "fake_lock", run_key="mine",
                              now="2026-12-16 16:30:00", sleeper=lambda _s: None)
        assert res["status"] == "locked"
        assert runner.tick(ctx, now=now)["status"] == "disabled"
        assert runner.tick(ctx, now=now, dry_run=True)["status"] == "dry_run"
        assert runner.tick(ctx, now=now)["tasks"][0]["status"] == "disabled_master"

    def tick_handler(ctx_, cfg, log, run_key, now_):
        return {"done": run_key}

    ctx.config["automation"]["enabled"] = True
    ctx.config["automation"]["tasks"]["fake_tick"] = {
        "enabled": True, "at": "16:30", "days": "mon-fri",
        "trading_day_only": True}
    with mock.patch.dict(runner.TASKS, {"fake_tick": tasks.TaskSpec(
            "fake_tick", "调度测试", tick_handler)}):
        out = runner.tick(ctx, now=now)
        assert out["status"] == "ok"
        item = next(t for t in out["tasks"] if t["task"] == "fake_tick")
        assert item["status"] == "success" and item["run_key"] == "2026-12-16"
        out2 = runner.tick(ctx, now=now)
        item2 = next(t for t in out2["tasks"] if t["task"] == "fake_tick")
        assert item2["status"] == "duplicate"
        listed = runner.list_tasks(ctx, now=now)
        fake = next(t for t in listed["tasks"] if t["task"] == "fake_tick")
        assert fake["last_run"]["status"] == "success"


def test_notifier_is_local_dry_run_only():
    tmp = _tmp()
    ctx = _ctx(tmp)
    n = notify.Notifier(ctx)
    res = n.emit("health", "测试", "正文", payload={"x": 1}, dedupe_key="same")
    assert res["status"] == "queued"
    assert n.emit("health", "测试", "正文", dedupe_key="same")["status"] == "duplicate"
    rows = ctx.store.outbox_list()
    assert len(rows) == 1 and rows[0]["channel"] == "dry_run"
    assert rows[0]["status"] == "dry_run"
    ctx.config["automation"]["notify"]["mode"] = "email"
    try:
        n.emit("health", "外发")
        raise AssertionError("非 dry_run 模式应报错")
    except ValueError:
        pass
    ctx.config["automation"]["notify"]["enabled"] = False
    assert n.emit("health", "关闭")["status"] == "disabled"


# ---------------- 任务（外部调用全部 mock） ----------------

def test_watchlist_targets_and_market_update():
    ctx = _ctx(_tmp(), mutate=lambda c: c.update({"watchlist": {
        "etf": [{"code": "510300", "name": "沪深300ETF"}], "stock": ["600519"]}}))
    targets = watchlist_targets(ctx.config)
    assert [t["spec"] for t in targets] == ["etf:510300", "stock:600519"]

    conn = _KlineConn()
    calls = []

    def fetch_kline(conn_, typ, code, n=120, force=True):
        calls.append((typ, code, n, force))
        return [1] * 3

    cfg = {"n": 5, "index_codes": ["sh000001"], "include_snapshot": True}
    with mock.patch.object(tasks.store, "connect", return_value=conn), \
            mock.patch.object(tasks.data, "fetch_kline", side_effect=fetch_kline), \
            mock.patch.object(tasks.data, "kline_meta",
                              return_value={"status": "ok", "provider": "mock"}), \
            mock.patch.object(tasks.data, "archive_snapshot",
                              return_value={"rows": 1}):
        summary = tasks.task_market_update(ctx, cfg, _Log(), "r1", parse_now("2026-12-16"))
    assert summary["targets"] == 3 and summary["ok"] == 3 and summary["failed"] == 0
    assert summary["snapshot"] == {"ok": True, "result": {"rows": 1}}
    assert conn.closed and all(c[3] is True for c in calls)

    def fetch_fail(conn_, typ, code, n=120, force=True):
        raise RuntimeError("down")

    with mock.patch.object(tasks.store, "connect", return_value=_KlineConn()), \
            mock.patch.object(tasks.data, "fetch_kline", side_effect=fetch_fail), \
            mock.patch.object(tasks.data, "kline_meta",
                              return_value={"status": "ok", "provider": "mock"}):
        try:
            tasks.task_market_update(ctx, {"n": 5, "index_codes": ["sh000001"]},
                                     _Log(), "r2", parse_now("2026-12-16"))
            raise AssertionError("行情更新失败应抛出 TaskError")
        except TaskError as exc:
            assert exc.summary["failed"] == 3


def test_data_health_and_notify():
    ctx = _ctx(_tmp())
    log = _Log()
    now = parse_now("2026-12-16 18:00:00")
    cfg = {"probes": [{"name": "p1", "kind": "kline", "typ": "idx",
                       "code": "sh000001", "critical": True}],
           "check_freshness": True, "notify_on_failure": True}
    db = _KlineConn({"idx:sh000001": "2026-12-16"})
    with mock.patch.object(tasks, "_run_probe", return_value={
            "ok": True, "status": "ok", "provider": "mock", "note": "",
            "attempts": 1}), mock.patch.object(tasks.store, "connect", return_value=db):
        summary = tasks.task_data_health(ctx, cfg, log, "health-ok", now)
    assert summary["ok"] is True and summary["critical_failed"] == 0
    assert summary["checks"][-1]["kind"] == "freshness"
    assert Path(summary["file"]).exists()

    def fail_probe(probe):
        return {"ok": False, "status": "failed", "provider": "",
                "note": "down", "attempts": 1}

    with mock.patch.object(tasks, "_run_probe", side_effect=fail_probe), \
            mock.patch.object(tasks.store, "connect", return_value=_KlineConn()):
        try:
            tasks.task_data_health(ctx, cfg, log, "health-fail", now)
            raise AssertionError("关键探针失败应抛出 TaskError")
        except TaskError as exc:
            assert exc.summary["critical_failed"] == 2
    outbox = ctx.store.outbox_list()
    assert any(r["kind"] == "health" for r in outbox)
    assert all(r["status"] == "dry_run" for r in outbox)


def test_anomaly_alert_preview_and_dedupe():
    ctx = _ctx(_tmp(), mutate=lambda c: c.update({"watchlist": {
        "etf": [{"code": "510300", "name": "沪深300ETF"}], "stock": []}}))
    now = parse_now("2026-12-16 16:45:00")
    quality_rows = [
        {"ts": "2026-12-16 10:00:00", "scope": "s", "target": "etf:510300",
         "grade": "D", "score": 1.0, "status": "ok", "source": "mock",
         "payload": {"issues": ["bad"]}},
        {"ts": "2026-12-16 10:00:00", "scope": "s", "target": "etf:510300",
         "grade": "B", "score": 1.0, "status": "ok", "source": "mock",
         "payload": {}},
    ]
    fetch_rows = [
        {"ts": "2026-12-16 11:00:00", "scope": "s", "target": "etf:510300",
         "provider": "p", "status": "failed", "detail": "err"},
    ]
    db = _KlineConn({"idx:sh000001": "2026-12-16", "etf:510300": "2026-12-10"})
    cfg = {"min_grade": "C", "stale_days": 1, "lookback_hours": 24}
    with mock.patch.object(tasks.repository, "quality_since",
                           return_value=quality_rows), \
            mock.patch.object(tasks.repository, "fetch_log_since",
                              return_value=fetch_rows), \
            mock.patch.object(tasks.store, "connect", return_value=db):
        summary = tasks.task_anomaly_alert(ctx, cfg, _Log(), "a1", now)
    assert summary["quality_reports"] == 2 and summary["fetch_logs"] == 1
    # 默认 market_update.index_codes 为 sh000001 + sh000300，两只指数均缺数据
    assert summary["stale"] == 2 and summary["anomalies"] == 4
    assert ctx.store.outbox_count() == 4
    with mock.patch.object(tasks.repository, "quality_since",
                           return_value=quality_rows), \
            mock.patch.object(tasks.repository, "fetch_log_since",
                              return_value=fetch_rows), \
            mock.patch.object(tasks.store, "connect",
                              return_value=_KlineConn(
                                  {"idx:sh000001": "2026-12-16",
                                   "etf:510300": "2026-12-10"})):
        tasks.task_anomaly_alert(ctx, cfg, _Log(), "a2", now)
    assert ctx.store.outbox_count() == 4      # 同一异常重复扫描不重复入箱


def test_watchlist_analysis_writes_facts_json():
    ctx = _ctx(_tmp(), mutate=lambda c: c.update({"watchlist": {
        "etf": [{"code": "510300", "name": "沪深300ETF"}], "stock": []}}))
    facts = {"judge": {"lean": "偏多", "score": 1.5}, "errors": [], "basis": "close"}
    with mock.patch.object(tasks.compose, "collect", return_value=facts), \
            mock.patch("common.http.budget", return_value=contextlib.nullcontext()):
        summary = tasks.task_watchlist_analysis(
            ctx, {"depth": "quick", "horizon": 5, "budget": 1.0}, _Log(), "r1",
            parse_now("2026-12-16 16:30:00"))
    assert summary["targets"] == 1 and summary["ok"] == 1 and summary["failed"] == 0
    index_path = Path(summary["index"])
    assert index_path.exists()
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert index["items"][0]["target"] == "etf:510300"
    doc = json.loads((index_path.parent / "etf-510300.json").read_text(
        encoding="utf-8"))
    assert doc["data"]["judge"]["lean"] == "偏多" and doc["basis"] == "close"

    with mock.patch.object(tasks.compose, "collect",
                           side_effect=RuntimeError("net down")), \
            mock.patch("common.http.budget", return_value=contextlib.nullcontext()):
        try:
            tasks.task_watchlist_analysis(
                ctx, {"depth": "quick", "horizon": 5, "budget": 1.0}, _Log(), "r2",
                parse_now("2026-12-16 16:30:00"))
            raise AssertionError("分析失败应抛出 TaskError")
        except TaskError as exc:
            assert exc.summary["failed"] == 1
            failed_doc = json.loads((Path(exc.summary["dir"]) / "etf-510300.json")
                                    .read_text(encoding="utf-8"))
            assert failed_doc["data"] is None and failed_doc["errors"]


def test_data_health_probe_kinds_dispatch():
    res = mock.Mock(ok=True, status="ok", provider="mock", note="", attempts=[1])
    with mock.patch.object(tasks.gateway, "kline", return_value=res) as kline, \
            mock.patch.object(tasks.gateway, "quote", return_value=res) as quote, \
            mock.patch.object(tasks.gateway, "snapshot", return_value=res) as snapshot, \
            mock.patch.object(tasks.gateway, "fflow", return_value=res) as fflow:
        assert tasks._run_probe({"kind": "kline", "typ": "idx",
                                 "code": "sh000001"})["ok"] is True
        assert tasks._run_probe({"kind": "quote", "typ": "etf",
                                 "code": "510300"})["ok"] is True
        assert tasks._run_probe({"kind": "snapshot", "typ": "etf"})["ok"] is True
        assert tasks._run_probe({"kind": "fflow", "typ": "stock",
                                 "code": "600519"})["ok"] is True
    kline.assert_called_once()
    quote.assert_called_once()
    snapshot.assert_called_once()
    fflow.assert_called_once()


def test_report_generation_reads_analysis_index():
    ctx = _ctx(_tmp())
    run_dir = ctx.out_dir / "analyses" / "r1"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "etf-510300.json").write_text(json.dumps({
        "target": "etf:510300", "data": {"judge": {"lean": "偏多", "score": 1},
                                         "errors": []}}, ensure_ascii=False),
        encoding="utf-8")
    (run_dir / "index.json").write_text(json.dumps({
        "run_key": "r1", "depth": "quick", "horizon": 5,
        "items": [{"target": "etf:510300", "file": "etf-510300.json",
                   "ok": True, "lean": "偏多", "score": 1, "errors": []}]},
        ensure_ascii=False), encoding="utf-8")

    def fake_docx(facts, out_path, chart_dir):
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text("fake-docx", encoding="utf-8")

    with mock.patch.object(tasks.docx_builder, "build_docx", side_effect=fake_docx):
        summary = tasks.task_report_generation(ctx, {}, _Log(), "r1",
                                               parse_now("2026-12-16 17:00:00"))
    assert summary["generated"] == 1 and summary["failed"] == 0
    assert Path(summary["markdown"]).exists()
    md = Path(summary["markdown"]).read_text(encoding="utf-8")
    assert "不构成投资建议" in md and "etf:510300" in md
    assert Path(summary["reports"][0]["docx"]).exists()

    # 部分失败：仍产出可用报告，但任务整体报错并携带部分摘要
    index_path = run_dir / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["items"].append({"target": "etf:510500", "file": "missing.json",
                           "ok": False, "errors": ["missing"]})
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    with mock.patch.object(tasks.docx_builder, "build_docx", side_effect=fake_docx):
        try:
            tasks.task_report_generation(ctx, {}, _Log(), "r1",
                                         parse_now("2026-12-16 17:00:00"))
            raise AssertionError("部分失败应抛出 TaskError")
        except TaskError as exc:
            assert exc.summary["generated"] == 1 and exc.summary["failed"] == 1


def test_backtest_dispatch_task():
    ctx = _ctx(_tmp())
    with mock.patch.object(tasks, "run_pending",
                           return_value=[{"job_id": 3, "status": "success"}]):
        summary = tasks.task_backtest_dispatch(
            ctx, {"limit": 2}, _Log(), "d1", parse_now("2026-12-16 17:00:00"))
    assert summary == {"processed": 1, "jobs": [{"job_id": 3, "status": "success"}],
                       "limit": 2}


# ---------------- 回测任务管理 ----------------

def test_backtest_jobs_params_argv_and_output_parser():
    p = backtest_jobs.normalize_params({"target": "510300"})
    assert p["target"] == "etf:510300" and p["strategy"] == "ma_cross"
    assert p["benchmark"] == "idx:sh000300" and p["n"] == 500
    fp1 = backtest_jobs.fingerprint({"target": "etf:510300", "n": 100})
    fp2 = backtest_jobs.fingerprint({"target": "510300", "n": 100})
    assert fp1 == fp2
    assert fp1 != backtest_jobs.fingerprint({"target": "etf:510300", "n": 101})
    for bad in ({}, {"target": "etf:510300", "unknown": 1},
                {"target": "etf:510300", "fast": 20, "slow": 5},
                {"target": "etf:510300", "start": "2026/01/01"},
                {"target": "etf:510300", "start": "2026-02-01", "end": "2026-01-01"},
                {"target": "etf:510300", "optimize": True},
                {"target": "etf:510300", "validation": "bad"}):
        try:
            backtest_jobs.normalize_params(bad)
            raise AssertionError(f"非法参数应被拒绝: {bad}")
        except ValueError:
            pass
    argv = backtest_jobs.build_argv({"target": "etf:510300", "n": 100}, "/tmp/out")
    assert "backtest" in argv and "--json" in argv
    assert argv[argv.index("--n") + 1] == "100"
    assert "--no-fetch" not in argv
    argv2 = backtest_jobs.build_argv({"target": "etf:510300", "no_fetch": True,
                                      "expanding": True, "optimize": True,
                                      "validation": "walk_forward",
                                      "step_size": 10, "name": "x",
                                      "start": "2024-01-01"}, "/tmp/out")
    for flag in ("--no-fetch", "--expanding", "--optimize", "--name", "x",
                 "--step-size", "10", "--start", "2024-01-01"):
        assert flag in argv2
    assert backtest_jobs.parse_output('{"report":"r.json"}') == {"report": "r.json"}
    assert backtest_jobs.parse_output('noise\n{"a": 1}') == {"a": 1}
    assert backtest_jobs.parse_output("回测报告: reports/r.docx") == {
        "report": "reports/r.docx"}
    assert backtest_jobs.parse_output("") is None


def test_backtest_jobs_queue_execute_and_failures():
    ctx = _ctx(_tmp())
    sub = backtest_jobs.submit(ctx, {"target": "etf:510300", "n": 100})
    assert sub["inserted"] is True
    job_id = sub["job"]["id"]
    again = backtest_jobs.submit(ctx, {"target": "510300", "n": 100})
    assert again["inserted"] is False and again["job"]["id"] == job_id
    fake_ok = {"returncode": 0, "stdout": json.dumps({"report": "reports/r.docx"}),
               "stderr": ""}
    res = backtest_jobs.run_job(ctx, job_id, runner=lambda argv, cwd, timeout: fake_ok)
    assert res["status"] == "success" and res["report"] == "reports/r.docx"
    stored = ctx.store.get_job(job_id)
    assert stored["status"] == "success" and stored["result"] == {
        "report": "reports/r.docx"}
    assert Path(res["log_path"]).exists()
    skipped = backtest_jobs.run_job(ctx, job_id,
                                    runner=lambda argv, cwd, timeout: fake_ok)
    assert skipped["status"] == "skipped"
    assert skipped["reason"] == "not_pending:success"

    bad = backtest_jobs.submit(ctx, {"target": "etf:510500"})
    bad_res = backtest_jobs.run_job(
        ctx, bad["job"]["id"],
        runner=lambda argv, cwd, timeout: {"returncode": 2, "stdout": "",
                                           "stderr": "boom", "timed_out": False})
    assert bad_res["status"] == "failed" and bad_res["exit_code"] == 2
    assert ctx.store.get_job(bad["job"]["id"])["status"] == "failed"

    timeout = backtest_jobs.submit(ctx, {"target": "etf:510500", "n": 120})
    def boom(argv, cwd, timeout_):
        raise subprocess.TimeoutExpired(argv, timeout_)
    timeout_res = backtest_jobs.run_job(ctx, timeout["job"]["id"], runner=boom)
    assert timeout_res["status"] == "failed" and timeout_res["exit_code"] == -1

    pending = backtest_jobs.submit(ctx, {"target": "etf:510300", "n": 130})
    cancel = backtest_jobs.cancel(ctx, pending["job"]["id"])
    assert cancel["cancelled"] is True
    assert backtest_jobs.cancel(ctx, pending["job"]["id"])["cancelled"] is False

    p1 = backtest_jobs.submit(ctx, {"target": "etf:510300", "n": 140})
    p2 = backtest_jobs.submit(ctx, {"target": "etf:510300", "n": 150})
    results = backtest_jobs.run_pending(
        ctx, limit=2,
        runner=lambda argv, cwd, timeout: {
            "returncode": 0, "stdout": json.dumps({"report": "ok"}), "stderr": ""})
    assert [r["job_id"] for r in results] == [p1["job"]["id"], p2["job"]["id"]]
    assert all(r["status"] == "success" for r in results)
    assert backtest_jobs.get_job(ctx, p1["job"]["id"])["status"] == "success"


# ---------------- CLI ----------------

def test_cli_automate_commands_are_local_and_dry_run():
    tmp = _tmp()
    cfg = tmp / "config.json"
    cfg.write_text((ROOT / "config.example.json").read_text(encoding="utf-8"),
                   encoding="utf-8")
    common = ["--config", str(cfg), "--state", str(tmp / "automation.db"),
              "--log-dir", str(tmp / "logs"), "--out-dir", str(tmp / "out")]

    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["desk.py", "automate", "list", *common]), \
            contextlib.redirect_stdout(out):
        desk.main()
    text = out.getvalue()
    assert "自动化任务" in text and "market_update" in text and "总开关=关" in text

    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["desk.py", "automate", "tick", "--dry-run",
                                         "--json", "--now", "2026-12-16 16:30",
                                         *common]), contextlib.redirect_stdout(out):
        desk.main()
    data = json.loads(out.getvalue())
    assert data["status"] == "dry_run" and data["master_enabled"] is False
    assert any(t["task"] == "market_update" and t["status"] == "disabled"
               for t in data["tasks"])

    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["desk.py", "automate", "run",
                                         "market_update", "--run-key", "cli-dry",
                                         "--dry-run", "--json", *common]), \
            contextlib.redirect_stdout(out):
        desk.main()
    dry = json.loads(out.getvalue())
    assert dry["status"] == "dry_run" and dry["attempts"] == 0

    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["desk.py", "automate", "cron-template",
                                         "--platform", "cron", *common]), \
            contextlib.redirect_stdout(out):
        desk.main()
    assert "desk.py automate tick" in out.getvalue()


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}: {type(exc).__name__}: {exc}")
            import traceback
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
