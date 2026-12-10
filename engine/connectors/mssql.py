"""
Thin wrapper around pyodbc for the single configured SQL Server target
(standalone instance or an AG listener - both connect the same way from the
client's point of view).
"""
from __future__ import annotations

import contextlib
import logging

import pyodbc

from shared.config import SqlServerConfig

logger = logging.getLogger(__name__)


def _escape_odbc_value(value: str) -> str:
    """ODBC connection strings use ; = { } as syntax characters. Wrapping a
    value in braces makes it literal, EXCEPT any '}' inside it must be
    doubled - this is the standard ODBC escaping rule, and covers passwords
    containing ; = { } or anything else that would otherwise break parsing."""
    return "{" + value.replace("}", "}}") + "}"


def build_connection_string(cfg: SqlServerConfig) -> str:
    parts = [
        f"DRIVER={{{cfg.driver}}}",
        f"SERVER={cfg.host},{cfg.port}",
        f"DATABASE={cfg.database}",
        f"Encrypt={'yes' if cfg.encrypt else 'no'}",
        f"TrustServerCertificate={'yes' if cfg.trust_server_certificate else 'no'}",
        f"Connection Timeout={cfg.connection_timeout_seconds}",
    ]
    if cfg.auth == "windows":
        parts.append("Trusted_Connection=yes")
    else:
        parts.append(f"UID={_escape_odbc_value(cfg.username)}")
        parts.append(f"PWD={_escape_odbc_value(cfg.password)}")
    return ";".join(parts)


@contextlib.contextmanager
def get_connection(cfg: SqlServerConfig):
    conn_str = build_connection_string(cfg)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        yield conn
    finally:
        conn.close()


def query(cfg: SqlServerConfig, sql: str, params: tuple = ()) -> list[dict]:
    """Runs a query and returns a list of dicts (column_name -> value)."""
    with get_connection(cfg) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        columns = [col[0] for col in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        return rows


def query_safe(cfg: SqlServerConfig, sql: str, params: tuple = (), context: str = "") -> list[dict]:
    """Same as query(), but logs and swallows errors instead of raising -
    used for optional DMVs (e.g. msdb job history) that may not always be
    accessible depending on permissions."""
    try:
        return query(cfg, sql, params)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Query failed (%s): %s", context or "unnamed", exc)
        return []


def query_in_database(
    cfg: SqlServerConfig, database: str, sql: str, params: tuple = (), context: str = ""
) -> list[dict]:
    """Runs a query against a SPECIFIC database's context (via USE), for the
    handful of DMVs/catalog views (sys.indexes, sys.stats, and similar) that
    only see whatever database the connection is currently sitting in -
    unlike most DMVs, which are instance-wide regardless of context.
    Logs and swallows errors, like query_safe().

    `params` was added for api/routers/agent_tools.py, which passes a
    caller-supplied table name in here (via OBJECT_ID(?)) rather than
    string-formatting it into the SQL - every other caller predates this and
    keeps working unchanged since the default is an empty tuple, identical
    to calling cursor.execute(sql) with no parameters."""
    try:
        with get_connection(cfg) as conn:
            cursor = conn.cursor()
            cursor.execute(f"USE [{database}]")
            cursor.execute(sql, params)
            columns = [col[0] for col in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Query failed (%s) in database '%s': %s", context or "unnamed", database, exc)
        return []


_SQL_LIST_DATABASES = """
SELECT name
FROM sys.databases
WHERE database_id > 4          -- excludes master, tempdb, model, msdb
  AND state_desc = 'ONLINE'
  AND is_read_only = 0
"""


def resolve_target_databases(cfg: SqlServerConfig) -> list[str]:
    """Returns sql_server.databases_to_monitor if explicitly set, otherwise
    auto-discovers every online, writable user database on the instance -
    "monitor the whole instance" out of the box. Centralized here so every
    per-database DMV/catalog-view check (pain points, trend/debt checks)
    resolves the identical list the identical way - this used to be
    duplicated inline in engine/collectors/pain_points_immediate.py, and a
    second per-database check (trend_engine.py's unused-index check) skipped
    this resolution entirely and queried sys.dm_db_index_usage_stats against
    whatever database the connection's LOGIN defaults to (config.yaml's
    sql_server.database, typically 'master') instead of the real target
    databases."""
    if cfg.databases_to_monitor:
        return cfg.databases_to_monitor
    discovered = query_safe(cfg, _SQL_LIST_DATABASES, context="list_databases")
    return [row["name"] for row in discovered] or [cfg.database]
