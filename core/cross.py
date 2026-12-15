"""W7 跨资产对照：金/银、金/BTC、美元指数、美债10Y。
数据源：新浪全球期货（GC/SI/BTC 日K）、腾讯 whDINIW（DXY）、东财 100.UST10Y（失败降级 N/A）。
用法：desk.py cross [--pair gold_silver] [--n 120] [--json]"""
import json
import re

from . import webutil

_GF_URL = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t="
           "/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={sym}")
_DXY_URL = "https://qt.gtimg.cn/q=whDINIW"
_EM_UST10Y = "https://push2.eastmoney.com/api/qt/stock/get"


def _gf_kline(symbol, n=120):
    """新浪全球期货日K → [{date, close}]（倒序保留 n 根）。"""
    txt = webutil.em_get_text(_GF_URL.format(sym=symbol), referer="https://finance.sina.com.cn")
    m = re.search(r"var t=\((.*)\);?", txt)
    if not m:
        raise RuntimeError(f"新浪全球期货 {symbol} 解析失败")
    arr = json.loads(m.group(1))
    return [{"date": r["date"], "close": float(r["close"])} for r in arr][-n:]


def _dxy():
    """腾讯美元指数实时 → {price, pct, ts}。"""
    txt = webutil.em_get_text(_DXY_URL)
    parts = txt.split("~")
    if len(parts) < 4:
        raise RuntimeError("DXY 解析失败")
    return {"price": float(parts[3]), "prev": float(parts[6]),
            "pct": float(parts[-2]) if len(parts) >= 13 else None,
            "ts": parts[5] if len(parts) >= 6 else ""}


def _ust10y(tries=2):
    """东财全球债券 100.UST10Y → {price, pct, name}；失败返回 None（显式降级）。"""
    from .sources import KLINE_HOSTS
    params = "?secid=100.UST10Y&fields=f43,f58,f169,f170&invt=2&fltt=2"
    for i in range(tries):
        try:
            d = webutil.em_get_json(
                webutil.UT_PUSH2, params=params,
                host_pool=KLINE_HOSTS, tries=2)
            if not d or d.get("data") is None:
                raise RuntimeError("empty")
            dd = d["data"]
            if not dd.get("f43"):
                raise RuntimeError(f"f43 空: {dd.get('f58')}")
            return {"price": dd["f43"] / 100, "pct": dd.get("f169"),
                    "name": dd.get("f58"), "source": "eastmoney"}
        except Exception:
            continue
    return None


def _pct(series, n):
    if len(series) < n + 1:
        return None
    c, p = series[-1]["close"], series[-1 - n]["close"]
    return (c / p - 1) * 100 if p else None


def cross(conn=None, pair=None, n=120):
    """返回统一 dict；errors 记每个数据源的失败（降级不抛异常）。"""
    out = {"asof": "", "pairs": {}, "errors": []}
    data = {}

    def load(key, fn):
        try:
            data[key] = fn()
            if key in ("gold", "silver", "btc") and data[key]:
                out["asof"] = out["asof"] or data[key][-1]["date"]
        except Exception as e:
            data[key] = None
            out["errors"].append(f"{key}: {e}")

    load("gold", lambda: _gf_kline("GC", n))
    load("silver", lambda: _gf_kline("SI", n))
    load("btc", lambda: _gf_kline("BTC", n))
    load("dxy", _dxy)
    load("us10y", lambda: _ust10y())

    def pair_row(a, b):
        ka, kb = data.get(a), data.get(b)
        if not ka or not kb:
            return {"error": f"{a}/{b} 数据不足", "available": False}
        la, lb = ka[-1]["close"], kb[-1]["close"]
        n2 = min(len(ka), len(kb))
        A = [x["close"] for x in ka[-n2:]]
        B = [x["close"] for x in kb[-n2:]]
        ratios = [x / y for x, y in zip(A, B) if y]
        if not ratios:
            return {"error": "比率无样本", "available": False}
        cur = ratios[-1]
        mean20 = sum(ratios[-20:]) / len(ratios[-20:])
        sd20 = (sum((r - mean20) ** 2 for r in ratios[-20:]) / len(ratios[-20:])) ** 0.5
        ma, mb = sum(A[-20:]) / len(A[-20:]), sum(B[-20:]) / len(B[-20:])
        mb_ = (ma + mb) / 2
        cov = sum((A[i] - ma) * (B[i] - mb) for i in range(-20, 0)) / 20
        va = sum((x - ma) ** 2 for x in A[-20:]) / 20
        vb = sum((x - mb) ** 2 for x in B[-20:]) / 20
        corr = cov / ((va * vb) ** 0.5) if va and vb else None
        return {"available": True, "ratio": round(cur, 4),
                "mean20": round(mean20, 4),
                "z": round((cur - mean20) / sd20, 2) if sd20 else None,
                "corr20": round(corr, 3) if corr is not None else None,
                "last": [round(la, 2), round(lb, 2)],
                "pct5": [round(_pct(ka, 5) or 0, 2), round(_pct(kb, 5) or 0, 2)],
                "pct20": [round(_pct(ka, 20) or 0, 2), round(_pct(kb, 20) or 0, 2)]}

    rows = {}
    for name in ("gold_silver", "gold_btc"):
        if pair and pair != name:
            continue
        a, b = name.split("_")
        rows[name] = pair_row(a, b)
    if pair in (None, "dxy"):
        rows["dxy"] = data.get("dxy") or {"available": False, "error": "无数据"}
    if pair in (None, "us10y"):
        rows["us10y"] = data.get("us10y") or {"available": False, "error": "东财不可用（降级）"}
    out["pairs"] = rows
    return out


def render(out):
    print(f"跨资产对照（截止 {out['asof'] or 'N/A'}）")
    print("-" * 70)
    for name, r in out["pairs"].items():
        if "ratio" not in r and "price" not in r:
            print(f"{name:<12}不可用: {r.get('error')}")
            continue
        if "ratio" in r:
            z = f"z={r['z']}" if r["z"] is not None else "z=N/A"
            c = f"corr20={r['corr20']}" if r.get("corr20") is not None else "corr20=N/A"
            print(f"{name:<12}比率 {r['ratio']}（20日均值 {r['mean20']}，{z}）| 现价 {r['last']} "
                  f"| 5日 {r['pct5']} | 20日 {r['pct20']} | {c}")
        else:
            print(f"{name:<12}{r.get('price')}  {r.get('pct')}%  {r.get('name') or ''}")
    print("-" * 70)
    for e in out["errors"]:
        print(f"[降级] {e}")
    return out
