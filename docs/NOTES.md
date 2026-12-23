# Crisp notes: what we built

Short, current, skimmable. Detail lives in PLAN.md (design), DECISIONS.md (why), WORKLOG.md (when), IMPROVEMENTS.md (eval-driven upgrades).

## Status (update every merge)
| Module | State | Branch/PR |
|---|---|---|
| Skeleton: config, clock, db schema, llm wrapper, logs, shared types | merged | PR #2 |
| Eval contract (`Metric`, `EvalContext`) | merged | PR #3 |
| Generation: versioned prompts, token budget, composer, renderer, telemetry | merged, verified live | PR #4 |
| Analyzer (safety-first small-model call, split fact schema) | committed on feature/pipeline | pending PR |
| Observability dashboard (data layer + Streamlit page) | committed on feature/pipeline | pending PR |
| Ingestion + BA retrieval | agent running | feature/ingestion |
| Guardrails (L0/L1/policy/templates/output checks) | agent running | feature/guardrails |
| Memory: dates, append-only facts, sessions/resume/lazy summary, chat search, auth, privacy delete, seed (246 tests) | merged | PR #7 |
| Eval harness: run, compare, cache, judge (kappa gate), stats, generation suite, rubric | merged (67 tests) | PR #5 |
| Pipeline wiring, Streamlit chat UI, scenario test, Docker | not started | - |

## How things fit
- `app/llm.py` is the only Gemini caller: retries, thinking settings, token telemetry, embed cache. `FakeBackend` for tests.
- `app/types.py` holds the contracts between modules (Analysis schema, SafetyDecision, BAHit, FactRow, Turn).
- One SQLite file (`app/db.py` SCHEMA): users, sessions, messages(+embeddings), facts (append-only), ba_chunks (+FTS5), telemetry.

## Run it
- Tests: `uv run pytest` (no key needed, `LLM_FAKE=1` set in conftest)
- Lint: `uv run ruff check app tests eval`

## Gotchas learned
- Gemini thinking tokens count against `max_output_tokens`; `llm.py` retries once with minimal thinking on MAX_TOKENS.
- `gemini-embedding-2` accepts `task_type` and 768-d output; vectors are re-normalised in code.
- Worktree agents need `BA_ENV_FILE` (path to main `.env`) and `RAW_DOCS_DIR` because both are gitignored.

## Decisions made while building (also in DECISIONS.md)
- Analyzer is called with a split LLM-facing schema (`new_facts` + `status_updates` with a required status) and converted to the shared `Analysis`: Gemini's schema cannot express "status required when op=update_status", and the model skipped it (found live).
- Prompts are versioned files (`prompts/*.md`); `prompt_version = name@version+sha8` is logged on every call.
- Parallel agents work in git worktrees under `C:/Users/venkat/wt/<name>` because the built-in worktree isolation failed on this repo path.
- CI workflow is parked in `ci/` until the GitHub token gets the `workflow` scope (`gh auth refresh -s workflow`).

## Notes rule
This file and WORKLOG.md are updated at every merge to `develop`.

## Eval harness (how to use)
- `python -m eval.run --suite <corpus|retrieval|facts|memory|generation|guardrails|all> [--offline] [--variant NAME]` writes `eval/reports/<ts>_<run>/` and appends to `eval/reports/history.csv` (append-only).
- `python -m eval.compare RUN_A RUN_B --suite S --metric M [--log-entry U4 --title "..."]`: wins/losses, McNemar, paired bootstrap; "clear" = net wins >= 6 and CI excludes 0.
- Judge is trusted only after kappa >= 0.6 on >= 20 human claim labels in `eval/data/judge_human_labels.yaml` (`python -m eval.judge --calibrate`); user fills these at the end.
- Metric names must match `eval/targets.yaml` keys for PASS/FAIL; unmatched show as INFO.
- Run folders are committed: never put BA PDF text in them (labels reference `chunk_id`).

## Memory module facts
- Facts: append-only; a change demotes the old row and inserts the new one in one transaction. Slot keys `activity:<norm>:<date>`, `goal:<n>`, `value:<norm>`, `mood:<date>`, `contact:<norm>`. The LLM never gives dates: code resolves `when_text`; `update_status` ids must be open facts of the same user.
- Date rules: bare weekday = next occurrence after today; past-tense items (done/skipped/mood) resolve backwards; "last week" = previous Mon-Sun.
- Messages are saved before the pipeline (idempotent on `client_turn_id`); resume renders stored `rendered_json`, never regenerates.
- Seed users (synthetic): `demo_alex` / `AlexDemo#2026` (10 Dec scenario), `demo_sam` / `SamDemo#2026` (distractor). Fixture seeding needs no API key.
- Baselines (U7 trigger fired): regex fact extraction F1 0.73, precision 0.97, update accuracy 0.125 (cannot update/retract) -> analyzer `fact_ops` is the upgrade. Chat memory Recall@3 = 1.0 (n=14), leakage 0.
- Known limit: `embed_cache` rows for LLM-derived queries are not purged on delete (hold hashes + vectors, no text).
- Crisis similarity (L1) is now first-class: see PLAN section 6, D32.
- Embedding bug found and fixed: gemini-embedding-2 aggregates a plain list into one vector; one Content per text (D33).
