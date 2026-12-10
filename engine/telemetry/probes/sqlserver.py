"""SQL Server quick check for the console's Test button (the deep analysis runs in engine/collectors)."""
from __future__ import annotations

from shared.config import SqlServerConfig

from engine.connectors import mssql

_SQL = """
SELECT CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(64)) AS version,
       CAST(SERVERPROPERTY('Edition') AS nvarchar(128)) AS edition,
       CAST(SERVERPROPERTY('IsHadrEnabled') AS int) AS hadr,
       @@SERVERNAME AS server,
       (SELECT COUNT(*) FROM sys.databases WHERE state_desc = 'ONLINE') AS online_dbs,
       (SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE is_user_process = 1) AS sessions,
       HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE') AS view_server_state
"""


def config_from(conn: dict, name: str = "sqlserver") -> SqlServerConfig:
    opts = conn.get("options") or {}
    cfg = SqlServerConfig(
        name=name, host=conn["host"], port=int(conn.get("port") or 1433),
        database=opts.get("database") or "master",
        databases_to_monitor=list(opts.get("databases_to_monitor") or []),
        type=opts.get("type") or "standalone", auth="sql", username=conn.get("username"),
        driver=opts.get("driver") or "ODBC Driver 17 for SQL Server",
        encrypt=bool(opts.get("encrypt", False)), trust_server_certificate=bool(opts.get("trust_server_certificate", True)),
    )
    cfg._password_override = conn.get("password") or ""
    return cfg


def collect(conn: dict) -> dict:
    row = mssql.query(config_from(conn), _SQL)[0]
    issues = []
    if not row["view_server_state"]:
        from engine.telemetry.probes import issue

        issues.append(issue("missing_view_server_state", "warning", "Login lacks VIEW SERVER STATE",
                            "تسجيل الدخول يفتقد صلاحية VIEW SERVER STATE",
                            "Most monitoring queries will return nothing.", "معظم استعلامات المراقبة لن تعيد شيئًا.",
                            "Run the grant script in FIRST_DEPLOYMENT.md.", "نفّذ سكربت الصلاحيات في FIRST_DEPLOYMENT.md."))
    return {"version": row["version"], "issues": issues,
            "metrics": {"databases": row["online_dbs"], "sessions": row["sessions"]},
            "info": {"edition": row["edition"], "server": row["server"], "always_on": bool(row["hadr"])}}
