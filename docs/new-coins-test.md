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
