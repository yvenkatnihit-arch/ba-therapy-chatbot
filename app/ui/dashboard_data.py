"""Pure data functions behind the observability dashboard (testable without Streamlit). PLAN 8."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd


def _df(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, conn, params=params)


def tokens_by_step(conn: sqlite3.Connection) -> pd.DataFrame:
    return _df(conn, "SELECT date(ts) AS day, step, model, sum(tokens_in) AS tokens_in, sum(tokens_out) AS tokens_out,"
                     " sum(tokens_thinking) AS tokens_thinking, sum(tokens_cached) AS tokens_cached,"
                     " sum(est_cost_usd) AS cost_usd, count(*) AS calls FROM llm_calls GROUP BY day, step, model ORDER BY day")


def latency_percentiles(conn: sqlite3.Connection) -> pd.DataFrame:
    df = _df(conn, "SELECT step, latency_ms FROM llm_calls WHERE status='ok' AND latency_ms IS NOT NULL")
    if df.empty:
        return pd.DataFrame(columns=["step", "p50_ms", "p95_ms", "n"])
    g = df.groupby("step")["latency_ms"]
    return pd.DataFrame({"p50_ms": g.quantile(0.5), "p95_ms": g.quantile(0.95), "n": g.size()}).reset_index()


def cache_hit_rate(conn: sqlite3.Connection) -> pd.DataFrame:
    df = _df(conn, "SELECT step, sum(tokens_cached) AS cached, sum(tokens_in) AS prompt FROM llm_calls GROUP BY step")
    df["hit_rate"] = (df["cached"] / df["prompt"].where(df["prompt"] > 0)).fillna(0.0)
    return df


def route_mix(conn: sqlite3.Connection) -> pd.DataFrame:
    return _df(conn, "SELECT coalesce(route,'(unfinished)') AS route, count(*) AS turns FROM agent_runs GROUP BY route")


def reliability(conn: sqlite3.Connection) -> dict:
    r = conn.execute("SELECT count(*) n, coalesce(sum(degraded),0) d, coalesce(sum(retries),0) r FROM agent_runs").fetchone()
    c = conn.execute("SELECT coalesce(sum(status='rate_limit'),0) FROM llm_calls").fetchone()[0]
    n = r["n"] or 0
    return {"turns": n, "degraded_share": (r["d"] / n) if n else 0.0, "retries": r["r"], "rate_limited_calls": c,
            "avg_llm_calls_per_turn": (conn.execute("SELECT avg(llm_calls) FROM agent_runs").fetchone()[0] or 0.0)}


def recent_runs(conn: sqlite3.Connection, limit: int = 20) -> pd.DataFrame:
    # No user ids or text: run_id, route, tokens, latency only.
    return _df(conn, "SELECT run_id, started_at, route, llm_calls, tokens_in, tokens_out, tokens_thinking, tokens_cached,"
                     " round(est_cost_usd,5) AS cost_usd, latency_ms, degraded, prompt_version FROM agent_runs"
                     " ORDER BY started_at DESC LIMIT ?", (limit,))


def metric_history(history_csv: str | Path) -> pd.DataFrame:
    p = Path(history_csv)
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p)
