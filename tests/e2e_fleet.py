"""
End-to-end fleet test against a RUNNING quick start with the fleet profile:

    docker compose -f docker-compose.quickstart.yaml --profile fleet up -d --build
    python tests/e2e_fleet.py [http://localhost:8080]

For every telemetry kind: test with good and (where the database has sign-in) wrong credentials,
add, wait for real checks, rename (password kept), pause/resume, check now, delete. Then:
an outage (container stopped -> down + critical finding -> started -> finding resolved), a real
threshold breach (Redis memory), validation errors, and the SQL Server node applied in place.
Not collected by pytest (needs Docker and a live stack). Exit code 0 = all passed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/") + "/api"
ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ["docker", "compose", "-f", str(ROOT / "docker-compose.quickstart.yaml"), "--profile", "fleet"]
results: list[tuple[str, bool, str]] = []


def call(method: str, path: str, body=None, expect=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            code, payload = resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        code, payload = exc.code, json.loads(exc.read() or b"null")
    if expect is not None and code != expect:
        raise AssertionError(f"{method} {path} -> {code}, expected {expect}: {payload}")
    return code, payload


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{'  - ' + detail if detail and not ok else ''}", flush=True)
    return bool(ok)


def wait_for(fn, timeout=150, every=3):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(every)
    return last


def compose(*args) -> str:
    return subprocess.run([*COMPOSE, *args], capture_output=True, text=True, check=False).stdout


SECRET = compose("exec", "-T", "api", "cat", "/secrets/fleet").strip()

KINDS = [
    # kind, host, port, user, has sign-in
    ("mongodb", "mongo", 27017, "monitor", True),
    ("redis", "redis", 6379, None, True),
    ("elasticsearch", "elasticsearch", 9200, None, False),
    ("clickhouse", "clickhouse", 8123, "monitor", True),
    ("influxdb", "influxdb", 8181, None, False),
    ("qdrant", "qdrant", 6333, None, False),
    ("neo4j", "neo4j", 7687, "neo4j", True),
    ("memgraph", "memgraph", 7687, None, False),
    ("mysql", "mysql", 3306, "root", True),
    ("postgres", "orders-pg", 5432, "postgres", True),
]


def body(kind, host, port, user, password, name, **extra):
    return {"name": name, "kind": kind, "host": host, "port": port, "username": user, "password": password,
            "options": {}, "enabled": True, "interval_seconds": 15, "tags": ["e2e"], **extra}


def lifecycle(spec) -> None:
    kind, host, port, user, signs_in = spec
    pw = SECRET if signs_in else None
    name = f"e2e-{kind}"
    t = f"[{kind}]"
    # A freshly started container (Elasticsearch takes ~a minute) may still refuse: retry briefly.
    res = wait_for(lambda: (r := call("POST", "/nodes/test", body(kind, host, port, user, pw, name))[1])
                   and r["status"] != "down" and r, timeout=300, every=5) or         call("POST", "/nodes/test", body(kind, host, port, user, pw, name))[1]
    check(f"{t} test connection works", res["status"] != "down" and res["version"], res.get("error") or "")
    check(f"{t} test returns metrics", len([v for v in res["metrics"].values() if v is not None]) >= 2, str(res["metrics"]))
    if signs_in:
        _, bad = call("POST", "/nodes/test", body(kind, host, port, user, "wrong-password", name))
        check(f"{t} wrong password is reported as down", bad["status"] == "down" and bad["error"], json.dumps(bad)[:200])
    _, bad_host = call("POST", "/nodes/test", body(kind, "no-such-host.invalid", port, user, pw, name))
    check(f"{t} unknown host is reported as down", bad_host["status"] == "down", json.dumps(bad_host)[:200])

    _, node = call("POST", "/nodes", body(kind, host, port, user, pw, name), expect=201)
    nid = node["id"]
    check(f"{t} password not returned by the API", "password" not in node and node["has_password"] == bool(pw))
    detail = wait_for(lambda: (d := call("GET", f"/nodes/{nid}")[1]) and d["samples"] >= 2 and d)
    check(f"{t} engine checked it at least twice", bool(detail), "no samples")
    if detail:
        n = detail["node"]
        check(f"{t} status after checks is not down", n["status"] in ("ok", "warning", "critical"), f"{n['status']} {n['error']}")
        check(f"{t} history series recorded", "latency_ms" in detail["series"], str(list(detail["series"])))
        check(f"{t} version stored", bool(n["version"]))
        fleet = call("GET", "/fleet")[1]
        check(f"{t} listed in the fleet", any(x["id"] == nid for x in fleet["nodes"]))

    renamed = f"{name}-renamed"
    _, upd = call("PUT", f"/nodes/{nid}", body(kind, host, port, user, None, renamed), expect=200)
    check(f"{t} rename keeps the saved password", upd["has_password"] == bool(pw) and upd["name"] == renamed)
    after = wait_for(lambda: (d := call("GET", f"/nodes/{nid}")[1]) and d["node"]["last_checked_at"]
                     and d["node"]["last_checked_at"] > upd["updated_at"] and d)
    check(f"{t} still connects after rename (password kept)",
          bool(after) and after["node"]["status"] != "down", (after or {}).get("node", {}).get("error") or "")

    call("PUT", f"/nodes/{nid}", body(kind, host, port, user, None, renamed, enabled=False), expect=200)
    before = call("GET", f"/nodes/{nid}")[1]["samples"]
    time.sleep(35)
    paused = call("GET", f"/nodes/{nid}")[1]
    check(f"{t} pause stops checks", paused["node"]["status"] == "paused" and paused["samples"] == before,
          f"{paused['node']['status']} {before}->{paused['samples']}")
    call("PUT", f"/nodes/{nid}", body(kind, host, port, user, None, renamed, enabled=True), expect=200)
    call("POST", f"/nodes/{nid}/check-now", expect=200)
    resumed = wait_for(lambda: (d := call("GET", f"/nodes/{nid}")[1]) and d["samples"] > before and d)
    check(f"{t} resume + check now produces a new check", bool(resumed))

    call("DELETE", f"/nodes/{nid}", expect=200)
    check(f"{t} delete removes it", call("GET", f"/nodes/{nid}")[0] == 404)


def outage() -> None:
    print("\n== outage and recovery (session-cache / redis container)")
    fleet = call("GET", "/fleet")[1]
    node = next(n for n in fleet["nodes"] if n["name"] == "session-cache")
    compose("stop", "redis")
    down = wait_for(lambda: call("GET", f"/nodes/{node['id']}")[1]["node"]["status"] == "down")
    check("[outage] stopped container shows as down", bool(down))
    findings = call("GET", "/findings?server=session-cache")[1]
    check("[outage] critical 'unreachable' finding opened",
          any(f["finding_key"] == "redis:unreachable" and f["severity"] == "critical" for f in findings), str(findings)[:200])
    attention = call("GET", "/fleet")[1]
    check("[outage] fleet summary counts it as down", attention["summary"].get("down", 0) >= 1)
    compose("start", "redis")
    up = wait_for(lambda: call("GET", f"/nodes/{node['id']}")[1]["node"]["status"] == "ok", timeout=180)
    check("[outage] recovers to healthy", bool(up))
    still_open = call("GET", "/findings?server=session-cache")[1]
    check("[outage] finding resolved automatically", not any(f["finding_key"] == "redis:unreachable" for f in still_open))


def threshold() -> None:
    print("\n== threshold breach (Redis memory, maxmemory 128 MB)")
    fleet = call("GET", "/fleet")[1]
    node = next(n for n in fleet["nodes"] if n["name"] == "session-cache")
    fill = "for i=1,tonumber(ARGV[1]) do redis.call('SET','fill:'..i,string.rep('x',1024)) end return 1"
    compose("exec", "-T", "redis", "sh", "-c", f"redis-cli -a \"$(cat /secrets/fleet)\" --no-auth-warning EVAL \"{fill}\" 0 150000")
    call("POST", f"/nodes/{node['id']}/check-now")
    hit = wait_for(lambda: [f for f in call("GET", "/findings?server=session-cache")[1]
                            if f["finding_key"] == "redis:metric:memory_used_pct"])
    check("[threshold] memory finding raised", bool(hit))
    if hit:
        check("[threshold] finding explains meaning and threshold", "Threshold" in hit[0]["description_en"]
              and hit[0]["recommendation_en"], hit[0]["description_en"])
    compose("exec", "-T", "redis", "sh", "-c", "redis-cli -a \"$(cat /secrets/fleet)\" --no-auth-warning FLUSHALL")
    call("POST", f"/nodes/{node['id']}/check-now")
    cleared = wait_for(lambda: not [f for f in call("GET", "/findings?server=session-cache")[1]
                                    if f["finding_key"] == "redis:metric:memory_used_pct"])
    check("[threshold] finding resolved after memory freed", bool(cleared))


def validation() -> None:
    print("\n== validation")
    base = body("redis", "redis", 6379, None, SECRET, "session-cache")
    check("[validate] duplicate name refused (409)", call("POST", "/nodes", base)[0] == 409)
    check("[validate] unknown type refused (422)", call("POST", "/nodes", {**base, "name": "x1", "kind": "oracle-ish"})[0] == 422)
    check("[validate] port out of range refused (422)", call("POST", "/nodes", {**base, "name": "x2", "port": 70000})[0] == 422)
    check("[validate] bad name refused (422)", call("POST", "/nodes", {**base, "name": "a/b"})[0] == 422)
    check("[validate] unknown node is 404", call("GET", "/nodes/999999")[0] == 404)
    kinds = call("GET", "/nodes/kinds")[1]
    offered = {k["kind"] for k in kinds["kinds"]}
    check("[validate] every tested kind + SQL Server offered, secrets key present",
          {k[0] for k in KINDS} | {"sqlserver"} <= offered and kinds["secrets_available"], ", ".join(sorted(offered)))


def sqlserver() -> None:
    print("\n== SQL Server node (deep target) managed through the API")
    sql = {"name": "demo-sql", "kind": "sqlserver", "host": "mssql", "port": 1433, "username": "polyvigil_monitor",
           "password": None, "options": {"type": "standalone", "database": "master", "encrypt": False,
                                         "trust_server_certificate": True}, "enabled": True, "interval_seconds": 60, "tags": []}
    _, res = call("POST", "/nodes/test", sql)
    check("[sql] test connection (password from env)", res["status"] != "down" and res["version"], res.get("error") or "")
    code, node = call("POST", "/nodes", sql)
    check("[sql] saved as a node", code == 201, str(node))
    check("[sql] second SQL Server node refused (409)", call("POST", "/nodes", {**sql, "name": "sql-2"})[0] == 409)
    applied = wait_for(lambda: "SQL Server target: demo-sql (console)" in compose("logs", "--since", "5m", "engine"), timeout=120)
    check("[sql] engine applied it without restart", bool(applied))
    fleet = call("GET", "/fleet")[1]
    deep = next(n for n in fleet["nodes"] if n["deep"])
    check("[sql] fleet shows it as console-managed", deep["source"] == "console" and deep["id"] == node["id"])
    call("DELETE", f"/nodes/{node['id']}", expect=200)
    back = wait_for(lambda: "SQL Server target: demo-sql (config.yaml)" in compose("logs", "--since", "5m", "engine"), timeout=120)
    check("[sql] deleting it falls back to config.yaml", bool(back))
    after = call("GET", "/fleet")[1]
    check("[sql] deep analysis still reporting", next(n for n in after["nodes"] if n["deep"])["status"] not in ("down", None))


if __name__ == "__main__":
    started = time.time()
    print(f"== lifecycle for {len(KINDS)} database types (parallel)")
    with ThreadPoolExecutor(max_workers=len(KINDS)) as pool:
        for future in [pool.submit(lifecycle, k) for k in KINDS]:
            try:
                future.result()
            except Exception as exc:  # noqa: BLE001
                check("lifecycle crashed", False, repr(exc))
    for step in (validation, outage, threshold, sqlserver):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} crashed", False, repr(exc))
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed in {time.time() - started:.0f} s")
    for name, _, detail in failed:
        print(f"FAILED: {name} {detail}")
    sys.exit(1 if failed else 0)
