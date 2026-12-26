# BA therapy-support chatbot: Streamlit app + SQLite. Build: `docker compose build`. Run: `docker compose up`.
FROM python:3.12-slim

# uv from the official image (pinned minor), curl for scripts/download_raw.sh and the healthcheck
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH" \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

RUN useradd --create-home --uid 1000 app
WORKDIR /app

# Dependencies first (cached layer): production group only, exactly as locked.
# NeMo is included because the recommended profile D uses its output rail (D44); `--build-arg EXTRAS=` leaves it out.
ARG EXTRAS="--extra nemo"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project ${EXTRAS}

# App code (see .dockerignore: no .env, no PDFs, no DB)
COPY . .
# Mount points for the named volumes; owned by the app user so a fresh volume inherits it
RUN mkdir -p data/app data/raw storage \
    && sed -i 's/\r$//' scripts/docker_entrypoint.sh scripts/download_raw.sh \
    && chmod +x scripts/docker_entrypoint.sh \
    && chown app:app /app /app/data /app/data/app /app/data/raw /app/storage

USER app
EXPOSE 8000 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=900s --retries=3 \
    CMD curl -fsS "http://localhost:${PORT:-8000}/" >/dev/null && { [ "${RUN_CONSOLE:-1}" != "1" ] || curl -fsS http://localhost:8501/_stcore/health; } || exit 1
ENTRYPOINT ["bash", "scripts/docker_entrypoint.sh"]
