#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""投研分析台 CLI 入口。

用法：
  desk.py run    --target etf:159801 [--depth quick|standard|deep] [--horizon 5]
  desk.py review [--target etf:159801]
  desk.py archive
  desk.py probe  --target etf:159801
  desk.py ai     [--facts facts.json] [--news newsfeed.json] [--announcements ann.json]
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import data, store  # noqa: E402

ROOT = Path(__file__).resolve().parent


def _parse_target(s):
    text = str(s or "").strip()
    if not text:
        raise ValueError("target 不能为空；示例：etf:510300 或 600584")
    if ":" in text:
        typ, code = text.split(":", 1)
        typ, code = typ.strip().lower(), code.strip()
        if not typ or not code or ":" in code:
            raise ValueError(f"target 格式错误：{s!r}（应为 <类型>:<代码>）")
        return typ, code
    code = text
    if not (code.isdigit() and len(code) == 6):
        raise ValueError(f"target 格式错误：{s!r}（应为 6 位代码或 <类型>:<代码>）")
    typ = "etf" if code.startswith("5") else "stock"
    return typ, code


def cmd_archive(args):
    conn = store.connect()
    t0 = time.time()

    def progress(msg):
        print(f"  [{time.time()-t0:5.1f}s] {msg}", flush=True)

    print("开始全市场快照归档 …", flush=True)
    try:
        counts = data.archive_snapshot(conn, progress=progress)
    except RuntimeError as e:
        print(f"归档失败: {e}", flush=True)
        raise SystemExit(2)
    print(f"归档完成: {counts}，耗时 {time.time()-t0:.1f}s")


def cmd_probe(args):
    from core import sources
    try:
        typ, code = _parse_target(args.target)
        print(f"=== probe {typ}:{code} ===")
        q = sources.fetch_quote_em(typ, code)
        print(json_dump(q))
        k, name = sources.fetch_kline_em(typ, code, n=10)
        print(f"=== kline ({name}) 最近10日 ===")
        for r in k:
            print(r)
        if typ in ("etf", "stock"):
            f, _ = sources.fetch_fflow(typ, code, n=10)
            print("=== 资金流 最近10日 (亿元) ===")
            for r in f:
                print(r)
        if typ in ("etf", "stock"):
            print("=== 公告 ===")
            for it in sources.fetch_ann(code, n=6):
                print(f"  [{it['date']}] [{it['type']}] {it['title']}")
        print("=== 涨停池 ===")
        z = sources.fetch_zt_pools()
        print(f"  涨停 {z['up_tc']} 家 / 炸板 {z['zb_tc']} 家 / 跌停 {z['down_tc']} 家")
        print("=== 外围 ===")
        print(json_dump(sources.fetch_tencent_indices()))
        print("=== 新闻工具 ===")
        from core import newsclient
        print(json_dump(newsclient.ping()))
    except (ValueError, RuntimeError) as exc:
        print(f"probe 失败：{exc}", file=sys.stderr)
        raise SystemExit(2)


def _news_provider(args):
    """组装新闻抓取回调交给 compose.collect；不可用时返回 None（报告完全无感）。"""
    if getattr(args, "no_news", False):
        return None
    from core import newsclient
    cfg = newsclient.load_cfg()
    if getattr(args, "news", None):
        # 显式文件优先：仅读文件，quick 深度也生效
        return lambda target: newsclient.fetch(target, path=args.news, cfg=cfg)
    if getattr(args, "depth", "") == "quick":
        return None
    if cfg.get("enabled", True):
        return lambda target: newsclient.fetch(target, cfg=cfg)
    return None


def cmd_run(args):
    from core import compose
    from render import docx_builder
    from common import http
    t0 = time.time()
    target = compose.resolve_target(args.target)
    print(f"装配数据 {args.target}（{target['name']}，depth={args.depth}）…", flush=True)
    budget = args.budget if args.budget is not None else {
        "quick": 15.0, "standard": 30.0, "deep": 45.0}[args.depth]
    with http.budget(budget):
        facts = compose.collect(target, depth=args.depth, horizon=args.horizon,
                                news_fetch=_news_provider(args))
    print(f"  数据装配完成，耗时 {time.time()-t0:.1f}s，接口错误 {len(facts['errors'])} 处", flush=True)
    for e in facts["errors"]:
        print(f"    [ERR] {e}")
    j = facts.get("judge") or {}
    print(f"  规则引擎: 结论={j.get('lean')} 评分={j.get('score')} 条件{len(j.get('conditions') or [])}条 反证{len(j.get('refutes') or [])}条")
    nw = facts.get("news") or {}
    if nw.get("items"):
        prov = "、".join(nw.get("providers") or []) or "外部资讯"
        print(f"  新闻与舆情: {len(nw['items'])} 条（{nw.get('via')}，{prov}）")
    elif nw.get("status") in ("failed", "off") and nw.get("note"):
        print(f"  新闻与舆情: 降级（{nw['note']}）")

    # 账本登记（带方向的判断全部入账，供 review 结算；同日同目标不重复登记）
    lid = None
    if target["typ"] in ("etf", "stock", "idx", "market", "sector", "theme"):
        conn = store.connect()
        reg_target, reg_facts = target, facts
        if target["typ"] == "market":
            rows = (facts.get("market") or {}).get("idx_rows") or []
            sh = next((r for r in rows if r["code"] == "sh000001"), None)
            if sh:
                reg_target = {"typ": "idx", "code": "sh000001", "name": sh["name"]}
                reg_facts = dict(facts, target={"quote": sh.get("quote") or {},
                                                "kline": sh.get("kline") or []})
        elif target["typ"] in ("sector", "theme") and facts.get("sector"):
            sv = facts["sector"]
            reg_target = {"typ": "board", "code": sv["code"], "name": sv["name"]}
            reg_facts = dict(facts, target={"quote": sv.get("quote") or {},
                                            "kline": sv.get("kline") or []})
        spec = f"{reg_target['typ']}:{reg_target['code']}"
        dup = [o for o in data.ledger_open(conn, spec)
               if (o["created"] or "").startswith(time.strftime("%Y-%m-%d"))]
        if dup:
            print(f"  同日已有账本 #{dup[0]['id']}，跳过重复登记")
        else:
            lid = data.ledger_add(conn, reg_target, reg_facts, args.horizon)
            if lid:
                rec = next((o for o in data.ledger_open(conn, spec)
                            if o["id"] == lid), None)
                when = rec.get("settle_date") if rec else "?"
                print(f"  已登记账本 #{lid}（{j.get('lean')}，结算日 {when}）")
            else:
                print("  账本未登记：倾向为数据不足或无有效方向")

    out_dir = Path(args.out) if args.out else ROOT / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    chart_dir = out_dir / "charts"
    chart_dir.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M")
    fname = f"报告-{args.target.replace(':', '-')}-{stamp}.docx"
    out = out_dir / fname
    docx_builder.build_docx(facts, out, chart_dir)
    print(f"报告已生成: {out}")
    print(f"  PDF 转换: 用 DSH office 转换器（docx→pdf）或 WPS 导出")
    print(f"  建议下一步: desk.py run --target {args.target} --depth deep")


