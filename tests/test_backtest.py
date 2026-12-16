# -*- coding: utf-8 -*-
"""阶段4 / 回测引擎离线测试（不联网）。

运行：python3 tests/test_backtest.py
覆盖：费用生效日期、A股约束、T+1、涨跌停、停牌、整手/资金/成交量、指标口径、
无前视执行时点、数据质量过滤、样本外/ Walk-forward、报告冒烟。
"""
import json
import math
import sqlite3
import statistics
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

from backtest import (  # noqa: E402
    BacktestConfig, Bar, BuyAndHoldStrategy, CostModel, ExecutionModel,
    FeeRule, FeeSchedule, Instrument, MovingAverageCrossStrategy, Order,
    Portfolio, Strategy, build_backtest_docx, compute_metrics, drawdown_series,
    evaluate_time_series, evaluate_walk_forward, load_bars,
    max_drawdown_summary, prepare_bars, price_limits, run_backtest,
    select_parameters, strategy_from_name, time_series_split, walk_forward_splits,
)
from data import database, repository  # noqa: E402


def _dates(n, start=date(2024, 1, 2)):
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


def _bar(d="2024-01-02", o=10.0, h=None, l=None, c=None, vol=1_000_000.0,
         limit_up=None, limit_down=None):
    h = max(o, c if c is not None else o) * 1.01 if h is None else h
    l = min(o, c if c is not None else o) * 0.99 if l is None else l
    c = o if c is None else c
    return Bar(date=d, open=o, high=h, low=l, close=c, volume=vol,
               limit_up=limit_up, limit_down=limit_down)


def _bars(closes, opens=None, highs=None, lows=None, volumes=None):
    n = len(closes)
    opens = opens or list(closes)
    highs = highs or [max(o, c) * 1.02 for o, c in zip(opens, closes)]
    lows = lows or [min(o, c) * 0.98 for o, c in zip(opens, closes)]
    volumes = volumes or [1_000_000.0] * n
    ds = _dates(n)
    return [Bar(d, float(o), float(h), float(l), float(c), float(v))
            for d, o, h, l, c, v in zip(ds, opens, highs, lows, closes, volumes)]


def _stock():
    return Instrument("stock", "600000", "测试股")


def _ex(require_volume=True, slippage_bps=0.0, max_participation=0.1):
    return ExecutionModel(CostModel(FeeSchedule(), slippage_bps=slippage_bps),
                          lot_size=100, max_participation=max_participation,
                          require_volume=require_volume)


class _JumpStrategy(Strategy):
    name = "jump"
    params = {}

    def __init__(self):
        self.seen = []

    def on_bar(self, history):
        self.seen.append((history[-1].date, len(history)))
        return 1.0 if history[-1].close >= 12 else 0.0


# ---------- 费用 ----------

def test_fee_schedule_effective_dates_and_etf():
    s = FeeSchedule()
    # 2023-08-28 印花税减半：卖出 10 万 -> 佣金 25 + 印花税 50 + 过户费 1
    f = s.fees_for("sell", "stock", "2023-08-28", 100000)
    assert (f.commission, f.stamp_duty, f.transfer_fee, f.total) == (25.0, 50.0, 1.0, 76.0)
    # 2023-08-27 仍为千1
    f = s.fees_for("sell", "stock", "2023-08-27", 100000)
    assert (f.stamp_duty, f.total) == (100.0, 126.0)
    # 2022-04-29 过户费由万0.2 降至万0.1
    f = s.fees_for("sell", "stock", "2022-04-28", 100000)
    assert (f.transfer_fee, f.stamp_duty, f.total) == (2.0, 100.0, 127.0)
    f = s.fees_for("sell", "stock", "2022-04-29", 100000)
    assert f.transfer_fee == 1.0
    # ETF：无印花税、无过户费
    f = s.fees_for("sell", "etf", "2024-01-02", 100000)
    assert (f.commission, f.stamp_duty, f.transfer_fee, f.total) == (25.0, 0.0, 0.0, 25.0)
    # 零成交额不收费，但保留规则
    z = s.fees_for("buy", "stock", "2024-01-02", 0)
    assert z.total == 0.0 and z.rule is not None
    # 2015 年以前默认规则无覆盖，必须显式配置
    try:
        s.fees_for("buy", "stock", "2014-12-31", 10000)
        assert False, "应拒绝无规则的日期"
    except ValueError:
        pass


