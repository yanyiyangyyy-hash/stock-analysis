# -*- coding: utf-8 -*-
"""v2.0 口径与校验（W4）：asof/source/basis 标记、价格单位校验、成交额折算通用。"""
import datetime
import time


def stamp(facts, basis="close", source="eastmoney+tencent"):
    """在 facts['meta'] 与 facts['stamp'] 上打口径标记（前者供 facts.json，后者供报告抬头）。"""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    m = facts.setdefault("meta", {})
    m["asof"] = ts
    m["basis"] = basis
    m["source"] = source
    facts["stamp"] = {"asof": ts, "basis": basis, "source": source}
    return facts


def session_elapsed(now=None):
    """今日 A 股已交易分钟数（9:30-11:30 / 13:00-15:00；收盘后=240）。"""
    now = now or datetime.datetime.now()
    t = now.hour * 60 + now.minute
    if t < 9 * 60 + 30:
        return 0
    if t <= 11 * 60 + 30:
        return t - (9 * 60 + 30)
    if t < 13 * 60:
        return 120
    if t <= 15 * 60:
        return 120 + (t - 13 * 60)
    return 240


def estimate_full_amount(live_amount, elapsed_min, full_min=240):
    """盘中成交额 → 全天口径。elapsed 不足 20 分钟时不做折算。"""
    if not live_amount or elapsed_min < 20:
        return None
    return round(live_amount * full_min / elapsed_min, 1)


def relabel_market_temp(temp, live_amount, elapsed_min):
    """按折算后成交额重算情绪分与标签（与 analysis.temperature_score 同权）。"""
    from . import analysis
    est = estimate_full_amount(live_amount, elapsed_min)
    if not est:
        return None
    temp["amount_raw"] = temp.get("total_amount")
    temp["elapsed_min"] = elapsed_min
    temp["total_amount"] = est
    temp["score"] = analysis.temperature_score(
        temp.get("up_ratio") or 0, temp.get("limit_up") or 0,
        temp.get("limit_down") or 0, est, temp.get("main_inflow") or 0)
    return {"label": analysis.temperature_label(temp["score"]),
            "amount_live": round(live_amount, 1), "amount_est": est}


def check_kline_units(rows, label="kline", hi=500000):
    """校验 K 线价格/成交额量级，返回错误列表。"""
    errs = []
    for r in rows:
        close = r.get("close")
        if not isinstance(close, (int, float)) or not (0.005 < close < hi):
            errs.append(f"{label} 收盘价异常: {r.get('date')} {close}")
            break
        amt = r.get("amount")
        if amt is not None and (not isinstance(amt, (int, float)) or amt < 0 or amt > 1e6):
            errs.append(f"{label} 成交额异常: {r.get('date')} {amt}")
            break
    return errs
