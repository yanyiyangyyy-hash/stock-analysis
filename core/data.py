#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据编排：每日快照归档、K线更新、行情落地。"""
import json
import time
from datetime import datetime, timedelta

from . import sources, store


def _last_trading_day(now=None):
    """最近一个「应已收盘」的交易日（周一至周五；15:10 前算上一交易日）。

    仅用于缓存新鲜度判断：节假日会多触发一次拉取（拿回同日数据），无害。
    """
    now = now or datetime.now()
    d = now.date()
    if (now.hour, now.minute) < (15, 10):
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def archive_snapshot(conn, date=None, progress=None):
    """全市场快照归档（股票+ETF+板块），返回 {stock, etf, board} 行数。"""
    date = date or time.strftime("%Y-%m-%d")
    counts = {}
    for typ, fn in (("stock", sources.fetch_stock_rows),
                    ("etf", sources.fetch_etf_rows),
                    ("board", sources.fetch_board_rows)):
        if progress:
            progress(f"抓取 {typ} 快照 …")
        rows = fn()
        data = []
        for r in rows:
            data.append((date, r["type"], r["code"], r["name"], r["price"], r["pct"],
                         r["volume"], r["amount"], r["turnover"], r["pe"], r["pb"],
                         r["mktcap"], r["nmc"], r["main_inflow"], r["extra"]))
        store.upsert_many(conn, "snapshot",
                          data,
                          ("date", "type", "code", "name", "price", "pct", "volume",
                           "amount", "turnover", "pe", "pb", "mktcap", "nmc",
                           "main_inflow", "extra"))
        counts[typ] = len(data)
        if progress:
            progress(f"  {typ}: {len(data)} 行")
    store.meta_set(conn, "last_snapshot", date)
    return counts


def update_kline(conn, typ, code, n=60):
    """更新单标的前复权日K，返回行数。"""
    rows, name = sources.fetch_kline_em(typ, code, n=n)
    data = [(f"{typ}:{code}", r["date"], r["open"], r["close"], r["high"], r["low"],
             r["vol"], r["amount"], r["pct"]) for r in rows]
    store.upsert_many(conn, "kline", data,
                      ("symbol", "date", "open", "close", "high", "low",
                       "vol", "amount", "pct"))
    return len(data), name


def fetch_kline(conn, typ, code, n=60):
    """读库优先，不足时实时拉取并 upsert。返回升序 [{date,open,close,high,low,vol,amount,pct}]。"""
    sym = f"{typ}:{code}"

    def _rows():
        rs = conn.execute(
            "SELECT date,open,close,high,low,vol,amount,pct FROM kline "
            "WHERE symbol=? ORDER BY date DESC LIMIT ?", (sym, n)).fetchall()
        keys = ("date", "open", "close", "high", "low", "vol", "amount", "pct")
        return [dict(zip(keys, r)) for r in rs][::-1]

    rows = _rows()
    stale = bool(rows) and rows[-1]["date"] < _last_trading_day()
    if len(rows) < n or stale:
        try:
            update_kline(conn, typ, code, n)
            rows = _rows()
        except Exception:  # noqa: BLE001  刷新失败时用旧缓存兜底
            pass
    return rows


def update_quote(conn, typ, code, date=None, tries=7):
    """落地单标的盘口（含ETF IOPV/溢价）。"""
    date = date or time.strftime("%Y-%m-%d")
    ck = f"quote:{typ}:{code}:{date}"
    cached = store.cache_get(conn, ck, ttl=60)
    if cached:
        return cached
    q = sources.fetch_quote_em(typ, code, tries=tries)
    conn.execute(
        "INSERT OR REPLACE INTO quote(date,type,code,name,price,prev_close,open,high,low,"
        "pct,iopv,premium,size,data,ts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (date, typ, q["code"], q["name"], q["price"], q["prev_close"], q["open"],
         q["high"], q["low"], q["pct"], q["iopv"], q["premium"], q["size"],
         json.dumps({"main5d": q["main5d"], "limit_up": q["limit_up"],
                     "limit_down": q["limit_down"], "vol": q["vol"],
                     "amount": q["amount"], "turnover": q["turnover"]},
                    ensure_ascii=False),
         q["ts"]))
    conn.commit()
    store.cache_set(conn, ck, q)
    return q


