"""SQLite store for exact per-subscriber facts.

One file, one table per concern. Nothing here is inferred by an LLM; every
row is written by an explicit tool call from a real event (a payment, a send,
a promise made). That is the whole point: the AI must never *guess* whether
someone already bought something.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS subscriber (
    sub_id            TEXT PRIMARY KEY,
    nickname          TEXT,
    tz                TEXT,
    facts             TEXT DEFAULT '{}',   -- JSON: birthday, job, pets, city...
    kinks             TEXT DEFAULT '{}',   -- JSON
    tier              TEXT,                -- whale | tipper | ppv | freeloader | unknown
    price_sensitivity REAL,
    notes             TEXT,
    updated_at        TEXT DEFAULT (datetime('now'))
);

-- Wiped at session boundary. This is "interaction memory".
CREATE TABLE IF NOT EXISTS session_state (
    sub_id       TEXT PRIMARY KEY,
    session_id   TEXT,
    media_sent   TEXT DEFAULT '[]',        -- JSON list of media ids sent THIS thread
    updated_at   TEXT DEFAULT (datetime('now'))
);

-- Persistent. Money events. Never wiped by reset_session.
CREATE TABLE IF NOT EXISTS offer (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_id     TEXT NOT NULL,
    offer_ref  TEXT NOT NULL,
    price      REAL,
    status     TEXT NOT NULL DEFAULT 'pending',  -- pending | ignored | accepted | declined
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_offer_sub ON offer(sub_id, status);

CREATE TABLE IF NOT EXISTS purchase (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_id   TEXT NOT NULL,
    item_id  TEXT NOT NULL,
    amount   REAL DEFAULT 0,
    kind     TEXT,                          -- unlock | tip | custom
    at       TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_purchase_sub ON purchase(sub_id);

CREATE TABLE IF NOT EXISTS hook (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_id     TEXT NOT NULL,
    promise    TEXT NOT NULL,
    due_at     TEXT,
    resolved   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_hook_open ON hook(sub_id, resolved);
"""


