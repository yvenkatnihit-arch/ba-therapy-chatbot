"""Hybrid retrieval over the BA chunks (PLAN 3): FTS5 BM25 + dense cosine, fused with RRF.

    search(conn, llm, kb_query, settings, variant="hybrid") -> BASearchResult

* Only chunks with safety_flag=0 and a stored vector are ever returned (flagged chunks are not in FTS either).
* The FTS5 MATCH string is built from tokenised terms, each double-quoted, joined with OR. Raw text never
  reaches MATCH, so quotes, OR, NEAR(, * and the like cannot change the query structure or raise.
* Final list: top `ba_top_k` fused candidates, at most `ba_max_per_doc` per document and one chunk per page,
  keep `ba_keep`.
  If the cap leaves fewer than `ba_keep`, the list is filled from the next candidates (still capped).
* No-answer: `nothing_found` when the best dense cosine among the returned hits is below `ba_min_score`.
* The dense matrix is cached in-process per database file (rebuilt when the chunk table changes).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

import numpy as np

from .. import logs, vectorstore
from ..config import Settings
from ..llm import LLM
from ..types import BAHit, BASearchResult

RRF_K = 60
POOL = 50                 # depth of each ranked list that goes into fusion
CANDIDATES = 20           # pre-diversity list returned for Recall@20
MAX_TERMS = 24
VARIANTS = ("hybrid", "dense", "bm25", "hybrid_stem")

_STOP = frozenset("""a about above after again all also am an and any are as at be because been before being below
between both but by can cannot could did do does doing down during each few for from further had has have having he
her here hers him his how i if in into is it its just me more most my myself no nor not now of off on once only or
other our ours out over own same she should so some such than that the their theirs them then there these they this
those through to too under until up very was we were what when where which while who whom why will with would you
your yours im ive dont cant wont thats get got really""".split())
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_SUFFIXES = ("ations", "ation", "ments", "ment", "ances", "ance", "ences", "ence", "ings", "ing", "ness", "ities",
             "ity", "ies", "ied", "ed", "es", "s", "ly")


@dataclass
class _Index:
    key: tuple
    ids: list[str]
    meta: list[dict]
    pos: dict[str, int]


_CACHE: dict[object, _Index] = {}


def _stem(tok: str) -> str:
    for suf in _SUFFIXES:
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[: -len(suf)]
    return tok


def fts_terms(text: str, *, max_terms: int = MAX_TERMS) -> list[str]:
    """Lower-cased alphanumeric terms of `text` without stop words or duplicates, in order of appearance."""
    seen: dict[str, None] = {}
    for m in _WORD.finditer(text.lower()):
        t = m.group(0)
        if len(t) >= 2 and t not in _STOP and not t.isdigit():
            seen.setdefault(t)
    return list(seen)[:max_terms]


def build_fts_query(text: str, *, stem: bool = False) -> str | None:
    """Safe FTS5 MATCH string for `text`, or None when nothing searchable is left.

    Terms are [letters/digits] only, so the double quotes we add can never be unbalanced. With `stem`, a crude
    suffix strip plus the FTS5 prefix operator ("avoid"*) lets 'avoiding' match 'avoidance'."""
    parts: list[str] = []
    for t in fts_terms(text):
        if stem:
            s = _stem(t)
            parts.append(f'"{s}"*' if s != t or len(t) >= 5 else f'"{t}"')
        else:
            parts.append(f'"{t}"')
    return " OR ".join(parts) or None


def _db_key(conn: sqlite3.Connection) -> object:
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return row[2] or id(conn)          # in-memory databases have an empty file name
    return id(conn)


def _load_index(conn: sqlite3.Connection, settings: Settings) -> _Index:
    """Chunk text and metadata from SQLite for the chunks that have a vector in the Chroma store (D38)."""
    store = vectorstore.store_for(conn)
    state = conn.execute("SELECT COUNT(*), COALESCE(MAX(rowid),0) FROM ba_chunks WHERE safety_flag=0").fetchone()
    key = (tuple(state), store.ba_count(), settings.embedding_model, settings.embedding_dim)
    cache_id = _db_key(conn)
    hit = _CACHE.get(cache_id)
    if hit is not None and hit.key == key:
        return hit
    have = store.ba_ids()
    rows = [r for r in conn.execute(
        "SELECT chunk_id,doc_id,doc_label,page,text,is_case_example,source_url FROM ba_chunks "
        "WHERE safety_flag=0 ORDER BY rowid") if r["chunk_id"] in have]
    ids = [r["chunk_id"] for r in rows]
    meta = [dict(chunk_id=r["chunk_id"], doc_id=r["doc_id"], doc_label=r["doc_label"], page=r["page"],
                 text=r["text"], is_case_example=bool(r["is_case_example"]), source_url=r["source_url"] or "")
            for r in rows]
    idx = _Index(key=key, ids=ids, meta=meta, pos={c: i for i, c in enumerate(ids)})
    _CACHE[cache_id] = idx
    return idx


def clear_cache() -> None:
    _CACHE.clear()


def _bm25_ranked(conn: sqlite3.Connection, match: str | None, idx: _Index, limit: int) -> list[int]:
    """Positions (in the dense index) ordered by BM25, best first."""
    if not match:
        return []
    try:
        rows = conn.execute(
            "SELECT chunk_id FROM ba_chunks_fts WHERE ba_chunks_fts MATCH ? ORDER BY bm25(ba_chunks_fts) LIMIT ?",
            (match, limit * 2)).fetchall()
    except sqlite3.Error as e:
        logs.event("ba_search_fts_error", level="WARNING", error_type=type(e).__name__)
        return []
    out = [idx.pos[r[0]] for r in rows if r[0] in idx.pos]
    return out[:limit]


def _rrf(rankings: list[list[int]]) -> dict[int, float]:
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, p in enumerate(ranking, start=1):
            fused[p] = fused.get(p, 0.0) + 1.0 / (RRF_K + rank)
    return fused


def _hit(idx: _Index, pos: int, score: float, dense: float) -> BAHit:
    m = idx.meta[pos]
    return BAHit(chunk_id=m["chunk_id"], doc_id=m["doc_id"], doc_label=m["doc_label"], page=m["page"],
                 text=m["text"], score=float(score), dense_score=float(dense),
                 is_case_example=m["is_case_example"], source_url=m["source_url"])


def diversify(ordered: list[int], idx: _Index, *, top_k: int, keep: int, max_per_doc: int) -> list[int]:
    """Cap chunks per document over the first `top_k` candidates; backfill from later ones if short.
    One chunk per page (D56): a second chunk of an already chosen page would spend one of the `keep` slots on a
    page that is already cited, so the next page is taken instead."""
    chosen: list[int] = []
    per_doc: dict[str, int] = {}
    seen_pages: set[tuple[str, int]] = set()

    def take(positions: list[int]) -> None:
        for p in positions:
            d, pg = idx.meta[p]["doc_id"], (idx.meta[p]["doc_id"], idx.meta[p]["page"])
            if len(chosen) < keep and p not in chosen and per_doc.get(d, 0) < max_per_doc and pg not in seen_pages:
                chosen.append(p)
                per_doc[d] = per_doc.get(d, 0) + 1
                seen_pages.add(pg)

    take(ordered[:top_k])
    if len(chosen) < keep:
        take(ordered[top_k:])
    return chosen


def search(conn: sqlite3.Connection, llm: LLM, kb_query: str, settings: Settings, *,
           variant: str = "hybrid") -> BASearchResult:
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    idx = _load_index(conn, settings)
    if not kb_query.strip() or not idx.ids:
        return BASearchResult(hits=[], nothing_found=True)
    q = llm.embed([kb_query], task="RETRIEVAL_QUERY", conn=conn)[0]
    dense = np.zeros(len(idx.ids), dtype=np.float32)          # cosine of every indexed chunk, from the Chroma store
    for cid, cos in vectorstore.store_for(conn).ba_query(q, len(idx.ids)):
        if cid in idx.pos:
            dense[idx.pos[cid]] = cos
    dense_rank = [int(i) for i in np.argsort(-dense, kind="stable")[:POOL]]
    if variant == "dense":
        ordered, fused = dense_rank, {int(p): float(dense[p]) for p in dense_rank}
    else:
        match = build_fts_query(kb_query, stem=(variant == "hybrid_stem"))
        bm25 = _bm25_ranked(conn, match, idx, POOL)
        rankings = [bm25] if variant == "bm25" else [dense_rank, bm25]
        fused = _rrf(rankings)
        ordered = sorted(fused, key=lambda p: (-fused[p], -float(dense[p])))
    candidates = [_hit(idx, p, fused[p], dense[p]) for p in ordered[:CANDIDATES]]
    final = diversify(ordered, idx, top_k=settings.ba_top_k, keep=settings.ba_keep,
                      max_per_doc=settings.ba_max_per_doc)
    hits = [_hit(idx, p, fused[p], dense[p]) for p in final]
    top_dense = max((h.dense_score for h in hits), default=0.0)
    nothing = (not hits) or top_dense < settings.ba_min_score
    logs.event("ba_search", variant=variant, n_results=len(hits), top_score=round(top_dense, 4),
               nothing_found=nothing, query_chars=len(kb_query))
    return BASearchResult(hits=hits, nothing_found=nothing, top_dense=top_dense, candidates=candidates)
