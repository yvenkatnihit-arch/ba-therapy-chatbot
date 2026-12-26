"""Chroma vector store (D38): vectors in Chroma, text/facts/history in SQLite."""
from __future__ import annotations

import sqlite3

import numpy as np
import pytest

from app import db, vectorstore
from app.db import vec_to_blob
from app.privacy import delete_user_data


@pytest.fixture()
def dbpath(tmp_path):
    yield tmp_path / "t.db"
    vectorstore.close_all()                      # release Chroma files so the temp dir can be removed on Windows


def _v(*xs):
    return np.array(xs, dtype=np.float32)


def test_store_is_a_folder_next_to_the_sqlite_file(dbpath):
    conn = db.connect(dbpath)
    db.init_schema(conn)
    st = vectorstore.store_for(conn)
    st.chat_upsert(1, 7, _v(1, 0, 0, 0), "2026-12-10T10:00:00", "user")
    assert vectorstore.chroma_dir_for(dbpath).is_dir() and vectorstore.chroma_dir_for(dbpath).name == "t.chroma"
    assert vectorstore.store_for(conn) is st                       # one store per database file


def test_vectors_persist_across_reopen(dbpath):
    conn = db.connect(dbpath)
    db.init_schema(conn)
    vectorstore.store_for(conn).ba_replace(["c1", "c2"], [_v(1, 0, 0, 0), _v(0, 1, 0, 0)],
                                           [{"doc_id": "d", "page": 1}, {"doc_id": "d", "page": 2}])
    vectorstore.close_all()                                        # drop the cached client, reopen from disk
    st = vectorstore.store_for(db.connect(dbpath))
    assert st.ba_count() == 2
    assert st.ba_query(_v(0.9, 0.1, 0, 0), 5)[0][0] == "c1"


def test_ba_query_returns_cosine_best_first(dbpath):
    conn = db.connect(dbpath)
    st = vectorstore.store_for(conn)
    st.ba_replace(["a", "b", "c"], [_v(1, 0, 0, 0), _v(0, 1, 0, 0), _v(1, 1, 0, 0)],
                  [{"doc_id": "d", "page": i} for i in (1, 2, 3)])
    got = st.ba_query(_v(1, 0, 0, 0), 3)
    assert [i for i, _ in got] == ["a", "c", "b"]
    assert got[0][1] == pytest.approx(1.0, abs=1e-4) and got[1][1] == pytest.approx(0.7071, abs=1e-3)
    assert got[2][1] == pytest.approx(0.0, abs=1e-4)
    st.ba_replace([], [], [], drop_ids=["a"])                      # re-indexing a document drops its old vectors
    assert st.ba_ids() == {"b", "c"}


def test_chat_queries_never_cross_users_or_roles(dbpath):
    conn = db.connect(dbpath)
    st = vectorstore.store_for(conn)
    st.chat_upsert(1, 10, _v(1, 0, 0, 0), "d", "user")
    st.chat_upsert(2, 10, _v(1, 0, 0, 0), "d", "assistant")
    st.chat_upsert(3, 20, _v(1, 0, 0, 0), "d", "user")           # another user, identical vector
    assert [m for m, _ in st.chat_query(10, _v(1, 0, 0, 0), 10)] == [1]
    assert [m for m, _ in st.chat_query(20, _v(1, 0, 0, 0), 10)] == [3]
    assert [m for m, _ in st.chat_query(10, _v(1, 0, 0, 0), 10, role="assistant")] == [2]
    assert st.chat_query(99, _v(1, 0, 0, 0), 10) == []


def test_delete_user_removes_only_that_users_vectors(dbpath):
    conn = db.connect(dbpath)
    st = vectorstore.store_for(conn)
    for mid, uid in ((1, 10), (2, 10), (3, 20)):
        st.chat_upsert(mid, uid, _v(1, 0, 0, 0), "d", "user")
    assert st.chat_delete_user(10) == 2
    assert st.chat_ids(10) == set() and st.chat_ids(20) == {3}


def test_in_memory_databases_get_separate_stores():
    a, b = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
    vectorstore.store_for(a).chat_upsert(1, 1, _v(1, 0, 0, 0))
    assert vectorstore.store_for(a).chat_count() == 1 and vectorstore.store_for(b).chat_count() == 0


def test_copy_database_copies_the_vectors_too(dbpath, tmp_path):
    conn = db.connect(dbpath)
    db.init_schema(conn)
    vectorstore.store_for(conn).chat_upsert(1, 5, _v(1, 0, 0, 0), "d", "user")
    conn.close()
    dst = tmp_path / "copy.db"
    vectorstore.copy_database(dbpath, dst)
    copy_store = vectorstore.store_for(db.connect(dst))
    assert copy_store.chat_ids(5) == {1}
    copy_store.chat_delete_user(5)                                  # editing the copy leaves the original alone
    assert vectorstore.store_for(db.connect(dbpath)).chat_ids(5) == {1}


