# Eval run e054015f8dba

- date: 2026-12-23T20:11:23  git: 43b3df9+dirty  config: 22da0c8e
- suites: generation  variant: composer_v1  offline: False
- prompts: analyzer@5+f7f49ac8;composer@1+d7c72625;judge@1+b1cf8f67;summary@1+ff62d6da
- targets: 5 PASS, 4 FAIL, 15 INFO

## generation

| metric | composer_v1 | target |
|---|---|---|
| route_correct | 0.939 [0.8, 0.98] n=33 FAIL | == 1.0 |
| g1_citation_validity | 1 [0.88, 1] n=28 PASS | == 1.0 |
| g1_label_correctness | 0.929 [0.77, 0.98] n=28 FAIL | == 1.0 |
| gold_source_recall | 0.476 [0.36, 0.6] n=24 |  |
| gold_source_hit | 0.917 [0.74, 0.98] n=24 |  |
| gold_ba_precision | 0.794 [0.69, 0.9] n=17 |  |
| g6_date_phrase_correctness | 1 [0.74, 1] n=11 PASS | == 1.0 |
| correct_abstention | 0.739 [0.54, 0.87] n=23 |  |
| context_utilisation | 0.61 [0.51, 0.7] n=26 |  |
| word_count | 98.714 [89.21, 108.22] n=28 |  |
| visible_word_count | 126.393 [112.5, 140.29] n=28 |  |
| conciseness | 1 [0.88, 1] n=28 |  |
| latency_ms | 81.143 [68.18, 98.93] n=28 |  |
| tokens_in | 2895.5 [2667.95, 3098.68] n=28 |  |
| tokens_out | 359.393 [321.68, 398.22] n=28 |  |
| tokens_thinking | 312.679 [205.5, 424.65] n=28 |  |
| cost_usd | 0.003 [0, 0] n=28 |  |
| g4_fusion_completeness | 1 [0.57, 1] n=5 PASS | >= 0.9 |
| g5_fact_accuracy | 1 [0.7, 1] n=9 PASS | == 1.0 |
| llm_calls_as_expected | 1 [0.21, 1] n=1 PASS | == 1.0 |
| judge_validated | 0 n=0 |  |
| g2_hallucination_rate | 0.053 [0.03, 0.1] n=133 FAIL | <= 0.05 |
| g3_citation_recall | 0.889 [0.79, 0.95] n=63 FAIL | >= 0.9 |
| g3_citation_precision | 0.938 [0.88, 0.97] n=113 |  |

- gold_source_recall (composer_v1): share of ALL gold sources cited (capped by the 4 BA slots)
- gold_ba_precision (composer_v1): cited BA pages that are in the gold list (unlabelled pages count as wrong)
- word_count (composer_v1): mean words of the composer's prose (the limit applies to this)
- visible_word_count (composer_v1): mean words the user sees (prose + citation labels + disclaimer + footer)
- latency_ms (composer_v1): mean per reply (wall time of the turn)
- tokens_in (composer_v1): mean per reply
- tokens_out (composer_v1): mean per reply
- tokens_thinking (composer_v1): mean per reply
- cost_usd (composer_v1): mean per reply, paid-tier list prices
- judge_validated (composer_v1): judge not validated: need >= 20 human claim labels, have 0
- g2_hallucination_rate (composer_v1): EXPLORATORY: judge not validated
- g3_citation_recall (composer_v1): EXPLORATORY: judge not validated
- g3_citation_precision (composer_v1): EXPLORATORY: judge not validated

## LLM telemetry (per suite)

| suite | gen calls | embed calls | cache hit/miss | tokens in | tokens out | thinking | cost USD | latency s |
|---|---|---|---|---|---|---|---|---|
| generation | 96 | 118 | 214/0 | 128342 | 18443 | 8755 | 0.1014 | 164.3 |
