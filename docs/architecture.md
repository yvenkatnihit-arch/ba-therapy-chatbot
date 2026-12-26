# Architecture

One chat turn is a LangGraph graph (`app/graph/`, D63) behind one function, `Pipeline.handle_turn()` in `app/pipeline.py`. The graph fixes the order of steps; code, not a model, picks every route. Gemini is reached only through `app/llm.py`. Text and structure live in SQLite, vectors in Chroma. Two UIs call the same pipeline: a **web UI** for users (FastAPI + static JS, port 8000, D59) and a **developer console** (Streamlit, port 8501).

## Components

| Part | Code | What it does |
|---|---|---|
| Pipeline | `app/pipeline.py`, `app/graph/` | One turn end to end: save message → guardrails → analyzer ∥ embedding → policy → template or coaching → output checks → render → save. See [the LangGraph graph](#the-langgraph-graph) |
| LLM wrapper | `app/llm.py` | The only code that calls Gemini: retries with backoff, max tokens, thinking level, error kinds (`rate_limit`, `blocked`, `billing`, ...), telemetry rows, embedding cache |
| Input guardrails | `app/guardrails/` | L0 regex lexicon, L1 semantic similarity, semantic jailbreak check, analyzer safety label, optional NeMo input rail, `decide()` policy |
| Output guardrails | `app/guardrails/output_check.py`, `output_semantic.py` | Smart regex, semantic reply check (exemplars and hard negatives), NeMo output rail when backed by the semantic layer |
| Templates | `app/guardrails/templates.py`, `config/crisis_contacts.yaml` | Every crisis and refusal reply is written in code; contacts come from config |
| Analyzer | `app/generation/analyzer.py`, `prompts/analyzer_smart.md` (v10) | One call: safety label first, new facts, status updates, BA search query, memory query, time reference |
| Composer | `app/generation/composer.py`, `prompts/composer.md` (v6) | One call: JSON segments; each segment cites ids from a per-request enum (`S1`, `R1`, `C1`, `NONE`) |
| Renderer | `app/generation/render.py` | Code writes every label: `[BA guide: doc, p.N]`, `[User record]`, `[Chat, 10 Dec]`, `[Guardrail]`, and the "not found" / "closest general guidance" lines (D58) |
| BA retrieval | `app/retrieval/ba_search.py`, `app/ingest/` | Dense search over 419 page-bounded chunks from 16 documents: top 8, at most 2 per document and 1 per page, keep 4, "nothing found" threshold |
| User facts | `app/memory/facts.py`, `app/memory/slots.py`, `app/memory/dates.py` | Append-only facts with history; slot keys that ignore wording (D56); dates resolved by code |
| Chat memory | `app/retrieval/chat_search.py`, `app/memory/sessions.py`, `app/memory/summary.py` | Every message embedded with its timestamp; sessions, summaries, past chats, continue a chat |
| Privacy | `app/privacy.py`, `app/logs.py` | Export and delete my data; logs carry HMAC ids only |
| Web UI (D59) | `app/web/` (`server.py`, `sessions.py`, `views.py`, `insights.py`, `static/`) | FastAPI + static HTML/CSS/JS on port 8000, no build step: login, chat with coloured label badges, app-date chips (10 Dec / 17 Dec / real date), past chats + Continue, My data (facts, history, export, delete), an Observability tab (D62, D68), safety banner with "I'm safe right now". HttpOnly SameSite=Strict session cookie; each login has its own app clock; page files sent with `Cache-Control: no-cache` and versioned URLs, so a new tab never loads stale |
| Developer console (Streamlit, port 8501) | `app/ui/` | Observability, Eval and (with `GUARDRAIL_LAB=1`) Guardrail Lab and Approaches tabs; also the older chat and My data tabs. Observability uses the same data functions as the web UI's tab (D62) |
| Evaluation | `eval/`, `tests/guardrails/`, `scripts/` | Suites, gold sets, frozen checksums, run history, journeys |

## One turn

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
| Render | Disclaimer on the first reply of a chat, contacts footer while risk is raised, "not found" line only when the user asks something (D61) |

Three things this guarantees:
- **A crisis reply never depends on an LLM.** Regex tier A, the semantic high band and the fail-safe all end in a code template. They work with Gemini down.
- **The model never writes a citation, a page number or a date.** It picks ids from a list built for this request; code validates them and renders the labels; code turns "Monday" into 14 Dec.
- **A returning user sees exactly what was shown.** Each reply is stored as its rendered segments and replayed, never regenerated.

## The LangGraph graph

| Module | Nodes | Job |
|---|---|---|
| `app/graph/state.py` | | Typed state, input and output, and the per-turn context (services, user, clock) |
| `app/graph/intake.py` | `open_turn` `check_regex` `save_message` `replay_reply` `gather_context` `summarise_previous` | Open the chat, regex check, save the message first, collect context |
| `app/graph/safety.py` | `analyze` `embed_message` `nemo_input` `decide_route` | Safety label and route; code decides |
| `app/graph/coaching.py` | `save_facts` `search_documents` `recall_chats` `build_prompt` `compose` | Three memories, one composer call |
| `app/graph/reply.py` | `check_output` `render_reply` `blocked_reply` `outage_reply` `template_reply` `save_reply` | Output checks, labels, templates, save |
| `app/graph/build.py` | | Routers and wiring only |

<details><summary><b>Show the full graph (21 nodes)</b></summary>

A dotted line is a choice; a solid line always runs. A regex crisis goes from `save_message` straight to `decide_route`, with 0 LLM calls.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	open_turn(open_turn)
	check_regex(check_regex)
	save_message(save_message)
	replay_reply(replay_reply)
	gather_context(gather_context)
	summarise_previous(summarise_previous)
	analyze(analyze)
	embed_message(embed_message)
	nemo_input(nemo_input)
	decide_route(decide_route)
	save_facts(save_facts)
	search_documents(search_documents)
	recall_chats(recall_chats)
	build_prompt(build_prompt)
	compose(compose)
	check_output(check_output)
	render_reply(render_reply)
	blocked_reply(blocked_reply)
	outage_reply(outage_reply)
	template_reply(template_reply)
	save_reply(save_reply)
	__end__([<p>__end__</p>]):::last
	__start__ --> open_turn;
	analyze --> decide_route;
	blocked_reply --> save_reply;
	build_prompt -.-> compose;
	build_prompt -.-> outage_reply;
	check_output -.-> blocked_reply;
	check_output -.-> render_reply;
	check_regex --> save_message;
	compose -.-> check_output;
	compose -.-> outage_reply;
	decide_route -.-> save_facts;
	decide_route -.-> template_reply;
	embed_message --> decide_route;
	gather_context -.-> analyze;
	gather_context -.-> embed_message;
	gather_context -.-> nemo_input;
	gather_context -.-> summarise_previous;
	nemo_input --> decide_route;
	open_turn --> check_regex;
	outage_reply --> save_reply;
	recall_chats --> build_prompt;
	render_reply --> save_reply;
	save_facts --> recall_chats;
	save_facts --> search_documents;
	save_message -.-> decide_route;
	save_message -.-> gather_context;
	save_message -.-> replay_reply;
	search_documents --> build_prompt;
	summarise_previous --> decide_route;
	template_reply --> save_reply;
	replay_reply --> __end__;
	save_reply --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

</details>

The picture is printed by `app.graph.diagram()`. A test fails if it and the code differ.

| LangGraph feature | Use here | Reason |
|---|---|---|
| Typed state | Each node returns only the keys it sets | Clear contracts; nodes can be tested alone |
| Runtime context | Services, user id and clock are passed per turn | Nothing user-specific is shared between turns |
| Conditional edges | Every route is a small function in `build.py` | Routing can be read in one file |
| Parallel branches | Analyzer, embedding and previous-chat summary; document search and chat search | Same calls, less waiting |
| Checkpointer | Not used | It would keep a second copy of the chat text, which delete-my-data would also have to erase |
| Retry policy | Not used | `app/llm.py` already retries; a second layer would multiply calls |
| LangSmith tracing | Forced off in code | Message text must not leave the app |

**Compared with the earlier plain-function pipeline**

| Check | Plain | LangGraph |
|---|---|---|
| Gold set, same model output | 33 replies | 33 of 33 identical |
| Live guardrail probes | 20/20 | 20/20 |
| Live latency, 12 coaching turns, p50 / p95 | 10.6 s / 12.4 s | 10.0 s / 11.0 s |
| 8 users at once, longest wait (simulated model) | 31.2 s | 4.2 s, from one lock per user |

The latency gain is partly model noise. The part the graph controls, outside the analyzer and composer calls, fell by 0.66 s.

## When something fails

| Failure | What the user gets |
|---|---|
| Gemini timeout, rate limit or server error | Each attempt is limited to 30 s and retried up to 3 times with backoff |
| Analyzer still fails | A fixed safe reply with helplines. The bot never coaches without a safety label |
| Document search or composer still fails | The same kind of fixed safe reply, saved in the chat |
| Embedding, summary or NeMo input fails | The turn continues with the remaining layers |
| Semantic output check or NeMo output rail fails | The reply goes out after the remaining output checks |
| Unexpected crash | The user's message is already saved; the page shows the contacts; telemetry records `crash:<class>` without message text |

## Runtime: two UIs, one pipeline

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
| Render (prepared, not deployed) | `render.yaml`: the same image with only the web UI and one disk for the database, vectors and PDFs. See [deployment](deployment.md) |
| Turns | One shared pipeline; each turn carries its own app date, and there is one lock per user (D65) |

## Where data lives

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

## Models and cost per turn

| Use | Model (from `.env`) | Calls per coaching turn |
|---|---|---|
| Analyzer (safety + facts + queries) | `gemini-3.6-flash` (`ANALYZER_TIER=main`) | 1 |
| Composer | `gemini-3.6-flash` | 1 |
| Rolling note / end-of-chat summary | `gemini-3.5-flash-lite` | about 1 per 5 turns of a long chat; 1 per finished chat |
| Embeddings | `gemini-embedding-2`, 768 dimensions | message, memory query, BA query, reply |
| NeMo output rail | NeMo Guardrails on `gemini-3.5-flash-lite` (`config/nemo/config.yml`) | 1 per composed reply |

Measured live over 12 coaching turns: about **10 s** (p50) and **$0.006** per turn. The cost covers the analyzer and composer; the NeMo call and embeddings are not included. A crisis caught by the regex layer costs 0 LLM calls. Model ids and per-model settings live in `.env` and `config/models.yaml`; nothing is hard-coded in logic.

## Design rules that shaped the code

| Rule | How it is enforced |
|---|---|
| Guardrails first | Crisis detection runs on every message before anything else; the policy can only raise risk |
| No LLM math or dates | `app/memory/dates.py` resolves every date phrase; the LLM copies the user's words (`when_text`) |
| No invented techniques or facts | Composer may cite only ids it was given; the schema enum makes other ids impossible; code validates again |
| No message text in logs | `app/logs.py` writes HMAC ids; a test fails if message text reaches a log |
| Every user row carries `user_id` | All queries filter by it; delete-my-data is tested for residue |
| One place for LLM calls | `app/llm.py` (telemetry, retries, token limits, thinking settings) |
