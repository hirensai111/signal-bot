# Changelog

## Unreleased

The second paper bot's slot now forward-tests "idea H" risk sizing on the third bot's
strategy at 1%, replacing the +1.5R bot.

### Added
- **Phone app** (`signal_bot/phone`, compose service `phone`, `127.0.0.1:8090`): every
  bot on one installable page for a phone over Tailscale. Home (real-money balance,
  today, balance chart, every bot, open positions), Positions (entry, price now, stop,
  target, P&L, R, protection), one position with a candle chart, History, one bot
  (where the balance comes from, safety limits), Health (each bot's checks, firing
  alerts, stops and restarts) and Control (Stop and Restart with the operator token).
  Money is always rupees with dollars beneath, at `PHONE_USD_INR` (85). The service has
  no `.env` and holds no secret; Stop and Restart pass the phone's token to the bot.
  Logo: dark tile, two yellow candles (`scripts/build_phone_icons.py` draws the icons).
  See docs/deployment.md, "Phone app".
- **Each trade's story, for the phone and iPhone apps.** A bot's `/api/status` now gives
  every closed trade the plan it was opened with (first and last stop, target, size,
  when it opened, from its order and first entry fill) plus gross P&L, funding and
  entry slippage, and gives open positions their opening time. The phone service adds
  what it risked (1R in money), the hold time and a plain reason for the exit, and
  `/api/candles` takes `start`/`end` (and `15m`) for the candles of a past trade.
  The iPhone app has a page for each closed trade (candles with entry, exit, stops and
  target; its best and worst points; step by step; every number), a History with
  win/loss runs, results by coin and by month, a "Lately" list on Home, and "so far"
  figures on open positions. Alerts name the bot they are about, and the always-on
  heartbeat no longer counts as an issue.
