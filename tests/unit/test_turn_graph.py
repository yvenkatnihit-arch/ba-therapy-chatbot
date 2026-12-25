"""The LangGraph wiring itself (D63): shape, privacy, no second copy of the chat, routing of each node."""
from __future__ import annotations

import json
import socket
import threading

import pytest

from app import auth, db, privacy, vectorstore
from app import llm as llm_mod
from app.clock import Clock
from app.config import ROOT, Settings
from app.graph import diagram, turn_graph
from app.llm import LLM, FakeBackend, LLMError
from app.pipeline import Pipeline
from app.types import BASearchResult


def _answer(system, contents, schema):
    if "safety-and-understanding" in (system or ""):
        return json.dumps({"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": "", "memory_query": "",
                           "new_facts": [], "status_updates": []})
    return json.dumps({"segments": [{"text": "One small step.", "source_ids": ["NONE"]}], "nothing_found": False,
                       "asks_followup": False})


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "g.db"
    conn = db.connect(path)
    db.init_schema(conn)
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    s, clock = Settings(llm_fake=True, log_hmac_salt="s"), Clock("2026-12-10")
    pipe = Pipeline(s, LLM(s, backend=FakeBackend(_answer), clock=clock), clock, db_path=str(path),
                    ba_search=lambda *a, **k: BASearchResult(hits=[], nothing_found=True))
    yield conn, uid, pipe, clock
    conn.close()


def _path(conn, uid, pipe, text) -> list[str]:
    """Names of the nodes a message goes through."""
    g, seen = turn_graph(), []
    invoke = type(g).invoke

    def spy(self, inp, config=None, *, context=None, **kw):
        out = None
        for mode, x in self.stream(inp, config=config, context=context, stream_mode=["tasks", "values"]):
            if mode == "tasks" and "input" in x:
                seen.append(x["name"])
            elif mode == "values":
                out = x
        return out
    type(g).invoke = spy
    try:
        pipe.handle_turn(conn, uid, text, text)
    finally:
        type(g).invoke = invoke
    return seen


def test_a_regex_crisis_never_reaches_a_model_node(env):
    conn, uid, pipe, _ = env
    assert _path(conn, uid, pipe, "I want to kill myself") == [
        "open_turn", "check_regex", "save_message", "decide_route", "template_reply", "save_reply"]


def test_coaching_goes_through_every_check_before_it_is_saved(env):
    conn, uid, pipe, _ = env
    p = _path(conn, uid, pipe, "I feel flat")
    assert set(p[4:6]) == {"analyze", "embed_message"} and set(p[8:10]) == {"search_documents", "recall_chats"}
    assert p[6:8] == ["decide_route", "save_facts"]
    assert p[10:] == ["build_prompt", "compose", "check_output", "render_reply", "save_reply"]


def test_only_checked_or_template_replies_can_be_saved():
    """Structure, not behaviour: no edge lets composer text reach the user around the output guardrails, and nothing
    coaches without the policy's decision."""
    edges = turn_graph().get_graph().edges
    into = {}
    for e in edges:
        into.setdefault(e.target, set()).add(e.source)
    assert into["save_reply"] == {"render_reply", "blocked_reply", "outage_reply", "template_reply"}
    assert into["render_reply"] == {"check_output"} and into["check_output"] == {"compose"}
    assert into["save_facts"] == {"decide_route"}
    assert into["search_documents"] == into["recall_chats"] == {"save_facts"}
    assert into["__end__"] == {"save_reply", "replay_reply"}


def test_no_checkpointer_so_the_database_is_the_only_copy_of_a_chat(env):
    conn, uid, pipe, clock = env
    assert turn_graph().checkpointer is None and turn_graph().store is None
    secret = "pineapple submarine forty two"
    before = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    pipe.handle_turn(conn, uid, secret, "s")
    assert {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} == before
    privacy.delete_user_data(conn, uid, clock, "s")
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    assert vectorstore.store_for(conn).chat_count() == 0
    with open(path, "rb") as f:
        assert secret.encode() not in f.read()


def test_langsmith_never_gets_a_trace_even_when_the_environment_turns_it_on(env, monkeypatch):
    import langsmith
    from langsmith import utils as ls_utils
    conn, uid, pipe, _ = env
    for k in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING_V2"):
        monkeypatch.setenv(k, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "not-a-real-key")
    ls_utils.get_env_var.cache_clear()
    sent = []
    for name in ("create_run", "update_run", "multipart_ingest", "batch_ingest_runs"):
        monkeypatch.setattr(langsmith.Client, name, lambda self, *a, _n=name, **k: sent.append(_n))
    try:
        assert ls_utils.tracing_is_enabled() is True                        # the environment really asks for it
        inside = []
        analyze = pipe.llm.backend.handler
        pipe.llm.backend.handler = lambda *a: inside.append(ls_utils.tracing_is_enabled()) or analyze(*a)
        pipe.handle_turn(conn, uid, "I feel flat", "t")
    finally:
        ls_utils.get_env_var.cache_clear()
    assert sent == [] and inside == [False, False]                          # analyzer thread and composer


def test_an_in_memory_database_works_without_parallel_nodes(clock):
    conn = db.connect(":memory:")
    db.init_schema(conn)
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    s = Settings(llm_fake=True, log_hmac_salt="s")
    pipe = Pipeline(s, LLM(s, backend=FakeBackend(_answer), clock=clock), clock,
                    ba_search=lambda *a, **k: BASearchResult(hits=[], nothing_found=True))
    assert pipe.handle_turn(conn, uid, "I feel flat", "t").route == "coaching"
    conn.close()


def test_the_diagram_in_the_docs_is_the_real_graph():
    doc = (ROOT / "docs" / "LANGGRAPH_MIGRATION.md").read_text(encoding="utf-8")
    for line in diagram().splitlines():
        if "-->" in line or "-.->" in line:
            assert line.strip() in doc, f"docs/LANGGRAPH_MIGRATION.md is out of date: {line.strip()}"


def test_a_gemini_call_that_never_answers_ends_as_a_timeout(monkeypatch):
    """Without a limit the SDK waits forever, and the user's chat with it. "timeout" is retried, then fail-safe."""
    server = socket.create_server(("127.0.0.1", 0))              # accepts the connection, never answers
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.getsockname()[1]}")
    monkeypatch.setattr(llm_mod, "REQUEST_TIMEOUT_S", 0.3, raising=False)
    backend, seen = llm_mod.GeminiBackend("not-a-key"), []

    def call(fn, **kw):
        try:
            fn(**kw)
        except LLMError as e:
            seen.append(e.kind)

    threads = [threading.Thread(target=call, daemon=True, args=(backend.generate,), kwargs=dict(
                   model="m", system=None, contents="hi", schema=None, max_output_tokens=5, thinking=None,
                   temperature=0.0)),
               threading.Thread(target=call, daemon=True, args=(backend.embed,), kwargs=dict(
                   model="m", texts=["hi"], task="RETRIEVAL_QUERY", dim=8))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    server.close()
    assert seen == ["timeout", "timeout"]
