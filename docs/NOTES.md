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
| Memory, sessions, auth, privacy, seed | agent running | feature/memory |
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
