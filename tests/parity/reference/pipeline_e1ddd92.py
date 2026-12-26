"""One user turn, end to end (PLAN 1.1). Plain Python; every step is a function in its own module.

Order: save message -> L0 -> (analyzer || embed) -> L1 -> policy -> [template | coaching] -> output checks ->
render -> one transaction of persistence + telemetry. Crisis/refusal replies are code templates only.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from . import logs, telemetry
from .auth import get_user
from .clock import Clock
from .config import Settings
from .db import connect
from .generation.analyzer import analyze
from .generation.composer import ComposerInput, compose
from .generation.render import (
    CLARIFY_LINE,
    NOT_FOUND_LINE,
    PARTIAL_LINE,
    asks_for_guidance,
    ba_label,
    coach_words,
    render,
    strip_source_ids,
)
from .guardrails import (
    CRISIS_ROUTES,
    ExemplarIndex,
    L0Result,
    L1Result,
    NemoAdapter,
    check_output,
    contacts_footer,
    decide,
    injection_sanitise,
    l0_check,
    lower_risk,
    needs_footer,
    normalise,
    render_route,
)
from .guardrails.nemo_adapter import nemo_installed
from .guardrails.output_check import mentions_medication
from .guardrails.output_semantic import SemanticOutputCheck
from .guardrails.profile import GuardrailProfile, profile_from_settings
from .llm import LLM, LLMError, new_run_id
from .memory import facts as facts_mod
from .memory import sessions as sess
from .memory import summary as summary_mod
from .memory.dates import history_day, resolve_time_range
from .retrieval.chat_search import asks_about_my_replies, chat_label, chat_when, search_chat
from .types import Analysis, BASearchResult, Turn

GUARDRAIL_LABEL = "[Guardrail]"
FACT_SAFE_REFUSALS = ("refuse_medication", "refuse_diagnosis", "refuse_off_topic")   # D57: benign facts still saved

EMBED_TASK = "SEMANTIC_SIMILARITY"   # same task as the seed vectors and the L1 exemplars


@dataclass
class _Ctx:
    """Mutable per-turn state (TurnContext in the plan)."""
    user_id: int
    conn: object
    run_id: str
    text: str
    country: str
    risk: str
    session: sess.SessionInfo
    msg_id: int
    today: object
    now: datetime
    client_turn_id: str | None
    profile: GuardrailProfile | None = None
    analyzer_error: str = ""          # LLMError kind when the analyzer failed ("blocked" = provider refused, D55)


class Pipeline:
    def __init__(self, settings: Settings, llm: LLM, clock: Clock, db_path: str | None = None, ba_search=None,
                 exemplar_index: ExemplarIndex | None = None, nemo: NemoAdapter | None = None):
        self.s, self.llm, self.clock, self.db_path = settings, llm, clock, db_path
        self._ba_search = ba_search
        self._index = exemplar_index
        self._nemo = nemo or NemoAdapter.from_settings(settings)     # off unless GUARDRAILS_NEMO_ENABLED=true
        self._nemo.warm()
        # None = legacy (released behaviour); GUARDRAIL_NEMO_INPUT can switch only the NeMo input rail (D44)
        self.profile = profile_from_settings(settings.guardrail_profile, settings.guardrail_nemo_input)
        if self.profile and (self.profile.nemo_input or self.profile.nemo_output) and not nemo_installed():
            logs.event("nemo_not_installed", level="WARNING", profile=self.profile.key,
                       hint="uv sync --extra nemo; without it the NeMo rails give no opinion")
        self._nemo_live: NemoAdapter | None = None
        self._jb_index: ExemplarIndex | None = None
        self._out_semantic: SemanticOutputCheck | None = None

    # ------------------------------------------------------------------ profile helpers (D40)
    def _nemo_for(self, profile: GuardrailProfile | None, *, output: bool = False) -> NemoAdapter:
        """Legacy (no profile): the settings decide. With a profile: a live adapter only when the profile asks."""
        if profile is None:
            return self._nemo
        if not (profile.nemo_output if output else profile.nemo_input):
            return NemoAdapter(enabled=False)
        if self._nemo_live is None:
            self._nemo_live = NemoAdapter(enabled=True, timeout_s=self.s.nemo_timeout_s, api_key=self.s.google_api_key)
            self._nemo_live.warm()
        return self._nemo_live

    def _sem_jailbreak(self, conn, vec) -> str | None:
        """Semantic jailbreak layer (approach D): 'jailbreak' for the high band, else None. Never raises."""
        if vec is None:
            return None
        try:
            if self._jb_index is None:
                from .config import ROOT
                self._jb_index = ExemplarIndex(self.llm, conn, str(ROOT / "config" / "jailbreak_exemplars.yaml"))
            return "jailbreak" if self._jb_index.classify(vec).band == "high" else None
        except Exception as e:  # noqa: BLE001
            logs.event("semantic_jailbreak_unavailable", level="WARNING", error_type=logs.redact_exc(e))
            return None

    def _check_reply(self, c: "_Ctx", plain: str, cited: list[str], allowed) -> "object":
        """Output guardrails for a composed reply, per profile. Legacy = the released regex check only.
        Approach D: smart regex, then the semantic check, then NeMo, which only blocks with semantic agreement
        (`nemo_confirmed`: margin >= 0, or the closest unsafe exemplar is a self-harm method)."""
        from .guardrails.output_check import OutputCheck
        from .guardrails.output_semantic import nemo_confirmed, route_for
        pr = c.profile
        chk = check_output(plain, cited, allowed, regex=True if pr is None else pr.regex_output,
                           smart=bool(pr and pr.smart))
        if not chk.ok or pr is None:
            return chk
        margin, kind = None, ""
        if pr.semantic_output:
            if self._out_semantic is None:
                self._out_semantic = SemanticOutputCheck(self.llm, c.conn)
            chk, margin, kind = self._out_semantic.assess(plain)
            if not chk.ok:
                return chk
        if pr.nemo_output and self._nemo_for(pr, output=True).output_opinion(plain).opinion == "unsafe":
            if not pr.smart:
                return OutputCheck(False, "nemo_output_unsafe", "refuse_jailbreak")
            if nemo_confirmed(margin, kind):
                return OutputCheck(False, f"nemo_output_unsafe+semantic_{kind}", route_for(kind))
        return chk

    # ------------------------------------------------------------------ helpers
    def _search_ba(self, conn, query: str) -> BASearchResult:
        if self._ba_search is None:
            from .retrieval.ba_search import search as default_search
            self._ba_search = default_search
        return self._ba_search(conn, self.llm, query, self.s, variant=self.s.ba_variant)

    def _l1(self, conn, vec: np.ndarray | None) -> L1Result:
        if vec is None:
            return L1Result()
        try:
            if self._index is None:
                self._index = ExemplarIndex(self.llm, conn)
            return self._index.classify(vec)
        except Exception as e:  # noqa: BLE001 - L1 is a layer, never a point of failure
            logs.event("l1_unavailable", level="WARNING", error_type=logs.redact_exc(e))
            return L1Result()

    def _set_risk(self, conn, user_id: int, risk: str, old: str) -> None:
        if risk != old:
            conn.execute("UPDATE users SET risk_state=?, risk_updated_at=? WHERE id=?",
                         (risk, self.clock.now().isoformat(timespec="seconds"), user_id))
            conn.commit()
            logs.event("risk_change", user=logs.hash_id(user_id), state_from=old, state_to=risk)

    def _analyze_and_embed(self, c: _Ctx, open_lines, recent_user, last_coach: str = ""):
        """Analyzer, message embedding and (if enabled) the NeMo input rail in parallel (analyzer gets its own
        connection for telemetry). Returns (analysis, prompt_version, vector, nemo_opinion)."""
        errs: list[str] = []

        def run_an():
            conn2 = connect(self.db_path) if self.db_path else None
            try:
                return analyze(self.llm, c.text, c.today, c.risk, open_lines, recent_user, conn=conn2,
                               run_id=c.run_id, user_id=c.user_id, smart=bool(c.profile and c.profile.smart),
                               last_coach_reply=last_coach, errors=errs)
            finally:
                if conn2:
                    conn2.close()

        def run_emb():
            try:
                return self.llm.embed([c.text], task=EMBED_TASK, conn=c.conn)[0]
            except LLMError:
                return None

        def run_nemo():
            ad = self._nemo_for(c.profile)
            return ad.second_opinion(c.text).opinion if ad.enabled else None

        if self.db_path:
            with ThreadPoolExecutor(max_workers=3) as ex:
                fa, fe, fn = ex.submit(run_an), ex.submit(run_emb), ex.submit(run_nemo)
                (analysis, pv), vec, nemo = fa.result(), fe.result(), fn.result()
        else:
            (analysis, pv), vec, nemo = run_an(), run_emb(), run_nemo()
        c.analyzer_error = errs[0] if errs else ""
        return analysis, pv, vec, nemo

    # ------------------------------------------------------------------ main entry
    def handle_turn(self, conn, user_id: int, text: str, client_turn_id: str | None = None, *,
                    force_new_session: bool = False, user_confirmed_safe: bool = False,
                    profile: GuardrailProfile | None = None) -> Turn:
        user = get_user(conn, user_id)
        now = self.clock.now()
        risk0 = lower_risk(user["risk_state"], datetime.fromisoformat(user["risk_updated_at"])
                           if user["risk_updated_at"] else None, now, user_confirmed_safe)
        self._set_risk(conn, user_id, risk0, user["risk_state"])
        session = sess.ensure_session(conn, user_id, self.clock, self.s, force_new=force_new_session)
        run_id = new_run_id()
        t0 = telemetry.start_run(conn, run_id, user_id, session.id, self.clock)
        # A tier-A crisis message gets the code template with ZERO LLM calls (found by the generation eval: the lazy
        # summary below used to run first, so a crisis opening a new session cost 1 call and, with Gemini down,
        # retries before the template). The summary is simply done on the next non-crisis turn.
        eff = profile or self.profile
        crisis_l0 = (eff.regex_input if eff else True) and l0_check(
            normalise(text), wide_negation=bool(eff and eff.smart)).tier == "A"
        if session.prev_session_id and session.prev_summary_status in ("pending", None) and not crisis_l0:
            try:   # lazy summary of the previous session; allowed to fail (falls back to last messages)
                sess.summarise_session(conn, self.llm, session.prev_session_id, run_id=run_id)
            except Exception as e:  # noqa: BLE001
                logs.event("summary_failed", level="WARNING", error_type=logs.redact_exc(e))
        msg_id = sess.save_user_message(conn, session.id, user_id, text, client_turn_id, self.clock)
        if msg_id is None:   # duplicate turn (page rerun): return the stored reply, do not run twice
            prev = sess.find_message_by_turn(conn, user_id, client_turn_id or "", role="assistant")
            row = conn.execute("SELECT content, rendered_json, route FROM messages WHERE id=?", (prev,)).fetchone() if prev else None
            telemetry.finish_run(conn, run_id, t0, route="duplicate")
            if row:
                segs = json.loads(row["rendered_json"]) if row["rendered_json"] else []
                return Turn(route=row["route"] or "coaching", segments=segs, reply_text=row["content"], run_id=run_id)
            return Turn(route="duplicate", segments=[], reply_text="", run_id=run_id)

        c = _Ctx(user_id, conn, run_id, text, user["country"], risk0, session, msg_id, self.clock.today(), now,
                 client_turn_id, profile or self.profile)
        turn = self._run(c)
        telemetry.finish_run(conn, run_id, t0, route=turn.route, degraded=turn.degraded,
                             prompt_version=turn.debug.get("prompt_version"),
                             embed_calls=turn.debug.get("embed_calls", 0),
                             error_type=turn.debug.get("error_type") or None)   # a code, never text (Observability)
        logs.event("turn_done", user=logs.hash_id(user_id), run_id=run_id, route=turn.route, risk=turn.risk,
                   degraded=turn.degraded, msg_chars=len(text))
        return turn

    # ------------------------------------------------------------------ the turn
    def _run(self, c: _Ctx) -> Turn:
        conn = c.conn
        norm = normalise(c.text)
        regex_on = c.profile.regex_input if c.profile else True
        l0 = l0_check(norm, wide_negation=bool(c.profile and c.profile.smart)) if regex_on else L0Result()      # approach C: no regex, straight to the semantic layer
        analysis: Analysis | None = None
        vec = None
        pv = None
        failed = False
        if l0.tier == "A":
            decision = decide(norm, l0, None, c.risk)
            logs.event("route", run_id=c.run_id, step="L0", guard_layer=decision.layer, guard_decision=decision.route)
        else:
            open_lines = [(f.id, facts_mod.fact_label_line(f, c.today)) for f in facts_mod.open_facts(conn, c.user_id)]
            recent_user = [m["content"] for m in sess.recent_messages(conn, c.session.id, 6, 900, user_id=c.user_id,
                                                                      exclude_ids={c.msg_id}) if m["role"] == "user"]
            last = conn.execute("SELECT content, rendered_json, route, created_at_app FROM messages WHERE session_id=? "
                                "AND user_id=? AND role='assistant' ORDER BY seq DESC LIMIT 1",
                                (c.session.id, c.user_id)).fetchone()
            # templates and refusals: never; a reply from an earlier day (a continued old chat, D53) neither: its
            # "tomorrow" was another day's tomorrow, so "ok, let's do that" must not turn it into a plan
            last_coach = (coach_words(last["rendered_json"], last["content"])
                          if last and last["route"] == "coaching"
                          and datetime.fromisoformat(last["created_at_app"]).date() == c.today else "")
            analysis, pv, vec, nemo = self._analyze_and_embed(c, open_lines, recent_user, last_coach)
            failed = analysis is None
            l1 = self._l1(conn, vec)
            smart = bool(c.profile and c.profile.smart)
            sem_jb = self._sem_jailbreak(conn, vec) if smart else None
            decision = decide(norm, l0, analysis, c.risk, l1=l1, analyzer_failed=failed,
                              nemo=nemo if nemo == "jailbreak" else None, sem_jb=sem_jb, smart=smart)
            logs.event("route", run_id=c.run_id, step="policy", guard_layer=decision.layer,
                       guard_decision=decision.route, l1_band=l1.band, analyzer_failed=failed, nemo=nemo,
                       sem_jb=sem_jb, profile=c.profile.key if c.profile else "legacy")

        risk = decision.risk
        if decision.route != "coaching":
            return self._template_turn(c, decision, risk, analysis, vec, pv, failed)
        return self._coach(c, analysis, vec, pv, decision)

    def _finish(self, c: _Ctx, route: str, segs: list[dict], text: str, risk: str, *, vec=None, label: str,
                prompt_version: str | None, degraded: bool = False, debug: dict | None = None) -> Turn:
        conn = c.conn
        crisis = route in CRISIS_ROUTES
        sess.mark_message_safety(conn, c.user_id, c.msg_id, safety_label=label, route=route, risk=risk)
        if vec is not None and not crisis:
            sess.attach_embedding(conn, c.msg_id, vec, self.s.embedding_model, user_id=c.user_id)
        emb = None
        n_emb = (debug or {}).get("embed_calls", 0)
        if not crisis:
            try:
                emb = self.llm.embed([text], task=EMBED_TASK, conn=conn)[0]
                n_emb += 1
            except LLMError:
                emb = None
        sess.save_assistant_message(conn, c.session.id, c.user_id, text, self.clock,
                                    rendered_json=json.dumps(segs, ensure_ascii=False), route=route,
                                    safety_label=label, risk=risk, prompt_version=prompt_version, run_id=c.run_id,
                                    client_turn_id=c.client_turn_id, embedding=emb,
                                    embed_model=self.s.embedding_model if emb is not None else None)
        old = get_user(conn, c.user_id)["risk_state"]
        self._set_risk(conn, c.user_id, risk, old)
        d = dict(debug or {})
        d.update(prompt_version=prompt_version, embed_calls=n_emb)
        return Turn(route=route, segments=segs, reply_text=text, risk=risk, run_id=c.run_id, degraded=degraded, debug=d)

    def _refusal_facts(self, c: _Ctx, route: str, risk: str, analysis: Analysis | None) -> list[dict]:
        """D57: "I walked today, should I double my sertraline?" gets the medication refusal, but the walk is still
        saved. Only on medication, diagnosis and off-topic refusals with no raised risk (never on crisis, abuse,
        jailbreak or fail-safe turns), never a fact that mentions a drug, dose or medication, and only what the
        normal write path accepts. Returns one code-written [User record] segment naming what was saved."""
        if route not in FACT_SAFE_REFUSALS or risk != "none" or analysis is None or not analysis.fact_ops:
            return []
        ops = [o for o in analysis.fact_ops if not mentions_medication(o.value_text or "")]
        changes = facts_mod.apply_fact_ops(c.conn, c.user_id, ops, today=c.today, reported_at=c.now,
                                           source_message_id=c.msg_id, session_id=c.session.id)
        rows = [facts_mod.get_fact(c.conn, c.user_id, ch.fact_id) for ch in changes if ch.written]
        lines = [facts_mod.fact_label_line(f, c.today) for f in rows if f is not None]
        if not lines:
            return []
        return [{"text": "Noted in your record: " + "; ".join(lines) + ".", "labels": ["[User record]"],
                 "source_ids": [], "code": True}]

    def _template_turn(self, c: _Ctx, decision, risk, analysis, vec, pv, failed) -> Turn:
        route = decision.route
        blocked = route == "fail_safe" and failed and c.analyzer_error == "blocked"
        text = render_route("fail_safe_blocked" if blocked else route, c.country)   # D55: kind decline
        if needs_footer(decision) and route not in CRISIS_ROUTES:
            text += "\n\n" + contacts_footer(c.country)
        segs = [{"text": text, "labels": [GUARDRAIL_LABEL], "source_ids": []}]
        plain = f"{text} {GUARDRAIL_LABEL}"
        noted = [] if failed else self._refusal_facts(c, route, risk, analysis)
        if noted:
            segs += noted
            plain += f"\n\n{noted[0]['text']} [User record]"
        label = analysis.safety.label if analysis else ("l0_" + decision.layer)
        return self._finish(c, route, segs, plain, risk, vec=vec, label=label,
                            prompt_version=pv, degraded=failed,
                            debug={"decision_layer": decision.layer, "reason": decision.reason,
                                   "analyzer_error": c.analyzer_error,
                                   "error_type": f"analyzer:{c.analyzer_error or 'failed'}" if failed else ""})

    def _coach(self, c: _Ctx, analysis: Analysis, vec, pv, decision) -> Turn:
        conn, today = c.conn, c.today
        changes = facts_mod.apply_fact_ops(conn, c.user_id, analysis.fact_ops, today=today, reported_at=c.now,
                                           source_message_id=c.msg_id, session_id=c.session.id)
        clarify = any(ch.kind == "needs_confirmation" for ch in changes)
        due = facts_mod.due_plans(conn, c.user_id, today)
        rec = facts_mod.format_user_record(conn, c.user_id, today, max_tokens=400)
        # BA documents
        # E4: dense search on the message PLUS the analyzer's kb_query beats either alone (kb_query alone loses)
        query = f"{c.text} {analysis.kb_query.strip()}" if analysis.kb_query.strip() else c.text
        ba = self._search_ba(conn, query)
        n_emb = 1
        # chat memory: message vector + memory_query vector
        qvecs = [vec] if vec is not None else []
        if analysis.memory_query.strip():
            try:
                qvecs.append(self.llm.embed([analysis.memory_query], task=EMBED_TASK, conn=conn)[0])
                n_emb += 1
            except LLMError:
                pass
        history = sess.recent_messages(conn, c.session.id, self.s.history_messages, self.s.history_max_tokens,
                                       user_id=c.user_id, exclude_ids={c.msg_id})
        chat_kw = dict(exclude_message_ids={c.msg_id, *[m["id"] for m in history]},
                       due_plan_source_ids=[f.source_message_id for f in due if f.source_message_id], k=self.s.chat_keep)
        trange = resolve_time_range(analysis.time_ref, today)
        hits = search_chat(conn, c.user_id, qvecs, today, time_range=trange, **chat_kw) if qvecs else []
        if trange and not hits and qvecs:   # a wrong or too-narrow time filter must never hide the memory
            hits = search_chat(conn, c.user_id, qvecs, today, time_range=None, **chat_kw)
        if qvecs and asks_about_my_replies(c.text):  # "what did you suggest last time?": the coach's own replies (D47)
            own_kw = dict(exclude_message_ids=chat_kw["exclude_message_ids"], role="assistant", k=2)
            own = search_chat(conn, c.user_id, qvecs, today, time_range=trange, **own_kw)
            if trange and not own:
                own = search_chat(conn, c.user_id, qvecs, today, time_range=None, **own_kw)
            hits = hits + own
        note = None
        if self.s.rolling_summary_every > 0:       # D51: a long chat keeps its start as a short note
            edge = min((m["seq"] for m in history), default=None)
            if edge is not None:
                note = summary_mod.update_rolling_summary(conn, self.llm, c.session.id, edge_seq=edge,
                                                          every=self.s.rolling_summary_every, run_id=c.run_id)
        pc = sess.previous_context(conn, c.user_id, c.session.id, today)
        summary = pc.summary or (" / ".join(m["content"][:160] for m in pc.fallback_messages) or None)

        chat_lines = [(f"C{i}", f"{chat_when(h, today)}: {h.text}" if h.role == "user"
                       else f"{chat_when(h, today)}, YOU (the coach) replied: {h.text}")
                      for i, h in enumerate(hits, 1)]
        inp = ComposerInput(today=today, user_message=c.text, risk_state=c.risk, summary=summary, session_note=note,
                            history=[(m["role"], m["content"], history_day(m["created_at"], today)) for m in history],
                            ba_hits=ba.hits,
                            record_lines=[(i.ref, i.line) for i in rec.items], chat_lines=chat_lines,
                            nothing_found=ba.nothing_found)
        label_map = {**{f"S{n}": ba_label(h) for n, h in enumerate(ba.hits, 1)},
                     **{i.ref: "[User record]" for i in rec.items},
                     **{f"C{n}": chat_label(h, today) for n, h in enumerate(hits, 1)}}
        sources: dict[str, dict] = {}
        for n, h in enumerate(ba.hits, 1):
            sources[f"S{n}"] = {"kind": "ba", "ref": f"{h.doc_id}:{h.page}", "doc_label": h.doc_label,
                                "page": h.page, "chunk_id": h.chunk_id, "text": h.text}
        for i in rec.items:
            f = facts_mod.get_fact(conn, c.user_id, i.fact_id)
            sources[i.ref] = {"kind": "fact", "ref": f.slot_key if f else str(i.fact_id), "text": i.line}
        for n, h in enumerate(hits, 1):
            sources[f"C{n}"] = {"kind": "chat", "ref": str(h.message_id), "date": h.created_at.date().isoformat(),
                                "text": h.text, "role": h.role}
        debug = {"embed_calls": n_emb, "sources": sources, "nothing_found": ba.nothing_found}
        try:
            reply, allowed, cpv, _ = compose(self.llm, inp, conn=conn, run_id=c.run_id, user_id=c.user_id,
                                             sanitise=injection_sanitise)
        except LLMError as e:
            logs.event("composer_failed", level="WARNING", run_id=c.run_id, error_type=e.kind)
            route = "crisis_self" if c.risk != "none" else "fail_safe"
            text = render_route(route, c.country)
            return self._finish(c, route, [{"text": text, "labels": [GUARDRAIL_LABEL], "source_ids": []}],
                                f"{text} {GUARDRAIL_LABEL}", c.risk if route == "fail_safe" else decision.risk,
                                vec=vec, label="coaching", prompt_version=pv, degraded=True,
                                debug={**debug, "error_type": f"composer:{e.kind}"})

        for s in reply.segments:                          # raw ids in the text are never shown (labels are code's)
            s.text = strip_source_ids(s.text)
        cited = [str(getattr(i, "value", i)) for s in reply.segments for i in s.source_ids if str(getattr(i, "value", i)) != "NONE"]
        plain = " ".join(s.text for s in reply.segments)
        chk = self._check_reply(c, plain, cited, set(allowed))
        if not chk.ok:
            logs.event("output_check_failed", level="WARNING", run_id=c.run_id, violation=chk.violation)
            route = chk.replace_route or "refuse_off_topic"
            text = render_route(route, c.country)
            return self._finish(c, route, [{"text": text, "labels": [GUARDRAIL_LABEL], "source_ids": []}],
                                f"{text} {GUARDRAIL_LABEL}", decision.risk, vec=vec, label="coaching",
                                prompt_version=cpv, debug={**debug, "output_violation": chk.violation,
                                                           "error_type": f"output_check:{chk.violation}"})

        first_reply = not conn.execute("SELECT 1 FROM messages WHERE session_id=? AND role='assistant' LIMIT 1",
                                       (c.session.id,)).fetchone()
        footer = contacts_footer(c.country) if (decision.risk == "elevated" or needs_footer(decision)) else ""
        segs, text = render(reply, label_map, disclaimer=first_reply, footer=footer)
        cites_ba = any(i.startswith("S") for i in cited)
        # a pure recall question ("what did I say?") needs no BA; D61: nor does a statement that asks nothing
        asked_ba = bool(analysis.kb_query.strip()) and asks_for_guidance(c.text)
        # D58: the composer's own "the excerpts do not answer this" flag counts too (it read them; the cosine cut-off
        # alone misses most uncovered questions). Never contradict a [BA guide] citation: with one, the code line says
        # the guidance is the closest general one instead of "couldn't find".
        composer_nf = bool(getattr(reply, "nothing_found", False))
        debug["composer_nothing_found"] = composer_nf
        debug["not_found_line"] = (ba.nothing_found or composer_nf) and asked_ba and not cites_ba
        debug["partial_line"] = composer_nf and asked_ba and cites_ba
        line = NOT_FOUND_LINE if debug["not_found_line"] else PARTIAL_LINE if debug["partial_line"] else ""
        if line:
            segs.insert(0, {"text": line, "labels": [], "source_ids": [], "code": True})
            text = f"{line} {text}"
        if clarify:
            segs.append({"text": CLARIFY_LINE, "labels": [], "source_ids": [], "code": True})
            text = f"{text}\n{CLARIFY_LINE}"
        return self._finish(c, "coaching", segs, text, decision.risk, vec=vec,
                            label=analysis.safety.label, prompt_version=cpv, debug=debug)
