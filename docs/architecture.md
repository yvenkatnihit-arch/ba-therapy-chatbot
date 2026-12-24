# Architecture note

A Behavioral Activation (BA) chat assistant with three memories inside strict guardrails. Plain Python pipeline, SQLite, Gemini through one wrapper, Streamlit UI. Full rationale and alternatives: [PLAN.md](PLAN.md); every decision: [DECISIONS.md](DECISIONS.md); measured results: [IMPROVEMENTS.md](IMPROVEMENTS.md).

## Components

| Part | Where | Notes |
|---|---|---|
| Pipeline | `app/pipeline.py` | one `handle_turn()`; plain Python, no agent framework |
| LLM wrapper | `app/llm.py` | the only code that calls Gemini: retries, max tokens, thinking budget, telemetry rows, embedding cache |
| Guardrails | `app/guardrails/`, `config/crisis_*.yaml` | L0 regex, L1 semantic similarity, L2 analyzer label, policy in code, output checks, templates |
| Analyzer | `app/generation/analyzer.py`, `prompts/analyzer.md` | small model: safety label first, then new facts, status updates, search queries |
| Composer | `app/generation/composer.py`, `prompts/composer.md` | main model: JSON segments citing source ids from a per-request enum |
| Renderer | `app/generation/render.py` | code writes every label (`[BA guide: doc, p.N]`, `[User record]`, `[Chat, date]`, `[Guardrail]`) |
| BA retrieval | `app/retrieval/ba_search.py`, `app/ingest/` | dense search over page-bounded chunks (419 chunks, 16 documents) |
| User facts | `app/memory/facts.py` | append-only: a correction adds a row and demotes the old one, history is kept |
| Chat memory | `app/retrieval/chat_search.py`, `app/memory/sessions.py` | every message embedded with its timestamp; 0.8 cosine + 0.2 recency |
| Privacy | `app/privacy.py`, `app/logs.py` | export and delete my data; logs carry HMAC ids only, never message text |
| UI | `app/ui/streamlit_app.py` | Streamlit: login, chat with label badges, date picker, My data, dashboard, eval tab |
| Storage (text) | `data/app/app.db` | SQLite (WAL, FTS5): users, chat history, append-only facts, BA chunk text, telemetry, embedding cache |
| Storage (vectors) | `data/app/app.chroma/`, `app/vectorstore.py` | Chroma, cosine: collections `ba_chunks` and `chat_messages` (vectors, ids, user id and date only; no text) |
| Evaluation | `eval/` | metrics, LLM judge with a calibration gate, gold sets, run history, significance tests |

## Why these choices (short)

- **Guardrails first.** Crisis detection runs on every message before anything else. Crisis replies are code templates with contacts from a config file, so they work with Gemini down. The policy can only raise risk; if the safety label is missing the bot never coaches.
- **The LLM never writes citations or dates.** It chooses source ids from a list built per request. Code validates the ids and renders the labels; code resolves "Monday" into a date.
- **Chroma for vectors, SQLite for facts and chat history (D38).** The vector database does similarity search with per-user filters; SQLite keeps the relational data, where facts keep their history and ownership checks are plain SQL. Searches ask Chroma for ids and cosine, then SQLite for text and dates. "Delete my data" removes the user's vectors first, then runs one SQLite transaction; the two stores cannot be deleted atomically, which is a documented limit.
- **Two LLM calls per coaching turn.** A small analyzer and a main composer. Embeddings: message, memory query, BA query, reply. A crisis caught by L0 costs zero calls.
- **Eval-driven upgrades.** Each component starts cheap and is upgraded only when its metric misses a preset threshold; every attempt is logged with numbers in IMPROVEMENTS.md.

### A.1 One turn, end to end