def test_fee_minimum_and_custom_rules():
    s = FeeSchedule()
    f = s.fees_for("buy", "stock", "2024-01-02", 1000)
    assert f.commission == 5.0 and f.transfer_fee == 0.01 and f.total == 5.01
    f = s.fees_for("buy", "etf", "2024-01-02", 1000)
    assert f.total == 5.0
    custom = FeeSchedule([FeeRule(("stock",), "2020-01-01", commission_bps=10,
                                  min_commission=0.0, stamp_bps=5.0)])
    assert custom.rules[0].asset_types == ("stock",)
    f = custom.fees_for("sell", "stock", "2021-01-01", 10000)
    assert f.commission == 10.0 and f.stamp_duty == 5.0 and f.total == 15.0
    assert custom.rule_for("stock", "2021-01-01").effective_from == "2020-01-01"


# ---------- 交易规则 ----------

def test_instrument_limit_and_tick_rules():
    assert Instrument("stock", "600000").effective_limit_pct == 0.10
    assert Instrument("stock", "300001").effective_limit_pct == 0.20
    assert Instrument("stock", "688001").effective_limit_pct == 0.20
    assert Instrument("stock", "830001").effective_limit_pct == 0.30
    assert Instrument("stock", "600000", "ST测试").effective_limit_pct == 0.05
    assert Instrument("stock", "300001", "ST测试").effective_limit_pct == 0.20
    assert Instrument("stock", "688001", "ST测试").effective_limit_pct == 0.20
    assert Instrument("stock", "600000").effective_tick == 0.01
    assert Instrument("etf", "510300").effective_tick == 0.001
    assert Instrument("etf", "510300").effective_limit_pct == 0.10
    assert Instrument("idx", "sh000300").effective_limit_pct is None
    assert Instrument("stock", "600000", limit_pct=0.2).effective_limit_pct == 0.2
    assert price_limits(Instrument("stock", "600000"), 10.0) == (11.0, 9.0)
    assert price_limits(Instrument("stock", "600000"), 9.99) == (10.99, 8.99)
    assert price_limits(Instrument("idx", "sh000300"), 3000.0) == (None, None)


def test_execution_t_plus_1():
    p = Portfolio(100000)
    ex = _ex(require_volume=True)
    inst = _stock()
    day1 = _bar("2024-01-02", 10.0, 10.5, 9.5, 10.0)
    buy = Order(1, "stock:600000", "2024-01-01", "buy", 1000)
    t = ex.execute(buy, day1, 10.0, p, inst)
    assert t is not None and t.qty == 1000
    pos = p.position("stock:600000")
    assert pos.available == 0 and pos.frozen == 1000
    # 当日想卖：T+1 可卖不足
    sell_same = Order(2, "stock:600000", "2024-01-02", "sell", 1000)
    t2 = ex.execute(sell_same, day1, 10.0, p, inst)
    assert t2 is None and sell_same.status == "rejected"
    assert sell_same.reject_reason == "t_plus_1"
    p.settle_t1()
    sell_next = Order(3, "stock:600000", "2024-01-02", "sell", 1000)
    t3 = ex.execute(sell_next, _bar("2024-01-03", 10.0, 10.5, 9.5, 10.0),
                    10.0, p, inst)
    assert t3 is not None and p.position("stock:600000") is None


def test_execution_limit_up_down_and_override():
    inst = _stock()
    p = Portfolio(100000)
    ex = _ex(require_volume=True)
    one_up = _bar("2024-01-03", 11.0, 11.0, 11.0, 11.0)
    o = Order(1, "stock:600000", "2024-01-02", "buy", 1000)
    assert ex.execute(o, one_up, 10.0, p, inst) is None
    assert o.reject_reason == "limit_up"
    # 显式 bar.limit_up 覆盖（例如新股/特殊规则）
    bar = Bar("2024-01-03", 11.0, 12.0, 11.0, 11.0, 1_000_000.0, limit_up=12.0)
    o2 = Order(2, "stock:600000", "2024-01-02", "buy", 1000)
    assert ex.execute(o2, bar, 10.0, p, inst) is not None
    # 一字跌停卖不出
    p2 = Portfolio(20000)
    p2.apply_buy("stock:600000", 1000, 10.0, 0.0, "2024-01-01")
    p2.settle_t1()
    one_down = _bar("2024-01-04", 9.0, 9.0, 9.0, 9.0)
    sell = Order(3, "stock:600000", "2024-01-03", "sell", 1000)
    assert ex.execute(sell, one_down, 10.0, p2, inst) is None
    assert sell.reject_reason == "limit_down"


