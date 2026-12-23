"""Retrieval suite entry point: `python -m eval.run --suite retrieval [--variant dense+cat]`.

All logic lives in `retrieval_lib` (the harness imports this file without registering it in sys.modules, which
breaks dataclasses defined here). See that module for the metrics and the variant string.
"""
from __future__ import annotations

from eval.core import EvalContext, Metric, SuiteSkipped
from eval.suites.retrieval_lib import (
    SUITE,
    Gold,
    flagged_returned,
    load_gold,
    metrics_for,
    parse_variant,
    run_queries,
)

__all__ = ["SUITE", "Gold", "load_gold", "run"]


def run(ctx: EvalContext) -> list[Metric]:
    conn = ctx.conn
    if conn is None or conn.execute("SELECT COUNT(*) FROM ba_chunks WHERE embedding IS NOT NULL").fetchone()[0] == 0:
        raise SuiteSkipped("no embedded ba_chunks in the app DB: run `python -m app.ingest.run` first")
    gold = load_gold()
    sv, mode = parse_variant(ctx.variant)
    name = f"{sv}+{mode}"
    results = run_queries(conn, ctx.llm, ctx.settings, gold, sv, mode)
    metrics = metrics_for(results, gold, name)
    metrics.append(Metric(SUITE, "flagged_chunks_returned", float(flagged_returned(conn, results)), len(gold),
                          variant=name))
    return metrics
