"""Portfolio rules shared by live trading and the research portfolio simulator."""

from __future__ import annotations

import math
import tomllib

import numpy as np
import pandas as pd
import pytest

from signal_bot.risk.portfolio import (
    Candidate,
    ContractSpec,
    OpenPosition,
    PortfolioLimits,
    PortfolioState,
    admit,
    correlated_risk,
    exposure_summary,
    rank,
    return_correlations,
)

CV1 = ContractSpec(1.0)


def cand(sym, side="long", entry=100.0, stop=95.0, strength=1.0, spec=CV1):
    return Candidate(sym, side, entry, stop, strength, spec)


def state(equity=10_000.0, peak=None, positions=(), corr=None):
    return PortfolioState(equity, peak or equity, tuple(positions), corr or {})


def test_risk_is_a_fraction_of_shared_equity_in_whole_contracts():
    [a] = admit(state(10_000), [cand("A", entry=100, stop=95)], PortfolioLimits())
    # 0.5% of 10k = $50 at $5/unit = 10 units
    assert a.accepted and a.contracts == 10 and a.risk_amount == pytest.approx(50)
    btc = ContractSpec(0.001)
    [b] = admit(
        state(10_000), [cand("BTC", entry=65_000, stop=63_700, spec=btc)], PortfolioLimits()
    )
    # $50 / $1300 = 0.03846 BTC = 38.46 contracts of 0.001 -> 38 (rounded down)
    assert b.contracts == 38 and b.risk_amount == pytest.approx(38 * 0.001 * 1300)


def test_a_position_smaller_than_one_contract_is_refused():
    doge = ContractSpec(100.0)  # Delta DOGEUSD: 100 DOGE per contract
    [a] = admit(state(1_000), [cand("DOGE", entry=0.1, stop=0.095, spec=doge)], PortfolioLimits())
    # $5 risk / $0.005 = 1000 DOGE = 10 contracts
    assert a.accepted and a.contracts == 10
    [b] = admit(state(50), [cand("DOGE", entry=0.1, stop=0.095, spec=doge)], PortfolioLimits())
    assert not b.accepted and b.reason == "below_min_contract"  # $0.25 risk = 50 DOGE


def test_venue_position_limit_caps_the_size():
    capped = ContractSpec(1.0, max_contracts=3)
    [a] = admit(state(10_000), [cand("A", spec=capped)], PortfolioLimits())
    assert a.contracts == 3


def test_simultaneous_entries_are_ranked_and_capped_per_bar():
    cands = [
        cand("C", strength=0.5),
        cand("A", strength=2.0),
        cand("B", strength=2.0),
        cand("D", strength=0.1),
    ]
    assert [c.symbol for c in rank(cands)] == ["A", "B", "C", "D"]
    limits = PortfolioLimits(max_entries_per_bar=2, max_correlated_risk=1.0)
    out = admit(state(), cands, limits)
    assert [(a.candidate.symbol, a.accepted, a.reason) for a in out] == [
        ("A", True, None),
        ("B", True, None),
        ("C", False, "max_entries_per_bar"),
        ("D", False, "max_entries_per_bar"),
    ]


def test_one_position_per_symbol_and_a_position_cap():
    pos = [OpenPosition("A", "long", 10, 100, 100, 95)]
    [a] = admit(state(positions=pos), [cand("A")], PortfolioLimits())
    assert a.reason == "symbol_exposed"
    full = [OpenPosition(f"S{i}", "long", 1, 100, 100, 99) for i in range(6)]
    [b] = admit(state(positions=full, corr=_zero_corr(7)), [cand("NEW")], PortfolioLimits())
    assert b.reason == "max_positions"


def _zero_corr(n):
    names = [f"S{i}" for i in range(n - 1)] + ["NEW", "A", "B", "C", "D", "E"]
    return {(a, b): 0.0 for i, a in enumerate(names) for b in names[i + 1 :]}


def test_total_open_risk_is_capped_using_current_stops():
    # 5 open positions with $60 each to their stops = $300 (3% of 10k): no room left
    pos = [OpenPosition(f"S{i}", "long", 12, 100, 100, 95) for i in range(5)]
    [a] = admit(state(positions=pos, corr=_zero_corr(6)), [cand("NEW")], PortfolioLimits())
    assert a.reason == "max_open_risk"
    # risk is measured from the mark to the CURRENT stop: trailed-up stops free budget
    trailed = [OpenPosition(f"S{i}", "long", 12, 100, 120, 118) for i in range(5)]
    [b] = admit(state(positions=trailed, corr=_zero_corr(6)), [cand("NEW")], PortfolioLimits())
    assert b.accepted  # 5 x $24 + $50 = $170 <= $300


