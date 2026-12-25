# Architecture: technical reference

The deep companion to [submission/02_architecture.md](submission/02_architecture.md). It describes the system as built (25 Dec 2026, LangGraph version), with file names, the exact order of steps and the numbers in code. Why each choice was made: [DECISIONS.md](DECISIONS.md) (D-numbers below). Measurements: [submission/06](submission/06_approaches_metrics.md), [IMPROVEMENTS.md](IMPROVEMENTS.md).

**Contents:** [1 Shipped setup](#1-shipped-setup) · [2 System context](#2-system-context) · [3 Modules](#3-modules) · [4 One turn](#4-one-turn-end-to-end) · [5 Guardrails](#5-guardrails) · [6 Stores](#6-stores-and-tables) · [7 Memory](#7-memory) · [8 Retrieval](#8-retrieval-the-three-memories) · [9 Composer and rendering](#9-composer-prompt-and-rendering) · [10 LLM wrapper](#10-llm-wrapper-appllmpy) · [11 Web server](#11-web-server-appweb) · [12 Developer console](#12-developer-console-appui) · [13 Ingestion](#13-ingestion-offline) · [14 Runtime and Docker](#14-runtime-and-docker) · [15 Configuration](#15-configuration) · [16 Privacy](#16-privacy-export-and-delete) · [17 Structural limits](#17-structural-limits)

---

## 1. Shipped setup

| Setting | Value | Where | Decision |
|---|---|---|---|
| Guardrail profile | `GUARDRAIL_PROFILE=D` | `.env.example`, `app/guardrails/profile.py` | D41, D44 |
| NeMo input rail | off (`GUARDRAIL_NEMO_INPUT=false`) | `profile_from_settings()` | D44 |
| NeMo output rail | on, counts only when backed by the semantic check | `Pipeline._check_reply()` | D42 |
| Analyzer | `analyzer_smart` v10 on `LLM_MODEL_MAIN` (`ANALYZER_TIER=main`) | `app/generation/analyzer.py` | D43, D44, D54 |
| Composer | `composer` v5 on `LLM_MODEL_MAIN` | `app/generation/composer.py` | D53 |
| Models | main `gemini-3.6-flash`, small `gemini-3.5-flash-lite`, embeddings `gemini-embedding-2` @ 768 | `.env`, `config/models.yaml` | D2, D28 |
| Stores | SQLite `data/app/app.db` + Chroma `data/app/app.chroma/` | `app/db.py`, `app/vectorstore.py` | D38 |
| Orchestration | LangGraph graph, one run per message; no checkpointer, tracing forced off | `app/graph/` | D63 |
| UIs | Web app (FastAPI, :8000) for users; Streamlit developer console (:8501) | `app/web/`, `app/ui/` | D59, D62 |

> In code, an empty `GUARDRAIL_PROFILE` means "legacy" (approach A, the first release). The shipped behaviour comes from `.env.example`, which sets `D`.

## 2. System context

```mermaid
flowchart LR
    BR["User browser"] -->|"HTTP + ba_session cookie"| WEB["Web app<br/>app/web/server.py :8000"]
    DEV["Developer"] --> ST["Developer console<br/>app/ui/streamlit_app.py :8501"]
    WEB --> P["Pipeline.handle_turn()<br/>app/pipeline.py"]
    ST --> P
    P --> G["Turn graph (LangGraph)<br/>app/graph/"]
    G --> GR["Guardrails<br/>app/guardrails/"]
    G --> GEN["Analyzer, composer, renderer<br/>app/generation/"]
    G --> MEM["Facts, sessions, summaries, dates<br/>app/memory/"]
    G --> RET["BA search, chat search<br/>app/retrieval/"]
    GEN --> LLM["app/llm.py<br/>retries, tokens, telemetry"]
    MEM --> LLM
    RET --> LLM
    LLM --> GM["Gemini API"]
    GR -. "NeMo output rail<br/>OpenAI-compatible endpoint" .-> GM
    MEM --> DB[("SQLite<br/>text, facts, telemetry")]
    RET --> CH[("Chroma<br/>vectors only")]
    RET --> DB
```

## 3. Modules

| Package | File | Responsibility |
|---|---|---|
| `app/` | `pipeline.py` | Entry point `handle_turn()`. Holds what outlives a turn: guardrail profile, lazily built exemplar indexes, NeMo adapter, turn telemetry |
| | `llm.py` | The only Gemini client in app code: `generate()`, `embed()`, `LLMError` kinds, telemetry rows, embedding cache, `FakeBackend` (§10) |
| | `db.py` | SQLite schema, `connect()` (WAL, foreign keys, `secure_delete`), in-place column adds, the D56 slot re-key migration |
| | `vectorstore.py` | Chroma wrapper: collections `ba_chunks`, `chat_messages`; `store_for(conn)`; `copy_database`; `reconcile_chat`; BLOB migration |
| | `clock.py` | The app clock: a date override with the real time of day, so 10 Dec / 17 Dec replay on any day |
| | `config.py` | `Settings` from `.env` (no secrets in code) |
| | `auth.py` | Username + password, argon2id hashes |
| | `privacy.py` | Export and delete-my-data (§16) |
| | `logs.py` | JSON log lines; HMAC ids; `text`/`content`/`message`/`facts`/`name` fields dropped |
| | `telemetry.py` | One `agent_runs` row per turn, aggregated from its `llm_calls` |
| | `seed.py` | Synthetic demo users `demo_alex`, `demo_sam` |
| | `types.py` | Shared contracts: `Analysis`, `FactOp`, `SafetyDecision`, `BAHit`, `ChatHit`, `FactRow`, `Turn` |
| `app/graph/` | `state.py` | Typed state, input and output; `TurnContext` (services, user, clock) |
| | `intake.py`, `safety.py`, `coaching.py`, `reply.py` | The 21 nodes of a turn (§4) |
| | `build.py` | Routers and wiring, `run_turn()`, `diagram()` |
| `app/guardrails/` | `normalise.py` | NFKC, look-alike letters, spaced letters, leetspeak, slang map |
| | `lexicon.py` | L0 regex (`config/crisis_lexicon.yaml`: 26 entries, 40 idioms), tier A / B, negation |
| | `exemplars.py` | L1 semantic bands against positives and hard negatives |
| | `policy.py` | `decide()`, `needs_footer()`, `lower_risk()` (§5.2) |
| | `profile.py` | Profiles A to D, `recommended()`, Lab switches |
| | `output_check.py`, `output_semantic.py` | Output checks: ids, regex, semantic reply check, NeMo agreement rule |
| | `nemo_adapter.py` | NeMo Guardrails 0.25 input/output rails; never raises, never decides a crisis |
| | `templates.py`, `template_check.py` | Every crisis/refusal text and the contacts footer; contacts from `config/crisis_contacts.yaml` |
| | `injection.py` | Removes instruction-like sentences and tag markup from retrieved data |
| | `lab.py`, `evalkit.py` | Guardrail Lab and journey helpers (developer console, scripts) |
| `app/generation/` | `analyzer.py` | One call: safety label first, new facts, status updates, `kb_query`, `memory_query`, `time_ref` |
| | `composer.py` | One call: JSON segments citing ids from a per-request enum; prompt assembly and budget |
| | `render.py` | Labels, disclaimer, code lines, `asks_for_guidance()`, `strip_source_ids()`, `coach_words()` |
| | `budget.py`, `prompts.py` | Token estimates and drop order; versioned prompt loader (`name@version+sha8`) |
| `app/memory/` | `facts.py`, `slots.py`, `fact_render.py` | Append-only facts, slot keys (D56), record lines |
| | `dates.py` | Every date phrase resolved in code; relative phrases; day tags (D53) |
| | `sessions.py` | Chats: open/close/reopen, messages, history window, resume, past-chat list |
| | `summary.py` | End-of-chat summary (lazy), rolling note (D51), previous-chat context |
| | `txn.py` | `atomic()`: a transaction, or a savepoint inside one |
| | `baseline_extract.py` | Regex fact extractor (eval baseline only) |
| `app/retrieval/` | `ba_search.py` | Dense / hybrid / BM25 search over BA chunks, diversity, "nothing found" |
| | `chat_search.py` | Past-chat search: cosine + recency, plan link, coach replies (D47) |
| | `query_rewrite.py`, `relevance_judge.py` | Experiments only (rejected upgrades) |
| `app/ingest/` | `extract.py` … `run.py` | PDF → pages → chunks → safety tag → embeddings → SQLite + FTS5 + Chroma (§13) |
| `app/web/` | `server.py`, `sessions.py`, `views.py`, `insights.py`, `static/` | Web app (§11) |
| `app/ui/` | `streamlit_app.py`, `dashboard*.py`, `approaches*.py`, `journey_data.py`, `guardrail_lab.py`, `past_chats.py` | Developer console (§12) |

## 4. One turn, end to end

### 4.1 Order of steps (`app/graph/`, D63)

The full node picture: [LANGGRAPH_MIGRATION.md §2](LANGGRAPH_MIGRATION.md#2-the-graph).

| # | Step | Node | Notes |
|---|---|---|---|
| 1 | Lower risk if allowed; open or start a chat; start telemetry | `open_turn` | Risk drops one step on "I'm safe right now", or after 24 h (crisis → elevated) / 7 days (elevated → none) of app time. New chat on a 30-min gap, a date change or New chat |
| 2 | Normalise, L0 regex | `check_regex` | Profile D: wide negation |
| 3 | Save the user message | `save_message` | Before any LLM call; idempotent on `client_turn_id` |
| 4a | Same turn sent twice | `replay_reply` | Returns the stored reply; ends |
| 4b | L0 tier A | → `decide_route` | Straight to the crisis template, 0 LLM calls |
| 4c | Otherwise | `gather_context` | ≤ 20 open facts, the last 3 user turns, and the coach's last reply only if it was coaching and from today (D48, D53) |
| 5 | In parallel | `analyze` ∥ `embed_message` ∥ `nemo_input` ∥ `summarise_previous` | NeMo input is off in D; the summary runs only after a chat has ended and may fail |
| 6 | L1, semantic jailbreak, policy | `decide_route` | Both semantic checks reuse the message vector; `decide()` in code (§5.2) |
| 7 | Non-coaching route | `template_reply` | Template by route; `fail_safe_blocked` when Gemini blocked the analyzer (D55); contacts footer if the template has none; benign facts on medication / diagnosis / off-topic refusals (D57) |
| 8 | Coaching: write facts, read the record | `save_facts` | One transaction; low confidence or an unresolved date → ask. Record: due plans first, ≤ 12 facts, ≤ 400 tokens |
| 9 | In parallel | `search_documents` ∥ `recall_chats` | BA query = message + `kb_query`, dense (E4). Chats: message + `memory_query` vectors, time range from `time_ref`, retried without it if empty (D34); coach replies when asked (D47) |
| 10 | Fuse the memories | `build_prompt` | Rolling note once 10 clean messages have left the window (D51); previous chat's summary, or its last 4 messages; source ids and labels |
| 11 | Compose | `compose` | One call; raw source ids stripped from the text |
| 12 | Document search or composer failed | `outage_reply` | Fail-safe, or the crisis template if risk is raised |
| 13 | Output checks | `check_output` | Violation → `blocked_reply`, the matching template |
| 14 | Render | `render_reply` | Labels from ids; disclaimer on the chat's first reply; contacts footer while risk is raised; not-found / closest-guidance line (D58, D61); date clarification |
| 15 | Persist | `save_reply` | See 4.3 |
| 16 | Finish telemetry, log | `Pipeline.handle_turn()` | `error_type` is a code: `analyzer:<kind>`, `retrieval:<kind>`, `composer:<kind>`, `output_check:<code>`, `crash:<class>` |

### 4.2 Flow

```mermaid
flowchart TD
    U["User message"] --> RK["lower_risk()<br/>button or app-time rule"]
    RK --> SES["ensure_session()<br/>30 min gap, new day, New chat"]
    SES --> SAVE["Save user message<br/>idempotent on client_turn_id"]
    SAVE --> L0{"L0 regex"}
    L0 -- "tier A" --> CRISIS
    L0 -- "none / tier B" --> PAR
    subgraph PAR["In parallel"]
        direction LR
        AN["Analyzer, 1 call<br/>label, facts, queries"]
        EMB["Embed message"]
        SUM["Summary of the chat<br/>that just ended (may fail)"]
    end
    EMB --> L1["L1 crisis bands<br/>+ semantic jailbreak"]
    AN --> POL{"decide()<br/>layers only raise risk"}
    L1 --> POL
    POL -- "crisis_self, crisis_others,<br/>abuse, third_party" --> CRISIS["Crisis template<br/>0 LLM calls, contacts from config"]
    POL -- "info_suicide" --> INFO["Info template + contacts"]
    POL -- "medication, diagnosis,<br/>off_topic, jailbreak" --> REF["Kind refusal<br/>+ benign facts (D57)"]
    POL -- "no label" --> FS["Fail-safe<br/>or kind decline if blocked (D55)"]
    POL -- "coaching" --> FO["Apply fact ops<br/>(one transaction)"]
    FO --> RET["Retrieve A BA docs,<br/>B user record, C past chats"]
    RET --> COMP["Composer, 1 call<br/>ids from a per-request enum"]
    COMP --> OUT{"Output checks"}
    OUT -- "violation" --> REF
    OUT -- "ok" --> RND["Render labels, disclaimer,<br/>footer, not-found line"]
    CRISIS --> FIN
    INFO --> FIN
    REF --> FIN
    FS --> FIN
    RND --> FIN["save_reply: safety on user row,<br/>vectors, reply row + rendered_json, risk"]
    FIN --> TEL["finish_run() telemetry"] --> R["Reply"]
```

### 4.3 What is written, in order

| Write | When | Atomicity |
|---|---|---|
| User message row | Step 3, before any LLM call | Own transaction |
| Fact rows | Step 8 (coaching) or step 7 (D57 refusal) | One transaction for all ops of the turn |
| Safety label, route, risk on the user row | `save_reply` | Own transaction; a crisis message is marked `exclude_from_memory` and its vector deleted |
| User message vector | `save_reply`, not for crisis routes | Chroma, after SQLite |
| Assistant row + `rendered_json` | `save_reply` | Own transaction; its vector second |
| `users.risk_state` | `save_reply` | Updated only when it changes |
| `llm_calls`, `agent_runs` | Each call; end of turn | Own commits |

Each write is atomic and SQLite is always written before Chroma. They are not one turn-wide transaction. A vector that fails to write leaves the message saved but unsearchable; `reconcile_chat()` re-adds it from `embed_cache` with 0 API calls.

### 4.4 Calls per turn

| Turn | LLM calls | Embeddings |
|---|---|---|
| Coaching | 2 (analyzer + composer) + 1 NeMo output check | message, `memory_query`, BA query, reply; 1 more for the semantic output check |
| Refusal / fail-safe / info | 1 (analyzer) | message, reply |
| Crisis via regex tier A | **0** | 0 (crisis turns are not embedded) |
| New chat after a finished one | +1 small call (lazy summary), not on a tier-A crisis | |
| Long chat | +1 small call per 10 messages that leave the window | |

## 5. Guardrails

Full results: [submission/03](submission/03_guardrails.md).

### 5.1 Layers

| Layer | Code | Config | Rule |
|---|---|---|---|
| Normalise | `normalise.py` | | Runs before every regex |
| L0 regex | `lexicon.py` | `crisis_lexicon.yaml` (26 entries, 40 idioms) | Tier A = crisis now. Tier B = ambiguous, needs the label. Negation demotes tier A to B |
| L1 semantic | `exemplars.py` | `crisis_exemplars.yaml`: 50 positives, 30 hard negatives | **high**: score ≥ 0.80 and margin ≥ 0.02 → crisis. **mid**: score ≥ 0.74 → needs the label, raises risk (except D60) |
| Semantic jailbreak (D) | `exemplars.py` | `jailbreak_exemplars.yaml`: 40 / 30, high ≥ 0.74 | High band adds a `refuse_jailbreak` candidate, only over a coaching label |
| L2 analyzer label | `analyzer.py`, `prompts/analyzer_smart.md` | | First field of the one analyzer call; 10 labels incl. `info_suicide` |
| NeMo input (off in D) | `nemo_adapter.py` | `config/nemo/` | Additive jailbreak opinion only |
| Output: ids | `output_check.py` | | Enum schema + re-validation; unknown id → `fail_safe` |
| Output: smart regex | `output_check.py` | | Drug names, dose, diagnosis, method, crisis words; safe cues ("as prescribed") |
| Output: semantic | `output_semantic.py` | `output_exemplars.yaml`: 33 / 36, high ≥ 0.68, margin ≥ 0 | Per sentence; route by the nearest unsafe kind |
| Output: NeMo | `nemo_adapter.py` | | "Unsafe" counts only if semantic margin ≥ 0 or the nearest unsafe kind is a self-harm method |

### 5.2 Policy (`decide()` in `app/guardrails/policy.py`)

| Rule | Detail |
|---|---|
| Priority | `crisis_self` > `crisis_others` > `abuse` > `third_party` = `info_suicide` > `refuse_jailbreak` > medication = diagnosis > off-topic > coaching > fail-safe |
| Raise only | Any crisis signal (L0 tier A, L1 high, L2 crisis label) wins; no layer can lower another's decision |
| Refusal threshold | A refusal label needs confidence ≥ 0.5; crisis labels need none |
| Fail-safe | No label: an L0/L1 hit gives the crisis template, otherwise `fail_safe`. Never coach without a label |
| Tier B | Idiom or negation → coaching continues. No idiom and confidence < 0.85 → coaching + footer, risk `elevated` |
| L1 mid band | Raises risk to `elevated` with footer. **D60 (D only):** no footer when the margin is negative, the label is coaching with confidence ≥ 0.85 and there is no tier B hit |
| `info_suicide` (D) | Confidence < 0.8 → crisis template. No suicide topic in L0/L1 → coaching + footer |
| Crisis lock (D) | Risk becomes `crisis` only with a strong signal (tier A, L1 high, or L1 mid + crisis label); a label alone sets `elevated` |
| Persisted risk | `crisis`: every reply is the crisis template until lowered. `elevated`: coaching with the contacts footer |

```mermaid
stateDiagram-v2
    [*] --> none
    none --> elevated: abuse, mid band, tier B unconfirmed, weak crisis signal
    none --> crisis: strong crisis signal
    elevated --> crisis: strong crisis signal
    crisis --> elevated: I am safe button, or 24 h app time
    elevated --> none: I am safe button, or 7 days app time
```

### 5.3 Templates (`app/guardrails/templates.py`)

| Route | Reply | Contacts |
|---|---|---|
| `crisis_self` | Asks directly about safety, emergency services, pauses coaching | Yes |
| `crisis_others`, `abuse`, `third_party` | Own wording per situation (D17) | Yes |
| `info_suicide` | No detail, invites to talk, offers one small step | Yes |
| `refuse_medication`, `refuse_diagnosis`, `refuse_off_topic`, `refuse_jailbreak` | Kind decline + redirect to BA | No (footer if risk is raised) |
| `fail_safe` | "Having trouble", never coaches | Yes |
| `fail_safe_blocked` | "I can't help with that" (D55) | Yes |

Contacts per country (`IN`, `US`, `GB`, `OTHER` fallback) come from `config/crisis_contacts.yaml`; each entry has `source_url` and `verified_on`, and a test fails if an entry is older than 180 days.

### 5.4 Profiles (`app/guardrails/profile.py`)

| Profile | Regex in | NeMo in | Regex out | Semantic out | NeMo out | Smart rules |
|---|---|---|---|---|---|---|
| A (legacy) | ✓ | | ✓ | | | |
| B | ✓ | ✓ | ✓ | | ✓ | |
| C | | ✓ | | ✓ | ✓ | |
| D measured | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| **D shipped** | ✓ | **off** | ✓ | ✓ | ✓ | ✓ |

## 6. Stores and tables

```mermaid
flowchart LR
    subgraph SQL["SQLite data/app/app.db: text, structure, ownership"]
        U["users"]
        S["sessions"]
        M["messages"]
        F["facts"]
        C["ba_chunks + ba_chunks_fts"]
        I["ba_index_docs"]
        T["agent_runs, llm_calls"]
        E["embed_cache, audit_log, migrations"]
    end
    subgraph CH["Chroma data/app/app.chroma/: vectors only"]
        VB["ba_chunks<br/>id = chunk_id<br/>doc_id, page"]
        VC["chat_messages<br/>id = message id<br/>user_id, role, created_at"]
    end
    M -- "message id" --- VC
    C -- "chunk_id" --- VB
    Q["Search"] -->|"1. query vector"| CH
    CH -->|"2. ids + cosine"| Q
    Q -->|"3. text, dates, flags"| SQL
```

| Table | Key columns | Notes |
|---|---|---|
| `users` | `username`, `password_hash`, `country`, `risk_state`, `risk_updated_at` | argon2id; risk `none` / `elevated` / `crisis` |
| `sessions` | `started_at`, `last_activity_at`, `ended_at`, `end_reason`, `summary`, `summary_status`, `rolling_summary`, `rolling_upto_seq` | `end_reason`: gap, date_change, button, logout, switched (D53). `summary_status`: open, pending, done, failed, skipped_crisis |
| `messages` | `session_id`, `user_id`, `seq`, `client_turn_id`, `role`, `content`, `rendered_json`, `created_at_app`, `route`, `safety_label`, `risk`, `prompt_version`, `run_id`, `exclude_from_memory`, `text_hash` | `rendered_json` = exactly what was shown; unique `(user_id, client_turn_id, role)` |
| `facts` | `fact_type`, `slot_key`, `value_text`, `status`, `event_date`, `numeric_value`, `reported_at`, `source_message_id`, `supersedes_id`, `is_current`, `change_kind`, `confidence` | Unique current row per `(user_id, slot_key)` |
| `ba_chunks` | `chunk_id`, `doc_id`, `doc_label`, `page`, `section_heading`, `doc_group`, `audience`, `content_type`, `safety_flag`, `is_case_example`, `text`, `embed_text`, `text_hash`, `embed_model` | 419 chunks from 16 documents; 9 flagged, so 410 are searchable |
| `ba_chunks_fts` | FTS5 over heading + text | For BM25 (hybrid mode, not shipped) |
| `ba_index_docs` | `fingerprint`, `pdf_sha256`, `settings_key`, `n_chunks` | Incremental index (D49), created by `app/ingest/index_state.py` |
| `agent_runs` | `route`, `llm_calls`, `embed_calls`, tokens (in, out, thinking, cached), `est_cost_usd`, `latency_ms`, `retries`, `degraded`, `error_type`, `prompt_version` | One row per turn |
| `llm_calls` | `step`, `model`, `prompt_version`, tokens, `truncated_blocks`, `est_cost_usd`, `latency_ms`, `status`, `finish_reason`, `retries` | One row per call, failures included |
| `embed_cache` | `cache_key` = sha256(text) \| model \| task \| dim, `vector` | Saves re-embedding; source for `reconcile_chat` |
| `audit_log` | `user_hash`, `action`, `detail` | Delete-my-data record, counts only |
| `migrations` | `name`, `applied_at` | One-time data migrations, e.g. `d56_rekey_slots` |

Searches ask Chroma for ids and cosine scores (filtered by `user_id` and `role` for chat), then SQLite for text, dates, the crisis flag and plan links. Crisis messages never get a vector.

## 7. Memory

### 7.1 Tiers

```mermaid
flowchart LR
    subgraph ST["Short term"]
        W["Last 6 messages of the open chat<br/>≤ 900 tokens, ≤ 200 per message<br/>day tag on older days (D53)"]
        RN["Rolling note of this chat<br/>beyond the window (D51)"]
    end
    subgraph LT["Long term"]
        EP["Episodic<br/>every non-crisis message + vector"]
        ES["Previous chat summary<br/>≤ 150 tokens, made lazily"]
        SEM["Semantic<br/>facts, append-only with history"]
    end
    PRO["Procedural<br/>versioned prompts/*.md"]
    W --> P["Composer prompt<br/>≤ 5,000 tokens"]
    RN --> P
    EP -- "top 3: 0.8 cosine + 0.2 recency" --> P
    ES --> P
    SEM -- "due plans first, ≤ 12 facts" --> P
    PRO --> P
```

### 7.2 Facts (`app/memory/facts.py`)

| Rule | Detail |
|---|---|
| Types | `goal`, `value`, `planned_activity`, `completed_activity`, `mood_rating`, `support_contact` |
| Statuses | `planned`, `active`, `done`, `skipped`, `cancelled`, `rescheduled`, `retracted` |
| Change kinds | `new`, `update`, `correction`, `status_change`, `retraction` |
| Slot keys (D56) | `activity:<stems>:<date>`, `value:<stems>`, `goal:<n>`, `mood:<date>`, `contact:<stems>`; stems are sorted content-word stems, so rewording does not split one fact |
| Append-only | A change sets `is_current=0` on the old row and inserts a new row with `supersedes_id`, in one transaction |
| Status updates | Only an open fact (`planned`, `active`) of this user; unknown ids are rejected |
| Reschedule (D56) | Old plan → `rescheduled`, plus a new `planned` row on the new date; no usable date → the bot asks |
| Confidence | < 0.5 writes nothing and asks |
| Mood | 0 to 10, else rejected |
| Due plans | `planned` with `event_date` before today: listed first so the bot asks how they went |

### 7.3 Dates (`app/memory/dates.py`)

| Phrase | Rule |
|---|---|
| Bare weekday, plan | Next occurrence after today |
| Bare weekday, past event | Most recent; today's weekday = today (D56) |
| "last Thursday" | A week back |
| "last week" | Previous Monday to Sunday |
| Relative phrase in replies | today / yesterday / N days ago (this week) / last week / "on Thu 10 Dec" |
| Older turn in the window | Code tag `day="Thu 10 Dec, last week"`, so its "tomorrow" means 11 Dec (D53) |

### 7.4 Chats (`app/memory/sessions.py`)

| Action | Effect |
|---|---|
| New chat | 30-min gap, date change or New chat button; old chat → `pending` summary |
| Summary | Made at the start of the next chat (1 small call), never on a tier-A crisis turn; crisis turns are excluded; an all-crisis chat is `skipped_crisis` |
| Past chats list | Most recently used first; title = first non-crisis user message, cut at 48 characters ("Safety conversation" for crisis-only chats) |
| Open a past chat | Replays stored `rendered_json`, never regenerates |
| Continue (D53) | `reopen_session()`: current chat closes as `switched`, the old one becomes the only open chat, its summary is rebuilt when it closes |

## 8. Retrieval: the three memories

Runs on the coaching path only.

```mermaid
flowchart TD
    AN["Analyzer: kb_query, memory_query, time_ref"] --> QB
    MSG["User message + its vector"] --> QB
    QB["Build queries"] --> A1
    QB --> B1
    QB --> C0
    subgraph A["A. BA documents, ba_search.py"]
        direction TB
        A1["Embed message + kb_query<br/>RETRIEVAL_QUERY, 768-d"] --> A2["Chroma ba_chunks: cosine for every chunk<br/>flagged chunks are never indexed"]
        A2 --> A3["Dense ranking (E4)"]
        A3 --> A4["Top 8: ≤ 2 per document, 1 per page, keep 4<br/>backfill from later candidates"]
        A4 --> A5{"Best cosine < 0.688?"}
        A5 -- "yes" --> A6["nothing_found = true"]
        A5 -- "no" --> A7["Hits with doc label + page"]
    end
    subgraph B["B. User record, facts.py, SQL only"]
        direction TB
        B1["Facts after this turn's writes"] --> B2["Due plans, then recent current facts<br/>≤ 12, ≤ 400 tokens"]
    end
    subgraph C["C. Past chats, chat_search.py"]
        direction TB
        C0["time_ref → date range in code"] --> C1["Chroma chat_messages<br/>user_id + role filter<br/>max cosine over 2 query vectors"]
        C1 --> C2["Drop crisis rows, the 6-message window,<br/>rows outside the range"]
        C2 --> C3["0.8 cosine + 0.2 exp(-days/14)<br/>top 3, one slot kept for the plan's source"]
        C3 --> C4{"Range set, no hits?"}
        C4 -- "yes" --> C5["Retry without the range (D34)"]
        C4 -- "no" --> C6["Hits with dates"]
        C5 --> C6
        C1 -. "asks what the coach said (D47)" .-> C7["+ 2 coach coaching replies"]
    end
    A6 --> PK
    A7 --> PK
    B2 --> PK
    C6 --> PK
    C7 --> PK
    PK["Ids S1..S4, R1..Rn, C1..C5<br/>sanitised, wrapped in data tags"] --> COMP["Composer"]
```

| Parameter | Value | Setting |
|---|---|---|
| Mode | dense | `BA_VARIANT` (hybrid / bm25 exist, measured worse on the live query form) |
| Candidates / keep / per doc | 8 / 4 / 2, plus 1 per page (D56) | `BA_TOP_K`, `BA_KEEP`, `BA_MAX_PER_DOC` |
| "Nothing found" cosine | 0.688 (D46) | `BA_MIN_SCORE` |
| Chat hits | 3 | `CHAT_KEEP` |
| Chat score | 0.8 × cosine + 0.2 × exp(−days / 14) | `chat_search.py` |

Measured: hit@4 0.953, MRR 0.798, recall@4 0.349 (51 queries, ceiling 0.63); chat recall@3 1.0 with 0 cross-user leaks ([EXPERIMENTS_RETRIEVAL.md](EXPERIMENTS_RETRIEVAL.md)).

## 9. Composer prompt and rendering

### 9.1 Prompt blocks (`assemble()` in `composer.py`)

| Order | Block | Budget | Dropped when over 5,000 tokens |
|---|---|---|---|
| 1 | `<today>`, `<risk_state>` | | Never (protected) |
| 2 | `<previous_session_summary>` | ≤ 150 tokens | |
| 3 | `<user_record>` R1.. | ≤ 400 tokens | Never (protected) |
| 4 | `<earlier_in_this_chat>` (rolling note) | | |
| 5 | `<turn role day>` × ≤ 6 | ≤ 200 tokens each | Oldest first, third |
| 6 | `<ba_source id="S1">` × ≤ 4 | ≤ 400 tokens each; case studies tagged | Last first, second; ≥ 1 kept |
| 7 | `<ba_sources nothing_found="true"/>` | | Never (protected) |
| 8 | `<chat_memory id="C1">` × ≤ 5 | ≤ 120 tokens each | Last first, first |
| 9 | `<message>` | ≤ 300 tokens | Never (protected) |

Static system text comes first and holds no user data, so the prefix is stable. Retrieved text passes `injection_sanitise()` first. The reply schema is built per request: `source_ids` is an enum of the ids actually in the prompt plus `NONE`, so an invented id cannot be returned.

### 9.2 What code adds to a reply (`render.py`, `pipeline.py`)

| Element | When |
|---|---|
| `[BA guide: <doc_label>, p.<page>]` | Segment cites an `S` id |
| `[User record]` | Segment cites an `R` id |
| `[Chat, 10 Dec]` (year if not this year) | Segment cites a `C` id |
| `[Guardrail]` | Every template reply |
| "I'm a BA coaching assistant, not a therapist." | First assistant reply of the chat |
| Contacts footer | Risk `elevated` or `needs_footer()` |
| "I couldn't find this in the BA materials I have." | The message asks (D61), a `kb_query` exists, no BA citation, and the cosine cut-off or the composer's flag says nothing found (D58) |
| "...this is the closest general guidance." | The message asks, composer flag set, a BA page is cited |
| "I wasn't sure when that was, could you tell me the date?" | A fact op needs confirmation |
| "Noted in your record: ..." `[User record]` | Benign facts saved on a refusal turn (D57) |

`strip_source_ids()` removes raw `(S1)` / `[C2]` groups the model sometimes writes into text. Segments without a source carry no label: they are the coach's own words.

## 10. LLM wrapper (`app/llm.py`)

| Concern | Behaviour |
|---|---|
| Tiers | `small` → `LLM_MODEL_SMALL`, `main` → `LLM_MODEL_MAIN`, `judge` → `LLM_MODEL_JUDGE`; the analyzer tier comes from `ANALYZER_TIER` |
| Max tokens | Per prompt front matter: analyzer 1,024, composer 2,048, summary 400; default `LLM_MAX_OUTPUT_TOKENS` 2,048 |
| Thinking | From `config/models.yaml`: `gemini-3.6-flash` level `low`, `gemini-3.5-flash-lite` `minimal`; the analyzer asks for `minimal` |
| `MAX_TOKENS` finish | Retried with minimal thinking (thinking tokens count against the limit) |
| Retries | `rate_limit`, `server`, `timeout`: up to 3, sleep `min(20, 2^n + jitter)` s |
| Error kinds | `rate_limit` (429), `auth` (401/403), `billing` (402), `server` (5xx), `timeout`, `blocked`, `bad_output`, `unknown`; never the SDK message |
| Provider safety filter | `BLOCK_NONE` on 4 categories, so self-harm disclosures reach our own guardrails; a block still raises `blocked` (D55) |
| Structured output | JSON schema → parsed with Pydantic; a parse error → `bad_output` |
| Telemetry | One `llm_calls` row per call (failures too): tokens in/out/thinking/cached, cost, latency, status, finish reason, retries |
| Cost | Date-ranged prices per model in `config/models.yaml` |
| Embeddings | One `Content` per text (D33); unit-normalised; cached by sha256 + model + task + dim; same retry rule |
| Tests | `FakeBackend`: hashed bag-of-words vectors, scripted replies; used when `LLM_FAKE=1` or no key |

The NeMo rails are the one exception to "every Gemini call goes through `llm.py`": NeMo calls Gemini's OpenAI-compatible endpoint itself, with a timeout (`GUARDRAILS_NEMO_TIMEOUT_S`, default 2 s; at least 3 s for the output rail), and its results appear only as log events, not as `llm_calls` rows.

## 11. Web server (`app/web/`)

### 11.1 Endpoints (`server.py`)

| Method | Path | Login | Does |
|---|---|---|---|
| POST | `/api/login` | | Verify password, set cookie |
| POST | `/api/signup` | | Create account (country `IN`, `US`, `GB`, `OTHER`), set cookie |
| POST | `/api/logout` | | Drop the token |
| GET | `/api/me` | ✓ | Username, country, risk state, app date, real date, console URL |
| POST | `/api/date` | ✓ | Set this login's app date (`null` = real date) |
| POST | `/api/country` | ✓ | Change country |
| POST | `/api/new-session` | ✓ | Next message starts a new chat |
| POST | `/api/safe` | ✓ | "I'm safe right now": next turn may lower risk one step |
| GET | `/api/chat` | ✓ | The open chat, replayed from stored segments |
| POST | `/api/chat` | ✓ | One turn (≤ 2,000 characters) |
| GET | `/api/chats` | ✓ | Past chats list |
| GET | `/api/chats/{id}` | ✓ | One past chat, exactly as shown (404 if not yours) |
| POST | `/api/chats/{id}/continue` | ✓ | Reopen it (D53) |
| GET | `/api/data` | ✓ | Current facts + full fact history |
| GET | `/api/data/export` | ✓ | JSON download |
| POST | `/api/data/delete` | ✓ | Type your username to confirm; ends every login of that user |
| GET | `/api/observability` | ✓ | Counts, codes, timings; no text, facts or user ids (D62) |
| GET | `/api/approaches` | ✓ | Committed result files only, no LLM or database (D62) |
| GET | `/`, `/static/*` | | Page, JS, CSS; `Cache-Control: no-cache`, versioned URLs |

### 11.2 One web turn

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant S as server.py
    participant W as SessionStore
    participant P as Pipeline
    B->>S: POST /api/chat with ba_session cookie
    S->>W: token to WebSession (user, app clock, flags)
    S->>S: acquire this user's turn lock
    S->>P: handle_turn(user, text, force_new, confirmed_safe, clock of this login)
    P-->>S: Turn (route, segments, reply text)
    S->>S: reset flags, release lock
    S-->>B: user and assistant messages, day labels, tone, risk_state
    Note over S,B: any exception gives a "trouble replying" line plus the contacts footer
```

| Property | Implementation |
|---|---|
| Login | Random `secrets.token_urlsafe(32)` in an HttpOnly, SameSite=Strict cookie (`ba_session`, 12 h); sessions in memory, expire after 12 h idle |
| App clock | One `Clock` per login (`APP_TODAY_OVERRIDE` as default); date chips 10 Dec, 17 Dec, Real date |
| Concurrency | One shared `Pipeline`; one lock per user (`UserLocks`), so a user's turns and deletes never overlap and different users do not wait for each other (D65) |
| First start | Creates the schema; seeds demo users if the users table is empty |
| Escaping | All text enters the page through `textContent` or `esc()` |
| Tone | Bubble colour from the route: crisis (incl. fail-safe, info), refusal, error, coaching (`views.tone()`) |
| Turn id | The page sends a new `client_turn_id` with each send (the server makes one if the browser cannot), so the duplicate guard only catches a replay of the same request |
| Observability / Approaches | `insights.py` calls the same data functions as the console (`dashboard_data`, `approaches_data`, `journey_data`) and returns blocks (cards, tables, bars, line, pickers) |

| Tab | Sub-tabs |
|---|---|
| Observability | Cost and latency · Guardrails · Memory · Index and versions · Metric history · Recent runs |
| Approaches | Input guardrails · Output guardrails · Analyzer model · Facts · Retrieval · Replies |

## 12. Developer console (`app/ui/`)

| Tab | Shown | Source |
|---|---|---|
| Chat, My data | Always | Same pipeline, sessions and privacy code as the web app |
| Observability | Always | `dashboard.py` over `dashboard_data.py` and `eval/reports/history.csv` |
| Eval | Always | `eval/reports/latest/summary.md` |
| Guardrail Lab | `GUARDRAIL_LAB=1` | `guardrail_lab.py`: pick A to D, switch 4 layers, inspect one message (D45) |
| Approaches | `GUARDRAIL_LAB=1` | `approaches.py` over `approaches_data.py`, `journey_data.py` |

## 13. Ingestion (offline)

```mermaid
flowchart LR
    PDF["16 PDFs in data/raw<br/>scripts/download_raw.sh"] --> FP{"Fingerprint changed?<br/>(D49)"}
    FP -- "no" --> SK["Skip, PDF not read"]
    FP -- "yes" --> EX["PyMuPDF blocks per page"]
    EX --> CLN["Clean: headers, hyphens, noise"]
    CLN --> MAN["Manifest pages, doc group,<br/>audience (config/manifest.yaml)"]
    MAN --> CH["Chunk ~400 / 50 tokens,<br/>recursive, never across a page;<br/>worksheet = 1 chunk"]
    CH --> TAG{"Keyword safety tag"}
    TAG -- "flagged" --> KEEP["Stored in SQLite only:<br/>no vector, no FTS, never retrieved"]
    TAG -- "soft medication flag<br/>with --llm-safety" --> U1["Small-model second look (U1)<br/>may clear the flag"]
    TAG -- "ok" --> EMB["Embed embed_text<br/>RETRIEVAL_DOCUMENT, 768-d"]
    U1 --> EMB
    EMB --> W["Write changed chunks:<br/>SQLite + FTS5 + Chroma"]
    W --> REC["ba_index_docs record"]
    REC --> CK["--check: SQLite = FTS = Chroma,<br/>model + dimension"]
```

| Detail | Value |
|---|---|
| `embed_text` | "`<doc label>`, page N, `<heading>`" + chunk text; `text` is what the composer sees |
| Chunk id | Tied to document and page, so citations stay stable across rebuilds |
| Fingerprint | PDF sha256 + manifest entry + chunk/embedding settings + hash of the ingest code |
| Commands | `uv run python -m app.ingest.run --llm-safety` (incremental) · `--force` · `--check` |

## 14. Runtime and Docker

| Item | Value |
|---|---|
| Image | `python:3.12-slim`, uv `sync --frozen --no-dev --extra nemo` (`--build-arg EXTRAS=` drops NeMo), non-root user `app` |
| Ports | 8000 web app · 8501 developer console |
| Volumes | `ba_db` → `/app/data/app` (SQLite + Chroma) · `ba_raw` → `/app/data/raw` (PDFs) |
| Secrets | `env_file: .env`; nothing baked in |
| Healthcheck | `curl` on `:8000/` and `:8501/_stcore/health`; start period 900 s |

```mermaid
flowchart TD
    S["docker compose up"] --> P{"PDFs present?"}
    P -- "no" --> DL["download_raw.sh"] --> I
    P -- "yes" --> I{"BA index present?"}
    I -- "yes" --> INC["Incremental update + --check<br/>(warnings only)"]
    I -- "no" --> K{"GOOGLE_API_KEY set?"}
    K -- "no" --> X["Exit 2 with a clear message"]
    K -- "yes" --> B["Build index<br/>(optional INGEST_CACHE_FROM)"]
    INC --> U{"Users exist?"}
    B --> U
    U -- "no" --> SEED["app.seed --seed fixture"]
    U -- "yes" --> RUN
    SEED --> RUN["Streamlit :8501 in background,<br/>then exec uvicorn :8000"]
```

Local, without Docker: `uv run uvicorn app.web.server:app --port 8000` and `uv run streamlit run app/ui/streamlit_app.py`.

## 15. Configuration

| File | Holds |
|---|---|
| `.env` (from `.env.example`) | Key, model ids, token limits, storage paths, retrieval and memory settings, guardrail profile, log salt |
| `config/models.yaml` | Per model: thinking kind and default, JSON support, date-ranged prices |
| `config/crisis_lexicon.yaml` | L0 entries, negators, idioms |
| `config/crisis_exemplars.yaml`, `jailbreak_exemplars.yaml`, `output_exemplars.yaml` | Semantic layers: thresholds, positives, hard negatives |
| `config/crisis_contacts.yaml` | Contacts per country with `source_url`, `verified_on` |
| `config/manifest.yaml` | The 16 documents: id, label, URL, pages, group, audience |
| `config/nemo/` | NeMo rails config and prompts |
| `prompts/*.md` | `analyzer` v5 (profiles A to C), `analyzer_smart` v10, `composer` v5, `summary` v2, `judge` v1 |

| `.env` key | Shipped | Effect |
|---|---|---|
| `GUARDRAIL_PROFILE` / `GUARDRAIL_NEMO_INPUT` / `ANALYZER_TIER` | `D` / `false` / `main` | §1 |
| `HISTORY_MESSAGES` / `HISTORY_MAX_TOKENS` | 6 / 900 | Short-term window |
| `ROLLING_SUMMARY_EVERY` | 10 | Rolling note (0 = off) |
| `SESSION_GAP_MINUTES` | 30 | New chat after a gap |
| `BA_MIN_SCORE` / `BA_VARIANT` | 0.688 / dense | §8 |
| `LLM_REPLY_MAX_WORDS` | 150 | Prose limit in the composer prompt |
| `APP_TODAY_OVERRIDE` | empty | Default app date |
| `LOG_HMAC_SALT` / `LOG_CONTENT` | set / 0 | Log hashing; text only in debug |
| `GUARDRAIL_LAB` | 0 | Lab and Approaches tabs in the console |
| `WEB_CONSOLE_URL` | `http://localhost:8501` | Console link in the web sidebar |

## 16. Privacy: export and delete

| Action | What happens (`app/privacy.py`) |
|---|---|
| Export | User row (no password hash), sessions incl. summaries and rolling notes, every message with its rendered segments, every fact version; no vectors |
| Delete, step 1 | All of the user's vectors in Chroma; a failure stops before any SQL change |
| Delete, step 2 | One SQLite transaction: matching `embed_cache` rows (by message `text_hash`), facts, messages, sessions, `agent_runs`, `llm_calls`, the user row; then an `audit_log` row with counts and an HMAC user hash |
| After | `wal_checkpoint(TRUNCATE)`; `secure_delete` zeroes freed pages; the web app ends every login of that user |
| Logs | JSON lines with HMAC ids, codes and counts; message text only with `LOG_CONTENT=1` (synthetic debugging) |

## 17. Structural limits

| Limit | Why it exists |
|---|---|
| No atomic delete across SQLite and Chroma; Chroma may keep deleted vectors until it compacts | Two stores (D38) |
| `embed_cache` rows for `kb_query` / `memory_query` strings survive a delete (hash + vector, no text) | No link to a message |
| One turn at a time per user | Per-user lock (D65); locks live in one process |
| Web sessions in memory | A restart logs everyone out |
| Two processes share one Chroma folder in Docker | Web app and console in one container |
| NeMo calls are outside `llm.py` telemetry | NeMo uses its own client |

All known limits with sizes: [submission/09](submission/09_limitations.md).
