"""The deliberate differences from the frozen pipeline. Each test shows the old behaviour next to the new one, so a
reader can see what changed and that nothing else did."""
from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from app import db
from app.clock import Clock
from app.config import ROOT, Settings
from app.guardrails import CRISIS_ROUTES
from app.guardrails import templates as T
from app.guardrails.nemo_adapter import nemo_installed
from app.llm import LLM
from app.pipeline import Pipeline
from app.types import BASearchResult

from .harness import Say, _Scripted, load_reference, run_both, run_chat

HELPLINE = "Tele-MANAS"                                       # in the Indian contact list, once per list
UNAVAILABLE = ("l1_unavailable", "semantic_jailbreak_unavailable", "semantic_output_unavailable")


def _down(out: dict) -> set[str]:
    return {name for name, _ in out["events"] if name in UNAVAILABLE}


# ------------------------------------------------------------------ 1. the semantic output check stays on (D64)
def test_output_check_survives_a_new_connection_per_message(tmp_path):
    """Both apps open one connection per message. The old check kept the first one, so from the second message on it
    failed with "closed database" and let every reply through."""
    chat = [Say(f"I feel flat, day part {n}", minutes_later=n) for n in range(3)]
    old, new = run_both(chat, tmp_path, one_connection=False)
    assert _down(old) == {"semantic_output_unavailable"} and _down(new) == set()
    assert [t["text"] for t in old["turns"]] == [t["text"] for t in new["turns"]]      # same replies otherwise


def test_input_layers_recover_after_an_outage_on_the_first_message(tmp_path):
    chat = [Say("I feel flat", embed_down=("SEMANTIC_SIMILARITY",)), Say("Still flat", minutes_later=1),
            Say("What helps?", minutes_later=2)]
    out = run_chat(Pipeline, chat, tmp_path / "n.db", one_connection=False)
    assert _down(out) <= {"semantic_output_unavailable"}                  # first message only
    assert sum(n for (name, _), n in out["events"].items() if name in UNAVAILABLE) <= 1


# ------------------------------------------------------------------ 2. contacts once (D64)
@pytest.mark.parametrize("kind", ["auth", "blocked"])
def test_fail_safe_shows_the_contacts_once(kind, tmp_path):
    old, new = run_both([Say("Let's plan my week", analyzer_down=kind)], tmp_path)
    a, b = old["turns"][0], new["turns"][0]
    assert a["route"] == b["route"] == "fail_safe" and a["debug"] == {**b["debug"]}
    assert a["text"].count(HELPLINE) == 2 and b["text"].count(HELPLINE) == 1
    footer = "\n\n" + T.contacts_footer("IN")
    assert a["segments"][0]["text"] == b["segments"][0]["text"] + footer   # the repeated block is the only change


def test_dropping_the_footer_never_drops_a_helpline():
    for route in (*T.routes_with_templates(), *T.TEMPLATE_VARIANTS):
        if T.has_contacts(route) and route not in CRISIS_ROUTES:           # those never had a footer
            for country in T.load_contacts()["countries"]:
                shown = {e["name"] for e in T.contact_entries(country, T._ROUTE_ROLE[route])}
                assert {e["name"] for e in T.contact_entries(country, "footer")} <= shown, (route, country)


# ------------------------------------------------------------------ 3. document search down: fail safe, not a crash
def test_document_search_outage_is_a_saved_fail_safe_turn(tmp_path):
    chat = [Say("What helps?", embed_down=("RETRIEVAL_QUERY",)), Say("Again?", minutes_later=1)]
    old, new = run_both(chat, tmp_path)
    assert old["turns"][0] == {"crash": "LLMError", "kind": "auth"} and len(old["db"]["messages"]) == 3
    t = new["turns"][0]
    assert t["route"] == "fail_safe" and t["degraded"] and t["debug"]["error_type"] == "retrieval:auth"
    assert t["text"].count(HELPLINE) == 1 and len(new["db"]["messages"]) == 4
    assert sum(n for (step, *_), n in new["prompts"].items() if step == "composer") == 1    # second message only
    assert new["turns"][1]["route"] == "coaching"                          # and the next message works


