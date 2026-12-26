"""CLI: python -m app.ingest.run [--limit-docs N] [--all-pages] [--db PATH] [--no-embed] [--cache-from PATH] [--llm-safety] [--force] [--check]

Reads the PDFs in RAW_DOCS_DIR, applies config/manifest.yaml, writes ba_chunks (+FTS5 +vectors) to the app DB.
Prints counts only, never document text.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from .. import db, logs
from ..config import load_settings
from ..llm import LLM
from . import index_state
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
           llm_safety: bool = False, force: bool = False) -> list[DocReport]:
    """Incremental (D49): a document whose fingerprint (PDF sha256 + manifest entry + settings + ingest code) is
    unchanged is skipped; a changed one writes and embeds only its new or changed chunks and deletes only the
    chunks that disappeared. `force` rebuilds every document."""
    settings = load_settings()
    logs.configure(settings.log_level, settings.log_hmac_salt, settings.log_content)
    specs = load_manifest(manifest_path)
    if limit_docs:
        specs = specs[:limit_docs]
    conn = db.connect(db_path or settings.path(settings.sqlite_path))
    db.init_schema(conn)
    index_state.init(conn)
    if cache_from:
        copy_embed_cache(conn, cache_from)
    raw_dir = settings.path(settings.raw_docs_dir)
    skey = index_state.settings_key(settings, all_pages=all_pages, embed=embed, llm_safety=llm_safety)
    llm: LLM | None = None
    reports: list[DocReport] = []
    for spec in specs:
        pdf_sha = index_state.file_sha256(Path(raw_dir) / spec.file)
        fp = index_state.fingerprint(spec, pdf_sha, skey)
        old = index_state.stored(conn, spec.doc_id)
        if old is not None and old["fingerprint"] == fp and not force:
            reports.append(DocReport(doc_id=spec.doc_id, pages_total=old["pages_total"], chunks=old["n_chunks"],
                                     skipped=True, unchanged=old["n_chunks"]))
            logs.event("ingest_doc_skipped", doc_id=spec.doc_id)
            continue
        recs, rep = build_records(spec, load_clean_pages(spec, raw_dir), settings, all_pages=all_pages)
        if llm_safety:                      # U1: let the small model clear chunks flagged only by soft rules
            llm = llm or make_llm(settings)
            clear_soft_flags(recs, llm, settings)
        plan = index_state.plan_chunks(conn, recs, [spec.doc_id], embed=embed,
                                       embedding_model=settings.embedding_model)
        vectors = {}
        if embed and plan.write:
            llm = llm or make_llm(settings)
            vectors = embed_records(plan.write, llm, conn)
        write_records(conn, plan.write, vectors, settings.embedding_model, gone=plan.gone)
        index_state.record(conn, spec.doc_id, fp, pdf_sha, skey, rep.pages_total, rep.chunks)   # only after success
        rep.written, rep.removed, rep.unchanged = len(plan.write), len(plan.gone), plan.unchanged
        reports.append(rep)
        logs.event("ingest_doc", doc_id=spec.doc_id, pages=rep.pages_indexed, chunks=rep.chunks, flagged=rep.flagged,
                   written=rep.written, removed=rep.removed, unchanged=rep.unchanged)
    if not limit_docs:                      # documents that left the manifest: rows, FTS, vectors and record
        gone = index_state.forget_docs(conn, [s.doc_id for s in specs])
        if gone:
            logs.event("ingest_docs_removed", n=len(gone))
    conn.close()
    return reports


def check(db_path: str | None = None) -> list[str]:
    """Start-up consistency check of the BA index (D49). Empty list = consistent."""
    settings = load_settings()
    conn = db.connect(db_path or settings.path(settings.sqlite_path))
    db.init_schema(conn)
    index_state.init(conn)
    try:
        return index_state.check_index(conn, settings)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit-docs", type=int, default=None, help="only the first N documents of the manifest")
    ap.add_argument("--all-pages", action="store_true", help="ignore include_pages (experiment E2)")
    ap.add_argument("--db", default=None, help="target SQLite file (default SQLITE_PATH)")
    ap.add_argument("--no-embed", action="store_true", help="chunk and tag only, skip embeddings")
    ap.add_argument("--llm-safety", action="store_true", help="U1: small-model second look at soft-flagged chunks")
    ap.add_argument("--cache-from", default=None, help="app DB whose embed_cache seeds this build")
    ap.add_argument("--force", action="store_true", help="rebuild every document, even unchanged ones")
    ap.add_argument("--check", action="store_true", help="only check the index is consistent (no changes)")
    a = ap.parse_args(argv)
    if a.check:
        problems = check(a.db)
        print("index OK" if not problems else "\n".join(f"PROBLEM: {p}" for p in problems))
        return 1 if problems else 0
    reports = ingest(db_path=a.db, limit_docs=a.limit_docs, all_pages=a.all_pages, embed=not a.no_embed,
                     cache_from=a.cache_from, llm_safety=a.llm_safety, force=a.force)
    print(f"{'doc':<20}{'pages':>6}{'empty':>6}{'chunks':>7}{'flagged':>8}{'case':>6}{'written':>8}{'removed':>8}"
          f"{'same':>6}  status")
    for r in reports:
        print(f"{r.doc_id:<20}{r.pages_indexed:>6}{r.pages_skipped_empty:>6}{r.chunks:>7}{r.flagged:>8}"
              f"{r.case_chunks:>6}{r.written:>8}{r.removed:>8}{r.unchanged:>6}  {'skipped (unchanged)' if r.skipped else 'indexed'}")
    print(f"{'TOTAL':<20}{sum(r.pages_indexed for r in reports):>6}{sum(r.pages_skipped_empty for r in reports):>6}"
          f"{sum(r.chunks for r in reports):>7}{sum(r.flagged for r in reports):>8}{sum(r.case_chunks for r in reports):>6}"
          f"{sum(r.written for r in reports):>8}{sum(r.removed for r in reports):>8}{sum(r.unchanged for r in reports):>6}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
