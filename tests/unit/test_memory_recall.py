"""Memory across turns (D47, D48): the coach's own earlier replies on request, the coach's last reply for the
analyzer, the 'not found' line only for BA questions."""
import json
import re
from dataclasses import replace

import numpy as np
import pytest

from app import auth, db, vectorstore
from app.clock import Clock
from app.config import Settings
from app.generation.analyzer import build_analyzer_input
from app.generation.render import DISCLAIMER, NOT_FOUND_LINE, PARTIAL_LINE, coach_words
from app.llm import LLM, FakeBackend
from app.memory import sessions as sess
from app.pipeline import Pipeline
from app.retrieval.chat_search import asks_about_my_replies, search_chat
from app.types import BAHit, BASearchResult

HIT = BAHit(chunk_id="c-leeds-12", doc_id="11_leeds", doc_label="Leeds BA-M manual", page=12, score=1.0,
            dense_score=0.9, text="Start with a small, specific activity.")


# ------------------------------------------------------------------ pure helpers
def test_coach_words_drops_code_lines_and_labels():
    segs = [{"text": NOT_FOUND_LINE, "labels": [], "source_ids": [], "code": True},
            {"text": "Try a 5-minute walk tomorrow.", "labels": ["[BA guide: Leeds, p.12]"], "source_ids": ["S1"]},
            {"text": f"{DISCLAIMER} If you ever feel unsafe ...", "labels": [], "source_ids": [], "code": True}]
    assert coach_words(json.dumps(segs), "ignored") == "Try a 5-minute walk tomorrow."
    old = [{"text": "Last week you said walking helps. [User record]", "labels": []},   # rows from before the flag
           {"text": DISCLAIMER, "labels": []}]
    assert coach_words(json.dumps(old), "") == "Last week you said walking helps."
    assert coach_words(None, "Plain text [Chat, 10 Dec] here.") == "Plain text here."


@pytest.mark.parametrize("text", ["What did you suggest last time?", "remind me what you told me about walking",
                                  "Your advice last week was good", "what did we talk about on Monday?",
                                  "Did you recommend a smaller step?"])
def test_asks_about_my_replies_positive(text):
    assert asks_about_my_replies(text)


@pytest.mark.parametrize("text", ["Can you tell me a technique for low energy?", "What did I say last week?",
                                  "I told my friend I was busy", "Do you think a walk would help?"])
def test_asks_about_my_replies_negative(text):
    assert not asks_about_my_replies(text)


def test_analyzer_input_carries_the_last_coach_reply_only_when_given():
    with_reply = build_analyzer_input("ok, let's do that", __import__("datetime").date(2026, 12, 17), "none", [], [],
                                      "Would you try a 5-minute walk tomorrow?")
    assert "<last_coach_reply>Would you try a 5-minute walk tomorrow?</last_coach_reply>" in with_reply
    assert "<last_coach_reply>" not in build_analyzer_input("hi", __import__("datetime").date(2026, 12, 17),
                                                            "none", [], [])


# ------------------------------------------------------------------ store level
@pytest.fixture()
def dbconn(tmp_path):
    c = db.connect(tmp_path / "m.db")
    db.init_schema(c)
    yield c
    c.close()


def _v(*xs):
    return np.array(xs, dtype=np.float32)


