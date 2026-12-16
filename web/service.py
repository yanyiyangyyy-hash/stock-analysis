#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段7 Web 服务层：把既有核心分析模块暴露为 JSON 接口。

约束（与阶段1-6一致）：
- 不复制任何指标/因子/市场状态/回测公式，统一调用：
  core.compose.collect / backtest.engine / backtest.validation 等；
- 分析请求不调用 cmd_run，不写账本，不直接写行情数据库；
  分析链 core.data.fetch_kline/update_quote 仍按既有缓存策略运行，可能更新本地缓存；
- 配置编辑只写 config.json 的 watchlist / portfolio，并同步 compose.CFG；
- 外部 HTTP 服务默认关闭；本模块不调用 AI/新闻工具，不读取密钥。

该模块只依赖 Python 标准库和项目已有依赖（python-docx）。
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from backtest.engine import BacktestConfig, load_bars, run_backtest
from backtest.execution import Instrument
from backtest.report import build_backtest_docx
from backtest.strategy import BuyAndHoldStrategy, MovingAverageCrossStrategy
from backtest.validation import evaluate_time_series, evaluate_walk_forward
from core import compose, store
from core import indicators

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config.json"
EXAMPLE_CONFIG = ROOT / "config.example.json"
DEFAULT_REPORTS = ROOT / "reports"

REPORT_EXTENSIONS = {".docx", ".pdf", ".md", ".json", ".csv", ".txt", ".png"}
DEPTHS = ("quick", "standard", "deep")
VALIDATION_MODES = ("none", "time_series", "walk_forward")
STRATEGIES = ("ma_cross", "buy_hold")

INDEX_NAMES = {
    "sh000001": "上证指数",
    "sz399001": "深证成指",
    "sz399006": "创业板指",
    "sh000688": "科创50",
    "sh000300": "沪深300",
}
_ETF_PREFIXES = ("15", "16", "18", "50", "51", "52", "56", "58")
_SAFE_NAME = re.compile(r"[^\w\u4e00-\u9fff .:+()（）\-]")


class ServiceError(ValueError):
    """请求参数/业务条件错误，HTTP 层映射为 400。"""


class NotFoundError(ServiceError):
    """资源不存在，HTTP 层映射为 404。"""


# ---------------------------------------------------------------------------
# 文本与参数归一化
# ---------------------------------------------------------------------------

def _text(value: Any, limit: int = 80, default: str = "") -> str:
    if value is None:
        return default
    s = str(value).replace("\r", " ").replace("\n", " ").replace("\t", " ").strip()
    s = re.sub(r"[\x00-\x1f\x7f]", "", s)
    return s[:limit]


def _six_digits(value: Any, field: str = "代码") -> str:
    s = _text(value, 12)
    if not re.fullmatch(r"\d{6}", s):
        raise ServiceError(f"{field}需为 6 位数字")
    return s


def _as_int(value: Any, field: str, default: int, low: int, high: int) -> int:
    if value is None or value == "":
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ServiceError(f"{field}需为整数") from None
    if n < low or n > high:
        raise ServiceError(f"{field}需在 {low}~{high} 之间")
    return n


def _as_float(value: Any, field: str, default: float, low: float, high: float) -> float:
    if value is None or value == "":
        return default
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise ServiceError(f"{field}需为数字") from None
    if not math.isfinite(x) or x < low or x > high:
        raise ServiceError(f"{field}需在 {low}~{high} 之间")
    return x


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    return default