- **Notifications for the iPhone app** (`signal_bot/notify`, compose service `notifier`).
  It watches the bots through the phone service and sends through Apple's push service:
  trades opened and closed on the real-money bot (entry, stop, risk; result and how it
  closed), orders not filled, any bot stopped, restarted, paused, started or not
  answering for 5 minutes, a trade without its stop for 2 minutes, critical alerts,
  and a daily summary. Each phone sets what it gets in the app; quiet hours hold trade
  news for one notification afterwards, never safety news. A tap opens the trade,
  position or bot. Everything sent is kept in an inbox in the app (the bell on Home),
  which also works without push. The first look at a bot only records, so starting the
  service never floods the phone. Apple's key is a file in `secrets/apns/` that only
  this service reads; the phone service still holds no secret and forwards the app's
  `/api/notify/...` requests. See docs/deployment.md, "Notifications". New dependency:
  `httpx[http2]` (Apple's service is HTTP/2 only).
- **Decisions and "closest to a trade", from the bot to the iPhone app.** `/api/status`
  now lists every signal the strategy saw (`decisions`: taken or refused, the rule that
  refused it, the 4h close it was decided at) and, under `trend.watch`, each coin's last
  close with the prices the next close must pass to open a long or a short. The levels
  come from `signals.trend.breakout_levels`, the entry rule read one bar ahead; a test
  checks they predict exactly the entries `trend_decisions` takes. The phone service
  turns refusals into plain words and ranks the coins nearest first.
- **iPhone app: six more things.** Compare bots (every balance as percent change on one
  chart, with dip, win rate and average trade side by side); Decisions (what a bot did
  at each 4-hour close, and why it passed on a signal); Closest to a trade (how far
  each coin is from a breakout); a profit Calendar (each day's result, week and month
  totals, tap a day for its trades); Export (the trades on screen as a CSV file through
  the share sheet); and the last numbers saved on the phone, so the app opens with them
  and says how old they are when the server can't be reached.
- **Balance history for the live Delta bot:** it now records its wallet balance plus
  open P&L every 5 minutes (`delta_equity.json`, read-only calls) and reports an
  account summary, so the control room and phone app show its balance. The first
  reading is kept as the starting balance.
- **Live bot on Delta Exchange India** (`bot-live`, compose profile `live`): Old H
  (`trend_portfolio_tp15_pause_h.toml`) with real orders on Delta India production, its own
  database (`signal_bot_live`), state volume, control room (8084), Grafana entry, backups
  and alert label. It needs its own key (`DELTA_LIVE_API_KEY` / `_SECRET`) and
  `DELTA_LIVE_ACKNOWLEDGED=true`; nothing else can trade live on Delta.
- **Scheduled start** (`ENTRIES_NOT_BEFORE`, ISO 8601 with a UTC offset): the bot runs,
  signs in and reconciles but refuses new entries until that moment, then opens on its
  own. The control room shows WAITING TO START. The live bot defaults to
  2026-12-31T18:30:00+00:00 (1 Jan 2027 00:00 IST).
- **Live readiness check** (`python -m signal_bot.ops.live_check`, read-only): key and
  wallet, the 11 coins, a clean account, the private socket, the scheduled start, and
  whether leftover operator settings tighten the researched rules.
- **`scripts/delta_adapter_path_check.py`:** a guarded testnet check that sends one order
  through the bot's own Delta order code and watches the stop and take-profit.
- **Delta testnet execution verification** (merged from the November branch): guarded
  fill, stop-loss, take-profit and restart probes with their evidence, and the fixes
  they led to.
- **Minimum breakout strength** (portfolio rule 12, off by default): with
  `min_breakout_strength`, candidates that broke out by less than that many ATR are refused
  (`weak_breakout`) before slots and open-risk sharing are worked out.
- **Same-candle exits decided from finer candles** (research simulator): when one 4h candle
  touches both the stop and the target, it is replayed on 1h, then cached 5m candles;
  still-unclear cases keep the stop and are flagged in `trade.extra["same_bar_exit"]`.
- **Soft sizing** (portfolio rule 10, off by default): with `soft_sizing`, each trade risks
  `risk_per_trade` × 0.5–1.5 by breakout strength (`soft_strength_low` 0.32 to
  `soft_strength_high` 1.12 ATR). `RISK_PCT_PER_TRADE` then caps the largest trade.
- **Proportional sharing** (portfolio rule 11, off by default): with `share_open_risk`, a
  bar whose strongest takeable candidates ask for more than the open-risk room left has
  every candidate scaled down pro rata instead of the weakest refused.
- **`trend_portfolio_tp15_pause_h`:** the third bot's strategy at 1% base risk, every
  account rule doubled, up to 4 entries per bar, both rules on, $5,000 start.
  Reproduces the research run exactly (long view +581.5%, development +100.5%,
  holdout +35.2% on $10,000).
- **`deploy/reset-paper-tp.sh`:** one-time switch of the `bot-tp` slot. Saves the old
  database and paper checkpoint, empties both, and starts a fresh $5,000 account.

### Fixed
- **Live bot on Delta: the balance and open P&L did not move, and 8446 warned "NO STOP ON
  VENUE" on protected trades.** Open P&L was read from `/v2/positions`, which only has size
  and entry price, so it was always 0. The shown account now reads wallet and
  `/v2/positions/margined` every 10 seconds (it was every 5 minutes; the saved history
  keeps that pace). The same zero was in the equity that sizes trades and feeds the
  drawdown limit: that now adds open P&L from real-time positions at Delta's mark price,
  as the paper bots and the backtests do. Delta's position stream says nothing about
  stops, which was shown as "no stop"; the 5-minute reconciliation still checks them.
- **"Price now" is the price now, on every bot.** Open trades showed the last 4h close in
  the control rooms and the apps. `/api/status` gives the live price and `mark_live`; with
  no reading in the last minute it falls back to the 4h close and says so. Sizing, limits
  and trailing stops still use completed 4h closes.
- **Live bot on Delta: an hour after an entry, reconciliation failed and the trade's close
  could not be recorded.** Delta stops finding a filled order by the bot's own id about an
  hour after it fills (400 `order_not_found`), and the bot read that as "exchange
  unavailable". Every reconciliation then failed (first seen on 28 Dec 2026 with the first
  live trades), so stops were no longer re-checked for the other positions, a reconnect or
  restart would have left new entries blocked, and the exit fills of a trade held longer
  than that could not be fetched. Such orders are now read by Delta's own id, or found in
  the order history after a restart. An entry whose fills are all recorded is not asked for
  again, and one order that cannot be verified no longer stops the stop checks of the rest.
- **The live bot's real account was listed as "Paper broker".** A bot trading on Delta or
  Binance showed "Paper broker: matching on live order books" in its health list, in the
  control room and the phone app. It is now "Exchange account", with how long ago the
  balance was read, and it turns amber when no reading has arrived for 15 minutes. The
  status page also no longer fails in the seconds after a start, before the first
  balance reading (the account summary was empty and the page read a field from it).
