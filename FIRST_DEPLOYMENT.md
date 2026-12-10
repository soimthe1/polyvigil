# PolyVigil - production deployment

This guide installs PolyVigil on a new server, step by step. You do not need to know
the project. Follow the sections in order and check the "Expected" result after each step.

Some words used below:
- **Image**: a packaged copy of one part of the application. All three images (engine, api, web)
  arrive together in one `.tar` file.
- **Container**: a running application part, started from an image.
- **Build PC**: the development computer that has the source code and internet access.
- **Target server**: the (air-gapped) server where the application will run. It needs Docker.
- **Database server**: the SQL Server instance being monitored.

The application has three containers: `engine` (collects data from SQL Server on a schedule and
writes findings), `api` (port 8000) and `web` (the browser console, port 8080). It stores its data
in an existing PostgreSQL and InfluxDB 3; it uses an LLM server (Ollama) for wording. Charts are
built into the console. None of these three are installed by this guide's compose file.

## 0. Before you start

Collect these values first. You will use them in steps 3 and 4.

| Placeholder | What it is | Where to get it |
|---|---|---|
| `<SERVER>` | Hostname or IP of the target server | Your server administrator |
| `<SQL_SERVER>` | The monitored SQL Server, as `host\instance` or an AG listener name, and its port (normally 1433) | The DBA team |
| `<SQL_LOGIN>` | Name for the read-only monitoring login. The example config uses `polyvigil_monitor` (`sql_server.username` in `config/config.yaml`) | Keep it, or choose another and change `username` in step 4 |
| `<SQL_PASSWORD>` | A strong password for that login | You choose it in step 3a |
| `<PG_HOST>` | Host of the PostgreSQL server. `host.docker.internal` if PostgreSQL runs on the target server itself | The database team, or yourself (step 3b) |
| `<PG_PASSWORD>` | Password for the PostgreSQL user `polyvigil` | You choose it in step 3b |
| `<PG_ADMIN_PASSWORD>` | Password of the PostgreSQL `postgres` superuser (only to create the database) | The database team, or yourself (step 3b) |
| `<INFLUX_URL>` | InfluxDB 3 address, e.g. `http://host.docker.internal:8181` | The team that runs InfluxDB |
| `<INFLUX_CONTAINER>` | Name of the InfluxDB container (`docker ps`), only if InfluxDB runs in Docker | Same team |
| `<INFLUX_ADMIN_TOKEN>` | An InfluxDB admin token, to create the database and the application token | Same team |
| `<INFLUX_TOKEN>` | The token the application writes with (created in step 3c) | Step 3c |
| `<LLM_URL>` | Ollama address, e.g. `http://llm-host:11434` | The team that runs the LLM server |
| `<LLM_MODEL>` | Exact model name on that server; the shipped config uses `qwen3-coder:30b` | Same team; `<LLM_URL>/api/tags` lists them |

You need:
- On the build PC: Docker Desktop running, and this project folder.
- On the target server: Docker with the `docker compose` command, and a user allowed to run Docker
  (on Linux: member of the `docker` group, or put `sudo` in front of every `docker` command).
- On the database server: a login with `sysadmin` rights (or `securityadmin` plus rights in
  `msdb`) to create the monitoring login.
- On PostgreSQL: the `postgres` superuser (or any user allowed to create users and databases).
- Time: about 45 minutes, plus the image build (15-30 minutes on the build PC the first time).

## 1. Build (on the build PC)

Open PowerShell in the project folder and run:

```powershell
.\scripts\dev.ps1 build
```

Expected: the last lines say `Done: ...\dist\polyvigil-<timestamp>.tar (about 700 MB)`.
If it fails with "docker" errors, start Docker Desktop and run the command again. The engine image
downloads PyTorch and an embedding model during the build, so the build PC needs internet access.

Copy these to a USB drive (or any transfer medium), keeping the `config` folder as a folder:

```
dist\polyvigil-<timestamp>.tar
docker-compose.prod.yaml
.env.prod.example
config\                  (the whole folder, including local\ if you made one)
branding\                (the whole folder)
FIRST_DEPLOYMENT.md
```

## 2. Prerequisites (on the target server)

