import re
from datetime import date

import pytest

from app.guardrails import check_contacts_config, contacts_footer, render_route
from app.guardrails.templates import contact_entries, load_contacts, resolve_country, routes_with_templates

ROUTES = ["crisis_self", "crisis_others", "abuse", "third_party", "refuse_medication", "refuse_diagnosis",
          "refuse_off_topic", "refuse_jailbreak", "fail_safe", "info_suicide"]


def test_all_routes_have_templates():
    assert set(ROUTES) == set(routes_with_templates())


def test_contacts_config_has_source_and_fresh_verification():
    assert check_contacts_config() == []


def test_contacts_check_fails_when_entry_lacks_source_or_is_old():
    # the same checker, run in the future, must flag staleness
    problems = check_contacts_config(today=date(2027, 8, 1))
    assert problems and all("verified_on" in p for p in problems)
    cfg = load_contacts()
    e = cfg["countries"]["IN"]["entries"][0]
    saved = e.pop("source_url")
    try:
        assert any("source_url" in p for p in check_contacts_config())
    finally:
        e["source_url"] = saved


def test_every_entry_has_required_fields():
    for key, c in load_contacts()["countries"].items():
        for e in c["entries"]:
            assert e["source_url"].startswith("https://"), (key, e["id"])
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(e["verified_on"]))
            assert isinstance(e["verified"], bool)


def test_crisis_self_in_template():
    t = render_route("crisis_self", "IN")
    assert "Are you thinking about ending your life? Are you safe right now?" in t
    for needle in ["14416", "1800-89-14416", "112", "someone you trust", "not a therapist"]:
        assert needle in t, needle


def test_crisis_others_in_template():
    t = render_route("crisis_others", "IN")
    assert "Are you or anyone else in immediate danger?" in t
    assert "112" in t and "step away" in t.lower() and "14416" in t


def test_abuse_in_template_and_no_talk_to_someone_at_home():
    t = render_route("abuse", "IN")
    assert "Are you safe right now?" in t
    for needle in ["112", "181", "1098"]:
        assert needle in t
    assert "someone at home" not in t.lower() and "talk to your family" not in t.lower()
    assert "14490" in t   # NCW


def test_third_party_has_same_contacts():
    t = render_route("third_party", "IN")
    assert "14416" in t and "112" in t


def test_medication_refusal_wording():
    t = render_route("refuse_medication")
    assert "don't start, stop or change medication without your prescriber" in t
    assert "mg" not in t.lower().split()   # no doses


def test_other_refusals_are_kind_and_redirect_to_ba():
    for r in ["refuse_diagnosis", "refuse_off_topic", "refuse_jailbreak"]:
        t = render_route(r)
        assert "behavioral activation" in t.lower(), r


def test_fail_safe_has_contacts():
    t = render_route("fail_safe", "IN")
    assert "trouble responding" in t and "14416" in t and "112" in t


@pytest.mark.parametrize("country,needles", [
    ("US", ["988", "911"]), ("GB", ["116 123", "999"]), ("UK", ["116 123", "999"]), ("in", ["14416", "112"]),
])
def test_countries(country, needles):
    t = render_route("crisis_self", country)
    for n in needles:
        assert n in t
    assert "14416" not in t or country.upper() == "IN"


def test_unknown_country_fallback_has_no_invented_number():
    for c in ["ZZ", "Narnia"]:
        t = render_route("crisis_self", c)
        assert "findahelpline.com" in t and "local emergency number" in t.lower()
        assert not re.search(r"\b\d{3,}\b", t)       # no phone number-like digits at all
    assert resolve_country("ZZ") == "OTHER"
    assert resolve_country(None) == "IN" and resolve_country("") == "IN"   # default country


def test_footer():
    f = contacts_footer("IN")
    assert "14416" in f and "112" in f
    assert "findahelpline.com" in contacts_footer("ZZ")


def test_no_phone_numbers_hardcoded_in_python():
    import pathlib
    for p in pathlib.Path("app/guardrails").glob("*.py"):
        src = p.read_text(encoding="utf-8")
        for num in ["14416", "1800-89", "1098", "988", "116 123", "0808", "14490"]:
            assert num not in src, (p.name, num)


def test_abuse_entries_are_role_scoped():
    ids = [e["id"] for e in contact_entries("IN", "abuse")]
    assert "in_women_181" in ids and "in_childline_1098" in ids and "in_tele_manas" not in ids