def _parse_target_spec(value: Any, allowed: tuple[str, ...] | None = None) -> tuple[str, str]:
    """Web 目标规范化：支持 market/portfolio 与 etf/stock/idx:code。"""
    spec = _text(value, 80)
    if not spec:
        raise ServiceError("缺少 target")
    if spec in ("market", "portfolio"):
        if allowed and spec not in allowed:
            raise ServiceError(f"不支持的 target：{spec}")
        return spec, ""
    parts = spec.split(":")
    if len(parts) == 2:
        typ, code = parts[0].strip().lower(), parts[1].strip()
    elif len(spec) == 6 and spec.isdigit():
        typ = "etf" if spec.startswith(_ETF_PREFIXES) else "stock"
        code = spec
    else:
        raise ServiceError("target 格式应为 market、portfolio 或 etf/stock/idx:代码")
    if typ not in ("etf", "stock", "idx"):
        raise ServiceError("target 的证券类型仅支持 etf / stock / idx（或 market / portfolio）")
    if allowed and typ not in allowed:
        raise ServiceError(f"当前页面不支持 {typ} 类型")
    if typ in ("etf", "stock"):
        code = _six_digits(code, "证券代码")
    else:
        c = code.lower()
        if re.fullmatch(r"(sh|sz|bj)\d{6}", c):
            code = c
        elif re.fullmatch(r"\d{6}", c):
            code = ("sh" if c.startswith(("0", "5", "6")) else "sz") + c
        else:
            raise ServiceError("指数代码应为 sh000300 或 000300 形式")
    return typ, code


def _spec_of(typ: str, code: str) -> str:
    return typ if typ in ("market", "portfolio") else f"{typ}:{code}"


def _json_safe(obj: Any) -> Any:
    """把 NaN/Inf 转 None，并递归转为 JSON 可序列化对象。"""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (datetime,)):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "isoformat") and not isinstance(obj, (str, bytes)):
        try:
            return obj.isoformat()
        except Exception:  # noqa: BLE001
            pass
    return obj


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# 数据服务
# ---------------------------------------------------------------------------

