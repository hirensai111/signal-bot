# Out-of-sample test on new coins (pre-registered 8 Dec 2026)

Every choice in the trend breakout was made on the same 11 coins (BTC, ETH, SOL, XRP,
DOGE, BNB, ADA, LINK, LTC, AVAX, DOT). This test runs the strategy, unchanged, on coins
that were never used in any research run. The coin list and the pass rules below are
committed before the first run, so the results can't shape them.

## Coins

Chosen by size, history and coin type only, without looking at any chart. Each one is a
Binance USD-M perpetual that is trading today, under the same name for its whole history.

* **Group A (the test), listed on Binance futures 2019 to 2021:** BCH, TRX, ETC, XLM,
  ATOM, NEAR, FIL, UNI, AAVE, HBAR, ICP, 1000SHIB.
* **Group B (reported separately, not part of the verdict), listed 2022 to 2023:** APT,
  OP, ARB, SUI, 1000PEPE. Fewer years, and the first months after a listing are unusual.
* **Left out:** renamed or migrated coins (MATIC to POL, FTM to S, MKR to SKY) and TON
  (status "SETTLING" on Binance futures on 8 Dec 2026, so it is being removed).

Contract sizes and listing dates for the new coins come from Binance's public
`exchangeInfo` and are frozen in `signal_bot/research/new_coins_universe.json`. The
original 11 keep their Delta specs.

## Method

* Data: Binance USD-M 1h candles from data.binance.vision, Jan 2021 (or the first full
  month after listing) to Nov 2026, built into 4h candles as usual.
* Strategy: trend breakout 0.2.0 exactly as in `trend_portfolio_1pct.toml` (55-bar
  breakout, EMA 200, 1.5x volume, 2 ATR stop, 3 ATR stepped trail, 180-bar limit), with the
  standard cost model. Smaller coins pay more through the size-dependent price impact.
* View 1, each coin alone: every signal taken on its own account, R per trade after costs.
  Also run with the +1.5R target exit (`trend_portfolio_tp15_pause.toml`) for information.
* View 2, one shared account: the three paper bots (main 1%, third bot 1% with rules
  doubled, Pause + H) on the 11 coins, on 11 + Group A, and on 11 + Group A + Group B,
  every coin treated as listed from its first candle. Also main and third at the official
  0.5%.
* Periods reported: Jan 2021 to Sep 2025, Oct 2025 to Sep 2026, Oct to Nov 2026, and the
  whole span.

## Pass rules

Measured on **Group A, main exit, each coin alone, 1 Jan 2021 to 1 Dec 2026**:

1. Average after costs of at least **+0.05R per trade**, pooled over all Group A trades.
2. At least **8 of the 12 coins** positive in total R.
3. Average still **above 0R at 1.5x costs**.

All three pass: the edge carries over to coins it was never fitted on. Any one fails: it
doesn't, and the result on the original 11 is likely to be partly luck.

**Adding coins to the bots** needs the pass above and, on the shared account with the main
bot at 1%, 11 + Group A must beat the 11 coins alone in both Jan 2021 to Sep 2025 and
Oct 2025 to Sep 2026, with a worst drop no more than 5 points deeper. The +1.5R bots are
reported but don't decide this.

## Caveats known in advance

* These coins mostly move with BTC, so this is new data but not a new kind of market. It
  tests whether the entry rules generalise across coins, not across market regimes.
* Trades on different coins at the same time are related, so confidence ranges that treat
  every trade as independent are too narrow.
* For live trading, a coin also has to exist on the exchange in use.

Run with `python scripts/research_new_coins.py`. Results are added below after the run.

## Results (run 8 Dec 2026)

Full output: `docs/reports/new-coins-test.json`. Data for every coin ran to 30 Nov 2026;
HBAR, ICP and 1000SHIB start at their first full month on Binance (Apr, Aug and Jun 2021).

### Verdict: fails. The edge is much weaker on unseen coins

| Rule (Group A, main exit, each coin alone) | Result | |
|---|---|---|
| 1. Average at least +0.05R per trade | +0.030R (95% range -0.032 to +0.092), 2,272 trades | Fail |
| 2. At least 8 of 12 coins positive | 8 of 12 | Pass, just |
| 3. Average above 0R at 1.5x costs | +0.016R | Pass |

Adding coins to the bots: also fails. With the main bot at 1%, 11 + Group A made less than
the 11 coins in both periods and its worst drop was 5.5 points deeper.

