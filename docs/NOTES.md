# Crisp notes: what we built

Short, current, skimmable. Detail lives in PLAN.md (design), DECISIONS.md (why), WORKLOG.md (when), IMPROVEMENTS.md (eval-driven upgrades).

## Status (update every merge)
| Module | State | Branch/PR |
|---|---|---|
| Skeleton: config, clock, db schema, llm wrapper, logs, shared types, CI | done | feature/skeleton |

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
