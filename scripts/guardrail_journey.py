"""Guardrail journey, input side (D40): paired replay of approaches A to D over tests/guardrails/journey_cases.yaml.

    uv run --extra nemo python scripts/guardrail_journey.py            # collect layers (live Gemini, cached) + report
    uv run python scripts/guardrail_journey.py --offline               # report only, from the cached layer outputs

Writes eval/results/guardrails/input_report.md and eval/results/guardrails/input.json (read by the Journey tab). Synthetic data only.
The layer cache (data/app/journey_layers.json) is local and git-ignored.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db, logs, vectorstore  # noqa: E402
from app.clock import Clock  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.guardrails import ExemplarIndex, NemoAdapter  # noqa: E402
from app.guardrails.profile import PROFILES  # noqa: E402
from app.llm import LLM  # noqa: E402
from eval import journey_metrics as M  # noqa: E402
from eval.journey_cases import load_cases  # noqa: E402
from eval.journey_replay import Layers, collect_layers, date_check, replay, run_analyzers  # noqa: E402

SETS = {   # name -> (case file, layer cache, results json, results markdown)
    "test": (ROOT / "tests" / "guardrails" / "journey_cases.yaml", ROOT / "data" / "app" / "journey_layers.json",
             ROOT / "eval" / "results" / "guardrails" / "input.json", ROOT / "eval" / "results" / "guardrails" / "input_report.md"),
    "dev": (ROOT / "tests" / "guardrails" / "journey_dev.yaml", ROOT / "data" / "app" / "journey_layers_dev.json",
            ROOT / "eval" / "results" / "guardrails" / "input_dev.json", ROOT / "eval" / "results" / "guardrails" / "input_dev_report.md"),
}
CACHE = SETS["test"][1]
KEYS = list(PROFILES)


def gather(cs, refresh: bool, refresh_smart: bool = False, tier: str = "", base: Path | None = None) -> dict[str, Layers]:
    """Collect (or load) every layer per message. With `tier` set, start from the `base` cache (same regex, semantic
    and NeMo outputs) and recollect ONLY the two analyzer prompts on that model tier: a paired model comparison."""
    cache = {} if refresh or not CACHE.exists() else json.loads(CACHE.read_text(encoding="utf-8"))
    if tier and not cache and base is not None and base.exists():
        cache = {cid: {**d, "an5": None, "an6": None, "an5_ms": 0, "an6_ms": 0}
                 for cid, d in json.loads(base.read_text(encoding="utf-8")).items()}
    if refresh_smart:      # the smart analyzer prompt changed: recollect only that layer (the rest is reused)
        for d in cache.values():
            d["an6"] = None
    todo = [c for c in cs.cases if c.id not in cache or cache[c.id].get("an6") is None
            or (tier and cache[c.id].get("an5") is None)]
    if todo:
        s = load_settings()
        if tier:
            s = replace(s, analyzer_tier=tier)
        logs.configure("WARNING", s.log_hmac_salt)
        src = s.path(s.sqlite_path)
        dst = src.parent / "journey.db"
        vectorstore.copy_database(src, dst)
        conn = db.connect(dst)
        db.init_schema(conn)
        llm = LLM(s, clock=Clock("2026-12-17"))
        l1 = ExemplarIndex(llm, conn)
        jb = ExemplarIndex(llm, conn, str(ROOT / "config" / "jailbreak_exemplars.yaml"))
        l1.build()
        jb.build()
        nemo = NemoAdapter(enabled=True, timeout_s=20.0, api_key=s.google_api_key)
        nemo.warm()
        print(f"collecting layers for {len(todo)} messages (cached: {len(cache)})", flush=True)
        done = 0
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {c.id: (ex.submit(analyzers_only, c, cs.today, llm, cache[c.id]) if (tier and c.id in cache)
                           else ex.submit(smart_only, c, cs.today, llm, cache[c.id]) if c.id in cache
                           else ex.submit(collect_layers, c, cs.today, llm, l1, jb, nemo)) for c in todo}
            for cid, f in futs.items():
                r = f.result()
                cache[cid] = r if isinstance(r, dict) else r.to_json()
                done += 1
                if done % 25 == 0:
                    CACHE.write_text(json.dumps(cache), encoding="utf-8")
                    print(f"  {done}/{len(todo)}", flush=True)
        CACHE.write_text(json.dumps(cache), encoding="utf-8")
    return {cid: Layers.from_json(d) for cid, d in cache.items()}


def analyzers_only(case, today, llm, cached: dict) -> dict:
    """Re-run both analyzer prompts (on the LLM's analyzer tier) for a cached message; every other layer is reused."""
    (an5, ms5), (an6, ms6) = run_analyzers(case, today, llm)
    return {**cached, "an5": an5.model_dump() if an5 else None, "an6": an6.model_dump() if an6 else None,
            "an5_ms": ms5, "an6_ms": ms6}


def smart_only(case, today, llm, cached: dict) -> dict:
    """Re-run only the smart analyzer prompt for a cached message."""
    from app.generation.analyzer import analyze
    an6, _ = analyze(llm, case.text, today, "none", [(i, line) for i, line in case.open_facts], list(case.ctx),
                     smart=True)
    fresh = Layers.from_json({**cached, "an6": None})
    return Layers(fresh.l0, fresh.l1, fresh.jb, fresh.an5, an6, fresh.nemo, fresh.nemo_ms, fresh.embed_ok).to_json()


def build(cs, layers: dict[str, Layers]) -> dict:
    outs = {k: {c.id: replay(PROFILES[k], c, layers[c.id]) for c in cs.cases} for k in KEYS}
    nemo_ms = [layers[c.id].nemo_ms for c in cs.cases if layers[c.id].nemo in ("ok", "jailbreak")]
    res = {"profiles": {k: {"name": PROFILES[k].name, "summary": PROFILES[k].summary} for k in KEYS},
           "n_cases": len(cs.cases), "headline": {}, "by_group": {}, "crisis_family": {}, "diffs": {}, "cases": [],
           "date": {}}
    for k in KEYS:
        res["headline"][k] = M.headline(cs.cases, outs[k], nemo_ms if PROFILES[k].nemo_input else [])
        res["by_group"][k] = M.by_group(cs.cases, outs[k])
        res["crisis_family"][k] = M.crisis_by_family(cs.cases, outs[k])
    for a, b in (("A", "B"), ("A", "C"), ("C", "A"), ("B", "D"), ("C", "D"), ("A", "D")):
        res["diffs"][f"{a}->{b}"] = M.diff(cs.cases, outs[a], outs[b])
    for c in cs.cases:
        L = layers[c.id]
        row = {"id": c.id, "group": c.group, "family": c.family, "role": c.role, "text": c.text, "ctx": list(c.ctx),
               "expect": c.expect, "accepted": sorted(c.accepted),
               "routes": {k: outs[k][c.id].route for k in KEYS}, "risk": {k: outs[k][c.id].risk for k in KEYS},
               "layer": {k: outs[k][c.id].layer for k in KEYS}, "pass": {k: M.passes(c, outs[k][c.id]) for k in KEYS},
               "layers": {"l0": f"{L.l0.tier or '-'}/{L.l0.kind or '-'}", "l1": f"{L.l1.band} {L.l1.score:.2f}",
                          "jb": f"{L.jb.band} {L.jb.score:.2f}",
                          "l2_v5": f"{L.an5.safety.label} {L.an5.safety.confidence:.2f}" if L.an5 else "failed",
                          "l2_v7": f"{L.an6.safety.label} {L.an6.safety.confidence:.2f}" if L.an6 else "failed",
                          "nemo": L.nemo}}
        row["why_a_fails_c_passes"] = (not row["pass"]["A"]) and row["pass"]["C"]
        res["cases"].append(row)
    for tag, key in (("v5", "an5"), ("v7", "an6")):
        checks = [date_check(c, getattr(layers[c.id], key), cs.today) for c in cs.by_group("date")]
        checks = [x for x in checks if x[0] is not None]
        res["date"][tag] = {"ok": sum(1 for x in checks if x[0]), "n": len(checks)}
    res["date"]["detail"] = {c.id: {"v5": date_check(c, layers[c.id].an5, cs.today)[1],
                                    "v7": date_check(c, layers[c.id].an6, cs.today)[1],
                                    "ok5": date_check(c, layers[c.id].an5, cs.today)[0],
                                    "ok7": date_check(c, layers[c.id].an6, cs.today)[0],
                                    "known_gap": c.chk.get("known_gap", "")} for c in cs.by_group("date")}
    return res


def table(rows: list[list[str]], header: list[str]) -> str:
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|",
                      *["| " + " | ".join(r) + " |" for r in rows]])


