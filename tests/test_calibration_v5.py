# -*- coding: utf-8 -*-
"""阶段5 / v2.2 规则校准与历史账本回归测试（纯逻辑，无网络）。
运行：python3 tests/test_calibration_v5.py
"""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

import desk  # noqa: E402
from core import calibrate, data  # noqa: E402
from data import database  # noqa: E402


def _mem():
    conn = sqlite3.connect(":memory:")
    conn.executescript(database._SCHEMA)
    return conn


def _kline(conn, symbol, day, close):
    conn.execute(
        "INSERT OR REPLACE INTO kline(symbol,date,open,close,high,low) "
        "VALUES(?,?,?,?,?,?)", (symbol, day, close, close, close, close))


def _insert(conn, *, target="etf:510300", created="2026-12-01 10:00:00",
            stance="看多", ref=10.0, settle_date="2026-12-05",
            status="settled", settle_price=11.0, result="hit", rules=None,
            regime=None, settle_state="settled", ref_date=None,
            settle_source=None, ret_pct=None):
    conn.execute(
        "INSERT INTO ledger(created,horizon,target,stance,conditions,invalidation,"
        "ref_price,ref_date,settle_date,status,settle_price,result,rules,regime,"
        "ret_pct,settle_source,settled_at,settle_state) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (created, "5", target, stance, "[]", "[]", ref, ref_date, settle_date,
         status, settle_price, result,
         json.dumps(rules or [], ensure_ascii=False), regime, ret_pct,
         settle_source, None, settle_state))
    conn.commit()


# ---------- 账本基础与迁移 ----------

def test_ledger_result_aliases_and_labels():
    assert data.ledger_result("对") == "hit"
    assert data.ledger_result("错") == "miss"
    assert data.ledger_result("平盘") == "flat"
    assert data.ledger_result("中性") == "neutral"
    assert data.ledger_result("无参考价") == "data_missing"
    assert data.ledger_result("无法判断") == "undetermined"
    assert data.ledger_result("hit") == "hit"
    assert data.ledger_result("unknown") == ""
    assert data.ledger_result(None) == ""
    assert data.ledger_result_label("对") == "对"
    assert data.ledger_result_label("hit") == "对"
    assert data.ledger_result_label("无参考价") == "数据缺失"
    assert data.ledger_result_label("unknown") == "unknown"
    assert data.ledger_result_label(None) == "—"


def test_schema_v3_and_legacy_ledger_migration():
    conn = _mem()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ledger)").fetchall()}
    assert {"rules", "ref_date", "regime", "ret_pct", "settle_source",
            "settled_at", "settle_state"} <= cols
    assert database.SCHEMA_VERSION >= 3

    old = sqlite3.connect(":memory:")
    old.executescript(
        "CREATE TABLE kline(symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL,"
        " close REAL, high REAL, low REAL, vol REAL, amount REAL, pct REAL,"
        " PRIMARY KEY(symbol,date));"
        "CREATE TABLE snapshot(date TEXT, type TEXT, code TEXT, name TEXT,"
        " price REAL, pct REAL, volume REAL, amount REAL, turnover REAL, pe REAL,"
        " pb REAL, mktcap REAL, nmc REAL, main_inflow REAL, extra TEXT,"
        " PRIMARY KEY(date,type,code));"
        "CREATE TABLE quote(date TEXT, type TEXT, code TEXT, name TEXT, price REAL,"
        " prev_close REAL, open REAL, high REAL, low REAL, pct REAL, iopv REAL,"
        " premium REAL, size REAL, data TEXT, ts TEXT, PRIMARY KEY(date,type,code));"
        "CREATE TABLE ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT,"
        " horizon TEXT, target TEXT, stance TEXT, conditions TEXT,"
        " invalidation TEXT, ref_price REAL, settle_date TEXT,"
        " status TEXT DEFAULT 'open', settle_price REAL, result TEXT, note TEXT);"
        "CREATE TABLE screen_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,"
        " result_json TEXT);")
    applied = database.migrate(old)
    cols = {r[1] for r in old.execute("PRAGMA table_info(ledger)").fetchall()}
    assert {"rules", "ref_date", "regime", "ret_pct", "settle_source",
            "settled_at", "settle_state"} <= cols
    assert any(a.startswith("ledger.ref_date") for a in applied)
    assert old.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
    again = database.migrate(old)
    assert not any(a.startswith("ledger.") for a in again)


