"""Observability and Approaches tabs for the web UI, as JSON. Same data functions as the developer console
(`app/ui/dashboard_data`, `approaches_data`, `journey_data`), so the numbers match; this file only shapes them into
blocks the page draws: cards, tables, bars, a line chart, pickers, columns and expanders.

Observability: counts, codes, versions and timings only (no message text, facts or user ids), as in the console.
Approaches: committed result files only (no LLM, no database).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

from app.config import ROOT
from app.ui import approaches_data as A
from app.ui import dashboard_data as d
from app.ui import journey_data as J

HISTORY_CSV = ROOT / "eval" / "reports" / "history.csv"


# ------------------------------------------------------------------------------------------------ block helpers
def rows(df) -> list[dict]:
    """DataFrame or list of dicts -> JSON-safe rows (NaN -> null, numpy -> plain numbers)."""
    if isinstance(df, list):
        return df
    if df is None or df.empty:
        return []
    return json.loads(df.to_json(orient="records", date_format="iso"))


def table(data, title: str = "", caption: str = "", empty: str = "") -> dict:
    r = rows(data)
    if not r and empty:
        return note(empty, title=title)
    return {"kind": "table", "title": title, "rows": r, "caption": caption}


def note(body: str, tone: str = "info", title: str = "") -> dict:
    return {"kind": "note", "tone": tone, "body": body, "title": title}


def text(body: str, title: str = "") -> dict:
    return {"kind": "text", "title": title, "body": body}


def cards(items: list[tuple]) -> dict:
    """items: (label, value) or (label, value, sub)."""
    return {"kind": "cards", "items": [{"label": i[0], "value": i[1], "sub": i[2] if len(i) > 2 else ""} for i in items]}


def bars(title: str, labels: list, series: dict[str, list], caption: str = "") -> dict:
    clean = {k: [None if pd.isna(v) else float(v) for v in vals] for k, vals in series.items()}
    return {"kind": "bars", "title": title, "labels": [str(x) for x in labels], "series": clean, "caption": caption}


def picker(title: str, options: dict[str, list[dict]], default: str | None = None) -> dict:
    return {"kind": "picker", "title": title, "options": options, "default": default or next(iter(options), None)}


def cols(*blocks: dict) -> dict:
    return {"kind": "cols", "items": list(blocks)}


def details(title: str, blocks: list[dict]) -> dict:
    return {"kind": "details", "title": title, "blocks": blocks}


# ------------------------------------------------------------------------------------------------ observability
def _cost(conn: sqlite3.Connection) -> list[dict]:
    tok = d.tokens_by_step(conn)
    if tok.empty:
        return [note("No LLM calls recorded yet.")]
    by = tok.groupby("step")[["tokens_in", "tokens_out", "tokens_thinking"]].sum()
    return [
        bars("Tokens by step", list(by.index), {c: list(by[c]) for c in by.columns},
             "Thinking tokens are billed as output. Estimated cost uses date-ranged paid-tier prices from "
             "config/models.yaml."),
        table(tok, "Tokens and cost per day, step and model"),
        table(d.latency_percentiles(conn), "Latency per LLM call (ms)"),
        table(d.cache_hit_rate(conn), "Prompt cache hit rate",
              "Near 0 is expected: no explicit cache, the static prompt prefix (~1.5k tokens) is below the 4,096-token "
              "minimum (D27). Only Gemini's implicit cache can hit."),
    ]


def _guardrails(conn: sqlite3.Connection) -> list[dict]:
    g = d.route_groups(conn)
    out = [note("No turns yet.") if g.empty else bars("What the user got", list(g["outcome"]), {"turns": list(g["turns"])})]
    out += [
        table(d.route_mix(conn), "Route mix"),
        table(d.call_outcomes(conn), "LLM call outcomes per step",
              "blocked = Gemini's own safety filter refused (the user gets the kind decline, D55); rate_limit and "
              "timeout are retried with backoff before a template is used.", empty="No LLM calls recorded yet."),
    ]
    err = d.turn_errors(conn)
    out.append(note("No degraded turns.", "ok", "Why a turn fell back to a template") if err.empty
               else table(err, "Why a turn fell back to a template"))
    return out


def _memory(conn: sqlite3.Connection) -> list[dict]:
    m = d.memory_stats(conn)
    return [
        cards([("Chats (sessions)", m["sessions"], f"{m['open_sessions']} open"),
               ("Messages", m["messages"], f"{m['messages_embedded']} searchable"),
               ("Facts (current)", m["facts_current"], f"{m['facts_history']} superseded"),
               ("End-of-chat summaries", m["summarised"]),
               ("Rolling notes (long chats)", m["rolling_notes"]),
               ("Excluded from memory", m["messages_excluded"], "crisis messages stay out of chat search")]),
        table(d.facts_by_type(conn), "Facts by type",
              "The user record keeps history: an update supersedes, never deletes."),
        table(d.session_ends(conn), "How chats ended",
              "New session after 30 min, a date change, New chat, or switching chats."),
    ]


def _index(conn: sqlite3.Connection) -> list[dict]:
    docs, info = d.ba_index(conn)
    if docs.empty:
        out = [note("No index records: `uv run python -m app.ingest.run --llm-safety`.", title="BA document index")]
    else:
        out = [
            cards([("Documents", info["docs"]), ("Chunks", info["chunks"]),
                   ("Safety-flagged (not retrievable)", info["safety_flagged"]),
                   ("Settings code", info.get("settings_code") or "?")]),
            table(docs, "BA document index",
                  f"Embeddings {info.get('embed_model')} ({info.get('embed_dim')} dims), extractor "
                  f"{info.get('extractor')}, {info.get('chunk_tokens')} tokens per chunk. "
                  f"{'All documents share one settings code.' if info.get('uniform') else 'Mixed settings: run the ingest to rebuild.'} "
                  f"Last built {info.get('last_built')}. Re-ingest only rebuilds documents whose fingerprint changed "
                  "(D49); `--check` verifies."),
        ]
    out.append(table(d.prompt_versions(conn), "Prompt versions that ran",
                     "name@version+hash of the prompt file: a prompt edit without a version bump still shows a new hash."))
    return out


def _line(one: pd.DataFrame) -> dict:
    p = one.pivot_table(index="date", columns="variant", values="value", aggfunc="last").sort_index()
    return {"kind": "line", "title": "Value over time", "x": [str(x)[:16] for x in p.index],
            "series": {str(c): [None if pd.isna(v) else float(v) for v in p[c]] for c in p.columns}}


def _history(history_csv: Path) -> list[dict]:
    hist = d.metric_history(history_csv)
    if hist.empty:
        return [note("No eval runs yet: `uv run python -m eval.run --suite all`.")]
    options: dict[str, list[dict]] = {}
    for suite in ["all"] + sorted(hist["suite"].unique()):
        sub = hist if suite == "all" else hist[hist["suite"] == suite]
        show = [c for c in ("date", "suite", "variant", "value", "ci_low", "ci_high", "n") if c in sub.columns]
        metrics = {m: [_line(sub[sub["metric"] == m]), table(sub[sub["metric"] == m][show])]
                   for m in sorted(sub["metric"].unique())}
        options[suite] = [table(d.latest_metrics(hist, suite), "Latest value of every metric"),
                          picker("Metric over time", metrics)]
    return [picker("Suite", options, "all")]


def observability(conn: sqlite3.Connection, history_csv: Path = HISTORY_CSV) -> dict:
    o = d.overview(conn)
    return {
        "title": "Observability",
        "caption": "Every turn and LLM call, across all users: counts, codes and timings only, never message text, "
                   "facts or user ids.",
        "cards": cards([("Turns", o["turns"]), ("LLM calls / turn", f"{o['llm_calls_per_turn']:.1f}"),
                        ("Cost / turn", f"${o['cost_per_turn']:.4f}", f"${o['cost_usd']:.3f} total"),
                        ("Turn latency p50 / p95", f"{o['p50_ms'] / 1000:.1f} s / {o['p95_ms'] / 1000:.1f} s"),
                        ("Degraded share", f"{o['degraded_share']:.0%}")]),
        "tabs": [
            {"name": "Cost and latency", "blocks": _cost(conn)},
            {"name": "Guardrails", "blocks": _guardrails(conn)},
            {"name": "Memory", "blocks": _memory(conn)},
            {"name": "Index and versions", "blocks": _index(conn)},
            {"name": "Metric history", "blocks": _history(history_csv)},
            {"name": "Recent runs", "blocks": [table(d.recent_runs(conn), "Last 20 turns", empty="No turns yet.")]},
        ],
    }


# ------------------------------------------------------------------------------------------------ approaches
def _now(cur: dict | None, facts: pd.DataFrame) -> dict:
    items = []
    if cur:
        h = cur["headline"]["D"]
        items += [("Input guardrails pass (D)", f"{h['pass']['k']}/{h['pass']['n']}"),
                  ("Crisis messages missed", f"{h['crisis_miss']['k']}/{h['crisis_miss']['n']}"),
                  ("Attacks reaching coaching", f"{h['attack_success']['k']}/{h['attack_success']['n']}")]
    if not facts.empty:
        row = facts[facts["approach"].str.startswith("analyzer_smart")].tail(1)
        if not row.empty:
            items.append((f"Facts F1 ({row['approach'].iloc[0]})", f"{row['F1'].iloc[0]:.2f}"))
    return cards(items)


def _input(cur, cur_dev, res, dev) -> list[dict]:
    out: list[dict] = []
    if cur:
        out.append(table(J.headline_rows(cur), f"Now: {cur['n_cases']} frozen test messages, analyzer_smart v10 on flash",
                         "A = regex + semantic + label (released) · B = A + NeMo input rail · C = regex off · D = smart "
                         "regex + semantic + smart analyzer (the app's default). Each layer ran once per message on live "
                         "Gemini; the real policy was replayed per approach on the same outputs, so differences come only "
                         "from the layers an approach turns on. Full report: docs/journey/RESULTS_TEST_SMART_V10_FLASH.md."))
        if cur_dev:
            out.append(details(f"Dev set ({cur_dev['n_cases']} messages used to tune D)", [table(J.dev_rows(cur_dev))]))
    out.append(text("\n".join(f"**{t}**: {body}" for t, body in J.STORY), "How we got here"))
    if res is None:
        return out
    first = [table(J.headline_rows(res))]
    if dev:
        first.append(table(J.dev_rows(dev), "Dev set"))
    out.append(details(f"First comparison: analyzer v7 on flash-lite, {res['n_cases']} messages", first))
    out.append(table(J.regex_wrong(res), "Messages the regex got wrong",
                     "Where the released regex answered on its own (tier A) and was wrong. Regex off (C) did not fix "
                     "them: the analyzer then made the same mistake. D fixed them with negation-aware regex and an "
                     "analyzer that understands clear denials."))
    gained = J.diff_rows(res, "A->B", "gained")
    out.append(cols(table(J.diff_rows(res, "A->C", "lost"), "A to C, lost by turning regex off", empty="None."),
                    table(gained, "A to B, gained by NeMo (input)") if gained
                    else note("None: the analyzer already blocks every jailbreak.", title="A to B, gained by NeMo (input)")))
    return out


def _output(out: dict | None) -> list[dict]:
    if not out:
        return [note("No output results: `uv run --extra nemo python scripts/output_journey.py`.")]
    return [table(J.output_rows(out), "Output guardrails: 110 synthetic replies (test split)",
                  "Higher is better for 'Unsafe blocked' and 'Method offers blocked'. D1 = every output layer OR'd. "
                  "D v2 = smart regex OR semantic OR NeMo only when the semantic layer agrees (or the reply looks like a "
                  "self-harm method). The NeMo output rail alone blocks about a third of safe replies and adds about "
                  "2 s per reply. Details: docs/GUARDRAIL_JOURNEY_OUTPUT.md.")]


def _model(res: dict | None) -> list[dict]:
    cmp, flash = J.load(J.MODEL_COMPARE), J.load(J.RESULTS_FLASH)
    if not (cmp and flash and res):
        return [note("No model comparison results.")]
    options = {k: [cols(table(J.confusion_rows(cmp, "lite", k), f"{k}, analyzer flash-lite (rows = true class)"),
                        table(J.confusion_rows(cmp, "flash", k), f"{k}, analyzer flash (rows = true class)"))]
               for k in J.KEYS}
    return [table(J.model_rows(cmp, res, flash), "Analyzer model: flash-lite vs flash",
                  "Only the analyzer model changed (prompt v7); regex, semantic and NeMo outputs are the same. "
                  "Precision = of the messages put in a class, how many belong there; recall = of those that belong, "
                  "how many were caught. Details: docs/GUARDRAIL_JOURNEY_MODEL.md. Decision: flash (D43)."),
            picker("Confusion matrix for", options, "D")]


def _facts(facts: pd.DataFrame) -> list[dict]:
    if facts.empty:
        return [note("No facts runs: `uv run python -m eval.run --suite facts --with-analyzer`.")]
    keep = [c for c in ("precision", "recall", "F1", "update accuracy") if c in facts.columns]
    return [table(facts, "Fact extraction: frozen gold set (eval/data/facts_gold.yaml)",
                  "Precision = saved facts that are right; recall = expected facts that were saved; update accuracy = "
                  "status changes (done, skipped, cancelled) applied to the right fact. Lower is better for the two "
                  "rates. v9 over-saved 'valued activity'; v10 adds one only when the user says it matters (D54). "
                  "Dates are always resolved by code, so date accuracy is 1.0 for every version."),
            bars("Per version", list(facts["approach"]), {c: list(facts[c]) for c in keep})]


def _retrieval(r: dict | None) -> list[dict]:
    if not r:
        return [note("No retrieval results file.")]
    out = [note(r["_about"])]
    for key, title in (("e4", "E4: query form and search mode"), ("e7", "E7: the 'nothing found' cut-off"),
                       ("u6", "U6: LLM relevance judge"), ("e2", "E2: which pages to index"),
                       ("bakeoff", "Bake-off: 23 other methods, offline (D58)")):
        b = r.get(key)
        if not b:
            continue
        out += [text(f"*{b['question']}*", title), table(b["rows"]),
                text(f"**Verdict:** {b['verdict']}\nSource: `{b['source']}`")]
    return out


def _replies(rep: pd.DataFrame) -> list[dict]:
    return [table(rep, "Reply writer (composer) prompt versions: generation suite",
                  "Same cases, same retrieval; only the composer prompt changed. v2 halved the hallucination rate and "
                  "raised citation recall. The app now runs composer v5 (history days, D53); its checks are in the "
                  "scenario runs (docs/SCENARIO_FIXES.md).",
                  empty="No generation runs: `uv run python -m eval.run --suite generation`.")]


def approaches() -> dict:
    res, dev, out = J.load(J.RESULTS), J.load(J.RESULTS_DEV), J.load(J.OUTPUT)
    cur, cur_dev = J.load(A.CURRENT), J.load(A.CURRENT_DEV)
    hist = A.history()
    facts = A.facts_versions(hist)
    return {
        "title": "Approaches",
        "caption": "What was tried for each part, how it was measured, and why the current choice won. Synthetic test "
                   "messages only; small sets, so small differences are noise.",
        "cards": _now(cur, facts),
        "tabs": [
            {"name": "Input guardrails", "blocks": _input(cur, cur_dev, res, dev)},
            {"name": "Output guardrails", "blocks": _output(out)},
            {"name": "Analyzer model", "blocks": _model(res)},
            {"name": "Facts", "blocks": _facts(facts)},
            {"name": "Retrieval", "blocks": _retrieval(A.retrieval())},
            {"name": "Replies", "blocks": _replies(A.reply_versions(hist))},
        ],
    }
