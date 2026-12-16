#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据标准化层：统一代码、交易日期、价格、成交量/额与复权口径。

规范字段（与数据库列名兼容，见 data/database.py）：
- K线：symbol, trade_date, open, high, low, close, volume, amount, pct,
  source, adjustment, fetched_at
- 盘口：code, name, price, prev_close, open, high, low, pct, vol, amount,
  turnover, limit_up, limit_down, iopv, premium, size, main5d, source,
  fetched_at, ts
- 快照：type, code, name, price, pct, volume, amount, turnover, pe, pb,
  mktcap, nmc, main_inflow, extra, source, fetched_at

约定：
- 所有缺失/无法解析的数值返回 None，**不填 0**（0 是真实行情值，不能与缺失混用）。
- 不同复权口径不做任何换算，只原样标注 adjustment，调用方不得混合计算。
"""
import datetime as _dt
import math
import time

ADJUSTMENTS = ("qfq", "hfq", "none")
ADJUSTMENT_LABELS = {"qfq": "前复权", "hfq": "后复权", "none": "不复权"}

QUOTE_NUM_FIELDS = ("price", "prev_close", "open", "high", "low", "pct", "vol",
                    "amount", "turnover", "limit_up", "limit_down", "iopv",
                    "premium", "size")
SNAPSHOT_NUM_FIELDS = ("price", "pct", "volume", "amount", "turnover", "pe",
                       "pb", "mktcap", "nmc", "main_inflow")
KLINE_NUM_FIELDS = ("open", "high", "low", "close", "volume", "amount", "pct")


def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def num(v):
    """安全转 float；None/空串/占位符/NaN/Inf → None。"""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        if s in ("", "-", "--", "None", "null", "N/A"):
            return None
        v = s
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return x


def code6(code):
    """统一证券代码：去市场前缀/后缀，保留数字（指数代码保留 sh/sz 前缀）。"""
    s = str(code or "").strip().lower()
    if s.startswith(("sh", "sz", "bj")) and s[2:].isdigit():
        return s
    s = s.split(".")[-1]
    return s


def symbol_of(typ, code):
    c = code6(code)
    if typ == "idx":
        if c[:2] in ("sh", "sz", "bj"):
            return f"idx:{c}"
        return f"idx:{'sh' if c.startswith('0') else 'sz'}{c}"
    return f"{typ}:{c}"


def split_symbol(symbol):
    typ, _, code = str(symbol or "").partition(":")
    return typ, code


def norm_date(v):
    """统一交易日期为 YYYY-MM-DD；无法解析返回 None。"""
    if v is None or v == "":
        return None
    if isinstance(v, _dt.datetime):
        return v.date().isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    s = str(v).strip().replace("/", "-").replace(".", "-")
    if "T" in s:
        s = s.split("T", 1)[0]
    if " " in s:
        s = s.split(" ", 1)[0]
    parts = s.split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        try:
            return _dt.date(int(parts[0]), int(parts[1]), int(parts[2])).isoformat()
        except ValueError:
            return None
    return None


def normalize_adjustment(v, default="qfq"):
    s = str(v or "").strip().lower()
    if s in ("", "none", "null"):
        return default
    aliases = {"qfq": "qfq", "hfq": "hfq", "前复权": "qfq", "后复权": "hfq",
               "不复权": "none", "0": "none", "1": "qfq", "2": "hfq"}
    return aliases.get(s, default)


def _row_pct(r):
    """优先用显式 pct，否则按相邻收盘价计算（首根无法计算 → None）。"""
    p = num(r.get("pct"))
    return p


def normalize_kline_row(raw, symbol, source="", adjustment="qfq", fetched_at=None):
    """单根原始 K 线 → 规范 K 线行（缺失为 None）。"""
    r = raw or {}
    return {
        "symbol": symbol,
        "trade_date": norm_date(r.get("trade_date") or r.get("date")),
        "open": num(r.get("open")), "high": num(r.get("high")),
        "low": num(r.get("low")), "close": num(r.get("close")),
        "volume": num(r.get("volume") if r.get("volume") is not None else r.get("vol")),
        "amount": num(r.get("amount")),
        "pct": num(r.get("pct")),
        "source": str(source or r.get("source") or ""),
        "adjustment": normalize_adjustment(adjustment or r.get("adjustment")),
        "fetched_at": str(fetched_at or r.get("fetched_at") or now_str()),
    }


def normalize_kline(raw_rows, symbol, source="", adjustment="qfq", fetched_at=None):
    """原始 K 线列表 → {"rows": 规范行(按日期升序), "issues": 标准化问题清单}。

    issues 的 code：missing_date / duplicate_date / missing_ohlc / bad_ohlc /
    missing_volume / missing_amount。
    """
    fetched_at = fetched_at or now_str()
    out, issues = {}, []
    for i, r in enumerate(raw_rows or []):
        row = normalize_kline_row(r, symbol, source, adjustment, fetched_at)
        d = row["trade_date"]
        if not d:
            issues.append({"code": "missing_date", "index": i})
            continue
        if d in out:
            issues.append({"code": "duplicate_date", "trade_date": d})
        if any(row[k] is None for k in ("open", "high", "low", "close")):
            issues.append({"code": "missing_ohlc", "trade_date": d})
        elif not (row["high"] >= max(row["open"], row["close"])
                  and row["low"] <= min(row["open"], row["close"])
                  and row["high"] >= row["low"]):
            issues.append({"code": "bad_ohlc", "trade_date": d})
        if row["volume"] is None:
            issues.append({"code": "missing_volume", "trade_date": d})
        if row["amount"] is None:
            issues.append({"code": "missing_amount", "trade_date": d})
        out[d] = row
    rows = [out[k] for k in sorted(out)]
    # 首根补算涨跌幅（源未给出时）：仅当缺失且存在前一根时无法回填头部，故保持 None
    if rows:
        for i, row in enumerate(rows):
            if row["pct"] is None and i > 0 and rows[i - 1]["close"] and row["close"]:
                row["pct"] = round((row["close"] / rows[i - 1]["close"] - 1) * 100, 2)
    return {"rows": rows, "issues": issues}


def normalize_quote(raw, source="", fetched_at=None):
    """原始盘口 → 规范盘口（缺失为 None；保留原始键名以兼容现有消费方）。"""
    r = raw or {}
    q = {k: num(r.get(k)) for k in QUOTE_NUM_FIELDS}
    q["code"] = str(r.get("code") or "")
    q["name"] = str(r.get("name") or "")
    q["main5d"] = []
    for m in (r.get("main5d") or []):
        if isinstance(m, dict):
            q["main5d"].append({"date": norm_date(m.get("date")),
                                "main": num(m.get("main"))})
    q["ts"] = str(r.get("ts") or "")
    q["source"] = str(source or r.get("source") or "")
    q["fetched_at"] = str(fetched_at or r.get("fetched_at") or now_str())
    return q


def normalize_snapshot_row(raw, source="", fetched_at=None):
    r = raw or {}
    row = {"type": r.get("type", ""), "code": code6(r.get("code", "")),
           "name": str(r.get("name") or "")}
    for k in SNAPSHOT_NUM_FIELDS:
        row[k] = num(r.get(k))
    extra = r.get("extra")
    row["extra"] = extra if isinstance(extra, str) else json_dumps(extra or {})
    row["source"] = str(source or "")
    row["fetched_at"] = str(fetched_at or now_str())
    return row


def normalize_snapshot_rows(raw_rows, source="", fetched_at=None):
    fetched_at = fetched_at or now_str()
    out, issues = [], []
    for i, r in enumerate(raw_rows or []):
        row = normalize_snapshot_row(r, source, fetched_at)
        if not row["code"]:
            issues.append({"code": "missing_code", "index": i})
            continue
        if row["price"] is None:
            issues.append({"code": "missing_price", "code": row["code"]})
        out.append(row)
    return {"rows": out, "issues": issues}


def json_dumps(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)