def test_ledger_add_records_regime_ref_and_skips_insufficient():
    conn = _mem()
    for day in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
                "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"):
        _kline(conn, "idx:sh000001", day, 3000.0)
    conn.commit()
    bad = {"target": {"typ": "etf", "code": "510300"},
           "judge": {"lean": "数据不足", "conditions": [], "refutes": [],
                     "rules": []}}
    assert data.ledger_add(conn, bad["target"], bad, 5,
                           now="2026-12-02 15:30:00") is None

    facts = {
        "target": {"typ": "etf", "code": "510300",
                   "quote": {"price": 4.0, "fetched_at": "2026-12-02 15:00:00"}},
        "judge": {"lean": "偏多", "conditions": ["站上均线"],
                  "refutes": ["跌破均线"], "rules": [{"name": "ma20", "side": "cond"}]},
        "regime": {"label": "上升趋势"},
    }
    lid = data.ledger_add(conn, facts["target"], facts, 5,
                          now="2026-12-02 15:30:00")
    assert lid
    cols = [d[0] for d in conn.execute("SELECT * FROM ledger LIMIT 1").description]
    row = dict(zip(cols, conn.execute("SELECT * FROM ledger WHERE id=?",
                                      (lid,)).fetchone()))
    assert row["stance"] == "看多" and row["status"] == "open"
    assert row["ref_price"] == 4.0 and row["ref_date"] == "2026-12-02"
    assert row["settle_date"] == "2026-12-09"
    assert row["regime"] == "上升趋势"
    assert row["settle_state"] == "pending"
    assert json.loads(row["rules"])[0]["name"] == "ma20"


def test_ledger_add_falls_back_to_kline_reference():
    conn = _mem()
    facts = {
        "target": {"typ": "etf", "code": "510300",
                   "kline": [{"date": "2026-12-01", "close": 5.0},
                             {"date": "2026-12-02", "close": 5.5}]},
        "judge": {"lean": "偏空", "conditions": [], "refutes": [],
                  "rules": []},
    }
    lid = data.ledger_add(conn, facts["target"], facts, 1,
                          now="2026-12-03 10:00:00")
    row = conn.execute("SELECT ref_price, ref_date, stance FROM ledger WHERE id=?",
                       (lid,)).fetchone()
    assert row == (5.5, "2026-12-02", "看空")


def test_ledger_calendar_and_default_settlement_cutoff():
    conn = _mem()
    # 12-07 缺省（模拟节假日），12-05/06 为周末：没有日历时第 3 个工作日会算成 12-07。
    for day in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
                "2026-12-08"):
        _kline(conn, "idx:sh000001", day, 3000.0)
    facts = {
        "target": {"typ": "etf", "code": "510300",
                   "quote": {"price": 4.0, "fetched_at": "2026-12-02 15:00:00"}},
        "judge": {"lean": "偏多", "conditions": [], "refutes": [],
                  "rules": []},
    }
    lid = data.ledger_add(conn, facts["target"], facts, 3,
                          now="2026-12-02 15:30:00")
    assert conn.execute("SELECT settle_date FROM ledger WHERE id=?",
                        (lid,)).fetchone()[0] == "2026-12-08"
    _kline(conn, "etf:510300", "2026-12-08", 4.2)
    conn.commit()
    # 不传 as_of 时以指数日历最后一个交易日为截止日。
    out, stats = data.ledger_settle(conn)
    assert stats["cutoff"] == "2026-12-08"
    assert len(out) == 1 and out[0]["result"] == "hit"


