"""agent_runs: one row per user turn, aggregated from its llm_calls (PLAN 8)."""
from __future__ import annotations

import sqlite3
import time

from .clock import Clock


def start_run(conn: sqlite3.Connection, run_id: str, user_id: int, session_id: int | None, clock: Clock) -> float:
    conn.execute("INSERT INTO agent_runs(run_id,user_id,session_id,started_at) VALUES(?,?,?,?)",
                 (run_id, user_id, session_id, clock.now().isoformat(timespec="seconds")))
    conn.commit()
    return time.time()


def finish_run(conn: sqlite3.Connection, run_id: str, t0: float, *, route: str | None, degraded: bool = False,
               error_type: str | None = None, embed_calls: int = 0, prompt_version: str | None = None) -> None:
    agg = conn.execute(
        "SELECT count(*) n, coalesce(sum(tokens_in),0) ti, coalesce(sum(tokens_out),0) tout,"
        " coalesce(sum(tokens_thinking),0) tt, coalesce(sum(tokens_cached),0) tc,"
        " coalesce(sum(est_cost_usd),0) c, coalesce(sum(retries),0) r FROM llm_calls WHERE run_id=?", (run_id,)).fetchone()
    conn.execute(
        "UPDATE agent_runs SET route=?, llm_calls=?, embed_calls=?, tokens_in=?, tokens_out=?, tokens_thinking=?,"
        " tokens_cached=?, est_cost_usd=?, latency_ms=?, retries=?, degraded=?, error_type=?, prompt_version=?"
        " WHERE run_id=?",
        (route, agg["n"], embed_calls, agg["ti"], agg["tout"], agg["tt"], agg["tc"], agg["c"],
         int((time.time() - t0) * 1000), agg["r"], int(degraded), error_type, prompt_version, run_id))
    conn.commit()
