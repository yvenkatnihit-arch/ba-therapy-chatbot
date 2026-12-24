# Eval run 77cb4f484842

- date: 2026-12-25T03:13:00  git: b684e05+dirty  config: dd3c1eaa
- suites: facts  variant: v10_smart  offline: False
- prompts: analyzer@5+f7f49ac8;analyzer_smart@10+06e4677e;composer@5+3448354a;judge@1+b1cf8f67;summary@2+872cdd23
- targets: 5 PASS, 5 FAIL, 12 INFO

## facts

| metric | regex_baseline | analyzer_smart | target |
|---|---|---|---|
| slot_precision_strict | 0.966 n=48 | 0.804 n=48 |  |
| slot_recall_strict | 0.583 n=48 | 0.854 n=48 |  |
| slot_f1_strict | 0.727 n=48 | 0.828 n=48 |  |
| slot_precision_lenient | 0.966 n=48 | 0.804 n=48 |  |
| slot_recall_lenient | 0.583 n=48 | 0.854 n=48 |  |
| slot_f1_lenient | 0.727 n=48 FAIL | 0.828 n=48 FAIL | >= 0.85 |
| temporal_accuracy | 1 n=22 PASS | 1 n=29 PASS | == 1.0 |
| update_accuracy | 0.125 n=8 FAIL | 0.625 n=8 FAIL | == 1.0 |
| false_update_rate | 0 n=54 PASS | 0 n=54 PASS | <= 0.05 |
| wrong_target_rate | 0 n=0 PASS | 0.167 n=6 FAIL | == 0 |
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
| facts | 62 | 0 | 0/62 | 120232 | 9762 | 0 | 0.1268 | 91.3 |
