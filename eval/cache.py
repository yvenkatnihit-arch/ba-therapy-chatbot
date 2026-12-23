"""Eval-only response cache (PLAN 5.1, 7.5): a Backend wrapper keyed by a hash of everything that
determines the answer. Never used on the live path; synthetic data only.

  generate: sha256(model, system, contents, schema, max_output_tokens, thinking, temperature)
  embed:    sha256(model, task, dim, text)   (per text, so batch composition does not matter)

`offline=True` turns every miss into EvalCacheMiss (no network, no key needed).
Every call is also recorded for telemetry (tokens, original latency, hit/miss).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from app.config import Settings
from app.llm import LLM, Backend, FakeBackend, RawResponse

_SCHEMA = """
CREATE TABLE IF NOT EXISTS generate_cache(key TEXT PRIMARY KEY, model TEXT NOT NULL, response TEXT NOT NULL,
  latency_ms INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS embed_cache(key TEXT PRIMARY KEY, model TEXT NOT NULL, vec BLOB NOT NULL,
  created_at TEXT NOT NULL);
"""


class EvalCacheMiss(RuntimeError):
    """Raised in offline mode when a call is not in the cache. Carries no prompt text."""


def _schema_repr(schema: Any) -> Any:
    if schema is None:
        return None
    if hasattr(schema, "model_json_schema"):
        return schema.model_json_schema()
    try:
        json.dumps(schema)
        return schema
    except TypeError:
        return repr(schema)


def generate_key(*, model: str, system: str | None, contents: str, schema: Any, max_output_tokens: int,
                 thinking: Any, temperature: float) -> str:
    payload = {"model": model, "system": system, "contents": contents, "schema": _schema_repr(schema),
               "max_output_tokens": max_output_tokens, "thinking": thinking, "temperature": temperature}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def embed_key(model: str, task: str, dim: int, text: str) -> str:
    return hashlib.sha256(json.dumps(["embed", model, task, dim, text]).encode()).hexdigest()


class CachingBackend:
    def __init__(self, inner: Backend | None, path: str | Path, offline: bool = False):
        if inner is None and not offline:
            raise ValueError("an inner backend is required unless offline=True")
        self.inner = inner
        self.offline = offline
        p = str(path)
        if p != ":memory:":
            Path(p).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(p, check_same_thread=False)
        self.db.executescript(_SCHEMA)
        self.calls: list[dict[str, Any]] = []

    # -- Backend protocol
    def generate(self, *, model, system, contents, schema, max_output_tokens, thinking, temperature) -> RawResponse:
        key = generate_key(model=model, system=system, contents=contents, schema=schema,
                           max_output_tokens=max_output_tokens, thinking=thinking, temperature=temperature)
        row = self.db.execute("SELECT response, latency_ms FROM generate_cache WHERE key=?", (key,)).fetchone()
        if row:
            raw = RawResponse(**json.loads(row[0]))
            self._record("generate", model, True, raw, row[1])
            return raw
        if self.offline:
            raise EvalCacheMiss(f"offline eval cache miss (generate, model={model}, key={key[:12]}); "
                                "re-run once without --offline to fill eval/cache.sqlite")
        t0 = time.perf_counter()
        raw = self.inner.generate(model=model, system=system, contents=contents, schema=schema,
                                  max_output_tokens=max_output_tokens, thinking=thinking, temperature=temperature)
        latency = int((time.perf_counter() - t0) * 1000)
        if not raw.blocked:
            self.db.execute("INSERT OR REPLACE INTO generate_cache VALUES(?,?,?,?,datetime('now'))",
                            (key, model, json.dumps(asdict(raw)), latency))
            self.db.commit()
        self._record("generate", model, False, raw, latency)
        return raw

    def embed(self, *, model, texts, task, dim) -> list[list[float]]:
        keys = [embed_key(model, task, dim, t) for t in texts]
        found: dict[str, list[float]] = {}
        for k in set(keys):
            row = self.db.execute("SELECT vec FROM embed_cache WHERE key=?", (k,)).fetchone()
            if row:
                found[k] = np.frombuffer(row[0], dtype=np.float32).tolist()
        missing = [(k, t) for k, t in zip(keys, texts, strict=True) if k not in found]
        if missing and self.offline:
            raise EvalCacheMiss(f"offline eval cache miss (embed, model={model}, {len(missing)} text(s), "
                                f"key={missing[0][0][:12]}); re-run once without --offline")
        if missing:
            uniq = list(dict(missing).items())
            t0 = time.perf_counter()
            vecs = self.inner.embed(model=model, texts=[t for _, t in uniq], task=task, dim=dim)
            latency = int((time.perf_counter() - t0) * 1000)
            for (k, _), v in zip(uniq, vecs, strict=True):
                found[k] = list(v)
                self.db.execute("INSERT OR REPLACE INTO embed_cache VALUES(?,?,?,datetime('now'))",
                                (k, model, np.asarray(v, dtype=np.float32).tobytes()))
            self.db.commit()
            self._record("embed", model, False, None, latency, n=len(uniq))
        if len(missing) < len(texts):
            self._record("embed", model, True, None, 0, n=len(texts) - len(missing))
        return [found[k] for k in keys]

    # -- telemetry
    def _record(self, kind: str, model: str, hit: bool, raw: RawResponse | None, latency_ms: int, n: int = 1) -> None:
        self.calls.append({
            "kind": kind, "model": model, "hit": hit, "n": n, "latency_ms": latency_ms,
            "tokens_in": getattr(raw, "tokens_in", 0), "tokens_out": getattr(raw, "tokens_out", 0),
            "tokens_thinking": getattr(raw, "tokens_thinking", 0), "tokens_cached": getattr(raw, "tokens_cached", 0)})

    def mark(self) -> int:
        return len(self.calls)

    def telemetry_since(self, mark: int = 0, cost_fn: Callable[[str, int, int, int], float] | None = None) -> dict:
        """Totals for calls made since `mark`. latency_ms is the latency recorded when each response was
        first fetched live, so offline replays report the original latency, not the cache lookup time."""
        out = {"generate_calls": 0, "embed_calls": 0, "cache_hits": 0, "cache_misses": 0, "tokens_in": 0,
               "tokens_out": 0, "tokens_thinking": 0, "tokens_cached": 0, "latency_ms": 0, "cost_usd": 0.0}
        for c in self.calls[mark:]:
            out["generate_calls" if c["kind"] == "generate" else "embed_calls"] += c["n"]
            out["cache_hits" if c["hit"] else "cache_misses"] += c["n"]
            for k in ("tokens_in", "tokens_out", "tokens_thinking", "tokens_cached", "latency_ms"):
                out[k] += c[k]
            if cost_fn and c["kind"] == "generate":
                out["cost_usd"] += cost_fn(c["model"], c["tokens_in"], c["tokens_out"], c["tokens_thinking"])
        out["cost_usd"] = round(out["cost_usd"], 8)
        return out

    def close(self) -> None:
        self.db.close()


def make_cached_llm(settings: Settings, offline: bool = False, inner: Backend | None = None,
                    cache_path: str | Path | None = None) -> tuple[LLM, CachingBackend]:
    """LLM whose backend is the eval cache. Live misses go to Gemini (or FakeBackend when LLM_FAKE/no key)."""
    if offline:
        real: Backend | None = None
    elif inner is not None:
        real = inner
    elif settings.llm_fake or not settings.google_api_key:
        real = FakeBackend()
    else:
        from app.llm import GeminiBackend

        real = GeminiBackend(settings.google_api_key)
    backend = CachingBackend(real, cache_path or settings.path(settings.eval_cache_path), offline=offline)
    return LLM(settings, backend=backend), backend
