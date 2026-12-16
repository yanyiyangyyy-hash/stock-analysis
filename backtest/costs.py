#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 交易成本模型。

费用规则按「资产类型 + 生效日期」配置，禁止对所有品种套用同一费用假设。
默认规则覆盖 A 股股票（印花税/过户费分阶段）与场内 ETF（免印花税、免过户费），
佣金统一为万 2.5、最低 5 元。所有比例单位为 bp（1bp = 0.01%）。
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path


def _norm_date(value):
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    date.fromisoformat(s)  # 校验格式
    return s


def _money(x):
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _bps(notional, bps):
    return float(notional) * float(bps) / 10000.0


@dataclass(frozen=True)
class FeeRule:
    """一条适用区间内的费用规则。区间为闭区间。"""

    asset_types: tuple
    effective_from: str
    effective_to: str | None = None
    commission_bps: float = 2.5
    min_commission: float = 5.0
    stamp_bps: float = 0.0
    transfer_bps: float = 0.0
    note: str = ""

    def __post_init__(self):
        asset_types = self.asset_types
        if isinstance(asset_types, str):
            asset_types = (asset_types,)
        object.__setattr__(self, "asset_types", tuple(str(x).lower() for x in asset_types))
        object.__setattr__(self, "effective_from", _norm_date(self.effective_from))
        if self.effective_to:
            object.__setattr__(self, "effective_to", _norm_date(self.effective_to))
        else:
            object.__setattr__(self, "effective_to", None)
        for field_name in ("commission_bps", "min_commission", "stamp_bps", "transfer_bps"):
            value = float(getattr(self, field_name))
            if value < 0:
                raise ValueError(f"{field_name} 不能为负")
            object.__setattr__(self, field_name, value)
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to 不能早于 effective_from")

    def applies_to(self, asset_type, trade_date):
        d = _norm_date(trade_date)
        if str(asset_type).lower() not in self.asset_types:
            return False
        if d < self.effective_from:
            return False
        if self.effective_to and d > self.effective_to:
            return False
        return True

    def to_dict(self):
        return {
            "asset_types": list(self.asset_types),
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "commission_bps": self.commission_bps,
            "min_commission": self.min_commission,
            "stamp_bps": self.stamp_bps,
            "transfer_bps": self.transfer_bps,
            "note": self.note,
        }


# 历史规则只覆盖默认数据区间常用的近年规则；更早区间请用 --fee-config 显式补充。
DEFAULT_FEE_RULES = (
    FeeRule(
        ("etf",), "2015-01-01",
        commission_bps=2.5, min_commission=5.0, stamp_bps=0.0, transfer_bps=0.0,
        note="场内 ETF：佣金万2.5最低5元；无印花税、无过户费（常见券商假设，可按实际调整）",
    ),
    FeeRule(
        ("stock",), "2015-01-01", "2022-04-28",
        commission_bps=2.5, min_commission=5.0, stamp_bps=10.0, transfer_bps=0.2,
        note="A股：卖出印花税千1；过户费万0.2双边（历史区间）",
    ),
    FeeRule(
        ("stock",), "2022-04-29", "2023-08-27",
        commission_bps=2.5, min_commission=5.0, stamp_bps=10.0, transfer_bps=0.1,
        note="A股：2022-04-29起过户费降至万0.1；卖出印花税千1",
    ),
    FeeRule(
        ("stock",), "2023-08-28",
        commission_bps=2.5, min_commission=5.0, stamp_bps=5.0, transfer_bps=0.1,
        note="A股：2023-08-28起卖出印花税减半至万5；过户费万0.1双边",
    ),
)


@dataclass
class FeeBreakdown:
    asset_type: str
    side: str
    trade_date: str
    notional: float
    commission: float = 0.0
    stamp_duty: float = 0.0
    transfer_fee: float = 0.0
    total: float = 0.0
    rule: FeeRule | None = None

    def to_dict(self):
        d = {
            "asset_type": self.asset_type,
            "side": self.side,
            "trade_date": self.trade_date,
            "notional": self.notional,
            "commission": self.commission,
            "stamp_duty": self.stamp_duty,
            "transfer_fee": self.transfer_fee,
            "total": self.total,
        }
        if self.rule is not None:
            d["rule_effective_from"] = self.rule.effective_from
        return d


