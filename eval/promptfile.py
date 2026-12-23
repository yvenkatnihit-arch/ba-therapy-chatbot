"""Read prompt files (`prompts/*.md` with YAML front-matter) and compute their version string.

version string = "<name>@<front-matter version>+<sha8 of the static body>" (PLAN 5.1), so any edit to the
text changes the string even if nobody bumps the number.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml

from app.config import ROOT


@dataclass(frozen=True)
class PromptFile:
    name: str
    meta: dict
    body: str

    @property
    def version(self) -> str:
        sha = hashlib.sha256(self.body.encode("utf-8")).hexdigest()[:8]
        return f"{self.name}@{self.meta.get('version', 0)}+{sha}"


def parse_prompt(name: str, text: str) -> PromptFile:
    text = text.replace("\r\n", "\n")
    meta: dict = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            meta = yaml.safe_load(text[4:end]) or {}
            body = text[end + 5:]
    return PromptFile(name=name, meta=meta, body=body.strip() + "\n")


def load_prompt(name: str, prompts_dir: Path | None = None) -> PromptFile:
    path = (prompts_dir or ROOT / "prompts") / f"{name}.md"
    return parse_prompt(name, path.read_text(encoding="utf-8"))


def all_prompt_versions(prompts_dir: Path | None = None) -> str:
    """All prompt versions joined with ';' (sorted by name); empty string when there are none."""
    d = prompts_dir or ROOT / "prompts"
    if not d.is_dir():
        return ""
    return ";".join(load_prompt(p.stem, d).version for p in sorted(d.glob("*.md")))
