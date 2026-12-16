# -*- coding: utf-8 -*-
"""阶段9 回归测试：目标解析与 CLI 边界错误。"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401
from tests._bootstrap import ROOT

import desk
from core import compose


class ResolveTargetTests(unittest.TestCase):
    def test_valid_targets(self):
        self.assertEqual(compose.resolve_target("market")["typ"], "market")
        self.assertEqual(compose.resolve_target("portfolio")["name"], "持仓组合")
        etf = compose.resolve_target("etf:510300")
        self.assertEqual((etf["typ"], etf["code"]), ("etf", "510300"))
        stock = compose.resolve_target("stock:600519")
        self.assertEqual((stock["typ"], stock["code"]), ("stock", "600519"))
        idx = compose.resolve_target("idx:sh000001")
        self.assertEqual((idx["typ"], idx["name"]), ("idx", "上证指数"))
        cmp_ = compose.resolve_target("compare:etf:510300")
        self.assertEqual((cmp_["typ"], cmp_["sub"], cmp_["code"]),
                         ("compare", "etf", "510300"))
        self.assertTrue(cmp_["name"].endswith("同类对比"))
        sector = compose.resolve_target("sector:网络安全")
        self.assertEqual(sector["name"], "板块·网络安全")
        theme = compose.resolve_target("theme:量子科技")
        self.assertEqual(theme["name"], "主题·量子科技")

    def test_invalid_targets(self):
        bad = [
            "", "   ", "market:extra", "portfolio:extra", "etf:", "etf",
            "foo:123", "compare:etf", "compare:foo:1", "compare:etf:",
            "sector:", "sector:网络安全:extra", "theme:量子科技:extra",
            "etf:510300:extra",
        ]
        for spec in bad:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError):
                    compose.resolve_target(spec)
        with self.assertRaises(ValueError):
            compose.resolve_target(None)


class DeskParseTargetTests(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(desk._parse_target("etf:510300"), ("etf", "510300"))
        self.assertEqual(desk._parse_target("510300"), ("etf", "510300"))
        self.assertEqual(desk._parse_target("600519"), ("stock", "600519"))
        for value in ("", "abc", "12345", ":510300", "etf:", "etf:510300:extra"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    desk._parse_target(value)


class CliErrorTests(unittest.TestCase):
    def _run(self, *args):
        env = os.environ.copy()
        env["STOCK_CONFIG"] = str(ROOT / "config.example.json")
        env["PYTHONPATH"] = str(ROOT) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(ROOT / "desk.py"), *args],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)

    def test_event_requires_subcommand(self):
        result = self._run("event")
        self.assertEqual(result.returncode, 2)
        self.assertIn("ev_cmd", result.stderr)
        self.assertIn("required", result.stderr)

    def test_probe_invalid_target(self):
        result = self._run("probe", "--target", "etf:")
        self.assertEqual(result.returncode, 2)
        self.assertIn("probe 失败", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_run_invalid_target(self):
        result = self._run("run", "--target", "market:extra", "--depth", "quick",
                           "--no-news")
        self.assertEqual(result.returncode, 2)
        self.assertIn("不接受附加参数", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