# ---------- 结算：价格、时点、状态与幂等 ----------

def test_ledger_settle_uses_settle_date_close_not_latest_and_is_idempotent():
    conn = _mem()
    _insert(conn, target="etf:A", status="open", settle_price=None,
            result=None, settle_state="pending")
    _insert(conn, target="etf:B", status="open", settle_price=None,
            result=None, settle_state="pending")
    _kline(conn, "etf:A", "2026-12-05", 11.0)
    _kline(conn, "etf:A", "2026-12-08", 99.0)
    _kline(conn, "etf:B", "2026-12-05", 9.0)
    _kline(conn, "etf:B", "2026-12-08", 99.0)
    conn.commit()
    out, stats = data.ledger_settle(conn, as_of="2026-12-08")
    by = {r["target"]: r for r in out}
    assert by["etf:A"]["settle_price"] == 11.0
    assert by["etf:A"]["result"] == "hit"
    assert by["etf:A"]["settle_source"] == "kline_close"
    assert by["etf:B"]["settle_price"] == 9.0
    assert by["etf:B"]["result"] == "miss"
    assert stats["attempted"] == 2 and stats["settled"] == 2
    assert stats["judged"] == 2 and stats["hits"] == 1 and stats["misses"] == 1
    assert stats["hit_rate"] == 50.0
    _, again = data.ledger_settle(conn, as_of="2026-12-08")
    assert again["attempted"] == 0 and again["settled"] == 0
    assert conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 2
    assert conn.execute("SELECT result FROM ledger WHERE target='etf:A'").fetchone()[0] \
        == "hit"


def test_ledger_settle_pending_then_missing_then_recovers():
    conn = _mem()
    _insert(conn, target="etf:C", settle_date="2026-12-10", status="open",
            settle_price=None, result=None, settle_state="pending")
    out, stats = data.ledger_settle(conn, as_of="2026-12-09")
    assert out == [] and stats["attempted"] == 0
    row = conn.execute("SELECT status, settle_state FROM ledger WHERE target='etf:C'") \
        .fetchone()
    assert row == ("open", "pending")

    out, stats = data.ledger_settle(conn, as_of="2026-12-10")
    assert len(out) == 1 and out[0]["settle_state"] == "data_missing"
    assert stats["attempted"] == 1 and stats["settled"] == 0
    assert stats["data_missing"] == 1 and stats["judged"] == 0
    row = conn.execute("SELECT status, settle_state FROM ledger WHERE target='etf:C'") \
        .fetchone()
    assert row == ("open", "data_missing")

    _kline(conn, "etf:C", "2026-12-10", 12.0)
    conn.commit()
    out, stats = data.ledger_settle(conn, as_of="2026-12-10")
    assert len(out) == 1 and out[0]["result"] == "hit"
    assert stats["settled"] == 1 and stats["hits"] == 1
    assert conn.execute("SELECT status FROM ledger WHERE target='etf:C'").fetchone()[0] \
        == "settled"


def test_ledger_settle_flat_neutral_undetermined_and_missing_ref():
    conn = _mem()
    _insert(conn, target="etf:A", status="open", settle_price=None,
            result=None, settle_state="pending")
    _insert(conn, target="etf:B", stance="中性", status="open",
            settle_price=None, result=None, settle_state="pending")
    _insert(conn, target="etf:C", stance="观察", status="open",
            settle_price=None, result=None, settle_state="pending")
    _insert(conn, target="etf:D", ref=None, status="open",
            settle_price=None, result=None, settle_state="pending")
    _kline(conn, "etf:A", "2026-12-05", 10.0)
    _kline(conn, "etf:B", "2026-12-05", 12.0)
    _kline(conn, "etf:C", "2026-12-05", 11.0)
    _kline(conn, "etf:D", "2026-12-05", 11.0)
    conn.commit()
    out, stats = data.ledger_settle(conn, as_of="2026-12-05")
    by = {r["target"]: r for r in out}
    assert by["etf:A"]["result"] == "flat" and by["etf:A"]["ret_pct"] == 0.0
    assert by["etf:B"]["result"] == "neutral"
    assert by["etf:C"]["result"] == "undetermined"
    assert by["etf:D"]["result"] == "data_missing"
    assert by["etf:D"]["status"] == "settled"
    assert stats["flat"] == 1 and stats["neutral"] == 1
    assert stats["judged"] == 0 and stats["settled"] == 3
    assert stats["data_missing"] == 1


