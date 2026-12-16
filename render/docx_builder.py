#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""docx 报告渲染：由 facts 生成 .docx（图表来自 render/charts.py）。
PDF 转换由 desk.py 外部完成（本机无 soffice 时用 WPS/DSH office 转换器）。"""
from pathlib import Path
import time

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import charts

UP_HEX = "D43F3F"
DOWN_HEX = "2CA02C"
GRAY = "666666"
_CN_DIGITS = "零一二三四五六七八九"


def _cn_number(n):
    """章节序号：1..9999 转中文数字（H 标题用，避免固定表越界）。"""
    if n <= 0:
        return "零"
    if n < 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        return _CN_DIGITS[n // 10] + "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    if n < 1000:
        head, rest = divmod(n, 100)
        s = _CN_DIGITS[head] + "百"
        if not rest:
            return s
        if rest < 10:
            return s + "零" + _CN_DIGITS[rest]
        if rest < 20:
            return s + "一十" + (_CN_DIGITS[rest % 10] if rest % 10 else "")
        return s + _cn_number(rest)
    if n < 10000:
        head, rest = divmod(n, 1000)
        s = _CN_DIGITS[head] + "千"
        if not rest:
            return s
        if rest < 100:
            if rest < 10:
                return s + "零" + _CN_DIGITS[rest]
            if rest < 20:
                return s + "零一十" + (_CN_DIGITS[rest % 10] if rest % 10 else "")
            return s + "零" + _cn_number(rest)
        return s + _cn_number(rest)
    return str(n)


def _set_font(run, size=10.5, bold=False, color=None):
    run.font.name = "PingFang SC"
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rf)
    rf.set(qn("w:eastAsia"), "PingFang SC")


def _add_page_footer(doc):
    """v2.0：页脚页码（fldSimple PAGE 域）。"""
    fp = doc.sections[0].footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_font(fp.add_run("第 "), 8.5, color=GRAY)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    r = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    sz = OxmlElement("w:sz"); sz.set(qn("w:val"), "17")
    col = OxmlElement("w:color"); col.set(qn("w:val"), "666666")
    rPr.append(sz); rPr.append(col)
    t = OxmlElement("w:t"); t.text = "1"
    r.append(rPr); r.append(t)
    fld.append(r)
    fp._p.append(fld)
    _set_font(fp.add_run(" 页"), 8.5, color=GRAY)


def _p(doc, text="", size=10.5, bold=False, color=None, align=None, space_after=4):
    p = doc.add_paragraph()
    if align:
        p.alignment = align
    p.paragraph_format.space_after = Pt(space_after)
    _set_font(p.add_run(text), size, bold, color)
    return p


def _h(doc, text, level=1):
    p = doc.add_heading("", level=level)
    _set_font(p.add_run(text), 16 if level == 1 else 13, bold=True, color="1F3864")
    return p


def _table(doc, headers, rows, widths=None):
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    # v2.0：行内不跨页断行 + 表头跨页重复
    for ri, row in enumerate(t.rows):
        trPr = row._tr.get_or_add_trPr()
        trPr.append(OxmlElement("w:cantSplit"))
        if ri == 0:
            trPr.append(OxmlElement("w:tblHeader"))
    for j, htext in enumerate(headers):
        cell = t.rows[0].cells[j]
        cell.text = ""
        _set_font(cell.paragraphs[0].add_run(htext), 9.5, bold=True)
        cell.paragraphs[0].paragraph_format.space_after = Pt(2)
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            cell = t.rows[i + 1].cells[j]
            cell.text = ""
            color = None
            s = str(v)
            if isinstance(v, str) and v.startswith(("+", "-")) and "%" not in v and v.replace(".", "", 1).replace("+", "").replace("-", "", 1).isdigit():
                color = UP_HEX if v.startswith("+") else (DOWN_HEX if v.startswith("-") else None)
            _set_font(cell.paragraphs[0].add_run(s), 9.5, color=color)
            cell.paragraphs[0].paragraph_format.space_after = Pt(2)
    if widths:
        for j, w in enumerate(widths):
            for row in t.rows:
                row.cells[j].width = Cm(w)
    return t


def _add_img(doc, path, width_cm=15.5):
    if Path(path).exists():
        doc.add_picture(str(path), width=Cm(width_cm))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER


def _fmt(x, nd=2, suffix=""):
    if x is None:
        return "-"
    return f"{x:.{nd}f}{suffix}"


def build_docx(facts, out_path, chart_dir):
    m = facts["meta"]
    t = facts.get("target") or {}
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Cm(1.8)
        sec.bottom_margin = Cm(1.8)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(2.0)
    _add_page_footer(doc)

    # ---- 标题与头部四行 ----
    depth_cn = {"quick": "快速", "standard": "标准", "deep": "深度"}
    _p(doc, f"投研分析 · {m['name']}", 22, bold=True, color="1F3864", align=WD_ALIGN_PARAGRAPH.CENTER)
    _p(doc, f"目标 {m.get('code') or '—'} | 深度 {depth_cn.get(m['depth'], m['depth'])} | "
             f"视界 {m['horizon']} 个交易日 | 生成 {m['ts']}", 10, color=GRAY,
       align=WD_ALIGN_PARAGRAPH.CENTER, space_after=10)

    j = facts.get("judge") or {}
    conc = facts.get("conclusion") or {}
    stamp = facts.get("stamp") or {}
    head_rows = [
        ("结论", conc.get("judgement")
         or f"{j.get('lean', '-')}（评分 {j.get('score', '-')}）"),
        ("支持依据", "；".join((conc.get("support") or j.get("conditions") or ["无"])[:3])),
        ("风险因素", "；".join((conc.get("risks") or ["无"])[:3])),
        ("成立条件", "；".join((conc.get("conditions") or j.get("conditions") or ["无"])[:3])),
        ("反证风险", "；".join((conc.get("refutes") or j.get("refutes") or ["无"])[:3])),
        ("数据质量", "；".join((conc.get("data_quality") or ["无"])[:2])),
        ("口径", f"截至 {stamp.get('asof') or m['ts']} · 基准 {stamp.get('basis') or '收盘'}"
                 f" · {stamp.get('source') or '东财+腾讯'}")]
    head = doc.add_table(rows=len(head_rows), cols=2)
    head.style = "Table Grid"
    head.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, (k, v) in enumerate(head_rows):
        head.rows[i].cells[0].text = ""
        head.rows[i].cells[1].text = ""
        _set_font(head.rows[i].cells[0].paragraphs[0].add_run(k), 10, bold=True)
        _set_font(head.rows[i].cells[1].paragraphs[0].add_run(v), 10)
    head.rows[0].cells[0].width = Cm(2.2)
    head.rows[0].cells[1].width = Cm(14.8)
    if conc.get("note"):
        _p(doc, conc["note"], 8.5, color=GRAY, space_after=2)
    doc.add_paragraph()

    # ---- 章节编号（市场报告会多出指数/结构/外围三节）----
    sec_no = [0]

    def H(title):
        sec_no[0] += 1
        _h(doc, f"{_cn_number(sec_no[0])}、{title}")

    mkt = facts.get("market") or {}
    mkt_rows = mkt.get("idx_rows") or []
    is_market = m.get("typ") == "market"

    # ---- 1 市场温度 ----
    H("市场温度")
    temp = facts["market"].get("temperature") or {}
    if temp:
        amt_note = ""
        if is_market and facts["market"].get("amount_live"):
            amt_note = (f"（当日 {temp.get('elapsed_min')} 分钟实时成交 "
                        f"{facts['market']['amount_live']:.0f} 亿，按交易时段折算）")
        _p(doc, f"情绪评分 {temp.get('score', '-')}（{facts['market'].get('label', '-')}）| "
                f"上涨 {temp.get('up', '-')} 家 / 下跌 {temp.get('down', '-')} 家 | "
                f"涨停 {temp.get('limit_up', '-')} / 跌停 {temp.get('limit_down', '-')} | "
                f"两市成交 {_fmt(temp.get('total_amount'), 0, ' 亿')}{amt_note} | "
                f"主力净流入 {_fmt(temp.get('main_inflow'), 0, ' 亿')}")
        if temp.get("zb_rate") is not None:
            _p(doc, f"连板高度 {temp.get('max_lbc', '-')} 板 | 炸板率 {temp['zb_rate']:.0f}%", 9.5, color=GRAY)
        charts.ensure_dir(chart_dir / "gauge.png")
        charts.gauge_chart(temp.get("score") or 0, chart_dir / "gauge.png",
                           label=facts["market"].get("label", ""))
        _add_img(doc, chart_dir / "gauge.png", 8.5)
        if temp.get("buckets"):
            charts.bucket_chart(temp["buckets"], chart_dir / "buckets.png")
            _add_img(doc, chart_dir / "buckets.png", 15.0)
    if is_market:
        _p(doc, "口径说明：市场宽度/涨跌分布/主力净流入取今日全市场快照；成交额按当日已交易时段折算"
                "为全天口径（快照实时值见括号）；指数价格与技术指标、涨跌停池为实时数据。", 8.5, color=GRAY)
    idx_map = facts["market"].get("indices") or {}
    if not is_market:
        for idx in (idx_map.values() if isinstance(idx_map, dict) else idx_map):
            _p(doc, f"{idx.get('name', '')} {_fmt(idx.get('price'))}  {_fmt(idx.get('pct'), 2, '%')}",
               9.5, color=GRAY, space_after=1)

    # ---- 1.5 市场状态（第三阶段：可解释规则）----
    rg = facts.get("regime") or {}
    if rg.get("label") and rg.get("label") != "数据不足":
        H("市场状态")
        _p(doc, f"状态：{rg.get('label')}（判定对象：{rg.get('label_name') or m.get('name')}）"
                f"｜规则：{rg.get('rule', '')}")
        if rg.get("evidence"):
            _p(doc, "；".join(rg["evidence"]), 9, color=GRAY)
        _p(doc, "规则阈值：HV20 年化≥40% 或 ATR%≥5% → 高波动；ADX14≥20 且均线、DI 同向 "
                "→ 上升/下降趋势；其余 → 震荡。不使用机器学习模型。", 8.5, color=GRAY)

    # ---- 1.6 五维因子评分（第三阶段：等权 Z 分）----
    fac = facts.get("factors") or {}
    if fac.get("factors") and fac.get("score") is not None:
        H("五维因子评分")
        cov = fac.get("coverage") or {}
        _p(doc, f"综合因子分 S={fac['score']:+.2f}（可用因子 {cov.get('available')}/"
                f"{cov.get('total')}，窗口 {fac.get('z_window')} 日）")
        frows = []
        for key in ("trend", "momentum", "volume", "fund", "risk"):
            x = fac["factors"].get(key) or {}
            frows.append([x.get("name", key), _fmt(x.get("raw"), 2), _fmt(x.get("z"), 2),
                          _fmt(x.get("weight"), 2), _fmt(x.get("contribution"), 2),
                          x.get("period", ""), x.get("direction", "")])
        _table(doc, ["因子", "原值", "Z", "权重", "贡献", "周期", "方向"], frows,
               widths=[1.6, 1.8, 1.2, 1.3, 1.4, 4.0, 4.7])
        _p(doc, fac.get("method", ""), 8.5, color=GRAY)
        miss = cov.get("missing") or []
        if miss:
            _p(doc, "缺失因子（不补 0、不计分，权重在可用因子间均分）：" + "；".join(
                f"{x.get('name')}（{x.get('reason')}）" for x in miss), 8.5, color=GRAY)
        hc = fac.get("high_corr") or []
        if hc:
            _p(doc, "高相关因子对（|r|≥0.8，注意重复计分）：" + "；".join(
                f"{c['a']}-{c['b']} r={c['r']}" for c in hc), 8.5, color=GRAY)
        _p(doc, "权重：初期等权，未启用任何动态权重；资金因子受 fflow 10 日窗口限制，"
                "Z 分样本较短，仅作参考。", 8.5, color=GRAY)

    # ---- 2 指数全景（大盘）----
    if is_market and mkt_rows:
        H("指数全景")
        trows = []
        for r in mkt_rows:
            q = r.get("quote") or {}
            ind = r.get("indicators") or {}
            px = q.get("price") or ind.get("last")
            pct = q.get("pct") if q.get("pct") is not None else ind.get("pct_1d")
            ma20dev = (px / ind["ma20"] - 1) * 100 if px and ind.get("ma20") else None
            trows.append([r["name"], _fmt(px, 2), _fmt(pct, 2, "%"),
                          _fmt(ind.get("pct_5d"), 1, "%"), _fmt(ind.get("pct_20d"), 1, "%"),
                          _fmt(ind.get("pct_60d"), 1, "%"), _fmt(ma20dev, 1, "%"),
                          _fmt(ind.get("rsi14"), 0), ind.get("trend", "-")])
        _table(doc, ["指数", "现价", "今日", "5日", "20日", "60日", "MA20偏离", "RSI14", "趋势"],
               trows, widths=[3.2, 2.0, 1.6, 1.6, 1.6, 1.6, 1.7, 1.4, 2.0])
        sh = next((r for r in mkt_rows if r["code"] == "sh000001"), None)
        if sh and sh.get("kline"):
            charts.kline_chart(sh["kline"][-120:], chart_dir / "kline_market.png",
                               title="上证指数 日K（前复权，近120日）")
            _add_img(doc, chart_dir / "kline_market.png", 16.0)

    # ---- 3 市场结构（大盘）----
    zt = mkt.get("zt_stats")
    if is_market and zt:
        H("市场结构")
        _p(doc, f"涨停 {zt['up_tc']} 家 / 跌停 {zt['down_tc']} 家 / 炸板 {zt['zb_tc']} 家"
                f"（炸板率 {_fmt(zt.get('zb_rate'), 0, '%')}）| 最高 {zt['max_lbc']} 板")
        _p(doc, "注：本节涨跌停为涨停池实时口径，与温度表的全市场快照口径存在细微差异。",
           8.5, color=GRAY)
        ladder = zt.get("ladder") or {}
        if ladder:
            _table(doc, ["连板高度", "家数"],
                   [[f"{k} 板", v] for k, v in ladder.items()], widths=[4, 3])
        if zt.get("leaders"):
            _table(doc, ["高标个股", "连板", "所属行业", "今日涨幅"],
                   [[x["name"], x["lbc"], x["ind"], _fmt(x.get("pct"), 2, "%")]
                    for x in zt["leaders"]], widths=[4.5, 2, 5, 3])
        if zt.get("industries"):
            _p(doc, "涨停行业分布：" + "、".join(f"{k} {v} 家" for k, v in zt["industries"]),
               9.5, color=GRAY)

    # ---- 4 目标行情与技术 ----
    if t:
        H("目标行情与技术")
        q = t.get("quote") or {}
        if q:
            rows = [["现价", _fmt(q.get("price"), 3), "涨跌幅", f"{_fmt(q.get('pct'), 2)}%"],
                    ["今开", _fmt(q.get("open"), 3), "昨收", _fmt(q.get("prev_close"), 3)],
                    ["最高", _fmt(q.get("high"), 3), "最低", _fmt(q.get("low"), 3)],
                    ["成交额", _fmt(q.get("amount"), 1, " 亿"), "换手率", f"{_fmt(q.get('turnover'), 2)}%"]]
            if q.get("iopv") is not None:
                rows.append(["IOPV", _fmt(q["iopv"], 3), "溢价率", f"{_fmt(q.get('premium'), 2)}%"])
            if q.get("size") is not None:
                rows.append(["规模", _fmt(q["size"], 1, " 亿"), "", ""])
            _table(doc, ["项", "值", "项", "值"], rows, widths=[3.5, 4.0, 3.5, 5.0])
        ind = t.get("indicators") or {}
        if ind:
            _table(doc, ["MA5", "MA10", "MA20", "MA60", "RSI14", "MACD柱", "BOLL位置", "60日位置",
                         "5日", "20日", "60日", "ATR"],
                   [[_fmt(ind.get("ma5"), 3), _fmt(ind.get("ma10"), 3), _fmt(ind.get("ma20"), 3),
                     _fmt(ind.get("ma60"), 3), _fmt(ind.get("rsi14"), 0),
                     _fmt(ind.get("hist"), 3), _fmt(ind.get("boll_pos"), 0, "%"),
                     _fmt(ind.get("pos_60"), 0, "%"), _fmt(ind.get("pct_5d"), 2, "%"),
                     _fmt(ind.get("pct_20d"), 2, "%"), _fmt(ind.get("pct_60d"), 2, "%"),
                     _fmt(ind.get("atr_pct"), 2, "%")]],
                   widths=[1.8] * 12)
        if t.get("kline"):
            charts.kline_chart(t["kline"], chart_dir / "kline.png", title=f"{m['name']} 日K（前复权）")
            _add_img(doc, chart_dir / "kline.png", 16.0)

    # ---- 4.5 板块全景（sector/theme 目标）----
    s = facts.get("sector")
    if s and s.get("indicators"):
        H("板块全景")
        q = s.get("quote") or {}
        ind = s.get("indicators") or {}
        bl = s.get("list") or {}
        z = s.get("zt") or {}
        px = q.get("price") or ind.get("last")
        srows = [["现价", _fmt(px, 2), "今日",
                  f"{_fmt(q.get('pct') if q.get('pct') is not None else ind.get('pct_1d'), 2)}%"],
                 ["成分家数", z.get("n", "-"), "上涨/下跌", f"{z.get('up', '-')} / {z.get('down', '-')}"],
                 ["涨停/跌停", f"{z.get('limit_up', '-')} / {z.get('limit_down', '-')}",
                  "成分成交", _fmt(z.get("amount"), 0, " 亿")],
                 ["主力净流入", _fmt(z.get("main_inflow"), 1, " 亿"),
                  "上涨占比", f"{_fmt(z.get('up_ratio'), 0)}%"]]
        if bl and bl.get("leader"):
            srows.append(["领涨", f"{bl['leader']} {_fmt(bl.get('leader_pct'), 2, '%')}",
                          "领涨连板", f"{bl.get('leader_lbc') or 1} 板"])
        _table(doc, ["项", "值", "项", "值"], srows, widths=[3.5, 4.0, 3.5, 5.0])
        _table(doc, ["MA5", "MA10", "MA20", "MA60", "RSI14", "BOLL位置", "60日位置",
                     "5日", "20日", "60日", "量比"],
               [[_fmt(ind.get("ma5"), 1), _fmt(ind.get("ma10"), 1), _fmt(ind.get("ma20"), 1),
                 _fmt(ind.get("ma60"), 1), _fmt(ind.get("rsi14"), 0),
                 _fmt(ind.get("boll_pos"), 0, "%"), _fmt(ind.get("pos_60"), 0, "%"),
                 _fmt(ind.get("pct_5d"), 1, "%"), _fmt(ind.get("pct_20d"), 1, "%"),
                 _fmt(ind.get("pct_60d"), 1, "%"), _fmt(ind.get("vol_ratio"), 1)]],
               widths=[1.8] * 11)
        if s.get("kline"):
            charts.kline_chart(s["kline"], chart_dir / "kline_sector.png",
                               title=f"{s['name']} 板块指数 日K（前复权）")
            _add_img(doc, chart_dir / "kline_sector.png", 16.0)
        tb = s.get("theme_boards") or []
        if tb and len(tb) > 1:
            _p(doc, "主题覆盖板块：" + "、".join(
                f"{r['code']} {_fmt(r['pct'], 2, '%')}" for r in tb), 9, color=GRAY)
        _p(doc, "口径说明：板块指数/盘口/资金流为东财板块指数口径；成分结构为板块实时成分列表"
                "（涨跌/涨停跌停/主力按成分加总）；成交额为成分股合计。", 8.5, color=GRAY)

    # ---- 4.6 成分股结构（sector/theme 目标）----
    if s and s.get("members"):
        members = s["members"]
        z = s.get("zt") or {}
        H("成分股结构")
        _p(doc, f"成分 {z.get('n', len(members))} 家 | 涨停 {z.get('limit_up', '-')} / "
                f"跌停 {z.get('limit_down', '-')} | 合计成交 {_fmt(z.get('amount'), 0, ' 亿')} | "
                f"主力 {_fmt(z.get('main_inflow'), 1, ' 亿')}")
        top = [x for x in members if x.get("pct") is not None][:12]
        _p(doc, "涨幅居前成分股：", 10, bold=True, space_after=2)
        _table(doc, ["代码", "名称", "现价", "今日", "成交额(亿)", "主力(亿)", "市值(亿)", "PE"],
               [[x["code"], x["name"], _fmt(x.get("price"), 2), _fmt(x.get("pct"), 2, "%"),
                 _fmt(x.get("amount"), 1), _fmt(x.get("main_inflow"), 2),
                 _fmt(x.get("mktcap"), 0), _fmt(x.get("pe"), 0)]
                for x in top], widths=[2.2, 3.6, 1.8, 1.8, 2.2, 2.0, 2.2, 1.6])
        low = [x for x in members if x.get("pct") is not None and x["pct"] < 0][-5:]
        if low:
            _p(doc, "跌幅居后成分股：", 10, bold=True, space_after=2)
            _table(doc, ["代码", "名称", "现价", "今日"],
                   [[x["code"], x["name"], _fmt(x.get("price"), 2), _fmt(x.get("pct"), 2, "%")]
                    for x in reversed(low)], widths=[2.4, 4.2, 2.4, 2.4])

    # ---- 5 板块 RS ----
    rows = facts.get("theme", {}).get("rows") or []
    if rows:
        H("主题板块相对强弱")
        charts.hbar_chart([{"name": r["name"], "pct": r["pct"]} for r in rows],
                          chart_dir / "theme.png", title="主题板块今日涨跌")
        _add_img(doc, chart_dir / "theme.png", 15.0)
        _table(doc, ["主题", "今日", "5日", "覆盖板块数"],
               [[r["name"], _fmt(r["pct"], 2, "%"), _fmt(r["pct5"], 2, "%"), r["boards"]]
                for r in rows], widths=[5, 3.5, 3.5, 3])

    # ---- 6 资金流 ----
    ff = t.get("fflow") or []
    if is_market and mkt_rows:
        frows = []
        for r in mkt_rows:
            f = r.get("fflow") or []
            if not f:
                continue
            frows.append({"name": r["name"], "main1": f[-1]["main"],
                          "main5": sum(x["main"] for x in f[-5:])})
        if frows:
            H("资金流（指数口径）")
            charts.hbar_chart([{"name": r["name"], "main5": r["main5"]} for r in frows],
                              chart_dir / "idx_flow.png",
                              title="近5日主力净流入（指数口径，亿）", key="main5", unit=" 亿")
            _add_img(doc, chart_dir / "idx_flow.png", 15.0)
            _table(doc, ["指数", "今日主力（亿）", "近5日累计（亿）"],
                   [[r["name"], _fmt(r["main1"], 1), _fmt(r["main5"], 1)] for r in frows],
                   widths=[4.5, 4.5, 4.5])
    elif ff:
        H("资金流")
        charts.flow_bar_chart(ff, chart_dir / "flow.png", title=f"{m['name']} 主力资金（亿）")
        _add_img(doc, chart_dir / "flow.png", 15.0)
        _table(doc, ["日期", "主力", "小单", "中单", "大单", "超大单"],
               [[r["date"], _fmt(r.get("main"), 2), _fmt(r.get("small"), 2),
                 _fmt(r.get("mid"), 2), _fmt(r.get("big"), 2), _fmt(r.get("huge"), 2)]
                for r in ff], widths=[3.2, 2.5, 2.5, 2.5, 2.5, 2.8])

    # ---- 7 资讯 ----
    ann = facts.get("news", {}).get("target") or []
    if ann:
        H("最新公告")
        _table(doc, ["日期", "类型", "标题"],
               [[a.get("date", ""), a.get("type", ""), a.get("title", "")]
                for a in ann], widths=[3, 3, 10])

    # ---- 7.4 新闻与舆情（外部资讯，仅作背景，不参与评分）----
    news = facts.get("news") or {}
    items = news.get("items") or []
    if items:
        H("新闻与舆情")
        meta_bits = []
        if news.get("query"):
            meta_bits.append(f"检索: {'、'.join(news['query'])}")
        meta_bits.append(f"来源: {'、'.join(news.get('providers') or []) or '外部资讯'}")
        if news.get("asof"):
            meta_bits.append(f"截至: {news['asof']}")
        _p(doc, "外部资讯聚合，仅作背景参考，不参与规则评分。" + "  ".join(meta_bits),
           9, color=GRAY, space_after=4)
        _table(doc, ["时间", "来源", "标题", "摘要"],
               [[n.get("date", ""), n.get("source", ""), n.get("title", ""), n.get("summary", "")]
                for n in items[:8]], widths=[2.6, 2.8, 6.0, 4.6])
    elif news.get("status") in ("failed", "off") and news.get("note"):
        _p(doc, f"新闻与舆情: 未获取（{news['note']}）", 9, color=GRAY, space_after=4)

    # ---- 7.5 事件时间线（W3，有匹配事件时）----
    evs = facts.get("events") or []
    if evs:
        H("事件时间线")
        for ev in evs[:8]:
            _p(doc, f"【{ev.get('ts') or ''}】{ev.get('title') or ''}", 10, bold=True, space_after=1)
            extra = []
            if ev.get("themes"):
                extra.append(f"主题: {ev['themes']}")
            if ev.get("actors"):
                extra.append(f"主体: {ev['actors']}")
            if ev.get("polarity"):
                extra.append(f"情绪: {'利好' if ev['polarity'] > 0 else '利空'}")
            if ev.get("url"):
                extra.append(f"来源: {ev['url']}")
            _p(doc, "  ".join(extra), 9, color=GRAY, space_after=5)
        er = facts.get("event_reactions") or []
        if er:
            _p(doc, "主题板块事后表现（事件后 5 个交易日，K 线口径）：", 9.5, bold=True)
            _table(doc, ["主题", "板块数", "样本", "平均涨幅", "最差", "最好"],
                   [[r["theme"], r["boards"], r["sample"], _fmt(r["avg_pct"], 1, "%"),
                     _fmt(r["min"], 1, "%"), _fmt(r["max"], 1, "%")]
                    for r in er], widths=[3.5, 2, 2, 2.6, 2.4, 2.4])

    # ---- 8 同类对比 ----
    cmp_rows = facts.get("compare", {}).get("rows") or []
    if cmp_rows:
        H("同类对比")
        _table(doc, ["代码", "名称", "今日", "溢价", "5日", "20日"],
               [[r["code"], r["name"], _fmt(r.get("pct"), 2, "%"), _fmt(r.get("premium"), 2, "%"),
                 _fmt(r.get("pct5"), 2, "%"), _fmt(r.get("pct20"), 2, "%")]
                for r in cmp_rows], widths=[2.4, 4.2, 2.2, 2.2, 2.2, 2.2])

    # ---- 9 外围市场（大盘）----
    if is_market and idx_map:
        H("外围市场")
        trows = [[v.get("name", k), _fmt(v.get("price")), _fmt(v.get("pct"), 2, "%"),
                  (v.get("time") or "")[-8:]]
                 for k, v in idx_map.items()]
        _table(doc, ["指数", "点位", "涨跌", "时间"], trows, widths=[6, 3.5, 3, 3.5])

    # ---- 10 历史统计 ----
    h = facts.get("history")
    if h and h.get("similar"):
        H("历史相似形态统计")
        _p(doc, f"样本 {h['n']} 日 | 相似形态 {len(h['similar'])} 例 | "
                f"上涨占比 {_fmt(h.get('win_rate'), 0, '%')}（历史统计） | "
                f"平均后市 {_fmt(h.get('fwd_avg'), 2, '%')} | "
                f"最差 {_fmt(h.get('worst'), 2, '%')} / 最好 {_fmt(h.get('best'), 2, '%')}")
        if h.get("pct5_dist"):
            d = h["pct5_dist"]
            _p(doc, f"全历史 5 日收益分布：均值 {d['mean']}% | 中位 {d['p50']}% | "
                    f"P10 {d['p10']}% / P90 {d['p90']}%", 9.5, color=GRAY)
        _table(doc, ["相关系数", "之后5日"],
               [[s["corr"], _fmt(s.get("fwd_pct"), 2, "%")] for s in h["similar"]],
               widths=[7, 7])

    # ---- 11 持仓透视 ----
    pf = facts.get("portfolio")
    if pf:
        H("持仓透视")
        _table(doc, ["代码", "名称", "成本", "现价", "市值", "盈亏", "盈亏%"],
               [[r["code"], r["name"], _fmt(r["cost"], 3), _fmt(r.get("price"), 3),
                 _fmt(r.get("mv"), 0), _fmt(r.get("pnl"), 0), _fmt(r.get("pnl_pct"), 2, "%")]
                for r in pf["rows"]], widths=[2.4, 4.2, 2.2, 2.2, 2.6, 2.4, 2.2])
        _p(doc, f"总成本 {_fmt(pf.get('total_cost'), 0)} 元 | 总市值 {_fmt(pf.get('total_mv'), 0)} 元 | "
                f"总盈亏 {_fmt(pf.get('pnl'), 0, ' 元')}（{_fmt(pf.get('pnl_pct'), 2, '%')}）", bold=True)

    # ---- 数据质量与来源（阶段2：可追溯与降级显式化）----
    dq = facts.get("data_quality") or {}
    dq_rows = dq.get("reports") or []
    if dq_rows:
        H("数据质量与来源")
        qrows = []
        for rpt in dq_rows[:14]:
            issues = rpt.get("issues") or []
            first = ""
            if issues:
                it = issues[0]
                first = it.get("detail", "") if isinstance(it, dict) else str(it)
            qrows.append([rpt.get("scope", ""), rpt.get("target", ""),
                          rpt.get("status", ""), rpt.get("source") or "-",
                          "-" if rpt.get("score") is None else f"{rpt['score']:.0f}",
                          rpt.get("grade") or "-", first or "-"])
        _table(doc, ["范围", "对象", "状态", "来源", "评分", "等级", "首条问题"], qrows,
               widths=[1.8, 4.6, 2.0, 2.2, 1.2, 1.2, 4.8])
        grade_note = "评分口径：完整性 35 + 时效性 20 + 一致性 25 + 来源可靠性 20；" \
                     "A≥85 优质 / B≥70 可用 / C≥55 低质量 / D<55 不可用。"
        if dq.get("min_score") is not None:
            grade_note += f" 本次最低分 {dq['min_score']}。"
        grade_note += " 低质量或降级数据已显式记录在“错误/告警”与来源状态中，未静默进入分析。"
        _p(doc, grade_note, 8.5, color=GRAY)
        if dq.get("fetches"):
            bad = "；".join(
                f"{f.get('scope')}:{f.get('target')} {f.get('provider')} {f.get('status')}"
                for f in dq["fetches"][:8])
            _p(doc, "数据源异常/切换：" + bad, 8.5, color=GRAY)

    # ---- 口径脚注（v2.0：来源/截止/基准/折算）----
    stamp = facts.get("stamp") or {}
    notes = [f"数据来源：{stamp.get('source') or '东财+腾讯'}"
             f"；截止：{stamp.get('asof') or m['ts']}"
             f"；涨跌幅基准：{stamp.get('basis') or '收盘'}。"]
    mi = facts.get("market") or {}
    if mi.get("amount_est"):
        notes.append(f"两市成交额 {mi.get('amount_live') or '-'} 亿为实时口径，"
                     f"按已交易时长折算全天约 {mi['amount_est']:.0f} 亿。")
    sc = facts.get("sector")
    if sc and (sc.get("list") or {}).get("up_cnt") is not None:
        notes.append(f"板块成分结构为成分股快照口径，涨跌家数可能含盘中停牌/新股差异。")
    _p(doc, "口径说明：" + " ".join(notes), 8.5, color=GRAY, space_after=4)

    # ---- 免责 ----
    _p(doc, "本报告由程序自动生成，数据来自公开行情接口，可能存在延迟或误差；"
            "倾向/条件/反证仅为规则引擎参考，不构成投资建议；评分是规则打分，"
            "不是未来收益概率，未经统计校准不输出成功概率。", 8.5, color=GRAY, space_after=0)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def build_screen_docx(rows, params, out_path):
    """v2.0 选股报告（W2）：条件 + 结果表 + 成本说明。"""
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Cm(1.8)
        sec.bottom_margin = Cm(1.8)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(2.0)
    _add_page_footer(doc)
    _h(doc, f"选股报告 · {params['board_name']}（{params['board_code']}）", level=0)
    _p(doc, f"生成时间 {time.strftime('%Y-%m-%d %H:%M')} | 预算 {params['budget']:.0f} 元/只 | "
            f"权限 {params['boards']} | 池 {params['n_pool']} 只，展示前 {len(rows)}",
       9.5, color=GRAY)
    _h(doc, "选股条件", level=1)
    _table(doc, ["项", "值"],
           [["板块", f"{params['board_name']}（{params['board_code']}）"],
            ["单只预算（元）", f"{params['budget']:.0f}"],
            ["可交易板块", params['boards']],
            ["剔除", "ST/*ST；一手买入总成本超预算"],
            ["最低成交额（亿）", f"{params['min_amount']}"],
            ["展示指标（8项，不全部参与评分）", "今日涨幅、5日、20日、RSI14、换手率、PE、总市值、主力净流入"],
            ["排序", "综合动量 = 今日×0.2 + 5日×0.5 + 20日×0.3（缺 5 日用今日兜底、缺 20 日按 0；8 因子打分未实现）"]],
           widths=[4.5, 11.5])
    _h(doc, "筛选结果", level=1)
    head = ["代码", "名称", "板", "现价", "今日%", "5日%", "20日%", "RSI", "PE",
            "市值亿", "成交亿", "主力亿", "一手成本", "可买手", "买入成本", "剩余"]
    _table(doc, head,
           [[m["code"], m["name"], m["board"], f"{m['price']:.2f}",
             f"{(m.get('pct') or 0):+.2f}",
             "-" if m.get("pct5") is None else f"{m['pct5']:+.1f}",
             "-" if m.get("pct20") is None else f"{m['pct20']:+.1f}",
             "-" if m.get("rsi") is None else f"{m['rsi']:.0f}",
             "-" if m.get("pe") is None else f"{m['pe']:.0f}",
             f"{(m.get('mktcap') or 0):.0f}", f"{(m.get('amount') or 0):.1f}",
             "-" if m.get("main_inflow") is None else f"{m['main_inflow']:+.1f}",
             f"{m['buy_total']:.2f}",
             m["lots"], f"{m['buy_cost']:.2f}", f"{m['rest']:.2f}"]
            for m in rows], widths=[1.9, 3.4, 1.3, 1.7, 1.7, 1.7, 1.7, 1.4, 1.7,
                                    1.8, 1.8, 1.9, 2.2, 1.7, 2.2, 1.8])
    _h(doc, "成本口径", level=1)
    _p(doc, "一手 = 100 股。一手成本 = 股款 + max(5元, 股款×万2.5) + 过户费(股款×0.001%)；"
            "“可买手”按一手成本取整；“剩余”为预算减去买入成本后的余额。卖出时另收佣金与印花税 0.05%。"
            "如需主板之外的板块（创业板/科创板），需先具备相应交易权限，本表仅按代码前缀判断板块。", 9)
    _p(doc, "本报告由程序自动生成，数据来自公开行情接口，可能存在延迟或误差，不构成投资建议。",
       8.5, color=GRAY, space_after=0)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path
