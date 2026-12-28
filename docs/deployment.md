# Paper deployment on an always-on server

One Ubuntu server runs the bot in **paper mode only**, with its database, metrics,
logs, alerts and dashboards. You reach it over Tailscale from your laptop or phone;
nothing is exposed to the internet. No Delta API credentials are needed.

```
 laptop / phone ──Tailscale──► Grafana (dashboards, logs)      ◄── Prometheus ◄── bot /metrics, node-exporter
                             └► control room (status, halt)       Loki ◄── Alloy ◄── container logs
 Telegram ◄── Alertmanager ◄── Prometheus alert rules             PostgreSQL ── daily backup ──► ./backups
```

## What runs (`docker-compose.yml`)

| Service | Purpose | Port (localhost only) | Persistent volume |
|---|---|---|---|
| `bot` | Signal Bot 2.x, `EXEC_MODE=paper`, `PAPER_ONLY=true` (it refuses to start in live mode) | 8080 control room, `/metrics` | `botdata` (paper broker state) |
| `postgres` | Trades, orders, event journal, risk state | none | `pgdata` |
| `db-roles` | One-shot: read-only `grafana_ro` role for trade panels | none | |
| `prometheus` | Metrics, alert rules; 400 days of history, at most 10 GB | 9090 | `prometheus-data` |
| `alertmanager` | Routes alerts to Telegram and the optional dead man's switch | 9093 | `alertmanager-data` |
| `loki` + `alloy` | Searchable logs, 90 days. Alloy reads container output (Promtail is no longer maintained) | 3100 | `loki-data`, `alloy-data` |
| `grafana` | Dashboards; home is *Signal Bot: overview* | 3000 | `grafana-data` |
| `node-exporter` | Server disk, memory, CPU, plus the backup timestamp | none | |
| `backup` | Daily `pg_dump` and paper state into `./backups`, kept 14 days | none | `./backups` on the host |

## Server

| Resource | Starting specification |
|---|---|
| CPU | 4 vCPUs |
| RAM | 8 GB |
| Storage | 80 GB SSD |
| OS | Ubuntu 22.04 or 24.04 |

These are conservative starting points, not measurements. In the sandbox run the bot
used about 200 MB of memory. The soak report prints peak memory, disk growth per day
and days until the disk is full, so you can resize after the first week.

**Region.** The strategy reads Binance USD-M public market data, and Binance refuses
some hosting locations with HTTP 451. Choose a provider region where Binance's terms
allow access. Do not route around a restriction. The preflight checks this from the
server itself before the stack starts.

## Deploy

1. **Choose an exact, CI-green commit** on `main`, e.g. `git rev-parse origin/main`.
2. On the new server:

   ```bash
   curl -fsSLO https://raw.githubusercontent.com/hirensai111/signal-bot/main/deploy/bootstrap-ubuntu.sh
   ```

   ```bash
   sudo bash bootstrap-ubuntu.sh --commit <sha>
   ```

   The script:
   - installs Docker, Tailscale and chrony (NTP);
   - closes inbound ports except SSH and the tailnet;
   - clones the repository at that commit into `/opt/signal-bot`;
   - generates the secrets in `.env` (mode 600);
   - **runs the preflight from the server**;
   - starts the stack;
   - publishes Grafana (`https://<server>.<tailnet>.ts.net/`) and the control room (`:8443`) on your tailnet with `tailscale serve`.

   It stops if the preflight fails.
3. **Telegram.**
   - Create a bot with @BotFather and get your chat id.
   - Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `/opt/signal-bot/.env`.
   - Then:

   ```bash
   cd /opt/signal-bot && docker compose up -d
   ```

   ```bash
   docker compose run --rm --no-deps bot python -m signal_bot.ops.preflight --skip-db --telegram-test
   ```

4. **Dead man's switch (recommended).** Alertmanager cannot tell you that the whole server is down. Create a check at a heartbeat service such as healthchecks.io (5-minute period), put its ping URL in `DEADMANS_SWITCH_URL`, and run `docker compose up -d alertmanager`. The always-firing `Watchdog` alert pings it; the service alerts you when the pings stop.
5. **Check the routing.** In the control room you should see:
   - Mode **Paper**, venue `paper`;
   - strategy `trend_portfolio 0.1.0`;
   - every symbol **Ready** after warm-up;
   - the Delta universe you expect (`DELTA_MODE=production` lists all 11 coins, read-only public data).

   In Grafana, *Last 4h candle* should count up from 0 and reset at each 4h close (00, 04, 08, 12, 16, 20 UTC).

Preflight output on a good server:

```
PASS  exec mode           EXEC_MODE=paper
PASS  paper-only lock     PAPER_ONLY=true
PASS  binance rest        4h klines ok (last close ...)
PASS  binance websocket   4h kline stream delivering
PASS  clock skew          0.02s vs fapi.binance.com
PASS  delta products      11/11 tradable on Delta production
...
READY: 0 failed, 0 warnings
```

### Updating

```bash
cd /opt/signal-bot && sudo deploy/update.sh <new sha>
```