- **iPhone app: an empty band above the balance, and zero shown as a gain.** Home now
  draws its own top row (name, inbox bell, status) instead of an empty system title
  bar, and the other tabs use the compact bar title. A change of nothing is neutral
  (no arrow, no green), a flat chart line is grey, and a bot on a planned pause shows
  as "paused" rather than as two issues.
- **A pause after a run of losses was reported as a drawdown halt.** The cooling-off
  pause opened the `portfolio_drawdown` breaker with "drawdown 4.5% >= halt 20%", in
  the control room, Telegram and the phone app. It now opens its own breaker,
  `portfolio_loss_pause`, whose reason gives the number of losses and when the pause
  ends; `portfolio_drawdown` opens only for a real drawdown halt. Entries are blocked
  exactly as before. The phone app says "Paused after 7 losses in a row" and when new
  trades start again.
- **A bot that started inside a pause paged "Risk governor cannot evaluate limits".**
  With a breaker open the governor's health gauge was never set, so after a restart it
  stayed 0 and the critical `RiskGovernorUnhealthy` alert fired for the whole pause.
  Blocking on a breaker now reads as healthy (a failed state store still reads
  unhealthy).
- **The iPhone app could not read the real bots' data** (it showed "Can't reach your
  server"): one field of an unexpected type failed the whole answer. Fields it can't
  read now count as missing.
- **Delta rejected every entry the bot would have sent.** The order type went out as
  `limit_ioc`; Delta accepts only `limit_order` and `market_order`. It is now sent as
  `limit_order` with `time_in_force: ioc`. Found and confirmed fixed on Delta's testnet
  (20 Dec 2026); the paper bots simulate fills and never used this path.
- **Delta positions report their take-profit order**, not only the stop.

### Changed
- **Server updates no longer reinstall every library.** The image build installed the
  bots' libraries (pandas, pyarrow, numpy, ...) in the same step as the bot's own code
  and after the commit label, so each `deploy/update.sh` threw Docker's cache away and
  spent 12 minutes or more on the server. The libraries now install in their own
  earlier step, redone only when the dependency list in `pyproject.toml` changes; an
  ordinary update rebuilds in seconds. The image's contents are the same.
- **Research configs use Binance specs:** every `trend_portfolio*.toml` takes contract sizes,
  position limits and listing dates from `signal_bot/research/binance_universe.json`
  (`scripts/build_binance_universe.py`, Binance USD-M exchangeInfo) instead of Delta India.
  Live and paper bots are unaffected: they read specs from their venue.
- **Research configs back on Delta India specs, with GST** (20 Dec 2026): real money will
  trade on Delta Exchange India, so every `trend_portfolio*.toml` takes contract sizes,
  position limits and listing dates from `delta_universe.json` again and charges Delta's
  fees plus 18% GST (`taker_fee = 0.00059`, `maker_fee = 0.000236`). Supersedes the entry
  above; `binance_universe.json` is kept. Live and paper bots are unaffected.
- **`bot-tp`** runs `trend_portfolio_tp15_pause_h.toml` with `PAPER_INITIAL_EQUITY=5000`
  and its own `RISK_PCT_PER_TRADE=1.5`; label `Pause + H 1%` in Telegram, alerts and
  Grafana. The main, third and Binance demo bots are unchanged. Deployed on 7 Dec 2026.
- **`trend_portfolio_tp15_pause_h`** skips breakouts under 0.32 ATR
  (`min_breakout_strength = 0.32`) instead of taking them at the 0.5% floor (8 Dec 2026).
- **`trend_portfolio_tp15_pause_h`** takes breakouts under 0.32 ATR again at the 0.5% floor
  (`min_breakout_strength = 0`, 20 Dec 2026): year by year on $1,500 at 1%, the skip won
  2023 and 2025 and lost 2024 and 2026, and 2026 is the only year its cut-off was not read
  from. Rule 12 stays in the code, off by default.

### Docs
- **docs/research.md:** the December research (entry indicators, soft sizing, the
  refused-signal study, idea H) and the retirement of the +1.5R paper bot.
- **Official reports** for `trend_portfolio_tp15_pause_h` (development, 2021-2025 and
  holdout) in docs/reports, logged in docs/research-log.jsonl.

## 2.4.0

A third paper bot to forward-test two account rules on the second bot's strategy.

### Added
- **Cooling-off pause** (portfolio rule 9, off by default): `loss_pause_after` losing
  trades in a row stop new entries for `loss_pause_hours` after the latest loss. Open
  positions are still managed. Research and live share the rule in `risk/portfolio.py`;
  the live bot counts from its own `trade_results`.
