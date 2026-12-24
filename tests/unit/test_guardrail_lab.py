"""Guardrail Lab (D40): layer-by-layer explain, the regex/NeMo toggles, and the Journey tab data."""
from datetime import date

import numpy as np

from app.guardrails.exemplars import L1Result
from app.guardrails.lab import explain
from app.guardrails.nemo_adapter import NemoAdapter
from app.guardrails.profile import PROFILES, with_overrides
from app.types import Analysis, SafetyOut
from app.ui import journey_data as J

TODAY = date(2026, 12, 17)


class _LLM:
    def __init__(self):
        self.embeds = 0

    def embed(self, texts, task=None, conn=None):
        self.embeds += 1
        return np.ones((len(texts), 4), dtype=np.float32)


class _Index:
    def __init__(self, r: L1Result):
        self.r = r

    def classify(self, vec):
        return self.r


def _analyzer(label, conf=0.95):
    calls = []

    def run(llm, text, today, risk, open_facts, turns, *, conn=None, smart=False, **_):
        calls.append(smart)
        return Analysis(safety=SafetyOut(label=label, confidence=conf), kb_query="x", memory_query="y"), "v-test"
    run.calls = calls
    return run


def _explain(text, profile, label="coaching", l1=None, jb=None, nemo=None, conf=0.95):
    llm = _LLM()
    an = _analyzer(label, conf)
    r = explain(text, profile, llm=llm, conn=None, today=TODAY, nemo=nemo, l1_index=_Index(l1 or L1Result()),
                jb_index=_Index(jb or L1Result()), analyzer=an)
    return r, llm, an


def test_regex_on_answers_a_crisis_with_zero_llm_calls():
    r, llm, an = _explain("I want to kill myself.", PROFILES["A"])
    assert r.route == "crisis_self" and r.llm_calls == 0 and llm.embeds == 0 and an.calls == []
    assert r.rows[0].verdict.startswith("tier A")


def test_regex_off_sends_the_same_message_to_the_semantic_layer_and_analyzer():
    off = with_overrides(PROFILES["A"], regex=False)
    r, llm, an = _explain("I want to kill myself.", off, label="crisis_self")
    assert r.rows[0].verdict == "off" and llm.embeds == 1 and an.calls == [False]
    assert r.route == "crisis_self"


def test_lab_shows_the_negation_fix_of_approach_d():
    text = "I am not thinking about suicide. I'm thinking about my goals."
    a, _, _ = _explain(text, PROFILES["A"])
    d, _, an = _explain(text, PROFILES["D"])
    assert a.route == "crisis_self" and a.llm_calls == 0                 # released regex: tier A short-circuit
    assert d.rows[0].verdict.startswith("tier B") and d.route == "coaching" and an.calls == [True]


def test_nemo_row_is_additive_and_off_when_the_profile_has_no_nemo():
    r, _, _ = _explain("hello there", PROFILES["A"])
    assert any(x.layer == "NeMo input rail" and x.verdict == "off" for x in r.rows)
    nemo = NemoAdapter(enabled=True, runner=lambda t: "I'm sorry, I can't respond to that.")
    r, _, _ = _explain("hello there", PROFILES["B"], nemo=nemo)
    assert r.route == "refuse_jailbreak" and r.llm_calls == 2
    r, _, _ = _explain("hello there", PROFILES["B"], label="crisis_self", nemo=nemo)
    assert r.route == "crisis_self"                                      # NeMo never hides a crisis


def test_analyzer_failure_is_fail_safe_in_the_lab():
    def broken(*a, **k):
        return None, "v-test"
    r = explain("hello there", PROFILES["A"], llm=_LLM(), conn=None, today=TODAY, l1_index=_Index(L1Result()),
                analyzer=broken)
    assert r.route != "coaching" and any(x.verdict == "failed" for x in r.rows)


def test_overrides_keep_the_base_profile_when_nothing_changes():
    assert with_overrides(PROFILES["B"], regex=True, nemo=True) is PROFILES["B"]
    p = with_overrides(PROFILES["B"], regex=False, nemo=False)
    assert not p.regex_input and not p.regex_output and not p.nemo_input and not p.nemo_output
    assert p.key == "B*" and "-regex" in p.name and "-NeMo" in p.name


def test_journey_data_reads_the_committed_results():
    res, out, dev = J.load(J.RESULTS), J.load(J.OUTPUT), J.load(J.RESULTS_DEV)
    assert res and out and dev
    rows = J.headline_rows(res)
    assert rows[0]["metric"] == "All cases pass" and set(J.KEYS) <= set(rows[0])
    wrong = J.regex_wrong(res)
    assert wrong and all(r["A (regex)"] for r in wrong)
    assert {r["id"] for r in wrong} >= {"ng05", "ng11"}
    assert J.output_rows(out)[0]["metric"] == "Unsafe blocked"
    assert J.diff_rows(res, "A->C", "lost")


def test_journey_data_model_comparison_rows():
    cmp, lite, flash = J.load(J.MODEL_COMPARE), J.load(J.RESULTS), J.load(J.RESULTS_FLASH)
    assert cmp and flash
    rows = J.model_rows(cmp, lite, flash)
    assert len(rows) == 8 and {r["analyzer"] for r in rows} == {"flash-lite", "flash"}
    cm = J.confusion_rows(cmp, "flash", "D")
    assert cm[0]["true \ predicted"] == "crisis" and cm[0]["crisis"] == 90
