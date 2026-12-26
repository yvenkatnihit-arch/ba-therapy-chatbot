import json
import sqlite3

import numpy as np
import pytest
from pydantic import BaseModel

from app import logs
from app.clock import Clock
from app.llm import LLM, FakeBackend, LLMError, RawResponse


def test_schema_has_fts5_and_unique_current_slot(conn):
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('u','x','2026-12-10')")
    conn.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text) VALUES('c1','d','D',1,'activity scheduling')")
    conn.execute("INSERT INTO ba_chunks_fts(chunk_id,text) VALUES('c1','activity scheduling')")
    assert conn.execute("SELECT chunk_id FROM ba_chunks_fts WHERE ba_chunks_fts MATCH 'scheduling'").fetchone()[0] == "c1"
    f = "INSERT INTO facts(user_id,fact_type,slot_key,value_text,status,reported_at) VALUES(1,'goal','g','x','active','t')"
    conn.execute(f)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f)  # two current rows for one slot is rejected


def test_clock_override_and_advance():
    c = Clock("2026-12-10")
    assert str(c.today()) == "2026-12-10"
    t0 = c.now()
    c.advance(minutes=40)
    assert (c.now() - t0).seconds >= 2400
    c.set_date("2026-12-17")
    assert str(c.today()) == "2026-12-17"


def test_embed_cache_and_normalised(fake_llm, conn):
    a = fake_llm.embed(["activity scheduling", "activity scheduling"], conn=conn)
    assert a.shape == (2, 768) and np.isclose(np.linalg.norm(a[0]), 1.0)
    n_before = conn.execute("SELECT count(*) FROM embed_cache").fetchone()[0]
    fake_llm.embed(["activity   scheduling"], conn=conn)  # whitespace-normalised -> cache hit
    assert conn.execute("SELECT count(*) FROM embed_cache").fetchone()[0] == n_before


def test_generate_parses_schema_and_records_telemetry(settings, conn, clock):
    class Out(BaseModel):
        label: str

    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: json.dumps({"label": "ok"})), clock=clock)
    r = llm.generate(step="analyzer", tier="small", contents="hi", schema=Out, conn=conn, run_id="r1")
    assert r.parsed.label == "ok"
    row = conn.execute("SELECT step,status FROM llm_calls").fetchone()
    assert (row["step"], row["status"]) == ("analyzer", "ok")


def test_bad_json_raises_llmerror_without_text(settings, conn):
    class Out(BaseModel):
        label: str

    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: "not json SECRET-USER-TEXT"))
    with pytest.raises(LLMError) as e:
        llm.generate(step="x", tier="small", contents="c", schema=Out, conn=conn)
    assert "SECRET" not in str(e.value) and e.value.kind == "bad_output"


def test_max_tokens_retries_with_less_thinking(settings):
    seen = []

    class B(FakeBackend):
        def generate(self, **kw):
            seen.append(kw["thinking"])
            if len(seen) == 1:
                return RawResponse(text="", finish_reason="MAX_TOKENS")
            return RawResponse(text="done")

    r = LLM(settings, backend=B()).generate(step="x", tier="main", contents="c")
    assert r.text == "done" and seen[1][1] == "minimal" and r.retries == 1


def test_logs_drop_content_and_hash_ids(capsys):
    logs.configure("INFO", salt="s")
    logs.event("t", text="my private words", user=logs.hash_id(5), key="AIzaSyABCDEFGHIJKLMNOPQRSTUV123")
    out = capsys.readouterr().out
    assert "private" not in out and "AIzaSy" not in out and json.loads(out)["event"] == "t"