- **`trend_portfolio_tp15_pause`:** the second bot's strategy with
  `max_correlated_risk = 0.05` and a 48-hour pause after 5 losses in a row
  (docs/research.md, *Cooling-off pause*).
- **Third paper bot (`bot-tp2`, compose profile `tp2`):** database `signal_bot_tp2`,
  volume `botdata-tp2`, control room on 127.0.0.1:8082, Telegram tag `[TP 1.5R + pause]`.
  Prometheus, Grafana selectors, alerts, Loki, backups, restore and `deploy/update.sh`
  include it.
- **`deploy/fork-paper-tp2.sh`:** first launch as an exact copy of the second bot's
  database and paper checkpoint, so both continue from the same trades and balance.
- **Control room:** the *Portfolio* panel shows the losing streak and the pause.

## 2.3.0

A second paper bot to forward-test a fixed +1.5R exit next to the unchanged strategy,
and an entry fix found in the first week of paper trading.

### Added
- **Fixed take-profit for the trend strategy.** `take_profit_r` (default 0 = off) puts a
  target at entry +/- that many R; `trail_atr = 0` turns trailing off. Research and live
  share the setting through `signals/trend.py`, so replay parity holds. The main bot's
  config is unchanged.
- **`trend_breakout_tp15` / `trend_portfolio_tp15`:** the same entries and portfolio
  rules with a 2 ATR fixed stop and a +1.5R target (docs/research.md, *Exit variants*).
- **Second paper bot (`bot-tp`, compose profile `tp`):** its own $10k account, database
  `signal_bot_tp`, state volume and control room on 127.0.0.1:8081. Enabled with
  `COMPOSE_PROFILES=tp` in `.env`. Prometheus discovers it by name; Grafana dashboards
  get a **Bot** selector (and a **Trade database** selector for the SQL panels); alerts
  are evaluated per bot; backups and `deploy/restore.sh` cover both;
  `signal_bot.ops.soak --instance` picks a bot.
- **Telegram:** `BOT_LABEL` prefixes every message; `TELEGRAM_COMMANDS=false` makes a bot
  send-only (one command listener per Telegram token).
- **Control room:** a *Target* column in *Stops and exits*.

### Fixed
- **Entries no longer miss fast breakouts.** The IOC entry was priced one tick through
  the touch, so a book that moved in the ~0.2 s before matching left it unfilled
  (`ioc_no_liquidity` on an ETH entry in the first week). It may now fill up to
  `ENTRY_LIMIT_SLIPPAGE_BPS` (10) beyond the touch, which with the 0.15% basis gate stays
  inside the research model's 30 bps entry tolerance.
- **Prices display at full precision** in the control room (DOGE showed 0.07, XRP 1.11).
- **Alert rules that aggregated across bots** (no ready symbol, stale 4h candles, market
  data age, event backlog) are now per instance, and `BotDown` only mutes its own bot's
  alerts.


## 2.2.0

Always-on paper deployment with monitoring (`docs/deployment.md`).

### Added
- **Compose stack.**
  - Loki and Grafana Alloy (searchable logs with level and subsystem labels, and symbol, order and correlation ids as structured metadata).
  - Alertmanager routing to Telegram, plus an optional dead man's switch.
  - node-exporter.
  - A read-only Grafana database role.
  - A daily `pg_dump` backup service with a staleness metric.
  - Persistent volumes for every service, and restart policies.
- **Grafana *Signal Bot: overview*** (generated by `deploy/grafana/build_overview.py`): health, paper performance from the trade tables, risk against entry limits (dashed), operations, and logs.
- **Alert rules for the paper deployment**, unit-tested with `promtool`:
  - bot down or restarted, not in paper mode;
  - warm-up failed, stale 4h data;
  - missing or unmoved stops;
  - failed reconciliation;
  - open or correlated risk beyond its entry limit, drawdown levels;
  - disk, memory, backups;
  - a Watchdog heartbeat.
- **Metrics:** build info, process (memory, restarts), per-symbol 4h readiness and last bar, decision batches, portfolio equity, peak, positions, leverage and limits, unprotected positions, reconciliation success time and failures.
- **Tooling:**
  - `python -m signal_bot.ops.preflight` checks paper-only settings; Binance REST and WebSocket reachability from the server (HTTP 451 = restricted region); clock skew; Delta products and books; database; disk; Telegram.
  - `python -m signal_bot.ops.soak` reports the soak-test criteria and server sizing figures from Prometheus.
  - `deploy/bootstrap-ubuntu.sh` sets up the server: Docker, Tailscale serve, firewall, NTP, an exact commit, generated secrets, preflight.
  - `deploy/update.sh` and `deploy/restore.sh`.