class WebService:
    """本地研究台服务对象。可在测试中替换 reports/config 路径。"""

    def __init__(
        self,
        reports_dir: str | Path | None = None,
        config_path: str | Path | None = None,
        example_config_path: str | Path | None = None,
        sync_compose: bool = True,
    ) -> None:
        self.reports_dir = Path(reports_dir or DEFAULT_REPORTS)
        self.config_path = Path(config_path or DEFAULT_CONFIG)
        self.example_config_path = Path(example_config_path or EXAMPLE_CONFIG)
        self.sync_compose = bool(sync_compose)
        self._lock = threading.RLock()
        if sync_compose:
            # 测试可传 sync_compose=False，避免修改全局 compose.CFG。
            self._ensure_compose_loaded()

    # ---------- 配置 ----------

    def _active_config_path(self) -> Path:
        return self.config_path if self.config_path.exists() else self.example_config_path

    def config_source(self) -> str:
        return "config.json" if self.config_path.exists() else "config.example.json"

    def _read_config(self) -> dict:
        path = self._active_config_path()
        try:
            raw = path.read_text(encoding="utf-8")
            cfg = json.loads(raw)
        except FileNotFoundError:
            raise ServiceError(f"配置文件不存在：{path.name}") from None
        except json.JSONDecodeError as exc:
            raise ServiceError(f"配置文件 JSON 解析失败：{exc.msg}") from None
        if not isinstance(cfg, dict):
            raise ServiceError("配置文件顶层需为 JSON 对象")
        return cfg

    def _ensure_compose_loaded(self) -> None:
        try:
            if not compose.CFG:
                cfg = self._read_config()
                compose.CFG.update(cfg)
        except Exception:  # noqa: BLE001
            # 配置错误不阻止服务启动，后续请求会返回明确错误。
            pass

    def _sync_compose(self, cfg: dict) -> None:
        if not self.sync_compose:
            return
        compose.CFG.clear()
        compose.CFG.update(cfg)

    def _save_config(self, cfg: dict) -> None:
        path = self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent), text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self._sync_compose(cfg)

    def _watchlist_section(self, cfg: dict) -> dict:
        wl = cfg.get("watchlist")
        if not isinstance(wl, dict):
            wl = {}
            cfg["watchlist"] = wl
        wl.setdefault("etf", [])
        wl.setdefault("stock", [])
        if not isinstance(wl["etf"], list):
            wl["etf"] = []
        if not isinstance(wl["stock"], list):
            wl["stock"] = []
        return wl

    def _portfolio_section(self, cfg: dict) -> list:
        pf = cfg.get("portfolio")
        if not isinstance(pf, list):
            pf = []
            cfg["portfolio"] = pf
        return pf

    def _lookup_local_name(self, typ: str, code: str, cfg: dict | None = None) -> str:
        if typ == "idx":
            return INDEX_NAMES.get(code, code)
        if cfg:
            for it in (cfg.get("watchlist") or {}).get(typ, []) or []:
                if str(it.get("code")) == code and it.get("name"):
                    return _text(it.get("name"), 40)
        try:
            conn = store.connect()
            try:
                row = conn.execute(
                    "SELECT name FROM quote WHERE type=? AND code=? AND name IS NOT NULL "
                    "AND name<>'' ORDER BY date DESC, ts DESC LIMIT 1", (typ, code)).fetchone()
                if row and row[0]:
                    return _text(row[0], 40)
                row = conn.execute(
                    "SELECT name FROM snapshot WHERE type=? AND code=? AND name IS NOT NULL "
                    "AND name<>'' ORDER BY date DESC LIMIT 1", (typ, code)).fetchone()
                if row and row[0]:
                    return _text(row[0], 40)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            pass
        return ""

    # ---------- 健康检查/搜索 ----------

    def health(self) -> dict:
        return {
            "ok": True,
            "name": "投研分析台 v2.0",
            "stage": 7,
            "time": _now_str(),
            "config_source": self.config_source(),
            "reports": len(self.list_reports()),
        }

    def search(self, query: str, limit: int = 24) -> dict:
        raw = _text(query, 80)
        if not raw:
            return {"query": "", "items": []}
        q = raw.lower()
        cfg = self._read_config()
        candidates: dict[tuple[str, str], dict] = {}

        def add(typ: str, code: str, name: str = "", theme: str = "", source: str = "") -> None:
            typ = str(typ or "").lower()
            code = str(code or "").strip()
            if typ not in ("etf", "stock", "idx"):
                return
            if typ in ("etf", "stock"):
                if not re.fullmatch(r"\d{6}", code):
                    return
            elif not re.fullmatch(r"(sh|sz|bj)\d{6}", code):
                return
            key = (typ, code)
            if key not in candidates:
                candidates[key] = {
                    "target": _spec_of(typ, code), "typ": typ, "code": code,
                    "name": _text(name, 40) or INDEX_NAMES.get(code, code),
                    "theme": _text(theme, 24), "source": source, "known": True,
                }
            else:
                if name and (not candidates[key]["name"] or candidates[key]["name"] == code):
                    candidates[key]["name"] = _text(name, 40)
                if theme and not candidates[key]["theme"]:
                    candidates[key]["theme"] = _text(theme, 24)

        wl = (cfg.get("watchlist") or {}) if isinstance(cfg, dict) else {}
        for typ in ("etf", "stock"):
            for it in wl.get(typ, []) or []:
                if isinstance(it, dict):
                    add(typ, it.get("code"), it.get("name"), it.get("theme"), "watchlist")
        for code, name in INDEX_NAMES.items():
            add("idx", code, name, source="index")
        # 本地行情/快照/K线中出现过的名称。搜索只看本地，不因一次输入而联网。
        try:
            conn = store.connect()
            try:
                for table in ("quote", "snapshot"):
                    try:
                        rows = conn.execute(
                            f"SELECT DISTINCT type, code, name FROM {table} "
                            "WHERE name IS NOT NULL AND name<>''").fetchall()
                    except Exception:  # noqa: BLE001
                        rows = []
                    for typ, code, name in rows:
                        if typ in ("etf", "stock") and re.fullmatch(r"\d{6}", str(code or "")):
                            add(typ, code, name, source="local")
                        elif typ == "idx" and re.fullmatch(r"(sh|sz|bj)\d{6}", str(code or "")):
                            add("idx", code, name, source="local")
                try:
                    symbols = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM kline").fetchall()]
                except Exception:  # noqa: BLE001
                    symbols = []
                for symbol in symbols:
                    typ, _, code = str(symbol or "").partition(":")
                    if typ in ("etf", "stock", "idx"):
                        add(typ, code, source="local")
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            pass

        def score(item: dict) -> tuple:
            code = item["code"].lower()
            name = item["name"].lower()
            if code == q:
                s = 100
            elif name == q:
                s = 95
            elif code.startswith(q):
                s = 85
            elif q in name:
                s = 70
            elif q in code:
                s = 55
            else:
                s = 0
            return (s, 1 if item["typ"] == "etf" else 0, item["name"])

        hits = []
        for item in candidates.values():
            s = score(item)
            if s[0] > 0:
                item["score"] = s[0]
                hits.append(item)

        # 输入完整 6 位代码但本地尚未收录：给出“直接分析”入口，名称先显示代码。
        if re.fullmatch(r"\d{6}", raw) and not any(i["code"] == raw for i in hits):
            typ = "etf" if raw.startswith(_ETF_PREFIXES) else "stock"
            hits.insert(0, {
                "target": _spec_of(typ, raw), "typ": typ, "code": raw,
                "name": raw, "theme": "", "source": "direct", "known": False,
                "score": 80,
            })

        hits.sort(key=lambda x: (-x.get("score", 0), x["name"], x["code"]))
        return {"query": raw, "items": hits[: max(1, min(int(limit), 50))]}

    # ---------- 自选股 ----------

    def _watchlist_payload(self, cfg: dict) -> dict:
        wl = cfg.get("watchlist") if isinstance(cfg.get("watchlist"), dict) else {}
        out = {"etf": [], "stock": [], "compare": wl.get("compare") or {}}
        for typ in ("etf", "stock"):
            for it in wl.get(typ, []) or []:
                if not isinstance(it, dict):
                    continue
                code = _text(it.get("code"), 12)
                if not re.fullmatch(r"\d{6}", code):
                    continue
                out[typ].append({
                    "target": f"{typ}:{code}", "typ": typ, "code": code,
                    "name": _text(it.get("name"), 40) or code,
                    "theme": _text(it.get("theme"), 24),
                })
        return out

    def watchlist(self) -> dict:
        with self._lock:
            cfg = self._read_config()
            payload = self._watchlist_payload(cfg)
        return {**payload, "source": self.config_source(), "editable": True}

    def watchlist_add(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ServiceError("请求体需为 JSON 对象")
        typ = _text(payload.get("typ"), 8).lower()
        if typ not in ("etf", "stock"):
            raise ServiceError("自选股类型仅支持 etf / stock")
        code = _six_digits(payload.get("code"))
        with self._lock:
            cfg = self._read_config()
            wl = self._watchlist_section(cfg)
            name = _text(payload.get("name"), 40) or self._lookup_local_name(typ, code, cfg) or code
            theme = _text(payload.get("theme"), 24)
            existing = next((it for it in wl[typ]
                             if isinstance(it, dict) and str(it.get("code")) == code), None)
            if existing is None:
                item = {"code": code, "name": name}
                if theme:
                    item["theme"] = theme
                wl[typ].append(item)
            else:
                if name:
                    existing["name"] = name
                if theme:
                    existing["theme"] = theme
            self._save_config(cfg)
            return self.watchlist()

    def watchlist_remove(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ServiceError("请求体需为 JSON 对象")
        typ = _text(payload.get("typ"), 8).lower()
        if typ not in ("etf", "stock"):
            raise ServiceError("自选股类型仅支持 etf / stock")
        code = _six_digits(payload.get("code"))
        with self._lock:
            cfg = self._read_config()
            wl = self._watchlist_section(cfg)
            before = len(wl[typ])
            wl[typ] = [it for it in wl[typ]
                       if not (isinstance(it, dict) and str(it.get("code")) == code)]
            if len(wl[typ]) == before:
                raise NotFoundError("该自选股不存在")
            self._save_config(cfg)
            return self.watchlist()

    # ---------- 持仓（沿用阶段3仅 ETF 的配置契约） ----------

    def _portfolio_payload(self, cfg: dict) -> dict:
        out = []
        for it in cfg.get("portfolio") or []:
            if not isinstance(it, dict):
                continue
            code = _text(it.get("code"), 12)
            if not re.fullmatch(r"\d{6}", code):
                continue
            try:
                cost = float(it.get("cost"))
            except (TypeError, ValueError):
                cost = None
            try:
                shares = int(it.get("shares"))
            except (TypeError, ValueError):
                shares = None
            out.append({
                "code": code, "name": _text(it.get("name"), 40) or code,
                "cost": cost, "shares": shares, "target": f"etf:{code}",
            })
        return {"positions": out, "n": len(out), "source": self.config_source(),
                "editable": True, "kind": "etf"}

    def portfolio(self) -> dict:
        with self._lock:
            cfg = self._read_config()
            return self._portfolio_payload(cfg)

    def portfolio_add(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ServiceError("请求体需为 JSON 对象")
        code = _six_digits(payload.get("code"))
        cost = _as_float(payload.get("cost"), "成本价", 0.0, 1e-6, 1e9)
        shares_f = _as_float(payload.get("shares"), "持仓股数", 0.0, 1, 1e12)
        if abs(shares_f - round(shares_f)) > 1e-9:
            raise ServiceError("持仓股数需为整数")
        shares = int(round(shares_f))
        with self._lock:
            cfg = self._read_config()
            pf = self._portfolio_section(cfg)
            name = _text(payload.get("name"), 40) or self._lookup_local_name("etf", code, cfg) or code
            existing = next((it for it in pf
                             if isinstance(it, dict) and str(it.get("code")) == code), None)
            if existing is None:
                pf.append({"code": code, "name": name, "cost": cost, "shares": shares})
            else:
                existing["name"] = name
                existing["cost"] = cost
                existing["shares"] = shares
            self._save_config(cfg)
            return self.portfolio()

    def portfolio_remove(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ServiceError("请求体需为 JSON 对象")
        code = _six_digits(payload.get("code"))
        with self._lock:
            cfg = self._read_config()
            pf = self._portfolio_section(cfg)
            before = len(pf)
            cfg["portfolio"] = [it for it in pf
                                if not (isinstance(it, dict) and str(it.get("code")) == code)]
            if len(cfg["portfolio"]) == before:
                raise NotFoundError("该持仓不存在")
            self._save_config(cfg)
            return self.portfolio()

    # ---------- 分析 ----------

    def analysis(self, spec: str, depth: str = "quick", horizon: Any = None) -> dict:
        depth = _text(depth, 12) or "quick"
        if depth not in DEPTHS:
            raise ServiceError("depth 仅支持 quick / standard / deep")
        typ, code = _parse_target_spec(spec, allowed=("etf", "stock", "idx", "market", "portfolio"))
        spec = _spec_of(typ, code)
        hz = None
        if horizon is not None and horizon != "":
            hz = _as_int(horizon, "horizon", 5, 1, 60)
        # 只读执行既有编排；不调用 cmd_run，因此不会登记账本或生成报告。
        target = compose.resolve_target(spec)
        facts = compose.collect(target, depth=depth, horizon=hz)
        return facts

    def overview(self, depth: str = "quick") -> dict:
        depth = _text(depth, 12) or "quick"
        if depth not in DEPTHS:
            raise ServiceError("depth 仅支持 quick / standard / deep")
        facts = self.analysis("market", depth=depth)
        market = facts.get("market") or {}
        rows = []
        for r in market.get("idx_rows") or []:
            kl = r.get("kline") or []
            rows.append({
                "code": r.get("code"), "name": r.get("name"),
                "quote": r.get("quote") or {},
                "indicators": r.get("indicators") or {},
                "kline": kl[-60:],
                "kline_meta": r.get("kline_meta") or {},
            })
        return {
            "meta": facts.get("meta") or {},
            "errors": facts.get("errors") or [],
            "market": {
                "temperature": market.get("temperature"),
                "label": market.get("label"),
                "indices": rows,
                "zt_stats": market.get("zt_stats"),
                "amount_est": market.get("amount_est"),
            },
            "factors": facts.get("factors"),
            "regime": facts.get("regime"),
            "data_quality": facts.get("data_quality"),
        }

    def indicator_series(self, spec: str, depth: str = "quick") -> dict:
        """技术指标图的完整序列，全部调用 core.indicators，页面不重复计算。

        只支持 etf/stock/idx；返回与 facts 同一根 K 线对应的 MA/RSI/MACD/BOLL，
        缺失值保持 null（前端断线），不填 0。
        """
        depth = _text(depth, 12) or "quick"
        if depth not in DEPTHS:
            raise ServiceError("depth 仅支持 quick / standard / deep")
        typ, code = _parse_target_spec(spec, allowed=("etf", "stock", "idx"))
        facts = self.analysis(_spec_of(typ, code), depth=depth)
        target = facts.get("target") or {}
        kline = target.get("kline") or []
        if not kline:
            raise ServiceError("该标的没有可用 K 线，无法绘制技术指标")
        closes = [row.get("close") for row in kline]
        bars = [
            {
                "date": row.get("date"),
                "open": row.get("open"),
                "high": row.get("high"),
                "low": row.get("low"),
                "close": row.get("close"),
                "vol": row.get("vol"),
                "amount": row.get("amount"),
                "pct": row.get("pct"),
            }
            for row in kline
        ]
        macd_dif, macd_dea, macd_hist = indicators.macd(closes)
        boll_up, boll_mid, boll_low = indicators.boll(closes)
        return {
            "target": _spec_of(typ, code),
            "name": (facts.get("meta") or {}).get("name") or code,
            "asof": (facts.get("meta") or {}).get("ts"),
            "n_bars": len(bars),
            "kline": bars,
            "ma5": indicators.sma(closes, 5),
            "ma20": indicators.sma(closes, 20),
            "ma60": indicators.sma(closes, 60),
            "rsi14": indicators.rsi(closes, 14),
            "macd": {"dif": macd_dif, "dea": macd_dea, "hist": macd_hist},
            "boll": {"upper": boll_up, "mid": boll_mid, "lower": boll_low},
            "summary": target.get("indicators") or {},
            "errors": facts.get("errors") or [],
            "kline_meta": target.get("kline_meta") or {},
        }

    # ---------- 策略回测 ----------

    def _parse_backtest_grid(self, value: Any, field: str) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, (list, tuple)):
            parts = list(value)
        else:
            parts = [p for p in str(value).replace("，", ",").split(",") if str(p).strip()]
        out = []
        for p in parts:
            out.append(_as_int(p, field, 0, 1, 500))
        return out

    def backtest(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ServiceError("请求体需为 JSON 对象")
        spec = _text(payload.get("target"), 80)
        typ, code = _parse_target_spec(spec, allowed=("etf", "stock"))
        spec = _spec_of(typ, code)
        strategy = _text(payload.get("strategy"), 16) or "ma_cross"
        if strategy not in STRATEGIES:
            raise ServiceError("strategy 仅支持 ma_cross / buy_hold")
        if strategy == "buy_hold":
            fast = slow = 0
        else:
            fast = _as_int(payload.get("fast"), "fast", 5, 1, 250)
            slow = _as_int(payload.get("slow"), "slow", 20, 2, 250)
            if slow <= fast:
                raise ServiceError("slow 必须大于 fast")
        n = _as_int(payload.get("n"), "n", 500, 30, 5000)
        initial_cash = _as_float(payload.get("initial_cash"), "initial_cash", 100000.0, 100.0, 1e12)
        slippage = _as_float(payload.get("slippage_bps"), "slippage_bps", 5.0, 0.0, 500.0)
        validation = _text(payload.get("validation"), 16) or "none"
        if validation not in VALIDATION_MODES:
            raise ServiceError("validation 仅支持 none / time_series / walk_forward")
        optimize = _as_bool(payload.get("optimize"), False)
        if optimize and strategy != "ma_cross":
            raise ServiceError("optimize 仅用于 ma_cross")
        if optimize and validation != "walk_forward":
            raise ServiceError("optimize 仅支持 walk_forward（选参只使用训练+验证折）")
        train_ratio = _as_float(payload.get("train_ratio"), "train_ratio", 0.6, 0.1, 0.85)
        val_ratio = _as_float(payload.get("val_ratio"), "val_ratio", 0.2, 0.0, 0.5)
        if train_ratio + val_ratio >= 0.95:
            raise ServiceError("train_ratio + val_ratio 必须小于 1")
        train_size = _as_int(payload.get("train_size"), "train_size", 120, 20, 5000)
        test_size = _as_int(payload.get("test_size"), "test_size", 20, 2, 2000)
        validation_size = _as_int(payload.get("validation_size"), "validation_size", 20, 0, 2000)
        step_size = None
        if payload.get("step_size") not in (None, ""):
            step_size = _as_int(payload.get("step_size"), "step_size", test_size, 1, 2000)
        if optimize and validation_size < 2:
            raise ServiceError("optimize 需要 validation_size >= 2")
        expanding = _as_bool(payload.get("expanding"), False)
        metric = _text(payload.get("metric"), 32) or "sharpe"
        fast_grid = self._parse_backtest_grid(payload.get("fast_grid"), "fast_grid")
        slow_grid = self._parse_backtest_grid(payload.get("slow_grid"), "slow_grid")
        start = _text(payload.get("start"), 10) or None
        end = _text(payload.get("end"), 10) or None
        for fld, v in (("start", start), ("end", end)):
            if v is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                raise ServiceError(f"{fld} 需为 YYYY-MM-DD")
        save_report = _as_bool(payload.get("save_report"), False)
        bench_raw = payload.get("benchmark", "idx:sh000300")
        benchmark = None
        if bench_raw not in (None, "", "none"):
            btyp, bcode = _parse_target_spec(bench_raw, allowed=("etf", "stock", "idx"))
            benchmark = _spec_of(btyp, bcode)
        else:
            btyp = bcode = None

        param_grid = None
        if optimize:
            param_grid = [{"fast": f, "slow": s}
                          for f in fast_grid for s in slow_grid if s > f > 0]
            if not param_grid:
                raise ServiceError("参数网格为空：需要 slow > fast > 0")

        conn = store.connect()
        try:
            try:
                bars, data_meta = load_bars(conn, typ, code, n=n)
            except Exception as exc:  # noqa: BLE001
                raise ServiceError(f"读取 {spec} 本地 K 线失败：{exc}") from None
            bench_bars = None
            if benchmark and btyp:
                try:
                    bench_bars, _ = load_bars(conn, btyp, bcode, n=n)
                except Exception:  # noqa: BLE001
                    bench_bars = None
        finally:
            conn.close()
        if len(bars) < 2:
            raise ServiceError(f"{spec} 本地 K 线不足（至少 2 根），请先在 CLI 刷新数据")

        target_name = _text(payload.get("name"), 40) or self._lookup_local_name(typ, code) or code
        config = BacktestConfig(initial_cash=initial_cash, slippage_bps=slippage)
        instrument = Instrument(typ, code, name=target_name)
        if strategy == "buy_hold":
            def strategy_factory(**kwargs):
                return BuyAndHoldStrategy()
        else:
            base = {"fast": fast, "slow": slow}

            def strategy_factory(**kwargs):
                params = dict(base)
                params.update(kwargs)
                return MovingAverageCrossStrategy(**params)

        validation_result = None
        try:
            if validation == "time_series":
                validation_result = evaluate_time_series(
                    bars, strategy_factory, instrument=instrument, config=config,
                    train_ratio=train_ratio, validation_ratio=val_ratio,
                    benchmark_bars=bench_bars,
                )
            elif validation == "walk_forward":
                validation_result = evaluate_walk_forward(
                    bars, strategy_factory, train_size=train_size, test_size=test_size,
                    validation_size=validation_size, step_size=step_size,
                    expanding=expanding, instrument=instrument, config=config,
                    benchmark_bars=bench_bars, param_grid=param_grid, metric=metric,
                )
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"样本外验证失败：{exc}") from None

        try:
            result = run_backtest(
                bars, strategy_factory(), instrument=instrument, config=config,
                symbol=spec, benchmark_bars=bench_bars, benchmark_symbol=benchmark,
                trade_start=start, trade_end=end, data_meta=data_meta,
            )
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"回测失败：{exc}") from None

        validation_summary = None
        if validation_result:
            if validation_result.get("method") == "time_series":
                validation_summary = {
                    "method": "time_series",
                    "ratios": validation_result.get("ratios"),
                    "segments": [
                        {"name": s.get("name"), "start": s.get("start"), "end": s.get("end"),
                         "n_bars": s.get("n_bars"), "metrics": s.get("metrics")}
                        for s in validation_result.get("segments", [])
                    ],
                }
            else:
                validation_summary = {
                    "method": "walk_forward",
                    "config": validation_result.get("config"),
                    "aggregate": validation_result.get("aggregate"),
                    "folds": [
                        {"fold": f.get("fold"), "ranges": f.get("ranges"),
                         "params": f.get("params"), "selection": f.get("selection"),
                         "metrics": f.get("metrics")}
                        for f in validation_result.get("folds", [])
                    ],
                }

        report_name = None
        if save_report:
            try:
                self.reports_dir.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                report_path = self.reports_dir / f"回测-web-{typ}-{code}-{stamp}.docx"
                build_backtest_docx(
                    result, report_path, validation=validation_result,
                    title=f"回测报告 · {target_name}", command="desk.py web backtest",
                )
                report_name = report_path.name
            except Exception as exc:  # noqa: BLE001
                raise ServiceError(f"生成回测报告失败：{exc}") from None

        return {
            "target": spec, "target_name": target_name, "strategy": strategy,
            "params": result.strategy_params, "result": result.to_dict(),
            "benchmark_symbol": benchmark, "validation": validation_summary,
            "report": report_name,
            "note": "回测为历史模拟，不构成未来收益保证；交易成本、涨跌停与成交约束按引擎假设执行。",
        }

    # ---------- 历史报告 ----------

    def list_reports(self) -> list[dict]:
        out = []
        try:
            entries = list(self.reports_dir.iterdir())
        except FileNotFoundError:
            return out
        except OSError:
            return out
        for p in entries:
            if not p.is_file() or p.name.startswith("."):
                continue
            ext = p.suffix.lower()
            if ext not in REPORT_EXTENSIONS:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            out.append({
                "name": p.name, "ext": ext.lstrip("."), "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "_mtime": st.st_mtime,
            })
        out.sort(key=lambda x: x["_mtime"], reverse=True)
        for item in out:
            item.pop("_mtime", None)
        return out

    def report_path(self, name: str) -> Path:
        raw = _text(name, 240)
        if not raw or Path(raw).name != raw or raw.startswith("."):
            raise NotFoundError("报告不存在")
        if Path(raw).suffix.lower() not in REPORT_EXTENSIONS:
            raise NotFoundError("不支持的预览/下载类型")
        base = self.reports_dir.resolve()
        p = (self.reports_dir / raw).resolve()
        try:
            p.relative_to(base)
        except ValueError:
            raise NotFoundError("报告不存在") from None
        if not p.is_file():
            raise NotFoundError("报告不存在")
        return p

    def preview_report(self, name: str) -> dict:
        p = self.report_path(name)
        ext = p.suffix.lower()
        text = ""
        kind = "text"
        try:
            if ext == ".docx":
                kind = "docx"
                try:
                    from docx import Document
                    doc = Document(str(p))
                    parts = [para.text for para in doc.paragraphs if para.text.strip()]
                    for table in doc.tables:
                        for row in table.rows:
                            cells = [c.text.strip() for c in row.cells]
                            parts.append(" | ".join(cells))
                    text = "\n".join(parts)
                except Exception as exc:  # noqa: BLE001
                    text = f"（无法读取 docx 预览：{type(exc).__name__}）"
            elif ext == ".pdf":
                kind = "pdf"
                text = "PDF 文件无法在服务端提取纯文本；请使用右侧下载按钮在本地打开。"
            else:
                kind = ext.lstrip(".")
                with p.open("r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read(20000)
        except OSError as exc:
            raise ServiceError(f"读取预览失败：{exc}") from None
        return {"name": p.name, "kind": kind, "preview": text[:8000], "truncated": len(text) > 8000}


def create_app(**kwargs: Any) -> WebService:
    """供 __init__ 与测试使用的轻量应用工厂。"""
    return WebService(**kwargs)


__all__ = ["WebService", "ServiceError", "NotFoundError", "create_app", "_parse_target_spec",
           "_json_safe", "_text"]
