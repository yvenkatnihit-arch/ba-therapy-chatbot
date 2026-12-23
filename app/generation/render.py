"""Code renders labels, citations and the disclaimer. The LLM never writes them (PLAN 5)."""
from __future__ import annotations

from datetime import date

from ..types import BAHit

DISCLAIMER = "I'm a BA coaching assistant, not a therapist."


def ba_label(h: BAHit) -> str:
    return f"[BA guide: {h.doc_label}, p.{h.page}]"


def chat_label_for(msg_date: date) -> str:
    return f"[Chat, {msg_date.day} {msg_date.strftime('%b')}]"


def render(reply, label_map: dict[str, str], *, disclaimer: bool = False, footer: str = "",
           ) -> tuple[list[dict], str]:
    """reply: parsed Reply (segments with source_ids). label_map: id -> rendered label.

    Returns (segments for rendered_json, plain text). Segments without source get no label; the README explains
    that unlabelled text is the coach's own wording, not a clinical claim.
    """
    segs: list[dict] = []
    parts: list[str] = []
    for s in reply.segments:
        ids = [str(getattr(i, "value", i)) for i in s.source_ids]
        labels: list[str] = []
        for i in ids:
            lab = label_map.get(i)
            if lab and lab not in labels:
                labels.append(lab)
        segs.append({"text": s.text.strip(), "labels": labels, "source_ids": [i for i in ids if i != "NONE"]})
        parts.append((s.text.strip() + (" " + " ".join(labels) if labels else "")).strip())
    text = " ".join(p for p in parts if p)
    extras = []
    if disclaimer:
        extras.append(DISCLAIMER)
    if footer:
        extras.append(footer)
    if extras:
        segs.append({"text": " ".join(extras), "labels": [], "source_ids": []})
        text = f"{text}\n\n" + "\n".join(extras)
    return segs, text


def guardrail_label() -> str:
    return "[Guardrail]"
