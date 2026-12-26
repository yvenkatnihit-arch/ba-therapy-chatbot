"""Generation gold set (33 cases) through both engines, on the SAME model answers.

    uv run --extra nemo python scripts/compare_gold.py

The old engine runs live and every Gemini answer is recorded, keyed by the exact prompt. The LangGraph engine then runs
with the network off on that recording: a prompt that differs by one character is a cache miss and is reported.
Writes eval/results/engine/langgraph_gold.json.
"""
from __future__ import annotations

import json
import os
import statistics as st
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SHARDS = 4                                     # processes; each needs about 0.5 GB


def shard(k: int, out: Path) -> None:
    from app import logs
    from app.config import load_settings
    from app.llm import LLM, GeminiBackend
    from app.pipeline import Pipeline
    from eval import gen_pipeline
    from eval.cache import CachingBackend
    from eval.suites.generation import evaluate_reply, load_gold
    from tests.parity.harness import load_reference
    s = load_settings()
    logs.configure("ERROR", s.log_hmac_salt)
    health, real = Counter(), logs.event

    def watch(name, /, level="INFO", **kw):            # a guardrail that fails open is invisible in the replies
        if name in ("nemo_output_opinion", "semantic_output_unavailable", "l1_unavailable"):
            health[f"{name}:{kw.get('result', kw.get('error_type'))}"] += 1
        real(name, level=level, **kw)
    logs.event = watch
    rows = []
    for case in load_gold()[k::SHARDS]:
        row: dict = {"id": case["id"]}
        for name, cls, offline in (("plain", load_reference(), False), ("langgraph", Pipeline, True)):
            gen_pipeline.Pipeline = cls
            be = CachingBackend(None if offline else GeminiBackend(s.google_api_key), out / f"c{k}.sqlite", offline)
            gen_pipeline.set_llm(LLM(s, backend=be))
            try:
                r = gen_pipeline.eval_reply(case)
                row[name] = {"scores": evaluate_reply(case, r, s.llm_reply_max_words), "route": r["route"],
                             "reply": r["reply_text"], "sources": sorted((k_, v["ref"]) for k_, v in r["sources"].items())}
            except Exception as e:  # noqa: BLE001
                row[name] = {"error": type(e).__name__}
        rows.append(row)
    (out / f"h{k}.json").write_text(json.dumps(health), encoding="utf-8")
    (out / f"r{k}.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)                                # NeMo's idle worker threads would hold the exit


def main() -> None:
    out = Path(tempfile.mkdtemp(prefix="gold_"))
    procs = [subprocess.Popen([sys.executable, __file__, str(k), str(out)], cwd=ROOT) for k in range(SHARDS)]
    codes = [p.wait() for p in procs]
    rows = [r for k in range(SHARDS) for r in json.loads((out / f"r{k}.json").read_text(encoding="utf-8"))]
    ok = [r for r in rows if "error" not in r["plain"] and "error" not in r["langgraph"]]

    def mean(engine: str) -> dict:
        keys = sorted({m for r in ok for m in r[engine]["scores"]} - {"latency_ms", "cost_usd"})
        return {m: round(st.mean(r[engine]["scores"][m] for r in ok if m in r[engine]["scores"]), 4) for m in keys}
    res = {"cases": len(rows), "completed_by_both": len(ok), "shard_exit_codes": codes,
           "errors": {r["id"]: [r["plain"].get("error"), r["langgraph"].get("error")] for r in rows if r not in ok},
           "same_route": sum(r["plain"]["route"] == r["langgraph"]["route"] for r in ok),
           "same_reply": sum(r["plain"]["reply"] == r["langgraph"]["reply"] for r in ok),
           "same_sources": sum(r["plain"]["sources"] == r["langgraph"]["sources"] for r in ok),
           "different": [r["id"] for r in ok if r["plain"]["reply"] != r["langgraph"]["reply"]],
           "guardrail_health_both_engines": dict(sum((Counter(json.loads((out / f"h{k}.json").read_text()))
                                                      for k in range(SHARDS)), Counter())),
           "plain": mean("plain"), "langgraph": mean("langgraph")}
    p = ROOT / "eval" / "results" / "engine" / "langgraph_gold.json"
    p.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    (out / "rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1), "\nrows:", out / "rows.json")


if __name__ == "__main__":
    shard(int(sys.argv[1]), Path(sys.argv[2])) if len(sys.argv) > 1 else main()