It builds the image, runs the preflight, restarts the bot and appends to
`deploy-history.log`. Data, `.env` and backups are kept. On restart, reconciliation
and the trailing-stop re-derivation restore open positions' stops.

## Second paper bot (third bot's strategy at 1%, idea-H risk sizing)

Until December 2026 this slot ran the +1.5R exit variant (`trend_portfolio_tp15.toml`).
It now runs the third bot's strategy on a fresh $5,000 paper account at 1% base risk,
with every account rule doubled and "idea H" risk sizing:

| | Third bot (`bot-tp2`) | Second bot (`bot-tp`) |
|---|---|---|
| Strategy | `trend_portfolio_tp15_pause.toml` | `trend_portfolio_tp15_pause_h.toml`: the **same entries, exit and 48h loss pause** |
| Risk per trade | flat 0.5% | **0.5%–1.5% by breakout strength** (1% base; 0.5× at or under 0.32 ATR beyond the channel, 1.5× at ≥ 1.12 ATR; weak breakouts were skipped 8–20 Dec 2026, taken again since) |
| Entries per 4h bar | 3 | 4, strongest first |
| Open risk | 3%; a trade that does not fit is refused | 6%; a bar that asks for more than the room left is **shrunk pro rata** |
| Other limits | 5% correlated, halve at 10% down, halt at 20% | 10% correlated, halve at 20% down, halt at 40% |
| Paper account | $10,000 | its own $5,000 (`PAPER_INITIAL_EQUITY`) |
| Database / state | `signal_bot_tp2`, volume `botdata-tp2` | `signal_bot_tp` (created by `db-roles`), volume `botdata-tp` |
| Control room | `127.0.0.1:8082` | `127.0.0.1:8081` |
| Telegram | tagged `[TP 1.5R + pause]`, send-only | tagged `[Pause + H 1%]`, send-only |

The sizing rules are `soft_sizing` and `share_open_risk` in `[portfolio]`
(`signal_bot/risk/portfolio.py`, rules 10 and 11); every other bot leaves them off and is
unchanged. Rule 12, `min_breakout_strength`, is off for every bot since 20 Dec 2026 (when
on, a weak breakout is refused as `weak_breakout` and takes no slot or share of the
open-risk room). The bot sets `RISK_PCT_PER_TRADE=1.5` in compose because with soft sizing
that cap bounds the largest trade (1% × 1.5); the shared `.env` value would otherwise
shrink the whole bot. The strength cut-offs were picked on 2021–2026 data that includes
the holdout year, so only this forward test can judge it.

**Switching the slot from the +1.5R bot (once, December 2026).** Run the reset instead of
`deploy/update.sh` for that release, with `tp` in `COMPOSE_PROFILES`:

```bash
cd /opt/signal-bot && sudo bash deploy/reset-paper-tp.sh <git sha> --delete-old-history
```

It builds and runs preflight first, then stops `bot-tp`, saves its database and paper
checkpoint to `backups/paper-reset-tp-<stamp>/` (`signal_bot_tp.dump`,
`paper_state_tp.json`, `reset.json`), drops and recreates `signal_bot_tp`, deletes the
checkpoint, and starts every bot on the new image. The other bots keep their data. If it
fails after stopping `bot-tp`, that bot stays stopped and the snapshot is kept.

The +1.5R bot's original setup, for reference: the main bot's entries with a 2 ATR fixed
stop and a +1.5R target (docs/research.md, *Exit variants*).

**Turn it on** (once, on the server):

```bash
cd /opt/signal-bot && echo 'COMPOSE_PROFILES=tp' | sudo tee -a .env
sudo docker compose up -d
sudo tailscale serve --bg --https=8444 http://127.0.0.1:8081
```

With `COMPOSE_PROFILES=tp` in `.env`, every `docker compose` command, including
`deploy/update.sh`, includes the second bot, so both always run the same code. (The
update script warns if a second bot exists without that setting.) It adds about 250 MB
of memory.

**Watching both:**

- Control rooms: `https://<server>.<tailnet>.ts.net:8443` (main) and `:8444` (second).
- Grafana: the **Bot** selector at the top switches every metric and log panel; set
  **Trade database** to the matching database for the trade-performance panels.
- Alerts are per bot. Telegram alerts about the second bot start with `[Pause + H 1% bot]`.
  Prometheus finds the second bot by its container name, so while it is stopped it has
  no target and raises no "bot down" alert. Docker restarts it if it crashes.
- Backups include `signal_bot_tp-<stamp>.dump` and `paper_state_tp-<stamp>.json`;
  `deploy/restore.sh` restores either bot from its own dump.
- Soak report for the second bot:
  `sudo docker compose exec bot-tp python -m signal_bot.ops.soak --prometheus http://prometheus:9090 --instance bot-tp:8080`

