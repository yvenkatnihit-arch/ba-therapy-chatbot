"""Runs the same chat through the frozen pre-LangGraph pipeline and the graph, and records everything observable.

`reference/pipeline_e1ddd92.py` is a byte-for-byte copy of `app/pipeline.py` at commit e1ddd92 (a test checks its git
blob id). It is loaded as a module of the `app` package, so both versions share every other module: any difference
found here comes from the orchestration.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from app import auth, db, logs, vectorstore
from app.clock import Clock
from app.config import Settings
from app.llm import LLM, FakeBackend, LLMError, RawResponse
from app.pipeline import Pipeline
from app.types import BAHit, BASearchResult

REFERENCE = Path(__file__).parent / "reference" / "pipeline_e1ddd92.py"
REFERENCE_BLOB = "64d74da0347bf49190741687481724aba1431604"      # git rev-parse e1ddd92:app/pipeline.py

HITS = [BAHit(chunk_id="c-leeds-12", doc_id="11_leeds", doc_label="Leeds BA-M manual", page=12, score=1.0,
              dense_score=0.9, text="Avoidance keeps low mood going. Start with a small, specific activity."),
        BAHit(chunk_id="c-nhs-3", doc_id="02_nhs", doc_label="NHS BA guide", page=3, score=0.9, dense_score=0.8,
              text="Plan activities for a set day and time.", is_case_example=True)]


def load_reference():
    name = "app._pipeline_e1ddd92"                                # inside `app`, so its relative imports resolve
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, REFERENCE)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name].Pipeline


def reference_blob() -> str:
    data = REFERENCE.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@dataclass
class Say:
    """One user message and the conditions it is sent under."""
    text: str
    day: str = "2026-12-10"
    minutes_later: int = 0
    turn_id: str | None = None                                    # default: a new id per message
    analysis: dict = field(default_factory=dict)                  # merged over the default analyzer output
    reply: dict | None = None                                     # composer output (default: cites every source)
    analyzer_down: str = ""                                       # LLMError kind
    composer_down: str = ""
    embed_down: tuple[str, ...] = ()                              # embedding tasks or texts that fail
    ba: str = "found"                                             # found | weak | empty
    nemo_in: str = "ok"
    nemo_out: str = "ok"
    new_session: bool = False
    safe: bool = False
    profile: object = None


class _Scripted(FakeBackend):
    """Deterministic model: answers depend only on the current `Say`. Records prompts and embeddings (thread-safe)."""

    def __init__(self):
        super().__init__()
        self.say: Say = Say("")
        self.prompts: list[tuple] = []
        self.embeds: list[tuple] = []
        self._l = threading.Lock()

    def generate(self, *, model, system, contents, schema, max_output_tokens, thinking, temperature):
        step = ("analyzer" if "safety-and-understanding" in (system or "") else
                "composer" if schema is not None and "segments" in getattr(schema, "model_fields", {}) else "summary")
        with self._l:
            self.prompts.append((step, model, system, contents, max_output_tokens, str(thinking), temperature))
        s = self.say
        down = {"analyzer": s.analyzer_down, "composer": s.composer_down}.get(step, "")
        if down:
            raise LLMError(down)
        text = self._answer(step, contents)
        return RawResponse(text=text, tokens_in=len(contents) // 4, tokens_out=len(text) // 4)

    def _answer(self, step, contents) -> str:
        s = self.say
        if step == "analyzer":
            a = {"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": "avoidance small step",
                 "memory_query": "tired low energy", "new_facts": [], "status_updates": [], **s.analysis}
            if a.pop("skip_first_open_fact", False):
                f = re.search(r"\[F(\d+)\]", contents)
                a["status_updates"] = [{"fact_id": int(f.group(1)), "status": "skipped"}] if f else []
            return json.dumps(a)
        if step == "composer":
            if s.reply is not None:
                return json.dumps(s.reply)
            ids = re.findall(r'(?:ba_source|chat_memory) id="([SC]\d)"|\[(R\d+)\]', contents)
            segs = [{"text": f"Here is one small idea for you, part {n}.", "source_ids": [a or b]}
                    for n, (a, b) in enumerate(ids, 1)]
            return json.dumps({"segments": segs or [{"text": "How was your day so far?", "source_ids": ["NONE"]}],
                               "nothing_found": False, "asks_followup": True})
        return "The user felt tired and planned a short walk."

    def embed(self, *, model, texts, task, dim):
        with self._l:
            self.embeds.append((task, tuple(texts)))
        if task in self.say.embed_down or any(t in self.say.embed_down for t in texts):
            raise LLMError("auth")                                 # a kind that is not retried
        return super().embed(model=model, texts=texts, task=task, dim=dim)


class _Nemo:
    enabled = True

    def __init__(self, backend, seen):
        self.b, self.seen = backend, seen

    def second_opinion(self, text):
        self.seen.append(("in", text))
        return SimpleNamespace(opinion=self.b.say.nemo_in)

    def output_opinion(self, text):
        self.seen.append(("out", text))
        return SimpleNamespace(opinion=self.b.say.nemo_out)


@contextmanager
def _events():
    got, real, lock = [], logs.event, threading.Lock()

    def event(name, /, level="INFO", **kw):
        with lock:
            got.append((name, tuple(sorted((k, str(v)) for k, v in kw.items()
                                           if k not in ("run_id", "latency_ms", "cached")))))
    logs.event = event
    try:
        yield got
    finally:
        logs.event = real


def _dump(conn) -> dict:
    """Every stored row that belongs to a chat, without clock times, durations and random ids."""
    q = {
        "users": "SELECT username, country, risk_state, date(risk_updated_at) FROM users",
        "sessions": "SELECT id, date(started_at), end_reason, summary, summary_status, rolling_summary, "
                    "rolling_upto_seq FROM sessions ORDER BY id",
        "messages": "SELECT id, session_id, seq, client_turn_id, role, content, rendered_json, date(created_at_app), "
                    "route, safety_label, risk, prompt_version, embed_model, text_hash, exclude_from_memory "
                    "FROM messages ORDER BY id",
        "facts": "SELECT id, fact_type, slot_key, value_text, status, event_date, numeric_value, source_message_id, "
                 "session_id, supersedes_id, is_current, change_kind, confidence FROM facts ORDER BY id",
        "agent_runs": "SELECT session_id, date(started_at), route, llm_calls, embed_calls, tokens_in, tokens_out, "
                      "est_cost_usd, retries, degraded, error_type, prompt_version FROM agent_runs ORDER BY rowid",
        "llm_calls": "SELECT step, model, prompt_version, tokens_in, tokens_out, est_cost_usd, status, retries, "
                     "truncated_blocks FROM llm_calls ORDER BY step, tokens_in, tokens_out",
    }
    out = {k: [tuple(r) for r in conn.execute(v)] for k, v in q.items()}
    out["chat_vectors"] = sorted(vectorstore.store_for(conn).chat.get(include=[])["ids"], key=int)
    return out


def run_chat(cls, chat: list[Say], path: Path, *, profile: str = "D", nemo_input: str = "false", country: str = "IN",
             one_connection: bool = True, **settings) -> dict:
    """Play `chat` on a fresh database with pipeline class `cls`. `one_connection` keeps a single connection for the
    whole chat; the apps open a new one per message, which is what broke the old output check (D64)."""
    conn = db.connect(path)
    db.init_schema(conn)
    conn.execute("INSERT INTO users(username, password_hash, country, created_at) VALUES('alex', 'x', ?, '2026-12-01')",
                 (country,))                                      # no login here, so no slow password hash
    conn.commit()
    uid = auth.get_user(conn, 1)["id"]
    s = Settings(llm_fake=True, log_hmac_salt="s", guardrail_profile=profile, guardrail_nemo_input=nemo_input,
                 **settings)
    clock, backend, nemo_seen = Clock(chat[0].day), _Scripted(), []

    def search(conn_, llm_, query, s_, **kw):
        llm_.embed([query], task="RETRIEVAL_QUERY", conn=conn_)
        found = {"found": HITS, "weak": HITS[:1], "empty": []}[backend.say.ba]
        return BASearchResult(hits=list(found), nothing_found=backend.say.ba != "found", top_dense=0.7)

    pipe = cls(s, LLM(s, backend=backend, clock=clock), clock, db_path=str(path), ba_search=search)
    if profile:
        pipe._nemo_live = _Nemo(backend, nemo_seen)
    turns = []
    with _events() as events:
        for n, say in enumerate(chat):
            backend.say = say
            clock.set_date(say.day)
            clock.advance(minutes=say.minutes_later)
            c = conn if one_connection else db.connect(path)
            try:
                t = pipe.handle_turn(c, uid, say.text, say.turn_id or f"t{n}", force_new_session=say.new_session,
                                     user_confirmed_safe=say.safe, profile=say.profile)
                turns.append(dict(route=t.route, segments=t.segments, text=t.reply_text, risk=t.risk,
                                  degraded=t.degraded, debug=t.debug))
            except Exception as e:  # noqa: BLE001 - a crash is an outcome to compare too
                turns.append(dict(crash=type(e).__name__, kind=getattr(e, "kind", "")))
            finally:
                if c is not conn:
                    c.close()
    out = {"turns": turns, "prompts": Counter(backend.prompts), "embeds": Counter(backend.embeds),
           "nemo": Counter(nemo_seen), "events": Counter(events), "db": _dump(conn)}
    conn.close()
    return out


def run_both(chat: list[Say], tmp: Path, **kw) -> tuple[dict, dict]:
    return (run_chat(load_reference(), chat, tmp / "old.db", **kw), run_chat(Pipeline, chat, tmp / "new.db", **kw))
