"""SQLite persistence for QGIS_code chat sessions."""
import json
import sqlite3
from pathlib import Path
from uuid import uuid4


class SessionStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "id TEXT PRIMARY KEY, title TEXT NOT NULL, updated REAL NOT NULL, payload TEXT NOT NULL)"
        )
        self.conn.commit()

    def save(self, session_id, title, payload):
        import time
        sid = session_id or str(uuid4())
        self.conn.execute(
            "INSERT INTO sessions (id, title, updated, payload) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET title=excluded.title, updated=excluded.updated, payload=excluded.payload",
            (sid, title, time.time(), json.dumps(payload, ensure_ascii=False)),
        )
        self.conn.commit()
        return sid

    def load(self, session_id):
        row = self.conn.execute("SELECT payload FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise KeyError(f"Session not found: {session_id}")
        return json.loads(row[0])

    def list(self):
        return self.conn.execute("SELECT id, title, updated FROM sessions ORDER BY updated DESC").fetchall()

    def exists(self, session_id):
        return self.conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None

    def latest_id(self):
        row = self.conn.execute("SELECT id FROM sessions ORDER BY updated DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def delete(self, session_id):
        self.conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        self.conn.commit()

    def close(self):
        self.conn.close()
