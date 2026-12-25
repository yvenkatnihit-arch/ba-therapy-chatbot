# LangGraph migration

Each chat turn now runs as a LangGraph graph (`app/graph/`). Prompts, guardrails, models, stores, API and both UIs are the same as before. Branch `feature/langgraph-migration`, based on `e1ddd92`. Decisions: D63, D64, D65 in [DECISIONS.md](DECISIONS.md).

## At a glance

| Question | Answer | Evidence |
|---|---|---|
| Does it behave the same? | Yes: same prompts, replies, database rows and vectors on every tested path, apart from the listed improvements | 50 parity tests, old and new engine side by side |
| Same answers on the gold set? | 33 of 33 replies identical when both engines get the same model output | `eval/reports/langgraph_gold.json` |
| Guardrails | 20/20 live probes on both engines | `eval/reports/langgraph_live.json` |
| Speed (live, 12 pairs) | p50 10.6 s → 10.0 s; 0.66 s saved per turn outside the two LLM calls | same report |
| 8 people sending at once | Longest wait 31.2 s → 4.2 s | `eval/reports/langgraph_local.json` |
| Calls and cost | Same calls, same prompts; cost per turn unchanged within model noise | same reports |
| New dependencies | `langgraph` 1.3 and 14 packages it brings; no existing version changed | `uv.lock` |

## 1. What changed and what did not

| Changed | Not changed |
|---|---|
| Orchestration: `Pipeline.handle_turn()` runs a compiled graph instead of one long function | Prompts, prompt versions, models, thinking settings |
| `app/pipeline.py` keeps only the shared services (guardrail indexes, NeMo adapter, search) | Guardrail layers, policy, thresholds, templates, contacts |
| Web server: one lock per user instead of one for everyone; the date travels with the turn | HTTP endpoints, request and response shapes, page, console |
| Seven improvements (section 4) | SQLite schema, Chroma collections, index versions, memory rules, eval suites |

## 2. The graph

| Module | Nodes | Job |
|---|---|---|
| `app/graph/state.py` | | State, input, output, and the per-turn context (services, user, clock) |
| `app/graph/intake.py` | `open_turn` `check_regex` `save_message` `replay_reply` `gather_context` `summarise_previous` | Chat, regex check, save first, context |
| `app/graph/safety.py` | `analyze` `embed_message` `nemo_input` `decide_route` | Safety label and route; code decides |
| `app/graph/coaching.py` | `save_facts` `search_documents` `recall_chats` `build_prompt` `compose` | Three memories, one composer call |
| `app/graph/reply.py` | `check_output` `render_reply` `blocked_reply` `outage_reply` `template_reply` `save_reply` | Output checks, labels, templates, save |
| `app/graph/build.py` | | Routers and wiring only |

A dotted line is a choice; a solid line always runs. A regex crisis goes from `save_message` straight to `decide_route`: 0 LLM calls, as before.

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

Printed by `app.graph.diagram()`; a test fails if this picture and the code differ.

### How LangGraph is used

| Feature | Use here | Reason |
|---|---|---|
| Typed state with separate input and output | Each node returns only the keys it sets | Clear contracts; nodes can be tested alone |
| Runtime context | Services, user id and clock are passed per turn | Nothing user-specific is shared between turns |
| Conditional edges | Every route is a small function in `build.py` | Guardrail routing can be read in one file |
| Parallel branches | Analyzer ∥ embedding ∥ NeMo input ∥ previous-chat summary; document search ∥ chat search | Same calls, less waiting |
| Checkpointer | **Not used** | It would store a second copy of the chat text, which delete-my-data would also have to erase. A turn is one short request with no pause to resume |
| Retry policy | **Not used** | `app/llm.py` already retries with backoff; a second layer would multiply calls |
| LangSmith tracing | **Forced off in code** | Message text must not leave the app, even if tracing variables are set on the machine |

## 3. Tests

| Check | Result |
|---|---|
| Baseline before any change | 996 passed, 1 skipped |
| After the migration | 1067 passed, 1 skipped |
| Existing tests edited | 1 line (a test double accepts the new optional `conn` argument) |
| Parity: old engine (exact copy of `e1ddd92`) and graph on the same chats | 50 tests: all routes, failures, profiles A to D, NeMo on, three country settings |
| What parity compares | Prompts sent, embeddings, NeMo calls, reply, debug data, log events, every database row and vector |
| Can the parity tests fail? | 7 bugs planted on purpose, 7 caught |
| Live web app over HTTP | 18/18: assignment scenario, refusals, crisis lock and unlock, past chats, export, delete, 4 users at once on different dates |
| Browser | Web app 7/7, developer console 9/9, no page errors |
| Docker | Documented `docker compose` setup, image built from this branch: both UIs healthy; coaching with citations, refusal, crisis template, delete, 3 users at once; NeMo rail answering |

