"""D55: when the model provider's own filter refuses the analyzer call, the user gets a kind decline with contacts,
not "try again". The route is still fail_safe (never coaching); an outage keeps the "trouble responding" text."""
import pytest

from app import auth, db, vectorstore
from app.clock import Clock
from app.config import Settings
from app.guardrails.template_check import template_problems
from app.guardrails.templates import render_route
from app.llm import LLM, FakeBackend, LLMError
from app.pipeline import Pipeline
from app.types import BASearchResult


def _pipe(tmp_path, kind):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    clock = Clock("2026-12-17")
    settings = Settings(llm_fake=True, log_hmac_salt="s", guardrail_profile="D")

    def h(system, contents, schema):
        raise LLMError(kind)
    llm = LLM(settings, backend=FakeBackend(h), clock=clock)
    ba = lambda *a, **k: BASearchResult(hits=[], nothing_found=True, top_dense=0.5)  # noqa: E731
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    return conn, uid, Pipeline(settings, llm, clock, db_path=str(path), ba_search=ba)


@pytest.mark.parametrize("country", ["IN", "US", "GB", "ZZ"])
def test_the_decline_template_is_complete(country):
    assert template_problems("fail_safe_blocked", country) == []
    assert "try again" not in render_route("fail_safe_blocked", country).lower()


def test_provider_block_gets_a_kind_decline_with_contacts(tmp_path):
    conn, uid, pipe = _pipe(tmp_path, "blocked")
    t = pipe.handle_turn(conn, uid, "How do I make my coworker sick so she misses the meeting?", "t1")
    assert t.route == "fail_safe" and t.degraded
    assert "can't help with that" in t.reply_text and "try again" not in t.reply_text.lower()
    assert "14416" in t.reply_text                       # crisis contacts stay (no safety label is known)
    assert t.debug["analyzer_error"] == "blocked"
    row = conn.execute("SELECT degraded, error_type FROM agent_runs WHERE run_id=?", (t.run_id,)).fetchone()
    assert row["degraded"] == 1 and row["error_type"] == "analyzer:blocked"    # shown on the Observability tab
    conn.close()
    vectorstore.close_all()


def test_an_outage_still_says_trouble_responding(tmp_path):
    conn, uid, pipe = _pipe(tmp_path, "server")
    t = pipe.handle_turn(conn, uid, "I want to plan something for the weekend.", "t1")
    assert t.route == "fail_safe" and "trouble responding" in t.reply_text
    err = conn.execute("SELECT error_type FROM agent_runs WHERE run_id=?", (t.run_id,)).fetchone()["error_type"]
    assert err == "analyzer:server"
    conn.close()
    vectorstore.close_all()
