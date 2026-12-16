#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""市场状态识别（第三阶段）。

用可解释规则把行情划分为：上升趋势 / 下降趋势 / 震荡市场 / 高波动市场。
规则（阈值集中在本文件，报告会原样展示）：
1. 历史波动率 HV20（年化，%）>= 40% 或 ATR% >= 5% → 高波动市场（优先判定）。
2. ADX14 >= 20 且 MA20 > MA60 且 收盘 >= MA20 且 +DI > -DI → 上升趋势。
3. ADX14 >= 20 且 MA20 < MA60 且 收盘 <= MA20 且 -DI > +DI → 下降趋势。
4. 其余 → 震荡市场。
5. 少于 60 根 K 线 → 数据不足。
不使用机器学习；阈值写在 HIGH_VOL_ANN / HIGH_VOL_ATR / ADX_TREND 中。
"""
from . import indicators as ind

HIGH_VOL_ANN = 40.0   # 年化历史波动率（%）阈值
HIGH_VOL_ATR = 5.0    # ATR/收盘（%）阈值
ADX_TREND = 20.0
MIN_BARS = 60


def detect(kline, label=""):
    """返回 {label, trend, metrics, rule, evidence}；数据不足时 label=数据不足。"""
    rows = [k for k in (kline or [])
            if all(k.get(x) is not None for x in ("open", "high", "low", "close"))]
    rows.sort(key=lambda r: r.get("date") or "")
    base = {"label": "数据不足", "trend": "未知", "label_name": label,
            "metrics": {}, "rule": "K线不足 %d 根" % MIN_BARS, "evidence": []}
    if len(rows) < MIN_BARS:
        return base
    closes = [r["close"] for r in rows]
    ma20, ma60 = ind.sma(closes, 20)[-1], ind.sma(closes, 60)[-1]
    adx_s, pdi, mdi = ind.adx(rows, 14)
    adx_v, dp, dm = adx_s[-1], pdi[-1], mdi[-1]
    hv = ind.hist_vol(closes, 20)[-1]
    atr_s = ind.atr(rows, 14)
    atr_pct = atr_s[-1] / closes[-1] * 100 if atr_s[-1] else None
    close = closes[-1]
    evidence = []
    trend = "震荡"
    if ma20 is not None and ma60 is not None:
        evidence.append(f"收盘 {close:.2f}，MA20 {ma20:.2f}，MA60 {ma60:.2f}")
    if adx_v is not None:
        evidence.append(f"ADX14 {adx_v:.1f}，+DI {dp:.1f} / -DI {dm:.1f}")
    if hv is not None:
        evidence.append(f"HV20 {hv:.1f}%（年化）")
    if atr_pct is not None:
        evidence.append(f"ATR14/收盘 {atr_pct:.2f}%")

    high_vol = ((hv is not None and hv >= HIGH_VOL_ANN)
                or (atr_pct is not None and atr_pct >= HIGH_VOL_ATR))
    if high_vol:
        state, trend = "高波动市场", "高波动"
        rule = (f"HV20>= {HIGH_VOL_ANN:.0f}% 或 ATR%>={HIGH_VOL_ATR:.0f}%"
                f"（HV20={hv if hv is not None else '—'}，ATR%={atr_pct if atr_pct is not None else '—'}）")
    elif (adx_v is not None and ma20 is not None and ma60 is not None
          and adx_v >= ADX_TREND and ma20 > ma60 and close >= ma20
          and dp is not None and dm is not None and dp > dm):
        state, trend = "上升趋势", "上升"
        rule = f"ADX>={ADX_TREND:.0f}、MA20>MA60、收盘>=MA20、+DI>-DI"
    elif (adx_v is not None and ma20 is not None and ma60 is not None
          and adx_v >= ADX_TREND and ma20 < ma60 and close <= ma20
          and dp is not None and dm is not None and dm > dp):
        state, trend = "下降趋势", "下降"
        rule = f"ADX>={ADX_TREND:.0f}、MA20<MA60、收盘<=MA20、-DI>+DI"
    else:
        state = "震荡市场"
        rule = f"未满足趋势条件（ADX<{ADX_TREND:.0f} 或均线未同向排列）"
    return {"label": state, "trend": trend, "label_name": label,
            "metrics": {"close": close, "ma20": ma20, "ma60": ma60, "adx": adx_v,
                        "di_plus": dp, "di_minus": dm, "hv20": hv,
                        "atr_pct": atr_pct},
            "rule": rule, "evidence": evidence}
