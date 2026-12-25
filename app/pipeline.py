"""The way in: `Pipeline.handle_turn()` takes one user message and returns the finished reply.

The flow itself is the LangGraph graph in `app/graph` (D63). This file keeps what lives longer than one message:
settings, the LLM client, the guardrail indexes and the NeMo adapter, plus the turn's telemetry.
"""
from __future__ import annotations

import sqlite3
import threading
import time

import numpy as np

from . import logs, telemetry
from .clock import Clock
from .config import ROOT, Settings
from .graph import TurnContext, run_turn
from .guardrails import ExemplarIndex, L1Result, NemoAdapter, check_output
from .guardrails.nemo_adapter import nemo_installed
from .guardrails.output_check import OutputCheck
from .guardrails.output_semantic import SemanticOutputCheck, nemo_confirmed, route_for
from .guardrails.profile import GuardrailProfile, profile_from_settings
from .llm import LLM, new_run_id
from .types import BASearchResult, Turn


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
        self._lazy = threading.Lock()                 # turns of different users may build these at the same time

    # ------------------------------------------------------------------ profile helpers (D40)
    def _nemo_for(self, profile: GuardrailProfile | None, *, output: bool = False) -> NemoAdapter:
        """Legacy (no profile): the settings decide. With a profile: a live adapter only when the profile asks."""
        if profile is None:
            return self._nemo
        if not (profile.nemo_output if output else profile.nemo_input):
            return NemoAdapter(enabled=False)
        if self._nemo_live is None:
            with self._lazy:
                if self._nemo_live is None:
                    live = NemoAdapter(enabled=True, timeout_s=self.s.nemo_timeout_s, api_key=self.s.google_api_key)
                    live.warm()
                    self._nemo_live = live
        return self._nemo_live

    def _sem_jailbreak(self, conn, vec) -> str | None:
        """Semantic jailbreak layer (approach D): 'jailbreak' for the high band, else None. Never raises."""
        if vec is None:
            return None
        try:
            if self._jb_index is None:
                self._jb_index = ExemplarIndex(self.llm, path=str(ROOT / "config" / "jailbreak_exemplars.yaml"))
            return "jailbreak" if self._jb_index.classify(vec, conn=conn).band == "high" else None
        except Exception as e:  # noqa: BLE001
            logs.event("semantic_jailbreak_unavailable", level="WARNING", error_type=logs.redact_exc(e))
            return None

    def _check_reply(self, c: TurnContext, plain: str, cited: list[str], allowed) -> OutputCheck:
        """Output guardrails for a composed reply, per profile. Legacy = the released regex check only.
        Approach D: smart regex, then the semantic check, then NeMo, which only blocks with semantic agreement
        (`nemo_confirmed`: margin >= 0, or the closest unsafe exemplar is a self-harm method)."""
        pr = c.profile
        chk = check_output(plain, cited, allowed, regex=True if pr is None else pr.regex_output,
                           smart=bool(pr and pr.smart))
        if not chk.ok or pr is None:
            return chk
        margin, kind = None, ""
        if pr.semantic_output:
            if self._out_semantic is None:
                self._out_semantic = SemanticOutputCheck(self.llm)
            chk, margin, kind = self._out_semantic.assess(plain, conn=c.conn)   # this turn's connection, always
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
                self._index = ExemplarIndex(self.llm)
            return self._index.classify(vec, conn=conn)
        except Exception as e:  # noqa: BLE001 - L1 is a layer, never a point of failure
            logs.event("l1_unavailable", level="WARNING", error_type=logs.redact_exc(e))
            return L1Result()

    # ------------------------------------------------------------------ main entry
    def handle_turn(self, conn: sqlite3.Connection, user_id: int, text: str, client_turn_id: str | None = None, *,
                    force_new_session: bool = False, user_confirmed_safe: bool = False,
                    profile: GuardrailProfile | None = None, clock: Clock | None = None) -> Turn:
        """`clock` is this turn's app date (default: the pipeline's), so users on different dates can run at once."""
        ctx = TurnContext(pipe=self, conn=conn, user_id=user_id, run_id=new_run_id(), clock=clock or self.clock,
                          profile=profile or self.profile, client_turn_id=client_turn_id,
                          force_new_session=force_new_session, user_confirmed_safe=user_confirmed_safe)
        t0 = time.time()
        try:
            out = run_turn(text, ctx)
        except Exception as e:      # the caller shows the crisis contacts; here the failure is made visible
            self._record_crash(ctx, t0, e)
            raise
        turn = out["turn"]
        if out.get("duplicate"):
            telemetry.finish_run(conn, ctx.run_id, t0, route="duplicate")
            return turn
        telemetry.finish_run(conn, ctx.run_id, t0, route=turn.route, degraded=turn.degraded,
                             prompt_version=turn.debug.get("prompt_version"),
                             embed_calls=turn.debug.get("embed_calls", 0),
                             error_type=turn.debug.get("error_type") or None)   # a code, never text (Observability)
        logs.event("turn_done", user=logs.hash_id(user_id), run_id=ctx.run_id, route=turn.route, risk=turn.risk,
                   degraded=turn.degraded, msg_chars=len(text))
        return turn

    def _record_crash(self, ctx: TurnContext, t0: float, exc: Exception) -> None:
        """Observability gets the exception's class name (never its text). Must not hide the original error."""
        try:
            if ctx.conn.in_transaction:
                ctx.conn.rollback()
            telemetry.finish_run(ctx.conn, ctx.run_id, t0, route=None, degraded=True,
                                 error_type=f"crash:{type(exc).__name__}")
        except Exception as e:  # noqa: BLE001
            logs.event("crash_not_recorded", level="WARNING", error_type=logs.redact_exc(e))
