# -*- coding: utf-8 -*-
"""阶段10 单元测试：项目文档与版本口径一致性。"""
import unittest

from tests import _bootstrap  # noqa: F401
from tests._bootstrap import ROOT


REQUIRED_DOCS = [
    "CHANGELOG.md",
    "docs/PROJECT_AUDIT.md",
    "docs/ARCHITECTURE.md",
    "docs/DATA_DICTIONARY.md",
    "docs/BACKTEST_GUIDE.md",
    "docs/STRATEGY_VALIDATION.md",
    "docs/DEVELOPMENT.md",
]

README_SECTIONS = [
    "Features",
    "Architecture",
    "Requirements",
    "Installation",
    "Usage",
    "Configuration",
    "Data Sources",
    "Testing",
    "Risk Disclaimer",
]


class DocumentationTests(unittest.TestCase):
    def _read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_required_documents_exist(self):
        for relative in REQUIRED_DOCS:
            path = ROOT / relative
            self.assertTrue(path.is_file(), f"缺少文档：{relative}")
            self.assertGreater(path.stat().st_size, 1000, f"文档过短：{relative}")

    def test_readme_required_sections(self):
        readme = self._read("README.md")
        headings = [line for line in readme.splitlines() if line.startswith("## ")]
        joined = "\n".join(headings)
        for title in README_SECTIONS:
            self.assertIn(title, joined, f"README 缺少章节：{title}")

    def test_readme_indexes_all_documents(self):
        readme = self._read("README.md")
        for relative in REQUIRED_DOCS:
            if relative == "CHANGELOG.md":
                self.assertIn("CHANGELOG.md", readme)
            else:
                self.assertIn(relative, readme)

    def test_documents_have_title_and_substance(self):
        for relative in REQUIRED_DOCS + ["README.md"]:
            text = self._read(relative)
            self.assertTrue(text.lstrip().startswith("# "), f"缺少一级标题：{relative}")
            self.assertGreater(len(text), 2000, f"文档内容过少：{relative}")

    def test_version_and_changelog_consistent(self):
        version = self._read("VERSION").strip()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(version, "2.0.0")
        changelog = self._read("CHANGELOG.md")
        self.assertRegex(changelog, r"(?m)^## v2\.0\.0[（(]2026-12-16[）)]", "更新日志缺少当前版本标题")
        readme = self._read("README.md")
        self.assertIn(version, readme)
        server = self._read("web/server.py")
        self.assertIn(f'server_version = "StockAnalysisWeb/{version}"', server, "Web 服务版本头与 VERSION 不一致")

    def test_architecture_and_data_dictionary_cover_core_terms(self):
        architecture = self._read("docs/ARCHITECTURE.md")
        for term in ["SQLite", "compose", "automation", "回测"]:
            self.assertIn(term, architecture, f"架构文档缺少核心内容：{term}")
        dictionary = self._read("docs/DATA_DICTIONARY.md")
        for term in ["market.db", "automation.db", "kline", "snapshot", "ledger"]:
            self.assertIn(term, dictionary, f"数据字典缺少核心表/库：{term}")


if __name__ == "__main__":
    unittest.main()