- **Paper-only lock.** `PAPER_ONLY=true` makes the bot refuse any other `EXEC_MODE`; the compose file pins both.
- **CI:** a deployment-config job (promtool, amtool, Loki, Alloy, `docker compose config`). Tests check that dashboards and alerts only reference exported metrics, and that the compose file stays private and paper-only.

### Fixed (found by running the stack in Docker)
- The bot's data volume was root-owned, so the paper broker crashed on its first state save. The image now creates the directory for its unprivileged user.
- `STRATEGY_CONFIG` did not resolve inside the installed package, so the container silently ran the 2.0 sweep. It now resolves package data, and a missing config stops startup.

## 2.1.0

Paper-trading the trend strategy as one portfolio. It is still **not validated**; see
`docs/research.md`.

### Added
- **Live 4h trend signals.**
  - `signals/trend.py` is the single implementation of the trend-breakout entry rule, used by the research backtest and by the live pipeline (`signals/trend_live.py`).
  - The pipeline decides only on completed 4h candles, from a `CandleHistory` warmed up over Binance REST.
  - It batches each bar close across symbols, so arrival order cannot change which trades are taken.
- **Replay-parity tests.**
  - Live and research decisions are bit-identical on real Binance BTCUSDT 4h bars (fixture), and after a 1000-bar REST warm-up.
  - A full-stack replay (pipeline, governor, engine, simulated venue, trailing stops, outcomes) takes the same 28 trades as the backtest.
- **Trailing stops end to end** (`execution/trailing.py`). Stepped mode is the default, and the researched exit: after every completed bar the exchange-resident stop moves to the research rule's level, never looser.
  - Reconciliation re-derives trailing stops after a restart: looser venue stops are amended, tighter ones adopted, and a stop already through the market exits.
  - Time stops at the strategy's last bar.
  - Recovery stops use the trailed level.
  - Exits are recorded as `trail_hit` and `time_stop`.
- **Native trailing option** (`TRAIL_MODE=native`) through Delta's `bracket_trail_amount`, with `DELTA_TRAIL_AMOUNT_SIGN`.
- `python -m signal_bot.delta.trail_check`: a testnet-only probe that measures Delta's trailing-stop sign, its behaviour, and stop editing.
- **Venue support.** `ExchangeAdapter.amend_stop` and `account_equity`.
  - Delta: stop edits via `PUT /v2/orders`; stop and trail read from the resting stop order; equity = wallet balance + unrealised PnL; position size limits.
  - The simulated venue and paper broker support amendment and continuous native trails, persisted across restarts.
- **Portfolio rules** (`risk/portfolio.py`), shared by live trading and research.
  - At each bar close they rank simultaneous entries and size them on marked-to-market shared equity in whole Delta contracts, capped by position limits.
  - Limits: positions, total open risk to current stops, correlation-adjusted risk, gross leverage, entries per bar, and a margin buffer.
  - Drawdown: risk is halved at 10%; at 20% the `portfolio_drawdown` breaker stops new entries.
  - The governor re-checks just before submission.
- **Portfolio research.**
  - `research/portfolio.py` replays all symbols on one timeline with the unchanged fill model, Delta contract specs and listing dates (`research/delta_universe.json`).
  - `scripts/research_portfolio.py` runs it.
  - `trend_portfolio.toml` is the frozen signal plus a priori portfolio limits, and is the new default `STRATEGY_CONFIG`.
- **Control room:** stops and exits, portfolio risk, and trend signal panels.
- **Metrics:** trailing-stop updates, time stops, trend decisions, portfolio open/correlated risk and drawdown.
- **Schema upgrade.** Additive and idempotent, run at startup (`db/migrate.py`).

### Changed
- **Default strategy.** `STRATEGY_CONFIG` defaults to the trend portfolio. The 2.0 sweep still runs with `liquidity_sweep.toml`.
- **Production market data by default.** `BINANCE_TESTNET` defaults to `false`. It only selects market data, and the testnet feed is synthetic. Trend mode refuses to start on it.
- **Stop-market brackets.** Delta bracket stops are stop-market orders (no `bracket_stop_loss_limit_price`), as the fill model assumes.
- **Trend-mode governor limits.** They are derived from the portfolio rules: 6 positions, -6R/day, 18 trades/day, 15 consecutive losses. The 1R-per-open-position projection is replaced by the portfolio's open-risk cap. Explicitly set, stricter settings still apply, and `RISK_PCT_PER_TRADE` and `MAX_CONCURRENT_POSITIONS` cap the portfolio.
- **Corrected docs.** The research trail is stepped (once per completed bar), not Delta's continuous `bracket_trail_amount`.

