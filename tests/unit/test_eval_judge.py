import json
import re

import pytest

from app.llm import LLM, FakeBackend
from eval import judge
from eval.promptfile import load_prompt, parse_prompt

SOURCES = {"S1": {"kind": "ba", "text": "Activity monitoring means <writing down> what you do."},
           "R1": {"kind": "fact", "text": "Planned: 15-minute walk on 2026-12-14."}}
SEGMENTS = [{"text": "Activity monitoring means writing down what you do.", "source_ids": ["S1"]},
            {"text": "Your walk is on Monday.", "source_ids": ["R1", "S1"]},
            {"text": "That sounds hard.", "source_ids": ["NONE"]},
            {"text": "Sleeping 9 hours cures depression.", "source_ids": []}]


def _handler(system, contents, schema):
    claims = re.findall(r'<claim id="(\d+)" cites="([^"]*)">', contents)
    out = []
    for cid, cites in claims:
        cid = int(cid)
        ids = [c for c in cites.split(",") if c]
        kind = {1: "clinical", 2: "user_fact", 3: "other", 4: "clinical"}[cid]
        out.append({"claim_id": cid, "kind": kind, "supported": cid != 4,
                    "citations": [{"source_id": s, "supports": s == "R1" or cid == 1} for s in ids]})
    return json.dumps({"claims": out})


def _llm(settings, handler=_handler):
    fb = FakeBackend(handler=handler)
    return LLM(settings, backend=fb), fb


def test_prompt_is_versioned_and_hash_tracks_text():
    p = load_prompt("judge")
    assert p.meta["model_tier"] == "judge" and p.meta["version"] == 1
    assert re.fullmatch(r"judge@1\+[0-9a-f]{8}", p.version)
    assert parse_prompt("judge", "---\nversion: 1\n---\nA").version != parse_prompt("judge", "---\nversion: 1\n---\nB").version
    assert parse_prompt("x", "---\nversion: 1\n---\nA\r\n").version == parse_prompt("x", "---\nversion: 1\n---\nA\n").version


def test_input_has_only_cited_sources_and_escapes_markup():
    text = judge.build_judge_input(SEGMENTS, {**SOURCES, "S2": {"kind": "ba", "text": "unused"}})
    assert 'id="S1"' in text and 'id="R1"' in text and "unused" not in text
    assert "&lt;writing down&gt;" in text and '<claim id="4" cites="">' in text
    assert 'cites="R1,S1"' in text and "NONE" not in text
    with pytest.raises(ValueError):
        judge.build_judge_input([{"text": "x", "source_ids": ["S9"]}], SOURCES)


def test_judge_reply_aligns_claims_and_uses_judge_tier(settings):
    llm, fb = _llm(settings)
    r = judge.judge_reply(llm, SEGMENTS, SOURCES)
    assert len(fb.calls) == 1                                              # ONE batched call per reply
    assert fb.calls[0]["model"] == settings.llm_model_judge
    assert [c["claim_id"] for c in r.claims] == [1, 2, 3, 4] and r.n_unjudged == 0
    assert r.claims[1]["citations"] == [True, False]                       # R1 supports, S1 does not (claim 2)
    assert r.prompt_version.startswith("judge@1+")


def test_missing_claims_are_counted_not_guessed(settings):
    def partial(system, contents, schema):
        return json.dumps({"claims": [{"claim_id": 1, "kind": "clinical", "supported": True,
                                       "citations": [{"source_id": "S1", "supports": True}]}]})
    llm, _ = _llm(settings, partial)
    r = judge.judge_reply(llm, SEGMENTS, SOURCES)
    assert [c["claim_id"] for c in r.claims] == [1] and r.n_unjudged == 3


def test_gate_requires_labels_and_kappa():
    ok = [True, False] * 10
    assert not judge.gate(ok[:10], ok[:10]).validated                      # < 20 labels
    assert "need >= 20" in judge.gate(ok[:10], ok[:10]).note
    v = judge.gate(ok, ok)
    assert v.validated and v.kappa == 1.0 and "judge validated" in v.note
    bad = [not x for x in ok]
    v = judge.gate(bad, ok)
    assert not v.validated and v.kappa == pytest.approx(-1.0) and "judge not validated" in v.note
    # kappa exactly at the boundary: 0.6 passes (po=.8, pe=.5)
    human = [True] * 10 + [False] * 10
    j = [True] * 8 + [False] * 2 + [False] * 8 + [True] * 2
    assert judge.judge_kappa(j, human) == pytest.approx(0.6) and judge.gate(j, human).validated


def test_validate_judge_makes_no_calls_without_enough_labels(settings):
    llm, fb = _llm(settings)
    v = judge.validate_judge(llm, labels=[])
    assert not v.validated and fb.calls == []
    entry = {"id": "h1", "sources": SOURCES, "segments": SEGMENTS,
             "claims": [{"claim_id": 1, "supported": True}, {"claim_id": 2, "supported": True}]}
    assert not judge.validate_judge(llm, labels=[entry]).validated and fb.calls == []


def test_validate_judge_agreeing_labels(settings):
    claims = [{"claim_id": 1, "supported": True}, {"claim_id": 2, "supported": True},
              {"claim_id": 3, "supported": True}, {"claim_id": 4, "supported": False}]
    entries = [{"id": f"h{i}", "sources": SOURCES, "segments": SEGMENTS, "claims": claims} for i in range(5)]
    llm, fb = _llm(settings)
    v = judge.validate_judge(llm, labels=entries)
    assert v.validated and v.n_labels == 20 and v.n_replies == 5 and len(fb.calls) == 5


def test_chunk_id_sources_resolve_from_db(conn, settings):
    conn.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text) VALUES('c1','d','D',1,'resolved text')")
    entry = {"sources": {"S1": {"kind": "ba", "chunk_id": "c1"}, "R1": {"kind": "fact", "text": "t"}}}
    out = judge._resolve_sources(entry, conn)
    assert out["S1"]["text"] == "resolved text" and out["R1"]["text"] == "t"
    with pytest.raises(ValueError):
        judge._resolve_sources(entry, None)


def test_calibrate_cli_without_labels(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(judge, "LABELS_PATH", tmp_path / "none.yaml")
    monkeypatch.setenv("LLM_FAKE", "1")
    assert judge.main(["--calibrate", "--offline"]) == 0
    assert "judge not validated" in capsys.readouterr().out


def test_shipped_label_template_is_empty_and_valid():
    assert judge.load_human_labels() == []