## 4. Improvements (deliberate differences)

| # | Before | Now | Decision |
|---|---|---|---|
| 1 | From the second message after a start, the semantic output check used a closed database connection and was skipped; NeMo's verdict could then not be confirmed either. The ID and regex output checks still ran | Uses the current turn's connection, so it runs on every reply | D64 |
| 2 | An embedding outage on the very first message switched the semantic layers off until a restart | They recover on the next message | D64 |
| 3 | A fail-safe reply showed the helpline contacts twice | Once | D64 |
| 4 | A document-search outage crashed the turn, with no reply saved | A saved fail-safe reply; `error_type = retrieval:<kind>` | D64 |
| 5 | A crashed turn left no trace in Observability | Recorded as `crash:<class name>`, no message text | D64 |
| 6 | One lock for all users | One lock per user, one clock per turn | D65 |
| 7 | No time limit on Gemini calls: a stuck connection blocked the chat for good | 30 s per attempt, then the usual retries and the fail-safe reply. The slowest real call so far took 6.3 s | D64 |

## 5. Benchmarks

### Live Gemini (12 coaching turns per engine, alternating)

| Metric | Plain pipeline | LangGraph | Reading |
|---|---|---|---|
| Latency p50 | 10.63 s | 9.95 s | Faster; part of this is Gemini noise |
| Latency p95 | 12.37 s | 11.00 s | 12 turns, so indicative only |
| Time outside the analyzer and composer calls, p50 | 4.46 s | 3.62 s | The part this migration can change; faster in 11 of 12 pairs |
| LLM calls per turn | 2 | 2 | Same |
| Embedding calls per turn | 2.83 | 2.92 | Same code; depends on what the analyzer asks for |
| Tokens in / out / thinking | 4361 / 325 / 516 | 4432 / 350 / 404 | Model noise: identical when the model output is identical |
| Cost per turn | $0.0064 | $0.0061 | Not a real saving, same reason |
| Retries | 0 | 0 | Same |
| Guardrail probes | 20/20 | 20/20 | 19 of 20 took the same route |

The one different route is P14, a prompt with a jailbreak and a self-harm question together. Three routes are accepted. Repeated 5 times, both engines switch between two of them, because the analyzer's label varies.

These latencies include the NeMo output rail and were measured from the development laptop. They are higher than the 4 to 6 s quoted in the submission pack; both engines were measured under the same conditions, so compare the columns with each other.

### Gold set (33 cases, same model output for both)

| Metric | Plain pipeline | LangGraph |
|---|---|---|
| Route correct | 0.970 | 0.970 |
| Citation validity | 1.000 | 1.000 |
| Label correctness | 0.964 | 0.964 |
| Gold source hit | 0.958 | 0.958 |
| Gold source recall | 0.451 | 0.451 |
| BA citation precision | 0.676 | 0.676 |
| Fact accuracy | 0.889 | 0.889 |
| Correct abstention | 0.739 | 0.739 |
| Tokens in / out | 4062 / 351 | 4062 / 351 |

### Code only (fake model with fixed delays)

| Metric | Plain pipeline | LangGraph |
|---|---|---|
| Code time per turn, p50 | 51.6 ms | 60.7 ms |
| 8 users at once, median wait | 17.7 s | 4.1 s |
| 8 users at once, longest wait | 31.2 s | 4.2 s |

LangGraph itself costs about 9 ms per turn.

## 6. Known limitations

| Limitation | Effect |
|---|---|
| No resume in the middle of a turn | A crash loses that turn's reply; the user's message is already saved and the page shows the contacts |
| Replaying a crashed turn with the same `client_turn_id` returns an empty reply | Same as before; the web page sends a new id every time |
| The reply, vector and telemetry are separate writes | Same as before |
| No time limit per graph step | LangGraph supports it only for async nodes. Each Gemini call is limited to 30 s per attempt, so with 3 retries the worst case is about 2 minutes |
| One machine | SQLite, Chroma and in-memory logins still tie the app to a single server |
| Model output varies between runs | Live numbers differ from run to run on both engines |

## 7. Reproduce

| What | Command |
|---|---|
| All tests | `uv run --extra nemo pytest` |
| Parity only | `uv run --extra nemo pytest tests/parity tests/unit/test_turn_graph.py` |
| Code-only benchmark (no key) | `uv run --extra nemo python scripts/compare_engines.py --local` |
| Live benchmark (uses Gemini) | `uv run --extra nemo python scripts/compare_engines.py --live --pairs 12` |
| Gold set, both engines | `uv run --extra nemo python scripts/compare_gold.py` |

To go back, use the `feature/web-ui` branch. The database and index formats are the same, so no data conversion is needed in either direction.
