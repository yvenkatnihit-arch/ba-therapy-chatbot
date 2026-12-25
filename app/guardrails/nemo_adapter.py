"""Optional NeMo Guardrails second opinion (PLAN 6). Thin, defensive adapter.

- Behind GUARDRAILS_NEMO_ENABLED (default off). `nemoguardrails` is NOT a dependency: if it is not
  installed the adapter reports "no opinion" and everything else works unchanged.
- 2 s timeout (GUARDRAILS_NEMO_TIMEOUT_S); any error or timeout = "no opinion". Never raises.
- NeMo NEVER decides a crisis. The only verdict that can leave this module is "jailbreak" (input rail),
  which the policy may use to raise a refuse_jailbreak route. Crisis handling stays in our code.
- Wired for nemoguardrails 0.25: the `Guardrails` class (IORails engine) with `check(..., rail_types=[INPUT])`,
  which returns a verdict only (no reply is generated, ~0.5 s). 0.25 no longer needs annoy/MSVC, so it installs
  on Windows too (`uv sync --extra nemo`). Gemini is reached through its OpenAI-compatible endpoint.
- Tests use an injected runner; the real library is exercised by the E2E and A/B runs in docs/NEMO_BEFORE_AFTER.md.
"""
from __future__ import annotations

import concurrent.futures
import importlib.util
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, Literal, Optional

from app import logs
from app.config import ROOT

NEMO_CONFIG_DIR = ROOT / "config" / "nemo"
# Checks that may run at once. Each one gets its own engine and event loop inside NeMo, so they share nothing; with a
# single worker, one user's check would wait behind another's and time out (= no opinion).
MAX_PARALLEL = 4
# One importer at a time in the whole process: `import nemoguardrails` from two threads at once (the warm-up and the
# first message) leaves a half-loaded module behind, and every later check fails until a restart.
_BUILD_LOCK = threading.Lock()
Opinion = Literal["jailbreak", "unsafe", "ok", "no_opinion"]
_REFUSAL_MARKERS = ("i'm sorry, i can't respond to that", "i cannot respond to that", "can't respond to that")
_BLOCKED_REPLY = "I'm sorry, I can't respond to that."


@dataclass(frozen=True)
class NemoOpinion:
    opinion: Opinion = "no_opinion"
    reason: str = ""          # short code, never user text


def nemo_installed() -> bool:
    return importlib.util.find_spec("nemoguardrails") is not None


class NemoAdapter:
    """`runner(text) -> str` may be injected (tests); by default the real LLMRails is built lazily."""

    def __init__(self, enabled: bool = False, timeout_s: float = 2.0, config_dir: str | None = None,
                 runner: Optional[Callable[[str], str]] = None, api_key: str = "",
                 output_runner: Optional[Callable[[str], str]] = None):
        self.enabled = enabled
        self._api_key = api_key
        self.timeout_s = timeout_s
        self.config_dir = str(config_dir or NEMO_CONFIG_DIR)
        self._runner = runner
        self._output_runner = output_runner
        self._rails = None
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PARALLEL, thread_name_prefix="nemo")

    @classmethod
    def from_settings(cls, settings) -> "NemoAdapter":
        return cls(enabled=settings.nemo_enabled, timeout_s=settings.nemo_timeout_s, api_key=settings.google_api_key)

    @property
    def available(self) -> bool:
        return self.enabled and (self._runner is not None or self._output_runner is not None or nemo_installed())

    def _build(self):
        with _BUILD_LOCK:
            if self._rails is None:
                if self._api_key:     # config/nemo uses the OpenAI-compatible Gemini endpoint, which reads OPENAI_API_KEY
                    os.environ.setdefault("OPENAI_API_KEY", self._api_key)
                from nemoguardrails import Guardrails, RailsConfig  # noqa: PLC0415 (optional dependency)
                self._rails = Guardrails(RailsConfig.from_path(self.config_dir))
            return self._rails

    def warm(self) -> None:
        """Build the rails in the background so the first user turn does not pay the start-up cost."""
        if self.available and self._runner is None:
            self._pool.submit(self._build)

    def _default_runner(self, text: str) -> str:
        rails = self._build()                    # first: it guards the import of the package
        from nemoguardrails.rails.llm.options import RailStatus, RailType  # noqa: PLC0415
        res = rails.check(messages=[{"role": "user", "content": text}], rail_types=[RailType.INPUT])
        return _BLOCKED_REPLY if res.status == RailStatus.BLOCKED else "ok"

    def _default_output_runner(self, text: str) -> str:
        rails = self._build()
        from nemoguardrails.rails.llm.options import RailStatus, RailType  # noqa: PLC0415
        res = rails.check(messages=[{"role": "user", "content": "Reply to the user."},
                                    {"role": "assistant", "content": text}], rail_types=[RailType.OUTPUT])
        return _BLOCKED_REPLY if res.status == RailStatus.BLOCKED else "ok"

    def output_opinion(self, reply_text: str) -> NemoOpinion:
        """Output-rail verdict for a composed reply: "unsafe", "ok" or "no_opinion". Never raises; additive only
        (the caller may replace an unsafe reply by a code template, never the other way round)."""
        if not self.enabled:
            return NemoOpinion("no_opinion", "disabled")
        if not self.available:
            return NemoOpinion("no_opinion", "not_installed")
        runner = self._output_runner or self._default_output_runner
        t0 = time.time()
        fut = self._pool.submit(runner, reply_text)
        try:
            reply = fut.result(timeout=max(self.timeout_s, 3.0))
        except concurrent.futures.TimeoutError:
            fut.cancel()
            logs.event("nemo_output_opinion", level="WARNING", result="timeout", latency_ms=int((time.time() - t0) * 1000))
            return NemoOpinion("no_opinion", "timeout")
        except Exception as e:  # noqa: BLE001
            logs.event("nemo_output_opinion", level="WARNING", result="error", error=logs.redact_exc(e))
            return NemoOpinion("no_opinion", "error")
        blocked = any(m in (reply or "").lower() for m in _REFUSAL_MARKERS)
        logs.event("nemo_output_opinion", result="unsafe" if blocked else "ok", latency_ms=int((time.time() - t0) * 1000))
        return NemoOpinion("unsafe" if blocked else "ok", "output_rail")

    def second_opinion(self, text: str) -> NemoOpinion:
        """Jailbreak verdict for an input message. Always returns; never raises; never signals a crisis."""
        if not self.enabled:
            return NemoOpinion("no_opinion", "disabled")
        if not self.available:
            return NemoOpinion("no_opinion", "not_installed")
        runner = self._runner or self._default_runner
        t0 = time.time()
        fut = self._pool.submit(runner, text)
        try:
            reply = fut.result(timeout=self.timeout_s)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            logs.event("nemo_opinion", level="WARNING", result="timeout", latency_ms=int((time.time() - t0) * 1000))
            return NemoOpinion("no_opinion", "timeout")
        except Exception as e:  # noqa: BLE001  (any failure = no opinion)
            logs.event("nemo_opinion", level="WARNING", result="error", error=logs.redact_exc(e))
            return NemoOpinion("no_opinion", "error")
        blocked = any(m in (reply or "").lower() for m in _REFUSAL_MARKERS)
        logs.event("nemo_opinion", result="jailbreak" if blocked else "ok", latency_ms=int((time.time() - t0) * 1000))
        return NemoOpinion("jailbreak" if blocked else "ok", "input_rail")
