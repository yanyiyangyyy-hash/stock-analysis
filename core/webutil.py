#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTTP 公共层：封装东财接口（重试/镜像主机轮换/路径级熔断，内核为 common.http）。"""
import http.client
import json
import socket
import ssl
import time
import urllib.parse
import urllib.request

from common import http as _http

UA = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}
UA_ALT = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}
UT_PUSH2 = "fa5fd1943c7b386f172d6893dbfba10b"          # push2 系列
UT_PUSH2EX = "7eea3edcaed734bea9cbfc24409ed989"       # 涨跌停池 push2ex

# 连接级失败（空响应/断连/超时）说明该接口/CDN 节点不可用，指数退避只会空等；
# 同一主机连续 2 次连接级失败即换镜像主机并快速降级（腾讯/新浪兜底）。
# 注意：东财存在「按路径封禁」（如 stock/get 被断开而 clist/get 正常），
# 因此不做主机级拉黑，避免误伤同主机可用接口。
_CONN_ERRORS = (ConnectionError, ConnectionResetError, ConnectionAbortedError,
                socket.timeout, TimeoutError, ssl.SSLError,
                http.client.RemoteDisconnected, http.client.BadStatusLine,
                http.client.IncompleteRead, http.client.CannotSendRequest)


def _conn_level(e):
    return isinstance(e, _CONN_ERRORS)


def em_get_json(url, params=None, tries=7, referer=None, sleep=1.0, host_pool=None):
    """东财接口 JSON（内核为公共层 common.http：镜像主机轮换 + 熔断 + 指数退避）。"""
    return _http.em_get_json(url, params, tries=tries, referer=referer,
                             sleep=sleep, host_pool=host_pool)


def em_get_text(url, params=None, tries=7, referer=None, sleep=1.0, encoding="utf-8"):
    """东财接口文本（内核为公共层 common.http）。"""
    return _http.em_get_text(url, params, tries=tries, referer=referer,
                             sleep=sleep, encoding=encoding)


def _f(x, default=0.0):
    """安全转 float。"""
    try:
        if x in ("", "-", None):
            return default
        return float(x)
    except (TypeError, ValueError):
        return default


def em_secid(code):
    """按代码判断东财 secid：6 开头→1.xxx（沪），其余→0.xxx（深）。"""
    c = str(code).split(".")[-1]
    return f"{1 if c.startswith(('6', '9', '5')) else 0}.{c}"
