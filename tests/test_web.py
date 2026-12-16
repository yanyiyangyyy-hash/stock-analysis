# -*- coding: utf-8 -*-
"""阶段7 / 本地可视化研究台离线测试（不联网）。

运行：python3 tests/test_web.py
覆盖：WebService 只读分析与配置编辑、HTTP 路由/静态资源/错误处理、
回测服务适配、报告列表/预览/路径安全、CLI 入口；全部使用临时目录或 mock。
"""
import contextlib
import http.client
import io
import json
import math
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

import desk  # noqa: E402
import web.server as web_server  # noqa: E402
import web.service as web_service  # noqa: E402
from backtest import Bar  # noqa: E402
from core import store  # noqa: E402
from web.service import (  # noqa: E402
    NotFoundError, ServiceError, WebService, create_app,
)

ROOT = Path(__file__).resolve().parent.parent


def _service(tmp: Path | None = None) -> tuple[WebService, Path, Path, Path]:
    """临时配置 + 临时报告目录；不触碰真实 config.json/reports/。"""
    base = tmp or Path(tempfile.mkdtemp(prefix="web-test-"))
    config = base / "config.json"
    shutil.copy(ROOT / "config.example.json", config)
    reports = base / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    svc = WebService(reports_dir=reports, config_path=config, sync_compose=False)
    return svc, base, config, reports


