"""Turn stored segments into Streamlit markdown with coloured label badges (testable, no Streamlit import)."""
from __future__ import annotations

import re

_COLOURS = (("BA guide", "blue"), ("User record", "green"), ("Chat", "orange"), ("Guardrail", "red"))


def badge(label: str) -> str:
    inner = label.strip().strip("[]")
    colour = next((c for key, c in _COLOURS if inner.startswith(key)), "gray")
    inner = re.sub(r"[\[\]]", "", inner)
    return f":{colour}-badge[{inner}]"


def segments_markdown(segments: list[dict]) -> str:
    parts = []
    for s in segments:
        text = s.get("text", "").strip()
        labels = " ".join(badge(lab) for lab in s.get("labels", []))
        parts.append(f"{text} {labels}".strip())
    return "\n\n".join(p for p in parts if p)