def test_correlated_same_side_risk_is_limited_and_hedges_offset():
    syms = ["A", "B", "C", "D", "E"]
    corr = {(a, b): 0.7 for i, a in enumerate(syms) for b in syms[i + 1 :]}
    limits = PortfolioLimits(max_entries_per_bar=10, max_open_risk=1.0)
    out = admit(state(corr=corr), [cand(s, strength=5 - i) for i, s in enumerate(syms)], limits)
    # r * sqrt(k + k(k-1) rho) with r = 0.5%: k=4 -> 1.76% <= 2%, k=5 -> 2.18% > 2%
    assert [a.accepted for a in out] == [True, True, True, True, False]
    assert out[-1].reason == "correlated_risk"
    # the fifth as a SHORT partly offsets the longs and is allowed
    out = admit(
        state(corr=corr),
        [cand(s, strength=5 - i) for i, s in enumerate(syms[:4])]
        + [cand("E", side="short", stop=105, strength=0)],
        limits,
    )
    assert all(a.accepted for a in out)


def test_unknown_correlations_are_treated_as_perfect():
    st = state()
    assert correlated_risk(st, [("A", 50.0), ("B", 50.0)]) == pytest.approx(100.0)
    st = state(corr={("A", "B"): 0.0})
    assert correlated_risk(st, [("A", 50.0), ("B", 50.0)]) == pytest.approx(math.sqrt(2) * 50)


def test_gross_leverage_cap():
    # tight 0.25% stop: $50 risk -> $20k notional = 2x; a second one would make 4x > 3x
    limits = PortfolioLimits(max_correlated_risk=1.0)
    out = admit(
        state(corr={("A", "B"): 0.0}),
        [cand("A", stop=99.75, strength=2), cand("B", stop=99.75)],
        limits,
    )
    assert out[0].accepted and out[1].reason == "max_gross_leverage"


def test_drawdown_halves_risk_then_stops_entries():
    limits = PortfolioLimits()
    [a] = admit(state(9_000, peak=10_000), [cand("A")], limits)  # 10% drawdown
    assert a.accepted and a.risk_fraction == pytest.approx(0.0025)
    [b] = admit(state(8_000, peak=10_000), [cand("A")], limits)  # 20%
    assert not b.accepted and b.reason.startswith("portfolio_drawdown_halt")
    summary = exposure_summary(state(8_000, peak=10_000), limits)
    assert summary["entries_allowed"] is False and summary["drawdown_pct"] == pytest.approx(20)


def test_cooling_off_pause_after_a_losing_streak():
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
    lim = PortfolioLimits(loss_pause_after=5, loss_pause_hours=48)

    def st(streak, hours_since_last_loss):
        return PortfolioState(
            10_000, 10_000, (), {}, streak, now - timedelta(hours=hours_since_last_loss), now
        )

    # 5 losses in a row, the last 10 hours ago: every candidate is refused
    out = admit(st(5, 10), [cand("A"), cand("B")], lim)
    assert not any(a.accepted for a in out)
    assert all(a.reason.startswith("loss_streak_pause:5") for a in out)
    summary = exposure_summary(st(5, 10), lim)
    assert summary["entries_allowed"] is False and summary["loss_pause_until"]
    # the pause ends 48 hours after the last loss
    [a] = admit(st(5, 48.5), [cand("A")], lim)
    assert a.accepted
    # 4 losses is not enough; a longer streak pauses from its latest loss
    assert admit(st(4, 1), [cand("A")], lim)[0].accepted
    assert not admit(st(7, 47), [cand("A")], lim)[0].accepted
    # off by default (the main and second bots)
    assert admit(st(9, 1), [cand("A")], PortfolioLimits())[0].accepted
    assert exposure_summary(st(9, 1), PortfolioLimits())["loss_pause_until"] is None


def test_a_stop_beyond_half_the_liquidation_distance_is_refused():
    # 5x isolated margin liquidates near a 20% move; stops beyond 10% are refused
    [a] = admit(state(), [cand("A", entry=100, stop=89)], PortfolioLimits(position_leverage=5))
    assert a.reason == "stop_beyond_margin_buffer"


def test_return_correlations_are_causal_and_need_enough_overlap():
    idx = pd.date_range("2025-01-01", periods=300, freq="4h", tz="UTC")
    rng = np.random.default_rng(1)
    base = np.cumsum(rng.normal(0, 0.01, 300))
    a = pd.Series(100 * np.exp(base), index=idx)
    b = pd.Series(100 * np.exp(base + rng.normal(0, 0.002, 300)), index=idx)
    c = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))), index=idx)
    corr = return_correlations({"A": a, "B": b, "C": c}, lookback=180, min_bars=60)
    assert corr[("A", "B")] > 0.9 and abs(corr[("A", "C")]) < 0.3
    short = return_correlations({"A": a.iloc[:30], "B": b.iloc[:30]}, 180, 60)
    assert short == {}  # too little overlap: treated as 1 by the rules


