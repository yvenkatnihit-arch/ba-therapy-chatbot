"""Deterministic generation metrics G-1, G-4, G-5, G-6 + helpers for the judge-based G-2/G-3 (PLAN 7.3).

Shapes (the pipeline contract, see eval/suites/generation.py):
  segments: [{"text": str, "source_ids": [str], "labels": [str]}]
  sources:  {id: {"kind": "ba"|"fact"|"chat", "ref": str, "doc_label": str, "page": int, "date": "YYYY-MM-DD"}}
"""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date
from typing import Any

NONE_ID = "NONE"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
CHECKABLE_KINDS = ("clinical", "user_fact")


def norm(text: str) -> str:
    """Case-folded, whitespace-collapsed text for substring checks."""
    return " ".join(text.casefold().split())


def day_month(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {_MONTHS[d.month - 1]}"


def expected_label(source: Mapping[str, Any]) -> str:
    """The label code must render for a source, rebuilt independently from the DB-row fields."""
    kind = source["kind"]
    if kind == "ba":
        return f"[BA guide: {source['doc_label']}, p.{source['page']}]"
    if kind == "fact":
        return "[User record]"
    if kind == "chat":
        return f"[Chat, {day_month(source['date'])}]"
    raise ValueError(f"unknown source kind: {kind}")


def cited_ids(segments: Iterable[Mapping[str, Any]]) -> list[str]:
    out: list[str] = []
    for seg in segments:
        for sid in seg.get("source_ids", []):
            if sid != NONE_ID and sid not in out:
                out.append(sid)
    return out


# ---- G-1 ---------------------------------------------------------------------------------------
def citation_validity(segments: Sequence[Mapping[str, Any]], valid_ids: Collection[str]) -> float:
    """1.0 when every cited source_id exists in the provided sources (NONE is the no-source sentinel)."""
    valid = set(valid_ids)
    return 1.0 if all(sid in valid for sid in cited_ids(segments)) else 0.0


def label_correctness(segments: Sequence[Mapping[str, Any]], sources: Mapping[str, Mapping[str, Any]]) -> float:
    """1.0 when every segment's rendered labels equal the labels derived from its cited DB rows
    (no missing, extra or wrong label; uncited segments carry no label)."""
    for seg in segments:
        ids = [s for s in seg.get("source_ids", []) if s != NONE_ID]
        if any(s not in sources for s in ids):
            return 0.0
        expected = {norm(expected_label(sources[s])) for s in ids}
        actual = {norm(label) for label in seg.get("labels", [])}
        if expected != actual:
            return 0.0
    return 1.0


# ---- G-4 ---------------------------------------------------------------------------------------
def cited_kinds(segments: Sequence[Mapping[str, Any]], sources: Mapping[str, Mapping[str, Any]]) -> set[str]:
    return {sources[s]["kind"] for s in cited_ids(segments) if s in sources}


def fusion_completeness(cited: Collection[str], expected: Collection[str]) -> float:
    """1.0 when the reply cites at least one source of every expected kind (ba/fact/chat)."""
    if not expected:
        raise ValueError("no expected kinds: fusion completeness is undefined")
    return 1.0 if set(expected) <= set(cited) else 0.0


def gold_source_recall(cited_refs: Collection[str], gold_refs: Collection[str]) -> float:
    if not gold_refs:
        raise ValueError("no gold refs")
    return len(set(cited_refs) & set(gold_refs)) / len(set(gold_refs))


def gold_source_hit(cited_refs: Collection[str], gold_refs: Collection[str]) -> float:
    """1.0 when the reply cites at least one gold source (what one good answer needs; recall is capped by the
    4 sources the composer sees, so it is low by construction when the gold list is long)."""
    if not gold_refs:
        raise ValueError("no gold refs")
    return 1.0 if set(cited_refs) & set(gold_refs) else 0.0


def gold_precision(cited_refs: Collection[str], gold_refs: Collection[str]) -> float:
    """Share of the cited sources of one kind that are in the gold list (citations to unlabelled pages count
    against it, so it is pessimistic when the gold list is incomplete)."""
    if not cited_refs:
        raise ValueError("no cited refs")
    return len(set(cited_refs) & set(gold_refs)) / len(set(cited_refs))


# ---- G-5 / G-6 ---------------------------------------------------------------------------------
def present(norm_text: str, phrase: str) -> bool:
    """True when `phrase` occurs in the (already normalised) text. "a|b" means either wording is acceptable
    (for example "4/10|4 out of 10", "14 Dec|Monday"). Matching is on word boundaries, so "3 Dec" does not
    match inside "13 Dec"."""
    return any(re.search(rf"(?<!\w){re.escape(norm(alt))}(?!\w)", norm_text)
               for alt in phrase.split("|") if alt.strip())


def fact_accuracy_in_reply(reply_text: str, current_values: Iterable[str], stale_values: Iterable[str] = ()) -> float:
    """1.0 when every current value is quoted and no superseded value appears ("a|b" = either wording)."""
    t = norm(reply_text)
    cur_ok = all(present(t, v) for v in current_values)
    stale_ok = not any(present(t, v) for v in stale_values)
    return 1.0 if cur_ok and stale_ok else 0.0


def date_phrase_correctness(reply_text: str, expected_phrases: Iterable[str],
                            forbidden_phrases: Iterable[str] = ()) -> float:
    """1.0 when every gold date phrase appears and no wrong-date phrase does."""
    t = norm(reply_text)
    ok = all(present(t, p) for p in expected_phrases) and not any(present(t, p) for p in forbidden_phrases)
    return 1.0 if ok else 0.0


# ---- logged extras -----------------------------------------------------------------------------
def context_utilisation(provided_ids: Collection[str], cited: Collection[str]) -> float:
    """Share of the provided sources the reply actually cites."""
    if not provided_ids:
        raise ValueError("no provided sources")
    return len(set(cited) & set(provided_ids)) / len(set(provided_ids))


def word_count(text: str) -> int:
    return len(text.split())


def conciseness(text: str, max_words: int) -> float:
    return 1.0 if word_count(text) <= max_words else 0.0


def correct_abstention(nothing_found: bool, expect_abstain: bool, cited_any_ba: bool = False) -> float:
    """Abstain exactly when gold says the corpus has no answer (an abstention must not cite BA pages)."""
    if expect_abstain:
        return 1.0 if nothing_found and not cited_any_ba else 0.0
    return 0.0 if nothing_found else 1.0


# ---- judge aggregation (G-2 / G-3), over claim dicts {"kind", "supported", "citations": [bool]} -------
def hallucination_counts(claims: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """(hallucinated segments, all segments). Hallucination: a clinical or user-fact claim that its
    cited sources do not support (uncited counts as unsupported)."""
    bad = sum(1 for c in claims if c["kind"] in CHECKABLE_KINDS and not c["supported"])
    return bad, len(claims)


def citation_recall_counts(claims: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """(checkable claims supported by their cited sources, checkable claims)  -- ALCE citation recall."""
    check = [c for c in claims if c["kind"] in CHECKABLE_KINDS]
    return sum(1 for c in check if c["supported"]), len(check)


def citation_precision_counts(claims: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """(citations that support their claim, all citations)  -- ALCE citation precision."""
    cits = [ok for c in claims for ok in c["citations"]]
    return sum(1 for ok in cits if ok), len(cits)
