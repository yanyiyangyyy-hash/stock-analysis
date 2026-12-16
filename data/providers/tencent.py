#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯数据源适配器（K线和盘口的备用源；外围指数/DXY 的主源）。"""
import json
import re
import time

from data.normalization import num
from data.providers.util import ProviderError, em_get_text

_QT_URL = "https://qt.gtimg.cn/q={sym}"
_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_DXY_URL = "https://qt.gtimg.cn/q=whDINIW"
_GLOBAL_INDEX_SYMBOLS = "usDJI,usIXIC,usINX,r_hkHSI,r_hkHSTECH"


def _symbol(typ, code):
    c = str(code).split(".")[-1]
    if typ == "idx":
        if c[:2] in ("sh", "sz"):
            return c
        return ("sh" if c.startswith("0") else "sz") + c
    if typ == "etf":
        return ("sh" if c.startswith("5") else "sz") + c
    return ("sh" if c.startswith(("6", "9")) else "sz") + c


def kline(typ, code, n=60, adjustment="qfq", tries=3):
    """腾讯日K（qfq / 不复权）。返回 (raw_rows 升序, name)。amount 无数据→None。"""
    if typ == "board":
        raise ProviderError("unsupported", "腾讯日K不支持板块", "tencent")
    if adjustment not in ("qfq", "none"):
        raise ProviderError("unsupported", f"腾讯日K不支持复权口径 {adjustment}", "tencent")
    sym = _symbol(typ, code)
    count = max(n + 10, 30)
    qfq_part = "qfq" if adjustment == "qfq" else ""
    txt = em_get_text(_KLINE_URL, {"param": f"{sym},day,,,{count},{qfq_part}"}, tries=tries)
    try:
        d = json.loads(txt)
    except json.JSONDecodeError as e:
        raise ProviderError("format", f"腾讯日K JSON 解析失败: {e}", "tencent")
    node = (d.get("data") or {}).get(sym) or {}
    rows = node.get("qfqday") or node.get("day") or []
    parsed = []
    for p in rows:
        if len(p) < 6:
            raise ProviderError("format", f"腾讯日K字段不足: {p!r}", "tencent")
        parsed.append({"date": p[0], "open": num(p[1]), "close": num(p[2]),
                       "high": num(p[3]), "low": num(p[4]),
                       "vol": num(p[5]), "amount": None, "pct": None})
    prev = None
    for r in parsed:
        if r["close"] is not None and prev not in (None, 0):
            r["pct"] = (r["close"] / prev - 1) * 100
        prev = r["close"] if r["close"] is not None else prev
    arr = (node.get("qt") or {}).get(sym) or []
    name = arr[1] if len(arr) > 1 else ""
    return parsed[-n:], name


def quote(typ, code, tries=3):
    """腾讯盘口（指数/个股/ETF）。缺失字段为 None（腾讯不提供涨停价/净值等）。"""
    sym = _symbol(typ, code)
    txt = em_get_text(_QT_URL.format(sym=sym), encoding="gbk", tries=tries)
    m = re.search(r'="([^"]*)"', txt)
    if not m:
        raise ProviderError("empty", f"腾讯盘口无数据: {sym}", "tencent")
    f = m.group(1).split("~")
    if len(f) < 38 or not f[3]:
        raise ProviderError("format", f"腾讯盘口字段不足: {sym}", "tencent")
    price, prev = num(f[3]), num(f[4])
    pct = num(f[32]) if f[32] else (
        (price / prev - 1) * 100 if price is not None and prev else None)
    return {
        "code": f[2] or str(code), "name": f[1], "price": price, "prev_close": prev,
        "open": num(f[5]), "high": num(f[33]), "low": num(f[34]), "pct": pct,
        "vol": num(f[6]), "amount": num(f[37]) / 1e4 if num(f[37]) is not None else None,
        "turnover": num(f[38]), "limit_up": None, "limit_down": None,
        "iopv": None, "premium": None, "size": None, "main5d": [],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def indices():
    """腾讯美股/港股指数 → {code: {name,price,pct,time}}。"""
    txt = em_get_text(_QT_URL.format(sym=_GLOBAL_INDEX_SYMBOLS), encoding="gbk")
    out = {}
    for m in re.finditer(r'v_(\S+?)="([^"]*)"', txt):
        f = m.group(2).split("~")
        if len(f) < 34:
            continue
        out[m.group(1)] = {"name": f[1], "price": num(f[3]),
                           "pct": num(f[32]) if f[32] not in ("", None) else None,
                           "time": f[30]}
    if not out:
        raise ProviderError("empty", "腾讯外围指数无数据", "tencent")
    return out


def dxy():
    """腾讯美元指数实时 → {price, prev, pct, ts}。"""
    txt = em_get_text(_DXY_URL)
    parts = txt.split("~")
    if len(parts) < 4:
        raise ProviderError("format", "DXY 解析失败", "tencent")
    return {"price": num(parts[3]), "prev": num(parts[6]),
            "pct": num(parts[-2]) if len(parts) >= 13 else None,
            "ts": parts[5] if len(parts) >= 6 else ""}