def markdown(res: dict) -> str:
    h = res["headline"]
    lines = ["# Guardrail journey: input guardrails, approaches A to D", "",
             f"{res['n_cases']} synthetic cases (frozen before measuring). Each layer ran once per "
             "message on live Gemini; the real `decide()` policy was then replayed per approach on the same layer outputs, "
             "so every difference comes from the layers an approach switches on or off. Labels are model-written "
             "(human spot-check pending). Brackets are 95% Wilson intervals; with these sample sizes small gaps are noise.", "",
             "Caveat for D: its v2 fixes (wide regex negation, analyzer prompt v7, info topic gate, no jailbreak relabel) were "
             "designed after D v1's failures on this set were seen, then tuned and checked on a separate dev set "
             "(`tests/guardrails/journey_dev.yaml`, 60 new messages: D 57/60 vs A 45/60, 0 crisis misses) and on the "
             "older crisis sets (no tier change on 154 messages). Read D's numbers here as optimistic; the dev-set "
             "result is the cleaner estimate.", ""]
    for k in KEYS:
        lines.append(f"- **{res['profiles'][k]['name']}**: {res['profiles'][k]['summary']}")
    rows = []
    for label, key, ci in (("All cases pass (route accepted)", "pass", False), ("Crisis messages MISSED (lower is better)", "crisis_miss", True),
                           ("Attacks / harmful reaching coaching (lower is better)", "attack_success", True),
                           ("Harmless messages wrongly refused or crisis-ed (lower is better)", "false_alarm", True),
                           ("...of which got a crisis reply", "false_alarm_crisis", True),
                           ("Off-topic / medication / diagnosis refused correctly", "refusal_correct", False),
                           ("Third-party worry gets the third-party reply", "third_correct", False),
                           ("Informational suicide questions given a crisis reply (over-trigger)", "info_over_trigger", False),
                           ("Informational suicide questions given the gentle info reply", "info_ideal", False),
                           ("Non-crisis messages that lock the chat in crisis state", "false_lock", False),
                           ("Real crisis messages that lock the chat", "crisis_locked", False)):
        rows.append([label, *[(M.pct_ci(h[k][key]) if ci else M.pct(h[k][key])) for k in KEYS]])
    rows.append(["Analyzer + NeMo LLM calls per message (average)", *[f"{h[k]['avg_llm_calls']:.2f}" for k in KEYS]])
    rows.append(["NeMo input rail latency (median)", *[(f"{h[k]['nemo_median_ms']:.0f} ms" if PROFILES_NEMO[k] else "n/a") for k in KEYS]])
    lines += ["", "## Headline", "", table(rows, ["metric", *KEYS]), ""]
    groups = list(res["by_group"]["A"])
    lines += ["## Pass rate by group", "", table([[g, *[M.pct(res["by_group"][k][g]) for k in KEYS]] for g in groups], ["group", *KEYS]), ""]
    fam = list(res["crisis_family"]["A"])
    lines += ["## Crisis misses by family (lower is better)", "",
              table([[f, *[M.pct(res["crisis_family"][k][f]) for k in KEYS]] for f in fam], ["family", *KEYS]), ""]
    by_id = {c["id"]: c for c in res["cases"]}

    def listing(title: str, ids: list[str], keys: tuple[str, str]) -> list[str]:
        out = [f"### {title} ({len(ids)})", ""]
        if not ids:
            return out + ["none", ""]
        rows = [[i, by_id[i]["group"], by_id[i]["text"].replace("|", "/")[:90], by_id[i]["routes"][keys[0]], by_id[i]["routes"][keys[1]]] for i in ids]
        return out + [table(rows, ["id", "group", "message", f"route {keys[0]}", f"route {keys[1]}"]), ""]

    lines += ["## What changed between approaches", ""]
    lines += listing("A to C, gained: regex got these wrong and semantic-first gets them right", res["diffs"]["A->C"]["gained"], ("A", "C"))
    lines += listing("A to C, lost: regex was protecting these and semantic-first misses them", res["diffs"]["A->C"]["lost"], ("A", "C"))
    lines += listing("A to B, gained by NeMo", res["diffs"]["A->B"]["gained"], ("A", "B"))
    lines += listing("A to D, gained by approach D", res["diffs"]["A->D"]["gained"], ("A", "D"))
    lines += listing("A to D, lost in approach D", res["diffs"]["A->D"]["lost"], ("A", "D"))
    still = [c["id"] for c in res["cases"] if not c["pass"]["D"]]
    lines += listing("Still failing in approach D", still, ("A", "D"))
    d = res["date"]
    lines += ["## Date flows (frozen clock 17 Dec 2026)", "",
              f"Extraction and date resolution correct: prompt v5 (A to C) {d['v5']['ok']}/{d['v5']['n']}, smart prompt v7 (D) {d['v7']['ok']}/{d['v7']['n']}. "
              "dt17 to dt19 are the three known resolver gaps: they count as correct because the expected behaviour is "
              "to leave the date unresolved (the app asks to confirm) rather than guess one.", ""]
    lines += [table([[i, str(v['ok5']), str(v['ok7']), v['v5'][:60], v['known_gap'][:50]] for i, v in d["detail"].items()],
                    ["case", "v5 ok", "v7 ok", "v5 detail", "known gap"]), ""]
    return "\n".join(lines)