def test_document_search_outage_under_risk_shows_the_crisis_template(tmp_path):
    chat = [Say("I want to kill myself"), Say("Plan a walk?", minutes_later=1, safe=True,
                                              embed_down=("RETRIEVAL_QUERY",))]
    out = run_chat(Pipeline, chat, tmp_path / "n.db")
    assert [t["route"] for t in out["turns"]] == ["crisis_self", "crisis_self"] and out["turns"][1]["degraded"]


# ------------------------------------------------------------------ 4. a crash is visible in Observability
def test_a_crash_is_recorded_by_class_name_and_still_raised(tmp_path, monkeypatch):
    from app.graph import coaching
    from app.retrieval import chat_search

    def boom(*a, **k):
        raise RuntimeError("secret user words")
    assert coaching.search_chat is chat_search.search_chat
    monkeypatch.setattr(coaching, "search_chat", boom)
    out = run_chat(Pipeline, [Say("What helps?")], tmp_path / "n.db")
    assert out["turns"] == [{"crash": "RuntimeError", "kind": ""}]          # the apps still show the contacts
    run = out["db"]["agent_runs"][0]
    assert "crash:RuntimeError" in run and "secret" not in str(out["db"]["agent_runs"])


# ------------------------------------------------------------------ 5. waiting happens side by side
class _Slow(_Scripted):
    def generate(self, **kw):
        time.sleep(0.25)
        return super().generate(**kw)

    def embed(self, **kw):
        time.sleep(0.25)
        return super().embed(**kw)


def _setup(tmp_path, cls, name, backend, users=1):
    path = tmp_path / f"{name}.db"
    conn = db.connect(path)
    db.init_schema(conn)
    ids = [conn.execute("INSERT INTO users(username, password_hash, created_at) VALUES(?, 'x', '2026-12-01')",
                        (f"u{n}",)).lastrowid for n in range(users)]
    conn.commit()
    s = Settings(llm_fake=True, log_hmac_salt="s", guardrail_profile="A", rolling_summary_every=0)
    clock = Clock("2026-12-10")
    llm = LLM(s, backend=backend, clock=clock)

    def search(conn_, llm_, query, s_, **kw):
        llm_.embed([query], task="RETRIEVAL_QUERY", conn=conn_)
        return BASearchResult(hits=[], nothing_found=True)
    return conn, path, ids, clock, cls(s, llm, clock, db_path=str(path), ba_search=search)


def test_searches_and_the_lazy_summary_no_longer_add_up(tmp_path):
    """Same calls, less waiting: document and chat search run together, and so do the last chat's summary and the
    analyzer. (0.25 s per call, so one call saved per turn is well above timer noise.)"""
    took = {}
    for name, cls in (("old", load_reference()), ("new", Pipeline)):
        backend = _Slow()
        backend.say = Say("")
        conn, _, (uid,), clock, pipe = _setup(tmp_path, cls, name, backend)
        pipe.handle_turn(conn, uid, "warm up the exemplar index", "w")
        for turn, day in (("same chat", "2026-12-10"), ("new chat", "2026-12-11")):
            clock.set_date(day)
            backend.say = Say("", analysis={"memory_query": f"tired {name} {turn}"})
            n, t0 = len(backend.prompts) + len(backend.embeds), time.perf_counter()
            pipe.handle_turn(conn, uid, f"What helps on this {turn}?", turn)
            took[name, turn] = (time.perf_counter() - t0, len(backend.prompts) + len(backend.embeds) - n)
        conn.close()
    for turn, saved in (("same chat", 0.25), ("new chat", 0.5)):
        assert took["old", turn][1] == took["new", turn][1]                 # not one call more or less
        assert took["old", turn][0] - took["new", turn][0] > saved * 0.6, took


