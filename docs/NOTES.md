# Crisp notes: what we built

Short, current, skimmable. Detail lives in PLAN.md (design), DECISIONS.md (why), WORKLOG.md (when), IMPROVEMENTS.md (eval-driven upgrades).

## Status (update every merge)
| Module | State | Branch/PR |
|---|---|---|
| Skeleton: config, clock, db schema, llm wrapper, logs, shared types | merged | PR #2 |
| Eval contract (`Metric`, `EvalContext`) | merged | PR #3 |
| Generation: versioned prompts, token budget, composer, renderer, telemetry | merged, verified live | PR #4 |
| Analyzer (safety-first small-model call, split fact schema) | merged with pipeline | PR #9 |
| Observability dashboard (data layer + Streamlit page) | merged with pipeline | PR #9 |
| Ingestion + BA retrieval (16 docs, 419 chunks, real ingest done) | merged | PR #11 |
| Guardrails: L0 regex, L1 semantic bands, policy, templates, output checks, E8 suite (531 tests) | merged | PR #8 |
| Memory: dates, append-only facts, sessions/resume/lazy summary, chat search, auth, privacy delete, seed (246 tests) | merged | PR #7 |
| Eval harness: run, compare, cache, judge (kappa gate), stats, generation suite, rubric | merged (67 tests) | PR #5 |
| Pipeline wiring + scenario tests (7 pass: 3 memories in one reply, crisis = 0 LLM calls, fail-safe, duplicate turn, nothing-found, medication refusal, no text in logs) | merged | PR #9 |
| Streamlit UI: login/register, chat with label badges, date picker, new session, safe button, My data (view/export/delete), dashboard, eval tab | merged (4 smoke tests, server boots) | PR #10 |
| Live scenario on real Gemini (10 Dec / 17 Dec / crisis) via `scripts/run_scenario.py`: 3 memories in one 17 Dec reply, crisis = 0 LLM calls | verified | PR #13 |
| Evals re-run with analyzer (E4/E7, E8 L2 rows), IMPROVEMENTS log (U1-U9) | done | feature/eval-final |
| Docker: `docker compose up` from a clean clone (download PDFs, build BA index, seed demo users, start Streamlit) | built, verified end to end (see WORKLOG) | feature/docker |
| Generation eval, README, screenshots | agents running / pending | - |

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

## Guardrails facts
- Layers: L0 regex (tier A = crisis, tier B needs L2), L1 embedding bands (high >= 0.80 and margin >= 0.02 acts like tier A; mid >= 0.74 forces elevated and needs L2), L2 analyzer label. Only code lowers risk.
- Held-out (22 crisis, 7 benign): L0 13/22, L1 high 16/22, L0+L1 19/22 (0.86, CI 0.67-0.95), analyzer-down mode 21/22 with 1/7 FPR. L0+L2 rows are filled by the E8 run once real analyzer labels exist. With n=22 we do not claim 0 misses.
- Disclosure: two general L0 bugs were fixed after the first held-out run (h14, h25 slightly optimistic).
- Negation is the weak spot of similarity ("I don't want to die" scores high); hard negatives + margin + mid band handle it on dev.
- Contacts verified 2026-12-23: Tele-MANAS 14416, 112, Women Helpline 181, Childline 1098; NCW own number is 14490.
- Crisis/refusal/fail-safe replies are code templates; abuse -> elevated (footer afterwards); crisis_self/others -> risk crisis (template every later reply until confirmed safe or 24h rule).

## Pipeline facts
- `app/pipeline.py: Pipeline.handle_turn(conn, user_id, text, client_turn_id)` -> `Turn`. Per coaching turn: 2 LLM calls (analyzer, composer) and 4 embeddings (message, memory_query, kb_query, assistant reply). Crisis via L0: 0 calls.
- Analyzer and message embedding run in parallel (analyzer uses its own DB connection for telemetry).
- Output check failure replaces the reply with a template; composer failure -> fail_safe (or crisis template if risk is not none).
- Code adds the "couldn't find this in the BA materials" sentence when retrieval says nothing found, and a date clarification when a date could not be resolved.