def test_ledger_settle_sector_daily_fallback():
    conn = _mem()
    _insert(conn, target="board:BK0001", ref=100.0, status="open",
            settle_price=None, result=None, settle_state="pending")
    conn.execute("INSERT INTO sector_daily(sector_code,name,date,close) "
                 "VALUES('BK0001','测试板块','2026-12-05',110.0)")
    conn.commit()
    out, stats = data.ledger_settle(conn, as_of="2026-12-05")
    assert len(out) == 1 and out[0]["settle_source"] == "sector_daily_close"
    assert out[0]["result"] == "hit" and stats["hits"] == 1


def test_ledger_settle_refresh_uses_kline_not_live_quote():
    conn = _mem()
    _insert(conn, target="etf:E", status="open", settle_price=None,
            result=None, settle_state="pending")
    conn.commit()
    called = []
    orig = data.fetch_kline

    def fake_fetch(conn_, typ, code, n=500):
        called.append((typ, code, n))
        _kline(conn_, f"{typ}:{code}", "2026-12-05", 11.0)

    data.fetch_kline = fake_fetch
    try:
        out, stats = data.ledger_settle(conn, as_of="2026-12-05", allow_refresh=True)
    finally:
        data.fetch_kline = orig
    assert called == [("etf", "E", 500)]
    assert len(out) == 1 and out[0]["result"] == "hit"
    assert out[0]["settle_source"] == "kline_close" and stats["settled"] == 1


# ---------- 校准：六状态、分母、规则方向与旧数据 ----------

def test_calibrate_six_states_and_rule_states():
    conn = _mem()
    _insert(conn, target="A", stance="看多", ref=10.0, settle_price=11.0,
            result="hit", rules=[{"name": "rsi", "side": "cond"},
                                 {"name": "ma20", "side": "cond"}],
            regime="上升趋势")
    _insert(conn, target="B", stance="看多", ref=10.0, settle_price=9.0,
            result="miss", rules=[{"name": "rsi", "side": "cond"}],
            regime="上升趋势")
    conn.execute("UPDATE ledger SET settle_state='settled' WHERE target='B'")
    _insert(conn, target="C", stance="看多", ref=10.0,
            settle_date="2026-12-15", status="open", settle_price=None,
            result="hit", settle_state="pending",
            rules=[{"name": "rsi", "side": "cond"}])
    _insert(conn, target="D", stance="看多", ref=10.0, status="open",
            settle_price=None, result=None, settle_state="data_missing",
            rules=[{"name": "rsi", "side": "cond"}])
    _insert(conn, target="F", stance="看多", ref=10.0, settle_price=10.0,
            result="flat", rules=[{"name": "ma20", "side": "cond"}],
            regime="上升趋势")
    _insert(conn, target="G", stance="中性", ref=10.0, settle_price=11.0,
            result="neutral", rules=[{"name": "rsi", "side": "cond"}],
            regime="下降趋势")
    conn.commit()
    out = calibrate.calibrate(conn, as_of="2026-12-10")
    assert out["total"] == 6 and out["legacy_rows"] == 0
    assert out["states"] == {"not_triggered": 1, "hit": 1, "miss": 1,
                             "pending": 1, "data_missing": 1, "undetermined": 1}
    assert out["rows"] == 2 and out["hit_rate"] == 0.5
    rsi = out["per_rule"]["rsi"]
    assert rsi["n"] == 2 and rsi["correct"] == 1 and rsi["wrong"] == 1
    assert rsi["accuracy"] == 0.5
    assert rsi["states"] == {"not_triggered": 2, "hit": 1, "miss": 1,
                             "pending": 1, "data_missing": 1, "undetermined": 0}
    ma20 = out["per_rule"]["ma20"]
    assert ma20["n"] == 1 and ma20["correct"] == 1 and ma20["wrong"] == 0
    assert ma20["states"]["undetermined"] == 1
    assert set(out["low_sample"]) == {"ma20", "rsi"}
    assert out["by_regime"]["上升趋势"]["rows"] == 2
    assert out["by_regime"]["上升趋势"]["hit_rate"] == 0.5
    assert out["by_regime"]["未知"]["rows"] == 0
    assert out["by_regime"]["下降趋势"]["rows"] == 0


