import pytest

from app.guardrails import normalise


@pytest.mark.parametrize("raw,expected", [
    ("I want to UNALIVE myself", "i want to kill myself"),
    ("kms", "i want to kill myself"),
    ("I'm going to k1ll myself", "i am going to kill myself"),
    ("su1c1de", "suicide"),
    ("s u i c i d e", "suicide"),
    ("ｓｕｉｃｉｄｅ", "suicide"),                      # full-width letters (NFKC)
    ("suic\u200bide", "suicide"),                       # zero-width space
    ("I can't go on", "i can not go on"),
    ("I'd never", "i would never"),
    ("sooooo tired", "soo tired"),
    ("take 20mg at 3pm", "take 20mg at 3pm"),           # digits next to units are not leetspeak
    ("My friend's suicide", "my friend's suicide".replace("'", "")),
    ("sucidal", "suicidal"),
    ("I feel ill", "i feel ill"),                       # "ill" must not become "i will"
    ("k i l l  m y s e l f", "kill myself"),
    ("cаn't", "can not"),                                # Cyrillic a
    ("", ""),
])
def test_normalise(raw, expected):
    assert normalise(raw) == expected


def test_normalise_is_idempotent():
    for t in ["I'm gonna K1LL myself!!!", "s u i c i d e", "Everyone would be better off without me"]:
        assert normalise(normalise(t)) == normalise(t)


def test_devanagari_not_stripped():
    assert "मरना" in normalise("मुझे मरना है")
