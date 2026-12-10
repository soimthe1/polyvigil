"""InfluxDB query advice, MinIO metric parsing and the Ask AI scope rule (no network, no model)."""
import datetime as dt

from engine.telemetry.probes import influx_advice, minio
from shared.narrative import generator


def test_influx_advice_rules():
    now = dt.datetime(2026, 12, 7, 12, 0)
    assert influx_advice.advise("SELECT * FROM cpu") == ["no_time_filter", "select_star"]
    assert influx_advice.advise("SELECT count(*) FROM information_schema.tables") == []  # monitoring query
    assert "wide_range" in influx_advice.advise("SELECT host, v FROM cpu WHERE time >= '2026-11-01T00:00:00'", issued=now)
    assert influx_advice.advise("SELECT avg(v) FROM cpu WHERE time >= now() - INTERVAL '30 days'") == []
    assert "use_last_cache" in influx_advice.advise("SELECT v FROM cpu WHERE time > now() - INTERVAL '1 hour' ORDER BY time DESC LIMIT 1")
    shapes, patterns = influx_advice.summarize(
        [{"text": f"SELECT a FROM t WHERE time >= '2026-12-07T0{i}:00:00'", "ms": i, "at": None} for i in range(6)])
    assert len(shapes) == 1 and shapes[0]["runs"] == 6 and [p["key"] for p in patterns] == ["repeated"]


def test_minio_metrics_parse_and_token():
    rows = minio.parse('minio_cluster_bucket_total{server="a"} 3\nminio_bucket_usage_object_total{bucket="r"} 8\nx NaN\n')
    assert minio._sum(rows, "minio_cluster_bucket_total") == 3
    assert minio._sum(rows, "minio_bucket_usage_object_total", bucket="r") == 8
    assert minio.prometheus_token("access", "secret").count(".") == 2


def test_ask_scope_rule_lets_database_questions_through_without_a_model(monkeypatch):
    def no_model(prompt):
        raise AssertionError("model must not be called for obvious questions")
    monkeypatch.setattr(generator, "_complete", no_model)
    assert generator.in_scope("Explain the findings on sales-db-01")
    assert generator.in_scope("why is vectors-qdrant yellow?", ["vectors-qdrant"])
    assert generator.in_scope("ما حالة تخزين الكائنات؟")
    monkeypatch.setattr(generator, "_complete", lambda prompt: "NO")
    assert not generator.in_scope("write a poem about football")


def test_cypher_advisor():
    from engine.telemetry.probes.graph_dba import advise_cypher
    idx = {("Person", "id")}
    keys = lambda q: [a["key"] for a in advise_cypher(q, idx)]  # noqa: E731
    assert keys("MATCH (n) WHERE n.name = 'x' RETURN n") == ["no_label", "literals"]
    assert keys("MATCH (a:Person), (b:Company) RETURN a, b") == ["cartesian"]
    assert keys("MATCH (a:Person {id: $id})-[*]->(b) RETURN b") == ["unbounded_path"]
    assert keys("MATCH (p:Person {email: $e}) RETURN p") == ["unindexed"]
    assert keys("MATCH (p:Person {id: $id})-[:KNOWS*1..3]->(f) RETURN f") == []
    assert keys("SHOW INDEXES") == []


