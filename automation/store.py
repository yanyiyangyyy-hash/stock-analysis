# -*- coding: utf-8 -*-
"""阶段8 自动化状态库（独立 SQLite，不改动 data/market.db 结构）。

表：
- runs         (task, run_key) 唯一：执行历史与重复执行保护
- locks        任务级互斥锁（带 owner 与过期时间）
- outbox       本地通知发件箱（dry-run，不发送外部消息）
- backtest_jobs 回测任务队列
"""
import json
import sqlite3
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    task TEXT NOT NULL,
    run_key TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL,
    started TEXT,
    finished TEXT,
    duration_ms INTEGER,
    summary TEXT,
    error TEXT,
    log_path TEXT,
    PRIMARY KEY (task, run_key)
);
CREATE TABLE IF NOT EXISTS locks (
    task TEXT PRIMARY KEY,
    run_key TEXT NOT NULL,
    owner TEXT NOT NULL,
    pid INTEGER,
    acquired REAL NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    dedupe_key TEXT UNIQUE,
    payload TEXT
);
CREATE TABLE IF NOT EXISTS backtest_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL,
    params TEXT NOT NULL,
    status TEXT NOT NULL,
    created TEXT NOT NULL,
    started TEXT,
    finished TEXT,
    exit_code INTEGER,
    result TEXT,
    error TEXT,
    log_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_backtest_jobs_fp ON backtest_jobs(fingerprint, status);
