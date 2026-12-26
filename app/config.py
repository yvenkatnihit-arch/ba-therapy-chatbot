"""Settings loaded from environment (.env). No secrets in code."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    v = os.getenv(name, "")
    return int(v) if v.strip() else default


def _float(name: str, default: float) -> float:
    v = os.getenv(name, "")
    return float(v) if v.strip() else default


@dataclass(frozen=True)
class Settings:
    google_api_key: str = ""
    llm_model_small: str = "gemini-3.5-flash-lite"
    llm_model_main: str = "gemini-3.6-flash"
    llm_model_judge: str = "gemini-3.5-flash-lite"
    embedding_model: str = "gemini-embedding-2"
    embedding_dim: int = 768
    llm_max_output_tokens: int = 2048
    llm_reply_max_words: int = 150
    sqlite_path: str = "data/app/app.db"
    raw_docs_dir: str = "data/raw"
    serve_guide_pdfs: bool = True      # false: citation links open the publisher's copy (public hosting, D68)
    chunk_tokens: int = 400
    chunk_overlap: int = 50
    ba_top_k: int = 8
    ba_keep: int = 4
    ba_max_per_doc: int = 2
    ba_min_score: float = 0.688        # E7 re-run on the D query form (message + analyzer_smart kb_query, flash), D46
    ba_variant: str = "dense"          # E4: dense on message + kb_query
    chat_keep: int = 3
    history_messages: int = 6
    rolling_summary_every: int = 10    # D51: fold this many out-of-window messages into the chat's note (0 = off)
    history_max_tokens: int = 900
    session_gap_minutes: int = 30
    default_country: str = "IN"
    nemo_enabled: bool = False
    nemo_timeout_s: float = 2.0
    guardrail_profile: str = ""       # A|B|C|D, empty = legacy (released behaviour, D40)
    guardrail_nemo_input: str = ""     # true|false: override the profile's NeMo input rail; empty = profile decides (D44)
    guardrail_lab: bool = False        # show the demo-only Guardrail Lab and Journey tabs (D40)
    analyzer_tier: str = ""            # small|main: model tier for the analyzer; empty = the prompt file decides (D43)
    app_today_override: str = ""
    log_level: str = "INFO"
    log_hmac_salt: str = ""
    log_content: bool = False
    eval_cache_path: str = "eval/cache.sqlite"
    llm_fake: bool = False  # tests / offline: use FakeBackend

    def path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else ROOT / p


def load_settings(env_file: str | None = None) -> Settings:
    load_dotenv(env_file or os.getenv("BA_ENV_FILE") or ROOT / ".env", override=False)
    g = os.getenv
    return Settings(
        google_api_key=g("GOOGLE_API_KEY", "").strip().strip("\"'"),      # hosts keep pasted quotes; .env files drop them
        llm_model_small=g("LLM_MODEL_SMALL", "gemini-3.5-flash-lite"),
        llm_model_main=g("LLM_MODEL_MAIN", "gemini-3.6-flash"),
        llm_model_judge=g("LLM_MODEL_JUDGE", "gemini-3.5-flash-lite"),
        embedding_model=g("EMBEDDING_MODEL", "gemini-embedding-2"),
        embedding_dim=_int("EMBEDDING_DIM", 768),
        llm_max_output_tokens=_int("LLM_MAX_OUTPUT_TOKENS", 2048),
        llm_reply_max_words=_int("LLM_REPLY_MAX_WORDS", 150),
        sqlite_path=g("SQLITE_PATH", "data/app/app.db"),
        raw_docs_dir=g("RAW_DOCS_DIR", "data/raw"),
        serve_guide_pdfs=g("SERVE_GUIDE_PDFS", "true").strip().lower() != "false",
        chunk_tokens=_int("CHUNK_TOKENS", 400),
        chunk_overlap=_int("CHUNK_OVERLAP", 50),
        ba_top_k=_int("BA_TOP_K", 8),
        ba_keep=_int("BA_KEEP", 4),
        ba_max_per_doc=_int("BA_MAX_PER_DOC", 2),
        ba_min_score=_float("BA_MIN_SCORE", 0.688),
        ba_variant=g("BA_VARIANT", "dense"),
        chat_keep=_int("CHAT_KEEP", 3),
        history_messages=_int("HISTORY_MESSAGES", 6),
        rolling_summary_every=_int("ROLLING_SUMMARY_EVERY", 10),
        history_max_tokens=_int("HISTORY_MAX_TOKENS", 900),
        session_gap_minutes=_int("SESSION_GAP_MINUTES", 30),
        default_country=g("DEFAULT_COUNTRY", "IN"),
        nemo_enabled=g("GUARDRAILS_NEMO_ENABLED", "false").lower() == "true",
        nemo_timeout_s=_float("GUARDRAILS_NEMO_TIMEOUT_S", 2.0),
        guardrail_profile=g("GUARDRAIL_PROFILE", ""),
        guardrail_nemo_input=g("GUARDRAIL_NEMO_INPUT", "").strip().lower(),
        guardrail_lab=g("GUARDRAIL_LAB", "0") in ("1", "true", "True"),
        analyzer_tier=g("ANALYZER_TIER", ""),
        app_today_override=g("APP_TODAY_OVERRIDE", ""),
        log_level=g("LOG_LEVEL", "INFO"),
        log_hmac_salt=g("LOG_HMAC_SALT", ""),
        log_content=g("LOG_CONTENT", "0") == "1",
        eval_cache_path=g("EVAL_CACHE_PATH", "eval/cache.sqlite"),
        llm_fake=g("LLM_FAKE", "0") == "1",
    )