def test_execution_volume_lot_cash_and_partial():
    inst = _stock()
    ex = _ex(require_volume=True)
    # 非整手
    o = Order(1, "stock:600000", "2024-01-01", "buy", 150)
    assert ex.execute(o, _bar(), 10.0, Portfolio(100000), inst) is None
    assert o.reject_reason == "invalid_qty"
    # 成交量缺失默认拒单
    o = Order(2, "stock:600000", "2024-01-01", "buy", 100)
    assert ex.execute(o, _bar(vol=None), 10.0, Portfolio(100000), inst) is None
    assert o.reject_reason == "missing_volume"
    # 成交量为 0 视为停牌
    o = Order(3, "stock:600000", "2024-01-01", "buy", 100)
    assert ex.execute(o, _bar(vol=0.0), 10.0, Portfolio(100000), inst) is None
    assert o.reject_reason == "suspended"
    # 成交量参与率：1000 股上限 → 2000 股订单部分成交 1000
    o = Order(4, "stock:600000", "2024-01-01", "buy", 2000)
    t = ex.execute(o, _bar(vol=10000.0), 10.0, Portfolio(100000), inst)
    assert t is not None and t.qty == 1000 and o.partial
    # 资金不足时自动减到可负担整手
    p = Portfolio(10000)
    o = Order(5, "stock:600000", "2024-01-01", "buy", 1000)
    t = ex.execute(o, _bar(vol=1_000_000.0), 10.0, p, inst)
    assert t is not None and t.qty == 900 and o.partial
    # 连一手都不够
    o = Order(6, "stock:600000", "2024-01-01", "buy", 100)
    assert ex.execute(o, _bar(), 10.0, Portfolio(500), inst) is None
    assert o.reject_reason == "insufficient_cash"
    # 不要求成交量时，缺失成交量可成交（但会在报告中标明限制）
    ex2 = _ex(require_volume=False)
    o = Order(7, "stock:600000", "2024-01-01", "buy", 100)
    assert ex2.execute(o, _bar(vol=None), 10.0, Portfolio(100000), inst) is not None


def test_slippage_and_tick_rounding():
    cm = CostModel(FeeSchedule(), slippage_bps=50)
    assert abs(cm.slipped_price("buy", 10.0) - 10.05) < 1e-12
    assert abs(cm.slipped_price("sell", 10.0) - 9.95) < 1e-12
    assert abs(cm.slipped_price("buy", 10.0, high=10.02) - 10.02) < 1e-12
    assert abs(cm.slipped_price("sell", 10.0, low=9.97) - 9.97) < 1e-12
    inst = _stock()
    p = Portfolio(100000)
    o = Order(1, "stock:600000", "2024-01-01", "buy", 100)
    t = _ex(require_volume=True, slippage_bps=5).execute(
        o, _bar("2024-01-02", 10.0, 10.2, 9.8, 10.0), 10.0, p, inst)
    assert t is not None and abs(t.price - 10.01) < 1e-9  # 10.005 向不利方向进到分
    etf = Instrument("etf", "510300", "沪深300ETF")
    p2 = Portfolio(100000)
    o2 = Order(2, "etf:510300", "2024-01-01", "buy", 100)
    t2 = _ex(require_volume=True, slippage_bps=5).execute(
        o2, _bar("2024-01-02", 4.07, 4.2, 4.0, 4.1), 4.07, p2, etf)
    assert t2 is not None and abs(t2.price - 4.073) < 1e-9  # ETF 最小价位 0.001


# ---------- 指标 ----------

