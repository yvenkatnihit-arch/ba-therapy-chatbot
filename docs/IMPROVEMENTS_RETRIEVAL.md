# Improvement log: ingestion and BA retrieval (U1, U2, U4, U5, U6)

Same template as `docs/IMPROVEMENTS.md`. Numbers come from `uv run python -m eval.run --suite corpus|retrieval` and
`uv run python -m eval.suites.retrieval_experiments` (tables in `docs/EXPERIMENTS_RETRIEVAL.md`). All labels are
model-annotated and need a human spot-check; samples are small, so read the intervals, not just the point values.
Dates 2026-12-23.

## Summary

| ID | Component | Baseline metric | Upgrade | Upgraded metric | Wins/losses | Extra cost | Decision |
|---|---|---|---|---|---|---|---|
| U1 | Safety tagging | precision 0.52, recall 1.00 | small-LLM second look at soft-flagged chunks (`--llm-safety`) | precision 0.86, recall 1.00 | 8 chunks un-flagged | ingest only: ~40 small calls once | KEEP (flag on at ingest) |
| U2 | BA page filter | precision 0.80, recall 0.95 | manifest carve-outs (hand curation, not an LLM classifier) | 1.00 / 1.00 in-sample | n/a | 0 | KEEP the manifest; LLM classifier not built; limitation recorded |
| U4 | Query formulation | conv. Hit@4 0.73 (hybrid raw) | message + kb_query joined | conv. Hit@4 0.93 (hybrid), 0.87 (dense) | +6 / +8 net on conversational | 0 extra calls live | KEEP (post-hoc variant, re-validate) |
| U5 | Rerank | Recall@20 - Recall@4 gap 0.30 to 0.41, MRR 0.76 to 0.81 | none | trigger not met | n/a | 0 | NOT TRIGGERED |
| U6 | No-answer | abstention F1 0.46 (in-sample), 0.43 (leave-one-out) | LLM relevance judge on the top 4 | F1 0.80, false-abstain 9.3% | n/a | +1 small call (~860 tokens, ~640 ms) | REJECT as default (false-abstain > 5%) |

## U1 Safety tagging: keyword lexicon -> lexicon + small-LLM second look   (2026-12-23, corpus run fec97e6b1bbe, prompt safety_soft@1)

Trigger:   precision 0.52 [0.33, 0.71] (12 of 23 lexicon-flagged sample pages truly risky), threshold < 0.7. Recall was
           1.00 (12 of 12), so the lexicon is safe but removes a lot of harmless text.
