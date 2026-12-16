# -*- coding: utf-8 -*-
"""阶段8 六类内置任务（全部为研究/数据维护用途，不含任何交易动作）。

- market_update       收盘后行情更新（强制刷新 K 线，可选快照归档）
- watchlist_analysis  自选股定时分析（compose 装配 facts，落盘 JSON，不记账本）
- data_health         数据源健康检查（网关探针 + 本地缓存新鲜度）
- anomaly_alert       数据异常通知（质量报告/失败日志/K线陈旧 → 本地发件箱）
- report_generation   分析报告自动生成（facts JSON → docx + Markdown 日报）
- backtest_dispatch   回测任务派发（执行队列中的 pending 任务）
"""
from dataclasses import dataclass
from datetime import timedelta
import json
from pathlib import Path
import time

from core import compose, data, store
from data import repository
from data.providers import gateway
from render import docx_builder

from .backtest_jobs import run_pending
from .config import DEFAULT_PROBES, resolve_path, safe_name
from .notify import Notifier


class TaskError(RuntimeError):
    """任务失败（可携带部分摘要，供状态库记录）。"""

    def __init__(self, message, summary=None):
        super().__init__(message)
        self.summary = summary


@dataclass
class TaskSpec:
    name: str
    description: str
    handler: object


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def watchlist_targets(config):
    """从 config.watchlist.etf/stock 生成去重目标列表。"""
    wl = (config or {}).get("watchlist") or {}
    out = []
    seen = set()
    for typ in ("etf", "stock"):
        for item in wl.get(typ) or []:
            if isinstance(item, str):
                code, name = item.strip(), ""
            elif isinstance(item, dict):
                code, name = str(item.get("code") or "").strip(), str(item.get("name") or "")
            else:
                continue
            if not code:
                continue
            key = f"{typ}:{code}"
            if key in seen:
                continue
            seen.add(key)
            out.append({"typ": typ, "code": code, "name": name, "spec": key})
    return out


def task_market_update(ctx, cfg, log, run_key, now):
    """收盘后行情更新：强制刷新指数与自选股 K 线；任何目标失败则失败。"""
    n = int(cfg.get("n", 120))
    targets = []
    seen = set()
    for code in cfg.get("index_codes") or ["sh000001", "sh000300"]:
        code = str(code)
        key = f"idx:{code}"
        if key not in seen:
            seen.add(key)
            targets.append({"typ": "idx", "code": code, "name": code, "spec": key})
    for t in watchlist_targets(ctx.config):
        if t["spec"] not in seen:
            seen.add(t["spec"])
            targets.append(t)
    conn = store.connect()
    results = []
    failed = []
    snapshot = None
    try:
        for t in targets:
            typ, code = t["typ"], t["code"]
            try:
                rows = data.fetch_kline(conn, typ, code, n=n, force=True)
                meta = data.kline_meta(typ, code)
            except Exception as exc:  # noqa: BLE001
                rows = []
                meta = {"status": "failed", "note": f"{type(exc).__name__}: {exc}"}
            status = str(meta.get("status") or "unknown")
            ok = status not in ("failed", "empty", "format_error") and bool(rows)
            note = meta.get("note") or ""
            item = {"target": t["spec"], "ok": ok, "status": status,
                    "provider": meta.get("provider") or "", "rows": len(rows), "note": note}
            results.append(item)
            if ok:
                log.info(f"行情更新 {t['spec']}: {len(rows)} 行, status={status}"
                         + (f", provider={item['provider']}" if item["provider"] else ""))
            else:
                failed.append(t["spec"])
                log.error(f"行情更新失败 {t['spec']}: status={status} note={note}")
        if cfg.get("include_snapshot"):
            try:
                snap = data.archive_snapshot(conn)
                snapshot = {"ok": True, "result": snap}
                log.info("全市场快照归档完成")
            except Exception as exc:  # noqa: BLE001
                snapshot = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                log.error(f"全市场快照归档失败: {snapshot['error']}")
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    summary = {"targets": len(targets), "ok": len(targets) - len(failed),
               "failed": len(failed), "failed_targets": failed, "results": results,
               "snapshot": snapshot, "n": n}
    if failed:
        raise TaskError("行情更新失败: " + ", ".join(failed), summary)
    return summary


