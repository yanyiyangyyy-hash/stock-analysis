# -*- coding: utf-8 -*-
"""阶段9 回归测试：图表空输入/单点/零轴与报告中文序号。"""
import tempfile
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401

from PIL import Image
from render import charts, docx_builder


class ChartBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_empty_inputs_write_placeholder_images(self):
        cases = [
            ("kline.png", lambda p: charts.kline_chart([], p, title="K")),
            ("bucket.png", lambda p: charts.bucket_chart({}, p, title="B")),
            ("hbar.png", lambda p: charts.hbar_chart([], p, title="H")),
            ("flow.png", lambda p: charts.flow_bar_chart([], p, title="F")),
            ("line.png", lambda p: charts.line_chart(p, [], title="L")),
            ("line_none.png", lambda p: charts.line_chart(
                p, [("A", ["2026-01-01"], [None], (0, 0, 0))], title="L")),
        ]
        for name, call in cases:
            path = self.dir / name
            with self.subTest(name=name):
                result = call(path)
                self.assertEqual(Path(result), path)
                self.assertTrue(path.exists())
                self.assertGreater(path.stat().st_size, 500)
                with Image.open(path) as image:
                    self.assertGreater(image.width, 0)
                    self.assertGreater(image.height, 0)

    def test_single_bar_kline(self):
        path = self.dir / "one.png"
        charts.kline_chart(
            [{"date": "2026-12-16", "open": 100, "close": 101, "high": 103,
              "low": 99, "vol": 10}], path, title="单点")
        self.assertTrue(path.exists())
        self.assertGreater(path.stat().st_size, 500)

    def test_flow_zero_axis_uses_full_range(self):
        path = self.dir / "flow.png"
        charts.flow_bar_chart(
            [{"date": "2026-01-01", "main": -10},
             {"date": "2026-01-02", "main": 20}], path)
        with Image.open(path) as image:
            image = image.convert("RGB")
            ys = [y for y in range(image.height)
                  if image.getpixel((100, y)) == charts.GRID_C]
        self.assertTrue(any(184 <= y <= 189 for y in ys),
                        f"零轴像素行异常：{ys}")


class ChineseNumberTests(unittest.TestCase):
    def test_section_numbers(self):
        expected = {
            1: "一", 10: "十", 11: "十一", 19: "十九", 20: "二十",
            21: "二十一", 99: "九十九", 100: "一百", 105: "一百零五",
            110: "一百一十", 1000: "一千", 1005: "一千零五",
            1010: "一千零一十", 1019: "一千零一十九",
        }
        for number, text in expected.items():
            with self.subTest(number=number):
                self.assertEqual(docx_builder._cn_number(number), text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
