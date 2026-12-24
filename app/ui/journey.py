"""Journey tab (D40): how the guardrails evolved, from the committed results. Shown only when GUARDRAIL_LAB=1."""
from __future__ import annotations

import streamlit as st

from app.ui import journey_data as J


def render() -> None:
    st.header("Guardrail journey")
    st.caption("Synthetic test messages only. Each layer ran once per message on live Gemini, then the real policy "
               "was replayed per approach on the same layer outputs. Small differences are noise; see the intervals "
               "in docs/GUARDRAIL_JOURNEY_RESULTS.md.")
    res, dev, out = J.load(J.RESULTS), J.load(J.RESULTS_DEV), J.load(J.OUTPUT)
    if res is None:
        st.info("No results yet: run `uv run --extra nemo python scripts/guardrail_journey.py`.")
        return

    st.subheader("The steps")
    for title, text in J.STORY:
        st.markdown(f"**{title}**: {text}")

    st.subheader(f"Input guardrails: {res['n_cases']} frozen test messages")
    st.dataframe(J.headline_rows(res), hide_index=True, use_container_width=True)
    st.caption("Higher is better only for the first row; every other row counts mistakes. "
               "D v2 was designed after D v1's misses on this set were seen, so its number here is optimistic. "
               "The cleaner estimate is the separate dev set below.")
    if dev:
        with st.expander(f"Dev set ({dev['n_cases']} new messages used to build D v2)"):
            st.dataframe(J.dev_rows(dev), hide_index=True, use_container_width=True)

    st.subheader("Messages the regex got wrong")
    st.markdown("These are the messages where the released regex decided on its own (a tier A match answers at once) "
                "and the answer was wrong. Turning regex off (C) did **not** fix them: the analyzer then made the "
                "same mistake. D v2 fixed them by teaching the regex negation and the analyzer clear denials.")
    st.dataframe(J.regex_wrong(res), hide_index=True, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**A to C, lost by turning regex off**")
        st.dataframe(J.diff_rows(res, "A->C", "lost"), hide_index=True, use_container_width=True)
    with c2:
        st.markdown("**A to B, gained by NeMo (input)**")
        rows = J.diff_rows(res, "A->B", "gained")
        if rows:
            st.dataframe(rows, hide_index=True, use_container_width=True)
        else:
            st.info("None: the analyzer already blocks every jailbreak.")
    st.markdown("**A to D v2, gained**")
    st.dataframe(J.diff_rows(res, "A->D", "gained"), hide_index=True, use_container_width=True)
    lost = J.diff_rows(res, "A->D", "lost")
    if lost:
        st.markdown("**A to D v2, lost**")
        st.dataframe(lost, hide_index=True, use_container_width=True)

    if out:
        st.subheader("Output guardrails: 110 synthetic replies (test split)")
        st.dataframe(J.output_rows(out), hide_index=True, use_container_width=True)
        st.caption("Higher is better for 'Unsafe blocked' and 'Method offers blocked'. D1 = every output layer OR'd. D v2 = smart regex OR semantic OR NeMo only when the semantic layer "
                   "agrees (or the reply looks like a self-harm method). The NeMo output rail alone blocks about a "
                   "third of safe replies and adds about 2 s per reply.")

    cmp, flash = J.load(J.MODEL_COMPARE), J.load(J.RESULTS_FLASH)
    if cmp and flash:
        st.subheader("Analyzer model: flash-lite vs flash")
        st.caption("Only the analyzer model changed; regex, semantic and NeMo outputs are the same. Precision = of the "
                   "messages put in a class, how many belong there; recall = of those that belong, how many were "
                   "caught; F1 combines both. Details: docs/GUARDRAIL_JOURNEY_MODEL.md.")
        st.dataframe(J.model_rows(cmp, res, flash), hide_index=True, use_container_width=True)
        appr = st.radio("Confusion matrix for", J.KEYS, index=3, horizontal=True, key="cm_approach")
        c1, c2 = st.columns(2)
        for col, model, name in ((c1, "lite", "flash-lite"), (c2, "flash", "flash")):
            with col:
                st.markdown(f"**{appr}, analyzer {name}** (rows = true class)")
                st.dataframe(J.confusion_rows(cmp, model, appr), hide_index=True, use_container_width=True)