def test_drawdown_and_max_drawdown_hand():
    curve = [
        {"date": "d1", "equity": 100.0},
        {"date": "d2", "equity": 120.0},
        {"date": "d3", "equity": 90.0},
        {"date": "d4", "equity": 110.0},
        {"date": "d5", "equity": 95.0},
        {"date": "d6", "equity": 130.0},
    ]
    ds = drawdown_series(curve, initial_cash=100.0)
    assert [round(x["drawdown"], 6) for x in ds] == [0.0, 0.0, -0.25, round(110 / 120 - 1, 6), round(95 / 120 - 1, 6), 0.0]
    dd = max_drawdown_summary(curve, initial_cash=100.0)
    assert dd["max_drawdown"] == -0.25
    assert dd["max_drawdown_abs"] == 0.25
    assert dd["max_drawdown_pct"] == 25.0
    assert dd["peak_date"] == "d2" and dd["trough_date"] == "d3"
    assert max_drawdown_summary([], 100.0)["max_drawdown"] is None
    # 起始资金高于首日净值：峰值来自期初，没有对应的行情日
    dd2 = max_drawdown_summary([{"date": "x", "equity": 90.0}], initial_cash=100.0)
    assert abs(dd2["max_drawdown"] - (-0.1)) < 1e-12 and dd2["peak_date"] is None


def test_metrics_formulas():
    curve = [
        {"date": "2024-01-01", "equity": 100.0, "position_value": 0.0},
        {"date": "2024-01-02", "equity": 110.0, "position_value": 100.0},
        {"date": "2024-01-03", "equity": 99.0, "position_value": 90.0},
        {"date": "2024-01-04", "equity": 104.5, "position_value": 95.0},
    ]
    trades = [{"pnl": 10.0}, {"pnl": -5.0}, {"pnl": 20.0}]
    fills = [{"notional": 1000.0}, {"notional": 500.0}]
    bench = [{"equity": 100.0}, {"equity": 105.0}]
    m = compute_metrics(curve, closed_trades=trades, fills=fills,
                        initial_cash=100.0, benchmark_curve=bench)
    daily = [0.10, 99.0 / 110.0 - 1.0, 104.5 / 99.0 - 1.0]
    sd = statistics.stdev(daily)
    assert m["start_date"] == "2024-01-01" and m["end_date"] == "2024-01-04"
    assert m["n_periods"] == 3
    assert abs(m["total_return"] - 0.045) < 1e-12
    assert abs(m["annualized_return"] - (1.045 ** (252 / 3) - 1)) < 1e-12
    assert abs(m["annualized_volatility"] - sd * math.sqrt(252)) < 1e-12
    assert abs(m["sharpe"] - (statistics.mean(daily) / sd) * math.sqrt(252)) < 1e-12
    assert abs(m["max_drawdown"] - (-0.1)) < 1e-12
    assert m["peak_date"] == "2024-01-02" and m["trough_date"] == "2024-01-03"
    assert m["trade_count"] == 3 and m["fill_count"] == 2
    assert abs(m["win_rate"] - 2 / 3) < 1e-12
    assert abs(m["average_win"] - 15.0) < 1e-12
    assert abs(m["average_loss"] - (-5.0)) < 1e-12
    assert abs(m["profit_loss_ratio"] - 3.0) < 1e-12
    avg_eq = (100 + 110 + 99 + 104.5) / 4
    assert abs(m["turnover"] - 1500.0 / avg_eq) < 1e-12
    assert abs(m["average_exposure"] - (0 + 100 / 110 + 90 / 99 + 95 / 104.5) / 4) < 1e-12
    assert abs(m["benchmark_return"] - 0.05) < 1e-12
    assert abs(m["excess_return"] - (-0.005)) < 1e-12
    assert abs(m["calmar"] - m["annualized_return"] / 0.1) < 1e-9
    # 无风险利率口径：日化超额收益
    m2 = compute_metrics(curve, risk_free_rate=0.02)
    rf_daily = (1.02 ** (1.0 / 252)) - 1.0
    assert abs(m2["sharpe"] - (statistics.mean([r - rf_daily for r in daily]) / sd) * math.sqrt(252)) < 1e-12
    # 空曲线不崩溃
    empty = compute_metrics([])
    assert empty["total_return"] is None and empty["trade_count"] == 0 and empty["n_periods"] == 0
    one = compute_metrics([{"date": "x", "equity": 100.0}], initial_cash=100.0)
    assert one["total_return"] == 0.0 and one["annualized_return"] is None
    assert one["sharpe"] is None and one["max_drawdown"] == 0.0


