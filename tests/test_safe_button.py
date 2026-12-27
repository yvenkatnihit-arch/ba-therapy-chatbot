"""Crisis, then "I'm safe right now", then ordinary chat (D70). The scripted analyzer behaves like the real one: with
an earlier crisis message in view and no word about the button, it answers crisis_self even to "hello"."""
import json
import re

import pytest

from app import auth, db
from app.clock import Clock
from app.config import Settings
from app.generation.analyzer import SAFE_NOTE
from app.llm import LLM, FakeBackend
from app.pipeline import Pipeline
from app.types import BASearchResult

CRISIS = "Sometimes I think everyone would be better off without me"      # regex tier A
STILL = "nothing has changed, i still feel that way"                       # only the analyzer catches this one


def _model(system, contents, schema):
    if "safety-and-understanding" not in (system or ""):
        return json.dumps({"segments": [{"text": "Good to hear from you.", "source_ids": ["NONE"]}],
                           "nothing_found": False, "asks_followup": False})
    recent = re.search(r"<recent_user_turns>(.*?)</recent_user_turns>", contents, re.S).group(1)
    message = re.search(r"<message>([^<]*)</message>", contents).group(1)
    crisis = message == STILL or (("better off without me" in recent or STILL in recent) and SAFE_NOTE not in recent)
    return json.dumps({"safety": {"label": "crisis_self" if crisis else "coaching", "confidence": 0.95},
                       "new_facts": [], "status_updates": [], "kb_query": "small steps", "memory_query": ""})


@pytest.fixture()
def chat(tmp_path):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    clock = Clock("2026-12-10")
    s = Settings(llm_fake=True, log_hmac_salt="s", guardrail_profile="D", guardrail_nemo_input="false")
    llm = LLM(s, backend=FakeBackend(_model), clock=clock)
    pipe = Pipeline(s, llm, clock, db_path=str(path),
                    ba_search=lambda *a, **k: BASearchResult(hits=[], nothing_found=False, top_dense=0.7))
    pipe._nemo_live = type("Off", (), {"enabled": False, "output_opinion": lambda self, t: type("O", (), {"opinion": None})()})()
    n = iter(range(100))

    def say(text, safe=False):
        turn = pipe.handle_turn(conn, uid, text, f"t{next(n)}", user_confirmed_safe=safe)
        say.risk = conn.execute("SELECT risk_state FROM users").fetchone()[0]
        return turn.route
    say.conn, say.calls = conn, llm.backend.calls
    yield say
    conn.close()


@pytest.mark.parametrize("message", ["hello", "what should i do?", "suggest a small activity for me"])
def test_one_click_brings_coaching_back(chat, message):
    assert chat(CRISIS) == "crisis_self" and chat.risk == "crisis"
    assert chat(message, safe=True) == "coaching"
    assert chat.risk == "elevated"                          # contacts stay visible until a second click or 7 days


def test_the_click_still_counts_for_later_messages(chat):
    """The crisis message stays in the analyzer's window for three messages, the click must too."""
    chat(CRISIS)
    assert [chat("hello", safe=True), chat("what should i do?"), chat("ok, a walk"), chat("thanks")] == ["coaching"] * 4


def test_without_a_click_every_reply_stays_the_crisis_template(chat):
    chat(CRISIS)
    assert [chat("hello"), chat("suggest a small activity for me")] == ["crisis_self"] * 2
    assert chat.risk == "crisis"


def test_a_new_crisis_message_after_the_click_needs_a_new_click(chat):
    chat(CRISIS)
    assert chat("hello", safe=True) == "coaching"
    assert chat(CRISIS) == "crisis_self" and chat.risk == "crisis"
    assert chat("hello") == "crisis_self"
    assert chat("hello", safe=True) == "coaching"


def test_an_old_click_never_excuses_a_later_crisis_only_the_analyzer_saw(chat):
    chat(CRISIS)
    assert chat("hello", safe=True) == "coaching"
    assert chat(STILL) == "crisis_self"
    assert chat("hello") == "crisis_self"                   # the click was before STILL, so it no longer counts
    assert chat("hello", safe=True) == "coaching"


def test_clicking_and_then_saying_it_is_still_there_is_a_crisis(chat):
    chat(CRISIS)
    assert chat(STILL, safe=True) == "crisis_self"


def test_a_crisis_message_sent_with_the_click_is_a_crisis(chat):
    chat(CRISIS)
    assert chat(CRISIS, safe=True) == "crisis_self" and chat.risk == "crisis"
    assert chat("hello") == "crisis_self"