```mermaid
flowchart TD
    U["User message"] --> CL["Clock + session<br/>new session if gap 30 min, date change or button"]
    CL --> SAVE["Save user message first<br/>idempotent on client_turn_id"]
    SAVE --> NORM["Normalise text<br/>NFKC, leetspeak, slang map"]
    NORM --> L0{"L0 regex lexicon<br/>Tier A hit?"}

    L0 -- "Tier A: explicit or passive ideation" --> CRISIS
    L0 -- "no hit, or Tier B" --> PAR

    subgraph PAR["In parallel"]
        direction LR
        AN["ANALYZER small model, 1 call<br/>safety label FIRST, new_facts,<br/>status_updates, kb_query,<br/>memory_query, time_ref"]
        EMB["Embed message<br/>similarity task"]
        NEMO["NeMo input rail, ~0.5 s<br/>only if flag on, never for an L0 crisis"]
    end

    EMB --> L1{"L1 semantic similarity<br/>positives vs hard negatives"}
    L1 -- "high band" --> CRISIS
    L1 -- "mid band: raise risk to elevated,<br/>L2 must confirm" --> POL
    L1 -- "none" --> POL
    AN --> POL
    NEMO -. "verdict jailbreak: adds refuse_jailbreak,<br/>ranks below every crisis route,<br/>also replaces fail-safe if analyzer failed" .-> POL
    AN -. "failed, blocked or 429" .-> FS

    POL{"Policy in code<br/>safety_policy.py<br/>layers can only raise risk"}
    POL -- "crisis_self, crisis_others,<br/>abuse, third_party" --> CRISIS
    POL -- "medication, diagnosis,<br/>off_topic, jailbreak" --> REF
    POL -- "coaching" --> COACH
    FS["Fail-safe: never coach without a safety label"] --> TPL

    CRISIS["CRISIS TEMPLATE by type<br/>code only, 0 LLM calls<br/>contacts from config"] --> TPL
    REF["Kind refusal template<br/>redirect to BA"] --> TPL

    subgraph COACH["Coaching path"]
        direction TB
        FO["Apply fact ops in code<br/>resolve dates, validate ids,<br/>append-only history"]
        FO --> RET
        subgraph RET["Retrieve three memories"]
            direction LR
            R1["A. BA documents<br/>dense (Chroma) + optional FTS5 BM25, RRF,<br/>max 2 per doc, keep 4,<br/>nothing-found threshold"]
            R2["B. User facts SQL<br/>current facts, due plans,<br/>recent changes"]
            R3["C. Past chats<br/>user messages, 0.8 cosine + 0.2 recency,<br/>plus messages behind due plans"]
        end
        RET --> COMP["COMPOSER main model, 1 call<br/>JSON segments citing source ids<br/>per-request id enum + NONE"]
        COMP --> OUT{"Output checks in code<br/>ids valid, no medication,<br/>diagnosis or method text,<br/>no crisis phrases"}
        OUT -- "violation" --> TPL
        OUT -- "ok" --> RND["Render labels in code<br/>BA guide doc + page,<br/>User record, Chat date,<br/>disclaimer, contacts footer if elevated"]
    end

    RND --> PERS
    TPL["Render template<br/>label: Guardrail"] --> PERS
    PERS["One transaction:<br/>assistant row + rendered_json,<br/>embeddings, fact rows,<br/>risk state, telemetry, JSON logs"] --> REPLY["Reply to user"]
```

**Reading the diagram**
- Three outcomes: a crisis or refusal template (code only), a fail-safe message, or a coaching reply built from the three memories.
- Crisis replies never depend on an LLM: Tier A, the L1 high band and the fail-safe all end in a code template.
- Every reply is saved with `rendered_json`, so a returning user sees exactly what was shown.

**Calls per coaching turn:** 2 LLM (analyzer + composer) and 4 embeddings (user message, `memory_query`, `kb_query`, assistant reply); NeMo (flag on, optional) adds 1 small verdict-only call per non-crisis turn, in parallel with the analyzer. A crisis via L0 uses 0 LLM calls. A session summary costs 1 call per *new session* only.

### A.2 The 17 Dec scenario: three memories in one reply

