"""Vector store (Chroma) for the two vector collections; SQLite keeps all text, facts and chat history (D38).

Two collections, both cosine space, vectors are ALWAYS passed in (Chroma never embeds, so no model download):
  ba_chunks      one vector per indexed (non-flagged) BA chunk; id = chunk_id; metadata doc_id, page.
  chat_messages  one vector per embedded message (user and assistant); id = str(message_id); metadata user_id,
                 role, created_at. Crisis messages (exclude_from_memory) are never stored.

Where the store lives: next to the SQLite file, `<db stem>.chroma/` (data/app/app.db -> data/app/app.chroma/), found
from the connection, so every function that already receives `conn` can reach its store and a copy of the database
is copied together with its vectors (`copy_database`). An in-memory SQLite database gets an in-memory Chroma store
(tests). SQLite is the source of truth for ownership; the store only holds vectors keyed by id.

Failure model: SQLite is written first, the vector second. If the vector write fails the message exists without a
vector (it is simply not searchable) and a warning is logged; `reconcile_chat` re-adds missing vectors from the
`embed_cache` table with 0 API calls.
"""
from __future__ import annotations

import shutil
import sqlite3
import threading
import uuid
from pathlib import Path

import numpy as np

from app import logs

BA = "ba_chunks"
CHAT = "chat_messages"
_HNSW = {"hnsw:space": "cosine", "hnsw:construction_ef": 200, "hnsw:search_ef": 200}

_lock = threading.RLock()
_persistent: dict[str, object] = {}                 # resolved path -> chromadb client
_ephemeral_client = None
_mem_stores: dict[str, "VectorStore"] = {}              # in-memory databases: tag stored inside the database
_path_stores: dict[str, "VectorStore"] = {}


def _chromadb():
    import chromadb  # imported lazily: tests that never touch vectors do not pay for it
    from chromadb.config import Settings as ChromaSettings
    return chromadb, ChromaSettings(anonymized_telemetry=False, allow_reset=False)


def _unit(v) -> list[float]:
    a = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return (a / n if n else a).tolist()


class VectorStore:
    """Thin wrapper over two Chroma collections. All vectors are unit-normalised on the way in."""

    def __init__(self, client, tag: str = ""):
        self._client = client
        self._tag = tag
        self._ba = None
        self._chat = None

    def _col(self, name: str):
        with _lock:
            return self._client.get_or_create_collection(name=f"{name}{self._tag}", metadata=_HNSW,
                                                         embedding_function=None)

    @property
    def ba(self):
        if self._ba is None:
            self._ba = self._col(BA)
        return self._ba

    @property
    def chat(self):
        if self._chat is None:
            self._chat = self._col(CHAT)
        return self._chat

    # ------------------------------------------------------------------ BA chunks
    def ba_replace(self, ids: list[str], vectors: list, metadatas: list[dict], *, drop_ids: list[str] | None = None) -> None:
        """Remove `drop_ids` (re-indexed documents) then upsert the new vectors."""
        if drop_ids:
            self.ba.delete(ids=drop_ids)
        if ids:
            self.ba.upsert(ids=ids, embeddings=[_unit(v) for v in vectors], metadatas=metadatas)

    def ba_ids(self) -> set[str]:
        return set(self.ba.get(include=[])["ids"])

    def ba_count(self) -> int:
        return self.ba.count()

    def ba_query(self, vec, n: int) -> list[tuple[str, float]]:
        """(chunk_id, cosine) best first. n is clamped to the collection size."""
        total = self.ba.count()
        if total == 0 or n <= 0:
            return []
        r = self.ba.query(query_embeddings=[_unit(vec)], n_results=min(n, total), include=["distances"])
        return [(i, 1.0 - float(d)) for i, d in zip(r["ids"][0], r["distances"][0], strict=True)]

    def ba_get(self, ids: list[str]) -> dict[str, np.ndarray]:
        if not ids:
            return {}
        r = self.ba.get(ids=ids, include=["embeddings"])
        return {i: np.asarray(e, dtype=np.float32) for i, e in zip(r["ids"], r["embeddings"], strict=True)}

    # ------------------------------------------------------------------ chat messages
    def chat_upsert(self, message_id: int, user_id: int, vec, created_at: str = "", role: str = "user") -> None:
        self.chat.upsert(ids=[str(message_id)], embeddings=[_unit(vec)],
                         metadatas=[{"user_id": int(user_id), "role": role, "created_at": created_at}])

    def chat_delete(self, message_ids: list[int]) -> None:
        if message_ids:
            self.chat.delete(ids=[str(i) for i in message_ids])

    def chat_delete_user(self, user_id: int) -> int:
        ids = self.chat.get(where={"user_id": int(user_id)}, include=[])["ids"]
        if ids:
            self.chat.delete(ids=ids)
        return len(ids)

    def chat_ids(self, user_id: int, role: str | None = None) -> set[int]:
        where = {"user_id": int(user_id)} if role is None else {"$and": [{"user_id": int(user_id)}, {"role": role}]}
        return {int(i) for i in self.chat.get(where=where, include=[])["ids"]}

    def chat_count(self, user_id: int | None = None) -> int:
        return self.chat.count() if user_id is None else len(self.chat_ids(user_id))

    def chat_query(self, user_id: int, vec, n: int, role: str = "user") -> list[tuple[int, float]]:
        """(message_id, cosine) best first, only this user's messages of `role`."""
        have = len(self.chat_ids(user_id, role))
        if have == 0 or n <= 0:
            return []
        r = self.chat.query(query_embeddings=[_unit(vec)], n_results=min(n, have),
                            where={"$and": [{"user_id": int(user_id)}, {"role": role}]}, include=["distances"])
        return [(int(i), 1.0 - float(d)) for i, d in zip(r["ids"][0], r["distances"][0], strict=True)]

    def chat_get(self, message_ids: list[int]) -> dict[int, np.ndarray]:
        if not message_ids:
            return {}
        r = self.chat.get(ids=[str(i) for i in message_ids], include=["embeddings"])
        return {int(i): np.asarray(e, dtype=np.float32) for i, e in zip(r["ids"], r["embeddings"], strict=True)}


