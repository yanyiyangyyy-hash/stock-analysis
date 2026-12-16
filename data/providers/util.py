#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据源适配共享常量与工具（不依赖业务层 core/* 与存储层）。"""
import urllib.error

from common.http import em_get_json, em_get_text  # noqa: F401  (数据源 HTTP 内核)
from data.normalization import num  # noqa: F401

# 东财公开网页接口 token（公开在前端页面中，非私有密钥）
UT_PUSH2 = "fa5fd1943c7b386f172d6893dbfba10b"          # push2 系列
UT_PUSH2EX = "7eea3edcaed734bea9cbfc24409ed989"       # 涨跌停池 push2ex
SEARCH_TOKEN = "44c9d251add88e27b65ed86506f6e5da"     # searchapi 建议接口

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


def em_secid(code):
    """按代码判断东财 secid：6/9/5 开头→1.xxx（沪），其余→0.xxx（深）。"""
    c = str(code).split(".")[-1]
    return f"{1 if c.startswith(('6', '9', '5')) else 0}.{c}"


def secid_for(typ, code):
    if typ in ("etf", "stock"):
        return em_secid(code)
    if typ == "idx":
        return IDX_EM.get(code, em_secid(code))
    if typ == "board":
        return f"90.{code}"
    return em_secid(code)


class ProviderError(RuntimeError):
    """数据源适配层错误（kind: request / format / empty / unsupported）。"""

    def __init__(self, kind, msg, provider=""):
        super().__init__(f"[{kind}] {provider} {msg}".strip())
        self.kind = kind
        self.provider = provider


def is_network_error(e):
    return isinstance(e, urllib.error.URLError) or type(e).__name__ in (
        "ConnError", "HTTPStatusError", "TimeoutError", "Timeout", "socket.timeout",
        "ConnectionError", "TimeoutError")