@pytest.mark.parametrize(
    "name",
    [
        "trend_portfolio",
        "trend_portfolio_tp15",
        "trend_portfolio_tp15_pause",
        "trend_portfolio_tp15_pause_h",
        "trend_portfolio_1pct",
    ],
)
def test_portfolio_config_runs_the_frozen_pre_registered_signal(name):
    with open(f"signal_bot/research/strategies/{name}.toml", "rb") as fh:
        portfolio = tomllib.load(fh)
    with open(portfolio["signal_config"], "rb") as fh:
        signal = tomllib.load(fh)
    assert portfolio["params"] == signal["params"]
    assert portfolio["strategy"] == signal["strategy"] == "trend_breakout"
    PortfolioLimits.from_mapping(portfolio["portfolio"])  # every key is a real limit
    assert set(portfolio["portfolio"]) <= set(PortfolioLimits().to_dict())


def test_one_percent_config_doubles_every_account_rule_and_nothing_else():
    def load(name):
        with open(f"signal_bot/research/strategies/{name}.toml", "rb") as fh:
            return tomllib.load(fh)

    base, double = load("trend_portfolio"), load("trend_portfolio_1pct")
    doubled = ("risk_per_trade", "max_open_risk", "max_correlated_risk")
    doubled += ("drawdown_reduce", "drawdown_halt")
    for key, value in base["portfolio"].items():
        expected = value * 2 if key in doubled else value
        assert double["portfolio"][key] == pytest.approx(expected), key
    assert double["params"] == base["params"] and double["universe"] == base["universe"]
    assert double["costs"] == base["costs"]


def test_idea_h_config_doubles_the_third_bot_and_adds_only_the_sizing_rules():
    def load(name):
        with open(f"signal_bot/research/strategies/{name}.toml", "rb") as fh:
            return tomllib.load(fh)

    base, h = load("trend_portfolio_tp15_pause"), load("trend_portfolio_tp15_pause_h")
    doubled = ("risk_per_trade", "max_open_risk", "max_correlated_risk")
    doubled += ("drawdown_reduce", "drawdown_halt")
    for key, value in base["portfolio"].items():
        expected = value * 2 if key in doubled else 4 if key == "max_entries_per_bar" else value
        assert h["portfolio"][key] == pytest.approx(expected), key
    added = set(h["portfolio"]) - set(base["portfolio"])
    assert added == {
        "soft_sizing",
        "soft_strength_low",
        "soft_strength_high",
        "soft_risk_min",
        "soft_risk_max",
        "share_open_risk",
        "min_breakout_strength",
    }
    assert h["portfolio"]["soft_sizing"] is True and h["portfolio"]["share_open_risk"] is True
    # weak breakouts are taken at the soft-sizing floor, not skipped (skip reverted 20 Dec 2026)
    assert h["portfolio"]["min_breakout_strength"] == 0.0
    assert h["portfolio"]["soft_strength_low"] == 0.32
    assert h["params"] == base["params"] and h["universe"] == base["universe"]
    assert h["costs"] == base["costs"] and h["signal_config"] == base["signal_config"]
    assert h["sizing"]["initial_equity"] == 5000.0


H = dict(soft_sizing=True, share_open_risk=True, max_correlated_risk=1.0)


def test_new_sizing_rules_are_off_by_default_and_change_nothing():
    limits = PortfolioLimits(max_correlated_risk=1.0)
    assert not limits.soft_sizing and not limits.share_open_risk
    pos = [OpenPosition(f"S{i}", "long", 10, 100, 100, 95) for i in range(4)]
    cands = [cand(f"N{i}", strength=s) for i, s in enumerate((0.1, 0.5, 1.0, 2.0))]
    assert limits.min_breakout_strength == 0
    explicit = PortfolioLimits(
        max_correlated_risk=1.0,
        soft_sizing=False,
        share_open_risk=False,
        soft_risk_max=9.0,
        min_breakout_strength=0.0,
    )
    for st in (state(), state(positions=pos, corr=_zero_corr(8))):
        assert admit(st, cands, limits) == admit(st, cands, explicit)