def cmd_facts(args):
    """输出结构化 facts JSON（v2 统一契约：target/asof/basis/source/errors/data）。"""
    import json
    from core import compose
    from common import http
    target = compose.resolve_target(args.target)
    budget = args.budget if args.budget is not None else {
        "quick": 15.0, "standard": 30.0, "deep": 45.0}[args.depth]
    with http.budget(budget):
        facts = compose.collect(target, depth=args.depth, horizon=args.horizon,
                                news_fetch=_news_provider(args))
    payload = {"target": args.target, "asof": facts["meta"]["ts"],
               "basis": "close", "source": "eastmoney+tencent",
               "errors": facts["errors"], "data": facts}
    txt = json.dumps(payload, ensure_ascii=False, indent=1 if args.pretty else None,
                     default=str)
    if args.out:
        Path(args.out).write_text(txt, encoding="utf-8")
        print(f"facts 已写入 {args.out}（{len(txt)} 字节，errors={len(facts['errors'])}）")
    else:
        print(txt)


def _read_json_file(path, label):
    import json
    try:
        txt = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        return json.loads(txt)
    except Exception as exc:  # noqa: BLE001 - 输入文件错误要给用户可读提示
        raise SystemExit(f"读取{label}失败: {type(exc).__name__}: {exc}")


def cmd_ai(args):
    """阶段6：可选 AI 辅助（默认离线；外部服务失败自动降级）。"""
    import json
    from ai import (
        analyze_announcements,
        analyze_news,
        assist_report,
        load_provider_from_env,
    )
    from ai.evidence import EvidenceSet
    from ai.report_assistant import unpack_facts
    from core import newsclient

    facts_payload = _read_json_file(args.facts, "facts") if args.facts else {}
    try:
        facts_data = unpack_facts(facts_payload) if facts_payload else {}
    except ValueError as exc:
        raise SystemExit(f"facts 格式错误: {exc}")
    label = args.target or ""
    if not label:
        meta = facts_data.get("meta") if isinstance(facts_data.get("meta"), dict) else {}
        label = str(meta.get("name") or meta.get("code") or "")
    if not label:
        label = str(facts_data.get("target") or "")

    if args.news:
        news_payload = newsclient.read_items(args.news)
    elif isinstance(facts_data.get("news"), dict):
        news_payload = facts_data.get("news")
    else:
        news_payload = {"items": [], "status": "off",
                        "note": "未提供 --news 且 facts 中没有新闻字段"}

    if args.announcements:
        ann_payload = _read_json_file(args.announcements, "公告")
    else:
        news_section = facts_data.get("news") if isinstance(facts_data.get("news"), dict) else {}
        ann_payload = news_section.get("target") if isinstance(news_section, dict) else []
        if not ann_payload:
            ann_payload = facts_data.get("announcements") if isinstance(
                facts_data.get("announcements"), (list, dict)
            ) else []

    financials = _read_json_file(args.financials, "财务数据") if args.financials else None
    profile = _read_json_file(args.profile, "公司概况") if args.profile else None

    provider = None
    provider_note = ""
    if args.provider == "env":
        provider, provider_note = load_provider_from_env()
        if provider is None:
            print(f"[提示] {provider_note}", file=sys.stderr)
    else:
        provider_note = "使用离线模式，未启用外部 AI。"

    evset = EvidenceSet("E")
    news_result = analyze_news(
        news_payload,
        provider=provider,
        evidence=evset,
        target_label=label,
        max_items=args.max_items,
    )
    ann_result = analyze_announcements(
        ann_payload,
        financials=financials,
        provider=provider,
        evidence=evset,
        target_label=label,
        max_items=args.max_items,
    )
    assistant = assist_report(
        facts_payload,
        target_label=label,
        news_analysis=news_result,
        announcement_analysis=ann_result,
        profile=profile,
        provider=provider,
        evidence=evset,
    )
    assistant["flags"] = {"provider_mode": args.provider, "offline": provider is None}
    assistant["provider_setup_note"] = provider_note
    md = assistant.get("markdown") or ""
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
    if args.json_out:
        jp = Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(assistant, ensure_ascii=False, indent=1, default=str),
                      encoding="utf-8")
    if args.json:
        print(json.dumps(assistant, ensure_ascii=False, indent=1, default=str))
    elif args.out:
        print(f"AI 辅助报告已写入 {args.out}（{len(md.encode('utf-8'))} 字节；"
              f"AI={assistant.get('service', {}).get('overall')}；"
              f"证据={len(assistant.get('evidence') or [])}）")
    else:
        print(md)


def cmd_web(args):
    """阶段7：启动本地可视化研究界面（默认只监听 127.0.0.1）。"""
    from web.server import serve

    serve(host=args.host, port=args.port)


