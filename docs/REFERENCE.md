# PolyVigil reference

The operator manual: how it is built, configured, run, tested and deployed. What it does and why:
[README](../README.md). Why each design decision was made: [UNDER_THE_HOOD.md](../UNDER_THE_HOOD.md). First setup on
a new server: [FIRST_DEPLOYMENT.md](../FIRST_DEPLOYMENT.md).

## Architecture

```mermaid
flowchart LR
    DBs[(Your databases<br/>12 engines)] -- read-only logins --> E[engine<br/>probes · rules · forecasts · correlation]
    E --> PG[(PostgreSQL<br/>findings, history, users, audit)]
    E --> IX[(InfluxDB 3<br/>metrics)]
    E -. optional .-> LLM[Local LLM<br/>Ollama / OpenAI-compatible]
    E -. optional .-> Q[(Qdrant<br/>anti-pattern search)]
    E -. optional .-> M[Internal SMTP relay]
    A[api · FastAPI] --> PG
    A -. optional .-> LLM
    A -. optional .-> D[LDAP / AD]
    W[web · React + nginx] -- /api --> A
    U((Browser)) --> W
```

| Part | Path | Role |
|---|---|---|
| engine | `engine/` | APScheduler process: SQL Server collectors and analysers, the telemetry runner for every other engine, intelligence (forecasts, anomalies, assessments), correlation, alerts, weekly report, retention |
| probes | `engine/telemetry/probes/` | One read-only probe per engine plus its DBA checks (`<engine>_dba.py`): findings with fixes, query advice |
| registry | `engine/telemetry/kinds.py` | Every engine's connection form, metrics, meaning, thresholds and inventory columns; the console renders from it |
| api | `api/` | FastAPI: reads PostgreSQL, sign-in and roles, audit log, report, settings, on-demand AI |
| web | `web/` | React + TypeScript + Tailwind console, served by nginx; English and Arabic (RTL), dark and light |
| shared | `shared/` | Config, models, migrations bootstrap, narrative layer, AI providers, report builder, brand, notifications |

How a finding is made:

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant DB as Monitored database
    participant R as Rules / DBA checks
    participant N as Narrative
    participant P as PostgreSQL
    S->>DB: read status, statistics, query logs (read-only)
    S->>R: raw values
    R->>R: thresholds, rates over real elapsed time, plan parsing, trends
    R->>N: finding + real numbers + fix
    N->>N: deterministic template (EN/AR)
    N-->>N: optional local-LLM rewording (cached; falls back to the template)
    N->>P: upsert finding, fix, evidence
    R->>P: auto-resolve what cleared, correlate root causes, health verdict
