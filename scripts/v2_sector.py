#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""W8 日报接入块：今日涨幅前 N 行业板块（投研分析台 v2 数据源）。
输出 JSON：{"asof","sh_pct","boards":[{code,name,pct,amount,turnover,main_inflow,
leader,leader_pct,leader_lbc}]}
供外部调用方以子进程方式调用（例如日报工具，10s 超时）；东财不可用时非零退出（调用方降级）。"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import sources  # noqa: E402


def main():
    topn = 3
    for a in sys.argv[1:]:
        if a.startswith("--topn="):
            topn = int(a.split("=")[1])
    boards = sources.fetch_board_list("industry", topn=topn, tries=2)
    sh_pct = None
    try:
        sh_pct = sources.fetch_quote_em("idx", "sh000001", tries=2).get("pct")
    except Exception:  # noqa: BLE001
        pass
    out = {
        "asof": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sh_pct": sh_pct,
        "boards": [{
            "code": b.get("code"), "name": b.get("name"),
            "pct": b.get("pct"), "amount": b.get("amount"),
            "turnover": b.get("turnover"), "main_inflow": b.get("main_inflow"),
            "leader": b.get("leader"), "leader_pct": b.get("leader_pct"),
            "leader_lbc": b.get("leader_lbc"),
        } for b in boards],
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
