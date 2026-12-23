# Work log

Dated record of where the project stands: what was done, what was decided, what is next, and any blockers. Append a new entry at the end of every working step.

Template:
```
## YYYY-MM-DD HH:MM: <step name>
State: <phase> (e.g. Planning / Day 1 - Ingestion)
Done: ...
Decided: ... (link DECISIONS.md #)
Metrics/results: ...
Next: ...
Blockers / needs user: ...
```

---

## 2026-12-23: Data collection (Step 1)
State: Planning
Done: 13 BA PDFs downloaded via `scripts/download_raw.sh` (6 sources failed: 403, cookie walls, reCAPTCHA; not forced). Later +3 (HAP manual, CCI Back from the Bluez M2, ABCT fact sheet) → 16 PDFs, 72+ MB, raw and untouched.
Next: inspect data.

## 2026-12-23: Data inspection
State: Planning
Done: text extraction check with pdftotext (scratchpad only). All 16 have extractable text; ~590 pages. Grouped core / broad-CBT (BA pages only) / case studies. Safety risk: suicide/medication clinician pages in files 11, 18, 20. Report: `docs/data_inspection.md`.
Decided: D1.

## 2026-12-23: Environment
State: Planning
Done: `.env.example`, `.env` (user added key), `.gitignore`. One test call each: `gemini-3.6-flash` OK (HTTP 200; output hit MAX_TOKENS because thinking tokens count against the limit), `gemini-embedding-2` OK (768-d vector).
Decided: D2, D3.
Note: small model changed by user to a 2.5-class model; `gemini-2.5-flash` shut down 2026-12-01 per Google deprecations page, verify exact ID.

## 2026-12-23: Research & planning
State: Planning
Done: 4 parallel research tracks (pre-processing/retrieval/generation; memory/sessions/DB; guardrails incl. NeMo; metrics/observability) → draft `docs/PLAN.md` v1 → red-team review (7 critical, 13 important issues) → PLAN v2 (changes in PLAN §13). `.env.example` aligned with plan (single SQLite, no Chroma/LangSmith, max output 2048, guardrail/log settings). `data_inspection.md` header corrected to 16 PDFs.
Decided (user): D4 India-first contacts, D5 username+password, D6 2–3 days, D7 NeMo decided after research.
Next: incorporate review, user sign-off on Proposed decisions, then Day 1 (env setup, skeleton, ingestion).
Blockers / needs user: install Docker Desktop (for `docker compose`); confirm small model ID; check free-tier limits in AI Studio dashboard.

## 2026-12-23: Plan finalised
State: Planning complete → ready for Day 1
Done: user resolved open items (E3 Day 3 if time; NeMo optional + flag; `.env` rebuilt from template keeping key + small model, salt generated; project CLAUDE.md created). PLAN v2 marked FINAL. DECISIONS D7–D20 updated.
Next: Day 1 hour 1: user installs Docker Desktop (WSL2); uv + Python 3.12 env; FTS5 check; project skeleton.
Blockers / needs user: Docker Desktop install; check free-tier RPM/RPD in AI Studio; small model is `gemini-2.5-flash` (listed shut down 2026-12-01, auto-routed to `gemini-3.5-flash-lite`): confirm or switch.

## 2026-12-23: GitHub repo + branching
State: Planning complete → repo set up
Done: public repo `ba-therapy-chatbot`; `main` (initial setup commit), `develop`, `feature/planning-docs` (plan, decisions, worklog, data audit, download script, CLAUDE.md, .env.example). PR feature/planning-docs → develop opened. Workflow in PLAN §14, decision D21.
Next: user reviews/merges the PR; Day 1 starts on `feature/skeleton`.
