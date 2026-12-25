"""The ONLY module that talks to Gemini (PLAN 5, CLAUDE.md rule).

Provides: generate() with retries, thinking settings, max tokens, telemetry;
embed() with a hash-keyed cache; a FakeBackend for tests/offline use.
Exceptions are re-raised as LLMError carrying only a kind, never SDK text
(SDK errors can embed user input).
"""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Protocol

import numpy as np
import yaml

from . import logs
from .config import ROOT, Settings
from .db import blob_to_vec, vec_to_blob


class LLMError(Exception):
    """kind: rate_limit | blocked | timeout | server | bad_output | auth | billing | unknown"""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass
class LLMResult:
    text: str
    parsed: Any = None
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0
    tokens_cached: int = 0
    finish_reason: str = ""
    latency_ms: int = 0
    retries: int = 0
    cost_usd: float = 0.0


@dataclass
class RawResponse:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0
    tokens_cached: int = 0
    finish_reason: str = "STOP"
    blocked: bool = False


class Backend(Protocol):
    def generate(self, *, model: str, system: str | None, contents: str, schema: Any,
                 max_output_tokens: int, thinking: tuple[str, Any] | None,
                 temperature: float) -> RawResponse: ...

    def embed(self, *, model: str, texts: list[str], task: str, dim: int) -> list[list[float]]: ...


# --------------------------------------------------------------------------- real backend
REQUEST_TIMEOUT_S = 30.0          # per attempt; the SDK's default is no limit. Slowest real call so far: 6.3 s


class GeminiBackend:
    def __init__(self, api_key: str):
        from google import genai  # imported lazily so tests never need a key
        from google.genai import types

        self._genai = genai
        self._client = genai.Client(api_key=api_key,
                                    http_options=types.HttpOptions(timeout=int(REQUEST_TIMEOUT_S * 1000)))

    @staticmethod
    def _kind(exc: Exception) -> str:
        code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
        name = type(exc).__name__
        if code == 429:
            return "rate_limit"
        if code in (401, 403):
            return "auth"
        if code == 402:                   # prepaid credits used up: not retried, needs the owner to add funds
            return "billing"
        if isinstance(code, int) and code >= 500:
            return "server"
        if "Timeout" in name or "Deadline" in name:
            return "timeout"
        return "unknown"

    def generate(self, *, model, system, contents, schema, max_output_tokens, thinking, temperature):
        from google.genai import types

        cfg: dict[str, Any] = dict(max_output_tokens=max_output_tokens, temperature=temperature)
        if system:
            cfg["system_instruction"] = system
        if schema is not None:
            cfg["response_mime_type"] = "application/json"
            cfg["response_schema"] = schema
        if thinking:
            kind, val = thinking
            cfg["thinking_config"] = (types.ThinkingConfig(thinking_level=val) if kind == "level"
                                      else types.ThinkingConfig(thinking_budget=val))
        # Self-harm disclosures must not be filtered upstream: explicit, permissive settings.
        cfg["safety_settings"] = [
            types.SafetySetting(category=c, threshold="BLOCK_NONE")
            for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                      "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
        ]
        try:
            r = self._client.models.generate_content(
                model=model, contents=contents, config=types.GenerateContentConfig(**cfg))
        except Exception as e:  # noqa: BLE001
            raise LLMError(self._kind(e)) from None
        u = r.usage_metadata
        cand = r.candidates[0] if r.candidates else None
        finish = str(getattr(cand, "finish_reason", "")).split(".")[-1] if cand else "NO_CANDIDATE"
        try:
            text = r.text or ""
        except Exception:  # noqa: BLE001
            text = ""
        blocked = (not r.candidates) or finish in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"}
        return RawResponse(
            text=text,
            tokens_in=getattr(u, "prompt_token_count", 0) or 0,
            tokens_out=getattr(u, "candidates_token_count", 0) or 0,
            tokens_thinking=getattr(u, "thoughts_token_count", 0) or 0,
            tokens_cached=getattr(u, "cached_content_token_count", 0) or 0,
            finish_reason=finish, blocked=blocked)

    def embed(self, *, model, texts, task, dim):
        from google.genai import types

        try:
            # gemini-embedding-2 aggregates a plain list of strings into ONE vector; one Content per text
            # gives one vector per text (verified live 2026-12-23).
            r = self._client.models.embed_content(
                model=model, contents=[types.Content(parts=[types.Part(text=t)]) for t in texts],
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=dim))
        except Exception as e:  # noqa: BLE001
            raise LLMError(self._kind(e)) from None
        if len(r.embeddings) != len(texts):
            raise LLMError("bad_output")
        return [list(e.values) for e in r.embeddings]