# ---------- 引擎 ----------

def test_engine_executes_signal_at_next_open_no_lookahead():
    bars = _bars([10.0, 10.0, 12.0, 12.0], opens=[10.0, 10.0, 12.0, 12.5])
    strat = _JumpStrategy()
    r = run_backtest(bars, strat, instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0))
    assert r.orders and r.orders[0].decision_date == "2024-01-04"
    assert r.trades and r.trades[0].date == "2024-01-05"
    assert abs(r.trades[0].price - 12.5) < 1e-12
    # 策略只看到截至调用时的历史
    dates = [d for d, _ in strat.seen]
    assert dates == sorted(dates) and max(dates) == "2024-01-05"
    assert json.dumps(r.to_dict(), ensure_ascii=False)  # 可序列化（供CLI/档案）
    # 当日产生信号不能当日成交
    assert r.orders[0].decision_date < r.trades[0].date


def test_engine_buy_hold_t1_and_fee_accounting():
    bars = _bars([10.0, 10.2, 10.3, 10.4])
    r = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0))
    assert r.start_date == "2024-01-02" and r.end_date == "2024-01-05"
    assert len(r.orders) == 1
    assert r.orders[0].decision_date == "2024-01-02"
    assert r.trades[0].date == "2024-01-03"
    assert r.trades[0].fees > 0 and r.metrics["fill_count"] == 1
    # 当日买入的股份在引擎中不会当日卖出（这里只买一次，验证账本冻结）
    assert r.positions and r.positions[0]["available"] == r.positions[0]["qty"]
    assert abs(r.metrics["final_equity"] - (r.equity_curve[-1]["cash"] + r.positions[0]["market_value"])) < 1e-6


def test_engine_limit_up_reject_and_retry():
    bars = [
        _bar("2024-01-02", 10.0, 10.2, 9.9, 10.0),
        _bar("2024-01-03", 11.0, 11.0, 11.0, 11.0),       # 一字涨停
        _bar("2024-01-04", 10.5, 10.9, 10.4, 10.6),
        _bar("2024-01-05", 10.7, 10.9, 10.6, 10.8),
    ]
    r = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0))
    assert r.orders[0].status == "rejected" and r.orders[0].reject_reason == "limit_up"
    assert r.orders[1].decision_date == "2024-01-03"
    assert r.trades and r.trades[0].date == "2024-01-04"


def test_engine_suspension_calendar_retry():
    bars = [
        _bar("2024-01-02", 10.0, 10.2, 9.9, 10.0),
        _bar("2024-01-05", 10.2, 10.4, 10.0, 10.3),
        _bar("2024-01-08", 10.4, 10.6, 10.2, 10.5),
    ]
    calendar = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
    r = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0),
                     calendar=calendar)
    assert r.orders[0].status == "rejected" and r.orders[0].reject_reason == "suspended"
    assert r.orders[1].status == "filled" and r.trades[0].date == "2024-01-08"
    assert r.n_trade_days == 5 and r.data_meta["calendar_used"] is True


def test_engine_partial_fill_and_liquidity():
    vols = [1_000_000.0, 10_000.0, 10_000.0, 1_000_000.0, 1_000_000.0]
    bars = _bars([10.0] * 5, volumes=vols)
    r = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0,
                                           max_participation=0.1))
    assert r.orders[0].partial is True
    assert r.trades[0].qty == 1000 and r.trades[0].date == "2024-01-03"
    assert len(r.orders) >= 2
    assert all(t.qty % 100 == 0 for t in r.trades)


