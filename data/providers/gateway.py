#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据源网关：多源顺序降级、显式状态与尝试轨迹、统一标准化。

状态语义：
- ok          主源成功
- ok_fallback 主源失败/为空后切换到备用源成功（来源切换）
- empty       所有源均无数据（数据为空；含主源失败但备用源返回空）
- failed      所有源请求失败（数据请求失败）
- format_error 任一源数据格式异常且无可用数据（标准化失败）

所有返回都带 attempts（每个源的尝试与耗时）和 note（人类可读摘要）。
调用方（repository → core.sources 兼容层）不得把 None 当 0 使用。
"""
import time
from dataclasses import dataclass, field

from data.normalization import (normalize_kline, normalize_quote,
                                normalize_snapshot_rows, now_str, symbol_of)
from data.providers import eastmoney as _em
from data.providers import sina as _sina
from data.providers import tencent as _tc
from data.providers.util import ProviderError

STATUS_OK = "ok"
STATUS_FALLBACK = "ok_fallback"
STATUS_EMPTY = "empty"
STATUS_FAILED = "failed"
STATUS_FORMAT_ERROR = "format_error"


@dataclass
class FetchResult:
    data: object = None
    status: str = STATUS_OK
    provider: str = ""
    attempts: list = field(default_factory=list)
    note: str = ""

    @property
    def ok(self):
        return self.status in (STATUS_OK, STATUS_FALLBACK)

    def summary(self):
        return {"status": self.status, "provider": self.provider, "note": self.note,
                "attempts": self.attempts}


def _is_empty(kind, data):
    if data is None:
        return True
    if kind in ("kline", "fflow"):
        rows = data[0] if isinstance(data, tuple) else data
        return not rows
    if kind == "quote":
        return not isinstance(data, dict) or (data.get("price") is None and not data.get("name"))
    return not data


def _attempt(provider, fn, kind):
    t0 = time.time()
    try:
        data = fn()
    except ProviderError as e:
        return {"provider": provider, "status": e.kind, "ms": round((time.time() - t0) * 1000, 1),
                "detail": str(e)[:300]}, None
    except Exception as e:  # noqa: BLE001
        return {"provider": provider, "status": "failed",
                "ms": round((time.time() - t0) * 1000, 1),
                "detail": f"{type(e).__name__}: {e}"[:300]}, None
    ms = round((time.time() - t0) * 1000, 1)
    if _is_empty(kind, data):
        return {"provider": provider, "status": "empty", "ms": ms, "detail": "无数据"}, None
    return {"provider": provider, "status": "ok", "ms": ms, "detail": ""}, data


def _note(attempts, provider, status):
    bad = [f"{a['provider']}:{a['status']}" for a in attempts if a["status"] != "ok"]
    if status == STATUS_OK:
        return f"{provider} 正常" + (f"（此前 {'; '.join(bad)}）" if bad else "")
    return f"主源异常→切到 {provider}" + (f"（{' ; '.join(bad)}）" if bad else "")


def _chain(kind, providers, normalizer=None, scope="", target=""):
    attempts = []
    for name, fn in providers:
        att, raw = _attempt(name, fn, kind)
        attempts.append(att)
        if att["status"] != "ok":
            continue
        if normalizer is not None:
            try:
                data = normalizer(name, raw)
            except Exception as e:  # noqa: BLE001
                attempts.append({"provider": name, "status": "format_error", "ms": 0,
                                 "detail": f"标准化失败: {type(e).__name__}: {e}"[:300]})
                continue
            status = STATUS_OK if len(attempts) == 1 else STATUS_FALLBACK
            return FetchResult(data=data, status=status, provider=name, attempts=attempts,
                               note=_note(attempts, name, status))
        status = STATUS_OK if len(attempts) == 1 else STATUS_FALLBACK
        return FetchResult(data=raw, status=status, provider=name, attempts=attempts,
                           note=_note(attempts, name, status))
    if any(a["status"] in ("format", "format_error") for a in attempts):
        return FetchResult(status=STATUS_FORMAT_ERROR, attempts=attempts,
                           note="数据源数据格式异常")
    if any(a["status"] == "empty" for a in attempts):
        return FetchResult(status=STATUS_EMPTY, attempts=attempts,
                           note="数据源返回空数据" + ("" if all(
                               a["status"] == "empty" for a in attempts) else "（部分源失败）"))
    return FetchResult(status=STATUS_FAILED, attempts=attempts, note="所有数据源请求失败")


# ---------------- 业务化接口 ----------------

def kline(typ, code, n=60, adjustment="qfq", tries=2, prefer_primary=True):
    """日K：东财主源 → 腾讯备用（仅 qfq/none；板块仅东财）。"""
    def em():
        return _em.kline(typ, code, n, adjustment=adjustment, tries=tries)

    def tx():
        return _tc.kline(typ, code, n, adjustment=adjustment, tries=3)

    providers = [("eastmoney", em)]
    if typ != "board":
        providers.append(("tencent", tx))

    def norm(name, raw):
        rows, nm = raw
        out = normalize_kline(rows, symbol_of(typ, code), source=name,
                              adjustment=adjustment, fetched_at=now_str())
        return {"rows": out["rows"], "issues": out["issues"], "name": nm}

    return _chain("kline", providers, norm, "kline", f"{typ}:{code}")


def quote(typ, code, tries=7):
    """盘口：东财 → 腾讯 → 新浪。"""
    def em():
        return _em.quote(typ, code, tries=tries)

    def tx():
        return _tc.quote(typ, code, tries=3)

    def sn():
        return _sina.quote(typ, code, tries=2)

    providers = [("eastmoney", em), ("tencent", tx)]
    if typ != "board":
        providers.append(("sina", sn))

    def norm(name, raw):
        return normalize_quote(raw, source=name, fetched_at=now_str())

    return _chain("quote", providers, norm, "quote", f"{typ}:{code}")


def snapshot(typ):
    """全市场快照：仅东财（整段失败时重试一次，明确记录每次尝试）。"""
    def em():
        return _em.snapshot_rows(typ)

    def norm(name, raw):
        return normalize_snapshot_rows(raw, source=name, fetched_at=now_str())

    res = _chain("snapshot", [("eastmoney", em)], norm, "snapshot", typ)
    if res.status in ("failed", "format_error"):
        time.sleep(2.0)
        retry = _chain("snapshot", [("eastmoney", em)], norm, "snapshot", typ)
        retry.attempts = res.attempts + retry.attempts
        if not retry.ok:
            retry.note = "重试一次后仍失败：" + retry.note
        res = retry
    return res


def fflow(typ, code, n=10, tries=7):
    def em():
        return _em.fflow(typ, code, n=n, tries=tries)

    def norm(name, raw):
        rows, nm = raw
        return {"rows": rows, "name": nm}

    return _chain("fflow", [("eastmoney", em)], norm, "fflow", f"{typ}:{code}")


def zt(date=""):
    def em():
        return _em.zt_pools(date)

    return _chain("dict", [("eastmoney", em)], None, "zt", date or "today")


def ann(code, n=8):
    return _chain("list", [("eastmoney", lambda: _em.ann(code, n=n))], None,
                  "ann", str(code))


def ann_content(art_code):
    return _chain("text", [("eastmoney", lambda: _em.ann_content(art_code))], None,
                  "ann", str(art_code))


def fund_nav(code, n=120):
    return _chain("list", [("eastmoney", lambda: _em.fund_nav(code, n=n))], None,
                  "fund_nav", str(code))


def indices():
    return _chain("dict", [("tencent", lambda: _tc.indices())], None, "indices", "global")


def dxy():
    return _chain("quote", [("tencent", lambda: _tc.dxy())], None, "dxy", "DXY")


def us10y(tries=2):
    return _chain("quote", [("eastmoney", lambda: _em.us10y(tries=tries))], None,
                  "us10y", "UST10Y")


def global_futures_kline(symbol, n=120):
    return _chain("list", [("sina", lambda: _sina.global_futures_kline(symbol, n=n))],
                  None, "futures", str(symbol))


# ---------------- 板块（repository 负责缓存） ----------------

def board_list_page(typ, pn=1, pz=100, tries=2):
    def em():
        return _em.board_list_page(typ, pn=pn, pz=pz, tries=tries)

    def norm(name, raw):
        rows, total = raw
        return {"rows": rows, "total": total}

    return _chain("list", [("eastmoney", em)], norm, "board_list", typ)


def board_members_page(code, pn=1, pz=60, tries=3):
    def em():
        return _em.board_members_page(code, pn=pn, pz=pz, tries=tries)

    def norm(name, raw):
        rows, total = raw
        return {"rows": rows, "total": total}

    return _chain("list", [("eastmoney", em)], norm, "board_members", str(code))


def search_board(name):
    return _chain("list", [("eastmoney", lambda: _em.search_board(name))], None,
                  "board_search", str(name))
