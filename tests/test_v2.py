# -*- coding: utf-8 -*-
"""v2.0 回归测试（纯逻辑，无网络）。
运行：python3 tests/test_v2.py   （或 pytest tests/ —— 函数式断言两种方式兼容）
"""
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

from core import calibrate, events, quality, screen, store  # noqa: E402


def _mem_conn():
    conn = sqlite3.connect(":memory:")
    conn.executescript(store._SCHEMA)
    return conn


# ---------- 用例 ----------

def test_board_of():
    assert screen.board_of("600584") == "main"
    assert screen.board_of("000001") == "main"
    assert screen.board_of("300750") == "chinext"
    assert screen.board_of("301269") == "chinext"
    assert screen.board_of("688981") == "star"
    assert screen.board_of("920123") == "bse"


def test_buy_total_and_lots():
    bt = screen.buy_total(10.0)          # 1000 股款 + 5 佣金 + 0.01 过户
    assert bt == 1005.01
    assert screen.buy_total(6.60) == 665.01   # 660 + 5 + 0.0066
    assert screen.buy_total(3.00) == 305.00   # 300 + 5 + 0.003 → 305.00
    # 2000 元预算：10 元股 1 手可买，20 元股不可买
    assert screen.buy_total(10.0) <= 2000
    assert screen.buy_total(20.0) > 2000


def test_roundtrip_fee():
    # 10 元股：双边佣金 10 + 双边过户 0.02 + 印花税 0.5
    assert screen.roundtrip_fee(10.0) == 10.52


