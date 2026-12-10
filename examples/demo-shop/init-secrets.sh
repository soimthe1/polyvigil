#!/bin/sh
# Writes one random secret per file into /secrets on the first start; later starts keep them.
set -eu
umask 077
for name in postgres mssql_sa monitor auth influx secret_key fleet; do
  if [ ! -s "/secrets/$name" ]; then
    # 24 random bytes, base64 without characters that need quoting; the prefix satisfies
    # SQL Server's password policy (upper, lower, digit, symbol).
    printf 'Db0!%s' "$(head -c 24 /dev/urandom | base64 | tr -d '/+=\n')" > "/secrets/$name"
    echo "generated secret: $name"
  fi
done
# The application containers run as non-root users: let them read the files.
chmod 644 /secrets/*
