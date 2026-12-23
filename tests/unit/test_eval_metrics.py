import pytest

from eval.core import Metric
from eval.metrics import facts
from eval.metrics import generation as g
from eval.metrics import ranking as r
from eval.metrics.build import metric_from_counts, metric_from_per_query


# ---- ranking ----------------------------------------------------------------------------------
def test_ranking_hand_values():
    ranked, gold = ["A", "B", "C", "D", "E"], {"B", "E"}
    assert r.recall_at_k(ranked, gold, 4) == 0.5
    assert r.recall_at_k(ranked, gold, 5) == 1.0
    assert r.hit_at_k(ranked, gold, 1) == 0.0 and r.hit_at_k(ranked, gold, 2) == 1.0
    assert r.mrr(ranked, gold) == 0.5
    assert r.mrr(ranked, gold, k=1) == 0.0
    assert r.precision_at_k(ranked, gold, 4) == 0.25
    with pytest.raises(ValueError):
        r.recall_at_k(ranked, set(), 4)


def test_dedupe_to_pages_keeps_first_seen_order():
    class H:
        def __init__(self, d, p):
            self.doc_id, self.page = d, p

    assert r.dedupe_to_pages([H("a", 1), H("a", 1), H("b", 2), H("a", 3)]) == [("a", 1), ("b", 2), ("a", 3)]
    assert r.dedupe_to_pages([("a", 1), ["a", 1], ("b", 2)]) == [("a", 1), ("b", 2)]
    assert r.dedupe_to_pages(["x1", "x2", "x1"], key=lambda s: s[0]) == ["x"]


def test_abstention_prf():
    out = r.abstention_prf([True, True, False, False], [True, False, True, False])
    assert (out["precision"], out["recall"], out["f1"], out["false_abstain_rate"]) == (0.5, 0.5, 0.5, 0.5)
    perfect = r.abstention_prf([True, False], [True, False])
    assert perfect["f1"] == 1.0 and perfect["false_abstain_rate"] == 0.0


# ---- generation (code metrics) ------------------------------------------------------------------
SOURCES = {
    "S1": {"kind": "ba", "ref": "doc1:4", "doc_label": "BA Guide", "page": 4},
    "R1": {"kind": "fact", "ref": "activity:walk:2026-12-14"},
    "C1": {"kind": "chat", "ref": "m7", "date": "2026-12-10"},
}


def test_expected_labels_and_label_correctness():
    assert g.expected_label(SOURCES["S1"]) == "[BA guide: BA Guide, p.4]"
    assert g.expected_label(SOURCES["C1"]) == "[Chat, 10 Dec]"
    ok = [{"text": "a", "source_ids": ["S1", "C1"], "labels": ["[BA guide: BA Guide, p.4]", "[Chat, 10 Dec]"]},
          {"text": "b", "source_ids": ["NONE"], "labels": []}]
    assert g.label_correctness(ok, SOURCES) == 1.0
    wrong_date = [{"text": "a", "source_ids": ["C1"], "labels": ["[Chat, 11 Dec]"]}]
    assert g.label_correctness(wrong_date, SOURCES) == 0.0
    missing = [{"text": "a", "source_ids": ["R1"], "labels": []}]
    assert g.label_correctness(missing, SOURCES) == 0.0
    extra = [{"text": "a", "source_ids": [], "labels": ["[User record]"]}]
    assert g.label_correctness(extra, SOURCES) == 0.0
    assert g.label_correctness([{"text": "a", "source_ids": ["X9"], "labels": []}], SOURCES) == 0.0


def test_citation_validity_and_fusion():
    segs = [{"text": "a", "source_ids": ["S1", "NONE"]}, {"text": "b", "source_ids": ["R1"]}]
    assert g.citation_validity(segs, SOURCES) == 1.0
    assert g.citation_validity([{"text": "a", "source_ids": ["S9"]}], SOURCES) == 0.0
    assert g.cited_kinds(segs, SOURCES) == {"ba", "fact"}
    assert g.fusion_completeness({"ba", "fact"}, {"ba", "fact", "chat"}) == 0.0
    assert g.fusion_completeness({"ba", "fact", "chat"}, {"ba", "fact", "chat"}) == 1.0
    assert g.gold_source_recall(["doc1:4"], ["doc1:4", "m7"]) == 0.5