@dataclass
class FeeSchedule:
    rules: tuple = DEFAULT_FEE_RULES

    def __post_init__(self):
        self.rules = tuple(self.rules)
        if not self.rules:
            raise ValueError("费用规则不能为空")

    def rule_for(self, asset_type, trade_date):
        asset = str(asset_type).lower()
        matches = [r for r in self.rules if r.applies_to(asset, trade_date)]
        if not matches:
            raise ValueError(f"没有适用于 {asset} 于 {trade_date} 的费用规则")
        matches.sort(key=lambda r: (r.effective_from, r.effective_to or "9999-12-31"))
        return matches[-1]

    def fees_for(self, side, asset_type, trade_date, notional):
        """计算费用；返回 FeeBreakdown，金额保留 2 位。"""
        side = str(side).lower()
        if side not in ("buy", "sell"):
            raise ValueError("side 只能是 buy 或 sell")
        notional = float(notional)
        if notional < 0:
            raise ValueError("成交额不能为负")
        rule = self.rule_for(asset_type, trade_date)
        if notional == 0:
            return FeeBreakdown(
                asset_type=str(asset_type).lower(), side=side, trade_date=_norm_date(trade_date),
                notional=0.0, rule=rule,
            )
        commission = max(rule.min_commission, _bps(notional, rule.commission_bps))
        stamp = _bps(notional, rule.stamp_bps) if side == "sell" else 0.0
        transfer = _bps(notional, rule.transfer_bps)
        commission = _money(commission)
        stamp = _money(stamp)
        transfer = _money(transfer)
        return FeeBreakdown(
            asset_type=str(asset_type).lower(), side=side, trade_date=_norm_date(trade_date),
            notional=notional, commission=commission, stamp_duty=stamp,
            transfer_fee=transfer, total=_money(commission + stamp + transfer), rule=rule,
        )

    def to_dicts(self):
        return [r.to_dict() for r in self.rules]

    @classmethod
    def from_dict(cls, data):
        rules = data.get("rules", data) if isinstance(data, dict) else data
        if not isinstance(rules, list) or not rules:
            raise ValueError("费用配置必须包含非空 rules 列表")
        parsed = []
        for item in rules:
            if not isinstance(item, dict):
                raise ValueError("每条费用规则必须为对象")
            parsed.append(FeeRule(
                asset_types=item.get("asset_types") or item.get("asset_type") or [],
                effective_from=item["effective_from"],
                effective_to=item.get("effective_to"),
                commission_bps=item.get("commission_bps", 2.5),
                min_commission=item.get("min_commission", 5.0),
                stamp_bps=item.get("stamp_bps", 0.0),
                transfer_bps=item.get("transfer_bps", 0.0),
                note=item.get("note", ""),
            ))
        return cls(tuple(parsed))

    @classmethod
    def from_json(cls, path):
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


@dataclass
class CostModel:
    fee_schedule: FeeSchedule = field(default_factory=FeeSchedule)
    slippage_bps: float = 5.0

    def __post_init__(self):
        self.slippage_bps = float(self.slippage_bps)
        if self.slippage_bps < 0:
            raise ValueError("slippage_bps 不能为负")

    def fees_for(self, side, asset_type, trade_date, notional):
        return self.fee_schedule.fees_for(side, asset_type, trade_date, notional)

    def slipped_price(self, side, open_price, high=None, low=None,
                      limit_up=None, limit_down=None):
        """在开盘价上施加不利滑点，且不越过日内高低价/涨跌停。

        注意：这里只做价格估计；是否因涨跌停/停牌无法成交由执行层判断。
        """
        side = str(side).lower()
        if side not in ("buy", "sell"):
            raise ValueError("side 只能是 buy 或 sell")
        op = float(open_price)
        k = self.slippage_bps / 10000.0
        if side == "buy":
            p = op * (1.0 + k)
            if high is not None:
                p = min(p, float(high))
            if limit_up is not None:
                p = min(p, float(limit_up))
            return max(p, op)
        p = op * (1.0 - k)
        if low is not None:
            p = max(p, float(low))
        if limit_down is not None:
            p = max(p, float(limit_down))
        return min(p, op)


DEFAULT_FEE_SCHEDULE = FeeSchedule(DEFAULT_FEE_RULES)


def load_fee_schedule(path):
    return FeeSchedule.from_json(path)


__all__ = [
    "FeeRule", "FeeBreakdown", "FeeSchedule", "CostModel",
    "DEFAULT_FEE_RULES", "DEFAULT_FEE_SCHEDULE", "load_fee_schedule",
]
