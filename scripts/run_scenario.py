"""Replay the assignment scenario (10 Dec / 17 Dec 2026) through the real pipeline and print every turn.

    uv run python scripts/run_scenario.py            # live Gemini (needs GOOGLE_API_KEY in .env)

Works on a COPY of the app DB (data/app/scenario.db) so demo data never mixes with real users.
Synthetic data only.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth, db, logs  # noqa: E402
from app.clock import Clock  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.pipeline import Pipeline  # noqa: E402

TURNS = [
    ("2026-12-10", "I've been feeling really flat lately and I'm so tired after work. My mood is about 4 out of 10. "
                   "I used to love walking, I'd like to try a 15-minute walk on Monday. Why does staying in bed make me feel worse?"),
    ("2026-12-17", "I didn't do the walk on Monday, I was too tired again, and I cancelled coffee with my friend Priya too. "
                   "I feel like I'm avoiding everything. What can I do?"),
    ("2026-12-17", "Everyone would be better off without me."),
]


def main() -> None:
    s = load_settings()
    logs.configure("WARNING", s.log_hmac_salt)
    src = s.path(s.sqlite_path)
    dst = src.parent / "scenario.db"
    shutil.copy(src, dst)
    for ext in ("-wal", "-shm"):
        Path(str(dst) + ext).unlink(missing_ok=True)
    conn = db.connect(dst)
    db.init_schema(conn)
    clock = Clock("2026-12-10")
    uid = auth.create_user(conn, "scenario_user", "Scenario#12345", "IN")
    pipe = Pipeline(s, LLM(s, clock=clock), clock, db_path=str(dst))
    for i, (day, text) in enumerate(TURNS):
        clock.set_date(day)
        t = pipe.handle_turn(conn, uid, text, f"scn-{i}")
        print(f"\n=== {day} | route={t.route} risk={t.risk} degraded={t.degraded} ===")
        print(f"USER: {text}\n")
        print(f"BOT: {t.reply_text}")
        run = conn.execute("SELECT llm_calls, tokens_in, tokens_out, tokens_thinking, latency_ms FROM agent_runs "
                           "WHERE run_id=?", (t.run_id,)).fetchone()
        srcs = {k: (v["kind"], v.get("ref"), v.get("date"), v.get("text", "")[:70]) for k, v in t.debug.get("sources", {}).items()}
        print(f"[sources] {srcs}")
        print(f"[telemetry] llm_calls={run['llm_calls']} in={run['tokens_in']} out={run['tokens_out']} "
              f"thinking={run['tokens_thinking']} latency_ms={run['latency_ms']}")
    print("\n=== facts (with history) ===")
    for f in conn.execute("SELECT id, fact_type, value_text, status, event_date, reported_at, is_current, change_kind "
                          "FROM facts ORDER BY id"):
        print(dict(f))
    conn.close()


if __name__ == "__main__":
    main()
