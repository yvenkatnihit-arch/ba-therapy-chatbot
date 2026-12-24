"""Incremental indexing and the index build record (D49).

Per document, `ba_index_docs` stores a FINGERPRINT of everything that decides its chunks and vectors: the PDF bytes
(sha256), the manifest entry, the chunk and embedding settings, and a hash of the ingest code (extract, clean,
chunk, safety). Re-ingest then:
  * skips a document whose fingerprint is unchanged (the PDF is not even read);
  * for a changed document, compares old and new chunks by chunk_id and content: writes and embeds only new or
    changed chunks, deletes only the chunks that disappeared, leaves the rest untouched;
  * removes every trace (rows, FTS, vectors, record) of a document that left the manifest.
`check_index` is the start-up consistency check: SQLite chunks = FTS rows = Chroma ids, and the stored embedding
model and dimension equal the configured ones.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import vectorstore

INDEX_FORMAT = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS ba_index_docs(
  doc_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL,
  pdf_sha256 TEXT NOT NULL,
  settings_key TEXT NOT NULL,
  pages_total INTEGER NOT NULL,
  n_chunks INTEGER NOT NULL,
  built_at TEXT NOT NULL
);
"""
_CODE_FILES = ("extract.py", "clean.py", "chunk.py", "safety.py", "index.py")
# the columns that make a stored chunk "the same" as a new one (chunk_id is the key)
SIG_COLS = ("doc_label", "source_url", "page", "section_heading", "doc_group", "audience", "content_type",
            "safety_flag", "is_case_example", "text", "embed_text", "text_hash", "extractor_version")


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def code_hash() -> str:
    """Any change to the ingest code changes every fingerprint (chunks could differ)."""
    h = hashlib.sha256()
    here = Path(__file__).parent
    for name in _CODE_FILES:
        h.update((here / name).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def settings_key(settings, *, all_pages: bool, embed: bool, llm_safety: bool) -> str:
    from .extract import EXTRACTOR_VERSION
    return json.dumps({"format": INDEX_FORMAT, "extractor": EXTRACTOR_VERSION, "code": code_hash(),
                       "chunk_tokens": settings.chunk_tokens, "chunk_overlap": settings.chunk_overlap,
                       "embed_model": settings.embedding_model if embed else None,
                       "embed_dim": settings.embedding_dim if embed else None,
                       "all_pages": all_pages, "llm_safety": llm_safety}, sort_keys=True)


def fingerprint(spec, pdf_sha: str, skey: str) -> str:
    blob = json.dumps({"spec": asdict(spec), "pdf": pdf_sha, "settings": skey}, sort_keys=True, default=list)
    return hashlib.sha256(blob.encode()).hexdigest()


def stored(conn: sqlite3.Connection, doc_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM ba_index_docs WHERE doc_id=?", (doc_id,)).fetchone()


def record(conn: sqlite3.Connection, doc_id: str, fp: str, pdf_sha: str, skey: str, pages_total: int,
           n_chunks: int) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO ba_index_docs VALUES(?,?,?,?,?,?,?)",
                     (doc_id, fp, pdf_sha, skey, pages_total, n_chunks,
                      datetime.now(timezone.utc).isoformat(timespec="seconds")))


# ---------------------------------------------------------------------- chunk-level diff
@dataclass
class ChunkPlan:
    write: list = field(default_factory=list)          # ChunkRecords that are new or changed
    gone: list[str] = field(default_factory=list)      # chunk_ids to delete
    unchanged: int = 0


def new_signature(r) -> tuple:
    ch, sp = r.chunk, r.spec
    from .extract import EXTRACTOR_VERSION
    return (sp.label, sp.source_url, ch.page, ch.heading, sp.doc_group, sp.audience, ch.content_type,
            int(r.safety_flag), int(r.is_case_example), ch.text, r.embed_text, ch.text_hash, EXTRACTOR_VERSION)


def plan_chunks(conn: sqlite3.Connection, records: list, doc_ids: list[str], *, embed: bool,
                embedding_model: str) -> ChunkPlan:
    """What must change for `doc_ids` to hold exactly `records`. A chunk whose content is unchanged is still
    rewritten if it should have a vector and has none (or one from another embedding model)."""
    plan = ChunkPlan()
    old: dict[str, tuple] = {}
    old_model: dict[str, str | None] = {}
    marks = ",".join("?" * len(doc_ids)) or "''"
    for row in conn.execute(f"SELECT chunk_id, embed_model, {', '.join(SIG_COLS)} FROM ba_chunks "
                            f"WHERE doc_id IN ({marks})", doc_ids):
        old[row["chunk_id"]] = tuple(row[c] for c in SIG_COLS)
        old_model[row["chunk_id"]] = row["embed_model"]
    have_vec = vectorstore.store_for(conn).ba_ids() if old else set()
    new_ids = set()
    for r in records:
        new_ids.add(r.chunk_id)
        same = old.get(r.chunk_id) == new_signature(r)
        if same and not r.safety_flag and embed:
            same = r.chunk_id in have_vec and old_model.get(r.chunk_id) == embedding_model
        if same and not embed:
            same = old_model.get(r.chunk_id) is None
        if same:
            plan.unchanged += 1
        else:
            plan.write.append(r)
    plan.gone = sorted(set(old) - new_ids)
    return plan


def forget_docs(conn: sqlite3.Connection, keep_doc_ids: list[str]) -> list[str]:
    """Remove every chunk, FTS row, vector and index record of documents NOT in `keep_doc_ids`. Returns them."""
    marks = ",".join("?" * len(keep_doc_ids)) or "''"
    gone_docs = [r[0] for r in conn.execute(
        f"SELECT DISTINCT doc_id FROM ba_chunks WHERE doc_id NOT IN ({marks}) "
        f"UNION SELECT doc_id FROM ba_index_docs WHERE doc_id NOT IN ({marks})", [*keep_doc_ids, *keep_doc_ids])]
    if not gone_docs:
        return []
    dm = ",".join("?" * len(gone_docs))
    ids = [r[0] for r in conn.execute(f"SELECT chunk_id FROM ba_chunks WHERE doc_id IN ({dm})", gone_docs)]
    vectorstore.store_for(conn).ba_replace([], [], [], drop_ids=ids)       # vectors first: SQLite stays the truth
    with conn:
        conn.execute(f"DELETE FROM ba_chunks_fts WHERE chunk_id IN (SELECT chunk_id FROM ba_chunks "
                     f"WHERE doc_id IN ({dm}))", gone_docs)
        conn.execute(f"DELETE FROM ba_chunks WHERE doc_id IN ({dm})", gone_docs)
        conn.execute(f"DELETE FROM ba_index_docs WHERE doc_id IN ({dm})", gone_docs)
    return gone_docs


# ---------------------------------------------------------------------- start-up check
def check_index(conn: sqlite3.Connection, settings) -> list[str]:
    """Problems that would make retrieval silently wrong. Empty list = consistent."""
    problems: list[str] = []
    searchable = {r[0] for r in conn.execute("SELECT chunk_id FROM ba_chunks WHERE safety_flag=0")}
    fts = {r[0] for r in conn.execute("SELECT chunk_id FROM ba_chunks_fts")}
    if searchable != fts:
        problems.append(f"FTS rows differ from searchable chunks: {len(fts - searchable)} extra, "
                        f"{len(searchable - fts)} missing")
    embedded = {r[0] for r in conn.execute("SELECT chunk_id FROM ba_chunks WHERE embed_model IS NOT NULL")}
    vecs = vectorstore.store_for(conn).ba_ids()
    if embedded != vecs:
        problems.append(f"vector store differs from embedded chunks: {len(vecs - embedded)} extra, "
                        f"{len(embedded - vecs)} missing")
    models = {r[0] for r in conn.execute("SELECT DISTINCT embed_model FROM ba_chunks WHERE embed_model IS NOT NULL")}
    if models and models != {settings.embedding_model}:
        problems.append(f"chunks embedded with {sorted(models)} but EMBEDDING_MODEL is {settings.embedding_model}: "
                        "re-run the ingest")
    if embedded and vecs:
        dim = len(next(iter(vectorstore.store_for(conn).ba_get([next(iter(vecs))]).values())))
        if dim != settings.embedding_dim:
            problems.append(f"stored vectors have {dim} dimensions but EMBEDDING_DIM is {settings.embedding_dim}")
    unrecorded = {r[0] for r in conn.execute("SELECT DISTINCT doc_id FROM ba_chunks WHERE doc_id NOT IN "
                                             "(SELECT doc_id FROM ba_index_docs)")}
    if unrecorded:
        problems.append(f"{len(unrecorded)} document(s) have no index record (built before D49): re-run the ingest")
    return problems