def _expect(exc_type, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc_type:
        return
    raise AssertionError(f"应抛出 {exc_type.__name__}")


def _mem_quote_factory():
    def factory():
        conn = sqlite3.connect(":memory:")
        conn.executescript(store._SCHEMA)
        conn.execute(
            "INSERT INTO quote(date,type,code,name,price) VALUES(?,?,?,?,?)",
            ("2026-12-16", "stock", "000001", "平安银行", 10.0),
        )
        return conn
    return factory


def _bars(n=120, start=date(2024, 1, 2)):
    out = []
    for i in range(n):
        close = 10.0 + 1.2 * math.sin(i / 7.0) + i * 0.015
        open_ = close * 0.997
        high = max(open_, close) * 1.01
        low = min(open_, close) * 0.99
        out.append(Bar(
            date=(start + timedelta(days=i)).isoformat(),
            open=round(open_, 4), high=round(high, 4), low=round(low, 4),
            close=round(close, 4), volume=2_000_000.0,
        ))
    return out


class _FakeConn:
    def close(self):
        pass


# ---------- 基础与配置 ----------

def test_health_search_local_and_direct():
    svc, _base, _config, _reports = _service()
    assert svc.config_source() == "config.json"
    h = svc.health()
    assert h["stage"] == 7 and h["ok"] is True
    with mock.patch.object(web_service.store, "connect", side_effect=_mem_quote_factory()):
        local = svc.search("平安")
    assert any(i["code"] == "000001" and i["source"] == "local" for i in local["items"])
    with mock.patch.object(web_service.store, "connect", side_effect=_mem_quote_factory()):
        watch = svc.search("茅台")
    assert any(i["code"] == "600519" for i in watch["items"])
    with mock.patch.object(web_service.store, "connect", side_effect=_mem_quote_factory()):
        direct = svc.search("123456")
    assert direct["items"][0]["source"] == "direct"
    assert direct["items"][0]["target"] == "stock:123456"
    assert svc.search("")["items"] == []


def test_watchlist_add_remove_writes_only_config():
    svc, _base, config, _reports = _service()
    before = config.read_text(encoding="utf-8")
    got = svc.watchlist_add({"typ": "stock", "code": "000001", "name": "平安银行"})
    assert "000001" in [i["code"] for i in got["stock"]]
    cfg = json.loads(config.read_text(encoding="utf-8"))
    assert any(i["code"] == "000001" for i in cfg["watchlist"]["stock"])
    assert "rule_weights" in cfg
    assert config.read_text(encoding="utf-8") != before
    svc.watchlist_add({"typ": "stock", "code": "000001", "name": "平安银行2"})
    got = svc.watchlist_remove({"typ": "stock", "code": "000001"})
    assert "000001" not in [i["code"] for i in got["stock"]]
    cfg = json.loads(config.read_text(encoding="utf-8"))
    assert "000001" not in [i["code"] for i in cfg["watchlist"]["stock"]]
    _expect(NotFoundError, svc.watchlist_remove, {"typ": "stock", "code": "000001"})
    _expect(ServiceError, svc.watchlist_add, {"typ": "idx", "code": "sh000300"})
    _expect(ServiceError, svc.watchlist_add, {"typ": "stock", "code": "123"})


def test_portfolio_add_remove_and_validation():
    svc, _base, config, _reports = _service()
    got = svc.portfolio_add({"code": "510300", "name": "沪深300ETF", "cost": 4.123, "shares": 100})
    assert got["n"] == 1
    row = got["positions"][0]
    assert row["code"] == "510300" and row["shares"] == 100
    cfg = json.loads(config.read_text(encoding="utf-8"))
    assert cfg["portfolio"][0]["cost"] == 4.123
    svc.portfolio_add({"code": "510300", "name": "沪深300ETF", "cost": 4.2, "shares": 200})
    got = svc.portfolio()
    assert got["n"] == 1 and got["positions"][0]["shares"] == 200
    got = svc.portfolio_remove({"code": "510300"})
    assert got["n"] == 0
    _expect(NotFoundError, svc.portfolio_remove, {"code": "510300"})
    _expect(ServiceError, svc.portfolio_add, {"code": "510300", "cost": 0, "shares": 100})
    _expect(ServiceError, svc.portfolio_add, {"code": "510300", "cost": 1, "shares": 1.5})


# ---------- 统一分析链适配 ----------

def test_analysis_calls_compose_only():
    svc, _base, _config, _reports = _service()
    calls = {}
    facts = {"meta": {"ts": "2026-12-16"}, "target": {"kline": []}, "errors": []}

    def resolve(spec):
        return SimpleNamespace(spec=spec)

    def collect(target, depth="standard", horizon=None):
        calls["collect"] = (target, depth, horizon)
        return facts

    with mock.patch.object(web_service.store, "connect", side_effect=AssertionError("analysis 不应直连 DB")) as conn, \
            mock.patch.object(web_service.compose, "resolve_target", side_effect=resolve), \
            mock.patch.object(web_service.compose, "collect", side_effect=collect):
        got = svc.analysis("etf:510300", depth="standard", horizon="5")
    assert got == facts
    assert calls["collect"][0].spec == "etf:510300"
    assert calls["collect"][1:] == ("standard", 5)
    conn.assert_not_called()
    _expect(ServiceError, svc.analysis, "etf:510300", "bad-depth")
    _expect(ServiceError, svc.analysis, "etf:510300", "quick", "abc")
    _expect(ServiceError, svc.analysis, "foo:510300", "quick")


def test_indicator_series_uses_core_indicators():
    svc, _base, _config, _reports = _service()
    closes = [10.0 + i * 0.1 + (i % 5) for i in range(30)]
    kline = [{"date": f"2026-01-{i + 1:02d}", "open": c, "high": c + 1,
              "low": c - 1, "close": c, "vol": 1000, "amount": c * 1000,
              "pct": 0.0} for i, c in enumerate(closes)]
    facts = {
        "meta": {"name": "测试ETF", "ts": "2026-01-30"},
        "target": {"kline": kline, "indicators": {"close": closes[-1]},
                   "kline_meta": {"source": "test"}},
        "errors": [],
    }
    svc.analysis = lambda spec, depth="quick", horizon=None: facts
    got = svc.indicator_series("etf:510300")
    assert got["target"] == "etf:510300" and got["name"] == "测试ETF"
    assert got["n_bars"] == 30
    assert len(got["ma5"]) == 30 and got["ma5"][3] is None and got["ma5"][4] is not None
    assert len(got["rsi14"]) == 30
    assert len(got["macd"]["dif"]) == 30 and len(got["boll"]["upper"]) == 30
    assert got["summary"] == {"close": closes[-1]}
    # 该接口只允许单标的，market/portfolio 应被拒绝
    _expect(ServiceError, svc.indicator_series, "market")
    _expect(ServiceError, svc.indicator_series, "portfolio")


# ---------- 回测 / 报告 ----------

def _backtest_payload(**over):
    p = {
        "target": "etf:510300", "name": "测试ETF", "strategy": "ma_cross",
        "fast": 3, "slow": 5, "n": 120, "initial_cash": 100000,
        "slippage_bps": 5, "benchmark": "none", "validation": "none",
        "save_report": False,
    }
    p.update(over)
    return p


def _run_service_backtest(svc, payload, bars=None):
    bars = bars if bars is not None else _bars()
    fake_conn = _FakeConn()
    with mock.patch.object(web_service.store, "connect", return_value=fake_conn), \
            mock.patch.object(web_service, "load_bars", return_value=(bars, {"source": "test"})):
        return svc.backtest(payload)


def test_backtest_service_offline_and_validation():
    svc, _base, _config, _reports = _service()
    out = _run_service_backtest(svc, _backtest_payload())
    assert out["target"] == "etf:510300"
    assert out["target_name"] == "测试ETF"
    assert out["result"]["n_rows"] == 120
    assert out["result"]["metrics"]["initial_cash"] == 100000
    assert out["validation"] is None and out["report"] is None
    assert "不构成未来收益保证" in out["note"]

    ts = _run_service_backtest(svc, _backtest_payload(validation="time_series"))
    assert ts["validation"]["method"] == "time_series"
    assert [s["name"] for s in ts["validation"]["segments"]] == ["train", "validation", "test"]

    wf = _run_service_backtest(svc, _backtest_payload(
        validation="walk_forward", optimize=True, fast_grid="3,5", slow_grid="5,20",
        train_size=200, validation_size=30, test_size=20, step_size=20, n=500,
    ), bars=_bars(500))
    assert wf["validation"]["method"] == "walk_forward"
    assert len(wf["validation"]["folds"]) > 0
    assert wf["validation"]["folds"][0]["params"]
    assert wf["validation"]["folds"][0]["selection"]["candidates"] > 0

    _expect(ServiceError, _run_service_backtest, svc,
            _backtest_payload(optimize=True, validation="none"))
    _expect(ServiceError, _run_service_backtest, svc,
            _backtest_payload(validation="walk_forward", optimize=True))
    _expect(ServiceError, _run_service_backtest, svc,
            _backtest_payload(fast=20, slow=5))
    _expect(ServiceError, _run_service_backtest, svc,
            _backtest_payload(validation="walk_forward", optimize=True,
                              fast_grid="3,5", slow_grid="10,20",
                              validation_size=0))


def test_backtest_service_saves_docx_report():
    svc, _base, _config, reports = _service()
    out = _run_service_backtest(svc, _backtest_payload(save_report=True))
    assert out["report"].startswith("回测-web-etf-510300-")
    p = reports / out["report"]
    assert p.is_file() and p.suffix == ".docx"
    assert p.stat().st_size > 1000


def test_report_listing_preview_and_path_safety():
    svc, _base, _config, reports = _service()
    (reports / "a.md").write_text("# 测试报告\n内容", encoding="utf-8")
    (reports / "b.json").write_text('{"x": 1}', encoding="utf-8")
    (reports / "ignore.exe").write_bytes(b"x")
    names = {i["name"] for i in svc.list_reports()}
    assert {"a.md", "b.json"} <= names and "ignore.exe" not in names
    pv = svc.preview_report("a.md")
    assert pv["kind"] == "md" and "测试报告" in pv["preview"]
    _expect(NotFoundError, svc.preview_report, "../config.json")
    _expect(NotFoundError, svc.preview_report, "missing.md")
    _expect(NotFoundError, svc.preview_report, "a.exe")
    _expect(NotFoundError, svc.report_path, "/etc/passwd")


# ---------- HTTP 服务 ----------

@contextlib.contextmanager
def _serve(svc):
    server = web_server.create_server("127.0.0.1", 0, service=svc, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        return r.status, dict(r.getheaders()), data
    finally:
        c.close()


def test_http_static_health_and_analysis_route():
    svc, _base, _config, _reports = _service()

    def fake_analysis(spec, depth="quick", horizon=None):
        return {"meta": {"name": "模拟"}, "target": {"kline": []},
                "errors": [], "_seen": [spec, depth, horizon]}

    svc.analysis = fake_analysis
    with _serve(svc) as port:
        status, headers, body = _req(port, "GET", "/")
        assert status == 200 and "投研分析台" in body.decode("utf-8")
        status, headers, body = _req(port, "HEAD", "/")
        assert status == 200 and int(headers.get("Content-Length", "0")) > 1000
        status, headers, body = _req(port, "GET", "/api/health")
        payload = json.loads(body.decode("utf-8"))
        assert status == 200 and payload["ok"] and payload["data"]["stage"] == 7
        status, headers, body = _req(port, "GET", "/api/analysis?target=etf:510300&depth=quick&horizon=5")
        payload = json.loads(body.decode("utf-8"))
        assert status == 200 and payload["data"]["_seen"] == ["etf:510300", "quick", "5"]
        status, headers, body = _req(port, "GET", "/api/overview")
        payload = json.loads(body.decode("utf-8"))
        assert status == 200 and payload["ok"] is True
        assert "market" in payload["data"] and "regime" in payload["data"]
        status, headers, body = _req(port, "GET", "/api/nope")
        assert status == 404


def test_http_post_config_error_and_report_safety():
    svc, _base, _config, reports = _service()
    with _serve(svc) as port:
        body = json.dumps({"typ": "stock", "code": "000001", "name": "平安银行"}, ensure_ascii=False).encode("utf-8")
        status, headers, out = _req(port, "POST", "/api/watchlist", body,
                                    {"Content-Type": "application/json"})
        assert status == 200 and json.loads(out)["ok"]
        status, headers, out = _req(port, "POST", "/api/watchlist", b"{",
                                    {"Content-Type": "application/json"})
        assert status == 400 and json.loads(out)["ok"] is False
        status, headers, out = _req(port, "POST", "/api/watchlist",
                                    json.dumps({"typ": "idx", "code": "sh000300"}).encode(),
                                    {"Content-Type": "application/json"})
        assert status == 400
        # 报告下载只允许白名单扩展名，阻止路径穿越
        status, headers, out = _req(port, "GET", "/api/reports/download?name=" +
                                    urllib.parse.quote("../config.json", safe=""))
        assert status == 404
        (reports / "r.md").write_text("下载测试", encoding="utf-8")
        status, headers, out = _req(port, "GET", "/api/reports/download?name=r.md")
        assert status == 200 and out.decode("utf-8") == "下载测试"
        assert _req(port, "GET", "/api/reports/preview?name=r.md")[0] == 200


def test_server_rejects_non_loopback_and_cli_entry():
    _expect(ValueError, web_server.create_server, "0.0.0.0", 0)
    _expect(ValueError, web_server.create_server, "127.0.0.1", 70000)
    with mock.patch.object(sys, "argv", ["desk.py", "web", "--port", "9999"]), \
            mock.patch("web.server.serve") as serve:
        desk.main()
    serve.assert_called_once_with(host="127.0.0.1", port=9999)


def test_create_app_is_lightweight_factory():
    svc = create_app(sync_compose=False)
    assert isinstance(svc, WebService)
    assert svc.health()["stage"] == 7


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
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