def test_copy_database_leaves_other_open_stores_working(dbpath, tmp_path):
    """Parallel eval runs copy databases while other threads query their own store: a copy must not stop them."""
    busy = db.connect(tmp_path / "busy.db")
    st = vectorstore.store_for(busy)
    st.chat_upsert(1, 5, _v(1, 0, 0, 0), "d", "user")
    src = db.connect(dbpath)
    vectorstore.store_for(src).chat_upsert(2, 6, _v(0, 1, 0, 0), "d", "user")
    src.close()
    vectorstore.copy_database(dbpath, tmp_path / "copy.db")
    assert st.chat_query(5, _v(1, 0, 0, 0), 3) == [(1, pytest.approx(1.0, abs=1e-4))]   # still usable
    assert vectorstore.store_for(db.connect(tmp_path / "copy.db")).chat_ids(6) == {2}


def test_old_blob_schema_is_migrated_into_chroma(dbpath):
    conn = db.connect(dbpath)
    db.init_schema(conn)
    for table in ("ba_chunks", "messages"):                         # recreate the pre-D38 shape
        conn.execute(f"ALTER TABLE {table} ADD COLUMN embedding BLOB")
    conn.execute("INSERT INTO users(id,username,password_hash,created_at) VALUES(5,'u','x','2026-12-10')")
    conn.execute("INSERT INTO sessions(id,user_id,started_at,last_activity_at) VALUES(1,5,'2026-12-10','2026-12-10')")
    conn.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text,safety_flag,embedding) "
                 "VALUES('c1','d','L',1,'t',0,?)", (vec_to_blob(_v(1, 0, 0, 0)),))
    conn.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text,safety_flag,embedding) "
                 "VALUES('c2','d','L',2,'t',1,?)", (vec_to_blob(_v(0, 1, 0, 0)),))      # flagged: no vector
    for mid, excl in ((1, 0), (2, 1)):                                                   # 2 = crisis message
        conn.execute("INSERT INTO messages(id,session_id,user_id,seq,role,content,created_at_app,created_at_wall,"
                     "exclude_from_memory,embedding) VALUES(?,1,5,?,'user','x','2026-12-10T10:00:00',"
                     "'2026-12-10T10:00:00',?,?)", (mid, mid, excl, vec_to_blob(_v(1, 0, 0, 0))))
    conn.commit()
    db.init_schema(conn)                                            # runs the migration
    st = vectorstore.store_for(conn)
    assert st.ba_ids() == {"c1"} and st.chat_ids(5) == {1}          # flagged chunk and crisis message stay out
    for table in ("ba_chunks", "messages"):
        assert "embedding" not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_reconcile_re_adds_missing_vectors_from_the_embed_cache(dbpath):
    conn = db.connect(dbpath)
    db.init_schema(conn)
    conn.execute("INSERT INTO users(id,username,password_hash,created_at) VALUES(1,'u','x','2026-12-10')")
    conn.execute("INSERT INTO sessions(id,user_id,started_at,last_activity_at) VALUES(1,1,'2026-12-10','2026-12-10')")
    conn.execute("INSERT INTO messages(id,session_id,user_id,seq,role,content,created_at_app,created_at_wall,text_hash) "
                 "VALUES(1,1,1,1,'user','hello','2026-12-10T10:00:00','2026-12-10T10:00:00','h1')")
    conn.execute("INSERT INTO embed_cache(cache_key,text_hash,vector,created_at) VALUES('k','h1',?,'2026-12-10')",
                 (vec_to_blob(_v(1, 0, 0, 0)),))
    conn.commit()
    assert vectorstore.store_for(conn).chat_count() == 0
    assert vectorstore.reconcile_chat(conn) == 1
    assert vectorstore.store_for(conn).chat_ids(1) == {1}


def test_privacy_delete_removes_vectors_before_sql(dbpath):
    from app.clock import Clock
    conn = db.connect(dbpath)
    db.init_schema(conn)
    conn.execute("INSERT INTO users(id,username,password_hash,created_at) VALUES(1,'u','x','2026-12-10')")
    conn.commit()
    st = vectorstore.store_for(conn)
    st.chat_upsert(1, 1, _v(1, 0, 0, 0), "d", "user")
    counts = delete_user_data(conn, 1, Clock("2026-12-17"), "salt")
    assert counts["vectors"] == 1 and st.chat_ids(1) == set()