**First launch with the main bot's existing positions (historical, +1.5R bot only).**
`signal_bot.ops.fork_tp` refuses any config other than `trend_portfolio_tp15.toml`, so
this no longer applies to the slot. It was used instead of the fresh-account startup
above when comparing exits on matched entries. On the
server, check out the approved release and run the fork with `tp` still disabled
in `.env`:

```bash
cd /opt/signal-bot
sudo bash deploy/fork-paper-tp.sh
```

The command builds and runs preflight before stopping the main bot to capture
its database and paper checkpoint together. It imports the snapshot into the
empty TP database and volume. The copy retains the entry fills, sizes, ledger,
and time exits. The TP copy uses each original fixed stop and the +1.5R target
derived from its original signal, then both bots start on the same image.

Before either bot starts, the fork checks completed one-minute Delta trade
candles after each original entry. If the first bracket touch is in that
history, the TP copy records a simulated fill, trade result and ledger entries
through the ordinary paper execution path. Funding after that simulated exit
is removed from the TP copy. The replay uses candle extrema as price evidence,
the end of the touch minute as the exit time, and the stop first if both levels
were touched in the same minute. An ambiguous touch in the entry minute aborts
the fork. The TP bot uses live books after startup.

`backups/paper-fork-*/fork.json` records the handoff time, inherited levels and
any historical fills. Use it to distinguish replayed outcomes from subsequent
forward paper results. The command requires a fresh TP database and state volume.
If it stops after importing data, retain the snapshot and investigate before
launching the second bot. After a successful fork, add `tp` to
`COMPOSE_PROFILES` in `.env` for future updates and expose port 8444 with the
Tailscale command above.

**Turn it off:** remove `COMPOSE_PROFILES=tp` from `.env` and run
`sudo docker compose --profile tp stop bot-tp`. Its database and volume are kept.

## Third paper bot (+1.5R, 5% correlated risk, loss pause)

An optional third bot runs the second bot's strategy with two account rules changed, so
the forward test shows whether those rules help:

| | Second bot (`bot-tp`) | Third bot (`bot-tp2`) |
|---|---|---|
| Strategy | `trend_portfolio_tp15.toml` | `trend_portfolio_tp15_pause.toml`: the **same entries and exits** (+1.5R target, fixed 2 ATR stop) |
| Correlated risk limit | 2% | **5%** |
| Losing streak | no pause | **no new entries for 48 hours after 5 losing trades in a row** (counted from this bot's own closed trades; open positions are still managed) |
| Other portfolio rules | 0.5% risk per trade, 6 positions, 3% open risk, drawdown brakes | identical |
| Database / state | `signal_bot_tp`, volume `botdata-tp` | `signal_bot_tp2` (created by `db-roles`), volume `botdata-tp2` |
| Control room | `127.0.0.1:8081` | `127.0.0.1:8082` |
| Telegram | tagged `[TP 1.5R]`, send-only | tagged `[TP 1.5R + pause]`, send-only |

Why these rules: see docs/research.md, *Cooling-off pause*. Like the second bot's exit,
they were chosen after the holdout year had been seen.

**First launch as a copy of the second bot.** The third bot starts with exactly the
second bot's trades, open positions and balance, so the two are compared from the same
point. The exits are identical, so nothing is replayed: the database and paper
checkpoint are copied as they are. On the server, with the approved release checked out,
`bot-tp` running and `tp2` not yet in `COMPOSE_PROFILES`:

```bash
cd /opt/signal-bot && sudo bash deploy/fork-paper-tp2.sh
```

The command builds the image and runs preflight, checks that `signal_bot_tp2` and the
`botdata-tp2` volume are empty, stops `bot-tp` for a few seconds, copies its database
(`pg_dump` / `pg_restore`) and `paper_state.json`, and starts every service. The
snapshot and a `fork.json` with the copied counts are kept in
`backups/paper-fork-tp2-*`. If anything fails, `bot-tp` is started again and nothing
is overwritten. Then:

```bash
cd /opt/signal-bot && sudo sed -i 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=tp,tp2/' .env
sudo tailscale serve --bg --https=8445 http://127.0.0.1:8082
```

**Watching it:** control room on `:8445`. Its *Portfolio* panel shows the losing
streak and, while paused, "Paused after N losses until …". In Grafana pick
**TP 1.5R + pause** in the Bot selector and **Signal Bot DB (TP 1.5R + pause)** as the
trade database. Alerts start with `[TP 1.5R + pause bot]`. Backups add
`signal_bot_tp2-<stamp>.dump` and `paper_state_tp2-<stamp>.json`. Soak report:
`sudo docker compose exec bot-tp2 python -m signal_bot.ops.soak --prometheus http://prometheus:9090 --instance bot-tp2:8080`

**Turn it off:** set `COMPOSE_PROFILES=tp` in `.env` and run
`sudo docker compose --profile tp2 stop bot-tp2`. Its database and volume are kept.

## Binance demo bot (main strategy at 1% risk on Binance futures demo trading)

An optional fourth bot runs the **main strategy at 1% risk** (`trend_portfolio_1pct.toml`:
every account rule doubled, as backtested in docs/research.md) with real orders on
**Binance USD-M futures demo trading** (`demo-fapi.binance.com`, practice funds). It is the first test of
the order path on a real exchange: fills, slippage, the stop orders, moving the stop, and
the account stream. Signals still come from production Binance market data, exactly as for
the paper bots.

| | Main paper bot (`bot`) | Binance demo bot (`bot-bn`) |
|---|---|---|
| Orders | simulated on Delta's live books | real orders on Binance futures **demo** |
| Strategy | `trend_portfolio.toml`, 0.5% risk | `trend_portfolio_1pct.toml`: same entries and exit, 1% risk, 6% / 4% risk caps, risk halved at 20% down, halt at 40% |
| Account | $10,000 paper | the demo account's USDT (single-asset mode; about $5,000) |
| Database / state | `signal_bot`, `botdata` | `signal_bot_bn`, `botdata-bn` |
| Control room | `127.0.0.1:8080` | `127.0.0.1:8083` |
| Telegram | answers `/status` | tagged `[Binance demo 1%]`, send-only |

`BINANCE_TRADE_MODE=demo` is pinned in `docker-compose.yml`, not read from `.env`, and
production would still need `LIVE_TRADING_ACKNOWLEDGED=true`.

How orders map onto Binance (`execution/binance_adapter.py`): one-way position mode and
isolated margin; the entry is an IOC limit order; as soon as it fills, a `STOP_MARKET`
(and for +1.5R strategies a `TAKE_PROFIT_MARKET`) conditional order with `closePosition`
is placed; moving the trailing stop places the new stop **before** cancelling the old one;
leftover conditional orders are cancelled when a position goes flat and before the next
entry on that coin.

**1. Keys.** On `demo.binance.com` open *API management*, create a key with futures
trading enabled (no withdrawals), and add it to `.env` on the server:

```bash
cd /opt/signal-bot && sudo nano .env
# BINANCE_FUTURES_API_KEY=...
# BINANCE_FUTURES_API_SECRET=...
```

**2. Read-only check** (no orders): connectivity, the 11 coins' trading rules, the demo
balance, demo prices against production, and which user-stream path connects.

```bash
cd /opt/signal-bot && sudo docker compose run --rm --no-deps bot python -m signal_bot.binance.client --check
```

It needs `"auth": "ok"`, all 11 coins under `tradable`, `basis_pct` within about 0.1%
(the engine refuses entries when the venue is more than 0.15% from the signal price), and
a `user_stream` entry with `"connected": true`. If only the `/ws/` path connects, add
`BINANCE_USER_WS_PATH=/ws/` to `.env`.

**3. Order check** (places one tiny DEMO trade, then closes it):

```bash
cd /opt/signal-bot && sudo docker compose run --rm --no-deps bot python -m signal_bot.binance.order_check --yes-place-demo-orders
```

It must end with `"result": "PASS"`: the entry filled, a stop was attached, the stop moved
(new before old), the position closed and nothing was left resting.

**4. Start it:**

```bash
cd /opt/signal-bot && sudo sed -i 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=tp,tp2,bn/' .env
sudo docker compose up -d
sudo tailscale serve --bg --https=8446 http://127.0.0.1:8083
```

Watch it on `:8446`, in Grafana (Bot selector) and in Telegram (`[Binance demo 1%]`).
Backups add `signal_bot_bn-<stamp>.dump`.

**Turn it off:** remove `bn` from `COMPOSE_PROFILES` and run
`sudo docker compose --profile bn stop bot-bn`. Open demo positions are not closed by
stopping the bot; close them on `demo.binance.com` if you stop for good.

## Live bot on Delta Exchange India (Old H, real money)

An optional fifth bot, `bot-live`, trades **real money on Delta Exchange India production**.
It runs "Old H": `trend_portfolio_tp15_pause_h.toml`, the third bot's +1.5R strategy at 1%
base risk, sized 0.5% to 1.5% by breakout strength, weak breakouts taken at the floor,
every account rule doubled (docs/research.md, *Risk sizing by breakout strength*). Signals
come from production Binance market data, as for every bot.

| | Paper bots | Live Delta bot (`bot-live`) |
|---|---|---|
| Orders | simulated | real orders on Delta India production |
| Account | a paper balance | the real Delta wallet; trades are sized from its balance (Delta keeps rupees at a fixed Rs 85 per USD, so Rs 1,20,000 is about $1,412 and 1% is about $14) |
| Starts trading | at once | at `ENTRIES_NOT_BEFORE`: default `2026-12-31T18:30:00+00:00`, which is 1 Jan 2027 00:00 IST. Before that it runs, signs in and reconciles, and the control room shows **WAITING TO START** |
| Database / state | `signal_bot*`, `botdata*` | `signal_bot_live`, `botdata-live` |
| Control room | 8080 to 8083 | `127.0.0.1:8084` |
| Telegram | tagged per bot | tagged `[LIVE Delta Old H]`, send-only |

It is off unless the `live` profile is enabled, and it refuses to start until its own key
and the owner's go-ahead are in `.env` (`DELTA_LIVE_API_KEY`, `DELTA_LIVE_API_SECRET`,
`DELTA_LIVE_ACKNOWLEDGED=true`). The key has its own variable names so no other bot can
pick it up; the paper bots keep `PAPER_ONLY=true`.

