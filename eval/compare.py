"""Per-query comparison of two eval runs and improvement-log entries (eval/results/improvement_log.md).

    python -m eval.compare RUN_A RUN_B [--metric NAME] [--suite S] [--variant-a X --variant-b Y]
                           [--log-entry U4 --title "Query formulation: raw -> kb_query"]

RUN_x is a run id (or unique prefix), a report folder name, or "latest". B is compared against A: wins are
queries where B is better (direction from eval/targets.yaml: "<=" targets are lower-is-better).
"Clear difference" needs net wins >= 6 AND a paired-bootstrap 95% CI of the mean difference that excludes 0.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import ROOT
from eval import report
from eval.metrics import stats

REPORTS_DIR = ROOT / "eval" / "reports"
IMPROVEMENTS = ROOT / "eval" / "results" / "improvement_log.md"
MIN_NET_WINS = 6


@dataclass
class Comparison:
    suite: str
    metric: str
    variant_a: str
    variant_b: str
    n: int
    mean_a: float
    mean_b: float
    wins: int
    losses: int
    ties: int
    binary: bool
    p_value: float | None        # McNemar (binary) or Fisher randomisation (continuous)
    test: str
    diff: float                  # mean of oriented per-query difference (positive = B better)
    ci_low: float
    ci_high: float
    lower_better: bool

    @property
    def clear(self) -> bool:
        net = self.wins - self.losses
        return abs(net) >= MIN_NET_WINS and (self.ci_low > 0 or self.ci_high < 0) and (net > 0) == (self.diff > 0)

    @property
    def verdict(self) -> str:
        if not self.clear:
            return "No clear difference -> keep the simpler/cheaper variant"
        return "CLEAR DIFFERENCE (B better)" if self.diff > 0 else "CLEAR DIFFERENCE (B worse)"


@dataclass
class Run:
    dir: Path
    meta: dict[str, Any]
    per_query: dict[str, dict[str, dict[str, dict[str, float]]]]
    telemetry: dict[str, dict[str, Any]]


def find_run(ref: str, reports_dir: Path = REPORTS_DIR) -> Path:
    if ref == "latest":
        return reports_dir / "latest"
    dirs = sorted(d for d in reports_dir.iterdir() if d.is_dir() and d.name != "latest")
    exact = [d for d in dirs if d.name == ref or d.name.split("_", 1)[-1] == ref]
    if len(exact) == 1:
        return exact[0]
    pref = [d for d in dirs if d.name.split("_", 1)[-1].startswith(ref) or d.name.startswith(ref)]
    if len(pref) == 1:
        return pref[0]
    raise SystemExit(f"run '{ref}' {'is ambiguous' if len(pref) > 1 else 'not found'} in {reports_dir}")


def load_run(ref: str, reports_dir: Path = REPORTS_DIR) -> Run:
    d = find_run(ref, reports_dir)

    def j(name: str) -> Any:
        p = d / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return Run(d, j("meta.json"), j("per_query.json"), j("telemetry.json"))


def _pairs(a: dict[str, float], b: dict[str, float]) -> tuple[list[str], list[float], list[float]]:
    ids = sorted(set(a) & set(b))
    return ids, [a[i] for i in ids], [b[i] for i in ids]


def compare_vectors(a: list[float], b: list[float], *, lower_better: bool = False, suite: str = "",
                    metric: str = "", variant_a: str = "A", variant_b: str = "B") -> Comparison:
    sign = -1.0 if lower_better else 1.0
    d = [sign * (y - x) for x, y in zip(a, b, strict=True)]
    wins, losses = sum(v > 1e-12 for v in d), sum(v < -1e-12 for v in d)
    binary = all(v in (0, 1) for v in [*a, *b])
    if binary:
        p, test = stats.mcnemar_exact(losses, wins), "McNemar exact"
    elif d:
        p, test = stats.fisher_randomization(a, b), "Fisher randomisation (ranx)"
    else:
        p, test = None, "n/a"
    boot = stats.paired_bootstrap([0.0] * len(d), d) if d else {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    n = len(d)
    return Comparison(suite, metric, variant_a, variant_b, n, sum(a) / n if n else float("nan"),
                      sum(b) / n if n else float("nan"), wins, losses, n - wins - losses, binary, p, test,
                      boot["mean_diff"], boot["ci_low"], boot["ci_high"], lower_better)


def compare_runs(a: Run, b: Run, *, metric: str | None = None, suite: str | None = None,
                 variant_a: str | None = None, variant_b: str | None = None, lower_better: set[str] = frozenset(),
                 targets: dict | None = None) -> list[Comparison]:
    targets = targets if targets is not None else report.load_targets()
    out: list[Comparison] = []
    for s in sorted(set(a.per_query) & set(b.per_query)):
        if suite and s != suite:
            continue
        va_all, vb_all = a.per_query[s], b.per_query[s]
        if variant_a or variant_b:
            pairs = [(variant_a or variant_b, variant_b or variant_a)]
        elif a is b or a.dir == b.dir:
            raise SystemExit("same run given twice: pass --variant-a and --variant-b")
        elif len(va_all) == 1 and len(vb_all) == 1:
            pairs = [(next(iter(va_all)), next(iter(vb_all)))]
        else:
            pairs = [(v, v) for v in va_all if v in vb_all]
        for va, vb in pairs:
            ma, mb = va_all.get(va, {}), vb_all.get(vb, {})
            for name in sorted(set(ma) & set(mb)):
                if metric and name != metric:
                    continue
                _, x, y = _pairs(ma[name], mb[name])
                if not x:
                    continue
                lb = name in lower_better or report.lower_is_better(targets, s, name)
                out.append(compare_vectors(x, y, lower_better=lb, suite=s, metric=name, variant_a=va, variant_b=vb))
    return out


def telemetry_delta(a: Run, b: Run, suite: str | None = None) -> dict[str, float]:
    keys = ("generate_calls", "embed_calls", "tokens_in", "tokens_out", "tokens_thinking", "latency_ms", "cost_usd")
    tot = {k: 0.0 for k in keys}
    suites = [suite] if suite else sorted(set(a.telemetry) & set(b.telemetry))
    for s in suites:
        ta, tb = a.telemetry.get(s), b.telemetry.get(s)
        if ta and tb:
            for k in keys:
                tot[k] += tb.get(k, 0) - ta.get(k, 0)
    return tot


# ---- formatting ---------------------------------------------------------------------------------
def format_comparison(c: Comparison) -> str:
    arrow = "lower is better" if c.lower_better else "higher is better"
    p = "n/a" if c.p_value is None else f"{c.p_value:.4f}"
    return (f"{c.suite}/{c.metric}  [{c.variant_a} -> {c.variant_b}]  n={c.n} ({arrow})\n"
            f"  mean {c.mean_a:.3f} -> {c.mean_b:.3f}; wins/losses/ties {c.wins}/{c.losses}/{c.ties}; "
            f"{c.test} p={p}\n"
            f"  improvement (B vs A) {c.diff:+.3f}, paired-bootstrap 95% CI [{c.ci_low:+.3f}, {c.ci_high:+.3f}]\n"
            f"  => {c.verdict}")


def format_telemetry(d: dict[str, float], n: int | None = None) -> str:
    calls = d["generate_calls"] + d["embed_calls"]
    tok = d["tokens_in"] + d["tokens_out"] + d["tokens_thinking"]
    s = f"{calls:+.0f} LLM/embed calls, {tok:+.0f} tokens, {d['latency_ms']:+.0f} ms, {d['cost_usd']:+.4f} USD (B - A, whole suite)"
    if n:
        s += f"; per query {calls / n:+.2f} calls, {tok / n:+.0f} tokens, {d['latency_ms'] / n:+.0f} ms"
    return s


def build_log_entry(uid: str, title: str, comps: list[Comparison], a: Run, b: Run, tel: dict[str, float]) -> str:
    head = comps[0]
    date = str(b.meta.get("date", ""))[:10]
    prompt = b.meta.get("prompt_versions") or "n/a"
    res = (f"{head.metric} {head.mean_a:.2f} -> {head.mean_b:.2f}; wins/losses {head.wins}/{head.losses}, "
           f"{head.test} p={'n/a' if head.p_value is None else f'{head.p_value:.3f}'}, "
           f"delta CI [{head.ci_low:+.2f}, {head.ci_high:+.2f}] (n={head.n})")
    also = "".join(f"\n           also {c.metric} {c.mean_a:.2f} -> {c.mean_b:.2f} (w/l {c.wins}/{c.losses})"
                   for c in comps[1:5])
    calls = tel["generate_calls"] + tel["embed_calls"]
    tok = tel["tokens_in"] + tel["tokens_out"] + tel["tokens_thinking"]
    n = head.n or 1
    suggest = "KEEP" if head.clear and head.diff > 0 else "REJECT"
    return (f"## {uid} {title}   ({date}, runs {a.meta.get('run_id', '?')} -> {b.meta.get('run_id', '?')}, prompt {prompt})\n"
            f"Trigger:   <metric = value, target threshold: fill in>\n"
            f"Change:    <what changed, behind which flag: fill in>\n"
            f"Result:    {res}{also}\n"
            f"Cost:      {calls / n:+.2f} LLM calls/turn, {tok / n:+.0f} tokens/turn, {tel['latency_ms'] / n:+.0f} ms/turn\n"
            f"Decision:  {suggest}. Reason: <one or two sentences for the demo: fill in; harness says: {head.verdict}>\n")


def append_log_entry(path: Path, uid: str, title: str, entry: str, comps: list[Comparison], tel: dict[str, float]) -> None:
    text = path.read_text(encoding="utf-8")
    h = comps[0]
    n = h.n or 1
    row = (f"| {uid} | {title} | {h.metric} {h.mean_a:.2f} | upgrade | {h.mean_b:.2f} | {h.wins}/{h.losses} | "
           f"{(tel['tokens_in'] + tel['tokens_out'] + tel['tokens_thinking']) / n:+.0f} tokens/turn | "
           f"{'KEEP' if h.clear and h.diff > 0 else 'REJECT'} (edit) |")
    lines = text.split("\n")
    placeholder = next((i for i, ln in enumerate(lines) if ln.startswith("| ") and "(no runs yet)" in ln), None)
    if placeholder is not None:
        lines[placeholder] = row
    else:
        end = next((i for i, ln in enumerate(lines) if ln.startswith("## Entry template")), len(lines))
        last = max((i for i, ln in enumerate(lines[:end]) if ln.startswith("|")), default=None)
        if last is None:
            raise ValueError("no summary table found in the improvement log")
        lines.insert(last + 1, row)
    text = "\n".join(lines)
    marker = "## Entry template"
    i = text.find(marker)
    text = text[:i] + entry.rstrip() + "\n\n" + text[i:] if i != -1 else text.rstrip() + "\n\n" + entry
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.compare", description=__doc__.split("\n")[0])
    ap.add_argument("run_a")
    ap.add_argument("run_b")
    ap.add_argument("--metric")
    ap.add_argument("--suite")
    ap.add_argument("--variant-a")
    ap.add_argument("--variant-b")
    ap.add_argument("--lower-better", action="append", default=[], help="metric name where lower is better")
    ap.add_argument("--log-entry", metavar="UID", help="append an improvement-log entry for this upgrade id (e.g. U4)")
    ap.add_argument("--title", default="<component>: <baseline> -> <upgrade>")
    ap.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    ap.add_argument("--improvements", type=Path, default=IMPROVEMENTS)
    args = ap.parse_args(argv)

    a, b = load_run(args.run_a, args.reports_dir), load_run(args.run_b, args.reports_dir)
    comps = compare_runs(a, b, metric=args.metric, suite=args.suite, variant_a=args.variant_a,
                         variant_b=args.variant_b, lower_better=set(args.lower_better))
    if not comps:
        print("No common per-query metrics to compare (check --suite/--metric/--variant-a/--variant-b).")
        return 1
    print(f"A = {a.meta.get('run_id')} ({a.dir.name})   B = {b.meta.get('run_id')} ({b.dir.name})\n")
    for c in comps:
        print(format_comparison(c), "\n")
    tel = telemetry_delta(a, b, args.suite)
    print("Cost delta:", format_telemetry(tel, comps[0].n))
    entry = build_log_entry(args.log_entry or "Ux", args.title, comps, a, b, tel)
    print("\nImprovement-log entry (paste into eval/results/improvement_log.md):\n")
    print(entry)
    if args.log_entry:
        if not re.fullmatch(r"U\d+", args.log_entry):
            raise SystemExit("--log-entry must look like U4")
        append_log_entry(args.improvements, args.log_entry, args.title, entry, comps, tel)
        print(f"Appended to {args.improvements}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
