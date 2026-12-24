"""Fact-extraction suite (PLAN 7.3 "Facts DB", E-F / U7).

Runs two variants through the REAL write path (apply_fact_ops: date resolution, validation, history):
  regex_baseline  app/memory/baseline_extract.py (always)
  <name>          the analyzer-based extractor, when the lead passes `ctx.extra["extractor"]`
                  (callable(text, today, open_facts) -> list[FactOp]; `ctx.extra["extractor_name"]`, default "analyzer").
Metrics: slot P/R/F1 strict (type + value + date) and lenient (type + value), temporal accuracy, update accuracy,
false-update rate, wrong-target rate. "activity" groups planned_activity and completed_activity (status differs).
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import yaml

from app import db
from app.config import ROOT
from app.memory import slots
from app.memory.baseline_extract import extract as baseline_extract
from app.memory.facts import FactChange, apply_fact_ops, current_facts, get_fact, open_facts
from app.types import FactOp
from eval.core import EvalContext, Metric

SUITE = "facts"
GOLD_PATH = ROOT / "eval" / "data" / "facts_gold.yaml"
Extractor = Callable[[str, date, list], list[FactOp]]


def _group(t: str) -> str:
    return "activity" if t in {"planned_activity", "completed_activity"} else t


def _val(fact_type: str, value, numeric=None) -> str:
    if fact_type == "mood_rating":
        n = numeric if numeric is not None else float(value)
        return f"{float(n):g}"
    return slots.normalise_value(str(value), slots.kind_for(fact_type))


def _sig(fact_type: str, value, numeric=None) -> str:
    if fact_type == "mood_rating":
        return _val(fact_type, value, numeric)
    return slots.value_signature(str(value), slots.kind_for(fact_type))


def _d(x) -> str | None:
    return None if x is None else (x.isoformat() if hasattr(x, "isoformat") else str(x))


def load_gold(path: Path = GOLD_PATH) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _new_user(conn, tag: str) -> int:
    cur = conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)",
                       (f"eval_{tag}", "x", "2026-12-01"))
    conn.commit()
    return cur.lastrowid


def _apply(conn, uid: int, extractor: Extractor, text: str, today: date) -> tuple[list[FactOp], list[FactChange]]:
    ops = extractor(text, today, open_facts(conn, uid)) or []
    changes = apply_fact_ops(conn, uid, ops, today=today, reported_at=datetime.combine(today, datetime.min.time()).replace(hour=9))
    return ops, changes


def _f1(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def _multiset_tp(pred: list, gold: list) -> int:
    return sum((Counter(pred) & Counter(gold)).values())


def _state(conn, uid: int) -> set[tuple]:
    return {(_group(f.fact_type), _sig(f.fact_type, f.value_text, f.numeric_value), f.status, _d(f.event_date))
            for f in current_facts(conn, uid)}


def _gold_state(items: list[dict]) -> set[tuple]:
    out = set()
    for g in items:
        t = _group(g["type"])
        default = {"activity": "planned", "mood_rating": "active"}.get(t, "active")
        out.add((t, _sig(g["type"], g["value"]), g.get("status", default), _d(g.get("date"))))
    return out


def evaluate(extractor: Extractor, variant: str, gold: dict | None = None) -> list[Metric]:
    gold = gold or load_gold()
    conn = db.connect(":memory:")
    db.init_schema(conn)
    strict_tp = strict_fp = strict_fn = len_tp = len_fp = len_fn = 0
    date_ok = date_total = 0
    per_query: dict[str, float] = {}
    by_type: Counter = Counter()
    false_upd_turns = new_turns = 0

    for u in gold["utterances"]:
        uid = _new_user(conn, u["id"])
        today = date.fromisoformat(str(u["today"]))
        _, changes = _apply(conn, uid, extractor, u["text"], today)
        rows = [get_fact(conn, uid, c.fact_id) for c in changes if c.written]
        pred_len = [(_group(f.fact_type), _val(f.fact_type, f.value_text, f.numeric_value)) for f in rows]
        pred_strict = [(*k, _d(f.event_date)) for k, f in zip(pred_len, rows, strict=True)]
        gold_len = [(_group(g["type"]), _val(g["type"], g["value"])) for g in u["facts"]]
        gold_strict = [(*k, _d(g.get("date"))) for k, g in zip(gold_len, u["facts"], strict=True)]
        tp_l, tp_s = _multiset_tp(pred_len, gold_len), _multiset_tp(pred_strict, gold_strict)
        len_tp += tp_l; len_fp += len(pred_len) - tp_l; len_fn += len(gold_len) - tp_l  # noqa: E702
        strict_tp += tp_s; strict_fp += len(pred_strict) - tp_s; strict_fn += len(gold_strict) - tp_s  # noqa: E702
        _, _, f1 = _f1(tp_l, len(pred_len) - tp_l, len(gold_len) - tp_l)
        per_query[u["id"]] = f1 if (pred_len or gold_len) else 1.0
        for g in u["facts"]:
            by_type[g["type"]] += 1
        # temporal accuracy: for gold facts with a date that were matched on type+value, did the date match?
        remaining = list(zip(pred_len, rows, strict=True))
        for g, key in zip(u["facts"], gold_len, strict=True):
            hit = next((i for i, (k, _) in enumerate(remaining) if k == key), None)
            if g.get("date") and hit is not None:
                date_total += 1
                date_ok += _d(remaining[hit][1].event_date) == _d(g["date"])
            if hit is not None:
                remaining.pop(hit)
        new_turns += 1
        false_upd_turns += any(c.written and c.kind != "new" for c in changes)

    upd_ok = upd_total = wrong_target = upd_ops = rejected_ops = 0
    seq_ids: dict[str, float] = {}
    for seq in gold["sequences"]:
        # D56: one database per sequence, so fact ids (which the analyzer sees) start at 1 and one sequence's
        # writes never change another sequence's prompt (stable eval cache, no hidden coupling between cases)
        conn.close()
        conn = db.connect(":memory:")
        db.init_schema(conn)
        uid = _new_user(conn, seq["id"])
        for i, t in enumerate(seq["turns"]):
            today = date.fromisoformat(str(t["today"]))
            ops, changes = _apply(conn, uid, extractor, t["text"], today)
            rows_total = conn.execute("SELECT count(*) FROM facts WHERE user_id=?", (uid,)).fetchone()[0]
            state_ok = _state(conn, uid) == _gold_state(t["expect_current"]) and rows_total == t["expect_rows"]
            for c in changes:
                if c.op.op == "update_status":
                    upd_ops += 1
                    if c.slot_key:                                  # a real fact of this user was targeted
                        wrong_target += c.slot_key != slots.renormalise_key(t.get("target", ""))
                    rejected_ops += c.kind == "rejected"
            if t["kind"] == "update":
                upd_total += 1
                upd_ok += state_ok
                seq_ids[f"{seq['id']}#{i}"] = float(state_ok)
            else:
                new_turns += 1
                false_upd_turns += any(c.written and c.kind != "new" for c in changes)
                seq_ids[f"{seq['id']}#{i}"] = float(state_ok)
    conn.close()

    sp, sr, sf = _f1(strict_tp, strict_fp, strict_fn)
    lp, lr, lf = _f1(len_tp, len_fp, len_fn)
    n_gold = sum(len(u["facts"]) for u in gold["utterances"])
    note = f"{len(gold['utterances'])} utterances, {n_gold} gold facts, by type {dict(by_type)}"
    mk = lambda name, v, n=None, **kw: Metric(SUITE, name, v, n=n, variant=variant, **kw)  # noqa: E731
    return [
        mk("slot_precision_strict", sp, n_gold, note=note), mk("slot_recall_strict", sr, n_gold),
        mk("slot_f1_strict", sf, n_gold), mk("slot_precision_lenient", lp, n_gold),
        mk("slot_recall_lenient", lr, n_gold), mk("slot_f1_lenient", lf, n_gold, per_query=per_query),
        mk("temporal_accuracy", date_ok / date_total if date_total else 0.0, date_total,
           note="resolved date == gold, over gold-dated facts matched on type+value"),
        mk("update_accuracy", upd_ok / upd_total if upd_total else 0.0, upd_total, per_query=seq_ids,
           note="right row superseded, history kept (state + row count)"),
        mk("false_update_rate", false_upd_turns / new_turns if new_turns else 0.0, new_turns,
           note="turns that should only add facts but changed an existing one"),
        mk("wrong_target_rate", wrong_target / upd_ops if upd_ops else 0.0, upd_ops,
           note="update_status ops aimed at a real fact in a different slot than gold (n=0: no update ops emitted)"),
        mk("rejected_update_rate", rejected_ops / upd_ops if upd_ops else 0.0, upd_ops,
           note="update_status ops rejected by code (invented, foreign or not-open fact id): never written"),
    ]


def run(ctx: EvalContext) -> list[Metric]:
    metrics = evaluate(lambda t, d, o: baseline_extract(t, d, o), "regex_baseline")
    ext = ctx.extra.get("extractor")
    if ext is not None:
        metrics += evaluate(ext, ctx.extra.get("extractor_name", "analyzer"))
    return metrics


if __name__ == "__main__":
    for m in evaluate(lambda t, d, o: baseline_extract(t, d, o), "regex_baseline"):
        print(f"{m.name:26s} {m.value:6.3f}  n={m.n}")
