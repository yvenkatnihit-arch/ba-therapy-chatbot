"""Render a run's summary.md and metrics.csv: per-suite tables (variant columns, CI, n) + targets check."""
from __future__ import annotations

import csv
import fnmatch
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from app.config import ROOT
from eval.core import Metric

DEFAULT_TARGETS = ROOT / "eval" / "targets.yaml"
_OPS = {">=": lambda v, t: v >= t - 1e-9, "<=": lambda v, t: v <= t + 1e-9, "==": lambda v, t: abs(v - t) <= 1e-9,
        ">": lambda v, t: v > t, "<": lambda v, t: v < t}


def load_targets(path: Path | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    p = path or DEFAULT_TARGETS
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def find_target(targets: Mapping[str, Mapping[str, Any]], suite: str, metric: str) -> dict[str, Any] | None:
    block = targets.get(suite) or {}
    if metric in block:
        return block[metric]
    for pattern, spec in block.items():
        if fnmatch.fnmatchcase(metric, pattern):
            return spec
    return None


def lower_is_better(targets: Mapping[str, Mapping[str, Any]], suite: str, metric: str) -> bool:
    t = find_target(targets, suite, metric)
    return bool(t and t.get("op") in ("<=", "<"))


def check(value: float, spec: Mapping[str, Any] | None) -> str:
    """PASS / FAIL against a target spec; INFO when there is none."""
    if not spec or spec.get("op") not in _OPS or math.isnan(value):
        return "INFO"
    return "PASS" if _OPS[spec["op"]](value, float(spec["value"])) else "FAIL"


def _num(x: float | None, nd: int = 3) -> str:
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}".rstrip("0").rstrip(".") or "0"


def format_cell(m: Metric, status: str) -> str:
    s = _num(m.value)
    if m.ci_low is not None and m.ci_high is not None:
        s += f" [{_num(m.ci_low, 2)}, {_num(m.ci_high, 2)}]"
    if m.n is not None:
        s += f" n={m.n}"
    return f"{s} {status}" if status != "INFO" else s


def status_counts(metrics: Iterable[Metric], targets: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    out = {"PASS": 0, "FAIL": 0, "INFO": 0}
    for m in metrics:
        out[check(m.value, find_target(targets, m.suite, m.name))] += 1
    return out


def write_metrics_csv(path: Path, metrics: Iterable[Metric]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["suite", "variant", "metric", "value", "ci_low", "ci_high", "n", "note"])
        for m in metrics:
            w.writerow([m.suite, m.variant, m.name, f"{m.value:.6g}", _num(m.ci_low, 6), _num(m.ci_high, 6),
                        "" if m.n is None else m.n, m.note])


def render_summary(meta: Mapping[str, Any], metrics: list[Metric], targets: Mapping[str, Mapping[str, Any]],
                   telemetry: Mapping[str, Mapping[str, Any]] | None = None,
                   skipped: Mapping[str, str] | None = None, errors: Mapping[str, str] | None = None) -> str:
    lines = [f"# Eval run {meta['run_id']}", "",
             f"- date: {meta['date']}  git: {meta['git_sha']}  config: {meta['config_hash']}",
             f"- suites: {', '.join(meta.get('suites', [])) or 'none'}  variant: {meta.get('variant') or 'default'}"
             f"  offline: {meta.get('offline', False)}",
             f"- prompts: {meta['prompt_versions'] or 'none'}"]
    c = status_counts(metrics, targets)
    lines += [f"- targets: {c['PASS']} PASS, {c['FAIL']} FAIL, {c['INFO']} INFO", ""]
    by_suite: dict[str, list[Metric]] = defaultdict(list)
    for m in metrics:
        by_suite[m.suite].append(m)
    for suite, ms in by_suite.items():
        variants = list(dict.fromkeys(m.variant for m in ms))
        names = list(dict.fromkeys(m.name for m in ms))
        lines += [f"## {suite}", "", "| metric | " + " | ".join(variants) + " | target |",
                  "|---|" + "---|" * (len(variants) + 1)]
        idx = {(m.name, m.variant): m for m in ms}
        for name in names:
            spec = find_target(targets, suite, name)
            cells = []
            for v in variants:
                m = idx.get((name, v))
                cells.append(format_cell(m, check(m.value, spec)) if m else "")
            tgt = f"{spec['op']} {spec['value']}" if spec and "op" in spec else ""
            lines.append(f"| {name} | " + " | ".join(cells) + f" | {tgt} |")
        notes = [f"- {m.name} ({m.variant}): {m.note}" for m in ms if m.note]
        lines += ["", *notes, ""] if notes else [""]
    if skipped:
        lines += ["## Skipped suites", "", *[f"- {s}: {r}" for s, r in skipped.items()], ""]
    if errors:
        lines += ["## Errors", "", *[f"- {s}: {r}" for s, r in errors.items()], ""]
    if telemetry:
        lines += ["## LLM telemetry (per suite)", "",
                  "| suite | gen calls | embed calls | cache hit/miss | tokens in | tokens out | thinking | cost USD | latency s |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for s, t in telemetry.items():
            lines.append(f"| {s} | {t['generate_calls']} | {t['embed_calls']} | {t['cache_hits']}/{t['cache_misses']} | "
                         f"{t['tokens_in']} | {t['tokens_out']} | {t['tokens_thinking']} | {t['cost_usd']:.4f} | "
                         f"{t['latency_ms'] / 1000:.1f} |")
        lines.append("")
    return "\n".join(lines)
