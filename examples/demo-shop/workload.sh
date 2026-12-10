#!/bin/bash
# Quick-start helper (runs in a SQL Server tools container): waits for SQL Server, creates the
# monitoring login and the DemoShop database once, then replays workload.sql every 20 seconds.
set -u
SQLCMD=/opt/mssql-tools18/bin/sqlcmd
SA_PASSWORD="$(cat /secrets/mssql_sa)"
MONITOR_PASSWORD="$(cat /secrets/monitor)"
run() { "$SQLCMD" -S mssql -U sa -P "$SA_PASSWORD" -C -b "$@"; }

until run -Q "SELECT 1" >/dev/null 2>&1; do echo "waiting for SQL Server..."; sleep 5; done

if [ "$(run -h -1 -W -Q "SET NOCOUNT ON; SELECT CASE WHEN OBJECT_ID('DemoShop.dbo.Orders') IS NULL THEN 0 ELSE 1 END")" != "1" ]; then
  echo "creating DemoShop (about a minute)..."
  run -v MONITOR_PASSWORD="$MONITOR_PASSWORD" -i /demo/setup.sql || exit 1
else
  # Secrets volume may have been recreated: keep the login password in step.
  run -Q "ALTER LOGIN [polyvigil_monitor] WITH PASSWORD = '$MONITOR_PASSWORD'" || exit 1
fi

echo "replaying the demo workload every 20 seconds"
while true; do
  run -i /demo/workload.sql >/dev/null 2>&1 || echo "workload round failed (will retry)"
  sleep 20
done
