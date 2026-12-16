#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stock-Analysis 2.0 · 阶段4 历史回测引擎。"""
from .costs import (
    CostModel, DEFAULT_FEE_RULES, DEFAULT_FEE_SCHEDULE, FeeBreakdown,
    FeeRule, FeeSchedule, load_fee_schedule,
)
from .execution import ExecutionModel, Instrument, Order, Trade, price_limits
from .portfolio import ClosedTrade, Portfolio, Position
from .strategy import (
    BuyAndHoldStrategy, MovingAverageCrossStrategy, Strategy, strategy_from_name,
)
from .engine import (
    BacktestConfig, BacktestEngine, BacktestResult, Bar, bars_from_rows,
    load_bars, prepare_bars, run, run_backtest,
)
from .metrics import (
    METRIC_KEYS, compute_metrics, drawdown_series, max_drawdown_summary,
)
from .validation import (
    evaluate_time_series, evaluate_walk_forward, select_parameters,
    time_series_split, walk_forward_splits,
)
from .report import build_backtest_docx

__all__ = [
    "CostModel", "FeeRule", "FeeSchedule", "FeeBreakdown",
    "DEFAULT_FEE_RULES", "DEFAULT_FEE_SCHEDULE", "load_fee_schedule",
    "Instrument", "Order", "Trade", "ExecutionModel", "price_limits",
    "Portfolio", "Position", "ClosedTrade",
    "Strategy", "BuyAndHoldStrategy", "MovingAverageCrossStrategy",
    "strategy_from_name",
    "Bar", "BacktestConfig", "BacktestResult", "BacktestEngine",
    "prepare_bars", "bars_from_rows", "load_bars", "run_backtest", "run",
    "compute_metrics", "drawdown_series", "max_drawdown_summary", "METRIC_KEYS",
    "time_series_split", "walk_forward_splits", "select_parameters",
    "evaluate_time_series", "evaluate_walk_forward",
    "build_backtest_docx",
]