How orders map onto Delta (`delta/client.py`, `execution/delta_adapter.py`): the entry is
a `limit_order` with `time_in_force: ioc`, at most 10 bps past the best price, carrying a
bracket. Once it fills Delta creates two reduce-only orders: a market `stop_loss_order` at
the stop and a limit `take_profit_order` at the target, both triggered on the last traded
price. When either closes the position Delta cancels the other.

**Verified on Delta's testnet on 20 Dec 2026**, through the bot's own order code
(`scripts/delta_adapter_path_check.py`, one BTCUSD contract):

| Check | Result |
|---|---|
| Entry accepted and filled (IOC limit) | pass, after a fix: Delta rejected the bot's `limit_ioc` order type until it was sent as `limit_order` + `ioc` |
| Stop and take-profit resting at the requested prices | pass (stop: market; target: limit at the target price) |
| The bot sees both on the position | pass |
| Take-profit triggered, classified as a take-profit, stop cancelled by Delta | pass |
| Stop-loss triggered, classified as a stop-loss, target cancelled by Delta | pass |
| Account flat, no orders left | pass, every run |
| The whole bot in live mode: sign-in, private stream, reconciliation, waiting for the start | pass (0 discrepancies) |

Not covered by those tests: nothing has traded on **production** yet; the testnet lists
only 6 of the 11 coins (BTC, ETH, SOL, XRP, DOGE, ADA), so the other five run the same code
unseen; the take-profit filled as a taker (0.05% plus GST, where the backtest assumes the
0.02% maker fee); an entry that does not fill at once is dropped, not retried; and Delta
drops both bracket orders if one trigger is already crossed when the entry fills (the
engine then attaches a stop itself or closes the position and halts).

### Going live

**1. Fund the account** by bank transfer in the Delta India app, and leave it otherwise
empty: no manual positions or orders. The bot blocks entries next to positions it does not
own. Deposit everything **before** the start; adding or withdrawing money while it trades
is read as profit or loss by the drawdown brakes (fix-later list, item 1).

**2. Create a production API key** at india.delta.exchange (Account > API keys) with
**Trading** permission and the server's public IP whitelisted. Find the IP on the server:

```bash
curl -s https://api.ipify.org; echo
```

**3. Add the key and the go-ahead** to `.env` on the server, and add `live` to
`COMPOSE_PROFILES` (keep the profiles already there):

```bash
cd /opt/signal-bot && sudo nano .env
# DELTA_LIVE_API_KEY=...
# DELTA_LIVE_API_SECRET=...
# DELTA_LIVE_ACKNOWLEDGED=true
# COMPOSE_PROFILES=tp,tp2,bn,live
```

**4. Deploy this commit** (builds the image and starts every enabled bot):

```bash
cd /opt/signal-bot && sudo bash deploy/update.sh <git sha>
```

**5. Run the read-only readiness check** (places no orders). It must end with `READY`:

```bash
cd /opt/signal-bot && sudo docker compose exec bot-live python -m signal_bot.ops.live_check
```

That runs inside the live bot's own container, so it uses the deployed version and exactly
the bot's settings. If the bot is not running (it exits at once when the key or the
go-ahead is missing), start a one-off container on the deployed image instead; without
`SIGNAL_BOT_COMMIT` compose would pick the old `signal-bot:local` image, which may predate
the check ("No module named signal_bot.ops.live_check"):

```bash
cd /opt/signal-bot && sudo SIGNAL_BOT_COMMIT=$(git rev-parse HEAD) docker compose --profile live run --rm --no-deps bot-live python -m signal_bot.ops.live_check
```

Read every line: `coins` 11/11, `wallet` the balance you expect, `limits` "as researched:
6 positions, -6R a day, 24 trades a day, kill switch after 15 losses in a row" (a WARN
there names a leftover setting in `.env` that would tighten the bot), `open positions`
none, `private socket` accepted, and `scheduled start` showing 01 Jan 2027 00:00 IST. A
`wallet` FAIL with an authentication error nearly always means the IP is not whitelisted.

**6. Watch the control room** on port 8084 (or Grafana, bot *LIVE Delta Old H*). Until the
start it shows **WAITING TO START**; any other red or amber state before then is a real
problem to fix. Telegram says "Scheduled start reached" when entries open. The first
trading decision is at the next 4h candle close, 20:00 UTC (01:30 IST on 1 Jan).

To change the start time set `DELTA_LIVE_ENTRIES_NOT_BEFORE` in `.env` (ISO 8601 with a
UTC offset) and run `sudo docker compose up -d bot-live`. To stop new entries at any time
use **Halt trading** in the control room; open positions keep their exchange stops and
targets. `sudo docker compose stop bot-live` stops the bot itself, and its resting stops
and targets stay on Delta.