def test_engine_benchmark_alignment_and_excess():
    bars = _bars([10.0, 10.2, 10.1, 10.5])
    benchmark = _bars([100.0, 101.0, 100.5, 102.0])
    r = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0),
                     benchmark_bars=benchmark, benchmark_symbol="idx:sh000300")
    assert r.benchmark_curve and len(r.benchmark_curve) == len(r.equity_curve)
    assert abs(r.benchmark_metrics["total_return"] - 0.02) < 1e-12
    assert abs(r.metrics["benchmark_return"] - 0.02) < 1e-12
    assert abs(r.metrics["excess_return"] - (r.metrics["total_return"] - 0.02)) < 1e-12
    # 基准起点晚于策略起点：不能伪造基准比较
    late = [b for b in benchmark if b.date > "2024-01-03"]
    r2 = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                      config=BacktestConfig(initial_cash=100000, slippage_bps=0),
                      benchmark_bars=late)
    assert r2.benchmark_curve is None and r2.metrics["excess_return"] is None


def test_engine_trade_start_warmup_and_strategy_errors():
    bars = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5])
    r = run_backtest(bars, BuyAndHoldStrategy(), instrument=_stock(),
                     config=BacktestConfig(initial_cash=100000, slippage_bps=0),
                     trade_start="2024-01-05", trade_end="2024-01-07")
    assert r.start_date == "2024-01-05" and r.end_date == "2024-01-07"
    assert r.trades and r.trades[0].date >= "2024-01-05"
    # 策略目标仓位非法
    class Bad(Strategy):
        name = "bad"

        def on_bar(self, history):
            return 1.5
    try:
        run_backtest(bars, Bad(), instrument=_stock())
        assert False, "应拒绝非法目标仓位"
    except ValueError:
        pass
    # 空数据
    try:
        run_backtest([], BuyAndHoldStrategy())
        assert False, "应拒绝空数据"
    except ValueError:
        pass


# ---------- 数据质量与数据层 ----------

def test_prepare_bars_missing_duplicate_and_multiplier():
    rows = [
        {"date": "2024-01-02", "open": 10, "high": 10.5, "low": 9.5, "close": 10, "vol": 1000},
        {"date": "2024-01-03", "open": 10, "high": 10.5, "low": 9.5, "close": None, "vol": 1000},
        {"date": "2024-01-04", "open": 10, "high": 9.0, "low": 9.5, "close": 10, "vol": 1000},
        {"date": "2024-01-05", "open": 10, "high": 10.5, "low": 9.5, "close": 10, "vol": None},
        {"date": "2024-01-06", "open": 10, "high": 10.5, "low": 9.5, "close": 10, "vol": -1},
        {"date": "2024-01-02", "open": 10, "high": 11, "low": 9.5, "close": 10.5, "vol": 2000},
    ]
    bars, issues = prepare_bars(rows, volume_multiplier=100)
    codes = {i["code"] for i in issues}
    assert {"missing_ohlc", "invalid_ohlc", "missing_volume", "invalid_volume", "duplicate_date"} <= codes
    assert [b.date for b in bars] == ["2024-01-02", "2024-01-05", "2024-01-06"]
    # 重复日期保留最后一条；数据库手→股
    assert bars[0].close == 10.5 and bars[0].volume == 200000
    # 缺失成交量保留 None，不填 0
    assert bars[1].volume is None and bars[2].volume is None
    try:
        prepare_bars(rows, strict=True)
        assert False, "strict 应抛出异常"
    except ValueError:
        pass


def test_load_bars_from_stage2_database():
    conn = sqlite3.connect(":memory:")
    conn.executescript(database._SCHEMA)
    rows = []
    for i in range(1, 4):
        rows.append({"trade_date": f"2024-01-0{i}", "open": 10.0, "high": 10.5,
                     "low": 9.5, "close": 10.2, "volume": 1000.0,
                     "amount": None, "pct": None, "source": "test-src",
                     "adjustment": "qfq", "fetched_at": "2024-01-04 00:00:00"})
    repository.write_kline(conn, "etf", "510300", rows, source="test-src", adjustment="qfq")
    bars, meta = load_bars(conn, "etf", "510300")
    assert len(bars) == 3 and bars[0].volume == 100000  # 手 → 股
    assert meta["sources"] == ["test-src"] and meta["adjustments"] == ["qfq"]
    assert "×100" in meta["volume_unit"] and meta["n_bars"] == 3
    assert "2024-01-01" <= bars[0].date <= "2024-01-03"
    try:
        load_bars(conn, "etf", "999999")
        assert False, "空序列应报错"
    except ValueError:
        pass


# ---------- 样本外验证 ----------

