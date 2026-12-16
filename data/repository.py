#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据仓储：读写数据库、缓存、质量报告与数据源尝试日志。

约定：
- 所有写库操作都落在 data/database.py 的连接上；不在此层做业务判断。
- K线只保留一种复权口径：写入口径与库内不一致时先删除旧序列再写入，绝不混算。
- 每次实时拉取都会生成质量报告（quality_reports）并记录失败/切源尝试（fetch_log）。
- 缺失值原样为 None，不填 0。
"""
import json
import time
from datetime import datetime, timedelta

from data import database as db
from data import quality as q
from data.normalization import (normalize_quote, normalize_snapshot_rows, now_str,
                                symbol_of)
from data.providers import gateway


def _weekday_expected(now=None):
    now = now or datetime.now()
    d = now.date()
    if (now.hour, now.minute) < (15, 10):
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def expected_trade_date(conn, now=None):
    """期望最后一个交易日：优先取指数 K 线日历（指数:sh000001），否则工作日近似。"""
    try:
        row = conn.execute(
            "SELECT MAX(date) FROM kline WHERE symbol='idx:sh000001'").fetchone()
        if row and row[0]:
            return row[0]
    except Exception:  # noqa: BLE001
        pass
    return _weekday_expected(now)


def trade_calendar(conn):
    """交易日历（指数 K 线日期集合），无数据时返回空列表。"""
    try:
        rows = conn.execute(
            "SELECT DISTINCT date FROM kline WHERE symbol='idx:sh000001' ORDER BY date"
        ).fetchall()
        return [r[0] for r in rows]
    except Exception:  # noqa: BLE001
        return []


# ---------------- 日志与质量报告 ----------------

def record_result(conn, scope, target, res):
    """把尝试轨迹写入 fetch_log（非 ok 尝试；切源成功另行标记）。"""
    if res is None:
        return
    ts = now_str()
    rows = []
    for a in (res.attempts or []):
        if a.get("status") != "ok":
            rows.append((ts, scope, str(target), a.get("provider", ""),
                         a.get("status", ""), (a.get("detail") or "")[:500]))
    if res.status == "ok_fallback" and res.provider:
        rows.append((ts, scope, str(target), res.provider, "ok_fallback",
                     (res.note or "")[:500]))
    if rows:
        db.upsert_many(conn, "fetch_log", rows,
                       ("ts", "scope", "target", "provider", "status", "detail"))


def save_quality(conn, scope, target, report):
    """写一条 quality_reports 记录。"""
    if not report:
        return
    ts = now_str()
    payload = {k: v for k, v in report.items()
               if k not in ("scope", "status", "score", "grade", "source", "adjustment")}
    db.upsert_many(conn, "quality_reports", [(
        ts, scope, str(target), report.get("status", ""), report.get("score"),
        report.get("grade", ""), report.get("source", ""),
        report.get("adjustment", ""), json.dumps(payload, ensure_ascii=False, default=str),
    )], ("ts", "scope", "target", "status", "score", "grade", "source",
         "adjustment", "payload"))


def quality_since(conn, since_ts, scope=None):
    """读取 since_ts 之后的质量报告（解析 payload）。"""
    sql = ("SELECT ts,scope,target,status,score,grade,source,adjustment,payload "
           "FROM quality_reports WHERE ts>=?")
    args = [since_ts]
    if scope:
        sql += " AND scope=?"
        args.append(scope)
    sql += " ORDER BY id"
    out = []
    for r in conn.execute(sql, args).fetchall():
        try:
            payload = json.loads(r[8] or "{}")
        except json.JSONDecodeError:
            payload = {}
        out.append({"ts": r[0], "scope": r[1], "target": r[2], "status": r[3],
                    "score": r[4], "grade": r[5], "source": r[6],
                    "adjustment": r[7], "payload": payload})
    return out


def fetch_log_since(conn, since_ts):
    rows = conn.execute(
        "SELECT ts,scope,target,provider,status,detail FROM fetch_log WHERE ts>=? "
        "ORDER BY id", (since_ts,)).fetchall()
    return [{"ts": r[0], "scope": r[1], "target": r[2], "provider": r[3],
             "status": r[4], "detail": r[5]} for r in rows]


def quality_summary(conn, since_ts):
    """本次运行的数据质量汇总（供 facts["data_quality"] 使用）。"""
    reports = quality_since(conn, since_ts)
    items = []
    warnings = []
    min_score = None
    for r in reports:
        sc = r.get("score")
        if sc is not None:
            min_score = sc if min_score is None else min(min_score, sc)
        issues = (r.get("payload") or {}).get("issues") or []
        item = {"scope": r["scope"], "target": r["target"], "status": r["status"],
                "score": r["score"], "grade": r["grade"], "source": r["source"],
                "issues": issues[:6]}
        items.append(item)
        if r["grade"] in ("C", "D"):
            warnings.append(
                f"数据质量 {r['grade']}（{r['score']}分）：{r['scope']} {r['target']} "
                f"来源 {r['source'] or '-'}" + (f"；{issues[0].get('detail')}" if issues else ""))
    fetches = fetch_log_since(conn, since_ts)
    returns = [{"scope": f["scope"], "target": f["target"], "provider": f["provider"],
                "status": f["status"], "detail": f["detail"]}
               for f in fetches if f["status"] in ("failed", "empty", "format",
                                                    "format_error", "ok_fallback")]
    return {"reports": items, "warnings": warnings, "fetches": returns,
            "min_score": min_score, "n_reports": len(items)}


# ---------------- K线 ----------------

_KLINE_KEYS = ("date", "open", "close", "high", "low", "vol", "amount", "pct",
               "source", "adjustment", "fetched_at")


def read_kline(conn, symbol, n=None):
    """读库内 K 线（升序）。返回旧版键名兼容的行（date/vol 等）。"""
    sql = ("SELECT date,open,close,high,low,vol,amount,pct,source,adjustment,fetched_at "
           "FROM kline WHERE symbol=? ORDER BY date DESC")
    args = [symbol]
    if n:
        sql += " LIMIT ?"
        args.append(n)
    rows = [dict(zip(_KLINE_KEYS, r)) for r in conn.execute(sql, args).fetchall()]
    return rows[::-1]


def write_kline(conn, typ, code, rows, source="", adjustment="qfq"):
    """写入 K 线：同 symbol 只保留一种复权口径（口径变化则先清旧序列）。"""
    sym = symbol_of(typ, code)
    adj = str(adjustment or "qfq")
    old = conn.execute("SELECT DISTINCT adjustment FROM kline WHERE symbol=?",
                       (sym,)).fetchone()
    replaced = False
    if rows and old and old[0] and old[0] != adj:
        conn.execute("DELETE FROM kline WHERE symbol=?", (sym,))
        replaced = True
    data = []
    for r in rows:
        data.append((sym, r.get("trade_date") or r.get("date"), r.get("open"),
                     r.get("close"), r.get("high"), r.get("low"),
                     r.get("volume") if r.get("volume") is not None else r.get("vol"),
                     r.get("amount"), r.get("pct"), source, adj,
                     r.get("fetched_at") or now_str()))
    if data:
        db.upsert_many(conn, "kline", data,
                       ("symbol", "date", "open", "close", "high", "low", "vol",
                        "amount", "pct", "source", "adjustment", "fetched_at"))
    return len(data), replaced


def fetch_kline(conn, typ, code, n=60, adjustment="qfq", force=False):
    """高阶取 K 线：读库优先；不足或过期时走网关刷新。

    返回 (rows, meta)。meta：status/provider/note/quality/attempts/refreshed/stale。
    网关失败时保留库内旧数据（若有），并把失败原因写入 meta（调用方应提示）。
    force=True 时跳过缓存判断，强制走网关刷新（阶段8每日收盘后更新使用）。
    """
    sym = symbol_of(typ, code)
    adj = str(adjustment or "qfq")
    expected = expected_trade_date(conn)
    rows = read_kline(conn, sym, n)
    meta = {"status": "cached", "provider": (rows[-1]["source"] if rows else ""),
            "note": "库内缓存", "quality": None, "attempts": [], "refreshed": False}
    variants = {r["adjustment"] for r in read_kline(conn, sym) if r.get("adjustment")}
    adj_mismatch = bool(variants) and (len(variants) > 1 or adj not in variants)
    stale = bool(rows) and rows[-1]["date"] < expected
    if len(rows) >= n and not stale and not adj_mismatch and not force:
        return rows, meta
    if adj_mismatch:
        meta["status"] = "adjustment"
        meta["note"] = f"库内复权口径 {sorted(variants)} 与请求 {adj} 不一致，触发重取"
    res = gateway.kline(typ, code, n=n, adjustment=adj)
    record_result(conn, "kline", sym, res)
    if res.ok and res.data.get("rows"):
        write_kline(conn, typ, code, res.data["rows"], source=res.provider,
                    adjustment=adj)
        rows = read_kline(conn, sym, n)
        report = q.kline_score(rows, source=res.provider, expected_last=expected,
                               calendar=trade_calendar(conn))
        report.update({"status": res.status, "source": res.provider,
                       "adjustment": adj, "attempts": res.attempts, "note": res.note})
        save_quality(conn, "kline", sym, report)
        meta.update(status=res.status, provider=res.provider, note=res.note,
                    quality=report, attempts=res.attempts, refreshed=True, stale=False)
    else:
        report = q.kline_score(rows, source=(rows[-1]["source"] if rows else ""),
                               expected_last=expected, calendar=trade_calendar(conn))
        report.update({"status": res.status, "source": res.provider or "",
                       "adjustment": adj, "attempts": res.attempts, "note": res.note})
        save_quality(conn, "kline", sym, report)
        meta.update(status=res.status, provider="", note=res.note, quality=report,
                    attempts=res.attempts, refreshed=True, stale=bool(rows))
    return rows, meta


# ---------------- 盘口 ----------------

def save_quote(conn, typ, code, qd, date):
    """写盘口（含 source/fetched_at，旧 schema 列名 + 新列）。"""
    qd = normalize_quote(qd, source=qd.get("source") or "eastmoney",
                         fetched_at=qd.get("fetched_at") or now_str())
    data_json = json.dumps({"main5d": qd.get("main5d", []),
                            "limit_up": qd.get("limit_up"),
                            "limit_down": qd.get("limit_down"),
                            "vol": qd.get("vol"), "amount": qd.get("amount"),
                            "turnover": qd.get("turnover")}, ensure_ascii=False)
    db.upsert_many(conn, "quote", [(
        date, typ, code, qd.get("name", ""), qd.get("price"), qd.get("prev_close"),
        qd.get("open"), qd.get("high"), qd.get("low"), qd.get("pct"), qd.get("iopv"),
        qd.get("premium"), qd.get("size"), data_json, qd.get("ts"),
        qd.get("source", ""), qd.get("fetched_at", ""),
    )], ("date", "type", "code", "name", "price", "prev_close", "open", "high",
         "low", "pct", "iopv", "premium", "size", "data", "ts", "source",
         "fetched_at"))
    return qd


def quote_context(conn, typ, code, date=None):
    """盘口质量检查上下文：K线最新收盘、快照价。"""
    sym = symbol_of(typ, code)
    klast = None
    try:
        r = conn.execute("SELECT date,close FROM kline WHERE symbol=? AND close IS NOT NULL "
                         "ORDER BY date DESC LIMIT 1", (sym,)).fetchone()
        if r:
            klast = r[1]
    except Exception:  # noqa: BLE001
        pass
    snap = None
    try:
        sdate = date or expected_trade_date(conn)
        r = conn.execute("SELECT price FROM snapshot WHERE date=? AND code=? AND price IS NOT NULL "
                         "LIMIT 1", (sdate, code)).fetchone()
        if r:
            snap = r[0]
    except Exception:  # noqa: BLE001
        pass
    return {"kline_last": klast, "snapshot_price": snap}


def report_quote(conn, typ, code, qd, date=None):
    ctx = quote_context(conn, typ, code, date)
    report = q.quote_score(qd, source=qd.get("source") or "", **ctx)
    report["note"] = ""
    save_quality(conn, "quote", symbol_of(typ, code), report)
    return report


# ---------------- 快照 ----------------

def archive_snapshot(conn, date=None, progress=None):
    """全市场快照归档（股票+ETF+板块），带质量检查。返回 {stock, etf, board} 行数。"""
    date = date or time.strftime("%Y-%m-%d")
    counts = {}
    expected = expected_trade_date(conn)
    for typ in ("stock", "etf", "board"):
        if progress:
            progress(f"抓取 {typ} 快照 …")
        res = gateway.snapshot(typ)
        record_result(conn, "snapshot", typ, res)
        if not res.ok:
            save_quality(conn, "snapshot", f"{typ}:{date}",
                         {"status": res.status, "score": 0.0, "grade": "D",
                          "source": "", "note": res.note, "issues": [{"code": res.status,
                                                                     "detail": res.note}]})
            raise RuntimeError(f"快照 {typ} 失败：{res.note}")
        rows = res.data
        data = []
        for r in rows:
            data.append((date, r["type"], r["code"], r["name"], r.get("price"),
                         r.get("pct"), r.get("volume"), r.get("amount"),
                         r.get("turnover"), r.get("pe"), r.get("pb"), r.get("mktcap"),
                         r.get("nmc"), r.get("main_inflow"),
                         r.get("extra") if isinstance(r.get("extra"), str)
                         else json.dumps(r.get("extra") or {}, ensure_ascii=False),
                         res.provider, now_str()))
        db.upsert_many(conn, "snapshot", data,
                       ("date", "type", "code", "name", "price", "pct", "volume",
                        "amount", "turnover", "pe", "pb", "mktcap", "nmc",
                        "main_inflow", "extra", "source", "fetched_at"))
        report = q.snapshot_score(rows, source=res.provider, expected_date=expected)
        report.update({"status": res.status, "note": res.note, "attempts": res.attempts})
        save_quality(conn, "snapshot", f"{typ}:{date}", report)
        counts[typ] = len(data)
        if progress:
            progress(f"  {typ}: {len(data)} 行（质量 {report['grade']} {report['score']}）")
    db.meta_set(conn, "last_snapshot", date)
    return counts


# ---------------- 板块（缓存修复：TTL 一致、只缓存完整结果、不去缓存截断数据） ----------------

BOARD_LIST_TTL = 600      # 全量列表缓存 10 分钟（原 docstring 口径）
BOARD_MEMBERS_TTL = 900   # 成分股缓存 15 分钟（原 docstring 口径）


def board_list(conn, typ="industry", topn=None, tries=2):
    key = f"board_list_full:{typ}"
    full = db.cache_get(conn, key, ttl=BOARD_LIST_TTL)
    if full:
        return full[:topn] if topn else list(full)
    res = gateway.board_list_page(typ, pn=1, pz=100, tries=tries)
    record_result(conn, "board_list", typ, res)
    if not res.ok:
        raise RuntimeError(f"板块列表失败：{res.note}")
    rows = res.data["rows"]
    if rows:
        db.cache_set(conn, key, rows)
    return rows[:topn] if topn else rows


def board_members(conn, code, topn=None, tries=3):
    key = f"board_members:{code}"
    hit = db.cache_get(conn, key, ttl=BOARD_MEMBERS_TTL)
    if hit and hit.get("complete"):
        rows = hit["rows"]
        return rows[:topn] if topn else rows
    rows = []
    complete = False
    for pn in range(1, 6):  # 最多 5 页 × 60 = 300 只
        res = gateway.board_members_page(code, pn=pn, pz=60, tries=tries)
        record_result(conn, "board_members", code, res)
        if not res.ok:
            if pn == 1:
                raise RuntimeError(f"板块成分获取失败：{res.note}")
            break
        rows.extend(res.data["rows"])
        total = res.data.get("total") or 0
        if pn * 60 >= total or not res.data["rows"]:
            complete = pn * 60 >= total
            break
    if rows and complete:
        db.cache_set(conn, key, {"rows": rows, "complete": True})
    if rows and not complete:
        # 不完整结果不进缓存（避免把截断清单当全量复用）
        pass
    return rows[:topn] if topn else rows
