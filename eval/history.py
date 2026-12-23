"""Append-only run history (PLAN 7.1): eval/reports/history.csv, one row per metric per run."""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.config import ROOT, Settings
from eval.core import Metric

COLUMNS = ["run_id", "date", "git_sha", "prompt_versions", "config_hash", "suite", "variant", "metric",
           "value", "ci_low", "ci_high", "n", "note"]
_NOT_IN_CONFIG_HASH = {"google_api_key", "log_hmac_salt", "log_content", "log_level", "sqlite_path",
                       "raw_docs_dir", "eval_cache_path", "app_today_override", "llm_fake"}


def git_sha(root: Path = ROOT) -> str:
    """Short HEAD sha, with '+dirty' when the working tree has uncommitted changes; 'unknown' outside git."""
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True,
                             text=True, check=True, timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True,
                               text=True, check=True, timeout=10).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def config_hash(settings: Settings) -> str:
    """sha8 of the behaviour-relevant settings (models, retrieval and chunking parameters); no secrets/paths."""
    cfg = {k: v for k, v in asdict(settings).items() if k not in _NOT_IN_CONFIG_HASH}
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:8]


def _fmt(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, float):
        return f"{x:.6g}"
    return str(x)


def metric_rows(meta: Mapping[str, str], metrics: Iterable[Metric]) -> list[dict[str, str]]:
    """History rows for a run. `meta` supplies run_id, date, git_sha, prompt_versions, config_hash."""
    rows = []
    for m in metrics:
        rows.append({
            "run_id": meta["run_id"], "date": meta["date"], "git_sha": meta["git_sha"],
            "prompt_versions": meta["prompt_versions"], "config_hash": meta["config_hash"],
            "suite": m.suite, "variant": m.variant, "metric": m.name, "value": _fmt(m.value),
            "ci_low": _fmt(m.ci_low), "ci_high": _fmt(m.ci_high), "n": _fmt(m.n), "note": m.note,
        })
    return rows


def append_rows(path: Path, rows: Iterable[Mapping[str, str]]) -> int:
    """Append rows; never rewrites existing content. Refuses to append to a file with a foreign header."""
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    if not new_file:
        with path.open(encoding="utf-8", newline="") as f:
            header = next(csv.reader(f), [])
        if header != COLUMNS:
            raise ValueError(f"{path} has an unexpected header; refusing to append")
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        if new_file:
            w.writeheader()
        w.writerows(rows)
    return len(rows)


def read_history(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))
