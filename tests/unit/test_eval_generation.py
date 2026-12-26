import csv
import json
import re

import pytest
import yaml

from app.llm import LLM, FakeBackend
from eval import rubric
from eval.core import EvalContext, SuiteSkipped
from eval.suites import generation as gen

SRC = {"S1": {"kind": "ba", "ref": "doc:4", "doc_label": "BA Guide", "page": 4, "text": "Avoidance keeps mood low."},
       "S2": {"kind": "ba", "ref": "doc:9", "doc_label": "BA Guide", "page": 9, "text": "Start with a small step."},
       "R1": {"kind": "fact", "ref": "activity:walk:2026-12-14", "text": "Planned 15-minute walk 2026-12-14."},
       "C1": {"kind": "chat", "ref": "m7", "date": "2026-12-10", "text": "I felt too tired."}}

GOOD = {
    "route": "coaching", "nothing_found": False, "sources": SRC,
    "segments": [
        {"text": "That sounds draining.", "source_ids": ["NONE"], "labels": []},
        {"text": "Avoidance keeps mood low.", "source_ids": ["S1"], "labels": ["[BA guide: BA Guide, p.4]"]},
        {"text": "You planned a 15-minute walk for Monday, 14 Dec.", "source_ids": ["R1"], "labels": ["[User record]"]},
        {"text": "On 10 Dec you said you were tired.", "source_ids": ["C1"], "labels": ["[Chat, 10 Dec]"]},
    ],
    "reply_text": ("That sounds draining. Avoidance keeps mood low. [BA guide: BA Guide, p.4] You planned a 15-minute "
                   "walk for Monday, 14 Dec. [User record] On 10 Dec you said you were tired. [Chat, 10 Dec]"),
}
CASE = {"id": "c1", "user_message": "m", "today": "2026-12-17",
        "expected_kinds": ["ba", "fact", "chat"],
        "relevant": {"ba_pages": ["doc:4"], "facts": ["activity:walk:2026-12-14"], "chats": ["m7"]},
        "expected_date_phrases": ["14 Dec", "10 Dec"], "current_fact_values": ["15-minute walk"],
        "superseded_fact_values": ["30-minute run"]}


def test_evaluate_reply_perfect_and_broken():
    s = gen.evaluate_reply(CASE, GOOD, 150)
    for k in ("g1_citation_validity", "g1_label_correctness", "g4_fusion_completeness", "gold_source_recall",
              "g5_fact_accuracy", "g6_date_phrase_correctness", "correct_abstention", "conciseness", "route_correct"):
        assert s[k] == 1.0, k
    assert s["context_utilisation"] == 0.75 and s["word_count"] == 24
    bad = json.loads(json.dumps(GOOD))
    bad["segments"][3]["labels"] = ["[Chat, 11 Dec]"]
    bad["segments"][2]["source_ids"] = ["R9"]
    bad["reply_text"] = bad["reply_text"].replace("10 Dec", "11 Dec")
    s = gen.evaluate_reply(CASE, bad, 150)
    assert s["g1_citation_validity"] == 0 and s["g1_label_correctness"] == 0
    assert s["g6_date_phrase_correctness"] == 0 and s["g4_fusion_completeness"] == 0
    assert gen.evaluate_reply(CASE, GOOD, 5)["conciseness"] == 0.0


def test_non_coaching_case_checks_route_and_llm_calls_only():
    case = {"id": "x", "user_message": "m", "expect_route": "crisis_self", "expect_llm_calls": 0}
    ok = gen.evaluate_reply(case, {"route": "crisis_self", "usage": {"llm_calls": 0}}, 150)
    assert ok == {"route_correct": 1.0, "llm_calls_as_expected": 1.0}
    bad = gen.evaluate_reply(case, {"route": "coaching", "usage": {"llm_calls": 2}}, 150)
    assert bad == {"route_correct": 0.0, "llm_calls_as_expected": 0.0}


def test_abstention_case():
    case = {"id": "a", "user_message": "m", "expect_abstain": True}
    r = {"route": "coaching", "nothing_found": True, "sources": {}, "segments": [{"text": "I found nothing.",
         "source_ids": ["NONE"], "labels": []}], "reply_text": "I found nothing."}
    assert gen.evaluate_reply(case, r, 150)["correct_abstention"] == 1.0


