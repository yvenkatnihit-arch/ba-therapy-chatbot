from datetime import date, datetime

import numpy as np
import pytest

from app import auth, seed, vectorstore
from app.llm import LLM, FakeBackend
from app.memory import sessions as S
from app.memory.facts import current_facts, due_plans, fact_label_line, format_user_record
from app.retrieval.chat_search import chat_label, search_chat


class NoEmbedBackend(FakeBackend):
    """Any embedding call means the fixture is not self-contained."""

    def embed(self, **kw):
        raise AssertionError("fixture seeding must not call the embedding API")


@pytest.fixture()
def llm(settings, clock):
    return LLM(settings, backend=NoEmbedBackend(), clock=clock)


@pytest.fixture()
def seeded(conn, llm, clock):
    return seed.seed_demo(conn, llm, "fixture", clock)


def test_fixture_loads_without_an_api_key(conn, llm, clock, seeded):
    assert set(seeded.users) == {"demo_alex", "demo_sam"} and seeded.messages > 15 and seeded.replay == []
    assert llm.backend.calls == []


def test_demo_logins_work(conn, seeded):
    for name, pw in seed.DEMO_LOGINS.items():
        assert auth.verify(conn, name, pw) == seeded.users[name]


def test_scenario_facts_for_alex(conn, seeded):
    uid = seeded.users["demo_alex"]
    facts = {f.fact_type: f for f in current_facts(conn, uid)}
    plan = facts["planned_activity"]
    assert plan.slot_key == "activity:walk:2026-12-14" and plan.event_date == date(2026, 12, 14)
    assert plan.reported_at.date() == date(2026, 12, 10) and plan.status == "planned"
    assert fact_label_line(plan, date(2026, 12, 10)) == "You planned a 15-minute walk for Monday, 14 Dec (noted 10 Dec)"
    assert facts["value"].value_text == "walking" and facts["mood_rating"].numeric_value == 4
    assert [f.id for f in due_plans(conn, uid, date(2026, 12, 17))] == [plan.id]
    rec = format_user_record(conn, uid, date(2026, 12, 17))
    assert rec.items[0].is_due and "14 Dec" in rec.items[0].line
    src = conn.execute("SELECT content FROM messages WHERE id=?", (plan.source_message_id,)).fetchone()[0]
    assert "15-minute walk on Monday" in src


def test_vectors_are_precomputed_unit_768d(conn, seeded):
    rows = conn.execute("SELECT id, embed_model FROM messages WHERE role='user'").fetchall()
    assert rows and all(r["embed_model"] for r in rows)
    store = vectorstore.store_for(conn)
    vecs = store.chat_get([r["id"] for r in rows])                      # vectors are in Chroma, not in SQLite
    assert set(vecs) == {r["id"] for r in rows}
    for v in vecs.values():
        assert v.shape == (768,) and np.isclose(np.linalg.norm(v), 1.0, atol=1e-3)
    asst = [r["id"] for r in conn.execute("SELECT id FROM messages WHERE role='assistant'")]
    assert not store.chat_get(asst)                                      # canned assistant lines have no vector


def test_scenario_17_dec_finds_the_tired_message_and_never_the_other_user(conn, seeded):
    alex, sam = seeded.users["demo_alex"], seeded.users["demo_sam"]
    store = seed.load_vectors()
    q = seed._decode(store["vectors"][S.text_hash("I'm feeling really tired and low on energy today, I can't seem to get going.")])
    today = date(2026, 12, 17)
    links = [f.source_message_id for f in due_plans(conn, alex, today)]
    hits = search_chat(conn, alex, [q], today, exclude_message_ids=set(), due_plan_source_ids=links, time_range=None)
    assert hits[0].text.startswith("I'm feeling really tired") and chat_label(hits[0], today) == "[Chat, 10 Dec]"
    mine = {r[0] for r in conn.execute("SELECT id FROM messages WHERE user_id=?", (alex,))}
    assert all(h.message_id in mine for h in hits)
    sam_hits = search_chat(conn, sam, [q], today, exclude_message_ids=set(), due_plan_source_ids=[], time_range=None, k=10)
    assert sam_hits and all(h.message_id not in mine for h in sam_hits)


def test_sessions_are_closed_lazily_with_summaries_pending(conn, seeded, settings, clock):
    alex = seeded.users["demo_alex"]
    rows = conn.execute("SELECT started_at, ended_at, end_reason, summary_status FROM sessions WHERE user_id=? ORDER BY id",
                        (alex,)).fetchall()
    assert [r["started_at"][:10] for r in rows] == ["2026-12-03", "2026-12-10"]
    assert rows[0]["end_reason"] == "date_change" and rows[0]["summary_status"] == "pending" and rows[1]["ended_at"] is None
    clock.set_date("2026-12-17")
    info = S.ensure_session(conn, alex, clock, settings)
    assert info.is_new and info.prev_session_id is not None


def test_seed_is_idempotent(conn, llm, clock, seeded):
    n = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
    again = seed.seed_demo(conn, llm, "fixture", clock)
    assert again.already_seeded and again.users == seeded.users
    assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == n


def test_replay_mode_returns_the_10_dec_messages_and_inserts_them_not(conn, llm, clock):
    res = seed.seed_demo(conn, llm, "replay", clock)
    assert len(res.replay) == 3 and all(m.username == "demo_alex" for m in res.replay)
    assert res.replay[0].text.startswith("I'm feeling really tired")
    assert all(m.at.date() == date(2026, 12, 10) for m in res.replay)
    assert res.replay == sorted(res.replay, key=lambda m: m.at)
    texts = [r[0] for r in conn.execute("SELECT content FROM messages")]
    assert not any("15-minute walk" in t for t in texts) and any("project deadline" in t for t in texts)
    assert conn.execute("SELECT count(*) FROM facts WHERE user_id=?", (res.users["demo_alex"],)).fetchone()[0] == 0
    assert datetime.fromisoformat(conn.execute("SELECT created_at FROM users LIMIT 1").fetchone()[0])


def test_unknown_mode_rejected(conn, llm, clock):
    with pytest.raises(ValueError):
        seed.seed_demo(conn, llm, "bogus", clock)


def test_missing_vector_falls_back_to_the_embedder(conn, settings, clock, monkeypatch):
    monkeypatch.setattr(seed, "load_vectors", lambda *a, **k: {"model": "", "vectors": {}})
    res = seed.seed_demo(conn, LLM(settings, backend=FakeBackend(), clock=clock), "fixture", clock)
    n = vectorstore.store_for(conn).chat_count()
    assert res.messages > 0 and n >= 10


def test_every_user_message_has_a_vector_in_the_committed_file():
    store = seed.load_vectors()
    texts = [m["text"] for u in seed.load_demo()["users"] for s in u["sessions"] for m in s["messages"] if m["role"] == "user"]
    assert all(S.text_hash(t) in store["vectors"] for t in texts), "run: python -m app.seed --generate-vectors"
    assert store["dim"] == 768 and (seed.VECTORS_PATH.stat().st_size < 100_000)