def test_time_series_split_ordering():
    bars = _bars(list(range(10, 20)))
    s = time_series_split(bars, train_ratio=0.6, validation_ratio=0.2)
    assert s["counts"] == {"train": 6, "validation": 2, "test": 2}
    assert s["ranges"]["train"]["end"] < s["ranges"]["validation"]["start"]
    assert s["ranges"]["validation"]["end"] < s["ranges"]["test"]["start"]
    assert s["test"][-1].date == bars[-1].date
    try:
        time_series_split(bars, train_ratio=0.9, validation_ratio=0.2)
        assert False
    except ValueError:
        pass


def test_walk_forward_rolling_and_expanding():
    bars = _bars([10.0 + i * 0.1 for i in range(20)])
    folds = walk_forward_splits(bars, train_size=8, test_size=4,
                                validation_size=2, step_size=4)
    assert len(folds) == 2
    f1, f2 = folds
    assert (f1["ranges"]["train"]["start"], f1["ranges"]["train"]["end"]) == ("2024-01-02", "2024-01-09")
    assert (f1["ranges"]["test"]["start"], f1["ranges"]["test"]["end"]) == ("2024-01-12", "2024-01-15")
    assert (f2["ranges"]["train"]["start"], f2["ranges"]["train"]["end"]) == ("2024-01-06", "2024-01-13")
    assert f2["ranges"]["test"]["start"] > f1["ranges"]["test"]["end"]
    exp = walk_forward_splits(bars, train_size=8, test_size=4,
                              validation_size=2, step_size=4, expanding=True)
    assert exp[0]["ranges"]["train"]["n_bars"] == 8
    assert exp[1]["ranges"]["train"]["n_bars"] == 12
    assert all(f["ranges"]["validation"]["n_bars"] == 2 for f in folds)


def test_select_parameters_only_uses_train_and_validation():
    bars = _bars([10.0 + i * 0.05 for i in range(30)])
    split = time_series_split(bars, 0.6, 0.2)
    train, val = split["train"], split["validation"]
    sel = select_parameters(
        MovingAverageCrossStrategy,
        [{"fast": 2, "slow": 3}, {"fast": 2, "slow": 4}],
        train, val, instrument=_stock(),
        config=BacktestConfig(initial_cash=100000, slippage_bps=0),
        metric_fn=lambda m, p: m.get("trade_count") or 0,
    )
    assert sel["best_params"] in ({"fast": 2, "slow": 3}, {"fast": 2, "slow": 4})
    assert len(sel["records"]) == 2
    for rec in sel["records"]:
        assert rec["result"].start_date == val[0].date
        assert rec["result"].end_date == val[-1].date
    try:
        select_parameters(MovingAverageCrossStrategy, [], train, val)
        assert False
    except ValueError:
        pass


def test_evaluate_time_series_without_test_leakage_in_params():
    bars = _bars([10.0 + i * 0.05 for i in range(40)])
    ev = evaluate_time_series(bars, lambda: BuyAndHoldStrategy(), instrument=_stock(),
                              config=BacktestConfig(initial_cash=100000, slippage_bps=0))
    assert ev["method"] == "time_series"
    assert [s["name"] for s in ev["segments"]] == ["train", "validation", "test"]
    tr = ev["split"]
    assert ev["results"]["test"].start_date == tr["ranges"]["test"]["start"]
    assert ev["results"]["test"].start_date >= ev["results"]["validation"].end_date
    assert ev["results"]["test"].end_date == tr["ranges"]["test"]["end"]


def test_evaluate_walk_forward_with_param_selection():
    bars = _bars([10.0 + (i % 6) * 0.15 + i * 0.01 for i in range(30)])
    ev = evaluate_walk_forward(
        bars, MovingAverageCrossStrategy, train_size=10, validation_size=3,
        test_size=5, step_size=5, instrument=_stock(),
        config=BacktestConfig(initial_cash=100000, slippage_bps=0),
        param_grid=[{"fast": 2, "slow": 3}, {"fast": 3, "slow": 5}],
        metric_fn=lambda m, p: m.get("trade_count") or 0,
    )
    assert ev["method"] == "walk_forward"
    assert len(ev["folds"]) >= 2
    assert ev["aggregate"]["folds"] == len(ev["folds"])
    for fold, result in zip(ev["folds"], ev["results"]):
        assert fold["selection"] is not None
        assert result.start_date == fold["ranges"]["test"]["start"]
        assert result.end_date == fold["ranges"]["test"]["end"]
        assert fold["params"] in ({"fast": 2, "slow": 3}, {"fast": 3, "slow": 5})