def test_soft_sizing_scales_risk_with_breakout_strength():
    from signal_bot.risk.portfolio import risk_multiplier

    limits = PortfolioLimits(soft_sizing=True)
    assert risk_multiplier(limits, 0.0) == pytest.approx(0.5)
    assert risk_multiplier(limits, 0.32) == pytest.approx(0.5)
    assert risk_multiplier(limits, 0.72) == pytest.approx(1.0)  # halfway
    assert risk_multiplier(limits, 1.12) == pytest.approx(1.5)
    assert risk_multiplier(limits, 5.0) == pytest.approx(1.5)
    assert risk_multiplier(PortfolioLimits(), 5.0) == 1.0  # off
    # 0.5% base on $10k at $5 a unit: weak 0.25% -> 5 units, strong 0.75% -> 15 units
    lim = PortfolioLimits(soft_sizing=True, max_correlated_risk=1.0)
    weak, strong = admit(state(), [cand("W", strength=0.1), cand("S", strength=2.0)], lim)[::-1]
    assert (weak.candidate.symbol, weak.contracts) == ("W", 5)
    assert (strong.candidate.symbol, strong.contracts) == ("S", 15)
    assert strong.risk_fraction == pytest.approx(0.0075)


def test_proportional_sharing_shrinks_a_crowded_bar_instead_of_refusing():
    # $10k, 3% open-risk cap = $300; $200 already at risk leaves $100 of room.
    pos = [OpenPosition(f"S{i}", "long", 10, 100, 100, 95) for i in range(4)]
    st = state(positions=pos, corr=_zero_corr(8))
    cands = [cand("A", strength=2.0), cand("B", strength=2.0)]  # each asks 0.75% = $75
    flat = admit(st, cands, PortfolioLimits(soft_sizing=True, max_correlated_risk=1.0))
    # without sharing the first fits ($75) and the second is refused
    assert [(a.accepted, a.reason) for a in flat] == [(True, None), (False, "max_open_risk")]
    shared = admit(st, cands, PortfolioLimits(**H))
    # with sharing both are scaled by 100/150: $50 each = 10 units, total exactly the cap
    assert [(a.accepted, a.contracts) for a in shared] == [(True, 10), (True, 10)]
    assert sum(a.risk_amount for a in shared) == pytest.approx(100)
    assert shared[0].risk_fraction == pytest.approx(0.0075 * 100 / 150)


def test_proportional_sharing_counts_only_the_bars_takeable_trades():
    # 2 entries allowed per bar: the third candidate does not dilute the first two
    lim = PortfolioLimits(**H, max_entries_per_bar=2, max_open_risk=0.01)
    out = admit(state(), [cand(s, strength=0.72) for s in "ABC"], lim)  # 0.5% each asked
    assert [(a.candidate.symbol, a.accepted, a.contracts, a.reason) for a in out] == [
        ("A", True, 10, None),
        ("B", True, 10, None),
        ("C", False, 0, "max_entries_per_bar"),
    ]
    # a coin already held is not counted, and a full book shares nothing
    held = [OpenPosition("A", "long", 10, 100, 100, 95)]
    out = admit(state(positions=held, corr=_zero_corr(3)), [cand("A"), cand("B")], lim)
    assert out[0].reason == "symbol_exposed" and out[1].accepted


def test_presized_rechecks_keep_their_size_under_the_new_rules():
    pos = [OpenPosition(f"S{i}", "long", 10, 100, 100, 95) for i in range(4)]
    st = state(positions=pos, corr=_zero_corr(8))
    c = Candidate("A", "long", 100.0, 95.0, 0.0, CV1, fixed_contracts=10)
    [a] = admit(st, [c], PortfolioLimits(**H))
    assert a.accepted and a.contracts == 10 and a.risk_amount == pytest.approx(50)


def test_operator_risk_cap_bounds_the_largest_soft_sized_trade():
    from signal_bot.risk.portfolio import apply_operator_caps

    soft = PortfolioLimits(risk_per_trade=0.01, soft_sizing=True)
    # a 1.5% cap fits 1% x 1.5 exactly: unchanged
    assert apply_operator_caps(soft, {"risk_pct_per_trade": 1.5}) == soft
    # a 1% cap lowers the base so that the biggest trade risks 1%
    capped = apply_operator_caps(soft, {"risk_pct_per_trade": 1.0})
    assert capped.risk_per_trade == pytest.approx(0.01 / 1.5)
    # flat sizing keeps the old meaning
    flat = PortfolioLimits(risk_per_trade=0.01)
    assert apply_operator_caps(flat, {"risk_pct_per_trade": 1.0}) == flat