def task_watchlist_analysis(ctx, cfg, log, run_key, now):
    """自选股定时分析：装配 facts 落盘 JSON + index.json（不写决策账本）。"""
    targets = watchlist_targets(ctx.config)
    if not targets:
        raise TaskError("自选股为空：请在 config.watchlist 中配置 etf/stock")
    depth = str(cfg.get("depth") or "quick").strip().lower()
    if depth not in ("quick", "standard", "deep"):
        raise TaskError(f"watchlist_analysis.depth 非法: {depth!r}")
    horizon = cfg.get("horizon")
    try:
        budget = float(cfg.get("budget", 30.0))
    except (TypeError, ValueError):
        budget = 30.0
    from common import http
    run_dir = ctx.out_dir / "analyses" / safe_name(run_key)
    run_dir.mkdir(parents=True, exist_ok=True)
    items = []
    failed = []
    generated = time.strftime("%Y-%m-%d %H:%M:%S")
    for t in targets:
        typ, code, spec = t["typ"], t["code"], t["spec"]
        fname = f"{typ}-{code}.json"
        try:
            with http.budget(budget):
                facts = compose.collect({"typ": typ, "code": code, "name": t["name"]},
                                        depth=depth, horizon=horizon, news_fetch=None)
            doc = {"target": spec, "name": t["name"], "asof": generated,
                   "basis": "close", "source": "eastmoney+tencent",
                   "errors": list(facts.get("errors") or []), "data": facts}
            _write_json(run_dir / fname, doc)
            judge = facts.get("judge") or {}
            item = {"target": spec, "name": t["name"], "file": fname, "ok": True,
                    "lean": judge.get("lean"), "score": judge.get("score"),
                    "errors": list(facts.get("errors") or [])}
            log.info(f"分析完成 {spec}: lean={item['lean']} score={item['score']}")
        except Exception as exc:  # noqa: BLE001
            failed.append(spec)
            err = f"{type(exc).__name__}: {exc}"
            doc = {"target": spec, "name": t["name"], "asof": generated,
                   "basis": "close", "errors": [err], "data": None}
            try:
                _write_json(run_dir / fname, doc)
            except Exception:  # noqa: BLE001
                pass
            item = {"target": spec, "name": t["name"], "file": fname, "ok": False,
                    "lean": None, "score": None, "errors": [err]}
            log.error(f"分析失败 {spec}: {err}")
        items.append(item)
    index = {"run_key": run_key, "ts": generated, "depth": depth,
             "horizon": horizon, "targets": len(targets),
             "ok": len(targets) - len(failed), "failed": len(failed),
             "items": items}
    index_path = _write_json(run_dir / "index.json", index)
    summary = {"run_key": run_key, "targets": len(targets),
               "ok": len(targets) - len(failed), "failed": len(failed),
               "failed_targets": failed, "dir": str(run_dir),
               "index": str(index_path), "depth": depth}
    if failed:
        raise TaskError("自选股分析失败: " + ", ".join(failed), summary)
    return summary


def _business_expected(now):
    """业务期望交易日（周一至周五近似，不识别法定节假日；15:10 前算前一工作日）。"""
    d = now.date()
    if (now.hour, now.minute) < (15, 10):
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _run_probe(probe):
    """调用数据源网关执行单个探针（独立函数便于测试替换）。"""
    kind = str(probe.get("kind") or "kline").strip().lower()
    typ = str(probe.get("typ") or ("idx" if kind == "kline" else "etf")).strip().lower()
    code = str(probe.get("code") or "").strip()
    tries = probe.get("tries")
    if kind == "kline":
        res = gateway.kline(typ, code, n=int(probe.get("n", 5)),
                            adjustment=probe.get("adjustment", "qfq"),
                            tries=int(tries if tries is not None else 2))
    elif kind == "quote":
        res = gateway.quote(typ, code, tries=int(tries if tries is not None else 7))
    elif kind == "snapshot":
        res = gateway.snapshot(typ)
    elif kind == "fflow":
        res = gateway.fflow(typ, code, n=int(probe.get("n", 10)),
                            tries=int(tries if tries is not None else 7))
    else:
        raise ValueError(f"未知探针类型: {kind!r}")
    return {"ok": bool(res.ok), "status": res.status, "provider": res.provider or "",
            "note": res.note or "", "attempts": len(res.attempts or [])}


