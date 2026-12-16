# -*- coding: utf-8 -*-
"""测试启动引导：固定项目路径与隔离配置。

所有离线测试都通过环境变量 STOCK_CONFIG 指向仓库内 config.example.json，
避免读取或写入开发者本地的 config.json。测试可再使用 mock.patch.dict 临时覆盖。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("STOCK_CONFIG", str(ROOT / "config.example.json"))
