# -*- coding: utf-8 -*-
"""新闻工具客户端：把分析需求翻译成查询词，调用新闻工具 CLI，读回 newsfeed/1。

设计约束（方案 v1.1）：
- 不 import 新闻工具任何代码 —— 唯一耦合是 CLI + newsfeed/1 JSON 契约；
- 工具缺失 / 超时 / 坏 JSON / 退出码非 0,3 一律降级，绝不抛异常、绝不阻塞报告；
- 返回结构：{items[], status: ok|empty|failed|off, providers[], note, asof,
               query[], via: file|cli|none}。
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # 仓库根目录

DEFAULTS = {
    "enabled": True,
    "cli": "news/news.py",
    "timeout": 25,
    "n": 8,
    "max_queries": 2,
    "source": "all",
}

OK_STATES = ("ok", "empty", "failed", "off")


def load_cfg():
    """读 config.json 的 news 节点，合并 DEFAULTS；任何异常都返回默认值。"""
    cfg = dict(DEFAULTS)
    try:
        _cf = ROOT / "config.json"
        if not _cf.exists():
            _cf = ROOT / "config.example.json"
        raw = json.loads(_cf.read_text(encoding="utf-8"))
        news = raw.get("news")
        if isinstance(news, dict):
            for k, v in news.items():
                if v is not None:
                    cfg[k] = v
    except Exception:
        pass
    return cfg


def resolve_cli(cfg):
    """cli 相对路径按 投研分析台/ 解析。"""
    cli = str(cfg.get("cli") or "").strip()
    if not cli:
        return None
    p = Path(cli)
    if not p.is_absolute():
        p = ROOT / p
    return p.resolve()


def _watch_meta(code, typ):
    """config watchlist 里找标的元信息（etf 补 theme 用）。"""
    try:
        _cf = ROOT / "config.json"
        if not _cf.exists():
            _cf = ROOT / "config.example.json"
        raw = json.loads(_cf.read_text(encoding="utf-8"))
        for it in (raw.get("watchlist") or {}).get(typ, []):
            if str(it.get("code")) == str(code):
                return it
    except Exception:
        pass
    return {}


def build_queries(target, max_queries=2):
    """按 target 生成新闻查询词：etf=[名称+theme]，stock=[名称]，
    idx=[名称+A股]，sector/theme=[名称]。去重、截断。"""
    typ = (target.get("typ") or "").strip()
    name = (target.get("name") or "").strip()
    code = target.get("code") or ""
    qs = []
    if typ in ("etf", "stock") and name:
        qs.append(name)
        if typ == "etf":
            theme = (target.get("theme") or _watch_meta(code, "etf").get("theme") or "").strip()
            if theme and theme not in qs:
                qs.append(theme)
    elif typ == "idx" and name:
        qs.append(name)
        if "A股" not in qs:
            qs.append("A股")
    elif typ in ("sector", "theme") and name:
        qs.append(name)
    deduped = []
    for q in qs:
        if q and q not in deduped:
            deduped.append(q)
    return deduped[:int(max_queries)]


def _base(via="none"):
    return {
        "items": [], "status": "off", "providers": [], "note": "",
        "asof": time.strftime("%Y-%m-%d %H:%M"), "query": [], "via": via,
    }


def _parse_payload(txt, base, rc_empty=False):
    """宽松解析 newsfeed/1：dict 取 items/status/providers/note/asof/query；
    裸数组 = 注入式新闻；逐条清洗，坏条目丢弃。"""
    try:
        data = json.loads(txt)
    except Exception as e:
        base["status"] = "failed"
        base["note"] = f"新闻 JSON 解析失败: {e}"
        return base
    items = data if isinstance(data, list) else data.get("items")
    if items is None or not isinstance(items, list):
        base["status"] = "failed"
        base["note"] = "新闻 JSON 无 items 列表"
        return base
    out_items = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        out_items.append({
            "title": title,
            "date": str(it.get("date") or ""),
            "source": str(it.get("source") or ""),
            "url": str(it.get("url") or ""),
            "summary": str(it.get("summary") or "")[:140],
        })
    base["items"] = out_items
    if isinstance(data, dict):
        base["asof"] = str(data.get("asof") or base["asof"])
        base["providers"] = [str(p) for p in (data.get("providers") or [])]
        base["note"] = str(data.get("note") or "")
        base["query"] = [str(q) for q in (data.get("query") or base["query"])]
        if data.get("status") in OK_STATES:
            base["status"] = data["status"]
    else:
        base["providers"] = ["injected"]
        base["status"] = "ok" if out_items else "empty"
    if out_items:
        base["status"] = "ok"
    elif rc_empty:
        base["status"] = "empty"
    elif base["status"] not in ("failed", "off"):
        base["status"] = "empty"
    return base


def read_items(path):
    """读 newsfeed/1 文件（'-'=stdin）→ 与 fetch 同构的 dict。失败自降级。"""
    base = _base("file")
    try:
        txt = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        base["status"] = "failed"
        base["note"] = f"新闻文件不存在: {path}"
        return base
    except OSError as e:
        base["status"] = "failed"
        base["note"] = f"新闻文件读取失败: {e}"
        return base
    return _parse_payload(txt, base)


def fetch(target, path=None, cfg=None):
    """取新闻。path 优先（--news FILE|-）；否则按 config 自动调新闻工具 CLI。
    绝不抛异常；不可用时 status∈{off,failed} 带 note。"""
    cfg = {**DEFAULTS, **(cfg or {})}
    if path is not None:
        return read_items(path)
    base = _base()
    if not cfg.get("enabled", True):
        return base
    queries = build_queries(target, cfg.get("max_queries"))
    if not queries:
        base["note"] = "无可用查询词"
        return base
    cli = resolve_cli(cfg)
    if cli is None or not cli.exists():
        base["note"] = f"新闻工具未找到: {cli or cfg.get('cli')}"
        return base
    base["via"] = "cli"
    base["query"] = queries
    cmd = [sys.executable, str(cli), "fetch"]
    for q in queries:
        cmd += ["--query", q]
    cmd += ["--n", str(int(cfg.get("n") or 8)),
            "--source", str(cfg.get("source") or "all"),
            "--out", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=float(cfg.get("timeout") or 25),
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        base["status"] = "failed"
        base["note"] = f"新闻工具超时({cfg.get('timeout')}s)"
        return base
    except OSError as e:
        base["status"] = "off"
        base["note"] = f"新闻工具不可执行: {e}"
        return base
    if r.returncode not in (0, 3):
        tail = (r.stderr or "").strip()[-200:]
        base["status"] = "failed"
        base["note"] = f"新闻工具退出码 {r.returncode}" + (f": {tail}" if tail else "")
        return base
    return _parse_payload(r.stdout or "", base, rc_empty=(r.returncode == 3))


def ping(cfg=None):
    """probe 用：探测新闻工具 CLI 是否存在、ping 是否通。"""
    cfg = {**DEFAULTS, **(cfg or {})}
    cli = resolve_cli(cfg)
    out = {"cli": str(cli), "exists": bool(cli and cli.exists()), "ping": None, "error": None}
    if not (cli and cli.exists()):
        return out
    try:
        r = subprocess.run([sys.executable, str(cli), "ping", "--out", "-"],
                           capture_output=True, text=True, timeout=8,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if r.returncode == 0:
            out["ping"] = json.loads(r.stdout or "{}")
        else:
            out["error"] = f"exit {r.returncode}: {(r.stderr or '').strip()[-120:]}"
    except Exception as e:
        out["error"] = str(e)
    return out
