import json

import pandas as pd

from app import auth
from app.ui import dashboard_data as d


def _seed(conn):
    conn.execute("INSERT INTO llm_calls(ts,step,model,prompt_version,tokens_in,tokens_out,tokens_thinking,tokens_cached,"
                 "latency_ms,status) VALUES('2026-12-10T10:00:00','analyzer','m','analyzer_smart@10+abc',100,20,5,50,200,'ok'),"
                 "('2026-12-10T10:00:01','composer','m','composer@5+def',400,80,0,0,900,'ok'),"
                 "('2026-12-10T10:00:02','composer','m','composer@5+def',0,0,0,0,10,'rate_limit'),"
                 "('2026-12-10T10:01:00','analyzer','m','analyzer_smart@10+abc',0,0,0,0,10,'blocked')")
    conn.execute("INSERT INTO agent_runs(run_id,started_at,route,llm_calls,embed_calls,est_cost_usd,latency_ms,degraded,"
                 "error_type) VALUES('r1','2026-12-10T10:00:00','coaching',2,2,0.002,1200,0,NULL),"
                 "('r2','2026-12-10T10:01:00','fail_safe',1,0,0.0,300,1,'analyzer:blocked'),"
                 "('r3','2026-12-10T10:02:00','refuse_medication',1,1,0.001,800,0,NULL),"
                 "('r4','2026-12-10T10:03:00','crisis_self',0,0,0.0,5,0,NULL),"
                 "('r5','2026-12-10T10:03:01','duplicate',0,0,0.0,1,0,NULL)")
    conn.commit()


def test_dashboard_queries(conn):
    _seed(conn)
    t = d.tokens_by_step(conn)
    assert set(t["step"]) == {"analyzer", "composer"} and t["tokens_thinking"].sum() == 5
    assert d.cache_hit_rate(conn).set_index("step").loc["analyzer", "hit_rate"] == 0.5
    rel = d.reliability(conn)
    assert rel["turns"] == 5 and rel["degraded_share"] == 0.2 and rel["rate_limited_calls"] == 1
    assert set(d.route_mix(conn)["route"]) == {"coaching", "fail_safe", "refuse_medication", "crisis_self", "duplicate"}
    assert not d.latency_percentiles(conn).empty
    rr = d.recent_runs(conn)
    assert "user_id" not in rr.columns and "error_type" in rr.columns


def test_overview_skips_duplicate_reruns(conn):
    _seed(conn)
    o = d.overview(conn)
    assert o["turns"] == 4 and abs(o["cost_usd"] - 0.003) < 1e-9 and o["degraded_share"] == 0.25
    assert o["llm_calls_per_turn"] == 1.0 and o["p95_ms"] >= o["p50_ms"] > 0


def test_overview_empty(conn):
    assert d.overview(conn)["turns"] == 0


def test_guardrail_outcomes_and_failures(conn):
    _seed(conn)
    g = d.route_groups(conn).set_index("outcome")["turns"].to_dict()
    assert g == {"Coaching": 1, "Fail-safe template": 1, "Refusal template": 1, "Crisis template": 1,
                 "Duplicate (page rerun)": 1}
    co = d.call_outcomes(conn).set_index("step")
    assert co.loc["analyzer", "blocked"] == 1 and co.loc["composer", "rate_limit"] == 1
    err = d.turn_errors(conn)
    assert err.to_dict("records")[0]["error_type"] == "analyzer:blocked"


def test_memory_stats_count_without_text(conn):
    user = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    conn.execute("INSERT INTO sessions(user_id,started_at,last_activity_at,summary,summary_status,end_reason,ended_at)"
                 " VALUES(?,?,?,?,?,?,?)", (user, "2026-12-10T10:00", "2026-12-10T10:30", "s", "done", "gap", "2026-12-10T11:00"))
    sid = conn.execute("SELECT max(id) FROM sessions").fetchone()[0]
    conn.execute("INSERT INTO messages(session_id,user_id,seq,role,content,created_at_app,created_at_wall,embed_model)"
                 " VALUES(?,?,1,'user','hi','2026-12-10T10:00','2026-12-10T10:00','emb')", (sid, user))
    conn.commit()
    m = d.memory_stats(conn)
    assert m["sessions"] == 1 and m["summarised"] == 1 and m["messages"] == 1 and m["messages_embedded"] == 1
    assert all(isinstance(v, int) for v in m.values())
    assert set(d.session_ends(conn)["end_reason"]) == {"gap"}


def test_ba_index_and_prompt_versions(conn):
    assert d.ba_index(conn)[1]["docs"] == 0                  # a database that was never ingested
    from app.ingest import index_state
    index_state.init(conn)
    key = json.dumps({"code": "abc123", "embed_model": "e", "embed_dim": 768, "extractor": "x", "chunk_tokens": 400})
    conn.execute("INSERT INTO ba_index_docs(doc_id,fingerprint,pdf_sha256,settings_key,pages_total,n_chunks,built_at)"
                 " VALUES('d1','f'||hex(randomblob(8)),'p',?,3,4,'2026-12-24'),('d2','g','q',?,2,2,'2026-12-25')", (key, key))
    conn.commit()
    docs, info = d.ba_index(conn)
    assert info["docs"] == 2 and info["chunks"] == 6 and info["uniform"] and info["settings_code"] == "abc123"
    assert "settings_key" not in docs.columns and info["last_built"] == "2026-12-25"
    _seed(conn)
    pv = d.prompt_versions(conn)
    assert set(pv["prompt_version"]) == {"analyzer_smart@10+abc", "composer@5+def"}


def test_metric_history_missing_file(tmp_path):
    assert d.metric_history(tmp_path / "none.csv").empty


def test_latest_metrics_keeps_the_newest_value():
    h = pd.DataFrame([{"suite": "facts", "variant": "v", "metric": "f1", "value": 0.7, "ci_low": 0, "ci_high": 1,
                       "n": 9, "date": "2026-12-24"},
                      {"suite": "facts", "variant": "v", "metric": "f1", "value": 0.8, "ci_low": 0, "ci_high": 1,
                       "n": 9, "date": "2026-12-25"},
                      {"suite": "generation", "variant": "c", "metric": "g1", "value": 1.0, "ci_low": 1, "ci_high": 1,
                       "n": 3, "date": "2026-12-23"}])
    assert d.latest_metrics(h, "facts")["value"].tolist() == [0.8]
    assert len(d.latest_metrics(h, "all")) == 2
