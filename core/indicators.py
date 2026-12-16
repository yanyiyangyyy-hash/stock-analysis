#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""技术指标与统计分析（纯函数，输入 K 线/收盘价序列）。

计算约定（第三阶段审计后固定，测试见 tests/test_indicators_v3.py）：
- MA(n)：简单移动平均，前 n-1 个位置为 None。
- EMA(n)：k=2/(n+1)，以序列首值作为初值（out[0]=vals[0]）；不使用 SMA 预热。
- MACD(12,26,9)：DIF=EMA12-EMA26；DEA=EMA(DIF,9)（同样首值起算）；
  MACD 柱=2*(DIF-DEA)。前 slow+signal-1 根为预热期，仅供参考。
- RSI(n)：Wilder 平滑。首个值取前 n 个涨跌幅的简单均值；此后
  avg=(avg*(n-1)+d)/n。若 n 期内无下跌（avg_l==0）：有上涨→100，
  全平盘（avg_g==avg_l==0）→50（中性），避免把平盘误报成超买。
- BOLL(20,2)：中轨=SMA20；上下轨=中轨±2*总体标准差（ddof=0，与常见
  行情终端一致）；数据不足或窗口含缺失→None。
- KDJ(9,3,3)：K、D 初值 50；K=2/3*K+1/3*RSV，D=2/3*D+1/3*K，
  J=3K-2D；RSV 在最高=最低时取 50。
- ATR(14)：Wilder 平滑真实波幅，首值在索引 n（需 n+1 根 K 线）。
- ADX(14)：Wilder 平滑 +DM/-DM/TR，DI±=100*平滑DM/平滑TR，
  DX=100*|DI+-DI-|/(DI++DI-)；ADX 为首个 n 个 DX 的均值后 Wilder 平滑，
  首个 ADX 在索引 2n-1（少于 2n 根时返回 None）。
