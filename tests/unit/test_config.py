# -*- coding: utf-8 -*-
"""阶段9 单元测试：配置路径与测试隔离开关。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401
from tests._bootstrap import ROOT

from automation.config import resolve_path, safe_name
from data import database


class PathResolutionTests(unittest.TestCase):
    def test_relative_default_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(resolve_path("", "data/x.db", root=root), root / "data/x.db")
            self.assertEqual(resolve_path("logs/run.log", "x", root=root),
                             root / "logs/run.log")
            absolute = root / "absolute" / "a.json"
            self.assertEqual(resolve_path(str(absolute), "x", root=root), absolute)

    def test_safe_name_strips_unsafe_characters(self):
        self.assertEqual(safe_name("etf:510300/2026-12-16"), "etf_510300_2026-12-16")
        self.assertEqual(safe_name("***"), "run")
        self.assertLessEqual(len(safe_name("a" * 200)), 80)


class ConfigIsolationTests(unittest.TestCase):
    def test_env_config_relative_and_absolute(self):
        with mock.patch.dict(os.environ, {"STOCK_CONFIG": "config.example.json"}):
            self.assertEqual(Path(database.cfg_path()).resolve(),
                             (ROOT / "config.example.json").resolve())
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom.json"
            with mock.patch.dict(os.environ, {"STOCK_CONFIG": str(custom)}):
                self.assertEqual(Path(database.cfg_path()), custom)

    def test_bootstrap_points_to_example_config(self):
        self.assertEqual(Path(os.environ["STOCK_CONFIG"]).resolve(),
                         (ROOT / "config.example.json").resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
