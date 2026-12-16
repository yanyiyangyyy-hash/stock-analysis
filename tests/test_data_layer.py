# -*- coding: utf-8 -*-
"""阶段2 / v2.x 数据层回归测试（纯逻辑，无网络）。
运行：python3 tests/test_data_layer.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

from core import analysis, data, indicators  # noqa: E402
from data import database, normalization, quality, repository  # noqa: E402
from data.providers import gateway  # noqa: E402
from data.providers.util import ProviderError  # noqa: E402


def _mem():
    conn = sqlite3.connect(":memory:")
    conn.executescript(database._SCHEMA)
    return conn


def _k(i, o=10.0, h=10.5, l=9.8, c=10.2, v=1000.0, amt=10.0, pct=2.0,
       date=None, adj="qfq", src="eastmoney"):
    return {"trade_date": date or f"2026-12-{i:02d}", "open": o, "high": h, "low": l,
            "close": c, "volume": v, "amount": amt, "pct": pct,
            "source": src, "adjustment": adj, "fetched_at": "2026-12-15 22:00:00"}


# ---------- 标准化 ----------

def test_normalization_kline():
    raw = [_k(2, amt=None, pct=None), _k(1), _k(1, h=9.0)]
    out = normalization.normalize_kline(raw, "etf:x", source="tencent",
                                        adjustment="qfq", fetched_at="t")
    rows = out["rows"]
    codes = [i["code"] for i in out["issues"]]
    assert "duplicate_date" in codes and "missing_amount" in codes
    assert "bad_ohlc" in codes and "missing_ohlc" not in codes
    assert [r["trade_date"] for r in rows] == ["2026-12-01", "2026-12-02"]
    assert rows[-1]["volume"] == 1000.0 and rows[-1]["amount"] is None
    assert rows[0]["pct"] == 2.0
    # 缺失 pct 按相邻收盘补齐（首根无前值保持 None）
    assert rows[-1]["pct"] == 0.0


def test_normalization_quote_missing_none():
    q = normalization.normalize_quote({"name": "X", "price": 1.2, "pct": None,
                                       "main_inflow": None}, source="sina",
                                      fetched_at="t")
    assert q["price"] == 1.2 and q.get("main_inflow") is None
    assert q["source"] == "sina" and q["fetched_at"] == "t"


def test_num_helper():
    assert normalization.num("") is None and normalization.num(None) is None
    assert normalization.num("-") is None and normalization.num(float("nan")) is None
    assert normalization.num("3.5") == 3.5 and normalization.num(0) == 0


# ---------- 质量检查与评分 ----------

def test_kline_checks_and_score():
    rows = normalization.normalize_kline(
        [_k(1), _k(2, o=12.0, h=11.0), _k(3, pct=45.0),
         _k(4, v=0)], "etf:x", source="eastmoney", adjustment="qfq",
        fetched_at="t")["rows"]
    chk = quality.kline_checks(rows)
    assert chk["counts"]["bad_ohlc"] == 1
    assert chk["counts"]["pct_anomaly"] == 1
    assert chk["counts"]["volume_anomaly"] == 1
    assert chk["completeness"] <= 1.0
    rep = quality.kline_score(rows, source="eastmoney",
                              expected_last="2026-12-10")
    assert rep["scope"] == "kline" and 0 <= rep["score"] <= 100
    assert rep["grade"] in ("A", "B", "C", "D")
    assert set(rep["components"]) == {"completeness", "timeliness",
                                       "consistency", "reliability"}
    dup = normalization.normalize_kline(
        [_k(1), _k(1)], "etf:x", source="eastmoney", adjustment="qfq",
        fetched_at="t")
    assert any(i["code"] == "duplicate_date" for i in dup["issues"])


def test_quote_score_source_conflict():
    rep = quality.quote_score({"price": 11.0, "prev_close": 10.0, "open": 10.0,
                               "high": 11.0, "low": 10.0, "vol": 1, "amount": 1,
                               "pct": 10.0, "ts": "2026-12-10 10:00:00"},
                              source="eastmoney", kline_last=10.0,
                              now=1.0)
    codes = [i["code"] for i in rep["issues"]]
    assert "source_conflict" in codes
    assert rep["score"] < 100


# ---------- 迁移 ----------

def test_migrate_old_schema(tmpdir=None):
    conn = sqlite3.connect(":memory:")
    conn.executescript(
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
    applied = database.migrate(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(kline)").fetchall()}
    assert {"source", "adjustment", "fetched_at"} <= cols
    assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
    assert any(a.startswith("kline.source") for a in applied)
    again = database.migrate(conn)
    assert again == [f"user_version:{database.SCHEMA_VERSION}->{database.SCHEMA_VERSION}"] \
        or not any(a.startswith("kline.source") for a in again)
    database.connect  # 仅确认导出存在


# ---------- 网关降级 ----------

def test_gateway_kline_fallback_and_failures():
    calls = []

    def em_fail(*a, **k):
        calls.append("em")
        raise ProviderError("failed", "boom")

    def tx_ok(typ, code, n=60, adjustment="qfq", tries=3):
        calls.append("tx")
        return ([_k(1), _k(2)], "测试名称")

    old = (gateway._em.kline, gateway._tc.kline)
    gateway._em.kline, gateway._tc.kline = em_fail, tx_ok
    try:
        res = gateway.kline("etf", "123456", n=2)
        assert res.status == "ok_fallback" and res.provider == "tencent"
        assert calls == ["em", "tx"]
        assert [a["status"] for a in res.attempts] == ["failed", "ok"]
        assert res.data["rows"][0]["source"] == "tencent"
        assert res.data["rows"][0]["adjustment"] == "qfq"

        def tx_empty(*a, **k):
            return ([], "")

        gateway._tc.kline = tx_empty
        res2 = gateway.kline("etf", "123456", n=2)
        assert res2.status == "empty" and not res2.ok

        gateway._tc.kline = tx_ok
        res3 = gateway.kline("board", "BK1", n=2)
        assert res3.status == "failed" and not res3.ok
    finally:
        gateway._em.kline, gateway._tc.kline = old


def test_gateway_quote_chain():
    old = (gateway._em.quote, gateway._tc.quote, gateway._sina.quote, gateway._em.kline,
           gateway._tc.kline)
    gateway._tc.kline = old[4]
    gateway._em.kline = old[3]
    gateway._em.quote = lambda *a, **k: (_ for _ in ()).throw(ProviderError("failed", "x"))
    gateway._tc.quote = lambda *a, **k: {}
    gateway._sina.quote = lambda *a, **k: {"name": "测试", "price": 1.5,
                                           "pct": 0.5, "prev_close": 1.49,
                                           "open": 1.49, "high": 1.5, "low": 1.48,
                                           "vol": 10, "amount": 2, "ts": "t"}
    try:
        res = gateway.quote("etf", "123456")
        assert res.status == "ok_fallback" and res.provider == "sina"
        assert [a["provider"] for a in res.attempts] == ["eastmoney", "tencent", "sina"]
        assert res.data["price"] == 1.5 and res.data["source"] == "sina"
    finally:
        gateway._em.quote, gateway._tc.quote, gateway._sina.quote = old[0], old[1], old[2]
        gateway._em.kline, gateway._tc.kline = old[3], old[4]


# ---------- 仓储：复权口径不混用 + 记录 source ----------

def test_repository_write_kline_adjustment_switch():
    conn = _mem()
    n, rep = repository.write_kline(conn, "etf", "123456", [_k(1), _k(2)],
                                    source="eastmoney", adjustment="qfq")
    assert n == 2 and not rep
    rows = repository.read_kline(conn, "etf:123456")
    assert rows[0]["source"] == "eastmoney" and rows[0]["adjustment"] == "qfq"

    n2, rep2 = repository.write_kline(conn, "etf", "123456", [_k(3, adj="hfq")],
                                      source="tencent", adjustment="hfq")
    assert n2 == 1 and rep2
    rows2 = repository.read_kline(conn, "etf:123456")
    assert [r["date"] for r in rows2] == ["2026-12-03"]
    assert {r["adjustment"] for r in rows2} == {"hfq"}
    assert rows2[0]["source"] == "tencent"


def test_repository_fetch_kline_cached_no_network():
    conn = _mem()
    repository.write_kline(conn, "etf", "123456",
                           [_k(1, date="2026-12-10"), _k(2, date="2026-12-11")],
                           source="eastmoney", adjustment="qfq")
    # 指数日历决定期望最后交易日
    repository.write_kline(conn, "idx", "sh000001",
                           [_k(1, date="2026-12-10"), _k(2, date="2026-12-11")],
                           source="eastmoney", adjustment="qfq")
    old = gateway.kline
    gateway.kline = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应联网"))
    try:
        rows, meta = repository.fetch_kline(conn, "etf", "123456", n=2)
        assert meta["status"] == "cached" and meta["refreshed"] is False
        assert len(rows) == 2
    finally:
        gateway.kline = old


def test_repository_quality_report_and_summary():
    conn = _mem()
    repository.save_quality(conn, "kline", "etf:1",
                            {"status": "ok", "score": 45.0, "grade": "D",
                             "source": "tencent", "issues": [{"code": "bad_ohlc",
                                                               "detail": "O/H/L/C 异常"}]})
    assert conn.execute("SELECT COUNT(*) FROM quality_reports").fetchone()[0] == 1
    res = gateway.FetchResult(status="ok_fallback", provider="tencent", attempts=[
        {"provider": "eastmoney", "status": "failed", "detail": "boom"},
        {"provider": "tencent", "status": "ok", "detail": ""}], note="切换")
    repository.record_result(conn, "kline", "etf:1", res)
    summ = repository.quality_summary(conn, "1970-01-01 00:00:00")
    assert summ["n_reports"] == 1 and summ["min_score"] == 45.0
    assert any("C" in w or "D" in w for w in summ["warnings"])
    assert any(f["status"] == "ok_fallback" for f in summ["fetches"])
    assert summ["reports"][0]["issues"][0]["code"] == "bad_ohlc"


# ---------- 缺失不当作 0 ----------

def test_update_quote_missing_is_none():
    conn = _mem()
    old = data.sources.fetch_quote_em
    data.sources.fetch_quote_em = lambda typ, code, tries=7: {
        "name": "测试", "price": 1.5, "pct": 0.5, "prev_close": 1.49,
        "open": 1.49, "high": 1.5, "low": 1.48, "ts": "2026-12-10 10:00:00",
        "source": "eastmoney", "fetched_at": "2026-12-10 10:00:00"}
    try:
        q = data.update_quote(conn, "etf", "123456")
        assert q["price"] == 1.5
        assert q.get("main_inflow") is None
        row = conn.execute("SELECT price FROM quote WHERE type='etf' AND code='123456'").fetchone()
        assert row[0] == 1.5
        row2 = conn.execute("SELECT data FROM quote WHERE type='etf' AND code='123456'").fetchone()
        import json
        payload = json.loads(row2[0])
        assert payload["main5d"] == []
        assert payload["limit_up"] is None and payload["vol"] is None
        # 质量报告已落库（quote）
        qs = conn.execute("SELECT scope,status FROM quality_reports").fetchall()
        assert ("quote", "ok") in qs
    finally:
        data.sources.fetch_quote_em = old


def test_judge_market_missing_not_zero():
    # judge_market 缺失成交额/资金流时应不计分而非当作 0 亿净流出
    from core import compose
    facts = {"market": {"temperature": {"score": 40, "up_ratio": 50, "limit_up": 20,
                                         "limit_down": 10, "total_amount": None,
                                         "main_inflow": None, "zt": None},
                         "idx_rows": [{"code": "sh000001", "indicators": {},
                                       "quote": {}, "kline": []},
                                      {"code": "sz399006", "indicators": {},
                                       "quote": {}, "kline": []}],
                         "amount_live": None, "amount_est": None},
             "history": None, "target": {"quote": {}, "kline": []}}
    j = compose.judge_market(facts)
    assert j["lean"] in ("偏多", "偏空", "中性")
    assert not any("净流出 0 亿" in s for s in j["refutes"])


def test_summarize_empty_kline():
    assert indicators.summarize([]) == {} and indicators.summarize(None) == {}


def test_analysis_market_missing_none():
    conn = _mem()
    conn.execute("INSERT INTO snapshot(date,type,code,price,pct,amount,main_inflow) "
                 "VALUES('2026-12-10','stock','600000',10,1,100,NULL)")
    conn.execute("INSERT INTO snapshot(date,type,code,price,pct,amount,main_inflow) "
                 "VALUES('2026-12-10','stock','600001',10,-1,50,3)")
    conn.commit()
    t = analysis.market_temperature(conn)
    assert t["total_amount"] == 150.0
    assert t["main_inflow"] == 3.0
    assert t["missing"]["main_inflow"] == 1


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
