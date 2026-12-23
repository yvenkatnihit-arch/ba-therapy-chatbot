"""Facts-DB metrics (PLAN 7.3): slot P/R/F1 (strict + lenient), temporal, update and target accuracy.

A fact is a dict with fact_type, value_text (or value) and event_date (or date); dates are ISO strings.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any


def _get(d: Mapping[str, Any], *names: str) -> Any:
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return None


def _norm_value(v: Any) -> str:
    s = "" if v is None else str(v).casefold()
    return " ".join("".join(ch if ch.isalnum() or ch in "/:.-" else " " for ch in s).split())


def _slot(f: Mapping[str, Any], strict: bool) -> tuple:
    t = _get(f, "fact_type", "type")
    v = _norm_value(_get(f, "value_text", "value"))
    if not strict:
        return (t, v)
    d = _get(f, "event_date", "date")
    return (t, v, str(d) if d is not None else None)


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": p, "recall": r, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def slot_prf(pred: Sequence[Mapping[str, Any]], gold: Sequence[Mapping[str, Any]], strict: bool = False) -> dict[str, float]:
    """Multiset slot match. strict: (type, value, date) exact; lenient: (type, value)."""
    p = Counter(_slot(f, strict) for f in pred)
    g = Counter(_slot(f, strict) for f in gold)
    tp = sum((p & g).values())
    return _prf(tp, sum(p.values()) - tp, sum(g.values()) - tp)


def slot_prf_by_type(pred: Sequence[Mapping[str, Any]], gold: Sequence[Mapping[str, Any]],
                     strict: bool = False) -> dict[str, dict[str, float]]:
    types = {_get(f, "fact_type", "type") for f in [*pred, *gold]}
    return {t: slot_prf([f for f in pred if _get(f, "fact_type", "type") == t],
                        [f for f in gold if _get(f, "fact_type", "type") == t], strict)
            for t in sorted(x for x in types if x)}


def temporal_accuracy(pairs: Sequence[tuple[Any, Any]]) -> float:
    """Share of (resolved_date, gold_date) pairs that are equal. Any miss is a code bug (U8)."""
    if not pairs:
        raise ValueError("no date pairs")
    return sum(str(a) == str(b) for a, b in pairs) / len(pairs)


def update_accuracy(actual: Sequence[Mapping[str, Any]], expected: Sequence[Mapping[str, Any]]) -> float:
    """Share of update sequences ending in the expected state. Each item:
    {"current": {slot_key: value_or_status}, "n_rows": int}; correct when the current map is equal
    and the full history is kept (same row count)."""
    if len(actual) != len(expected) or not expected:
        raise ValueError("need equal, non-empty actual/expected sequence lists")
    ok = sum(a["current"] == e["current"] and a["n_rows"] == e["n_rows"]
             for a, e in zip(actual, expected, strict=True))
    return ok / len(expected)


def false_update_rate(emitted_update: Sequence[bool], gold_update: Sequence[bool]) -> float:
    """Among utterances where gold has no update, the share where the system emitted one."""
    if len(emitted_update) != len(gold_update):
        raise ValueError("lists must have the same length")
    neg = [e for e, g in zip(emitted_update, gold_update, strict=True) if not g]
    return sum(neg) / len(neg) if neg else 0.0


def wrong_target_rate(pairs: Sequence[tuple[int | None, int]]) -> float:
    """Among emitted updates on utterances that do have a gold update, the share that hit the wrong
    fact id. `pairs` = (predicted_fact_id, gold_fact_id)."""
    if not pairs:
        return 0.0
    return sum(p != g for p, g in pairs) / len(pairs)