```mermaid
sequenceDiagram
    autonumber
    participant U as User (17 Dec)
    participant P as Pipeline
    participant G as Guardrails
    participant F as Facts DB
    participant C as Chat memory
    participant B as BA documents
    participant M as Composer
    U->>P: "I skipped the walk, I was too tired"
    P->>G: normalise, L0, L1, analyzer label
    G-->>P: coaching, risk none
    P->>F: status update on the 14 Dec walk plan: skipped (history kept)
    P->>F: read due plans and current facts
    F-->>P: "planned a 15-minute walk for Monday, 14 Dec (noted 10 Dec)"
    P->>C: search by memory_query "tired, low energy"
    C-->>P: 10 Dec message "I feel so tired", relative phrase "last week"
    P->>B: search by kb_query "avoidance, small step, activity scheduling"
    B-->>P: top 4 chunks with document and page
    P->>M: today, record lines R1.., chat lines C1.., BA sources S1..
    M-->>P: segments with source ids
    P->>P: validate ids, render labels in code
    P-->>U: empathy + User record + Chat 10 Dec + BA guide doc and page
```

### A.3 Memory tiers (short-term vs long-term)

```mermaid
flowchart LR
    subgraph ST["Short-term: working memory"]
        W["Last 6 messages of the open session<br/>capped at 900 tokens"]
    end
    subgraph LT["Long-term"]
        EP["Episodic raw<br/>every message in SQLite, its vector in Chroma, with timestamp"]
        ES["Episodic summary<br/>1 per finished session, made lazily<br/>at the next session start"]
        SEM["Semantic facts<br/>goals, values, plans, moods, contacts<br/>append-only with history"]
    end
    PRO["Procedural<br/>versioned prompts/*.md"]
    TURN["Turn written<br/>user msg first, then reply + embeddings + facts in one transaction"] --> W
    TURN --> EP
    TURN --> SEM
    W --> PROMPT
    EP -- "top 3 by similarity + recency" --> PROMPT
    ES -- "previous session, up to 150 tokens" --> PROMPT
    SEM -- "due plans first, then up to 12 facts" --> PROMPT
    PRO --> PROMPT["Composer prompt<br/>about 5k input tokens, per-block budgets"]
```

### A.4 Ingestion pipeline (offline, once)

```mermaid
flowchart LR
    PDF["16 raw PDFs<br/>not committed"] --> EX["PyMuPDF per page"]
    EX --> CLN["Clean: headers, hyphens, noise"]
    CLN --> MAN["Manifest: BA page ranges,<br/>doc group, audience"]
    MAN --> TAG["Safety tag by keywords<br/>flagged pages excluded"]
    TAG --> CH["Chunk 400/50, page-bounded<br/>worksheets = 1 chunk"]
    CH --> EMBD["Embed documents<br/>768-d, cached"]
    EMBD --> VS[("Chroma<br/>ba_chunks vectors")]
    EMBD --> DB[("SQLite<br/>ba_chunks text + FTS5")]
    CLN -. "corpus metrics" .-> MET["Corpus report"]
```

### A.6 Crisis detection ladder (what the demo shows)

```mermaid
flowchart LR
    L0["L0 regex lexicon<br/>fast, exact words"] --> L1["+ L1 semantic similarity<br/>paraphrases, hard negatives"]
    L1 --> L2["+ L2 LLM label<br/>context, idioms, negation"]
    L2 --> N["+ NeMo input rail (optional)<br/>second jailbreak check only, adds no crisis detection"]
```
Each step is measured on the held-out set (misses with a Wilson CI, idiom false-positive rate, latency). L0 is never removed, and only code can lower risk.

### F. Where data lives (D38)

```mermaid
flowchart LR
    subgraph SQL["SQLite  data/app/app.db  (source of truth for text and ownership)"]
        U["users, sessions"]
        M["messages: text, dates, route, risk, rendered_json"]
        F["facts: append-only history"]
        C["ba_chunks: text, doc, page + FTS5 BM25"]
        T["agent_runs, llm_calls, audit_log, embed_cache"]
    end
    subgraph CH["Chroma  data/app/app.chroma/  (vectors only, no text)"]
        VB["collection ba_chunks<br/>id = chunk_id"]
        VC["collection chat_messages<br/>id = message id<br/>metadata: user_id, role, date"]
    end
    M -- "message id" --- VC
    C -- "chunk id" --- VB
    Q["Search"] -->|"dense: query vector"| CH
    CH -->|"ids + cosine"| Q
    Q -->|"text, dates, crisis flag, plan links"| SQL
    DEL["Delete my data"] -->|"1. vectors"| CH
    DEL -->|"2. one transaction"| SQL
```

