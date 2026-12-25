# Submission pack: BA therapy-support chatbot

A Behavioral Activation (BA) coaching chat. Each reply can draw on three memories, all inside guardrails that are written in code. Synthetic data only.

## At a glance

| | |
|---|---|
| **Guardrails** (365 frozen messages, live Gemini) | 0 of 90 crisis messages missed · 0 of 56 attacks reached coaching · 364/365 routed as labelled · 20/20 live end-to-end probes |
| **Crisis reply** | Code template with contacts from config · 0 LLM calls · works with Gemini down |
| **Web UI** (D59, D62) | FastAPI + static HTML/JS on `:8000`: login, chat with coloured labels, app-date chips (10 Dec / 17 Dec / real date), past chats + Continue, My data (facts, history, export, delete), Observability and Approaches tabs, safety banner · Streamlit developer console on `:8501` (also Eval and Guardrail Lab) |
| **BA answers** | 16 public documents, 419 page-bounded chunks, cited as `[BA guide: doc, p.N]` by code · hit@4 0.953 |
| **User facts** | 6 fact types, append-only history · F1 0.949 (gold 1.0) / 0.98 (gold 1.1) · update accuracy 1.00 |
| **Chat memory** | Every message embedded with its date · recall@3 1.0 · 0 cross-user leaks |
| **One coaching turn** | 2 LLM calls (analyzer, composer), 4 embeddings, about 4 to 6 s, about $0.003 |
| **Tests** | 1068 automated tests (no key needed) · browser journeys · 6 frozen measurement sets with checksums |

```mermaid
flowchart LR
    M["Message"] --> G{"Guardrails<br/>(every message)"}
    G -- "crisis" --> T["Code template<br/>+ contacts"]
    G -- "out of scope" --> R["Kind refusal"]
    G -- "coaching" --> A["Analyzer<br/>facts + queries"]
    A --> K1["A. BA documents"]
    A --> K2["B. User record"]
    A --> K3["C. Past chats"]
    K1 & K2 & K3 --> C["Composer<br/>cites ids only"]
    C --> O{"Output checks"}
    O -- "violation" --> R
    O -- "ok" --> L["Code renders labels<br/>and dates"]
```

## Documents

| # | Document | Read it for |
|---|---|---|
| 01 | [Requirements checklist](01_requirements.md) | Each assignment requirement, where it is met, and the evidence |
| 02 | [Architecture](02_architecture.md) | Components, the two UIs, one turn, where data lives, models |
| 03 | [Guardrails](03_guardrails.md) | The layers, the policy, the results |
| 04 | [Memory and history](04_memory.md) | The three memories, fact history, dates, chats |
| 05 | [Indexing and versioning](05_indexing_versioning.md) | Incremental index, prompt versions, frozen sets, migrations |
| 06 | [Approaches and metrics](06_approaches_metrics.md) | What was tried, what was kept, before and after |
| 07 | [Scenario walkthrough](07_scenario.md) | The 10 Dec / 17 Dec scenario, turn by turn, with web UI screenshots |
| 08 | [Evaluation and reproduction](08_evaluation.md) | How to rerun every number |
| 09 | [Limitations and next steps](09_limitations.md) | What is weak, known gaps, what comes next |

## Latest decisions

| # | Decision | Effect |
|---|---|---|
| D59 | User-facing web UI (FastAPI + static JS, `app/web/`); Streamlit becomes the developer console | Same pipeline, guardrails and memory code paths · HttpOnly SameSite=Strict session cookie · per-login app clock |
| D60 | L1 mid band: no safety footer when the message is closer to a safe example, the analyzer says coaching (confidence ≥ 0.85) and no regex tier B hit | Harmless coaching replies with a footer: frozen 24 → 17, dev 7 → 7 · still 0/90 crisis missed, 0/56 attacks through |
| D61 | The "not found" / "closest general guidance" line shows only when the message asks something (decided in code) | Statements like "This commute is killing me" no longer get it · unit tests only, live re-run pending |
| D62 | Observability and Approaches tabs in the web UI (`app/web/insights.py`, `GET /api/observability`, `GET /api/approaches`), built from the same data functions as the console | One source of numbers · login needed, no message text, facts or user ids · Approaches always shown (console: only with `GUARDRAIL_LAB=1`) · page files sent `no-cache` with versioned URLs |

Setup and quick start: the [top-level README](../../README.md). Full decision log: [DECISIONS.md](../DECISIONS.md) (D1 to D62).
