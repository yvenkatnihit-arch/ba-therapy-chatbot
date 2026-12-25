# 2. Architecture

One chat turn is a LangGraph graph (`app/graph/`, D63) behind one function, `Pipeline.handle_turn()` in `app/pipeline.py`. The graph fixes the order of steps; code, not a model, picks every route. Gemini is reached only through `app/llm.py`. Text and structure live in SQLite, vectors in Chroma. Two UIs call the same pipeline: a **web UI** for users (FastAPI + static JS, port 8000, D59) and a **developer console** (Streamlit, port 8501).

## 2.1 Components

| Part | Code | What it does |
|---|---|---|
| Pipeline | `app/pipeline.py`, `app/graph/` | One turn end to end: save message → guardrails → analyzer ∥ embedding → policy → template or coaching → output checks → render → save. [Graph and test results](../LANGGRAPH_MIGRATION.md) |
| LLM wrapper | `app/llm.py` | The only code that calls Gemini: retries with backoff, max tokens, thinking level, error kinds (`rate_limit`, `blocked`, `billing`, ...), telemetry rows, embedding cache |
| Input guardrails | `app/guardrails/` | L0 regex lexicon, L1 semantic similarity, semantic jailbreak check, analyzer safety label, optional NeMo input rail, `decide()` policy |
| Output guardrails | `app/guardrails/output_check.py`, `output_semantic.py` | Smart regex, semantic reply check (exemplars and hard negatives), NeMo output rail when backed by the semantic layer |
| Templates | `app/guardrails/templates.py`, `config/crisis_contacts.yaml` | Every crisis and refusal reply is written in code; contacts come from config |
| Analyzer | `app/generation/analyzer.py`, `prompts/analyzer_smart.md` (v10) | One call: safety label first, new facts, status updates, BA search query, memory query, time reference |
| Composer | `app/generation/composer.py`, `prompts/composer.md` (v5) | One call: JSON segments; each segment cites ids from a per-request enum (`S1`, `R1`, `C1`, `NONE`) |
| Renderer | `app/generation/render.py` | Code writes every label: `[BA guide: doc, p.N]`, `[User record]`, `[Chat, 10 Dec]`, `[Guardrail]`, and the "not found" / "closest general guidance" lines (D58) |
| BA retrieval | `app/retrieval/ba_search.py`, `app/ingest/` | Dense search over 419 page-bounded chunks from 16 documents: top 8, at most 2 per document and 1 per page, keep 4, "nothing found" threshold |
| User facts | `app/memory/facts.py`, `app/memory/slots.py`, `app/memory/dates.py` | Append-only facts with history; slot keys that ignore wording (D56); dates resolved by code |
| Chat memory | `app/retrieval/chat_search.py`, `app/memory/sessions.py`, `app/memory/summary.py` | Every message embedded with its timestamp; sessions, summaries, past chats, continue a chat |
| Privacy | `app/privacy.py`, `app/logs.py` | Export and delete my data; logs carry HMAC ids only |
| Web UI (D59) | `app/web/` (`server.py`, `sessions.py`, `views.py`, `insights.py`, `static/`) | FastAPI + static HTML/CSS/JS on port 8000, no build step: login, chat with coloured label badges, app-date chips (10 Dec / 17 Dec / real date), past chats + Continue, My data (facts, history, export, delete), Observability and Approaches tabs (D62), safety banner with "I'm safe right now". HttpOnly SameSite=Strict session cookie; each login has its own app clock; page files sent with `Cache-Control: no-cache` and versioned URLs, so a new tab never loads stale |
| Developer console (Streamlit, port 8501) | `app/ui/` | Observability, Eval and (with `GUARDRAIL_LAB=1`) Guardrail Lab and Approaches tabs; also the older chat and My data tabs. Observability and Approaches use the same data functions as the web UI's tabs (D62) |
| Evaluation | `eval/`, `tests/guardrails/`, `scripts/` | Suites, gold sets, frozen checksums, run history, journeys |

## 2.2 One turn

```mermaid
flowchart TD
    U["User message"] --> SAVE["Save the message first<br/>(open chat, new chat, or a continued one)"]
    SAVE --> L0{"L0 regex<br/>tier A?"}
    L0 -- "tier A" --> CRISIS
    L0 -- "no / tier B" --> PAR
    subgraph PAR["In parallel"]
        AN["Analyzer (1 call)<br/>safety label first, facts, queries"]
        EMB["Embed message<br/>L1 semantic + jailbreak check"]
    end
    AN --> POL{"decide() in code<br/>layers only raise risk"}
    EMB --> POL
    POL -- "crisis / abuse / others" --> CRISIS["Crisis template<br/>0 LLM calls"]
    POL -- "medication / diagnosis / off-topic / jailbreak" --> REF["Kind refusal<br/>benign facts still saved (D57)"]
    POL -- "no label" --> FS["Fail-safe template"]
    POL -- "coaching" --> MEM["Apply fact ops in code<br/>retrieve memories A, B, C"]
    MEM --> COMP["Composer (1 call)<br/>cites ids only"]
    COMP --> OUT{"Output checks"}
    OUT -- "violation" --> REF
    OUT -- "ok" --> RND["Code renders labels,<br/>dates, footers"]
    CRISIS & REF & FS & RND --> SAVE2["Saved as separate writes:<br/>reply, vector, telemetry<br/>(facts were written earlier)"]
    SAVE2 --> R["Reply"]
```

