"""Raw source ids never reach the user (found 2026-12-24: "(C2)", "(R2, C1)" written into a reply's text)."""
import pytest

from app.generation.render import strip_source_ids


@pytest.mark.parametrize("raw, clean", [
    ("Last week you mentioned feeling tired all the time (C2) and aimed for a walk (R2, C1), which you skipped (R1).",
     "Last week you mentioned feeling tired all the time and aimed for a walk, which you skipped."),
    ("Start small [S1].", "Start small."),
    ("You did it (ids: R1 and C2).", "You did it."),
    ("A walk counts (S3 & S4) as activity.", "A walk counts as activity."),
])
def test_bracketed_source_ids_are_removed(raw, clean):
    assert strip_source_ids(raw) == clean


@pytest.mark.parametrize("text", [
    "Plan A (Saturday) stays.", "Your score (C2 level) is fine.", "We met in room S12.", "Mood 4/10 (better).",
    "I value walking (it clears my head).",
])
def test_normal_brackets_and_words_are_untouched(text):
    assert strip_source_ids(text) == text
