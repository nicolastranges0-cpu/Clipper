"""Database SQLite: video trovati, candidati, clip, post."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    source TEXT,              -- youtube | twitch
    title TEXT,
    channel TEXT,
    lang TEXT,
    duration REAL,
    status TEXT DEFAULT 'new', -- new | processing | done | error | skipped
    error TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT,
    win_start REAL,
    win_end REAL,
    peak REAL,
    signal_score REAL,
    chat_sample TEXT,
    transcript TEXT,          -- json
    judge TEXT,               -- json
    status TEXT DEFAULT 'new', -- new | rejected | rendered | error
    error TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER,
    video_id TEXT,
    path TEXT,
    start REAL,
    end REAL,
    title TEXT,
    hook TEXT,
    caption TEXT,
    hashtags TEXT,
    score REAL,
    reason TEXT,
    lang TEXT,
    status TEXT DEFAULT 'pending_review', -- pending_review | approved | rejected | published
    created_at TEXT,
    reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clip_id INTEGER,
    platform TEXT,
    status TEXT DEFAULT 'queued', -- queued | published | failed | needs_attention
    url TEXT,
    error TEXT,
    attempts INTEGER DEFAULT 0,
    posted_at TEXT,
    created_at TEXT
);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init():
    with connect() as con:
        con.executescript(SCHEMA)
        cols = {r[1] for r in con.execute("PRAGMA table_info(videos)")}
        if "views" not in cols:  # popolarità della clip Twitch (visualizzazioni)
            con.execute("ALTER TABLE videos ADD COLUMN views INTEGER")
        if "views" not in {r[1] for r in con.execute("PRAGMA table_info(clips)")}:
            con.execute("ALTER TABLE clips ADD COLUMN views INTEGER")


def q(sql: str, params=()) -> list[sqlite3.Row]:
    with connect() as con:
        return con.execute(sql, params).fetchall()


def x(sql: str, params=()) -> int:
    with connect() as con:
        cur = con.execute(sql, params)
        return cur.lastrowid


def dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False)


init()
