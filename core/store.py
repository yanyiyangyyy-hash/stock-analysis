#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""存储层（兼容门面）：实现已迁移到 `data/database.py`。

保留 `DB_PATH / cfg_path / _SCHEMA / connect / upsert_many / meta_get / meta_set /
cache_get / cache_set` 全部旧签名，避免业务层与测试的既有引用失效。
"""
from data.database import (DB_PATH, SCHEMA_VERSION, _MIGRATIONS, _SCHEMA, cache_get,
                           cache_set, cfg_path, connect, meta_get, meta_set, migrate,
                           upsert_many)

__all__ = ["DB_PATH", "SCHEMA_VERSION", "cfg_path", "_SCHEMA", "_MIGRATIONS", "connect",
           "migrate", "upsert_many", "meta_get", "meta_set", "cache_get", "cache_set"]
