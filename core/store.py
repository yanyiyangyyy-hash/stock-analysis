#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SQLite 存储层：K线 / 每日快照 / 盘口 / 账本 / 缓存。"""
import json
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "market.db"


def cfg_path():
    """工具根目录 config.json 的绝对路径；不存在时回退 config.example.json。"""
    root = Path(__file__).resolve().parents[1]
    p = root / "config.json"
    return str(p if p.exists() else root / "config.example.json")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kline(
  symbol TEXT NOT NULL,            -- 如 etf:159801 / stock:600584 / idx:sh000001 / board:BK1036
  date   TEXT NOT NULL,
  open REAL, close REAL, high REAL, low REAL,
  vol REAL, amount REAL, pct REAL,
  PRIMARY KEY(symbol, date)
);
CREATE TABLE IF NOT EXISTS snapshot(
  date TEXT NOT NULL,              -- YYYY-MM-DD
  type TEXT NOT NULL,              -- stock / etf / board
  code TEXT NOT NULL,
  name TEXT, price REAL, pct REAL, volume REAL, amount REAL,
  turnover REAL, pe REAL, pb REAL, mktcap REAL, nmc REAL,
  main_inflow REAL, extra TEXT,
  PRIMARY KEY(date, type, code)
);
CREATE TABLE IF NOT EXISTS quote(
  date TEXT NOT NULL, type TEXT NOT NULL, code TEXT NOT NULL,
  name TEXT, price REAL, prev_close REAL, open REAL, high REAL, low REAL,
  pct REAL, iopv REAL, premium REAL, size REAL,
  data TEXT, ts TEXT,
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
  rules TEXT                       -- v2.0 规则明细 [{name,side}]，供 calibrate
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
"""


def connect(db=None):
    db = Path(db) if db else DB_PATH
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), check_same_thread=False)
    conn.executescript(_SCHEMA)
    # 轻量迁移：旧库补 v2.0 新增列
    cols = [r[1] for r in conn.execute("PRAGMA table_info(ledger)").fetchall()]
    if "rules" not in cols:
        conn.execute("ALTER TABLE ledger ADD COLUMN rules TEXT")
        conn.commit()
    return conn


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
