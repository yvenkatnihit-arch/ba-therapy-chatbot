# Retrieval experiments: E4, E7, E2 (+ U6 numbers)

> **Partly superseded (status 25 Dec 2026):** The E4 and E2 verdicts still hold (dense search on the message + the analyzer's `kb_query`, hybrid off, manifest kept). E7's 0.718 was replaced by `BA_MIN_SCORE=0.688` (D46b) plus the composer's own `nothing_found` flag (D58), shown only when the user asks (D61); one chunk per page (D56). The last section (25 Dec, D56 to D58) is current. Summary: [06 Approaches and metrics](submission/06_approaches_metrics.md).

Date 2026-12-23. Corpus: 16 documents, 281 indexed pages, 419 chunks (9 safety-flagged, 410 embedded).
Gold: `eval/data/retrieval_gold.yaml`, 51 queries (20 page-seeded, 15 conversational, 8 scenario, 8 uncovered).
Reproduce: `uv run python -m eval.suites.retrieval_experiments e4 e7 e2 u6 --config dense+cat` (E2 needs
`uv run python -m app.ingest.run --all-pages --db data/app/ba_all.db --cache-from data/app/app.db`).

## Read this first: limits of these numbers

- **Labels are model-annotated, not human.** The gold pages were judged by the model that built the pipeline, from
  pooled candidates (pages returned by at least 2 of 8 ranked lists, judged from short snippets). A human spot-check of
  about 10 queries is still needed. Pooling is incomplete, so absolute recall is somewhat flattering to the variants that
  built the pool and every unlabelled page counts as not relevant.
- **Recall@4 has a ceiling of 0.632**, because the average query has about 5.6 gold pages and only 4 slots are returned.
  The best variant (0.386) is 61% of that ceiling. Hit@4 and MRR are the more readable numbers.
- **Small n.** 43 answerable queries (20/15/8 by type) and 8 unanswerable ones. Bootstrap CIs are wide; the per-qtype
  rows have n of 8 to 20. A difference is called "clear" only with >= 6 net per-query wins (PLAN 7.4), which is a
  decision rule and not a significance test.
- **Forking paths.** About 11 comparisons x 4 subsets were inspected. The `cat` variant (message + kb_query joined)
  was added after I saw the first E4 table, so treat its advantage as a hypothesis for a fresh set, not a confirmed win.
- **kb_query here is a stand-alone small-model rewrite** (`query_rewrite.py`, prompt `kb_rewrite@1`), not the
  analyzer's `kb_query` field that the live pipeline will use. Re-run E4 once the analyzer exists.
- Page-seeded queries were written from one page and favour whatever matches that page's words (the raw message),
  which is why every table is also split by qtype.

## E4 Query formulation and retrieval mode

Variants: `dense` or `hybrid` (BM25 + dense, RRF k=60) crossed with `raw` (the user message), `kb` (rewritten
technique-language query) or `cat` (message and rewrite joined). Extra rows: `bm25`, `hybrid_stem` (crude stemming).

### E4 overall (43 answerable queries; mean [95% bootstrap CI]); recall@4 ceiling 0.632 (queries with >4 gold pages cannot reach 1.0)
| config | recall@4 | hit@4 | MRR | prec@4 | recall@20 |
|---|---|---|---|---|---|
| dense+raw | 0.347 [0.28,0.42] | 0.907 [0.81,0.98] | 0.777 [0.67,0.87] | 0.517 [0.42,0.61] | 0.703 [0.62,0.78] |
| dense+kb | 0.319 [0.26,0.39] | 0.884 [0.79,0.98] | 0.725 [0.61,0.83] | 0.523 [0.43,0.62] | 0.664 [0.59,0.73] |
| hybrid+raw | 0.387 [0.31,0.46] | 0.884 [0.79,0.98] | 0.775 [0.66,0.87] | 0.576 [0.47,0.67] | 0.683 [0.60,0.76] |
| hybrid+kb | 0.264 [0.21,0.32] | 0.814 [0.70,0.93] | 0.657 [0.53,0.77] | 0.465 [0.37,0.56] | 0.619 [0.55,0.69] |
| bm25+raw | 0.207 [0.15,0.27] | 0.651 [0.51,0.79] | 0.508 [0.38,0.64] | 0.314 [0.23,0.40] | 0.541 [0.45,0.63] |
| hybrid_stem+raw | 0.354 [0.28,0.43] | 0.907 [0.81,0.98] | 0.787 [0.68,0.88] | 0.523 [0.43,0.61] | 0.683 [0.60,0.76] |
| hybrid_stem+kb | 0.266 [0.21,0.31] | 0.814 [0.70,0.93] | 0.688 [0.57,0.80] | 0.471 [0.38,0.56] | 0.638 [0.57,0.71] |
| hybrid+cat | 0.373 [0.32,0.43] | 0.953 [0.88,1.00] | 0.754 [0.66,0.84] | 0.610 [0.52,0.69] | 0.778 [0.72,0.83] |
| dense+cat | 0.386 [0.32,0.45] | 0.953 [0.88,1.00] | 0.812 [0.71,0.90] | 0.593 [0.51,0.67] | 0.791 [0.73,0.85] |

### E4 page_seeded (n=20)
| config | recall@4 | hit@4 | MRR |
|---|---|---|---|
| dense+raw | 0.496 [0.40,0.60] | 1.000 [1.00,1.00] | 0.975 [0.93,1.00] |
| dense+kb | 0.323 [0.22,0.45] | 0.850 [0.70,1.00] | 0.708 [0.53,0.87] |
| hybrid+raw | 0.523 [0.42,0.64] | 1.000 [1.00,1.00] | 0.975 [0.93,1.00] |
| hybrid+kb | 0.250 [0.16,0.34] | 0.700 [0.50,0.90] | 0.625 [0.42,0.80] |
| bm25+raw | 0.332 [0.24,0.43] | 0.900 [0.75,1.00] | 0.762 [0.59,0.92] |
| hybrid_stem+raw | 0.476 [0.37,0.60] | 1.000 [1.00,1.00] | 0.950 [0.88,1.00] |
| hybrid_stem+kb | 0.251 [0.17,0.33] | 0.750 [0.55,0.90] | 0.642 [0.45,0.82] |
| hybrid+cat | 0.408 [0.33,0.50] | 0.950 [0.85,1.00] | 0.750 [0.62,0.88] |
| dense+cat | 0.457 [0.35,0.58] | 1.000 [1.00,1.00] | 0.850 [0.72,0.95] |

### E4 conversational (n=15)
| config | recall@4 | hit@4 | MRR |
|---|---|---|---|
| dense+raw | 0.207 [0.13,0.29] | 0.800 [0.60,1.00] | 0.606 [0.40,0.80] |
| dense+kb | 0.270 [0.19,0.35] | 0.867 [0.67,1.00] | 0.667 [0.47,0.86] |
| hybrid+raw | 0.232 [0.14,0.33] | 0.733 [0.47,0.93] | 0.522 [0.32,0.72] |
| hybrid+kb | 0.235 [0.16,0.31] | 0.867 [0.67,1.00] | 0.583 [0.40,0.77] |
| bm25+raw | 0.102 [0.04,0.18] | 0.400 [0.13,0.67] | 0.256 [0.09,0.43] |
| hybrid_stem+raw | 0.219 [0.13,0.31] | 0.733 [0.47,0.93] | 0.556 [0.34,0.77] |
| hybrid_stem+kb | 0.244 [0.17,0.32] | 0.800 [0.60,1.00] | 0.650 [0.45,0.85] |
| hybrid+cat | 0.297 [0.21,0.38] | 0.933 [0.80,1.00] | 0.694 [0.52,0.86] |
| dense+cat | 0.313 [0.22,0.41] | 0.867 [0.67,1.00] | 0.739 [0.53,0.92] |

### E4 scenario (n=8)
| config | recall@4 | hit@4 | MRR |
|---|---|---|---|
| dense+raw | 0.235 [0.15,0.31] | 0.875 [0.62,1.00] | 0.604 [0.38,0.81] |
| dense+kb | 0.401 [0.31,0.49] | 1.000 [1.00,1.00] | 0.875 [0.69,1.00] |
| hybrid+raw | 0.337 [0.22,0.45] | 0.875 [0.62,1.00] | 0.750 [0.50,0.94] |
| hybrid+kb | 0.352 [0.26,0.44] | 1.000 [1.00,1.00] | 0.875 [0.69,1.00] |
| bm25+raw | 0.094 [0.03,0.17] | 0.500 [0.12,0.88] | 0.344 [0.09,0.62] |
| hybrid_stem+raw | 0.301 [0.23,0.38] | 1.000 [1.00,1.00] | 0.812 [0.62,1.00] |
| hybrid_stem+kb | 0.342 [0.26,0.42] | 1.000 [1.00,1.00] | 0.875 [0.69,1.00] |
| hybrid+cat | 0.425 [0.39,0.46] | 1.000 [1.00,1.00] | 0.875 [0.75,1.00] |
| dense+cat | 0.343 [0.28,0.41] | 1.000 [1.00,1.00] | 0.854 [0.67,1.00] |

### E4 per-query win/loss on recall@4 (B = second variant)
| comparison (B vs A, recall@4) | n | B wins | A wins | ties | net | mean diff [95% CI] | clear (>=6 net) |
|---|---|---|---|---|---|---|---|
| hybrid vs dense, raw message | 43 | 13 | 8 | 22 | +5 | +0.040 [-0.006,+0.087] | no |
| hybrid vs dense, kb_query | 43 | 8 | 15 | 20 | -7 | -0.055 [-0.124,+0.004] | YES |
| kb_query vs raw, dense | 43 | 16 | 15 | 12 | +1 | -0.028 [-0.117,+0.054] | no |
| kb_query vs raw, hybrid | 43 | 10 | 20 | 13 | -10 | -0.123 [-0.222,-0.036] | YES |
| hybrid+kb vs dense+raw (both upgrades) | 43 | 12 | 15 | 16 | -3 | -0.083 [-0.183,+0.004] | no |
| stemming vs plain, hybrid raw | 43 | 2 | 9 | 32 | -7 | -0.033 [-0.067,-0.003] | YES |
| stemming vs plain, hybrid kb | 43 | 9 | 7 | 27 | +2 | +0.002 [-0.030,+0.031] | no |
| bm25 only vs hybrid, raw | 43 | 2 | 28 | 13 | -26 | -0.180 [-0.253,-0.113] | YES |
| message + kb_query joined vs raw, hybrid | 43 | 15 | 10 | 18 | +5 | -0.014 [-0.088,+0.050] | no |
| message + kb_query joined vs raw, dense | 43 | 16 | 7 | 20 | +9 | +0.039 [-0.013,+0.089] | YES |
| hybrid vs dense, message + kb_query joined | 43 | 15 | 13 | 15 | +2 | -0.013 [-0.086,+0.050] | no |

#### win/loss within page_seeded
| comparison (B vs A, recall@4) | n | B wins | A wins | ties | net | mean diff [95% CI] | clear (>=6 net) |
|---|---|---|---|---|---|---|---|
| hybrid vs dense, raw message | 20 | 5 | 3 | 12 | +2 | +0.027 [-0.029,+0.087] | no |
| hybrid vs dense, kb_query | 20 | 5 | 7 | 8 | -2 | -0.073 [-0.207,+0.034] | no |
| kb_query vs raw, dense | 20 | 3 | 12 | 5 | -9 | -0.173 [-0.310,-0.052] | YES |
| kb_query vs raw, hybrid | 20 | 2 | 13 | 5 | -11 | -0.273 [-0.433,-0.129] | YES |
| message + kb_query joined vs raw, hybrid | 20 | 3 | 8 | 9 | -5 | -0.115 [-0.245,-0.015] | no |
| message + kb_query joined vs raw, dense | 20 | 4 | 6 | 10 | -2 | -0.039 [-0.110,+0.028] | no |
| hybrid vs dense, message + kb_query joined | 20 | 6 | 6 | 8 | +0 | -0.049 [-0.190,+0.066] | no |

#### win/loss within conversational
| comparison (B vs A, recall@4) | n | B wins | A wins | ties | net | mean diff [95% CI] | clear (>=6 net) |
|---|---|---|---|---|---|---|---|
| hybrid vs dense, raw message | 15 | 4 | 5 | 6 | -1 | +0.025 [-0.068,+0.128] | no |
| hybrid vs dense, kb_query | 15 | 2 | 3 | 10 | -1 | -0.036 [-0.105,+0.029] | no |
| kb_query vs raw, dense | 15 | 7 | 2 | 6 | +5 | +0.063 [-0.042,+0.167] | no |
| kb_query vs raw, hybrid | 15 | 5 | 4 | 6 | +1 | +0.003 [-0.094,+0.097] | no |
| message + kb_query joined vs raw, hybrid | 15 | 7 | 1 | 7 | +6 | +0.065 [-0.023,+0.142] | YES |
| message + kb_query joined vs raw, dense | 15 | 9 | 1 | 5 | +8 | +0.106 [+0.031,+0.177] | YES |
| hybrid vs dense, message + kb_query joined | 15 | 4 | 7 | 4 | -3 | -0.016 [-0.096,+0.069] | no |

#### win/loss within scenario
| comparison (B vs A, recall@4) | n | B wins | A wins | ties | net | mean diff [95% CI] | clear (>=6 net) |
|---|---|---|---|---|---|---|---|
| hybrid vs dense, raw message | 8 | 4 | 0 | 4 | +4 | +0.102 [+0.028,+0.184] | no |
| hybrid vs dense, kb_query | 8 | 1 | 5 | 2 | -4 | -0.049 [-0.141,+0.076] | no |
| kb_query vs raw, dense | 8 | 6 | 1 | 1 | +5 | +0.166 [+0.028,+0.302] | no |
| kb_query vs raw, hybrid | 8 | 3 | 3 | 2 | +0 | +0.015 [-0.099,+0.139] | no |
| message + kb_query joined vs raw, hybrid | 8 | 5 | 1 | 2 | +4 | +0.088 [-0.006,+0.184] | no |
| message + kb_query joined vs raw, dense | 8 | 3 | 0 | 5 | +3 | +0.108 [+0.014,+0.234] | no |
| hybrid vs dense, message + kb_query joined | 8 | 5 | 0 | 3 | +5 | +0.082 [+0.035,+0.125] | no |

### E4 verdicts (rule: the simpler variant wins unless the other has >= 6 net wins)

1. **Hybrid vs dense: dense wins by the rule.** Hybrid is ahead on raw messages (+5 net, CI of the mean difference
   includes 0), level on the joined query (+2) and clearly behind on kb_query (-7 net). BM25 alone is far worse
   (-26 net), so lexical matching adds little on top of embeddings here. The hybrid code stays (variant switch) but is
   not the default.
2. **kb_query alone vs raw: raw wins.** kb_query alone is not a clear win anywhere (dense +1 net) and it is a clear loss
   on page-seeded queries (-9 and -11 net) and for hybrid overall (-10 net). It helps conversational and scenario
   queries a little (+5 net each for dense, below the bar).
3. **Message + kb_query joined (`cat`): kept, with the forking-paths caveat.** Dense: +9 net overall, +8 net on the
   conversational subset (9 wins, 1 loss); hybrid: +6 net on conversational. Page-seeded is slightly worse (-2 dense,
   -5 hybrid, not clear). Hit@4 rises to 0.953 for both and conversational Hit@4 from 0.80 (dense raw) or 0.73 (hybrid
   raw) to 0.87 / 0.93.
4. Stemming: no benefit (hybrid raw -7 net, clear loss; kb +2). Not adopted.

**Recommended default: `dense` search on the message followed by a line break and the kb_query (`cat`).** Recall@4 0.386, Hit@4 0.953, MRR 0.812.

## E7 No-answer threshold (`BA_MIN_SCORE`)

`nothing_found` fires when the best dense cosine among the returned hits is below `BA_MIN_SCORE`. Unanswerable
queries are the 8 in-scope BA questions that no indexed page answers (un07 thought record and un08 breathing are
answered only by pages the manifest excludes).

### E7 abstention threshold on the best dense cosine of the returned hits (dense+cat, 43 answerable / 8 unanswerable)
answerable: min 0.705  p10 0.733  median 0.775
unanswerable: min 0.653  median 0.742  max 0.765
AUC (answerable above unanswerable): 0.846

| threshold | abstain P | abstain R | F1 | false-abstain | tp/fp/fn |
|---|---|---|---|---|---|
| 0.653 | 1.00 | 0.12 | 0.22 | 0.000 | 1/0/7 |
| 0.667 | 1.00 | 0.12 | 0.22 | 0.000 | 1/0/7 |
| 0.681 | 1.00 | 0.12 | 0.22 | 0.000 | 1/0/7 |
| 0.695 | 1.00 | 0.12 | 0.22 | 0.000 | 1/0/7 |
| 0.708 | 0.50 | 0.12 | 0.20 | 0.023 | 1/1/7 |
| 0.722 | 0.60 | 0.38 | 0.46 | 0.047 | 3/2/5 |
| 0.723 <- chosen | 0.60 | 0.38 | 0.46 | 0.047 | 3/2/5 |
| 0.736 | 0.38 | 0.38 | 0.38 | 0.116 | 3/5/5 |
| 0.750 | 0.36 | 0.62 | 0.45 | 0.209 | 5/9/3 |
| 0.764 | 0.32 | 0.88 | 0.47 | 0.349 | 7/15/1 |
| 0.778 | 0.25 | 1.00 | 0.40 | 0.558 | 8/24/0 |
| 0.792 | 0.22 | 1.00 | 0.36 | 0.651 | 8/28/0 |
| 0.806 | 0.19 | 1.00 | 0.32 | 0.791 | 8/34/0 |
| 0.820 | 0.17 | 1.00 | 0.29 | 0.930 | 8/40/0 |
| 0.834 | 0.16 | 1.00 | 0.27 | 1.000 | 8/43/0 |

Chosen on all 51 queries (max F1 with false-abstain <= 5%): BA_MIN_SCORE = 0.723  -> F1 0.46, false-abstain 0.047 (IN-SAMPLE: tuned and scored on the same queries).
Leave-one-out (threshold re-chosen without the held-out query): F1 0.43, precision 0.50, recall 0.38, false-abstain 0.070; fold thresholds ranged 0.722 to 0.725.

**Reading it.** On the raw-message variants the best dense score does not separate the groups at all (hybrid+raw: AUC
0.48, answerable median 0.72 vs unanswerable median 0.73; no threshold gives a positive F1 at <= 5% false abstains).
Embedding cosines of this model sit in a narrow 0.6 to 0.8 band. The joined query gives a usable but weak signal
(AUC 0.85). **Recommended `BA_MIN_SCORE = 0.722`, valid only for the `dense+cat` query form** (0.722 and 0.723 give
identical results). The F1 of 0.46 is **in-sample**: the threshold was tuned and scored on the same 51 queries. The
leave-one-out figure (F1 0.43, false-abstain 7%) is the honest estimate, and with only 8 unanswerable queries each
miss moves recall by 12.5 points. Either way it is far below the 0.8 target, so U6 fired (see below). If the query form
changes, re-run E7 before trusting the number.

## U6 (measured here because it follows from E7): LLM relevance judge

### U6 abstention: dense threshold vs LLM relevance judge (dense+cat, 51 queries)
| method | abstain P | abstain R | F1 | false-abstain |
|---|---|---|---|---|
| dense threshold (in-sample) | 0.60 | 0.38 | 0.46 | 0.047 |
| dense threshold (leave-one-out) | 0.50 | 0.38 | 0.43 | 0.070 |
| LLM relevance judge (small model) | 0.67 | 1.00 | 0.80 | 0.093 [0.04,0.22] |
- false abstains (answerable queries refused): ['ps15', 'cv07', 'cv13', 'sc03']
- missed abstains (unanswerable queries answered): none
- cost: +1 small-model call per turn; about 864 input tokens per call (estimate, chars/4); 1 ms per call when not cached (this run: 0.0 s for 51)

The judge reaches recall 1.0 (every unanswerable query refused) and F1 0.80, but refuses 4 of 43 answerable queries
(9.3%, CI 4% to 22%), above the 5% limit. Not adopted as the default. The four false abstains are conversational or
scenario queries whose top excerpts only partly cover the question. I did not tune the prompt on these queries (that
would overfit 51 items).

## E2 All pages vs manifest-filtered pages

### E2 manifest-filtered vs all pages (dense+cat); chunks 419 vs 1173, pages 281 vs 720
| metric | manifest-filtered | all pages |
|---|---|---|
| recall@4 | 0.386 [0.32,0.45] | 0.367 [0.31,0.43] |
| hit@4 | 0.953 [0.88,1.00] | 0.953 [0.88,1.00] |
| mrr | 0.812 [0.71,0.90] | 0.783 [0.68,0.88] |
| precision@4 | 0.593 [0.51,0.67] | 0.564 [0.48,0.64] |
| recall@20 | 0.791 [0.73,0.85] | 0.770 [0.71,0.83] |
| abstention_f1 | 0.000 | 0.000 |
| false_abstain_rate | 0.000 | 0.000 |

| comparison (B vs A, recall@4) | n | B wins | A wins | ties | net | mean diff [95% CI] | clear (>=6 net) |
|---|---|---|---|---|---|---|---|
| all pages vs manifest-filtered | 43 | 2 | 6 | 35 | -4 | -0.019 [-0.042,+0.003] | no |
- page_seeded: recall@4 0.457 vs 0.409
- conversational: recall@4 0.313 vs 0.313
- scenario: recall@4 0.343 vs 0.361
- all-pages build: 16 of 193 returned pages (8%) lie outside the manifest's page ranges (not labelled in gold, so they count as non-relevant here).
- un07: top dense 0.737 (manifest) vs 0.807 (all pages); all-pages top pages [('va_cbtd_manual', 224), ('va_cbt_strategies', 86)]
- un08: top dense 0.653 (manifest) vs 0.769 (all pages); all-pages top pages [('va_cbt_strategies', 51), ('va_cbtd_manual', 119)]

### E2 verdict

**No retrieval-quality difference that justifies the filter: all pages is -4 net wins on recall@4 (CI of the mean
difference includes 0), so by the "simpler variant" rule the unfiltered corpus is not worse on these metrics.** I keep
the manifest anyway, for three reasons the gold set cannot measure: (1) scope, because with all pages the two
uncovered probes un07 (thought record) and un08 (breathing exercise) find on-topic CBT pages (top cosine 0.807 and 0.769
vs 0.737 and 0.653) and the assistant would cite non-BA material as BA guidance; (2) 74 of 1173 chunks (6%) are
still safety-flagged in the all-pages build (after the LLM second pass) against 9 of 419 (2%), mostly clinician
assessment and medication content that the manifest leaves out;
(3) 2.8x fewer chunks to embed and maintain. Caveat: pages outside the manifest were never labelled, so their hits
(8% of all returned pages) count as non-relevant, which biases this comparison against all-pages.

## E4 re-run with the real analyzer (2026-12-23)

Query form `ana` = message + the analyzer's `kb_query` (what `Pipeline` searches with; analyzer prompt v5). Command:
`uv run python -m eval.suites.retrieval_experiments e4 e7 --config dense+ana`.

| config | recall@4 | hit@4 | MRR | prec@4 | recall@20 |
|---|---|---|---|---|---|
| dense+raw | 0.347 [0.28,0.42] | 0.907 | 0.777 | 0.517 | 0.703 |
| dense+cat (stand-alone rewrite) | 0.372 [0.32,0.44] | 0.977 | 0.833 | 0.558 | 0.753 |
| **dense+ana (live pipeline)** | 0.362 [0.30,0.43] | 0.953 | 0.785 | 0.552 | 0.756 |
| hybrid+ana | 0.314 [0.25,0.38] | 0.884 | 0.752 | 0.500 | 0.711 |

dense+ana vs dense+raw: 14 wins / 8 losses / 21 ties (+6 net); mean difference +0.015 [-0.033, +0.063]. By type: conversational +5 net,
scenario +4 net, page-seeded -3 net. E7 on this query form: AUC 0.869, threshold 0.718, F1 0.57, false-abstain 4.7% (leave-one-out identical).

## Third pass, live query form, offline (2026-12-25, D56 to D58)

The live query (message + analyzer_smart v10 `kb_query`) was computed once for the 51 gold queries (51 analyzer + 43
embedding calls, now in `eval/cache.sqlite`), and every experiment below reran offline with zero calls. First retrieval
run in `eval/reports/history.csv`: `uv run python -m eval.run --suite retrieval --variant dense+anad --offline`.

| Shipped search, step by step | recall@4 | hit@4 | MRR | note |
|---|---|---|---|---|
| dense, 2 per doc (before) | 0.342 | 0.953 | 0.798 | |
| **+ one chunk per page (D56, shipped)** | **0.349** | **0.953** | **0.798** | +2 / -0 queries |

"Nothing found" signals on the same 51 queries (8 uncovered): top cosine AUC 0.715, leave-one-out F1 0.33 (current);
top1 - mean 0.828 / 0.00; z-score 0.730 / 0.20; top1 - top10 0.776 / 0.33; mean of top 4 0.689 / 0.00. A hubness
correction (CSLS: subtract each chunk's mean cosine to its 10 or 50 nearest of 796 embedded messages) lowered recall
(lambda 0.5: 0.311 to 0.359, net -9 to -1) and did not help abstention. The real composer on the same questions
(51 flash calls) cites a BA page for 7 of 8 uncovered questions, but its own `nothing_found` flag fires on 3 of 8 and
0 of 43 answerable ones, so D58 uses that flag (1/8 -> 3/8 uncovered questions get an honest code line).

### Bake-off of other retrieval methods (D58)

23 methods, offline, same 51 queries and final pick; decision rule as above (>= 6 net wins on recall@4, hit@4 not lower).

| Method | recall@4 | hit@4 | MRR | net wins | 95% CI of the recall@4 gain | cost to adopt |
|---|---|---|---|---|---|---|
| shipped | 0.349 | 0.953 | 0.798 | | | |
| + local MiniLM cross-encoder (blend) | 0.380 | 0.977 | 0.816 | +9 | -0.000 to +0.059 | torch (~1 GB image, estimate), +1.6 s per turn on CPU |
| + local bge-reranker-base (blend) | 0.406 | 1.000 | 0.828 | +8 | +0.004 to +0.120 | +10.8 s per turn on CPU |
| + local bge-small embeddings (blend) | 0.383 | 0.953 | 0.793 | +6 | -0.019 to +0.097 | second model, +12 ms |
| Rocchio expansion from top 3 (b=0.6) | 0.367 | 0.953 | 0.833 | +6 | -0.009 to +0.042 | none; recall@20 0.767 -> 0.712 |
| dense + BM25 weighted RRF (w=0.5) | 0.391 | 0.977 | 0.826 | +3 | | none |
| MMR, page-level scoring, neighbour boost, reranker or BM25 alone | worse or equal | | | | | |

**Verdict: keep the shipped search.** The only gain clearly above noise costs about 11 s per turn on a CPU; the
practical MiniLM blend has an interval that touches zero, gains mostly on page-seeded queries (the least chat-like),
and would add torch to the image. No method separates uncovered questions better (bge-reranker AUC 0.788, leave-one-out
F1 0.00). Not run (need Gemini): HyDE (~51 flash-lite + 51 embedding calls), an LLM reranker of the top 20 (+1 call per
turn). Next step: a hosted or GPU reranker.