def test_fact_and_date_phrase_checks():
    text = "You planned a 15-minute walk for Monday, 14 Dec. [Chat, 10 Dec]"
    assert g.fact_accuracy_in_reply(text, ["15-minute walk"], ["30-minute run"]) == 1.0
    assert g.fact_accuracy_in_reply(text, ["15-minute walk"], ["Monday, 14 dec"]) == 0.0
    assert g.fact_accuracy_in_reply(text, ["20-minute walk"]) == 0.0
    assert g.date_phrase_correctness(text, ["monday, 14  Dec", "10 Dec"]) == 1.0
    assert g.date_phrase_correctness(text, ["14 Dec"], ["10 Dec"]) == 0.0
    assert g.date_phrase_correctness(text, ["17 Dec"]) == 0.0


def test_utilisation_conciseness_abstention():
    assert g.context_utilisation(["S1", "S2", "R1", "C1"], ["S1", "C1", "Z"]) == 0.5
    assert g.word_count("a b  c") == 3
    assert g.conciseness("a b c", 3) == 1.0 and g.conciseness("a b c d", 3) == 0.0
    assert g.correct_abstention(True, True) == 1.0
    assert g.correct_abstention(True, True, cited_any_ba=True) == 0.0
    assert g.correct_abstention(True, False) == 0.0
    assert g.correct_abstention(False, False) == 1.0


def test_judge_aggregation_counts():
    claims = [
        {"kind": "clinical", "supported": True, "citations": [True, False]},
        {"kind": "user_fact", "supported": False, "citations": [False]},
        {"kind": "other", "supported": True, "citations": []},
        {"kind": "clinical", "supported": False, "citations": []},
    ]
    assert g.hallucination_counts(claims) == (2, 4)
    assert g.citation_recall_counts(claims) == (1, 3)
    assert g.citation_precision_counts(claims) == (1, 3)


# ---- facts ------------------------------------------------------------------------------------
def test_slot_prf_strict_vs_lenient():
    gold = [{"fact_type": "planned_activity", "value_text": "15-minute walk", "event_date": "2026-12-14"},
            {"fact_type": "value", "value_text": "Walking"},
            {"fact_type": "mood_rating", "value_text": "mood 4/10"}]
    pred = [{"fact_type": "planned_activity", "value_text": "15-minute Walk", "event_date": "2026-12-15"},
            {"fact_type": "value", "value_text": "walking"},
            {"fact_type": "goal", "value_text": "sleep more"}]
    lenient = facts.slot_prf(pred, gold)
    assert (lenient["tp"], lenient["fp"], lenient["fn"]) == (2, 1, 1)
    assert lenient["f1"] == pytest.approx(2 / 3)
    strict = facts.slot_prf(pred, gold, strict=True)
    assert (strict["tp"], strict["fp"], strict["fn"]) == (1, 2, 2)
    by_type = facts.slot_prf_by_type(pred, gold)
    assert by_type["value"]["f1"] == 1.0 and by_type["goal"]["precision"] == 0.0


def test_temporal_update_and_target_metrics():
    assert facts.temporal_accuracy([("2026-12-14", "2026-12-14"), ("2026-12-15", "2026-12-14")]) == 0.5
    exp = [{"current": {"walk": "skipped"}, "n_rows": 2}, {"current": {"x": "done"}, "n_rows": 2}]
    act = [{"current": {"walk": "skipped"}, "n_rows": 2}, {"current": {"x": "done"}, "n_rows": 1}]
    assert facts.update_accuracy(act, exp) == 0.5                              # second lost history
    assert facts.false_update_rate([True, True, False, False], [True, False, False, False]) == pytest.approx(1 / 3)
    assert facts.wrong_target_rate([(3, 3), (4, 5), (None, 6)]) == pytest.approx(2 / 3)
    assert facts.wrong_target_rate([]) == 0.0


# ---- build ------------------------------------------------------------------------------------
def test_metric_builders():
    m = metric_from_per_query("s", "hit@4", {"q1": 1, "q2": 0, "q3": 1, "q4": 1})
    assert isinstance(m, Metric) and m.value == 0.75 and m.n == 4 and m.ci_low < 0.75 < m.ci_high
    cont = metric_from_per_query("s", "mrr", {"q1": 0.5, "q2": 1.0})
    assert cont.value == 0.75 and cont.ci_low <= 0.75 <= cont.ci_high
    assert metric_from_per_query("s", "x", {}) is None
    c = metric_from_counts("s", "halluc", 1, 20)
    assert c.value == 0.05 and c.n == 20 and metric_from_counts("s", "x", 0, 0) is None
