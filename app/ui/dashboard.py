"""Observability tab: turns, cost, latency, guardrail outcomes, LLM failures, the three memories, the BA index and
prompt versions, and eval history. Counts, codes and timings only: no message text, facts or user ids."""
from __future__ import annotations

import streamlit as st

from . import dashboard_data as d


def _table(df) -> None:
    st.dataframe(df, hide_index=True, use_container_width=True)


def _cost(conn) -> None:
    tok = d.tokens_by_step(conn)
    st.subheader("Tokens by step")
    if tok.empty:
        st.info("No LLM calls recorded yet.")
        return
    st.bar_chart(tok.groupby("step")[["tokens_in", "tokens_out", "tokens_thinking"]].sum())
    st.caption("Thinking tokens are billed as output. Estimated cost uses date-ranged paid-tier prices from "
               "config/models.yaml.")
    _table(tok)
    st.subheader("Latency per LLM call (ms)")
    _table(d.latency_percentiles(conn))
    st.subheader("Prompt cache hit rate")
    _table(d.cache_hit_rate(conn))
    st.caption("Near 0 is expected: no explicit cache, the static prompt prefix (~1.5k tokens) is below "
               "the 4,096-token minimum (D27). Only Gemini's implicit cache can hit.")


def _guardrails(conn) -> None:
    st.subheader("What the user got")
    g = d.route_groups(conn)
    if g.empty:
        st.info("No turns yet.")
    else:
        st.bar_chart(g.set_index("outcome"))
    st.subheader("Route mix")
    _table(d.route_mix(conn))
    st.subheader("LLM call outcomes per step")
    _table(d.call_outcomes(conn))
    st.caption("blocked = Gemini's own safety filter refused (the user gets the kind decline, D55); rate_limit and "
               "timeout are retried with backoff before a template is used.")
    st.subheader("Why a turn fell back to a template")
    err = d.turn_errors(conn)
    if err.empty:
        st.success("No degraded turns.")
    else:
        _table(err)


def _memory(conn) -> None:
    m = d.memory_stats(conn)
    st.subheader("Three memories")
    c = st.columns(3)
    c[0].metric("Chats (sessions)", m["sessions"], f"{m['open_sessions']} open", delta_color="off")
    c[1].metric("Messages", m["messages"], f"{m['messages_embedded']} searchable", delta_color="off")
    c[2].metric("Facts (current)", m["facts_current"], f"{m['facts_history']} superseded", delta_color="off")
    c = st.columns(3)
    c[0].metric("End-of-chat summaries", m["summarised"])
    c[1].metric("Rolling notes (long chats)", m["rolling_notes"])
    c[2].metric("Excluded from memory", m["messages_excluded"], help="crisis messages are kept out of chat-memory search")
    st.markdown("**Facts by type** (the user record keeps history: an update supersedes, never deletes)")
    _table(d.facts_by_type(conn))
    st.markdown("**How chats ended** (new session after 30 min, a date change, New chat, or switching chats)")
    _table(d.session_ends(conn))


def _index(conn) -> None:
    docs, info = d.ba_index(conn)
    st.subheader("BA document index")
    if docs.empty:
        st.info("No index records: `uv run python -m app.ingest.run --llm-safety`.")
    else:
        c = st.columns(4)
        c[0].metric("Documents", info["docs"])
        c[1].metric("Chunks", info["chunks"])
        c[2].metric("Safety-flagged (not retrievable)", info["safety_flagged"])
        c[3].metric("Settings code", info.get("settings_code") or "?")
        st.caption(f"Embeddings {info.get('embed_model')} ({info.get('embed_dim')} dims), extractor "
                   f"{info.get('extractor')}, {info.get('chunk_tokens')} tokens per chunk. "
                   f"{'All documents share one settings code.' if info.get('uniform') else 'Mixed settings: run the ingest to rebuild.'} "
                   f"Last built {info.get('last_built')}. Re-ingest only rebuilds documents whose fingerprint changed "
                   "(D49); `--check` verifies.")
        _table(docs)
    st.subheader("Prompt versions that ran")
    _table(d.prompt_versions(conn))
    st.caption("name@version+hash of the prompt file: a prompt edit without a version bump still shows a new hash.")


def _history(history_csv: str) -> None:
    hist = d.metric_history(history_csv)
    if hist.empty:
        st.info("No eval runs yet: `uv run python -m eval.run --suite all`.")
        return
    suites = ["all"] + sorted(hist["suite"].unique())
    suite = st.selectbox("Suite", suites, key="obs_suite")
    st.markdown("**Latest value of every metric**")
    _table(d.latest_metrics(hist, suite))
    sub = hist if suite == "all" else hist[hist["suite"] == suite]
    pick = st.selectbox("Metric over time", sorted(sub["metric"].unique()), key="obs_metric")
    one = sub[sub["metric"] == pick]
    st.line_chart(one.pivot_table(index="date", columns="variant", values="value", aggfunc="last"))
    _table(one)


def render(conn, history_csv: str) -> None:
    st.header("Observability")
    o = d.overview(conn)
    c = st.columns(5)
    c[0].metric("Turns", o["turns"])
    c[1].metric("LLM calls / turn", f"{o['llm_calls_per_turn']:.1f}")
    c[2].metric("Cost / turn", f"${o['cost_per_turn']:.4f}", f"${o['cost_usd']:.3f} total", delta_color="off")
    c[3].metric("Turn latency p50 / p95", f"{o['p50_ms'] / 1000:.1f} s / {o['p95_ms'] / 1000:.1f} s")
    c[4].metric("Degraded share", f"{o['degraded_share']:.0%}")
    tabs = st.tabs(["Cost and latency", "Guardrails", "Memory", "Index and versions", "Metric history", "Recent runs"])
    with tabs[0]:
        _cost(conn)
    with tabs[1]:
        _guardrails(conn)
    with tabs[2]:
        _memory(conn)
    with tabs[3]:
        _index(conn)
    with tabs[4]:
        _history(history_csv)
    with tabs[5]:
        _table(d.recent_runs(conn))
