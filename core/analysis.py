#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分析层：市场温度、板块RS、历史相似统计（基于 SQLite 快照与K线）。"""
import json
import statistics

from . import indicators


def _f(x, default=None):
    try:
        return float(x) if x not in (None, "") else default
    except (TypeError, ValueError):
        return default


def market_temperature(conn, zt=None):
    """市场温度：涨跌分布、涨跌停、炸板率、成交额、情绪评分 0-100。"""
    row = conn.execute("SELECT MAX(date) FROM snapshot").fetchone()
    if not row or not row[0]:
        return None
    date = row[0]
    rows = conn.execute(
        "SELECT pct,amount,main_inflow FROM snapshot WHERE date=? AND type='stock'", (date,)).fetchall()
    if not rows:
        return None
    pcts = [r[0] for r in rows if r[0] is not None]
    ups = [p for p in pcts if p > 0.02]
    downs = [p for p in pcts if p < -0.02]
    flats = len(pcts) - len(ups) - len(downs)
    amt_vals = [r[1] for r in rows if r[1] is not None]
    total_amount = sum(amt_vals) if amt_vals else None
    limit_up = sum(1 for p in pcts if 9.6 <= p <= 10.6)
    limit_up20 = sum(1 for p in pcts if 19.6 <= p <= 20.6)
    limit_down = sum(1 for p in pcts if -10.6 <= p <= -9.6)
    limit_down20 = sum(1 for p in pcts if -20.6 <= p <= -19.6)
    mi_vals = [r[2] for r in rows if r[2] is not None]
    main_in = sum(mi_vals) if mi_vals else None
    buckets = {}
    for p in pcts:
        b = min(int(p // 2) if p >= 0 else int(p // 2 - (1 if p % 2 else 0)), 5)
        b = max(b, -6)
        buckets[b] = buckets.get(b, 0) + 1
    score = temperature_score(len(ups) / max(len(pcts), 1) * 100,
                              limit_up + limit_up20, limit_down + limit_down20,
                              total_amount, main_in)
    # 连板高度（涨停池）
    max_lbc = 0
    if zt and zt.get("up"):
        for it in zt["up"]:
            lbc = it.get("lbc") or 0
            max_lbc = max(max_lbc, lbc)
    zb_rate = None
    if zt:
        denom = (zt.get("up_tc") or 0) + (zt.get("zb_tc") or 0)
        zb_rate = (zt.get("zb_tc") or 0) / denom * 100 if denom else 0
    return {
        "date": date, "total": len(pcts), "up": len(ups), "down": len(downs),
        "flat": flats, "up_ratio": len(ups) / max(len(pcts), 1) * 100,
        "limit_up": limit_up + limit_up20, "limit_down": limit_down + limit_down20,
        "limit_up_main": limit_up, "limit_up20": limit_up20,
        "limit_down_main": limit_down, "limit_down20": limit_down20,
        "total_amount": total_amount, "main_inflow": main_in,
        "missing": {"pct": len(rows) - len(pcts),
                    "amount": len(rows) - len(amt_vals),
                    "main_inflow": len(rows) - len(mi_vals)},
        "buckets": buckets, "score": round(score, 1),
        "max_lbc": max_lbc, "zb_rate": zb_rate,
    }


def temperature_score(up_ratio, limit_up, limit_down, total_amount, main_inflow):
    """情绪评分：涨跌比 40 + 涨跌停差 30 + 成交额分位 20 + 主力净流入 10。"""
    score = 40 * (up_ratio / 100)
    score += 30 * max(0, (limit_up or 0) - (limit_down or 0)) / 120
    score += 20 * min(1.0, (total_amount or 0) / 25000)
    score += 10 * max(0, main_inflow or 0) / 600
    return round(max(0, min(100, score)), 1)


def temperature_label(score):
    if score >= 75:
        return "过热"
    if score >= 60:
        return "偏热"
    if score >= 40:
        return "中性"
    if score >= 25:
        return "偏冷"
    return "冰点"


def board_rs(conn, board_codes, n_hist=25):
    """板块相对强弱：今日 z 分数 + 5/20 日涨幅 + 全板块排名。"""
    row = conn.execute("SELECT MAX(date) FROM snapshot").fetchone()
    date = row[0] if row and row[0] else None
    if not date:
        return []
    allb = conn.execute(
        "SELECT code,name,pct,amount,extra FROM snapshot WHERE date=? AND type='board'", (date,)).fetchall()
    pcts = [r[2] for r in allb if r[2] is not None]
    med = statistics.median(pcts) if pcts else 0
    sd = statistics.pstdev(pcts) if len(pcts) > 1 else 1
    rank = {r[0]: i + 1 for i, r in enumerate(
        sorted(allb, key=lambda r: -(r[2] or -99)))}
    total = len(allb)
    out = []
    for b in allb:
        if b[0] not in board_codes:
            continue
        extra = json.loads(b[4] or "{}")
        kline_rows = conn.execute(
            "SELECT date,close FROM kline WHERE symbol=? ORDER BY date DESC LIMIT ?",
            (f"board:{b[0]}", n_hist + 1)).fetchall()
        closes = [r[1] for r in reversed(kline_rows)]
        pct5 = pct20 = None
        if len(closes) >= 6:
            pct5 = (closes[-1] / closes[-6] - 1) * 100
        if len(closes) >= 21:
            pct20 = (closes[-1] / closes[-21] - 1) * 100
        out.append({
            "code": b[0], "name": b[1], "pct": b[2], "amount": b[3],
            "z": (b[2] - med) / sd if b[2] is not None else None,
            "rank": rank.get(b[0]), "total": total,
            "pct5": pct5, "pct20": pct20,
            "up_cnt": extra.get("up"), "down_cnt": extra.get("down"),
            "leader": extra.get("leader"), "leader_pct": extra.get("leader_pct"),
        })
    out.sort(key=lambda x: -(x["pct"] or -99))
    return out


def history_stats(conn, symbol, win=10, topn=5, horizon=5):
    """历史统计：位置分位 + 相似形态样本的后市统计。"""
    rows = conn.execute(
        "SELECT date,close FROM kline WHERE symbol=? ORDER BY date", (symbol,)).fetchall()
    if len(rows) < win + horizon + 20:
        return {"n": len(rows), "similar": []}
    closes = [r[1] for r in rows]
    sim = indicators.similar_windows(closes, win=win, topn=topn, horizon=horizon)
    fwds = [s["fwd_pct"] for s in sim]
    stats = {
        "n": len(rows),
        "similar": [{"corr": round(s["corr"], 3), "fwd_pct": round(s["fwd_pct"], 2)}
                    for s in sim],
    }
    if fwds:
        stats["fwd_avg"] = round(statistics.mean(fwds), 2)
        stats["fwd_median"] = round(statistics.median(fwds), 2)
        stats["win_rate"] = round(sum(1 for x in fwds if x > 0) / len(fwds) * 100, 1)
        stats["worst"] = round(min(fwds), 2)
        stats["best"] = round(max(fwds), 2)
    rets5 = [(closes[i + 5] / closes[i] - 1) * 100 for i in range(len(closes) - 5)]
    stats["pct5_dist"] = {
        "mean": round(statistics.mean(rets5), 2),
        "p50": round(statistics.median(rets5), 2),
        "p90": round(sorted(rets5)[int(len(rets5) * 0.9)], 2),
        "p10": round(sorted(rets5)[int(len(rets5) * 0.1)], 2),
    }
    return stats
