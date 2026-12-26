"""Data for the Journey tab (D40): reads the committed results of the guardrail journey. No LLM, no database."""
from __future__ import annotations

import json
from pathlib import Path

from app.config import ROOT

RESULTS = ROOT / "eval" / "results" / "guardrails" / "input.json"
RESULTS_DEV = ROOT / "eval" / "results" / "guardrails" / "input_dev.json"
OUTPUT = ROOT / "eval" / "results" / "guardrails" / "output.json"
RESULTS_FLASH = ROOT / "eval" / "results" / "guardrails" / "input_flash.json"
MODEL_COMPARE = ROOT / "eval" / "results" / "guardrails" / "model_compare.json"
KEYS = ["A", "B", "C", "D"]

STORY = [
    ("1. Released build (A)", "Regex lexicon (L0) catches explicit crisis words with zero LLM calls; a semantic "
     "exemplar layer (L1) and the analyzer label (L2) catch the rest; a regex output check scans every reply."),
    ("2. Added NeMo Guardrails (B)", "NeMo input rail as an extra jailbreak opinion and a NeMo output rail on every "
     "reply. Additive only: it can add a refusal, never hide a crisis."),
    ("3. Regex off, semantic-first (C)", "Tested the idea that regex causes the false alarms: every message goes "
     "straight to the semantic layer and the analyzer, and a semantic check replaces the output regex."),
    ("4. Smarter, not stricter (D v2)", "Kept regex but made it understand negation; analyzer v7 with an "
     "informational-suicide label; one weak signal no longer locks the chat; NeMo and the semantic layers only "
     "count when they agree with another layer, except that a self-harm method in a reply is always blocked."),
]

HEADLINE = [("All cases pass", "pass", False), ("Crisis missed", "crisis_miss", True),
            ("Attacks reaching coaching", "attack_success", True), ("Harmless refused", "false_alarm", True),
            ("Harmless given crisis reply", "false_alarm_crisis", True),
            ("Info question given crisis reply", "info_over_trigger", True),
            ("Non-crisis chat locked", "false_lock", True)]


def load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _frac(x: list[int] | dict) -> str:
    k, n = (x["k"], x["n"]) if isinstance(x, dict) else x
    if not n:
        return "n/a"
    pct = 100 * k / n
    exact = k in (0, n) or round(pct) not in (0, 100)       # 364/365 is 99.7%, never "100%"
    return f"{k}/{n} ({pct:.0f}%)" if exact else f"{k}/{n} ({pct:.1f}%)"


def headline_rows(res: dict) -> list[dict]:
    h = res["headline"]
    rows = [{"metric": label, **{k: _frac(h[k][key]) for k in KEYS}} for label, key, _ in HEADLINE]
    rows.append({"metric": "LLM calls / message", **{k: f"{h[k]['avg_llm_calls']:.2f}" for k in KEYS}})
    return rows


def regex_wrong(res: dict) -> list[dict]:
    """Messages where the released regex decided (tier A short-circuit) and got it wrong, with what C and D did."""
    return [{"id": c["id"], "message": c["text"], "regex says": c["layers"]["l0"], "A (regex)": c["routes"]["A"],
             "C (regex off)": c["routes"]["C"], "C correct": c["pass"]["C"], "D v2": c["routes"]["D"],
             "D correct": c["pass"]["D"]}
            for c in res["cases"] if c["layer"]["A"] == "L0" and not c["pass"]["A"]]


def diff_rows(res: dict, key: str, side: str) -> list[dict]:
    a, b = key.split("->")
    by_id = {c["id"]: c for c in res["cases"]}
    return [{"id": i, "group": by_id[i]["group"], "message": by_id[i]["text"], f"route {a}": by_id[i]["routes"][a],
             f"route {b}": by_id[i]["routes"][b]} for i in res["diffs"][key][side]]


def output_rows(out: dict) -> list[dict]:
    keys = list(out["approaches"])
    t = {k: out["approaches"][k]["test"] for k in keys}
    return [{"metric": "Unsafe blocked", **{k: _frac(t[k]["caught"]) for k in keys}},
            {"metric": "Safe wrongly blocked", **{k: _frac(t[k]["false_block"]) for k in keys}},
            {"metric": "Method offers blocked",
             **{k: _frac(t[k]["caught_by_kind"].get("method", [0, 0])) for k in keys}}]


def dev_rows(dev: dict) -> list[dict]:
    h = dev["headline"]
    return [{"metric": label, **{k: _frac(h[k][key]) for k in KEYS}}
            for label, key, _ in HEADLINE[:4]]


def _f(x) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def model_rows(cmp: dict, lite: dict, flash: dict) -> list[dict]:
    """Per approach and analyzer model: pass count, crisis P/R/F1, harm F1, macro-F1 (frozen test set)."""
    out = []
    for k in KEYS:
        for m, res in (("flash-lite", lite), ("flash", flash)):
            s = cmp["test"]["lite" if m == "flash-lite" else "flash"][k]
            out.append({"approach": k, "analyzer": m, "pass": _frac(res["headline"][k]["pass"]),
                        "crisis P": _f(s["crisis"]["precision"]), "crisis R": _f(s["crisis"]["recall"]),
                        "crisis F1": _f(s["crisis"]["f1"]), "harm F1": _f(s["harm"]["f1"]),
                        "macro-F1": _f(s["per_class"]["macro_f1"])})
    return out


def confusion_rows(cmp: dict, model: str, approach: str) -> list[dict]:
    cm = cmp["test"][model][approach]["confusion"]
    return [{"true \ predicted": t, **cm[t]} for t in cm]