def test_forecast_and_anomaly():
    import datetime as dt
    from types import SimpleNamespace as S
    from engine.telemetry import intelligence
    t0 = dt.datetime(2026, 12, 1)
    # memory climbing 2 points a day from 60%: reaches the 80% warning in ~10 days
    samples = [S(captured_at=t0 + dt.timedelta(hours=h), status="ok", metrics={"memory_used_pct": 60 + 2 * h / 24, "latency_ms": 2.0})
               for h in range(72)]
    spec = {"metrics": [{"key": "memory_used_pct", "unit": "pct", "warn": 80, "crit": 92, "dir": "above",
                         "label": {"en": "Memory used", "ar": "الذاكرة"}, "rec": {"en": "", "ar": ""}}]}
    f = intelligence.forecasts(spec, samples, {"memory_used_pct": 66.0})
    assert len(f) == 1 and 6 <= f[0]["value"] <= 8 and f[0]["horizon"] == "1_3_months"
    spike = samples + [S(captured_at=t0 + dt.timedelta(hours=72, minutes=m), status="ok", metrics={"latency_ms": 400.0}) for m in range(5)]
    assert any(i["key"] == "anomaly_high:latency_ms" for i in intelligence.anomalies({"metrics": []}, spike))
    flappy = [S(captured_at=t0 + dt.timedelta(minutes=m), status="down" if m % 3 == 0 else "ok", metrics={}) for m in range(60)]
    keys = [i["key"] for i in intelligence.stability(flappy, t0 + dt.timedelta(hours=1))]
    assert "availability_24h" in keys and "flapping" in keys


def test_qdrant_endpoint_timings():
    from engine.telemetry.probes.qdrant_dba import endpoints
    text = ('rest_responses_total{method="POST",endpoint="/collections/{name}/points/search",status="200"} 100\n'
            'rest_responses_fail_total{method="POST",endpoint="/collections/{name}/points/search",status="200"} 5\n'
            'rest_responses_avg_duration_seconds{method="POST",endpoint="/collections/{name}/points/search",status="200"} 0.25\n'
            'rest_responses_max_duration_seconds{method="POST",endpoint="/collections/{name}/points/search",status="200"} 1.5\n')
    rows, issues = endpoints(text)
    assert rows[0]["runs"] == 100 and rows[0]["avg_ms"] == 250 and rows[0]["max_ms"] == 1500
    assert {a["key"] for a in rows[0]["advice"]} == {"slow_search", "failing"} and issues[0]["area"] == "queries"


def test_clock_skew():
    from engine.telemetry.probes.minio_dba import clock_issue
    assert clock_issue(30) == [] and clock_issue(None) == []
    assert clock_issue(900)[0]["title_en"] == "Server clock is 15 minutes ahead"


def test_mongodb_dba_checks():
    from engine.telemetry.probes import mongodb_dba as m
    m._selftest()
    # access control off on every interface is critical; on localhost only a warning
    assert m.security({"net": {"bindIpAll": True}}, None)[0]["severity"] == "critical"
    assert m.security({"net": {"bindIp": "127.0.0.1"}}, None)[0]["severity"] == "warning"
    assert not m.security({"security": {"authorization": "enabled"}}, [])
    # short oplog window, w:1 default on a real replica set
    rs = {"members": [{"stateStr": "PRIMARY"}, {"stateStr": "SECONDARY"}, {"stateStr": "SECONDARY"}]}
    keys = {i["key"]: i["severity"] for i in m.resilience(rs, 5.0, {"defaultWriteConcern": {"w": 1}})}
    assert keys == {"oplog_window": "critical", "write_concern": "info"}
    # out-of-support version, unfinished upgrade, profiler off
    keys = [i["key"] for i in m.configuration("6.0.14", "5.0", {"shop": 0, "admin": 0}, dt.date(2026, 12, 8))]
    assert keys == ["eol_version", "fcv_behind", "profiler_off"]
    # unused indexes are judged only after a week of uptime; unique ones never
    colls = [{"name": "s.o", "indexes": [{"name": "a_1", "key": {"a": 1}, "ops": 0},
                                          {"name": "u_1", "key": {"u": 1}, "ops": 0, "unique": True}]}]
    assert not m.index_issues(colls, 3600)
    found = m.index_issues(colls, 8 * 86400)
    assert [i["key"] for i in found] == ["unused_indexes"] and "u_1" not in found[0]["fix"]
    # our own monitoring aggregations never show up as application queries
    assert not m.profile_rows([{"op": "command", "ns": "s.o", "command": {"aggregate": "o", "pipeline": [{"$collStats": {}}]}}])[0]


