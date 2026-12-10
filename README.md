<div align="center">

<img src="branding/brand.example/logo.svg" width="88" alt="PolyVigil logo">

# PolyVigil

**Your AI database administrator. It watches every database you run, explains what is wrong in plain language,<br>
hands you the exact command that fixes it, and never touches anything without you.**

An open-source, self-hosted **database monitoring and AI DBA platform** for mixed estates: SQL Server, PostgreSQL,
MySQL, MongoDB, Redis, Elasticsearch / OpenSearch, ClickHouse, InfluxDB, Qdrant, Neo4j, Memgraph and MinIO in one
console. Performance tuning, query analysis, capacity forecasting and root-cause analysis, fully **air-gapped**, with an
optional local LLM (Ollama, vLLM or any OpenAI-compatible server).

![License](https://img.shields.io/badge/license-Apache--2.0-0f766e)
![Engines](https://img.shields.io/badge/engines-12-14b8a6)
![Python](https://img.shields.io/badge/python-3.11-14b8a6)
![React](https://img.shields.io/badge/react-TypeScript-14b8a6)
![Air-gapped](https://img.shields.io/badge/air--gapped-ready-22c55e)
![Languages](https://img.shields.io/badge/UI-English%20%7C%20Arabic-22c55e)
![Tests](https://img.shields.io/badge/end--to--end%20checks-254%20passing-22c55e)

[Why](#why-it-exists) · [What sets it apart](#what-sets-it-apart) · [Every engine](#one-console-every-engine) ·
[What a DBA gets](#what-a-dba-gets) · [You stay in charge](#you-stay-in-charge) · [Tour](#a-tour) ·
[Quick start](#quick-start) · [Reference](docs/REFERENCE.md)

<img src="docs/images/overview.png" alt="PolyVigil overview: one health verdict for the whole estate" width="900">

</div>

---

## Why it exists

A modern estate is not one database. It is SQL Server for the core system, PostgreSQL and MySQL for the newer apps,
MongoDB, Redis, Elasticsearch, ClickHouse, a vector store, a graph and object storage. Each has its own tools, its
own metrics, its own experts, and most of the daily DBA work is the same everywhere: notice the problem, find the
cause, know the fix, check it worked.

PolyVigil does that routine work for all of them. It reads each database the way a senior DBA would, turns raw
numbers into **findings with a reason and a ready-to-run fix**, groups symptoms into **root causes**, forecasts when a
limit will be hit, and writes a short **assessment** of every database. Your people decide and act; PolyVigil makes
sure they never miss anything and never start from a blank page. It runs on your own servers, without internet.

## What sets it apart

| | Out of the box | PolyVigil |
|---|---|---|
| **Grafana + exporters** | Dashboards you build and read yourself | A meaning, a threshold and a fix for every number; nothing to build |
| **sp_Blitz, SQLWATCH** (free, SQL Server) | Excellent SQL Server health checks and history | The same DBA depth across twelve engines, continuous, with trends and cross-database root causes |
| **Cloud monitoring (Datadog DBM and similar)** | Broad, polished, hosted | Self-hosted and air-gapped: no agent calling home, no data leaving the network |
| **Commercial DB suites** | Mature, one or two engines, vendor support | Open source, every engine in one console, local LLM, rebrand in one folder |

## How it works

```mermaid
flowchart LR
    A[(Your databases)] -- read-only logins --> B[Probes<br/>status, statistics,<br/>query logs]
    B --> C[DBA rules<br/>thresholds, trends,<br/>query advice]
    C --> D[Findings<br/>reason + fix]
    D --> E[Root causes<br/>and forecasts]
    E --> F[Assessment<br/>local LLM, optional]
    F --> G([Console · report · alerts<br/>a person decides])
```

**Rules decide, the model only words.** Every finding, number and fix comes from deterministic code; the AI may
rephrase a finding, and when no model is reachable the same facts appear in clear template text.

## One console, every engine

| Relational | NoSQL and search | Analytics, time series, AI | Storage and graph |
|---|---|---|---|
| **SQL Server** (deep: plans, horizons) · **PostgreSQL** · **MySQL** | **MongoDB** · **Redis** / Valkey · **Elasticsearch** / **OpenSearch** | **ClickHouse** · **InfluxDB** 3 · **Qdrant** | **Neo4j** · **Memgraph** · **MinIO** / S3 |

Each engine is checked across **seven DBA duties**: availability, performance, capacity, security, backup and
recovery, configuration and queries. Add a database in the console (type, address, read-only login, **Test**,
**Save**) and monitoring starts. The read-only logins for every engine are in [FIRST_DEPLOYMENT.md](FIRST_DEPLOYMENT.md).

<img src="docs/images/fleet.png" alt="All databases on one map, worst first" width="900">

## What a DBA gets

| | |
|---|---|
| **Findings, not charts** | What is wrong, why it matters, the real numbers, what to do, in English or Arabic |
| **Fixes ready to run** | `CREATE INDEX CONCURRENTLY`, `VACUUM`, `ALTER USER`, snapshot and lifecycle policies, ACLs... complete and copy-ready, built from data, never by an LLM |
| **Query analysis on every engine** | Slow and wasteful statements grouped by shape, rows read against rows returned, advice and the missing index; SQL Server adds execution-plan hotspots and parameter-sniffing detection |
| **Root causes** | Related findings told as one story, across databases: one wrong clock, open access everywhere, no backups anywhere |
| **Ahead of time** | Days until disk, memory, connections or transaction-ID wraparound run out; anomalies against each database's own normal; regressions when a fixed issue comes back |
| **A written assessment** | A short DBA brief per database from your own model, plus *Ask AI* about the whole estate |

| A database: assessment, duties, metrics with meaning | Query analysis: the worst operator explained |
|---|---|
| <img src="docs/images/node.png" alt="Database page with the DBA assessment"> | <img src="docs/images/query-plan.png" alt="Query plan with the hotspot explained"> |
| **Findings with fixes** | **Root causes across the estate** |
| <img src="docs/images/findings.png" alt="Findings with copyable fixes"> | <img src="docs/images/correlation.png" alt="Root-cause groups"> |

## You stay in charge

| Concern | How it is handled |
|---|---|
| Changing databases | **Never.** Every login is read-only; fixes are shown for a person to review and run |
| Who may do what | Optional LDAP / Active Directory sign-in; **viewer · operator · admin**; every sign-in and change in an **audit log** |
| Managers and auditors | A **weekly estate report**: states, backups, top issues, limits ahead; print or save as PDF, optional e-mail through your own relay |
| Secrets | Only in `.env` or Docker secrets; console passwords encrypted at rest; never sent back to the browser |
| Air gap | No telemetry, no cloud calls, bundled fonts, your own model server or none; offline image archive for servers without internet |
| Data kept | Nothing older than 30 days |

## A tour

The quick start brings a SQL Server with a realistic shop database full of problems ([`examples/demo-shop`](examples/demo-shop)),
and `--profile fleet` adds one of every other engine.

1. **Overview**: one verdict for the estate, the last 24 hours, what changed, the capacity outlook.
2. **Databases**: the estate on one map, worst first; open any database for its assessment and duties.
3. **Findings**: by urgency and duty; copy the fix, run it yourself, watch the finding resolve.
4. **Query analysis**: pick an engine, open the heaviest statement, read the advice and the index to create.
5. **Report**: the week for your manager, as a PDF.

| The estate report | Arabic, right to left |
|---|---|
| <img src="docs/images/report.png" alt="Weekly estate report"> | <img src="docs/images/arabic.png" alt="Overview in Arabic"> |

## Engineering highlights

- **Deterministic core, optional AI.** Templates built from real numbers in two languages; the model may only
  reword, its answers are cached, and counts are never left to it.
- **Correct numbers.** Cumulative counters become real rates over elapsed time; per-NUMA counters aggregate
  worst-case; execution plans are parsed into operator trees.
- **One slow database never stalls the rest.** Every check runs in its own slot with connect and statement timeouts.
- **Safe schema evolution.** Alembic migrations on start-up under a Postgres advisory lock, so engine and API never race.
- **One codebase, public and private.** Brand and every organisation value live outside the code; a release check and
  a pre-push hook prove no private detail ships.
- **Tested end to end.** 167 checks drive every engine through the real stack and 87 drive the console in a browser
  (keyboard, mobile, Arabic, light theme). Every decision and its alternatives: [`UNDER_THE_HOOD.md`](UNDER_THE_HOOD.md).

## Quick start

Any computer with [Docker](https://docs.docker.com/get-docker/) and about 8 GB of free memory (13 GB with the fleet).

```bash
git clone https://github.com/soimthe1/polyvigil.git && cd polyvigil
docker compose -f docker-compose.quickstart.yaml up -d --build
```

1. Open **http://localhost:8080**. First findings appear within 2-3 minutes.
2. Want every engine? Add `--profile fleet` to the command above.
3. Optional AI: **Settings → AI configuration**, enter your model server, **Test**, **Save**. No restart.

Everything is included: its own PostgreSQL and InfluxDB, secrets generated on first start. Port taken?
`POLYVIGIL_WEB_PORT=9090`. Stop with `docker compose -f docker-compose.quickstart.yaml down` (`-v` deletes the demo data).
Production and air-gapped servers: [FIRST_DEPLOYMENT.md](FIRST_DEPLOYMENT.md).

## Documents

- [`docs/REFERENCE.md`](docs/REFERENCE.md) - architecture, engines in depth, sign-in and roles, reports, security,
  configuration, commands, API, layout, tests.
- [`UNDER_THE_HOOD.md`](UNDER_THE_HOOD.md) - every technique and decision: what, where, why, alternatives.
- [`FIRST_DEPLOYMENT.md`](FIRST_DEPLOYMENT.md) - one-time setup on a new server, including the read-only logins.

## License

Apache-2.0 (see [`LICENSE`](LICENSE)); third-party notices in [`NOTICE`](NOTICE).