def cmd_backtest(args):
    """阶段4：历史回测、样本外验证与回测报告。"""
    import json
    from backtest.costs import load_fee_schedule
    from backtest.engine import BacktestConfig, load_bars, run_backtest
    from backtest.execution import Instrument
    from backtest.report import build_backtest_docx
    from backtest.strategy import BuyAndHoldStrategy, MovingAverageCrossStrategy
    from backtest.validation import evaluate_time_series, evaluate_walk_forward

    typ, code = _parse_target(args.target)
    if typ not in ("etf", "stock"):
        raise SystemExit("backtest 仅支持可交易的 etf / stock 标的；指数、板块、主题请作为基准使用")
    if args.strategy != "ma_cross" and args.optimize:
        raise SystemExit("--optimize 仅用于 ma_cross；buy_hold 没有可优化参数")
    if args.optimize and args.validation != "walk_forward":
        raise SystemExit("--optimize 仅支持 --validation walk_forward（选参只使用训练+验证折）")

    conn = store.connect()
    try:
        def fetch(typ_, code_):
            if args.no_fetch:
                return
            try:
                data.fetch_kline(conn, typ_, code_, n=args.n)
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] {typ_}:{code_} 联网刷新失败，尝试使用本地缓存: {type(exc).__name__}: {exc}")

        fetch(typ, code)
        try:
            bars, data_meta = load_bars(conn, typ, code, n=args.n)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"读取 {typ}:{code} K 线失败: {exc}")

        bench_bars = None
        bench_symbol = None
        if not args.no_benchmark and args.benchmark and args.benchmark.lower() != "none":
            btyp, bcode = _parse_target(args.benchmark)
            fetch(btyp, bcode)
            try:
                bench_bars, _ = load_bars(conn, btyp, bcode, n=args.n)
                bench_symbol = args.benchmark
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] 基准 {args.benchmark} 不可用，回测将不带基准: {exc}")
    finally:
        conn.close()

    fee_schedule = None
    if args.fee_config:
        try:
            fee_schedule = load_fee_schedule(args.fee_config)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"读取费用规则失败: {exc}")
    config = BacktestConfig(initial_cash=args.initial_cash, slippage_bps=args.slippage_bps,
                            fee_schedule=fee_schedule)
    instrument = Instrument(typ, code, name=args.name or "")

    if args.strategy == "buy_hold":
        def strategy_factory(**kwargs):
            return BuyAndHoldStrategy()
    else:
        base_params = {"fast": args.fast, "slow": args.slow}

        def strategy_factory(**kwargs):
            params = dict(base_params)
            params.update(kwargs)
            return MovingAverageCrossStrategy(**params)

    validation = None
    try:
        if args.validation == "time_series":
            validation = evaluate_time_series(
                bars, strategy_factory, instrument=instrument, config=config,
                train_ratio=args.train_ratio, validation_ratio=args.val_ratio,
                benchmark_bars=bench_bars,
            )
        elif args.validation == "walk_forward":
            param_grid = None
            if args.optimize:
                fast_grid = [int(x) for x in args.fast_grid.split(",") if x.strip()]
                slow_grid = [int(x) for x in args.slow_grid.split(",") if x.strip()]
                param_grid = [{"fast": f, "slow": s}
                              for f in fast_grid for s in slow_grid if s > f and f > 0]
                if not param_grid:
                    raise SystemExit("参数网格为空：需要 slow > fast > 0")
            validation = evaluate_walk_forward(
                bars, strategy_factory,
                train_size=args.train_size, test_size=args.test_size,
                validation_size=args.validation_size, step_size=args.step_size,
                expanding=args.expanding, instrument=instrument, config=config,
                benchmark_bars=bench_bars, param_grid=param_grid,
                metric=args.metric,
            )
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"样本外验证失败: {exc}")

    try:
        result = run_backtest(
            bars, strategy_factory(), instrument=instrument, config=config,
            symbol=f"{typ}:{code}", benchmark_bars=bench_bars,
            benchmark_symbol=bench_symbol, trade_start=args.start,
            trade_end=args.end, data_meta=data_meta,
        )
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"回测失败: {exc}")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    default_name = f"回测-{typ}-{code}-{stamp}.docx"
    if args.out:
        out = Path(args.out)
        if out.exists() and out.is_dir():
            out = out / default_name
        elif out.suffix == "":
            out = out / default_name
    else:
        out = ROOT / "reports" / default_name
    out.parent.mkdir(parents=True, exist_ok=True)

    build_backtest_docx(
        result, out, validation=validation, title=f"回测报告 · {args.name or code}",
        command=" ".join([Path(sys.argv[0]).name] + sys.argv[1:]),
    )

    metric = result.metrics
    validation_summary = None
    if validation:
        if validation.get("method") == "time_series":
            validation_summary = {
                "method": "time_series",
                "ratios": validation.get("ratios"),
                "segments": [
                    {"name": s.get("name"), "start": s.get("start"), "end": s.get("end"),
                     "n_bars": s.get("n_bars"), "metrics": s.get("metrics")}
                    for s in validation.get("segments", [])
                ],
            }
        else:
            validation_summary = {
                "method": "walk_forward",
                "config": validation.get("config"),
                "aggregate": validation.get("aggregate"),
                "folds": [
                    {"fold": f.get("fold"), "ranges": f.get("ranges"),
                     "params": f.get("params"), "selection": f.get("selection"),
                     "metrics": f.get("metrics")}
                    for f in validation.get("folds", [])
                ],
            }

    if args.json:
        print(json.dumps({
            "target": f"{typ}:{code}", "strategy": args.strategy,
            "params": result.strategy_params, "report": str(out),
            "start": result.start_date, "end": result.end_date,
            "metrics": metric, "benchmark_symbol": bench_symbol,
            "benchmark_metrics": result.benchmark_metrics,
            "validation": validation_summary,
        }, ensure_ascii=False, indent=2, default=str))
        return

    def fmt_pct(x):
        return "—" if x is None else f"{x * 100:.2f}%"

    def fmt_ratio(x):
        return "—" if x is None else f"{x:.2f}"

    print(f"回测完成: {typ}:{code} | {args.strategy} | {result.start_date} ~ {result.end_date}")
    print(f"  总收益 {fmt_pct(metric.get('total_return'))} | 年化 {fmt_pct(metric.get('annualized_return'))} | "
          f"最大回撤 {fmt_pct(-metric['max_drawdown']) if metric.get('max_drawdown') is not None else '—'} | "
          f"夏普 {fmt_ratio(metric.get('sharpe'))}")
    print(f"  交易 {metric.get('trade_count', 0)} 笔 | 订单 {len(result.orders)} 笔 | "
          f"基准 {bench_symbol or '无'}")
    if validation:
        print(f"  样本外验证: {validation.get('method')}")
        if validation.get("method") == "time_series":
            for seg in validation.get("segments", []):
                print(f"    {seg['name']}: {fmt_pct(seg['metrics'].get('total_return'))} "
                      f"({seg['start']} ~ {seg['end']})")
        else:
            print(f"    折数 {validation.get('aggregate', {}).get('folds', 0)}, "
                  f"复合测试收益 {fmt_pct(validation.get('aggregate', {}).get('aggregate_test_return'))}")
    print(f"回测报告: {out}")


