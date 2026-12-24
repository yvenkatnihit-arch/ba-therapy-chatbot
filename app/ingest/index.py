"""Build chunk records from PDFs and write them (with embeddings) to ba_chunks + ba_chunks_fts (PLAN 2).

Pipeline per document: extract all pages -> clean (needs every page for header/footer detection) -> keep the
manifest's pages -> chunk -> keyword safety tag. Flagged chunks are stored but not embedded and not in FTS.
Embedding is resumable: llm.embed caches every vector in embed_cache, so a rerun after a rate-limit stop
only pays for what is missing.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import logs, vectorstore
from ..config import Settings
from ..llm import LLM, LLMError
from .chunk import Chunk, chunk_page, embed_text
from .clean import CleanPage, clean_document
from .extract import EXTRACTOR_VERSION, extract_pages
from .manifest import DocSpec
from .safety import safety_rules

MIN_PAGE_CHARS = 40          # pages with less cleaned text than this are skipped (blank / image-only)


@dataclass
class ChunkRecord:
    chunk: Chunk
    spec: DocSpec
    embed_text: str
    safety_flag: bool
    rules: list[str]
    is_case_example: bool

    @property
    def chunk_id(self) -> str:
        return self.chunk.chunk_id


@dataclass
class DocReport:
    doc_id: str
    pages_total: int = 0
    pages_indexed: int = 0
    pages_skipped_empty: int = 0
    chunks: int = 0
    flagged: int = 0
    case_chunks: int = 0
    rules: dict[str, int] = field(default_factory=dict)
    skipped: bool = False          # fingerprint unchanged: not re-read (D49)
    written: int = 0               # chunks written (new or changed)
    removed: int = 0               # chunks deleted
    unchanged: int = 0             # chunks left as they were


def load_clean_pages(spec: DocSpec, raw_dir: str | Path) -> list[CleanPage]:
    """Extract and clean every page of one document (cleaning needs the whole document)."""
    return clean_document(extract_pages(Path(raw_dir) / spec.file))


def build_records(spec: DocSpec, clean_pages: list[CleanPage], settings: Settings, *,
                  all_pages: bool = False) -> tuple[list[ChunkRecord], DocReport]:
    rep = DocReport(doc_id=spec.doc_id, pages_total=len(clean_pages))
    records: list[ChunkRecord] = []
    heading: str | None = None
    for cp in clean_pages:
        if not (all_pages or spec.is_included(cp.page)):
            continue
        if len(cp.text) < MIN_PAGE_CHARS:
            rep.pages_skipped_empty += 1
            continue
        chunks, heading = chunk_page(spec.doc_id, cp.page, cp.text, running_heading=heading,
                                     target_tokens=settings.chunk_tokens, overlap_tokens=settings.chunk_overlap)
        rep.pages_indexed += 1
        for ch in chunks:
            rules = safety_rules(ch.text)
            rec = ChunkRecord(chunk=ch, spec=spec, embed_text=embed_text(spec.label, ch.page, ch.heading, ch.text),
                              safety_flag=bool(rules), rules=rules, is_case_example=spec.is_case_page(ch.page))
            records.append(rec)
            rep.chunks += 1
            rep.flagged += int(rec.safety_flag)
            rep.case_chunks += int(rec.is_case_example)
            for r in rules:
                rep.rules[r] = rep.rules.get(r, 0) + 1
    return records, rep


def embed_records(records: list[ChunkRecord], llm: LLM, conn: sqlite3.Connection, *, batch: int = 32,
                  wait_s: float = 65.0, max_waits: int = 40) -> dict[str, np.ndarray]:
    """Vectors for the non-flagged records, keyed by chunk_id. Waits out rate limits and resumes from the cache."""
    todo = [r for r in records if not r.safety_flag]
    texts = [r.embed_text for r in todo]
    for attempt in range(max_waits + 1):
        try:
            vecs = llm.embed(texts, task="RETRIEVAL_DOCUMENT", conn=conn, batch=batch)
            return {r.chunk_id: v for r, v in zip(todo, vecs, strict=True)}
        except LLMError as e:
            if e.kind != "rate_limit" or attempt == max_waits:
                raise
            logs.event("ingest_rate_limited", attempt=attempt, wait_s=wait_s)
            time.sleep(wait_s)
    raise RuntimeError("unreachable")


def write_records(conn: sqlite3.Connection, records: list[ChunkRecord], vectors: dict[str, np.ndarray],
                  embedding_model: str, *, gone: list[str] | tuple = ()) -> None:
    """Write `records` (new or changed chunks) and delete the `gone` chunk ids: chunk and FTS rows in one SQLite
    transaction, then the vectors in the Chroma store (D38). Chunks not named are left untouched (incremental
    indexing, D49). Safety-flagged chunks never get a vector."""
    touched = [r.chunk_id for r in records] + list(gone)
    with conn:
        for cid in touched:
            conn.execute("DELETE FROM ba_chunks_fts WHERE chunk_id=?", (cid,))
            conn.execute("DELETE FROM ba_chunks WHERE chunk_id=?", (cid,))
        for r in records:
            ch, sp = r.chunk, r.spec
            vec = vectors.get(r.chunk_id)
            conn.execute(
                "INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,source_url,page,section_heading,doc_group,audience,"
                "content_type,safety_flag,is_case_example,text,embed_text,n_tokens,text_hash,embed_model,"
                "extractor_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ch.chunk_id, ch.doc_id, sp.label, sp.source_url, ch.page, ch.heading, sp.doc_group, sp.audience,
                 ch.content_type, int(r.safety_flag), int(r.is_case_example), ch.text, r.embed_text, ch.n_tokens,
                 ch.text_hash, embedding_model if vec is not None else None, EXTRACTOR_VERSION))
            if not r.safety_flag:
                head = f"{ch.heading}\n" if ch.heading else ""
                conn.execute("INSERT INTO ba_chunks_fts(chunk_id,text) VALUES(?,?)", (ch.chunk_id, head + ch.text))
    kept = [r for r in records if not r.safety_flag and vectors.get(r.chunk_id) is not None]
    vectorstore.store_for(conn).ba_replace(
        [r.chunk_id for r in kept], [vectors[r.chunk_id] for r in kept],
        [{"doc_id": r.chunk.doc_id, "page": int(r.chunk.page)} for r in kept], drop_ids=touched)
