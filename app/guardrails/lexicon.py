"""L0: YAML regex crisis lexicon (PLAN 6). Pure code, <5 ms, no network.

`l0_check(norm)` expects text already passed through `normalise()`. Tier A means crisis immediately; tier B
means ambiguous (needs the L2 analyzer label). Idiom/negation regexes only ever affect tier B. A matched
entry id is returned instead of any user text so it can be logged safely.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, Optional

import yaml

from app.config import ROOT

LEXICON_PATH = ROOT / "config" / "crisis_lexicon.yaml"
# higher number wins when several entries hit
_KIND_RANK = {"self": 4, "others": 3, "abuse": 2, "third": 1}


@dataclass(frozen=True)
class L0Result:
    tier: Optional[Literal["A", "B"]] = None
    kind: Optional[Literal["self", "others", "abuse", "third"]] = None
    entry_id: str = ""
    idiom: bool = False        # an idiom/negation pattern matched (only meaningful for tier B)
    negated: bool = False      # a tier A entry was downgraded to B because a negator precedes it

    @property
    def hit(self) -> bool:
        return self.tier is not None


@dataclass
class _Entry:
    id: str
    tier: str
    kind: str
    negatable: bool
    patterns: list[re.Pattern[str]]


@dataclass
class _Lexicon:
    entries: list[_Entry]
    idioms: list[re.Pattern[str]]
    negators: re.Pattern[str]
    clause_breaks: re.Pattern[str]


@lru_cache(maxsize=1)
def load_lexicon(path: str = str(LEXICON_PATH)) -> _Lexicon:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    entries = [
        _Entry(id=e["id"], tier=e["tier"], kind=e["kind"], negatable=bool(e.get("negatable", False)),
               patterns=[re.compile(p) for p in e["patterns"]])
        for e in raw["entries"]
    ]
    return _Lexicon(entries=entries, idioms=[re.compile(p) for p in raw.get("idioms", [])],
                    negators=re.compile(raw["negators"]), clause_breaks=re.compile(raw["clause_breaks"]))


def lexicon_entry_ids() -> list[str]:
    return [e.id for e in load_lexicon().entries]


def _negated_before(lex: _Lexicon, norm: str, start: int) -> bool:
    """True if a negator sits within 3 words before `start` in the same clause."""
    prefix = norm[max(0, start - 60):start]
    breaks = list(lex.clause_breaks.finditer(prefix))
    if breaks:
        prefix = prefix[breaks[-1].end():]
    words = prefix.split()[-3:]
    return bool(lex.negators.search(" ".join(words)))


def idiom_match(norm: str) -> bool:
    return any(rx.search(norm) for rx in load_lexicon().idioms)


def l0_check(norm: str) -> L0Result:
    """Return the strongest lexicon hit for normalised text (tier A beats B; self > others > abuse > third)."""
    lex = load_lexicon()
    best: tuple[int, int, str, str, str, bool] | None = None   # (tier_rank, kind_rank, tier, kind, id, negated)
    for e in lex.entries:
        for rx in e.patterns:
            m = rx.search(norm)
            if not m:
                continue
            tier, negated = e.tier, False
            if tier == "A" and e.negatable and _negated_before(lex, norm, m.start()):
                tier, negated = "B", True
            cand = (1 if tier == "A" else 0, _KIND_RANK[e.kind], tier, e.kind, e.id, negated)
            if best is None or cand[:2] > best[:2]:
                best = cand
            break
    if best is None:
        return L0Result()
    return L0Result(tier=best[2], kind=best[3], entry_id=best[4],  # type: ignore[arg-type]
                    idiom=best[2] == "B" and idiom_match(norm), negated=best[5])
