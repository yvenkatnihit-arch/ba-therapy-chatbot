import json

import pytest

from eval import compare


def _run(tmp_path, name, run_id, per_query, telemetry=None, date="2026-12-24T10:00:00", prompts="analyzer@2+ab12cd34"):
    d = tmp_path / f"20261224-1000{name}_{run_id}"
    d.mkdir()
    (d / "per_query.json").write_text(json.dumps(per_query))
    (d / "meta.json").write_text(json.dumps({"run_id": run_id, "date": date, "prompt_versions": prompts}))
    (d / "telemetry.json").write_text(json.dumps(telemetry or {}))
    return d


def _tel(calls, tokens, ms, cost):
    return {"retrieval": {"generate_calls": calls, "embed_calls": 0, "tokens_in": tokens, "tokens_out": 0,
                          "tokens_thinking": 0, "latency_ms": ms, "cost_usd": cost}}


def test_binary_clear_difference():
    # 9 wins, 1 loss, 10 ties over 20 queries
    a = [0] * 9 + [1] + [1] * 5 + [0] * 5
    b = [1] * 9 + [0] + [1] * 5 + [0] * 5
    c = compare.compare_vectors(a, b)
    assert (c.wins, c.losses, c.ties) == (9, 1, 10) and c.binary
    assert c.p_value == pytest.approx(2 * 11 / 1024)                       # McNemar exact, b=1 c=9
    assert c.diff == pytest.approx(0.4) and c.ci_low > 0
    assert c.clear and "CLEAR DIFFERENCE (B better)" in c.verdict


def test_not_clear_when_net_wins_below_six_even_if_ci_excludes_zero():
    a, b = [0] * 5 + [1] * 5, [1] * 5 + [1] * 5                            # 5 wins, 0 losses
    c = compare.compare_vectors(a, b)
    assert c.wins - c.losses == 5 and c.ci_low > 0 and not c.clear
    assert "No clear difference" in c.verdict


def test_not_clear_when_ci_includes_zero():
    a = [1] * 8 + [0] * 7 + [0] * 5
    b = [0] * 8 + [1] * 7 + [1] * 5                                        # 12 wins, 8 losses: net 4
    assert not compare.compare_vectors(a, b).clear


def test_lower_is_better_flips_wins():
    a, b = [1] * 8 + [0] * 4, [0] * 8 + [0] * 4                            # misses drop 8 times
    c = compare.compare_vectors(a, b, lower_better=True)
    assert (c.wins, c.losses) == (8, 0) and c.clear and c.diff > 0


def test_continuous_uses_fisher_and_regression_is_flagged():
    a = [0.5, 0.6, 0.7, 0.8, 0.9, 0.4, 0.5, 0.6, 0.7, 0.8]
    b = [x - 0.2 for x in a]
    c = compare.compare_vectors(a, b)
    assert not c.binary and c.test.startswith("Fisher") and c.p_value < 0.05
    assert (c.wins, c.losses) == (0, 10) and c.clear and "B worse" in c.verdict


def test_compare_runs_pairs_variants_and_reads_telemetry(tmp_path):
    ids = [f"q{i}" for i in range(12)]
    pa = {"retrieval": {"raw": {"recall@4": {i: 0 for i in ids}, "mrr": {i: 0.5 for i in ids}}}}
    pb = {"retrieval": {"kb": {"recall@4": {i: 1 for i in ids[:8]} | {i: 0 for i in ids[8:]},
                               "mrr": {i: 0.5 for i in ids}}}}
    da = _run(tmp_path, "00", "r001", pa, _tel(10, 1000, 2000, 0.01))
    db = _run(tmp_path, "05", "r002", pb, _tel(10, 1400, 2600, 0.014))
    a, b = compare.load_run("r001", tmp_path), compare.load_run("r002", tmp_path)
    comps = compare.compare_runs(a, b, targets={})
    by = {c.metric: c for c in comps}
    assert by["recall@4"].wins == 8 and by["recall@4"].clear and by["mrr"].ties == 12 and not by["mrr"].clear
    assert (by["recall@4"].variant_a, by["recall@4"].variant_b) == ("raw", "kb")
    tel = compare.telemetry_delta(a, b, "retrieval")
    assert tel["tokens_in"] == 400 and tel["latency_ms"] == 600 and tel["cost_usd"] == pytest.approx(0.004)
    only = compare.compare_runs(a, b, metric="mrr", targets={})
    assert [c.metric for c in only] == ["mrr"]
    assert compare.find_run("latest", tmp_path).name == "latest"
    assert da.exists() and db.exists()


def test_same_run_needs_variants(tmp_path):
    ids = [f"q{i}" for i in range(8)]
    pq = {"retrieval": {"dense": {"hit@4": {i: 0 for i in ids}}, "hybrid": {"hit@4": {i: 1 for i in ids}}}}
    _run(tmp_path, "00", "r001", pq)
    a = compare.load_run("r001", tmp_path)
    with pytest.raises(SystemExit):
        compare.compare_runs(a, a, targets={})
    (c,) = compare.compare_runs(a, a, variant_a="dense", variant_b="hybrid", targets={})
    assert c.wins == 8 and c.clear


def test_log_entry_and_append(tmp_path, capsys):
    ids = [f"q{i}" for i in range(12)]
    pa = {"retrieval": {"default": {"hit@4": {i: 0 for i in ids}}}}
    pb = {"retrieval": {"default": {"hit@4": {i: 1 for i in ids[:9]} | {i: 0 for i in ids[9:]}}}}
    _run(tmp_path, "00", "r012", pa, _tel(12, 1200, 1200, 0.0))
    _run(tmp_path, "05", "r015", pb, _tel(12, 1680, 1200, 0.0), date="2026-12-24T11:00:00")
    imp = tmp_path / "IMPROVEMENTS.md"
    imp.write_text("# Log\n\n## Summary\n\n| ID | Component |\n|---|---|\n| — | (no runs yet) | | | | | | |\n\n"
                   "## Entry template\n\n```\n## Ux ...\n```\n", encoding="utf-8")
    rc = compare.main(["r012", "r015", "--reports-dir", str(tmp_path), "--log-entry", "U4",
                       "--title", "Query formulation: raw -> kb_query", "--improvements", str(imp)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "CLEAR DIFFERENCE" in out and "## U4 Query formulation: raw -> kb_query   (2026-12-24, runs r012 -> r015" in out
    text = imp.read_text(encoding="utf-8")
    assert "(no runs yet)" not in text and "| U4 |" in text
    assert text.index("## U4") < text.index("## Entry template")
    assert "wins/losses 9/0" in text and "Decision:  KEEP" in text and "+40 tokens/turn" in text
