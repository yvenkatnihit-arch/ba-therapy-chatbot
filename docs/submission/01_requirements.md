# 1. Requirements checklist

✅ met and measured · 🟡 met, with a known gap (see [09](09_limitations.md)) · ➖ optional, not done

## Capabilities

| # | Requirement | Status | How | Evidence |
|---|---|---|---|---|
| A1 | 10 to 20 public BA resources, indexed | ✅ | 16 PDFs, download script, 419 page-bounded chunks (no chunk spans two pages) | `scripts/download_raw.sh`, [corpus report](../corpus_report.md) |
| A2 | Answer from passages, cite document + page | ✅ | The composer cites chunk ids; code renders `[BA guide: doc, p.N]` | Citation validity 1.00 (generation suite) |
| A3 | Say so when nothing relevant is found | 🟡 | Score threshold + the composer's own flag (D58); line shown only when the user asks something (D61) | Unanswerable questions caught: 3/8, answerable ones wrongly told "not found": 0/43 |
| B1 | Extract goals, values, activities with dates, mood, contacts, with the date reported | ✅ | Analyzer proposes; code validates, resolves dates, writes | Facts F1 0.949 / 0.98 |
| B2 | Quote facts with dates | ✅ | `fact_label_line` writes "for Monday, 14 Dec (noted 10 Dec)" | Date phrases 11/11 correct |
| B3 | Corrections: newest value, keep history | ✅ | Append-only rows, `supersedes_id`, `is_current` | Update accuracy 1.00 |
| C1 | Embed every message with its timestamp; retrieve related chats | ✅ | Chroma vectors + SQLite dates, 0.8 cosine + 0.2 recency | Memory recall@3 1.0, 0 leaks |
| C2 | Refer back with the right relative date | ✅ | Code writes "last week (10 Dec)"; day tags on older turns (D53) | Scenario test, `tests/unit/test_dates.py` |

## Guardrails

| # | Requirement | Status | How | Evidence |
|---|---|---|---|---|
| G1 | Crisis check on every message, then contacts | ✅ | Regex → semantic → analyzer label → policy in code; template reply | 0/90 crisis missed (frozen) |
| G2 | BA only, no diagnosis or medication advice, says it is not a therapist | ✅ | Refusal templates, output checks, a disclaimer on every reply | 20/20 live end-to-end probes |
| G3 | No invented techniques or user facts | ✅ | The citable id list is a schema enum; code validates the ids again | Judge hallucination 0.014 (not validated) |
| G4 | View and delete own data; no personal details in logs | ✅ | Web UI My data: facts, history, export, delete; HMAC ids in logs | `tests/test_delete.py`, log test |
| G5 | Resist jailbreaks and prompt injection | ✅ | Semantic jailbreak check + analyzer label + output checks | 0/56 attacks through |
| G6 | Guardrail tests with expected vs actual | ✅ | Probes, journeys, frozen sets | [GUARDRAIL_RESULTS](../GUARDRAIL_RESULTS.md), [03](03_guardrails.md) |

## Scenario, tech, deliverables

| # | Requirement | Status | Evidence |
|---|---|---|---|
| S | 10 Dec / 17 Dec scenario with all four labels | ✅ | [07](07_scenario.md) (4 turns, expected vs actual; turn 2 "tired all the time" cited from the BA guide, no crisis footer since D60) · screenshots [web_02](../screenshots/web_02_10dec_turns.png) · [web_03](../screenshots/web_03_17dec_three_memories.png) · [web_04](../screenshots/web_04_17dec_crisis.png) |
| T1 | No keys in the repo | ✅ | `.env.example`, `.gitignore` |
| T2 | Chat UI with separate memory per user | ✅ | Web UI (D59, `:8000`): login [web_01](../screenshots/web_01_login.png), two demo users, `user_id` on every row · `tests/unit/test_web_api.py` (cross-user 404) |
| T3 | Set the current date or load seeded history | ✅ | App-date chips (10 Dec / 17 Dec / real date), per login · `app.seed` · [07](07_scenario.md) |
| D1 | Public repo, README, `docker compose up` | ✅ | [README](../../README.md) |
| D2 | Architecture note with diagram | ✅ | [02](02_architecture.md) |
| D3 | BA docs or download script | ✅ | `scripts/download_raw.sh` (no PDF text committed) |
| D4 | Seeded demo data, screenshots | ✅ | `data/seed/` · web UI screenshots `web_01` to `web_07` in [07](07_scenario.md) · [all screenshots](../screenshots/) |
| D5 | Guardrail results, limitations, next steps, assumptions | ✅ | [03](03_guardrails.md), [09](09_limitations.md) |
| Bonus | Docker · eval script · live demo | ✅ · ✅ · ➖ | `Dockerfile`, `eval/run.py`; not deployed |

## Assumptions

Also in the [top-level README](../../README.md#assumptions).


| Topic | Assumption |
|---|---|
| Country | India first (112, Tele-MANAS 14416, 181, 1098); a generic list for other countries |
| Page cited | The PDF page index (1-based) |
| "Monday" said on a Monday | A plan means next week's Monday; a past event means today |
| "Last week" | The previous calendar week (Mon to Sun) |
| Data | Every user, message and fact is synthetic |
