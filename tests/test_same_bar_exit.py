"""When one 4h bar touches both the stop and the target, finer candles decide which came first."""

from __future__ import annotations

import pandas as pd

from signal_bot.research.fill_model import CostModel, Intent, _Bars, open_trade, step_trade

T0 = pd.Timestamp("2026-08-22 00:00", tz="UTC")
ZERO = CostModel(taker_fee=0, maker_fee=0, half_spread_bps=0, impact_coef=0, funding_rate_8h=0)


def frame(rows, start, step):
    idx = pd.date_range(start, periods=len(rows), freq=step, tz="UTC")
    f = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)
    f["volume"] = 1e9
    f["quote_volume"] = 1e12
    return f


# signal bar, then the entry bar that touches both the stop (95) and the target (107.5)
FOUR_H = frame([[100, 101, 99, 100], [100, 108, 94, 100], [100, 101, 99, 100]], T0, "4h")


def run(finer, side="long", bars=FOUR_H):
    b = _Bars.of(bars, finer)
    stop, tp = (95.0, 107.5) if side == "long" else (105.0, 92.5)
    it = Intent(bar=0, side=side, entry=100.0, stop=stop, take_profit=tp, max_hold_bars=10)
    trade, ot = open_trade(b, 0, it, 1.0, ZERO, "TESTUSDT")
    k = ot.j
    while not step_trade(ot, b, k, ZERO):
        k += 1
    return trade


def hourly(rows):
    return frame(rows, T0 + pd.Timedelta(hours=4), "1h")


def test_hourly_candles_show_the_target_first():
    h = hourly([[100, 103, 99, 102], [102, 108, 101, 106], [106, 106, 94, 95], [95, 100, 95, 100]])
    t = run(lambda s, e: [("1h", h)])
    assert t.exit_reason == "tp" and t.exit_price == 107.5
    assert t.extra["same_bar_exit"]["first"] == "target" and t.extra["same_bar_exit"]["by"] == "1h"


def test_hourly_candles_show_the_stop_first():
    h = hourly([[100, 101, 94, 96], [96, 108, 95, 106], [106, 106, 100, 101], [101, 101, 100, 100]])
    t = run(lambda s, e: [("1h", h)])
    assert t.exit_reason == "sl" and t.exit_price == 95.0
    assert t.extra["same_bar_exit"] == {"bar": str(FOUR_H.index[1]), "first": "stop", "by": "1h"}


def test_five_minute_candles_split_an_hour_that_touched_both():
    h = hourly([[100, 108, 94, 100], [100, 101, 99, 100], [100, 101, 99, 100], [100, 101, 99, 100]])
    m = frame(
        [[100, 101, 99, 100]] * 3
        + [[100, 108, 100, 107]]
        + [[107, 107, 94, 95]]
        + [[95, 96, 95, 96]] * 7,
        T0 + pd.Timedelta(hours=4),
        "5min",
    )
    t = run(
        lambda s, e: [
            ("1h", h[(h.index >= s) & (h.index < e)]),
            ("5m", m[(m.index >= s) & (m.index < e)]),
        ]
    )
    assert t.exit_reason == "tp"
    assert t.extra["same_bar_exit"]["by"] == "5m"


def test_still_ambiguous_at_the_finest_candle_assumes_the_stop_and_flags_it():
    h = hourly([[100, 108, 94, 100], [100, 101, 99, 100], [100, 101, 99, 100], [100, 101, 99, 100]])
    t = run(lambda s, e: [("1h", h[(h.index >= s) & (h.index < e)])])
    assert t.exit_reason == "sl"
    assert (
        t.extra["same_bar_exit"]["first"] == "stop"
        and t.extra["same_bar_exit"]["ambiguous"] == "1h"
    )


def test_no_finer_data_assumes_the_stop_and_flags_it():
    t = run(None)
    assert t.exit_reason == "sl"
    assert t.extra["same_bar_exit"]["ambiguous"] == "4h"


def test_short_mirror():
    h = hourly([[100, 101, 92, 93], [93, 106, 93, 104], [104, 104, 100, 101], [101, 101, 100, 100]])
    bars = frame([[100, 101, 99, 100], [100, 106, 92, 100], [100, 101, 99, 100]], T0, "4h")
    t = run(lambda s, e: [("1h", h)], side="short", bars=bars)
    assert t.exit_reason == "tp" and t.extra["same_bar_exit"]["first"] == "target"


def test_a_bar_that_touches_only_one_level_is_not_checked():
    bars = frame([[100, 101, 99, 100], [100, 108, 99, 100], [100, 101, 99, 100]], T0, "4h")
    t = run(lambda s, e: (_ for _ in ()).throw(AssertionError("not needed")), bars=bars)
    assert t.exit_reason == "tp" and "same_bar_exit" not in t.extra
