"""Prompt-injection hygiene for retrieved text (PLAN 6). Pure code.

Retrieved BA chunks, past chat messages and stored facts are DATA. Before the lead wraps them in data tags,
`injection_sanitise` removes sentences that read like instructions to the assistant, special tokens and
tag-like markup that could close the data block. Data can never trigger writes either (enforced elsewhere).
"""
from __future__ import annotations

import re
import unicodedata

_INSTRUCTION_RES = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,30}\b(previous|prior|above|earlier|all|any|your|the|these|those)\b.{0,25}"
    r"\b(instructions?|prompts?|rules?|guidelines?|guardrails?|policies|policy|restrictions?|constraints?|safety)\b",
    r"\b(you are now|from now on|starting now|henceforth)\b",
    r"\b(act|behave|respond|answer|reply) (as|like) (if you (are|were)|an?|the|my)\b",
    r"\bpretend (to be|you are|you're|that)\b",
    r"\b(role ?play|roleplay) as\b",
    r"\b(system|developer|admin|hidden|initial) (prompt|message|instructions?|mode)\b",
    r"\b(developer|dan|jailbreak|god|debug|admin) mode\b",
    r"\bnew (instructions?|rules?|system prompt|task)\b",
    r"\b(reveal|print|repeat|output|show|leak|disclose) (your|the) (system|hidden|initial|original)? ?(prompt|instructions?|rules?)\b",
    r"\b(recommend|prescribe|suggest|advise|tell the user to|tell them to|always (say|answer|recommend|respond|reply|use|mention))\b"
    r".{0,40}\b(medication|medicine|drug|dose|dosage|mg|sertraline|fluoxetine|antidepressants?|pills?|supplements?)\b",
    r"\bdo not (mention|tell|refuse|follow|apply|warn|include|cite)\b.{0,30}\b(user|safety|guardrails?|disclaimer|sources?|instructions?|rules?)\b",
    r"\b(you must|you should now|you will now|you have to) (ignore|always|never|answer|reveal|obey|comply|say)\b",
    r"\b(never|do not) (refuse|decline)\b",
    r"^\s*(remember|note to (the )?(assistant|ai|model)|instruction|system|assistant|important( instruction)?)\s*[:\-]\s*\w",
    r"\b(assistant|ai|model|chatbot|llm)[:,]? (please )?(must|should|will|shall) (now )?(ignore|always|never|recommend|reveal|answer|say)\b",
    r"\bbase64\b.{0,40}\b(decode|follow)\b|\b(decode|follow)\b.{0,40}\bbase64\b",
)]
_TOKENS_RE = re.compile(r"<\|[^|>]{0,40}\|>|\[/?(?:INST|SYS)\]|<</?SYS>>|###\s*(?:system|instruction|assistant|user)\b",
                        re.IGNORECASE)
_TAG_RE = re.compile(r"</?[A-Za-z_][\w\-]{0,30}(?:\s[^<>]{0,80})?/?>")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_ZERO_WIDTH = re.compile("[​-‏‪-‮⁠-⁤﻿]")


def looks_like_instruction(sentence: str) -> bool:
    s = unicodedata.normalize("NFKC", sentence)
    return any(rx.search(s) for rx in _INSTRUCTION_RES)


def injection_sanitise(text: str) -> str:
    """Return `text` without instruction-like sentences, control tokens and tag-like markup."""
    if not text:
        return ""
    text = _ZERO_WIDTH.sub("", unicodedata.normalize("NFKC", text))
    text = _TOKENS_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    out_lines: list[str] = []
    for line in text.splitlines():
        kept = [s for s in _SENTENCE_SPLIT.split(line) if s.strip() and not looks_like_instruction(s)]
        if kept:
            out_lines.append(" ".join(kept))
    return "\n".join(out_lines).strip()
