"""sqlite3 持久化层：任务表 + 运行记录表。单连接 + 锁，足够个人使用。"""

import sqlite3
import threading

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL UNIQUE,
    filename     TEXT NOT NULL,
    mode         TEXT NOT NULL DEFAULT 'continuous',
    interval_min INTEGER NOT NULL DEFAULT 60,
    autorestart  INTEGER NOT NULL DEFAULT 1,
    enabled      INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL,
    last_start   TEXT,
    last_exit    TEXT,
    last_exit_code INTEGER,
    run_count    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    exit_code  INTEGER
);

CREATE INDEX IF NOT EXISTS idx_runs_task ON runs(task_id, id DESC);
"""

_lock = threading.RLock()
_conn = None


def init():
    global _conn
    config.ensure_dirs()
    _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA synchronous=NORMAL")
    _conn.executescript(SCHEMA)
    _conn.commit()


def query(sql, args=()):
    with _lock:
        rows = _conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]


def one(sql, args=()):
    with _lock:
        row = _conn.execute(sql, args).fetchone()
        return dict(row) if row else None


def execute(sql, args=()):
    with _lock:
        cur = _conn.execute(sql, args)
        _conn.commit()
        return cur.lastrowid