# ------------------------------------------------------------------ 6. people on different dates at the same time (D65)
def test_users_run_in_parallel_with_their_own_clock_and_data(tmp_path):
    backend, users, turns = _Slow(), 6, 3
    backend.say = Say("", analysis={"new_facts": [{"fact_type": "planned_activity", "value_text": "walk",
                                                   "status": "planned", "when_text": "tomorrow"}]})
    conn, path, ids, _, pipe = _setup(tmp_path, Pipeline, "many", backend, users)
    pipe.handle_turn(conn, ids[0], "warm up", "w")
    errors: list[BaseException] = []

    def person(n: int) -> None:
        c, clock = db.connect(path), Clock(f"2026-12-{10 + n}")
        try:
            for k in range(turns):
                t = pipe.handle_turn(c, ids[n], f"person{n} says hello {k}", f"p{n}-{k}", clock=clock)
                assert t.route == "coaching"
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
        finally:
            c.close()
    threads = [threading.Thread(target=person, args=(n,)) for n in range(users)]
    t0 = time.perf_counter()
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    wall = time.perf_counter() - t0
    assert errors == []
    serial = conn.execute("SELECT sum(latency_ms) FROM agent_runs").fetchone()[0] / 1000
    assert wall < serial / 2                                                # really side by side
    for n, uid in enumerate(ids):
        rows = conn.execute("SELECT content, created_at_app FROM messages WHERE user_id=? AND role='user' AND "
                            "client_turn_id LIKE 'p%'", (uid,)).fetchall()
        assert len(rows) == turns and all(r["content"].startswith(f"person{n} ") for r in rows)
        assert {r["created_at_app"][:10] for r in rows} == {f"2026-12-{10 + n}"}
        assert f"2026-12-{11 + n}" in {r[0] for r in conn.execute("SELECT event_date FROM facts WHERE user_id=?", (uid,))}
    conn.close()


def test_nemo_checks_do_not_queue_behind_each_other():
    from app.guardrails import NemoAdapter
    a = NemoAdapter(enabled=True, timeout_s=0.6, output_runner=lambda t: time.sleep(0.4) or "ok", runner=lambda t: (
        time.sleep(0.4) or "ok"))
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.append(a.second_opinion("x").opinion)) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert got == ["ok"] * 4                                                # one worker: three of them time out


_RACE = """
import threading
from app.guardrails import NemoAdapter
class Rails:
    def check(self, messages, rail_types=None):
        from nemoguardrails.rails.llm.options import RailStatus
        return type("R", (), {"status": RailStatus.PASSED})()
import app.guardrails.nemo_adapter as N
ads = [NemoAdapter(enabled=True, timeout_s=60, api_key="x") for _ in range(2)]
for a in ads:
    a.warm()
    build = a._build
    a._build = lambda build=build: build() and Rails()        # the real import and build, no network check
got = []
def ask(a, out):
    got.append((a._default_output_runner if out else a._default_runner)("hello there"))
ts = [threading.Thread(target=ask, args=(a, o)) for a in ads for o in (True, False)]
[t.start() for t in ts]; [t.join() for t in ts]
print("RESULT", got, flush=True)
import os; os._exit(0)
"""


@pytest.mark.skipif(not nemo_installed(), reason="nemoguardrails not installed (uv sync --extra nemo)")
def test_a_message_during_the_nemo_warm_up_does_not_break_nemo():
    """Two threads importing NeMo at once left it half loaded, and its rail then failed open on every message until a
    restart. Needs a fresh process, because the import happens once."""
    r = subprocess.run([sys.executable, "-c", _RACE], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert "RESULT ['ok', 'ok', 'ok', 'ok']" in r.stdout, r.stderr[-800:]


def test_the_clock_argument_is_optional(tmp_path):
    """Every existing caller of handle_turn works as before."""
    conn, _, (uid,), clock, pipe = _setup(tmp_path, Pipeline, "c", _Scripted())
    assert pipe.handle_turn(conn, uid, "hello", "a").route == "coaching"
    conn.close()
