#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""投研分析台 CLI 入口。

用法：
  desk.py run    --target etf:159801 [--depth quick|standard|deep] [--horizon 5]
  desk.py review [--target etf:159801]
  desk.py archive
  desk.py probe  --target etf:159801
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import data, store  # noqa: E402

ROOT = Path(__file__).resolve().parent


def _parse_target(s):
    if ":" in s:
        typ, code = s.split(":", 1)
    else:
        code = s
        typ = "etf" if (code.isdigit() and len(code) == 6 and code.startswith("5")) else "stock"
    return typ.strip().lower(), code.strip()


def cmd_archive(args):
    conn = store.connect()
    t0 = time.time()

    def progress(msg):
        print(f"  [{time.time()-t0:5.1f}s] {msg}", flush=True)

    print("开始全市场快照归档 …", flush=True)
    counts = data.archive_snapshot(conn, progress=progress)
    print(f"归档完成: {counts}，耗时 {time.time()-t0:.1f}s")


def cmd_probe(args):
    from core import sources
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
            print(f"  已登记账本 #{lid}（{j.get('lean')}，结算日 {time.strftime('%Y-%m-%d')}+{args.horizon}交易日）")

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


def cmd_calibrate(args):
    """W5：回测已结算账本的规则命中率，输出收缩后建议权重。"""
    import json
    from core import store, calibrate
    conn = store.connect()
    out = calibrate.calibrate(conn)
    conn.close()
    suggested = calibrate.render_table(out)
    if args.apply:
        p = Path(store.cfg_path())
        cfg = json.loads(p.read_text(encoding="utf-8"))
        cfg["rule_weights"] = suggested
        out_p = Path(__file__).parent / "config.json"
        out_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写入 {out_p} rule_weights: {suggested}")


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
                      f"{m.get('main_inflow') or 0:+.1f}",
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
    out, stats = data.ledger_settle(conn)
    print(f"== 结算完成: 到期结算 {stats['settled']} 条，方向判定 {stats['judged']} 条，"
          f"命中 {stats['hits']} 条"
          + (f"，命中率 {stats['hit_rate']:.0f}%" if stats['hit_rate'] is not None else ""))
    for rec in out:
        if spec and rec["target"] != spec:
            continue
        line = (f"  #{rec['id']} {rec['target']} {rec['stance']} "
                f"参考价 {rec['ref_price']} → 结算 {rec.get('settle_price')} "
                f"({(rec.get('pct') or 0):+.2f}%) 结果 {rec.get('result', '?')}")
        if rec.get("error"):
            line += f" [结算失败: {rec['error']}]"
        print(line)
    if spec:
        opens = data.ledger_open(conn, spec)
    else:
        opens = data.ledger_open(conn)
    print(f"== 未到期/未结算 {len(opens)} 条 ==")
    for rec in opens:
        print(f"  #{rec['id']} {rec['target']} {rec['stance']} "
              f"参考价 {rec['ref_price']} 结算日 {rec['settle_date']}")


def json_dump(obj):
    import json
    return json.dumps(obj, ensure_ascii=False, indent=1, default=str)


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
    evs = ev.add_subparsers(dest="ev_cmd")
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
    cb.set_defaults(fn=cmd_calibrate)
    cr = sub.add_parser("cross", help="v2.0 跨资产对照：金/银、金/BTC、DXY、美债10Y")
    cr.add_argument("--pair", default=None, choices=[None, "gold_silver", "gold_btc", "dxy", "us10y"],
                    help="只输出一组（默认全部）")
    cr.add_argument("--n", type=int, default=120, help="K 线样本数")
    cr.add_argument("--json", action="store_true")
    cr.set_defaults(fn=cmd_cross)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
