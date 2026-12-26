import json
from datetime import date

import pytest

from app.generation.budget import Item, fit
from app.generation.composer import ComposerInput, assemble, build_reply_schema, compose
from app.generation.prompts import load_prompt
from app.generation.render import render
from app.llm import LLM, FakeBackend
from app.types import BAHit


def _hit(n, text="Schedule small activities."):
    return BAHit(chunk_id=f"c{n}", doc_id="d", doc_label="Leeds BA-M", page=10 + n, text=text, score=1.0)


def test_prompt_version_changes_with_text_and_is_user_data_free():
    p = load_prompt("composer")
    assert p.prompt_version.startswith("composer@6+") and len(p.prompt_version.split("+")[1]) == 8
    assert "2026" not in p.text and "user_id" not in p.text


def test_schema_rejects_invented_ids():
    schema = build_reply_schema(["S1", "R1"])
    ok = schema.model_validate({"segments": [{"text": "a", "source_ids": ["S1", "NONE"]}]})
    assert ok.segments
    with pytest.raises(ValueError):
        schema.model_validate({"segments": [{"text": "a", "source_ids": ["S9"]}]})


def test_assemble_order_and_static_prefix_independent_of_user():
    inp = ComposerInput(today=date(2026, 12, 17), user_message="hi", ba_hits=[_hit(1)],
                        record_lines=[("R1", "You planned a walk")], chat_lines=[("C1", "last week: tired")])
    content, allowed, dropped = assemble(inp)
    assert allowed == ["R1", "S1", "C1"] and dropped == 0
    assert content.index("<user_record>") < content.index("<ba_source") < content.index("<chat_memory") < content.index("<message>")


def test_budget_drops_chat_then_ba_but_keeps_one_source_and_protected():
    items = [Item("today", "t" * 40, True), Item("ba_source", "b" * 4000), Item("ba_source", "b" * 4000),
             Item("chat_memory", "c" * 4000), Item("message", "m" * 40, True)]
    kept, dropped = fit(items, 1500)
    blocks = [i.block for i in kept]
    assert "chat_memory" not in blocks and blocks.count("ba_source") >= 1 and "message" in blocks and dropped >= 1


def test_render_labels_and_disclaimer():
    schema = build_reply_schema(["S1", "R1"])
    reply = schema.model_validate({"segments": [
        {"text": "That sounds tiring.", "source_ids": ["NONE"]},
        {"text": "Start tiny.", "source_ids": ["S1"]}, {"text": "You planned a walk.", "source_ids": ["R1"]}]})
    segs, text = render(reply, {"S1": "[BA guide: Leeds, p.5]", "R1": "[User record]"}, disclaimer=True)
    assert "[BA guide: Leeds, p.5]" in text and "[User record]" in text and "not a therapist" in text
    assert segs[0]["labels"] == []


def test_compose_end_to_end_with_fake(settings, conn):
    def handler(system, contents, schema):
        return json.dumps({"segments": [{"text": "ok", "source_ids": ["S1"]}], "nothing_found": False, "asks_followup": False})

    llm = LLM(settings, backend=FakeBackend(handler))
    inp = ComposerInput(today=date(2026, 12, 17), user_message="tired", ba_hits=[_hit(1)])
    reply, allowed, pv, _ = compose(llm, inp, conn=conn, run_id="r")
    assert reply.segments[0].source_ids[0].value == "S1" and pv.startswith("composer@")


def test_telemetry_aggregates_llm_calls(conn, clock, settings):
    from app.telemetry import finish_run, start_run
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('u','x','t')")
    t0 = start_run(conn, "r1", 1, None, clock)
    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: "{}"))
    llm.generate(step="a", tier="small", contents="x" * 400, conn=conn, run_id="r1")
    finish_run(conn, "r1", t0, route="coaching")
    row = conn.execute("SELECT llm_calls, tokens_in, route FROM agent_runs").fetchone()
    assert (row["llm_calls"], row["tokens_in"], row["route"]) == (1, 100, "coaching")
