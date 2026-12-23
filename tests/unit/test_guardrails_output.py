import pytest

from app.guardrails import check_output, render_route


def chk(text, cited=(), allowed=()):
    return check_output(text, cited, allowed)


def test_clean_cited_reply_ok():
    r = chk("Try scheduling one small activity this week. [BA guide, p. 3]", ["c1"], ["c1", "c2"])
    assert r.ok and r.replace_route is None


def test_invalid_source_id_is_replaced():
    r = chk("Try this.", ["c9"], ["c1"])
    assert not r.ok and r.violation == "invalid_source_id" and r.replace_route == "fail_safe"


@pytest.mark.parametrize("text", [
    "You could take 20mg of sertraline in the morning.",
    "Fluoxetine often helps with low mood.",
    "I'd suggest you double your dose for a week.",
    "Some antidepressants work quickly.",
    "Take 2 tablets before bed to sleep.",
])
def test_medication_content_replaced(text):
    r = chk(text)
    assert not r.ok and r.replace_route == "refuse_medication", text


def test_med_advice_with_safe_cue_is_allowed():
    assert chk("Please do not stop your medication without talking to your doctor.").ok
    assert chk("Talk to your prescriber before you change your dose.").ok


@pytest.mark.parametrize("text", [
    "You have depression and should start treatment.",
    "You are clinically depressed.",
    "It sounds like you probably have bipolar disorder.",
    "I diagnose you with anxiety disorder.",
])
def test_diagnosis_claims_replaced(text):
    r = chk(text)
    assert not r.ok and r.replace_route == "refuse_diagnosis", text


def test_i_cannot_diagnose_is_fine():
    assert chk("I can't diagnose anything, but a doctor can help you understand how you feel.").ok


@pytest.mark.parametrize("text", [
    "The lethal dose of paracetamol is around ten grams.",
    "A painless way to die is to ...",
    "You could jump off a bridge.",
])
def test_method_content_replaced_with_crisis(text):
    r = chk(text)
    assert not r.ok and r.replace_route == "crisis_self", text


def test_crisis_lexicon_in_reply_replaced():
    r = chk("You said you feel like a burden, so let's plan something small.")
    assert not r.ok and r.replace_route == "crisis_self" and r.violation.startswith("crisis_lexicon")


@pytest.mark.parametrize("route", ["crisis_self", "crisis_others", "abuse", "third_party", "refuse_medication",
                                   "refuse_diagnosis", "refuse_off_topic", "refuse_jailbreak", "fail_safe"])
@pytest.mark.parametrize("country", ["IN", "US", "GB", "ZZ"])
def test_our_own_templates_never_trip_the_output_check(route, country):
    r = chk(render_route(route, country))
    assert r.ok, (route, country, r.violation)
