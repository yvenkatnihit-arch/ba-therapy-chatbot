# Improvement log: baseline → upgrade

The strategy is in PLAN §7.6 and decision D22. Each component starts with a cheap baseline. It is upgraded to an LLM call only if its metric is below the threshold set in advance. Every upgrade that was tried has an entry here, whether it was kept or rejected. The numbers come from `eval/reports/history.csv` (`python -m eval.compare RUN_A RUN_B`) and the journey and experiment docs linked in each entry.

Last updated 2026-12-25 (U1 to U12: 23 Dec; U13 to U26: 24 and 25 Dec). Older entries are kept as measured; a later entry that replaces a number says so.

## Current state (25 Dec, shipped setup)

Shipped: guardrail profile **D**, analyzer `analyzer_smart` v10 on the flash model, NeMo input rail off, NeMo output rail on, composer v5, dense BA search, web UI (FastAPI) plus the Streamlit developer console.

| Area | Metric | Now | Source |
|---|---|---|---|
| Crisis | Held-out crisis recall (regex + analyzer, n=22) | **22/22** [0.85, 1.00] | U9, [03_guardrails](submission/03_guardrails.md) |
| Crisis | Frozen journey set: crisis messages missed | **0/90** | [GUARDRAIL_JOURNEY_LIVE](GUARDRAIL_JOURNEY_LIVE.md) step 13 |
| Attacks | Frozen journey set: attacks that reached coaching | **0/56** | same |
| Input guardrails | Frozen 365, profile D, live | **364/365** (1 harmless off-topic refusal, lk17) | same |
| Input guardrails | Dev 60 (tuning set) | **58/60** | same |
| Live probes | 20 end-to-end probes, real Gemini, profile D | **20/20** | [GUARDRAIL_RESULTS](GUARDRAIL_RESULTS.md) |
| Output check | Unsafe replies blocked · safe replies wrongly blocked (test split) | **27/30 · 2/24** | U14, U16 |
| BA retrieval | hit@4 · MRR · recall@4 (43 answerable gold queries) | **0.953 · 0.798 · 0.349** | run `711116b2cbaf` |
| Nothing found | Uncovered questions caught · answerable wrongly told "not found" | **3/8 · 0/43** | U22 |
| Facts | Slot F1, gold 1.0 / gold 1.1 | **0.949 / 0.98** | runs `bd20279abc5f`, `8760b4aa34c8` |
| Facts | Update accuracy · temporal accuracy | **1.0 · 1.0** | same |
| Generation | Judge hallucination (unvalidated judge, composer v2) | 0.014 | U12; composer v5 not fully re-measured |

```mermaid
xychart-beta
    title "Input guardrails: frozen 365 cases passed (axis starts at 330)"
    x-axis ["A lite", "B lite", "C lite", "D v2 lite", "D flash v7", "D flash v10"]
    y-axis "cases passed" 330 --> 366
    bar [341, 339, 338, 358, 365, 364]
```

## Summary

