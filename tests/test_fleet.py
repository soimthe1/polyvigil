"""Fleet: credential encryption, probe results, thresholds, rates, registry and API guards (no DB needed)."""
import time
import pytest

from engine.telemetry import runner
from engine.telemetry.kinds import KINDS, LATENCY, public_catalog
from shared import secrets


@pytest.fixture
def secret_key(monkeypatch):
    monkeypatch.setenv("POLYVIGIL_SECRET_KEY", "unit-test-key-0123456789")


def test_secrets_round_trip_and_wrong_key(secret_key, monkeypatch):
    token = secrets.encrypt("p@ss;word}")
    assert token and "p@ss" not in token
    assert secrets.decrypt(token) == "p@ss;word}"
    assert secrets.encrypt("") is None and secrets.decrypt(None) is None
    monkeypatch.setenv("POLYVIGIL_SECRET_KEY", "another-key-9876543210")
    with pytest.raises(secrets.SecretKeyMissing):
        secrets.decrypt(token)


def test_secrets_need_a_key(monkeypatch):
    monkeypatch.delenv("POLYVIGIL_SECRET_KEY", raising=False)
    monkeypatch.delenv("POLYVIGIL_SECRET_KEY_FILE", raising=False)
    assert not secrets.available()
    with pytest.raises(secrets.SecretKeyMissing):
        secrets.encrypt("x")


def test_registry_is_consistent():
    keys = set()
    for kind, spec in KINDS.items():
        assert callable(spec["probe"]) and spec["family"] and spec["default_port"]
        for m in spec["metrics"]:
            assert m["unit"] in {"pct", "ms", "s", "bytes", "bytes_rate", "count", "per_sec", "ratio", "text"}, (kind, m["key"])
            assert m["label"]["en"] and m["label"]["ar"], (kind, m["key"])
            if m["rate_of"]:
                assert m["rate_of"].startswith("_") and m["unit"] in ("per_sec", "bytes_rate"), (kind, m["key"])
            if m["warn"] is not None and m["crit"] is not None:
                assert (m["warn"] <= m["crit"]) if m["dir"] == "above" else (m["warn"] >= m["crit"]), (kind, m["key"])
        keys.add(kind)
    catalog = public_catalog()
    assert {c["kind"] for c in catalog} == keys
    assert all("probe" not in c for c in catalog)
    assert {"mongodb", "redis", "elasticsearch", "clickhouse", "influxdb", "qdrant", "neo4j", "memgraph", "sqlserver"} <= keys


def _fake(monkeypatch, kind, result=None, error=None):
    def probe(conn):
        if error:
            raise error
        return result

    monkeypatch.setitem(KINDS[kind], "probe", probe)
    monkeypatch.setattr(runner, "tcp_latency_ms", lambda host, port: 2.0)


def test_unreachable_is_down_not_an_exception(monkeypatch):
    _fake(monkeypatch, "redis", error=ConnectionRefusedError("Connection refused"))
    res = runner.check("redis", {"host": "x", "port": 1, "options": {}})
    assert res["status"] == "down" and "refused" in res["error"]


def test_thresholds_and_status(monkeypatch):
    _fake(monkeypatch, "redis", {"version": "7", "metrics": {"memory_used_pct": 95.0, "hit_ratio_pct": 50.0}, "issues": []})
    res = runner.check("redis", {"host": "x", "port": 1, "options": {}})
    keys = {i["key"]: i["severity"] for i in res["issues"]}
    assert keys["metric:memory_used_pct"] == "critical"   # crit 92, dir above
    assert keys["metric:hit_ratio_pct"] == "warning"      # warn 70, dir below
    assert res["status"] == "critical"
    assert res["metrics"]["latency_ms"] == 2.0


def test_rates_from_counters_and_reset(monkeypatch):
    _fake(monkeypatch, "mongodb", {"version": "7", "metrics": {"_ops_total": 1300}, "issues": []})
    res = runner.check("mongodb", {"host": "x", "port": 1, "options": {}}, previous={"_ops_total": 1000}, elapsed_s=60)
    assert res["metrics"]["ops_per_sec"] == 5.0
    res = runner.check("mongodb", {"host": "x", "port": 1, "options": {}}, previous={"_ops_total": 9999}, elapsed_s=60)
    assert "ops_per_sec" not in res["metrics"]  # counter went backwards: server restarted


def test_probe_issue_raises_status(monkeypatch):
    issue = {"key": "cluster_red", "severity": "critical", "title_en": "red", "title_ar": "r"}
    _fake(monkeypatch, "redis", {"version": "8", "metrics": {}, "issues": [issue]})
    assert runner.check("redis", {"host": "x", "port": 1, "options": {}})["status"] == "critical"


