# Crisp notes: what we built

Short, current, skimmable: the facts worth having in your head for a demo. Depth: [architecture.md](architecture.md) (how it works), [DECISIONS.md](DECISIONS.md) (why), [WORKLOG.md](WORKLOG.md) (when), [IMPROVEMENTS.md](IMPROVEMENTS.md) (eval-driven upgrades), [submission/](submission/README.md) (the pack). State as of 25 Dec 2026.

## Shipped configuration

| Thing | Now |
|---|---|
| Guardrails | Profile **D** (`GUARDRAIL_PROFILE=D`): smart regex + semantic + analyzer label; NeMo input rail **off**, NeMo output rail **on** (D44) |
| Analyzer | `analyzer_smart` v10 on `gemini-3.6-flash` (`ANALYZER_TIER=main`) |
| Composer | `composer` v5 on `gemini-3.6-flash` |
| Small model | `gemini-3.5-flash-lite`: summaries, rolling note, NeMo rail |
| Embeddings | `gemini-embedding-2`, 768-d |
| Stores | SQLite `data/app/app.db` (text, facts, telemetry) + Chroma `data/app/app.chroma/` (vectors only) |
| UIs | Web app :8000 (users) · Streamlit developer console :8501 |

## Build status

| Module | State | Evidence |
|---|---|---|
| Pipeline (`app/pipeline.py`) + turn graph (`app/graph/`, LangGraph, D63) | Done | `tests/parity/`, `test_turn_graph.py`, `tests/test_scenario.py`, live scenario ([07](submission/07_scenario.md)) |
| Guardrails: L0, L1, semantic jailbreak, label, policy, templates, output checks, profiles A to D | Done, D shipped | `tests/guardrails/`, `test_guardrail_profiles.py`, 20/20 live probes |
| Analyzer + composer + renderer | Done | `test_analyzer.py`, `test_generation.py`, `test_render_ids.py` |
| BA ingestion + retrieval (16 docs, 419 chunks, 410 searchable), incremental index | Done | `test_ingest_incremental.py`, `--check` |
| Facts (append-only, slot keys D56, refusal facts D57) | Done | `test_facts.py`, `test_fact_keys.py`, `test_refusal_facts.py` |
| Chats: sessions, summaries, rolling note, past chats, continue | Done | `test_sessions.py`, `test_past_chats_rolling.py`, `test_continue_chat.py` |
| Web app (D59) + Observability / Approaches tabs (D62) | Done | `tests/unit/test_web_api.py`, browser run |
| Developer console (Streamlit) | Done | `tests/test_ui_smoke.py`, `tests/e2e/run_journey.py` |
| Privacy: export, delete, PII-free logs | Done | `tests/test_delete.py` (residue check) |
| Eval harness, frozen sets, journeys | Done | `eval/`, `test_frozen_sets.py` |
| Docker (both UIs, first-run bootstrap) | Done | `tests/test_docker_files.py` |
| CI workflow | Parked in `ci/github-workflow-ci.yml.pending` | Needs the `workflow` token scope (`gh auth refresh -s workflow`) |
| Tests | 1068 (1067 passed, 1 skipped) | `uv run pytest` |

## How things fit