def task_data_health(ctx, cfg, log, run_key, now):
    """数据源健康检查：探针 + 本地缓存新鲜度；关键项失败触发本地通知。"""
    probes = cfg.get("probes") or DEFAULT_PROBES
    checks = []
    for probe in probes:
        name = str(probe.get("name") or f"{probe.get('typ')}:{probe.get('code')}")
        try:
            res = _run_probe(probe)
            item = {"name": name, "kind": probe.get("kind") or "kline",
                    "critical": bool(probe.get("critical", False)), **res}
            if not item["ok"]:
                item["status"] = item.get("status") or "failed"
        except Exception as exc:  # noqa: BLE001
            item = {"name": name, "kind": probe.get("kind") or "kline",
                    "critical": bool(probe.get("critical", False)), "ok": False,
                    "status": "exception", "provider": "", "attempts": 0,
                    "note": f"{type(exc).__name__}: {exc}"}
        checks.append(item)
        log.info(f"探针 {name}: ok={item['ok']} status={item['status']} "
                 f"provider={item.get('provider')} note={item.get('note')}")

    expected = _business_expected(now)
    index_latest = None
    kline_count = None
    if cfg.get("check_freshness", True):
        try:
            conn = store.connect()
            try:
                row = conn.execute("SELECT COUNT(*) FROM kline").fetchone()
                kline_count = int(row[0]) if row else 0
                row = conn.execute(
                    "SELECT MAX(date) FROM kline WHERE symbol='idx:sh000001'").fetchone()
                index_latest = row[0] if row and row[0] else None
            finally:
                conn.close()
            fresh = bool(index_latest) and index_latest >= expected.isoformat()
            note = (f"指数最新 {index_latest or '无'}，期望 {expected.isoformat()}，"
                    f"kline 总行数 {kline_count}")
            checks.append({"name": "本地缓存新鲜度", "kind": "freshness",
                           "critical": True, "ok": fresh,
                           "status": "ok" if fresh else "stale",
                           "provider": "local", "attempts": 0, "note": note})
            log.info(f"本地新鲜度: {note} ok={fresh}")
        except Exception as exc:  # noqa: BLE001
            checks.append({"name": "本地缓存新鲜度", "kind": "freshness",
                           "critical": True, "ok": False, "status": "exception",
                           "provider": "local", "attempts": 0,
                           "note": f"{type(exc).__name__}: {exc}"})
            log.error(f"本地新鲜度检查失败: {type(exc).__name__}: {exc}")

    critical_failed = [c for c in checks if c.get("critical") and not c.get("ok")]
    failed = [c for c in checks if not c.get("ok")]
    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    summary = {"ok": not failed, "total": len(checks), "failed": len(failed),
               "critical_failed": len(critical_failed),
               "critical_failed_names": [c["name"] for c in critical_failed],
               "checked_at": checked_at, "expected_trade_date": expected.isoformat(),
               "index_latest": index_latest, "kline_count": kline_count,
               "checks": checks}
    file_path = _write_json(ctx.out_dir / "health" / f"{safe_name(run_key)}.json", summary)
    summary["file"] = str(file_path)
    if critical_failed and cfg.get("notify_on_failure", True):
        notifier = Notifier(ctx)
        for c in critical_failed:
            res = notifier.emit(
                kind="health", severity="error",
                title=f"数据源健康检查失败：{c['name']}",
                body=c.get("note") or f"status={c.get('status')}",
                payload={"run_key": run_key, "check": c},
                dedupe_key=f"health|{run_key}|{c['name']}")
            log.info(f"通知入箱（{res.get('status')}）: {c['name']}")
    if critical_failed:
        raise TaskError("关键数据源/缓存检查失败: "
                        + ", ".join(c["name"] for c in critical_failed), summary)
    return summary


def _grade_rank(grade):
    return {"A": 0, "B": 1, "C": 2, "D": 3}.get(str(grade or "").upper(), -1)


