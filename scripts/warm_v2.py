#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2 验收预热脚本：东财限流窗口极短时，一次性把依赖数据全部抓进本地
（members 入 cache 表、kline 入 kline 表、quote 入 quote 表），
随后 sector/theme/screen 报告全部吃本地数据，零东财 clist 调用。
用法：python3 scripts/warm_v2.py   # 退出码 0=全部成功，2=部分成功
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import sources, data, store  # noqa: E402

TARGETS = {
    "members_BK0655": lambda: sources.fetch_board_members("BK0655", tries=3),
    "members_BK0710": lambda: sources.fetch_board_members("BK0710", tries=3),
    "kline_BK0655": lambda: data.fetch_kline(store.connect(), "board", "BK0655", n=250),
    "kline_BK0710": lambda: data.fetch_kline(store.connect(), "board", "BK0710", n=250),
    "quote_BK0655": lambda: data.update_quote(store.connect(), "board", "BK0655", tries=3),
    "quote_BK0710": lambda: data.update_quote(store.connect(), "board", "BK0710", tries=3),
    "fflow_BK0655": lambda: sources.fetch_fflow("board", "BK0655", 10, tries=2),
    "fflow_BK0710": lambda: sources.fetch_fflow("board", "BK0710", 10, tries=2),
}

if __name__ == "__main__":
    ok, fail = [], []
    for name, fn in TARGETS.items():
        try:
            r = fn()
            n = len(r) if isinstance(r, (list, dict)) else 1
            print(f"PASS {name} ({n})")
            ok.append(name)
            time.sleep(0.5)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {name} -> {str(e)[:60]}")
            fail.append(name)
    print(f"== {len(ok)}/8 成功；失败: {fail}")
    sys.exit(0 if not fail else (2 if ok else 1))
