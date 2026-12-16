#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 策略协议与示例策略。

策略只接收截至当前 K 线（含当前收盘）的历史，返回目标仓位权重（0~1 或 None）。
引擎把「收盘信号」解释为下一交易日开盘调仓，策略不得使用未来数据。
"""
from statistics import fmean


class Strategy:
    """策略基类：on_bar(history) -> target_weight | None。"""
    name = "strategy"
    params = {}

    def on_bar(self, history):
        raise NotImplementedError

    def describe(self):
        return {"name": self.name, "params": dict(self.params)}


class BuyAndHoldStrategy(Strategy):
    name = "buy_hold"
    params = {}

    def on_bar(self, history):
        if not history:
            return None
        return 1.0


class MovingAverageCrossStrategy(Strategy):
    name = "ma_cross"

    def __init__(self, fast=5, slow=20):
        self.fast = int(fast)
        self.slow = int(slow)
        if self.fast < 1:
            raise ValueError("fast 必须 >= 1")
        if self.slow <= self.fast:
            raise ValueError("slow 必须大于 fast")
        self.params = {"fast": self.fast, "slow": self.slow}

    def on_bar(self, history):
        if len(history) < self.slow:
            return None
        closes = [b.close for b in history]
        fast_ma = fmean(closes[-self.fast:])
        slow_ma = fmean(closes[-self.slow:])
        return 1.0 if fast_ma > slow_ma else 0.0


def strategy_from_name(name, **kwargs):
    name = str(name).lower()
    if name in ("buy_hold", "buy-and-hold", "buyhold"):
        return BuyAndHoldStrategy()
    if name in ("ma_cross", "ma-cross", "macross", "sma_cross"):
        return MovingAverageCrossStrategy(**kwargs)
    raise ValueError(f"未知策略: {name}")


__all__ = [
    "Strategy", "BuyAndHoldStrategy", "MovingAverageCrossStrategy",
    "strategy_from_name",
]
