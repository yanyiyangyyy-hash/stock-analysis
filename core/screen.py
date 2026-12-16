# -*- coding: utf-8 -*-
"""v2.0 选股器（W2）：板块内筛选，预算/板块权限/一手金额/固定因子。

展示指标（8）：今日涨幅、5日涨幅、20日涨幅、RSI14、换手率、PE、总市值、主力净流入。
当前评分仅使用 3 个动量因子：今日涨幅×0.2 + 5日涨幅×0.5 + 20日涨幅×0.3
（缺5日涨幅时用今日涨幅替代，缺20日涨幅按 0）；其余 5 项仅展示，不参与评分。
成本口径：一手 100 股；买入总成本 = 股款 + max(5, 股款×万2.5) + 过户费(股款×0.001%)；
卖出另计印花税 0.05%。显示“全包一手成本”= 买入总成本（含双边费用合计见说明）。
"""
import json
import time

from . import indicators, sources, store

BOARD_PREFIX = {
    "main": ("60", "00"),
    "chinext": ("300", "301"),
    "star": ("688",),
    "bse": ("4", "8", "92"),
}
COMM_RATE, COMM_MIN, TRANSFER_RATE, STAMP = 0.00025, 5.0, 0.00001, 0.0005


def board_of(code):
    if code.startswith(("300", "301")):
        return "chinext"
    if code.startswith("688"):
        return "star"
    if code.startswith(("4", "8", "92")):
        return "bse"
    return "main"


def buy_total(price):
    """一手买入总成本（元）：股款+最低佣金+过户费。"""
    val = price * 100
    return round(val + max(COMM_MIN, val * COMM_RATE) + val * TRANSFER_RATE, 2)


def roundtrip_fee(price):
    """一手双边交易费用合计（元）：双边佣金+双边过户费+卖出印花税。"""
    val = price * 100
    return round(2 * max(COMM_MIN, val * COMM_RATE) + 2 * val * TRANSFER_RATE
                 + val * STAMP, 2)


def _kline_factors(code):
    """腾讯前复权 K 线（30 根）推 5日/20日/RSI14。失败返回空。"""
    try:
        rows = sources.fetch_kline_tencent("stock", code, 30)
        closes = [r["close"] for r in rows if r.get("close")]
        pct5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else None
        pct20 = (closes[-1] / closes[-21] - 1) * 100 if len(closes) >= 21 else None
        rsi = indicators.rsi(closes, 14)[-1] if len(closes) >= 15 else None
        return {"pct5": None if pct5 is None else round(pct5, 1),
                "pct20": None if pct20 is None else round(pct20, 1),
                "rsi": None if rsi is None else round(rsi, 0)}
    except Exception:  # noqa: BLE001
        return {}


def screen(sector=None, budget=2000.0, boards="main", topn=15,
           kline_cap=40, min_amount=0.3, live=True):
    """返回 [{code,name,board,price,pct,pct5,pct20,rsi,pe,mktcap,amount,
    turnover,main_inflow,buy_total,lots,buy_cost,rest,score}]，按综合动量降序。"""
    conn = store.connect()
    if not sector:
        raise RuntimeError("screen 需要 --sector（板块名或 BK 代码）")
    cands = sources.board_lookup(conn, sector, max_results=3)
    if not cands:
        raise RuntimeError(f"板块查找失败: {sector}")
    bcode, bname, btyp = cands[0]
    allowed = tuple()
    for b in boards.split(","):
        allowed += BOARD_PREFIX.get(b.strip(), ())
    if not allowed:
        raise RuntimeError(f"未知板块权限 boards={boards}（main/chinext/star/bse）")

    members = sources.fetch_board_members(bcode) if live else []
    if not members:
        raise RuntimeError(f"板块成分拉取失败: {bcode}")

    pool = []
    for m in members:
        price = m.get("price")
        if not price or price <= 0:
            continue
        if m.get("name", "").startswith(("*ST", "ST")):
            continue
        if not m["code"].startswith(allowed):
            continue
        bt = buy_total(price)
        if bt > budget:
            continue
        amt = m.get("amount") or 0
        if amt < min_amount:
            continue
        pool.append({**m, "board": board_of(m["code"]), "buy_total": bt})

    # 流动性靠前的才拉 K 线因子（腾讯接口，避免超时）
    pool.sort(key=lambda x: -(x.get("amount") or 0))
    for m in pool[:kline_cap]:
        m.update(_kline_factors(m["code"]))

    for m in pool:
        pct = m.get("pct") or 0
        score = pct * 0.2 + (m.get("pct5") or pct) * 0.5 + (m.get("pct20") or 0) * 0.3
        m["score"] = round(score, 1)
        m["lots"] = int(budget // m["buy_total"])
        m["buy_cost"] = round(m["lots"] * m["buy_total"], 2)
        m["rest"] = round(budget - m["buy_cost"], 2)

    pool.sort(key=lambda x: -x["score"])
    rows = pool[:topn]
    params = {"sector": sector, "board_code": bcode, "board_name": bname,
              "budget": budget, "boards": boards, "topn": topn,
              "min_amount": min_amount, "n_pool": len(pool)}
    try:
        store.upsert_many(conn, "screen_runs", [
            (None, time.strftime("%Y-%m-%d %H:%M:%S"),
             json.dumps(params, ensure_ascii=False),
             json.dumps(rows, ensure_ascii=False))], ("id", "ts", "params_json", "result_json"))
    except Exception:  # noqa: BLE001
        pass
    return rows, params
