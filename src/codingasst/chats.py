"""Saved chats in SQLite, shared by the terminal assistant and the web chat."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

PATH = Path(os.environ.get("AGENT_CHAT_DB") or Path.home() / ".config" / "coding-agent" / "chats.db")


def _connect():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.touch(mode=0o600)
    db = sqlite3.connect(PATH, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "owner TEXT, title TEXT, updated TEXT, messages TEXT)")
    return db


def _title(messages):
    for m in messages:
        if m["role"] == "user":
            content = m["content"]
            if isinstance(content, list):  # text with images
                content = content[0].get("text", "")
            return " ".join(content.split())[:60]
    return "New chat"


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def create(owner):
    with closing(_connect()) as db, db:
        return db.execute("INSERT INTO chats (owner, title, updated, messages) VALUES (?, ?, ?, '[]')",
                          (owner, "New chat", _now())).lastrowid


def load(owner, chat_id):
    """The messages of one chat, or None if this owner has no such chat."""
    with closing(_connect()) as db:
        row = db.execute("SELECT messages FROM chats WHERE id = ? AND owner = ?",
                         (chat_id, owner)).fetchone()
    return json.loads(row[0]) if row else None


def save(owner, chat_id, messages):
    with closing(_connect()) as db, db:
        db.execute("UPDATE chats SET title = ?, updated = ?, messages = ? WHERE id = ? AND owner = ?",
                   (_title(messages), _now(), json.dumps(messages), chat_id, owner))


def append(owner, chat_id, new):
    """Add messages in one locked step, so two browser tabs cannot overwrite each other."""
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT messages FROM chats WHERE id = ? AND owner = ?",
                         (chat_id, owner)).fetchone()
        if row:
            messages = json.loads(row[0]) + new
            db.execute("UPDATE chats SET title = ?, updated = ?, messages = ? WHERE id = ?",
                       (_title(messages), _now(), json.dumps(messages), chat_id))


def recent(owner, limit=20):
    with closing(_connect()) as db:
        rows = db.execute("SELECT id, title, updated FROM chats WHERE owner = ? AND messages != '[]' "
                          "ORDER BY updated DESC, id DESC LIMIT ?", (owner, limit)).fetchall()
    return [{"id": i, "title": t, "updated": u} for i, t, u in rows]


def delete(owner, chat_id):
    with closing(_connect()) as db, db:
        return db.execute("DELETE FROM chats WHERE id = ? AND owner = ?", (chat_id, owner)).rowcount > 0