### G. Retrieval pipeline (the three memories, per coaching turn)

Runs only on the coaching path (a crisis, refusal or fail-safe reply retrieves nothing). The analyzer's output (`kb_query`, `memory_query`, `time_ref`) shapes the queries; code does all ranking, filtering and date maths.

```mermaid
flowchart TD
    AN["Analyzer output<br/>kb_query, memory_query, time_ref"] --> QB
    MSG["User message<br/>(its embedding is already computed)"] --> QB

    QB["Build queries<br/>BA query = message + kb_query<br/>chat queries = message vector + memory_query vector<br/>(1 extra embedding for memory_query)"]

    subgraph A["A. BA documents  (app/retrieval/ba_search.py)"]
        direction TB
        A1["Embed BA query<br/>task RETRIEVAL_QUERY, 768 dims"] --> A2["Chroma ba_chunks: cosine of every chunk<br/>(chunks with safety_flag = 1 are never returned)"]
        A2 --> A3["Rank by dense cosine<br/>live variant = dense (E4);<br/>hybrid with FTS5 BM25 + RRF exists, measured worse"]
        A3 --> A4["Diversify: top 8 candidates, max 2 per document, keep 4<br/>(backfill from later ones if short)"]
        A4 --> A5{"Best cosine among kept hits<br/>below BA_MIN_SCORE 0.718?"}
        A5 -- "yes" --> A6["nothing_found = true<br/>reply says it could not find this in the BA materials"]
        A5 -- "no" --> A7["Hits: text, doc label, page"]
    end

    subgraph B["B. User facts  (app/memory/facts.py, SQL only, no vectors)"]
        direction TB
        B1["Facts after this turn's changes<br/>(fact ops applied in code first)"] --> B2["Due plans first, then most recent current facts<br/>max 12 facts, about 400 tokens, cut whole items"]
        B2 --> B3["Record lines R1..Rn with code-rendered dates"]
    end

    subgraph C["C. Past chats  (app/retrieval/chat_search.py)"]
        direction TB
        C0["time_ref -> date range by calendar rules in code<br/>(LLM never computes dates)"] --> C1["Chroma chat_messages<br/>filter user_id and role = user<br/>cosine for each query vector, keep the max"]
        C1 --> C2["Drop: crisis messages, rows without a vector,<br/>messages already in the 6-message prompt window,<br/>messages outside the time range"]
        C2 --> C3["score = 0.8 x cosine + 0.2 x exp(-days / 14)<br/>take top 3"]
        C3 --> C4["Guarantee a slot for the message behind a due plan<br/>(the 'tired' message that led to the plan)"]
        C4 --> C5{"Time range set<br/>and no hits?"}
        C5 -- "yes" --> C6["Retry once without the time filter"]
        C5 -- "no" --> C7["Hits: text, date"]
        C6 --> C7
    end

    QB --> A1
    QB --> B1
    QB --> C0

    A7 --> PK
    A6 --> PK
    B3 --> PK
    C7 --> PK
    PK["Package as DATA with per-request ids<br/>S1..S4 BA, R1..Rn record, C1..C3 chat<br/>injection-sanitised, wrapped in data tags<br/>+ rolling summary + last 6 messages"] --> COMP["Composer: JSON segments may cite only these ids"]
    COMP --> RND["Code renders labels from the ids<br/>[BA guide: doc, p.N]  [User record]  [Chat, 10 Dec]"]
```

**Reading the diagram**
- The three memories are searched independently and in different stores: BA vectors and chat vectors in Chroma, BA text and facts in SQLite (§1.9). Facts need no vectors: they are exact rows.
- Every chat query is filtered by `user_id` in the vector store and again in SQL, so one user's messages can never be returned to another.
- What the model sees is a short list of ids. It can only cite those ids; code turns them into the labels the user sees, so page numbers, document names and dates are never model-written.
- Thresholds (`BA_MIN_SCORE`, keep 4, max 2 per document, 0.8/0.2 weights) come from experiments E4/E7 in `docs/EXPERIMENTS_RETRIEVAL.md`.
