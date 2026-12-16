#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""东方财富数据源适配器（主源）。

只负责「取原始数据 + 解析成统一字段」，不做跨源降级（网关 gateway.py 负责）、
不做业务判断、不写数据库。所有缺失字段返回 None，不填 0。
"""
import json
import re
import time

from data.normalization import num
from data.providers.util import (BOARD_FIELDS, FS_BOARDS, FS_ETFS, FS_STOCKS, ETF_FIELDS,
                                 IDX_EM, KLINE_HOSTS, PAGE, QUOTE_HOSTS, SEARCH_TOKEN,
                                 STOCK_FIELDS, UT_PUSH2, UT_PUSH2EX, ZT_HOSTS, em_get_json,
                                 em_get_text, secid_for)

_EM_CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
_EM_KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_EM_FFLOW = "https://push2his.eastmoney.com/api/qt/stock/fflow/kline/get"
_EM_QUOTE = "https://push2.eastmoney.com/api/qt/stock/get"
_EM_ZT = "https://push2ex.eastmoney.com/{api}"
_EM_FUND_ANN = "https://api.fund.eastmoney.com/f10/JJGG"
_EM_STOCK_ANN = "https://np-anotice-stock.eastmoney.com/api/security/ann"
_EM_ANN_CONTENT = "https://np-cnotice-stock.eastmoney.com/api/content/ann"
_EM_SEARCH = "https://searchapi.eastmoney.com/api/suggest/get"
_EM_UST10Y = "https://push2.eastmoney.com/api/qt/stock/get"
_EM_FUND_NAV = "https://fund.eastmoney.com/pingzhongdata/{code}.js"

_FQT = {"none": 0, "qfq": 1, "hfq": 2}


def _clist_pages(fs, fields, max_pages=80, sleep=0.35, tries=7):
    """东财列表分页（按代码升序确定性分页），返回全部原始行。"""
    rows = []
    for pn in range(1, max_pages + 1):
        d = em_get_json(_EM_CLIST, {
            "pn": pn, "pz": PAGE, "po": 0, "np": 1, "fltt": 2, "invt": 2,
            "fid": "f12", "fs": fs, "fields": fields, "ut": UT_PUSH2},
            tries=tries, host_pool=QUOTE_HOSTS)
        data = d.get("data") or {}
        diff = data.get("diff") or []
        if not diff:
            break
        rows.extend(diff)
        if pn * PAGE >= (data.get("total") or 0):
            break
        time.sleep(sleep)
    return rows


def snapshot_rows(typ):
    """全市场快照原始行（stock / etf / board）。数值缺失为 None。"""
    if typ == "stock":
        rows = _clist_pages(FS_STOCKS, STOCK_FIELDS)
        return [{
            "type": "stock", "code": r.get("f12", ""), "name": r.get("f14", ""),
            "price": num(r.get("f2")), "pct": num(r.get("f3")),
            "volume": num(r.get("f5")),
            "amount": (num(r.get("f6")) / 1e8) if num(r.get("f6")) is not None else None,
            "turnover": num(r.get("f8")), "pe": num(r.get("f9")), "pb": num(r.get("f23")),
            "mktcap": (num(r.get("f20")) / 1e8) if num(r.get("f20")) is not None else None,
            "nmc": (num(r.get("f21")) / 1e8) if num(r.get("f21")) is not None else None,
            "main_inflow": (num(r.get("f62")) / 1e8) if num(r.get("f62")) is not None else None,
            "extra": "",
        } for r in rows]
    if typ == "etf":
        rows = _clist_pages(FS_ETFS, ETF_FIELDS)
        return [{
            "type": "etf", "code": r.get("f12", ""), "name": r.get("f14", ""),
            "price": num(r.get("f2")), "pct": num(r.get("f3")),
            "volume": num(r.get("f5")),
            "amount": (num(r.get("f6")) / 1e8) if num(r.get("f6")) is not None else None,
            "turnover": num(r.get("f8")), "pe": None, "pb": None,
            "mktcap": (num(r.get("f21")) / 1e8) if num(r.get("f21")) is not None else None,
            "nmc": None, "main_inflow": None,
            "extra": json.dumps({"listed": r.get("f26", "")}, ensure_ascii=False),
        } for r in rows]
    if typ == "board":
        rows = _clist_pages(FS_BOARDS, BOARD_FIELDS)
        return [{
            "type": "board", "code": r.get("f12", ""), "name": r.get("f14", ""),
            "price": num(r.get("f2")), "pct": num(r.get("f3")),
            "volume": num(r.get("f5")),
            "amount": (num(r.get("f6")) / 1e8) if num(r.get("f6")) is not None else None,
            "turnover": num(r.get("f8")), "pe": None, "pb": None,
            "mktcap": (num(r.get("f20")) / 1e8) if num(r.get("f20")) is not None else None,
            "nmc": None, "main_inflow": None,
            "extra": json.dumps({"up": r.get("f104"), "down": r.get("f105"),
                                 "leader": r.get("f128"), "leader_code": r.get("f140"),
                                 "leader_pct": r.get("f136")}, ensure_ascii=False),
        } for r in rows]
    raise ValueError(f"未知快照类型: {typ}")


def kline(typ, code, n=60, adjustment="qfq", tries=2):
    """东财日K（复权由 adjustment 指定）。返回 (raw_rows, name)；失败抛出。"""
    fqt = _FQT.get(adjustment)
    if fqt is None:
        raise ValueError(f"不支持的复权口径: {adjustment}")
    d = em_get_json(_EM_KLINE, {
        "secid": secid_for(typ, code), "klt": 101, "fqt": fqt,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "end": "20500101", "lmt": max(n + 5, 30), "ut": UT_PUSH2},
        tries=tries, host_pool=KLINE_HOSTS)
    data = d.get("data") or {}
    out = []
    for line in data.get("klines", []):
        p = line.split(",")
        if len(p) < 9:
            continue
        out.append({"date": p[0], "open": num(p[1]), "close": num(p[2]),
                    "high": num(p[3]), "low": num(p[4]), "vol": num(p[5]),
                    "amount": (num(p[6]) / 1e8) if num(p[6]) is not None else None,
                    "pct": num(p[8])})
    return out[-n:], data.get("name", "")


def quote(typ, code, tries=7):
    """东财个股/ETF/指数盘口（原始字段，缺失为 None）。"""
    fields = ("f43,f44,f45,f46,f47,f48,f50,f51,f52,f57,f58,f60,f71,f84,f85,"
              "f116,f162,f167,f168,f170,f178")
    d = em_get_json(_EM_QUOTE, {"secid": secid_for(typ, code), "fields": fields,
                                "ut": UT_PUSH2}, tries=tries, host_pool=QUOTE_HOSTS)
    x = d.get("data") or {}
    scale = 1000 if typ == "etf" else 100  # 东财：ETF 价×1000，股票/指数价×100

    def _n(key):
        v = num(x.get(key))
        return v / scale if v is not None else None

    price = _n("f43")
    iopv = (num(x.get("f71")) / 1000) if x.get("f71") not in (None, "", 0) else None
    main5d = x.get("f178") or []
    if isinstance(main5d, str):
        try:
            main5d = json.loads(main5d)
        except json.JSONDecodeError:
            main5d = []
    prev = _n("f60")
    pct = (num(x.get("f170")) / 100 if x.get("f170") not in (None, "") else
           ((price / prev - 1) * 100 if price is not None and prev else None))
    return {
        "code": str(x.get("f57") or code), "name": x.get("f58") or "",
        "price": price, "prev_close": prev,
        "open": _n("f46"), "high": _n("f44"), "low": _n("f45"),
        "pct": pct,
        "vol": num(x.get("f47")),
        "amount": (num(x.get("f48")) / 1e8) if num(x.get("f48")) is not None else None,
        "turnover": (num(x.get("f168")) / 100) if num(x.get("f168")) is not None else None,
        "limit_up": _n("f51"), "limit_down": _n("f52"),
        "iopv": iopv,
        "premium": ((price / iopv - 1) * 100) if price is not None and iopv else None,
        "size": (num(x.get("f116")) / 1e8) if num(x.get("f116")) is not None else None,
        "main5d": [{"date": m.get("date"), "main": num(m.get("mainNetAmt")) / 1e8}
                   for m in main5d if num(m.get("mainNetAmt")) is not None],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def fflow(typ, code, n=10, tries=7):
    """每日资金流（亿元）。f52主力 f53小单 f54中单 f55大单 f56超大单。"""
    d = em_get_json(_EM_FFLOW, {
        "secid": secid_for(typ, code), "klt": 101,
        "fields1": "f1,f2,f3,f7", "fields2": "f51,f52,f53,f54,f55,f56",
        "lmt": n, "ut": UT_PUSH2}, tries=tries, host_pool=KLINE_HOSTS)
    data = d.get("data") or {}
    out = []
    for line in data.get("klines", []):
        p = line.split(",")
        if len(p) < 6:
            continue
        out.append({"date": p[0],
                    "main": num(p[1]) / 1e8 if num(p[1]) is not None else None,
                    "small": num(p[2]) / 1e8 if num(p[2]) is not None else None,
                    "mid": num(p[3]) / 1e8 if num(p[3]) is not None else None,
                    "big": num(p[4]) / 1e8 if num(p[4]) is not None else None,
                    "huge": num(p[5]) / 1e8 if num(p[5]) is not None else None})
    return out, data.get("name", "")


def zt_pools(date=""):
    """涨跌停池：返回 {up, down, zb, up_tc, down_tc, zb_tc, errors}（errors 逐接口降级）。"""
    out = {"up": [], "down": [], "zb": [], "up_tc": 0, "down_tc": 0, "zb_tc": 0,
           "errors": []}
    if not date:
        date = time.strftime("%Y%m%d")
    params = {"ut": UT_PUSH2EX, "Pageindex": 0, "pagesize": 300,
              "sort": "fbt:asc", "date": date}
    for key, api, dpt in (("up", "getTopicZTPool", "wz.ztzt"),
                          ("zb", "getTopicZBPool", "wz.ztzb"),
                          ("down", "getTopicDTPool", "wz.ztdt")):
        try:
            d = em_get_json(_EM_ZT.format(api=api), dict(params, dpt=dpt), tries=3,
                            referer="https://quote.eastmoney.com/ztb/detail#type=ztgc",
                            host_pool=ZT_HOSTS)
            data = d.get("data") or {}
            out[f"{key}_tc"] = data.get("tc") or 0
            out[key] = data.get("pool") or []
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{api}: {e}")
        time.sleep(0.4)
    return out


def ann(code, n=8):
    """公告列表（个股走 security/ann，ETF/LOF 走天天基金 JJGG）。"""
    c = str(code).split(".")[-1]
    is_fund = c.startswith(("15", "16", "18", "50", "51", "52", "53", "56", "58"))
    if is_fund:
        d = em_get_json(_EM_FUND_ANN, {"fundcode": code, "pageIndex": 1,
                                       "pageSize": n, "type": 0},
                        referer="https://fundf10.eastmoney.com/")
        out = []
        for it in ((d.get("Data") or []))[:n]:
            out.append({
                "title": it.get("TITLE", ""),
                "date": (it.get("PUBLISHDATE") or "")[:10],
                "type": "", "art_code": it.get("ID", ""),
                "url": f"https://fund.eastmoney.com/gonggao/{code},{it.get('ID')}.html",
            })
        return out
    d = em_get_json(_EM_STOCK_ANN, {
        "sr": -1, "page_size": n, "page_index": 1, "ann_type": "A",
        "client_source": "web", "stock_list": code},
        referer="https://data.eastmoney.com/")
    out = []
    for it in ((d.get("data") or {}).get("list") or [])[:n]:
        cols = it.get("columns") or []
        out.append({
            "title": it.get("title", ""), "date": (it.get("notice_date") or "")[:10],
            "type": cols[0].get("column_name", "") if cols else "",
            "art_code": it.get("art_code", ""),
            "url": f"https://data.eastmoney.com/notices/detail/{code}/{it.get('art_code')}.html",
        })
    return out


def ann_content(art_code):
    """公告全文（HTML 文本）。"""
    d = em_get_json(_EM_ANN_CONTENT, {
        "art_code": art_code, "client_source": "web", "page_index": 1},
        referer="https://data.eastmoney.com/")
    data = d.get("data") or {}
    txt = data.get("notice_content") or ""
    return re.sub(r"<[^>]+>", "", txt)


def fund_nav(code, n=120):
    """天天基金净值历史（原始 [{date,nav,pct}]）。"""
    txt = em_get_text(_EM_FUND_NAV.format(code=code), referer="https://fund.eastmoney.com/")
    m = re.search(r"Data_netWorthTrend = (\[.*?\]);", txt)
    if not m:
        return []
    out = []
    for it in json.loads(m.group(1)):
        ts = it.get("x") or 0
        out.append({
            "date": time.strftime("%Y-%m-%d", time.localtime(ts / 1000)),
            "nav": num(it.get("y")), "pct": num(it.get("equityReturn")),
        })
    return out[-n:]


# ---------- 板块 ----------

SECTOR_FIELDS = "f12,f14,f2,f3,f6,f8,f20,f62,f104,f105,f128,f140,f136,f141"
MEMBER_FIELDS = "f12,f14,f2,f3,f6,f8,f9,f20,f21,f23,f62"


def fs_for_board(typ):
    return "m:90+t:3+f:!50" if typ == "concept" else "m:90+t:2+f:!50"


def _board_row(r, typ):
    return {
        "code": r.get("f12", ""), "name": r.get("f14", ""), "typ": typ,
        "price": num(r.get("f2")), "pct": num(r.get("f3")),
        "amount": (num(r.get("f6")) / 1e8) if num(r.get("f6")) is not None else None,
        "turnover": num(r.get("f8")),
        "mktcap": (num(r.get("f20")) / 1e8) if num(r.get("f20")) is not None else None,
        "main_inflow": (num(r.get("f62")) / 1e8) if num(r.get("f62")) is not None else None,
        "up_cnt": r.get("f104"), "down_cnt": r.get("f105"),
        "leader": r.get("f128", ""), "leader_code": r.get("f140", ""),
        "leader_pct": num(r.get("f136")), "leader_lbc": r.get("f141"),
    }


def board_list_page(typ="industry", pn=1, pz=100, tries=2):
    """板块列表单页（按今日涨幅降序）。"""
    d = em_get_json(_EM_CLIST, {
        "pn": pn, "pz": pz, "po": 1, "np": 1, "fltt": 2, "invt": 2,
        "fid": "f3", "fs": fs_for_board(typ), "fields": SECTOR_FIELDS,
        "ut": UT_PUSH2}, tries=tries, host_pool=QUOTE_HOSTS)
    data = d.get("data") or {}
    return [_board_row(r, typ) for r in (data.get("diff") or [])], int(data.get("total") or 0)


def board_members_page(code, pn=1, pz=60, tries=3):
    """板块成分股单页（按今日涨幅降序）。"""
    d = em_get_json(_EM_CLIST, {
        "pn": pn, "pz": pz, "po": 1, "np": 1, "fltt": 2, "invt": 2,
        "fid": "f3", "fs": f"b:{code}", "fields": MEMBER_FIELDS, "ut": UT_PUSH2},
        tries=tries, host_pool=QUOTE_HOSTS)
    data = d.get("data") or {}
    rows = []
    for r in data.get("diff") or []:
        rows.append({
            "code": r.get("f12", ""), "name": r.get("f14", ""),
            "price": num(r.get("f2")), "pct": num(r.get("f3")),
            "amount": (num(r.get("f6")) / 1e8) if num(r.get("f6")) is not None else None,
            "turnover": num(r.get("f8")), "pe": num(r.get("f9")),
            "mktcap": (num(r.get("f20")) / 1e8) if num(r.get("f20")) is not None else None,
            "nmc": (num(r.get("f21")) / 1e8) if num(r.get("f21")) is not None else None,
            "pb": num(r.get("f23")),
            "main_inflow": (num(r.get("f62")) / 1e8) if num(r.get("f62")) is not None else None,
        })
    return rows, int(data.get("total") or 0)


def search_board(name):
    """searchapi 建议接口：板块名称 → [(code, name)]。"""
    d = em_get_json(_EM_SEARCH, {"input": name, "type": 14,
                                 "token": SEARCH_TOKEN, "count": 10},
                    tries=2, referer="https://www.eastmoney.com/")
    out = []
    for it in ((d.get("QuotationCodeTable") or {}).get("Data") or []):
        if it.get("Classify") != "BK":
            continue
        out.append((it.get("Code", ""), it.get("Name", "")))
    return out


def sz_rules():
    from data.normalization import normalize_snapshot_row

    def fetch_snapshot(rows):
        return [normalize_snapshot_row(r, "eastmoney") for r in rows]
    return fetch_snapshot


def us10y(tries=2):
    """东财全球债券 100.UST10Y（固定收益）→ {price, pct, name, source}。"""
    last = None
    for _ in range(tries):
        try:
            d = em_get_json(_EM_UST10Y, {"secid": "100.UST10Y",
                                         "fields": "f43,f58,f169,f170",
                                         "invt": 2, "fltt": 2},
                            tries=2, host_pool=KLINE_HOSTS)
            dd = ((d or {}).get("data") or {})
            if not dd.get("f43"):
                raise RuntimeError("f43 空")
            return {"price": num(dd["f43"]) / 100, "pct": num(dd.get("f169")),
                    "name": dd.get("f58"), "source": "eastmoney"}
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"东财 UST10Y 不可用: {last}")


__all__ = ["snapshot_rows", "kline", "quote", "fflow", "zt_pools", "ann",
           "ann_content", "fund_nav", "board_list_page", "board_members_page",
           "search_board", "us10y"]