### Each coin alone, R per trade after costs

| Coins | Jan 2021 to Sep 2025 | Oct 2025 to Sep 2026 | Oct to Nov 2026 | Whole span | Coins positive |
|---|---|---|---|---|---|
| Original 11, main exit | +0.072 | +0.104 | +0.075 | **+0.077** | 9 / 11 |
| Group A, main exit | +0.012 | +0.159 | -0.228 | **+0.030** | 8 / 12 |
| Group B, main exit | +0.081 | +0.409 | -0.135 | +0.150 | 4 / 5 |
| Original 11, +1.5R target | +0.071 | +0.000 | -0.078 | +0.054 | 8 / 11 |
| Group A, +1.5R target | +0.010 | +0.030 | -0.104 | +0.010 | 7 / 12 |
| Group B, +1.5R target | +0.040 | +0.227 | +0.073 | +0.089 | 5 / 5 |

Group A coin by coin, main exit (trades, average R, total R): BCH 189 +0.08 +15, TRX 187
+0.08 +14, ETC 190 +0.10 +18, XLM 203 -0.07 -14, ATOM 188 -0.05 -9, NEAR 204 -0.02 -5, FIL
184 +0.15 +28, UNI 197 +0.04 +8, AAVE 200 -0.07 -13, HBAR 189 +0.02 +4, ICP 154 +0.03 +4,
1000SHIB 187 +0.10 +19.

### One shared account, Jan 2021 to Nov 2026, every coin treated as listed

Corrected on 8 Dec 2026. The first run gave the third bot and Pause + H the main bot's
exits: `run_portfolio` cached each coin's decisions under a key without the strategy
settings, and this script shares one cache across bots, so the +1.5R target configs reused
the trailing-stop decisions. The key now includes the settings (with a test), and the rows
below are from the rerun. The main bot rows, the coin-by-coin view and the verdict were
not affected.

| Bot | 11 coins | 11 + A | 11 + A + B |
|---|---|---|---|
| Main 0.5% | +78.8%, worst -16.7% | +2.1%, halted at -20% in May 2023 | +2.0%, halted May 2023 |
| Third 0.5% | +134.5%, -15.2% | -8.5%, halted at -20% in Jun 2023 | -9.1%, halted Jun 2023 |
| Main 1% | +164.4%, -34.8% | -5.8%, halted at -40% in Jun 2023 | -6.6%, halted Jun 2023 |
| Third 1%, rules doubled | +402.8%, -29.3% | -16.0%, halted at -40% in Dec 2023 | -15.5%, halted Mar 2024 |
| Pause + H | +759.8%, -28.9% | +21.8%, halted at -40% in May 2024 | +113.1%, halted Oct 2026 |

The Pause + H rows are the config as it was on 8 Dec 2026, before it started skipping
breakouts under 0.32 ATR, and use the old stop-first rule for a candle that touches both the
stop and the target. On the 11 coins, Jan 2021 to Sep 2025 matches the official reports: third bot at 0.5%
+121.5%, at 1% with rules doubled +367.9%, Pause + H +587.4% (on $5,000).

The simulator's halt is permanent, so a halted run stops trading; live, the bot would be
checked and restarted. The drops before each halt are real: no single trade was abnormal
(worst -1.35R), the extra coins filled the six slots with more weak trades through the
2022 to 2024 chop.

### What it means

* The entry rules have a much smaller edge on coins they were never tuned on. Over Jan 2021
  to Sep 2025 Group A averaged +0.012R per trade, about zero. Part of the original 11
  coins' result is likely selection luck, and expectations for live trading should be
  closer to the lower figure.
* Group A did well in Oct 2025 to Sep 2026 (+0.159R) and badly in Oct to Nov 2026, so the
  edge, where it exists, comes and goes with the market rather than with the coin.
* Group B looked good (+0.150R), but it is five coins with two to three years of history,
  mostly falling markets after listing, and it was set aside before the run as not part of
  the verdict.
* Adding coins is clearly harmful for every bot: more signals compete for the same six
  slots and risk caps, and the extra trades are weaker. With Group A added, all five
  versions hit their drawdown halt; on the shared accounts the third bot and Pause + H
  lost about -0.04R to -0.08R per Group A trade.
* No change to the bots follows from this. The universe stays at the 11 coins.
