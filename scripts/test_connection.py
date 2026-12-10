# Standalone SQL Server connectivity check, no Docker needed:
#   .\.venv\Scripts\python scripts\test_connection.py
#
# Uses the same settings as the engine: host, port, driver, auth mode and login name from
# sql_server in config/config.yaml (plus config.prod.yaml when APP_ENV=prod); the password
# from the POLYVIGIL_SQL_PASSWORD environment variable (.env), via sql_server.password_env.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyodbc  # noqa: E402

from engine.connectors.mssql import build_connection_string  # noqa: E402
from shared.config import load_config  # noqa: E402

cfg = load_config().sql_server
login = "Windows integrated" if cfg.auth == "windows" else cfg.username
print(f"Connecting to {cfg.host},{cfg.port} as {login} ({cfg.driver})...")

try:
    conn = pyodbc.connect(build_connection_string(cfg), autocommit=True)
    print("Connection successful!")
    cursor = conn.cursor()
    cursor.execute("SELECT @@VERSION AS version, DB_NAME() AS db, SUSER_SNAME() AS login_name")
    row = cursor.fetchone()
    print("Server version:", row.version)
    print("Current DB:", row.db)
    print("Login:", row.login_name)
    conn.close()
except pyodbc.Error as e:
    sys.exit(f"Connection failed: {e}")
