# -*- coding: utf-8 -*-
"""v2.0 事件层（W3）：本地事件库 + 目标匹配 + 主题板块事后表现。"""
import time as _time

from . import data, store


def add_event(conn, ts, title, url="", source="manual", actors="", themes="",
              polarity=0, confidence=None, summary=""):
    """登记一条事件（同 ts+title 幂等），返回事件 id。"""
    cur = conn.execute("SELECT id FROM events WHERE ts=? AND title=?", (ts, title))
    hit = cur.fetchone()
    if hit:
        return hit[0]
    cur = conn.execute(
        "INSERT INTO events(ts,title,url,source,actors,themes,polarity,confidence,"
        "summary,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (ts, title, url, source, actors, themes, polarity, confidence, summary,
         _time.strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    return cur.lastrowid


def list_events(conn, date=None, limit=50):
    """按时间倒序列出事件；date 格式 YYYY-MM-DD。"""
    sql = "SELECT * FROM events"
    args = ()
    if date:
        sql += " WHERE substr(ts,1,10)=?"
        args = (date,)
    sql += " ORDER BY ts DESC LIMIT ?"
    cur = conn.execute(sql, args + (limit,))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def match_events(conn, target_name, code=None, days=90):
    """标题/主题/主体中出现目标名或代码的事件（近 days 天）。"""
    out = []
    for ev in list_events(conn, limit=100):
        hay = " ".join(str(x) for x in
                       (ev.get("title"), ev.get("themes"), ev.get("actors")) if x)
        if (target_name and target_name in hay) or (code and str(code) in hay):
            out.append(ev)
    return out


def theme_reactions(conn, themes, window=5):
    """主题板块在事件后 window 个交易日的平均表现（K 线缓存，不强拉网络）。
    themes: 逗号分隔主题名 → config theme_board_map 的板块。"""
    from . import compose  # 延迟导入避免环
    out = []
    for theme in [t for t in themes.split(",") if t]:
        bks = compose.CFG.get("theme_board_map", {}).get(theme.strip()) or []
        pcts = []
        for bk in bks:
            try:
                kl = data.fetch_kline(conn, "board", bk, window + 1)
            except Exception:  # noqa: BLE001
                kl = []
            if len(kl) >= 2:
                pcts.append(round((kl[-1]["close"] / kl[0]["close"] - 1) * 100, 1))
        if pcts:
            out.append({"theme": theme, "boards": len(bks), "sample": len(pcts),
                        "avg_pct": round(sum(pcts) / len(pcts), 1),
                        "min": min(pcts), "max": max(pcts)})
    return out


def from_news(payload, index=0, themes="", polarity=0, conn=None):
    """P2 事件联动：从 newsfeed/1 载荷（dict 或 items 列表）取第 index 条登记为事件
    （source=news台）。复用 add_event 幂等（同 ts+title 返回已有 id）。
    items 越界或条目缺 title 抛 ValueError。返回事件 id。"""
    if isinstance(payload, dict):
        items = payload.get("items") or []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    if not 0 <= index < len(items):
        raise ValueError(f"news 条目序号越界: index={index}（共 {len(items)} 条）")
    it = items[index] or {}
    title = (it.get("title") or "").strip()
    if not title:
        raise ValueError(f"news 条目缺少 title（index={index}）")
    ts = (it.get("date") or "").strip() or "1970-01-01 00:00"
    if conn is None:
        conn = store.connect()
    return add_event(conn, ts, title, url=it.get("url") or "", source="news台",
                     themes=themes, polarity=polarity,
                     summary=(it.get("summary") or "")[:120])
