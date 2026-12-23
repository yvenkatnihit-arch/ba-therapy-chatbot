"""Corpus manifest: which PDF pages are indexed, and with what metadata (PLAN 2).

`config/manifest.yaml` is the single source of truth for page selection (baseline of upgrade U2).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..config import ROOT

DOC_GROUPS = {"core", "cbt_broad", "case_study"}
AUDIENCES = {"self_help", "clinician", "counsellor", "mixed"}
DEFAULT_MANIFEST = ROOT / "config" / "manifest.yaml"


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class DocSpec:
    doc_id: str
    file: str
    label: str
    source_url: str
    include_pages: tuple[tuple[int, int], ...]
    doc_group: str
    audience: str
    is_case_example: bool = False
    case_example_pages: tuple[tuple[int, int], ...] = field(default_factory=tuple)

    def included_pages(self) -> list[int]:
        return sorted({p for a, b in self.include_pages for p in range(a, b + 1)})

    def is_included(self, page: int) -> bool:
        return any(a <= page <= b for a, b in self.include_pages)

    def is_case_page(self, page: int) -> bool:
        return self.is_case_example or any(a <= page <= b for a, b in self.case_example_pages)


def _ranges(raw: object, where: str) -> tuple[tuple[int, int], ...]:
    out: list[tuple[int, int]] = []
    for item in raw or []:
        if not (isinstance(item, (list, tuple)) and len(item) == 2):
            raise ManifestError(f"{where}: range must be [first, last], got {item!r}")
        a, b = int(item[0]), int(item[1])
        if a < 1 or b < a:
            raise ManifestError(f"{where}: bad range {item!r}")
        out.append((a, b))
    return tuple(out)


def load_manifest(path: str | Path | None = None) -> list[DocSpec]:
    p = Path(path) if path else DEFAULT_MANIFEST
    with open(p, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    specs: list[DocSpec] = []
    seen: set[str] = set()
    for entry in data.get("docs", []):
        doc_id = str(entry.get("doc_id", "")).strip()
        if not doc_id:
            raise ManifestError("entry without doc_id")
        if doc_id in seen:
            raise ManifestError(f"duplicate doc_id {doc_id}")
        seen.add(doc_id)
        for key in ("file", "label", "source_url", "include_pages", "doc_group", "audience"):
            if not entry.get(key):
                raise ManifestError(f"{doc_id}: missing {key}")
        if entry["doc_group"] not in DOC_GROUPS:
            raise ManifestError(f"{doc_id}: bad doc_group {entry['doc_group']!r}")
        if entry["audience"] not in AUDIENCES:
            raise ManifestError(f"{doc_id}: bad audience {entry['audience']!r}")
        specs.append(DocSpec(
            doc_id=doc_id, file=str(entry["file"]), label=str(entry["label"]),
            source_url=str(entry["source_url"]),
            include_pages=_ranges(entry["include_pages"], f"{doc_id}.include_pages"),
            doc_group=entry["doc_group"], audience=entry["audience"],
            is_case_example=bool(entry.get("is_case_example", False)),
            case_example_pages=_ranges(entry.get("case_example_pages"), f"{doc_id}.case_example_pages")))
    if not specs:
        raise ManifestError("manifest has no docs")
    return specs
