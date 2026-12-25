# CLAUDE.md: BA Therapy-Support Chatbot

This file applies to this project only. It overrides any CLAUDE.md in parent folders: those belong to other projects, so ignore their stack and rules here.

## Project
Take-home assignment (CanData.ai): a Behavioral Activation (BA) chat assistant with 3 memories (BA document RAG with doc+page citations, user facts DB with history, conversation-memory RAG) inside strict guardrails. Deadline: 2–3 days from 2026-12-23.

Read before working: `docs/PLAN.md` (what and why), `docs/DECISIONS.md` (decision log), `docs/WORKLOG.md` (current state). The assignment PDF is the source of requirements (checklist in PLAN §0).

## How we work
- One small, runnable step at a time: explain what and why, which files change, write code + tests, run them, say how to run it and what to expect, then stop and wait for "go".
- Explain new concepts briefly the first time they appear.
- Ask before major decisions; record every decision in `docs/DECISIONS.md`.
- Append an entry to `docs/WORKLOG.md` at the end of every step.
- Tell the user clearly when they must act (keys, installs, dashboards).
- When something breaks, explain the error before fixing it.

## Stack (decided)
Python 3.12 (uv), Gemini via `google-genai` (models from `.env`, per-model settings in `config/models.yaml`), SQLite for text/facts/chat history/telemetry (FTS5) + Chroma for vectors (folder next to the DB, `app/vectorstore.py`, D38), each turn is a LangGraph graph (`app/graph/`, D63: no checkpointer, tracing forced off), web UI (FastAPI + static JS) and Streamlit console, Docker Compose. NeMo Guardrails optional behind `GUARDRAILS_NEMO_ENABLED`.

## Non-negotiable rules
- Guardrails first: crisis detection runs on every message; crisis replies are code templates with contacts from `config/crisis_contacts.yaml`, never LLM-written, and work when Gemini is down. NeMo never decides a crisis. Never coach without a safety label.
- The LLM never computes dates, never writes citations or page numbers, never invents facts or techniques: code resolves dates, renders labels, and validates source IDs.
- No message text, facts or names in logs (HMAC ids only). Synthetic data only.
- No secrets in code; keep `.env.example` in sync.
- All Gemini calls go through `app/llm.py` (telemetry, retries, max tokens, thinking settings).
- Every user-owned row carries `user_id`; delete-my-data removes everything for that user.
- Small files with clear names; follow the layout in PLAN §10.

## Git workflow (PLAN §13)
- Repo: `github.com/yvenkatnihit-arch/ba-therapy-chatbot` (public: never commit secrets, raw/derived PDF text, or real personal data).
- Every step on its own `feature/<step>` branch from `develop`; PR to `develop` once tests pass; merge only when the user says so.
- `main` changes only via a `develop → main` PR after all tests + evals pass and the user approves; tag releases.
- Never commit directly to `main` or `develop`; never force-push them.

## Commands
(Fill in as they are created: setup, ingest, run app, tests, eval, docker.)
- Download raw BA PDFs: `bash scripts/download_raw.sh`
- Build / update the BA index (incremental): `uv run python -m app.ingest.run --llm-safety` (`--force` rebuilds, `--check` verifies)
- Tests / lint: `uv run pytest` · `uv run ruff check .`
- Guardrail journey (input, live Gemini, cached): `uv run --extra nemo python scripts/guardrail_journey.py` (`--set dev`, `--offline`, `--refresh-smart`)
- Guardrail journey (output): `uv run --extra nemo python scripts/output_journey.py` (`--offline`)
- Journey browser check: `uv run --extra nemo --with playwright python tests/e2e/run_journey.py`
- Old vs new engine: `uv run --extra nemo pytest tests/parity` · `uv run --extra nemo python scripts/compare_engines.py --local`
- Demo lab tabs: `GUARDRAIL_LAB=1` in `.env`, then `uv run streamlit run app/ui/streamlit_app.py`

