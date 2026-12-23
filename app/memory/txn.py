"""Atomic write blocks that work standalone or inside a caller's transaction (PLAN 4.5: one transaction/turn)."""
from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager


@contextmanager
def atomic(conn: sqlite3.Connection):
    """Standalone: BEGIN IMMEDIATE ... COMMIT. Inside an open transaction: a SAVEPOINT (the caller commits)."""
    if conn.in_transaction:
        name = f"sp_{uuid.uuid4().hex[:8]}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except Exception:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
    else:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except Exception:
            conn.rollback()
            raise
        conn.commit()