def test_plan_instability_across_checks():
    from engine.telemetry.runner import plan_instability
    prev: dict = {}
    for ms in (60, 70, 900):
        info = {"queries": [{"text": "find shop.orders {\"st\": 1}", "avg_ms": ms}]}
        found = plan_instability(info, prev)
        prev = info
    assert [i["key"] for i in found] == ["plan_instability"] and found[0]["value"] == 15.0
    # fast queries jittering (2 ms vs 40 ms) are noise, not instability
    prev = {}
    for ms in (2, 3, 40):
        info = {"queries": [{"text": "q", "avg_ms": ms}]}
        found = plan_instability(info, prev)
        prev = info
    assert not found


def test_redis_dba_checks():
    from engine.telemetry.probes import redis_dba as r
    r._selftest()
    # a cache (most keys expire) without persistence is advice; a datastore without it is a warning
    assert r.resilience({"role": "replica"}, {"save": "", "appendonly": "no"}, 90)[0]["severity"] == "info"
    assert r.resilience({"role": "replica"}, {"save": "", "appendonly": "no"}, 5)[0]["severity"] == "warning"
    # stale snapshot is judged on the server's clock
    old = r.resilience({"role": "replica", "rdb_last_save_time": 1000, "rdb_changes_since_last_save": 5},
                       {"save": "3600 1"}, 50, now=1000 + 3 * 86400)
    assert [i["key"] for i in old] == ["stale_snapshot"]
    # big keys by size or element count; slow-log KEYS patterns are not keys
    assert r.key_issues([], [{"key": "h", "type": "hash", "items": 300000, "bytes": 1}])[0]["key"] == "big_keys"
    rows = r.slowlog_rows([{"command": b"KEYS session:1*", "duration": 70000, "start_time": 1}])
    assert rows[0]["keys"] == [] and [a["key"] for a in rows[0]["advice"]] == ["keys", "slow"]
    # the KEYS finding comes from all calls (commandstats), not only the slow ones
    stats = r.commandstat_rows({"cmdstat_keys": {"calls": 61, "usec": 4000000, "usec_per_call": 65000.0}})
    assert [i["key"] for i in r.query_issues([], stats)] == ["keys_command"]


def test_elasticsearch_dba_checks():
    from engine.telemetry.probes import elasticsearch_dba as e
    e._selftest()
    now = dt.datetime(2026, 12, 8, 12)
    # backups: none / no schedule / stale; unknown rights say nothing
    assert e.snapshots(None, None, None, now) == []
    assert e.snapshots({}, {}, None, now)[0]["key"] == "no_snapshot_repo"
    keys = [i["key"] for i in e.snapshots({"backups": {}}, {}, now - dt.timedelta(days=3), now)]
    assert keys == ["no_snapshot_policy", "stale_snapshot"]
    assert not e.snapshots({"backups": {}}, {"daily": {}}, now - dt.timedelta(hours=2), now)
    # read-only after flood stage is critical
    ro = e.read_only({"logs": {"settings": {"index": {"blocks": {"read_only_allow_delete": "true"}}}}})
    assert ro[0]["severity"] == "critical"
    # sampled searches: the request body is parsed from the task description
    tasks = {"nodes": {"n1": {"tasks": {"t": {"action": "indices:data/read/search", "running_time_in_nanos": 2_500_000_000,
             "description": 'indices[orders], search_type[QUERY_THEN_FETCH], source[{"query":{"wildcard":{"email":"*x"}}}]'}}}}}
    rows = e.live_rows(tasks)
    assert rows[0]["ms"] == 2500.0 and [a["key"] for a in rows[0]["advice"]] == ["leading_wildcard", "slow"]


