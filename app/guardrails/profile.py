"""Guardrail profiles = the four approaches compared in the journey (D40).

A  regex + semantic + label (the released build)          B  A + NeMo input and output rails
C  regex OFF, semantic-first + NeMo                        D  best combination with targeted fixes

A profile only switches layers on or off; every layer is the same code. `None` (the default everywhere) means
"legacy": the settings decide (regex on, NeMo per GUARDRAILS_NEMO_ENABLED), i.e. exactly the released behaviour.
Turning regex off weakens crisis detection and the guarantee that a crisis reply works with Gemini down, so profiles
other than A are for the demo lab and the offline comparison; the real chat only uses them when GUARDRAIL_PROFILE is set.
"""
from __future__ import annotations

from dataclasses import dataclass, replace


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
                          summary="Every layer smarter: wide regex negation, analyzer v7 with info_suicide, two-signal "
                                  "crisis lock, semantic jailbreak layer; output: smart regex + semantic + NeMo backed by semantic."),
}


def get_profile(key: str | None) -> GuardrailProfile | None:
    """A profile by key (A, B, C, D), or None for 'legacy: let the settings decide'."""
    return PROFILES.get((key or "").strip().upper()) if key else None


def profile_from_settings(key: str | None, nemo_input: str = "") -> GuardrailProfile | None:
    """The chat's profile from the settings: GUARDRAIL_PROFILE, with GUARDRAIL_NEMO_INPUT (true|false) switching only
    the NeMo input rail (D44: in D it changed no route on either test set and doubles the LLM calls per message).
    The NeMo output rail is kept: in D it is the only layer that caught two self-harm method offers."""
    p = get_profile(key)
    flag = (nemo_input or "").strip().lower()
    if p is None or flag not in ("true", "false", "1", "0") or (flag in ("true", "1")) == p.nemo_input:
        return p
    on = flag in ("true", "1")
    note = (" NeMo input rail on." if on else
            " NeMo input rail off: in D it changed no result on either test set and halves the LLM calls (D44).")
    return replace(p, nemo_input=on, name=p.name + (" +NeMo input" if on else " (NeMo input off)"),
                   summary=p.summary + note)


def recommended() -> GuardrailProfile:
    """The shipped default (D44): D with the NeMo input rail off and the NeMo output rail on."""
    return profile_from_settings("D", "false")


def lab_profiles() -> dict[str, GuardrailProfile]:
    """The approaches the Guardrail Lab offers: A to C as measured, D as shipped (same results as measured D)."""
    return {"A": PROFILES["A"], "B": PROFILES["B"], "C": PROFILES["C"], "D": recommended()}


# the four layers the Lab can switch one by one (semantic layers stay as the approach defines them)
SWITCHES = {"regex_input": "regex (input)", "nemo_input": "NeMo input rail",
            "regex_output": "regex check (output)", "nemo_output": "NeMo output rail"}


def with_layers(base: GuardrailProfile, **switches: bool | None) -> GuardrailProfile:
    """The Guardrail Lab's "Customise layers": the approach with single layers switched, input and output separately.
    Returns `base` itself when nothing differs; otherwise key 'D*' and a name that lists every change."""
    unknown = set(switches) - set(SWITCHES)
    if unknown:
        raise ValueError(f"unknown layer switch: {sorted(unknown)}")
    changes = {k: v for k, v in switches.items() if v is not None and v != getattr(base, k)}
    if not changes:
        return base
    what = ", ".join(f"{SWITCHES[k]} {'on' if v else 'off'}" for k, v in changes.items())
    return replace(base, key=base.key + "*", name=f"{base.key} customised: {what}", **changes)
