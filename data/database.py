#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SQLite 数据库层：统一结构、连接参数与版本化迁移。

v2.x 数据标准（与既有库兼容，迁移为 ALTER TABLE ADD COLUMN；schema 版本独立见于 SCHEMA_VERSION）：
- kline 增加 source / adjustment / fetched_at
- snapshot / quote 增加 source / fetched_at
- 新增 quality_reports（数据质量报告）与 fetch_log（数据源尝试日志）

字段映射说明：数据库沿用历史列名 date（=规范 trade_date）、vol（=规范 volume），
其余规范字段（open/high/low/close/amount/source/adjustment/fetched_at）与
data/normalization.py 输出一一对应。
"""
import json
import os
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "market.db"
SCHEMA_VERSION = 3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kline(
  symbol TEXT NOT NULL,            -- 如 etf:159801 / stock:600584 / idx:sh000001 / board:BK1036
  date   TEXT NOT NULL,            -- 规范 trade_date（YYYY-MM-DD）
  open REAL, close REAL, high REAL, low REAL,
  vol REAL, amount REAL, pct REAL,
  source TEXT DEFAULT '',          -- eastmoney / tencent / sina / legacy
  adjustment TEXT DEFAULT 'qfq',   -- qfq / hfq / none
  fetched_at TEXT DEFAULT '',
  PRIMARY KEY(symbol, date)
);
CREATE TABLE IF NOT EXISTS snapshot(
  date TEXT NOT NULL,              -- YYYY-MM-DD
  type TEXT NOT NULL,              -- stock / etf / board
  code TEXT NOT NULL,
  name TEXT, price REAL, pct REAL, volume REAL, amount REAL,
  turnover REAL, pe REAL, pb REAL, mktcap REAL, nmc REAL,
  main_inflow REAL, extra TEXT,
  source TEXT DEFAULT '', fetched_at TEXT DEFAULT '',
  PRIMARY KEY(date, type, code)
);
CREATE TABLE IF NOT EXISTS quote(
  date TEXT NOT NULL, type TEXT NOT NULL, code TEXT NOT NULL,
  name TEXT, price REAL, prev_close REAL, open REAL, high REAL, low REAL,
  pct REAL, iopv REAL, premium REAL, size REAL,
  data TEXT, ts TEXT,
  source TEXT DEFAULT '', fetched_at TEXT DEFAULT '',
  PRIMARY KEY(date, type, code)
);
CREATE TABLE IF NOT EXISTS ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created TEXT NOT NULL, horizon TEXT, target TEXT NOT NULL,
  stance TEXT NOT NULL,            -- 看多 / 看空 / 中性
  conditions TEXT,                 -- 成立条件
  invalidation TEXT,               -- 失效条件
  ref_price REAL, settle_date TEXT,
  status TEXT DEFAULT 'open',      -- open / settled
  settle_price REAL, result TEXT, note TEXT,
  rules TEXT,                      -- v2.0 规则明细 [{name,side}]，供 calibrate
  ref_date TEXT,                   -- 参考价所属交易日（决策时点）
  regime TEXT,                     -- 决策时目标所处市场状态（阶段3 regime）
  ret_pct REAL,                    -- 结算收益率（%）
  settle_source TEXT,              -- kline_close / sector_daily_close
  settled_at TEXT,                 -- 实际结算处理时间
  settle_state TEXT DEFAULT ''     -- 结算状态：pending / settled / data_missing
);
CREATE TABLE IF NOT EXISTS cache(
  key TEXT PRIMARY KEY, value TEXT, ts REAL
);
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS sector_daily(
  sector_code TEXT NOT NULL,        -- BKxxxx
  name TEXT, typ TEXT,              -- industry / concept
  date TEXT NOT NULL,
  open REAL, high REAL, low REAL, close REAL,
  pct REAL, amount REAL, turnover REAL, main_inflow REAL,
  up_cnt INTEGER, down_cnt INTEGER,
  leader TEXT, leader_code TEXT, leader_pct REAL, leader_lbc INTEGER,
  PRIMARY KEY(sector_code, date)
);
CREATE TABLE IF NOT EXISTS sector_members(
  sector_code TEXT NOT NULL, stock_code TEXT NOT NULL,
  name TEXT, weight REAL, in_date TEXT, out_date TEXT,
  PRIMARY KEY(sector_code, stock_code)
);
CREATE TABLE IF NOT EXISTS concept_tags(
  stock_code TEXT NOT NULL, tag TEXT NOT NULL,
  source TEXT, confidence REAL, updated_at TEXT,
  PRIMARY KEY(stock_code, tag)
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, title TEXT, url TEXT, source TEXT,
  actors TEXT, themes TEXT, polarity INTEGER, confidence REAL,
  summary TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS event_reactions(
  event_id INTEGER NOT NULL, theme TEXT NOT NULL,
  window INTEGER, avg_pct REAL, hit_rate REAL, sample_n INTEGER,
  PRIMARY KEY(event_id, theme)
);
CREATE TABLE IF NOT EXISTS screen_runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT, params_json TEXT, result_json TEXT
);
CREATE TABLE IF NOT EXISTS quality_reports(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  scope TEXT NOT NULL,             -- kline / quote / snapshot / fflow ...
  target TEXT NOT NULL,            -- 规范 symbol（如 etf:159582）
  status TEXT,                     -- ok / ok_fallback / stale / empty / failed / format_error
  score REAL, grade TEXT,          -- A/B/C/D（见 data/quality.py）
  source TEXT, adjustment TEXT,
  payload TEXT                     -- JSON：components/issues/attempts/...
);
CREATE TABLE IF NOT EXISTS fetch_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, scope TEXT, target TEXT,
  provider TEXT, status TEXT, detail TEXT
);
"""

