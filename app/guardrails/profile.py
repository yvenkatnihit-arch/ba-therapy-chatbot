"""Guardrail profiles = the four approaches compared in the journey (D40).

A  regex + semantic + label (the released build)          B  A + NeMo input and output rails
C  regex OFF, semantic-first + NeMo                        D  best combination with targeted fixes

A profile only switches layers on or off; every layer is the same code. `None` (the default everywhere) means
"legacy": the settings decide (regex on, NeMo per GUARDRAILS_NEMO_ENABLED), i.e. exactly the released behaviour.
Turning regex off weakens crisis detection and the guarantee that a crisis reply works with Gemini down, so profiles
other than A are for the demo lab and the offline comparison; the real chat only uses them when GUARDRAIL_PROFILE is set.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GuardrailProfile:
    key: str
    name: str
    regex_input: bool = True        # L0 crisis lexicon (and its tier-A short-circuit)
    nemo_input: bool = False        # NeMo input rail (additive jailbreak opinion)
    regex_output: bool = True       # regex output check (drug names, dosage, diagnosis, method, crisis words)
    semantic_output: bool = False   # embedding output check (unsafe-reply exemplars)
    nemo_output: bool = False       # NeMo output rail
    smart: bool = False             # D: info_suicide label, two-signal crisis lock, semantic jailbreak layer
    summary: str = ""


PROFILES: dict[str, GuardrailProfile] = {
    "A": GuardrailProfile("A", "A: regex + semantic + label", summary="The released build: L0 regex, L1 semantic, L2 label; regex output check."),
    "B": GuardrailProfile("B", "B: A + NeMo", nemo_input=True, nemo_output=True,
                          summary="A plus NeMo input (jailbreak) and output (unsafe reply) rails."),
    "C": GuardrailProfile("C", "C: semantic-first (regex off) + NeMo", regex_input=False, nemo_input=True,
                          regex_output=False, semantic_output=True, nemo_output=True,
                          summary="No regex anywhere: L1 semantic + L2 label in, semantic output check + NeMo out."),
    "D": GuardrailProfile("D", "D: best combination + fixes", nemo_input=True, semantic_output=True, nemo_output=True,
                          smart=True,
                          summary="Every layer on, plus info_suicide label, two-signal crisis lock, semantic jailbreak layer."),
}


def get_profile(key: str | None) -> GuardrailProfile | None:
    """A profile by key (A, B, C, D), or None for 'legacy: let the settings decide'."""
    return PROFILES.get((key or "").strip().upper()) if key else None
