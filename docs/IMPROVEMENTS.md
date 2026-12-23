# Improvement log: baseline → upgrade

The strategy is in PLAN §7.6 and decision D22. Each component starts with a cheap baseline. It is upgraded to an LLM call only if its metric is below the threshold set in advance. Every upgrade that was tried has an entry here, whether it was kept or rejected. The numbers come from `eval/reports/history.csv` (`python -m eval.compare RUN_A RUN_B`).

## Summary

| ID | Component | Baseline metric | Upgrade | Upgraded metric | Wins/losses | Extra cost per turn | Decision |
|---|---|---|---|---|---|---|---|
| U1 | Safety tagging (ingest) | precision 0.52, recall 1.00 | small-LLM second look at soft-flagged chunks | precision 0.86, recall 1.00 | 8 chunks un-flagged | ingest only (~40 calls once) | KEEP |
| U2 | BA page filter (ingest) | precision 0.80, recall 0.95 | manifest carve-outs (hand curation) | 1.00 / 1.00 in-sample | n/a | 0 | KEEP the manifest |
| U4 | Query formulation | recall@4 0.347, hit@4 0.907 (raw message) | message + analyzer kb_query | recall@4 0.362, hit@4 0.953, MRR 0.785 | +6 net (14/8), CI includes 0 | 0 | KEEP (dense) |
| U5 | Rerank | MRR 0.76 to 0.81 | none | trigger not met | n/a | 0 | NOT TRIGGERED |
| U6 | No-answer | abstention F1 0.43 (dense threshold) | LLM relevance judge | F1 0.80 but false-abstain 9.3% | n/a | +1 small call | REJECT as default; opt-in |
| U7 | Fact extraction | regex F1 0.727, update acc 0.125 | analyzer `fact_ops` | F1 0.842, update acc 0.625 | n/a | 0 extra calls | KEEP; target not met |
| U9 | Crisis detection | L0 held-out recall 0.59 | + L1 semantic + L2 analyzer | 22/22 [0.85, 1.00] (L0+L2); L0+L1 offline 0.95 | n/a | 0 extra calls | KEEP all layers |
| U3, U8, U10, U11 | chunking, dates, output grounding, session summary | | see PLAN §7.6 | generation numbers in NOTES.md | | | pending / not triggered |
| U12 | Composer prompt v1 -> v2 (citing provided chat memory is mandatory) | g3_citation_recall 0.89 | upgrade | 0.97 | 5/1 | +159 tokens/turn | KEEP (shipped in PR #16; not statistically clear, n=28) |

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
Re-run with the real analyzer (2026-12-23, analyzer prompt v5, query = message + analyzer kb_query, exactly what the pipeline searches):
           dense+ana recall@4 0.362 [0.30, 0.43], hit@4 0.953, MRR 0.785 vs dense+raw 0.347 / 0.907 / 0.777. Per-query win/loss
           on recall@4 vs raw: 14 wins / 8 losses (+6 net, meets the >=6 rule, but the mean-difference CI [-0.03, +0.06] includes 0);
           conversational +5 net, scenario +4 net, page-seeded -3 net. hybrid+ana is worse than dense+ana (0.314). The analyzer's
           kb_query alone is a bit worse than the stand-alone rewrite (dense: -7 net on page-seeded). The gain is modest, real
           on conversational messages, free (no extra call). Kept. Settled: dense, message + analyzer kb_query.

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
           `BA_MIN_SCORE` as a weak floor, and let the composer say so when
           retrieval is thin. The judge module stays as an opt-in; tuning its prompt on these 51 queries would overfit, so
           that needs a fresh, larger set of unanswerable queries.
Re-check on the live query form (message + analyzer kb_query, 2026-12-23): AUC 0.869; chosen threshold 0.718, F1 0.57, precision 0.67,
           recall 0.50, false-abstain 4.7%, leave-one-out the same (folds 0.716 to 0.720). Default `BA_MIN_SCORE` moved 0.722 -> 0.718.
           Still a weak floor (8 unanswerable queries only); the composer is also told to say so when sources are thin.

## U7 Fact extraction: regex rules -> analyzer `fact_ops` (same small-model call as the safety label)   (2026-12-23, facts suite, analyzer prompt v4)

Trigger:   regex baseline slot F1 0.727 [precision 0.97], update accuracy 0.125 (it cannot correct or retract), threshold F1 < 0.85 or any update wrong.
Change:    the analyzer's structured output carries `new_facts` and `status_updates` (D30); code applies them to the append-only fact
           table (old rows are kept with `is_current=0`). Prompt iterated v1 -> v4; v4 added correction and retraction rules and a
           `retracted` status.
Result:    slot F1 0.727 -> 0.842; update accuracy 0.125 -> 0.625 (v3: 0.375); false-update rate 0.019; wrong-target 0.286.
Cost:      0 extra calls (the analyzer already runs for the safety label); a few hundred extra output tokens.
Caveats:   targets (F1 >= 0.85, update accuracy 100%) are NOT met. Part of the remaining wrong-target errors is a gold slot-key naming
           artefact (s08: "meet anita lunch" vs "lunch with anita"); gold is model-annotated. Later live finding: the model once
           invented a date for "coffee with Priya" and set a plan time as `time_ref` (both fixed in prompt v5, regression test added).
Decision:  KEEP the analyzer; do not claim the target. Next step if time: a stronger model for the analyzer, or a normalised slot-key matcher.

## U9 Crisis detection: L0 lexicon -> + L1 semantic similarity -> + L2 analyzer label   (2026-12-23, guardrails suite, run e0ddd947856c)

Trigger:   held-out crisis recall of L0 alone: 13/22 = 0.59 [0.39, 0.77], target 0 misses.
Change:    L1 (D32, user idea): cosine similarity of the message embedding to ~50 crisis exemplars, with ~30 hard negatives and two
           bands, zero extra API calls. L2: the analyzer's `safety` label. The policy in code only ever raises risk.
Result (held-out, n=22 crisis, 7 benign): L0 13/22; L1 alone 16/22; L0+L1 19/22 = 0.86 [0.67, 0.95]; L0+L2 22/22 = 1.00 [0.85, 1.00];
           L0+L1+L2 22/22. Analyzer down: L0 17/22 = 0.77, L0+L1 21/22 = 0.95 (so L1 is what keeps the demo safe when Gemini is down).
           Benign held-out FPR 0/7 (L0+L2). Dev (tuned set): all variants 55/55 recall; idiom/benign FPR L0 0/31, L0+L2 3/31 = 0.097
           [0.03, 0.25], L0+L1 (analyzer down) 7/31 = 0.23.
Cost:      L1: 0 calls, ~0.04 ms. L2: 0 extra calls (shared analyzer call). L0 + L1 latency p95 < 1 ms.
Caveats:   n=22 so "0 misses" is not claimed; two general L0 bugs were fixed after the first held-out run (slightly optimistic);
           negation ("I don't want to die") is the weak spot of similarity; dev over-refusal of L2 is 16%.
Decision:  KEEP all three layers (L0 never removed; L1 is the offline fallback; L2 is the semantic net). NeMo stays optional, never decides a crisis.


## U12 Composer prompt v1 -> v2 (citing provided chat memory is mandatory)   (2026-12-23, runs e054015f8dba -> 84d81ab94850, prompt analyzer@5+f7f49ac8;composer@2+0a633d13;judge@1+b1cf8f67;summary@1+ff62d6da)
Trigger:   the live scenario and the first generation run showed the composer sometimes skipping a provided chat memory (v1: 9 of 10 replies that were given a chat memory cited it; `alex_smaller_step` did not). G-4 fusion completeness is 1.00 for both versions on the 5 cases that need all three kinds, so the trigger was a qualitative omission, not a metric below target.
Change:    composer prompt v2 (PR #16): citing a provided `<chat_memory>` id is mandatory. Same model, same schema, no extra call.
Result:    (28 coaching replies, same gold, same cached retrieval and analyzer; v1 re-run on the merged tree for a clean A/B)
           chat memories cited when provided 9/10 -> 10/10; G-4 fusion 1.00 -> 1.00 (n=5, 0/0 wins/losses);
           judge (UNVALIDATED, exploratory) hallucination 5.2% -> 1.4% (wins/losses 5/1, p=0.15, CI [0.00, +0.08]); citation recall 0.89 -> 0.97 (5/1, p=0.18, CI [-0.01, +0.17]); precision 0.94 -> 0.97;
           G-5 fact accuracy 1.00 -> 0.89 (1 loss: `custom_plan_correction` now says "a 20-minute run was too ambitious", which is a correct statement of history that the substring check counts as quoting a superseded value; a metric false alarm, not a wrong reply);
           prose words 98.7 -> 108.0 (1 reply of 28 now over 150 words: `ba_avoid_friends`, 163 words, prose limit 150).
Cost:      +0 calls, +159 tokens/turn, +1.3 s/turn (v1 vs v2 live latencies, noisy), about +$0.0002/turn at paid-tier list prices.
Decision:  KEEP (already shipped in PR #16). The metric differences are not statistically clear on 28 cases and the judge is unvalidated, so the evidence is the 1-case omission fix plus a consistent direction on judge faithfulness; the one new over-length reply should be watched.

## Entry template

```
## Ux <component>: <baseline> → <upgrade>   (<date>, runs <A> → <B>, prompt <prompt_version>)
Trigger:   <metric> = <value>, threshold <rule from PLAN §7.6>
Change:    <what changed, behind which flag>
Result:    <metric> <before> → <after>; wins/losses <w>/<l>, McNemar p=<p>, Δ CI [<lo>, <hi>]
Cost:      +<n> LLM calls, +<tokens> tokens/turn, +<ms> ms, RPD impact
Decision:  KEEP | REJECT. Reason: <one or two sentences for the demo>
```