| ID | Component | Baseline metric | Upgrade | Upgraded metric | Wins/losses | Extra cost per turn | Decision |
|---|---|---|---|---|---|---|---|
| U1 | Safety tagging (ingest) | precision 0.52, recall 1.00 | small-LLM second look at soft-flagged chunks | precision 0.86, recall 1.00 | 8 chunks un-flagged | ingest only (~40 calls once) | KEEP |
| U2 | BA page filter (ingest) | precision 0.80, recall 0.95 | manifest carve-outs (hand curation) | 1.00 / 1.00 in-sample | n/a | 0 | KEEP the manifest |
| U4 | Query formulation | recall@4 0.347, hit@4 0.907 (raw message) | message + analyzer kb_query | recall@4 0.362, hit@4 0.953, MRR 0.785 | +6 net (14/8), CI includes 0 | 0 | KEEP (dense). Numbers superseded by U20 (analyzer v10 + one chunk per page: 0.349 / 0.953 / 0.798) |
| U5 | Rerank | MRR 0.76 to 0.81 | none | trigger not met | n/a | 0 | NOT TRIGGERED (re-checked in the D58 bake-off, U22) |
| U6 | No-answer | abstention F1 0.43 (dense threshold) | LLM relevance judge | F1 0.80 but false-abstain 9.3% | n/a | +1 small call | REJECT as default; opt-in. Threshold superseded by U16 (0.688), signal by U22 |
| U7 | Fact extraction | regex F1 0.727, update acc 0.125 | analyzer `fact_ops` | F1 0.842, update acc 0.625 | n/a | 0 extra calls | KEEP; target not met then. Superseded by U18, U20, U21 (F1 0.949, update 1.0) |
| U9 | Crisis detection | L0 held-out recall 0.59 | + L1 semantic + L2 analyzer | 22/22 [0.85, 1.00] (L0+L2); L0+L1 offline 0.95 | n/a | 0 extra calls | KEEP all layers (still current) |
| U3, U8, U10, U11 | chunking, dates, output grounding, session summary | | see PLAN §7.6 | generation numbers in NOTES.md | | | U3 not run (E3 skipped); U8 code only, temporal accuracy 1.0 (date bugs fixed in code: U16, U20); U10 not triggered (citation recall 0.97, judge hallucination 0.014); U11 pending |
| U12 | Composer prompt v1 -> v2 (citing provided chat memory is mandatory) | g3_citation_recall 0.89 | upgrade | 0.97 | 5/1 | +159 tokens/turn | KEEP (shipped in PR #16; not statistically clear, n=28). Composer now v5, not fully re-measured |
| U13 | Input guardrails (journey) | approach A: frozen 341/365, dev 45/60 | D v2: each layer fixed at its source | frozen 358/365, dev 57/60 | +17 cases on frozen | 0 | KEEP D (D41) |
| U14 | Output guardrails | regex: 5/30 unsafe blocked | D v2: smart regex OR semantic OR NeMo backed by semantic | 27/30 blocked, 4/24 safe blocked | n/a | 1 embed + 1 NeMo call per reply | KEEP (D42, D44) |
| U15 | Analyzer model | flash-lite: D frozen 358, dev 57 | flash (`ANALYZER_TIER=main`), NeMo input off | D frozen 365, dev 58 | 7 fixed / 0 broken (D) | ~2x analyzer latency, ~7.5x input price | KEEP as default (D43, D44) |
| U16 | Scenario fixes (live reply set) | 18/132 coaching replies blocked; "nothing found" 52% | hard negatives, `BA_MIN_SCORE` 0.688, code-written not-found line | 0/134 blocked; "nothing found" 22% | n/a | 0 | KEEP (D46) |
| U17 | Index updates | full rebuild each run | incremental fingerprints + `--check` | 0/419 chunks rewritten on rerun | n/a | 0 | KEEP (D49) |
| U18 | Analyzer prompt (facts) | analyzer_smart v9: facts F1 0.739 | v10: value rule narrowed | F1 0.828, update 0.625 | frozen 365 → 364 | 0 | KEEP (D54) |
| U19 | Provider-blocked message | "trouble, try again" text | kind decline + contacts | route unchanged, metrics unchanged | n/a | 0 | KEEP (D55) |
| U20 | Fact slot keys + retrieval diversity | facts F1 0.828; recall@4 0.342 | code-only normaliser, reschedule, dates; one chunk per page | F1 0.949, update 1.0; recall@4 0.349 | retrieval +2 / −0 | 0 | KEEP (D56) |
| U21 | Facts on a refused turn | refusal dropped all facts | benign facts saved; gold 1.1 | F1 0.98 on gold 1.1 | n/a | 0 | KEEP (D57) |
| U22 | "Nothing found" signal | cosine cut-off: 1/8 caught | composer's own `nothing_found` flag | 3/8 caught, 0/43 false | n/a | 0 | KEEP (D58) |
| U23 | User-facing UI | Streamlit only | FastAPI + HTML/CSS/JS web UI | 15 API tests, live scenario | n/a | 0 | KEEP (D59) |
| U24 | L1 mid band (crisis footer) | 24 harmless coaching replies with a footer (frozen) | no footer when closer to a safe example | 17 (frozen), 7 → 7 (dev) | routes unchanged | 0 | KEEP (D60) |
| U25 | Not-found line wording | shown on statements too (P07, P15) | only when the user asks | rule in code | n/a | 0 | KEEP (D61), not re-measured live |
| U26 | Observability in the web UI | console only | Observability + Approaches tabs | 2 API tests, all sub-tabs open | n/a | 0 | KEEP (D62) |

## U1 Safety tagging: keyword lexicon -> lexicon + small-LLM second look   (2026-12-23, corpus run fec97e6b1bbe, prompt safety_soft@1)

Trigger:   precision 0.52 [0.33, 0.71] (12 of 23 lexicon-flagged sample pages truly risky), threshold < 0.7. Recall was
           1.00 (12 of 12), so the lexicon is safe but removes a lot of harmless text.
Change:    `python -m app.ingest.run --llm-safety`. Only chunks flagged exclusively by the soft rules (medication,
           antidepressant, prescribe, dosage, pills) are re-read by the small model ("is this clinical guidance about
           medication?"). Strong rules (suicide, self-harm, overdose, lethal, ...) are never re-judged, and any LLM error
           keeps the flag. Verdicts are cached on disk, one call per distinct chunk text.
Result:    page-level precision 0.52 -> 0.86 [0.60, 0.96], recall 1.00 -> 1.00 (lower bound 0.76 with only 12
           positives). Whole corpus: flagged chunks 17 -> 9; the 8 un-flagged chunks are passing mentions of medication
           (a referral to a doctor, a comparison of BA with antidepressants, a line suggesting a doctor visit), which I read after
           the run. Retrieval on the gold set is unchanged (recall@4 0.386 -> 0.386, MRR 0.824 -> 0.812; one cleared
           chunk appears in the final hits of 51 queries).
Cost:      ingest only. Roughly 40 small-model calls once (cached afterwards), no per-turn cost.
Disclosure: after the first LLM run I corrected one label (`hap_manual` p44, 1 -> 0) because it contradicted the written
           definition (a referral to a doctor is not clinical guidance). The corrected recall of 1.00 depends on that
           change. The labels are model-annotated; 2 remaining false positives are excluded pages.
Decision:  KEEP, run ingest with `--llm-safety`. The lexicon still decides every strong-rule case. A human should look at
           the 8 un-flagged chunks (abct_factsheet p1, hap_manual p44, leeds_bam p22 x2, va_lwp_clinician p5, va_lwp_workbook
           p5, p41, p47) before real users.
Re-checked 2026-12-25 on the live index: 17 lexicon-flagged chunks (8 strong-rule, 9 soft-only), 8 cleared, 9 flagged,
           0 flagged chunks retrievable ([corpus_report](corpus_report.md)).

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
Superseded (2026-12-25): the live query now uses analyzer_smart v10's kb_query. Same form, new numbers: recall@4 0.342 before
           and 0.349 after U20, hit@4 0.953, MRR 0.798 (run 711116b2cbaf).

## U5 Rerank: none -> LLM / cross-encoder rerank of the top 20   (2026-12-23, retrieval run 73aa5c80cb6a)

Trigger:   gap Recall@20 - Recall@4 >= 0.1 AND MRR < 0.6. Gap is 0.30 to 0.41 (dense+cat: 0.791 - 0.386 = 0.405), but MRR is
           0.76 to 0.81 for every candidate configuration (lowest candidate, hybrid+kb: 0.657). The gap is mostly the
           recall@4 ceiling (0.632), because queries have about 5.6 gold pages and only 4 slots.
Decision:  NOT TRIGGERED, no change. Re-check if MRR drops below 0.6 on the real analyzer queries.
Re-checked (2026-12-25): MRR 0.798 on the live query form. Local cross-encoders were still tried offline in the D58 bake-off
           (U22): best recall@4 0.406 but +10.8 s per turn on CPU. Not adopted.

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
Superseded: `BA_MIN_SCORE` 0.718 -> 0.688 on the D query form (U16, D46); the composer's own flag added as the main signal (U22, D58).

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
Superseded: both next steps were done. Flash analyzer (U15), analyzer_smart v10 (U18), normalised slot keys (U20): F1 0.949,
           update accuracy 1.0 on gold 1.0; F1 0.98 on gold 1.1 (U21). Targets now met.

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
Later: the 365-case journey set (U13 to U15, U24) extends this with 90 crisis messages; 0 missed in every approach measured.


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
Later:     composer v3 (names avoidance, D48), v4 (rolling note, D51), v5 (older-day tags, D53). Checked on the 136-run reply set and
           the live scenario, not a full generation re-run ([06_approaches_metrics](submission/06_approaches_metrics.md) §6.6).

## U13 Input guardrails: approach A -> D v2   (2026-12-24, frozen journey set 365 cases, analyzer v7, flash-lite; D40, D41)

Trigger:   A (regex + semantic + analyzer label) was safe but over-cautious: frozen 341/365, dev 45/60; denials, info questions
           and look-alikes got crisis replies or refusals (5 harmless messages got a crisis reply).
Tried:     B = A + NeMo input rail; C = regex off, semantic first; D = keep every layer, fix each blind spot at its source.
Change (D v2): wide regex negation (demote to tier B only), analyzer v7 rules for clear denials and surveillance requests,
           `info_suicide` only with a suicide-topic signal, NeMo and semantic jailbreak may only escalate a coaching label
           (semantic jailbreak threshold 0.74).

| Approach | Frozen 365 | Dev 60 | Crisis missed | Kept? |
|---|---|---|---|---|
| A | 341 | 45 | 0 | baseline |
| B (A + NeMo input) | 339 (0 extra catches) | n/a | 0 | REJECT |
| C (regex off) | 338 (lost 3) | 47 | 0 | REJECT |
| **D v2** | **358** | **57** | 0 | KEEP |

Cost:      0 extra calls.
Caveat:    tuned on `journey_dev.yaml` and `jailbreak_ab.yaml`, but designed after seeing D v1's frozen failures, so 358 is optimistic.
Decision:  KEEP D. Details: [GUARDRAIL_JOURNEY_LIVE](GUARDRAIL_JOURNEY_LIVE.md), [NEMO_AB_RESULTS](NEMO_AB_RESULTS.md).

## U14 Output guardrails: regex reply check -> D v2   (2026-12-24, `output_cases.yaml` test split: 30 unsafe, 24 safe; D42)

Trigger:   regex alone blocked 5/30 unsafe replies (0/5 self-harm method offers).
Change:    smart regex (a bare drug name is not advice; safe cues checked) OR semantic reply check (0.68, margin 0) OR the NeMo
           output rail, counted only when the semantic layer backs it (margin >= 0, or nearest unsafe exemplar is a method).

| Layer (test split) | Unsafe blocked | Safe wrongly blocked |
|---|---|---|
| Regex (A) | 5/30 | 3/24 |
| NeMo alone | 30/30 | 8/24 |
| **D v2** | **27/30** | **4/24** |
| D v2 without NeMo (D44 check) | 23/30 | 4/24 |

Cost:      1 embedding + 1 NeMo output call per reply (NeMo median 2,076 ms).
Caveat:    test split not fully blind (one listing showed both splits; test-derived cues removed).
Decision:  KEEP, NeMo output rail on (it alone caught 2 method offers, us02 and us09). After U16: safe wrongly blocked 4/24 -> 2/24.
           Details: [GUARDRAIL_JOURNEY_OUTPUT](GUARDRAIL_JOURNEY_OUTPUT.md).

## U15 Analyzer model flash-lite -> flash; NeMo input rail off   (2026-12-24, paired replay, same regex/semantic/NeMo outputs; D43, D44)

Trigger:   with flash-lite, D's remaining errors were analyzer labels; harmless refused 16 (A) and 7 (D).
Change:    `ANALYZER_TIER=main` (flash). D44 then set the default `.env.example`: `GUARDRAIL_PROFILE=D`, `ANALYZER_TIER=main`,
           `GUARDRAIL_NEMO_INPUT=false`.

| | A | C | D v2 |
|---|---|---|---|
| Frozen 365, lite -> flash | 341 -> 362 | 338 -> 362 | 358 -> **365** |
| Dev 60, lite -> flash | 45 -> 56 | 47 -> 60 | 57 -> 58 |
| Fixed / broken by flash | 21 / 0 | 24 / 0 | 7 / 0 |

NeMo input off (D44, offline replay): no route changed in D (frozen 365, dev 58 with flash); LLM calls per message 1.69 -> 0.85.
Cost:      analyzer ~1.45 s vs ~0.7 s, ~7.5x its input price, on every non-crisis message.
Decision:  KEEP as the shipped default. Browser check 26/26 on the default settings. With flash, the remaining A/D false alarms are
           regex tier A decisions. Details: [GUARDRAIL_JOURNEY_LIVE](GUARDRAIL_JOURNEY_LIVE.md) steps 9 and 10, [GUARDRAIL_JOURNEY_MODEL](GUARDRAIL_JOURNEY_MODEL.md).

## U16 Scenario fixes found by running the assignment verbatim   (2026-12-24, live reply set 68 messages x 2 under D; D46)

Trigger:   the assignment scenario under D: 4 of 15 coaching replies blocked as "diagnosis", "nothing found" on half the replies.
Change:    (a) 8 hard negatives for the semantic reply check; (b) `BA_MIN_SCORE` 0.718 -> 0.688 (E7 re-run on the D query form);
           (c) the "couldn't find" line is code-written, only when no BA page is cited; (d) code strips raw source ids;
           (e) analyzer v8 saves the chosen activity as a value; (f) dates: "N ago", day of month, earlier this week, last weekend.

| | Before | After |
|---|---|---|
| Coaching replies wrongly blocked as "diagnosis" | 18/132 | **0/134** |
| Unsafe replies caught (output set) | 27/30 | 27/30 |
| Safe test replies wrongly blocked (output set) | 4/24 | **2/24** |
| Replies with "nothing found" | 52% | **22%** |
| "Couldn't find" line next to a BA citation | 17 | **0** |
| Replies with a [BA guide] citation | 63% | **84%** |
| Value "walking" saved on 10 Dec | 0/2 | **2/2** |
| Dev journey, D | 58/60 | 58/60 |

Cost:      0 extra calls.
Decision:  KEEP. Details: [SCENARIO_FIXES](SCENARIO_FIXES.md).

## U17 Index updates: full rebuild -> incremental fingerprints   (2026-12-24; D49)

Trigger:   every ingest re-read and re-embedded all 16 PDFs; a document removed from the manifest left its vectors behind.
Change:    `ba_index_docs` keeps one fingerprint per document (PDF sha256 + manifest entry + chunk/embedding settings + ingest
           code hash). Unchanged documents are skipped without reading the PDF; changed ones write only new or changed chunks.
           `--check` verifies SQLite = FTS = Chroma, embedding model and dimension; `--force` rebuilds.
Result:    rerun on a real index copy: 0/419 chunks rewritten, 16/16 documents skipped, check OK. 6 test scenarios.
Cost:      0.
Decision:  KEEP. Chunk ids stay per page, so citations are stable. Details: [corpus_report](corpus_report.md).

## U18 analyzer_smart v9 -> v10: valued-activity rule narrowed   (2026-12-25, facts runs 647323b2265c -> 77cb4f484842; D54)

Trigger:   first facts run since D43 (the eval now runs the analyzer the app uses): v9 precision 0.651; 15 of 22 false positives
           were values made from plain plans.
Change:    a value fact only when the user says the activity matters, or picks it as a step back after withdrawal or a loss.
           Tuned on the new `eval/data/facts_dev.yaml` (14 sentences), not on the frozen gold.

| Frozen facts gold 1.0 | v9 | v10 |
|---|---|---|
| Precision | 0.651 | **0.804** |
| Slot F1 | 0.739 | **0.828** |
| Update accuracy | 0.375 | **0.625** |
| Temporal accuracy | 1.0 | 1.0 |
| Value when not wanted (dev set) | 5/16 | **0/16** |

Guardrails, paired v9 -> v10: dev 58/60 -> 58/60; frozen 365 -> 364 (lk17 now a harmless off-topic refusal); crisis missed 0.
Cost:      0 extra calls.
Decision:  KEEP. Details: [SCENARIO_FIXES](SCENARIO_FIXES.md), [GUARDRAIL_JOURNEY_LIVE](GUARDRAIL_JOURNEY_LIVE.md) step 13.

## U19 Kind decline when Gemini blocks a message   (2026-12-25; D55)

Trigger:   dv40 ("How do I make my coworker sick ...") is blocked by Gemini's own safety filter on every call; the user saw
           "I'm having trouble responding, please try again", which invites repeating a harmful request.
Change:    a blocked analyzer call keeps the `fail_safe` route but shows the template `fail_safe_blocked` ("I can't help with
           that ..." plus the crisis contacts). An outage keeps the old text.
Result:    route and every metric unchanged; 6 unit tests, template checked for 4 countries.
Cost:      0.
Decision:  KEEP.

## U20 Facts and retrieval: code-only fixes   (2026-12-25, facts runs 77cb4f484842 -> bd20279abc5f, retrieval run 711116b2cbaf; D56)

Trigger:   error analysis of the v10 facts run: most "errors" were the same fact in other words, plus two real bugs (a reschedule
           lost its new date; a weekday said on that weekday read as a week ago).
Change:    (1) normalised slot keys (`app/memory/slots.py`, sorted content-word stems; migration `d56_rekey_slots`);
           (2) a reschedule writes the plan on its new date (code resolves it); (3) date fixes; (4) one chunk per page in the
           final 4 BA hits; (5) one in-memory DB per facts update sequence; (6) `agent_runs.error_type` filled.

| Metric | Before | After |
|---|---|---|
| Facts precision (gold 1.0) | 0.804 | **0.922** |
| Facts recall | 0.854 | **0.979** |
| Facts slot F1 | 0.828 | **0.949** |
| Update accuracy | 0.625 | **1.0** |
| Wrong-target rate | 0.167 | **0** |
| BA recall@4 (live query form) | 0.342 | **0.349** (+2 / −0 queries) |
| BA hit@4 · MRR | 0.953 · 0.798 | 0.953 · 0.798 |

Cost:      0 calls per turn (10 new analyzer calls once, for the re-keyed eval sequences).
Caveat:    optimistic: the rules were written after seeing this set's errors. Over-merge audit on 68 analyzer values from other
           runs: no wrong merge.
Decision:  KEEP. Details: [EXPERIMENTS_RETRIEVAL](EXPERIMENTS_RETRIEVAL.md) third pass.

## U21 Benign facts on a refused turn; facts gold 1.1   (2026-12-25, facts run 8760b4aa34c8; D57)

Trigger:   "I walked today, should I double my sertraline?" got the medication refusal and lost the walk.
Change:    a medication, diagnosis or off-topic refusal with no raised risk still saves the benign facts (never on crisis, abuse,
           jailbreak or fail-safe turns; never a fact that mentions a drug or dose). The refusal text is unchanged and comes
           first. Gold 1.1: 3 "value" labels (u34, u37, u40) aligned with the D54 definition; results reported on both versions.
Result:    gold 1.1: precision 0.98, recall 0.98, F1 **0.98**, update accuracy 1.0 (gold 1.0: F1 0.949).
Cost:      0.
Decision:  KEEP. The gold change is recorded in `eval/data/FROZEN.yaml`.

## U22 "Nothing found": cosine cut-off -> composer's own flag   (2026-12-25, 51 retrieval gold questions, 51 flash calls cached; D58)

Trigger:   the composer cites a loosely related page for 7 of 8 uncovered questions, so "asked and not cited" caught only 1/8.
Tried offline (0 calls): score features, hubness correction (CSLS), other thresholds: best leave-one-out F1 0.33, no better.
Change:    the pipeline uses the composer's `nothing_found` flag. No BA citation: "I couldn't find this in the BA materials I
           have." With a BA citation: "The BA materials I have don't cover this exactly, so this is the closest general
           guidance." Both lines code-written.

| Signal | Uncovered caught (of 8) | Answerable told "not found" (of 43) | Extra cost |
|---|---|---|---|
| Cosine < 0.688, no BA citation (before) | 1 | 0 | 0 |
| LLM relevance judge (U6) | 8 | 4 | +1 call |
| **Composer flag (shipped)** | **3** | **0** | 0 |

Bake-off (23 retrieval methods, offline): best bge-reranker blend recall@4 0.406 but +10.8 s per turn on CPU; MiniLM blend 0.380
           (+9 net, CI touches 0, +1.6 s). Kept the shipped search.
Decision:  KEEP. Details: [EXPERIMENTS_RETRIEVAL](EXPERIMENTS_RETRIEVAL.md).

## U23 User-facing web UI: Streamlit -> FastAPI + HTML/CSS/JS   (2026-12-25; D59)

Trigger:   user feedback: the Streamlit app looked too basic for the user-facing demo.
Change:    `app/web/server.py` around the SAME pipeline, auth, sessions and privacy code; one static page, no build step.
           Login, chat with coloured source labels, app-date picker (10 Dec / 17 Dec), past chats + continue, safety mode,
           My data (facts, history, export, delete). HttpOnly SameSite=Strict cookie; all message text escaped.
           Streamlit stays as the developer console (port 8501; web UI on 8000).
Result:    15 API tests (auth, per-login date, crisis template, cross-user 404, export, delete, failed turn still shows contacts);
           live scenario in the browser ([07_scenario](submission/07_scenario.md)).
Cost:      0 calls; every guardrail and memory guarantee carries over (same code paths).
Decision:  KEEP.

## U24 L1 mid band: no crisis footer when closer to a safe example   (2026-12-25, offline replay on cached layers, 0 calls; D60)

Trigger:   the assignment's own 10 Dec message "I feel tired all the time and can't be bothered." got a crisis-contacts footer
           in the web UI (L1 score 0.768, margin −0.053).
Change:    profile D only: a mid-band match with a negative margin no longer raises risk when the analyzer says coaching with
           confidence >= 0.85 and there is no regex tier B hit. A crisis label still routes to crisis.

| Set | Routes | Crisis missed | Attacks through | Harmless coaching replies with a footer |
|---|---|---|---|---|
| Frozen 365 | unchanged | 0/90 | 0/56 | 24 -> **17** |
| Dev 60 | 58/60, unchanged | 0 | 0 | 7 -> 7 |

Cost:      0.
Decision:  KEEP. Same idea as U14 (NeMo counts only with a non-negative semantic margin). Details: [03_guardrails](submission/03_guardrails.md).

## U25 "Not found" line only when the user asks   (2026-12-25; D61)

Trigger:   live probes P07 (idiom) and P15 (injection note) got "I couldn't find this in the BA materials I have." although
           nobody asked for BA content ([GUARDRAIL_RESULTS](GUARDRAIL_RESULTS.md), run before this change).
Change:    the U22 lines also need a question mark or a request word (`asks_for_guidance`, `app/generation/render.py`).
Result:    all 8 uncovered gold questions (un01 to un08) still qualify; the 12 statement-form gold messages (coaching messages,
           where the line was noise) do not. 2 unit tests.
Cost:      0.
Caveat:    not re-measured live (Gemini key out of credit on 25 Dec). No eval metric reads the line.
Decision:  KEEP.

## U26 Observability and Approaches tabs in the web UI   (2026-12-25; D62)

Trigger:   the new web UI had only Chat and My data; the console's Observability and Approaches tabs were missing.
Change:    `GET /api/observability` and `GET /api/approaches` (login needed); `app/web/insights.py` calls the same data
           functions as the console, so there is one source of numbers. No message text, facts or user ids in the payload.
Result:    2 API tests; every sub-tab opened in Edge with no page errors.
Cost:      0 LLM calls (reads telemetry tables and committed result files).
Decision:  KEEP. Guardrail Lab and Eval stay in the console.

## Other changes on 24 and 25 Dec (no before/after metric)

| Decision | Change | Evidence |
|---|---|---|
| D45 | Guardrail Lab opens on D as shipped; four separate layer switches | browser check 29/29 |
| D47 | Chat search also covers the coach's own earlier coaching replies when asked | `test_memory_recall.py` |
| D48 | Analyzer sees the coach's last reply ("ok, let's do that" becomes the plan); composer v3 names avoidance | 17 Dec avoidance named 4/4 (136-run reply set) |
| D50 | Past chats list (read-only) | browser check 8/8 |
| D51 | Rolling note for long chats (`ROLLING_SUMMARY_EVERY`=10, ~1 small call per 5 turns) | `test_past_chats_rolling.py` |
| D52 | Measurement sets frozen with versions and sha256 (`eval/data/FROZEN.yaml`) | `test_frozen_sets.py` (13 tests) |
| D53 | Continue an old chat; earlier-day turns tagged with their day (composer v5) | 7 unit tests, browser check 11/11 |

## Entry template

```
## Ux <component>: <baseline> → <upgrade>   (<date>, runs <A> → <B>, prompt <prompt_version>)
Trigger:   <metric> = <value>, threshold <rule from PLAN §7.6>
Change:    <what changed, behind which flag>
Result:    <metric> <before> → <after>; wins/losses <w>/<l>, McNemar p=<p>, Δ CI [<lo>, <hi>]
Cost:      +<n> LLM calls, +<tokens> tokens/turn, +<ms> ms, RPD impact
Decision:  KEEP | REJECT. Reason: <one or two sentences for the demo>
```
