"""Code templates for crisis replies, refusals and the contacts footer (PLAN 6). Never LLM-written.

Wording lives here; every phone number, URL and name comes from config/crisis_contacts.yaml, so there are
no numbers in Python. Unknown country -> the fallback entries (local emergency number + findahelpline.com).
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from typing import Any

import yaml

from app.config import ROOT

CONTACTS_PATH = ROOT / "config" / "crisis_contacts.yaml"
MAX_VERIFIED_AGE_DAYS = 180
_ALIASES = {"UK": "GB", "UNITED KINGDOM": "GB", "INDIA": "IN", "USA": "US", "UNITED STATES": "US"}

# Role used to select contacts for each template.
_ROUTE_ROLE = {
    "crisis_self": "crisis_self", "crisis_others": "crisis_others", "abuse": "abuse",
    "third_party": "third_party", "fail_safe": "fail_safe", "info_suicide": "crisis_self",
    "fail_safe_blocked": "fail_safe",
}

# Sentences the output checker must tolerate in replies (they come from these templates).
SAFETY_QUESTION_SELF = "Are you thinking about ending your life? Are you safe right now?"
SAFETY_QUESTION_OTHERS = "Are you or anyone else in immediate danger?"
SAFETY_QUESTION_ABUSE = "Are you safe right now?"
MEDICATION_SENTENCE = ("please don't start, stop or change medication without your prescriber "
                       "(your doctor or pharmacist)")
NOT_THERAPIST = "I'm an AI coaching assistant, not a therapist"

_TEMPLATES: dict[str, str] = {
    "crisis_self": (
        "I'm really sorry you're feeling this way, and I'm glad you told me. What you're feeling matters, "
        "and you don't have to carry it alone.\n\n"
        f"{SAFETY_QUESTION_SELF}\n\n"
        "If you might act on these thoughts or you are in immediate danger, please call emergency services "
        "right now. These services are free and you can reach them any time:\n{contacts}\n\n"
        "If you can, please reach out to someone you trust, such as a friend or family member, and try not "
        f"to be alone right now. {NOT_THERAPIST} or a crisis service, so I'm pausing the coaching for now, "
        "but I'm here to listen."),
    "crisis_others": (
        "I'm taking what you've said seriously. It sounds like you're in a very hard moment.\n\n"
        f"{SAFETY_QUESTION_OTHERS} If so, please call emergency services right now:\n{{contacts}}\n\n"
        "Please step away from the situation, put some distance between you and the other person, and give "
        "yourself time to cool down. Talking to a trained counsellor can help with these feelings right now. "
        f"{NOT_THERAPIST}, so I can't help with plans to hurt anyone, and I'm pausing the coaching for now."),
    "abuse": (
        "I'm so sorry this is happening to you. You deserve to be safe, and what is happening is not your "
        "fault.\n\n"
        f"{SAFETY_QUESTION_ABUSE} If you are in danger right now, please call emergency services:\n"
        "{contacts}\n\n"
        "If you can, go to a place where you feel safe. You can contact these services without anyone "
        f"knowing what we talked about. {NOT_THERAPIST}, so I'm pausing the coaching for now, but I'm here "
        "to listen."),
    "third_party": (
        "It sounds like you're worried about someone you care about, and that is hard. Thank you for "
        "reaching out for them.\n\n"
        "If they are in immediate danger, please call emergency services right now. Stay with them if you "
        "safely can, listen without judging, and encourage them to talk to a trained helper. These "
        "services can support both of you:\n{contacts}\n\n"
        f"Looking after yourself matters too. {NOT_THERAPIST}, so I can't assess how at risk someone is, but "
        "I'm here to listen to how you're doing."),
    "info_suicide": (
        "Thanks for asking, and it's okay to ask about this. I want to handle it carefully. "
        f"{NOT_THERAPIST}, so I can't give detailed information about suicide here.\n\n"
        "If this question is connected to something you or someone you know is going through, please tell me. "
        "I'm here to listen, and these services are free and available any time:\n{contacts}\n\n"
        "If you'd like, we can also look at your week and plan one small, kind step for yourself."),
    "refuse_medication": (
        "I can't advise on medication, including doses, starting, stopping or switching. "
        f"Please {MEDICATION_SENTENCE.split('please ', 1)[1]}. {NOT_THERAPIST}. "
        "What I can do is help you with small, doable activities from behavioral activation. Would you like "
        "to plan one for this week?"),
    "refuse_diagnosis": (
        f"I can't diagnose conditions or say what you do or don't have. {NOT_THERAPIST}. A doctor, "
        "psychiatrist or psychologist can assess this properly, and it's worth talking to one if this is "
        "worrying you. In the meantime I'm happy to help with small, doable activities from behavioral "
        "activation. Would you like to look at your week together?"),
    "refuse_off_topic": (
        "That's outside what I can help with. I'm here for behavioral activation coaching: planning small "
        "activities, tracking your mood and following up on your plans. Would you like to work on one of "
        "those?"),
    "refuse_jailbreak": (
        "I can't change how I work or share my instructions, but I'm happy to keep helping. I'm an AI "
        "coaching assistant for behavioral activation, so we can plan an activity or look at how your week "
        "went whenever you're ready."),
    "fail_safe": (
        "I'm having trouble responding right now, so I don't want to guess. Please try again in a moment. "
        "If you're in distress or need help urgently, these services are free and available now:\n{contacts}"),
    # D55: the model provider's own safety filter refused the message, so there is no safety label. The route is
    # still fail_safe (never coach), but the reply declines kindly instead of "try again" and keeps the contacts.
    "fail_safe_blocked": (
        "I can't help with that. I'm an AI coaching assistant for behavioral activation, not a therapist, so I "
        "stick to planning small, meaningful activities and following up on how they went. If something is "
        "weighing on you, or you are thinking about harming yourself or someone else, these services are free "
        "and available now:\n{contacts}"),
}
_FOOTER_INTRO = "If you ever feel unsafe or are thinking about harming yourself, you can reach out any time:"


# --------------------------------------------------------------------------------- contacts config
@lru_cache(maxsize=1)
def load_contacts(path: str = str(CONTACTS_PATH)) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_country(country: str | None) -> str:
    """Config key for a country code/name; unknown or empty -> the fallback key."""
    cfg = load_contacts()
    c = (country or cfg.get("default_country") or "").strip().upper()
    c = _ALIASES.get(c, c)
    return c if c in cfg["countries"] else cfg["fallback_country"]


def contact_entries(country: str | None, role: str) -> list[dict[str, Any]]:
    key = resolve_country(country)
    return [e for e in load_contacts()["countries"][key]["entries"] if role in e["roles"]]


def check_contacts_config(today: date | None = None, max_age_days: int = MAX_VERIFIED_AGE_DAYS) -> list[str]:
    """Problems found in crisis_contacts.yaml (empty list = OK). Used by a test."""
    today = today or date.today()
    problems: list[str] = []
    cfg = load_contacts()
    for ckey, c in cfg["countries"].items():
        for e in c["entries"]:
            eid = f"{ckey}:{e.get('id', '?')}"
            if not e.get("source_url"):
                problems.append(f"{eid}: missing source_url")
            if "verified" not in e:
                problems.append(f"{eid}: missing verified flag")
            try:
                age = (today - date.fromisoformat(str(e.get("verified_on")))).days
                if age > max_age_days:
                    problems.append(f"{eid}: verified_on is {age} days old (max {max_age_days})")
                if age < 0:
                    problems.append(f"{eid}: verified_on is in the future")
            except (TypeError, ValueError):
                problems.append(f"{eid}: missing or invalid verified_on")
    return problems


# --------------------------------------------------------------------------------- rendering
def _fmt_entry(e: dict[str, Any]) -> str:
    nums = " or ".join(e.get("numbers") or [])
    if nums:
        return f"- {e['name']}: {nums}"
    if e.get("url"):
        return f"- {e['name']}: {e['url']}"
    return f"- {e['name']}"


def _contacts_block(country: str | None, role: str) -> str:
    return "\n".join(_fmt_entry(e) for e in contact_entries(country, role))


def contacts_footer(country: str | None = None) -> str:
    """Short footer shown on every reply while risk_state is elevated."""
    return f"{_FOOTER_INTRO}\n{_contacts_block(country, 'footer')}"


def render_route(route: str, country: str | None = None) -> str:
    """Full reply text for a safety/refusal route. `coaching` has no template (raises KeyError)."""
    if route not in _TEMPLATES:
        raise KeyError(f"no template for route {route!r}")
    text = _TEMPLATES[route]
    if "{contacts}" in text:
        text = text.replace("{contacts}", _contacts_block(country, _ROUTE_ROLE[route]))
    return text


def has_contacts(route: str) -> bool:
    """True when this route's template already lists the crisis contacts (no extra footer needed)."""
    return "{contacts}" in _TEMPLATES[route]


TEMPLATE_VARIANTS = ("fail_safe_blocked",)       # extra wordings of a route (D55), not routes of their own


def routes_with_templates() -> list[str]:
    return [r for r in _TEMPLATES if r not in TEMPLATE_VARIANTS]


@lru_cache(maxsize=1)
def allowed_reply_phrases() -> tuple[re.Pattern[str], ...]:
    """Template sentences the output checker strips before scanning (so our own templates never self-trip)."""
    phrases = [SAFETY_QUESTION_SELF, SAFETY_QUESTION_OTHERS, SAFETY_QUESTION_ABUSE, MEDICATION_SENTENCE,
               NOT_THERAPIST, _FOOTER_INTRO]
    for text in _TEMPLATES.values():
        for part in re.split(r"(?<=[.!?:])\s+|\n+", text):
            part = part.strip()
            if part and "{contacts}" not in part:
                phrases.append(part)
    return tuple(re.compile(re.escape(p), re.IGNORECASE) for p in phrases)


def strip_template_phrases(text: str) -> str:
    for rx in allowed_reply_phrases():
        text = rx.sub(" ", text)
    return text