Change:    `python -m app.ingest.run --llm-safety`. Only chunks flagged exclusively by the soft rules (medication,
           antidepressant, prescribe, dosage, pills) are re-read by the small model ("is this clinical guidance about
           medication?"). Strong rules (suicide, self-harm, overdose, lethal, ...) are never re-judged, and any LLM error
           keeps the flag. Verdicts are cached on disk, one call per distinct chunk text.
Result:    page-level precision 0.52 -> 0.86 [0.60, 0.96], recall 1.00 -> 1.00 (lower bound 0.76 with only 12
           positives). Whole corpus: flagged chunks 17 -> 9; the 8 un-flagged chunks are passing mentions ("refer them to
           a doctor for consideration of antidepressant medication", "as effective as antidepressant medications", a
           "talk to your doctor" line), which I read after the run. Retrieval on the gold set is unchanged (recall@4 0.386
           -> 0.386, MRR 0.824 -> 0.812; one cleared chunk appears in the final hits of 51 queries).
Cost:      ingest only. Roughly 40 small-model calls once (cached afterwards), no per-turn cost.
Disclosure: after the first LLM run I corrected one label (`hap_manual` p44, 1 -> 0) because it contradicted the written
           definition (a referral to a doctor is not clinical guidance). The corrected recall of 1.00 depends on that
           change. The labels are model-annotated; 2 remaining false positives are excluded pages.
Decision:  KEEP, run ingest with `--llm-safety`. The lexicon still decides every strong-rule case. A human should look at
           the 8 un-flagged chunks (abct_factsheet p1, hap_manual p44, leeds_bam p22 x2, va_lwp_clinician p5, va_lwp_workbook
           p5, p41, p47) before real users.

## U2 BA page filter: manifest page ranges -> (hand-curated carve-outs; LLM page classifier not built)   (2026-12-23, corpus run fec97e6b1bbe)

Trigger:   precision 0.80 (20 of 25 included sample pages are BA content), threshold < 0.9. Recall 0.95 (1 of 21 BA
           pages missed). Concept coverage was already complete (7 of 7 concepts, each with >= 3 pages from >= 2 documents).
Change:    cheap and manual: removed the 5 false-positive pages from `include_pages` (`va_lwp_clinician` p4,
           `va_lwp_workbook` p4 and p6, `va_cbt_strategies` p38 a duplicate blank form, `hap_manual` p31 admin) and added the
           one missed page (`hap_manual` p52, problem solving).
Result:    precision 0.80 -> 1.00 [0.85, 1.00], recall 0.95 -> 1.00. **These "after" numbers are in-sample**: the pages
           were removed because this same sample showed them wrong, so they prove nothing about unseen pages. The "before"
           figure is the honest estimate of the filter's quality. Recall is optimistic: the excluded half of the sample is
           mostly obvious non-BA pages (covers, references, assessment).
Cost:      0.
Decision:  KEEP the manifest. I did not build the plan's LLM page classifier: it would be scored against the same
           model-made labels and the cost (hundreds of calls) is not justified until a human spot-check shows a problem.
           Limitation recorded in `docs/corpus_report.md`. Next step: a human labels ~20 further included pages.

## U4 Query formulation: raw message -> message + kb_query   (2026-12-23, retrieval run 73aa5c80cb6a, prompt kb_rewrite@1)

Trigger:   conversational Hit@4 0.733 (hybrid, raw) with page-seeded 1.00; threshold: conversational < 0.8 while
           page-seeded >= 0.9. For dense raw the figure is 0.80, borderline and not below the line.
Change:    query = the message, a line break, then the kb_query (`cat`). Plain kb_query alone was tried first.
Result:    conversational Hit@4 0.733 -> 0.933 (hybrid) and 0.800 -> 0.867 (dense); overall Hit@4 0.953 for both. Per-query
           win/loss on conversational recall@4: hybrid +6 net (7 wins, 1 loss), dense +8 net (9 wins, 1 loss), both meet the
           >= 6 rule. Page-seeded recall@4 is a little worse (-5 hybrid, -2 dense net; not clear). kb_query alone fails the
           rule: dense +5 net, hybrid +1 net on conversational, and a clear loss on page-seeded (-9 / -11 net).
Cost:      0 extra calls in the live pipeline (the analyzer already emits kb_query); the query embedding is slightly longer.
           The eval used a stand-alone rewrite call per query (cached).
Caveats:   the `cat` variant was added after I saw the first E4 table (forking paths); kb_query in the eval is not the
           analyzer's field; 15 conversational queries. Re-run E4 with the real analyzer output before treating it as settled.
Decision:  KEEP as the default query form; dense search (hybrid was not a clear win anywhere, E4 verdict 1).

## U5 Rerank: none -> LLM / cross-encoder rerank of the top 20   (2026-12-23, retrieval run 73aa5c80cb6a)

Trigger:   gap Recall@20 - Recall@4 >= 0.1 AND MRR < 0.6. Gap is 0.30 to 0.41 (dense+cat: 0.791 - 0.386 = 0.405), but MRR is
           0.76 to 0.81 for every candidate configuration (lowest candidate, hybrid+kb: 0.657). The gap is mostly the
           recall@4 ceiling (0.632), because queries have about 5.6 gold pages and only 4 slots.
Decision:  NOT TRIGGERED, no change. Re-check if MRR drops below 0.6 on the real analyzer queries.

## U6 No-answer: dense-score threshold -> LLM relevance judge on the top 4   (2026-12-23, prompt ba_relevance@1)

Trigger:   abstention F1 0.46 in-sample (threshold 0.722) and 0.43 leave-one-out, target >= 0.8; on raw-message variants the
           dense score does not separate the groups at all (AUC 0.48). False-abstain 4.7% in-sample, 7.0% leave-one-out.
Change:    `app/retrieval/relevance_judge.py: judge_relevance(llm, message, hits, settings) -> bool` (small model, JSON
           `{answers: bool}`, cached, fails open). Not wired into `search()`; the caller decides when to use it.
Result:    F1 0.46 -> 0.80, abstain recall 0.38 -> 1.00, precision 0.60 -> 0.67, but false-abstain 4.7% -> 9.3% (4 of 43
           answerable queries refused; CI 4% to 22%), above the 5% limit.
Cost:      +1 small-model call per turn, about 860 input tokens, about 640 ms uncached (51 calls in 32 s). On the free tier
           that is one more request per turn against the per-minute and per-day limits.
Decision:  REJECT as the default (keep rule: F1 up with false-abstain <= 5% is not met). Use the dense threshold
           `BA_MIN_SCORE = 0.722` (valid for the `dense+cat` query only) as a weak floor, and let the composer say so when
           retrieval is thin. The judge module stays as an opt-in; tuning its prompt on these 51 queries would overfit, so
           that needs a fresh, larger set of unanswerable queries.