def cmd_calibrate(args):
    """W5：回测已结算账本的规则命中率，输出收缩后建议权重。"""
    import json
    from core import store, calibrate
    conn = store.connect()
    out = calibrate.calibrate(conn, min_ts=getattr(args, "min_ts", None),
                              as_of=getattr(args, "as_of", None))
    conn.close()
    if getattr(args, "json", False):
        print(json.dumps(out, ensure_ascii=False, indent=2))
        suggested = out["suggested_weights"]
    else:
        suggested = calibrate.render_table(out)
    if args.apply:
        applicable = out.get("applicable_weights", {})
        if not applicable:
            print("无满足最小样本的规则，未写入 rule_weights（低样本仅作提示）。")
        else:
            p = Path(store.cfg_path())
            cfg = json.loads(p.read_text(encoding="utf-8"))
            cfg["rule_weights"] = applicable
            out_p = Path(__file__).parent / "config.json"
            out_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
            print(f"已写入 {out_p} rule_weights: {applicable}")


def cmd_cross(args):
    """W7：跨资产对照。"""
    import json
    from core import cross
    out = cross.cross(pair=args.pair, n=args.n)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        cross.render(out)


def cmd_screen(args):
    """v2.0 选股器：预算内可买标的清单。"""
    import csv
    import json
    from core import screen as scr
    rows, params = scr.screen(sector=args.sector, budget=args.budget,
                              boards=args.boards, topn=args.topn,
                              min_amount=args.min_amount)
    head = ["代码", "名称", "板", "现价", "今日%", "5日%", "20日%", "RSI",
            "PE", "市值亿", "成交亿", "换手%", "主力亿", "一手成本", "可买手", "买入成本", "剩余"]
    lines = []
    for m in rows:
        lines.append([m["code"], m["name"], m["board"], f"{m['price']:.2f}",
                      f"{m.get('pct') or 0:+.2f}", fmt_n(m.get("pct5")),
                      fmt_n(m.get("pct20")), fmt_n(m.get("rsi")),
                      fmt_n(m.get("pe")), f"{m.get('mktcap') or 0:.0f}",
                      f"{m.get('amount') or 0:.1f}", f"{m.get('turnover') or 0:.1f}",
                      ("-" if m.get("main_inflow") is None
                       else f"{m['main_inflow']:+.1f}"),
                      f"{m['buy_total']:.2f}", m["lots"],
                      f"{m['buy_cost']:.2f}", f"{m['rest']:.2f}"])
    if args.json:
        print(json.dumps({"asof": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "params": params, "errors": [],
                          "rows": rows}, ensure_ascii=False, default=str))
        return
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(lines)
        print(f"CSV 已写入 {args.csv}")
    w = [7, 10, 3, 8, 8, 8, 8, 5, 7, 9, 8, 8, 9, 9, 6, 9, 8]
    print(f"板块 {params['board_name']}（{params['board_code']}）| 预算 {params['budget']} 元 | "
          f"权限 {params['boards']} | 池 {params['n_pool']} 只 → 展示 {len(rows)}")
    print(" ".join(f"{h:>{x}}" for h, x in zip(head, w)))
    for ln in lines:
        print(" ".join(f"{c:>{x}}" for c, x in zip(ln, w)))
    if args.report:
        out = Path(args.report)
        from render import docx_builder
        docx_builder.build_screen_docx(rows, params, out)
        print(f"选股报告已写入 {out}")


def fmt_n(v):
    return "-" if v is None else f"{v:+.1f}"


def cmd_event_add(args):
    from core import events, store
    conn = store.connect()
    eid = events.add_event(conn, args.ts, args.title, url=args.url or "",
                           source=args.source or "manual", actors=args.actors or "",
                           themes=args.themes or "", polarity=args.polarity,
                           confidence=args.confidence, summary=args.summary or "")
    print(f"事件已登记 id={eid}（ts={args.ts}）")


def cmd_events(args):
    import json
    from core import events, store
    conn = store.connect()
    rows = events.list_events(conn, date=args.date, limit=args.limit or 50)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, default=str))
        return
    if not rows:
        print(f"无事件记录（date={args.date or '全部'}）")
        return
    for ev in rows:
        print(f"[{ev['id']}] {ev['ts']} | {ev['title']}")
        extra = f"  主题: {ev['themes']} | 情绪: {ev['polarity']} | 置信: {ev['confidence']} | 来源: {ev['source']}"
        if ev.get("url"):
            extra += f" | {ev['url']}"
        print(extra)


def cmd_event_from_news(args):
    from core import events, newsclient
    payload = newsclient.read_items(args.file)
    try:
        eid = events.from_news(payload, index=args.index, themes=args.themes or "",
                               polarity=args.polarity)
    except ValueError as e:
        print(f"无法登记: {e}")
        raise SystemExit(3)
    it = payload["items"][args.index]
    print(f"事件已登记 id={eid}（来源: {it.get('source') or '未知'} | "
          f"{it.get('date') or '无日期'} | {it.get('title')}）")


def cmd_review(args):
    conn = store.connect()
    if args.target:
        typ, code = _parse_target(args.target)
        spec = f"{typ}:{code}"
    else:
        spec = None
    out, stats = data.ledger_settle(conn, as_of=getattr(args, "as_of", None),
                                    allow_refresh=getattr(args, "refresh", False))
    print(f"== 结算完成: 到期尝试 {stats.get('attempted', 0)} 条，完成结算 "
          f"{stats['settled']} 条，方向判定 {stats['judged']} 条，命中 {stats['hits']} 条"
          + (f"，命中率 {stats['hit_rate']:.0f}%" if stats['hit_rate'] is not None else ""))
    if stats.get("data_missing"):
        print(f"   数据缺失 {stats['data_missing']} 条，保持未结算等待补数据")
    for rec in out:
        if spec and rec["target"] != spec:
            continue
        pct = rec.get("pct")
        pct_s = "N/A" if pct is None else f"{pct:+.2f}%"
        price = rec.get("settle_price")
        price_s = "N/A" if price is None else str(price)
        result = rec.get("result")
        res_s = data.ledger_result_label(result) if result not in (None, "") else "N/A"
        line = (f"  #{rec['id']} {rec['target']} {rec['stance']} "
                f"参考价 {rec['ref_price']} → 结算 {price_s} "
                f"({pct_s}) 结果 {res_s}")
        if rec.get("error"):
            line += f" [结算失败: {rec['error']}]"
        print(line)
    if spec:
        opens = data.ledger_open(conn, spec)
    else:
        opens = data.ledger_open(conn)
    print(f"== 未到期/未结算/待补数据 {len(opens)} 条 ==")
    for rec in opens:
        print(f"  #{rec['id']} {rec['target']} {rec['stance']} "
              f"参考价 {rec['ref_price']} 结算日 {rec['settle_date']} "
              f"状态 {rec.get('settle_state') or 'open'}")


