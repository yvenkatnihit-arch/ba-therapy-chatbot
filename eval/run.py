"""Eval harness entry point (PLAN 7.5).

    python -m eval.run --suite corpus|retrieval|facts|memory|generation|guardrails|all [--offline] [--variant NAME]
                       [--pipeline package.module:function] [--judge-unvalidated]

Each suite is a module `eval/suites/<name>.py` exposing `run(ctx: EvalContext) -> list[Metric]`.
Missing suites are skipped with a message; `all` runs whichever exist. A run writes
`eval/reports/<YYYYMMDD-HHMMSS>_<run_id>/` (summary.md, metrics.csv, per_query.json, telemetry.json, meta.json),
refreshes `eval/reports/latest/` and appends one row per metric to `eval/reports/history.csv` (never rewritten).
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app import db
from app.config import ROOT, Settings, load_settings
from app.llm import LLM, new_run_id
from eval import history, report
from eval.cache import CachingBackend, make_cached_llm
from eval.core import EvalContext, Metric, SuiteSkipped
from eval.promptfile import all_prompt_versions

SUITE_NAMES = ("corpus", "retrieval", "facts", "memory", "generation", "guardrails")
REPORTS_DIR = ROOT / "eval" / "reports"
SUITES_DIR = ROOT / "eval" / "suites"


@dataclass
class RunResult:
    run_id: str
    run_dir: Path
    meta: dict[str, Any]
    metrics: list[Metric] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    telemetry: dict[str, dict] = field(default_factory=dict)


def load_suite(name: str, suites_dir: Path = SUITES_DIR):
    """Import `<suites_dir>/<name>.py`; None when the file does not exist."""
    path = suites_dir / f"{name}.py"
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location(f"_eval_suite_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "run", None)):
        raise TypeError(f"suite {name} has no run(ctx) function")
    return mod


def resolve_pipeline(spec: str):
    mod, _, fn = spec.partition(":")
    if not fn:
        raise ValueError("--pipeline must look like package.module:function")
    return getattr(importlib.import_module(mod), fn)


def run_eval(suites: list[str], *, settings: Settings | None = None, offline: bool = False,
             variant: str | None = None, suites_dir: Path = SUITES_DIR, reports_dir: Path = REPORTS_DIR,
             history_path: Path | None = None, llm: LLM | None = None, conn: sqlite3.Connection | None = None,
             open_db: bool = True, extra: dict[str, Any] | None = None, targets_path: Path | None = None,
             prompts_dir: Path | None = None, run_id: str | None = None, now: datetime | None = None,
             cache_path: Path | None = None) -> RunResult:
    settings = settings or load_settings()
    backend: CachingBackend | None = None
    if llm is None:
        llm, backend = make_cached_llm(settings, offline=offline, cache_path=cache_path)
    elif isinstance(llm.backend, CachingBackend):
        backend = llm.backend
    own_conn = False
    if conn is None and open_db:
        p = settings.path(settings.sqlite_path)
        if p.exists():
            conn, own_conn = db.connect(p), True

    now = now or datetime.now()
    run_id = run_id or new_run_id()
    run_dir = reports_dir / f"{now:%Y%m%d-%H%M%S}_{run_id}"
    run_dir.mkdir(parents=True, exist_ok=False)          # never overwrite an earlier run
    meta = {"run_id": run_id, "date": now.isoformat(timespec="seconds"), "git_sha": history.git_sha(),
            "prompt_versions": all_prompt_versions(prompts_dir), "config_hash": history.config_hash(settings),
            "suites": [], "variant": variant, "offline": offline}
    result = RunResult(run_id=run_id, run_dir=run_dir, meta=meta)

    if extra and extra.pop("with_analyzer", False):
        from .analyzer_hooks import build_extra
        extra = {**extra, **build_extra(llm)}
    ctx = EvalContext(settings=settings, llm=llm, conn=conn, offline=offline, variant=variant, run_id=run_id,
                      extra={"run_dir": run_dir, **(extra or {})})
    try:
        for name in suites:
            try:
                mod = load_suite(name, suites_dir)
            except Exception as e:  # noqa: BLE001
                result.errors[name] = f"cannot import suite: {type(e).__name__}: {e}"
                continue
            if mod is None:
                result.skipped[name] = f"no {suites_dir.name}/{name}.py yet"
                continue
            mark = backend.mark() if backend else 0
            try:
                ms = list(mod.run(ctx))
            except SuiteSkipped as e:
                result.skipped[name] = str(e)
                continue
            except Exception as e:  # noqa: BLE001
                result.errors[name] = f"{type(e).__name__}: {str(e)[:300]}"
                continue
            finally:
                if backend:
                    t = backend.telemetry_since(mark, llm._cost)
                    if t["generate_calls"] + t["embed_calls"]:
                        result.telemetry[name] = t
            for m in ms:
                if variant and m.variant == "default":
                    m.variant = variant
            result.metrics.extend(ms)
            meta["suites"].append(name)
    finally:
        if own_conn and conn is not None:
            conn.close()
        if backend is not None and backend.db is not None:
            backend.db.commit()

    _write_report(result, reports_dir, history_path or reports_dir / "history.csv", targets_path)
    return result


def _write_report(result: RunResult, reports_dir: Path, history_path: Path, targets_path: Path | None) -> None:
    run_dir, metrics = result.run_dir, result.metrics
    if not metrics:                                     # nothing worth recording: leave no empty run folder
        shutil.rmtree(run_dir, ignore_errors=True)
        return
    targets = report.load_targets(targets_path)
    nested: dict[str, dict[str, dict[str, dict[str, float]]]] = {}
    for m in metrics:
        if m.per_query:
            nested.setdefault(m.suite, {}).setdefault(m.variant, {})[m.name] = m.per_query
    (run_dir / "per_query.json").write_text(json.dumps(nested, indent=1, sort_keys=True), encoding="utf-8")
    (run_dir / "telemetry.json").write_text(json.dumps(result.telemetry, indent=1), encoding="utf-8")
    (run_dir / "meta.json").write_text(json.dumps(result.meta, indent=1), encoding="utf-8")
    report.write_metrics_csv(run_dir / "metrics.csv", metrics)
    (run_dir / "summary.md").write_text(
        report.render_summary(result.meta, metrics, targets, result.telemetry, result.skipped, result.errors),
        encoding="utf-8")
    latest = reports_dir / "latest"
    if latest.exists():
        shutil.rmtree(latest)
    shutil.copytree(run_dir, latest)
    if metrics:
        history.append_rows(history_path, history.metric_rows(result.meta, metrics))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.run", description="Run the eval suites and record the results.")
    ap.add_argument("--suite", required=True, choices=[*SUITE_NAMES, "all"])
    ap.add_argument("--offline", action="store_true", help="use only cached LLM/embedding results (no key, no network)")
    ap.add_argument("--variant", help="variant name recorded with every metric (suites may use it to pick a config)")
    ap.add_argument("--pipeline", help="package.module:function building a reply from a generation case")
    ap.add_argument("--reports-dir", type=Path, default=REPORTS_DIR, help=argparse.SUPPRESS)
    ap.add_argument("--suites-dir", type=Path, default=SUITES_DIR, help=argparse.SUPPRESS)
    ap.add_argument("--with-analyzer", action="store_true",
                    help="run the real analyzer for the guardrail L2 rows and the facts extractor variant")
    ap.add_argument("--judge-unvalidated", action="store_true",
                    help="run the LLM judge even though it is not validated (numbers are marked EXPLORATORY)")
    args = ap.parse_args(argv)

    suites = list(SUITE_NAMES) if args.suite == "all" else [args.suite]
    extra: dict[str, Any] = {}
    if args.pipeline:
        extra["pipeline"] = resolve_pipeline(args.pipeline)
    if args.judge_unvalidated:
        extra["judge_unvalidated"] = True
    if args.with_analyzer:
        extra["with_analyzer"] = True
    res = run_eval(suites, offline=args.offline, variant=args.variant, extra=extra, reports_dir=args.reports_dir,
                   suites_dir=args.suites_dir)
    for s, why in res.skipped.items():
        print(f"skipped {s}: {why}")
    for s, why in res.errors.items():
        print(f"ERROR {s}: {why}", file=sys.stderr)
    targets = report.load_targets()
    for m in res.metrics:
        st = report.check(m.value, report.find_target(targets, m.suite, m.name))
        print(f"  {m.suite:<11} {m.variant:<14} {m.name:<28} {report.format_cell(m, st)}")
    c = report.status_counts(res.metrics, targets)
    print(f"run {res.run_id}: {len(res.metrics)} metrics ({c['PASS']} PASS, {c['FAIL']} FAIL, {c['INFO']} INFO) "
          f"-> {res.run_dir.relative_to(ROOT) if res.run_dir.is_relative_to(ROOT) else res.run_dir}")
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main())
