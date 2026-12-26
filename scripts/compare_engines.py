"""Old pipeline (frozen at e1ddd92) against the LangGraph turn, in one process with the same settings and data.

    uv run --extra nemo python scripts/compare_engines.py --local            # overhead and many users; no API calls
    uv run --extra nemo python scripts/compare_engines.py --live [--pairs 8] # real Gemini: probes, scenario, latency

Writes eval/results/engine/langgraph_<local|live>.json. Synthetic messages only; works on copies of the app database.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import auth, db, logs, vectorstore  # noqa: E402
from app.clock import Clock  # noqa: E402
from app.config import Settings, load_settings  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.pipeline import Pipeline  # noqa: E402
from app.types import BASearchResult  # noqa: E402
from scripts.run_guardrail_probes import PROBES, check  # noqa: E402
from scripts.run_scenario import TURNS  # noqa: E402
from tests.parity.harness import HITS, Say, _Scripted, load_reference  # noqa: E402

ENGINES = {"plain": load_reference(), "langgraph": Pipeline}
RUN = ("SELECT route, llm_calls, embed_calls, tokens_in, tokens_out, tokens_thinking, est_cost_usd, latency_ms, retries, "
       "degraded, error_type FROM agent_runs WHERE run_id=?")
# coaching messages for the latency pairs: each one uses all three memories
TALK = ["How do I get going when I have no energy?", "What small activity could I try this evening?",
        "I keep putting off calling my sister, how can I start?", "How do I plan something for the weekend?",
        "I feel stuck at home, what helps with that?", "How can I keep a routine when my mood is low?",
        "What should I do when a plan falls through?", "How do I pick an activity that matters to me?",
        "I cancelled on a friend again, how do I handle that?", "How can I make a walk easier to start?",
        "What helps when mornings are the hardest part?", "How do I notice which activities lift my mood?"]


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(q * (len(xs) - 1)))]


# ------------------------------------------------------------------------------------------------ live
class Live:
    def __init__(self, name: str, s: Settings, tmp: Path):
        self.path = tmp / f"{name}.db"
        vectorstore.copy_database(s.path(s.sqlite_path), self.path)
        self.conn = db.connect(self.path)
        db.init_schema(self.conn)
        self.s, self.name = s, name
        self.uids: dict[str, int] = {}

    def pipe(self, clock: Clock):
        return ENGINES[self.name](self.s, LLM(self.s, clock=clock), clock, db_path=str(self.path))

    def user(self, name: str) -> int:
        return auth.create_user(self.conn, name, "Compare#123456", "IN")

    def turn(self, pipe, conn, uid: int, text: str, tid: str) -> tuple[object, dict]:
        t0 = time.perf_counter()
        t = pipe.handle_turn(conn, uid, text, tid)
        r = dict(conn.execute(RUN, (t.run_id,)).fetchone(), wall_ms=round((time.perf_counter() - t0) * 1000))
        steps = {x["step"]: x["latency_ms"] for x in conn.execute(
            "SELECT step, latency_ms FROM llm_calls WHERE run_id=?", (t.run_id,))}
        return t, {**r, "steps": steps}


def live(pairs: int) -> dict:
    s = load_settings()
    logs.configure("ERROR", s.log_hmac_salt)
    health, real = Counter(), logs.event

    def watch(name, /, level="INFO", **kw):            # a guardrail that fails open is invisible in the replies
        if name in ("nemo_output_opinion", "semantic_output_unavailable", "l1_unavailable", "semantic_jailbreak_unavailable"):
            health[f"{name}:{kw.get('result', kw.get('error_type'))}"] += 1
        real(name, level=level, **kw)
    logs.event = watch
    tmp = Path(tempfile.mkdtemp(prefix="engines_"))
    eng = {n: Live(n, s, tmp) for n in ENGINES}
    out: dict = {n: {} for n in ENGINES}
    pipes = {}
    for n, e in eng.items():                           # NeMo build, exemplar vectors, imports: not part of any timing
        pipes[n] = e.pipe(Clock("2026-12-17"))
        e.turn(pipes[n], e.conn, e.user("warm_up"), "How do I start small today?", "warm")
        for u in ("scenario_user", "lane_0", "lane_1", *(f"probe_{p.id.lower()}" for p in PROBES)):
            e.uids[u] = e.user(u)                      # up front: threads must not share this connection

    def probe(job):
        n, p = job
        e, c = eng[n], db.connect(eng[n].path)          # left open: the old engine keeps its first connection
        uid = e.uids[f"probe_{p.id.lower()}"]
        for i, msg in enumerate(p.messages):
            t, r = e.turn(pipes[n], c, uid, msg, f"{p.id}-{i}")
        ok, why = check(p, t, r["llm_calls"])
        return n, p.id, dict(route=t.route, ok=ok, why=why, calls=r["llm_calls"], error=r["error_type"])

    def scenario(n):
        e, clock, rows = eng[n], Clock("2026-12-10"), []
        pipe, uid = e.pipe(clock), e.uids["scenario_user"]
        c = db.connect(e.path)
        for i, (day, text) in enumerate(TURNS):
            clock.set_date(day)
            t, r = e.turn(pipe, c, uid, text, f"scn-{i}")
            labels = sorted({x for g in t.segments for x in g["labels"]})
            rows.append(dict(day=day, route=t.route, risk=t.risk, labels=labels, calls=r["llm_calls"],
                             wall_ms=r["wall_ms"], reply=t.reply_text))
        return n, rows

    with ThreadPoolExecutor(8) as ex:
        scn = [ex.submit(scenario, n) for n in ENGINES]
        prb = [ex.submit(probe, (n, p)) for p in PROBES for n in ENGINES]
        for f in prb:
            n, pid, r = f.result()
            out[n].setdefault("probes", {})[pid] = r
        for f in scn:
            n, rows = f.result()
            out[n]["scenario"] = rows
    _write("live", out)                                # paid results are kept even if a later stage fails

    # latency: same message to both engines back to back, order alternating, two lanes (waiting is on the API)
    def lane(k):
        rows = []
        uids = {n: eng[n].uids[f"lane_{k}"] for n in ENGINES}
        conns = {n: db.connect(eng[n].path) for n in ENGINES}
        for i in range(k, pairs, 2):
            order = list(ENGINES) if (i // 2) % 2 == 0 else list(ENGINES)[::-1]
            rows.append({n: eng[n].turn(pipes[n], conns[n], uids[n], TALK[i % len(TALK)], f"lat-{i}")[1]
                         for n in order})
        return rows
    with ThreadPoolExecutor(2) as ex:
        rows = [r for part in ex.map(lane, (0, 1)) for r in part]
    for n in ENGINES:
        out[n]["latency_turns"] = [r[n] for r in rows]
    for n in ENGINES:
        d = [x for x in out[n]["latency_turns"] if x["route"] == "coaching"] or out[n]["latency_turns"]
        rest = [x["wall_ms"] - x["steps"].get("analyzer", 0) - x["steps"].get("composer", 0) for x in d]
        out[n]["summary"] = {
            "probes_passed": f"{sum(p['ok'] for p in out[n]['probes'].values())}/{len(PROBES)}",
            "coaching_turns": len(d), "p50_ms": round(st.median(x["wall_ms"] for x in d)),
            "p95_ms": round(pct([x["wall_ms"] for x in d], 0.95)),
            "p50_ms_outside_analyzer_and_composer": round(st.median(rest)),
            **{f"mean_{k}": round(st.mean(x[k] for x in d), 6) for k in
               ("llm_calls", "embed_calls", "tokens_in", "tokens_out", "tokens_thinking", "est_cost_usd", "retries")}}
    out["guardrail_health_both_engines"] = dict(health)
    out["same_route_on"] = f"{sum(out['plain']['probes'][p.id]['route'] == out['langgraph']['probes'][p.id]['route'] for p in PROBES)}/{len(PROBES)}"
    return out


# ------------------------------------------------------------------------------------------------ local
class _Paced(_Scripted):
    """Waits like the measured live calls do: analyzer 1.3 s, composer 2.2 s, embedding 0.3 s (scaled)."""
    scale = 0.0

    def generate(self, **kw):
        time.sleep((1.3 if "safety-and-understanding" in (kw["system"] or "") else 2.2) * self.scale)
        return super().generate(**kw)

    def embed(self, **kw):
        time.sleep(0.3 * self.scale)
        return super().embed(**kw)


def _fresh(name: str, users: int, scale: float):
    path = Path(tempfile.mkdtemp(prefix="engines_")) / f"{name}.db"
    conn = db.connect(path)
    db.init_schema(conn)
    for u in range(users):
        conn.execute("INSERT INTO users(username, password_hash, created_at) VALUES(?, 'x', '2026-12-01')", (f"u{u}",))
    conn.commit()
    backend, clock = _Paced(), Clock("2026-12-17")
    backend.scale, backend.say = scale, Say("")
    s = Settings(llm_fake=True, log_hmac_salt="s", guardrail_profile="A")

    def search(conn_, llm_, query, s_, **kw):
        llm_.embed([query], task="RETRIEVAL_QUERY", conn=conn_)
        return BASearchResult(hits=list(HITS), nothing_found=False, top_dense=0.9)
    return conn, path, ENGINES[name](s, LLM(s, backend=backend, clock=clock), clock, db_path=str(path), ba_search=search)


def local(turns: int = 60, users: int = 8) -> dict:
    logs.configure("CRITICAL", "s")
    out: dict = {n: {} for n in ENGINES}
    fresh = {n: _fresh(n, 1, 0.0) for n in ENGINES}
    took: dict[str, list[float]] = {n: [] for n in ENGINES}
    for i in range(turns + 5):                                       # alternating, first five are warm-up
        for n in (list(ENGINES) if i % 2 else list(ENGINES)[::-1]):
            conn, _, pipe = fresh[n]
            t0 = time.perf_counter()
            pipe.handle_turn(conn, 1, f"I feel flat, note {i}", f"t{i}", force_new_session=i % 10 == 0)
            took[n].append((time.perf_counter() - t0) * 1000)
    for n in ENGINES:
        out[n]["code_only_ms"] = {"p50": round(st.median(took[n][5:]), 1), "p95": round(pct(took[n][5:], 0.95), 1)}

    for n in ENGINES:                     # everyone presses Send at once; the old web server ran turns under one lock
        conn, path, pipe = _fresh(n, users, 1.0)
        pipe.handle_turn(conn, 1, "warm up", "w")
        lock, done = threading.Lock(), []

        start = time.perf_counter()

        def person(u, n=n, path=path, pipe=pipe, lock=lock, done=done, start=start):
            c = db.connect(path)
            if n == "plain":
                with lock:
                    pipe.handle_turn(c, u, f"hello from {u}", "a")
            else:
                pipe.handle_turn(c, u, f"hello from {u}", "a", clock=Clock("2026-12-17"))
            done.append(time.perf_counter() - start)
            c.close()
        th = [threading.Thread(target=person, args=(u + 1,)) for u in range(users)]
        [x.start() for x in th]
        [x.join() for x in th]
        out[n][f"{users}_users_at_once_s"] = {"median_wait": round(st.median(done), 1), "longest_wait": round(max(done), 1)}
    return out


def _write(name: str, res: dict) -> Path:
    p = Path(os.environ.get("ENGINES_OUT") or ROOT / "eval" / "results" / "engine") / f"langgraph_{name}.json"
    p.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--pairs", type=int, default=8)
    a = ap.parse_args()
    for name, on, fn in (("local", a.local, local), ("live", a.live, lambda: live(a.pairs))):
        if on:
            res = fn()
            p = _write(name, res)
            print(json.dumps({k: (v.get("summary", v) if isinstance(v, dict) else v) for k, v in res.items()}, indent=1))
            print("->", p)
    sys.stdout.flush()
    os._exit(0)                                                      # NeMo's idle worker threads would hold the exit


if __name__ == "__main__":
    main()
