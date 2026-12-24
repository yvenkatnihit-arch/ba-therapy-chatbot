# Eval run 711116b2cbaf

- date: 2026-12-25T04:01:47  git: a36d1b0+dirty  config: dd3c1eaa
- suites: retrieval  variant: dense+anad  offline: True
- prompts: analyzer@5+f7f49ac8;analyzer_smart@10+06e4677e;composer@5+3448354a;judge@1+b1cf8f67;summary@2+872cdd23
- targets: 2 PASS, 1 FAIL, 22 INFO

## retrieval

| metric | dense+anad | target |
|---|---|---|
| recall@4 | 0.349 [0.29, 0.41] n=43 |  |
| recall@4_page_seeded | 0.405 [0.31, 0.51] n=20 |  |
| recall@4_conversational | 0.307 [0.24, 0.38] n=15 |  |
| recall@4_scenario | 0.29 [0.18, 0.4] n=8 |  |
| hit@4 | 0.953 [0.88, 1] n=43 PASS | >= 0.85 |
| hit@4_page_seeded | 0.95 [0.85, 1] n=20 |  |
| hit@4_conversational | 1 [1, 1] n=15 |  |
| hit@4_scenario | 0.875 [0.62, 1] n=8 |  |
| mrr | 0.798 [0.71, 0.88] n=43 |  |
| mrr_page_seeded | 0.875 [0.75, 0.97] n=20 |  |
| mrr_conversational | 0.756 [0.62, 0.89] n=15 |  |
| mrr_scenario | 0.688 [0.44, 0.94] n=8 |  |
| precision@4 | 0.564 [0.48, 0.65] n=43 |  |
| precision@4_page_seeded | 0.613 [0.49, 0.74] n=20 |  |
| precision@4_conversational | 0.483 [0.37, 0.62] n=15 |  |
| precision@4_scenario | 0.594 [0.34, 0.81] n=8 |  |
| recall@20 | 0.767 [0.7, 0.83] n=43 |  |
| recall@20_page_seeded | 0.89 [0.83, 0.94] n=20 |  |
| recall@20_conversational | 0.596 [0.49, 0.7] n=15 |  |
| recall@20_scenario | 0.78 [0.65, 0.9] n=8 |  |
| abstention_f1 | 0.333 n=51 FAIL | >= 0.8 |
| abstention_precision | 0.5 n=51 |  |
| abstention_recall | 0.25 n=8 |  |
| false_abstain_rate | 0.047 n=43 PASS | <= 0.05 |
| flagged_chunks_returned | 0 n=51 |  |

- abstention_f1 (dense+anad): threshold=settings.ba_min_score; 8 unanswerable queries

## LLM telemetry (per suite)

| suite | gen calls | embed calls | cache hit/miss | tokens in | tokens out | thinking | cost USD | latency s |
|---|---|---|---|---|---|---|---|---|
| retrieval | 51 | 0 | 51/0 | 98742 | 5271 | 0 | 0.0938 | 62.1 |