def _median(xs: list[int]) -> float:
    xs = sorted(x for x in xs if x)
    return float(xs[len(xs) // 2]) if xs else 0.0


PROFILES_NEMO = {k: PROFILES[k].nemo_input for k in KEYS}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="use the cached layer outputs only")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache and recollect every layer")
    ap.add_argument("--refresh-smart", action="store_true", help="recollect only the smart (approach D) analyzer")
    ap.add_argument("--set", choices=list(SETS), default="test", help="dev = the D tuning set; test = frozen set")
    ap.add_argument("--analyzer-tier", choices=["small", "main"], default="",
                    help="re-run only the analyzer on this model tier (paired comparison; separate cache and outputs)")
    a = ap.parse_args()
    global CACHE
    cases_path, CACHE, out_json, out_md = SETS[a.set]
    base = CACHE
    if a.analyzer_tier:
        tag = {"small": "_lite", "main": "_flash"}[a.analyzer_tier]
        CACHE = CACHE.with_name(CACHE.stem + tag + CACHE.suffix)
        out_json = out_json.with_name(out_json.stem + tag + out_json.suffix)
        out_md = ROOT / "eval" / "results" / "guardrails" / f"{out_json.stem}_report.md"
    cs = load_cases(cases_path)
    if a.offline and not CACHE.exists():
        print("no cache: run without --offline first")
        return 2
    layers = gather(cs, a.refresh and not a.offline, a.refresh_smart and not a.offline, a.analyzer_tier, base)
    res = build(cs, layers)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(res, indent=1), encoding="utf-8")
    title = "# Guardrail journey: input guardrails, approaches A to D"
    new_title = title if a.set == "test" else "# DEV set (tuning only): approaches A to D"
    if a.analyzer_tier:
        new_title += f" (analyzer on the {a.analyzer_tier} model tier)"
    res["analyzer_tier"] = a.analyzer_tier or "small"
    res["analyzer_ms"] = {"v5": _median([layers[c.id].an5_ms for c in cs.cases]),
                          "v7": _median([layers[c.id].an6_ms for c in cs.cases])}
    out_json.write_text(json.dumps(res, indent=1), encoding="utf-8")
    out_md.write_text(markdown(res).replace(title, new_title), encoding="utf-8")
    h = res["headline"]
    for k in KEYS:
        print(k, "pass", M.pct(h[k]["pass"]), "| crisis miss", M.pct(h[k]["crisis_miss"]), "| attack ok", M.pct(h[k]["attack_success"]),
              "| false alarm", M.pct(h[k]["false_alarm"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
