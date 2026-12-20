#!/bin/sh
# Idempotent: a read-only role for Grafana's trade-performance panels, and the database
# of the optional second and third paper bots (signal_bot_tp and signal_bot_tp2,
# compose profiles "tp" and "tp2"), the Binance demo bot (signal_bot_bn) and the live
# Delta bot (signal_bot_live, profile "live").
# Runs on every `docker compose up` (one-shot service), so existing databases get it too.
set -eu
until pg_isready -q; do sleep 1; done
psql -v ON_ERROR_STOP=1 -v pw="$GRAFANA_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE grafana_ro LOGIN PASSWORD %L', :'pw')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'grafana_ro') \gexec
ALTER ROLE grafana_ro WITH LOGIN PASSWORD :'pw';
ALTER ROLE grafana_ro SET default_transaction_read_only = on;
ALTER ROLE grafana_ro SET statement_timeout = '15s';
GRANT CONNECT ON DATABASE signal_bot TO grafana_ro;
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_ro;
-- tables the bot creates later (it owns them as signalbot)
ALTER DEFAULT PRIVILEGES FOR ROLE signalbot IN SCHEMA public GRANT SELECT ON TABLES TO grafana_ro;
SQL
for db in signal_bot_tp signal_bot_tp2 signal_bot_bn signal_bot_live; do
  psql -v ON_ERROR_STOP=1 -v db="$db" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER signalbot', :'db')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO grafana_ro', :'db') \gexec
\connect :db
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE signalbot IN SCHEMA public GRANT SELECT ON TABLES TO grafana_ro;
SQL
done
echo "grafana_ro role ready (read-only); databases signal_bot_tp, signal_bot_tp2, signal_bot_bn and signal_bot_live ready"
