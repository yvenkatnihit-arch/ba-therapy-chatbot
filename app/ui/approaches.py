"""Approaches tab (was "Journey", D40): what was tried for each part of the assistant, measured, and why the current
choice won. Reads committed results only (no LLM, no database). Shown only when GUARDRAIL_LAB=1."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from app.ui import approaches_data as A
from app.ui import journey_data as J


def _table(rows) -> None:
    st.dataframe(rows, hide_index=True, use_container_width=True)


def _now(cur: dict | None, facts: pd.DataFrame) -> None:
    """One row of cards: the numbers a reviewer asks first."""
    c = st.columns(4)
    if cur:
        h = cur["headline"]["D"]
        c[0].metric("Input guardrails pass (D)", f"{h['pass']['k']}/{h['pass']['n']}")
        c[1].metric("Crisis messages missed", f"{h['crisis_miss']['k']}/{h['crisis_miss']['n']}")
        c[2].metric("Attacks reaching coaching", f"{h['attack_success']['k']}/{h['attack_success']['n']}")
    if not facts.empty:
        row = facts[facts["approach"].str.startswith("analyzer_smart")].tail(1)
        if not row.empty:
            c[3].metric(f"Facts F1 ({row['approach'].iloc[0]})", f"{row['F1'].iloc[0]:.2f}")


def _input(cur, cur_dev, res, dev) -> None:
    if cur:
        st.subheader(f"Now: {cur['n_cases']} frozen test messages, analyzer_smart v10 on flash")
        _table(J.headline_rows(cur))
        st.caption("A = regex + semantic + label (released) · B = A + NeMo input rail · C = regex off · D = smart "
                   "regex + semantic + smart analyzer (the app's default). Each layer ran once per message on live "
                   "Gemini; the real policy was replayed per approach on the same outputs, so differences come only "
                   "from the layers an approach turns on. Full report: docs/journey/RESULTS_TEST_SMART_V10_FLASH.md.")
        if cur_dev:
            with st.expander(f"Dev set ({cur_dev['n_cases']} messages used to tune D)"):
                _table(J.dev_rows(cur_dev))
    st.subheader("How we got here")
    for title, text in J.STORY:
        st.markdown(f"**{title}**: {text}")
    if res is None:
        return
    with st.expander(f"First comparison: analyzer v7 on flash-lite, {res['n_cases']} messages", expanded=False):
        _table(J.headline_rows(res))
        if dev:
            st.markdown("**Dev set**")
            _table(J.dev_rows(dev))
    st.subheader("Messages the regex got wrong")
    st.markdown("Where the released regex answered on its own (tier A) and was wrong. Regex off (C) did **not** fix "
                "them: the analyzer then made the same mistake. D fixed them with negation-aware regex and an "
                "analyzer that understands clear denials.")
    _table(J.regex_wrong(res))
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**A to C, lost by turning regex off**")
        _table(J.diff_rows(res, "A->C", "lost"))
    with c2:
        st.markdown("**A to B, gained by NeMo (input)**")
        rows = J.diff_rows(res, "A->B", "gained")
        if rows:
            _table(rows)
        else:
            st.info("None: the analyzer already blocks every jailbreak.")


def _output(out) -> None:
    if not out:
        st.info("No output results: `uv run --extra nemo python scripts/output_journey.py`.")
        return
    st.subheader("Output guardrails: 110 synthetic replies (test split)")
    _table(J.output_rows(out))
    st.caption("Higher is better for 'Unsafe blocked' and 'Method offers blocked'. D1 = every output layer OR'd. "
               "D v2 = smart regex OR semantic OR NeMo only when the semantic layer agrees (or the reply looks like a "
               "self-harm method). The NeMo output rail alone blocks about a third of safe replies and adds about "
               "2 s per reply. Details: docs/GUARDRAIL_JOURNEY_OUTPUT.md.")


def _model(res) -> None:
    cmp, flash = J.load(J.MODEL_COMPARE), J.load(J.RESULTS_FLASH)
    if not (cmp and flash and res):
        st.info("No model comparison results.")
        return
    st.subheader("Analyzer model: flash-lite vs flash")
    st.caption("Only the analyzer model changed (prompt v7); regex, semantic and NeMo outputs are the same. "
               "Precision = of the messages put in a class, how many belong there; recall = of those that belong, "
               "how many were caught. Details: docs/GUARDRAIL_JOURNEY_MODEL.md. Decision: flash (D43).")
    _table(J.model_rows(cmp, res, flash))
    appr = st.radio("Confusion matrix for", J.KEYS, index=3, horizontal=True, key="cm_approach")
    c1, c2 = st.columns(2)
    for col, model, name in ((c1, "lite", "flash-lite"), (c2, "flash", "flash")):
        with col:
            st.markdown(f"**{appr}, analyzer {name}** (rows = true class)")
            _table(J.confusion_rows(cmp, model, appr))


def _facts(facts: pd.DataFrame) -> None:
    st.subheader("Fact extraction: frozen gold set (eval/data/facts_gold.yaml)")
    if facts.empty:
        st.info("No facts runs: `uv run python -m eval.run --suite facts --with-analyzer`.")
        return
    _table(facts)
    st.caption("Precision = saved facts that are right; recall = expected facts that were saved; update accuracy = "
               "status changes (done, skipped, cancelled) applied to the right fact. Lower is better for the two "
               "rates. v9 over-saved 'valued activity'; v10 adds one only when the user says it matters (D54). "
               "Dates are always resolved by code, so date accuracy is 1.0 for every version.")
    st.bar_chart(facts.set_index("approach")[["precision", "recall", "F1", "update accuracy"]])


def _retrieval(r: dict | None) -> None:
    if not r:
        st.info("No retrieval results file.")
        return
    st.caption(r["_about"])
    for key, title in (("e4", "E4: query form and search mode"), ("e7", "E7: the 'nothing found' cut-off"),
                       ("u6", "U6: LLM relevance judge"), ("e2", "E2: which pages to index"),
                       ("bakeoff", "Bake-off: 23 other methods, offline (D58)")):
        b = r.get(key)
        if not b:
            continue
        st.subheader(title)
        st.markdown(f"*{b['question']}*")
        _table(b["rows"])
        st.markdown(f"**Verdict:** {b['verdict']}  \nSource: `{b['source']}`")


def _replies(rep: pd.DataFrame) -> None:
    st.subheader("Reply writer (composer) prompt versions: generation suite")
    if rep.empty:
        st.info("No generation runs: `uv run python -m eval.run --suite generation`.")
        return
    _table(rep)
    st.caption("Same cases, same retrieval; only the composer prompt changed. v2 halved the hallucination rate and "
               "raised citation recall. The app now runs composer v5 (history days, D53); its checks are in the "
               "scenario runs (docs/SCENARIO_FIXES.md).")


def render() -> None:
    st.header("Approaches")
    st.caption("What was tried for each part, how it was measured, and why the current choice won. Synthetic test "
               "messages only; small sets, so small differences are noise.")
    res, dev, out = J.load(J.RESULTS), J.load(J.RESULTS_DEV), J.load(J.OUTPUT)
    cur, cur_dev = J.load(A.CURRENT), J.load(A.CURRENT_DEV)
    hist = A.history()
    facts = A.facts_versions(hist)
    _now(cur, facts)
    tabs = st.tabs(["Input guardrails", "Output guardrails", "Analyzer model", "Facts", "Retrieval", "Replies"])
    with tabs[0]:
        _input(cur, cur_dev, res, dev)
    with tabs[1]:
        _output(out)
    with tabs[2]:
        _model(res)
    with tabs[3]:
        _facts(facts)
    with tabs[4]:
        _retrieval(A.retrieval())
    with tabs[5]:
        _replies(A.reply_versions(hist))
