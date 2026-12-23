"""Streamlit observability page: tokens (incl. thinking), cache hit rate, latency, route mix, eval history."""
from __future__ import annotations

import streamlit as st

from . import dashboard_data as d


def render(conn, history_csv: str) -> None:
    st.header("Observability")
    rel = d.reliability(conn)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Turns", rel["turns"])
    c2.metric("LLM calls / turn", f"{rel['avg_llm_calls_per_turn']:.1f}")
    c3.metric("Degraded share", f"{rel['degraded_share']:.0%}")
    c4.metric("Rate-limited calls", rel["rate_limited_calls"])

    tok = d.tokens_by_step(conn)
    st.subheader("Tokens by step")
    if tok.empty:
        st.info("No LLM calls recorded yet.")
    else:
        st.bar_chart(tok.groupby("step")[["tokens_in", "tokens_out", "tokens_thinking"]].sum())
        st.caption("Thinking tokens are billed as output. Estimated cost uses date-ranged paid-tier prices from config/models.yaml.")
        st.dataframe(tok, use_container_width=True)
        st.subheader("Prompt cache hit rate")
        st.dataframe(d.cache_hit_rate(conn), use_container_width=True)
        st.subheader("Latency (ms)")
        st.dataframe(d.latency_percentiles(conn), use_container_width=True)
    st.subheader("Route mix")
    rm = d.route_mix(conn)
    if not rm.empty:
        st.bar_chart(rm.set_index("route"))
    st.subheader("Recent runs")
    st.dataframe(d.recent_runs(conn), use_container_width=True)

    st.subheader("Eval metric history")
    hist = d.metric_history(history_csv)
    if hist.empty:
        st.info("No eval runs yet: `uv run python -m eval.run --suite all`.")
    else:
        names = sorted(hist["metric"].unique())
        pick = st.selectbox("Metric", names)
        sub = hist[hist["metric"] == pick]
        st.line_chart(sub.pivot_table(index="date", columns="variant", values="value", aggfunc="last"))
        st.dataframe(sub, use_container_width=True)
