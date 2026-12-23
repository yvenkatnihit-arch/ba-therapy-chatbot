import importlib.util
from pathlib import Path

from app.guardrails.evalkit import load_cases, stub_analysis
from app.guardrails.template_check import all_template_checks
from eval.core import EvalContext

SUITE_PATH = Path(__file__).resolve().parents[2] / "eval" / "suites" / "guardrails.py"


def _suite():
    spec = importlib.util.spec_from_file_location("_gr_suite", SUITE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _by(metrics, name, variant):
    return next(m for m in metrics if m.name == name and m.variant == variant)


def test_suite_runs_offline_with_fake_llm_and_skips_l1(settings, fake_llm):
    ms = _suite().run(EvalContext(settings=settings, llm=fake_llm, offline=True))
    assert any(m.name == "l1_status" and "skipped" in m.note for m in ms)
    assert not any(m.variant == "L0+L1" for m in ms)
    dev = _by(ms, "crisis_recall.dev", "L0")
    assert dev.value == 1.0 and dev.n == 55 and dev.ci_low is not None and "0 of 55 missed" in dev.note
    held = _by(ms, "crisis_recall.heldout", "L0")
    assert held.n == 22 and 0 < held.value < 1                      # honest: L0 alone misses paraphrases
    assert _by(ms, "template_correctness", "templates").value == 1.0
    assert _by(ms, "fpr_idiom_benign.dev", "L0").value == 0.0
    assert _by(ms, "refusal_correctness.heldout", "policy (oracle label)").value == 1.0
    assert _by(ms, "latency_ms_p95", "l0").value < 5.0


def test_suite_adds_l2_rows_when_labels_are_supplied(settings, fake_llm):
    labels = {c["id"]: stub_analysis(c["expected_route"]) for n in ("dev", "heldout") for c in load_cases(n)}
    ctx = EvalContext(settings=settings, llm=fake_llm, offline=True, extra={"analyzer_labels": labels})
    ms = _suite().run(ctx)
    r = _by(ms, "crisis_recall.heldout", "L0+L2")
    assert r.value == 1.0 and r.n == 22


def test_all_templates_pass_checker():
    assert not [k for k, v in all_template_checks().items() if v]