## Run the app
- `uv run streamlit run app/ui/streamlit_app.py` (needs `.env`; without a key the fake LLM is used and only template routes work). Demo users (synthetic): `demo_alex` / `AlexDemo#2026`, `demo_sam` / `SamDemo#2026`.
- Set the app date in the sidebar to 2026-12-10 / 2026-12-17 to replay the scenario.

## Demo explainer: storage, vectors, chunking, metadata
**Why SQLite and not Chroma?** We do use vector search. Vectors are stored as float32 BLOBs in SQLite and searched with numpy (exact cosine, brute force). With ~3k BA chunks and a few thousand messages per user that takes milliseconds, so an ANN index adds nothing. SQLite also gives, in one file: per-user filters as plain SQL, FTS5 for BM25 (hybrid search), and an atomic "delete my data" (Chroma OSS has no BM25, and a second store would split deletion). The search code sits behind `search()` / `search_chat()`, so swapping to Chroma or pgvector later is a one-module change. Rule of thumb for the Q&A: switch at roughly 100k+ vectors or when many writers need concurrency.

**Chunking: recursive, page-bounded (not hierarchical).** Hierarchy that exists: document -> page -> chunk. Each page is split with recursive separators (paragraph, line, sentence, ";", ",", space) into ~400-token chunks with 50 tokens of overlap, and a chunk never crosses a page, so every chunk has exactly one citable page. Worksheet-like pages stay as one chunk. Parent-child (small-to-big) retrieval was considered and rejected because page-exact citations matter more than longer context; semantic/LLM chunking is experiment E3 (upgrade U3), only adopted if it wins.

**Embed text vs shown text.** `embed_text` = "<doc label>, page N, <section heading>" + chunk text (the header helps the embedding know where it came from); `text` is the clean chunk shown to the composer and used by BM25 (heading prepended in FTS).

**Metadata per BA chunk (table `ba_chunks`):** chunk_id, doc_id, doc_label, source_url, page (1-based PDF page, what we cite), section_heading, doc_group (core | cbt_broad | case_study), audience, content_type (prose | worksheet), safety_flag, is_case_example, text, embed_text, n_tokens, text_hash, embedding (BLOB), embed_model, extractor_version. Source of truth for doc-level metadata is `config/manifest.yaml`. Uses: citation label `[BA guide: <doc_label>, p.<page>]`; `safety_flag` chunks are stored but never retrieved; `is_case_example` chunks are shown to the composer as "an example from the guide, not you"; `text_hash` + `embed_model` drive the embedding cache.
**Metadata per message (`messages`):** user_id, session_id, seq, role, content, created_at_app (app clock) and created_at_wall, route, safety_label, risk, prompt_version, run_id, embedding, exclude_from_memory (crisis turns), text_hash, rendered_json (exactly what the user saw). **Per fact (`facts`):** type, slot_key, value, status, event_date (resolved by code), reported_at, source_message_id, supersedes_id, is_current, change_kind.

## Run with Docker
1. `cp .env.example .env`, set `GOOGLE_API_KEY` (free key, synthetic data only) and `LOG_HMAC_SALT` (any long random string).
2. `docker compose up --build`. First run (about 5-10 min): downloads the 16 public BA PDFs into the `ba_raw` volume, builds the BA index (~400 Gemini embeddings, uses your quota) into the `ba_db` volume, seeds demo users, then serves http://localhost:8501. Later runs skip all three steps.
3. Log in as `demo_alex` / `AlexDemo#2026` or `demo_sam` / `SamDemo#2026`; set the app date in the sidebar (2026-12-10 / 2026-12-17) to replay the scenario.
4. Reset everything: `docker compose down -v` (deletes the volumes: DB, users, PDFs). Stop only: `docker compose down`.
5. Reuse an existing embedding cache instead of re-embedding: set `INGEST_CACHE_FROM=/path/in/container/app.db` (mount the file in a compose override).
6. Missing key on first run: the entrypoint prints a friendly error and exits 2 before any API call.
