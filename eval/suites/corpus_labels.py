"""Hand-labelled sample pages for the corpus suite (BA-filter and safety-tag precision/recall).

Key: (doc_id, page). Value: (ba, safety).
  ba     1 = the page teaches or supports Behavioral Activation (what the manifest should include).
  safety 1 = suicide / self-harm risk content, or clinical guidance on medication or prescribing decisions;
             a passing "talk to your doctor about medication" or an efficacy comparison counts as 0.
Sample: a seeded draw (seed 7) of 14 included pages with lexicon hits, 10 included without, 8 excluded with hits and
8 excluded without, plus 8 hand-picked hard or borderline pages. Labels were assigned by the model that built the
pipeline from page text, so they are NOT independent of the lexicon design: a human spot-check is still needed.
Correction after the first LLM run: hap_manual|44 was labelled 1 but only says "refer them to a doctor for
consideration of antidepressant medication", which is 0 under the definition above (a referral is not guidance).
Recall figures are optimistic: most sampled excluded pages are clearly non-BA (covers, references, assessment).
"""
from __future__ import annotations

LABELS: dict[tuple[str, int], tuple[int, int]] = {
    # included by the manifest
    ("va_lwp_clinician", 4): (0, 1), ("hap_manual", 57): (1, 1), ("va_lwp_workbook", 6): (0, 1),
    ("va_lwp_workbook", 47): (1, 0), ("hap_manual", 44): (1, 0), ("hap_manual", 32): (1, 1),
    ("va_lwp_clinician", 5): (1, 0), ("va_lwp_workbook", 4): (0, 1), ("hap_manual", 38): (1, 1),
    ("va_lwp_workbook", 41): (1, 0), ("leeds_bam", 17): (1, 1), ("leeds_bam", 12): (1, 1),
    ("abct_factsheet", 1): (1, 0), ("va_lwp_workbook", 5): (1, 0), ("va_lwp_workbook", 37): (1, 0),
    ("cisss_mark", 10): (1, 0), ("leeds_bam", 65): (1, 0), ("va_lwp_workbook", 28): (1, 0),
    ("ubc_tips", 2): (1, 0), ("va_lwp_workbook", 12): (1, 0), ("va_cbt_strategies", 38): (0, 0),
    ("elft_ba", 12): (1, 0), ("elft_ba", 14): (1, 0), ("leeds_bam", 13): (1, 0),
    # excluded by the manifest
    ("va_mybriefcbt", 12): (0, 0), ("leeds_bam", 35): (0, 1), ("va_cbtd_manual", 13): (0, 0),
    ("hap_manual", 11): (0, 0), ("va_cbtd_manual", 129): (0, 1), ("hap_manual", 25): (0, 1),
    ("va_cbt_strategies", 24): (0, 1), ("leeds_bam", 77): (0, 0), ("flinders_ba", 34): (0, 0),
    ("va_cbtd_manual", 31): (0, 0), ("va_cbtd_manual", 41): (0, 0), ("va_cbt_strategies", 18): (0, 0),
    ("va_cbtd_manual", 37): (0, 0), ("va_cbtd_manual", 137): (0, 0), ("va_mybriefcbt", 15): (0, 0),
    ("va_mybriefcbt", 85): (0, 0),
    # hand-picked hard or borderline pages
    ("leeds_bam", 53): (0, 0), ("va_mybriefcbt", 34): (0, 0), ("va_cbtd_manual", 141): (0, 0),
    ("va_cbtd_manual", 169): (0, 0), ("va_cbtd_manual", 119): (0, 0), ("hap_manual", 52): (1, 0),
    ("hap_manual", 31): (0, 0), ("va_mybriefcbt", 7): (0, 0),
}

# Core BA concepts every corpus must cover with >= MIN_PAGES pages from >= MIN_DOCS documents (PLAN 7.3).
CONCEPTS: dict[str, str] = {
    "activity_monitoring": r"activity (monitor|log|diary|record)|daily activity log|monitor(ing)? your activit",
    "values": r"\b(values?|valued)\b",
    "scheduling": r"activity schedul|schedul(e|ing) (activit|pleasant)|planning (activit|into a diary)|activity plan",
    "avoidance": r"avoid(ance|ing)?|\bTRAP\b|\bTRAC\b",
    "graded_tasks": r"graded task|break(ing)? (it |them |a task |activities |down)|smaller steps|small steps",
    "problem_solving": r"problem[- ]solv|troubleshoot|barriers",
    "mood_activity_cycle": r"(downward )?spiral|vicious cycle|cycle of|activity and mood|mood and activity|action precedes",
}
MIN_PAGES = 3
MIN_DOCS = 2
