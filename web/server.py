#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段7 本地 Web 服务：标准库 ThreadingHTTPServer，不增加第三方依赖。

用法：
    python3 desk.py web [--host 127.0.0.1] [--port 8765]
或独立启动：
    python3 -m web.server --host 127.0.0.1 --port 8765
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .service import (
    ServiceError,
    NotFoundError,
    WebService,
    _json_safe,
    _parse_target_spec,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/static/style.css": "style.css",
    "/static/app.js": "app.js",
}
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
}
MAX_BODY = 1_000_000


def _sec_headers() -> dict[str, str]:
    return {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'self'"
        ),
    }


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, service: WebService, quiet: bool = False):
        super().__init__(addr, handler)
        self.service = service
        self.quiet = quiet


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "StockAnalysisWeb/2.0.0"
    sys_version = ""

    # -- helpers ---------------------------------------------------------

    @property
    def service(self) -> WebService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if not getattr(self.server, "quiet", False):
            sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str,
              headers: dict[str, str] | None = None,
              content_length: int | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body) if content_length is None else content_length))
        for k, v in _sec_headers().items():
            self.send_header(k, v)
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, obj: Any, status: int = 200) -> None:
        try:
            payload = json.dumps(_json_safe(obj), ensure_ascii=False,
                                 allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError) as exc:
            self._send(500, json.dumps(
                {"ok": False, "error": f"响应序列化失败：{type(exc).__name__}"},
                ensure_ascii=False).encode("utf-8"),
                MIME[".json"])
            return
        self._send(status, payload, MIME[".json"], {"Cache-Control": "no-store"})

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json({"ok": False, "error": message}, status=status)

    def _read_json(self) -> dict:
        length_raw = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_raw)
        except ValueError:
            raise ServiceError("Content-Length 不合法") from None
        if length < 0 or length > MAX_BODY:
            raise ServiceError("请求体过大")
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" not in ctype:
            raise ServiceError("请求体必须是 application/json")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            raise ServiceError("请求体为空")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServiceError(f"JSON 解析失败：{exc}") from None
        if not isinstance(data, dict):
            raise ServiceError("请求体需为 JSON 对象")
        return data

    def _query(self) -> dict[str, str]:
        parsed = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        return {k: (v[0] if v else "") for k, v in qs.items()}

    def _path(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    # -- GET -------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        try:
            path = self._path()
            q = self._query()
            if path in STATIC_FILES:
                self._serve_static(STATIC_FILES[path])
                return
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if path == "/api/health":
                self._send_json({"ok": True, "data": self.service.health()})
            elif path == "/api/overview":
                self._send_json({"ok": True, "data": self.service.overview(
                    depth=q.get("depth", "quick"))})
            elif path == "/api/search":
                self._send_json({"ok": True, "data": self.service.search(
                    q.get("q", ""), limit=24)})
            elif path == "/api/analysis":
                self._send_json({"ok": True, "data": self.service.analysis(
                    q.get("target", ""), depth=q.get("depth", "quick"),
                    horizon=q.get("horizon", ""))})
            elif path == "/api/indicators":
                self._send_json({"ok": True, "data": self.service.indicator_series(
                    q.get("target", ""), depth=q.get("depth", "quick"))})
            elif path == "/api/watchlist":
                self._send_json({"ok": True, "data": self.service.watchlist()})
            elif path == "/api/portfolio":
                self._send_json({"ok": True, "data": self.service.portfolio()})
            elif path == "/api/reports":
                self._send_json({"ok": True, "data": {"items": self.service.list_reports()}})
            elif path == "/api/reports/preview":
                self._send_json({"ok": True, "data": self.service.preview_report(
                    q.get("name", ""))})
            elif path == "/api/reports/download":
                self._serve_report(q.get("name", ""))
            elif path.startswith("/api/"):
                self._send_error_json(404, "接口不存在")
            else:
                self._send_error_json(404, "资源不存在")
        except NotFoundError as exc:
            self._send_error_json(404, str(exc))
        except ServiceError as exc:
            self._send_error_json(400, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._handle_internal(exc)

    # -- HEAD ------------------------------------------------------------

    def do_HEAD(self) -> None:  # noqa: N802
        try:
            path = self._path()
            if path in STATIC_FILES:
                p = STATIC_DIR / STATIC_FILES[path]
                if p.is_file():
                    self._send(200, b"", MIME.get(p.suffix, "application/octet-stream"),
                               content_length=p.stat().st_size)
                else:
                    self._send(404, b"", "text/plain; charset=utf-8")
            elif path == "/api/health":
                self._send(200, b"", MIME[".json"])
            else:
                self._send(404, b"", "text/plain; charset=utf-8")
        except Exception:  # noqa: BLE001
            self._send(500, b"", "text/plain; charset=utf-8")

    # -- POST ------------------------------------------------------------

    def do_POST(self) -> None:  # noqa: N802
        try:
            path = self._path()
            payload = self._read_json()
            if path == "/api/watchlist":
                action = str(payload.get("action", "add")).lower()
                if action == "remove":
                    result = self.service.watchlist_remove(payload)
                elif action in ("add", "upsert"):
                    result = self.service.watchlist_add(payload)
                else:
                    raise ServiceError("自选股 action 仅支持 add / remove")
                self._send_json({"ok": True, "data": result})
            elif path == "/api/portfolio":
                action = str(payload.get("action", "add")).lower()
                if action == "remove":
                    result = self.service.portfolio_remove(payload)
                elif action in ("add", "upsert"):
                    result = self.service.portfolio_add(payload)
                else:
                    raise ServiceError("持仓 action 仅支持 add / remove")
                self._send_json({"ok": True, "data": result})
            elif path == "/api/backtest":
                self._send_json({"ok": True, "data": self.service.backtest(payload)})
            elif path.startswith("/api/"):
                self._send_error_json(404, "接口不存在")
            else:
                self._send_error_json(404, "资源不存在")
        except NotFoundError as exc:
            self._send_error_json(404, str(exc))
        except ServiceError as exc:
            self._send_error_json(400, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._handle_internal(exc)

    # -- static/report ---------------------------------------------------

    def _serve_static(self, filename: str) -> None:
        p = STATIC_DIR / filename
        if not p.is_file():
            self._send(503, "前端静态文件尚未就绪（请确认 web/static/ 已安装）".encode("utf-8"),
                       "text/plain; charset=utf-8")
            return
        body = p.read_bytes()
        self._send(200, body, MIME.get(p.suffix, "application/octet-stream"),
                   {"Cache-Control": "no-store"})

    def _serve_report(self, name: str) -> None:
        p = self.service.report_path(name)
        ext = p.suffix.lower()
        body = p.read_bytes()
        quoted = urllib.parse.quote(p.name)
        headers = {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quoted}",
            "Cache-Control": "no-store",
        }
        self._send(200, body, MIME.get(ext, "application/octet-stream"), headers)

    # -- error -----------------------------------------------------------

    def _handle_internal(self, exc: Exception) -> None:
        if not getattr(self.server, "quiet", False):
            sys.stderr.write("[web] internal error: %s: %s\n" % (type(exc).__name__, exc))
            try:
                import traceback
                traceback.print_exc()
            except Exception:  # noqa: BLE001
                pass
        try:
            self._send_error_json(500, f"服务器内部错误：{type(exc).__name__}")
        except Exception:  # noqa: BLE001
            pass

    # -- options CORS not needed (same origin) --------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, b"", "text/plain; charset=utf-8")


def create_server(host: str = "127.0.0.1", port: int = 8765,
                  service: WebService | None = None, quiet: bool = False) -> _Server:
    """创建本地服务；port=0 时由系统分配端口（测试用）。"""
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("为安全起见 Web 服务只允许绑定 127.0.0.1 / localhost")
    if not isinstance(port, int) or not (0 <= port <= 65535):
        raise ValueError("port 需在 0~65535 之间")
    svc = service or WebService()
    return _Server((host, port), Handler, svc, quiet=quiet)


def serve(host: str = "127.0.0.1", port: int = 8765,
          service: WebService | None = None) -> None:
    srv = create_server(host, port, service=service)
    url = f"http://{host}:{srv.server_address[1]}/"
    print(f"投研分析台 v2.0 Web 已启动：{url}（Ctrl+C 停止；仅本机可访问）")
    print("本服务不调用 run/ledger；分析链可能按既有缓存策略刷新数据；自选股/持仓编辑只写 config.json。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止 Web 服务…")
    finally:
        srv.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="投研分析台 v2.0 本地 Web 界面")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8765, help="端口，默认 8765")
    args = parser.parse_args(argv)
    try:
        serve(host=args.host, port=args.port)
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