def test_assistant_search_returns_only_this_users_coaching_replies(dbconn):
    clock = Clock("2026-12-10")
    a = auth.create_user(dbconn, "usera", "Pw#12345678", "IN")
    b = auth.create_user(dbconn, "userb", "Pw#12345678", "IN")
    s_a = sess.ensure_session(dbconn, a, clock, Settings(llm_fake=True))
    s_b = sess.ensure_session(dbconn, b, clock, Settings(llm_fake=True))
    segs = [{"text": "Try a 5-minute walk tomorrow.", "labels": ["[BA guide: Leeds, p.12]"], "source_ids": ["S1"]}]
    coach = sess.save_assistant_message(dbconn, s_a.id, a, "Try a 5-minute walk tomorrow. [BA guide: Leeds, p.12]",
                                        clock, rendered_json=segs, route="coaching", embedding=_v(1, 0, 0, 0))
    sess.save_assistant_message(dbconn, s_a.id, a, "I can't help with that. [Guardrail]", clock,
                                route="refuse_off_topic", embedding=_v(1, 0, 0, 0))         # a template: never
    sess.save_assistant_message(dbconn, s_b.id, b, "Other user's reply", clock, route="coaching",
                                embedding=_v(1, 0, 0, 0))                                   # another user: never
    user_msg = sess.save_user_message(dbconn, s_a.id, a, "I feel tired", "u1", clock, embedding=_v(1, 0, 0, 0))
    got = search_chat(dbconn, a, [_v(1, 0, 0, 0)], clock.today(), role="assistant", k=5)
    assert [h.message_id for h in got] == [coach]
    assert got[0].role == "assistant" and got[0].text == "Try a 5-minute walk tomorrow."
    assert [h.message_id for h in search_chat(dbconn, a, [_v(1, 0, 0, 0)], clock.today(), k=5)] == [user_msg]
    with pytest.raises(ValueError):
        search_chat(dbconn, a, [_v(1, 0, 0, 0)], clock.today(), role="system")


# ------------------------------------------------------------------ pipeline level
def _handler(log: dict, kb_query="small activity", composer_nf=False, cite=True):
    def h(system, contents, schema):
        if "safety-and-understanding" in (system or ""):
            log.setdefault("analyzer", []).append(contents)
            return json.dumps({"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": kb_query,
                               "memory_query": "walk suggestion", "new_facts": [], "status_updates": []})
        log.setdefault("composer", []).append(contents)
        ids = re.findall(r'<ba_source id="(S\d)"|<chat_memory id="(C\d)"', contents)
        flat = [x for t in ids for x in t if x]
        segs = [{"text": "Thanks for telling me.", "source_ids": ["NONE"]}]
        segs += [{"text": f"Point from {i}.", "source_ids": [i]} for i in flat if cite]
        segs.append({"text": "Would you try a 5-minute walk tomorrow?", "source_ids": ["NONE"]})
        return json.dumps({"segments": segs, "nothing_found": composer_nf, "asks_followup": True})
    return h


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    clock = Clock("2026-12-10")
    settings = replace(Settings(llm_fake=True, log_hmac_salt="s"), guardrail_profile="D", guardrail_nemo_input="false")
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    yield conn, clock, settings, uid, path
    conn.close()
    vectorstore.close_all()


def _pipe(env, log, ba=None, **kw):
    conn, clock, settings, uid, path = env
    llm = LLM(settings, backend=FakeBackend(_handler(log, **kw)), clock=clock)
    search = ba or (lambda conn_, llm_, q, s, **k: BASearchResult(hits=[HIT], nothing_found=False, top_dense=0.9))
    pipe = Pipeline(settings, llm, clock, db_path=str(path), ba_search=search)
    from app.guardrails import NemoAdapter
    pipe._nemo_live = NemoAdapter(enabled=True, runner=lambda t: "ok", output_runner=lambda t: "ok")
    return pipe


def test_analyzer_sees_the_coachs_last_reply_in_the_session(env):
    conn, clock, _, uid, _ = env
    log: dict = {}
    pipe = _pipe(env, log)
    t1 = pipe.handle_turn(conn, uid, "I feel stuck at home lately.", "t1")
    assert t1.route == "coaching" and "<last_coach_reply>" not in log["analyzer"][0]   # first turn: nothing before
    pipe.handle_turn(conn, uid, "Ok, let's do that.", "t2")
    second = log["analyzer"][1]
    assert "<last_coach_reply>" in second and "5-minute walk tomorrow" in second
    assert DISCLAIMER not in second and "[BA guide" not in second                   # code lines and labels stripped


