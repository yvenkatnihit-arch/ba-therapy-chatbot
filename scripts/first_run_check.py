"""Tiny state probes for scripts/docker_entrypoint.sh (counts and file names only, never text or keys).

    python scripts/first_run_check.py pdfs    # exit 0 if every PDF named in config/manifest.yaml is in RAW_DOCS_DIR
    python scripts/first_run_check.py index   # exit 0 if the BA index already holds embedded chunks
    python scripts/first_run_check.py users   # exit 0 if the users table already has rows
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_settings  # noqa: E402
from app.ingest.manifest import load_manifest  # noqa: E402


def missing_pdfs() -> list[str]:
    st = load_settings()
    raw = st.path(st.raw_docs_dir)
    return [s.file for s in load_manifest() if not (raw / s.file).is_file()]


def _count(sql: str) -> int:
    st = load_settings()
    path = st.path(st.sqlite_path)
    if not path.exists():
        return 0
    conn = sqlite3.connect(str(path))
    try:
        return int(conn.execute(sql).fetchone()[0])
    except sqlite3.OperationalError:        # table not created yet
        return 0
    finally:
        conn.close()


def _vector_count() -> int:
    from app import db, vectorstore
    st = load_settings()
    path = st.path(st.sqlite_path)
    if not path.exists():
        return 0
    conn = db.connect(path)
    try:
        return vectorstore.store_for(conn).ba_count()
    finally:
        conn.close()


def main(argv: list[str]) -> int:
    what = argv[0] if argv else ""
    if what == "pdfs":
        missing = missing_pdfs()
        for name in missing:
            print(f"missing: {name}")
        return 1 if missing else 0
    if what == "index":
        n = _vector_count()
        print(f"embedded BA chunks (Chroma): {n}")
        return 0 if n > 0 else 1
    if what == "users":
        n = _count("SELECT COUNT(*) FROM users")
        print(f"users: {n}")
        return 0 if n > 0 else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