def snapshot_rows(conn, typ, date=None, limit=None):
    date = date or store.meta_get(conn, "last_snapshot")
    if not date:
        return []
    sql = f"SELECT code,name,price,pct,volume,amount,turnover,pe,pb,mktcap,nmc,main_inflow,extra FROM snapshot WHERE date=? AND type=?"
    rows = conn.execute(sql, (date, typ)).fetchall()
    if limit:
        rows = rows[:limit]
    return rows


# ---------- 账本（M4） ----------

_STANCE_MAP = {"偏多": "看多", "偏空": "看空", "中性": "中性"}


def _next_trading_day(base, days):
    """近似结算日：跳过周末向前推 days 个交易日。"""
    import datetime
    d = datetime.date.fromisoformat(base)
    step = 0
    while step < days:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            step += 1
    return d.isoformat()


def ledger_add(conn, target, facts, horizon):
    """run 后登记一次带方向的判断（中性也登记，便于复盘）。返回 ledger id。"""
    j = facts.get("judge") or {}
    t = facts.get("target") or {}
    if not t:
        return None
    ref = (t.get("quote") or {}).get("price") or (t["kline"][-1]["close"] if t.get("kline") else None)
    settle = _next_trading_day(time.strftime("%Y-%m-%d"), horizon)
    cur = conn.execute(
        "INSERT INTO ledger(created,horizon,target,stance,conditions,invalidation,"
        "ref_price,settle_date,status,rules) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (time.strftime("%Y-%m-%d %H:%M:%S"), str(horizon),
         f"{target['typ']}:{target['code']}", _STANCE_MAP.get(j.get("lean"), "中性"),
         json.dumps(j.get("conditions") or [], ensure_ascii=False),
         json.dumps(j.get("refutes") or [], ensure_ascii=False),
         ref, settle, "open",
         json.dumps(j.get("rules") or [], ensure_ascii=False)))
    conn.commit()
    return cur.lastrowid


def ledger_open(conn, target=None):
    """未结算条目。"""
    if target:
        rows = conn.execute("SELECT * FROM ledger WHERE status='open' AND target=? "
                            "ORDER BY created DESC", (target,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM ledger WHERE status='open' "
                            "ORDER BY created DESC").fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM ledger LIMIT 1").description]
    return [dict(zip(cols, r)) for r in rows]


def ledger_settle(conn, limit=50):
    """结算到期条目：以现价对比参考价判定对错。返回 {settled[], stats}。"""
    today = time.strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT * FROM ledger WHERE status='open' AND settle_date<=? LIMIT ?",
        (today, limit)).fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM ledger LIMIT 1").description]
    out = []
    for r in rows:
        rec = dict(zip(cols, r))
        typ, code = rec["target"].split(":", 1)
        price = None
        try:
            q = sources.fetch_quote_em(typ, code, tries=3)
            price = q["price"]
        except Exception:  # noqa: BLE001  实时失败 → 退回当日已落库盘口
            qrow = conn.execute(
                "SELECT price FROM quote WHERE date=? AND type=? AND code=? "
                "ORDER BY ts DESC LIMIT 1", (today, typ, code)).fetchone()
            if qrow:
                price = qrow[0]
        if price is None:
            out.append({**rec, "error": "实时与库内盘口均无价格"})
            continue
        pct = (price / rec["ref_price"] - 1) * 100 if rec["ref_price"] else None
        if rec["stance"] == "中性":
            result = "中性"
        elif pct is None:
            result = "无参考价"
        else:
            result = "对" if (rec["stance"] == "看多") == (pct >= 0) else "错"
        conn.execute("UPDATE ledger SET status='settled', settle_price=?, result=?, note=? "
                     "WHERE id=?", (price, result, f"结算价较参考价 {pct:+.2f}%" if pct is not None else "",
                                   rec["id"]))
        out.append({**rec, "settle_price": price, "pct": pct, "result": result})
    conn.commit()
    judged = [o for o in out if o.get("result") in ("对", "错")]
    hits = sum(1 for o in judged if o["result"] == "对")
    stats = {"settled": len(out), "judged": len(judged), "hits": hits,
             "hit_rate": hits / len(judged) * 100 if judged else None}
    return out, stats
