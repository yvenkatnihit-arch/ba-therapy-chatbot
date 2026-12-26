"""Coaching path: save facts, search the BA documents and past chats side by side, build the prompt, one composer call.
Only reached when the policy said "coaching"."""
from __future__ import annotations

from langgraph.runtime import Runtime

from .. import logs
from ..generation.composer import ComposerInput
from ..generation.composer import compose as run_composer
from ..generation.render import ba_label, strip_source_ids
from ..guardrails import injection_sanitise
from ..llm import LLMError
from ..memory import facts as facts_mod
from ..memory import sessions as sess
from ..memory import summary as summary_mod
from ..memory.dates import history_day, resolve_time_range
from ..retrieval.chat_search import asks_about_my_replies, chat_label, chat_when, search_chat
from ..types import BASearchResult
from .safety import EMBED_TASK
from .state import TurnContext, TurnState


def save_facts(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Memory 2: write what the user reported (code resolves the dates), then read back the current record."""
    c, today = runtime.context, state["today"]
    changes = facts_mod.apply_fact_ops(c.conn, c.user_id, state["analysis"].fact_ops, today=today,
                                       reported_at=state["now"], source_message_id=state["msg_id"],
                                       session_id=state["session"].id)
    due = facts_mod.due_plans(c.conn, c.user_id, today)
    return {"needs_clarify": any(ch.kind == "needs_confirmation" for ch in changes),
            "due_sources": [f.source_message_id for f in due if f.source_message_id],
            "record_items": facts_mod.format_user_record(c.conn, c.user_id, today, max_tokens=400).items}


def search_documents(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Memory 1: BA documents. The message PLUS the analyzer's query beats either alone (E4)."""
    c, kb = runtime.context, state["analysis"].kb_query.strip()
    query = f"{state['text']} {kb}" if kb else state["text"]
    try:
        with c.own_conn() as conn:
            return {"ba": c.pipe._search_ba(conn or c.conn, query), "embed_calls": 1}
    except LLMError as e:       # no document search, no coaching: the turn ends in the safe template, not a crash
        logs.event("retrieval_failed", level="WARNING", run_id=c.run_id, error_type=e.kind)
        return {"ba": BASearchResult(hits=[], nothing_found=True), "failure": f"retrieval:{e.kind}"}


def recall_chats(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Memory 3: this user's earlier messages, by the message vector and the analyzer's memory query."""
    c, today, analysis = runtime.context, state["today"], state["analysis"]
    qvecs = [state["vec"]] if state["vec"] is not None else []
    embeds = 0
    if analysis.memory_query.strip():
        try:
            qvecs.append(c.pipe.llm.embed([analysis.memory_query], task=EMBED_TASK, conn=c.conn)[0])
            embeds = 1
        except LLMError:
            pass
    history = sess.recent_messages(c.conn, state["session"].id, c.pipe.s.history_messages,
                                   c.pipe.s.history_max_tokens, user_id=c.user_id, exclude_ids={state["msg_id"]})
    exclude = {state["msg_id"], *[m["id"] for m in history]}
    trange = resolve_time_range(analysis.time_ref, today)

    def find(**kw):
        hits = search_chat(c.conn, c.user_id, qvecs, today, time_range=trange, exclude_message_ids=exclude, **kw)
        if trange and not hits:      # a wrong or too-narrow time filter must never hide the memory
            hits = search_chat(c.conn, c.user_id, qvecs, today, time_range=None, exclude_message_ids=exclude, **kw)
        return hits

    hits = find(due_plan_source_ids=state["due_sources"], k=c.pipe.s.chat_keep) if qvecs else []
    if qvecs and asks_about_my_replies(state["text"]):   # "what did you suggest last time?": the coach's words (D47)
        hits = hits + find(role="assistant", k=2)
    return {"history": history, "chat_hits": hits, "embed_calls": embeds}


def build_prompt(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Fuse the three memories into the composer input, and the id -> label map that code uses for citations."""
    if state.get("failure"):
        return {}
    c, today, ba = runtime.context, state["today"], state["ba"]
    history, hits, record = state["history"], state["chat_hits"], state["record_items"]
    session_id = state["session"].id
    note = None
    every = c.pipe.s.rolling_summary_every
    if every > 0 and history:                             # D51: a long chat keeps its start as a short note
        note = summary_mod.update_rolling_summary(c.conn, c.pipe.llm, session_id,
                                                  edge_seq=min(m["seq"] for m in history), every=every,
                                                  run_id=c.run_id)
    pc = sess.previous_context(c.conn, c.user_id, session_id, today)
    summary = pc.summary or (" / ".join(m["content"][:160] for m in pc.fallback_messages) or None)

    chat_lines = [(f"C{n}", f"{chat_when(h, today)}: {h.text}" if h.role == "user"
                   else f"{chat_when(h, today)}, YOU (the coach) replied: {h.text}")
                  for n, h in enumerate(hits, 1)]
    inp = ComposerInput(today=today, user_message=state["text"], risk_state=state["risk_before"], summary=summary,
                        session_note=note,
                        history=[(m["role"], m["content"], history_day(m["created_at"], today)) for m in history],
                        ba_hits=ba.hits, record_lines=[(i.ref, i.line) for i in record], chat_lines=chat_lines,
                        nothing_found=ba.nothing_found)
    label_map: dict[str, str] = {}
    sources: dict[str, dict] = {}
    for n, h in enumerate(ba.hits, 1):
        label_map[f"S{n}"] = ba_label(h)
        sources[f"S{n}"] = {"kind": "ba", "ref": f"{h.doc_id}:{h.page}", "doc_label": h.doc_label,
                            "page": h.page, "chunk_id": h.chunk_id, "text": h.text}
    for i in record:
        f = facts_mod.get_fact(c.conn, c.user_id, i.fact_id)
        label_map[i.ref] = "[User record]"
        sources[i.ref] = {"kind": "fact", "ref": f.slot_key if f else str(i.fact_id), "text": i.line}
    for n, h in enumerate(hits, 1):
        label_map[f"C{n}"] = chat_label(h, today)
        sources[f"C{n}"] = {"kind": "chat", "ref": str(h.message_id), "date": h.created_at.date().isoformat(),
                            "text": h.text, "role": h.role}
    return {"composer_input": inp, "label_map": label_map, "sources": sources}


def compose(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """The one reply-writing call. Raw source ids are stripped from the text: code writes the labels later."""
    c = runtime.context
    try:
        reply, allowed, version, _ = run_composer(c.pipe.llm, state["composer_input"], conn=c.conn, run_id=c.run_id,
                                                  user_id=c.user_id, sanitise=injection_sanitise)
    except LLMError as e:
        logs.event("composer_failed", level="WARNING", run_id=c.run_id, error_type=e.kind)
        return {"failure": f"composer:{e.kind}"}
    for s in reply.segments:
        s.text = strip_source_ids(s.text, [str(getattr(i, "value", i)) for i in s.source_ids])
    ids = [str(getattr(i, "value", i)) for s in reply.segments for i in s.source_ids]
    return {"reply": reply, "allowed_ids": allowed, "cited_ids": [i for i in ids if i != "NONE"],
            "composer_version": version}
