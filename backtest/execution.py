#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · A 股交易约束与次交易日开盘执行。

订单在 T 日收盘后生成，T+1 个交易日开盘按「开盘价 ± 滑点」模拟成交。
严禁使用 T 日收盘后才可获得的信息去假设以 T 日收盘价成交。
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
import math

from .costs import CostModel, FeeBreakdown


def _dec(value):
    return Decimal(str(round(float(value), 10)))


def _round_tick(value, tick, side):
    """买方向上、卖方向下取整到最小价位，模拟不利方向。"""
    q = Decimal(str(tick))
    d = _dec(value)
    rounding = ROUND_CEILING if side == "buy" else ROUND_FLOOR
    return float(d.quantize(q, rounding=rounding))


@dataclass
class Instrument:
    typ: str = "stock"
    code: str = ""
    name: str = ""
    limit_pct: float | None = None
    tick: float | None = None

    def __post_init__(self):
        self.typ = str(self.typ).lower()
        self.code = str(self.code)
        self.name = str(self.name or "")
        if self.limit_pct is not None:
            self.limit_pct = float(self.limit_pct)
        if self.tick is not None:
            self.tick = float(self.tick)

    @property
    def is_st(self):
        return "ST" in self.name.upper()

    @property
    def board(self):
        code = self.code
        typ = self.typ
        if typ == "etf":
            return "etf"
        if typ in ("idx", "index"):
            return "index"
        if typ == "stock":
            if code.startswith(("300", "301")):
                return "chinext"
            if code.startswith("688"):
                return "star"
            if code.startswith(("8", "4", "92")):
                return "bse"
        return "main"

    @property
    def effective_limit_pct(self):
        if self.limit_pct is not None:
            return self.limit_pct
        if self.typ == "etf":
            return 0.10
        if self.typ in ("idx", "index"):
            return None
        if self.typ != "stock":
            return 0.10
        board = self.board
        if board == "chinext":
            return 0.20
        if board == "star":
            return 0.20
        if board == "bse":
            return 0.30
        # 主板风险警示股票为 5%；创业板/科创板 ST 仍适用板块 20%
        if self.is_st:
            return 0.05
        return 0.10

    @property
    def effective_tick(self):
        if self.tick is not None:
            return self.tick
        if self.typ == "etf":
            return 0.001
        if self.typ in ("idx", "index"):
            return 0.01
        return 0.01

    @property
    def label(self):
        return self.name or self.code or self.typ


@dataclass
class Order:
    order_id: int
    symbol: str
    decision_date: str
    side: str
    qty: int
    target_weight: float | None = None
    reason: str = ""
    status: str = "pending"
    exec_date: str | None = None
    filled_qty: int = 0
    fill_price: float | None = None
    fees: FeeBreakdown | None = None
    reject_reason: str = ""
    message: str = ""
    partial: bool = False

    def to_dict(self):
        d = {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "decision_date": self.decision_date,
            "exec_date": self.exec_date,
            "side": self.side,
            "qty": self.qty,
            "filled_qty": self.filled_qty,
            "fill_price": self.fill_price,
            "status": self.status,
            "reject_reason": self.reject_reason,
            "message": self.message,
            "target_weight": self.target_weight,
            "partial": self.partial,
            "reason": self.reason,
        }
        if self.fees is not None:
            d["fees"] = self.fees.to_dict()
        return d


@dataclass
class Trade:
    order_id: int
    symbol: str
    date: str
    side: str
    qty: int
    price: float
    notional: float
    commission: float
    stamp_duty: float
    transfer_fee: float
    fees: float
    cash_flow: float
    reason: str = ""

    def to_dict(self):
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "date": self.date,
            "side": self.side,
            "qty": self.qty,
            "price": self.price,
            "notional": self.notional,
            "commission": self.commission,
            "stamp_duty": self.stamp_duty,
            "transfer_fee": self.transfer_fee,
            "fees": self.fees,
            "cash_flow": self.cash_flow,
            "reason": self.reason,
        }


def price_limits(instrument, prev_close):
    """返回 (涨停价, 跌停价) 或 (None, None)。"""
    if prev_close is None:
        return None, None
    pct = instrument.effective_limit_pct
    if pct is None:
        return None, None
    tick = instrument.effective_tick
    base = _dec(prev_close)
    up = (base * (Decimal("1") + Decimal(str(pct)))).quantize(
        Decimal(str(tick)), rounding=ROUND_HALF_UP)
    down = (base * (Decimal("1") - Decimal(str(pct)))).quantize(
        Decimal(str(tick)), rounding=ROUND_HALF_UP)
    return float(up), float(down)