def json_dump(obj):
    import json
    return json.dumps(obj, ensure_ascii=False, indent=1, default=str)


def cmd_automate(args):
    """阶段8：自动化与监控（本地可控、默认关闭、仅研究用途）。"""
    import json
    from automation import backtest_jobs
    from automation.runner import build_context, list_tasks, run_task, tick
    from automation.schedule import cron_template

    ctx = build_context(args.config, state_path=args.state,
                        log_dir=args.log_dir, out_dir=args.out_dir)
    sub = args.automate_command

    def _exit_if(flag):
        if flag:
            raise SystemExit(2)

    if sub == "run":
        res = run_task(ctx, args.task, run_key=args.run_key, force=args.force,
                       retry_failed=args.retry_failed, dry_run=args.dry_run,
                       now=args.now)
        if args.json:
            print(json_dump(res))
        else:
            print(f"任务 {res['task']} | 运行键 {res['run_key']} | 状态 {res['status']} | "
                  f"尝试 {res.get('attempts', 0)} 次")
            if res.get("message"):
                print(f"  说明: {res['message']}")
            if res.get("error"):
                print(f"  错误: {res['error']}")
            if res.get("log_path"):
                print(f"  日志: {res['log_path']}")
            if isinstance(res.get("summary"), dict) and not args.json:
                print(f"  摘要: {json.dumps(res['summary'], ensure_ascii=False, default=str)[:500]}")
        _exit_if(res.get("status") == "failed")
        return

    if sub == "tick":
        res = tick(ctx, now=args.now, dry_run=args.dry_run, force=args.force)
        if args.json:
            print(json_dump(res))
        else:
            print(f"自动化 tick @ {res['now']} | 总开关={'开' if res['master_enabled'] else '关'}"
                  f" | 结果 {res['status']}")
            for item in res["tasks"]:
                print(f"  [{item['status']}] {item['task']} | {item['schedule']} | "
                      f"run_key={item['run_key']} | {item['description']}")
                if item.get("error"):
                    print(f"      错误: {item['error']}")
            if res["status"] == "disabled":
                print("  提示: automation.enabled=false；可加 --dry-run 预览到期任务")
        _exit_if(res.get("status") == "partial_failure")
        return

    if sub == "list":
        res = list_tasks(ctx, now=args.now)
        if args.json:
            print(json_dump(res))
        else:
            print(f"自动化任务 | 总开关={'开' if res['master_enabled'] else '关'} | {res['now']}")
            for item in res["tasks"]:
                last = item.get("last_run") or {}
                print(f"  [{'启用' if item['enabled'] else '关闭'}] {item['task']} | "
                      f"{item['schedule']} | 到期={item['due']} ({item['reason']}) | "
                      f"最近={last.get('status') or '无'}")
            print(f"  状态库: {ctx.store.path}")
        return

    if sub == "history":
        rows = ctx.store.recent_runs(limit=args.limit, task=args.task)
        if args.json:
            print(json_dump(rows))
        else:
            for row in rows:
                print(f"{row.get('started') or row['created']} | {row['task']} | "
                      f"{row['run_key']} | {row['status']} | 尝试 {row['attempts']} | "
                      f"{row.get('duration_ms') or '-'}ms"
                      + (f" | 错误 {row['error']}" if row.get("error") else ""))
            if not rows:
                print("无执行记录")
        return

    if sub == "outbox":
        rows = ctx.store.outbox_list(limit=args.limit)
        if args.json:
            print(json_dump(rows))
        else:
            for row in rows:
                print(f"#{row['id']} {row['ts']} [{row['severity']}] {row['kind']} | "
                      f"{(row['title'] or '')[:80]} | 渠道={row['channel']} 状态={row['status']}")
            if not rows:
                print("本地发件箱为空")
        return

    if sub == "cron-template":
        print(cron_template(args.platform, ctx.root))
        return

    if sub == "backtest":
        action = args.backtest_command
        if action == "submit":
            params = {
                "target": args.target, "strategy": args.strategy, "name": args.name,
                "fast": args.fast, "slow": args.slow, "n": args.n,
                "start": args.start, "end": args.end,
                "initial_cash": args.initial_cash,
                "slippage_bps": args.slippage_bps, "no_fetch": args.no_fetch,
                "benchmark": args.benchmark, "no_benchmark": args.no_benchmark,
                "validation": args.validation, "train_ratio": args.train_ratio,
                "val_ratio": args.val_ratio, "train_size": args.train_size,
                "test_size": args.test_size, "validation_size": args.validation_size,
                "step_size": args.step_size, "expanding": args.expanding,
                "optimize": args.optimize, "fast_grid": args.fast_grid,
                "slow_grid": args.slow_grid, "metric": args.metric,
            }
            res = backtest_jobs.submit(ctx, params, force=args.force)
            job = res["job"]
            if args.json:
                print(json_dump(res))
            else:
                print(f"回测任务 #{job['id']} "
                      f"{'已提交' if res['inserted'] else '已存在同参数任务（未重复入队）'}"
                      f" | 状态 {job['status']} | 指纹 {res['fingerprint'][:12]}")
            return
        if action == "list":
            jobs = backtest_jobs.list_jobs(ctx, limit=args.limit)
            if args.json:
                print(json_dump(jobs))
            else:
                for job in jobs:
                    p = job.get("params") or {}
                    print(f"#{job['id']} {job['status']} | {p.get('target')} "
                          f"{p.get('strategy')} | 创建 {job['created']} | "
                          f"结束 {job.get('finished') or '-'}"
                          + (f" | 错误 {str(job.get('error'))[:80]}"
                             if job.get("error") else ""))
                if not jobs:
                    print("回测队列为空")
            return
        if action == "run":
            if args.id is not None:
                results = [backtest_jobs.run_job(ctx, args.id)]
            else:
                results = backtest_jobs.run_pending(ctx, limit=args.limit)
            if args.json:
                print(json_dump(results))
            else:
                for res in results:
                    print(f"回测任务 #{res.get('job_id')} | 状态 {res.get('status')}"
                          + (f" | exit={res.get('exit_code')}"
                             if res.get("exit_code") is not None else "")
                          + (f" | 报告 {res.get('report')}" if res.get("report") else "")
                          + (f" | 说明 {res.get('reason')}" if res.get("reason") else "")
                          + (f" | 错误 {str(res.get('error'))[:120]}"
                             if res.get("error") else ""))
                if not results:
                    print("没有待执行的回测任务")
            bad = {"failed", "missing"}
            _exit_if(any(res.get("status") in bad for res in results))
            return
        if action == "cancel":
            res = backtest_jobs.cancel(ctx, args.id)
            if args.json:
                print(json_dump(res))
            else:
                job = res.get("job") or {}
                print(f"回测任务 #{args.id} | "
                      f"{'已取消' if res['cancelled'] else '未取消（仅 pending 可取消）'}"
                      f" | 当前状态 {job.get('status') or '不存在'}")
            _exit_if(not res.get("cancelled"))
            return