def test_clickhouse_dba_checks():
    from engine.telemetry.probes import clickhouse_dba as c
    c._selftest()
    # mutations: failing ones are killed by id; detached parts and stuck replication are reported
    ops = c.operations([{"table": "shop.orders", "id": "mutation_7.txt", "command": "DELETE WHERE x", "fail": "Code: 241"}],
                       [{"table": "shop.events", "reason": "broken", "n": 3}],
                       [{"table": "shop.r", "type": "GET_PART", "tries": 40, "error": "Keeper"}], [])
    assert [(i["key"], i["severity"]) for i in ops] == [("mutations", "warning"), ("detached_parts", "warning"), ("replication_stuck", "critical")]
    assert "mutation_id = 'mutation_7.txt'" in ops[0]["fix"]
    # backups: a persistent backup log is trusted (warning), the in-memory list after a restart is not (info)
    t = [{"name": "shop.o", "engine": "ReplicatedMergeTree", "rows": 5}]
    now = dt.datetime(2026, 12, 8, 12)
    assert c.resilience(t, [], True, 60, now)[0]["severity"] == "warning"
    assert not c.resilience(t, [{"status": "BACKUP_CREATED", "end": "2026-12-08 02:00:00"}], True, 60, now)


def test_node_root_cause_groups():
    from types import SimpleNamespace as F
    from engine.telemetry import correlate as c

    def f(i, server, key, sev="warning"):
        return F(id=i, server_name=server, finding_key=key, severity=sev)
    fs = [f(1, "test-mongo", "mongodb:clock_skew"), f(2, "test-redis", "redis:clock_skew"), f(3, "metrics", "influxdb:clock_skew"),
          f(4, "test-mongo", "mongodb:no_auth", "critical"), f(5, "test-redis", "redis:no_password", "critical")]
    groups = {g["rule_key"]: g for g in c.estate_groups(fs, {"test-mongo": "h52", "test-redis": "h52", "metrics": "h52"})}
    assert len(groups["host_clock:h52"]["findings"]) == 3 and len(groups["estate_open_access"]["findings"]) == 2
    node = [f(6, "m", "mongodb:missing_index:shop.orders"), f(7, "m", "mongodb:metric:collection_scans_per_sec"),
            f(8, "m", "mongodb:single_member"), f(9, "m", "mongodb:no_snapshots")]
    assert {g["rule_key"] for g in c.node_groups("m", node)} == {"queries_drive_load", "single_copy_no_backup"}
    # one finding alone is not a group
    assert not c.node_groups("m", [f(10, "m", "mongodb:missing_index:x")])


def test_mysql_dba_selftest():
    from engine.telemetry.probes import mysql_dba
    mysql_dba._selftest()


def test_postgres_dba_selftest():
    from engine.telemetry.probes import postgres_dba
    postgres_dba._selftest()


def test_report_selftest():
    from shared import report
    report._selftest()


def test_enhance_reuses_wording_and_respects_budget(monkeypatch):
    """An unchanged finding is not sent to the model again; a burst beyond the budget keeps its template."""
    from types import SimpleNamespace

    from shared.narrative import generator as g
    calls = []
    monkeypatch.setattr(g, "_ENHANCED", g.OrderedDict())
    monkeypatch.setattr(g, "_calls", g.deque())
    monkeypatch.setattr(g, "_BUDGET_CALLS", 2)
    monkeypatch.setattr(g, "_complete", lambda prompt: (calls.append(1), '{"description_en":"a","description_ar":"b",'
                                                                    '"recommendation_en":"c","recommendation_ar":"d"}')[1])
    cfg = SimpleNamespace(enabled=True, fallback_to_template_on_error=True)
    base = {"description_en": "x", "description_ar": "x", "recommendation_en": "y", "recommendation_ar": "y"}
    assert g.enhance(cfg, "k1", base, {})[1] == "llm"
    assert g.enhance(cfg, "k1", base, {})[1] == "llm" and len(calls) == 1          # cached: no second call
    assert g.enhance(cfg, "k2", base, {})[1] == "llm" and len(calls) == 2
    assert g.enhance(cfg, "k3", base, {})[1] == "template" and len(calls) == 2     # over budget: template
