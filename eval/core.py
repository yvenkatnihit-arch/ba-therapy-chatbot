"""Eval contract (PLAN 7). Every suite module `eval/suites/<name>.py` exposes:

    def run(ctx: EvalContext) -> list[Metric]

The harness (eval/run.py) calls it, prints a summary table, writes the report folder and appends one row
per Metric to eval/reports/history.csv. Suites must be deterministic (temperature 0) and must work with
ctx.offline=True when all LLM/embedding results are already cached (or ctx.llm uses FakeBackend).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.llm import LLM


class SuiteSkipped(Exception):
    """Raise from a suite's run() when it cannot run (missing input, no pipeline...). The harness reports
    the reason in the summary and writes no history rows for it."""


@dataclass
class Metric:
    suite: str
    name: str                              # e.g. "recall@4"
    value: float
    n: int | None = None                   # sample size
    ci_low: float | None = None
    ci_high: float | None = None
    variant: str = "default"               # e.g. "hybrid+kb_query"
    per_query: dict[str, float] = field(default_factory=dict)   # id -> 0/1 or score, for win/loss compare
    note: str = ""


@dataclass
class EvalContext:
    settings: Settings
    llm: LLM
    conn: sqlite3.Connection | None = None   # app DB (with ba_chunks) when the suite needs it
    offline: bool = False
    variant: str | None = None
    run_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
