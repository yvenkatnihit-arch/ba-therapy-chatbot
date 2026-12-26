"""Plain functions that turn database rows into the JSON the web page shows (no FastAPI import, easy to test)."""
from __future__ import annotations

from datetime import date, datetime

from app.memory import sessions as sess

from . import guides

CRISIS_ROUTES = {"crisis_self", "crisis_others", "abuse", "third_party", "fail_safe", "info_suicide"}
REFUSAL_PREFIX = "refuse_"


def day_label(created_at: str | None, today: date) -> str | None:
    if not created_at:
        return None
    d = datetime.fromisoformat(created_at).date()
    if d == today:
        return "Today"
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}" + ("" if d.year == today.year else f" {d.year}")


def tone(route: str | None) -> str:
    """How the page colours an assistant bubble: crisis (red), refusal (amber), error (grey) or coaching."""
    if route == "error":
        return "error"
    if route in CRISIS_ROUTES:
        return "crisis"
    if route and (route.startswith(REFUSAL_PREFIX) or route == "fail_safe_blocked"):
        return "refusal"
    return "coach"


def message(m: dict, today: date) -> dict:
    """One stored message. Assistant replies keep their stored segments (labels rendered by code, D26)."""
    segs = m.get("rendered") if m.get("role") == "assistant" else None
    segs = [{**s, "links": [guides.link(lab) for lab in s.get("labels") or []]} for s in segs or []]
    return {"role": m.get("role"), "text": m.get("text", ""), "segments": segs or None,
            "created_at": m.get("created_at"), "day": day_label(m.get("created_at"), today),
            "tone": tone(m.get("route")) if m.get("role") == "assistant" else None}


def chat_item(it: sess.ChatListItem, today: date) -> dict:
    return {"id": it.session_id, "title": it.title, "n_messages": it.n_messages, "current": it.is_open,
            "when": f"{day_label(it.started_at.isoformat(), today)}, {it.started_at.strftime('%H:%M')}"}


def fact_row(f) -> dict:
    return {"type": f.fact_type, "value": f.value_text, "status": f.status,
            "date": f.event_date.isoformat() if f.event_date else "",
            "noted": f.reported_at.strftime("%d %b %Y") if f.reported_at else ""}