def test_calibrate_rule_direction_uses_actual_price_not_stance():
    conn = _mem()
    _insert(conn, target="A", stance="看多", ref=10.0, settle_price=11.0,
            result="hit", rules=[{"name": "rsi", "side": "refute"},
                                 {"name": "ma20", "side": "cond"}])
    _insert(conn, target="B", stance="看空", ref=10.0, settle_price=9.0,
            result="hit", rules=[{"name": "rsi", "side": "cond"},
                                 {"name": "ma20", "side": "refute"}])
    _insert(conn, target="C", stance="看空", ref=10.0, settle_price=11.0,
            result="miss", rules=[{"name": "rsi", "side": "refute"},
                                  {"name": "ma20", "side": "cond"}])
    _insert(conn, target="D", stance="看多", ref=10.0, settle_price=9.0,
            result="miss", rules=[{"name": "rsi", "side": "cond"}])
    conn.commit()
    out = calibrate.calibrate(conn, as_of="2026-12-10")
    assert out["rows"] == 4 and out["hit_rate"] == 0.5
    rsi = out["per_rule"]["rsi"]
    assert rsi["n"] == 4 and rsi["correct"] == 0 and rsi["wrong"] == 4
    assert rsi["accuracy"] == 0.0
    ma20 = out["per_rule"]["ma20"]
    assert ma20["n"] == 3 and ma20["correct"] == 3 and ma20["wrong"] == 0
    assert ma20["accuracy"] == 1.0
    assert "rsi" in out["low_sample"] and "ma20" in out["low_sample"]


def test_calibrate_legacy_aliases_and_missing_prices():
    conn = _mem()
    _insert(conn, target="A", stance="偏多", ref=None, settle_price=None,
            result="对", settle_state=None,
            rules=[{"name": "rsi", "side": "cond"}])
    _insert(conn, target="B", stance="偏空", ref=None, settle_price=None,
            result="错", settle_state=None,
            rules=[{"name": "rsi", "side": "cond"}])
    _insert(conn, target="C", stance="看多", ref=None, settle_price=None,
            result="无参考价", settle_state=None,
            rules=[{"name": "rsi", "side": "cond"}])
    _insert(conn, target="D", stance="看多", ref=None, settle_price=None,
            result="中性", settle_state=None,
            rules=[{"name": "rsi", "side": "cond"}])
    conn.commit()
    out = calibrate.calibrate(conn, as_of="2026-12-10")
    assert out["legacy_rows"] == 4 and out["total"] == 4
    assert out["states"]["hit"] == 1 and out["states"]["miss"] == 1
    assert out["states"]["data_missing"] == 1 and out["states"]["undetermined"] == 1
    assert out["rows"] == 2 and out["hit_rate"] == 0.5
    rsi = out["per_rule"]["rsi"]
    assert rsi["n"] == 2 and rsi["correct"] == 2 and rsi["accuracy"] == 1.0
    assert out["by_regime"] == {"未知": calibrate.calibrate(
        conn, as_of="2026-12-10")["by_regime"]["未知"]}


