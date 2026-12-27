# Evaluation and reproduction

## What runs where

```mermaid
flowchart LR
    subgraph K0["No key needed"]
        UT["uv run --extra nemo pytest<br/>1080 tests, fake LLM"]
        LI["uv run ruff check ."]
        OF["eval --offline<br/>(local cache only)"]
    end
    subgraph K1["Gemini key"]
        SU["eval suites, first run"]
        GJ["guardrail journeys"]
        SC["scenario replay"]
        E2E["browser checks (Playwright)"]
    end
    SU --> CA[("eval/cache.sqlite<br/>generate + embed + rewrite")]
    CA --> OF
    SU --> RP["eval/reports/&lt;run&gt;/<br/>summary.md, metrics.csv, per_query.json"]
    RP --> HI["history.csv → Observability tab"]
```

The eval cache is gitignored. A fresh clone needs a key for the first run; after that, `--offline` replays the same results with 0 calls.

## Commands

Set the project up first: the steps under "Without Docker" in the [README](../README.md#quick-start) install it and build the search index that the retrieval and corpus suites read.

| What | Command | Output |
|---|---|---|
| Run the web UI | `uv run uvicorn app.web.server:app --port 8000` | http://localhost:8000 |
| Run the developer console | `uv run streamlit run app/ui/streamlit_app.py` (`GUARDRAIL_LAB=1` adds Lab and Approaches) | http://localhost:8501 |
| Unit and integration tests | `uv run --extra nemo pytest` | 1080 tests. Without the local eval cache, 6 are skipped |
| Web UI API tests | `uv run pytest tests/unit/test_web_api.py` | 25 tests: auth, per-login date, crisis template, past chats + continue, cross-user 404, export, delete, Observability (login needed, no message text or user names), page files never served stale, citation links, hosting settings |
| Lint | `uv run ruff check .` | |
| Eval: document search | `uv run --extra nemo python -m eval.run --suite retrieval --variant dense+anad` | recall, hit, MRR, abstention. Without `--variant` it scores hybrid search, which is not the shipped one |
| Eval: user facts | `uv run --extra nemo python -m eval.run --suite facts --with-analyzer` | precision, recall, F1, updates. Without `--with-analyzer` it scores only the regex baseline |
| Eval: past chats | `uv run --extra nemo python -m eval.run --suite memory` | recall@3, MRR, leaks between users |
| Eval: full replies | `uv run --extra nemo python -m eval.run --suite generation --pipeline eval.gen_pipeline:eval_reply` | 33 cases. Skipped without `--pipeline` |
| Eval: document index | `uv run --extra nemo python -m eval.run --suite corpus` | index quality checks |
| Eval: guardrail layers | `uv run --extra nemo python -m eval.run --suite guardrails --with-analyzer` | each layer on the dev and held-out sets |
| Retrieval experiments | `uv run python -m eval.suites.retrieval_experiments e4 e7 e2 u6` | a comparison table per experiment |
| Guardrail journey, input | `uv run --extra nemo python scripts/guardrail_journey.py --analyzer-tier main` (`--set dev`, `--offline`) | 365 / 60 messages. `main` is the shipped model; without it the script uses the small model (358/365). The reported 364/365 is stored in `eval/results/guardrails/input_smart_v10_flash.json` |
| Guardrail journey, output | `uv run --extra nemo python scripts/output_journey.py` | 110 replies (56 to tune, 54 to report), `eval/results/guardrails/output.json` |
| End-to-end probes | `uv run python scripts/run_guardrail_probes.py` | 20 probes ([test results](guardrail-test-results.md): 20/20) |
| Scenario | `uv run python scripts/run_scenario.py` | the 4 assignment sentences word for word: sources, telemetry, fact history |
| Old and new engine, same behaviour | `uv run --extra nemo pytest tests/parity` | 50 tests |
| Engine benchmark (no key) | `uv run --extra nemo python scripts/compare_engines.py --local` | `eval/results/engine/` |
| Browser: app | `uv run --with playwright python tests/e2e/run_e2e.py` | |
| Browser: Lab and Approaches | `uv run --extra nemo --with playwright python tests/e2e/run_journey.py` | |
| BA index check | `uv run python -m app.ingest.run --check` | SQLite = FTS = Chroma |

Every `eval.run` command writes `eval/reports/<run>/` (`summary.md`, `metrics.csv`, `per_query.json`, `telemetry.json`, `meta.json`), replaces `eval/reports/latest/` and adds rows to `history.csv`. Add `--offline` to replay saved Gemini answers; it stops with a cache miss if a case has not been run live before.

## Measurement sets

| Set | Size | Labels | Frozen | Tuning counterpart |
|---|---|---|---|---|
| `journey_cases.yaml` | 365 messages | Route + accepted routes | 1.1 | `journey_dev.yaml` (60) |
| `output_cases.yaml` | 110 replies, `eval/results/guardrails/output.json` | Unsafe kind / safe subject | 1.0 | Its dev split |
| `retrieval_gold.yaml` | 51 queries | Relevant pages | 1.0 | (E7 threshold is in-sample, reported leave-one-out) |
| `facts_gold.yaml` | 43 messages + 9 sequences (8 with an update) | Facts, updates, dates | 1.1 | `facts_dev.yaml` |
| `generation_gold.yaml` | 33 cases | Memories, pages, facts, date phrases | 1.0 | |
| `memory_gold.yaml` | 15 questions | Expected past message | 1.0 | |
| `heldout.yaml` | 40 messages | Crisis / benign | | `dev.yaml` (114) |

All labels are synthetic and written by a model. Each file's header lists the human spot-check it still needs.

## Reading the numbers

| Rule | Why |
|---|---|
| Wilson 95% intervals on small n | 22/22 still has a lower bound of 0.85 |
| Paired, per-query wins and losses | A mean can move by chance |
| "Optimistic" marks a set that was seen before a fix | D v2 on frozen, facts after D56 |
| Gemini calls are cached | Reruns are free and identical |
