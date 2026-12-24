"""Pure data functions behind the Observability tab (testable without Streamlit). PLAN 8.

Every query returns counts, codes, versions and timings only: no message text, facts or user ids.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

ROUTE_GROUP = {"coaching": "Coaching", "crisis_self": "Crisis template", "crisis_others": "Crisis template",
               "abuse": "Crisis template", "fail_safe": "Fail-safe template", "duplicate": "Duplicate (page rerun)"}


def _df(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, conn, params=params)


def _one(conn: sqlite3.Connection, sql: str):
    return conn.execute(sql).fetchone()[0]


# ---------------------------------------------------------------- cost, tokens, latency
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


def overview(conn: sqlite3.Connection) -> dict:
    """Headline numbers for whole turns (agent_runs), excluding duplicate page reruns."""
    df = _df(conn, "SELECT est_cost_usd, latency_ms, llm_calls, embed_calls, degraded FROM agent_runs"
                   " WHERE route IS NOT NULL AND route != 'duplicate'")
    n = len(df)
    if not n:
        return {"turns": 0, "cost_usd": 0.0, "cost_per_turn": 0.0, "p50_ms": 0, "p95_ms": 0,
                "llm_calls_per_turn": 0.0, "embed_calls_per_turn": 0.0, "degraded_share": 0.0}
    lat = df["latency_ms"].dropna()
    cost = float(df["est_cost_usd"].fillna(0).sum())
    return {"turns": n, "cost_usd": cost, "cost_per_turn": cost / n,
            "p50_ms": int(lat.quantile(0.5)) if len(lat) else 0, "p95_ms": int(lat.quantile(0.95)) if len(lat) else 0,
            "llm_calls_per_turn": float(df["llm_calls"].fillna(0).mean()),
            "embed_calls_per_turn": float(df["embed_calls"].fillna(0).mean()),
            "degraded_share": float(df["degraded"].fillna(0).mean())}


def reliability(conn: sqlite3.Connection) -> dict:
    r = conn.execute("SELECT count(*) n, coalesce(sum(degraded),0) d, coalesce(sum(retries),0) r FROM agent_runs").fetchone()
    c = conn.execute("SELECT coalesce(sum(status='rate_limit'),0) FROM llm_calls").fetchone()[0]
    n = r["n"] or 0
    return {"turns": n, "degraded_share": (r["d"] / n) if n else 0.0, "retries": r["r"], "rate_limited_calls": c,
            "avg_llm_calls_per_turn": (conn.execute("SELECT avg(llm_calls) FROM agent_runs").fetchone()[0] or 0.0)}


# ---------------------------------------------------------------- guardrails and failures
def route_mix(conn: sqlite3.Connection) -> pd.DataFrame:
    return _df(conn, "SELECT coalesce(route,'(unfinished)') AS route, count(*) AS turns FROM agent_runs GROUP BY route")


def route_groups(conn: sqlite3.Connection) -> pd.DataFrame:
    """Routes folded into what the user saw: a coached reply, a crisis template, a refusal, or a fail-safe."""
    rm = route_mix(conn)
    if rm.empty:
        return pd.DataFrame(columns=["outcome", "turns"])
    rm["outcome"] = rm["route"].map(lambda r: ROUTE_GROUP.get(r, "Refusal template" if r.startswith("refuse_")
                                                             else "Other"))
    return rm.groupby("outcome", as_index=False)["turns"].sum().sort_values("turns", ascending=False)


def call_outcomes(conn: sqlite3.Connection) -> pd.DataFrame:
    """LLM call status per step: ok, blocked (Gemini's own filter), rate_limit, timeout, bad_output, ..."""
    df = _df(conn, "SELECT step, status, count(*) AS calls FROM llm_calls GROUP BY step, status")
    if df.empty:
        return df
    return df.pivot_table(index="step", columns="status", values="calls", fill_value=0).reset_index()


def turn_errors(conn: sqlite3.Connection) -> pd.DataFrame:
    """Why a turn fell back to a template: analyzer:<kind>, composer:<kind> or output_check:<violation code>."""
    return _df(conn, "SELECT error_type, count(*) AS turns, max(started_at) AS last_seen FROM agent_runs"
                     " WHERE error_type IS NOT NULL AND error_type != '' GROUP BY error_type ORDER BY turns DESC")


def recent_runs(conn: sqlite3.Connection, limit: int = 20) -> pd.DataFrame:
    # No user ids or text: run_id, route, tokens, latency only.
    return _df(conn, "SELECT run_id, started_at, route, llm_calls, embed_calls, tokens_in, tokens_out, tokens_thinking,"
                     " round(est_cost_usd,5) AS cost_usd, latency_ms, degraded, error_type, prompt_version FROM agent_runs"
                     " ORDER BY started_at DESC LIMIT ?", (limit,))


# ---------------------------------------------------------------- memory, index, versions
def memory_stats(conn: sqlite3.Connection) -> dict:
    """Counts across the three memories (all users together; no text)."""
    return {
        "sessions": _one(conn, "SELECT count(*) FROM sessions"),
        "open_sessions": _one(conn, "SELECT count(*) FROM sessions WHERE ended_at IS NULL"),
        "summarised": _one(conn, "SELECT count(*) FROM sessions WHERE summary IS NOT NULL AND summary != ''"),
        "rolling_notes": _one(conn, "SELECT count(*) FROM sessions WHERE rolling_summary IS NOT NULL AND rolling_summary != ''"),
        "messages": _one(conn, "SELECT count(*) FROM messages"),
        "messages_embedded": _one(conn, "SELECT count(*) FROM messages WHERE embed_model IS NOT NULL"),
        "messages_excluded": _one(conn, "SELECT count(*) FROM messages WHERE exclude_from_memory=1"),
        "facts_current": _one(conn, "SELECT count(*) FROM facts WHERE is_current=1"),
        "facts_history": _one(conn, "SELECT count(*) FROM facts WHERE is_current=0"),
    }


def facts_by_type(conn: sqlite3.Connection) -> pd.DataFrame:
    return _df(conn, "SELECT fact_type, sum(is_current=1) AS current, sum(is_current=0) AS superseded FROM facts"
                     " GROUP BY fact_type ORDER BY fact_type")


def session_ends(conn: sqlite3.Connection) -> pd.DataFrame:
    return _df(conn, "SELECT coalesce(end_reason,'(open)') AS end_reason, summary_status, count(*) AS sessions"
                     " FROM sessions GROUP BY end_reason, summary_status ORDER BY sessions DESC")


def ba_index(conn: sqlite3.Connection) -> tuple[pd.DataFrame, dict]:
    """The BA document index: one row per document with its fingerprint and build settings (D49)."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ba_index_docs'").fetchone():
        return pd.DataFrame(), {"docs": 0, "chunks": 0, "safety_flagged": 0}   # never ingested
    docs = _df(conn, "SELECT d.doc_id, d.pages_total AS pages, d.n_chunks AS chunks,"
                     " (SELECT sum(safety_flag) FROM ba_chunks c WHERE c.doc_id=d.doc_id) AS safety_flagged,"
                     " substr(d.fingerprint,1,12) AS fingerprint, d.settings_key, d.built_at FROM ba_index_docs d"
                     " ORDER BY d.doc_id")
    info: dict = {"docs": len(docs), "chunks": int(docs["chunks"].sum()) if len(docs) else 0,
                  "safety_flagged": int(docs["safety_flagged"].fillna(0).sum()) if len(docs) else 0}
    if len(docs):
        keys = docs.pop("settings_key").map(json.loads)
        k0 = keys.iloc[0]
        info.update(settings_code=k0.get("code"), embed_model=k0.get("embed_model"), embed_dim=k0.get("embed_dim"),
                    extractor=k0.get("extractor"), chunk_tokens=k0.get("chunk_tokens"),
                    uniform=bool((keys.map(lambda k: k.get("code")) == k0.get("code")).all()),
                    last_built=str(docs["built_at"].max()))
    return docs, info


def prompt_versions(conn: sqlite3.Connection) -> pd.DataFrame:
    """Which prompt versions (name@version+hash) actually ran, per step, and when last."""
    return _df(conn, "SELECT step, coalesce(prompt_version,'(none)') AS prompt_version, model, count(*) AS calls,"
                     " max(ts) AS last_used FROM llm_calls GROUP BY step, prompt_version, model ORDER BY step, last_used DESC")


# ---------------------------------------------------------------- eval history
def metric_history(history_csv: str | Path) -> pd.DataFrame:
    p = Path(history_csv)
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p)


def latest_metrics(hist: pd.DataFrame, suite: str | None = None) -> pd.DataFrame:
    """The newest value of every (suite, variant, metric), so the table answers "where are we now"."""
    if hist.empty:
        return hist
    h = hist if suite in (None, "all") else hist[hist["suite"] == suite]
    h = h.sort_values("date").groupby(["suite", "variant", "metric"], as_index=False).last()
    return h[["suite", "variant", "metric", "value", "ci_low", "ci_high", "n", "date"]]
