#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据源适配层：东财主源 + 腾讯(外围指数) + 天天基金(净值) + 新浪兜底。"""
import json
import re
import time

from . import webutil
from .webutil import em_get_json, em_get_text, _f, em_secid, UT_PUSH2, UT_PUSH2EX

FS_STOCKS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
FS_ETFS = "b:MK0021"
FS_BOARDS = "m:90+t:2+f:!50"
STOCK_FIELDS = "f12,f14,f2,f3,f5,f6,f8,f9,f10,f15,f16,f17,f18,f20,f21,f23,f62"
ETF_FIELDS = "f12,f13,f14,f2,f3,f5,f6,f8,f15,f16,f17,f18,f21,f26"
BOARD_FIELDS = "f12,f14,f3,f4,f5,f6,f8,f20,f104,f105,f128,f140,f136"
PAGE = 100

# 东财镜像主机池（编号子域）：主域被限流时轮换，push2delay 为 15 分钟延时行情仅兜底。
QUOTE_HOSTS = ["1.push2.eastmoney.com", "7.push2.eastmoney.com",
               "33.push2.eastmoney.com", "push2delay.eastmoney.com"]
KLINE_HOSTS = ["23.push2his.eastmoney.com", "48.push2his.eastmoney.com",
               "82.push2his.eastmoney.com"]
ZT_HOSTS = ["24.push2ex.eastmoney.com", "44.push2ex.eastmoney.com",
            "76.push2ex.eastmoney.com"]

IDX_EM = {"sh000001": "1.000001", "sz399001": "0.399001",
          "sz399006": "0.399006", "sh000688": "1.000688",
          "sh000300": "1.000300"}


def _clist_pages(fs, fields, max_pages=80, sleep=0.35):
    """东财列表分页（按代码升序确定性分页），返回全部行。"""
    rows = []
    for pn in range(1, max_pages + 1):
        d = em_get_json("https://push2.eastmoney.com/api/qt/clist/get", {
            "pn": pn, "pz": PAGE, "po": 0, "np": 1, "fltt": 2, "invt": 2,
            "fid": "f12", "fs": fs, "fields": fields, "ut": UT_PUSH2},
            host_pool=QUOTE_HOSTS)
        data = d.get("data") or {}
        diff = data.get("diff") or []
        if not diff:
            break
        rows.extend(diff)
        if pn * PAGE >= (data.get("total") or 0):
            break
        time.sleep(sleep)
    return rows


def fetch_stock_rows():
    rows = _clist_pages(FS_STOCKS, STOCK_FIELDS)
    return [{
        "type": "stock", "code": r.get("f12", ""), "name": r.get("f14", ""),
        "price": _f(r.get("f2")), "pct": _f(r.get("f3")), "volume": _f(r.get("f5")),
        "amount": _f(r.get("f6")) / 1e8, "turnover": _f(r.get("f8")),
        "pe": _f(r.get("f9")), "pb": _f(r.get("f23")),
        "mktcap": _f(r.get("f20")) / 1e8, "nmc": _f(r.get("f21")) / 1e8,
        "main_inflow": _f(r.get("f62")) / 1e8, "extra": "",
    } for r in rows]


def fetch_etf_rows():
    rows = _clist_pages(FS_ETFS, ETF_FIELDS)
    return [{
        "type": "etf", "code": r.get("f12", ""), "name": r.get("f14", ""),
        "price": _f(r.get("f2")), "pct": _f(r.get("f3")), "volume": _f(r.get("f5")),
        "amount": _f(r.get("f6")) / 1e8, "turnover": _f(r.get("f8")),
        "pe": None, "pb": None, "mktcap": _f(r.get("f21")) / 1e8, "nmc": None,
        "main_inflow": None, "extra": json.dumps({"listed": r.get("f26", "")}, ensure_ascii=False),
    } for r in rows]


def fetch_board_rows():
    rows = _clist_pages(FS_BOARDS, BOARD_FIELDS)
    return [{
        "type": "board", "code": r.get("f12", ""), "name": r.get("f14", ""),
        "price": _f(r.get("f2")), "pct": _f(r.get("f3")), "volume": _f(r.get("f5")),
        "amount": _f(r.get("f6")) / 1e8, "turnover": _f(r.get("f8")),
        "pe": None, "pb": None, "mktcap": _f(r.get("f20")) / 1e8, "nmc": None,
        "main_inflow": None,
        "extra": json.dumps({"up": r.get("f104"), "down": r.get("f105"),
                             "leader": r.get("f128"), "leader_code": r.get("f140"),
                             "leader_pct": r.get("f136")}, ensure_ascii=False),
    } for r in rows]


