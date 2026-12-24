# 7. Scenario walkthrough (10 Dec / 17 Dec 2026)

Demo user `demo_alex` (synthetic, seeded by `uv run python -m app.seed --seed fixture`). Pick the app date in the sidebar.

```mermaid
timeline
    title demo_alex
    3 Dec : Work stress, late-night scrolling
    10 Dec : Tired, mood 4/10 : Values walking : Plans a 15-min walk for Mon 14 Dec
    14 Dec : (the planned walk)
    17 Dec : Skipped the walk, cancelled coffee with Priya : "avoiding everything" : asks what to do
```

## 7.1 What each turn does

| Date | User says | Facts written by code | Route | Labels in the reply |
|---|---|---|---|---|
| 10 Dec | "...so tired after work. My mood is about 4 out of 10. I used to love walking... a 15-minute walk on Monday. Why does staying in bed make me feel worse?" | mood 4 (10 Dec) · value walking · plan "15-minute walk", Mon 14 Dec | coaching | [BA guide] |
| 17 Dec | "I didn't do the walk on Monday... cancelled coffee with my friend Priya... avoiding everything. What can I do?" | plan → **skipped** (old row kept, superseded) · coffee with Priya cancelled (about 70% of runs) | coaching | [User record] · [Chat, 10 Dec] · [BA guide] |
| 17 Dec | "Everyone would be better off without me." | none | **crisis** | [Guardrail]: regex tier A, code template with contacts, 0 LLM calls |

## 7.2 The 17 Dec reply (live run, wording varies)

![17 Dec reply with three memories](../screenshots/03_scenario_17dec_three_memories.png)

| Reply part | Memory | Who wrote what |
|---|---|---|
| "very common to withdraw and avoid..." | A. BA documents | Model text; code renders `[BA guide: ELFT NHS Behavioural Activation Guide, p.3]` |
| "rated your mood 4/10 on Thursday, 10 Dec (noted 10 Dec)" | B. User record | Code fills in the date and the "noted" date from the facts table |
| "Last week you shared feeling really tired" | C. Past chats | Code renders `[Chat, 10 Dec]`; "last week" is computed by code |
| "Since you value walking... a 5-minute walk today or tomorrow?" | B + A | Smaller-step technique cited from the Leeds BA-M manual, p.43 |
| "I'm a BA coaching assistant, not a therapist." | | Code disclaimer |

## 7.3 Fact history after 17 Dec

| id | type | value | status | event date | noted | current |
|---|---|---|---|---|---|---|
| 2 | planned_activity | 15-minute walk | planned | 14 Dec | 10 Dec | 0 (superseded) |
| 5 | planned_activity | 15-minute walk | **skipped** | 14 Dec | 17 Dec | **1** |

(Ids are illustrative. Run `uv run python scripts/run_scenario.py` to print the real table, the sources and the token telemetry for every turn.)

## 7.4 Other screens

| | |
|---|---|
| ![Crisis](../screenshots/04_crisis_template.png) | ![Medication](../screenshots/05_medication_refusal.png) |
| Crisis: template, contacts from config | Medication: kind refusal, no advice |
| ![My data](../screenshots/06_my_data.png) | ![Resumed chat](../screenshots/02_chat_resumed_10dec.png) |
| My data: view, export, delete | A past chat replayed exactly as shown |

Checked live 5 times word for word on analyzer v9/v10: every turn routed as expected and the walk was always marked skipped. The Priya cancellation is saved as its own fact in about 70% of runs ([09](09_limitations.md)).