### Research
- **Candidates.** `trend_breakout` (4h Donchian, EMA200 and volume filters, trailing stop) and `liquidity_sweep_v2`. Pre-registered holdout testing with `scripts/research_dev.py` and `scripts/research_holdout.py`.
- **Trend breakout 0.2.0, per coin:** +0.10R per trade across 11 coins in the holdout year (not significant).
- **As one portfolio** (look 3 at the holdout year): +3.4% with a -16.4% drawdown, against +19.6% claimed by summing the per-coin backtests. Not validated.

## 2.0.1

### Fixed (Delta Exchange India API alignment, per docs.delta.exchange)
- Private WebSocket authentication uses `key-auth` (the old `auth` method was removed on 31 Oct 2026) and waits for the auth response before subscribing; failures report Delta's status (for example `invalid_signature`, `ip_not_whitelisted`).
- Testnet private socket is the documented `wss://socket-ind.testnet.deltaex.org`.
- Subscribes to the documented private channels `orders`, `positions` and `user_trades` with explicit symbols; enables the server heartbeat and reconnects after 35 s of silence.
- Fill parsing handles both `user_trades` and `v2/user_trades`; `"c"` (client order id) is no longer read as the commission. Fills that don't say whether they opened or closed a trade are classified against the local order's side.
- Snapshot messages (`action: "snapshot"`) are normalised row by row.
- Products: follows the cursor pagination and maps only live perpetual futures; symbols Delta doesn't list are reported and refused instead of aborting startup.
- Delta cancels include the product id.

### Added
- `python -m signal_bot.delta.client --ws-check`: a read-only socket probe (authenticate, subscribe, print messages; places no orders).

## 2.0.0

Signal Bot 2.0: from a signal bot to a fault-tolerant trading platform.

### Fixed (from the code review)
- The startup path used an always-approve governor; the real `RiskGovernor` now gates every submission and fails closed.
- The execution engine and outcome monitor shared one `asyncio.Queue` and could steal each other's exchange events; each consumer now has its own subscription.
- The HTF scanner and microstructure engine shared the closed-candle queue and discarded each other's candles; each now has an independent, interval-filtered subscription.
- A placement timeout marked the order cancelled; it is now `submission_unknown` and resolved by client-id lookup, never resubmitted.
- Position sizing ignored price (`notional / contract_value`); it is now `notional / (contract_value × price)`.
- The reconciler marked orders with an unknown exchange state as cancelled; they now stay blocked until resolved.
- Live 1h/4h candles were never subscribed, so HTF levels froze after backfill.
- The still-forming backfill candle was stored and forwarded as closed.
- Backfilled (historical) candles could generate live signals; candles are now gated on freshness.
- `agg_trades` had no `(symbol, ts)` index, so the microstructure query did a full scan on every candle.
- A Binance outage crashed the whole process, including stop management.
- `db/connection.py` imported a second copy of the settings module.

### Added
- Event contract, fan-out bus, PostgreSQL event journal with checkpoints and replay.
- Persistent order state machine (`orders`, `order_transitions`, `fills`).
- Exchange adapter interface; Delta adapter with an error taxonomy and timeouts.
- Protective-order verification and recovery (standalone stop, then flatten).
- Risk circuit breakers, worst-case daily loss budget, submission-time trade counting, UTC day roll-over.
- Fault-injecting simulated venue; paper broker on live order books.
- Nine end-to-end failure scenarios, run on SQLite and PostgreSQL.
- Research: deterministic fill model, exhaustion-reversion and regime-filter strategies, IS/OOS, walk-forward, cost sensitivity, random baselines, versioned reports, session reports.
- Observability: JSON logs, Prometheus metrics and alerts, Grafana dashboard, control room, authenticated halt/resume with audit trail.
- CI (lint, format, multi-Python tests, PostgreSQL, replay, pip-audit, build), release workflow, Dependabot, Docker Compose stack.

### Changed
- `EXEC_MODE=dry_run` (instant fills at the signal price) is replaced by `paper`; `dry_run` remains an alias.
- Production trading requires `LIVE_TRADING_ACKNOWLEDGED=true`.
- The package is installable (`pip install -e .`) and lives in `signal_bot/`.
