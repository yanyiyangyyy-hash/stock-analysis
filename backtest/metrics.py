#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 绩效指标。

统一口径：
- 收益率：日简单收益率；年化交易日 252（可配）；无风险利率默认为 0（年化）。
- 夏普：超额日收益均值 / 超额日收益样本标准差 × sqrt(252)。
- 最大回撤：基于逐日净值运行峰值，输出负数比例；另提供绝对值/百分比。
- 胜率、平均盈亏、盈亏比基于「闭合交易」；交易次数 = 闭合交易数。
- 换手率：区间成交额合计 / 平均净值。
"""
import math
from statistics import mean, stdev


METRIC_KEYS = (
    "start_date", "end_date", "n_periods", "initial_cash", "final_equity",
    "total_return", "annualized_return", "annualized_volatility", "sharpe",
    "max_drawdown", "max_drawdown_abs", "max_drawdown_pct", "peak_date",
    "trough_date", "calmar", "trade_count", "fill_count", "win_rate",
    "average_win", "average_loss", "average_loss_abs", "profit_loss_ratio",
    "turnover", "average_exposure", "benchmark_return", "excess_return",
    "risk_free_rate", "annual_days",
)


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _empty_metrics(risk_free_rate=0.0, annual_days=252):
    d = {k: None for k in METRIC_KEYS}
    d.update({
        "risk_free_rate": float(risk_free_rate),
        "annual_days": int(annual_days),
        "trade_count": 0,
        "fill_count": 0,
        "n_periods": 0,
    })
    return d


def drawdown_series(equity_curve, initial_cash=None):
    """逐点回撤序列，回撤为比例（例如 -0.12 表示 -12%）。"""
    out = []
    peak = float(initial_cash) if initial_cash is not None else None
    for point in equity_curve or []:
        val = float(_get(point, "equity"))
        if peak is None or val > peak:
            peak = val
        dd = (val / peak - 1.0) if peak and peak > 0 else 0.0
        out.append({
            "date": _get(point, "date"),
            "equity": val,
            "peak": peak,
            "drawdown": dd,
        })
    return out


def max_drawdown_summary(equity_curve, initial_cash=None):
    """返回 max_drawdown(负比例) 及峰/谷日期。"""
    empty = {
        "max_drawdown": None, "max_drawdown_abs": None, "max_drawdown_pct": None,
        "peak_date": None, "trough_date": None,
    }
    series = drawdown_series(equity_curve, initial_cash)
    if not series:
        return empty
    worst_idx = min(range(len(series)), key=lambda i: series[i]["drawdown"])
    worst = series[worst_idx]
    dd = float(worst["drawdown"])
    if dd > 0:
        dd = 0.0
    peak_date = None
    # 找到该回撤对应的最近峰值日期
    for i in range(worst_idx, -1, -1):
        if abs(series[i]["equity"] - worst["peak"]) < 1e-9:
            peak_date = series[i]["date"]
            break
    return {
        "max_drawdown": dd,
        "max_drawdown_abs": abs(dd),
        "max_drawdown_pct": abs(dd) * 100.0,
        "peak_date": peak_date,
        "trough_date": worst["date"],
    }


def _notional(fill):
    n = _get(fill, "notional")
    if n is not None:
        return float(n)
    qty = _get(fill, "qty", 0) or 0
    price = _get(fill, "price", 0) or 0
    return float(qty) * float(price)


def compute_metrics(equity_curve, closed_trades=None, fills=None, initial_cash=None,
                    benchmark_curve=None, risk_free_rate=0.0, annual_days=252):
    """计算统一绩效指标；空曲线返回全 None 的结构而不是崩溃。"""
    annual_days = int(annual_days)
    if annual_days <= 0:
        raise ValueError("annual_days 必须为正")
    risk_free_rate = float(risk_free_rate)
    closed_trades = list(closed_trades or [])
    fills = list(fills or [])
    equity_curve = list(equity_curve or [])
    if not equity_curve:
        return _empty_metrics(risk_free_rate, annual_days)

    values = [float(_get(p, "equity")) for p in equity_curve]
    start_equity = float(initial_cash) if initial_cash is not None else values[0]
    final_equity = values[-1]
    periods = max(len(values) - 1, 0)
    total_return = (final_equity / start_equity - 1.0) if start_equity > 0 else None

    if total_return is None:
        annualized_return = None
    elif periods <= 0:
        annualized_return = None
    elif 1.0 + total_return <= 0:
        annualized_return = -1.0
    else:
        annualized_return = (1.0 + total_return) ** (annual_days / periods) - 1.0

    daily = []
    for i in range(1, len(values)):
        prev = values[i - 1]
        if prev > 0:
            daily.append(values[i] / prev - 1.0)
    annualized_volatility = None
    sharpe = None
    if len(daily) >= 2:
        sd = stdev(daily)
        annualized_volatility = sd * math.sqrt(annual_days)
        rf_daily = (1.0 + risk_free_rate) ** (1.0 / annual_days) - 1.0 \
            if risk_free_rate > -1 else 0.0
        excess = [r - rf_daily for r in daily]
        if sd > 0:
            sharpe = (mean(excess) / sd) * math.sqrt(annual_days)
        elif len(excess) >= 2 and stdev(excess) == 0:
            sharpe = None

    dd = max_drawdown_summary(equity_curve, initial_cash=initial_cash)
    calmar = None
    if annualized_return is not None and dd["max_drawdown_abs"]:
        calmar = annualized_return / dd["max_drawdown_abs"]

    # 交易
    trade_count = len(closed_trades)
    pnls = []
    for t in closed_trades:
        pnl = _get(t, "pnl")
        if pnl is not None:
            pnls.append(float(pnl))
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    win_rate = (len(wins) / trade_count) if trade_count else None
    average_win = mean(wins) if wins else None
    average_loss = mean(losses) if losses else None
    average_loss_abs = abs(average_loss) if average_loss is not None else None
    profit_loss_ratio = None
    if average_win is not None and average_loss_abs:
        profit_loss_ratio = average_win / average_loss_abs

    fill_count = len(fills)
    avg_equity = mean(values) if values else 0.0
    turnover = None
    if avg_equity > 0:
        turnover = sum(_notional(f) for f in fills) / avg_equity

    exposure_vals = []
    for p in equity_curve:
        pv = _get(p, "position_value")
        eq = _get(p, "equity")
        if pv is not None and eq not in (None, 0):
            exposure_vals.append(float(pv) / float(eq))
    average_exposure = mean(exposure_vals) if exposure_vals else None

    benchmark_return = None
    excess_return = None
    if benchmark_curve:
        bvals = [float(_get(p, "equity")) for p in benchmark_curve]
        if bvals and bvals[0] > 0:
            benchmark_return = bvals[-1] / bvals[0] - 1.0
            if total_return is not None:
                excess_return = total_return - benchmark_return

    return {
        "start_date": _get(equity_curve[0], "date"),
        "end_date": _get(equity_curve[-1], "date"),
        "n_periods": periods,
        "initial_cash": start_equity,
        "final_equity": final_equity,
        "total_return": total_return,
        "annualized_return": annualized_return,
        "annualized_volatility": annualized_volatility,
        "sharpe": sharpe,
        "max_drawdown": dd["max_drawdown"],
        "max_drawdown_abs": dd["max_drawdown_abs"],
        "max_drawdown_pct": dd["max_drawdown_pct"],
        "peak_date": dd["peak_date"],
        "trough_date": dd["trough_date"],
        "calmar": calmar,
        "trade_count": trade_count,
        "fill_count": fill_count,
        "win_rate": win_rate,
        "average_win": average_win,
        "average_loss": average_loss,
        "average_loss_abs": average_loss_abs,
        "profit_loss_ratio": profit_loss_ratio,
        "turnover": turnover,
        "average_exposure": average_exposure,
        "benchmark_return": benchmark_return,
        "excess_return": excess_return,
        "risk_free_rate": risk_free_rate,
        "annual_days": annual_days,
    }


__all__ = [
    "METRIC_KEYS", "drawdown_series", "max_drawdown_summary", "compute_metrics",
]