def _secid_for(typ, code):
    if typ in ("etf", "stock"):
        return em_secid(code)
    if typ == "idx":
        return IDX_EM.get(code, em_secid(code))
    if typ == "board":
        return f"90.{code}"
    return em_secid(code)


def fetch_kline_em(typ, code, n=60, klt=101, tries=None):
    """东财K线（前复权），返回升序 [date,open,close,high,low,vol,amount,pct]。
    东财限流时自动降级到腾讯前复权K线（无成交额字段，其余一致）。板块无腾讯兜底，提高重试。"""
    if tries is None:
        tries = 3 if typ == "board" else 2
    try:
        d = em_get_json("https://push2his.eastmoney.com/api/qt/stock/kline/get", {
            "secid": _secid_for(typ, code), "klt": klt, "fqt": 1,
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "end": "20500101", "lmt": max(n + 5, 30), "ut": UT_PUSH2}, tries=2,
            host_pool=KLINE_HOSTS)
    except Exception:  # noqa: BLE001  东财限流 → 腾讯兜底
        if typ == "board":
            raise
        return fetch_kline_tencent(typ, code, n)
    data = d.get("data") or {}
    out = []
    for line in data.get("klines", []):
        p = line.split(",")
        if len(p) < 9:
            continue
        out.append({"date": p[0], "open": _f(p[1]), "close": _f(p[2]), "high": _f(p[3]),
                    "low": _f(p[4]), "vol": _f(p[5]), "amount": _f(p[6]) / 1e8,
                    "pct": _f(p[8])})
    return out[-n:], data.get("name", "")


def _tencent_symbol(typ, code):
    c = str(code)
    if typ == "idx":
        return c if c[:2] in ("sh", "sz") else ("sh" if c.startswith("0") else "sz") + c
    if typ == "etf":
        return ("sh" if c.startswith("5") else "sz") + c
    return ("sh" if c.startswith(("6", "9")) else "sz") + c


