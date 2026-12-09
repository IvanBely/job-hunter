"""Storage for public Telegram channel posts and the editable channel list."""

import json
from pathlib import Path
import sqlite3

import hunter


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "telegram_channels.json"


def config():
    settings = json.loads(CONFIG.read_text(encoding="utf-8"))
    names = settings["channels"]
    if len({name.lower() for name in names}) != len(names):
        raise ValueError("Дубли в списке каналов")
    return settings


def store():
    """Open the same SQLite database as the rest of Job Hunter."""
    database = Path(hunter.DB)
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS telegram_post (
            channel_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            username TEXT NOT NULL, published_at TEXT NOT NULL, edited_at TEXT,
            url TEXT NOT NULL, body TEXT NOT NULL, fetched_at TEXT NOT NULL,
            PRIMARY KEY (channel_id, message_id))
    """)
    return connection


def save_posts(connection, rows):
    """Insert new posts and refresh only those whose text or edit time changed."""
    connection.executemany("""
        INSERT INTO telegram_post VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (channel_id, message_id) DO UPDATE SET
            username=excluded.username, published_at=excluded.published_at,
            edited_at=excluded.edited_at, url=excluded.url,
            body=excluded.body, fetched_at=excluded.fetched_at
        WHERE telegram_post.body <> excluded.body
           OR coalesce(telegram_post.edited_at, '') <> coalesce(excluded.edited_at, '')
    """, rows)
    connection.commit()
