#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 历史回测引擎（日线、单标的、只做多）。

时间约定（防止前视偏差）：
- T 日收盘后，使用截至 T 日收盘的历史计算策略信号；
- T+1 个交易日开盘，使用 T 日收盘后可见的信息下模拟成交；
- 不使用 T 日收盘后才可知的信息假设以 T 日收盘价成交。
"""
from dataclasses import dataclass, asdict
from datetime import date
import math

from .costs import CostModel, FeeSchedule
from .execution import ExecutionModel, Instrument, Order, Trade
from .metrics import compute_metrics, drawdown_series
from .portfolio import Portfolio


@dataclass
class Bar:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    amount: float | None = None
    pct: float | None = None
    source: str = ""
    adjustment: str = ""
    limit_up: float | None = None
    limit_down: float | None = None


@dataclass
class BacktestConfig:
    initial_cash: float = 100000.0
    slippage_bps: float = 5.0
    fee_schedule: FeeSchedule | None = None
    lot_size: int = 100
    max_participation: float = 0.1
    require_volume: bool = True
    risk_free_rate: float = 0.0
    annual_days: int = 252

    def __post_init__(self):
        self.initial_cash = float(self.initial_cash)
        if self.initial_cash < 0:
            raise ValueError("initial_cash 不能为负")
        self.slippage_bps = float(self.slippage_bps)
        if self.slippage_bps < 0:
            raise ValueError("slippage_bps 不能为负")
        self.lot_size = int(self.lot_size)
        if self.lot_size <= 0:
            raise ValueError("lot_size 必须为正")
        self.max_participation = float(self.max_participation)
        if not (0 < self.max_participation <= 1):
            raise ValueError("max_participation 需在 (0, 1] 内")
        self.risk_free_rate = float(self.risk_free_rate)
        self.annual_days = int(self.annual_days)
        if self.annual_days <= 0:
            raise ValueError("annual_days 必须为正")


@dataclass
class BacktestResult:
    strategy_name: str
    strategy_params: dict
    start_date: str
    end_date: str
    data_start: str
    data_end: str
    n_rows: int
    n_trade_days: int
    equity_curve: list
    drawdown_curve: list
    orders: list
    trades: list
    closed_trades: list
    positions: list
    metrics: dict
    benchmark_curve: list | None
    benchmark_metrics: dict | None
    data_meta: dict
    assumptions: dict
    limitations: list

    def to_dict(self):
        return {
            "strategy_name": self.strategy_name,
            "strategy_params": self.strategy_params,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "data_start": self.data_start,
            "data_end": self.data_end,
            "n_rows": self.n_rows,
            "n_trade_days": self.n_trade_days,
            "equity_curve": self.equity_curve,
            "drawdown_curve": self.drawdown_curve,
            "orders": [o.to_dict() for o in self.orders],
            "trades": [t.to_dict() for t in self.trades],
            "closed_trades": [t.to_dict() for t in self.closed_trades],
            "positions": self.positions,
            "metrics": self.metrics,
            "benchmark_curve": self.benchmark_curve,
            "benchmark_metrics": self.benchmark_metrics,
            "data_meta": self.data_meta,
            "assumptions": self.assumptions,
            "limitations": self.limitations,
        }


def _iso(value):
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _num(value):
    if value is None or value == "":
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return x


def prepare_bars(rows, volume_multiplier=1.0, strict=False):
    """把数据库/字典 K 线转换为 Bar，保留数据质量问题记录。

    - 缺 OHLC（任意一项）的行跳过，不用 0 补齐；
    - volume 缺失保留 None；负成交量记为异常并置 None；
    - 重复日期保留最后一条并记录；
    - volume_multiplier 用于把数据库「手」换算为 Bar.volume「股」。
    """
    issues = []
    by_date = {}
    multiplier = float(volume_multiplier)
    for idx, row in enumerate(rows or []):
        d = row.get("date") if isinstance(row, dict) else getattr(row, "date", None)
        d = _iso(d) if d is not None else ""
        if not d:
            issues.append({"index": idx, "date": "", "code": "missing_date", "message": "缺少日期"})
            if strict:
                raise ValueError("K 线缺少日期")
            continue
        vals = {}
        for key in ("open", "high", "low", "close"):
            vals[key] = _num(row.get(key) if isinstance(row, dict) else getattr(row, key, None))
        if any(v is None for v in vals.values()):
            issues.append({"index": idx, "date": d, "code": "missing_ohlc",
                           "message": "OHLC 缺失，已跳过（不填 0）"})
            if strict:
                raise ValueError(f"{d} OHLC 缺失")
            continue
        if any(v <= 0 for v in vals.values()):
            issues.append({"index": idx, "date": d, "code": "invalid_price",
                           "message": "OHLC 存在非正价格，已跳过"})
            if strict:
                raise ValueError(f"{d} 价格非法")
            continue
        if vals["high"] < max(vals["open"], vals["close"]) - 1e-9 or \
                vals["low"] > min(vals["open"], vals["close"]) + 1e-9:
            issues.append({"index": idx, "date": d, "code": "invalid_ohlc",
                           "message": "high/low 与 open/close 矛盾，已跳过"})
            if strict:
                raise ValueError(f"{d} high/low 非法")
            continue

        vol_raw = row.get("volume", row.get("vol")) if isinstance(row, dict) \
            else getattr(row, "volume", None)
        vol = _num(vol_raw)
        if vol_raw not in (None, "") and vol is None:
            issues.append({"index": idx, "date": d, "code": "invalid_volume",
                           "message": "成交量无法解析，按缺失处理"})
        if vol is not None and vol < 0:
            issues.append({"index": idx, "date": d, "code": "invalid_volume",
                           "message": "成交量为负，按缺失处理"})
            vol = None
        volume = (vol * multiplier) if vol is not None else None
        if volume is None:
            issues.append({"index": idx, "date": d, "code": "missing_volume",
                           "message": "成交量缺失，按缺失保留（连续竞价将拒单）"})

        amount = _num(row.get("amount") if isinstance(row, dict) else getattr(row, "amount", None))
        pct = _num(row.get("pct") if isinstance(row, dict) else getattr(row, "pct", None))
        bar = Bar(
            date=d,
            open=vals["open"], high=vals["high"], low=vals["low"], close=vals["close"],
            volume=volume, amount=amount, pct=pct,
            source=str((row.get("source") if isinstance(row, dict) else getattr(row, "source", "")) or ""),
            adjustment=str((row.get("adjustment") if isinstance(row, dict)
                            else getattr(row, "adjustment", "")) or ""),
            limit_up=_num(row.get("limit_up") if isinstance(row, dict) else getattr(row, "limit_up", None)),
            limit_down=_num(row.get("limit_down") if isinstance(row, dict)
                            else getattr(row, "limit_down", None)),
        )
        if d in by_date:
            issues.append({"index": idx, "date": d, "code": "duplicate_date",
                           "message": "重复日期，保留最后一条"})
        by_date[d] = bar
    bars = [by_date[d] for d in sorted(by_date)]
    return bars, issues


def bars_from_rows(rows, volume_multiplier=1.0):
    bars, _ = prepare_bars(rows, volume_multiplier=volume_multiplier)
    return bars


def load_bars(conn, typ, code, n=None, volume_multiplier=100.0):
    """从阶段2数据库读取并校验 K 线。DB 的 vol 单位为手，默认 ×100 转为股。"""
    from data import repository
    from data.normalization import symbol_of

    symbol = symbol_of(typ, code)
    rows = repository.read_kline(conn, symbol, n)
    bars, issues = prepare_bars(rows, volume_multiplier=volume_multiplier)
    if not bars:
        raise ValueError(f"{symbol} 没有可用 K 线（已跳过 {len(issues)} 条无效记录）")
    adjustments = sorted({b.adjustment for b in bars if b.adjustment})
    if len(adjustments) > 1:
        raise ValueError(f"{symbol} 复权口径不一致：{adjustments}")
    meta = {
        "symbol": symbol,
        "requested_n": n,
        "rows": len(rows or []),
        "n_bars": len(bars),
        "n_invalid": len(issues),
        "issues": issues,
        "sources": sorted({b.source for b in bars if b.source}),
        "adjustments": adjustments,
        "start": bars[0].date,
        "end": bars[-1].date,
        "volume_unit": "Bar.volume=股（数据库 vol=手，×100）",
        "volume_multiplier": volume_multiplier,
        "volume_missing_rows": sum(1 for b in bars if b.volume is None),
        "calendar_used": False,
    }
    return bars, meta


def _ensure_bars(items, volume_multiplier=1.0):
    items = list(items or [])
    if not items:
        return [], []
    if all(isinstance(b, Bar) for b in items):
        by_date = {}
        for b in items:
            by_date[b.date] = b
        return [by_date[d] for d in sorted(by_date)], []
    return prepare_bars(items, volume_multiplier=volume_multiplier)


def _desired_qty(equity, target, close, lot_size):
    if close <= 0 or target <= 0:
        return 0
    return int(math.floor(float(equity) * float(target) / float(close) / lot_size)) * lot_size


def _build_benchmark_curve(benchmark_bars, equity_curve, initial_cash):
    if not benchmark_bars or not equity_curve:
        return None
    closes = []
    j = -1
    for point in equity_curve:
        d = point["date"]
        while j + 1 < len(benchmark_bars) and benchmark_bars[j + 1].date <= d:
            j += 1
        if j < 0:
            return None
        closes.append(float(benchmark_bars[j].close))
    base = closes[0]
    if base <= 0:
        return None
    return [
        {"date": p["date"], "close": c, "equity": float(initial_cash) * c / base}
        for p, c in zip(equity_curve, closes)
    ]


def run_backtest(bars, strategy, instrument=None, config=None, symbol=None,
                 benchmark_bars=None, benchmark_symbol=None, calendar=None,
                 trade_start=None, trade_end=None, data_meta=None):
    """运行日线回测，返回 BacktestResult。"""
    config = config or BacktestConfig()
    instrument = instrument or Instrument()
    if not hasattr(strategy, "on_bar"):
        raise TypeError("strategy 必须提供 on_bar(history) 方法")
    bars, _ = _ensure_bars(bars)
    if not bars:
        raise ValueError("没有可用 K 线")
    symbol = symbol or (f"{instrument.typ}:{instrument.code}" if instrument.code else instrument.label)
    trade_start = _iso(trade_start) if trade_start is not None else bars[0].date
    requested_end = _iso(trade_end) if trade_end is not None else bars[-1].date
    data_end = min(requested_end, bars[-1].date)
    if trade_start > data_end:
        raise ValueError("trade_start 不能晚于可用数据终点")
    bars = [b for b in bars if b.date <= data_end]
    if not bars:
        raise ValueError("指定区间没有可用 K 线")

    adjustments = sorted({b.adjustment for b in bars if b.adjustment})
    if len(adjustments) > 1:
        raise ValueError(f"价格复权口径不一致：{adjustments}")

    # 基准与交易日历
    benchmark_bars, _ = _ensure_bars(benchmark_bars)
    if benchmark_bars:
        benchmark_bars = [b for b in benchmark_bars if b.date <= data_end]
        benchmark_bars.sort(key=lambda b: b.date)
    if calendar is None and benchmark_bars:
        calendar = [b.date for b in benchmark_bars]
    cal_dates = sorted({_iso(x) for x in (calendar or [])})
    cal_dates = [d for d in cal_dates if trade_start <= d <= data_end]
    target_dates = sorted({b.date for b in bars if b.date >= trade_start})
    trade_dates = sorted(set(target_dates) | set(cal_dates))
    if not trade_dates:
        raise ValueError("交易区间内没有交易日")

    execution = ExecutionModel(
        CostModel(config.fee_schedule or FeeSchedule(), config.slippage_bps),
        lot_size=config.lot_size,
        max_participation=config.max_participation,
        require_volume=config.require_volume,
    )
    portfolio = Portfolio(config.initial_cash)
    bars_by_date = {b.date: b for b in bars}

    history = []
    last_close = None
    for b in bars:
        if b.date >= trade_start:
            break
        history.append(b)
        last_close = b.close
        strategy.on_bar(history)

    orders = []
    trades = []
    next_order_id = 1
    pending = None
    current_target = 0.0
    retry_needed = False
    equity_curve = []

    for idx, td in enumerate(trade_dates):
        portfolio.settle_t1()
        bar = bars_by_date.get(td)
        executed_partial = False

        # 1) 开盘执行 T-1 收盘生成的订单
        if pending is not None:
            if bar is None:
                execution.reject(pending, "suspended", "停牌/无 K 线，订单未能成交", exec_date=td)
                retry_needed = True
            else:
                trade = execution.execute(pending, bar, last_close, portfolio, instrument)
                if trade is not None:
                    trades.append(trade)
                    retry_needed = bool(pending.partial)
                    executed_partial = bool(pending.partial)
                else:
                    retry_needed = True
            pending = None

        # 2) 收盘更新价格、历史与策略信号
        if bar is not None:
            portfolio.mark(symbol, bar.close)
            history.append(bar)
            last_close = bar.close
            raw_target = strategy.on_bar(history)
            target = current_target if raw_target is None else float(raw_target)
            if not math.isfinite(target) or target < 0 or target > 1:
                raise ValueError(f"{td} 策略目标仓位非法：{raw_target!r}")
        else:
            target = current_target

        # 3) 收盘生成次日订单（最后一日不生成）
        if idx < len(trade_dates) - 1 and bar is not None:
            if target != current_target or retry_needed:
                desired = _desired_qty(portfolio.equity(), target, bar.close, config.lot_size)
                held = portfolio.position_qty(symbol)
                need = desired - held
                order = None
                if need >= config.lot_size:
                    order = Order(next_order_id, symbol, td, "buy", need,
                                  target_weight=target,
                                  reason=f"收盘目标仓位 {target:.2%}")
                elif need <= -config.lot_size:
                    order = Order(next_order_id, symbol, td, "sell", -need,
                                  target_weight=target,
                                  reason=f"收盘目标仓位 {target:.2%}")
                if order is not None:
                    next_order_id += 1
                    orders.append(order)
                    pending = order
                    current_target = target
                    retry_needed = False
                else:
                    current_target = target
                    # 目标为非零但连一手都买不起时保留重试；其余视为已达成/无可调仓
                    retry_needed = not (desired == held and (target == 0 or desired > 0))
            elif executed_partial:
                retry_needed = True

        # 4) 收盘净值
        pos_value = portfolio.position_value(symbol)
        equity = portfolio.equity()
        equity_curve.append({
            "date": td,
            "equity": equity,
            "cash": portfolio.cash,
            "position_value": pos_value,
            "position_qty": portfolio.position_qty(symbol),
            "close": last_close,
            "position_ratio": (pos_value / equity) if equity > 0 else 0.0,
        })

    benchmark_curve = _build_benchmark_curve(benchmark_bars, equity_curve, config.initial_cash)
    metrics = compute_metrics(
        equity_curve,
        closed_trades=portfolio.closed_trades,
        fills=trades,
        initial_cash=config.initial_cash,
        benchmark_curve=benchmark_curve,
        risk_free_rate=config.risk_free_rate,
        annual_days=config.annual_days,
    )
    benchmark_metrics = None
    if benchmark_curve:
        benchmark_metrics = compute_metrics(
            benchmark_curve, closed_trades=[], fills=[],
            initial_cash=config.initial_cash, benchmark_curve=None,
            risk_free_rate=config.risk_free_rate, annual_days=config.annual_days,
        )
    drawdown_curve = drawdown_series(equity_curve, initial_cash=config.initial_cash)

    sources = sorted({b.source for b in bars if b.source})
    adjustments = sorted({b.adjustment for b in bars if b.adjustment})
    meta = dict(data_meta or {})
    meta.update({
        "symbol": symbol,
        "n_bars": len(bars),
        "start": bars[0].date,
        "end": bars[-1].date,
        "sources": sorted(set(meta.get("sources") or []) | set(sources)),
        "adjustments": adjustments,
        "n_invalid": meta.get("n_invalid", 0),
        "issues": meta.get("issues", []),
        "calendar_used": bool(calendar),
        "volume_missing_rows": sum(1 for b in bars if b.volume is None),
    })
    meta.setdefault("volume_unit", "Bar.volume=股")

    fee_schedule = config.fee_schedule or FeeSchedule()
    assumptions = {
        "signal_timing": "T 日收盘后计算信号",
        "execution": "T+1 交易日开盘价 ± 滑点；不使用当日收盘价成交",
        "t_plus_1": True,
        "lot_size": config.lot_size,
        "price_limit_pct": instrument.effective_limit_pct,
        "price_tick": instrument.effective_tick,
        "max_participation": config.max_participation,
        "require_volume": config.require_volume,
        "slippage_bps": config.slippage_bps,
        "initial_cash": config.initial_cash,
        "risk_free_rate": config.risk_free_rate,
        "annual_days": config.annual_days,
        "benchmark_symbol": benchmark_symbol,
        "fee_rules": fee_schedule.to_dicts(),
        "instrument": {"typ": instrument.typ, "code": instrument.code,
                       "name": instrument.name, "board": instrument.board},
    }
    limitations = [
        "日线级别回测无法刻画日内路径、排队与盘中打开涨跌停；涨跌停按开盘价判断。",
        "回测仅支持单标的、只做多；未模拟融资融券、做空、分红送转/配股（依赖前复权行情）。",
        "T+1 以日线冻结实现；无 K 线/停牌期间订单会拒单并在下一根 K 线收盘后重试，可能高估或低估实际成交。",
        "成交量约束按日成交量参与率估算，未考虑盘口深度与冲击成本；成交量缺失时默认拒单。",
        "未模拟新股上市、退市、ST 状态变化、停复牌、涨跌停制度切换等事件；ST/板块规则按静态代码/名称判断。",
        "滑点为固定 bp，不含冲击成本；复权价格非严格 point-in-time，除权除息可能造成历史价格变化。",
        "基准按收盘价对齐，基准缺失或复权口径不一致时不提供基准比较；不提供未来收益保证。",
        "样本外切分/参数选择能力已实现，但默认示例未做统计显著性检验与多重检验校正。",
    ]

    return BacktestResult(
        strategy_name=getattr(strategy, "name", strategy.__class__.__name__),
        strategy_params=dict(getattr(strategy, "params", {}) or {}),
        start_date=equity_curve[0]["date"],
        end_date=equity_curve[-1]["date"],
        data_start=bars[0].date,
        data_end=bars[-1].date,
        n_rows=len(bars),
        n_trade_days=len(trade_dates),
        equity_curve=equity_curve,
        drawdown_curve=drawdown_curve,
        orders=orders,
        trades=trades,
        closed_trades=portfolio.closed_trades,
        positions=portfolio.snapshot()["positions"],
        metrics=metrics,
        benchmark_curve=benchmark_curve,
        benchmark_metrics=benchmark_metrics,
        data_meta=meta,
        assumptions=assumptions,
        limitations=limitations,
    )


class BacktestEngine:
    """面向对象封装；参数与 run_backtest 保持一致。"""

    def __init__(self, instrument=None, config=None, benchmark_bars=None,
                 benchmark_symbol=None, calendar=None, data_meta=None):
        self.instrument = instrument or Instrument()
        self.config = config or BacktestConfig()
        self.benchmark_bars = benchmark_bars
        self.benchmark_symbol = benchmark_symbol
        self.calendar = calendar
        self.data_meta = data_meta

    def run(self, bars, strategy, **kwargs):
        params = {
            "instrument": self.instrument,
            "config": self.config,
            "benchmark_bars": self.benchmark_bars,
            "benchmark_symbol": self.benchmark_symbol,
            "calendar": self.calendar,
            "data_meta": self.data_meta,
        }
        params.update(kwargs)
        return run_backtest(bars, strategy, **params)


run = run_backtest


__all__ = [
    "Bar", "BacktestConfig", "BacktestResult", "BacktestEngine",
    "prepare_bars", "bars_from_rows", "load_bars", "run_backtest", "run",
]
