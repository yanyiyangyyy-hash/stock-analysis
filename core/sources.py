#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据源兼容门面：实现已迁移到 `data/providers/` 与 `data/repository.py`。

保留全部旧函数名与返回结构（测试与业务层按此 patch 数据源）：
- K线旧行键：date/open/close/high/low/vol/amount/pct（兼容新键 trade_date/volume）
- 失败时抛出 RuntimeError（显式失败），不再静默回 0。
- 实时拉取（quote/kline/fflow/ann/zt）在 gateway 返回时已带统一 source 标记。
"""
import json
import re
import time

from . import webutil  # noqa: F401  保留兼容引用（cross 仍可用 webutil）
from .webutil import _f  # noqa: F401  兼容旧代码可能引用
from data.normalization import num
from data.providers import eastmoney as _em
from data.providers import gateway
from data.providers import sina as _sina
from data.providers import tencent as _tc
from data.providers.util import (FS_BOARDS, FS_ETFS, FS_STOCKS, IDX_EM,
                                 KLINE_HOSTS, QUOTE_HOSTS, UT_PUSH2, UT_PUSH2EX,
                                 ZT_HOSTS, em_secid, secid_for)
from data import database as _db

# 旧常量保留（值来自 data.providers.util，行为不变）
STOCK_FIELDS = "f12,f14,f2,f3,f5,f6,f8,f9,f10,f15,f16,f17,f18,f20,f21,f23,f62"
ETF_FIELDS = "f12,f13,f14,f2,f3,f5,f6,f8,f15,f16,f17,f18,f21,f26"
BOARD_FIELDS = "f12,f14,f3,f4,f5,f6,f8,f20,f104,f105,f128,f140,f136"
PAGE = 100
SECTOR_FIELDS = "f12,f14,f2,f3,f6,f8,f20,f62,f104,f105,f128,f140,f136,f141"
MEMBER_FIELDS = "f12,f14,f2,f3,f6,f8,f9,f20,f21,f23,f62"


def _raise_if_failed(res, what):
    if not res.ok:
        raise RuntimeError(f"{what}失败：{res.note}")
    return res


def _ensure_snapshot_quality():
    """数据源快照兼容接口不写库（质量与落库由 repository.archive_snapshot 负责）。"""


def fetch_stock_rows():
    res = gateway.snapshot("stock")
    return _raise_if_failed(res, "股票快照").data


def fetch_etf_rows():
    res = gateway.snapshot("etf")
    return _raise_if_failed(res, "ETF 快照").data


def fetch_board_rows():
    res = gateway.snapshot("board")
    return _raise_if_failed(res, "板块快照").data


def _legacy_kline_rows(rows):
    out = []
    for r in rows or []:
        out.append({
            "date": r.get("trade_date") or r.get("date"),
            "open": r.get("open"), "close": r.get("close"), "high": r.get("high"),
            "low": r.get("low"),
            "vol": r.get("volume") if r.get("volume") is not None else r.get("vol"),
            "amount": r.get("amount"), "pct": r.get("pct"),
            "source": r.get("source", ""), "adjustment": r.get("adjustment", ""),
            "fetched_at": r.get("fetched_at", ""),
        })
    return out


def fetch_kline_em(typ, code, n=60, klt=101, tries=None):
    """兼容旧签名：返回 (升序旧键 rows, name)。失败抛 RuntimeError。

    内部走网关（东财 → 腾讯）；adjustment 固定 qfq（历史数据口径）。
    """
    res = gateway.kline(typ, code, n=n, adjustment="qfq",
                        tries=(3 if typ == "board" else (tries or 2)))
    if res.ok and res.data.get("rows"):
        return _legacy_kline_rows(res.data["rows"]), res.data.get("name", "")
    if res.status == "empty":
        return [], ""
    raise RuntimeError(f"K线获取失败：{res.note}")


def _tencent_symbol(typ, code):
    return _tc._symbol(typ, code)


def fetch_kline_tencent(typ, code, n=60):
    """腾讯前复权日K：返回升序旧键 rows 列表（screen 直接遍历使用）。

    注：旧实现返回 (rows, name) 元组，但唯一调用方 core/screen.py:48 按列表使用，
    导致 5日/20日/RSI 因子恒为空；此处按调用方实际契约返回列表。
    """
    rows, _name = _tc.kline(typ, code, n=n, adjustment="qfq")
    return _legacy_kline_rows(rows)


def fetch_fflow(typ, code, n=10, tries=7):
    """每日资金流：返回 (rows, name)。失败抛 RuntimeError；缺失值为 None。"""
    res = gateway.fflow(typ, code, n=n, tries=tries)
    if res.ok and res.data.get("rows") is not None:
        return res.data["rows"], res.data.get("name", "")
    if res.status == "empty":
        return [], ""
    raise RuntimeError(f"资金流获取失败：{res.note}")


def fetch_quote_em(typ, code, tries=7):
    """盘口：网关（东财 → 腾讯 → 新浪），返回旧键 dict + source/fetched_at。"""
    res = gateway.quote(typ, code, tries=tries)
    if not res.ok:
        raise RuntimeError(f"盘口获取失败：{res.note}")
    return res.data


def fetch_quote_tencent(typ, code):
    q = _tc.quote(typ, code)
    return q


def fetch_zt_pools(date=""):
    """涨跌停池：{up,down,zb,up_tc,down_tc,zb_tc,errors}。"""
    res = gateway.zt(date)
    if res.ok and isinstance(res.data, dict):
        return res.data
    return {"up": [], "down": [], "zb": [], "up_tc": 0, "down_tc": 0, "zb_tc": 0,
            "errors": [res.note]}


def fetch_ann(code, n=8):
    res = gateway.ann(code, n=n)
    return res.data if res.ok else []


def fetch_ann_content(art_code):
    res = gateway.ann_content(art_code)
    if not res.ok:
        raise RuntimeError(f"公告全文获取失败：{res.note}")
    return re.sub(r"<[^>]+>", "", str(res.data or ""))


def fetch_tencent_indices():
    res = gateway.indices()
    return res.data if res.ok else {}


def fetch_ttfund_nav(code, n=120):
    res = gateway.fund_nav(code, n=n)
    return res.data if res.ok else []


# ---------- 板块（缓存/去重逻辑在 repository；本层保持旧签名） ----------

def fetch_board_list(typ="industry", topn=None, tries=2):
    from data import repository
    conn = _db.connect()
    return repository.board_list(conn, typ, topn=topn, tries=tries)


def fetch_board_members(code, topn=None, tries=3):
    from data import repository
    conn = _db.connect()
    return repository.board_members(conn, code, topn=topn, tries=tries)


def board_lookup(conn, name, max_results=3):
    """板块名 → [(code,name,typ)]：行业/概念列表精确→模糊，再 searchapi 兜底。"""
    from data import repository
    out = []
    for typ in ("industry", "concept"):
        try:
            rows = repository.board_list(conn, typ, tries=2)
        except Exception:  # noqa: BLE001
            rows = []
        out += [(r["code"], r["name"], r.get("typ", typ)) for r in rows
                if r.get("name") == name]
    if not out:
        for typ in ("industry", "concept"):
            try:
                rows = repository.board_list(conn, typ, tries=2)
            except Exception:  # noqa: BLE001
                rows = []
            out += [(r["code"], r["name"], r.get("typ", typ)) for r in rows
                    if name in r.get("name", "") or r.get("name", "") in name]
    if not out:
        res = gateway.search_board(name)
        if res.ok:
            for code, bname in (res.data or []):
                out.append((code, bname, "industry"))
    return out[:max_results]