class FanStore:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.Lock()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    # ---- writes -----------------------------------------------------------
    def upsert_subscriber(self, sub_id: str, **fields) -> Dict[str, Any]:
        allowed = {"nickname", "tz", "facts", "kinks", "tier", "price_sensitivity", "notes"}
        cols = {k: v for k, v in fields.items() if k in allowed and v is not None}
        for jk in ("facts", "kinks"):
            if jk in cols and not isinstance(cols[jk], str):
                cols[jk] = json.dumps(cols[jk], ensure_ascii=False)
        with self._lock, self._conn() as c:
            c.execute("INSERT OR IGNORE INTO subscriber(sub_id) VALUES (?)", (sub_id,))
            if cols:
                sets = ", ".join(f"{k}=?" for k in cols)
                c.execute(
                    f"UPDATE subscriber SET {sets}, updated_at=datetime('now') WHERE sub_id=?",
                    (*cols.values(), sub_id),
                )
        return self.get_subscriber(sub_id)

    def log_offer(self, sub_id: str, offer_ref: str, price: Optional[float]) -> Dict[str, Any]:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO offer(sub_id, offer_ref, price, status) VALUES (?,?,?, 'pending')",
                (sub_id, offer_ref, price),
            )
            oid = cur.lastrowid
        return {"id": oid, "sub_id": sub_id, "offer_ref": offer_ref,
                "price": price, "status": "pending"}

    def set_offer_status(self, offer_id: int, status: str) -> bool:
        if status not in {"pending", "ignored", "accepted", "declined"}:
            raise ValueError(f"bad offer status: {status}")
        with self._lock, self._conn() as c:
            cur = c.execute(
                "UPDATE offer SET status=?, updated_at=datetime('now') WHERE id=?",
                (status, offer_id),
            )
        return cur.rowcount > 0

    def log_purchase(self, sub_id: str, item_id: str, amount: float = 0.0,
                     kind: str = "unlock") -> Dict[str, Any]:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO purchase(sub_id, item_id, amount, kind) VALUES (?,?,?,?)",
                (sub_id, item_id, amount, kind),
            )
        return {"id": cur.lastrowid, "sub_id": sub_id, "item_id": item_id,
                "amount": amount, "kind": kind}

    def mark_media_sent(self, sub_id: str, media_id: str, session_id: Optional[str] = None) -> Dict[str, Any]:
        """Record a media send for this thread. Returns whether it was a DUPLICATE."""
        with self._lock, self._conn() as c:
            c.execute("INSERT OR IGNORE INTO session_state(sub_id) VALUES (?)", (sub_id,))
            row = c.execute("SELECT media_sent, session_id FROM session_state WHERE sub_id=?",
                            (sub_id,)).fetchone()
            sent = json.loads(row["media_sent"] or "[]")
            duplicate = media_id in sent
            if not duplicate:
                sent.append(media_id)
            c.execute(
                "UPDATE session_state SET media_sent=?, session_id=COALESCE(?, session_id), "
                "updated_at=datetime('now') WHERE sub_id=?",
                (json.dumps(sent), session_id, sub_id),
            )
        return {"sub_id": sub_id, "media_id": media_id, "duplicate": duplicate,
                "media_sent": sent}

    def add_hook(self, sub_id: str, promise: str, due_at: Optional[str] = None) -> Dict[str, Any]:
        with self._lock, self._conn() as c:
            cur = c.execute("INSERT INTO hook(sub_id, promise, due_at) VALUES (?,?,?)",
                            (sub_id, promise, due_at))
        return {"id": cur.lastrowid, "sub_id": sub_id, "promise": promise,
                "due_at": due_at, "resolved": False}

    def resolve_hook(self, hook_id: int) -> bool:
        with self._lock, self._conn() as c:
            cur = c.execute("UPDATE hook SET resolved=1 WHERE id=?", (hook_id,))
        return cur.rowcount > 0

    def reset_session(self, sub_id: str) -> bool:
        """Wipe interaction memory for this thread. Purchases/offers/hooks survive."""
        with self._lock, self._conn() as c:
            cur = c.execute("DELETE FROM session_state WHERE sub_id=?", (sub_id,))
        return cur.rowcount > 0

    # ---- reads ------------------------------------------------------------
    def get_subscriber(self, sub_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM subscriber WHERE sub_id=?", (sub_id,)).fetchone()
        return dict(row) if row else None

    def open_offers(self, sub_id: str) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM offer WHERE sub_id=? AND status IN ('pending','ignored') "
                "ORDER BY created_at DESC", (sub_id,)).fetchall()
        return [dict(r) for r in rows]

    def open_hooks(self, sub_id: str) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM hook WHERE sub_id=? AND resolved=0 ORDER BY created_at DESC",
                (sub_id,)).fetchall()
        return [dict(r) for r in rows]

    def purchases(self, sub_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM purchase WHERE sub_id=? ORDER BY at DESC LIMIT ?",
                (sub_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def session_state(self, sub_id: str) -> Dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM session_state WHERE sub_id=?", (sub_id,)).fetchone()
        if not row:
            return {"media_sent": [], "session_id": None}
        d = dict(row)
        d["media_sent"] = json.loads(d.get("media_sent") or "[]")
        return d

    def total_spent(self, sub_id: str) -> float:
        with self._conn() as c:
            row = c.execute("SELECT COALESCE(SUM(amount),0) AS s FROM purchase WHERE sub_id=?",
                            (sub_id,)).fetchone()
        return float(row["s"] or 0)

    def profile(self, sub_id: str) -> Dict[str, Any]:
        """Everything the agent needs before replying — one call."""
        sub = self.get_subscriber(sub_id)
        if sub:
            for jk in ("facts", "kinks"):
                try:
                    sub[jk] = json.loads(sub.get(jk) or "{}")
                except (TypeError, ValueError):
                    pass
        return {
            "sub_id": sub_id,
            "subscriber": sub,
            "spent_total": self.total_spent(sub_id),
            "open_offers": self.open_offers(sub_id),
            "unresolved_hooks": self.open_hooks(sub_id),
            "recent_purchases": self.purchases(sub_id, limit=10),
            "session": self.session_state(sub_id),
        }
