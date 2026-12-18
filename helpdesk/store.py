"""SQLite persistence for tickets."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from . import config as cfg

JSON_COLS = {"citations", "conflicts", "flags", "escalation", "trace", "a2a", "log", "receipt"}
_LOCK = threading.RLock()


@contextmanager
def _conn():
    cfg.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(cfg.DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000")
    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    with _LOCK, _conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS tickets(
            id TEXT PRIMARY KEY, created_at TEXT, student_name TEXT, student_email TEXT, question TEXT, source TEXT,
            topic TEXT, status TEXT, priority TEXT, requires_note INTEGER DEFAULT 0, draft TEXT, final_answer TEXT,
            citations TEXT, conflicts TEXT, flags TEXT, escalation TEXT, trace TEXT, a2a TEXT, log TEXT,
            approver TEXT, approver_note TEXT, decided_at TEXT, governing_doc TEXT,
            email_status TEXT DEFAULT 'none', email_detail TEXT, receipt_status TEXT DEFAULT 'none', receipt TEXT)""")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_ticket(name, email, question, source="dashboard") -> str:
    with _LOCK:
        init()
        with _conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT COALESCE(MAX(CAST(SUBSTR(id, 5) AS INTEGER)), 0) FROM tickets WHERE id LIKE 'TKT-%'").fetchone()
            n = int(row[0]) + 1
            tid = f"TKT-{n:04d}"
            c.execute("INSERT INTO tickets(id,created_at,student_name,student_email,question,source,status) VALUES(?,?,?,?,?,?,?)",
                      (tid, now(), name, email, question, source, "processing"))
        return tid


def update(tid: str, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = [json.dumps(v) if k in JSON_COLS else v for k, v in fields.items()]
    with _LOCK, _conn() as c:
        c.execute(f"UPDATE tickets SET {cols} WHERE id=?", (*vals, tid))


def _row(r):
    if r is None:
        return None
    d = dict(r)
    for k in JSON_COLS:
        d[k] = json.loads(d[k]) if d.get(k) else ([] if k not in ("receipt", "a2a") else {})
    d["requires_note"] = bool(d["requires_note"])
    return d


def get(tid: str):
    init()
    with _conn() as c:
        return _row(c.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone())


def list_tickets(status: str | None = None):
    init()
    with _conn() as c:
        q = "SELECT * FROM tickets" + (" WHERE status=?" if status else "") + " ORDER BY created_at DESC, id DESC"
        return [_row(r) for r in c.execute(q, (status,) if status else ())]


def append_log(tid: str, entry: dict):
    with _LOCK:
        t = get(tid)
        if not t:
            return
        log = t["log"] + [{"ts": now(), **entry}]
        update(tid, log=log)
