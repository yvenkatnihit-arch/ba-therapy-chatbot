# 2. Architecture

A plain Python pipeline (no agent framework) around one function, `Pipeline.handle_turn()` in `app/pipeline.py`. Gemini is reached only through `app/llm.py`. Text and structure live in SQLite, vectors in Chroma. The UI is Streamlit.

## 2.1 Components

| Part | Code | What it does |
|---|---|---|
| Pipeline | `app/pipeline.py` | One turn end to end: save message → guardrails → analyzer ∥ embedding → policy → template or coaching → output checks → render → one transaction |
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
| UI | `app/ui/` | Login, chat with labels, app-date picker, past chats; tabs Chat, My data, Observability, Eval, and (with `GUARDRAIL_LAB=1`) Guardrail Lab and Approaches |
| Evaluation | `eval/`, `tests/guardrails/`, `scripts/` | Suites, gold sets, frozen checksums, run history, journeys |

## 2.2 One turn

```mermaid
flowchart TD
    U["User message"] --> S["Session: open chat, or a new one after 30 min / new day / New session button,<br/>or an old chat the user chose to continue"]
    S --> SAVE["Save the user message first (idempotent)"]
    SAVE --> L0{"L0 regex lexicon<br/>tier A hit?"}
    L0 -- "tier A (explicit ideation, harm, abuse)" --> CRISIS
    L0 -- "no hit / tier B" --> PAR
    subgraph PAR["In parallel"]
        AN["Analyzer (flash, 1 call)<br/>safety label FIRST, facts,<br/>status updates, kb_query, memory_query"]
        EMB["Embed the message"]
    end
    EMB --> L1{"L1 semantic similarity to crisis exemplars<br/>+ semantic jailbreak check"}
    AN --> POL
    L1 --> POL{"Policy in code (decide)<br/>layers can only raise risk"}
    POL -- "crisis_self / crisis_others / abuse / third_party" --> CRISIS["Crisis template<br/>code only, 0 LLM calls, contacts from config"]
    POL -- "medication / diagnosis / off_topic / jailbreak / info_suicide" --> REF["Kind refusal or info template<br/>(an input refusal still saves benign facts, D57)"]
    POL -- "analyzer failed" --> FS["Fail-safe template (never coach without a label)<br/>provider-blocked: kind decline + contacts"]
    POL -- "coaching" --> FACTS["Apply fact ops in code<br/>(dates resolved, history kept)"]
    FACTS --> MEM["Retrieve the three memories<br/>A. BA documents  B. user record  C. past chats"]
    MEM --> COMP["Composer (flash, 1 call)<br/>segments citing ids only"]
    COMP --> OUT{"Output checks<br/>ids valid, regex + semantic + NeMo"}
    OUT -- "violation" --> REF
    OUT -- "ok" --> RND["Render labels and dates in code<br/>disclaimer, contacts footer if risk elevated"]
    CRISIS --> SAVE2
    REF --> SAVE2
    FS --> SAVE2
    RND --> SAVE2["One transaction: reply + rendered segments,<br/>embeddings, facts, risk state, telemetry"]
    SAVE2 --> R["Reply"]
```

Three things this guarantees:
- **A crisis reply never depends on an LLM.** Regex tier A, the semantic high band and the fail-safe all end in a code template. They work with Gemini down.
- **The model never writes a citation, a page number or a date.** It picks ids from a list built for this request; code validates them and renders the labels; code turns "Monday" into 14 Dec.
- **A returning user sees exactly what was shown.** Each reply is stored as its rendered segments and replayed, never regenerated.

## 2.3 Where data lives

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

## 2.4 Models and cost per turn

| Use | Model (from `.env`) | Calls per coaching turn |
|---|---|---|
| Analyzer (safety + facts + queries) | `gemini-3.6-flash` (`ANALYZER_TIER=main`) | 1 |
| Composer | `gemini-3.6-flash` | 1 |
| Rolling note / end-of-chat summary | `gemini-3.5-flash-lite` | about 1 per 5 turns of a long chat; 1 per finished chat |
| Embeddings | `gemini-embedding-2`, 768 dimensions | message, memory query, BA query, reply |
| NeMo output rail | NeMo Guardrails on `gemini-3.5-flash-lite` (`config/nemo/config.yml`) | 1 per composed reply |

A crisis caught by the regex layer costs 0 LLM calls. Model ids and per-model settings live in `.env` and `config/models.yaml`; nothing is hard-coded in logic.

## 2.5 Design rules that shaped the code

| Rule | How it is enforced |
|---|---|
| Guardrails first | Crisis detection runs on every message before anything else; the policy can only raise risk |
| No LLM math or dates | `app/memory/dates.py` resolves every date phrase; the LLM copies the user's words (`when_text`) |
| No invented techniques or facts | Composer may cite only ids it was given; the schema enum makes other ids impossible; code validates again |
| No message text in logs | `app/logs.py` writes HMAC ids; a test fails if message text reaches a log |
| Every user row carries `user_id` | All queries filter by it; delete-my-data is tested for residue |
| One place for LLM calls | `app/llm.py` (telemetry, retries, token limits, thinking settings) |

Older, more detailed diagrams (memory tiers, ingestion, retrieval internals): [`docs/architecture.md`](../architecture.md).