def test_governor_defaults_follow_the_portfolio_and_keep_stricter_operator_caps():
    from signal_bot.risk.portfolio import governor_defaults

    limits = PortfolioLimits()
    d = governor_defaults(limits, {})
    assert d == {
        "max_concurrent_positions": 6,
        "daily_loss_limit_r": pytest.approx(-6.0),
        "max_trades_per_day": 18,
        "max_consecutive_losses": 15,
    }
    # an operator who set MAX_CONCURRENT_POSITIONS=1 and DAILY_LOSS_LIMIT_R=-2 keeps them
    d = governor_defaults(
        limits, {"max_concurrent_positions": 1, "daily_loss_limit_r": -2.0, "log_level": "INFO"}
    )
    assert d["max_concurrent_positions"] == 1 and d["daily_loss_limit_r"] == -2.0
    # a looser explicit value cannot exceed the researched portfolio
    assert (
        governor_defaults(limits, {"max_concurrent_positions": 20})["max_concurrent_positions"] == 6
    )


def test_operator_caps_only_tighten_the_researched_limits():
    from signal_bot.risk.portfolio import apply_operator_caps

    limits = PortfolioLimits()
    capped = apply_operator_caps(
        limits, {"risk_pct_per_trade": 0.25, "max_concurrent_positions": 1}
    )
    assert capped.risk_per_trade == pytest.approx(0.0025) and capped.max_positions == 1
    loose = apply_operator_caps(limits, {"risk_pct_per_trade": 1.0, "max_concurrent_positions": 9})
    assert loose == limits
    assert apply_operator_caps(limits, {}) == limits  # unset settings never apply


def test_weak_breakouts_are_skipped_and_take_no_slot_or_share():
    lim = PortfolioLimits(**H, min_breakout_strength=0.32, max_entries_per_bar=2)
    cands = [cand("W", strength=0.31), cand("A", strength=0.32), cand("B", strength=1.5)]
    out = {a.candidate.symbol: a for a in admit(state(), cands, lim)}
    assert out["W"].accepted is False and out["W"].reason == "weak_breakout"
    assert out["A"].accepted and out["B"].accepted  # 0.32 itself is kept; W used no slot
    # without the rule W is taken at the 0.5x floor
    plain = {
        a.candidate.symbol: a
        for a in admit(state(), cands, PortfolioLimits(**H, max_entries_per_bar=3))
    }
    assert plain["W"].accepted and plain["W"].risk_fraction == pytest.approx(0.0025)
    # the strong trades are sized as if the weak one never existed
    alone = {
        a.candidate.symbol: a
        for a in admit(state(), cands[1:], PortfolioLimits(**H, max_entries_per_bar=2))
    }
    assert out["A"].contracts == alone["A"].contracts and out["B"].contracts == alone["B"].contracts


def test_a_halt_or_pause_still_refuses_weak_breakouts_for_that_reason():
    lim = PortfolioLimits(**H, min_breakout_strength=0.32)
    (a,) = admit(state(equity=7000.0, peak=10000.0), [cand("W", strength=0.1)], lim)
    assert a.reason.startswith("portfolio_drawdown_halt")


@pytest.mark.parametrize(
    "name",
    [
        "trend_portfolio",
        "trend_portfolio_1pct",
        "trend_portfolio_tp15",
        "trend_portfolio_tp15_pause",
        "trend_portfolio_tp15_pause_h",
    ],
)
def test_portfolio_configs_use_delta_india_specs_and_fees_for_every_coin(name):
    """Real money trades on Delta Exchange India (decided 20 Dec 2026)."""
    from signal_bot.research.portfolio import load_universe

    with open(f"signal_bot/research/strategies/{name}.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    assert cfg["universe"]["venue"] == "delta_india"
    assert cfg["universe"]["contracts"].endswith("delta_universe.json")
    universe = load_universe(cfg["universe"]["contracts"])
    assert set(cfg["universe"]["symbols"]) <= set(universe)
    for s in cfg["universe"]["symbols"]:
        assert universe[s].spec.contract_value > 0 and universe[s].listed_at is not None
    # Delta's 0.05% taker and 0.02% maker fees carry 18% GST
    assert cfg["costs"]["taker_fee"] == pytest.approx(0.0005 * 1.18)
    assert cfg["costs"]["maker_fee"] == pytest.approx(0.0002 * 1.18)


def test_binance_contract_specs_are_kept_for_every_coin():
    from signal_bot.research.portfolio import load_universe

    with open("signal_bot/research/strategies/trend_portfolio.toml", "rb") as fh:
        symbols = tomllib.load(fh)["universe"]["symbols"]
    universe = load_universe("signal_bot/research/binance_universe.json")
    for s in symbols:
        assert universe[s].spec.contract_value > 0 and universe[s].listed_at is not None
