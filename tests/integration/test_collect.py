# -*- coding: utf-8 -*-
"""阶段9 集成测试：离线数据库 → compose.collect → 报告生成。"""
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401

from core import compose
from data import database, repository
from render import docx_builder

INDEX_CODES = ("sh000001", "sz399001", "sz399006", "sh000688", "sh000300")


def _series(start, count, base, step=2.0):
    rows = []
    for i in range(count):
        d = (date(2026, 9, 1) + timedelta(days=start + i)).isoformat()
        close = base + i * step + (i % 5)
        rows.append({
            "date": d, "open": close - 0.5, "close": close,
            "high": close + 1.0, "low": close - 1.5, "vol": 1000 + i,
            "amount": 100000.0 + i, "pct": 0.1,
        })
    return rows


def _seed(db_path):
    conn = database.connect(db_path)
    try:
        start = date(2026, 9, 1)
        latest = (start + timedelta(days=129)).isoformat()
        for code in INDEX_CODES:
            repository.write_kline(conn, "idx", code, _series(0, 130, 3000.0),
                                   source="fixture")
        repository.write_kline(conn, "etf", "510300", _series(60, 70, 4.0, 0.01),
                               source="fixture")
        for code in ("BK1036", "BK1325", "BK0473"):
            repository.write_kline(conn, "board", code, _series(124, 6, 1000.0, 0.5),
                                   source="fixture")
        snapshots = [
            (latest, "stock", "600519", "贵州茅台", 1500.0, 10.0, 100.0, 20.0,
             "{}", "fixture"),
            (latest, "stock", "000001", "平安银行", 10.0, -10.0, 50.0, -5.0,
             "{}", "fixture"),
            (latest, "stock", "300750", "宁德时代", 200.0, 1.0, 30.0, 2.0,
             "{}", "fixture"),
            (latest, "board", "BK1036", "半导体", 2.5, 500.0, 0.0, None,
             json.dumps({"up": 30, "down": 5, "leader": "甲", "leader_pct": 9.0},
                        ensure_ascii=False), "fixture"),
            (latest, "board", "BK1325", "半导体设备", 1.0, 200.0, 0.0, None,
             "{}", "fixture"),
            (latest, "board", "BK0473", "券商", -0.5, 300.0, 0.0, None,
             "{}", "fixture"),
        ]
        conn.executemany(
            "INSERT OR REPLACE INTO snapshot(date,type,code,name,price,pct,amount,"
            "main_inflow,extra,source) VALUES(?,?,?,?,?,?,?,?,?,?)", snapshots)
        conn.commit()
    finally:
        conn.close()


class CollectIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "market.db"
        _seed(self.db_path)
        self.connections = []
        self.connector = mock.patch(
            "core.store.connect", side_effect=self._connect)
        self.connector.start()
        self.addCleanup(self.connector.stop)
        self.no_network = mock.patch(
            "data.repository.gateway.kline",
            side_effect=AssertionError("集成测试禁止访问网络"))
        self.no_network.start()
        self.addCleanup(self.no_network.stop)

    def _connect(self):
        conn = database.connect(self.db_path)
        self.connections.append(conn)
        return conn

    def tearDown(self):
        for conn in self.connections:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def test_etf_collect_and_docx_build(self):
        facts = compose.collect(compose.resolve_target("etf:510300"), depth="quick")
        self.assertEqual(facts["meta"]["typ"], "etf")
        self.assertEqual(len(facts["target"]["kline"]), 60)
        self.assertIsNotNone(facts["target"]["indicators"].get("last"))
        self.assertIsNotNone(facts["market"]["temperature"])
        self.assertEqual(facts["market"]["temperature"]["total"], 3)
        self.assertTrue(facts["theme"]["rows"])
        self.assertTrue(any(r["name"] == "半导体" for r in facts["theme"]["rows"]))
        self.assertIn("indicators", facts["target"])
        self.assertEqual(facts["errors"], [])

        chart_dir = Path(self.tmp.name) / "charts"
        out = Path(self.tmp.name) / "report.docx"
        docx_builder.build_docx(facts, str(out), chart_dir)
        self.assertTrue(out.exists())
        self.assertGreater(out.stat().st_size, 10000)
        self.assertTrue((chart_dir / "gauge.png").exists())
        self.assertTrue((chart_dir / "buckets.png").exists())
        self.assertTrue(any(chart_dir.glob("*.png")))

    def test_market_collect_all_indices(self):
        facts = compose.collect(compose.resolve_target("market"), depth="quick")
        self.assertEqual(facts["meta"]["typ"], "market")
        rows = facts["market"]["idx_rows"]
        self.assertEqual(len(rows), 5)
        self.assertEqual({r["code"] for r in rows}, set(INDEX_CODES))
        for row in rows:
            self.assertEqual(len(row["kline"]), 120)
            self.assertIsNotNone(row["indicators"].get("last"))
        self.assertEqual(facts["market"]["temperature"]["total"], 3)
        self.assertEqual(facts["errors"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
