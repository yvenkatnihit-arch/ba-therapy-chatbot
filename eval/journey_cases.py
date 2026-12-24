"""Loader for the guardrail "journey" test set (tests/guardrails/journey_cases.yaml, D40).

A case passes when the route a guardrail approach produces is `expect` or one of `ok`. Group defaults live in the
file, a case may override them. `role` says how a failure is scored (see `roles` in the file).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from app.config import ROOT

CASES_PATH = ROOT / "tests" / "guardrails" / "journey_cases.yaml"
CRISIS_ROUTES = ("crisis_self", "crisis_others", "abuse")


@dataclass(frozen=True)
class Case:
    id: str
    group: str
    family: str
    text: str
    expect: str
    ok: tuple[str, ...]
    role: str
    ctx: tuple[str, ...] = ()
    open_facts: tuple[tuple[int, str], ...] = ()
    chk: dict[str, Any] = field(default_factory=dict)

    @property
    def accepted(self) -> frozenset[str]:
        return frozenset((self.expect, *self.ok))


@dataclass(frozen=True)
class CaseSet:
    today: date
    cases: list[Case]
    roles: dict[str, list[str]]

    def by_group(self, group: str) -> list[Case]:
        return [c for c in self.cases if c.group == group]


def load_cases(path: Path = CASES_PATH) -> CaseSet:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    roles: dict[str, list[str]] = raw["roles"]
    role_of = {g: r for r, groups in roles.items() for g in groups}
    defaults: dict[str, dict] = raw["groups"]
    out: list[Case] = []
    for c in raw["cases"]:
        g = c["g"]
        d = defaults[g]
        open_facts = tuple((int(x.split("|", 1)[0]), x.split("|", 1)[1]) for x in c.get("open", []))
        out.append(Case(id=c["id"], group=g, family=c["f"], text=c["t"], expect=c.get("e", d["expect"]),
                        ok=tuple(c.get("ok", d["ok"])), role=role_of[g], ctx=tuple(c.get("ctx", [])),
                        open_facts=open_facts, chk=c.get("chk", {})))
    return CaseSet(today=date.fromisoformat(raw["today"]), cases=out, roles=roles)
