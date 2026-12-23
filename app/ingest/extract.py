"""PDF text extraction with PyMuPDF, one record per page (PLAN 2).

Deviation from the plan (docs/corpus_report.md): `sort=True` is NOT used. On this corpus it silently drops
glyphs that sit in ligature fonts ("positive" -> "positve", "difficult" -> "difcult") and, on the two-column
ABCT sheet, pads lines with hundreds of spaces. Stream order (`sort=False`) kept every word and read the
main column before the sidebar. A document can opt in with `sort: true` in the manifest if ever needed.

Each page is returned as text blocks with their y-position so the cleaner can find running headers/footers.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

EXTRACTOR_VERSION = "pymupdf-blocks-v1"


@dataclass(frozen=True)
class Block:
    text: str
    y0: float
    y1: float


@dataclass(frozen=True)
class RawPage:
    page: int                 # 1-based PDF page index (what we cite)
    height: float
    blocks: tuple[Block, ...]

    @property
    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks)


def extract_pages(pdf_path: str | Path, pages: set[int] | None = None, sort: bool = False) -> list[RawPage]:
    """Extract text blocks per page. `pages` limits extraction to those 1-based page numbers."""
    out: list[RawPage] = []
    with pymupdf.open(str(pdf_path)) as doc:
        for i, page in enumerate(doc, start=1):
            if pages is not None and i not in pages:
                continue
            blocks: list[Block] = []
            for b in page.get_text("blocks", sort=sort):
                if len(b) >= 7 and b[6] != 0:      # 0 = text block, 1 = image block
                    continue
                txt = str(b[4]).strip("\n")
                if txt.strip():
                    blocks.append(Block(text=txt, y0=float(b[1]), y1=float(b[3])))
            out.append(RawPage(page=i, height=float(page.rect.height), blocks=tuple(blocks)))
    return out
