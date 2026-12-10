#!/bin/sh
# Quick-start "fleet" profile: registers the demo databases as monitored nodes through the same
# API the console uses (POST /api/nodes). Skips nodes that already exist.
set -u
API=http://api:8000/api
PW="$(cat /secrets/fleet)"
until wget -qO- "$API/health" >/dev/null 2>&1; do echo "waiting for the API..."; sleep 3; done

add() {
  # $1 name, $2 kind, $3 host, $4 port, $5 user, $6 password, $7 tags
  body=$(printf '{"name":"%s","kind":"%s","host":"%s","port":%s,"username":%s,"password":%s,"options":{},"enabled":true,"interval_seconds":30,"tags":[%s]}' \
    "$1" "$2" "$3" "$4" "$5" "$6" "$7")
  code=$(wget -q -S -O /dev/null --header="Content-Type: application/json" --post-data="$body" "$API/nodes" 2>&1 | grep -o 'HTTP/[0-9.]* [0-9]*' | tail -1 | cut -d' ' -f2)
  case "$code" in 201) echo "$1: added" ;; 409) echo "$1: already there" ;; *) echo "$1: failed ($code)" ;; esac
}

add "orders-mongo"     mongodb    mongo      27017 '"monitor"' "\"$PW\"" '"demo","orders"'
add "session-cache"    redis      redis      6379  null        "\"$PW\"" '"demo","web"'
add "semantic-search"  qdrant     qdrant     6333  null        null      '"demo","ai"'
add "customer-graph"   neo4j      neo4j      7687  '"neo4j"'   "\"$PW\"" '"demo","crm"'
add "clickstream"      clickhouse clickhouse 8123  '"monitor"' "\"$PW\"" '"demo","analytics"'
add "metrics-store"    influxdb   influxdb   8181  null        null      '"demo","telemetry"'
add "log-search"       elasticsearch elasticsearch 9200 null  null      '"demo","logs"'
add "fraud-graph"      memgraph   memgraph   7687  null        null      '"demo","risk"'
add "shop-mysql"       mysql      mysql      3306  '"root"'    "\"$PW\"" '"demo","shop"'
add "orders-postgres"  postgres   orders-pg  5432  '"postgres"' "\"$PW\"" '"demo","orders"'
echo "fleet seeded"