def task_anomaly_alert(ctx, cfg, log, run_key, now):
    """数据异常通知：近期质量报告/抓取失败/自选股K线陈旧 → 本地发件箱（按记录去重）。"""
    auto = ctx.automation_config()
    notify_cfg = auto.get("notify") or {}
    try:
        lookback = float(cfg.get("lookback_hours", notify_cfg.get("lookback_hours", 24)))
    except (TypeError, ValueError):
        lookback = 24.0
    since = (now - timedelta(hours=lookback)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        min_grade = str(cfg.get("min_grade") or "C").upper()
        if min_grade not in ("A", "B", "C", "D"):
            raise ValueError
    except ValueError:
        raise TaskError(f"anomaly_alert.min_grade 非法: {cfg.get('min_grade')!r}")
    try:
        stale_days = max(1, int(cfg.get("stale_days", 1)))
    except (TypeError, ValueError):
        stale_days = 1
    notifier = Notifier(ctx)
    conn = store.connect()
    anomalies = []
    quality_rows = []
    fetch_rows = []
    stale_rows = []
    try:
        quality_rows = repository.quality_since(conn, since)
        fetch_rows = repository.fetch_log_since(conn, since)
        min_rank = _grade_rank(min_grade)
        for r in quality_rows:
            if _grade_rank(r.get("grade")) < min_rank:
                continue
            issues = (r.get("payload") or {}).get("issues") or []
            sev = "error" if str(r.get("grade")).upper() == "D" else "warning"
            item = {"kind": "quality", "severity": sev,
                    "title": f"数据质量 {r.get('grade')}：{r.get('target')}",
                    "ts": r.get("ts"), "target": r.get("target"),
                    "grade": r.get("grade"), "score": r.get("score"),
                    "issues": issues[:5]}
            anomalies.append(item)
            res = notifier.emit(
                kind="quality", severity=sev, title=item["title"],
                body=(f"时间 {r.get('ts')} 范围 {r.get('scope')} 状态 {r.get('status')} "
                      f"来源 {r.get('source')} 问题 {issues[:5]}"),
                payload={"report": r}, dedupe_key=(
                    f"quality|{r.get('ts')}|{r.get('scope')}|{r.get('target')}|"
                    f"{r.get('grade')}"))
            log.info(f"异常[{res.get('status')}] {item['title']}")
        for r in fetch_rows:
            status = str(r.get("status") or "")
            sev = "error" if status in ("failed", "format_error", "format") else "warning"
            item = {"kind": "fetch", "severity": sev,
                    "title": f"抓取异常 {status}：{r.get('target')}",
                    "ts": r.get("ts"), "target": r.get("target"),
                    "provider": r.get("provider"), "status": status,
                    "detail": r.get("detail")}
            anomalies.append(item)
            res = notifier.emit(
                kind="fetch", severity=sev, title=item["title"],
                body=f"时间 {r.get('ts')} 范围 {r.get('scope')} 来源 {r.get('provider')} "
                     f"状态 {status} 详情 {r.get('detail')}",
                payload={"fetch": r}, dedupe_key=(
                    f"fetch|{r.get('ts')}|{r.get('scope')}|{r.get('target')}|"
                    f"{r.get('provider')}|{status}"))
            log.info(f"异常[{res.get('status')}] {item['title']}")
        expected = _business_expected(now)
        threshold = (expected - timedelta(days=stale_days - 1)).isoformat()
        symbols = []
        seen = set()
        for code in (ctx.task_config("market_update").get("index_codes") or ["sh000001"]):
            sym = f"idx:{code}"
            if sym not in seen:
                seen.add(sym)
                symbols.append(sym)
        for t in watchlist_targets(ctx.config):
            if t["spec"] not in seen:
                seen.add(t["spec"])
                symbols.append(t["spec"])
        for sym in symbols:
            row = conn.execute("SELECT MAX(date) FROM kline WHERE symbol=?",
                               (sym,)).fetchone()
            latest = row[0] if row and row[0] else None
            if latest is not None and latest >= threshold:
                continue
            stale_rows.append({"symbol": sym, "latest": latest,
                               "expected": expected.isoformat(), "threshold": threshold})
            item = {"kind": "stale", "severity": "warning",
                    "title": f"K线数据陈旧/缺失：{sym}",
                    "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "target": sym, "latest": latest,
                    "expected": expected.isoformat()}
            anomalies.append(item)
            res = notifier.emit(
                kind="stale", severity="warning", title=item["title"],
                body=(f"库内最新 {latest or '无'}，期望不早于 {threshold}"
                      f"（期望交易日 {expected.isoformat()}，容差 {stale_days} 天）"),
                payload={"stale": stale_rows[-1]},
                dedupe_key=f"stale|{sym}|{expected.isoformat()}|{latest or 'missing'}")
            log.info(f"异常[{res.get('status')}] {item['title']}")
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    summary = {"since": since, "lookback_hours": lookback,
               "min_grade": min_grade, "quality_reports": len(quality_rows),
               "fetch_logs": len(fetch_rows), "stale": len(stale_rows),
               "anomalies": len(anomalies), "stale_targets": stale_rows,
               "items": anomalies[:200]}
    log.info(f"异常通知完成：{len(quality_rows)} 质量报告 / {len(fetch_rows)} 抓取日志 / "
             f"{len(stale_rows)} 个陈旧目标，异常 {len(anomalies)} 条")
    return summary


def task_report_generation(ctx, cfg, log, run_key, now):
    """分析报告自动生成：读取自选股分析结果生成 docx 与 Markdown 日报。"""
    analyses_dir = ctx.out_dir / "analyses"
    index_path = analyses_dir / safe_name(run_key) / "index.json"
    if not index_path.exists():
        candidates = sorted(analyses_dir.glob("*/index.json"),
                            key=lambda p: p.stat().st_mtime, reverse=True)
        if not candidates:
            raise TaskError(f"未找到自选股分析结果：{analyses_dir}/*/index.json")
        index_path = candidates[0]
        log.info(f"未找到本次运行的分析结果，使用最新一次: {index_path}")
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise TaskError(f"分析索引无法解析: {index_path}: {type(exc).__name__}: {exc}")
    items = index.get("items") or []
    if not items:
        raise TaskError(f"分析索引没有条目: {index_path}")
    report_dir = ctx.out_dir / "reports" / safe_name(run_key)
    chart_dir = report_dir / "charts"
    report_dir.mkdir(parents=True, exist_ok=True)
    chart_dir.mkdir(parents=True, exist_ok=True)
    generated = []
    failed = []
    table = ["| 标的 | 状态 | 方向 | 评分 | 报告 |", "| --- | --- | --- | --- | --- |"]
    error_lines = []
    for item in items:
        spec = str(item.get("target") or "")
        fname = str(item.get("file") or "")
        if not item.get("ok") or not fname:
            failed.append(spec or fname or "unknown")
            error_lines.append(f"- {spec or fname}: {item.get('errors')}")
            table.append(f"| {spec} | 失败 | — | — | — |")
            continue
        try:
            doc = json.loads((index_path.parent / fname).read_text(encoding="utf-8"))
            facts = doc.get("data") if isinstance(doc.get("data"), dict) else doc
            if not isinstance(facts, dict) or not facts:
                raise ValueError("facts 为空")
            out_path = report_dir / f"报告-{safe_name(spec.replace(':', '-'))}.docx"
            docx_builder.build_docx(facts, out_path, chart_dir)
            generated.append({"target": spec, "docx": str(out_path),
                              "source": str(index_path.parent / fname)})
            table.append(f"| {spec} | 成功 | {item.get('lean') or '—'} | "
                         f"{item.get('score') if item.get('score') is not None else '—'} | "
                         f"{out_path.name} |")
            log.info(f"报告生成 {spec} -> {out_path}")
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            failed.append(spec)
            error_lines.append(f"- {spec}: {err}")
            table.append(f"| {spec} | 失败 | — | — | — |")
            log.error(f"报告生成失败 {spec}: {err}")
    if not generated:
        raise TaskError("所有标的的报告均生成失败: " + "; ".join(error_lines),
                        {"generated": 0, "failed": failed})
    md_path = report_dir / f"投研日报-{safe_name(run_key)}.md"
    md = [f"# 投研日报（{run_key}）", "",
          f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
          f"- 数据来源：自选股分析索引 `{index_path}`",
          f"- 分析参数：depth={index.get('depth')} horizon={index.get('horizon')}",
          "- 声明：本报告由自动化流程本地生成，仅供研究参考，不构成投资建议。", "",
          "## 覆盖标的", ""] + table + [""]
    if error_lines:
        md += ["## 失败明细", ""] + error_lines + [""]
    md_path.write_text("\n".join(md), encoding="utf-8")
    summary = {"index": str(index_path), "generated": len(generated),
               "failed": len(failed), "failed_targets": failed,
               "reports": generated, "markdown": str(md_path),
               "dir": str(report_dir)}
    if failed:
        raise TaskError("部分报告生成失败: " + ", ".join(failed), summary)
    return summary


def task_backtest_dispatch(ctx, cfg, log, run_key, now):
    """回测任务派发：执行队列中最多 limit 个 pending 任务。"""
    try:
        limit = max(1, int(cfg.get("limit", 1)))
    except (TypeError, ValueError):
        limit = 1
    jobs = run_pending(ctx, limit=limit)
    for job in jobs:
        log.info(f"回测任务 #{job.get('job_id')}: {job.get('status')}"
                 + (f" error={job.get('error')}" if job.get("error") else ""))
    return {"processed": len(jobs), "jobs": jobs, "limit": limit}


TASKS = {
    "market_update": TaskSpec("market_update", "收盘后行情更新（K线强制刷新，可选快照）",
                              task_market_update),
    "watchlist_analysis": TaskSpec("watchlist_analysis", "自选股定时分析（facts JSON）",
                                   task_watchlist_analysis),
    "data_health": TaskSpec("data_health", "数据源健康检查（探针+缓存新鲜度）",
                            task_data_health),
    "anomaly_alert": TaskSpec("anomaly_alert", "数据异常通知（本地发件箱演练）",
                              task_anomaly_alert),
    "report_generation": TaskSpec("report_generation", "分析报告自动生成（docx+Markdown）",
                                  task_report_generation),
    "backtest_dispatch": TaskSpec("backtest_dispatch", "回测任务管理（执行 pending 队列）",
                                  task_backtest_dispatch),
}
