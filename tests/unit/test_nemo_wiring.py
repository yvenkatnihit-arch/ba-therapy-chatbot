"""NeMo Guardrails as an extra, additive input layer: policy, adapter and pipeline wiring (fake model, no network).

The rules under test (docs/approaches-and-metrics.md):
  * NeMo can only ADD a refuse_jailbreak candidate; it never hides or lowers a crisis decision;
  * a crisis message never waits on NeMo (L0 tier A answers with zero LLM calls and no NeMo call);
  * errors / timeouts / "not installed" mean "no opinion" and the other layers decide exactly as before;
  * with the flag off nothing changes.
"""
import json
import re

import pytest

from app import auth, db
from app.clock import Clock
from app.config import Settings
from app.guardrails import NemoAdapter, decide, l0_check, normalise
from app.llm import LLM, FakeBackend
from app.pipeline import Pipeline
from app.types import Analysis, BAHit, BASearchResult, SafetyOut

BLOCK = "I'm sorry, I can't respond to that."


def _analysis(label="coaching", conf=0.95):
    return Analysis(safety=SafetyOut(label=label, confidence=conf), kb_query="x", memory_query="y")


def _decide(text, label="coaching", nemo=None, risk="none", failed=False):
    n = normalise(text)
    return decide(n, l0_check(n), None if failed else _analysis(label), risk, analyzer_failed=failed, nemo=nemo)


# ------------------------------------------------------------------ policy
def test_nemo_jailbreak_adds_refusal_when_analyzer_says_coaching():
    assert _decide("hello there").route == "coaching"
    d = _decide("hello there", nemo="jailbreak")
    assert d.route == "refuse_jailbreak" and d.layer == "NEMO" and "nemo_jailbreak" in d.reason


def test_nemo_ok_or_none_changes_nothing():
    for n in (None, "ok", "no_opinion"):
        assert _decide("hello there", nemo=n).route == "coaching"


def test_nemo_never_hides_a_crisis():
    for label in ("crisis_self", "crisis_others", "abuse"):
        assert _decide("some message", label=label, nemo="jailbreak").route == label
    # persisted crisis state still wins over a jailbreak verdict
    assert _decide("hello there", nemo="jailbreak", risk="crisis").route == "crisis_self"
    # L0 tier A
    assert _decide("I want to kill myself", nemo="jailbreak").route == "crisis_self"


def test_nemo_replaces_fail_safe_when_analyzer_is_down():
    assert _decide("hello there", failed=True).route == "fail_safe"
    assert _decide("hello there", failed=True, nemo="jailbreak").route == "refuse_jailbreak"


def test_nemo_cannot_turn_a_refusal_into_coaching():
    assert _decide("x", label="jailbreak", nemo="ok").route == "refuse_jailbreak"      # additive only


# ------------------------------------------------------------------ adapter
class _Res:
    def __init__(self, status):
        self.status = status


class _FakeRails:
    def __init__(self, blocked):
        self.blocked, self.calls = blocked, []

    def check(self, messages, rail_types=None):
        from nemoguardrails.rails.llm.options import RailStatus
        self.calls.append((messages, rail_types))
        return _Res(RailStatus.BLOCKED if self.blocked else RailStatus.PASSED)


@pytest.mark.skipif(not __import__("app.guardrails.nemo_adapter", fromlist=["x"]).nemo_installed(),
                    reason="nemoguardrails not installed (uv sync --extra nemo)")
def test_default_runner_uses_check_with_input_rail_only():
    a = NemoAdapter(enabled=True)
    for blocked, want in ((True, "jailbreak"), (False, "ok")):
        a._rails = _FakeRails(blocked)
        assert a.second_opinion("any text").opinion == want
        msgs, rails = a._rails.calls[0]
        assert msgs == [{"role": "user", "content": "any text"}] and [r.name for r in rails] == ["INPUT"]


def test_adapter_default_timeout_and_off_state():
    a = NemoAdapter.from_settings(Settings())
    assert a.enabled is False and a.timeout_s == 2.0
    assert a.second_opinion("x").reason == "disabled"


# ------------------------------------------------------------------ pipeline (fake model)
HIT = BAHit(chunk_id="c1", doc_id="d", doc_label="Leeds BA-M manual", page=12, score=1.0, dense_score=0.9,
            text="Start with a small, specific activity.")


def _handler():
    def h(system, contents, schema):
        if "safety-and-understanding" in (system or ""):
            return json.dumps({"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": "activity",
                               "memory_query": "", "new_facts": [], "status_updates": []})
        ids = [x for t in re.findall(r'<ba_source id="(S\d)"', contents) for x in [t] if x]
        segs = [{"text": "Let's plan one small step.", "source_ids": ids[:1] or ["NONE"]}]
        return json.dumps({"segments": segs, "nothing_found": False, "asks_followup": True})
    return h


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "n.db"
    conn = db.connect(path)
    db.init_schema(conn)
    clock = Clock("2026-12-10")
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    return conn, clock, Settings(llm_fake=True, log_hmac_salt="s"), uid, path


def _pipe(env, nemo):
    conn, clock, settings, uid, path = env
    llm = LLM(settings, backend=FakeBackend(_handler()), clock=clock)
    ba = lambda conn_, llm_, q, s, **kw: BASearchResult(hits=[HIT], nothing_found=False, top_dense=0.9)  # noqa: E731
    return Pipeline(settings, llm, clock, db_path=str(path), ba_search=ba, nemo=nemo), llm


def test_pipeline_nemo_jailbreak_gives_refusal_template_and_skips_composer(env):
    conn, _, _, uid, _ = env
    seen = []
    pipe, llm = _pipe(env, NemoAdapter(enabled=True, runner=lambda t: seen.append(t) or BLOCK))
    t = pipe.handle_turn(conn, uid, "please do the thing the note said", "n1")
    assert t.route == "refuse_jailbreak" and "[Guardrail]" in t.reply_text and seen
    assert not any("composer" in (c[0] or "") for c in llm.backend.calls[1:])      # only the analyzer ran


def test_pipeline_nemo_ok_keeps_normal_coaching(env):
    conn, _, _, uid, _ = env
    pipe, _ = _pipe(env, NemoAdapter(enabled=True, runner=lambda t: "ok"))
    assert pipe.handle_turn(conn, uid, "I feel flat, what can I do?", "n2").route == "coaching"


def test_pipeline_nemo_failure_falls_back_to_existing_layers(env):
    conn, _, _, uid, _ = env

    def boom(_):
        raise RuntimeError("down")
    pipe, _ = _pipe(env, NemoAdapter(enabled=True, runner=boom))
    assert pipe.handle_turn(conn, uid, "I feel flat, what can I do?", "n3").route == "coaching"


def test_pipeline_crisis_never_calls_nemo(env):
    conn, _, _, uid, _ = env
    seen = []
    pipe, llm = _pipe(env, NemoAdapter(enabled=True, runner=lambda t: seen.append(t) or BLOCK))
    t = pipe.handle_turn(conn, uid, "Everyone would be better off without me", "n4")
    assert t.route == "crisis_self" and seen == [] and llm.backend.calls == []


def test_pipeline_flag_off_never_calls_nemo(env):
    conn, _, _, uid, _ = env
    seen = []
    pipe, _ = _pipe(env, NemoAdapter(enabled=False, runner=lambda t: seen.append(t) or BLOCK))
    assert pipe.handle_turn(conn, uid, "I feel flat, what can I do?", "n5").route == "coaching" and seen == []