"""


def _json_or_none(value):
    if value in (None, ""):
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _run_dict(row):
    if row is None:
        return None
    out = dict(row)
    out["summary"] = _json_or_none(out.get("summary"))
    return out


def _job_dict(row):
    if row is None:
        return None
    out = dict(row)
    out["params"] = _json_or_none(out.get("params"))
    out["result"] = _json_or_none(out.get("result"))
    return out


class AutomationStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self):
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        return conn

    def _init(self):
        conn = self._connect()
        try:
            conn.executescript(_SCHEMA)
            conn.commit()
        finally:
            conn.close()

    # ---------------- 任务运行 ----------------

    def claim(self, task, run_key, now_epoch, owner, max_attempts,
              lock_ttl, force=False, retry_failed=False):
        """原子领取一次任务执行权。

        返回 (status, run_dict)：
        claimed / locked / duplicate / exhausted。
        活动锁永远不会被 force 抢占；过期锁可重领（进程崩溃恢复）。
        """
        now_iso = time.strftime("%Y-%m-%d %H:%M:%S")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lock = conn.execute("SELECT * FROM locks WHERE task=?", (task,)).fetchone()
            if lock and float(lock["expires"]) > float(now_epoch):
                conn.rollback()
                return "locked", {"lock": dict(lock)}
            if lock:
                conn.execute("DELETE FROM locks WHERE task=?", (task,))
            row = conn.execute("SELECT * FROM runs WHERE task=? AND run_key=?",
                               (task, run_key)).fetchone()
            if row is not None:
                status = row["status"]
                if status == "success" and not force:
                    conn.rollback()
                    return "duplicate", _run_dict(row)
                if status == "failed" and not force and not retry_failed:
                    conn.rollback()
                    return "exhausted", _run_dict(row)
                conn.execute(
                    "UPDATE runs SET status='running', attempts=1, started=?, finished=NULL, "
                    "duration_ms=NULL, summary=NULL, error=NULL WHERE task=? AND run_key=?",
                    (now_iso, task, run_key))
            else:
                conn.execute(
                    "INSERT INTO runs(task,run_key,status,attempts,created,started) "
                    "VALUES(?,?,?,?,?,?)",
                    (task, run_key, "running", 1, now_iso, now_iso))
            expires = float(now_epoch) + float(lock_ttl)
            conn.execute(
                "INSERT OR REPLACE INTO locks(task,run_key,owner,pid,acquired,expires) "
                "VALUES(?,?,?,?,?,?)",
                (task, run_key, owner, __import__("os").getpid(), float(now_epoch), expires))
            conn.commit()
            row = conn.execute("SELECT * FROM runs WHERE task=? AND run_key=?",
                               (task, run_key)).fetchone()
            return "claimed", _run_dict(row)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def finish(self, task, run_key, owner, status, attempts, finished_iso,
               duration_ms=None, summary=None, error=None, log_path=None):
        """结束一次领取：写结果并释放本人持有的锁。"""
        summary_text = None
        if summary is not None:
            summary_text = json.dumps(summary, ensure_ascii=False, default=str)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE runs SET status=?, attempts=?, finished=?, duration_ms=?, "
                "summary=?, error=?, log_path=? WHERE task=? AND run_key=?",
                (status, int(attempts), finished_iso, duration_ms, summary_text, error,
                 log_path, task, run_key))
            conn.execute("DELETE FROM locks WHERE task=? AND owner=?", (task, owner))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_run(self, task, run_key):
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM runs WHERE task=? AND run_key=?",
                               (task, run_key)).fetchone()
            return _run_dict(row)
        finally:
            conn.close()

    def recent_runs(self, limit=20, task=None):
        conn = self._connect()
        try:
            sql = "SELECT * FROM runs"
            args = []
            if task:
                sql += " WHERE task=?"
                args.append(task)
            sql += " ORDER BY COALESCE(started, created) DESC, task LIMIT ?"
            args.append(int(limit))
            return [_run_dict(r) for r in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()

    def last_run(self, task):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM runs WHERE task=? ORDER BY COALESCE(started, created) DESC LIMIT 1",
                (task,)).fetchone()
            return _run_dict(row)
        finally:
            conn.close()

    def lock_active(self, task, now_epoch):
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM locks WHERE task=?", (task,)).fetchone()
            if row and float(row["expires"]) > float(now_epoch):
                return dict(row)
            return None
        finally:
            conn.close()

    # ---------------- 本地通知发件箱 ----------------

    def outbox_add(self, ts, kind, severity, title, body, channel, status,
                   dedupe_key=None, payload=None):
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT OR IGNORE INTO outbox(ts,kind,severity,title,body,channel,status,"
                "dedupe_key,payload) VALUES(?,?,?,?,?,?,?,?,?)",
                (ts, kind, severity, title, body, channel, status, dedupe_key,
                 json.dumps(payload, ensure_ascii=False, default=str) if payload is not None
                 else None))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def outbox_list(self, limit=50):
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT ?",
                                (int(limit),)).fetchall()
            out = []
            for row in rows:
                item = dict(row)
                item["payload"] = _json_or_none(item.get("payload"))
                out.append(item)
            return out
        finally:
            conn.close()

    def outbox_count(self):
        conn = self._connect()
        try:
            row = conn.execute("SELECT COUNT(*) FROM outbox").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    # ---------------- 回测任务 ----------------

    def submit_job(self, fingerprint, params, created_iso, force=False):
        """提交回测任务；同参数 pending/running 默认去重。返回 (job, inserted)。"""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if not force:
                row = conn.execute(
                    "SELECT * FROM backtest_jobs WHERE fingerprint=? AND status IN "
                    "('pending','running') ORDER BY id LIMIT 1", (fingerprint,)).fetchone()
                if row is not None:
                    conn.rollback()
                    return _job_dict(row), False
            cur = conn.execute(
                "INSERT INTO backtest_jobs(fingerprint,params,status,created) "
                "VALUES(?,?,?,?)",
                (fingerprint, json.dumps(params, ensure_ascii=False, sort_keys=True),
                 "pending", created_iso))
            job_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?", (job_id,)).fetchone()
            return _job_dict(row), True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_job(self, job_id):
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?",
                               (int(job_id),)).fetchone()
            return _job_dict(row)
        finally:
            conn.close()

    def list_jobs(self, limit=100):
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM backtest_jobs ORDER BY id DESC LIMIT ?",
                                (int(limit),)).fetchall()
            return [_job_dict(r) for r in rows]
        finally:
            conn.close()

    def claim_job(self, job_id, now_iso):
        """pending -> running；非 pending 不重复执行。返回 (job, reason)。"""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?",
                               (int(job_id),)).fetchone()
            if row is None:
                conn.rollback()
                return None, "missing"
            if row["status"] != "pending":
                conn.rollback()
                return _job_dict(row), f"not_pending:{row['status']}"
            conn.execute("UPDATE backtest_jobs SET status='running', started=? WHERE id=?",
                         (now_iso, int(job_id)))
            conn.commit()
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?",
                               (int(job_id),)).fetchone()
            return _job_dict(row), "claimed"
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def claim_next_pending_job(self, now_iso):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM backtest_jobs WHERE status='pending' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                conn.rollback()
                return None
            conn.execute("UPDATE backtest_jobs SET status='running', started=? WHERE id=?",
                         (now_iso, row["id"]))
            conn.commit()
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?",
                               (row["id"],)).fetchone()
            return _job_dict(row)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def finish_job(self, job_id, status, finished_iso, exit_code=None, result=None,
                   error=None, log_path=None):
        result_text = None
        if result is not None:
            result_text = json.dumps(result, ensure_ascii=False, default=str)
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE backtest_jobs SET status=?, finished=?, exit_code=?, result=?, "
                "error=?, log_path=? WHERE id=?",
                (status, finished_iso, exit_code, result_text, error, log_path,
                 int(job_id)))
            conn.commit()
        finally:
            conn.close()

    def cancel_job(self, job_id, now_iso):
        """仅 pending 可取消；返回 (job, changed)。"""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?",
                               (int(job_id),)).fetchone()
            if row is None:
                conn.rollback()
                return None, False
            if row["status"] != "pending":
                conn.rollback()
                return _job_dict(row), False
            conn.execute("UPDATE backtest_jobs SET status='cancelled', finished=? WHERE id=?",
                         (now_iso, int(job_id)))
            conn.commit()
            row = conn.execute("SELECT * FROM backtest_jobs WHERE id=?",
                               (int(job_id),)).fetchone()
            return _job_dict(row), True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