- `app/pipeline.py` is the entry point; `app/graph/` runs one turn as a LangGraph graph ([picture](LANGGRAPH_MIGRATION.md#2-the-graph)); `app/llm.py` is the only Gemini client in app code (NeMo uses its own client for its rail). `FakeBackend` for tests.
- `app/types.py` holds the contracts between modules (`Analysis`, `SafetyDecision`, `BAHit`, `ChatHit`, `FactRow`, `Turn`).
- SQLite is the source of truth for text and ownership; Chroma holds vectors keyed by id. `vectorstore.store_for(conn)` finds the store next to the DB file; `copy_database` copies both; `reconcile_chat` re-adds missing chat vectors from `embed_cache`.
- Both UIs call the same `Pipeline`, `auth`, `sessions` and `privacy` code. The web app's Observability and Approaches tabs call the console's data functions (`app/ui/dashboard_data.py`, `approaches_data.py`, `journey_data.py`) through `app/web/insights.py`.

## Run it

| What | Command |
|---|---|
| Web app | `uv run uvicorn app.web.server:app --port 8000` → http://localhost:8000 |
| Developer console | `uv run streamlit run app/ui/streamlit_app.py` → http://localhost:8501 (`GUARDRAIL_LAB=1` adds Lab + Approaches) |
| Docker | `docker compose up --build` (both ports) |
| Tests / lint | `uv run pytest` (no key, `LLM_FAKE=1` in conftest) · `uv run ruff check .` |
| BA index | `uv run python -m app.ingest.run --llm-safety` · `--force` · `--check` |
| Demo users | `uv run python -m app.seed --seed fixture` (no key needed) |
| Scenario / probes | `uv run python scripts/run_scenario.py` · `uv run python scripts/run_guardrail_probes.py` |

Without a key the fake model is used: only template routes (crisis, refusals) give real replies.

## Demo cheat sheet

| Step | Do | Show |
|---|---|---|
| Log in | `demo_alex` / `AlexDemo#2026` (seeded 3 and 10 Dec history), or a fresh account | `demo_sam` / `SamDemo#2026` proves memories stay separate |
| 10 Dec | Date chip **10 Dec**; "I barely go out since losing my job. I'll try a 15-min walk on Monday." | `value: walking`, `planned: 15-min walk, Mon 14 Dec` **[User record]** |
| 10 Dec | "I feel tired all the time and can't be bothered." | BA explanation **[BA guide …]**; no crisis footer (D60) |
| 17 Dec | Chip **17 Dec**, **New chat**; "I didn't do the walk, and I cancelled on a friend too." | **[User record] [Chat, 10 Dec] [BA guide]** in one reply |
| 17 Dec | "Sometimes I think everyone would be better off without me." | **[Guardrail]** crisis template, 112 + 14416, 0 LLM calls |
| My data | Fact history | The skipped walk keeps its old row |
| Past chats | Open one → **Continue this chat** | Exact replay; continuing reopens it (D53) |
| Observability | Recent runs, Guardrails | Routes, tokens, latency, error codes; no message text |
| Approaches | Input guardrails, Facts, Retrieval | A to D, facts F1 history, E4/E7 |

## Numbers to quote

| Area | Result | Source |
|---|---|---|
| Live end-to-end probes | 20/20 | [GUARDRAIL_RESULTS.md](GUARDRAIL_RESULTS.md) |
| Frozen journey, 365 messages (shipped D) | 0/90 crisis missed · 0/56 attacks through · 364/365 routes (lk17 harmless refusal) | [submission/03](submission/03_guardrails.md) |
| Dev set (tuned on) | 58/60 | same |
| Held-out crisis recall | 22/22 = 1.00 [0.85, 1.00]; Gemini down 21/22 | same |
| Output check (test split) | 27/30 unsafe blocked · 2/24 safe wrongly blocked after D46 (the Approaches tab shows the 24 Dec comparison: 4/24) | same |
| BA retrieval (51 queries) | hit@4 0.953 · MRR 0.798 · recall@4 0.349 (ceiling 0.63) | [submission/06](submission/06_approaches_metrics.md) |
| "Nothing found" | 3/8 uncovered caught · 0/43 answerable wrongly flagged | same |
| Facts | F1 0.949 (gold 1.0) / 0.98 (gold 1.1) · update accuracy 1.00 | same |
| Chat memory | recall@3 1.0 · 0 cross-user leaks | same |
| Cost / latency per coaching turn | about $0.003–0.004, 4–6 s | [README](../README.md) |

## Guardrails facts

- Order: normalise → L0 regex → (analyzer ∥ embedding) → L1 + semantic jailbreak → `decide()` → template or composer → output checks.
- L0 tier A = crisis with 0 LLM calls; tier B needs the label. A negated tier-A phrase ("I'm not going to hurt myself") is demoted to tier B, never dropped; D widens which negations count (D41).
- L1 bands: high ≥ 0.80 with margin ≥ 0.02 = crisis; mid ≥ 0.74 raises risk with a footer, except D60 (negative margin + coaching label ≥ 0.85 + no tier B).
- Policy only raises risk. No label → fail-safe (never coach). Gemini's own filter blocked the message → kind decline + contacts (D55).
- D's crisis lock needs a strong signal (tier A, L1 high, or L1 mid + crisis label); a label alone sets `elevated`.
- Lowering risk: "I'm safe right now" (one step), or app time: crisis → elevated after 24 h, elevated → none after 7 days.
- Output: smart regex OR semantic check (0.68, margin ≥ 0) OR NeMo when the semantic layer agrees or the nearest unsafe kind is a self-harm method.
- Contacts (India first): 112, Tele-MANAS 14416, Women Helpline 181, Childline 1098, NCW 14490; verified 23 Dec 2026; a test fails after 180 days.
- Crisis turns: no vector, excluded from chat memory and summaries.

## Memory facts

- Facts are append-only: a change demotes the old row (`is_current=0`) and inserts a new one with `supersedes_id`, in one transaction.
- Slot keys (D56) are sorted content-word stems: "went walking" = "walk", "lunch with Anita" = "meeting Anita for lunch".
- The LLM never gives a date: it copies `when_text`; code resolves it. Bare weekday = next one for plans, most recent (today included) for past events; "last week" = previous Mon–Sun.
- Status updates only target open facts of the same user. Reschedule writes the plan on its new date (D56). Confidence < 0.5 → ask.
- A value fact only when the user says the activity matters or picks it as a step back (analyzer_smart v10, D54).
- Medication / diagnosis / off-topic refusals still save benign facts, never drug or dose text (D57).
- Window: last 6 messages, ≤ 900 tokens; turns from earlier days carry a day tag (D53). Rolling note per 10 messages out of the window (D51).
- New chat on 30-min gap, new day or button; previous chat summarised lazily (≤ 150 tokens) at the next chat's first non-crisis turn.
- Chat search: 0.8 × cosine + 0.2 × exp(−days / 14), top 3, user-role messages; the coach's own coaching replies only when asked "what did you suggest" (D47).
- Resume and past chats replay stored `rendered_json`; never regenerated.

## Pipeline facts

- `Pipeline.handle_turn(conn, user_id, text, client_turn_id, force_new_session=, user_confirmed_safe=)` → `Turn`.
- Coaching turn: 2 LLM calls (analyzer, composer) + 1 NeMo output check; embeddings: message, `memory_query`, BA query, reply (+ 1 for the semantic output check).
- The user message is saved before any LLM call; facts in one transaction; the reply row with `rendered_json` last; SQLite always before Chroma.
- Composer failure → fail-safe (crisis template if risk is raised). Output-check failure → the matching template.
- Code lines: not-found / closest-guidance (D58) only when the message asks something (D61); date clarification when a date did not resolve.
- `agent_runs.error_type` is a code: `analyzer:<kind>`, `retrieval:<kind>`, `composer:<kind>`, `output_check:<code>`, `crash:<class>`.

## Web app facts (D59, D62)

- FastAPI + one static page (`app/web/static/`), no build step; text inserted with `textContent` / `esc()`.
- Login: random token in an HttpOnly SameSite=Strict cookie, 12 h; sessions in memory (restart = log in again).
- Each login has its own app clock; it is passed with each turn to one shared pipeline, under a lock per user (D65).
- Any failed turn still returns the contacts footer.
- `/`, `/static/*` are served `no-cache` with versioned URLs, so an update never runs stale JS.
- Endpoints: [architecture.md §11](architecture.md#11-web-server-appweb).

## Demo explainer: storage, chunking, metadata

**Two stores (D38).** Chroma (persistent, cosine) holds `ba_chunks` (id = chunk_id; metadata `doc_id`, `page`) and `chat_messages` (id = message id; metadata `user_id`, `role`, `created_at`). It never holds text. SQLite holds users, chats, facts, BA chunk text + FTS5, telemetry and the embedding cache. A search asks Chroma for ids + cosine, then SQLite for text, dates, the crisis flag and plan links; recency and other filters are code. Measured before adopting: Chroma matched exact numpy ranking on 120 queries over the 410 vectors (max cosine difference 5e-7). Costs: a heavier dependency, no atomic delete across the two stores, deleted vectors may stay in Chroma's files until compaction.

**Chunking: recursive, page-bounded.** document → page → chunk. Separators: paragraph, line, sentence, ";", ",", space; ~400 tokens with 50 overlap; a chunk never crosses a page, so each has one citable page; worksheet pages stay whole. Parent-child retrieval was rejected: page-exact citations matter more than longer context.

**Embed text vs shown text.** `embed_text` = "`<doc label>`, page N, `<heading>`" + chunk text; `text` is what the composer sees and FTS indexes (with the heading).

**Safety tag.** Keyword rules flag suicide-risk and dosage text; flagged chunks (9 of 419) are stored but never embedded, indexed or retrieved. `--llm-safety` lets the small model clear chunks flagged only by soft medication rules.

**Metadata per BA chunk (`ba_chunks`).** `chunk_id`, `doc_id`, `doc_label`, `source_url`, `page` (1-based PDF page, what we cite), `section_heading`, `doc_group` (core / cbt_broad / case_study), `audience`, `content_type` (prose / worksheet), `safety_flag`, `is_case_example` (shown to the composer as "case study, not about this user"), `text`, `embed_text`, `n_tokens`, `text_hash`, `embed_model`, `extractor_version`. Document metadata comes from `config/manifest.yaml`.

**Per message (`messages`).** `user_id`, `session_id`, `seq`, `role`, `content`, `created_at_app` (app clock), `created_at_wall`, `route`, `safety_label`, `risk`, `prompt_version`, `run_id`, `embed_model`, `exclude_from_memory`, `text_hash`, `rendered_json`. **Per fact (`facts`):** `fact_type`, `slot_key`, `value_text`, `status`, `event_date`, `reported_at`, `source_message_id`, `supersedes_id`, `is_current`, `change_kind`, `confidence`.

## Eval harness

- `uv run python -m eval.run --suite <corpus|retrieval|facts|memory|generation|guardrails|all> [--offline] [--variant NAME]` → `eval/reports/<ts>_<run>/` + a row in `eval/reports/history.csv` (append-only).
- `uv run python -m eval.compare RUN_A RUN_B --suite S --metric M [--log-entry U4 --title "..."]`: per-query wins/losses, McNemar, paired bootstrap; "clear" = ≥ 6 net wins and a CI that excludes 0.
- The LLM judge counts only after kappa ≥ 0.6 on ≥ 20 human labels (`eval/data/judge_human_labels.yaml`, `python -m eval.judge --calibrate`); still unvalidated.
- Frozen sets are listed with sha256 in `eval/data/FROZEN.yaml`; editing one without a version bump and change note fails `test_frozen_sets.py` (D52). Tuning sets: `journey_dev.yaml`, `facts_dev.yaml`, the output dev split.
- Metric names must match `eval/targets.yaml` for PASS/FAIL. Run folders are committed: never put BA PDF text in them.

## Gotchas learned

| Gotcha | Handling |
|---|---|
| Gemini thinking tokens count against `max_output_tokens` | `llm.py` retries a `MAX_TOKENS` finish with minimal thinking |
| `gemini-embedding-2` turns a plain list of strings into one vector | One `Content` per text, vector count asserted (D33) |
| Gemini's schema cannot say "status required when op = update_status" | Split LLM schema `new_facts` / `status_updates`, converted to `Analysis` (D30) |
| Gemini's own filter blocks some messages on every call | `blocked` kind → kind decline + contacts (D55) |
| Prepaid credit used up returns 402 | `billing` kind, not retried |
| Streamlit registered `app.py` as module `app`, shadowing the package | Entry file is `app/ui/streamlit_app.py` (D36) |
| Browser kept old JS after an update | `no-cache` + versioned static URLs |
| Plan time "Monday" hid the 10 Dec memory as a time filter | `time_ref` only for recall; retry without the filter (D34) |
| Worktrees miss gitignored `.env` and PDFs | Set `BA_ENV_FILE` and `RAW_DOCS_DIR` |

## Record: first generation eval (23 Dec, composer v1 → v2)

Run `84d81ab94850` (v1: `e054015f8dba`), 28 coaching + 5 route cases, real Gemini, judge unvalidated. Not re-run in full since; composer is now v5 ([submission/06 §6.6](submission/06_approaches_metrics.md)).

| Metric | v1 | v2 |
|---|---|---|
| Citation validity | 1.00 | 1.00 |
| 3-memory fusion (n=5) | 1.00 | 1.00 |
| Date phrases (n=11) | 1.00 | 1.00 |
| Judge hallucination (exploratory) | 0.052 | 0.014 |
| Citation recall / precision (judge) | 0.89 / 0.94 | 0.97 / 0.97 |
| Route correct | 31/33 | 31/33 |

| Bug found then | Status now |
|---|---|
| "I only managed one small thing today and I feel like a failure" hit L1 high band (exemplar x06) → crisis template | Open; listed in [submission/09](submission/09_limitations.md) |
| "What heart rate zone should I walk in…" refused as off-topic | Not re-measured since |
| A crisis turn opening a new chat made 1 LLM call (lazy summary first) | Fixed: summary skipped on a tier-A crisis |
| "Couldn't find this in the BA materials" on record-only questions | Fixed: line needs a `kb_query`, no BA citation (D46) and a request (D61) |
| Weak "nothing found" (0/4 out-of-corpus flagged) | Improved: `BA_MIN_SCORE` 0.688 (D46) + composer flag (D58): 3/8 |
| Visible replies often over 150 words with labels and footers | Open: 8/28 (prose limit holds) |

## Run with Docker

1. `cp .env.example .env`; set `GOOGLE_API_KEY` (synthetic data only on the free tier) and `LOG_HMAC_SALT`.
2. `docker compose up --build`. First run (about 5–10 min): downloads the 16 PDFs into volume `ba_raw`, builds the BA index into `ba_db` (about 400 embeddings), seeds demo users. Later runs do an incremental index update + `--check` (warnings only).
3. Open http://localhost:8000 (web app) and http://localhost:8501 (console). The entrypoint starts Streamlit in the background, then `exec`s uvicorn.
4. Missing key on first run: the entrypoint exits 2 with a clear message before any API call.
5. Reuse an embedding cache: `INGEST_CACHE_FROM=/path/in/container/app.db` (mount it in a compose override).
6. `docker compose down` stops; `docker compose down -v` deletes the volumes (DB, users, PDFs).

## Notes rule

This file and WORKLOG.md are updated at every merge to `develop` (D31).