def fetch_kline_tencent(typ, code, n=60):
    """腾讯前复权日K兜底：返回 (升序 rows, name)。rows 无 amount 字段。"""
    sym = _tencent_symbol(typ, code)
    txt = em_get_text("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                      {"param": f"{sym},day,,,{max(n + 10, 30)},qfq"}, tries=3)
    d = json.loads(txt)
    node = (d.get("data") or {}).get(sym) or {}
    rows = node.get("qfqday") or node.get("day") or []
    out = []
    prev = None
    for p in rows[-n:]:
        if len(p) < 6:
            continue
        close = _f(p[2])
        pct = (close / prev - 1) * 100 if prev else None
        out.append({"date": p[0], "open": _f(p[1]), "close": close, "high": _f(p[3]),
                    "low": _f(p[4]), "vol": _f(p[5]), "amount": None, "pct": pct})
        prev = close
    arr = (node.get("qt") or {}).get(sym) or []
    name = arr[1] if len(arr) > 1 else ""
    return out, name


def fetch_fflow(typ, code, n=10, tries=7):
    """每日资金流（元）。f52主力 f53小单 f54中单 f55大单 f56超大单。历史需用 push2his。"""
    d = em_get_json("https://push2his.eastmoney.com/api/qt/stock/fflow/kline/get", {
        "secid": _secid_for(typ, code), "klt": 101,
        "fields1": "f1,f2,f3,f7", "fields2": "f51,f52,f53,f54,f55,f56",
        "lmt": n, "ut": UT_PUSH2}, tries=tries, host_pool=KLINE_HOSTS)
    data = d.get("data") or {}
    out = []
    for line in data.get("klines", []):
        p = line.split(",")
        if len(p) < 6:
            continue
        out.append({"date": p[0], "main": _f(p[1]) / 1e8, "small": _f(p[2]) / 1e8,
                    "mid": _f(p[3]) / 1e8, "big": _f(p[4]) / 1e8, "huge": _f(p[5]) / 1e8})
    return out, data.get("name", "")


def fetch_quote_em(typ, code, tries=7):
    """个股/ETF/指数盘口。ETF 时 f71=IOPV(实时)，溢价=f43/f71-1。"""
    fields = ("f43,f44,f45,f46,f47,f48,f50,f51,f52,f57,f58,f60,f71,f84,f85,"
              "f116,f162,f167,f168,f170,f178")
    try:
        d = em_get_json("https://push2.eastmoney.com/api/qt/stock/get",
                        {"secid": _secid_for(typ, code), "fields": fields, "ut": UT_PUSH2},
                        tries=tries, host_pool=QUOTE_HOSTS)
    except Exception:  # noqa: BLE001  东财限流 → 腾讯盘口兜底
        if typ == "board":
            raise
        return fetch_quote_tencent(typ, code)
    x = d.get("data") or {}
    scale = 1000 if typ == "etf" else 100  # 东财：ETF 价×1000，股票/指数价×100
    price = _f(x.get("f43")) / scale
    iopv = _f(x.get("f71")) / 1000 if x.get("f71") else None
    main5d = x.get("f178") or []
    if isinstance(main5d, str):
        try:
            main5d = json.loads(main5d)
        except json.JSONDecodeError:
            main5d = []
    return {
        "code": str(x.get("f57", code)), "name": x.get("f58", ""),
        "price": price, "prev_close": _f(x.get("f60")) / scale,
        "open": _f(x.get("f46")) / scale, "high": _f(x.get("f44")) / scale,
        "low": _f(x.get("f45")) / scale,
        "pct": _f(x.get("f170")) / 100 if x.get("f170") else (price / (_f(x.get("f60")) / scale) - 1) * 100,
        "vol": _f(x.get("f47")), "amount": _f(x.get("f48")) / 1e8,
        "turnover": _f(x.get("f168")) / 100,
        "limit_up": _f(x.get("f51")) / scale, "limit_down": _f(x.get("f52")) / scale,
        "iopv": iopv,
        "premium": (price / iopv - 1) * 100 if iopv else None,
        "size": _f(x.get("f116")) / 1e8,
        "main5d": [{"date": m.get("date"), "main": _f(m.get("mainNetAmt")) / 1e8}
                   for m in main5d],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def fetch_quote_tencent(typ, code):
    """腾讯实时盘口兜底（指数/个股/ETF）。字段：3现价 4昨收 5今开 6量 30时间 32涨跌% 33高 34低 37成交额(万) 38换手。"""
    sym = _tencent_symbol(typ, code)
    txt = em_get_text(f"https://qt.gtimg.cn/q={sym}", encoding="gbk", tries=3)
    m = re.search(r'="([^"]*)"', txt)
    if not m:
        raise RuntimeError(f"腾讯盘口无数据: {sym}")
    f = m.group(1).split("~")
    if len(f) < 38 or not f[3]:
        raise RuntimeError(f"腾讯盘口字段不足: {sym}")
    price, prev = _f(f[3]), _f(f[4])
    pct = _f(f[32]) if f[32] else ((price / prev - 1) * 100 if prev else None)
    return {
        "code": f[2] or str(code), "name": f[1], "price": price, "prev_close": prev,
        "open": _f(f[5]), "high": _f(f[33]), "low": _f(f[34]), "pct": pct,
        "vol": _f(f[6]), "amount": _f(f[37]) / 1e4,
        "turnover": _f(f[38]), "limit_up": None, "limit_down": None,
        "iopv": None, "premium": None, "size": None, "main5d": [],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def fetch_zt_pools(date=""):
    """涨跌停池：返回 {up, down, zb, up_tc, down_tc, zb_tc, errors}。"""
    out = {"up": [], "down": [], "zb": [], "up_tc": 0, "down_tc": 0, "zb_tc": 0, "errors": []}
    if not date:
        date = time.strftime("%Y%m%d")
    params = {"ut": UT_PUSH2EX, "Pageindex": 0, "pagesize": 300,
              "sort": "fbt:asc", "date": date}
    for key, api, dpt in (("up", "getTopicZTPool", "wz.ztzt"),
                          ("zb", "getTopicZBPool", "wz.ztzb"),
                          ("down", "getTopicDTPool", "wz.ztdt")):
        try:
            d = em_get_json(f"https://push2ex.eastmoney.com/{api}",
                            dict(params, dpt=dpt), tries=3,
                            referer="https://quote.eastmoney.com/ztb/detail#type=ztgc",
                            host_pool=ZT_HOSTS)
            data = d.get("data") or {}
            out[f"{key}_tc"] = data.get("tc") or 0
            out[key] = data.get("pool") or []
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{api}: {e}")
        time.sleep(0.4)
    return out


def fetch_ann(code, n=8):
    """公告列表（个股走 security/ann，ETF/LOF 走天天基金 JJGG）。返回 [{title,date,type,art_code,url}]。"""
    c = str(code).split(".")[-1]
    is_fund = c.startswith(("15", "16", "18", "50", "51", "52", "53", "56", "58"))
    if is_fund:
        d = em_get_json("https://api.fund.eastmoney.com/f10/JJGG", {
            "fundcode": code, "pageIndex": 1, "pageSize": n, "type": 0},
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
    d = em_get_json("https://np-anotice-stock.eastmoney.com/api/security/ann", {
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


def fetch_ann_content(art_code):
    """公告全文（HTML 文本）。"""
    d = em_get_json("https://np-cnotice-stock.eastmoney.com/api/content/ann", {
        "art_code": art_code, "client_source": "web", "page_index": 1},
        referer="https://data.eastmoney.com/")
    data = d.get("data") or {}
    txt = data.get("notice_content") or ""
    return re.sub(r"<[^>]+>", "", txt)


def fetch_tencent_indices():
    """腾讯美股/港股指数：{code: {name,price,pct,time}}。"""
    txt = em_get_text("https://qt.gtimg.cn/q=usDJI,usIXIC,usINX,r_hkHSI,r_hkHSTECH",
                      encoding="gbk")
    out = {}
    for m in re.finditer(r'v_(\S+?)="([^"]*)"', txt):
        f = m.group(2).split("~")
        if len(f) < 34:
            continue
        out[m.group(1)] = {"name": f[1], "price": _f(f[3]), "pct": _f(f[32]), "time": f[30]}
    return out


def fetch_ttfund_nav(code, n=120):
    """天天基金净值历史（ETF/LOF 场外净值为准）。返回 [{date,nav,pct}]。"""
    txt = em_get_text(f"https://fund.eastmoney.com/pingzhongdata/{code}.js",
                      referer="https://fund.eastmoney.com/")
    m = re.search(r"Data_netWorthTrend = (\[.*?\]);", txt)
    if not m:
        return []
    out = []
    for it in json.loads(m.group(1)):
        ts = it.get("x") or 0
        out.append({
            "date": time.strftime("%Y-%m-%d", time.localtime(ts / 1000)),
            "nav": _f(it.get("y")), "pct": _f(it.get("equityReturn")),
        })
    return out[-n:]


# ---------- 板块（W1） ----------

SECTOR_FIELDS = "f12,f14,f2,f3,f6,f8,f20,f62,f104,f105,f128,f140,f136,f141"
MEMBER_FIELDS = "f12,f14,f2,f3,f6,f8,f9,f20,f21,f23,f62"


def _fs_for_board(typ):
    """行业 m:90+t:2，概念 m:90+t:3。"""
    return "m:90+t:3+f:!50" if typ == "concept" else "m:90+t:2+f:!50"


def fetch_board_list(typ="industry", topn=None, tries=2):
    """板块列表（按今日涨幅降序）。typ: industry/concept。返回 [{code,name,pct,amount,..}]。
    全量结果缓存 600s：东财 clist 大分页限流凶，同一交易日多命令连用直接吃缓存。"""
    from . import store as _store
    _conn = _store.connect()
    _full = _store.cache_get(_conn, f"board_list_full:{typ}", ttl=3600)
    if _full:
        return _full[:topn] if topn else list(_full)
    pz = min(topn or 100, 100)
    d = em_get_json("https://push2.eastmoney.com/api/qt/clist/get", {
        "pn": 1, "pz": pz, "po": 1, "np": 1, "fltt": 2, "invt": 2,
        "fid": "f3", "fs": _fs_for_board(typ), "fields": SECTOR_FIELDS,
        "ut": UT_PUSH2}, tries=tries, host_pool=QUOTE_HOSTS)
    out = []
    for r in (d.get("data") or {}).get("diff") or []:
        out.append({
            "code": r.get("f12", ""), "name": r.get("f14", ""), "typ": typ,
            "price": _f(r.get("f2")), "pct": _f(r.get("f3")),
            "amount": _f(r.get("f6")) / 1e8, "turnover": _f(r.get("f8")),
            "mktcap": _f(r.get("f20")) / 1e8, "main_inflow": _f(r.get("f62")) / 1e8,
            "up_cnt": r.get("f104"), "down_cnt": r.get("f105"),
            "leader": r.get("f128", ""), "leader_code": r.get("f140", ""),
            "leader_pct": _f(r.get("f136")), "leader_lbc": r.get("f141"),
        })
    if out:
        _store.cache_set(_conn, f"board_list_full:{typ}", out)
    return out


def fetch_board_members(code, topn=None, tries=3):
    """板块成分股（按今日涨幅降序）。返回 [{code,name,price,pct,amount,turnover,pe,mktcap,nmc,pb,main_inflow}]。
    结果缓存 900s：东财 clist 对连续大分页请求限流极凶，同一板块短期内多命令连用（sector/screen）时直接吃缓存。"""
    from . import store as _store
    _conn = _store.connect()
    _hit = _store.cache_get(_conn, f"board_members:{code}", ttl=3600)
    if _hit:
        return _hit["rows"]
    rows = []
    for pn in range(1, 6):  # 5 页×60=最多 300 只（大分页易触发东财限流，用 60/页）
        try:
            d = em_get_json("https://push2.eastmoney.com/api/qt/clist/get", {
                "pn": pn, "pz": 60, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                "fid": "f3", "fs": f"b:{code}", "fields": MEMBER_FIELDS, "ut": UT_PUSH2},
                tries=tries, host_pool=QUOTE_HOSTS)
        except Exception:  # noqa: BLE001
            if pn == 1:
                raise  # 首页都拿不到 → 无可用成分，如实抛出
            break  # 后续页失败 → 用已拿到的部分（60 只/页，首两页已覆盖涨停梯队）
        data = d.get("data") or {}
        diff = data.get("diff") or []
        if not diff:
            break
        for r in diff:
            rows.append({
                "code": r.get("f12", ""), "name": r.get("f14", ""),
                "price": _f(r.get("f2")), "pct": _f(r.get("f3")),
                "amount": _f(r.get("f6")) / 1e8, "turnover": _f(r.get("f8")),
                "pe": _f(r.get("f9")), "mktcap": _f(r.get("f20")) / 1e8,
                "nmc": _f(r.get("f21")) / 1e8, "pb": _f(r.get("f23")),
                "main_inflow": _f(r.get("f62")) / 1e8,
            })
        if pn * 60 >= (data.get("total") or 0):
            break
        time.sleep(0.35)
    _store.cache_set(_conn, f"board_members:{code}", {"rows": rows})
    if topn:
        rows = rows[:topn]
    return rows


def board_lookup(conn, name, max_results=3):
    """板块名 → [(code,name,typ)]。先行业/概念列表缓存（精确→模糊），
    东财 clist 限流时降级到 searchapi 建议接口（该主机与 push2 独立，限流期间通常可用）。"""
    out = []
    for typ in ("industry", "concept"):
        rows = None
        from . import store  # 延迟导入避免环
        rows = store.cache_get(conn, f"board_list:{typ}", ttl=3600)
        if rows is None:
            try:
                rows = fetch_board_list(typ)
                store.cache_set(conn, f"board_list:{typ}", rows)
            except Exception:  # noqa: BLE001
                rows = []
        out += [(r["code"], r["name"], r["typ"]) for r in rows if r["name"] == name]
    if not out:
        for typ in ("industry", "concept"):
            rows = store.cache_get(conn, f"board_list:{typ}", ttl=3600) or []
            out += [(r["code"], r["name"], r["typ"]) for r in rows
                    if name in r["name"] or r["name"] in name]
    if not out:
        try:
            out = _board_lookup_searchapi(conn, name)
        except Exception:  # noqa: BLE001
            out = []
    return out[:max_results]


def _board_lookup_searchapi(conn, name):
    """searchapi 降级：名称→板块代码。typ 判定：行业列表缓存命中→industry，主题映射命中→concept，否则 industry。"""
    import json as _json
    from . import store as _store
    try:
        with open(_store.cfg_path(), encoding="utf-8") as _f:
            _theme_map = _json.load(_f).get("theme_board_map") or {}
    except Exception:  # noqa: BLE001
        _theme_map = {}
    try:
        d = em_get_json(
            "https://searchapi.eastmoney.com/api/suggest/get",
            {"input": name, "type": 14,
             "token": "44c9d251add88e27b65ed86506f6e5da", "count": 10},
            tries=2, referer="https://www.eastmoney.com/")
    except Exception:  # noqa: BLE001
        return []
    ind_codes = {r["code"] for r in (_store.cache_get(conn, "board_list_full:industry", ttl=600) or [])}
    concept_codes = {c for codes in _theme_map.values() for c in codes}
    out = []
    for it in ((d.get("QuotationCodeTable") or {}).get("Data") or []):
        if it.get("Classify") != "BK":
            continue
        code, bname = it.get("Code", ""), it.get("Name", "")
        if code in ind_codes:
            typ = "industry"
        elif code in concept_codes:
            typ = "concept"
        else:
            typ = "industry"
        if bname == name or (name in bname) or (bname in name):
            out.append((code, bname, typ))
    return out
