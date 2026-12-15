#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTTP 公共层 —— 本项目的请求内核（供 core.webutil 使用）。

设计要点：
- 指数退避重试：连接级失败与 5xx 重试，退避 0.8*2^n 封顶 4s + 抖动
- 路径级熔断：同一 (主机, 路径) 连续 2 次连接级失败 → 熔断 60 秒（快速降级，
  不误伤同主机其他路径；东财存在按路径封禁）
- 同主机节流：最小请求间隔（默认 200ms，可调）
- 编码链：显式 encoding，否则 utf-8 → gbk → latin-1
- 体积上限 max_bytes、全局网络预算 budget()
- 异常家族 NetError：ConnError / HTTPStatusError / TooLargeError / BudgetError / JSONError
"""
import http.client
import json
import random
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict

__all__ = ["request", "get_text", "get_json", "em_get_json", "em_get_text",
           "budget", "breaker_state", "NetError", "ConnError", "HTTPStatusError",
           "TooLargeError", "BudgetError", "JSONError"]

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
UA_ALT = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}

# 连接级异常（空响应/断连/超时）：说明接口或节点不可用，指数退避只会空等
_CONN_ERRORS = (ConnectionError, ConnectionResetError, ConnectionAbortedError,
                socket.timeout, TimeoutError, ssl.SSLError,
                http.client.RemoteDisconnected, http.client.BadStatusLine,
                http.client.IncompleteRead, http.client.CannotSendRequest,
                urllib.error.URLError)


class NetError(RuntimeError):
    """网络错误基类。kind ∈ conn/http/too_large/budget/json。"""

    def __init__(self, kind, url, msg=""):
        super().__init__(f"[{kind}] {url[:100]} {msg}".strip())
        self.kind = kind
        self.url = url


class ConnError(NetError):
    def __init__(self, url, msg=""):
        super().__init__("conn", url, msg)


class HTTPStatusError(NetError):
    def __init__(self, url, status):
        super().__init__("http", url, f"HTTP {status}")
        self.status = status


class TooLargeError(NetError):
    def __init__(self, url, size):
        super().__init__("too_large", url, f"{size} 字节超限")


class BudgetError(NetError):
    def __init__(self, url=""):
        super().__init__("budget", url, "网络预算耗尽")


class JSONError(NetError):
    def __init__(self, url, msg=""):
        super().__init__("json", url, msg)


# ---- 熔断（路径级：同一主机连续 2 次连接级失败 → 60s 内快速失败）----
_BREAKER = defaultdict(lambda: [0, 0.0])   # (netloc, path) -> [fails, open_until]
_PACE = defaultdict(float)                 # netloc -> 下次允许请求时间
_BUDGET_DEADLINE = None
_STATS = {"requests": 0, "conn_fails": 0, "breakers": 0, "retries": 0}


def breaker_state():
    return {f"{k[0]}{k[1]}": v for k, v in _BREAKER.items() if v[1] > time.time()}


def _conn_level(e):
    return isinstance(e, _CONN_ERRORS)


def _record_fail(key):
    f, _ = _BREAKER[key]
    _BREAKER[key][0] = f + 1
    _STATS["conn_fails"] += 1
    if _BREAKER[key][0] >= 2:
        _BREAKER[key] = [0, time.time() + 60]
        _STATS["breakers"] += 1


def _record_ok(key):
    _BREAKER[key][0] = 0


def _breaker_open(key):
    return time.time() < _BREAKER[key][1]


def _backoff(n):
    return min(4.0, 0.8 * (2 ** n)) + random.uniform(0, 0.3)


def _check_budget(url):
    if _BUDGET_DEADLINE is not None and time.time() > _BUDGET_DEADLINE:
        raise BudgetError(url)


class budget:
    """全局网络预算（秒）。用于投研 --budget：超时后所有请求快速失败并降级。"""

    def __init__(self, seconds):
        self.seconds = seconds
        self.prev = None

    def __enter__(self):
        global _BUDGET_DEADLINE
        self.prev = _BUDGET_DEADLINE
        _BUDGET_DEADLINE = time.time() + self.seconds
        return self

    def __exit__(self, *exc):
        global _BUDGET_DEADLINE
        _BUDGET_DEADLINE = self.prev
        return False


def request(url, params=None, *, timeout=12, headers=None, retries=2,
            max_bytes=2_000_000, pace_ms=200, with_headers=False):
    """返回 bytes（with_headers=True 时返回 (bytes, headers dict)）；
    失败抛 NetError。retries=重试次数（首请求之外）。"""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    _check_budget(url)
    host, path = urllib.parse.urlparse(url).netloc, urllib.parse.urlparse(url).path
    key = (host, path)
    if _breaker_open(key):
        raise ConnError(url, "路径熔断中")
    wait = _PACE[host] - time.time()
    if wait > 0:
        time.sleep(wait)
    last = None
    for i in range(retries + 1):
        _check_budget(url)
        _STATS["requests"] += 1
        try:
            req = urllib.request.Request(url, headers=headers or DEFAULT_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(max_bytes + 1)
                out_headers = dict(r.headers)
            if len(raw) > max_bytes:
                raise TooLargeError(url, len(raw))
            _record_ok(key)
            _PACE[host] = time.time() + pace_ms / 1000.0
            return (raw, out_headers) if with_headers else raw
        except NetError:
            raise
        except urllib.error.HTTPError as e:
            last = e
            if e.code >= 500 and i < retries:      # 5xx 重试，4xx 直接抛
                _STATS["retries"] += 1
                time.sleep(_backoff(i))
                continue
            raise HTTPStatusError(url, e.code)
        except Exception as e:  # noqa: BLE001
            last = e
            if _conn_level(e):
                _record_fail(key)
                if _breaker_open(key):
                    raise ConnError(url, f"连续失败已熔断: {e}")
            if i < retries:
                _STATS["retries"] += 1
                time.sleep(_backoff(i))
    raise ConnError(url, f"重试耗尽: {last}")


def _decode(raw, encoding):
    if encoding:
        return raw.decode(encoding, "ignore")
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", "ignore")


def get_text(url, params=None, *, encoding=None, timeout=12, headers=None,
             retries=2, max_bytes=2_000_000, pace_ms=200):
    raw = request(url, params, timeout=timeout, headers=headers, retries=retries,
                  max_bytes=max_bytes, pace_ms=pace_ms)
    return _decode(raw, encoding)


def get_json(url, params=None, *, timeout=12, headers=None, retries=2,
             max_bytes=2_000_000, pace_ms=200):
    text = get_text(url, params, timeout=timeout, headers=headers, retries=retries,
                    max_bytes=max_bytes, pace_ms=pace_ms)
    try:
        return json.loads(text)
    except ValueError as e:
        raise JSONError(url, f"JSON 解析失败: {e}")


# ---- 东财接口封装（语义与原 投研分析台/core/webutil.py 一致：镜像主机轮换 +
#      连接级失败快速换主机 + 指数退避）----
EM_UA = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}


def em_get_json(url, params=None, tries=7, referer=None, sleep=1.0, host_pool=None):
    """东财接口 JSON：带重试与节流。host_pool：额外镜像主机（编号子域）。"""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    base_host = urllib.parse.urlparse(url).netloc
    hosts = [base_host] + [h for h in (host_pool or []) if h != base_host]
    last = None
    for host in hosts:
        u = url.replace(base_host, host, 1) if host != base_host else url
        conn_fails = 0
        for i in range(tries):
            headers = dict(UA_ALT if i % 2 else EM_UA)
            if referer:
                headers["Referer"] = referer
            try:
                raw = request(u, timeout=15, headers=headers, retries=0)
                return json.loads(raw.decode("utf-8-sig", "ignore"))
            except (ConnError, HTTPStatusError) as e:
                last = e
                if isinstance(e, ConnError):
                    conn_fails += 1
                    if conn_fails >= 2:
                        break
                    time.sleep(0.4)
                else:
                    time.sleep(sleep * (1.8 ** i) + (i * 0.7) % 1.5)
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(sleep * (1.8 ** i) + (i * 0.7) % 1.5)
    raise ConnError(url[:80], f"em_get_json 重试失败: {last}")


def em_get_text(url, params=None, tries=7, referer=None, sleep=1.0, encoding="utf-8"):
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    last = None
    conn_fails = 0
    for i in range(tries):
        headers = dict(UA_ALT if i % 2 else EM_UA)
        if referer:
            headers["Referer"] = referer
        try:
            raw = request(url, timeout=15, headers=headers, retries=0)
            return raw.decode(encoding, "ignore")
        except (ConnError, HTTPStatusError) as e:
            last = e
            if isinstance(e, ConnError):
                conn_fails += 1
                if conn_fails >= 2:
                    break
                time.sleep(0.4)
            else:
                time.sleep(sleep * (1.8 ** i) + (i * 0.7) % 1.5)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(sleep * (1.8 ** i) + (i * 0.7) % 1.5)
    raise ConnError(url[:80], f"em_get_text 重试耗尽: {last}")