class ExecutionModel:
    def __init__(self, cost_model=None, lot_size=100, max_participation=0.1,
                 require_volume=True):
        self.cost_model = cost_model or CostModel()
        self.lot_size = int(lot_size)
        if self.lot_size <= 0:
            raise ValueError("lot_size 必须为正")
        self.max_participation = float(max_participation)
        if not (0 < self.max_participation <= 1):
            raise ValueError("max_participation 需在 (0, 1] 内")
        self.require_volume = bool(require_volume)

    def reject(self, order, reason, message, exec_date=None):
        order.status = "rejected"
        order.exec_date = exec_date or order.exec_date
        order.reject_reason = reason
        order.message = message
        return None

    def _limits_for_bar(self, instrument, bar, prev_close):
        computed_up, computed_down = price_limits(instrument, prev_close)
        bu = getattr(bar, "limit_up", None)
        bd = getattr(bar, "limit_down", None)
        return (bu if bu is not None else computed_up,
                bd if bd is not None else computed_down)

    def execute(self, order, bar, prev_close, portfolio, instrument):
        """尝试按 bar 开盘执行；成功返回 Trade，失败返回 None 并标记拒单。"""
        bar_date = getattr(bar, "date", None)
        order.exec_date = bar_date
        if order.status != "pending":
            raise ValueError("只能执行 pending 订单")
        side = str(order.side).lower()
        if side not in ("buy", "sell"):
            return self.reject(order, "invalid_side", "订单方向非法")
        if order.qty <= 0 or order.qty % self.lot_size != 0:
            return self.reject(order, "invalid_qty", "数量必须为正且为整手")
        tick = instrument.effective_tick
        op = float(bar.open)
        hi = float(bar.high) if bar.high is not None else None
        lo = float(bar.low) if bar.low is not None else None
        up, down = self._limits_for_bar(instrument, bar, prev_close)

        # 1) 一字涨停无法买入；一字跌停无法卖出
        if side == "buy" and up is not None and op >= up - 1e-9:
            return self.reject(order, "limit_up", "开盘涨停，买单无法成交")
        if side == "sell" and down is not None and op <= down + 1e-9:
            return self.reject(order, "limit_down", "开盘跌停，卖单无法成交")

        # 2) 停牌 / 无成交量
        volume = getattr(bar, "volume", None)
        if volume is None:
            if self.require_volume:
                return self.reject(order, "missing_volume", "成交量缺失，无法验证流动性")
        elif float(volume) <= 0:
            return self.reject(order, "suspended", "成交量为 0，视为停牌")

        # 3) 持仓与 T+1
        if side == "sell":
            pos = portfolio.position(order.symbol)
            if pos is None or pos.qty < order.qty:
                return self.reject(order, "insufficient_position", "持仓不足")
            if pos.available < order.qty:
                return self.reject(order, "t_plus_1", "T+1 可卖数量不足")

        # 4) 滑点价格，取整到最小价位并限制在日内高低/涨跌停内
        raw = self.cost_model.slipped_price(side, op, hi, lo, up, down)
        price = _round_tick(raw, tick, side)
        if side == "buy":
            if hi is not None:
                price = min(price, hi)
            if up is not None:
                price = min(price, up)
            price = max(price, op)
        else:
            if lo is not None:
                price = max(price, lo)
            if down is not None:
                price = max(price, down)
            price = min(price, op)
        if price <= 0:
            return self.reject(order, "invalid_price", "成交价非法")

        # 5) 成交量参与率上限（Bar.volume 单位为股）
        qty = int(order.qty)
        max_qty = None
        if volume is not None:
            cap = math.floor(float(volume) * self.max_participation / self.lot_size) * self.lot_size
            if cap <= 0:
                return self.reject(order, "liquidity", "成交量参与率上限内不足一手")
            max_qty = cap
            qty = min(qty, cap)

        # 6) 资金约束（买入）
        if side == "buy":
            if qty <= 0:
                return self.reject(order, "insufficient_cash", "资金不足一手")
            rule = self.cost_model.fee_schedule.rule_for(instrument.typ, bar_date)
            rate = (rule.commission_bps + rule.transfer_bps) / 10000.0
            available_cash = portfolio.cash
            estimate = math.floor(
                available_cash / (price * (1.0 + rate)) / self.lot_size) * self.lot_size
            if estimate <= 0:
                return self.reject(order, "insufficient_cash", "资金不足一手（含费用）")
            qty = min(qty, estimate)
            while qty >= self.lot_size:
                notional = qty * price
                fees = self.cost_model.fees_for("buy", instrument.typ, bar_date, notional)
                if notional + fees.total <= available_cash + 1e-7:
                    break
                qty -= self.lot_size
            if qty < self.lot_size:
                return self.reject(order, "insufficient_cash", "资金不足一手（含费用）")

        notional = qty * price
        fees = self.cost_model.fees_for(side, instrument.typ, bar_date, notional)
        if side == "buy":
            total_cash = notional + fees.total
            if total_cash > portfolio.cash + 1e-7:
                return self.reject(order, "insufficient_cash", "资金不足")
            portfolio.apply_buy(order.symbol, qty, price, fees.total, bar_date)
            cash_flow = -total_cash
        else:
            proceeds = notional - fees.total
            if proceeds < 0:
                return self.reject(order, "invalid_proceeds", "费用超过卖出金额")
            portfolio.apply_sell(order.symbol, qty, price, fees.total, bar_date)
            cash_flow = proceeds

        order.status = "filled"
        order.filled_qty = qty
        order.fill_price = price
        order.fees = fees
        order.partial = qty < order.qty
        if order.partial:
            order.message = f"部分成交：{qty}/{order.qty} 股（流动性/资金约束）"
        return Trade(
            order_id=order.order_id,
            symbol=order.symbol,
            date=bar_date,
            side=side,
            qty=qty,
            price=price,
            notional=notional,
            commission=fees.commission,
            stamp_duty=fees.stamp_duty,
            transfer_fee=fees.transfer_fee,
            fees=fees.total,
            cash_flow=cash_flow,
            reason=order.reason,
        )


__all__ = ["Instrument", "Order", "Trade", "ExecutionModel", "price_limits"]