def test_screen_pipeline_offline():
    members = [
        {"code": "600001", "name": "甲", "price": 9.9, "pct": 3.0,
         "amount": 5.0, "pe": 30, "mktcap": 200, "main_inflow": 0.1, "turnover": 2.0},
        {"code": "300002", "name": "乙", "price": 8.0, "pct": 5.0,
         "amount": 4.0, "pe": -10, "mktcap": 100, "main_inflow": 0.2, "turnover": 3.0},
        {"code": "688003", "name": "丙", "price": 9.0, "pct": 8.0,
         "amount": 6.0, "pe": 40, "mktcap": 300, "main_inflow": 0.3, "turnover": 4.0},
        {"code": "600004", "name": "ST丁", "price": 5.0, "pct": 9.9,
         "amount": 2.0, "pe": 5, "mktcap": 50, "main_inflow": 0, "turnover": 1.0},
    ]
    real_conn = store.connect

    def fake_connect():
        return _mem_conn()

    store.connect = fake_connect
    screen.sources.board_lookup = lambda conn, name, max_results=3: [
        ("BK0001", "测试板块", "industry")]
    screen.sources.fetch_board_members = lambda code, topn=None, tries=2: members
    screen._kline_factors = lambda code: {}
    try:
        rows, params = screen.screen(sector="测试板块", budget=2000, boards="main", topn=5)
        codes = [r["code"] for r in rows]
        assert "688003" not in codes, "科创板不应出现在 main 权限里"
        assert "300002" not in codes, "创业板不应出现在 main 权限里"
        assert "600004" not in codes, "ST 应被剔除"
        assert codes == ["600001"], f"只剩主板且预算内一只，得到 {codes}"
        r = rows[0]
        assert r["buy_total"] == screen.buy_total(9.9)
        assert r["lots"] == int(2000 // r["buy_total"])
        assert params["n_pool"] == 1
    finally:
        store.connect = real_conn


def test_quality_session_elapsed():
    import datetime
    t = lambda h, m: datetime.datetime(2026, 12, 4, h, m)
    assert quality.session_elapsed(t(10, 0)) == 30
    assert quality.session_elapsed(t(11, 30)) == 120
    assert quality.session_elapsed(t(12, 0)) == 120
    assert quality.session_elapsed(t(14, 30)) == 210
    assert quality.session_elapsed(t(15, 0)) == 240
    assert quality.session_elapsed(t(17, 0)) == 240


def test_quality_amount_estimate():
    assert quality.estimate_full_amount(10000, 120) == 20000
    assert quality.estimate_full_amount(10000, 10) is None  # 早盘不足 20 分钟
    assert quality.estimate_full_amount(10000, 240) == 10000


def test_events_add_list_match():
    conn = _mem_conn()
    eid = events.add_event(conn, "2026-12-03 09:00", "AI 密码学事件", url="https://x",
                           source="test", actors="NSA,Anthropic",
                           themes="网络安全,量子科技", polarity=1, confidence=0.8,
                           summary="test summary")
    assert eid > 0
    rows = events.list_events(conn, date="2026-12-03")
    assert len(rows) == 1 and rows[0]["title"] == "AI 密码学事件"
    hit = events.match_events(conn, "网络安全", code=None)
    assert any(e["id"] == eid for e in hit)
    miss = events.match_events(conn, "白酒")
    assert not any(e["id"] == eid for e in miss)


def test_calibrate_shrink():
    conn = _mem_conn()
    rules = [{"name": "rsi", "side": "cond"}, {"name": "ma20", "side": "refute"}]
    for _ in range(4):  # 4 看多命中：rsi 全对、ma20 全错
        conn.execute(
            "INSERT INTO ledger(created,target,stance,ref_price,status,settle_price,"
            "result,rules) VALUES(?,?,?,?,?,?,?,?)",
            ("2026-12-01", "board:BK0001", "看多", 1.0, "settled", 1.2, "hit",
             json.dumps(rules)))
    conn.commit()
    out = calibrate.calibrate(conn)
    assert out["rows"] == 4 and out["hit_rate"] == 1.0
    rsi = out["per_rule"]["rsi"]
    assert rsi["n"] == 4 and rsi["accuracy"] == 1.0
    assert rsi["shrunk"] < 1.0, "4 样本应被向 0.5 收缩"
    assert abs(rsi["weight"] - 1.333) < 0.001, f"权重应为收缩后线性映射，得到 {rsi['weight']}"
    assert "rsi" in out["low_sample"], "n=4 < n0=8 应标记低样本"
    ma20 = out["per_rule"]["ma20"]
    assert ma20["accuracy"] == 0.0


def test_judge_sector_synthetic():
    from core.compose import judge_sector
    facts = {
        "sector": {"kline": [{"close": 880}],
                   "quote": {"price": 900.0, "pct": 1.2},
                   "indicators": {"last": 900.0, "ma20": 850.0, "ma60": 860.0,
                                  "rsi14": 62, "pct_5d": 4.1,
                                  "trend": "多头排列", "trend_score": 2},
                   "zt": {"up_ratio": 62, "limit_up": 6, "limit_down": 0},
                   "list": {"main_inflow": 1.5, "leader_lbc": 3, "leader": "拓维信息"},
                   "theme_boards": [], "sh_pct": 0.2},
        "history": {"win_rate": 60.0, "n": 5, "similar": []},
    }
    j = judge_sector(facts)
    assert j["lean"] == "偏多" and j["score"] == 6
    assert len(j["rules"]) == 9
    names = [r["name"] for r in j["rules"]]
    assert "ma2060" in names and "history" in names
    # 缺数据必须安全返回
    j2 = judge_sector({})
    assert j2["lean"] == "数据不足" and j2["score"] == 0


# ---------- 新闻客户端用例（离线，不联网） ----------

def _news_target():
    return {"typ": "stock", "code": "600584", "name": "长电科技"}


def test_newsclient_read_file():
    from core import newsclient
    data = {"schema": "newsfeed/1", "query": ["长电科技"],
            "asof": "2026-12-05 23:20", "status": "ok",
            "providers": ["eastmoney_search"], "note": "",
            "items": [
                {"title": "A 公司发布新品", "date": "2026-12-04 17:31",
                 "source": "s", "url": "u", "summary": "x"},
                {"title": "B 公司公告", "date": "", "source": "", "url": "", "summary": ""},
            ]}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "news.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        out = newsclient.fetch(_news_target(), path=str(p))
    assert out["status"] == "ok" and out["via"] == "file"
    assert len(out["items"]) == 2 and out["items"][0]["title"] == "A 公司发布新品"
    assert out["providers"] == ["eastmoney_search"]


def test_newsclient_bad_json():
    from core import newsclient
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "bad.json"
        p.write_text("not json{{{", encoding="utf-8")
        out = newsclient.fetch(_news_target(), path=str(p))
    assert out["status"] == "failed" and out["note"]


def test_newsclient_missing_file():
    from core import newsclient
    out = newsclient.fetch(_news_target(), path="/nonexistent/news.json")
    assert out["status"] == "failed" and "不存在" in out["note"]


def test_newsclient_cli_missing():
    from core import newsclient
    out = newsclient.fetch(_news_target(), cfg={"cli": "/nonexistent/news.py", "timeout": 5})
    assert out["status"] == "off" and "未找到" in out["note"]


def test_newsclient_timeout():
    from core import newsclient
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "slow_news.py"
        p.write_text("import time\ntime.sleep(2)\nprint('{}')\n", encoding="utf-8")
        out = newsclient.fetch(_news_target(), cfg={"cli": str(p), "timeout": 0.3, "n": 8})
    assert out["status"] == "failed" and "超时" in out["note"]


def test_newsclient_validate():
    from core import newsclient
    data = [{"title": "ok", "date": "2026-12-04 17:31"},
            {"title": "   ", "date": "x"}, {"no_title": 1}]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "n.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        out = newsclient.fetch(_news_target(), path=str(p))
    assert len(out["items"]) == 1 and out["items"][0]["title"] == "ok"
    assert out["providers"] == ["injected"]


def test_news_queries():
    from core import newsclient
    assert newsclient.build_queries(_news_target()) == ["长电科技"]
    q = newsclient.build_queries({"typ": "etf", "code": "159801", "name": "芯片ETF广发",
                                  "theme": "半导体"})
    assert len(q) <= 2 and "芯片ETF广发" in q and "半导体" in q
    q2 = newsclient.build_queries({"typ": "idx", "code": "sh000001", "name": "上证指数"})
    assert q2 and len(q2) <= 2 and "A股" in q2


def test_judge_ignores_news():
    from core.compose import judge
    base = {"target": {"kline": [{"close": 1.0}], "quote": {"price": 1.0},
                       "indicators": {}},
            "market": {}, "theme": {"rows": []}, "compare": {"rows": []},
            "history": None, "portfolio": None}
    a = dict(base, news={"target": [], "market": [], "status": "off"})
    b = dict(base, news={"target": [], "market": [], "status": "ok",
                         "items": [{"title": "利好"}]})
    assert json.dumps(judge(a), ensure_ascii=False, sort_keys=True, default=str) == \
           json.dumps(judge(b), ensure_ascii=False, sort_keys=True, default=str)


def test_event_from_news():
    """P2：newsfeed/1 items → 事件库（幂等 + 校验）。"""
    from core import events, newsclient
    payload = {"schema": "newsfeed/1", "status": "ok",
               "items": [
                   {"title": "长电科技发布 XDIPE 平台", "date": "2026-12-04 17:31",
                    "source": "北京商报", "url": "https://x/1", "summary": "光电集成封装"},
                   {"title": "第二条新闻", "date": "", "url": ""},
               ]}
    path = Path(tempfile.mkdtemp()) / "n.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    items = newsclient.read_items(str(path))
    assert items["status"] == "ok" and len(items["items"]) == 2
    conn = _mem_conn()
    eid = events.from_news(items, index=0, themes="半导体", polarity=-1, conn=conn)
    assert eid == 1
    # 幂等：同 ts+title 再登记返回同一 id
    assert events.from_news(items, index=0, themes="半导体", polarity=-1, conn=conn) == 1
    row = events.list_events(conn, limit=1)[0]
    assert row["title"] == "长电科技发布 XDIPE 平台"
    assert row["source"] == "news台" and row["polarity"] == -1
    assert row["themes"] == "半导体" and row["url"] == "https://x/1"
    # 越界 / 缺标题 → ValueError
    try:
        events.from_news(items, index=5, conn=conn)
        raise AssertionError("越界未报错")
    except ValueError:
        pass
    try:
        events.from_news([{"title": "", "date": "x"}], index=0, conn=conn)
        raise AssertionError("缺标题未报错")
    except ValueError:
        pass


def test_update_quote_cache_offline():
    """C-2：盘口 60s 缓存——第二次调用不再走网络。"""
    from core import data
    calls = {"n": 0}
    fake = {"code": "159582", "name": "测试ETF", "price": 1.0, "prev_close": 0.99,
            "open": 0.99, "high": 1.01, "low": 0.98, "pct": 1.01, "iopv": None,
            "premium": None, "size": 7.4, "main5d": [], "limit_up": None,
            "limit_down": None, "vol": 1000.0, "amount": 100.0, "turnover": 1.2,
            "ts": "2026-12-15 13:30:00"}
    real_fetch = data.sources.fetch_quote_em

    def fake_fetch(typ, code, tries=7):
        calls["n"] += 1
        return fake

    data.sources.fetch_quote_em = fake_fetch
    try:
        conn = _mem_conn()
        q1 = data.update_quote(conn, "etf", "159582")
        q2 = data.update_quote(conn, "etf", "159582")
        assert calls["n"] == 1, f"缓存未生效，网络调用 {calls['n']} 次"
        assert q1["name"] == q2["name"] == "测试ETF"
    finally:
        data.sources.fetch_quote_em = real_fetch


def test_market_idx_rows_parallel_offline():
    """C-2：五大宽基并行装配——每指数一次取数、顺序与 MARKET_IDX 一致。"""
    from core import compose, data
    calls = {"kline": [], "quote": [], "fflow": []}
    real_connect = store.connect
    real_kline = data.fetch_kline
    real_quote = data.update_quote
    real_fflow = compose.sources.fetch_fflow

    def fake_connect():
        return _mem_conn()

    def fake_kline(conn, typ, code, n=60):
        calls["kline"].append(code)
        base = {"date": "2026-12-10", "open": 1.0, "high": 1.1,
                "low": 0.9, "close": 1.05, "volume": 100.0, "vol": 100.0,
                "amount": 1000.0}
        return [dict(base, date=f"2026-12-{10 + i:02d}", close=1.0 + i * 0.01)
                for i in range(n)]

    def fake_quote(conn, typ, code, tries=7):
        calls["quote"].append(code)
        return {"code": code, "name": dict(compose.MARKET_IDX)[code], "price": 1.0,
                "prev_close": 1.0, "open": 1.0, "high": 1.0, "low": 1.0,
                "pct": 0.0, "iopv": None, "premium": None, "size": None,
                "main5d": [], "limit_up": None, "limit_down": None, "vol": 0.0,
                "amount": 0.0, "turnover": 0.0, "ts": "2026-12-15 13:30:00"}

    def fake_fflow(typ, code, n=10, tries=2):
        calls["fflow"].append(code)
        return [], ""

    store.connect = fake_connect
    data.fetch_kline = fake_kline
    data.update_quote = fake_quote
    compose.sources.fetch_fflow = fake_fflow
    try:
        rows = compose._market_idx_rows(_mem_conn(), live=True, depth="deep")
        assert [r["code"] for r in rows] == [c for c, _ in compose.MARKET_IDX]
        assert len(rows) == 5 and all(len(r["kline"]) == 500 for r in rows)
        assert len(calls["kline"]) == 5 and len(calls["quote"]) == 5 \
               and len(calls["fflow"]) == 5
    finally:
        store.connect = real_connect
        data.fetch_kline = real_kline
        data.update_quote = real_quote
        compose.sources.fetch_fflow = real_fflow


def test_theme_rs_fetches_each_board_once():
    """C-2：主题 RS 预取按板块去重，每板块恰好一次。"""
    from core import compose, data
    calls = []
    real_connect = store.connect
    real_kline = data.fetch_kline

    def fake_connect():
        return _mem_conn()

    def fake_kline(conn, typ, code, n=60):
        calls.append(code)
        return [{"date": "2026-12-15", "open": 1, "high": 1, "low": 1,
                 "close": 1, "volume": 1, "amount": 1}]

    store.connect = fake_connect
    data.fetch_kline = fake_kline
    try:
        compose._theme_rs(_mem_conn(), live=True)
        uniq = {b for bs in compose.CFG["theme_board_map"].values() for b in bs}
        assert len(calls) == len(uniq), f"板块取数 {len(calls)} 次, 去重后应为 {len(uniq)}"
        assert len(set(calls)) == len(calls), "同一板块被重复取数"
    finally:
        store.connect = real_connect
        data.fetch_kline = real_kline


# ---------- 自运行器（无 pytest 时） ----------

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