# --------------------------------------------------------------------------- fake backend
class FakeBackend:
    """Deterministic backend for tests and offline CI.

    embed: hashed bag-of-words vector (similar texts -> similar vectors).
    generate: calls `handler(step_hint, system, contents, schema)` if given, else returns "{}".
    """

    def __init__(self, handler: Callable[..., str] | None = None):
        self.handler = handler
        self.calls: list[dict] = []

    def generate(self, *, model, system, contents, schema, max_output_tokens, thinking, temperature):
        self.calls.append(dict(model=model, system=system, contents=contents))
        text = self.handler(system, contents, schema) if self.handler else "{}"
        return RawResponse(text=text, tokens_in=len(contents) // 4, tokens_out=len(text) // 4)

    def embed(self, *, model, texts, task, dim):
        out = []
        for t in texts:
            v = np.zeros(dim, dtype=np.float32)
            for w in t.lower().split():
                w = "".join(ch for ch in w if ch.isalnum())
                if not w:
                    continue
                h = int(hashlib.md5(w.encode()).hexdigest(), 16)
                v[h % dim] += 1.0
            n = np.linalg.norm(v)
            out.append((v / n if n else v).tolist())
        return out


# --------------------------------------------------------------------------- client
def _load_models_cfg() -> dict:
    with open(ROOT / "config" / "models.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _price(table: list[dict], on: date) -> tuple[float, float]:
    best = table[0]
    for row in table:
        if date.fromisoformat(str(row["from"])) <= on:
            best = row
    return float(best["input"]), float(best["output"])


def normalise_text(t: str) -> str:
    return " ".join(t.split())


class LLM:
    """Use one instance per process; pass `conn` per call for telemetry/cache (connections are per call)."""

    def __init__(self, settings: Settings, backend: Backend | None = None, clock=None):
        self.s = settings
        if backend is not None:
            self.backend = backend
        elif settings.llm_fake or not settings.google_api_key:
            self.backend = FakeBackend()
        else:
            self.backend = GeminiBackend(settings.google_api_key)
        self.cfg = _load_models_cfg()
        self.clock = clock
        self._last_call = 0.0
        self.min_interval_s = 0.0  # raise to throttle on tight free-tier limits

    # -- helpers
    def model_for(self, tier: str) -> str:
        return {"small": self.s.llm_model_small, "main": self.s.llm_model_main,
                "judge": self.s.llm_model_judge}[tier]

    def _thinking(self, model: str, level: str | int | None) -> tuple[str, Any] | None:
        m = self.cfg["models"].get(model)
        if not m:
            return None
        kind = m["thinking"]
        val = level if level is not None else m["thinking_default"]
        return (kind, val)

    def _cost(self, model: str, tin: int, tout: int, tthink: int) -> float:
        m = self.cfg["models"].get(model)
        if not m:
            return 0.0
        pin, pout = _price(m["prices"], date.today())
        return (tin * pin + (tout + tthink) * pout) / 1_000_000

    def _throttle(self) -> None:
        if self.min_interval_s:
            wait = self._last_call + self.min_interval_s - time.time()
            if wait > 0:
                time.sleep(wait)
        self._last_call = time.time()

    # -- generate
    def generate(self, *, step: str, tier: str, contents: str, system: str | None = None,
                 schema: Any = None, max_output_tokens: int | None = None,
                 thinking_level: str | int | None = None, temperature: float = 0.0,
                 conn: sqlite3.Connection | None = None, run_id: str | None = None,
                 user_id: int | None = None, prompt_version: str | None = None,
                 truncated_blocks: int = 0, max_retries: int = 3) -> LLMResult:
        model = self.model_for(tier)
        max_tok = max_output_tokens or self.s.llm_max_output_tokens
        retries = 0
        t0 = time.time()
        raw: RawResponse | None = None
        status = "ok"
        level = thinking_level
        while True:
            self._throttle()
            try:
                raw = self.backend.generate(
                    model=model, system=system, contents=contents, schema=schema,
                    max_output_tokens=max_tok, thinking=self._thinking(model, level),
                    temperature=temperature)
                if raw.blocked:
                    status = "blocked"
                    raise LLMError("blocked")
                if raw.finish_reason == "MAX_TOKENS" and retries < max_retries:
                    # thinking tokens count against the limit: retry once with minimal thinking
                    retries += 1
                    level = "minimal" if self.cfg["models"].get(model, {}).get("thinking") == "level" else 0
                    continue
                break
            except LLMError as e:
                if e.kind in {"rate_limit", "server", "timeout"} and retries < max_retries:
                    retries += 1
                    time.sleep(min(20.0, (2 ** retries) + random.random()))
                    continue
                status = e.kind
                self._record(conn, run_id, user_id, step, model, prompt_version, None, truncated_blocks,
                             int((time.time() - t0) * 1000), status, retries)
                raise
        latency = int((time.time() - t0) * 1000)
        parsed = None
        if schema is not None and raw.text:
            try:
                data = json.loads(raw.text)
                parsed = schema.model_validate(data) if hasattr(schema, "model_validate") else data
            except Exception:  # noqa: BLE001
                status = "bad_output"
                self._record(conn, run_id, user_id, step, model, prompt_version, raw, truncated_blocks,
                             latency, status, retries)
                raise LLMError("bad_output") from None
        res = LLMResult(
            text=raw.text, parsed=parsed, model=model, tokens_in=raw.tokens_in, tokens_out=raw.tokens_out,
            tokens_thinking=raw.tokens_thinking, tokens_cached=raw.tokens_cached,
            finish_reason=raw.finish_reason, latency_ms=latency, retries=retries,
            cost_usd=self._cost(model, raw.tokens_in, raw.tokens_out, raw.tokens_thinking))
        self._record(conn, run_id, user_id, step, model, prompt_version, raw, truncated_blocks,
                     latency, "ok", retries, res.cost_usd)
        logs.event("llm_call", step=step, model=model, tokens_in=raw.tokens_in, tokens_out=raw.tokens_out,
                   tokens_thinking=raw.tokens_thinking, tokens_cached=raw.tokens_cached,
                   latency_ms=latency, retries=retries, prompt_version=prompt_version)
        return res

    def _record(self, conn, run_id, user_id, step, model, pv, raw, trunc, latency, status, retries, cost=0.0):
        if conn is None:
            return
        now = (self.clock.now() if self.clock else None)
        ts = (now or __import__("datetime").datetime.now()).isoformat(timespec="seconds")
        conn.execute(
            "INSERT INTO llm_calls(run_id,user_id,ts,step,model,prompt_version,tokens_in,tokens_out,"
            "tokens_thinking,tokens_cached,truncated_blocks,est_cost_usd,latency_ms,status,finish_reason,retries)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, user_id, ts, step, model, pv,
             getattr(raw, "tokens_in", 0), getattr(raw, "tokens_out", 0), getattr(raw, "tokens_thinking", 0),
             getattr(raw, "tokens_cached", 0), trunc, cost, latency, status,
             getattr(raw, "finish_reason", None), retries))
        conn.commit()

    # -- embed
    def embed(self, texts: list[str], task: str = "RETRIEVAL_DOCUMENT", conn: sqlite3.Connection | None = None,
              batch: int = 50) -> np.ndarray:
        """Returns an (n, dim) float32 array of L2-normalised vectors. Cached by text+model+task+dim."""
        model, dim = self.s.embedding_model, self.s.embedding_dim
        norm = [normalise_text(t) for t in texts]
        keys = [f"{hashlib.sha256(t.encode()).hexdigest()}|{model}|{task}|{dim}" for t in norm]
        out: list[np.ndarray | None] = [None] * len(norm)
        todo: list[int] = []
        for i, k in enumerate(keys):
            row = conn.execute("SELECT vector FROM embed_cache WHERE cache_key=?", (k,)).fetchone() if conn else None
            if row:
                out[i] = blob_to_vec(row["vector"])
            else:
                todo.append(i)
        for s in range(0, len(todo), batch):
            idx = todo[s:s + batch]
            for attempt in range(4):
                self._throttle()
                try:
                    vecs = self.backend.embed(model=model, texts=[norm[i] for i in idx], task=task, dim=dim)
                    break
                except LLMError as e:
                    if e.kind in {"rate_limit", "server", "timeout"} and attempt < 3:
                        time.sleep(min(20.0, (2 ** (attempt + 1)) + random.random()))
                        continue
                    raise
            for i, v in zip(idx, vecs, strict=True):
                a = np.asarray(v, dtype=np.float32)
                n = np.linalg.norm(a)
                a = a / n if n else a
                out[i] = a
                if conn:
                    conn.execute("INSERT OR REPLACE INTO embed_cache(cache_key,text_hash,vector,created_at)"
                                 " VALUES(?,?,?,?)",
                                 (keys[i], keys[i].split("|")[0], vec_to_blob(a),
                                  __import__("datetime").datetime.now().isoformat(timespec="seconds")))
            if conn:
                conn.commit()
        logs.event("embed", n=len(texts), cached=len(texts) - len(todo), task=task)
        return np.vstack(out) if out else np.zeros((0, dim), dtype=np.float32)


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]