- OBV：收盘涨加成交量、跌减成交量、平不变；成交量缺失按 0 处理（不交易）。
- VWAP：典型价 (H+L+C)/3 按成交量加权；n=None 为累计 VWAP，n 为 n 日滚动。
- ROC(n)：n 日涨跌幅（%）；returns：日简单收益率（%）。
- 历史波动率 HV(n)：n 日对数收益率样本标准差（ddof=1）*sqrt(252)*100。
- 最大回撤：运行峰值回撤的最小值（%，≤0）。
"""
import math
import statistics


def sma(vals, n):
    out = [None] * len(vals)
    if n <= 0 or len(vals) < n:
        return out
    s = sum(vals[:n])
    out[n - 1] = s / n
    for i in range(n, len(vals)):
        s += vals[i] - vals[i - n]
        out[i] = s / n
    return out


def ema(vals, n):
    """指数移动平均；以首值为初值（不使用 SMA 预热），k=2/(n+1)。"""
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


def _rsi_value(avg_g, avg_l):
    if avg_l == 0:
        return 50.0 if avg_g == 0 else 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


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
    out[n] = _rsi_value(avg_g, avg_l)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (n - 1) + max(d, 0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0)) / n
        out[i] = _rsi_value(avg_g, avg_l)
    return out


def macd(closes, fast=12, slow=26, signal=9):
    """MACD；EMA 以首值起算，前 slow+signal-1 根为预热期。"""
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
    """布林带；标准差为总体标准差（ddof=0）。"""
    mid = [None] * len(closes)
    up = [None] * len(closes)
    lo = [None] * len(closes)
    if n <= 0:
        return up, mid, lo
    for i in range(n - 1, len(closes)):
        seg = closes[i - n + 1:i + 1]
        if any(x is None for x in seg):
            continue
        m = sum(seg) / n
        sd = statistics.pstdev(seg)
        mid[i] = m
        up[i] = m + k * sd
        lo[i] = m - k * sd
    return up, mid, lo


def kdj(kline, n=9):
    """kline: [{open,close,high,low}] → (K,D,J)；窗口含缺失高/低/收盘时该点 None。"""
    ks = [None] * len(kline)
    ds = [None] * len(kline)
    js = [None] * len(kline)
    if len(kline) < n:
        return ks, ds, js
    k = d = 50.0
    for i in range(n - 1, len(kline)):
        seg = kline[i - n + 1:i + 1]
        if any(x.get("high") is None or x.get("low") is None or x.get("close") is None
               for x in seg):
            continue
        hh = max(x["high"] for x in seg)
        ll = min(x["low"] for x in seg)
        rsv = 50.0 if hh == ll else (kline[i]["close"] - ll) / (hh - ll) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        ks[i], ds[i], js[i] = k, d, 3 * k - 2 * d
    return ks, ds, js


def atr(kline, n=14):
    """Wilder ATR；首值在索引 n（需要 n+1 根 K 线、前 n 根用于初始 TR）。"""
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


def adx(kline, n=14):
    """平均趋向指数。返回 (adx, plus_di, minus_di) 三条序列。

    Wilder 平滑；+DI/-DI 首个值在索引 n，ADX 首个值在索引 2n-1。
    少于 2n 根 K 线时全部返回 None（数据不足）。
    """
    L = len(kline)
    adx_s = [None] * L
    pdi = [None] * L
    mdi = [None] * L
    if L < 2 * n:
        return adx_s, pdi, mdi
    trs, pdms, mdms = [], [], []
    for i in range(1, L):
        h, l, pc = kline[i]["high"], kline[i]["low"], kline[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        up = h - kline[i - 1]["high"]
        dn = kline[i - 1]["low"] - l
        pdms.append(up if (up > 0 and up > dn) else 0.0)
        mdms.append(dn if (dn > 0 and dn > up) else 0.0)
    tr_s, p_s, m_s = sum(trs[:n]), sum(pdms[:n]), sum(mdms[:n])
    for j in range(n - 1, L - 1):
        if j > n - 1:
            tr_s = tr_s - tr_s / n + trs[j]
            p_s = p_s - p_s / n + pdms[j]
            m_s = m_s - m_s / n + mdms[j]
        bar = j + 1
        if tr_s > 0:
            pdi[bar] = 100 * p_s / tr_s
            mdi[bar] = 100 * m_s / tr_s
    dxs = [None] * L
    for i in range(n, L):
        if pdi[i] is not None and mdi[i] is not None and (pdi[i] + mdi[i]) > 0:
            dxs[i] = 100 * abs(pdi[i] - mdi[i]) / (pdi[i] + mdi[i])
    first = 2 * n - 1
    if L > first and all(dxs[i] is not None for i in range(n, 2 * n)):
        a = sum(dxs[n:2 * n]) / n
        adx_s[first] = a
        for i in range(2 * n, L):
            if dxs[i] is None:
                continue
            a = (a * (n - 1) + dxs[i]) / n
            adx_s[i] = a
    return adx_s, pdi, mdi


def obv(kline):
    """能量潮；首值 0。成交量缺失时不交易（贡献 0）。"""
    out = [None] * len(kline)
    if not kline:
        return out
    total = 0.0
    out[0] = 0.0
    for i in range(1, len(kline)):
        v = kline[i].get("vol")
        if v is None:
            out[i] = total
            continue
        if kline[i]["close"] > kline[i - 1]["close"]:
            total += v
        elif kline[i]["close"] < kline[i - 1]["close"]:
            total -= v
        out[i] = total
    return out


def vwap(kline, n=None):
    """成交量加权均价。n=None → 累计 VWAP；n → 最近 n 根滚动 VWAP。

    缺失/零成交量的 K 线不参与加权；窗口内没有有效成交量 → None。
    """
    out = [None] * len(kline)
    for i in range(len(kline)):
        start = 0 if n is None else max(0, i - n + 1)
        pv = vol = 0.0
        for j in range(start, i + 1):
            row = kline[j]
            v = row.get("vol")
            if v is None or v <= 0:
                continue
            c, h, l = row.get("close"), row.get("high"), row.get("low")
            prices = [x for x in (c, h, l) if x is not None]
            if not prices:
                continue
            tp = (c + h + l) / 3 if None not in (c, h, l) else sum(prices) / len(prices)
            pv += tp * v
            vol += v
        out[i] = pv / vol if vol > 0 else None
    return out


def pct_change(closes, n):
    """近 n 日涨跌幅（%）；数据不足→None。"""
    if len(closes) < n + 1 or closes[-n - 1] in (None, 0):
        return None
    return (closes[-1] / closes[-n - 1] - 1) * 100


def roc(closes, n=20):
    """ROC 序列：close[i]/close[i-n]-1（%）；前 n 个为 None。"""
    out = [None] * len(closes)
    for i in range(n, len(closes)):
        a, b = closes[i - n], closes[i]
        if a is not None and b is not None and a != 0:
            out[i] = (b / a - 1) * 100
    return out


def returns(closes):
    """日简单收益率（%）；首值 None。"""
    out = [None] * len(closes)
    for i in range(1, len(closes)):
        a, b = closes[i - 1], closes[i]
        if a is not None and b is not None and a != 0:
            out[i] = (b / a - 1) * 100
    return out


def hist_vol(closes, n=20, annual=252):
    """历史波动率（%）：n 日对数收益率样本标准差 * sqrt(annual) * 100。"""
    out = [None] * len(closes)
    log_rets = [None] * len(closes)
    for i in range(1, len(closes)):
        a, b = closes[i - 1], closes[i]
        if a is not None and b is not None and a > 0 and b > 0:
            log_rets[i] = math.log(b / a)
    for i in range(n, len(closes)):
        seg = log_rets[i - n + 1:i + 1]
        if any(x is None for x in seg):
            continue
        if n < 2:
            continue
        out[i] = statistics.stdev(seg) * math.sqrt(annual) * 100
    return out


def drawdown_series(closes):
    """运行峰值回撤序列（%，≤0）。"""
    out = [None] * len(closes)
    peak = None
    for i, c in enumerate(closes):
        if c is None:
            continue
        peak = c if peak is None else max(peak, c)
        out[i] = (c / peak - 1) * 100 if peak else None
    return out


def max_drawdown(closes, n=None):
    """最大回撤（%，≤0）与峰/谷索引；n 指定时只看最后 n 根。

    返回 {"max_dd_pct", "peak_idx", "trough_idx", "peak"}；无数据→None。
    """
    if not closes:
        return None
    start = 0 if n is None else max(0, len(closes) - n)
    seg = closes[start:]
    peak = None
    peak_i = 0
    best = None
    best_peak_i = 0
    best_trough_i = 0
    for k, c in enumerate(seg):
        if c is None:
            continue
        if peak is None or c > peak:
            peak, peak_i = c, k
        dd = (c / peak - 1) * 100 if peak else 0.0
        if best is None or dd < best:
            best = dd
            best_peak_i, best_trough_i = peak_i, k
    if best is None:
        return None
    return {"max_dd_pct": best, "peak_idx": start + best_peak_i,
            "trough_idx": start + best_trough_i, "peak": seg[best_peak_i]}


def vol_ratio(vols, n=5):
    """量比（今量 / 近n日均量）。"""
    if len(vols) < n + 1:
        return None
    seg = vols[-n - 1:]
    if any(x is None for x in seg):
        return None
    base = statistics.mean(seg[:-1])
    return seg[-1] / base if base else None


def position_pct(vals):
    """当前值在序列中的分位（0-100）；全为 None 时返回 None。"""
    if not vals or vals[-1] is None:
        return None
    v = vals[-1]
    valid = [x for x in vals if x is not None]
    if not valid:
        return None
    lo = sum(1 for x in valid if x <= v)
    return lo / len(valid) * 100


def trend_state(closes):
    """均线多空排列：返回描述与分数。"""
    closes = list(closes or [])
    if len(closes) < 20:
        return "数据不足", None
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
    rows = [k for k in (kline or [])
            if all(k.get(x) is not None for x in ("open", "high", "low", "close"))]
    if not rows:
        return {}
    kline = rows
    closes = [k["close"] for k in kline]
    highs = [k["high"] for k in kline]
    lows = [k["low"] for k in kline]
    vols = [k.get("vol") for k in kline]
    up, mid, lo = boll(closes)
    dif, dea, hist = macd(closes)
    kk, dd, jj = kdj(kline)
    adx_s, pdi, mdi = adx(kline)
    hv = hist_vol(closes, 20)
    mdd = max_drawdown(closes, n=60)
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
        # 第三阶段新增：ADX / OBV 代理（VWAP）/ 历史波动率 / 最大回撤 / ROC
        "adx": adx_s[-1], "di_plus": pdi[-1], "di_minus": mdi[-1],
        "vwap20": vwap(kline, 20)[-1],
        "hv20": hv[-1],
        "mdd60": mdd["max_dd_pct"] if mdd else None,
        "roc5": roc(closes, 5)[-1], "roc20": roc(closes, 20)[-1],
    }
    out["atr_pct"] = out["atr"] / closes[-1] * 100 if out["atr"] else None
    return out
