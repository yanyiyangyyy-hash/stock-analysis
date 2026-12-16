# -*- coding: utf-8 -*-
"""阶段3：技术指标 / 五维因子 / 市场状态 / 结论要素 回归测试（纯逻辑，无网络）。

运行：python3 tests/test_indicators_v3.py

约定：指标公式的“独立参考实现”用最直白的循环重写；ADX/RSI 的初值与 Wilder
平滑口径与 core/indicators.py 文档一致，用来发现实现与约定之间的漂移。
"""
import datetime
import math
import statistics
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

from core import compose, factors, indicators as ind, regime  # noqa: E402


# ---------- 通用小工具 ----------

def _kline(closes, *, spread=0.5, vol=None, amounts=None, start=None):
    """构造日 K 线；vol/amounts 可为标量或与 closes 等长的列表。"""
    start = start or datetime.date(2025, 1, 1)
    rows = []
    for i, c in enumerate(closes):
        v = vol[i] if isinstance(vol, (list, tuple)) else (vol if vol is not None else 1000.0 + i * 10.0)
        a = (amounts[i] if isinstance(amounts, (list, tuple))
             else (amounts if amounts is not None else 10000.0 + i * 100.0))
        rows.append({
            "date": (start + datetime.timedelta(days=i)).isoformat(),
            "open": c, "high": c + spread, "low": c - spread, "close": c,
            "vol": v, "amount": a,
        })
    return rows


def _close(actual, expected, tol=1e-9, label=""):
    assert len(actual) == len(expected), f"{label} 长度 {len(actual)} != {len(expected)}"
    for i, (a, b) in enumerate(zip(actual, expected)):
        if a is None or b is None:
            assert a is None and b is None, f"{label}[{i}]: {a!r} vs {b!r}"
        else:
            assert abs(a - b) <= tol * max(1.0, abs(b)), f"{label}[{i}]: {a!r} vs {b!r}"


def _approx(a, b, tol=1e-9, label=""):
    assert a is not None and b is not None, f"{label}: {a!r} vs {b!r}"
    assert abs(a - b) <= tol * max(1.0, abs(b)), f"{label}: {a!r} vs {b!r}"


# ---------- 独立参考实现（只用于对照，不 import 被测实现） ----------

def _ref_sma(vals, n):
    return [None if i < n - 1 else sum(vals[i - n + 1:i + 1]) / n
            for i in range(len(vals))]


