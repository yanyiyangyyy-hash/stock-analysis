#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据编排（兼容层）：业务 API 保持不变，底层落到 data/repository.py。

- fetch_kline / update_kline / update_quote / archive_snapshot 的旧签名与返回结构保持不变
  （测试与 compose 按旧契约 patch / 调用）。
- 每次实时拉取的来源、状态、质量与降级轨迹写入 data/quality 报告，compose 汇总进 facts。
- 数据缺失一律保留 None，不填 0。
"""
import json
import time
from datetime import datetime, timedelta

from data import repository
from data.normalization import num, symbol_of

from . import sources, store

# 最近一次 fetch_kline 的刷新元数据（compose 通过 kline_meta 读取，不影响旧返回契约）
_KLINE_META = {}


def _last_trading_day(now=None):
    """最近一个「应已收盘」的交易日（优先交易日历，否则周一至周五近似）。"""
    return repository.expected_trade_date(store.connect(), now=now)


def archive_snapshot(conn, date=None, progress=None):
    """全市场快照归档（股票+ETF+板块），带质量检查与来源落库。"""
    return repository.archive_snapshot(conn, date=date, progress=progress)


def update_kline(conn, typ, code, n=60, adjustment="qfq"):
    """更新单标的日K（前复权），返回 (行数, name)。"""
    rows, name = sources.fetch_kline_em(typ, code, n=n)
    if not rows:
        return 0, name
    norm = [{"trade_date": r["date"], "open": r["open"], "close": r["close"],
             "high": r["high"], "low": r["low"], "volume": r.get("vol"),
             "amount": r.get("amount"), "pct": r.get("pct")} for r in rows]
    n_written, _ = repository.write_kline(conn, typ, code, norm, source="eastmoney",
                                          adjustment=adjustment)
    return n_written, name


def fetch_kline(conn, typ, code, n=60, force=False):
    """读库优先，不足/过期时经网关刷新。返回升序旧键行 [{date,open,close,high,low,vol,amount,pct}]。

    刷新失败时保留库内旧数据（若可用），失败原因记录在 kline_meta(typ, code) 中。
    force=True 时忽略缓存直接刷新（阶段8定时行情更新使用）。
    """
    sym = symbol_of(typ, code)
    try:
        rows, meta = repository.fetch_kline(conn, typ, code, n=n, adjustment="qfq",
                                            force=force)
        meta = dict(meta)
    except Exception as e:  # noqa: BLE001  刷新/读库异常：旧缓存兜底
        meta = {"status": "failed", "provider": "", "note": f"{type(e).__name__}: {e}",
                "quality": None, "attempts": [], "refreshed": True, "stale": True}
        try:
            rows = repository.read_kline(conn, sym, n)
        except Exception:  # noqa: BLE001
            rows = []
    meta["target"] = sym
    meta["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _KLINE_META[sym] = meta
    return rows


def kline_meta(typ, code):
    """最近一次 fetch_kline 的元数据（status/provider/quality/note/attempts）。"""
    return dict(_KLINE_META.get(symbol_of(typ, code)) or {})


def update_quote(conn, typ, code, date=None, tries=7):
    """落地单标的盘口（含 ETF IOPV/溢价），带来源字段与质量报告。"""
    date = date or time.strftime("%Y-%m-%d")
    ck = f"quote:{typ}:{code}:{date}"
    cached = store.cache_get(conn, ck, ttl=60)
    if cached:
        return cached
    q = sources.fetch_quote_em(typ, code, tries=tries)
    q.setdefault("source", "eastmoney")
    q.setdefault("fetched_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    q = repository.save_quote(conn, typ, code, q, date)
    try:
        repository.report_quote(conn, typ, code, q, date=date)
    except Exception:  # noqa: BLE001  质量报告失败不影响行情落地
        pass
    store.cache_set(conn, ck, q)
    return q


def snapshot_rows(conn, typ, date=None, limit=None):
    date = date or store.meta_get(conn, "last_snapshot")
    if not date:
        return []
    sql = ("SELECT code,name,price,pct,volume,amount,turnover,pe,pb,mktcap,nmc,"
           "main_inflow,extra FROM snapshot WHERE date=? AND type=?")
    rows = conn.execute(sql, (date, typ)).fetchall()
    if limit:
        rows = rows[:limit]
    return rows


# ---------- 账本（M4） ----------

_STANCE_MAP = {"偏多": "看多", "偏空": "看空", "中性": "中性",
               "看多": "看多", "看空": "看空"}

# 账本结果统一为稳定枚举；旧账本里的中文值继续可读、可校准。
_LEDGER_RESULT_ALIASES = {
    "hit": "hit", "miss": "miss", "flat": "flat", "neutral": "neutral",
    "data_missing": "data_missing", "undetermined": "undetermined",
    "对": "hit", "正确": "hit", "命中": "hit",
    "错": "miss", "错误": "miss", "未命中": "miss",
    "平盘": "flat", "中性": "neutral",
    "无参考价": "data_missing", "no_ref": "data_missing", "无数据": "data_missing",
    "无法判断": "undetermined",
}
_LEDGER_RESULT_LABELS = {
    "hit": "对", "miss": "错", "flat": "平盘", "neutral": "中性",
    "data_missing": "数据缺失", "undetermined": "无法判断",
}


def ledger_result(value):
    """把新旧账本 result 规范为 hit/miss/flat/neutral/data_missing/undetermined。"""
    if value is None:
        return ""
    return _LEDGER_RESULT_ALIASES.get(str(value).strip(), "")


def ledger_result_label(value):
    """面向 CLI/报告的结果标签；未知旧值原样返回。"""
    canon = ledger_result(value)
    if canon:
        return _LEDGER_RESULT_LABELS.get(canon, canon)
    return str(value) if value not in (None, "") else "—"


def _ledger_timestamp(now=None):
    """统一 created/settled_at 的字符串格式；now 可为 datetime 或字符串。"""
    if now is None:
        return time.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(now, datetime):
        return now.strftime("%Y-%m-%d %H:%M:%S")
    s = str(now).strip().replace("T", " ")
    if len(s) == 10:
        s += " 00:00:00"
    return s[:19]


def _ledger_trade_date(as_of, conn):
    """校准/结算的截止交易日；默认取最近一个应有收盘的交易日。"""
    if as_of:
        return str(as_of).strip()[:10]
    return repository.expected_trade_date(conn)


def _ledger_close(conn, target, day):
    """读取结算日收盘价：优先 K 线（含板块），板块缺失时回退 sector_daily。"""
    row = conn.execute("SELECT close FROM kline WHERE symbol=? AND date=?",
                       (target, day)).fetchone()
    if row and row[0] is not None:
        return row[0], "kline_close"
    typ, _, code = str(target).partition(":")
    if typ in ("board", "sector") and code:
        row = conn.execute("SELECT close FROM sector_daily WHERE sector_code=? AND date=?",
                           (code, day)).fetchone()
        if row and row[0] is not None:
            return row[0], "sector_daily_close"
    return None, None


def _ledger_refresh(conn, target):
    """到期结算缺本地 K 线时按需刷新；失败不抛错，保留数据缺失状态。"""
    typ, sep, code = str(target).partition(":")
    if not sep or not typ or not code:
        return
    try:
        fetch_kline(conn, typ, code, n=500)
    except Exception:  # noqa: BLE001  证据不足时宁可保持 open/data_missing
        pass


def _ledger_ref_price(target, created):
    """返回 (参考价, 参考价日期)；缺失保持 None，不填 0。"""
    t = target or {}
    q = t.get("quote") or {}
    if q.get("price") is not None:
        day = str(q.get("fetched_at") or "")[:10] or created[:10]
        return q.get("price"), day
    for row in reversed(t.get("kline") or []):
        if row.get("close") is not None:
            return row.get("close"), (row.get("date") or created[:10])
    return None, None


def _ledger_regime(facts):
    """决策时目标所处市场状态（第三阶段 regime），旧数据缺省“未知”。"""
    r = (facts or {}).get("regime") or {}
    label = r.get("label") or r.get("state")
    return str(label) if label else "未知"


def _next_trading_day(base, days, conn=None):
    """结算日：优先用指数日历的真实交易日，无日历则跳过周末近似。"""
    try:
        if conn is not None:
            cal = repository.trade_calendar(conn)
            future = [d for d in cal if d > base]
            if len(future) >= days:
                return future[days - 1]
    except Exception:  # noqa: BLE001
        pass
    import datetime
    d = datetime.date.fromisoformat(base)
    step = 0
    while step < days:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            step += 1
    return d.isoformat()


def ledger_add(conn, target, facts, horizon, now=None):
    """run 后登记一次判断（中性也登记，数据不足不登记）。返回 ledger id。"""
    j = facts.get("judge") or {}
    lean = j.get("lean")
    stance = _STANCE_MAP.get(lean)
    if not stance:  # 数据不足或未知倾向：没有可检验的方向，不入账
        return None
    t = target or facts.get("target") or {}
    if not t or not t.get("typ") or not t.get("code"):
        return None
    created = _ledger_timestamp(now)
    ref, ref_date = _ledger_ref_price(t, created)
    try:
        h = int(horizon)
    except (TypeError, ValueError):
        h = 5
    h = max(1, h)
    settle = _next_trading_day(created[:10], h, conn=conn)
    cur = conn.execute(
        "INSERT INTO ledger(created,horizon,target,stance,conditions,invalidation,"
        "ref_price,ref_date,settle_date,status,rules,regime,settle_state) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (created, str(horizon),
         f"{t['typ']}:{t['code']}", stance,
         json.dumps(j.get("conditions") or [], ensure_ascii=False),
         json.dumps(j.get("refutes") or [], ensure_ascii=False),
         ref, ref_date, settle, "open",
         json.dumps(j.get("rules") or [], ensure_ascii=False),
         _ledger_regime(facts), "pending"))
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


def ledger_settle(conn, limit=50, as_of=None, allow_refresh=False):
    """按到期日的收盘价结算；不拿 review 时点的最新价冒充历史结算价。

    - 未到期保持 open；到期但无当日收盘价 → settle_state='data_missing'（仍 open，
      以后可重试），不当作失败或 0。
    - 幂等：只在 status='open' 时更新；重复调用不会重复计结果。
    - 平盘（收益率为 0）单列 flat，不算对/错；中性单列 neutral，不进方向准确率。
    - allow_refresh=True 时仅在本地缺结算日 K 线时按需刷新，刷新失败仍保持缺失。
    返回 (明细[], stats)。
    """
    cutoff = _ledger_trade_date(as_of, conn)
    rows = conn.execute(
        "SELECT * FROM ledger WHERE status='open' AND settle_date IS NOT NULL "
        "AND settle_date<=? ORDER BY settle_date, id LIMIT ?",
        (cutoff, limit)).fetchall()
    cols = [d[0] for d in conn.execute("SELECT * FROM ledger LIMIT 1").description]
    out = []
    refreshed = set()
    for r in rows:
        rec = dict(zip(cols, r))
        day = rec.get("settle_date")
        price, source = _ledger_close(conn, rec["target"], day)
        if price is None and allow_refresh and rec["target"] not in refreshed:
            refreshed.add(rec["target"])
            _ledger_refresh(conn, rec["target"])
            price, source = _ledger_close(conn, rec["target"], day)
        if price is None:
            msg = f"结算日 {day} 缺少收盘价"
            conn.execute(
                "UPDATE ledger SET settle_state='data_missing', note=? "
                "WHERE id=? AND status='open'", (msg, rec["id"]))
            out.append({**rec, "settle_state": "data_missing", "error": msg})
            continue
        ref = rec.get("ref_price")
        if ref in (None, 0):
            msg = "缺少参考价，无法判定"
            conn.execute(
                "UPDATE ledger SET status='settled', settle_price=?, result='data_missing', "
                "ret_pct=NULL, settle_source=?, settled_at=?, settle_state='data_missing', "
                "note=? WHERE id=? AND status='open'",
                (price, source, time.strftime("%Y-%m-%d %H:%M:%S"), msg, rec["id"]))
            out.append({**rec, "status": "settled", "settle_price": price,
                        "settle_source": source, "result": "data_missing",
                        "settle_state": "data_missing", "error": msg})
            continue
        pct = (price / ref - 1) * 100
        if rec.get("stance") == "中性":
            result = "neutral"
        elif rec.get("stance") in ("看多", "看空"):
            if abs(pct) < 1e-9:
                result = "flat"
            elif (rec["stance"] == "看多" and pct > 0) or (rec["stance"] == "看空" and pct < 0):
                result = "hit"
            else:
                result = "miss"
        else:
            result = "undetermined"
        note = f"按 {day} 收盘结算，较参考价 {pct:+.2f}%"
        cur = conn.execute(
            "UPDATE ledger SET status='settled', settle_price=?, result=?, ret_pct=?, "
            "settle_source=?, settled_at=?, settle_state='settled', note=? "
            "WHERE id=? AND status='open'",
            (price, result, pct, source, time.strftime("%Y-%m-%d %H:%M:%S"),
             note, rec["id"]))
        if cur.rowcount:
            out.append({**rec, "status": "settled", "settle_price": price,
                        "result": result, "ret_pct": pct, "pct": pct,
                        "settle_source": source, "settle_state": "settled",
                        "settled_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    conn.commit()
    judged = [o for o in out if o.get("result") in ("hit", "miss")]
    hits = sum(1 for o in judged if o["result"] == "hit")
    can_settle = [o for o in out if o.get("settle_state") == "settled"
                  and o.get("result") != "data_missing"]
    missing = [o for o in out if o.get("settle_state") == "data_missing"]
    stats = {"settled": len(can_settle), "judged": len(judged), "hits": hits,
             "misses": len(judged) - hits,
             "flat": sum(1 for o in out if o.get("result") == "flat"),
             "neutral": sum(1 for o in out if o.get("result") == "neutral"),
             "data_missing": len(missing), "attempted": len(out),
             "cutoff": cutoff,
             "hit_rate": hits / len(judged) * 100 if judged else None}
    return out, stats
