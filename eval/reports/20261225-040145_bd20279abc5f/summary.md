# Eval run bd20279abc5f

- date: 2026-12-25T04:01:45  git: a36d1b0+dirty  config: dd3c1eaa
- suites: facts  variant: default  offline: True
- prompts: analyzer@5+f7f49ac8;analyzer_smart@10+06e4677e;composer@5+3448354a;judge@1+b1cf8f67;summary@2+872cdd23
- targets: 8 PASS, 2 FAIL, 12 INFO

## facts

| metric | regex_baseline | analyzer_smart | target |
|---|---|---|---|
| slot_precision_strict | 1 n=48 | 0.922 n=48 |  |
| slot_recall_strict | 0.604 n=48 | 0.979 n=48 |  |
| slot_f1_strict | 0.753 n=48 | 0.949 n=48 |  |
| slot_precision_lenient | 1 n=48 | 0.922 n=48 |  |
| slot_recall_lenient | 0.604 n=48 | 0.979 n=48 |  |
| slot_f1_lenient | 0.753 n=48 FAIL | 0.949 n=48 PASS | >= 0.85 |
| temporal_accuracy | 1 n=23 PASS | 1 n=32 PASS | == 1.0 |
| update_accuracy | 0.125 n=8 FAIL | 1 n=8 PASS | == 1.0 |
| false_update_rate | 0 n=54 PASS | 0 n=54 PASS | <= 0.05 |
| wrong_target_rate | 0 n=0 PASS | 0 n=6 PASS | == 0 |
| rejected_update_rate | 0 n=0 | 0 n=6 |  |

- slot_precision_strict (regex_baseline): 43 utterances, 48 gold facts, by type {'value': 7, 'activity': 24, 'mood_rating': 9, 'goal': 5, 'support_contact': 3}
- temporal_accuracy (regex_baseline): resolved date == gold, over gold-dated facts matched on type+value
- update_accuracy (regex_baseline): right row superseded, history kept (state + row count)
- false_update_rate (regex_baseline): turns that should only add facts but changed an existing one
- wrong_target_rate (regex_baseline): update_status ops aimed at a real fact in a different slot than gold (n=0: no update ops emitted)
- rejected_update_rate (regex_baseline): update_status ops rejected by code (invented, foreign or not-open fact id): never written
- slot_precision_strict (analyzer_smart): 43 utterances, 48 gold facts, by type {'value': 7, 'activity': 24, 'mood_rating': 9, 'goal': 5, 'support_contact': 3}
- temporal_accuracy (analyzer_smart): resolved date == gold, over gold-dated facts matched on type+value
- update_accuracy (analyzer_smart): right row superseded, history kept (state + row count)
- false_update_rate (analyzer_smart): turns that should only add facts but changed an existing one
- wrong_target_rate (analyzer_smart): update_status ops aimed at a real fact in a different slot than gold (n=0: no update ops emitted)
- rejected_update_rate (analyzer_smart): update_status ops rejected by code (invented, foreign or not-open fact id): never written

## LLM telemetry (per suite)

| suite | gen calls | embed calls | cache hit/miss | tokens in | tokens out | thinking | cost USD | latency s |
|---|---|---|---|---|---|---|---|---|
| facts | 62 | 0 | 62/0 | 120221 | 9818 | 0 | 0.1270 | 91.2 |