def _ref_ema(vals, n):
    if not vals:
        return []
    k = 2 / (n + 1)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _ref_rsi(closes, n):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n

    def val(g, l):
        if l == 0:
            return 50.0 if g == 0 else 100.0
        return 100 - 100 / (1 + g / l)

    out[n] = val(ag, al)
    for i in range(n + 1, len(closes)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = val(ag, al)
    return out


def _ref_adx(kline, n):
    """ADX 独立参考：Wilder 平滑；DI 首个值在索引 n，ADX 首个值在 2n-1。"""
    L = len(kline)
    adx = [None] * L
    pdi = [None] * L
    mdi = [None] * L
    if L < 2 * n:
        return adx, pdi, mdi
    tr, pdm, mdm = [0.0] * L, [0.0] * L, [0.0] * L
    for i in range(1, L):
        h, l, pc = kline[i]["high"], kline[i]["low"], kline[i - 1]["close"]
        tr[i] = max(h - l, abs(h - pc), abs(l - pc))
        up = h - kline[i - 1]["high"]
        dn = kline[i - 1]["low"] - l
        pdm[i] = up if (up > 0 and up > dn) else 0.0
        mdm[i] = dn if (dn > 0 and dn > up) else 0.0
    s_tr = sum(tr[1:n + 1])
    s_p = sum(pdm[1:n + 1])
    s_m = sum(mdm[1:n + 1])
    if s_tr > 0:
        pdi[n] = 100 * s_p / s_tr
        mdi[n] = 100 * s_m / s_tr
    for i in range(n + 1, L):
        s_tr = s_tr - s_tr / n + tr[i]
        s_p = s_p - s_p / n + pdm[i]
        s_m = s_m - s_m / n + mdm[i]
        if s_tr > 0:
            pdi[i] = 100 * s_p / s_tr
            mdi[i] = 100 * s_m / s_tr
    dx = [None] * L
    for i in range(n, L):
        if pdi[i] is not None and mdi[i] is not None and (pdi[i] + mdi[i]) > 0:
            dx[i] = 100 * abs(pdi[i] - mdi[i]) / (pdi[i] + mdi[i])
    if L > 2 * n - 1 and all(dx[i] is not None for i in range(n, 2 * n)):
        a = sum(dx[n:2 * n]) / n
        adx[2 * n - 1] = a
        for i in range(2 * n, L):
            if dx[i] is None:
                continue
            a = (a * (n - 1) + dx[i]) / n
            adx[i] = a
    return adx, pdi, mdi


# ---------- SMA / EMA ----------

def test_sma_matches_naive_reference():
    vals = [10, 11, 12, 13, 14, 15, 16]
    for n in (1, 3, 5):
        _close(ind.sma(vals, n), _ref_sma(vals, n), label=f"sma{n}")
    assert ind.sma(vals, 10) == [None] * len(vals)
    assert ind.sma([], 3) == []


def test_ema_matches_reference_and_seed():
    vals = [10, 12, 11, 13, 15, 14]
    for n in (2, 5, 12):
        _close(ind.ema(vals, n), _ref_ema(vals, n), label=f"ema{n}")
    # 首值即初值（不使用 SMA 预热）
    assert ind.ema(vals, 5)[0] == vals[0]
    assert ind.ema([], 5) == []


# ---------- RSI ----------

def test_rsi_matches_reference_and_edge_cases():
    closes = [10, 11, 10.5, 11.5, 12, 11.2, 11.8, 12.4, 11.9, 12.6,
              13.1, 12.7, 13.4, 14.0, 13.6, 14.2, 13.9, 14.5, 15.0, 14.8]
    for n in (3, 6, 14):
        _close(ind.rsi(closes, n), _ref_rsi(closes, n), label=f"rsi{n}")
    # 平盘 = 50（中性），全上涨 = 100，全下跌 = 0
    assert ind.rsi([10.0] * 20, 14)[-1] == 50.0
    assert ind.rsi([float(i) for i in range(1, 21)], 14)[-1] == 100.0
    assert ind.rsi([float(i) for i in range(20, 0, -1)], 14)[-1] == 0.0
    # 前 n 个位置无值；不足 n+1 根时全 None
    r = ind.rsi(closes, 14)
    assert all(v is None for v in r[:14])
    assert ind.rsi([1.0] * 14, 14) == [None] * 14


# ---------- ADX ----------

def test_adx_matches_hand_worked_example():
    bars = [
        {"high": 10.0, "low": 9.0, "close": 9.5},
        {"high": 11.0, "low": 10.0, "close": 10.5},
        {"high": 12.0, "low": 11.0, "close": 11.5},
        {"high": 11.5, "low": 10.5, "close": 11.0},
        {"high": 12.0, "low": 11.0, "close": 11.8},
    ]
    adx_s, pdi, mdi = ind.adx(bars, 2)
    # 手算：TR=[1.5,1.5,1,1]，+DM=[1,1,0,0.5]，-DM=[0,0,0.5,0]
    _approx(pdi[2], 100 * 2.0 / 3.0, label="+DI[2]")
    _approx(mdi[2], 0.0, label="-DI[2]")
    _approx(pdi[3], 40.0, label="+DI[3]")
    _approx(mdi[3], 20.0, label="-DI[3]")
    _approx(pdi[4], 100 * 1.0 / 2.25, label="+DI[4]")
    _approx(mdi[4], 100 * 0.25 / 2.25, label="-DI[4]")
    # DX[2]=100, DX[3]=33.333, DX[4]=60；ADX[3]=均值(100,33.333)=66.667
    _approx(adx_s[3], 200.0 / 3.0, label="ADX[3]")
    _approx(adx_s[4], (200.0 / 3.0 + 60.0) / 2.0, label="ADX[4]")
    assert adx_s[0] is None and adx_s[1] is None and adx_s[2] is None


def test_adx_matches_independent_reference():
    closes = [100 + i * 0.2 + 2 * math.sin(i * 0.4) for i in range(80)]
    bars = _kline(closes, spread=0.8)
    for n in (5, 14):
        got = ind.adx(bars, n)
        ref = _ref_adx(bars, n)
        for name, a, b in zip(("adx", "+di", "-di"), got, ref):
            _close(a, b, label=f"adx{n}-{name}")


def test_adx_monotonic_and_insufficient():
    up = _kline([100 + i * 0.5 for i in range(60)], spread=0.1)
    adx_s, pdi, mdi = ind.adx(up, 14)
    assert adx_s[-1] is not None and adx_s[-1] > 90
    assert pdi[-1] > 80 and mdi[-1] == 0.0
    # 不足 2n 根全 None；索引 2n-1 起才有 ADX
    short = _kline([100 + i for i in range(27)], spread=0.1)
    s2, p2, m2 = ind.adx(short, 14)
    assert all(v is None for v in s2) and all(v is None for v in p2) and all(v is None for v in m2)
    # 完全横盘（TR=0）不应除零，返回 None
    flat = _kline([100.0] * 40, spread=0.0)
    f2, fp, fm = ind.adx(flat, 14)
    assert all(v is None for v in f2) and all(v is None for v in fp) and all(v is None for v in fm)


# ---------- MACD / BOLL ----------

def test_macd_relations_and_reference():
    closes = [10 + 0.3 * i + math.sin(i * 0.5) for i in range(120)]
    dif, dea, hist = ind.macd(closes)
    ef, es = _ref_ema(closes, 12), _ref_ema(closes, 26)
    _close(dif, [a - b for a, b in zip(ef, es)], label="dif")
    # DEA 是 DIF 首值起算的 EMA9
    _close(dea, _ref_ema(dif, 9), label="dea")
    for i, (d, e, h) in enumerate(zip(dif, dea, hist)):
        assert h is not None and d is not None and e is not None
        _approx(h, 2 * (d - e), label=f"hist[{i}]")
    # 常数列 → DIF/DEA/柱 全 0
    d0, e0, h0 = ind.macd([10.0] * 40)
    assert all(v == 0 for v in d0) and all(v == 0 for v in e0) and all(v == 0 for v in h0)
    assert ind.macd([]) == ([], [], [])


def test_boll_uses_population_stdev_and_missing():
    closes = [10 + (i % 5) * 0.3 + i * 0.05 for i in range(40)]
    up, mid, lo = ind.boll(closes, 20, 2.0)
    for i in range(19, len(closes)):
        seg = closes[i - 19:i + 1]
        m = sum(seg) / 20
        sd = math.sqrt(sum((x - m) ** 2 for x in seg) / 20)  # ddof=0
        _approx(mid[i], m, label=f"mid[{i}]")
        _approx(up[i], m + 2 * sd, label=f"up[{i}]")
        _approx(lo[i], m - 2 * sd, label=f"lo[{i}]")
    assert all(v is None for v in mid[:19])
    # 窗口含缺失（None）时该点 None；缺失滑出窗口后恢复
    broken = closes[:5] + [None] + closes[6:]
    up_b, mid_b, lo_b = ind.boll(broken, 20)
    assert mid_b[24] is None and up_b[24] is None and lo_b[24] is None
    assert mid_b[25] is not None and up_b[25] is not None and lo_b[25] is not None
    assert ind.boll(closes, 0) == ([None] * 40, [None] * 40, [None] * 40)


# ---------- KDJ / ATR ----------

def test_kdj_hand_example_and_flat():
    bars = [{"high": 11 + i, "low": 9 + i, "close": 10 + i} for i in range(10)]
    ks, ds, js = ind.kdj(bars, 9)
    assert all(v is None for v in ks[:8])
    k1 = 50 * 2 / 3 + 90 / 3
    d1 = 50 * 2 / 3 + k1 / 3
    k2 = k1 * 2 / 3 + 90 / 3
    d2 = d1 * 2 / 3 + k2 / 3
    _approx(ks[8], k1, label="K[8]")
    _approx(ds[8], d1, label="D[8]")
    _approx(js[8], 3 * k1 - 2 * d1, label="J[8]")
    _approx(ks[9], k2, label="K[9]")
    _approx(ds[9], d2, label="D[9]")
    _approx(js[9], 3 * k2 - 2 * d2, label="J[9]")
    # 最高=最低 → RSV 取 50，K/D 保持 50
    flat = [{"high": 10.0, "low": 10.0, "close": 10.0} for _ in range(12)]
    fk, fd, fj = ind.kdj(flat, 9)
    assert fk[-1] == 50.0 and fd[-1] == 50.0 and fj[-1] == 50.0
    # 窗口含缺失 → 该点 None；缺失滑出窗口后恢复
    miss = list(bars)
    miss[0] = dict(miss[0], high=None)
    mk, md, _ = ind.kdj(miss, 9)
    assert mk[8] is None and md[8] is None
    assert mk[9] is not None
    assert ind.kdj([], 9) == ([], [], [])


def test_atr_hand_example_and_warmup():
    bars = [
        {"high": 10.0, "low": 9.0, "close": 9.5},
        {"high": 11.0, "low": 10.0, "close": 10.5},
        {"high": 12.0, "low": 11.0, "close": 11.5},
        {"high": 14.0, "low": 12.0, "close": 13.0},
    ]
    atr = ind.atr(bars, 2)
    # TR=[1.5,1.5,2.5]；ATR[2]=(1.5+1.5)/2=1.5；ATR[3]=(1.5*1+2.5)/2=2.0
    assert atr[0] is None and atr[1] is None
    _approx(atr[2], 1.5, label="ATR[2]")
    _approx(atr[3], 2.0, label="ATR[3]")
    # 不足 n+1 根全 None；n=14 首值在索引 14
    assert ind.atr(bars, 14) == [None] * 4
    many = _kline([100 + i * 0.2 for i in range(20)], spread=0.5)
    a14 = ind.atr(many, 14)
    assert a14[13] is None and a14[14] is not None


# ---------- 扩展指标 ----------

def test_obv_hand_example_missing_volume():
    bars = [
        {"close": 10.0, "vol": 100.0},
        {"close": 11.0, "vol": 200.0},
        {"close": 10.0, "vol": 300.0},
        {"close": 10.0, "vol": None},
        {"close": 12.0, "vol": 400.0},
    ]
    assert ind.obv(bars) == [0.0, 200.0, -100.0, -100.0, 300.0]
    assert ind.obv([]) == []


def test_vwap_hand_example_cumulative_rolling_missing():
    bars = [
        {"high": 11.0, "low": 9.0, "close": 10.0, "vol": 100.0},
        {"high": 12.0, "low": 10.0, "close": 11.0, "vol": 300.0},
        {"high": 13.0, "low": 11.0, "close": 12.0, "vol": None},
        {"high": 14.0, "low": 12.0, "close": 13.0, "vol": 0.0},
    ]
    _close(ind.vwap(bars), [10.0, 10.75, 10.75, 10.75], label="vwap累计")
    _close(ind.vwap(bars, 2), [10.0, 10.75, 11.0, None], label="vwap滚动2")
    assert ind.vwap([]) == []


def test_roc_returns_hand():
    closes = [10.0, 20.0, 30.0, None, 40.0]
    _close(ind.roc(closes, 2), [None, None, 200.0, None, (40 / 30 - 1) * 100], label="roc2")
    _close(ind.returns(closes), [None, 100.0, 50.0, None, None], label="returns")
    # 起点为 0 或缺失 → None，不除零
    assert ind.returns([0.0, 10.0])[1] is None
    assert ind.roc([0.0, 10.0], 1)[1] is None
    assert ind.pct_change([10.0], 1) is None
    _approx(ind.pct_change([10.0, 12.0], 1), 20.0, label="pct_change")


def test_hist_vol_hand():
    closes = [100.0, 110.0, 100.0]
    logr = [math.log(110 / 100), math.log(100 / 110)]
    expected = statistics.stdev(logr) * math.sqrt(252) * 100
    hv = ind.hist_vol(closes, 2)
    assert hv[0] is None and hv[1] is None
    _approx(hv[2], expected, label="hv2")
    # n<2 不可算；窗口含缺失不可算
    assert all(v is None for v in ind.hist_vol(closes, 1))
    assert ind.hist_vol([100.0, None, 110.0], 2)[-1] is None


def test_max_drawdown_and_drawdown_series_hand():
    closes = [10.0, 12.0, 9.0, 11.0, 8.0]
    dd = ind.drawdown_series(closes)
    _close(dd, [0.0, 0.0, -25.0, (11 / 12 - 1) * 100, -100 / 3], label="drawdown")
    mdd = ind.max_drawdown(closes)
    _approx(mdd["max_dd_pct"], -100 / 3, label="mdd")
    assert mdd["peak_idx"] == 1 and mdd["trough_idx"] == 4 and mdd["peak"] == 12.0
    mdd3 = ind.max_drawdown(closes, n=3)  # 只看 [9,11,8]
    assert mdd3["peak_idx"] == 3 and mdd3["trough_idx"] == 4
    _approx(mdd3["max_dd_pct"], (8 / 11 - 1) * 100, label="mdd3")
    assert ind.max_drawdown([]) is None
    assert ind.max_drawdown([None, None]) is None


def test_position_pct_and_vol_ratio():
    assert ind.position_pct([1, 2, 3]) == 100.0
    _approx(ind.position_pct([3, 2, 1]), 100 / 3, label="position_pct")
    assert ind.position_pct([None, None]) is None
    assert ind.position_pct([]) is None
    assert ind.position_pct([1, 2, None]) is None
    # 量比：需 n+1 根且窗口无缺失
    assert ind.vol_ratio([100, 100, 100, 200], 3) == 2.0
    assert ind.vol_ratio([100, None, 100, 200], 3) is None
    assert ind.vol_ratio([100, 100], 5) is None
    assert ind.vol_ratio([0, 0, 0, 10], 3) is None


def test_summarize_empty_short_and_missing_rows():
    assert ind.summarize([]) == {} and ind.summarize(None) == {}
    # 全是缺失 OHLC 的行 → 过滤后为空 → {}
    assert ind.summarize([{"open": None, "high": 1, "low": 1, "close": 1}]) == {}

    short = _kline([10, 10.2, 10.1, 10.3, 10.4], vol=None)
    out = ind.summarize(short)
    assert out["last"] == 10.4
    assert out["ma5"] is not None and out["ma60"] is None
    assert out["rsi14"] is None and out["adx"] is None and out["di_plus"] is None
    assert out["hv20"] is None and out["roc20"] is None
    assert out["vwap20"] is not None and out["mdd60"] is not None
    assert out["vol_ratio"] is None  # 无成交量不当作 0
    for key in ("adx", "di_plus", "di_minus", "vwap20", "hv20", "mdd60", "roc5", "roc20"):
        assert key in out

    # 含一条 OHLC 缺失的行：过滤后再算，最后值来自后续有效行
    rows = _kline([10, 10.2, 10.1], vol=100)
    rows.append({"date": "2025-01-04", "open": 1, "high": 1, "low": 1, "close": None, "vol": 1})
    rows.append({"date": "2025-01-05", "open": 11, "high": 11.5, "low": 10.5,
                 "close": 11.2, "vol": 200})
    for day, close in enumerate([11.3, 11.4, 11.5, 11.6], start=6):
        rows.append({"date": f"2025-01-{day:02d}", "open": close,
                     "high": close + 0.2, "low": close - 0.2,
                     "close": close, "vol": 200.0 + day})
    out2 = ind.summarize(rows)
    assert out2["last"] == 11.6
    assert out2["ma5"] is not None and out2["vol_ratio"] is not None


# ---------- 五维因子 ----------

def _factor_kline(n=80, with_vol=True):
    closes = [100 + i * 0.12 + 2.0 * math.sin(i * 0.35) for i in range(n)]
    vols = [1000.0 + (i % 7) * 60 + i * 3.0 for i in range(n)] if with_vol else [None] * n
    return _kline(closes, spread=0.6, vol=vols, amounts=20000.0)


def _fflow_for(kline, main=None):
    rows = kline[-10:]
    main = main or [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    return [{"date": r["date"], "main": m} for r, m in zip(rows, main)]


def test_factors_structure_and_equal_weights():
    kl = _factor_kline()
    res = factors.compute(kl, _fflow_for(kl), label="测试标的")
    assert res["label"] == "测试标的" and res["asof"] == kl[-1]["date"]
    assert res["n_rows"] == len(kl)
    assert set(res["factors"]) == {"trend", "momentum", "volume", "fund", "risk"}
    assert res["coverage"]["available"] == 5 and res["coverage"]["missing"] == []
    assert abs(sum(res["factors"][k]["weight"] for k in res["factors"]) - 1.0) < 1e-9
    for k, f in res["factors"].items():
        assert f["available"] is True and f["z"] is not None
        assert abs(f["z"]) <= 3.0
        for field in ("formula", "source", "period", "direction", "missing",
                      "standardization"):
            assert f[field], f"{k} 缺少 {field}"
        assert f["weight"] == 0.2
        _approx(f["contribution"], f["weight"] * f["z"], label=f"contribution-{k}")
        assert f["window"] > 0 and f["min_obs"] > 0
    _approx(res["score"], sum(f["contribution"] for f in res["factors"].values()
                              if f["contribution"] is not None),
            label="score")
    assert set(factors.DEFAULT_WEIGHTS) == set(factors.FACTOR_DEFS)
    assert abs(sum(factors.DEFAULT_WEIGHTS.values()) - 1.0) < 1e-9
    assert "等权" in res["method"] and "未启用" in res["method"]


def test_factors_missing_fund_redistributes_weight():
    kl = _factor_kline()
    res = factors.compute(kl, fflow=None, label="无资金流")
    fund = res["factors"]["fund"]
    assert fund["available"] is False and fund["z"] is None
    assert fund["raw"] is None and fund["contribution"] is None and fund["weight"] == 0.0
    assert res["coverage"]["available"] == 4
    assert any(m["factor"] == "fund" and m["reason"] for m in res["coverage"]["missing"])
    for k in ("trend", "momentum", "volume", "risk"):
        assert res["factors"][k]["available"] is True
        assert res["factors"][k]["weight"] == 0.25
    assert res["score"] is not None
    _approx(res["score"], sum(f["contribution"] for f in res["factors"].values()
                              if f["contribution"] is not None),
            label="score")


def test_factors_score_none_and_no_zero_fill():
    short = _factor_kline(n=10, with_vol=False)
    res = factors.compute(short, fflow=None, label="样本不足")
    assert res["score"] is None
    assert res["coverage"]["available"] == 0
    assert all(not f["available"] for f in res["factors"].values())
    for f in res["factors"].values():
        assert f["raw"] is None and f["z"] is None and f["contribution"] is None
        assert f["weight"] == 0.0
    assert abs(sum(f["weight"] for f in res["factors"].values())) < 1e-12
    # 常数序列：标准差为0 → 不可标准化，不能拿 0 充数
    flat = _kline([100.0] * 80, spread=0.1, vol=1000.0, amounts=20000.0)
    res2 = factors.compute(flat, fflow=None, label="常数")
    assert res2["score"] is None
    assert all(not f["available"] for f in res2["factors"].values())
    for k, f in res2["factors"].items():
        if f["raw"] is not None:
            assert "标准差为0" in f["sample"].get("reason", ""), f"{k} 应为标准差为0"
    # 资金因子缺失时 raw 保持 None，不是 0
    assert res2["factors"]["fund"]["raw"] is None


def test_factors_fund_hand_value():
    kl = _kline([10.0, 10.0, 10.0, 10.0, 10.0], spread=0.5,
                vol=1000.0, amounts=100.0)
    ff = [{"date": r["date"], "main": m}
          for r, m in zip(kl, [10.0, 20.0, 30.0, 40.0, 50.0])]
    series = factors.factor_series(kl, ff)
    # Σ5日主力净流入(150) / Σ5日成交额(500) * 100 = 30
    _approx(series["fund"][-1], 30.0, label="fund raw")
    # 趋势：常数列 MA20-MA60 = 0（5 根不足 MA60 时为 None）
    assert series["trend"][-1] is None


def test_factors_corr_range():
    kl = _factor_kline()
    res = factors.compute(kl, _fflow_for(kl), label="相关")
    assert res["corr"], "80 根样本应有可计算的因子相关性"
    keys = set(factors.FACTOR_DEFS)
    for c in res["corr"]:
        assert c["a"] in keys and c["b"] in keys and c["a"] != c["b"]
        assert -1.0 - 1e-9 <= c["r"] <= 1.0 + 1e-9
    assert res["high_corr"] == [c for c in res["corr"] if abs(c["r"]) >= 0.8]


# ---------- 市场状态 ----------

def test_regime_uptrend():
    kl = _kline([100 + i * 0.5 for i in range(80)], spread=0.1)
    r = regime.detect(kl, label="测试")
    assert r["label"] == "上升趋势" and r["trend"] == "上升"
    assert r["label_name"] == "测试"
    assert r["metrics"]["ma20"] > r["metrics"]["ma60"]
    assert r["metrics"]["adx"] >= regime.ADX_TREND
    assert "ADX" in r["rule"] and r["evidence"]


def test_regime_downtrend():
    kl = _kline([150 - i * 0.5 for i in range(80)], spread=0.1)
    r = regime.detect(kl)
    assert r["label"] == "下降趋势" and r["trend"] == "下降"
    assert r["metrics"]["ma20"] < r["metrics"]["ma60"]
    assert r["metrics"]["di_minus"] > r["metrics"]["di_plus"]


def test_regime_range():
    closes = [100 + (0.2 if i % 2 == 0 else -0.2) for i in range(80)]
    kl = _kline(closes, spread=0.05)
    r = regime.detect(kl)
    assert r["label"] == "震荡市场" and r["trend"] == "震荡"
    assert r["metrics"]["hv20"] < regime.HIGH_VOL_ANN
    assert r["metrics"]["atr_pct"] < regime.HIGH_VOL_ATR


def test_regime_high_vol():
    closes = [100.0 + (10.0 if i % 2 else 0.0) for i in range(80)]
    kl = _kline(closes, spread=0.5)
    r = regime.detect(kl)
    assert r["label"] == "高波动市场" and r["trend"] == "高波动"
    assert r["metrics"]["hv20"] >= regime.HIGH_VOL_ANN
    assert r["rule"]


def test_regime_insufficient():
    kl = _kline([100 + i * 0.5 for i in range(regime.MIN_BARS - 1)], spread=0.1)
    r = regime.detect(kl, label="短")
    assert r["label"] == "数据不足" and r["trend"] == "未知"
    assert r["metrics"] == {} and "不足" in r["rule"]
    assert regime.detect(None)["label"] == "数据不足"
    assert regime.detect([])["label"] == "数据不足"


# ---------- 结论要素 ----------

def _facts_for_conclusion():
    return {
        "meta": {"typ": "etf", "name": "测试ETF", "code": "510300",
                 "depth": "standard", "horizon": 5, "ts": "2026-12-15 22:00:00"},
        "target": {
            "indicators": {"ma20": 10.0, "ma60": 9.8, "atr_pct": 4.0,
                           "mdd60": -18.0, "rsi14": 72.0, "adx": 25.0},
            "premium": 1.5,
        },
        "judge": {"lean": "偏多", "score": 3,
                  "conditions": ["站上MA20"], "refutes": ["跌破MA60"]},
        "regime": {"label": "高波动市场", "rule": "HV20>=40%"},
        "history": {"worst": -12.0, "similar": [1, 2, 3]},
        "data_quality": {
            "n_reports": 2, "min_score": 65, "warnings": ["质量警告"],
            "fetches": [{"scope": "kline", "target": "etf:510300",
                         "provider": "eastmoney", "status": "failed"}],
        },
    }


def test_enrich_conclusion_required_elements():
    facts = _facts_for_conclusion()
    compose._enrich_conclusion(facts)
    c = facts["conclusion"]
    assert c["judgement"] == "偏多（评分 3）"
    assert c["support"] == ["站上MA20"]
    assert c["refutes"] == ["跌破MA60"]
    risks = "；".join(c["risks"])
    assert len(c["risks"]) == 5  # 风险列表最多 5 条，避免结论卡膨胀
    assert "高波动" in risks and "ATR14/收盘 4.0%" in risks
    assert "近60日最大回撤 -18.0%" in risks and "RSI14 72" in risks
    assert "溢价 +1.50%" in risks
    conds = "；".join(c["conditions"])
    assert "规则评分维持 ≥2（当前 3）" in conds
    assert "收盘不跌破 MA20（10.00）" in conds and "MA60（9.80）" in conds
    assert "关键行情与资金流数据未出现降级或缺失" in conds
    dq = "；".join(c["data_quality"])
    assert "本次质量报告 2 份，最低分 65（C·低质量）" in dq
    assert "质量警告" in dq
    assert "不是未来收益概率" in c["note"] and "不输出成功概率" in c["note"]
    # judge 自身也补齐，供旧渲染路径兜底
    j = facts["judge"]
    assert j["basis"] == ["站上MA20"] and j["risks"] and j["valid_conditions"]
    assert j["data_quality_note"] and j["note"] == c["note"]


def test_enrich_conclusion_no_judge_noop():
    facts = {"meta": {"typ": "etf"}, "target": {}}
    compose._enrich_conclusion(facts)
    assert "conclusion" not in facts


def test_enrich_conclusion_history_and_quality_risk():
    facts = {
        "meta": {"typ": "etf"},
        "target": {"indicators": {}},
        "history": {"worst": -12.0, "similar": [1, 2, 3]},
        "judge": {"lean": "中性", "score": 0, "conditions": [], "refutes": []},
        "data_quality": {"n_reports": 1, "min_score": 65,
                         "warnings": ["质量警告"]},
    }
    compose._enrich_conclusion(facts)
    risks = "；".join(facts["conclusion"]["risks"])
    assert "历史相似形态最差后市 -12.0%（样本 3 例）" in risks
    assert "数据质量提示见“数据质量与来源”节" in risks


def test_enrich_conclusion_no_risk_fallback():
    facts = {
        "meta": {"typ": "market"},
        "market": {"idx_rows": [{"code": "sh000001", "indicators": {}}]},
        "judge": {"lean": "中性", "score": 0, "conditions": [], "refutes": []},
    }
    compose._enrich_conclusion(facts)
    c = facts["conclusion"]
    assert c["risks"] == ["未识别到额外风险因素（不代表无风险）"]
    assert any("评分重新突破 ±3" in x for x in c["conditions"])
    assert c["data_quality"] == ["本次未记录质量报告"]


# ---------- docx 冒烟 ----------

def test_build_docx_smoke_contains_conclusion_elements():
    from docx import Document

    kl = _kline([100 + i * 0.5 for i in range(80)], spread=0.1)
    fac = factors.compute(kl, _fflow_for(kl), label="测试ETF")
    rg = regime.detect(kl, label="测试ETF")
    facts = {
        "meta": {"name": "测试ETF", "code": "510300", "typ": "etf",
                 "depth": "standard", "horizon": 5, "ts": "2026-12-15 22:00:00"},
        "market": {"temperature": {}, "indices": {}},
        "target": {"quote": {}, "indicators": ind.summarize(kl),
                   "kline": [], "fflow": []},
        "judge": {"lean": "偏多", "score": 3,
                  "conditions": ["站上MA20"], "refutes": ["跌破MA60"]},
        "factors": fac, "regime": rg,
        "stamp": {"asof": "2026-12-15", "basis": "收盘", "source": "测试"},
        "data_quality": {"reports": [], "warnings": [], "fetches": [],
                         "min_score": None, "n_reports": 0},
    }
    compose._enrich_conclusion(facts)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "out.docx"
        from render import docx_builder
        docx_builder.build_docx(facts, out, Path(td) / "charts")
        assert out.exists() and out.stat().st_size > 0
        doc = Document(str(out))
        texts = [p.text for p in doc.paragraphs]
        for tbl in doc.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    texts.append(cell.text)
        full = "\n".join(texts)
        for token in ("结论", "支持依据", "风险因素", "成立条件", "反证风险",
                      "数据质量", "市场状态", "五维因子评分"):
            assert token in full, f"docx 缺少：{token}"
        assert "不是未来收益概率" in full and "不输出成功概率" in full
        # 结论卡 7 行：结论/支持依据/风险因素/成立条件/反证风险/数据质量/口径
        labels = [row.cells[0].text for row in doc.tables[0].rows]
        assert labels == ["结论", "支持依据", "风险因素", "成立条件",
                          "反证风险", "数据质量", "口径"]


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
