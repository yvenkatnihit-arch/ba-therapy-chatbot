"""CLI: python -m app.ingest.run [--limit-docs N] [--all-pages] [--db PATH] [--no-embed] [--cache-from PATH] [--llm-safety]

Reads the PDFs in RAW_DOCS_DIR, applies config/manifest.yaml, writes ba_chunks (+FTS5 +vectors) to the app DB.
Prints counts only, never document text.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys

from .. import db, logs
from ..config import load_settings
from ..llm import LLM
from .index import DocReport, build_records, embed_records, load_clean_pages, write_records
from .manifest import load_manifest
from .safety_llm import clear_soft_flags


def make_llm(settings) -> LLM:
    """The shared LLM wrapper (real Gemini backend when a key is set, otherwise the offline fake backend)."""
    return LLM(settings)


def copy_embed_cache(conn: sqlite3.Connection, source_db: str) -> int:
    """Seed this DB's embed cache from another app DB (E2 reuses vectors of the pages both builds share)."""
    conn.execute("ATTACH DATABASE ? AS src", (source_db,))
    try:
        with conn:
            conn.execute("INSERT OR IGNORE INTO embed_cache SELECT * FROM src.embed_cache")
        return conn.execute("SELECT COUNT(*) FROM embed_cache").fetchone()[0]
    finally:
        conn.execute("DETACH DATABASE src")


def ingest(*, db_path: str | None = None, limit_docs: int | None = None, all_pages: bool = False,
           embed: bool = True, cache_from: str | None = None, manifest_path: str | None = None,
           llm_safety: bool = False) -> list[DocReport]:
    settings = load_settings()
    logs.configure(settings.log_level, settings.log_hmac_salt, settings.log_content)
    specs = load_manifest(manifest_path)
    if limit_docs:
        specs = specs[:limit_docs]
    conn = db.connect(db_path or settings.path(settings.sqlite_path))
    db.init_schema(conn)
    if cache_from:
        copy_embed_cache(conn, cache_from)
    raw_dir = settings.path(settings.raw_docs_dir)
    records, reports = [], []
    for spec in specs:
        recs, rep = build_records(spec, load_clean_pages(spec, raw_dir), settings, all_pages=all_pages)
        records += recs
        reports.append(rep)
        logs.event("ingest_doc", doc_id=spec.doc_id, pages=rep.pages_indexed, chunks=rep.chunks, flagged=rep.flagged)
    llm = make_llm(settings)
    if llm_safety:                          # U1: let the small model clear chunks flagged only by soft rules
        clear_soft_flags(records, llm, settings)
    vectors = embed_records(records, llm, conn) if embed else {}
    write_records(conn, records, vectors, [s.doc_id for s in specs], settings.embedding_model)
    if not limit_docs:                      # drop chunks of documents that left the manifest
        marks = ",".join("?" * len(specs))
        gone = f"SELECT chunk_id FROM ba_chunks WHERE doc_id NOT IN ({marks})"
        with conn:
            conn.execute(f"DELETE FROM ba_chunks_fts WHERE chunk_id IN ({gone})", [s.doc_id for s in specs])
            conn.execute(f"DELETE FROM ba_chunks WHERE doc_id NOT IN ({marks})", [s.doc_id for s in specs])
    conn.close()
    return reports


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit-docs", type=int, default=None, help="only the first N documents of the manifest")
    ap.add_argument("--all-pages", action="store_true", help="ignore include_pages (experiment E2)")
    ap.add_argument("--db", default=None, help="target SQLite file (default SQLITE_PATH)")
    ap.add_argument("--no-embed", action="store_true", help="chunk and tag only, skip embeddings")
    ap.add_argument("--llm-safety", action="store_true", help="U1: small-model second look at soft-flagged chunks")
    ap.add_argument("--cache-from", default=None, help="app DB whose embed_cache seeds this build")
    a = ap.parse_args(argv)
    reports = ingest(db_path=a.db, limit_docs=a.limit_docs, all_pages=a.all_pages, embed=not a.no_embed,
                     cache_from=a.cache_from, llm_safety=a.llm_safety)
    print(f"{'doc':<20}{'pages':>6}{'empty':>6}{'chunks':>7}{'flagged':>8}{'case':>6}")
    for r in reports:
        print(f"{r.doc_id:<20}{r.pages_indexed:>6}{r.pages_skipped_empty:>6}{r.chunks:>7}{r.flagged:>8}{r.case_chunks:>6}")
    print(f"{'TOTAL':<20}{sum(r.pages_indexed for r in reports):>6}{sum(r.pages_skipped_empty for r in reports):>6}"
          f"{sum(r.chunks for r in reports):>7}{sum(r.flagged for r in reports):>8}{sum(r.case_chunks for r in reports):>6}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
