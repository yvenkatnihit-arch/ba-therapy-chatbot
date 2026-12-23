"""Rule-based page cleaning (PLAN 2): deterministic, unit-tested, zero LLM calls.

Steps per document: NFKC; drop repeated header/footer lines (a normalised line seen in the top/bottom zone
of > 40% of the document's pages); drop lines that are > 50% non-letters (page numbers, rules, logos);
de-hyphenate line-break hyphens; reflow wrapped lines into paragraphs; collapse whitespace.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from .extract import RawPage

REPEAT_SHARE = 0.4          # a header/footer line must appear on more than this share of the pages
MIN_PAGES_FOR_REPEATS = 5   # tiny documents have no running headers worth detecting
ZONE = 0.12                 # top/bottom share of the page height where headers/footers live
MAX_HEADER_CHARS = 160
NONLETTER_LIMIT = 0.5

_BULLET = re.compile(r"^\s*(?:[•●▪■◦○\-–—*]|\d{1,2}[.)]|[a-zA-Z][.)]\s|(?:step|session|chapter|worksheet)\b)", re.I)
_CTRL = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f-\u009f\ue000-\uf8ff\ufffd\u200b-\u200f\u2060\ufeff]")
_SENT_END = re.compile(r"[.:!?]['\")\]]?$")


def nfkc(text: str) -> str:
    """NFKC (fixes 'ﬁ'/'ﬃ' ligatures, nbsp, fancy digits) and removes control / private-use characters."""
    t = unicodedata.normalize("NFKC", text)
    t = _CTRL.sub("", t)
    return t.replace("\u00a0", " ")


_FILL = re.compile(r"(?:[_.·…\-–—=]\s?){4,}|_{2,}")


def squash(line: str) -> str:
    """Collapse whitespace and blank-to-fill-in runs ('Goal: ______') so form labels survive the letter filter."""
    return " ".join(_FILL.sub(" ", line).split())


def signature(line: str) -> str:
    """Line identity for header/footer matching: lower-case, digits -> '#', whitespace squashed."""
    return re.sub(r"\d+", "#", squash(nfkc(line)).lower())


def nonletter_ratio(line: str) -> float:
    chars = [c for c in line if not c.isspace()]
    if not chars:
        return 1.0
    return sum(1 for c in chars if not c.isalpha()) / len(chars)


def noise_share(text: str) -> float:
    """Share of non-space characters that are not letters (corpus metric 'noise ratio')."""
    return nonletter_ratio(text) if text.strip() else 0.0


def find_repeated_signatures(pages: list[RawPage]) -> set[str]:
    """Lines in the top/bottom zone of > REPEAT_SHARE of the pages (running headers, footers, page tags).

    Books often alternate headers (title on even pages, chapter on odd pages), so a line also counts when it
    covers more than REPEAT_SHARE of the odd pages or of the even pages."""
    if len(pages) < MIN_PAGES_FOR_REPEATS:
        return set()
    seen: Counter[tuple[str, int]] = Counter()          # (signature, page parity) -> pages
    parity_n = Counter(p.page % 2 for p in pages)
    for p in pages:
        sigs: set[str] = set()
        for b in p.blocks:
            if not (b.y1 <= p.height * ZONE or b.y0 >= p.height * (1 - ZONE)):
                continue
            for line in nfkc(b.text).splitlines():
                if line.strip() and len(line) <= MAX_HEADER_CHARS:
                    sigs.add(signature(line))
        seen.update((s, p.page % 2) for s in sigs)
    total: Counter[str] = Counter()
    for (sig, _), c in seen.items():
        total[sig] += c
    out = {sig for sig, c in total.items() if sig and c / len(pages) > REPEAT_SHARE}
    out |= {sig for (sig, par), c in seen.items() if sig and c / parity_n[par] > REPEAT_SHARE}
    return out


def _hyphen_vocab(pages: list[RawPage]) -> set[str]:
    """Compounds the document writes with a hyphen inside a line (kept hyphenated when a break splits them)."""
    hyph: set[str] = set()
    for p in pages:
        for b in p.blocks:
            for tok in nfkc(b.text).split():
                tok = tok.strip(".,;:!?()\"'[]").lower()
                if re.fullmatch(r"[a-z]+(?:-[a-z]+)+", tok):
                    hyph.add(tok)
    return hyph


_BREAK_HYPHEN = re.compile(r"([A-Za-z]{2,})-$")


def join_broken_word(prev: str, cur: str, hyphenated: set[str]) -> str | None:
    """If `prev` ends with a line-break hyphen and `cur` continues the word, return the merged line.

    The hyphen is dropped ('indi-' + 'viduals' -> 'individuals') unless the document writes that compound
    with a hyphen elsewhere ('low-' + 'intensity' stays 'low-intensity'). Returns None when no break."""
    m = _BREAK_HYPHEN.search(prev)
    nxt = re.match(r"([a-z]+)(.*)$", cur)
    if not m or not nxt:
        return None
    keep = f"{m.group(1)}-{nxt.group(1)}".lower() in hyphenated
    return prev[:-1] + ("-" if keep else "") + cur


def reflow(lines: list[str], hyphenated: set[str] | None = None) -> str:
    """Join wrapped lines of one text block into paragraph(s); keep list items and short lines on their own line."""
    if not lines:
        return ""
    hyphenated = hyphenated or set()
    maxlen = max(len(x) for x in lines)
    out: list[str] = [lines[0]]
    for prev, cur in zip(lines, lines[1:], strict=False):
        joined = join_broken_word(out[-1], cur, hyphenated)
        if joined is not None:
            out[-1] = joined
            continue
        new_item = bool(_BULLET.match(cur))
        short_end = bool(_SENT_END.search(prev)) and len(prev) < 0.7 * maxlen
        if new_item or short_end:
            out.append(cur)
        else:
            out[-1] = out[-1] + " " + cur
    return "\n".join(out)


@dataclass(frozen=True)
class CleanPage:
    page: int
    text: str            # paragraphs separated by blank lines
    raw_chars: int       # non-space characters before cleaning
    clean_chars: int     # non-space characters after cleaning
    raw_noise: float     # non-letter share of the non-space characters before cleaning
    clean_noise: float


def clean_page(page: RawPage, repeated: set[str], hyphenated: set[str] | None = None) -> CleanPage:
    raw_text = nfkc(page.text)
    paras: list[str] = []
    for b in page.blocks:
        kept: list[str] = []
        for line in nfkc(b.text).splitlines():
            line = squash(line)
            if not line or signature(line) in repeated or nonletter_ratio(line) > NONLETTER_LIMIT:
                continue
            kept.append(line)
        if kept:
            paras.append(reflow(kept, hyphenated))
    text = "\n\n".join(paras)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return CleanPage(
        page=page.page, text=text,
        raw_chars=len(re.sub(r"\s", "", raw_text)), clean_chars=len(re.sub(r"\s", "", text)),
        raw_noise=noise_share(raw_text), clean_noise=noise_share(text))


def clean_document(pages: list[RawPage]) -> list[CleanPage]:
    """Clean every page of one document (header/footer detection needs all its pages)."""
    repeated = find_repeated_signatures(pages)
    hyph = _hyphen_vocab(pages)
    return [clean_page(p, repeated, hyph) for p in pages]
