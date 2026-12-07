"""Transactional action queue shared by host tools and active search runs."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any


def encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@contextmanager
def run_lock(directory: Path):
    """OS locks survive process failure without a stale lease timeout."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".workflow.lock").open("a+b") as stream:
        if (directory / ".workflow.lock").stat().st_size == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("another process is advancing this campaign") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


class ActionStore:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "workflow.sqlite3", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS actions (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                action_id TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                priority REAL NOT NULL DEFAULT 1,
                attempts INTEGER NOT NULL DEFAULT 0,
                result_hash TEXT,
                error TEXT);
            CREATE INDEX IF NOT EXISTS ready_actions ON actions(status,seq);
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, frame BLOB NOT NULL);
        """)

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            self.db.execute("COMMIT")

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (key, encoded(value)))

    def enqueue(self, kind, payload, *, priority=1, identity=None):
        action_id = hashlib.sha256(encoded([kind, identity if identity is not None else payload]).encode()).hexdigest()[:24]
        self.db.execute("INSERT OR IGNORE INTO actions(action_id,kind,payload,priority) VALUES (?,?,?,?)",
                        (action_id, kind, encoded(payload), priority))
        return action_id

    @staticmethod
    def action(row):
        return {**dict(row), "payload": json.loads(row["payload"])}

    def actions(self, statuses=None):
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            rows = self.db.execute(f"SELECT * FROM actions WHERE status IN ({placeholders}) ORDER BY seq", tuple(statuses))
        else:
            rows = self.db.execute("SELECT * FROM actions ORDER BY seq")
        return [self.action(row) for row in rows]

    def update(self, action_id, status, *, result=None, error=None):
        digest = hashlib.sha256(encoded(result).encode()).hexdigest() if result is not None else None
        self.db.execute("UPDATE actions SET status=?,result_hash=COALESCE(?,result_hash),error=? WHERE action_id=?",
                        (status, digest, error, action_id))

    def choose(self, eligible):
        if not eligible:
            return None, "no eligible action"
        counter = self.get("selection_count", 0)
        self.put("selection_count", counter + 1)
        if counter % 4 == 3:
            return min(eligible, key=lambda action: action["seq"]), "oldest eligible action fairness slot"
        served = self.get("served_kinds", {})
        # New work classes receive service as well as high-value candidates.
        kind = min({action["kind"] for action in eligible}, key=lambda key: (served.get(key, 0), key))
        pool = [action for action in eligible if action["kind"] == kind]
        return max(pool, key=lambda action: (action["priority"], -action["seq"])), "work-class balance and expected value"

    def completed(self, action, result):
        self.update(action["action_id"], "completed", result=result)
        served = self.get("served_kinds", {})
        served[action["kind"]] = served.get(action["kind"], 0) + 1
        self.put("served_kinds", served)

    def event(self, frame):
        cursor = self.db.execute("INSERT INTO events(frame) VALUES (?)",
                                 (zlib.compress(encoded(frame).encode("utf-8")),))
        return cursor.lastrowid

    def frames(self, limit=None):
        query = "SELECT seq,frame FROM events ORDER BY seq DESC"
        rows = list(self.db.execute(query + (" LIMIT ?" if limit else ""), (limit,) if limit else ()))
        return [{**json.loads(zlib.decompress(row["frame"])), "seq": row["seq"]} for row in reversed(rows)]

    def iter_frames(self):
        for row in self.db.execute("SELECT seq,frame FROM events ORDER BY seq ASC"):
            yield {**json.loads(zlib.decompress(row["frame"])), "seq": row["seq"]}

    def counts(self):
        return dict(self.db.execute("SELECT status,COUNT(*) FROM actions GROUP BY status"))

    def integrity(self):
        return self.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
