"""Recursive, page-bounded chunking (PLAN 2): ~400 tokens / 50 overlap, tokens = chars / 4.

A chunk never crosses a page boundary, so every chunk has exactly one citable page. Worksheet-like pages
stay in one piece. Each chunk gets a section heading (nearest heading above it, carried over pages) and an
`embed_text` that starts with a context header "<doc label>, page N, <heading>".
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

CHARS_PER_TOKEN = 4
WORKSHEET_MAX_CHARS = 3200
SINGLE_CHUNK_SLACK = 1.15      # a page up to 115% of the target stays whole instead of leaving a stub chunk
_SEPS = ["\n\n", "\n", ". ", "; ", ", ", " "]
_WORKSHEET_WORDS = re.compile(r"\b(worksheet|activity (?:log|recorder|planner|schedule|list|monitoring)|diary|"
                              r"planner|checklist|form|template|record card|log)\b", re.I)
_HEADING_END = re.compile(r"[.,;!?]$")
_WEEKDAY = re.compile(r"\b(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b", re.I)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    page: int
    idx: int
    text: str
    heading: str | None
    content_type: str          # prose | worksheet
    n_tokens: int
    text_hash: str


def n_tokens(text: str) -> int:
    return max(1, len(text) // CHARS_PER_TOKEN)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_heading(par: str) -> bool:
    """A one-line paragraph that reads like a title: short, no sentence punctuation, caps or title style."""
    par = par.strip()
    if "\n" in par or not (3 <= len(par) <= 80) or _HEADING_END.search(par) or not any(c.isalpha() for c in par):
        return False
    words = par.split()
    if len(words) > 10 or len(_WEEKDAY.findall(par)) >= 2:      # table header rows are not section titles
        return False
    if par.isupper():
        return True
    caps = sum(1 for w in words if w[:1].isupper() or w[:1].isdigit())
    return caps >= max(1, int(0.6 * len(words)))


def find_headings(text: str) -> list[tuple[int, str]]:
    """(character offset, heading text) of heading-like paragraphs, in page order."""
    out: list[tuple[int, str]] = []
    pos = 0
    for par in text.split("\n\n"):
        if is_heading(par):
            out.append((pos, par.strip()))
        pos += len(par) + 2
    return out


def is_worksheet(text: str, heading: str | None) -> bool:
    """Form-like page: short, and either titled like a form or mostly short lines."""
    if len(text) > WORKSHEET_MAX_CHARS:
        return False
    lines = [ln for ln in text.splitlines() if ln.strip()]
    short_share = sum(1 for ln in lines if len(ln) < 35) / max(1, len(lines))
    titled = bool(heading and _WORKSHEET_WORDS.search(heading)) or bool(_WORKSHEET_WORDS.search(text[:160]))
    return (titled and len(lines) >= 4 and short_share >= 0.4) or (len(lines) >= 12 and short_share >= 0.7)


def _split(text: str, seps: list[str], size: int) -> list[str]:
    """Recursively split `text` into pieces of at most `size` characters, keeping the separator on the left."""
    if len(text) <= size:
        return [text]
    if not seps:
        return [text[i:i + size] for i in range(0, len(text), size)]
    sep, rest = seps[0], seps[1:]
    parts = text.split(sep)
    pieces: list[str] = []
    for i, part in enumerate(parts):
        piece = part + (sep if i < len(parts) - 1 else "")
        if not piece:
            continue
        pieces.extend(_split(piece, rest, size) if len(piece) > size else [piece])
    return pieces


def _tail(text: str, n: int) -> str:
    """Last <= n characters of `text`, starting at a word boundary."""
    if len(text) <= n:
        return text
    t = text[-n:]
    cut = t.find(" ")
    return t[cut + 1:] if cut != -1 else ""


def split_with_overlap(text: str, size: int, overlap: int) -> list[str]:
    """Pack split pieces into chunks of <= size characters; each chunk starts with the last ~`overlap`
    characters of the previous one (cut at a word boundary), so ideas that straddle a cut stay retrievable."""
    chunks: list[str] = []
    cur = ""
    for piece in _split(text, _SEPS, size - overlap):
        if cur.strip() and len(cur) + len(piece) > size:
            chunks.append(cur.strip())
            cur = _tail(cur, overlap)
        cur += piece
    if cur.strip():                      # always holds the last piece, so never overlap-only
        chunks.append(cur.strip())
    return chunks


def chunk_page(doc_id: str, page: int, text: str, *, running_heading: str | None = None,
               target_tokens: int = 400, overlap_tokens: int = 50) -> tuple[list[Chunk], str | None]:
    """Chunks for one cleaned page and the heading to carry to the next page."""
    text = text.strip()
    if not text:
        return [], running_heading
    size, overlap = target_tokens * CHARS_PER_TOKEN, overlap_tokens * CHARS_PER_TOKEN
    headings = find_headings(text)
    first_heading = headings[0][1] if headings else running_heading
    carry = headings[-1][1] if headings else running_heading
    worksheet = is_worksheet(text, first_heading)
    if worksheet or len(text) <= size * SINGLE_CHUNK_SLACK:
        pieces = [text]
    else:
        pieces = split_with_overlap(text, size, overlap)
    chunks: list[Chunk] = []
    for i, piece in enumerate(pieces):
        start = text.find(piece[:60]) if len(pieces) > 1 else 0
        head = running_heading
        for off, h in headings:
            if off <= max(start, 0):
                head = h
        if len(pieces) == 1 and headings:
            head = headings[0][1]
        chunks.append(Chunk(
            chunk_id=f"{doc_id}-p{page}-{i}", doc_id=doc_id, page=page, idx=i, text=piece, heading=head,
            content_type="worksheet" if worksheet else "prose", n_tokens=n_tokens(piece),
            text_hash=text_hash(piece)))
    return chunks, carry


def embed_text(doc_label: str, page: int, heading: str | None, text: str) -> str:
    """What gets embedded: a context header (doc, page, heading) followed by the chunk text."""
    head = f"{doc_label}, page {page}" + (f", {heading}" if heading else "")
    return f"{head}\n{text}"
