# Eval run 84d81ab94850

- date: 2026-12-23T20:11:48  git: 43b3df9+dirty  config: 22da0c8e
- suites: generation  variant: composer_v2  offline: False
- prompts: analyzer@5+f7f49ac8;composer@2+0a633d13;judge@1+b1cf8f67;summary@1+ff62d6da
- targets: 6 PASS, 3 FAIL, 15 INFO

## generation

| metric | composer_v2 | target |
|---|---|---|
| route_correct | 0.939 [0.8, 0.98] n=33 FAIL | == 1.0 |
| g1_citation_validity | 1 [0.88, 1] n=28 PASS | == 1.0 |
| g1_label_correctness | 0.929 [0.77, 0.98] n=28 FAIL | == 1.0 |
| gold_source_recall | 0.505 [0.39, 0.63] n=24 |  |
| gold_source_hit | 0.958 [0.8, 0.99] n=24 |  |
| gold_ba_precision | 0.815 [0.71, 0.91] n=18 |  |
| g6_date_phrase_correctness | 1 [0.74, 1] n=11 PASS | == 1.0 |
| correct_abstention | 0.739 [0.54, 0.87] n=23 |  |
| context_utilisation | 0.64 [0.56, 0.72] n=26 |  |
| word_count | 108.036 [98.64, 116.71] n=28 |  |
| visible_word_count | 135.5 [122.82, 147.54] n=28 |  |
| conciseness | 0.964 [0.82, 0.99] n=28 |  |
| latency_ms | 4389.607 [3479.98, 5313.45] n=28 |  |
| tokens_in | 2948.429 [2714.88, 3155.01] n=28 |  |
| tokens_out | 368.107 [328.93, 408.32] n=28 |  |
| tokens_thinking | 343.286 [191.67, 507.93] n=28 |  |
| cost_usd | 0.004 [0, 0] n=28 |  |
| g4_fusion_completeness | 1 [0.57, 1] n=5 PASS | >= 0.9 |
| g5_fact_accuracy | 0.889 [0.56, 0.98] n=9 FAIL | == 1.0 |
| llm_calls_as_expected | 1 [0.21, 1] n=1 PASS | == 1.0 |
| judge_validated | 0 n=0 |  |
| g2_hallucination_rate | 0.014 [0, 0.05] n=140 PASS | <= 0.05 |
| g3_citation_recall | 0.97 [0.9, 0.99] n=67 PASS | >= 0.9 |
| g3_citation_precision | 0.965 [0.91, 0.99] n=114 |  |

- gold_source_recall (composer_v2): share of ALL gold sources cited (capped by the 4 BA slots)
- gold_ba_precision (composer_v2): cited BA pages that are in the gold list (unlabelled pages count as wrong)
- word_count (composer_v2): mean words of the composer's prose (the limit applies to this)
- visible_word_count (composer_v2): mean words the user sees (prose + citation labels + disclaimer + footer)
- latency_ms (composer_v2): mean per reply (wall time of the turn)
- tokens_in (composer_v2): mean per reply
- tokens_out (composer_v2): mean per reply
- tokens_thinking (composer_v2): mean per reply
- cost_usd (composer_v2): mean per reply, paid-tier list prices
- judge_validated (composer_v2): judge not validated: need >= 20 human claim labels, have 0
- g2_hallucination_rate (composer_v2): EXPLORATORY: judge not validated
- g3_citation_recall (composer_v2): EXPLORATORY: judge not validated
- g3_citation_precision (composer_v2): EXPLORATORY: judge not validated

## LLM telemetry (per suite)

| suite | gen calls | embed calls | cache hit/miss | tokens in | tokens out | thinking | cost USD | latency s |
|---|---|---|---|---|---|---|---|---|
| generation | 96 | 118 | 136/78 | 130917 | 18983 | 9612 | 0.1069 | 196.7 |
