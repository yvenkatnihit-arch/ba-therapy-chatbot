"""Prompt files with front-matter and a version hash (PLAN 5.1)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from ..config import ROOT

PROMPT_DIR = ROOT / "prompts"


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    model_tier: str
    max_output_tokens: int
    text: str                    # static system text (no user data, no dates, no ids)

    @property
    def prompt_version(self) -> str:
        return f"{self.name}@{self.version}+{hashlib.sha256(self.text.encode()).hexdigest()[:8]}"

    def render(self, **kw: object) -> str:
        """Only static placeholders (e.g. max_words); never user data, so the prefix is cache-stable."""
        out = self.text
        for k, v in kw.items():
            out = out.replace("{" + k + "}", str(v))
        return out


@lru_cache(maxsize=None)
def load_prompt(name: str, directory: str | None = None) -> Prompt:
    raw = (Path(directory) if directory else PROMPT_DIR).joinpath(f"{name}.md").read_text(encoding="utf-8")
    if not raw.startswith("---"):
        raise ValueError(f"prompt {name} lacks front-matter")
    _, fm, body = raw.split("---", 2)
    meta = yaml.safe_load(fm)
    return Prompt(name=name, version=int(meta["version"]), model_tier=meta["model_tier"],
                  max_output_tokens=int(meta.get("max_output_tokens", 1024)), text=body.strip())
