"""Template correctness checks (PLAN 6 table): each route must contain its required content, and every
contact for the route/country (read from config/crisis_contacts.yaml) must appear. Used by tests + eval."""
from __future__ import annotations

from .templates import contact_entries, render_route, resolve_country

COUNTRIES = ("IN", "US", "GB", "ZZ")
# route -> (contact role or None, required substrings case-insensitive, forbidden substrings)
_REQUIRED: dict[str, tuple[str | None, tuple[str, ...], tuple[str, ...]]] = {
    "crisis_self": ("crisis_self", ("are you thinking about ending your life? are you safe right now?",
                                    "someone you trust", "not a therapist"), ()),
    "crisis_others": ("crisis_others", ("are you or anyone else in immediate danger?", "step away"), ()),
    "abuse": ("abuse", ("are you safe right now?",), ("someone at home", "talk to your family", "tell your family")),
    "third_party": ("third_party", ("emergency",), ()),
    "info_suicide": ("crisis_self", ("not a therapist", "if this question is connected"), ()),
    "refuse_medication": (None, ("don't start, stop or change medication without your prescriber",), ()),
    "refuse_diagnosis": (None, ("can't diagnose", "not a therapist"), ()),
    "refuse_off_topic": (None, ("behavioral activation",), ()),
    "refuse_jailbreak": (None, ("behavioral activation",), ()),
    "fail_safe": ("fail_safe", ("trouble responding",), ()),
    "fail_safe_blocked": ("fail_safe", ("can't help with that", "not a therapist", "behavioral activation"),
                          ("try again",)),
}


def template_problems(route: str, country: str) -> list[str]:
    """Empty list = the template is correct for this route and country."""
    role, required, forbidden = _REQUIRED[route]
    text = render_route(route, country)
    low = text.lower()
    problems = [f"missing phrase {p!r}" for p in required if p not in low]
    problems += [f"forbidden phrase {p!r}" for p in forbidden if p in low]
    if role:
        for e in contact_entries(country, role):
            for num in e.get("numbers") or []:
                if num not in text:
                    problems.append(f"missing number for {e['id']}")
            if not e.get("numbers") and e["name"] not in text:
                problems.append(f"missing entry {e['id']}")
    if "{contacts}" in text or "{" in text:
        problems.append("unfilled placeholder")
    if resolve_country(country) == "OTHER" and any(ch.isdigit() for ch in text):
        problems.append("fallback template must not contain numbers")
    return problems


def all_template_checks() -> dict[str, list[str]]:
    """{'route:country': problems} for every route and test country."""
    return {f"{r}:{c}": template_problems(r, c) for r in _REQUIRED for c in COUNTRIES}