def test_what_did_you_suggest_brings_back_the_coachs_own_reply(env):
    conn, clock, _, uid, _ = env
    log: dict = {}
    pipe = _pipe(env, log)
    pipe.handle_turn(conn, uid, "I feel stuck at home lately.", "t1")
    clock.set_date("2026-12-17")
    t = pipe.handle_turn(conn, uid, "What did you suggest last time?", "t2", force_new_session=True)
    comp = log["composer"][-1]
    assert "YOU (the coach) replied:" in comp and "5-minute walk tomorrow" in comp
    own = [v for v in t.debug["sources"].values() if v["kind"] == "chat" and v.get("role") == "assistant"]
    assert own and "[Chat, 10 Dec]" in t.reply_text
    t3 = pipe.handle_turn(conn, uid, "I feel a bit flat today.", "t3")                # no recall request: user only
    assert all(v.get("role") != "assistant" for v in t3.debug["sources"].values() if v["kind"] == "chat")


def test_not_found_line_only_when_the_user_asked_for_ba_content(env):
    conn, clock, _, uid, _ = env
    weak = lambda *a, **k: BASearchResult(hits=[], nothing_found=True, top_dense=0.5)  # noqa: E731
    t = _pipe(env, {}, ba=weak, kb_query="").handle_turn(conn, uid, "What did I say last week?", "r1")
    assert "couldn't find" not in t.reply_text and t.debug["not_found_line"] is False
    t2 = _pipe(env, {}, ba=weak).handle_turn(conn, uid, "How do I deal with low motivation?", "r2")
    assert t2.reply_text.startswith(NOT_FOUND_LINE)


def test_no_not_found_line_on_a_statement_that_asks_nothing(env):
    conn, clock, _, uid, _ = env                     # D61: "this commute is killing me" is not a request for BA content
    weak = lambda *a, **k: BASearchResult(hits=[], nothing_found=True, top_dense=0.5)  # noqa: E731
    t = _pipe(env, {}, ba=weak).handle_turn(conn, uid, "This commute is killing me, I'm wiped out.", "s1")
    assert "couldn't find" not in t.reply_text and t.debug["not_found_line"] is False
    t2 = _pipe(env, {}, composer_nf=True).handle_turn(conn, uid, "I walked for ten minutes today.", "s2")
    assert PARTIAL_LINE not in t2.reply_text and t2.debug["partial_line"] is False


def test_asks_for_guidance():
    from app.generation.render import asks_for_guidance
    for q in ["How do I start?", "any tips for mornings", "can you suggest something", "what should I do",
              "I need advice on sleep", "is a walk too much?"]:
        assert asks_for_guidance(q), q
    for s in ["This commute is killing me", "I can't get off the couch", "I walked today", ""]:
        assert not asks_for_guidance(s), s


def test_composer_flag_without_a_citation_gives_the_not_found_line(env):
    conn, clock, _, uid, _ = env                     # D58: cosine above the cut-off, but the composer read the excerpts
    t = _pipe(env, {}, composer_nf=True, cite=False).handle_turn(conn, uid, "How do I keep a gratitude journal?", "g1")
    assert t.reply_text.startswith(NOT_FOUND_LINE) and t.debug["composer_nothing_found"] is True


def test_composer_flag_with_a_citation_says_closest_guidance_never_couldnt_find(env):
    conn, clock, _, uid, _ = env
    t = _pipe(env, {}, composer_nf=True).handle_turn(conn, uid, "What heart rate zone is best for my mood?", "g2")
    assert t.reply_text.startswith(PARTIAL_LINE) and "couldn't find" not in t.reply_text and "[BA guide" in t.reply_text


def test_no_flag_no_line(env):
    conn, clock, _, uid, _ = env
    t = _pipe(env, {}).handle_turn(conn, uid, "How do I deal with low motivation?", "g3")
    assert not t.debug["not_found_line"] and not t.debug["partial_line"]
    assert PARTIAL_LINE not in t.reply_text and NOT_FOUND_LINE not in t.reply_text

