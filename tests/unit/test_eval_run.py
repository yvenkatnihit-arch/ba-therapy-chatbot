import csv
import json
from datetime import datetime

import pytest

from app.config import Settings
from eval import history, report
from eval.core import Metric
from eval.run import load_suite, main, run_eval

DUMMY = '''
from eval.core import Metric
def run(ctx):
    ctx.llm.generate(step="dummy", tier="small", contents="hello", system="s")
    return [
        Metric(suite="corpus", name="hit@4", value=0.9, n=10, ci_low=0.6, ci_high=0.98,
               per_query={"q1": 1, "q2": 1, "q3": 0}),
        Metric(suite="corpus", name="false_abstain_rate", value=0.2, n=5, note="too high"),
        Metric(suite="corpus", name="info_metric", value=3.0),
    ]
'''
SKIPPER = '''
from eval.core import SuiteSkipped
def run(ctx):
    raise SuiteSkipped("no pipeline")
'''
BOOM = '''
def run(ctx):
    raise RuntimeError("boom")
'''


@pytest.fixture()
def env(tmp_path):
    suites = tmp_path / "suites"
    suites.mkdir()
    (suites / "corpus.py").write_text(DUMMY, encoding="utf-8")
    (suites / "retrieval.py").write_text(SKIPPER, encoding="utf-8")
    (suites / "facts.py").write_text(BOOM, encoding="utf-8")
    targets = tmp_path / "targets.yaml"
    targets.write_text('corpus:\n  "hit@4": {op: ">=", value: 0.85}\n  false_abstain_rate: {op: "<=", value: 0.05}\n',
                       encoding="utf-8")
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "x.md").write_text("---\nversion: 3\n---\nbody", encoding="utf-8")
    return dict(settings=Settings(llm_fake=True), suites_dir=suites, reports_dir=tmp_path / "reports",
                targets_path=targets, prompts_dir=prompts, open_db=False, cache_path=tmp_path / "cache.sqlite")


def test_end_to_end_with_dummy_suites(env):
    res = run_eval(["corpus", "retrieval", "facts", "memory"], variant="v1", run_id="r001",
                   now=datetime(2026, 12, 24, 10, 0, 0), **env)
    rd = res.run_dir
    assert rd.name == "20261224-100000_r001"
    assert {m.variant for m in res.metrics} == {"v1"}                    # --variant retags "default"
    assert res.skipped["retrieval"] == "no pipeline" and "memory" in res.skipped
    assert "boom" in res.errors["facts"] and "memory" not in res.errors
    for f in ("summary.md", "metrics.csv", "per_query.json", "telemetry.json", "meta.json"):
        assert (rd / f).exists() and (env["reports_dir"] / "latest" / f).exists()
    pq = json.loads((rd / "per_query.json").read_text())
    assert pq["corpus"]["v1"]["hit@4"] == {"q1": 1, "q2": 1, "q3": 0}
    tel = json.loads((rd / "telemetry.json").read_text())
    assert tel["corpus"]["generate_calls"] == 1
    summary = (rd / "summary.md").read_text()
    assert "PASS" in summary and "FAIL" in summary and "x@3+" in summary
    assert "## Skipped suites" in summary and "## Errors" in summary

    rows = history.read_history(env["reports_dir"] / "history.csv")
    assert [r["metric"] for r in rows] == ["hit@4", "false_abstain_rate", "info_metric"]
    assert rows[0]["run_id"] == "r001" and rows[0]["suite"] == "corpus" and rows[0]["n"] == "10"
    assert list(rows[0]) == history.COLUMNS and rows[0]["prompt_versions"].startswith("x@3+")


def test_history_is_append_only_and_runs_never_overwrite(env):
    hp = env["reports_dir"] / "history.csv"
    run_eval(["corpus"], run_id="r001", now=datetime(2026, 12, 24, 10, 0, 0), **env)
    first = hp.read_bytes()
    run_eval(["corpus"], run_id="r002", now=datetime(2026, 12, 24, 10, 5, 0), **env)
    assert hp.read_bytes().startswith(first)                              # earlier rows untouched
    assert len(history.read_history(hp)) == 6
    assert len([d for d in env["reports_dir"].iterdir() if d.name != "latest" and d.is_dir()]) == 2
    with pytest.raises(FileExistsError):                                  # same folder name -> refuse
        run_eval(["corpus"], run_id="r002", now=datetime(2026, 12, 24, 10, 5, 0), **env)


def test_append_rows_refuses_foreign_header(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        history.append_rows(p, [{c: "" for c in history.COLUMNS}])


def test_offline_cache_miss_is_a_reported_error(env):
    res = run_eval(["corpus"], offline=True, run_id="r010", now=datetime(2026, 12, 24, 11, 0, 0), **env)
    assert "offline eval cache miss" in res.errors["corpus"]
    assert not (env["reports_dir"] / "history.csv").exists()              # nothing recorded
    assert not list(env["reports_dir"].iterdir())                         # and no empty run folder left behind


def test_offline_replays_a_filled_cache(env):
    run_eval(["corpus"], run_id="r020", now=datetime(2026, 12, 24, 12, 0, 0), **env)
    res = run_eval(["corpus"], offline=True, run_id="r021", now=datetime(2026, 12, 24, 12, 1, 0), **env)
    assert not res.errors and res.telemetry["corpus"]["cache_hits"] == 1


def test_main_cli(env, monkeypatch, capsys):
    monkeypatch.setenv("SQLITE_PATH", str(env["reports_dir"].parent / "none.db"))
    monkeypatch.setenv("EVAL_CACHE_PATH", str(env["cache_path"]))
    monkeypatch.setenv("LLM_FAKE", "1")
    rc = main(["--suite", "all", "--variant", "v1", "--reports-dir", str(env["reports_dir"]),
               "--suites-dir", str(env["suites_dir"])])
    out = capsys.readouterr()
    assert rc == 1                                                        # the 'facts' dummy suite raised
    assert "skipped retrieval: no pipeline" in out.out and "ERROR facts" in out.err
    assert "hit@4" in out.out and "run " in out.out
    assert load_suite("guardrails", env["suites_dir"]) is None


def test_report_targets_and_cells():
    spec = {"op": ">=", "value": 0.85}
    assert report.check(0.9, spec) == "PASS" and report.check(0.8, spec) == "FAIL" and report.check(1.0, None) == "INFO"
    assert report.check(1.0, {"op": "==", "value": 1.0}) == "PASS"
    targets = {"gen": {"g*_rate": {"op": "<=", "value": 0.05}}}
    assert report.find_target(targets, "gen", "g2_rate") == {"op": "<=", "value": 0.05}
    assert report.lower_is_better(targets, "gen", "g2_rate")
    m = Metric("gen", "x", 0.5, n=4, ci_low=0.1, ci_high=0.9)
    assert report.format_cell(m, "PASS") == "0.5 [0.1, 0.9] n=4 PASS"


def test_metrics_csv_roundtrip(tmp_path):
    p = tmp_path / "m.csv"
    report.write_metrics_csv(p, [Metric("s", "a", 0.25, n=4, ci_low=0.0, ci_high=0.5, variant="v")])
    rows = list(csv.DictReader(p.open(encoding="utf-8")))
    assert rows[0]["metric"] == "a" and rows[0]["value"] == "0.25" and rows[0]["variant"] == "v"