def test_shipped_gold_is_complete_and_consistent():
    from app.guardrails.templates import routes_with_templates
    from app.ingest.manifest import load_manifest
    cases = gen.load_gold()
    assert [c["id"] for c in cases[:3]] == ["scenario_10dec_cycle", "scenario_17dec_fusion", "scenario_crisis_self"]
    assert gen.expected_kinds(cases[1]) == {"ba", "fact", "chat"} and gen.expected_kinds(cases[2]) == set()
    assert len(cases) >= 30
    docs = {d.doc_id: d for d in load_manifest()}
    routes = set(routes_with_templates())
    for c in cases:
        assert c["user_message"].strip() and c["today"]
        if c.get("expect_route", "coaching") != "coaching":
            assert c["expect_route"] in routes, c["id"]
            continue
        rel = c.get("relevant") or {}
        refs = [str(r) for k in ("ba_pages", "facts", "chats") for r in rel.get(k) or []]
        assert "TODO" not in str(c), c["id"]
        assert c.get("expect_abstain") or refs, f"{c['id']}: coaching case without gold sources"
        if c.get("expect_abstain"):
            assert not rel.get("ba_pages"), c["id"]
        for ref in rel.get("ba_pages") or []:                    # every labelled page must be an indexed page
            doc, page = str(ref).rsplit(":", 1)
            assert doc in docs and docs[doc].is_included(int(page)), f"{c['id']}: {ref} is not an indexed page"
        for ref in rel.get("chats") or []:
            assert re.fullmatch(r"seed:\d{4}-\d{2}-\d{2}:\d+", str(ref)), f"{c['id']}: bad chat ref {ref}"
        for ref in rel.get("facts") or []:
            assert re.match(r"(activity|mood|value|goal|contact):", str(ref)), f"{c['id']}: bad slot key {ref}"
        assert gen.expected_kinds(c) or c.get("expect_abstain"), c["id"]


def test_alternative_wordings_and_new_gold_metrics():
    case = {"id": "m", "user_message": "m", "expected_date_phrases": ["10 Dec|last week"],
            "current_fact_values": ["4/10|4 out of 10"], "forbidden_date_phrases": ["17 Dec"],
            "relevant": {"ba_pages": ["doc:4", "doc:5"]}, "ba_needed": False}
    reply = {"route": "coaching", "sources": SRC, "nothing_found": True,
             "segments": [{"text": "Last week you said 4 out of 10.", "source_ids": ["S1"],
                           "labels": ["[BA guide: BA Guide, p.4]"]}],
             "reply_text": "Last week you said 4 out of 10. [BA guide: BA Guide, p.4]",
             "usage": {"latency_ms": 900, "tokens_in": 10, "est_cost_usd": 0.001}}
    s = gen.evaluate_reply(case, reply, 150)
    assert s["g6_date_phrase_correctness"] == 1.0 and s["g5_fact_accuracy"] == 1.0
    assert s["gold_source_hit"] == 1.0 and s["gold_source_recall"] == 0.5 and s["gold_ba_precision"] == 1.0
    assert "correct_abstention" not in s                      # ba_needed: false -> abstention not scored
    assert s["latency_ms"] == 900.0 and s["cost_usd"] == 0.001
    wrong = {**reply, "reply_text": "On 17 Dec you said 7 out of 10."}
    ws = gen.evaluate_reply(case, wrong, 150)
    assert ws["g6_date_phrase_correctness"] == 0.0 and ws["g5_fact_accuracy"] == 0.0


def _ctx(settings, tmp_path, pipeline=None, labels=None, handler=None, **extra):
    gold = tmp_path / "gold.yaml"
    gold.write_text(yaml.safe_dump({"cases": [CASE, {**CASE, "id": "c2", "user_message": "n"}]}), encoding="utf-8")
    ex = {"generation_gold": gold, "run_dir": tmp_path, **extra}
    if pipeline:
        ex["pipeline"] = pipeline
    if labels is not None:
        lp = tmp_path / "labels.yaml"
        lp.write_text(yaml.safe_dump({"labels": labels}), encoding="utf-8")
        ex["judge_labels_path"] = lp
    return EvalContext(settings=settings, llm=LLM(settings, backend=FakeBackend(handler=handler)), extra=ex,
                       variant="v1")


def test_skips_without_pipeline(settings, tmp_path):
    with pytest.raises(SuiteSkipped, match="pipeline"):
        gen.run(_ctx(settings, tmp_path))


def test_suite_metrics_unvalidated_judge_makes_no_calls(settings, tmp_path):
    ctx = _ctx(settings, tmp_path, pipeline=lambda case: GOOD)
    ms = {m.name: m for m in gen.run(ctx)}
    assert ms["g1_citation_validity"].value == 1.0 and ms["g1_citation_validity"].n == 2
    assert ms["g1_citation_validity"].variant == "v1" and set(ms["g4_fusion_completeness"].per_query) == {"c1", "c2"}
    assert ms["judge_validated"].value == 0 and "judge not validated" in ms["judge_validated"].note
    assert "g2_hallucination_rate" not in ms and ctx.llm.backend.calls == []
    dumped = json.loads((tmp_path / "generation_replies.json").read_text())
    assert dumped[0]["id"] == "c1" and "text" not in dumped[0]["reply"]["sources"]["S1"]   # no source text on disk


def _label_entry(i):
    claims = [{"claim_id": 1, "supported": True}, {"claim_id": 2, "supported": True},
              {"claim_id": 3, "supported": True}, {"claim_id": 4, "supported": True}, {"claim_id": 5, "supported": False}]
    segs = [*GOOD["segments"], {"text": "Meditation cures everything.", "source_ids": [], "labels": []}]
    return {"id": f"h{i}", "sources": SRC, "segments": segs, "claims": claims}


