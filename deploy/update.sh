#!/usr/bin/env bash
# Deploy another exact commit to a server set up by bootstrap-ubuntu.sh.
#   cd /opt/signal-bot && sudo deploy/update.sh <git sha>
# Data volumes, .env and backups are kept.  The bot restarts; startup reconciliation
# and the trailing-stop re-derivation restore its state.  With COMPOSE_PROFILES=tp,tp2 in
# .env the second and third paper bots are updated and restarted too, and with "live" in
# COMPOSE_PROFILES so is the live Delta bot (its open positions keep their exchange stops).
set -euo pipefail
commit=${1:?usage: deploy/update.sh <git sha>}
cd "$(dirname "$0")/.."
git fetch --quiet origin
git -c advice.detachedHead=false checkout --quiet "$commit"
export SIGNAL_BOT_COMMIT
SIGNAL_BOT_COMMIT=$(git rev-parse HEAD)
docker compose build bot
# Plain compose commands run without SIGNAL_BOT_COMMIT and so use signal-bot:local.  Point
# that tag at the image just built, or a later "docker compose up -d <bot>" or "run" would
# quietly start an old build (it did, for the live bot, on 20 Dec 2026).
docker tag "signal-bot:$SIGNAL_BOT_COMMIT" signal-bot:local
docker compose run --rm --no-deps bot python -m signal_bot.ops.preflight --skip-db
docker compose up -d
# Read both lists first: piping docker straight into "grep -q" lets grep close the pipe on
# its first match, docker then exits non-zero, and under pipefail a bot that WAS updated
# got the warning below (bot-live, 20 Dec 2026).
existing=$(docker compose ps --all --services 2>/dev/null || true)
enabled=$(docker compose config --services)
for pair in tp:bot-tp tp2:bot-tp2 bn:bot-bn live:bot-live; do
  profile=${pair%%:*}; service=${pair#*:}
  if grep -qx "$service" <<<"$existing" && ! grep -qx "$service" <<<"$enabled"; then
    echo "WARNING: the bot $service exists but its profile '$profile' is not in" >&2
    echo "         COMPOSE_PROFILES in .env, so it was NOT updated. Add it and re-run." >&2
  fi
done
echo "$(date -u +%FT%TZ) deployed $SIGNAL_BOT_COMMIT" >> deploy-history.log
echo "deployed $SIGNAL_BOT_COMMIT"
