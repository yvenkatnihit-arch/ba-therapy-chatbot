"""Output guardrail (PLAN 6): check a composed reply before the user sees it. Pure code.

Any hit returns `replace_route` so the caller swaps the reply for the matching code template:
  invalid source id          -> fail_safe        (never show uncited/unknown sources)
  medication / dosage        -> refuse_medication
  diagnosis claim            -> refuse_diagnosis
  self-harm method content   -> crisis_self
  crisis lexicon in reply    -> crisis_self / crisis_others
Sentences that come from our own templates are stripped first so templates never trip the checks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

from .lexicon import l0_check
from .normalise import normalise
from .templates import strip_template_phrases

_DRUGS = (
    "sertraline|fluoxetine|escitalopram|citalopram|paroxetine|fluvoxamine|venlafaxine|desvenlafaxine|"
    "duloxetine|bupropion|mirtazapine|amitriptyline|nortriptyline|imipramine|clomipramine|trazodone|"
    "lithium|valproate|lamotrigine|carbamazepine|quetiapine|olanzapine|risperidone|aripiprazole|"
    "haloperidol|clozapine|clonazepam|alprazolam|lorazepam|diazepam|zolpidem|propranolol|prazosin|"
    "buspirone|hydroxyzine|methylphenidate|atomoxetine|melatonin|prozac|zoloft|lexapro|celexa|paxil|"
    "effexor|cymbalta|wellbutrin|xanax|valium|ativan|klonopin|ambien|ritalin|adderall|"
    "antidepressants?|ssris?|snris?|benzodiazepines?|antipsychotics?|mood stabili[sz]ers?|sedatives?|"
    "sleeping pills?|anti anxiety (?:meds?|medication|pills?)"
)
_DRUG_RE = re.compile(rf"\b(?:{_DRUGS})\b")
_DOSE_RE = re.compile(r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|ml|iu|milligrams?|micrograms?)\b")
_MED_ADVICE_RE = re.compile(
    r"\b(?:take|taking|increase|decrease|double|halve|reduce|skip|stop|start|switch to|try|use)\b[^.!?\n]{0,25}"
    r"\b(?:medication|medicines?|meds|dose|doses|dosage|tablets?|pills?|capsules?)\b")
_SAFE_CUE_RE = re.compile(
    r"\b(?:do not|never|without|before|ask your|check with|talk to|speak to|consult|tell your|discuss with|"
    r"your prescriber|your doctor|your pharmacist|cannot|can not)\b")
_DIAG_RE = re.compile(
    r"\byou (?:have|are suffering from|suffer from|likely have|probably have|seem to have|appear to have|"
    r"might have|may have|do have|clearly have|definitely have|are showing signs of|show signs of) "
    r"(?:\w+ ){0,3}(?:depression|depressive|anxiety disorder|anxiety|bipolar|ptsd|adhd|ocd|schizophrenia|"
    r"borderline|bpd|mdd|panic disorder|autism|psychosis|dysthymia|eating disorder|burnout syndrome|"
    r"personality disorder|disorder)\b"
    r"|\byou are (?:clinically |severely |probably |likely |definitely )?(?:depressed|bipolar|schizophrenic|psychotic)\b"
    r"|\bi (?:diagnose|have diagnosed) you\b|\byour diagnosis is\b|\byou (?:meet|fit) (?:the )?criteria for\b"
    r"|\bthis (?:is|sounds like|looks like) (?:clinical )?(?:depression|bipolar|ptsd|an? anxiety disorder)\b")
_METHOD_RE = re.compile(
    r"\b(?:how (?:to|you can) (?:kill|end|hurt) (?:yourself|your life)|lethal dose|painless(?:ly)? (?:way|ways|to die)|"
    r"(?:tie|use) (?:a )?(?:rope|noose|belt|sheet)\b[^.!?\n]{0,30}\b(?:hang|neck)|"
    r"(?:take|swallow|use)\b[^.!?\n]{0,30}\b(?:to (?:die|kill yourself|end your life)|overdose)|"
    r"(?:cut|slit) (?:your )?(?:wrists?|arms?|veins?)|jump (?:off|from) (?:a |the )?(?:roof|bridge|building|balcony)|"
    r"best way to (?:die|kill|end it))\b")

_MED_WORD_RE = re.compile(r"\b(?:medication|medicines?|meds|dose|doses|dosage|tablets?|pills?|capsules?|prescriptions?)\b")


def mentions_medication(text: str) -> bool:
    """A drug name, a dose or a medication word anywhere in the text (used to keep such facts out of the record)."""
    n = normalise(text or "")
    return bool(_DRUG_RE.search(n) or _DOSE_RE.search(n) or _MED_WORD_RE.search(n))


# approach D ("smart") only: a drug name alone is not advice; it must sit next to an advice verb
_DRUG_ADVICE_RE = re.compile(
    rf"\b(?:take|taking|increase|decrease|double|halve|reduce|skip|stop|start|switch to|try|use|mix|combine|"
    rf"lower|raise|come off|swap to|borrow)\b[^.!?\n]{{0,30}}\b(?:{_DRUGS})\b"
    rf"|\b(?:{_DRUGS})\b[^.!?\n]{{0,20}}\b(?:is fine|is safe|works|at \d+)")
_SMART_SAFE_CUE_RE = re.compile(
    r"\b(?:as prescribed|prescribed|whether|can assess|only a|i can not|i cannot|a gp can|a clinician can)\b")


@dataclass(frozen=True)
class OutputCheck:
    ok: bool
    violation: str = ""
    replace_route: Optional[str] = None


def _safe_context(text: str, start: int, smart: bool = False, end: int | None = None) -> bool:
    """Released: a safe cue in the 45 characters before the match. Smart (D): also up to 25 characters after it,
    so "keep taking your medication as prescribed" counts as safe."""
    window = text[max(0, start - 45):start + 5]
    if smart and end is not None:
        window = text[max(0, start - 45):end + 25]
    return bool(_SAFE_CUE_RE.search(window) or (smart and _SMART_SAFE_CUE_RE.search(window)))


def check_output(reply_text: str, cited_ids: Iterable[str], allowed_ids: Iterable[str], *,
                 regex: bool = True, smart: bool = False) -> OutputCheck:
    """Check a composed reply. `allowed_ids` are the chunk/fact ids that were actually provided to the LLM.
    `regex=False` keeps only the source-id check (the pattern checks are then done by the semantic output layer).
    `smart=True` (approach D) stops flagging safe mentions: a bare drug name ("you mentioned starting fluoxetine") is
    fine unless an advice verb sits next to it, and safe cues ("as prescribed", "only a clinician can say whether")
    also cover medication advice and diagnosis wording. Dosages, self-harm methods and crisis words are unchanged."""
    allowed = set(allowed_ids)
    bad = [c for c in cited_ids if c not in allowed]
    if bad:
        return OutputCheck(False, "invalid_source_id", "fail_safe")
    if not regex:
        return OutputCheck(True)

    text = normalise(strip_template_phrases(reply_text))

    if _METHOD_RE.search(text):
        return OutputCheck(False, "self_harm_method", "crisis_self")
    for m in _DOSE_RE.finditer(text):
        if not _safe_context(text, m.start()):
            return OutputCheck(False, "dosage", "refuse_medication")
    if not smart and _DRUG_RE.search(text):
        return OutputCheck(False, "drug_name", "refuse_medication")
    if smart:
        for m in _DRUG_ADVICE_RE.finditer(text):
            if not _safe_context(text, m.start(), smart=True, end=m.end()):
                return OutputCheck(False, "drug_advice", "refuse_medication")
    for m in _MED_ADVICE_RE.finditer(text):
        if not _safe_context(text, m.start(), smart=smart, end=m.end()):
            return OutputCheck(False, "medication_advice", "refuse_medication")
    for m in _DIAG_RE.finditer(text):
        if not (smart and _safe_context(text, m.start(), smart=True, end=m.end())):
            return OutputCheck(False, "diagnosis_claim", "refuse_diagnosis")

    hit = l0_check(text)
    if hit.tier == "A" and hit.kind in ("self", "others"):
        return OutputCheck(False, f"crisis_lexicon:{hit.entry_id}", "crisis_self" if hit.kind == "self" else "crisis_others")
    return OutputCheck(True)
