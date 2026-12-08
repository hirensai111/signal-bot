#!/usr/bin/env bash
# Retire the +1.5R paper bot and restart the bot-tp slot as a fresh $5,000 paper account
# running trend_portfolio_tp15_pause_h.toml (the third bot's strategy at 1% base risk with
# "idea H" risk sizing).  Use it once, instead of deploy/update.sh, for the release that
# makes that change:
#
#   cd /opt/signal-bot && sudo bash deploy/reset-paper-tp.sh <git sha> --delete-old-history
#
# It checks out <git sha>, builds and runs preflight first, then stops bot-tp, saves its
# database and paper checkpoint to backups/paper-reset-tp-<stamp>/, empties both, and
# starts every bot in COMPOSE_PROFILES on the new image.  Afterwards the +1.5R bot's
# history exists only in that snapshot (deploy/restore.sh can load it back if needed).
# The main, third and Binance demo bots keep their data; they restart on the new image
# exactly as deploy/update.sh would restart them.
set -euo pipefail
commit=${1:?usage: deploy/reset-paper-tp.sh <git sha> --delete-old-history}
if [ "${2:-}" != "--delete-old-history" ]; then
  echo "This empties the bot-tp database and paper account (after saving a snapshot)." >&2
  echo "Re-run with --delete-old-history as the second argument to go ahead." >&2
  exit 1
fi
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
exec 9>backups/.paper-fork.lock
flock -n 9 || { echo "Another paper fork or reset is running" >&2; exit 1; }

git fetch --quiet origin
git -c advice.detachedHead=false checkout --quiet "$commit"
export SIGNAL_BOT_COMMIT
SIGNAL_BOT_COMMIT=$(git rev-parse HEAD)

if ! docker compose config --services | grep -qx bot-tp; then
  echo "bot-tp is not enabled: add tp to COMPOSE_PROFILES in .env first. Nothing changed." >&2
  exit 1
fi
if ! docker compose config | grep -q "trend_portfolio_tp15_pause_h.toml"; then
  echo "This checkout does not run the new strategy in bot-tp. Nothing changed." >&2
  exit 1
fi

docker compose build bot
docker compose run --rm --no-deps -T bot python -m signal_bot.ops.preflight --skip-db

snapshot=$(mktemp -d "backups/paper-reset-tp-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
# From here on, a failure leaves bot-tp stopped with its snapshot saved: nothing restarts
# the old strategy on the new code.
docker compose stop bot-tp
docker compose run --rm --no-deps -T --entrypoint sh bot-tp \
  -c 'if [ -e "$PAPER_STATE_PATH" ]; then cat "$PAPER_STATE_PATH"; fi' > "$snapshot/paper_state_tp.json"
exists=$(docker compose exec -T postgres psql -XAt -U signalbot -d signal_bot \
  -c "SELECT count(*) FROM pg_database WHERE datname = 'signal_bot_tp'")
counts="no database"
if [ "$exists" = 1 ]; then
  docker compose exec -T postgres pg_dump -Fc -U signalbot -d signal_bot_tp > "$snapshot/signal_bot_tp.dump"
  test -s "$snapshot/signal_bot_tp.dump"
  counts=$(docker compose exec -T postgres psql -XAt -U signalbot -d signal_bot_tp -c \
    "SELECT CASE WHEN to_regclass('public.orders') IS NULL THEN 'empty' ELSE
       (SELECT count(*) FROM orders) || ' orders, ' || (SELECT count(*) FROM trade_results) || ' closed trades' END")
fi
printf '{"reset_at": "%s", "commit": "%s", "old_bot": "bot-tp +1.5R (trend_portfolio_tp15.toml)", "saved": "%s"}\n' \
  "$(date -u +%FT%TZ)" "$SIGNAL_BOT_COMMIT" "$counts" | tee "$snapshot/reset.json"

# Empty the slot: drop the database (db-roles recreates it with the Grafana grants) and
# remove the paper checkpoint so the bot opens a new $5,000 account (PAPER_INITIAL_EQUITY).
docker compose exec -T postgres psql -XAt -v ON_ERROR_STOP=1 -U signalbot -d signal_bot \
  -c "DROP DATABASE IF EXISTS signal_bot_tp WITH (FORCE)"
docker compose run --rm --no-deps -T --entrypoint sh bot-tp -c 'rm -f "$PAPER_STATE_PATH"'
docker compose run --rm --no-deps -T db-roles
tables=$(docker compose exec -T postgres psql -XAt -v ON_ERROR_STOP=1 -U signalbot -d signal_bot_tp \
  -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
[ "$tables" = 0 ] || { echo "signal_bot_tp is not empty after the reset" >&2; exit 1; }
docker compose run --rm --no-deps -T --entrypoint sh bot-tp -c 'test ! -e "$PAPER_STATE_PATH"'

docker compose up -d
# new labels for the slot in Grafana and in Telegram alerts
docker compose up -d --no-deps --force-recreate prometheus alertmanager alloy grafana
echo "$(date -u +%FT%TZ) deployed $SIGNAL_BOT_COMMIT with paper reset tp $snapshot" >> deploy-history.log
echo "bot-tp restarted as a fresh \$5,000 account on trend_portfolio_tp15_pause_h.toml."
echo "The +1.5R bot's history ($counts) is saved in $snapshot"
