# -*- coding: utf-8 -*-
"""阶段9 单元测试：市场温度、板块 RS、历史相似与趋势指标。"""
import json
import math
import sqlite3
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401

from core import analysis, events, indicators
from data import database


def _memory_db():
    conn = sqlite3.connect(":memory:")
    conn.executescript(database._SCHEMA)
    return conn


class TemperatureTests(unittest.TestCase):
    def test_score_formula_and_bounds(self):
        self.assertEqual(analysis.temperature_score(100, 120, 0, 25000, 600), 100.0)
        self.assertEqual(analysis.temperature_score(0, 0, 50, 0, -100), 0.0)
        self.assertEqual(analysis.temperature_score(50, 10, 0, 12500, 300), 37.5)
        self.assertEqual(analysis.temperature_score(100, 1000, 0, 50000, 99999), 100.0)

    def test_label_thresholds(self):
        self.assertEqual(analysis.temperature_label(75), "过热")
        self.assertEqual(analysis.temperature_label(60), "偏热")
        self.assertEqual(analysis.temperature_label(40), "中性")
        self.assertEqual(analysis.temperature_label(25), "偏冷")
        self.assertEqual(analysis.temperature_label(24.9), "冰点")

    def test_market_temperature_from_snapshot(self):
        conn = _memory_db()
        self.addCleanup(conn.close)
        rows = [
            ("2026-12-16", "stock", "600001", "甲", 10.0, 1000, 10.0, "{}"),
            ("2026-12-16", "stock", "600002", "乙", 20.0, 1000, 10.0, "{}"),
            ("2026-12-16", "stock", "600003", "丙", -10.0, 1000, 10.0, "{}"),
            ("2026-12-16", "stock", "600004", "丁", 1.0, 1000, 10.0, "{}"),
        ]
        conn.executemany(
            "INSERT INTO snapshot(date,type,code,name,pct,amount,main_inflow,extra) "
            "VALUES(?,?,?,?,?,?,?,?)", rows)
        temp = analysis.market_temperature(conn)
        self.assertIsNotNone(temp)
        self.assertEqual(temp["date"], "2026-12-16")
        self.assertEqual(temp["total"], 4)
        self.assertEqual(temp["up"], 3)
        self.assertEqual(temp["down"], 1)
        self.assertEqual(temp["limit_up"], 2)
        self.assertEqual(temp["limit_down"], 1)
        self.assertEqual(temp["total_amount"], 4000)
        self.assertEqual(temp["main_inflow"], 40)
        self.assertEqual(temp["score"], 34.1)
        self.assertEqual(analysis.temperature_label(temp["score"]), "偏冷")
        self.assertEqual(temp["buckets"], {5: 2, -5: 1, 0: 1})

    def test_market_temperature_empty(self):
        conn = _memory_db()
        self.addCleanup(conn.close)
        self.assertIsNone(analysis.market_temperature(conn))


class BoardRsAndHistoryTests(unittest.TestCase):
    def test_board_rs_rank_z_and_pct5(self):
        conn = _memory_db()
        self.addCleanup(conn.close)
        conn.executemany(
            "INSERT INTO snapshot(date,type,code,name,pct,amount,extra) VALUES(?,?,?,?,?,?,?)",
            [
                ("2026-12-16", "board", "BK1", "板块一", 3.0, 100, json.dumps(
                    {"up": 10, "down": 2, "leader": "甲", "leader_pct": 5.2})),
                ("2026-12-16", "board", "BK2", "板块二", -1.0, 80, "{}"),
            ])
        conn.executemany(
            "INSERT INTO kline(symbol,date,close) VALUES(?,?,?)",
            [("board:BK1", f"2026-12-{d:02d}", 100 + i)
             for i, d in enumerate(range(10, 16))])
        rows = analysis.board_rs(conn, {"BK1"})
        self.assertEqual(len(rows), 1)
        item = rows[0]
        self.assertEqual(item["code"], "BK1")
        self.assertEqual(item["rank"], 1)
        self.assertEqual(item["total"], 2)
        self.assertAlmostEqual(item["z"], 1.0, places=9)
        self.assertAlmostEqual(item["pct5"], 5.0, places=9)
        self.assertIsNone(item["pct20"])
        self.assertEqual(item["up_cnt"], 10)
        self.assertEqual(item["leader"], "甲")

    def test_history_stats_insufficient_and_similar(self):
        conn = _memory_db()
        self.addCleanup(conn.close)
        conn.executemany(
            "INSERT INTO kline(symbol,date,close) VALUES(?,?,?)",
            [("stock:600001", f"2026-01-{i:02d}", 10 + i) for i in range(1, 35)])
        short = analysis.history_stats(conn, "stock:600001")
        self.assertEqual(short, {"n": 34, "similar": []})

        closes = [100 + 10 * math.sin(i / 2.0) + i * 0.2 for i in range(50)]
        conn.executemany(
            "INSERT INTO kline(symbol,date,close) VALUES(?,?,?)",
            [("stock:600001", f"2026-02-{i + 1:02d}", c) for i, c in enumerate(closes)]
            + [("stock:600001", f"2026-03-{i + 1:02d}", 50 + i) for i in range(16)])
        long = analysis.history_stats(conn, "stock:600001")
        self.assertGreater(long["n"], 40)
        self.assertTrue(long["similar"])
        self.assertEqual(len(long["similar"]), 5)
        self.assertIn("fwd_avg", long)
        self.assertEqual(
            set(long["pct5_dist"].keys()), {"mean", "p50", "p90", "p10"})


class IndicatorTests(unittest.TestCase):
    def test_trend_state(self):
        self.assertEqual(indicators.trend_state([]), ("数据不足", None))
        self.assertEqual(indicators.trend_state(list(range(1, 26))), ("多头排列", 2))
        self.assertEqual(indicators.trend_state(list(range(25, 0, -1))), ("空头排列", -2))
        self.assertEqual(indicators.trend_state([10.0] * 25), ("纠缠", 0))

    def test_similar_windows_order_and_length(self):
        self.assertEqual(indicators.similar_windows([1, 2, 3]), [])
        closes = [100 + 10 * math.sin(i / 2.0) + i * 0.2 for i in range(50)]
        rows = indicators.similar_windows(closes)
        self.assertTrue(rows)
        self.assertLessEqual(len(rows), 5)
        self.assertEqual([r["corr"] for r in rows],
                         sorted((r["corr"] for r in rows), reverse=True))
        for row in rows:
            self.assertIn("start_idx", row)
            self.assertIn("fwd_pct", row)

    def test_theme_reactions_uses_cached_kline(self):
        with mock.patch("core.events.data.fetch_kline",
                        return_value=[{"close": 100.0}, {"close": 110.0}]):
            rows = events.theme_reactions(None, "半导体")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["theme"], "半导体")
        self.assertEqual(rows[0]["avg_pct"], 10.0)
        self.assertEqual(rows[0]["min"], 10.0)
        self.assertGreaterEqual(rows[0]["sample"], 1)

    def test_theme_reactions_unknown_or_empty(self):
        self.assertEqual(events.theme_reactions(None, ""), [])
        self.assertEqual(events.theme_reactions(None, "不存在的主题"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