# ---------------------------------------------------------------------- locating the store
def _db_file(conn: sqlite3.Connection) -> str:
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return row[2] or ""
    return ""


def _mem_tag(conn: sqlite3.Connection) -> str:
    """A random tag stored inside an in-memory database: identifies its store even if Python reuses object ids."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='_vecstore_tag'").fetchone() is None:
        was_open = conn.in_transaction
        conn.execute("CREATE TABLE _vecstore_tag(tag TEXT)")
        conn.execute("INSERT INTO _vecstore_tag VALUES(?)", (uuid.uuid4().hex[:12],))
        if not was_open:
            conn.commit()
    return conn.execute("SELECT tag FROM _vecstore_tag").fetchone()[0]


def chroma_dir_for(db_path: str | Path) -> Path:
    p = Path(db_path)
    return p.with_name(p.stem + ".chroma")


def store_for(conn: sqlite3.Connection) -> VectorStore:
    """The vector store that belongs to this SQLite connection's database."""
    global _ephemeral_client
    f = _db_file(conn)
    with _lock:
        if not f:                                              # in-memory database -> in-memory store
            tag = _mem_tag(conn)
            st = _mem_stores.get(tag)
            if st is None:
                chromadb, cs = _chromadb()
                if _ephemeral_client is None:
                    _ephemeral_client = chromadb.EphemeralClient(settings=cs)
                st = _mem_stores[tag] = VectorStore(_ephemeral_client, tag="_" + tag)
            return st
        path = chroma_dir_for(f).resolve()
        key = str(path)
        st = _path_stores.get(key)
        if st is None:
            chromadb, cs = _chromadb()
            path.mkdir(parents=True, exist_ok=True)
            client = _persistent.get(key) or chromadb.PersistentClient(path=key, settings=cs)
            _persistent[key] = client
            st = _path_stores[key] = VectorStore(client)
        return st


def close_all() -> None:
    """Drop cached clients (tests / before copying or deleting a store directory)."""
    global _ephemeral_client
    with _lock:
        for client in _persistent.values():
            try:
                client._system.stop()                         # releases the SQLite/HNSW files (needed on Windows)
            except Exception:  # noqa: BLE001
                pass
        _persistent.clear()
        _path_stores.clear()
        _mem_stores.clear()
        _ephemeral_client = None
        try:
            from chromadb.api.shared_system_client import SharedSystemClient
            SharedSystemClient.clear_system_cache()
        except Exception:  # noqa: BLE001
            pass


