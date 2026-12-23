from app.ui import dashboard_data as d


def _seed(conn):
    conn.execute("INSERT INTO llm_calls(ts,step,model,tokens_in,tokens_out,tokens_thinking,tokens_cached,latency_ms,status)"
                 " VALUES('2026-12-10T10:00:00','analyzer','m',100,20,5,50,200,'ok'),"
                 "('2026-12-10T10:00:01','composer','m',400,80,0,0,900,'ok'),"
                 "('2026-12-10T10:00:02','composer','m',0,0,0,0,10,'rate_limit')")
    conn.execute("INSERT INTO agent_runs(run_id,started_at,route,llm_calls,degraded) VALUES('r1','2026-12-10T10:00:00','coaching',2,0),"
                 "('r2','2026-12-10T10:01:00','crisis_self',0,1)")
    conn.commit()


def test_dashboard_queries(conn):
    _seed(conn)
    t = d.tokens_by_step(conn)
    assert set(t["step"]) == {"analyzer", "composer"} and t["tokens_thinking"].sum() == 5
    assert d.cache_hit_rate(conn).set_index("step").loc["analyzer", "hit_rate"] == 0.5
    rel = d.reliability(conn)
    assert rel["turns"] == 2 and rel["degraded_share"] == 0.5 and rel["rate_limited_calls"] == 1
    assert set(d.route_mix(conn)["route"]) == {"coaching", "crisis_self"}
    assert not d.latency_percentiles(conn).empty
    assert "user_id" not in d.recent_runs(conn).columns


def test_metric_history_missing_file(tmp_path):
    assert d.metric_history(tmp_path / "none.csv").empty
