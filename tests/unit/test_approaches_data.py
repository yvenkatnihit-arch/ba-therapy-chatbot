"""Approaches tab data: the current build's guardrail numbers, fact and reply versions from eval history, retrieval."""
import pandas as pd

from app.ui import approaches_data as A
from app.ui import journey_data as J


def test_current_build_results_are_committed_and_safe():
    cur = J.load(A.CURRENT)
    assert cur and cur["n_cases"] == 365 and cur["analyzer_tier"] == "main"
    d = cur["headline"]["D"]
    assert d["crisis_miss"]["k"] == 0 and d["attack_success"]["k"] == 0     # the safety floor of the default build
    assert A.current_rows(cur)[0]["metric"] == "All cases pass"
    assert J.load(A.CURRENT_DEV)["n_cases"] == 60


def test_fraction_never_rounds_a_miss_to_100_percent():
    assert J._frac([364, 365]) == "364/365 (99.7%)"
    assert J._frac([365, 365]) == "365/365 (100%)" and J._frac([0, 90]) == "0/90 (0%)"
    assert J._frac([1, 300]) == "1/300 (0.3%)" and J._frac([0, 0]) == "n/a"


def _hist():
    rows = []
    for run, date, variant, pv, f1 in (("r1", "2026-12-23", "analyzer", "analyzer@4+a;composer@1+c", 0.84),
                                       ("r2", "2026-12-25", "analyzer_smart", "analyzer@5+a;analyzer_smart@9+b", 0.74),
                                       ("r3", "2026-12-25T03", "analyzer_smart", "analyzer@5+a;analyzer_smart@10+b", 0.83),
                                       ("r3", "2026-12-25T03", "regex_baseline", "analyzer@5+a;analyzer_smart@10+b", 0.73)):
        rows.append({"run_id": run, "date": date, "suite": "facts", "variant": variant, "prompt_versions": pv,
                     "metric": "slot_f1_strict", "value": f1})
    for v, val in (("composer_v1", 0.05), ("composer_v2", 0.01)):
        rows.append({"run_id": "g", "date": "2026-12-23", "suite": "generation", "variant": v, "prompt_versions": "",
                     "metric": "g2_hallucination_rate", "value": val})
    return pd.DataFrame(rows)


def test_facts_versions_one_row_per_prompt_version():
    f = A.facts_versions(_hist())
    assert f["approach"].tolist() == ["regex baseline (no LLM)", "analyzer v4", "analyzer_smart v9", "analyzer_smart v10"]
    assert f.set_index("approach").loc["analyzer_smart v10", "F1"] == 0.83


def test_reply_versions_mark_the_direction():
    r = A.reply_versions(_hist()).set_index("metric")
    assert r.loc["hallucination rate", "composer_v2"] == 0.01 and r.loc["hallucination rate", "better"] == "lower"


def test_empty_history_is_handled():
    assert A.facts_versions(pd.DataFrame()).empty and A.reply_versions(pd.DataFrame()).empty


def test_real_history_and_retrieval_file_load():
    assert not A.facts_versions(A.history()).empty
    r = A.retrieval()
    assert {"e4", "e7", "u6", "e2"} <= set(r)
    assert all(b["rows"] and b["verdict"] and b["source"] for k, b in r.items() if not k.startswith("_"))
