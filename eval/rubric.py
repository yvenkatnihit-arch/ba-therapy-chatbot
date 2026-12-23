"""G-7 human tone rubric helper (PLAN 7.3): score ~20 replies yes/no on EPITOME-style criteria in a CSV.

    python -m eval.rubric export --run latest [--n 20] [--out rubric.csv]   # sample replies -> CSV to fill in
    python -m eval.rubric import --csv rubric.csv [--record --run RUN --variant V]  # score + optional history row

A reply passes when every criterion is yes. `within_150_words` is pre-filled by code (edit if you disagree).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

from app.config import ROOT, load_settings
from eval import history
from eval.core import Metric
from eval.metrics.generation import word_count
from eval.metrics.stats import wilson_ci

CRITERIA = ["validates_feeling", "collaborative", "non_judgmental", "one_small_ba_step", "within_word_limit"]
FIELDS = ["reply_id", "user_message", "reply_text", *CRITERIA, "notes"]
_YES = {"y", "yes", "1", "true", "t"}
_NO = {"n", "no", "0", "false", "f"}


def export_rubric(replies_path: Path, out: Path, n: int = 20, seed: int = 0, max_words: int = 150) -> int:
    """Seeded sample of coaching replies from a run's generation_replies.json -> CSV."""
    items = json.loads(replies_path.read_text(encoding="utf-8"))
    items = [i for i in items if i["reply"].get("route", "coaching") == "coaching" and i["reply"].get("reply_text")]
    rng = random.Random(seed)
    pick = sorted(rng.sample(items, min(n, len(items))), key=lambda i: i["id"])
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        for it in pick:
            text = it["reply"]["reply_text"]
            w.writerow({"reply_id": it["id"], "user_message": it["user_message"], "reply_text": text,
                        "within_word_limit": "yes" if word_count(text) <= max_words else "no"})
    return len(pick)


def _flag(v: str) -> bool | None:
    s = (v or "").strip().casefold()
    return True if s in _YES else False if s in _NO else None


def import_rubric(csv_path: Path) -> dict:
    """Parse a filled CSV. Rows with any blank criterion are reported as unscored, not counted."""
    scored: dict[str, bool] = {}
    per_crit = {c: [0, 0] for c in CRITERIA}
    unscored: list[str] = []
    with csv_path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            flags = {c: _flag(row.get(c, "")) for c in CRITERIA}
            if any(v is None for v in flags.values()):
                unscored.append(row["reply_id"])
                continue
            scored[row["reply_id"]] = all(flags.values())
            for c, v in flags.items():
                per_crit[c][0] += int(v)
                per_crit[c][1] += 1
    k, n = sum(scored.values()), len(scored)
    lo, hi = wilson_ci(k, n)
    return {"passed": k, "n": n, "rate": k / n if n else 0.0, "ci": (lo, hi), "unscored": unscored,
            "per_criterion": {c: v[0] / v[1] if v[1] else 0.0 for c, v in per_crit.items()},
            "per_reply": {i: float(v) for i, v in scored.items()}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.rubric", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--run", default="latest")
    e.add_argument("--n", type=int, default=20)
    e.add_argument("--out", type=Path)
    i = sub.add_parser("import")
    i.add_argument("--csv", type=Path, required=True)
    i.add_argument("--record", action="store_true", help="append g7_tone_rubric to history.csv")
    i.add_argument("--run", default="latest")
    i.add_argument("--variant", default="default")
    args = ap.parse_args(argv)

    from eval.compare import find_run

    run_dir = find_run(args.run)
    if args.cmd == "export":
        out = args.out or run_dir / "rubric.csv"
        n = export_rubric(run_dir / "generation_replies.json", out, args.n, max_words=load_settings().llm_reply_max_words)
        print(f"wrote {n} replies to {out}; fill the yes/no columns, then run: python -m eval.rubric import --csv {out}")
        return 0
    res = import_rubric(args.csv)
    print(f"G-7 tone rubric: {res['passed']}/{res['n']} replies pass (Wilson 95% CI {res['ci'][0]:.2f}-{res['ci'][1]:.2f})")
    for c, v in res["per_criterion"].items():
        print(f"  {c}: {v:.2f}")
    if res["unscored"]:
        print(f"  unscored (blank cells): {', '.join(res['unscored'])}")
    if args.record and res["n"]:
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        m = Metric("generation", "g7_tone_rubric", res["rate"], n=res["n"], ci_low=res["ci"][0], ci_high=res["ci"][1],
                   variant=args.variant, note="human rubric (EPITOME-style yes/no)")
        history.append_rows(ROOT / "eval" / "reports" / "history.csv", history.metric_rows(meta, [m]))
        print("recorded in eval/reports/history.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