## Phone app

One page that shows every bot: your real-money balance first, then each bot's balance,
open positions with their stops and targets, closed trades, health, and Stop and
Restart. Money is always shown in rupees with dollars beneath (Delta's fixed Rs 85 per
dollar; `PHONE_USD_INR` changes it). It is a web app you add to your home screen, so it
needs no App Store.

| | |
|---|---|
| Service | `phone` (always on; no profile), image `signal-bot`, command `signal-bot-phone` |
| Port | `127.0.0.1:8090`; on your tailnet with `tailscale serve` (below) |
| Reads | each bot's `/api/status` on the Docker network, Alertmanager's firing alerts, public Delta India candles for the price charts |
| Secrets | none: no `.env`. Stop and Restart send the operator token you type on the phone to the bot, which checks it |
| Bots | `PHONE_BOTS` in `.env` overrides the list: entries of number, name, kind (live, paper or demo) and URL joined by a vertical bar, separated by `;` (see `docker-compose.yml`). A bot whose profile is off shows as *Not reachable* |

**Start it** (it builds from the same image as the bots):

```bash
cd /opt/signal-bot
sudo docker compose build bot && sudo docker compose up -d phone
sudo tailscale serve --bg --https=8447 http://127.0.0.1:8090
curl -s http://127.0.0.1:8090/healthz        # {"status": "alive"}
```

**On your phone:** install Tailscale and sign in to the same tailnet, then open
`https://<server>.<tailnet>.ts.net:8447`. On an iPhone, tap Share, then *Add to Home
Screen*; on Android, open the browser menu and tap *Install app*. It opens full screen
with the Signal Bot icon.

**Stopping a bot from the phone:** Control tab, tick the bots, give a reason, paste
`OPERATOR_TOKEN` from the server's `.env`, tap Stop. Restart asks you to confirm and
sends the bots' required `RESUME` confirmation for you. Ticking *Remember the token*
keeps it in that phone's browser storage only; leave it unticked on a shared phone.
Every attempt lands in the bot's operator audit trail, shown on the Health tab.

What each screen shows and where it comes from:

- **Balance and its chart:** the bot's account equity. Before the bot's own balance
  history starts, the chart is drawn from the start balance plus each closed trade.
  The live Delta bot records its balance every 5 minutes (`delta_equity.json` next to
  its state); its very first reading is kept as the starting balance.
- **Today:** the change since midnight IST.
- **Where the balance comes from:** started with, closed trades after fees, open
  trades, and *Funding and other*, which is whatever is left (funding payments and
  rounding), so the lines always add up to the balance.
- **Price charts** on a position come from Delta India's public candles; if they cannot
  be fetched the rest of the screen still works.
- **Alerts firing now** are the same alerts Telegram receives, read from Alertmanager.

## Notifications (iPhone app)

The `notifier` service watches the bots through the phone service and sends what
changed to the iPhone app through Apple's push service: trades opened and closed on the
real-money bot, any bot stopped, paused or not answering, a trade left without its stop,
critical alerts, and a daily summary. Each phone chooses what it gets in the app
(Control, then Notifications). Everything sent is also listed in the app's inbox (the
bell on Home), which works even before the steps below.

