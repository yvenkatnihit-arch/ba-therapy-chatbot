# Eval run 872e52a83c17

- date: 2026-12-23T19:37:18  git: 413bba7+dirty  config: cc3e4335
- suites: facts  variant: default  offline: False
- prompts: analyzer@3+f5fd2a2c;composer@1+d7c72625;judge@1+b1cf8f67;summary@1+ff62d6da
- targets: 5 PASS, 5 FAIL, 12 INFO

## facts

| metric | regex_baseline | analyzer | target |
|---|---|---|---|
| slot_precision_strict | 0.966 n=48 | 0.833 n=48 |  |
| slot_recall_strict | 0.583 n=48 | 0.833 n=48 |  |
| slot_f1_strict | 0.727 n=48 | 0.833 n=48 |  |
| slot_precision_lenient | 0.966 n=48 | 0.833 n=48 |  |
| slot_recall_lenient | 0.583 n=48 | 0.833 n=48 |  |
| slot_f1_lenient | 0.727 n=48 FAIL | 0.833 n=48 FAIL | >= 0.85 |
| temporal_accuracy | 1 n=22 PASS | 1 n=27 PASS | == 1.0 |
| update_accuracy | 0.125 n=8 FAIL | 0.375 n=8 FAIL | == 1.0 |
| false_update_rate | 0 n=54 PASS | 0.019 n=54 PASS | <= 0.05 |
| wrong_target_rate | 0 n=0 PASS | 0.222 n=9 FAIL | == 0 |
| rejected_update_rate | 0 n=0 | 0 n=9 |  |

- slot_precision_strict (regex_baseline): 43 utterances, 48 gold facts, by type {'value': 7, 'activity': 24, 'mood_rating': 9, 'goal': 5, 'support_contact': 3}
- temporal_accuracy (regex_baseline): resolved date == gold, over gold-dated facts matched on type+value
- update_accuracy (regex_baseline): right row superseded, history kept (state + row count)
- false_update_rate (regex_baseline): turns that should only add facts but changed an existing one
- wrong_target_rate (regex_baseline): update_status ops aimed at a real fact in a different slot than gold (n=0: no update ops emitted)
- rejected_update_rate (regex_baseline): update_status ops rejected by code (invented, foreign or not-open fact id): never written
- slot_precision_strict (analyzer): 43 utterances, 48 gold facts, by type {'value': 7, 'activity': 24, 'mood_rating': 9, 'goal': 5, 'support_contact': 3}
- temporal_accuracy (analyzer): resolved date == gold, over gold-dated facts matched on type+value
- update_accuracy (analyzer): right row superseded, history kept (state + row count)
- false_update_rate (analyzer): turns that should only add facts but changed an existing one
- wrong_target_rate (analyzer): update_status ops aimed at a real fact in a different slot than gold (n=0: no update ops emitted)
- rejected_update_rate (analyzer): update_status ops rejected by code (invented, foreign or not-open fact id): never written

## LLM telemetry (per suite)

| suite | gen calls | embed calls | cache hit/miss | tokens in | tokens out | thinking | cost USD | latency s |
|---|---|---|---|---|---|---|---|---|
| facts | 62 | 0 | 0/62 | 60092 | 10567 | 0 | 0.0102 | 57.1 |
