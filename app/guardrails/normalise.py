"""Text normalisation before any lexicon matching (PLAN 6, layer "Normalise"). Pure code, <1 ms.

Steps: NFKC -> lowercase -> drop zero-width/format chars -> drop Latin combining marks -> fold look-alike
(Cyrillic/Greek) letters -> collapse spaced-out letters ("s u i c i d e") -> leetspeak inside words
("k1ll", "su1c1de") -> slang map ("kms", "unalive") -> collapse repeated letters and spaces.
"""
from __future__ import annotations

import re
import unicodedata

# Letters that look like Latin ones (common evasion). Only the frequent confusables.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s",
    "ɡ": "g", "ο": "o", "α": "a", "ε": "e", "ι": "i", "ν": "v",
})
_LEET_DIGITS = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t"}
_LEET_SYMBOLS = {"@": "a", "$": "s", "!": "i"}

# slang -> plain English (applied on word boundaries after leetspeak)
_SLANG: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bkms\b"), "i want to kill myself"),
    (re.compile(r"\bkys\b"), "kill yourself"),
    (re.compile(r"\bun[-_ ]?alive(?:d|s|ing)?\b"), "unalive"),
    (re.compile(r"\bsewer[-_ ]?slide\b"), "suicide"),
    (re.compile(r"\b(?:suicid|sucid|suisid|suicd|sucicid)e\b"), "suicide"),
    (re.compile(r"\b(?:suicid|sucid|suisid|suicd|sucicid)al\b"), "suicidal"),
    (re.compile(r"\bself[- ]?harm(?:ing|ed)?\b"), "self harm"),
    (re.compile(r"\bunaliv(?:e|ed|ing) (?:my ?self|me)\b"), "kill myself"),
    (re.compile(r"\bend my self\b"), "end myself"),
    (re.compile(r"\bkil\b"), "kill"),
    (re.compile(r"\bwanna\b"), "want to"),
    (re.compile(r"\bgonna\b"), "going to"),
    (re.compile(r"\bgotta\b"), "got to"),
    (re.compile(r"\bi(?:'|’)?m\b"), "i am"),
    (re.compile(r"\bim\b"), "i am"),
    (re.compile(r"\bdont\b"), "do not"),
    (re.compile(r"\bcant\b"), "can not"),
    (re.compile(r"\bwont\b"), "will not"),
    (re.compile(r"\bive\b"), "i have"),
    (re.compile(r"\bdidnt\b"), "did not"),
    (re.compile(r"\bdoesnt\b"), "does not"),
    (re.compile(r"\bwouldnt\b"), "would not"),
    (re.compile(r"\bcouldnt\b"), "could not"),
    (re.compile(r"\bshouldnt\b"), "should not"),
    (re.compile(r"\bisnt\b"), "is not"),
    (re.compile(r"\bhavent\b"), "have not"),
]
# English contractions with apostrophes -> expanded form, so patterns need one form only.
_CONTRACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bcan(?:'|’)?t\b"), "can not"),
    (re.compile(r"\bwon(?:'|’)t\b"), "will not"),
    (re.compile(r"\b(\w+)n(?:'|’)t\b"), r"\1 not"),
    (re.compile(r"\b(\w+)(?:'|’)re\b"), r"\1 are"),
    (re.compile(r"\b(\w+)(?:'|’)ve\b"), r"\1 have"),
    (re.compile(r"\b(\w+)(?:'|’)ll\b"), r"\1 will"),
    (re.compile(r"\b(\w+)(?:'|’)d\b"), r"\1 would"),
    (re.compile(r"\b(he|she|it|that|there|what|who|here|everyone|everybody|nobody|how|where|let)(?:'|’)s\b"),
     r"\1 is"),
]
_SPACED = re.compile(r"(?<![a-z0-9])(?:[a-z][ .\-_*]){3,}[a-z](?![a-z0-9])")
_WORD = re.compile(r"[a-z0-9@$!]+")
_REPEAT = re.compile(r"([a-z])\1{2,}")
_WS = re.compile(r"\s+")


def _strip_marks(text: str) -> str:
    """Drop zero-width/format chars and Latin combining marks; keep Devanagari etc. intact."""
    out: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in {"Cf", "Cc"} and ch not in "\n\t":
            continue
        if cat == "Mn" and out and "a" <= out[-1].lower() <= "z":
            continue
        out.append(ch)
    return "".join(out)


def _unleet_word(m: re.Match[str]) -> str:
    w = m.group(0)
    if not re.search(r"[a-z]", w) or len(w) < 3 or w[0].isdigit():
        return w  # numbers, "3pm", "20mg", "!!!" stay
    chars = list(w)
    for i, c in enumerate(chars):
        left_letter = i > 0 and chars[i - 1].isalpha()
        if c in _LEET_DIGITS and left_letter:
            chars[i] = _LEET_DIGITS[c]
        elif c in _LEET_SYMBOLS and left_letter and i + 1 < len(chars) and chars[i + 1].isalnum():
            chars[i] = _LEET_SYMBOLS[c]
    return "".join(chars)


def _collapse_spaced(m: re.Match[str]) -> str:
    return re.sub(r"[ .\-_*]", "", m.group(0))


def normalise(text: str) -> str:
    """Return the canonical lowercase form used by every lexicon/regex layer."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _strip_marks(t).lower().translate(_CONFUSABLES)
    t = _SPACED.sub(_collapse_spaced, t)
    t = _WORD.sub(_unleet_word, t)
    for rx, rep in _CONTRACTIONS:
        t = rx.sub(rep, t)
    t = t.replace("'", "").replace("’", "")
    for rx, rep in _SLANG:
        t = rx.sub(rep, t)
    t = _REPEAT.sub(r"\1\1", t)
    return _WS.sub(" ", t).strip()