| | |
|---|---|
| Service | `notifier` (always on), image `signal-bot`, command `signal-bot-notify`; not published, the app reaches it through the phone service (`/api/notify/...`) |
| Reads | the phone service's overview every 20 seconds |
| Keeps | `notify.json` in the `notifier-data` volume: what it has already told, the registered phones and their settings, the inbox |
| Secret | Apple's push key file, in `secrets/apns/` (never in `.env`, never in git). It has none of the bots' secrets |
| Sends to | `api.push.apple.com` (and Apple's sandbox for a development build), outbound only. The notification text passes through Apple |

**Set it up once** (needs a paid Apple developer account):

1. At developer.apple.com, open *Certificates, Identifiers & Profiles*, then *Keys*.
   Add a key, tick **Apple Push Notifications service (APNs)**, and download it. The
   file is named `AuthKey_<KEY ID>.p8` and can be downloaded only once. Note your
   **Team ID** (*Membership details*).
2. Put the file on the server and let the service's user read it:

   ```bash
   cd /opt/signal-bot
   sudo mkdir -p secrets/apns
   sudo cp /path/to/AuthKey_XXXXXXXXXX.p8 secrets/apns/
   sudo chown -R 10001:10001 secrets/apns && sudo chmod 400 secrets/apns/*.p8
   ```
3. Add your Team ID to `.env` (the key's id is read from the file name; set
   `APNS_KEY_ID` only if you renamed the file):

   ```bash
   APNS_TEAM_ID=XXXXXXXXXX
   ```
4. Start it and check it found the key:

   ```bash
   sudo docker compose up -d notifier phone
   sudo docker compose logs --tail 5 notifier     # "... (push set up, 0 phones)"
   ```
5. In the app: Control, Notifications, *Turn on notifications*, then *Send a test
   notification*.

If the log says `Push is not set up`, it names what is missing (no key file, no team
id, or a key it cannot read). The service still runs and fills the inbox.

**If the app says it can't get notifications:** Apple registers a phone only when the
app was installed with the push permission (`aps-environment`, in
`ios/SignalBot/SignalBot.entitlements`, which the build includes). An install tool that
strips it, or an App ID without the Push Notifications capability, gives that message;
the Notifications page shows Apple's own reason.

**Quiet hours** hold ordinary trade news and send it as one notification when they end.
Stops, pauses, a bot not answering and unprotected trades are never held.

## Access and permissions

- **Nothing public.** Every port is bound to `127.0.0.1`. `tailscale serve` makes
  Grafana and the control room reachable only from devices on your tailnet. Use
  Tailscale ACLs to limit which devices that is.
- **Read-only by default.**
  - Grafana has no anonymous access. Create a Viewer account for day-to-day use and
    keep `admin` for changes.
  - The trade panels use a database role that cannot write (tested: a `DELETE` is
    refused).
  - Grafana has no trading controls.
- **Halting is separately authenticated.** The control room shows status to anyone on
  the tailnet, but halt and resume need `OPERATOR_TOKEN`. Every attempt is in the
  operator audit trail. From the server, `docker compose exec bot python -m
  signal_bot.risk.governor --kill "reason"` also works.

## The dashboard (*Signal Bot: overview*)

| Row | Shows |
|---|---|
| Overview | Bot online/offline, uptime, strategy and commit, mode (must say paper), symbols ready, age of the last 4h candle, equity, open positions vs limit, kill switch, breakers, restarts in 24h, last reconciliation, firing alerts |
| Trading performance | Equity and peak; drawdown against the 10%/20% levels. From the trade tables: closed trades, win rate, average R, net P&L, fees, funding, cumulative P&L, R per trade, per-symbol table, recent trades, exit reasons, signals refused by the portfolio rules, latest decisions |
| Risk & operations | Open risk, correlation-adjusted risk and gross leverage, **each drawn against its entry limit**. Also: decisions by outcome, 4h candle age per symbol, symbol readiness, protection problems (unprotected positions, protective failures, refused trailing-stop moves, time stops), reconciliation, bot memory and CPU, server disk and memory, last backup |
| Logs | Volume by level, and the bot's logs filtered by level, subsystem, free text, symbol and order id |

**Entry limit vs actual exposure.** The portfolio's 3% open-risk and 2% correlated-risk
limits only decide whether a *new* trade may open. Open risk is measured from the
current price to each position's current stop, and a 3 ATR trailing stop sits further
from the price than the 2 ATR initial stop. So as winners run, open risk rises above
the limit: the research peak was 3.2% against 3% (docs/research.md). Nothing cuts positions back. The
panels draw the limit as a dashed red line next to the actual value. Alerts fire at
1.5x the limit (warning) and 2.5x (critical).

The dashboard is generated by `deploy/grafana/build_overview.py`. Edit that and run it;
CI fails if the JSON and the script disagree, or if a panel uses a metric the bot does
not export.

### Logs (Grafana → Explore → Loki, or the Logs row)

```logql
{service="bot", level=~"ERROR|CRITICAL"}                       # everything that went wrong
{service="bot", subsystem="execution"} | symbol="BTCUSDT"      # one symbol's orders
{service="bot"} | correlation_id="<signal uuid>"               # one trade, end to end
{service="bot"} |= "Trend batch"                               # every 4h decision batch
```

`level` and `subsystem` (`execution`, `signals`, `risk`, `tracking`, `ingest`, ...)
are labels. `symbol`, `order_id`, `signal_id`, `correlation_id` and `logger` are
structured metadata, so they are searchable without bloating the index.

## Alerts (to Telegram)

The rules are in `deploy/prometheus/alerts.yml` and unit-tested in `alerts.test.yml`.

| Alert | When | Severity |
|---|---|---|
| `BotDown` | No metrics for 2 minutes (crashed, or the server is overloaded) | critical |
| `BotRestarted` | The bot restarted in the last 15 minutes | warning |
| `NotPaperTrading` | The deployment reports any mode other than paper | critical |
| `NoTradableSymbolReady` | No tradable symbol has 4h history after 30 minutes (Binance warm-up failed) | critical |
| `Stale4hCandles` / `...ForSymbol` | No completed 4h candle for over 4h15m | critical / warning |
| `PositionUnprotected`, `ProtectiveOrderFailure` | A position without a stop on the venue | critical |
| `TrailingStopNotMoved` | A trailing-stop amendment was refused or its outcome unknown | warning |
| `ReconciliationFailing` | No successful reconciliation for 15 minutes | critical |
| `PortfolioOpenRiskHigh` / `Extreme`, `PortfolioCorrelatedRiskHigh` | Open exposure 1.5x / 2.5x its entry limit | warning / critical |
| `PortfolioDrawdownRiskReduced` / `Halt` | Drawdown reaches 10% / 20% | warning / critical |
| `KillSwitchEngaged`, `TaskOrBreakerOpen`, `RiskGovernorUnhealthy`, `JournalUnavailable` | Trading blocked | critical / warning |
| `HostDiskFilling`, `HostDiskCritical`, `HostMemoryLow`, `BackupStale`, `BackupMissing` | Server resources and backups | warning / critical |
| `Watchdog` | Always firing; goes only to the dead man's switch | none |

Each Telegram message gives the summary and what to do. While `BotDown` fires, the
bot's other alerts are muted, because they are consequences of it.

## Backups

- **Schedule.** The `backup` service takes a `pg_dump` every 24 hours, plus the paper
  broker's state, into `/opt/signal-bot/backups`. It keeps `BACKUP_RETENTION_DAYS`
  (14) days of dumps.
- **Monitoring.** Grafana shows the age and size of the last backup. `BackupStale`
  alerts after 36 hours.
- **Copy them off the server.** A backup on the same disk does not survive losing the
  server. For example, nightly with `restic` (or `rclone sync`) to object storage:

  ```bash
  # /etc/cron.d/signal-bot-offsite
  30 3 * * * root restic -r s3:<bucket>/signal-bot backup /opt/signal-bot/backups --quiet
  ```

  Grafana dashboards are provisioned from the repository. Prometheus and Loki history
  is useful but not essential.
- **Restore**, after confirming the dump:

  ```bash
  cd /opt/signal-bot && sudo deploy/restore.sh backups/signal_bot-<stamp>.dump backups/paper_state-<stamp>.json
  ```

  For the second paper bot, pass its own files (`signal_bot_tp-<stamp>.dump`,
  `paper_state_tp-<stamp>.json`); the script restores that bot's database instead.

  It stops the bot, restores the database (replacing it), restores the paper state
  and starts the bot. Practise it once during the soak: restore into a scratch
  database (`createdb restore_test`, `pg_restore -d restore_test`) and compare row
  counts.

## 14-day soak test

The soak test checks that the deployment runs correctly, not whether the strategy
makes money; the strategy's forward results need months. Start it once the preflight
is READY and Telegram works.

**Daily, about 2 minutes:**
- **Grafana overview:**
  - Bot online; mode paper.
  - All tradable symbols ready.
  - Last 4h candle under 4 hours old.
  - No firing alerts you have not looked at.
- **Risk & operations:**
  - No unprotected positions.
  - Trailing stops moving when positions are open.
  - Reconciliation recent.
  - Backup under 24 hours old.
- **Logs:**
  - `{service="bot", level=~"ERROR|CRITICAL"}`: the only expected errors are transient
    network retries.
- **Telegram:** every alert received was explained.

**Once in the first week:**
- Run the halt drill: halt from the control room with the token, wait for the
  `KillSwitchEngaged` Telegram alert (a minute or two: alerts are grouped for 30
  seconds), then resume.
- Restart the server (`sudo reboot`). The stack comes back by itself, and the bot
  restores state and stops.
- Practise a restore.

**Reports.** Run the soak report weekly and at the end:

```bash
cd /opt/signal-bot && docker compose exec bot python -m signal_bot.ops.soak \
  --prometheus http://prometheus:9090 --days 14 --markdown /home/bot/data/soak.md
```

**Pass criteria** (the report checks all of them):

| Criterion | Pass |
|---|---|
| Bot reachable | at least 99% of scrapes |
| Unplanned restarts | at most 1 a week (note deploys and reboots) |
| 4h closes processed | at least 95% of expected for every tradable symbol (6 a day) |
| Positions without a stop | never |
| Trailing-stop amendments | none refused or unknown |
| Reconciliation | succeeding (last success under 15 minutes ago) |
| Backups | daily |
| Alerting | the Watchdog fires, and the drills reached Telegram |
| Disk | at least 20% free, and projected days-until-full comfortably long |

After a passed soak, the forward test simply continues. A failed criterion means
fixing the cause and restarting the 14-day clock.

## What was verified before shipping

The stack below ran end to end in the development sandbox with Docker:

- **Containers:** every service started; all scrape targets were up.
- **Alerts:** the bot's real alerts fired (restart, warm-up failure). One reached a
  mock Telegram API as a correctly rendered `sendMessage`, with the token read from a
  file.
- **Logs:** reached Loki with `level`/`subsystem` labels, and structured-metadata
  filters worked.
- **Grafana:** all datasources healthy, and every query on the overview dashboard
  returned without error. The read-only role was refused a `DELETE`.
- **Backups and halt:** a backup restored into a scratch database (17 tables). The
  halt API refused requests without the token and engaged the kill switch with it.

That run found and fixed two deployment bugs that tests could not catch:

- the bot's data volume was root-owned, so the paper broker crashed on its first state
  save;
- the strategy config path did not resolve inside the image, so the bot silently ran
  the old sweep strategy.

The latter now stops startup instead.

Not verified there:

- Tailscale and real Telegram delivery: no account was available.
- Binance market data: the sandbox gets HTTP 451, which is exactly what the preflight
  reports.