```

## Make it yours

One codebase serves the public release and each organisation's own deployment. Nothing organisation-specific is in
the code.

| What | Where | Committed? |
|---|---|---|
| Product name, Arabic name, tagline, logo, favicon, theme | `branding/brand.example/` (public) · `branding/brand.local/` (yours, wins) | example only |
| Hosts, directory, model servers, thresholds | `config/config.yaml` (neutral defaults) · `config/local/config.yaml` (yours, merged last) | defaults only |
| Production differences | `config/config.prod.yaml` · `config/local/config.prod.yaml` (with `APP_ENV=prod`) | defaults only |
| Secrets | `.env` / `.env.prod`, or `<NAME>_FILE` (Docker secrets) | never |
| Your documents | `docs/local/` | no |
| Words that must never be published | `config/local/release-words.txt` | no |

`python scripts/release_check.py` must print **Ready** before anything is published; `.githooks/pre-push` refuses
any push that carries a private path.

## Supported databases

| Engine | What it checks | Least privilege |
|---|---|---|
| **SQL Server** 2016+ (instance or Always On listener) | Deep analysis: findings in four time horizons, query and plan analysis, fix scripts, correlation, AI narratives | `VIEW SERVER STATE` + view permissions ([grant script](../FIRST_DEPLOYMENT.md)) |
| **PostgreSQL** 13+ | Connections, locks, long and idle-in-transaction sessions, cache, vacuum and dead rows, transaction-ID wraparound, standbys and slots, WAL archiving, duplicate / unused / invalid indexes, foreign keys without an index, `pg_stat_statements` analysis with `CREATE INDEX CONCURRENTLY` fixes | `pg_monitor` (a superuser also checks `pg_hba` and password hashing) |
| **MySQL** 5.7 / 8.x | Connections, InnoDB buffer pool, row locks and deadlocks, binlog and replicas, tables without a primary key, redundant and unused indexes, accounts without a password, statement-digest analysis with index fixes | `PROCESS`, `REPLICATION CLIENT`, `SELECT` |
| **MongoDB** 4.4+ | Replica set and oplog window, WiredTiger cache and tickets, security and backups, redundant / unused indexes, profiler analysis with `createIndex` fixes | `clusterMonitor` + `read` |
| **Redis** 6+ / Valkey | Memory and eviction policy, hit ratio, persistence and replicas, ACLs, big keys and key patterns, slow-log analysis | `INFO`, `CONFIG GET`, `SLOWLOG`, `SCAN` |
| **Elasticsearch** 7.17+ / 8, **OpenSearch** 2 | Cluster status, shard sizing, snapshots and policies (SLM / Snapshot Management), lifecycle (ILM / ISM), mappings, JVM, searches with DSL advice | `monitor` cluster privilege |
| **ClickHouse** | Query-log analysis with data-skipping index fixes, table design, parts and merges, mutations, replication queue, backups, users | `SELECT` on `system.*` |
| **InfluxDB** 3 | Health, write and query rates, Parquet file health, query advice, open access | read token (optional) |
| **Qdrant** | Collections, indexing, snapshots, API key, quantization and payload-index advice | API key (optional) |
| **Neo4j** 4.4+ / 5, **Memgraph** | Databases, graph size, memory, auth, heap and page cache, WAL and snapshots, index health, Cypher advice | any user |
| **MinIO** / S3-compatible | Write quorum, capacity, drives and nodes offline, public buckets, versioning, encryption, lifecycle | read access key |

Every engine also gets network latency, availability, forecasts to its limits, anomalies against its own normal,
root-cause groups and a written assessment. Thresholds and meanings live in
[`engine/telemetry/kinds.py`](../engine/telemetry/kinds.py).

### SQL Server, in depth

| Horizon | Examples |
|---|---|
| **Now** | Blocking, missing indexes, fragmentation, stale statistics, disk space, failed jobs, long transactions, CPU, I/O latency, MAXDOP / cost threshold / max memory, log VLFs and usage, deadlocks, stale backups, tempdb files |
| **1-3 months** | Disk growth projection, plan-cache churn, orphaned users, untrusted constraints, sysadmin membership |
| **3-6 months** | Fragmentation trend, unused and duplicate indexes, duplicate / unused procedures, heaps, foreign keys without an index |
| **Query analysis** | `SELECT *`, `NOLOCK`, leading-wildcard `LIKE`, non-sargable predicates, scalar UDFs, cursors, implicit conversions, tempdb spills, key lookups, large scans, missing indexes from the plan, ad-hoc storms, plan instability, `UPDATE`/`DELETE` without `WHERE` |

## Sign-in and roles

One switch, `auth.enabled`:

- `false` (default): no sign-in page; everyone has full rights. For a trusted network or behind your reverse proxy.
- `true`: sign-in against `auth.ldap.url` (LDAP bind; `DOMAIN\name`, `name@domain` and `name` are the same person).
  Sessions are HMAC-signed tokens in an HttpOnly, SameSite=Strict cookie keyed by `POLYVIGIL_AUTH_SECRET`
  (`auth.cookie_secure` for HTTPS).

| Role | May |
|---|---|
| **viewer** | See everything. Everyone who signs in starts here and appears on *System > Users & roles* |
| **operator** | Also run checks now, pause or resume monitoring, resolve findings |
| **admin** | Also add, change and remove databases and users, System pages. `auth.admin_users` are always admins |

## Reports and audit log

- **Report page** (`/report`, `GET /api/report?days=7|30`): databases with state and backup status, most important
  open findings, findings by DBA duty, limits coming up. *Print / save as PDF* uses the browser, so it works offline.
- **Weekly e-mail** (optional): `reports.email_enabled`, `recipients`, `weekday`, `hour`, `console_url`, sent through
  the SMTP relay under `email:`.
- **Audit log** (*System > Audit log*, admins): every sign-in, failed sign-in, sign-out and change (databases, users,
  settings, resolved findings), with who, what, on which object, when and from where. Refused attempts are logged.
  Kept 30 days.

## Security

- **Read-only on every monitored database.** Status commands and system tables only; fix scripts are shown, never
  run. Connect and statement timeouts on every check; one slow database never delays the others.
- **Secrets** live only in `.env`, environment variables or `*_FILE` files; the configuration loader refuses them in
  YAML. The quick start generates its own random secrets on first start.
- **Credentials typed in the console** are encrypted at rest with `POLYVIGIL_SECRET_KEY` (Fernet) and never sent
  back to the browser.
- **No data leaves your network.** No telemetry, no cloud calls, fonts and assets bundled; the AI is your own model
  server or nothing.
- **Agent-tools API** (`/api/agent-tools/*`, for an external automation platform) is off by default and needs the
  `X-Agent-Tools-Key` header.
- **Retention**: nothing is kept longer than 30 days.

Please report vulnerabilities privately through GitHub's *Report a vulnerability* button.

## Configuration

Main sections of `config/config.yaml`: `sql_server`, `collection`, `analysis`, `thresholds`, `storage` (postgres,
influxdb, qdrant), `ai`, `llm`, `auth`, `email`, `alerts`, `reports`, `maintenance`, `language`, `api`,
`agent_tools`. Unknown keys and secret-looking values are refused at start-up.

| Variable | Purpose |
|---|---|
| `POLYVIGIL_SQL_PASSWORD` | SQL Server monitoring login |
| `POSTGRES_PASSWORD` | PostgreSQL password |
| `INFLUX_TOKEN` | InfluxDB token |
| `POLYVIGIL_AUTH_SECRET` | Session signing key when sign-in is on (random per start if unset) |
| `POLYVIGIL_SECRET_KEY` | Encrypts credentials typed in the console |
| `LLM_API_KEY` | Key for an OpenAI-compatible model server (or type it in Settings) |
| `SMTP_PASSWORD`, `POP3_PASSWORD` | Mail, when `email.enabled` |
| `AGENT_TOOLS_API_KEY` | When `agent_tools.enabled` |

## Commands

Windows helpers (`scripts/dev.ps1`); on macOS/Linux run the equivalent Python, npm and docker commands from the script.

| Command | Does |
|---|---|
| `.\scripts\dev.ps1 setup` | `.venv` (Python 3.11), `npm ci`, `.env` from `.env.example`, git hooks |
| `.\scripts\dev.ps1 start` / `stop` / `status` | Engine + API (:8000) + web (:5173) locally |
| `.\scripts\dev.ps1 test` | Compile and import checks, pytest, web type check and build |
| `.\scripts\dev.ps1 build` | Build the three images into `dist/polyvigil-<timestamp>.tar` |
| `.\scripts\dev.ps1 check` | Release check |
| `.\scripts\dev.ps1 publish -Message "..."` | Test, release check, commit, push |

## Images

`docker-compose.quickstart.yaml` builds from source. Every push to `main` and every `v*` tag also publishes ready-made
images (`.github/workflows/images.yml`): `ghcr.io/<owner>/polyvigil-engine`, `-api`, `-web` with tags `latest`,
the version and `sha-<commit>`. For air-gapped servers: `.\scripts\dev.ps1 build`, carry the archive, then
[FIRST_DEPLOYMENT.md](../FIRST_DEPLOYMENT.md).

## API

All under `/api`, JSON. Reads need any signed-in user when sign-in is on; changes need the role shown.

| Area | Endpoints |
|---|---|
| Estate | `GET /fleet`, `GET /estate`, `GET /report`, `GET /correlations` |
| Databases | `GET /nodes/kinds`, `GET /nodes/{id}`, `POST /nodes/test` · `POST /nodes`, `PUT/DELETE /nodes/{id}` (admin) · `POST /nodes/{id}/check-now`, `/pause` (operator) |
| Findings | `GET /findings`, `GET /findings/summary` · `POST /findings/{id}/resolve` (operator) |
| SQL Server | `GET /state`, `GET /state/history`, `GET /queries`, `GET /queries/{hash}/plan`, `POST /queries/{hash}/explain` |
| AI | `POST /ask`, `GET/PUT/DELETE /settings/ai` (admin) |
| People | `POST /auth/login`, `POST /auth/logout`, `GET /auth/status` · `/admin/users`, `/admin/audit` (admin) |
| System | `GET /system/health`, `GET /system/ai`, `GET /system/flow` (admin), `GET /health` |

## Project layout

```
api/            FastAPI app, routers, sign-in, audit
engine/         scheduler, SQL Server collectors and analysers, telemetry probes and DBA checks
shared/         config, models, narrative (templates + LLM), report, notifications, brand
web/            React console (pages, components, i18n en/ar)
migrations/     Alembic migrations (applied on start-up under an advisory lock)
config/         config.yaml (defaults), config.prod.yaml, quickstart/
branding/       brand.example/ (public)
examples/       demo-shop (SQL Server showcase), fleet (demo databases for --profile fleet)
tests/          pytest, e2e_fleet.py, e2e_ui.mjs
scripts/        dev.ps1, release_check.py, screenshots.mjs
```

## Tests

```bash
python -m pytest              # configuration, sign-in, roles, tokens, LDAP, audit, every engine's DBA checks, report
cd web && npm run build       # TypeScript type check + production build
python tests/e2e_fleet.py     # against the quick start with --profile fleet: every engine end to end (167 checks)
node tests/e2e_ui.mjs         # the console in a real browser: every page, keyboard, mobile, Arabic, light theme
```

CI runs pytest, the web build and a validation of the quick-start compose file on every push and pull request.