def test_latency_threshold(monkeypatch):
    assert LATENCY["warn"] < LATENCY["crit"]
    _fake(monkeypatch, "qdrant", {"version": "1", "metrics": {}, "issues": []})
    monkeypatch.setattr(runner, "tcp_latency_ms", lambda host, port: 1500.0)
    assert runner.check("qdrant", {"host": "x", "port": 1, "options": {}})["status"] == "critical"


def test_node_api_guards(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    from api.routers import nodes
    from shared.config import load_config

    nodes._validate(nodes.NodeIn(name="orders-mongo", kind="mongodb", host="h"))
    with pytest.raises(HTTPException):
        nodes._validate(nodes.NodeIn(name="x", kind="oracle-ish", host="h"))
    with pytest.raises(HTTPException):
        nodes._validate(nodes.NodeIn(name="bad/name", kind="redis", host="h"))

    from api import auth as auth_mod

    req = Request({"type": "http", "headers": []})
    req.state.user = "bob"
    monkeypatch.setattr(auth_mod, "role_of", lambda user: "viewer")
    with pytest.raises(HTTPException) as exc:
        nodes.require_admin(req)  # adding/removing databases is admin only
    assert exc.value.status_code == 403
    monkeypatch.setattr(auth_mod, "role_of", lambda user: "operator")
    with pytest.raises(HTTPException):
        nodes.require_admin(req)
    monkeypatch.setattr(auth_mod, "role_of", lambda user: "admin")
    assert nodes.require_admin(req) == "bob"
    auth = load_config().auth
    monkeypatch.setattr(auth, "enabled", False)
    monkeypatch.undo()
    assert auth_mod.ROLES.index("admin") > auth_mod.ROLES.index("operator") > auth_mod.ROLES.index("viewer")
    assert nodes._public_metrics({"_raw": 1, "x": 2}) == {"x": 2}


def test_hung_check_reported_once_and_late_result_dropped(monkeypatch):
    saved = []
    monkeypatch.setattr(runner, "_save", lambda nid, res: saved.append((nid, res["status"], res["error"])))
    runner._in_flight.clear()
    # started just over the limit ago (not at 0.0: on a freshly booted CI machine the monotonic clock is under 60 s)
    runner._in_flight[7] = {"started": time.monotonic() - runner.CHECK_TIMEOUT_S - 1, "timed_out": False}
    runner._report_overdue()
    runner._report_overdue()
    assert saved == [(7, "down", f"Health check did not finish within {runner.CHECK_TIMEOUT_S} s")]
    _fake(monkeypatch, "redis", {"version": "7", "metrics": {}, "issues": []})
    runner._check_and_store(7, "redis", {"host": "x", "port": 1, "options": {}}, {}, None)
    assert len(saved) == 1 and 7 not in runner._in_flight  # late result dropped, node free again
    runner._check_and_store(8, "redis", {"host": "x", "port": 1, "options": {}}, {}, None)
    assert saved[-1][:2] == (8, "ok")


def test_perf_counters_padded_instance_name():
    """sys.dm_os_performance_counters pads instance_name (nchar): blanks must count as 'no instance'."""
    from engine.collectors.current_state import _build_counters

    pad = " " * 128
    rows = [
        {"counter_name": "Batch Requests/sec" + pad, "cntr_value": 5000, "instance_name": pad},
        {"counter_name": "User Connections" + pad, "cntr_value": 42, "instance_name": pad},
        {"counter_name": "Page life expectancy" + pad, "cntr_value": 900, "instance_name": pad},
        {"counter_name": "Page life expectancy" + pad, "cntr_value": 300, "instance_name": "000" + pad},
        {"counter_name": "Processes blocked" + pad, "cntr_value": 1, "instance_name": "some_db" + pad},
    ]
    c = _build_counters(rows)
    assert c == {"Batch Requests/sec": 5000, "User Connections": 42, "Page life expectancy": 300}


def test_every_metric_has_a_section():
    from engine.telemetry.kinds import GROUP_OF, GROUPS

    for c in public_catalog():
        for m in c["metrics"]:
            assert m["key"] in GROUP_OF, (c["kind"], m["key"])
            assert m["group"] in GROUPS


def test_every_family_has_an_icon_and_colour_in_the_console():
    """A database type added in kinds.py must also get its icon and colour in the web console."""
    from pathlib import Path

    from engine.telemetry.kinds import FAMILIES, KINDS
    web = Path(__file__).resolve().parent.parent / "web" / "src"
    visuals = (web / "components" / "fleet" / "visuals.tsx").read_text(encoding="utf-8")
    css = (web / "index.css").read_text(encoding="utf-8")
    for family in FAMILIES:
        assert f'"{family}"' in visuals and f"  {family}:" in visuals, f"{family}: no icon in visuals.tsx"
        assert f"--fam-{family}:" in css, f"{family}: no colour in index.css"
    assert {k["family"] for k in KINDS.values()} <= set(FAMILIES)
