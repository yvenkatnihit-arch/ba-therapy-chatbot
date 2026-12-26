"""Observability tab for the web UI, as JSON. Same data functions as the developer console (`app/ui/dashboard_data`),
so the numbers match; this file only shapes them into blocks the page draws: cards, tables, bars, a line chart, pickers.

Counts, codes, versions and timings only (no message text, facts or user ids), as in the console.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

from app.config import ROOT
from app.ui import dashboard_data as d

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


def cards(items: list[tuple]) -> dict:
    """items: (label, value) or (label, value, sub)."""
    return {"kind": "cards", "items": [{"label": i[0], "value": i[1], "sub": i[2] if len(i) > 2 else ""} for i in items]}


def bars(title: str, labels: list, series: dict[str, list], caption: str = "") -> dict:
    clean = {k: [None if pd.isna(v) else float(v) for v in vals] for k, vals in series.items()}
    return {"kind": "bars", "title": title, "labels": [str(x) for x in labels], "series": clean, "caption": caption}


def picker(title: str, options: dict[str, list[dict]], default: str | None = None) -> dict:
    return {"kind": "picker", "title": title, "options": options, "default": default or next(iter(options), None)}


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
