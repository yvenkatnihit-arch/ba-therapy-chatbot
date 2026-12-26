"""Data for the Approaches tab beyond the guardrail replay (journey_data): the current build's guardrail numbers,
fact extraction and reply (composer) versions from eval history, and the retrieval experiments. No LLM, no database."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from app.config import ROOT
from app.ui import journey_data as J

CURRENT = ROOT / "eval" / "results" / "guardrails" / "input_smart_v10_flash.json"        # analyzer_smart v10 on flash (D54)
CURRENT_DEV = ROOT / "eval" / "results" / "guardrails" / "input_dev_smart_v10_flash.json"
RETRIEVAL = ROOT / "eval" / "results" / "retrieval" / "bakeoff.json"
HISTORY = ROOT / "eval" / "reports" / "history.csv"

FACT_METRICS = [("slot_precision_strict", "precision"), ("slot_recall_strict", "recall"), ("slot_f1_strict", "F1"),
                ("update_accuracy", "update accuracy"), ("wrong_target_rate", "wrong-target rate"),
                ("false_update_rate", "false-update rate"), ("temporal_accuracy", "date accuracy")]
REPLY_METRICS = [("route_correct", "route correct"), ("g1_citation_validity", "citations valid"),
                 ("g2_hallucination_rate", "hallucination rate"), ("g3_citation_precision", "citation precision"),
                 ("g3_citation_recall", "citation recall"), ("g4_fusion_completeness", "uses all 3 memories"),
                 ("g5_fact_accuracy", "fact accuracy"), ("g6_date_phrase_correctness", "date phrases correct"),
                 ("correct_abstention", "says 'not found' correctly"), ("visible_word_count", "words per reply"),
                 ("cost_usd", "cost per reply (USD)")]
LOWER_IS_BETTER = {"wrong-target rate", "false-update rate", "hallucination rate", "words per reply",
                   "cost per reply (USD)"}


def history(path: Path = HISTORY) -> pd.DataFrame:
    return pd.read_csv(path) if Path(path).exists() else pd.DataFrame()


def current_rows(res: dict) -> list[dict]:
    """The input-guardrail headline for the build the app runs now (A to D, same layer outputs)."""
    return J.headline_rows(res)


def _version(pv: str, name: str) -> str:
    """'analyzer@5+f7f;analyzer_smart@10+06e' -> 'v10' for name='analyzer_smart'."""
    for part in str(pv).split(";"):
        n, _, rest = part.partition("@")
        if n == name:
            return "v" + rest.split("+")[0]
    return "?"


def _approach(variant: str, pv: str) -> str:
    if variant == "regex_baseline":
        return "regex baseline (no LLM)"
    name = "analyzer_smart" if variant == "analyzer_smart" else "analyzer"
    return f"{name} {_version(pv, name)}"


def facts_versions(hist: pd.DataFrame) -> pd.DataFrame:
    """One row per extractor version (newest run of each), on the frozen facts gold set."""
    if hist.empty:
        return pd.DataFrame()
    h = hist[hist["suite"] == "facts"].copy()
    if h.empty:
        return pd.DataFrame()
    h["approach"] = [_approach(v, p) for v, p in zip(h["variant"], h["prompt_versions"], strict=True)]
    h = h.sort_values("date").groupby(["approach", "metric"], as_index=False).last()
    wide = h.pivot_table(index="approach", columns="metric", values="value", aggfunc="last")
    cols = [m for m, _ in FACT_METRICS if m in wide.columns]
    out = wide[cols].rename(columns=dict(FACT_METRICS)).round(3)
    first = h.groupby("approach")["date"].max().rename("measured")
    out = out.join(first).reset_index()
    out["_o"] = out["approach"].str.startswith("regex").map({True: 0, False: 1})
    return out.sort_values(["_o", "measured"]).drop(columns="_o").reset_index(drop=True)


def reply_versions(hist: pd.DataFrame) -> pd.DataFrame:
    """Composer (reply writer) prompt versions on the generation suite, metric per row."""
    if hist.empty:
        return pd.DataFrame()
    g = hist[hist["suite"] == "generation"]
    if g.empty:
        return pd.DataFrame()
    g = g.sort_values("date").groupby(["variant", "metric"], as_index=False).last()
    wide = g.pivot_table(index="metric", columns="variant", values="value", aggfunc="last")
    keep = [m for m, _ in REPLY_METRICS if m in wide.index]
    out = wide.loc[keep].rename(index=dict(REPLY_METRICS)).round(4)
    out.index.name = "metric"
    out = out.reset_index()
    out["better"] = ["lower" if m in LOWER_IS_BETTER else "higher" for m in out["metric"]]
    return out


def retrieval() -> dict | None:
    return json.loads(RETRIEVAL.read_text(encoding="utf-8")) if RETRIEVAL.exists() else None
