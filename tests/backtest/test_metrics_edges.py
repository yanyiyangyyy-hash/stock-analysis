# -*- coding: utf-8 -*-
"""阶段9 回测单元测试：指标边界、K线清洗、费用配置。"""
import json
import math
import tempfile
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401

from backtest import costs, engine, metrics


class MetricsEdgeTests(unittest.TestCase):
    def test_empty_curve_and_invalid_annual_days(self):
        result = metrics.compute_metrics([], risk_free_rate=0.02)
        self.assertEqual(result["n_periods"], 0)
        self.assertEqual(result["trade_count"], 0)
        self.assertEqual(result["fill_count"], 0)
        self.assertIsNone(result["total_return"])
        self.assertEqual(result["risk_free_rate"], 0.02)
        self.assertEqual(result["annual_days"], 252)
        with self.assertRaises(ValueError):
            metrics.compute_metrics([{"date": "2026-01-01", "equity": 100}],
                                    annual_days=0)
        with self.assertRaises(ValueError):
            metrics.compute_metrics([], annual_days=-1)

    def test_curve_trades_and_benchmark(self):
        curve = [
            {"date": "2026-01-01", "equity": 100.0},
            {"date": "2026-01-02", "equity": 110.0},
            {"date": "2026-01-03", "equity": 99.0},
        ]
        result = metrics.compute_metrics(
            curve, closed_trades=[{"pnl": 10}, {"pnl": -5}],
            fills=[{"notional": 1030}], initial_cash=100,
            benchmark_curve=[{"date": "2026-01-01", "equity": 100},
                             {"date": "2026-01-03", "equity": 105}])
        self.assertAlmostEqual(result["total_return"], -0.01)
        self.assertAlmostEqual(
            result["annualized_return"], 0.99 ** 126 - 1.0, places=6)
        self.assertAlmostEqual(result["max_drawdown"], -0.1)
        self.assertAlmostEqual(result["turnover"], 10.0)
        self.assertAlmostEqual(result["win_rate"], 0.5)
        self.assertAlmostEqual(result["average_win"], 10.0)
        self.assertAlmostEqual(result["average_loss"], -5.0)
        self.assertAlmostEqual(result["profit_loss_ratio"], 2.0)
        self.assertAlmostEqual(result["benchmark_return"], 0.05)
        self.assertAlmostEqual(result["excess_return"], -0.06)
        self.assertTrue(math.isfinite(result["annualized_volatility"]))
        self.assertIsNotNone(result["sharpe"])
        self.assertEqual(result["peak_date"], "2026-01-02")
        self.assertEqual(result["trough_date"], "2026-01-03")


class BarsFromRowsTests(unittest.TestCase):
    def test_clean_sort_dedupe_and_invalid_rows(self):
        rows = [
            {"date": "2026-01-03", "open": 10, "high": 12, "low": 9,
             "close": 11, "volume": 2},
            {"date": "2026-01-01", "open": 10, "high": 12, "low": 9,
             "close": 10, "vol": 1},
            {"date": "2026-01-02", "open": 10, "high": 11, "low": 9,
             "close": 10, "volume": 1},
            {"date": "2026-01-01", "open": 10, "high": 13, "low": 9,
             "close": 12, "volume": -5},
            {"open": 10, "high": 11, "low": 9, "close": 10, "volume": 1},
            {"date": "2026-01-04", "open": 10, "high": 8, "low": 9,
             "close": 10, "volume": 1},
            {"date": "2026-01-05", "open": -1, "high": 11, "low": 9,
             "close": 10, "volume": 1},
        ]
        bars = engine.bars_from_rows(rows, volume_multiplier=100)
        self.assertEqual([b.date for b in bars],
                         ["2026-01-01", "2026-01-02", "2026-01-03"])
        self.assertEqual(bars[0].close, 12)
        self.assertIsNone(bars[0].volume)
        self.assertEqual(bars[1].volume, 100)
        self.assertEqual(bars[2].volume, 200)

    def test_empty_rows(self):
        self.assertEqual(engine.bars_from_rows([]), [])


class FeeScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fees.json"

    def test_load_and_apply_rules(self):
        self.path.write_text(json.dumps({"rules": [{
            "asset_types": ["stock"], "effective_from": "2026-01-01",
            "commission_bps": 2.5, "min_commission": 5.0,
            "stamp_bps": 5.0, "transfer_bps": 0.1,
        }]}), encoding="utf-8")
        schedule = costs.load_fee_schedule(self.path)
        self.assertEqual(schedule.rules[0].asset_types, ("stock",))
        buy = schedule.fees_for("buy", "stock", "2026-02-01", 10000)
        self.assertEqual((buy.commission, buy.stamp_duty, buy.transfer_fee),
                         (5.0, 0.0, 0.1))
        self.assertEqual(buy.total, 5.1)
        sell = schedule.fees_for("sell", "stock", "2026-02-01", 10000)
        self.assertEqual((sell.commission, sell.stamp_duty, sell.transfer_fee),
                         (5.0, 5.0, 0.1))
        self.assertEqual(sell.total, 10.1)
        zero = schedule.fees_for("buy", "stock", "2026-02-01", 0)
        self.assertEqual(zero.total, 0.0)
        with self.assertRaises(ValueError):
            schedule.fees_for("buy", "stock", "2020-01-01", 10000)
        with self.assertRaises(ValueError):
            schedule.fees_for("hold", "stock", "2026-02-01", 10000)

    def test_empty_rules_rejected(self):
        self.path.write_text(json.dumps({"rules": []}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "非空 rules"):
            costs.load_fee_schedule(self.path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