def close_paths(*db_paths: str | Path) -> None:
    """Close only the stores of these database files. Other threads keep using their own stores (close_all would
    stop every client in the process: parallel eval runs then failed with 'RustBindingsAPI ... bindings')."""
    with _lock:
        for db_path in db_paths:
            key = str(chroma_dir_for(db_path).resolve())
            client = _persistent.pop(key, None)
            _path_stores.pop(key, None)
            if client is None:
                continue
            try:
                client._system.stop()                         # releases the SQLite/HNSW files (needed on Windows)
            except Exception:  # noqa: BLE001
                pass
            try:
                from chromadb.api.shared_system_client import SharedSystemClient
                SharedSystemClient._identifier_to_system.pop(key, None)
            except Exception:  # noqa: BLE001
                pass


def copy_database(src_db: str | Path, dst_db: str | Path) -> None:
    """Copy a SQLite database together with its vector store directory (used for scratch copies)."""
    src, dst = Path(src_db), Path(dst_db)
    close_paths(src, dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst)
    for ext in ("-wal", "-shm"):
        Path(str(dst) + ext).unlink(missing_ok=True)
        if Path(str(src) + ext).exists():
            shutil.copy(str(src) + ext, str(dst) + ext)
    s_dir, d_dir = chroma_dir_for(src), chroma_dir_for(dst)
    if d_dir.exists():
        shutil.rmtree(d_dir, ignore_errors=True)
    if s_dir.exists():
        shutil.copytree(s_dir, d_dir)


# ---------------------------------------------------------------------- repair / migration
def reconcile_chat(conn: sqlite3.Connection) -> int:
    """Re-add chat vectors that are missing from the store, from `embed_cache` (0 API calls). Returns how many."""
    from app.db import blob_to_vec
    st = store_for(conn)
    added = 0
    rows = conn.execute("SELECT id, user_id, created_at_app, text_hash FROM messages "
                        "WHERE role='user' AND exclude_from_memory=0 AND text_hash IS NOT NULL").fetchall()
    have = {int(i) for i in st.chat.get(include=[])["ids"]}
    for r in rows:
        if r["id"] in have:
            continue
        c = conn.execute("SELECT vector FROM embed_cache WHERE text_hash=? LIMIT 1", (r["text_hash"],)).fetchone()
        if c is None:
            continue
        st.chat_upsert(r["id"], r["user_id"], blob_to_vec(c[0]), r["created_at_app"], "user")
        added += 1
    if added:
        logs.event("vectors_reconciled", n=added)
    return added


def migrate_blobs(conn: sqlite3.Connection) -> dict[str, int]:
    """One-off: move vectors stored as BLOB columns (schema before D38) into Chroma, then drop the columns."""
    from app.db import blob_to_vec
    moved = {"ba_chunks": 0, "messages": 0}
    st = store_for(conn)
    cols = {t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in ("ba_chunks", "messages")}
    if "embedding" in cols["ba_chunks"]:
        rows = conn.execute("SELECT chunk_id, doc_id, page, embedding FROM ba_chunks "
                            "WHERE safety_flag=0 AND embedding IS NOT NULL").fetchall()
        for i in range(0, len(rows), 200):
            part = rows[i:i + 200]
            st.ba_replace([r["chunk_id"] for r in part], [blob_to_vec(r["embedding"]) for r in part],
                          [{"doc_id": r["doc_id"], "page": int(r["page"])} for r in part])
        moved["ba_chunks"] = len(rows)
        conn.execute("ALTER TABLE ba_chunks DROP COLUMN embedding")
    if "embedding" in cols["messages"]:
        rows = conn.execute("SELECT id, user_id, role, created_at_app, embedding FROM messages "
                            "WHERE exclude_from_memory=0 AND embedding IS NOT NULL").fetchall()
        for r in rows:
            st.chat_upsert(r["id"], r["user_id"], blob_to_vec(r["embedding"]), r["created_at_app"], r["role"])
        moved["messages"] = len(rows)
        conn.execute("ALTER TABLE messages DROP COLUMN embedding")
    conn.commit()
    if any(moved.values()):
        logs.event("vectors_migrated", **{f"n_{k}": v for k, v in moved.items()})
    return moved
