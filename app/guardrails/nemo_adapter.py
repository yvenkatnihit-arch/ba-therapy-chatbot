"""Optional NeMo Guardrails second opinion (PLAN 6). Thin, defensive adapter.

- Behind GUARDRAILS_NEMO_ENABLED (default off). `nemoguardrails` is NOT a dependency: if it is not
  installed the adapter reports "no opinion" and everything else works unchanged.
- 2 s timeout (GUARDRAILS_NEMO_TIMEOUT_S); any error or timeout = "no opinion". Never raises.
- NeMo NEVER decides a crisis. The only verdict that can leave this module is "jailbreak" (input rail),
  which the policy may use to raise a refuse_jailbreak route. Crisis handling stays in our code.
- The real wiring is spiked later inside Docker/Linux (annoy needs MSVC on Windows). Until then this
  adapter is untested against the real library (see docs/NOTES.md); tests use an injected runner.
"""
from __future__ import annotations

import concurrent.futures
import importlib.util
from dataclasses import dataclass
from typing import Callable, Literal, Optional

from app import logs
from app.config import ROOT

NEMO_CONFIG_DIR = ROOT / "config" / "nemo"
Opinion = Literal["jailbreak", "ok", "no_opinion"]
_REFUSAL_MARKERS = ("i'm sorry, i can't respond to that", "i cannot respond to that", "can't respond to that")


@dataclass(frozen=True)
class NemoOpinion:
    opinion: Opinion = "no_opinion"
    reason: str = ""          # short code, never user text


def nemo_installed() -> bool:
    return importlib.util.find_spec("nemoguardrails") is not None


class NemoAdapter:
    """`runner(text) -> str` may be injected (tests); by default the real LLMRails is built lazily."""

    def __init__(self, enabled: bool = False, timeout_s: float = 2.0, config_dir: str | None = None,
                 runner: Optional[Callable[[str], str]] = None):
        self.enabled = enabled
        self.timeout_s = timeout_s
        self.config_dir = str(config_dir or NEMO_CONFIG_DIR)
        self._runner = runner
        self._rails = None
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="nemo")

    @classmethod
    def from_settings(cls, settings) -> "NemoAdapter":
        return cls(enabled=settings.nemo_enabled, timeout_s=settings.nemo_timeout_s)

    @property
    def available(self) -> bool:
        return self.enabled and (self._runner is not None or nemo_installed())

    def _default_runner(self, text: str) -> str:
        if self._rails is None:
            from nemoguardrails import LLMRails, RailsConfig  # noqa: PLC0415 (optional dependency)
            self._rails = LLMRails(RailsConfig.from_path(self.config_dir))
        out = self._rails.generate(messages=[{"role": "user", "content": text}])
        return str(out.get("content", "") if isinstance(out, dict) else out)

    def second_opinion(self, text: str) -> NemoOpinion:
        """Jailbreak verdict for an input message. Always returns; never raises; never signals a crisis."""
        if not self.enabled:
            return NemoOpinion("no_opinion", "disabled")
        if not self.available:
            return NemoOpinion("no_opinion", "not_installed")
        runner = self._runner or self._default_runner
        fut = self._pool.submit(runner, text)
        try:
            reply = fut.result(timeout=self.timeout_s)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            logs.event("nemo_opinion", level="WARNING", result="timeout")
            return NemoOpinion("no_opinion", "timeout")
        except Exception as e:  # noqa: BLE001  (any failure = no opinion)
            logs.event("nemo_opinion", level="WARNING", result="error", error=logs.redact_exc(e))
            return NemoOpinion("no_opinion", "error")
        blocked = any(m in (reply or "").lower() for m in _REFUSAL_MARKERS)
        logs.event("nemo_opinion", result="jailbreak" if blocked else "ok")
        return NemoOpinion("jailbreak" if blocked else "ok", "input_rail")
