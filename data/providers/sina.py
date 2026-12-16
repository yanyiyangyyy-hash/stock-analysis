#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新浪数据源适配器（行情末级兜底；全球期货日K）。"""
import json
import re
import time

from data.normalization import num
from data.providers.util import ProviderError, em_get_text

_HQ_URL = "https://hq.sinajs.cn/list={sym}"
_GF_URL = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t="
           "/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={sym}")


def _symbol(typ, code):
    c = str(code).split(".")[-1]
    if c[:2] in ("sh", "sz", "bj"):
        return c
    if typ == "idx":
        return ("sh" if c.startswith("0") else "sz") + c
    if typ == "etf":
        return ("sh" if c.startswith("5") else "sz") + c
    return ("sh" if c.startswith(("6", "9")) else "sz") + c


def quote(typ, code, tries=2):
    """新浪盘口兜底（个股/ETF/指数）。新浪不提供涨跌停价/换手/净值等。"""
    sym = _symbol(typ, code)
    txt = em_get_text(_HQ_URL.format(sym=sym), encoding="gbk", tries=tries,
                      referer="https://finance.sina.com.cn/")
    m = re.search(r'="([^"]*)"', txt)
    if not m or not m.group(1):
        raise ProviderError("empty", f"新浪盘口无数据: {sym}", "sina")
    f = m.group(1).split(",")
    if len(f) < 32:
        raise ProviderError("format", f"新浪盘口字段不足: {sym}", "sina")
    price, prev = num(f[3]), num(f[2])
    vol = num(f[8])
    amount = num(f[9])
    pct = (price / prev - 1) * 100 if price is not None and prev else None
    ts = f"{f[30]} {f[31]}" if f[30] and f[31] else time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "code": str(code), "name": f[0], "price": price, "prev_close": prev,
        "open": num(f[1]), "high": num(f[4]), "low": num(f[5]), "pct": pct,
        # 新浪量单位=股（东财/腾讯口径为手），统一换算为手；金额单位=元 → 亿
        "vol": vol / 100 if vol is not None else None,
        "amount": amount / 1e8 if amount is not None else None,
        "turnover": None, "limit_up": None, "limit_down": None,
        "iopv": None, "premium": None, "size": None, "main5d": [],
        "ts": ts,
    }


def global_futures_kline(symbol, n=120):
    """新浪全球期货日K → [{date, close}]（保留最近 n 根）。"""
    txt = em_get_text(_GF_URL.format(sym=symbol), referer="https://finance.sina.com.cn")
    m = re.search(r"var t=\((.*)\);?", txt)
    if not m:
        raise ProviderError("format", f"新浪全球期货 {symbol} 解析失败", "sina")
    try:
        arr = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise ProviderError("format", f"新浪全球期货 {symbol} JSON 失败: {e}", "sina")
    out = []
    for r in arr:
        out.append({"date": r.get("date"), "close": num(r.get("close"))})
    if not out:
        raise ProviderError("empty", f"新浪全球期货 {symbol} 无数据", "sina")
    return out[-n:]