Create a folder named `polyvigil` (for example `/opt/polyvigil` on Linux or
`D:\Apps\polyvigil` on Windows) and copy everything from step 1 into it:

```
polyvigil/
  docker-compose.prod.yaml
  .env.prod.example
  FIRST_DEPLOYMENT.md
  polyvigil-<timestamp>.tar
  branding/
  config/
    config.yaml
    config.prod.yaml
    local/            (your own values, step 4)
```

Minimum size: 4 CPU cores, 8 GB RAM, 15 GB free disk for the images (Docker's data folder).

Open a terminal in that folder and check Docker:

```bash
docker --version
docker compose version
```

Expected: both print a version number. If `docker compose` is unknown, install the Docker Compose plugin.

Check that ports 8000 and 8080 are free:

```bash
docker ps --format "{{.Names}} {{.Ports}}"
```

Expected: no line containing `:8000->` or `:8080->`. If another container uses one of them, change
the left number of `"8000:8000"` or `"8080:80"` in `docker-compose.prod.yaml` to a free port and
use that port everywhere below. Open port 8080 (the console) in the server firewall for the users'
network; port 8000 only needs to be reachable by an external agent platform, if you use one.

The target server must reach these (outbound):

| To | Port | Check (from the target server) |
|---|---|---|
| SQL Server `<SQL_SERVER>` | 1433 (or its port) | PowerShell: `Test-NetConnection <sql host> -Port 1433` / Linux: `nc -vz <sql host> 1433` |
| PostgreSQL `<PG_HOST>` | 5432 | `nc -vz <pg host> 5432` |
| InfluxDB | 8181 | `curl <INFLUX_URL>/health` |
| Ollama `<LLM_URL>` | 11434 | `curl <LLM_URL>/api/tags` |
| Qdrant (optional) | 6333 | `curl http://<qdrant host>:6333/collections` |

Expected: the connection succeeds, `curl <INFLUX_URL>/health` answers (or says a token is needed),
and `/api/tags` lists `<LLM_MODEL>`. If something times out, ask the network team to open it
before you continue. Without SQL Server, PostgreSQL or InfluxDB the application cannot run; without
Ollama it runs but writes plain template text, and Ask AI says it is unavailable.

## 3. External setup

### 3a. SQL Server: read-only monitoring login (on the database server)

Run in SQL Server Management Studio (or `sqlcmd`) as a `sysadmin`, connected to `<SQL_SERVER>`.
The login only reads: dynamic management views, catalog views, `msdb` job and backup history.
On an Always On availability group, run steps 1-3 on **every** replica (logins are per instance),
and create the login with the same SID on each (`CREATE LOGIN ... WITH PASSWORD = ..., SID = ...`).

Step 1 - login and server-level permissions:

```sql
USE [master];
CREATE LOGIN [<SQL_LOGIN>] WITH PASSWORD = N'<SQL_PASSWORD>', CHECK_POLICY = ON, DEFAULT_DATABASE = [master];
-- Server-wide DMVs: sessions, waits, counters, query stats and plans, I/O, volumes,
-- ring buffers, Extended Events (deadlocks), availability groups, transactions.
GRANT VIEW SERVER STATE TO [<SQL_LOGIN>];
-- sys.master_files, logins and sysadmin role members, object definitions in every database.
GRANT VIEW ANY DEFINITION TO [<SQL_LOGIN>];
-- Switch into each database (fragmentation, statistics, log, index and schema checks).
GRANT CONNECT ANY DATABASE TO [<SQL_LOGIN>];
GRANT VIEW ANY DATABASE TO [<SQL_LOGIN>];
```

Expected: `Commands completed successfully.`

Step 2 - only on SQL Server 2022 and later (`SELECT @@VERSION` shows `SQL Server 2022` or newer).
Without these, several DMVs return no rows instead of an error:

```sql
USE [master];
GRANT VIEW SERVER PERFORMANCE STATE TO [<SQL_LOGIN>];
```

Step 3 - a user with `VIEW DATABASE STATE` in every online database (plus `model`, so new
databases inherit it), and read access to job and backup history in `msdb`:

```sql
DECLARE @db sysname, @sql nvarchar(max);
DECLARE dbs CURSOR LOCAL FAST_FORWARD FOR
    SELECT name FROM sys.databases
    WHERE state_desc = 'ONLINE' AND is_read_only = 0 AND name NOT IN (N'master', N'tempdb');
OPEN dbs;
FETCH NEXT FROM dbs INTO @db;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @sql = N'USE ' + QUOTENAME(@db) + N';
        IF DATABASE_PRINCIPAL_ID(N''<SQL_LOGIN>'') IS NULL
            CREATE USER [<SQL_LOGIN>] FOR LOGIN [<SQL_LOGIN>];
        GRANT VIEW DATABASE STATE TO [<SQL_LOGIN>];';
    -- SQL Server 2022 and later: uncomment the next line.
    -- SET @sql += N' GRANT VIEW DATABASE PERFORMANCE STATE TO [<SQL_LOGIN>];';
    EXEC sys.sp_executesql @sql;
    FETCH NEXT FROM dbs INTO @db;
END
CLOSE dbs; DEALLOCATE dbs;

USE [msdb];
GRANT SELECT ON dbo.sysjobs TO [<SQL_LOGIN>];
GRANT SELECT ON dbo.sysjobhistory TO [<SQL_LOGIN>];
GRANT SELECT ON dbo.backupset TO [<SQL_LOGIN>];
```

Expected: `Commands completed successfully.` A database restored or attached later (not created
from `model`) needs this step again.

Optional: the stale-statistics check uses `sys.dm_db_stats_properties`, which only reports tables
the login may read. To check every table, also run `GRANT SELECT ALL USER SECURABLES TO [<SQL_LOGIN>];`
in `master`. This lets the login read table data, so ask your security officer first; without it
the check simply covers fewer tables.

Check the permissions as that login (still as `sysadmin`):

```sql
EXECUTE AS LOGIN = N'<SQL_LOGIN>';
SELECT COUNT(*) AS volumes FROM sys.master_files AS f CROSS APPLY sys.dm_os_volume_stats(f.database_id, f.file_id);
SELECT COUNT(*) AS waits FROM sys.dm_os_wait_stats;
SELECT COUNT(*) AS jobs FROM msdb.dbo.sysjobs;
SELECT COUNT(*) AS sysadmins FROM sys.server_role_members;
REVERT;
```

Expected: every count is above 0 (`jobs` may be 0 if the instance has no SQL Agent jobs). A count
of 0 for `volumes` or `waits` means a grant is missing (often step 2 on SQL Server 2022).

### 3b. PostgreSQL: database and user

If you already have a PostgreSQL server, run this as `postgres` (psql or pgAdmin), with your password:

```sql
CREATE USER polyvigil WITH PASSWORD '<PG_PASSWORD>';
CREATE DATABASE polyvigil OWNER polyvigil;
```

Expected: `CREATE ROLE` and `CREATE DATABASE`. The application creates and upgrades its own tables
(database migrations) every time the `api` or `engine` container starts; you never run them by hand.

If there is no PostgreSQL yet, you can run one in Docker on the target server (you need a
`postgres.tar` image file, saved on a connected PC with `docker pull postgres` and
`docker save -o postgres.tar postgres`). Linux / PowerShell, in any folder:

```bash
docker load -i postgres.tar
docker run -d --name postgres --restart unless-stopped -e POSTGRES_PASSWORD=<PG_ADMIN_PASSWORD> -p 5432:5432 -v pgdata:/var/lib/postgresql postgres
docker exec -it postgres psql -U postgres -c "CREATE USER polyvigil WITH PASSWORD '<PG_PASSWORD>';"
docker exec -it postgres psql -U postgres -c "CREATE DATABASE polyvigil OWNER polyvigil;"
```

Expected: a container id, then `CREATE ROLE` and `CREATE DATABASE`. Then `<PG_HOST>` is
`host.docker.internal`. A graphical tool is optional: pgAdmin (`dpage/pgadmin4` image) runs with
`docker run -d --name pgadmin -e PGADMIN_DEFAULT_EMAIL=<your email> -e PGADMIN_DEFAULT_PASSWORD=<a password> -p 5050:80 dpage/pgadmin4`
and opens on `http://<SERVER>:5050`.

### 3c. InfluxDB 3: database, token and retention

The application writes metrics into the InfluxDB 3 database `polyvigil` (`storage.influxdb.bucket`).
Run on the InfluxDB host (if InfluxDB runs in Docker, prefix each command with
`docker exec -it <INFLUX_CONTAINER>`):

```bash
influxdb3 create database polyvigil --retention-period 90d --token <INFLUX_ADMIN_TOKEN>
```

Expected: a message that the database was created. If it already exists, set the retention instead:

```bash
influxdb3 update database --database polyvigil --retention-period 90d --token <INFLUX_ADMIN_TOKEN>
```

Retention matters: data older than 90 days is then discarded automatically. The application has no
cleanup of its own for InfluxDB.

Token for the application: InfluxDB 3 Core has only an admin token, so use `<INFLUX_ADMIN_TOKEN>`
as `<INFLUX_TOKEN>`. On InfluxDB 3 Enterprise create a token with read and write permission on
database `polyvigil` only (`influxdb3 create token --permission "db:polyvigil:read,write" --name polyvigil --token <INFLUX_ADMIN_TOKEN>`)
and copy the token it prints; it is shown only once.

### 3d. Ollama model (on the LLM server)

The model must already be on the LLM server (it has no internet). Check: `curl <LLM_URL>/api/tags`
lists `<LLM_MODEL>`. If not, the team that runs Ollama loads it there.

### 3e. Other databases to monitor: read-only logins

Every other database is added later in the console (*Databases > Add database*) with a login like these.
They only read status and statistics; none of them can change data.

```sql
-- PostgreSQL 13+ (run as a superuser; pg_stat_statements enables query analysis)
CREATE ROLE polyvigil LOGIN PASSWORD '<password>';
GRANT pg_monitor TO polyvigil;
-- postgresql.conf: shared_preload_libraries = 'pg_stat_statements'  (restart), then in each database:
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- MySQL 5.7 / 8.x (performance_schema must be ON, the default)
CREATE USER 'polyvigil'@'<monitor-host>' IDENTIFIED BY '<password>';
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'polyvigil'@'<monitor-host>';
```

```js
// MongoDB (mongosh, admin database)
db.createUser({ user: "polyvigil", pwd: "<password>", roles: ["clusterMonitor", "readAnyDatabase"] })
```

- Redis 6+: an ACL user allowed `INFO`, `CONFIG GET`, `SLOWLOG GET`, `SCAN`, `TYPE`, `TTL`, `MEMORY USAGE`, `ACL LIST`,
  for example `ACL SETUSER polyvigil on ><password> -@all +info +config|get +slowlog|get +scan +type +ttl +memory|usage +acl|list ~*`.
- Elasticsearch / OpenSearch: a user with the `monitor` cluster privilege (Elasticsearch: the built-in
  `monitoring_user` role; OpenSearch: `readall_and_monitor`).
- ClickHouse: `CREATE USER polyvigil IDENTIFIED BY '<password>'; GRANT SELECT ON system.* TO polyvigil;`
- Neo4j / Memgraph, Qdrant, InfluxDB, MinIO: see the user field hint in the Add database form.

A superuser / admin login is never needed. Where one is given anyway (PostgreSQL superuser), a few extra checks
run (`pg_hba.conf` rules, password hashing).

## 4. Configuration (on the target server, in the `polyvigil` folder)

Your own values go in `config/local/config.prod.yaml` (create the folder; it is merged over
`config/config.yaml` and `config/config.prod.yaml`, so you list only what differs). Create it
with these values:

```yaml
ai:
  default:
    enabled: true            # or leave AI off and set it later in Settings > AI
    base_url: <LLM_URL>
    model: <LLM_MODEL>

sql_server:
  name: "<a short display name for this SQL Server>"
  host: '<SQL_SERVER host\instance or listener>'
  port: 1433
  username: "<SQL_LOGIN>"

storage:
  postgres:
    host: <PG_HOST>
  influxdb:
    url: <INFLUX_URL>
  qdrant:
    enabled: false

```

- Anything you leave out keeps the value from `config/config.yaml`.
- Weekly report by e-mail (optional): turn on `email:` with your internal SMTP relay, then add
  `reports: {email_enabled: true, recipients: ["<team@your-domain>"], weekday: "mon", hour: 7, console_url: "https://<console>"}`.
  The Report page (print / save as PDF) works without it.
- Sign-in (optional): add `auth: {enabled: true, ldap: {url: "ldaps://<dc>:636", user_dn_template: "{username}@<domain>"}, admin_users: ["<admin login>"]}`
  and set `POLYVIGIL_AUTH_SECRET` in `.env.prod`. Everyone in the directory can then sign in as a viewer; the listed
  admins promote others on *System > Users & roles*. Off (`enabled: false`): no sign-in page, everyone has full rights.
- `sql_server.type`: `ag_listener` for an availability-group listener, `standalone` otherwise.
- Qdrant is optional. Keep `qdrant: enabled: false` unless a Qdrant server exists; then set its
  `url:` instead.
- Never use `localhost` or `127.0.0.1`: inside a container that is the container itself. For a
  service on the target server itself use `host.docker.internal`.
- Indentation matters in YAML: use spaces, exactly as shown. Never put a password in these files;
  the application refuses to start if it finds one.

Create the secrets file:

```bash
cp .env.prod.example .env.prod          # Linux
copy .env.prod.example .env.prod        # Windows
```

Open `.env.prod` and fill in:

| Variable | Value |
|---|---|
| `POLYVIGIL_SQL_PASSWORD` | `<SQL_PASSWORD>` |
| `POSTGRES_PASSWORD` | `<PG_PASSWORD>` |
| `INFLUX_TOKEN` | `<INFLUX_TOKEN>` |
| `LLM_API_KEY` | leave empty (only for an OpenAI-compatible gateway that needs a key) |
| `SMTP_PASSWORD`, `POP3_PASSWORD` | leave empty unless you turn on `email:` in the config |
| `AGENT_TOOLS_API_KEY` | leave empty unless you turn on `agent_tools:` in the config |

On Windows, make sure it is saved as `.env.prod`, not `.env.prod.txt` (check with `dir /a`).
On Linux, limit who can read it: `chmod 600 .env.prod`.

## 5. First start

Load the images (use the real file name):

```bash
docker load -i polyvigil-<timestamp>.tar
```

Expected: three lines `Loaded image: polyvigil-engine:latest`, `...-api:latest`, `...-web:latest`.

Start the application:

```bash
docker compose -f docker-compose.prod.yaml --env-file .env.prod up -d
```

Expected: `Container polyvigil-engine-1  Started`, and the same for `api-1` and `web-1`.
If it says `couldn't find env file`, `.env.prod` is missing or misnamed (step 4).

On the first start the `api` and `engine` containers create the tables in PostgreSQL. Nothing else
needs to be run by hand.

## 6. Verify

Wait one minute, then:

```bash
docker compose -f docker-compose.prod.yaml ps
```

Expected: `engine`, `api` and `web` show `Up`; `api` shows `(healthy)`.

```bash
curl http://localhost:8000/api/health
```

Expected: `{"status":"ok"}`.

Check SQL Server access with the monitoring login, from inside the api container:

```bash
docker compose -f docker-compose.prod.yaml exec api python -c "from engine.connectors.mssql import query; from shared.config import load_config; print(query(load_config().sql_server, 'SELECT SUSER_SNAME() AS login_name, @@SERVERNAME AS server')[0])"
```

Expected: `{'login_name': '<SQL_LOGIN>', 'server': '...'}`.

Check the engine's startup lines:

```bash
docker compose -f docker-compose.prod.yaml logs engine
```

Expected: `Loaded config for SQL Server target ...`, `LLM check OK: Ollama reachable at <LLM_URL>, model '<LLM_MODEL>' available`
and `Starting scheduler...`, with no `Traceback`. A `Qdrant check FAILED` line is fine when Qdrant
is disabled or absent.

Check the LLM status and configuration the console sees:

```bash
curl http://localhost:8000/api/meta
```

Expected: `"llm_reachable": true`, `"llm_status": "ok"`, your `llm_endpoint` and `llm_model`.

Finally open `http://<SERVER>:8080` in a browser from a user's PC. Expected: the Overview page with
the server name. Live values (sessions, waits, CPU) appear after the first collection cycle (about
one minute); findings after the first analysis cycle (about 15 minutes).

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `docker compose up` tries to download an image and fails | The images were not loaded | Run the `docker load` command from step 5 first |
| `couldn't find env file` | `.env.prod` missing or named `.env.prod.txt` | Redo the last part of step 4 |
| `port is already allocated` on 8000 or 8080 | Another container, often an older installation of this application started from `docker-compose.prod.yml` in another folder | `docker ps` to find it; stop the old stack in its folder with `docker compose -p polyvigil -f docker-compose.prod.yml down`, or change the port (step 2) |
| Logs show `config.yaml not found` | The `config` folder is not next to `docker-compose.prod.yaml` | Put it there (step 2 layout), then start again |
| Logs show `Extra inputs are not permitted` or `secrets belong in .env` naming a key | A typo, wrong indentation or a password in `config/local/config.prod.yaml` | Fix the named key (passwords go in `.env.prod`), then start again |
| Logs show `Required environment variable 'POLYVIGIL_SQL_PASSWORD' is not set` (or another name) | That line is empty or missing in `.env.prod` | Fill it in (step 4), then `docker compose -f docker-compose.prod.yaml --env-file .env.prod up -d` |
| `Login failed for user '<SQL_LOGIN>'` | Wrong password, login missing on this replica, or SQL authentication disabled | Re-check step 3a and `POLYVIGIL_SQL_PASSWORD`; the instance must allow "SQL Server and Windows Authentication" |
| `Login timeout expired` / TCP provider error | Firewall or wrong host/port | Check step 2's SQL Server connection test; check `sql_server.host` and `port` |
| Overview disk-free card or "Disk free" trend chart stays empty, waits empty | Missing `VIEW SERVER STATE` / 2022 performance-state grants | Step 3a steps 1-2 and its check query |
| No failed-job or backup findings ever | No read access to `msdb` history | Step 3a step 3 (`msdb` grants) |
| `Postgres not reachable yet ... retrying`, then the container restarts | Wrong `<PG_HOST>`, password, or firewall | Check `storage.postgres.host` and `POSTGRES_PASSWORD`; test with `nc -vz <pg host> 5432` |
| `DuplicateTable` / `relation "findings" already exists` at startup | The `polyvigil` database was used by an old version without migration tracking | Once: `docker compose -f docker-compose.prod.yaml run --rm api alembic stamp 85b1d08e3794`, then start again |
| InfluxDB write warnings (`401`, `unauthorized`) in engine logs | Wrong or read-only token | Fix `INFLUX_TOKEN` (step 3c) and restart |
| `/api/meta` shows `"llm_reachable": false` | Ollama unreachable or `base_url` says `localhost` | Fix `ai.default.base_url` in `config/local/config.prod.yaml`, check the firewall, then `docker compose -f docker-compose.prod.yaml restart` |
| `"llm_status": "model_missing"` | The model name does not match the server's list | Copy the exact name from `<LLM_URL>/api/tags` into `ai.default.model` and restart |
| Ask AI says "isn't reachable" although Ollama answers | A slow or thinking model hits the timeout | Raise `ai.default.timeout_seconds` (e.g. 300) in `config/local/config.prod.yaml` and restart |
| The browser cannot open `http://<SERVER>:8080` | Firewall or port in use | Open the port in the firewall; check step 2 |
| The `findings` table grows very large | Many findings over a long period | Resolved findings are purged after 30 days automatically (`maintenance:`); to start fresh run `TRUNCATE TABLE findings; TRUNCATE TABLE health_summary;` in the `polyvigil` database (the summary regenerates on the next cycle) |

To see what the application is doing: `docker compose -f docker-compose.prod.yaml logs -f` (Ctrl+C to leave).

Upgrades later: copy the new `.tar`, run `docker load -i <new tar>`, then the start command from step 5 again.
Configuration changes: edit `config/local/config.prod.yaml` and run `docker compose -f docker-compose.prod.yaml restart`.
