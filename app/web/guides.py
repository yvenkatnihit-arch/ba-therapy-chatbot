"""Links from a citation to the cited page of the BA guide.

The label is written by code (`[BA guide: <label>, p.<page>]`), so the link is built from it and from
config/manifest.yaml. The LLM never writes a link, and chats saved before this feature get links too.
"""
from __future__ import annotations

import re
from functools import lru_cache

from app.ingest.manifest import DocSpec, load_manifest

_LABEL = re.compile(r"^\[BA guide: (?P<doc>.+), p\.(?P<page>\d+)\]$")


@lru_cache(maxsize=1)
def _specs() -> tuple[DocSpec, ...]:
    return tuple(load_manifest())


def by_id(doc_id: str) -> DocSpec | None:
    return next((s for s in _specs() if s.doc_id == doc_id), None)


def link(label: str) -> str | None:
    """'/guides/<doc_id>#page=<n>' for a BA guide label; None for other labels or a page that is not indexed."""
    m = _LABEL.match(label)
    if not m:
        return None
    page = int(m["page"])
    spec = next((s for s in _specs() if s.label == m["doc"]), None)
    return f"/guides/{spec.doc_id}#page={page}" if spec and spec.is_included(page) else None