def main():
    p = argparse.ArgumentParser(description="投研分析台")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="生成研报")
    r.add_argument("--target", required=True,
                   help="如 etf:159801 / stock:600584 / market / sector:网络安全 / theme:量子科技")
    r.add_argument("--depth", default="standard", choices=["quick", "standard", "deep"])
    r.add_argument("--horizon", type=int, default=5, help="展望交易日数")
    r.add_argument("--out", default=None, help="输出目录（默认 reports/）")
    r.add_argument("--news", default=None, metavar="FILE",
                   help="外部新闻文件（newsfeed/1 JSON，'-' 为 stdin），覆盖自动调用")
    r.add_argument("--no-news", action="store_true", help="跳过新闻抓取")
    r.add_argument("--budget", type=float, default=None,
                   help="网络时间预算（秒，默认 quick=15/standard=30/deep=45）")
    r.set_defaults(fn=cmd_run)
    a = sub.add_parser("archive", help="全市场快照归档")
    a.set_defaults(fn=cmd_archive)
    v = sub.add_parser("review", help="结算账本到期条目")
    v.add_argument("--target", default=None)
    v.add_argument("--as-of", default=None, help="结算截止日（默认最近应有收盘交易日）")
    v.add_argument("--refresh", action="store_true", default=False,
                   help="本地缺结算日 K 线时联网刷新（用收盘价，不用实时价）")
    v.add_argument("--no-refresh", dest="refresh", action="store_false",
                   help="只用本地数据（默认）")
    v.set_defaults(fn=cmd_review)
    b = sub.add_parser("probe", help="原始数据探测")
    b.add_argument("--target", required=True)
    b.set_defaults(fn=cmd_probe)
    ft = sub.add_parser("facts", help="输出结构化 facts JSON（供日报/外部工具接入）")
    ft.add_argument("--target", required=True)
    ft.add_argument("--depth", default="standard", choices=["quick", "standard", "deep"])
    ft.add_argument("--horizon", type=int, default=5)
    ft.add_argument("--pretty", action="store_true", help="缩进易读输出")
    ft.add_argument("--out", default=None, help="写入文件")
    ft.add_argument("--news", default=None, metavar="FILE",
                    help="外部新闻文件（newsfeed/1 JSON，'-' 为 stdin），覆盖自动调用")
    ft.add_argument("--no-news", action="store_true", help="跳过新闻抓取")
    ft.add_argument("--budget", type=float, default=None,
                    help="网络时间预算（秒，默认 quick=15/standard=30/deep=45）")
    ft.set_defaults(fn=cmd_facts)
    ai = sub.add_parser("ai", help="阶段6可选 AI 辅助：新闻/公告摘要与研报文字辅助（默认离线）")
    ai.add_argument("--facts", default=None, metavar="FILE",
                    help="desk.py facts 输出的 JSON；也可直接传内层 facts 对象")
    ai.add_argument("--news", default=None, metavar="FILE",
                    help="newsfeed/1 新闻文件；'-' 为 stdin；缺失时尝试 facts 内的新闻")
    ai.add_argument("--announcements", default=None, metavar="FILE",
                    help="公告 JSON（列表或 {items:[...]}）；缺失时使用 facts 中的公告标题")
    ai.add_argument("--financials", default=None, metavar="FILE",
                    help="结构化财务指标 JSON（数值仅来自输入，缺失不填 0）")
    ai.add_argument("--profile", default=None, metavar="FILE",
                    help="公司概况 JSON（行业/主营业务/来源/发布时间）")
    ai.add_argument("--target", default=None, help="标的名（默认从 facts 读取）")
    ai.add_argument("--provider", default="offline", choices=["offline", "env"],
                    help="offline=不联网（默认）；env=从 STOCK_AI_* 环境变量读取配置")
    ai.add_argument("--max-items", type=int, default=20, help="最多分析的新闻/公告条数")
    ai.add_argument("--out", default=None, metavar="FILE", help="Markdown 输出文件")
    ai.add_argument("--json-out", default=None, metavar="FILE",
                    help="写入结构化 AI 辅助结果 JSON（含证据与校验状态）")
    ai.add_argument("--json", action="store_true", help="向 stdout 输出结构化 JSON")
    ai.set_defaults(fn=cmd_ai)
    bt = sub.add_parser("backtest", help="阶段4历史回测、样本外验证并生成回测报告")
    bt.add_argument("--target", required=True, help="可交易标的，如 etf:510300 / stock:600000")
    bt.add_argument("--strategy", default="ma_cross", choices=["ma_cross", "buy_hold"])
    bt.add_argument("--fast", type=int, default=5, help="MA 短均线窗口")
    bt.add_argument("--slow", type=int, default=20, help="MA 长均线窗口（须大于 fast）")
    bt.add_argument("--name", default="", help="标的名称（ST 等涨跌停规则识别用）")
    bt.add_argument("--n", type=int, default=500, help="读取最近 N 根 K 线")
    bt.add_argument("--start", default=None, help="交易起始日 YYYY-MM-DD（此前数据仅作预热）")
    bt.add_argument("--end", default=None, help="交易结束日 YYYY-MM-DD")
    bt.add_argument("--initial-cash", type=float, default=100000.0)
    bt.add_argument("--slippage-bps", type=float, default=5.0)
    bt.add_argument("--fee-config", default=None, help="自定义费用规则 JSON")
    bt.add_argument("--no-fetch", action="store_true", help="只读本地数据库，不联网刷新")
    bt.add_argument("--benchmark", default="idx:sh000300", help="基准标的；none 表示不比较")
    bt.add_argument("--no-benchmark", action="store_true", help="关闭基准比较")
    bt.add_argument("--validation", default="none",
                    choices=["none", "time_series", "walk_forward"],
                    help="样本外验证方式")
    bt.add_argument("--train-ratio", type=float, default=0.6)
    bt.add_argument("--val-ratio", type=float, default=0.2)
    bt.add_argument("--train-size", type=int, default=120, help="walk-forward 训练窗口")
    bt.add_argument("--test-size", type=int, default=20, help="walk-forward 测试窗口")
    bt.add_argument("--validation-size", type=int, default=20, help="walk-forward 验证窗口")
    bt.add_argument("--step-size", type=int, default=None, help="walk-forward 步长（默认=test-size）")
    bt.add_argument("--expanding", action="store_true", help="walk-forward 使用扩张训练窗口")
    bt.add_argument("--optimize", action="store_true",
                    help="walk-forward 每折仅用训练+验证选参")
    bt.add_argument("--fast-grid", default="3,5,10")
    bt.add_argument("--slow-grid", default="20,40,60")
    bt.add_argument("--metric", default="sharpe", help="选参指标（metrics 字段名）")
    bt.add_argument("--out", default=None, help="报告输出路径或目录")
    bt.add_argument("--json", action="store_true", help="输出机器可读摘要 JSON")
    bt.set_defaults(fn=cmd_backtest)
    sc = sub.add_parser("screen", help="v2.0 选股器：预算内可买标的")
    sc.add_argument("--sector", required=True, help="板块名或 BK 代码")
    sc.add_argument("--budget", type=float, default=2000.0, help="单只预算（元）")
    sc.add_argument("--boards", default="main", help="板块权限 main,chinext,star,bse（逗号分隔）")
    sc.add_argument("--topn", type=int, default=15)
    sc.add_argument("--min-amount", type=float, default=0.3, help="最低成交额（亿）")
    sc.add_argument("--json", action="store_true", help="输出 JSON")
    sc.add_argument("--csv", default=None, help="输出 CSV 文件")
    sc.add_argument("--report", default=None, help="生成选股报告 docx")
    sc.set_defaults(fn=cmd_screen)
    ev = sub.add_parser("event", help="事件库：登记/查询")
    evs = ev.add_subparsers(dest="ev_cmd", required=True)
    ea = evs.add_parser("add", help="登记事件")
    ea.add_argument("--ts", required=True, help="事件时间 YYYY-MM-DD HH:MM")
    ea.add_argument("--title", required=True)
    ea.add_argument("--url", default=None)
    ea.add_argument("--source", default="manual")
    ea.add_argument("--actors", default="", help="主体（逗号分隔）")
    ea.add_argument("--themes", default="", help="主题（逗号分隔，建议对齐 config theme_board_map）")
    ea.add_argument("--polarity", type=float, default=0, help="利好=+1 利空=-1")
    ea.add_argument("--confidence", type=float, default=None, help="0-1")
    ea.add_argument("--summary", default="")
    ea.set_defaults(fn=cmd_event_add)
    el = evs.add_parser("list", help="查询事件")
    el.add_argument("--date", default=None, help="YYYY-MM-DD（默认全部）")
    el.add_argument("--limit", type=int, default=50)
    el.add_argument("--json", action="store_true")
    el.set_defaults(fn=cmd_events)
    ef = evs.add_parser("from-news", help="从新闻工具输出（newsfeed JSON）登记事件")
    ef.add_argument("--file", required=True, help="newsfeed JSON 文件路径，- 为标准输入")
    ef.add_argument("--index", type=int, default=0, help="items 下标（0 起），默认 0")
    ef.add_argument("--themes", default="", help="主题（逗号分隔，建议对齐 config theme_board_map）")
    ef.add_argument("--polarity", type=int, choices=(-1, 0, 1), default=0,
                    help="情绪：-1 利空 / 0 中性 / 1 利好")
    ef.set_defaults(fn=cmd_event_from_news)
    cb = sub.add_parser("calibrate", help="v2.0 规则校准：用已结算账本回测规则命中率")
    cb.add_argument("--apply", action="store_true",
                    help="把建议权重写入 config.json 的 rule_weights")
    cb.add_argument("--as-of", default=None, help="只看该日期及之前的账本（默认今天）")
    cb.add_argument("--min-ts", default=None, help="只纳入该日期/时间之后的账本")
    cb.add_argument("--json", action="store_true", help="输出完整 JSON 而非表格")
    cb.set_defaults(fn=cmd_calibrate)
    cr = sub.add_parser("cross", help="v2.0 跨资产对照：金/银、金/BTC、DXY、美债10Y")
    cr.add_argument("--pair", default=None, choices=[None, "gold_silver", "gold_btc", "dxy", "us10y"],
                    help="只输出一组（默认全部）")
    cr.add_argument("--n", type=int, default=120, help="K 线样本数")
    cr.add_argument("--json", action="store_true")
    cr.set_defaults(fn=cmd_cross)
    web = sub.add_parser("web", help="阶段7本地可视化研究界面（仅本机访问）")
    web.add_argument("--host", default="127.0.0.1",
                     help="监听地址，仅允许 127.0.0.1 / localhost")
    web.add_argument("--port", type=int, default=8765, help="监听端口，默认 8765")
    web.set_defaults(fn=cmd_web)
    au = sub.add_parser("automate", help="阶段8：自动化与监控（本地可控、默认关闭）")
    aus = au.add_subparsers(dest="automate_command", required=True)
    auto_common = argparse.ArgumentParser(add_help=False)
    auto_common.add_argument("--config", default=None,
                             help="配置文件路径（默认使用 core.store.cfg_path()）")
    auto_common.add_argument("--state", default=None,
                             help="自动化状态库（默认 data/automation.db）")
    auto_common.add_argument("--log-dir", default=None,
                             help="自动化日志目录（默认 logs/automation）")
    auto_common.add_argument("--out-dir", default=None,
                             help="自动化产物目录（默认 reports/automation）")
    ar = aus.add_parser("run", parents=[auto_common],
                        help="执行单个自动化任务（失败重试、日志、重复执行保护）")
    ar.add_argument("task", help="任务名：market_update / watchlist_analysis / "
                    "data_health / anomaly_alert / report_generation / backtest_dispatch")
    ar.add_argument("--run-key", default=None,
                    help="重复执行保护键（默认 manual-YYYYMMDD-HHMMSS）")
    ar.add_argument("--now", default=None,
                    help="演练用当前时间 YYYY-MM-DD HH:MM[:SS]（默认系统时间）")
    ar.add_argument("--force", action="store_true", help="同一 run_key 已执行时强制重跑")
    ar.add_argument("--retry-failed", action="store_true",
                    help="同一 run_key 上次失败且已达重试上限时再次尝试")
    ar.add_argument("--dry-run", action="store_true", help="只显示将执行，不写库/日志")
    ar.add_argument("--json", action="store_true", help="输出 JSON")
    ar.set_defaults(fn=cmd_automate)
    at = aus.add_parser("tick", parents=[auto_common],
                        help="按调度判断并执行到期任务（默认总开关关闭）")
    at.add_argument("--now", default=None, help="演练用当前时间 YYYY-MM-DD HH:MM[:SS]")
    at.add_argument("--dry-run", action="store_true", help="只预览到期任务")
    at.add_argument("--force", action="store_true", help="忽略重复执行保护")
    at.add_argument("--json", action="store_true", help="输出 JSON")
    at.set_defaults(fn=cmd_automate)
    al = aus.add_parser("list", parents=[auto_common], help="查看自动化任务与开关")
    al.add_argument("--now", default=None, help="演练用当前时间 YYYY-MM-DD HH:MM[:SS]")
    al.add_argument("--json", action="store_true", help="输出 JSON")
    al.set_defaults(fn=cmd_automate)
    ah = aus.add_parser("history", parents=[auto_common], help="查看执行历史")
    ah.add_argument("--task", default=None, help="只看某任务")
    ah.add_argument("--limit", type=int, default=20)
    ah.add_argument("--json", action="store_true", help="输出 JSON")
    ah.set_defaults(fn=cmd_automate)
    ao = aus.add_parser("outbox", parents=[auto_common],
                        help="查看本地通知发件箱（仅演练，不发送）")
    ao.add_argument("--limit", type=int, default=50)
    ao.add_argument("--json", action="store_true", help="输出 JSON")
    ao.set_defaults(fn=cmd_automate)
    act = aus.add_parser("cron-template", parents=[auto_common],
                         help="打印 crontab/launchd 模板（不会自动安装，需用户确认）")
    act.add_argument("--platform", choices=("cron", "launchd", "all"), default="all")
    act.set_defaults(fn=cmd_automate)
    ab = aus.add_parser("backtest", help="阶段8：回测任务队列（入队/查看/取消/执行）")
    abs_ = ab.add_subparsers(dest="backtest_command", required=True)
    absub = abs_.add_parser("submit", parents=[auto_common], help="提交回测任务（同参数去重）")
    absub.add_argument("--target", required=True, help="如 etf:510300 / stock:600519")
    absub.add_argument("--strategy", default="ma_cross", choices=["ma_cross", "buy_hold"])
    absub.add_argument("--name", default="")
    absub.add_argument("--fast", type=int, default=5)
    absub.add_argument("--slow", type=int, default=20)
    absub.add_argument("--n", type=int, default=500)
    absub.add_argument("--start", default=None, help="YYYY-MM-DD")
    absub.add_argument("--end", default=None, help="YYYY-MM-DD")
    absub.add_argument("--initial-cash", type=float, default=100000.0)
    absub.add_argument("--slippage-bps", type=float, default=5.0)
    absub.add_argument("--no-fetch", action="store_true")
    absub.add_argument("--benchmark", default="idx:sh000300")
    absub.add_argument("--no-benchmark", action="store_true")
    absub.add_argument("--validation", default="none",
                       choices=["none", "time_series", "walk_forward"])
    absub.add_argument("--train-ratio", type=float, default=0.6)
    absub.add_argument("--val-ratio", type=float, default=0.2)
    absub.add_argument("--train-size", type=int, default=120)
    absub.add_argument("--test-size", type=int, default=20)
    absub.add_argument("--validation-size", type=int, default=20)
    absub.add_argument("--step-size", type=int, default=None)
    absub.add_argument("--expanding", action="store_true")
    absub.add_argument("--optimize", action="store_true")
    absub.add_argument("--fast-grid", default="3,5,10")
    absub.add_argument("--slow-grid", default="20,40,60")
    absub.add_argument("--metric", default="sharpe")
    absub.add_argument("--force", action="store_true", help="同参数已有任务时强制入队")
    absub.add_argument("--json", action="store_true")
    absub.set_defaults(fn=cmd_automate)
    ablist = abs_.add_parser("list", parents=[auto_common], help="查看回测队列")
    ablist.add_argument("--limit", type=int, default=100)
    ablist.add_argument("--json", action="store_true")
    ablist.set_defaults(fn=cmd_automate)
    abrun = abs_.add_parser("run", parents=[auto_common],
                            help="执行 pending 回测任务（不并发、不交易）")
    abrun.add_argument("--id", type=int, default=None, help="只执行指定任务 ID")
    abrun.add_argument("--limit", type=int, default=1, help="最多执行几个 pending 任务")
    abrun.add_argument("--json", action="store_true")
    abrun.set_defaults(fn=cmd_automate)
    abcan = abs_.add_parser("cancel", parents=[auto_common], help="取消 pending 回测任务")
    abcan.add_argument("--id", type=int, required=True)
    abcan.add_argument("--json", action="store_true")
    abcan.set_defaults(fn=cmd_automate)
    args = p.parse_args()
    try:
        args.fn(args)
    except ValueError as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