# ---------- 报告与策略 ----------

def test_strategy_factory_and_parameters():
    s = strategy_from_name("ma_cross", fast=3, slow=5)
    assert isinstance(s, MovingAverageCrossStrategy) and s.params == {"fast": 3, "slow": 5}
    assert isinstance(strategy_from_name("buy_hold"), BuyAndHoldStrategy)
    try:
        MovingAverageCrossStrategy(5, 5)
        assert False
    except ValueError:
        pass
    try:
        strategy_from_name("unknown")
        assert False
    except ValueError:
        pass


def test_report_docx_smoke():
    bars = _bars([10.0 + i * 0.05 for i in range(40)])
    benchmark = _bars([100.0 + i * 0.1 for i in range(40)])
    cfg = BacktestConfig(initial_cash=100000, slippage_bps=5, max_participation=0.1)
    result = run_backtest(bars, MovingAverageCrossStrategy(2, 5), instrument=_stock(),
                          config=cfg, benchmark_bars=benchmark,
                          benchmark_symbol="idx:sh000300")
    validation = evaluate_time_series(
        bars, lambda: MovingAverageCrossStrategy(2, 5), instrument=_stock(), config=cfg,
        train_ratio=0.6, validation_ratio=0.2, benchmark_bars=benchmark)
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "report.docx"
        out = build_backtest_docx(result, path, validation=validation,
                                  command="python3 desk.py backtest ...")
        assert Path(out).exists() and Path(out).stat().st_size > 1000
        from docx import Document
        doc = Document(out)
        text = "\n".join(p.text for p in doc.paragraphs)
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    text += "\n" + cell.text
        for required in ("策略说明", "参数说明", "数据区间", "数据来源", "交易次数",
                         "收益曲线", "回撤曲线", "绩效指标", "基准对比", "风险分析",
                         "样本外表现", "回测局限性", "回测收益不构成未来收益保证",
                         "不输出未来收益成功概率"):
            assert required in text, required
        assert "费用规则" in text and "生效" in text


def test_cli_backtest_end_to_end_offline():
    """desk.py backtest：本地数据库 + 样本外 + JSON 摘要 + 报告。"""
    import contextlib
    import desk
    from unittest.mock import patch
    conn = sqlite3.connect(":memory:")
    conn.executescript(database._SCHEMA)
    rows = []
    for i, d in enumerate(_dates(120)):
        close = 10.0 + i * 0.02
        rows.append({
            "trade_date": d, "open": close - 0.01, "high": close + 0.1,
            "low": close - 0.1, "close": close, "volume": 1000.0,
            "amount": None, "pct": None, "source": "offline-test",
            "adjustment": "qfq", "fetched_at": "2024-06-01 00:00:00",
        })
    repository.write_kline(conn, "etf", "510300", rows,
                           source="offline-test", adjustment="qfq")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "cli_report.docx"
        argv = [
            "desk.py", "backtest", "--target", "etf:510300", "--n", "120",
            "--no-fetch", "--no-benchmark", "--validation", "time_series",
            "--fast", "2", "--slow", "3", "--slippage-bps", "0",
            "--initial-cash", "100000", "--out", str(out), "--json",
        ]
        buf = []
        with patch.object(desk.store, "connect", return_value=conn), \
                patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(type("Sink", (), {
                    "write": lambda self, s: buf.append(s),
                    "flush": lambda self: None,
                })()):
            desk.main()
        payload = json.loads("".join(buf))
        assert payload["target"] == "etf:510300"
        assert payload["validation"]["method"] == "time_series"
        assert payload["metrics"]["trade_count"] >= 0
        assert payload["metrics"]["total_return"] is not None
        assert out.exists() and out.stat().st_size > 1000
        from docx import Document
        text = "\n".join(p.text for p in Document(out).paragraphs)
        assert "回测报告" in text and "策略说明" in text


# ---------- 自运行器（无 pytest 时） ----------

def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
