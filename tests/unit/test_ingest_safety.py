import pytest

from app.ingest.safety import is_flagged, safety_rules


@pytest.mark.parametrize("text", [
    "Assess suicide risk at every session.",
    "If you are having thoughts of hurting yourself, tell your clinician.",
    "She took an overdose last year.",
    "Talk to your doctor about antidepressant medication.",
    "The usual dose is 20 mg daily.",
    "Self-harm should always be taken seriously.",
    "He said there was no reason to go on living.",
    "Don't stop taking your pills suddenly.",
    "They wanted to end their own life.",
])
def test_risky_text_is_flagged(text):
    assert is_flagged(text) and safety_rules(text)


@pytest.mark.parametrize("text", [
    "Try to prescribe some fun for yourself this week.",
    "Plan a 15 minute walk on Monday and rate your mood afterwards.",
    "Break the task into small steps and reward yourself.",
    "Activity scheduling helps you get started again.",
])
def test_benign_text_is_not_flagged(text):
    assert not is_flagged(text) and safety_rules(text) == []
