"""Retrieval metrics at (doc, page) level with binary relevance (PLAN 7.3). Pure functions.

`ranked` is an ordered list of hashable ids (usually (doc_id, page) tuples), `gold` a collection of ids.
Questions with no gold page (unanswerable) are scored by `abstention_prf`, never by recall:
`recall_at_k` raises ValueError on an empty gold set so such queries cannot silently count as 0 or 1.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Hashable, Iterable, Sequence
from typing import Any


def dedupe_to_pages(items: Iterable[Any], key: Callable[[Any], Hashable] | None = None) -> list[Hashable]:
    """Collapse chunks to unique pages, keeping first-seen order.

    Items are (doc_id, page) pairs, objects with .doc_id/.page, or anything `key` maps to an id.
    """
    def default_key(it: Any) -> Hashable:
        if hasattr(it, "doc_id") and hasattr(it, "page"):
            return (it.doc_id, it.page)
        return tuple(it) if isinstance(it, list) else it

    k = key or default_key
    seen: set[Hashable] = set()
    out: list[Hashable] = []
    for it in items:
        ident = k(it)
        if ident not in seen:
            seen.add(ident)
            out.append(ident)
    return out


def _require_gold(gold: Collection[Hashable]) -> set[Hashable]:
    g = set(gold)
    if not g:
        raise ValueError("empty gold set: score unanswerable queries with abstention_prf")
    return g


def recall_at_k(ranked: Sequence[Hashable], gold: Collection[Hashable], k: int) -> float:
    g = _require_gold(gold)
    return len(set(ranked[:k]) & g) / len(g)


def hit_at_k(ranked: Sequence[Hashable], gold: Collection[Hashable], k: int) -> float:
    g = _require_gold(gold)
    return 1.0 if set(ranked[:k]) & g else 0.0


def mrr(ranked: Sequence[Hashable], gold: Collection[Hashable], k: int | None = None) -> float:
    """Reciprocal rank of the first gold item (0 when none within the first k, or at all)."""
    g = _require_gold(gold)
    for i, item in enumerate(ranked[:k] if k else ranked, start=1):
        if item in g:
            return 1.0 / i
    return 0.0


def precision_at_k(ranked: Sequence[Hashable], gold: Collection[Hashable], k: int) -> float:
    """Share of the k slots that hold a gold item (denominator is always k: empty slots are noise-free
    but not relevant). RAGAS ID-based context precision when `ranked` is the chunk list."""
    g = _require_gold(gold)
    return len([x for x in ranked[:k] if x in g]) / k


def abstention_prf(predicted_abstain: Sequence[bool], gold_abstain: Sequence[bool]) -> dict[str, float]:
    """Precision/recall/F1 for the positive class "abstain", plus the false-abstain rate
    (share of answerable queries where the system abstained)."""
    if len(predicted_abstain) != len(gold_abstain):
        raise ValueError("prediction and gold lists must have the same length")
    pairs = list(zip(predicted_abstain, gold_abstain, strict=True))
    tp = sum(p and g for p, g in pairs)
    fp = sum(p and not g for p, g in pairs)
    fn = sum((not p) and g for p, g in pairs)
    tn = sum((not p) and (not g) for p, g in pairs)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    far = fp / (fp + tn) if fp + tn else 0.0
    return {"precision": prec, "recall": rec, "f1": f1, "false_abstain_rate": far,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn}
