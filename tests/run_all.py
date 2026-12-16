# -*- coding: utf-8 -*-
"""阶段9 统一离线测试入口。

运行：
    python tests/run_all.py

行为：
1. 以独立子进程运行阶段1-8的8套既有测试，保留其原始断言与输出格式；
2. 用标准库 unittest 发现并运行阶段9四层测试
   （unit / integration / regression / backtest）；
3. 所有子进程强制使用 config.example.json，不匹配任何真实网络或交易入口；
4. 汇总通过数，任一失败返回非零退出码。不依赖 pytest 或第三方测试库。
"""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_EXAMPLE = ROOT / "config.example.json"
LEGACY_TESTS = [
    "test_v2.py",
    "test_data_layer.py",
    "test_indicators_v3.py",
    "test_backtest.py",
    "test_calibration_v5.py",
    "test_ai_assist.py",
    "test_web.py",
    "test_automation.py",
]
LAYERS = ["unit", "integration", "regression", "backtest"]
LEGACY_RESULT_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*通过\s*$", re.MULTILINE)


def _env():
    env = os.environ.copy()
    env["STOCK_CONFIG"] = str(CONFIG_EXAMPLE)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    return env


def _run_legacy():
    passed = total = 0
    failed = []
    print("=" * 72)
    print("阶段1-8 既有测试（独立子进程）")
    print("=" * 72)
    for name in LEGACY_TESTS:
        test_path = ROOT / "tests" / name
        result = subprocess.run(
            [sys.executable, str(test_path)],
            cwd=str(ROOT),
            env=_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
        matches = LEGACY_RESULT_RE.findall(result.stdout + "\n" + result.stderr)
        if result.returncode != 0 or not matches:
            passed_count = parsed_total = 0
            if matches:
                passed_count, parsed_total = map(int, matches[-1])
            failed.append(name)
            print(f"[FAIL] {name}（退出码 {result.returncode}）")
            print(result.stdout[-4000:])
            print(result.stderr[-4000:])
        else:
            passed_count, parsed_total = map(int, matches[-1])
            if passed_count != parsed_total:
                failed.append(name)
                print(f"[FAIL] {name}：{passed_count}/{parsed_total} 通过")
            else:
                print(f"[PASS] {name}：{passed_count}/{parsed_total} 通过")
        total += parsed_total
        passed += passed_count
    return passed, total, failed


def _run_layers():
    print("\n" + "=" * 72)
    print("阶段9 分层测试（unittest）")
    print("=" * 72)
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for layer in LAYERS:
        layer_dir = ROOT / "tests" / layer
        if not layer_dir.is_dir():
            continue
        suite.addTests(loader.discover(
            start_dir=str(layer_dir),
            pattern="test_*.py",
            top_level_dir=str(ROOT),
        ))
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stdout)
    result = runner.run(suite)
    failed = len(result.failures) + len(result.errors)
    skipped = len(result.skipped)
    bad_tests = [case.id() for case, _ in result.failures + result.errors]
    passed = result.testsRun - failed - skipped
    return passed, result.testsRun - skipped, failed + (1 if result.testsRun == 0 else 0), bad_tests


def main():
    os.environ["STOCK_CONFIG"] = str(CONFIG_EXAMPLE)
    sys.path.insert(0, str(ROOT))
    legacy_passed, legacy_total, legacy_failed = _run_legacy()
    layer_passed, layer_total, layer_failed, bad_tests = _run_layers()
    print("\n" + "=" * 72)
    print("阶段9 汇总")
    print(f"既有测试：{legacy_passed}/{legacy_total} 通过")
    print(f"分层测试：{layer_passed}/{layer_total} 通过")
    print(f"合计：{legacy_passed + layer_passed}/{legacy_total + layer_total} 通过")
    if legacy_failed:
        print("失败套件：" + "、".join(legacy_failed))
    if bad_tests:
        print("失败用例：" + "、".join(bad_tests))
    if layer_failed and not bad_tests and layer_total == 0:
        print("未发现任何阶段9分层测试")
    print("=" * 72)
    return 0 if (not legacy_failed and legacy_passed == legacy_total
                 and layer_failed == 0 and layer_passed == layer_total) else 1


if __name__ == "__main__":
    sys.exit(main())