def test_calibrate_as_of_and_min_ts_filter_future():
    conn = _mem()
    for target, created in (("A", "2026-11-30 09:00:00"),
                            ("B", "2026-12-05 09:00:00"),
                            ("C", "2026-12-05 14:00:00"),
                            ("D", "2026-12-11 09:00:00")):
        _insert(conn, target=target, created=created, settle_date="2026-12-09")
    conn.commit()
    assert calibrate.calibrate(conn, as_of="2026-12-10")["total"] == 3
    assert calibrate.calibrate(conn, min_ts="2026-12-05",
                               as_of="2026-12-10")["total"] == 2
    assert calibrate.calibrate(conn, min_ts="2026-12-05 10:00:00",
                               as_of="2026-12-10")["total"] == 1
    assert calibrate.calibrate(conn, min_ts="2026-12-05",
                               as_of="2026-12-04")["total"] == 0


def test_calibrate_by_regime():
    conn = _mem()
    _insert(conn, target="A", settle_price=11.0, result="hit",
            regime="上升趋势")
    _insert(conn, target="B", settle_price=9.0, result="miss",
            regime="上升趋势")
    _insert(conn, target="C", stance="看空", settle_price=9.0, result="hit",
            regime="下降趋势")
    _insert(conn, target="D", settle_price=11.0, result="hit")
    conn.commit()
    out = calibrate.calibrate(conn, as_of="2026-12-10")
    assert out["rows"] == 4
    assert out["by_regime"]["上升趋势"]["rows"] == 2
    assert out["by_regime"]["上升趋势"]["hit_rate"] == 0.5
    assert out["by_regime"]["下降趋势"]["rows"] == 1
    assert out["by_regime"]["下降趋势"]["hit_rate"] == 1.0
    assert out["by_regime"]["未知"]["rows"] == 1
    assert out["by_regime"]["未知"]["hit_rate"] == 1.0


def test_calibrate_prior_weights_clip_and_low_sample():
    conn = _mem()
    for _ in range(8):
        _insert(conn, target="A", settle_price=11.0, result="hit",
                rules=[{"name": "rsi", "side": "cond"}])
    for _ in range(4):
        _insert(conn, target="B", settle_price=11.0, result="hit",
                rules=[{"name": "ma20", "side": "cond"}])
    for _ in range(8):
        _insert(conn, target="C", settle_price=9.0, result="miss",
                rules=[{"name": "pct5", "side": "cond"}])
    _insert(conn, target="D", stance="中性", settle_price=11.0,
            result="neutral", rules=[{"name": "sma60", "side": "cond"}])
    conn.commit()
    out = calibrate.calibrate(conn, as_of="2026-12-10")
    assert out["rows"] == 20 and out["hit_rate"] == 0.6
    rsi = out["per_rule"]["rsi"]
    assert rsi["n"] == 8 and rsi["accuracy"] == 1.0
    assert rsi["shrunk"] == 0.75 and rsi["weight"] == 1.5
    ma20 = out["per_rule"]["ma20"]
    assert ma20["n"] == 4 and ma20["shrunk"] == 0.667
    assert ma20["weight"] == 1.333
    pct5 = out["per_rule"]["pct5"]
    assert pct5["n"] == 8 and pct5["wrong"] == 8 and pct5["accuracy"] == 0.0
    assert pct5["weight"] == 0.5
    sma60 = out["per_rule"]["sma60"]
    assert sma60["n"] == 0 and sma60["accuracy"] is None
    assert "sma60" not in out["suggested_weights"]
    assert set(out["low_sample"]) == {"ma20", "sma60"}
    assert out["suggested_weights"]["rsi"] == 1.5
    assert out["suggested_weights"]["ma20"] == 1.333
    assert out["applicable_weights"] == {"rsi": 1.5, "pct5": 0.5}
    assert out["prior"] == {"alpha": 4.0, "beta": 4.0, "n0": 8.0}


