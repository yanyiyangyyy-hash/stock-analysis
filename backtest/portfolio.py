#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 账本与持仓管理。

- 现金以元计；持仓数量为股；成本包含买入费用。
- T+1：当日买入的股份计入 frozen，下一交易日开盘前由 settle_t1() 释放。
- 只做多，不支持融资融券与做空。
"""
from dataclasses import dataclass, field


@dataclass
class Position:
    symbol: str
    qty: int = 0
    available: int = 0
    frozen: int = 0
    cost_basis: float = 0.0
    opened_date: str | None = None
    last_price: float | None = None

    @property
    def avg_cost(self):
        return (self.cost_basis / self.qty) if self.qty > 0 else None


@dataclass
class ClosedTrade:
    symbol: str
    entry_date: str | None
    exit_date: str
    qty: int
    entry_price: float
    exit_price: float
    cost_basis: float
    proceeds: float
    pnl: float
    pnl_pct: float
    exit_fees: float

    def to_dict(self):
        return {
            "symbol": self.symbol,
            "entry_date": self.entry_date,
            "exit_date": self.exit_date,
            "qty": self.qty,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "cost_basis": self.cost_basis,
            "proceeds": self.proceeds,
            "pnl": self.pnl,
            "pnl_pct": self.pnl_pct,
            "exit_fees": self.exit_fees,
        }


class Portfolio:
    def __init__(self, initial_cash):
        initial = float(initial_cash)
        if initial < 0:
            raise ValueError("initial_cash 不能为负")
        self.initial_cash = initial
        self.cash = initial
        self.positions = {}
        self.closed_trades = []
        self.realized_pnl = 0.0

    # ---- 查询 ----
    def position(self, symbol):
        return self.positions.get(symbol)

    def position_qty(self, symbol):
        p = self.positions.get(symbol)
        return p.qty if p else 0

    def position_value(self, symbol):
        p = self.positions.get(symbol)
        if not p or p.qty == 0:
            return 0.0
        price = p.last_price if p.last_price is not None else (p.avg_cost or 0.0)
        return p.qty * float(price)

    def equity(self):
        return self.cash + sum(self.position_value(s) for s in self.positions)

    # ---- T+1 ----
    def settle_t1(self):
        for pos in self.positions.values():
            pos.available += pos.frozen
            pos.frozen = 0

    # ---- 账本操作 ----
    def _ensure_position(self, symbol, trade_date):
        pos = self.positions.get(symbol)
        if pos is None:
            pos = Position(symbol=symbol, opened_date=trade_date)
            self.positions[symbol] = pos
        return pos

    def apply_buy(self, symbol, qty, price, fees, trade_date):
        qty = int(qty)
        price = float(price)
        fees = float(fees)
        if qty <= 0:
            raise ValueError("买入数量必须为正")
        total_cost = qty * price + fees
        if total_cost > self.cash + 1e-7:
            raise ValueError("现金不足")
        pos = self._ensure_position(symbol, trade_date)
        was_flat = pos.qty == 0
        pos.qty += qty
        pos.frozen += qty
        pos.cost_basis += total_cost
        pos.last_price = price
        if was_flat and pos.opened_date is None:
            pos.opened_date = trade_date
        self.cash -= total_cost
        return pos

    def apply_sell(self, symbol, qty, price, fees, trade_date):
        qty = int(qty)
        price = float(price)
        fees = float(fees)
        if qty <= 0:
            raise ValueError("卖出数量必须为正")
        pos = self.positions.get(symbol)
        if pos is None or pos.qty < qty:
            raise ValueError("持仓不足")
        if pos.available < qty:
            raise ValueError("T+1 可卖数量不足")
        cost_alloc = pos.cost_basis * (qty / pos.qty)
        entry_price = (cost_alloc / qty) if qty else 0.0
        proceeds = qty * price - fees
        pnl = proceeds - cost_alloc
        pnl_pct = (pnl / cost_alloc) if cost_alloc > 0 else 0.0
        closed = ClosedTrade(
            symbol=symbol,
            entry_date=pos.opened_date,
            exit_date=trade_date,
            qty=qty,
            entry_price=entry_price,
            exit_price=price,
            cost_basis=cost_alloc,
            proceeds=proceeds,
            pnl=pnl,
            pnl_pct=pnl_pct,
            exit_fees=fees,
        )
        pos.qty -= qty
        pos.available -= qty
        pos.cost_basis -= cost_alloc
        if pos.qty == 0:
            pos.cost_basis = 0.0
            pos.frozen = 0
            self.positions.pop(symbol, None)
        else:
            pos.last_price = price
        self.cash += proceeds
        self.realized_pnl += pnl
        self.closed_trades.append(closed)
        return closed

    def mark(self, symbol, price):
        pos = self.positions.get(symbol)
        if pos is not None and price is not None:
            pos.last_price = float(price)

    def snapshot(self):
        positions = []
        for pos in sorted(self.positions.values(), key=lambda p: p.symbol):
            mv = self.position_value(pos.symbol)
            positions.append({
                "symbol": pos.symbol,
                "qty": pos.qty,
                "available": pos.available,
                "frozen": pos.frozen,
                "avg_cost": pos.avg_cost,
                "last_price": pos.last_price,
                "market_value": mv,
                "unrealized_pnl": mv - pos.cost_basis,
            })
        return {
            "cash": self.cash,
            "equity": self.equity(),
            "positions": positions,
            "realized_pnl": self.realized_pnl,
            "closed_trades": [t.to_dict() for t in self.closed_trades],
        }


__all__ = ["Position", "ClosedTrade", "Portfolio"]
