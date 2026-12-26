#!/usr/bin/env bash
# First-run bootstrap for `docker compose up`, then start Streamlit. Idempotent: every step checks state first,
# so a restart with data in the volumes skips straight to the app.
#   1. PDFs missing in data/raw  -> scripts/download_raw.sh (public PDFs, not committed)
#   2. BA index empty            -> python -m app.ingest.run (Gemini embeddings; needs GOOGLE_API_KEY)
#      BA index present          -> incremental update (unchanged PDFs are skipped) + consistency check (D49)
#   3. users table empty         -> python -m app.seed --seed fixture (synthetic demo users, no API key needed)
#   4. start the developer console (Streamlit, 8501) in the background, then exec the web UI (FastAPI, 8000)
# Never prints the API key. Optional: INGEST_CACHE_FROM=/path/to/other/app.db reuses that DB's embedding cache.
set -euo pipefail
cd /app

say() { echo "[entrypoint] $*"; }
check() { python scripts/first_run_check.py "$@"; }

say "BA therapy-support chatbot: first-run check"

# --- 1. source PDFs ------------------------------------------------------------------------------------------
if check pdfs >/dev/null 2>&1; then
  say "step 1/3 PDFs: all present in data/raw, skipping download"
else
  say "step 1/3 PDFs: downloading the public BA PDFs (about 75 MB, 1-3 minutes)"
  bash scripts/download_raw.sh | cut -f1,2,3,4 || true       # prints status per file, never the source URLs
  if ! missing="$(check pdfs)"; then
    say "ERROR: some PDFs could not be downloaded (network or a source site moved):"
    echo "$missing" | sed 's/^/[entrypoint]   /'
    say "Fix the network or place the files in the data/raw volume, then run 'docker compose up' again."
    exit 1
  fi
fi

# --- 2. BA index -------------------------------------------------------------------------------------------
if check index >/dev/null 2>&1; then
  say "step 2/3 index: BA index present, updating only what changed (incremental, D49)"
  python -m app.ingest.run | tail -1 | sed 's/^/[entrypoint]   /' \
    || say "WARNING: the incremental update failed; serving the existing index"
  python -m app.ingest.run --check | sed 's/^/[entrypoint]   /' \
    || say "WARNING: the BA index is inconsistent (see above); answers may miss sources until it is rebuilt"
else
  if [ -z "${GOOGLE_API_KEY:-}" ]; then
    say "ERROR: GOOGLE_API_KEY is not set, and the BA index must be built on first run (it embeds ~400 chunks)."
    say "Get a free key at https://aistudio.google.com/apikey, put it in .env as GOOGLE_API_KEY=..., then run"
    say "'docker compose up' again. (Free tier: synthetic data only.)"
    exit 2
  fi
  say "step 2/3 index: building the BA index (extract, chunk, embed; a few minutes, resumable)"
  args=()
  if [ -n "${INGEST_CACHE_FROM:-}" ] && [ -f "${INGEST_CACHE_FROM}" ]; then
    say "reusing embedding cache from INGEST_CACHE_FROM"
    cache_copy="$(mktemp /tmp/embed_cache_XXXXXX.db)"      # a private writable copy: SQLite WAL needs write access
    cp "${INGEST_CACHE_FROM}" "${cache_copy}"
    args+=(--cache-from "${cache_copy}")
  fi
  python -m app.ingest.run "${args[@]}"
  say "index built"
fi

# --- 3. demo users -------------------------------------------------------------------------------------------
if check users >/dev/null 2>&1; then
  say "step 3/3 demo data: users already exist, skipping seed"
else
  say "step 3/3 demo data: seeding synthetic demo users (demo_alex, demo_sam)"
  python -m app.seed --seed fixture
fi

if [ -z "${GOOGLE_API_KEY:-}" ]; then
  say "WARNING: no GOOGLE_API_KEY, chat replies will use the offline fake model (only template routes work)"
fi
if [ "${RUN_CONSOLE:-1}" = "1" ]; then
  say "starting the developer console (Streamlit) on http://localhost:8501"
  streamlit run app/ui/streamlit_app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true --browser.gatherUsageStats false &
fi
say "starting the web UI on port ${PORT:-8000}"
exec uvicorn app.web.server:app --host 0.0.0.0 --port "${PORT:-8000}"