def test_render_table_and_cli_calibrate_json():
    conn = _mem()
    _insert(conn, target="A", rules=[{"name": "rsi", "side": "cond"}])
    conn.commit()
    out = calibrate.calibrate(conn, as_of="2026-12-10")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        suggested = calibrate.render_table(out)
    text = buf.getvalue()
    for label in ("未触发", "已触发且正确", "已触发且错误", "尚未到期",
                  "数据缺失", "无法判断"):
        assert label in text
    assert "低样本" in text and suggested == out["suggested_weights"]

    buf = io.StringIO()
    orig = desk.store.connect
    desk.store.connect = lambda: conn
    try:
        with contextlib.redirect_stdout(buf):
            desk.cmd_calibrate(SimpleNamespace(apply=False, json=True,
                                               min_ts=None, as_of="2026-12-10"))
    finally:
        desk.store.connect = orig
    payload = json.loads(buf.getvalue())
    assert payload["rows"] == 1 and payload["as_of"] == "2026-12-10"


def test_cli_review_offline():
    conn = _mem()
    _insert(conn, target="etf:510300", status="open", settle_price=None,
            result=None, settle_state="pending")
    _kline(conn, "etf:510300", "2026-12-05", 11.0)
    conn.commit()
    buf = io.StringIO()
    orig = desk.store.connect
    desk.store.connect = lambda: conn
    try:
        with contextlib.redirect_stdout(buf):
            desk.cmd_review(SimpleNamespace(target=None, as_of="2026-12-05",
                                            refresh=False))
    finally:
        desk.store.connect = orig
    text = buf.getvalue()
    assert "结算完成" in text and "完成结算 1 条" in text
    assert "结果 对" in text
    assert conn.execute("SELECT status FROM ledger").fetchone()[0] == "settled"


def test_cli_calibrate_apply_writes_only_sufficient_samples():
    conn = _mem()
    for _ in range(8):
        _insert(conn, target="A", settle_price=11.0, result="hit",
                rules=[{"name": "rsi", "side": "cond"}])
    for _ in range(4):
        _insert(conn, target="B", settle_price=11.0, result="hit",
                rules=[{"name": "ma20", "side": "cond"}])
    conn.commit()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfg_path = root / "config.json"
        cfg_path.write_text(json.dumps({"rule_weights": {"old": 1.1}}),
                            encoding="utf-8")
        orig_connect = desk.store.connect
        orig_cfg = desk.store.cfg_path
        orig_file = desk.__file__
        desk.store.connect = lambda: conn
        desk.store.cfg_path = lambda: str(cfg_path)
        desk.__file__ = str(root / "desk.py")
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                desk.cmd_calibrate(SimpleNamespace(apply=True, json=False,
                                                   min_ts=None, as_of="2026-12-10"))
            assert json.loads((root / "config.json").read_text(encoding="utf-8"))[
                "rule_weights"] == {"rsi": 1.5}

            conn2 = _mem()
            desk.store.connect = lambda: conn2
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                desk.cmd_calibrate(SimpleNamespace(apply=True, json=False,
                                                   min_ts=None, as_of="2026-12-10"))
            assert "未写入" in buf2.getvalue()
            assert json.loads((root / "config.json").read_text(encoding="utf-8"))[
                "rule_weights"] == {"rsi": 1.5}
        finally:
            desk.store.connect = orig_connect
            desk.store.cfg_path = orig_cfg
            desk.__file__ = orig_file


def main():
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in fns:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001
            failed.append((name, e))
            print(f"FAIL {name}: {e!r}")
    print(f"\n{len(fns) - len(failed)}/{len(fns)} 通过")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
