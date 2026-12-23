"""Token budgets and drop order for the composer prompt (PLAN 5.1)."""
from __future__ import annotations

from dataclasses import dataclass


def est_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def trim_head_tail(text: str, max_tokens: int) -> str:
    """Keep head and tail of an over-long text (never cut mid-citation: callers pass whole items)."""
    if est_tokens(text) <= max_tokens:
        return text
    keep = max_tokens * 4
    head, tail = text[: keep * 2 // 3], text[-(keep // 3):]
    return f"{head} … {tail}"


@dataclass
class Item:
    block: str          # e.g. "chat_memory", "ba_source", "history", "summary"
    text: str
    protected: bool = False


# Lowest priority first: what gets dropped first when over budget.
DROP_ORDER = ["chat_memory_3", "chat_memory_2", "ba_source_4", "history_oldest", "summary2", "summary_trim"]


def fit(items: list[Item], budget_tokens: int) -> tuple[list[Item], int]:
    """Drop whole unprotected items from the end of each droppable block until under budget.

    Order: chat_memory (last first), ba_source (last), history (oldest first). Returns (kept, n_dropped).
    """
    kept = list(items)
    dropped = 0

    def total() -> int:
        return sum(est_tokens(i.text) for i in kept)

    for block, from_end in (("chat_memory", True), ("ba_source", True), ("history", False)):
        while total() > budget_tokens:
            cands = [i for i in kept if i.block == block and not i.protected]
            if len(cands) <= (0 if block != "ba_source" else 1):   # always keep >= 1 BA source
                break
            kept.remove(cands[-1] if from_end else cands[0])
            dropped += 1
    return kept, dropped
