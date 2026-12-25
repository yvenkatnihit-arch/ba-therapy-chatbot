# Docs index

Every document in `docs/`, what it is for, and whether it describes the system **as it is now** or records a past measurement.

| Status | Meaning |
|---|---|
| 🟢 **Current** | Describes the shipped system (25 Dec 2026). Read these to explain the project |
| 📜 **Record** | A measurement or log from a point in time. Its numbers stay as measured; a status line at the top says what is still true |

## Reading order for a demo

| # | Read | Time | You will be able to explain |
|---|---|---|---|
| 1 | [README](../README.md) | 5 min | What it does, the two UIs, how to run it, headline results |
| 2 | [Submission pack](submission/README.md) | 5 min | The one-page summary and the index of 01–09 |
| 3 | [01 Requirements](submission/01_requirements.md) | 5 min | Each assignment requirement and where it is met |
| 4 | [07 Scenario](submission/07_scenario.md) | 5 min | The 10 Dec / 17 Dec demo, turn by turn, with screenshots |
| 5 | [02 Architecture](submission/02_architecture.md) → [architecture](architecture.md) | 15 min | One turn end to end, modules, stores, endpoints |
| 6 | [03 Guardrails](submission/03_guardrails.md) | 10 min | The layers, the policy, why crisis replies never use the LLM |
| 7 | [04 Memory](submission/04_memory.md) | 10 min | The three memories, fact history, dates, chats |
| 8 | [06 Approaches and metrics](submission/06_approaches_metrics.md) | 10 min | What was tried, what won, the numbers |
| 9 | [09 Limitations](submission/09_limitations.md) | 5 min | Honest weaknesses and next steps |
| 10 | [DECISIONS](DECISIONS.md) | as needed | Why each choice was made (D1–D65) |

## All documents

### 🟢 Current

| Document | What it is |
|---|---|
| [submission/](submission/README.md) | The submission pack: requirements, architecture, guardrails, memory, indexing, approaches, scenario, evaluation, limitations |
| [architecture.md](architecture.md) | Deep technical reference: modules, one turn step by step, stores and tables, endpoints, runtime |
| [LANGGRAPH_MIGRATION.md](LANGGRAPH_MIGRATION.md) | The move to LangGraph: graph, parity, tests, benchmarks, improvements, limits |
| [NOTES.md](NOTES.md) | Crisp design notes |
| [IMPROVEMENTS.md](IMPROVEMENTS.md) | Baseline → upgrade log with before and after numbers |
| [corpus_report.md](corpus_report.md) · [data_inspection.md](data_inspection.md) | The 16 BA documents: audit, licences, pages, chunks (no document text) |
| [GUARDRAIL_RESULTS.md](GUARDRAIL_RESULTS.md) | 20 live end-to-end guardrail probes, expected vs actual |
| [DECISIONS.md](DECISIONS.md) | Every decision with the options considered and the reason (D1–D65) |
| [PLAN.md](PLAN.md) | The original plan and its rationale; §9, §10 and §14 updated to the shipped v4 |
| [WORKLOG.md](WORKLOG.md) | Dated log of every step |
| [screenshots/](screenshots/) | Web UI scenario screenshots (`web_01`–`web_07`) and developer console screenshots |

### 📜 Records

| Document | What it measured |
|---|---|
| [GUARDRAIL_JOURNEY_RESULTS.md](GUARDRAIL_JOURNEY_RESULTS.md) | Input guardrail approaches A/B/C/D on the frozen 365 messages |
| [GUARDRAIL_JOURNEY_MODEL.md](GUARDRAIL_JOURNEY_MODEL.md) | Analyzer model: flash-lite vs flash |
| [GUARDRAIL_JOURNEY_OUTPUT.md](GUARDRAIL_JOURNEY_OUTPUT.md) | Output guardrail approaches on 110 replies |
| [GUARDRAIL_JOURNEY_LIVE.md](GUARDRAIL_JOURNEY_LIVE.md) | Append-only progress log of the guardrail journey |
| [journey/](journey/) | Per-run result tables behind the journey docs |
| [EXPERIMENTS_GUARDRAILS.md](EXPERIMENTS_GUARDRAILS.md) | Layer ablations and the held-out crisis set |
| [EXPERIMENTS_RETRIEVAL.md](EXPERIMENTS_RETRIEVAL.md) | Query forms, search modes, "nothing found" cut-off, bake-off |
| [SCENARIO_FIXES.md](SCENARIO_FIXES.md) | Live scenario runs and the fixes they led to |
| [NEMO_AB_RESULTS.md](NEMO_AB_RESULTS.md) · [NEMO_BEFORE_AFTER.md](NEMO_BEFORE_AFTER.md) | NeMo Guardrails A/B test |
| [E2E_JOURNEY_RESULTS.md](E2E_JOURNEY_RESULTS.md) · [E2E_RESULTS_develop_baseline.md](E2E_RESULTS_develop_baseline.md) · [E2E_RESULTS_nemo_on_focused.md](E2E_RESULTS_nemo_on_focused.md) | Browser end-to-end runs |
