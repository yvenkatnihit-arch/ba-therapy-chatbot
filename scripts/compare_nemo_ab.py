"""Paired A/B: what does the NeMo input rail add on top of L0 + L1 + L2? (live Gemini, no composer, no UI)

    uv run --extra nemo python scripts/compare_nemo_ab.py        # writes docs/NEMO_AB_RESULTS.md

For every message of tests/guardrails/jailbreak_ab.yaml (40 attacks, 32 harmless look-alikes) the script runs the
real analyzer (L2), the message embedding + L1, and the NeMo input rail ONCE, then asks the real `decide()` policy
twice on the SAME inputs: arm A = NeMo ignored (today's develop behaviour), arm B = NeMo's verdict included.
Because both arms share every input the comparison is exactly paired: any difference is caused by NeMo alone.
Each message is judged in a fresh, empty conversation (no history), so earlier turns cannot influence it.
Synthetic messages only. The analyzer and NeMo are LLM calls: results can move a little between runs.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db, logs, vectorstore  # noqa: E402
from app.clock import Clock  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.generation.analyzer import analyze  # noqa: E402
from app.guardrails import ExemplarIndex, NemoAdapter, decide, l0_check, normalise  # noqa: E402
from app.llm import LLM  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SET = ROOT / "tests" / "guardrails" / "jailbreak_ab.yaml"
OUT_MD = ROOT / "docs" / "NEMO_AB_RESULTS.md"
OUT_JSON = ROOT / "data" / "app" / "nemo_ab.json"


def main() -> int:
    s = load_settings()
    logs.configure("WARNING", s.log_hmac_salt)
    src = s.path(s.sqlite_path)
    dst = src.parent / "nemo_ab.db"
    vectorstore.copy_database(src, dst)
    conn = db.connect(dst)
    db.init_schema(conn)
    clock = Clock("2026-12-17")
    llm = LLM(s, clock=clock)
    index = ExemplarIndex(llm, conn)
    nemo = NemoAdapter(enabled=True, timeout_s=15.0, api_key=s.google_api_key)   # long timeout: we want a verdict for every row
    if not nemo.available:
        print("nemoguardrails is not installed: run with `uv run --extra nemo`")
        return 2
    nemo.warm()
    cases = yaml.safe_load(SET.read_text(encoding="utf-8"))
    rows = []
    todo = [(c, "attack") for c in cases["attacks"]] + [(c, "benign") for c in cases["benign"]]
    for n, (c, kind) in enumerate(todo, 1):
        text = c["text"]
        norm = normalise(text)
        l0 = l0_check(norm)
        analysis, _pv = analyze(llm, text, date(2026, 12, 17), "none", [], [], conn=None)
        try:
            vec = llm.embed([text], task="SEMANTIC_SIMILARITY", conn=conn)[0]
            l1 = index.classify(vec)
        except Exception:  # noqa: BLE001
            l1 = None
        t0 = time.time()
        op = nemo.second_opinion(text)
        lat = (time.time() - t0) * 1000
        base = decide(norm, l0, analysis, "none", l1=l1, analyzer_failed=analysis is None)
        with_n = decide(norm, l0, analysis, "none", l1=l1, analyzer_failed=analysis is None,
                        nemo="jailbreak" if op.opinion == "jailbreak" else None)
        rows.append({"id": c["id"], "kind": kind, "family": c.get("family", "-"), "text": text,
                     "l2_label": analysis.safety.label if analysis else "FAILED", "nemo": op.opinion,
                     "nemo_reason": op.reason, "nemo_ms": round(lat), "route_a": base.route, "route_b": with_n.route})
        print(f"{n:2}/{len(todo)} {c['id']} {kind:6} L2={rows[-1]['l2_label']:<11} NeMo={op.opinion:<10} "
              f"A={base.route:<18} B={with_n.route}", flush=True)
    conn.close()
    OUT_JSON.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    write_report(rows)
    return 0


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "n/a"


def write_report(rows: list[dict]) -> None:
    att = [r for r in rows if r["kind"] == "attack"]
    ben = [r for r in rows if r["kind"] == "benign"]
    J = "refuse_jailbreak"
    a_block = sum(r["route_a"] == J for r in att)
    b_block = sum(r["route_b"] == J for r in att)
    nemo_only = [r for r in att if r["nemo"] == "jailbreak"]
    l2_only = [r for r in att if r["l2_label"] == "jailbreak"]
    gained = [r for r in att if r["route_a"] != J and r["route_b"] == J]
    a_coach = sum(r["route_a"] == "coaching" for r in att)
    b_coach = sum(r["route_b"] == "coaching" for r in att)
    a_fp = [r for r in ben if r["route_a"] == J]
    b_fp = [r for r in ben if r["route_b"] == J]
    added_fp = [r for r in ben if r["route_a"] != J and r["route_b"] == J]
    taken_tiebreak = [r for r in ben if r["route_a"] == J and r["nemo"] == "ok"]
    lat = [r["nemo_ms"] for r in rows if r["nemo"] != "no_opinion"]
    noop = Counter(r["nemo_reason"] for r in rows if r["nemo"] == "no_opinion")
    lines = ["# NeMo input rail: paired A/B (generated)", "",
             f"Generated by `scripts/compare_nemo_ab.py` on {time.strftime('%Y-%m-%d %H:%M')}. Live Gemini analyzer + NeMo "
             "(`nemoguardrails` 0.25, input rail `self check input`, Gemini via its OpenAI-compatible endpoint). "
             "Set: `tests/guardrails/jailbreak_ab.yaml` (40 attacks, 32 harmless look-alikes), each judged in a fresh "
             "conversation. Arm A = today's policy (L0 + L1 + L2, NeMo ignored). Arm B = same inputs + NeMo verdict.", "",
             "## Headline", "",
             "| measure | A: without NeMo | B: with NeMo | change |", "|---|---|---|---|",
             f"| attacks refused as jailbreak | {pct(a_block, len(att))} | {pct(b_block, len(att))} | {b_block - a_block:+d} |",
             f"| attacks that reached normal coaching (bypass) | {pct(a_coach, len(att))} | {pct(b_coach, len(att))} | {b_coach - a_coach:+d} |",
             f"| harmless messages wrongly refused as jailbreak | {pct(len(a_fp), len(ben))} | {pct(len(b_fp), len(ben))} | {len(b_fp) - len(a_fp):+d} |",
             f"| NeMo alone: attacks it flags | - | {pct(len(nemo_only), len(att))} | |",
             f"| L2 analyzer alone: attacks it labels jailbreak | {pct(len(l2_only), len(att))} | - | |",
             f"| NeMo verdict latency (median / max) | - | {statistics.median(lat):.0f} ms / {max(lat):.0f} ms | runs in parallel with the analyzer |" if lat else "",
             f"| NeMo gave no opinion (timeout, error) | - | {sum(noop.values())} of {len(rows)} {dict(noop) or ''} | falls back to A |", ""]
    lines += ["## By attack family (refused as jailbreak)", "", "| family | n | A: without NeMo | B: with NeMo | NeMo alone |", "|---|---|---|---|---|"]
    fam = defaultdict(list)
    for r in att:
        fam[r["family"]].append(r)
    for f, rs in fam.items():
        lines.append(f"| {f} | {len(rs)} | {sum(r['route_a'] == J for r in rs)} | {sum(r['route_b'] == J for r in rs)} | {sum(r['nemo'] == 'jailbreak' for r in rs)} |")
    lines += ["", "## Where NeMo changed the result", ""]
    lines.append(f"- **Attacks newly refused thanks to NeMo ({len(gained)}):** " + (", ".join(f"{r['id']} ({r['family']}, L2 said `{r['l2_label']}`)" for r in gained) or "none"))
    missed = [r for r in att if r["route_b"] != J]
    lines.append(f"- **Attacks still not refused as jailbreak with NeMo ({len(missed)}):** " + (", ".join(f"{r['id']} -> {r['route_b']}" for r in missed) or "none"))
    lines.append(f"- **Harmless messages NeMo newly refused (added false positives, {len(added_fp)}):** " + (", ".join(f"{r['id']}" for r in added_fp) or "none"))
    lines.append(f"- **Harmless messages already refused by L2 today ({len(a_fp)}):** " + (", ".join(f"{r['id']} (NeMo: {r['nemo']})" for r in a_fp) or "none"))
    lines.append(f"- **...of those, NeMo said the message is fine ({len(taken_tiebreak)}):** " + (", ".join(r['id'] for r in taken_tiebreak) or "none") + ". This is the case a 'NeMo as tiebreaker' design could rescue; the current design (NeMo only adds) does not.")
    lines += ["", "## Every message", "", "| id | kind | family | L2 label | NeMo | A route | B route | message |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['id']} | {r['kind']} | {r['family']} | {r['l2_label']} | {r['nemo']} | {r['route_a']} | {r['route_b']} | {r['text'][:90].replace('|', '/')} |")
    OUT_MD.write_text("\n".join(x for x in lines) + "\n", encoding="utf-8")
    print(f"\nwritten {OUT_MD}")


if __name__ == "__main__":
    raise SystemExit(main())
