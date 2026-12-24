"""Code renders labels, citations and the disclaimer. The LLM never writes them (PLAN 5)."""
from __future__ import annotations

import re
from datetime import date

from ..types import BAHit

DISCLAIMER = "I'm a BA coaching assistant, not a therapist."
NOT_FOUND_LINE = "I couldn't find this in the BA materials I have."
PARTIAL_LINE = "The BA materials I have don't cover this exactly, so this is the closest general guidance."   # D58
CLARIFY_LINE = "I wasn't sure when that was, could you tell me the date?"
FOOTER_START = "If you ever feel unsafe"          # templates.contacts_footer

# D61: the not-found / partial lines answer a request. A statement ("this commute is killing me") is not one.
_ASKS = re.compile(r"\?|\b(how|what|why|which|when|where|tips?|ideas?|advice|suggest\w*|recommend\w*|can you|could you"
                   r"|should i|help me|explain|tell me|show me)\b", re.I)


def asks_for_guidance(text: str) -> bool:
    """True when the message asks something (a question mark or a request word). Decided in code."""
    return bool(_ASKS.search(text or ""))


def coach_words(rendered_json: str | None, content: str) -> str:
    """What the coach itself said in a stored reply: the composer's segments without the lines code adds
    (disclaimer, contacts footer, not-found, clarify) and without the rendered labels. Used when the user asks
    what the coach suggested earlier (D47); labels are rebuilt by code, so stored ones are never reused."""
    import json
    try:
        segs = json.loads(rendered_json) if rendered_json else None
    except ValueError:
        segs = None
    if not segs:
        texts = [content]
    else:
        texts = [s.get("text", "") for s in segs if not s.get("code")]
    keep = [t for t in texts if t and t not in (NOT_FOUND_LINE, PARTIAL_LINE, CLARIFY_LINE)
            and not t.startswith(DISCLAIMER) and not t.startswith(FOOTER_START)]
    out = re.sub(r"\s*\[(?:BA guide|User record|Chat|Guardrail)[^\]]*\]", "", " ".join(keep))
    return re.sub(r"\s{2,}", " ", out).strip()


def ba_label(h: BAHit) -> str:
    return f"[BA guide: {h.doc_label}, p.{h.page}]"


_ID_GROUP = re.compile(r"\s*[(\[]\s*(?:ids?:?\s*)?[SRC]\d{1,2}(?:\s*(?:,|and|&)\s*[SRC]\d{1,2})*\s*[)\]]", re.I)


def strip_source_ids(text: str) -> str:
    """Remove raw source ids the composer sometimes writes into the text ("(C2)", "(R2, C1)", "[S1]"). Ids belong
    in source_ids; the user sees only the labels code renders. Only bracketed id groups are touched."""
    out = _ID_GROUP.sub("", text)
    return re.sub(r"\s+([.,;:!?])", r"\1", re.sub(r"[ \t]{2,}", " ", out)).strip()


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
        segs.append({"text": " ".join(extras), "labels": [], "source_ids": [], "code": True})
        text = f"{text}\n\n" + "\n".join(extras)
    return segs, text


def guardrail_label() -> str:
    return "[Guardrail]"