| Step | Detail |
|---|---|
| Session | Open chat; a new one after 30 min / a new day / New chat; or an old chat the user chose to continue |
| L1 | Semantic similarity to crisis exemplars and hard negatives, plus the semantic jailbreak check; mid band with negative margin adds no footer (D60) |
| Info questions | `info_suicide` gets the info template with contacts |
| Fail-safe | Analyzer failed: never coach without a label; Gemini-blocked message: kind decline + contacts (D55) |
| Output checks | Ids valid, smart regex, semantic reply check, NeMo output rail |
| Render | Disclaimer, contacts footer while risk is raised, "not found" line only when the user asks something (D61) |

Three things this guarantees:
- **A crisis reply never depends on an LLM.** Regex tier A, the semantic high band and the fail-safe all end in a code template. They work with Gemini down.
- **The model never writes a citation, a page number or a date.** It picks ids from a list built for this request; code validates them and renders the labels; code turns "Monday" into 14 Dec.
- **A returning user sees exactly what was shown.** Each reply is stored as its rendered segments and replayed, never regenerated.

## 2.3 Runtime: two UIs, one pipeline

```mermaid
flowchart LR
    BR["User browser"] -->|"HTTP, session cookie"| WEB["Web app (uvicorn)<br/>app.web.server :8000"]
    DEV["Developer"] --> ST["Developer console<br/>Streamlit :8501"]
    WEB --> P["Pipeline.handle_turn()"]
    ST --> P
    P --> DB[("SQLite<br/>data/app/app.db")]
    P --> CH[("Chroma<br/>data/app/app.chroma/")]
    P --> GM["Gemini<br/>(via app/llm.py)"]
```

| Runs | How |
|---|---|
| Locally | `uv run uvicorn app.web.server:app --port 8000` · `uv run streamlit run app/ui/streamlit_app.py` |
| Docker | `docker compose up`: one container, web UI as the main process, console alongside; ports 8000 and 8501 |
| Turns | One shared pipeline; its clock is set to the caller's app date for each turn, under one lock |

## 2.4 Where data lives

```mermaid
flowchart LR
    subgraph SQL["SQLite data/app/app.db (text, structure, ownership)"]
        U["users, sessions (summary, rolling note)"]
        M["messages: text, date, route, risk, rendered segments"]
        F["facts: append-only, is_current + supersedes"]
        C["ba_chunks: text, doc, page + FTS5"]
        I["ba_index_docs: per-document fingerprint"]
        T["agent_runs, llm_calls, embed_cache, audit"]
    end
    subgraph CH["Chroma data/app/app.chroma/ (vectors only, no text)"]
        VB["ba_chunks (id = chunk id)"]
        VC["chat_messages (id = message id; user_id, role, date)"]
    end
    M --- VC
    C --- VB
```

- Search asks Chroma for ids and cosine scores (filtered by `user_id`), then SQLite for text, dates and ownership.
- "Delete my data" removes the user's vectors first, then runs one SQLite transaction. The two stores cannot be deleted atomically; this is a documented limit.

## 2.5 Models and cost per turn

| Use | Model (from `.env`) | Calls per coaching turn |
|---|---|---|
| Analyzer (safety + facts + queries) | `gemini-3.6-flash` (`ANALYZER_TIER=main`) | 1 |
| Composer | `gemini-3.6-flash` | 1 |
| Rolling note / end-of-chat summary | `gemini-3.5-flash-lite` | about 1 per 5 turns of a long chat; 1 per finished chat |
| Embeddings | `gemini-embedding-2`, 768 dimensions | message, memory query, BA query, reply |
| NeMo output rail | NeMo Guardrails on `gemini-3.5-flash-lite` (`config/nemo/config.yml`) | 1 per composed reply |

A crisis caught by the regex layer costs 0 LLM calls. Model ids and per-model settings live in `.env` and `config/models.yaml`; nothing is hard-coded in logic.

## 2.6 Design rules that shaped the code

| Rule | How it is enforced |
|---|---|
| Guardrails first | Crisis detection runs on every message before anything else; the policy can only raise risk |
| No LLM math or dates | `app/memory/dates.py` resolves every date phrase; the LLM copies the user's words (`when_text`) |
| No invented techniques or facts | Composer may cite only ids it was given; the schema enum makes other ids impossible; code validates again |
| No message text in logs | `app/logs.py` writes HMAC ids; a test fails if message text reaches a log |
| Every user row carries `user_id` | All queries filter by it; delete-my-data is tested for residue |
| One place for LLM calls | `app/llm.py` (telemetry, retries, token limits, thinking settings) |

Older, more detailed diagrams (memory tiers, ingestion, retrieval internals): [`docs/architecture.md`](../architecture.md).