# 旧库迁移：table → [(列名, 列定义)]。仅追加列，不改历史列语义。
_MIGRATIONS = {
    "kline": [("source", "TEXT DEFAULT ''"),
              ("adjustment", "TEXT DEFAULT 'qfq'"),
              ("fetched_at", "TEXT DEFAULT ''")],
    "snapshot": [("source", "TEXT DEFAULT ''"), ("fetched_at", "TEXT DEFAULT ''")],
    "quote": [("source", "TEXT DEFAULT ''"), ("fetched_at", "TEXT DEFAULT ''")],
    "ledger": [("rules", "TEXT"),
               ("ref_date", "TEXT"),
               ("regime", "TEXT"),
               ("ret_pct", "REAL"),
               ("settle_source", "TEXT"),
               ("settled_at", "TEXT"),
               ("settle_state", "TEXT DEFAULT ''")],
    "screen_runs": [("params_json", "TEXT")],
}


def cfg_path():
    """工具根目录 config.json；不存在回退 config.example.json。

    环境变量 STOCK_CONFIG 可显式指定配置（测试/演练隔离用）；相对路径按
    工具根目录解析。未设置时保持原有选择顺序，不改变生产默认行为。
    """
    root = Path(__file__).resolve().parents[1]
    override = os.environ.get("STOCK_CONFIG", "").strip()
    if override:
        p = Path(override).expanduser()
        if not p.is_absolute():
            p = root / p
        return str(p)
    p = root / "config.json"
    return str(p if p.exists() else root / "config.example.json")


def connect(db=None):
    """打开连接：WAL、30s 锁等待、按版本补齐列。"""
    db = Path(db) if db else DB_PATH
    if str(db) != ":memory:":
        db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), timeout=30)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        if str(db) != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    conn.executescript(_SCHEMA)
    migrate(conn)
    return conn


def migrate(conn):
    """幂等迁移：补齐历史库缺少的列/默认值。返回执行的变更列表。"""
    applied = []
    for table, cols in _MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, ddl in cols:
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                applied.append(f"{table}.{name}")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        applied.append(f"user_version:{version}->{SCHEMA_VERSION}")
    conn.commit()
    return applied


def upsert_many(conn, table, rows, keys):
    """INSERT OR REPLACE 批量写。keys 为列名元组。"""
    if not rows:
        return 0
    q = ",".join("?" * len(keys))
    cols = ",".join(keys)
    conn.executemany(f"INSERT OR REPLACE INTO {table}({cols}) VALUES({q})", rows)
    conn.commit()
    return len(rows)


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, str(value)))
    conn.commit()


def cache_get(conn, key, ttl=None):
    row = conn.execute("SELECT value,ts FROM cache WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    if ttl is not None and time.time() - row[1] > ttl:
        return None
    try:
        return json.loads(row[0])
    except json.JSONDecodeError:
        return row[0]


def cache_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO cache(key,value,ts) VALUES(?,?,?)",
                 (key, json.dumps(value, ensure_ascii=False), time.time()))
    conn.commit()


def config_load():
    """读取配置（不存在时读 config.example.json）。"""
    return json.loads(Path(cfg_path()).read_text(encoding="utf-8"))