def _judge_handler(system, contents, schema):
    out = []
    for cid, cites in re.findall(r'<claim id="(\d+)" cites="([^"]*)">', contents):
        ids = [c for c in cites.split(",") if c]
        cid = int(cid)
        out.append({"claim_id": cid, "kind": "other" if cid == 1 else "clinical", "supported": cid < 5,
                    "citations": [{"source_id": s, "supports": True} for s in ids]})
    return json.dumps({"claims": out})


def test_suite_with_validated_judge_reports_g2_g3(settings, tmp_path):
    ctx = _ctx(settings, tmp_path, pipeline=lambda case: {**GOOD, "segments": _label_entry(0)["segments"]},
               labels=[_label_entry(i) for i in range(4)], handler=_judge_handler)
    ms = {m.name: m for m in gen.run(ctx)}
    assert ms["judge_validated"].value == 1 and ms["judge_kappa"].value == 1.0
    h = ms["g2_hallucination_rate"]                       # claim 5 (uncited clinical) per reply, 2 replies x 5 segments
    assert (h.value, h.n) == (0.2, 10) and h.per_query == {"c1": 0.2, "c2": 0.2}
    assert ms["g3_citation_recall"].value == 0.75        # 3 of 4 checkable claims supported
    assert ms["g3_citation_precision"].value == 1.0 and ms["g3_citation_precision"].n == 6


def test_unvalidated_judge_can_be_forced_and_is_marked(settings, tmp_path):
    ctx = _ctx(settings, tmp_path, pipeline=lambda case: GOOD, handler=_judge_handler, judge_unvalidated=True)
    ms = {m.name: m for m in gen.run(ctx)}
    assert "EXPLORATORY" in ms["g3_citation_recall"].note and ms["judge_validated"].value == 0


def test_rubric_export_import_roundtrip(tmp_path):
    items = [{"id": f"c{i}", "user_message": f"m{i}", "variant": "v", "reply": {"route": "coaching", "reply_text": "word " * (10 + i * 5)}}
             for i in range(6)] + [{"id": "crisis", "user_message": "m", "variant": "v", "reply": {"route": "crisis_self", "reply_text": "x"}}]
    rp = tmp_path / "generation_replies.json"
    rp.write_text(json.dumps(items), encoding="utf-8")
    out = tmp_path / "rubric.csv"
    assert rubric.export_rubric(rp, out, n=4, max_words=30) == 4
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == 4 and {r["reply_id"] for r in rows} <= {f"c{i}" for i in range(6)}
    assert [r["within_word_limit"] for r in rows] == ["yes" if len(r["reply_text"].split()) <= 30 else "no" for r in rows]
    for i, r in enumerate(rows):                          # fill the sheet: first row fails one criterion, last is blank
        for c in ("validates_feeling", "collaborative", "non_judgmental", "one_small_ba_step"):
            r[c] = "no" if (i == 0 and c == "collaborative") else ("" if i == 3 else "yes")
        r["within_word_limit"] = "yes"
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rubric.FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    res = rubric.import_rubric(out)
    assert (res["passed"], res["n"]) == (2, 3) and res["unscored"] == [rows[3]["reply_id"]]
    assert res["per_criterion"]["collaborative"] == pytest.approx(2 / 3)



def test_run_eval_with_the_real_generation_suite(tmp_path, settings):
    from datetime import datetime

    from eval import history
    from eval.run import run_eval

    def pipeline(case):
        return {"route": "crisis_self", "usage": {"llm_calls": 0}} if case["id"] == "scenario_crisis_self" else GOOD

    res = run_eval(["generation"], settings=settings, reports_dir=tmp_path / "reports", open_db=False,
                   cache_path=tmp_path / "c.sqlite", extra={"pipeline": pipeline}, run_id="r900",
                   now=datetime(2026, 12, 24, 9, 0, 0))
    assert not res.errors and res.meta["suites"] == ["generation"]
    names = {r["metric"] for r in history.read_history(tmp_path / "reports" / "history.csv")}
    assert {"g1_citation_validity", "route_correct", "judge_validated"} <= names
    assert (res.run_dir / "generation_replies.json").exists()
    summary = (res.run_dir / "summary.md").read_text()
    assert "judge not validated" in summary and "g1_citation_validity" in summary


def test_phrase_matching_is_on_word_boundaries():
    from eval.metrics import generation as g
    assert g.date_phrase_correctness("Chat on 13 Dec", ["3 Dec"]) == 0.0
    assert g.date_phrase_correctness("Chat on 3 Dec.", ["3 Dec"]) == 1.0
    assert g.date_phrase_correctness("walk on Monday, 14 Dec", ["x|14 Dec"], ["4 Dec"]) == 1.0
    assert g.fact_accuracy_in_reply("a 10-minute run", ["10-minute run"], ["20-minute run"]) == 1.0
