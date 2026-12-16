#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 回测报告（docx）。

报告包含：策略说明、参数说明、数据区间、数据来源、交易次数、收益曲线、回撤曲线、
绩效指标、基准对比、风险分析、样本外表现、回测局限性，并明确免责声明。
"""
from collections import Counter
from pathlib import Path
import tempfile
import time

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm

from render import charts
from render.docx_builder import (
    _add_img, _add_page_footer, _h, _p, _set_font, _table, GRAY,
)

STRATEGY_CN = {"ma_cross": "均线交叉（MA）", "buy_hold": "买入持有"}


def _pct(x, nd=2):
    return "—" if x is None else f"{x * 100:.{nd}f}%"


def _money(x, nd=2):
    return "—" if x is None else f"{x:,.{nd}f}"


def _ratio(x, nd=2):
    return "—" if x is None else f"{x:.{nd}f}"


def _metric(metrics, key):
    return (metrics or {}).get(key)


def _bullet(doc, text, size=9.5):
    p = doc.add_paragraph(style="List Bullet")
    _set_font(p.add_run(text), size)
    p.paragraph_format.space_after = 2
    return p


def _validation_section(doc, validation):
    if not validation:
        _p(doc, "未执行样本外验证。当前报告展示的是全样本历史回测，不能据此推断样本外表现。")
        return
    if validation.get("error"):
        _p(doc, f"样本外验证未完成：{validation['error']}")
        return
    method = validation.get("method")
    if method == "walk_forward":
        cfg = validation.get("config") or {}
        _p(doc, f"Walk-forward Validation（训练 {cfg.get('train_size')} / 验证 {cfg.get('validation_size')} / "
                f"测试 {cfg.get('test_size')} / 步长 {cfg.get('step_size')}，"
                f"{'扩张窗口' if cfg.get('expanding') else '滚动窗口'}）；"
                f"每折参数调整只使用该折训练/验证数据，测试区间不参与选参。")
        rows = []
        for fold in validation.get("folds", []):
            r = (fold.get("ranges") or {}).get("test") or {}
            m = fold.get("metrics") or {}
            rows.append([
                str(fold.get("fold", "")), r.get("start", "")[:10], r.get("end", "")[:10],
                _pct(_metric(m, "total_return")), _pct(_metric(m, "annualized_return")),
                _pct(-(_metric(m, "max_drawdown") or 0.0) if _metric(m, "max_drawdown") is not None else None),
                _ratio(_metric(m, "sharpe")), str(_metric(m, "trade_count") or 0),
            ])
        if rows:
            _table(doc, ["折", "测试起", "测试止", "总收益", "年化", "最大回撤", "夏普", "交易数"], rows,
                   widths=[1.0, 2.3, 2.3, 2.1, 2.1, 2.1, 1.8, 1.6])
        agg = validation.get("aggregate") or {}
        _p(doc, f"样本外测试折数 {agg.get('folds', len(rows))}，正收益折数 {agg.get('positive_folds', 0)}，"
                f"各折总收益按顺序复合 {_pct(agg.get('aggregate_test_return'))}。"
                "复合值仅用于汇总，重叠或缺失区间不能代表真实可交易的连续净值。", 9, color=GRAY)
    else:
        ratios = validation.get("ratios") or {}
        label = "时间序列训练/验证/测试切分"
        if ratios:
            ratio_text = (f"训练 {ratios.get('train', 0) * 100:.0f}% / "
                          f"验证 {ratios.get('validation', 0) * 100:.0f}% / "
                          f"测试 {ratios.get('test', 0) * 100:.0f}%")
            label += f"（{ratio_text}）"
        _p(doc, label + "；测试集未参与策略参数优化。")
        rows = []
        for seg in validation.get("segments", []):
            m = seg.get("metrics") or {}
            rows.append([
                str(seg.get("name", "")), str(seg.get("start", ""))[:10], str(seg.get("end", ""))[:10],
                str(seg.get("n_bars", "")), _pct(_metric(m, "total_return")),
                _pct(_metric(m, "annualized_return")),
                _pct(-(_metric(m, "max_drawdown") or 0.0) if _metric(m, "max_drawdown") is not None else None),
                _ratio(_metric(m, "sharpe")), str(_metric(m, "trade_count") or 0),
            ])
        if rows:
            _table(doc, ["区间", "起", "止", "K线数", "总收益", "年化", "最大回撤", "夏普", "交易数"], rows,
                   widths=[1.4, 2.0, 2.0, 1.2, 1.9, 1.9, 2.0, 1.6, 1.4])
        _p(doc, "训练/验证/测试均按时间顺序切分，测试集位于最后；最终的样本外结论以测试集（及 Walk-forward 各折测试区间）为准。",
           9, color=GRAY)


def build_backtest_docx(result, out_path, validation=None, chart_dir=None,
                        title=None, command=None, generated_at=None):
    """根据 BacktestResult 生成回测报告 docx。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    initial = float(result.assumptions.get("initial_cash") or 1.0)
    inst = result.assumptions.get("instrument") or {}
    name = inst.get("name") or inst.get("code") or result.data_meta.get("symbol") or "标的"
    strat_name = result.strategy_name
    strat_label = STRATEGY_CN.get(strat_name, strat_name)
    meta = result.metrics or {}
    bench = result.benchmark_metrics or {}
    tmp = None
    if chart_dir is None:
        tmp = tempfile.TemporaryDirectory(prefix="bt_report_")
        chart_dir = Path(tmp.name)
    else:
        chart_dir = Path(chart_dir)
        chart_dir.mkdir(parents=True, exist_ok=True)

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Cm(1.8)
        sec.bottom_margin = Cm(1.8)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(2.0)
    _add_page_footer(doc)

    _p(doc, title or f"回测报告 · {name}", 22, bold=True, color="1F3864",
       align=WD_ALIGN_PARAGRAPH.CENTER)
    _p(doc, f"策略 {strat_label} | 区间 {result.start_date} ~ {result.end_date} | "
            f"生成 {generated_at or time.strftime('%Y-%m-%d %H:%M')}",
       10, color=GRAY, align=WD_ALIGN_PARAGRAPH.CENTER, space_after=8)
    _p(doc, "重要声明：回测收益不构成未来收益保证，也不能表述为未来收益概率；"
            "本报告只描述历史数据上的规则化模拟结果。", 9.5, bold=True, color="9C0006")
    doc.add_paragraph()

    # 0 摘要
    _h(doc, "0 结论摘要", 1)
    head_rows = [
        ("策略", f"{strat_label}（{strat_name}）"),
        ("标的", f"{inst.get('typ', '')}:{inst.get('code', '')} {name}".strip()),
        ("区间", f"{result.start_date} ~ {result.end_date}（数据 {result.data_start} ~ {result.data_end}）"),
        ("总收益率", _pct(_metric(meta, "total_return"))),
        ("年化收益率", _pct(_metric(meta, "annualized_return"))),
        ("最大回撤", _pct(-_metric(meta, "max_drawdown") if _metric(meta, "max_drawdown") is not None else None)),
        ("夏普比率", _ratio(_metric(meta, "sharpe"))),
        ("交易次数（闭合）", str(_metric(meta, "trade_count") or 0)),
        ("基准超额收益", _pct(_metric(meta, "excess_return")) if result.benchmark_curve else "无基准"),
    ]
    t = doc.add_table(rows=len(head_rows), cols=2)
    t.style = "Table Grid"
    for i, (k, v) in enumerate(head_rows):
        t.rows[i].cells[0].text = ""
        t.rows[i].cells[1].text = ""
        _set_font(t.rows[i].cells[0].paragraphs[0].add_run(k), 10, bold=True)
        _set_font(t.rows[i].cells[1].paragraphs[0].add_run(v), 10)
    t.rows[0].cells[0].width = Cm(3.2)
    t.rows[0].cells[1].width = Cm(13.8)

    # 1 策略说明
    _h(doc, "1 策略说明", 1)
    if strat_name == "ma_cross":
        _p(doc, "收盘价短均线高于长均线时目标仓位 1，否则目标仓位 0；信号只使用截至当日收盘的历史。"
                "目标仓位变化时，下一交易日开盘按滑点成交。")
    elif strat_name == "buy_hold":
        _p(doc, "首次获得可执行 K 线后目标仓位为 1 并持有；不主动择时。目标仓位变化时下一交易日开盘成交。")
    else:
        _p(doc, f"策略类 {strat_name}；目标仓位由 on_bar(history) 返回。")
    _p(doc, f"策略参数：{result.strategy_params or '无'}。")
    _p(doc, "时间约定：T 日收盘后计算信号（策略只能看到 <= T 的 K 线），T+1 个交易日开盘执行；"
            "不会使用 T 日收盘后才可获得的信息去假设以 T 日收盘价成交。")

    # 2 参数说明
    _h(doc, "2 参数说明", 1)
    a = result.assumptions
    rows = [
        ["初始资金", _money(a.get("initial_cash"))],
        ["最小交易单位", f"{a.get('lot_size')} 股/手"],
        ["滑点", f"{a.get('slippage_bps')} bp（开盘价不利方向）"],
        ["T+1", "启用（当日买入次日开盘前可卖）"],
        ["涨跌停幅度", "—" if a.get("price_limit_pct") is None else f"{a.get('price_limit_pct') * 100:.1f}%"],
        ["最小价位", str(a.get("price_tick"))],
        ["成交量参与率上限", f"{float(a.get('max_participation', 0)) * 100:.0f}%"],
        ["成交量缺失", "拒单" if a.get("require_volume") else "不限制"],
        ["无风险利率（年化）", _pct(a.get("risk_free_rate"))],
        ["年化交易日", str(a.get("annual_days"))],
        ["基准", str(a.get("benchmark_symbol") or "无")],
    ]
    _table(doc, ["参数", "取值"], rows, widths=[5.0, 11.0])
    _h(doc, "2.1 费用规则（含生效日期）", 2)
    fee_rows = []
    for r in a.get("fee_rules", []):
        fee_rows.append([
            "/".join(r.get("asset_types") or []),
            r.get("effective_from", ""),
            r.get("effective_to") or "至今",
            f"{r.get('commission_bps')}bp（最低 {r.get('min_commission')} 元）",
            f"{r.get('stamp_bps')}bp",
            f"{r.get('transfer_bps')}bp",
        ])
    if fee_rows:
        _table(doc, ["资产", "生效日", "失效日", "佣金", "印花税(卖)", "过户费"], fee_rows,
               widths=[1.8, 2.4, 2.4, 4.2, 2.4, 2.4])
    _p(doc, "费用按成交日查询适用规则；成交价与费用均按规则计算，结果保留 2 位小数。"
            "默认佣金/最低佣金/滑点均为示例假设，可按券商与账户实际配置覆盖。", 9, color=GRAY)

    # 3 数据区间
    _h(doc, "3 数据区间", 1)
    _p(doc, f"数据加载区间：{result.data_start} ~ {result.data_end}，共 {result.n_rows} 根 K 线；"
            f"实际交易区间：{result.start_date} ~ {result.end_date}，共 {result.n_trade_days} 个交易日。")
    _p(doc, "训练/验证/测试集采用严格时间顺序，未来数据不会进入历史信号或成交价格。")

    # 4 数据来源
    _h(doc, "4 数据来源", 1)
    dm = result.data_meta or {}
    source_rows = [
        ["标的", str(dm.get("symbol") or inst.get("code") or "—")],
        ["数据源", "、".join(dm.get("sources") or []) or "未记录"],
        ["复权口径", "、".join(dm.get("adjustments") or []) or "未记录"],
        ["成交量单位", str(dm.get("volume_unit") or "Bar.volume=股")],
        ["成交量缺失", f"{dm.get('volume_missing_rows', 0)} 根"],
        ["数据质量问题", f"跳过 {dm.get('n_invalid', 0)} 条"],
        ["交易日历", "使用外生交易日历" if dm.get("calendar_used") else "仅使用行情日期（无法识别停牌）"],
    ]
    _table(doc, ["项目", "说明"], source_rows, widths=[4.2, 11.8])
    issues = dm.get("issues") or []
    if issues:
        _p(doc, "数据质量记录（前 5 条）：", 9, bold=True)
        for it in issues[:5]:
            _bullet(doc, f"{it.get('date', '')} {it.get('code', '')}：{it.get('message', '')}", 8.5)
    else:
        _p(doc, "数据加载器未记录无效行。")

    # 5 交易次数
    _h(doc, "5 交易次数与成交记录", 1)
    rejected = [o for o in result.orders if o.status == "rejected"]
    _p(doc, f"闭合交易 {len(result.closed_trades)} 笔；成交（fill）{len(result.trades)} 笔；"
            f"订单 {len(result.orders)} 笔，其中拒单 {len(rejected)} 笔。")
    if result.trades:
        rows = []
        for tr in result.trades[:20]:
            rows.append([
                tr.date, "买入" if tr.side == "buy" else "卖出", str(tr.qty),
                _money(tr.price, 3), _money(tr.notional), _money(tr.fees),
                tr.reason or "",
            ])
        _table(doc, ["成交日", "方向", "数量(股)", "价格", "成交额", "费用", "原因"], rows,
               widths=[2.2, 1.2, 1.8, 1.8, 2.4, 1.8, 4.8])
    else:
        _p(doc, "区间内没有成交。")
    if result.closed_trades:
        rows = []
        for ct in result.closed_trades[:20]:
            rows.append([
                str(ct.entry_date or ""), ct.exit_date, str(ct.qty),
                _money(ct.entry_price, 3), _money(ct.exit_price, 3),
                _money(ct.pnl), _pct(ct.pnl_pct),
            ])
        _p(doc, "闭合交易（前 20 笔，含买入费用成本）：", 9, bold=True)
        _table(doc, ["开仓日", "平仓日", "数量", "成本价", "卖出价", "盈亏", "盈亏率"], rows,
               widths=[2.2, 2.2, 1.5, 2.2, 2.2, 2.4, 2.0])

    # 6 收益曲线
    _h(doc, "6 收益曲线", 1)
    chart_ok = False
    if len(result.equity_curve) >= 2:
        series = [("策略", [p["date"] for p in result.equity_curve],
                   [100.0 * p["equity"] / initial for p in result.equity_curve], (31, 56, 100))]
        if result.benchmark_curve:
            series.append(("基准", [p["date"] for p in result.benchmark_curve],
                           [100.0 * p["equity"] / initial for p in result.benchmark_curve], (196, 120, 120)))
        p = chart_dir / "equity_curve.png"
        charts.line_chart(
            p, series, title="净值走势（初始=100）", y_fmt="{:.1f}",
            subtitle=f"{name} · {strat_label}", dash=("基准",) if result.benchmark_curve else (),
        )
        _add_img(doc, p, width_cm=15.5)
        chart_ok = True
    else:
        _p(doc, "有效净值点不足 2 个，未绘制收益曲线。")
    if not chart_ok:
        _p(doc, "无收益曲线图。")

    # 7 回撤曲线
    _h(doc, "7 回撤曲线", 1)
    if len(result.drawdown_curve) >= 2:
        p = chart_dir / "drawdown_curve.png"
        charts.line_chart(
            p, [("回撤", [x["date"] for x in result.drawdown_curve],
                 [100.0 * x["drawdown"] for x in result.drawdown_curve], (120, 70, 70))],
            title="回撤曲线（%）", y_fmt="{:.1f}%", subtitle=f"最大回撤 {_pct(-_metric(meta, 'max_drawdown') if _metric(meta, 'max_drawdown') is not None else None)}",
            legend=False,
        )
        _add_img(doc, p, width_cm=15.5)
    else:
        _p(doc, "有效回撤点不足 2 个，未绘制回撤曲线。")

    # 8 绩效指标
    _h(doc, "8 绩效指标", 1)
    rows = [
        ["总收益率", _pct(_metric(meta, "total_return")), "期末净值/期初净值 - 1"],
        ["年化收益率", _pct(_metric(meta, "annualized_return")), "按 252 个交易日复利年化"],
        ["年化波动率", _pct(_metric(meta, "annualized_volatility")), "日收益样本标准差 × √252"],
        ["最大回撤", _pct(-_metric(meta, "max_drawdown") if _metric(meta, "max_drawdown") is not None else None), "运行峰值至谷底的最大跌幅"],
        ["夏普比率", _ratio(_metric(meta, "sharpe")), "超额日收益均值/样本标准差 × √252"],
        ["胜率", _pct(_metric(meta, "win_rate")), "盈利闭合交易/闭合交易"],
        ["平均盈利", _money(_metric(meta, "average_win")), "盈利闭合交易的盈亏均值"],
        ["平均亏损", _money(_metric(meta, "average_loss")), "亏损闭合交易的盈亏均值（负值）"],
        ["盈亏比", _ratio(_metric(meta, "profit_loss_ratio")), "平均盈利/平均亏损绝对值"],
        ["交易次数", str(_metric(meta, "trade_count") or 0), "闭合交易数"],
        ["换手率", _ratio(_metric(meta, "turnover")), "区间成交额合计/平均净值"],
        ["平均仓位", _pct(_metric(meta, "average_exposure")), "持仓市值/净值的时间均值"],
        ["基准超额收益", _pct(_metric(meta, "excess_return")) if result.benchmark_curve else "无基准", "策略总收益 - 基准总收益"],
        ["卡玛比率", _ratio(_metric(meta, "calmar")), "年化收益/最大回撤绝对值"],
        ["无风险利率/年化交易日", f"{_pct(_metric(meta, 'risk_free_rate'))} / {_metric(meta, 'annual_days')}", "全报告统一口径"],
    ]
    _table(doc, ["指标", "数值", "口径"], rows, widths=[3.6, 3.2, 9.2])
    _p(doc, "收益率为日简单收益率；交易成本计入净值；基准比较采用同一日期的收盘价对齐。", 9, color=GRAY)

    # 9 基准对比
    _h(doc, "9 基准对比", 1)
    if result.benchmark_curve and bench:
        rows = [
            ["总收益率", _pct(_metric(meta, "total_return")), _pct(_metric(bench, "total_return")),
             _pct(_metric(meta, "excess_return"))],
            ["最大回撤", _pct(-_metric(meta, "max_drawdown") if _metric(meta, "max_drawdown") is not None else None),
             _pct(-_metric(bench, "max_drawdown") if _metric(bench, "max_drawdown") is not None else None), "—"],
            ["年化波动率", _pct(_metric(meta, "annualized_volatility")),
             _pct(_metric(bench, "annualized_volatility")), "—"],
            ["夏普比率", _ratio(_metric(meta, "sharpe")), _ratio(_metric(bench, "sharpe")), "—"],
        ]
        _table(doc, ["指标", "策略", f"基准({a.get('benchmark_symbol') or '基准'})", "超额"], rows,
               widths=[3.8, 4.0, 4.2, 4.0])
        _p(doc, "基准收益基于同一区间收盘价序列；若基准起始日晚于策略起始日，则基准比较不可用。")
    else:
        _p(doc, "未提供可用基准数据，本报告不做基准对比。")

    # 10 风险分析
    _h(doc, "10 风险分析", 1)
    reason_counts = Counter(o.reject_reason for o in rejected if o.reject_reason)
    risk_rows = [
        ["最大回撤", _pct(-_metric(meta, "max_drawdown") if _metric(meta, "max_drawdown") is not None else None)],
        ["回撤峰值/谷底日", f"{_metric(meta, 'peak_date') or '—'} / {_metric(meta, 'trough_date') or '—'}"],
        ["年化波动率", _pct(_metric(meta, "annualized_volatility"))],
        ["平均仓位", _pct(_metric(meta, "average_exposure"))],
        ["换手率", _ratio(_metric(meta, "turnover"))],
        ["期末现金", _money(result.equity_curve[-1].get("cash") if result.equity_curve else None)],
        ["期末持仓", str(result.positions[0]["qty"]) if result.positions else "0"],
        ["拒单", str(len(rejected))],
    ]
    _table(doc, ["风险项", "数值"], risk_rows, widths=[5.0, 11.0])
    if reason_counts:
        _p(doc, "拒单原因：" + "；".join(f"{k} {v} 笔" for k, v in reason_counts.most_common()), 9)
    _p(doc, "本策略为单标的、只做多；主要风险包括市场系统性下跌、趋势失效、流动性不足、"
            "涨跌停/停牌无法成交以及固定滑点假设偏差。")

    # 11 样本外表现
    _h(doc, "11 样本外表现", 1)
    _validation_section(doc, validation)

    # 12 回测局限性
    _h(doc, "12 回测局限性", 1)
    for line in result.limitations:
        _bullet(doc, line, 9.5)
    _bullet(doc, "回测结果依赖历史数据与模型假设，不能保证未来重现；不构成投资建议。", 9.5)

    # 13 复现
    _h(doc, "13 复现与配置", 1)
    _p(doc, "引擎默认使用阶段2数据层（SQLite，前复权）读取 K 线；价格和成交量均来自同一数据记录。"
            "费用、滑点、初始资金、整手、参与率、T+1、涨跌停等假设均在参数表中列明。")
    if command:
        _p(doc, f"复现命令：{command}", 8.5)
    _p(doc, "免责声明：回测收益不是未来收益保证；未进行统计校准前，不输出未来收益成功概率。", 9, bold=True)

    doc.save(str(out_path))
    if tmp is not None:
        tmp.cleanup()
    return str(out_path)


__all__ = ["build_backtest_docx"]
