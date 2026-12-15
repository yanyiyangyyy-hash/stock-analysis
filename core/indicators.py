#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""技术指标与统计分析（纯函数，输入 K 线序列）。"""
import math
import statistics


def sma(vals, n):
    out = [None] * len(vals)
    if len(vals) < n:
        return out
    s = sum(vals[:n])
    out[n - 1] = s / n
    for i in range(n, len(vals)):
        s += vals[i] - vals[i - n]
        out[i] = s / n
    return out


def ema(vals, n):
    out = [None] * len(vals)
    if not vals:
        return out
    k = 2 / (n + 1)
    e = vals[0]
    out[0] = e
    for i in range(1, len(vals)):
        e = vals[i] * k + e * (1 - k)
        out[i] = e
    return out


def rsi(closes, n=14):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0)
        loss += max(-d, 0)
    avg_g, avg_l = gain / n, loss / n
    out[n] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (n - 1) + max(d, 0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return out


def macd(closes, fast=12, slow=26, signal=9):
    ef, es = ema(closes, fast), ema(closes, slow)
    dif = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
    first = next((i for i, v in enumerate(dif) if v is not None), None)
    if first is None:
        return dif, [None] * len(closes), [None] * len(closes)
    dif_v = dif[first:]
    dea_v = ema(dif_v, signal)
    dea = [None] * first + dea_v
    hist = [None if a is None or b is None else (a - b) * 2 for a, b in zip(dif, dea)]
    return dif, dea, hist


def boll(closes, n=20, k=2.0):
    mid = sma(closes, n)
    up = [None] * len(closes)
    lo = [None] * len(closes)
    for i in range(n - 1, len(closes)):
        seg = closes[i - n + 1:i + 1]
        sd = statistics.pstdev(seg)
        up[i] = mid[i] + k * sd
        lo[i] = mid[i] - k * sd
    return up, mid, lo


def kdj(kline, n=9):
    """kline: [{open,close,high,low}] → (K,D,J)。"""
    ks = [None] * len(kline)
    ds = [None] * len(kline)
    js = [None] * len(kline)
    if len(kline) < n:
        return ks, ds, js
    k = d = 50.0
    for i in range(n - 1, len(kline)):
        seg = kline[i - n + 1:i + 1]
        hh = max(x["high"] for x in seg)
        ll = min(x["low"] for x in seg)
        rsv = 50.0 if hh == ll else (kline[i]["close"] - ll) / (hh - ll) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        ks[i], ds[i], js[i] = k, d, 3 * k - 2 * d
    return ks, ds, js


def atr(kline, n=14):
    out = [None] * len(kline)
    if len(kline) < n + 1:
        return out
    trs = []
    for i in range(1, len(kline)):
        h, l, pc = kline[i]["high"], kline[i]["low"], kline[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = statistics.mean(trs[:n])
    out[n] = a
    for i in range(n, len(trs)):
        a = (a * (n - 1) + trs[i]) / n
        out[i + 1] = a
    return out


def pct_change(closes, n):
    """近 n 日涨跌幅（%）。"""
    if len(closes) < n + 1:
        return None
    return (closes[-1] / closes[-n - 1] - 1) * 100


def vol_ratio(vols, n=5):
    """量比（今量 / 近n日均量）。"""
    if len(vols) < n + 1:
        return None
    base = statistics.mean(vols[-n - 1:-1])
    return vols[-1] / base if base else None


def position_pct(vals):
    """当前值在序列中的分位（0-100）。"""
    if not vals or vals[-1] is None:
        return None
    v = vals[-1]
    lo = sum(1 for x in vals if x is not None and x <= v)
    return lo / sum(1 for x in vals if x is not None) * 100


def trend_state(closes):
    """均线多空排列：返回描述与分数。"""
    m5, m10, m20 = sma(closes, 5)[-1], sma(closes, 10)[-1], sma(closes, 20)[-1]
    if None in (m5, m10, m20):
        return "数据不足", None
    if m5 > m10 > m20:
        return "多头排列", 2
    if m5 < m10 < m20:
        return "空头排列", -2
    if m5 > m20:
        return "震荡偏多", 1
    if m5 < m20:
        return "震荡偏空", -1
    return "纠缠", 0


def similar_windows(closes, win=10, topn=5, horizon=5):
    """相似形态统计：找历史中与最近 win 日收益向量最相似的窗口，
    返回 [{start_idx, corr, fwd: 之后 horizon 日涨跌%}]。"""
    if len(closes) < win + horizon + 20:
        return []
    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    cur = rets[-win:]
    if not cur:
        return []
    cur_m, cur_sd = statistics.mean(cur), statistics.pstdev(cur)
    res = []
    for i in range(len(rets) - win - horizon):
        seg = rets[i:i + win]
        m, sd = statistics.mean(seg), statistics.pstdev(seg)
        if not sd or not cur_sd:
            continue
        cov = sum((a - m) * (b - cur_m) for a, b in zip(seg, cur)) / win
        corr = cov / (sd * cur_sd)
        if math.isnan(corr):
            continue
        fwd = (closes[i + win + horizon] / closes[i + win] - 1) * 100
        res.append({"start_idx": i, "corr": corr, "fwd_pct": fwd})
    res.sort(key=lambda x: -x["corr"])
    return res[:topn]


def summarize(kline):
    """对 K 线序列一次性计算常用指标，返回 dict（含 None 容错）。"""
    closes = [k["close"] for k in kline]
    highs = [k["high"] for k in kline]
    lows = [k["low"] for k in kline]
    vols = [k["vol"] for k in kline]
    up, mid, lo = boll(closes)
    dif, dea, hist = macd(closes)
    kk, dd, jj = kdj(kline)
    out = {
        "last": closes[-1],
        "ma5": sma(closes, 5)[-1], "ma10": sma(closes, 10)[-1],
        "ma20": sma(closes, 20)[-1], "ma60": sma(closes, 60)[-1],
        "pct_1d": pct_change(closes, 1), "pct_5d": pct_change(closes, 5),
        "pct_20d": pct_change(closes, 20), "pct_60d": pct_change(closes, 60),
        "rsi6": rsi(closes, 6)[-1], "rsi14": rsi(closes, 14)[-1],
        "boll_up": up[-1], "boll_mid": mid[-1], "boll_lo": lo[-1],
        "boll_pos": None if mid[-1] is None or up[-1] == lo[-1]
        else (closes[-1] - lo[-1]) / (up[-1] - lo[-1]) * 100,
        "dif": dif[-1], "dea": dea[-1], "hist": hist[-1],
        "k": kk[-1], "d": dd[-1], "j": jj[-1],
        "atr": atr(kline)[-1],
        "vol_ratio": vol_ratio(vols),
        "high_60": max(highs[-60:]), "low_60": min(lows[-60:]),
        "pos_60": (closes[-1] - min(lows[-60:])) / (max(highs[-60:]) - min(lows[-60:])) * 100
        if max(highs[-60:]) > min(lows[-60:]) else None,
        "rsi_pos": position_pct([x for x in rsi(closes, 14) if x is not None]),
        "trend": trend_state(closes)[0],
        "trend_score": trend_state(closes)[1],
    }
    out["atr_pct"] = out["atr"] / closes[-1] * 100 if out["atr"] else None
    return out
