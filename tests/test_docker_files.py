"""Cheap static checks for the Docker setup (no Docker daemon needed)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_files_exist():
    for name in ("Dockerfile", "docker-compose.yml", ".dockerignore", "scripts/docker_entrypoint.sh",
                 "scripts/first_run_check.py", "scripts/download_raw.sh"):
        assert (ROOT / name).is_file(), name


def test_dockerfile_basics():
    d = _text("Dockerfile")
    assert "FROM python:3.12-slim" in d
    assert "uv sync --frozen --no-dev" in d
    assert re.search(r"^USER app$", d, re.M), "must run as a non-root user"
    assert "HEALTHCHECK" in d and "/_stcore/health" in d
    assert "docker_entrypoint.sh" in d
    assert not re.search(r"^\s*(ENV|ARG)\s+\S*(KEY|SECRET|TOKEN|PASSWORD)", d, re.M | re.I)


def test_compose_has_no_secrets_and_persists_data():
    raw = _text("docker-compose.yml")
    assert not re.search(r"AIza[0-9A-Za-z_\-]{20,}", raw)
    c = yaml.safe_load(raw)
    app = c["services"]["app"]
    assert app["env_file"] in (".env", [".env"])
    assert "8501:8501" in app["ports"] and "8000:8000" in app["ports"]      # dev console + web UI (D59)
    mounts = {v.split(":")[1] for v in app["volumes"]}
    assert mounts == {"/app/data/app", "/app/data/raw"}      # DB and PDFs persist; data/seed stays in the image
    assert set(c["volumes"]) == {v.split(":")[0] for v in app["volumes"]}
    env = app.get("environment") or {}
    keys = env if isinstance(env, list) else list(env)
    assert not any("GOOGLE_API_KEY" in str(k) and "=" in str(k) and str(k).split("=", 1)[1] for k in keys)


def test_dockerignore_excludes_secrets_and_state_but_keeps_seed_and_config():
    lines = {ln.strip() for ln in _text(".dockerignore").splitlines() if ln.strip() and not ln.startswith("#")}
    for must in (".env", "data/raw", "data/app", ".git", "eval/cache.sqlite", "*.log"):
        assert must in lines, must
    assert "data/seed" not in lines and "data" not in lines and "config" not in lines and "data/" not in lines


def test_entrypoint_is_idempotent_and_safe():
    s = _text("scripts/docker_entrypoint.sh")
    assert s.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in s
    # each step is guarded by a state check
    assert "check pdfs" in s and "check index" in s and "check users" in s
    assert "scripts/download_raw.sh" in s and "app.ingest.run" in s and "app.seed --seed fixture" in s
    # missing key stops before ingest, with a non-zero exit
    assert s.index('[ -z "${GOOGLE_API_KEY:-}" ]') < s.index('  python -m app.ingest.run "${args[@]}"')
    # an existing index is updated incrementally and checked, and neither can stop the app from starting (D49)
    assert re.search(r"python -m app\.ingest\.run \| tail -1.*?\|\| say \"WARNING", s, re.S)
    assert re.search(r"python -m app\.ingest\.run --check.*?\|\| say \"WARNING", s, re.S)
    assert re.search(r"GOOGLE_API_KEY is not set.*?exit 2", s, re.S)
    # D59: developer console (Streamlit) in the background, the web UI (FastAPI) is the main process
    assert "streamlit run app/ui/streamlit_app.py --server.address 0.0.0.0 --server.port 8501" in s
    assert 'exec uvicorn app.web.server:app --host 0.0.0.0 --port "${PORT:-8000}"' in s          # hosts such as Render set PORT
    assert 'if [ "${RUN_CONSOLE:-1}" = "1" ]' in s                                               # D68
    # never echo the key
    stripped = s.replace("${GOOGLE_API_KEY:-}", "")
    assert not [ln for ln in stripped.splitlines() if re.match(r"\s*(echo|say)\b", ln) and "$GOOGLE_API_KEY" in ln]
    assert "${GOOGLE_API_KEY}" not in stripped


def test_scripts_use_lf_line_endings():
    for name in ("scripts/docker_entrypoint.sh", "scripts/download_raw.sh", "Dockerfile"):
        assert b"\r" not in (ROOT / name).read_bytes(), name
    assert "*.sh text eol=lf" in _text(".gitattributes")


def test_first_run_check_probes_on_empty_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "none.db"))
    monkeypatch.setenv("RAW_DOCS_DIR", str(tmp_path / "raw"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("first_run_check", ROOT / "scripts" / "first_run_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["index"]) == 1
    assert mod.main(["users"]) == 1
    assert mod.main(["pdfs"]) == 1          # nothing downloaded yet
    from app import db
    conn = db.connect(tmp_path / "none.db")
    db.init_schema(conn)
    conn.close()
    assert mod.main(["index"]) == 1 and mod.main(["users"]) == 1
