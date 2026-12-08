"""Portfolio-level risk: one pool of capital shared by every symbol.

Eleven single-symbol backtests, each with its own $10k, are not one executable
portfolio.  This module decides, for a batch of entry candidates that arrive at
the same bar close, which ones the shared account can take and how big each is.
It is pure and deterministic, and it is used unchanged by:

* the live trend pipeline (``signals.trend_live``) and the risk governor's
  pre-submission re-check, with equity, open positions and stops from the venue;
* the research portfolio simulator (``research.portfolio``), with the same
  inputs reconstructed bar by bar from history.

Rules, applied to candidates in rank order (strongest breakout first, then symbol):

1. **Aggregate drawdown.** Drawdown from the equity peak at or beyond
   ``drawdown_halt`` refuses every new entry; at or beyond ``drawdown_reduce``
   the per-trade risk is multiplied by ``drawdown_risk_scale``.
2. **Sizing on shared equity.** Risk per trade is ``risk_per_trade`` x current
   equity (marked to market), converted to whole venue contracts (rounded down)
   and capped by the venue's position limit.  Fewer than one contract is refused.
3. **One position per symbol**, and at most ``max_positions`` open.
4. **Total open risk.** The sum over positions of what equity loses if every stop is
   hit from the current mark (trailed stops included), plus the candidate's risk, may
   not exceed ``max_open_risk``.
5. **Correlated risk.** With signed risks r (+ long, - short) and the correlation
   matrix C of recent returns, ``sqrt(r' C r)`` may not exceed ``max_correlated_risk``.
   Five longs in assets that move together count almost as one five-times-larger
   position; a long and a short in correlated assets partly offset.  Unknown
   correlations are taken as 1 (the conservative assumption for same-side risk).
6. **Gross leverage.** Total notional may not exceed ``max_gross_leverage`` x equity.
7. **Simultaneous entries.** At most ``max_entries_per_bar`` new entries per bar close.
8. **Margin safety.** Positions are opened at ``position_leverage`` (isolated margin);
   a stop farther than half the distance to liquidation (``0.5 / position_leverage``)
   is refused, so the stop, not the liquidation engine, closes a losing trade.  With
   ``max_gross_leverage`` 3 and ``position_leverage`` 5, margin in use stays <= 60%.
9. **Cooling-off pause (optional).** After ``loss_pause_after`` losing trades in a row,
   no new entries for ``loss_pause_hours`` after the latest loss.  Off by default.
10. **Soft sizing (optional).** With ``soft_sizing``, rule 2's risk is multiplied by
   ``soft_risk_min``..``soft_risk_max`` according to the breakout strength.  Off by default.
11. **Proportional sharing (optional).** With ``share_open_risk``, a bar whose strongest
   candidates ask for more than the open-risk room left has every candidate scaled down
   pro rata before rules 2-8 are applied one by one.  Off by default.
12. **Minimum breakout strength (optional).** With ``min_breakout_strength`` above 0, a
   candidate that broke out by less than that many ATR is refused (``weak_breakout``)
   before rules 2-11, so it takes no slot and no share of the open-risk room.  Off (0)
   by default.

Every limit is a fraction of equity, so the rules scale with the account.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class PortfolioLimits:
    risk_per_trade: float = 0.005
    max_positions: int = 6
    max_open_risk: float = 0.03
    max_correlated_risk: float = 0.02
    max_gross_leverage: float = 3.0
    max_entries_per_bar: int = 3
    drawdown_reduce: float = 0.10
    drawdown_risk_scale: float = 0.5
    drawdown_halt: float = 0.20
    correlation_lookback_bars: int = 180  # 30 days of 4h bars
    correlation_min_bars: int = 60
    position_leverage: int = 5
    # Cooling-off pause: after this many losing trades in a row (net P&L <= 0, in the
    # order they closed), take no new entries for loss_pause_hours after the last loss.
    # 0 = off.  Open positions are unaffected; a win resets the count.
    loss_pause_after: int = 0
    loss_pause_hours: float = 0.0
    # Soft sizing (off by default): each trade risks risk_per_trade x a multiplier set by
    # its breakout strength (ATRs beyond the channel): soft_risk_min at or below
    # soft_strength_low, soft_risk_max at or above soft_strength_high, linear in between.
    soft_sizing: bool = False
    soft_strength_low: float = 0.32
    soft_strength_high: float = 1.12
    soft_risk_min: float = 0.5
    soft_risk_max: float = 1.5
    # Proportional sharing (off by default): when the strongest candidates of one bar
    # close (as many as max_entries_per_bar and the free position slots allow) ask for
    # more risk than is left under max_open_risk, every candidate of that bar is scaled
    # down by (room left / risk asked) instead of the weakest being refused.
    share_open_risk: bool = False
    # Minimum breakout strength (off at 0): candidates that broke out by less than this many
    # ATR beyond the channel are refused before anything else is decided for the bar.
    min_breakout_strength: float = 0.0

    @classmethod
    def from_mapping(cls, cfg: Mapping[str, Any] | None) -> PortfolioLimits:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (cfg or {}).items() if k in names})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ContractSpec:
    """What the venue lets us trade: contract size and position limit (Delta products)."""

    contract_value: float  # base units per contract
    max_contracts: float | None = None  # venue position_size_limit


@dataclass(frozen=True)
class OpenPosition:
    symbol: str
    side: str  # "long" | "short"
    qty: float  # base units (contracts x contract value)
    entry: float
    mark: float
    stop: float

    @property
    def sign(self) -> float:
        return 1.0 if self.side == "long" else -1.0

    @property
    def risk(self) -> float:
        """What equity loses from the current mark if the stop is hit (never negative).

        Measured from the mark, not the entry: a winner whose trailed stop is far below
        the price still has that much equity at risk.
        """
        return max(0.0, self.sign * (self.mark - self.stop)) * self.qty

    @property
    def notional(self) -> float:
        return abs(self.qty * self.mark)


@dataclass(frozen=True)
class Candidate:
    symbol: str
    side: str
    entry: float
    stop: float
    strength: float = 0.0  # higher ranks first
    spec: ContractSpec = field(default_factory=lambda: ContractSpec(1.0))
    ref: Any = None  # caller's handle (e.g. the TrendDecision)
    # Re-checking an already-sized trade (governor, just before submission): keep its size.
    fixed_contracts: float | None = None


@dataclass(frozen=True)
class PortfolioState:
    equity: float
    peak_equity: float
    positions: tuple[OpenPosition, ...] = ()
    correlations: Mapping[tuple[str, str], float] = field(default_factory=dict)
    loss_streak: int = 0  # losing trades in a row, most recent closes
    last_loss_at: datetime | None = None  # when the latest of them closed
    now: datetime | None = None  # decision time (the bar close)

    def loss_pause_until(self, limits: PortfolioLimits) -> datetime | None:
        """End of the cooling-off pause, or None when entries are not paused."""
        if (
            limits.loss_pause_after <= 0
            or self.loss_streak < limits.loss_pause_after
            or self.last_loss_at is None
            or self.now is None
        ):
            return None
        until = self.last_loss_at + timedelta(hours=limits.loss_pause_hours)
        return until if self.now < until else None

    @property
    def drawdown(self) -> float:
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, 1.0 - self.equity / self.peak_equity)


@dataclass(frozen=True)
class Admission:
    candidate: Candidate
    accepted: bool
    reason: str | None
    contracts: float = 0.0
    qty: float = 0.0  # base units
    risk_amount: float = 0.0
    risk_fraction: float = 0.0  # of equity, after any drawdown scaling
    notional: float = 0.0


def rank(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Deterministic order for simultaneous entries: strongest breakout, then symbol."""
    return sorted(candidates, key=lambda c: (-round(c.strength, 12), c.symbol, c.side))


def correlation(state: PortfolioState, a: str, b: str) -> float:
    if a == b:
        return 1.0
    value = state.correlations.get((a, b), state.correlations.get((b, a)))
    if value is None or not math.isfinite(value):
        return 1.0
    return float(value)


def correlated_risk(state: PortfolioState, legs: list[tuple[str, float]]) -> float:
    """sqrt(r' C r) for signed risks *legs* = [(symbol, +/-risk), ...]."""
    if not legs:
        return 0.0
    total = 0.0
    for sa, ra in legs:
        for sb, rb in legs:
            total += ra * rb * correlation(state, sa, sb)
    return math.sqrt(max(total, 0.0))


def risk_multiplier(limits: PortfolioLimits, strength: float) -> float:
    """Soft-sizing multiplier of ``risk_per_trade`` for a breakout *strength* (1 when off)."""
    if not limits.soft_sizing:
        return 1.0
    lo, hi = limits.soft_strength_low, limits.soft_strength_high
    x = 1.0 if hi <= lo else min(max((strength - lo) / (hi - lo), 0.0), 1.0)
    return limits.soft_risk_min + x * (limits.soft_risk_max - limits.soft_risk_min)


def _margin_ok(c: Candidate, limits: PortfolioLimits) -> bool:
    per_unit = abs(c.entry - c.stop)
    return per_unit / c.entry < 0.5 / max(limits.position_leverage, 1)


def _share(
    state: PortfolioState,
    ordered: list[Candidate],
    limits: PortfolioLimits,
    risk_fraction: float,
) -> float:
    """Proportional-sharing factor for one bar (1 when off or when everything fits)."""
    if not limits.share_open_risk:
        return 1.0
    held = {p.symbol for p in state.positions}
    eligible = [
        c
        for c in ordered
        if c.fixed_contracts is None
        and c.entry > 0
        and abs(c.entry - c.stop) > 0
        and c.symbol not in held
        and _margin_ok(c, limits)
    ]
    slots = max(0, min(limits.max_entries_per_bar, limits.max_positions - len(state.positions)))
    asked = sum(
        state.equity * risk_fraction * risk_multiplier(limits, c.strength) for c in eligible[:slots]
    )
    room = limits.max_open_risk * state.equity - sum(p.risk for p in state.positions)
    if asked <= 0 or asked <= room:
        return 1.0
    return max(room, 0.0) / asked


def admit(
    state: PortfolioState, candidates: Iterable[Candidate], limits: PortfolioLimits
) -> list[Admission]:
    """Decide a batch of candidates that share one bar close.  Pure: no side effects."""
    ordered = rank(candidates)
    out: list[Admission] = []
    equity = state.equity
    if equity <= 0:
        return [Admission(c, False, "no_equity") for c in ordered]
    dd = state.drawdown
    eps = 1e-9  # 1 - 9000/10000 is 0.0999...98 in floating point
    if dd >= limits.drawdown_halt - eps:
        return [Admission(c, False, f"portfolio_drawdown_halt:{dd:.3f}") for c in ordered]
    paused_until = state.loss_pause_until(limits)
    if paused_until is not None:
        why = f"loss_streak_pause:{state.loss_streak} until {paused_until.isoformat()}"
        return [Admission(c, False, why) for c in ordered]
    risk_fraction = limits.risk_per_trade * (
        limits.drawdown_risk_scale if dd >= limits.drawdown_reduce - eps else 1.0
    )
    weak: list[Admission] = []
    if limits.min_breakout_strength > 0:
        weak = [
            Admission(c, False, "weak_breakout")
            for c in ordered
            if c.strength < limits.min_breakout_strength
        ]
        ordered = [c for c in ordered if c.strength >= limits.min_breakout_strength]

    share = _share(state, ordered, limits, risk_fraction)
    positions = list(state.positions)
    accepted_now = 0
    for c in ordered:
        reason = None
        per_unit = abs(c.entry - c.stop)
        contracts = qty = risk = notional = 0.0
        trade_fraction = risk_fraction
        if limits.soft_sizing or limits.share_open_risk:
            trade_fraction = risk_fraction * risk_multiplier(limits, c.strength) * share
        if per_unit <= 0 or c.entry <= 0:
            reason = "invalid_stop"
        elif any(p.symbol == c.symbol for p in positions):
            reason = "symbol_exposed"
        elif accepted_now >= limits.max_entries_per_bar:
            reason = "max_entries_per_bar"
        elif len(positions) >= limits.max_positions:
            reason = "max_positions"
        if reason is None and per_unit / c.entry >= 0.5 / max(limits.position_leverage, 1):
            reason = "stop_beyond_margin_buffer"
        if reason is None:
            cv = c.spec.contract_value
            if c.fixed_contracts is not None:
                contracts = float(c.fixed_contracts)
            else:
                target_qty = equity * trade_fraction / per_unit
                contracts = math.floor(target_qty / cv + 1e-9) if cv > 0 else 0.0
            if c.spec.max_contracts is not None:
                contracts = min(contracts, math.floor(c.spec.max_contracts))
            qty = contracts * cv
            risk = qty * per_unit
            notional = qty * c.entry
            if contracts < 1:
                reason = "below_min_contract"
        if reason is None:
            open_risk = sum(p.risk for p in positions)
            if open_risk + risk > limits.max_open_risk * equity * (1 + 1e-9):
                reason = "max_open_risk"
        if reason is None:
            sign = 1.0 if c.side == "long" else -1.0
            legs = [(p.symbol, p.sign * p.risk) for p in positions] + [(c.symbol, sign * risk)]
            if correlated_risk(state, legs) > limits.max_correlated_risk * equity * (1 + 1e-9):
                reason = "correlated_risk"
        if reason is None:
            gross = sum(p.notional for p in positions) + notional
            if gross > limits.max_gross_leverage * equity * (1 + 1e-9):
                reason = "max_gross_leverage"
        if reason is not None:
            out.append(Admission(c, False, reason, risk_fraction=trade_fraction))
            continue
        out.append(
            Admission(
                c,
                True,
                None,
                contracts=contracts,
                qty=qty,
                risk_amount=risk,
                risk_fraction=trade_fraction,
                notional=notional,
            )
        )
        positions.append(OpenPosition(c.symbol, c.side, qty, c.entry, c.entry, c.stop))
        accepted_now += 1
    return out + weak


def exposure_summary(state: PortfolioState, limits: PortfolioLimits) -> dict[str, Any]:
    """Numbers the control room and the session report show."""
    equity = state.equity or 1.0
    legs = [(p.symbol, p.sign * p.risk) for p in state.positions]
    paused = state.loss_pause_until(limits)
    return {
        "equity": state.equity,
        "peak_equity": state.peak_equity,
        "drawdown_pct": round(state.drawdown * 100, 4),
        "positions": len(state.positions),
        "open_risk_pct": round(sum(p.risk for p in state.positions) / equity * 100, 4),
        "correlated_risk_pct": round(correlated_risk(state, legs) / equity * 100, 4),
        "gross_leverage": round(sum(p.notional for p in state.positions) / equity, 4),
        "net_long_notional": round(sum(p.sign * p.notional for p in state.positions), 2),
        "limits": limits.to_dict(),
        "entries_allowed": state.drawdown < limits.drawdown_halt - 1e-9 and paused is None,
        "risk_scaled": state.drawdown >= limits.drawdown_reduce - 1e-9,
        "loss_streak": state.loss_streak,
        "loss_pause_until": None if paused is None else paused.isoformat(),
    }


def log_returns(closes: Mapping[str, pd.Series]) -> pd.DataFrame:
    """Aligned (outer-joined) log returns, one column per symbol, oldest first."""
    cols = {}
    for s, series in closes.items():
        series = series.dropna()
        series = series[series > 0]
        cols[s] = np.log(series).diff()
    return pd.DataFrame(cols).sort_index()


def correlations_from_returns(window: pd.DataFrame, min_bars: int) -> dict[tuple[str, str], float]:
    """Pairwise Pearson correlation over *window* (pairs with < *min_bars* overlap omitted)."""
    corr = window.corr(min_periods=min_bars)
    out: dict[tuple[str, str], float] = {}
    names = sorted(window.columns)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            value = corr.at[a, b]
            if np.isfinite(value):
                out[(a, b)] = float(value)
    return out


def return_correlations(
    closes: Mapping[str, pd.Series], lookback: int, min_bars: int
) -> dict[tuple[str, str], float]:
    """Correlation of log returns over the last *lookback* bars of the joint timeline.

    *closes* must already be cut at the decision time (causal).  Pairs with fewer than
    *min_bars* overlapping returns are omitted, so :func:`correlation` treats them as 1.
    The research simulator applies :func:`correlations_from_returns` to the same window.
    """
    if not closes:
        return {}
    rets = log_returns(closes)
    return correlations_from_returns(rets.iloc[-lookback:], min_bars)


def with_marks(state: PortfolioState, marks: Mapping[str, float]) -> PortfolioState:
    return replace(
        state,
        positions=tuple(replace(p, mark=marks.get(p.symbol, p.mark)) for p in state.positions),
    )


def governor_defaults(limits: PortfolioLimits, explicit: dict[str, Any]) -> dict[str, Any]:
    """Risk-governor limits that do not silently reshape the researched portfolio.

    The 2.0 defaults (3 positions, -3R per day, a kill switch after 5 losses) were set
    for the sweep at 1% risk.  For the trend portfolio they would cap it at 3 positions
    and halt it routinely (it wins ~37% of trades, so 5 losses in a row are common).
    Defaults are derived from the portfolio rules instead; values an operator set
    explicitly (``explicit``) are kept and the stricter one wins.
    """
    per_trade_r = limits.max_open_risk / limits.risk_per_trade  # open-risk cap in R
    derived = {
        "max_concurrent_positions": limits.max_positions,
        "daily_loss_limit_r": -per_trade_r,
        "max_trades_per_day": limits.max_entries_per_bar * 6,  # six 4h closes a day
        "max_consecutive_losses": 15,  # 0.63**15 ~ 0.1%: a real anomaly, not variance
    }
    out = dict(derived)
    for key, value in explicit.items():
        if key not in derived:
            continue
        if key == "daily_loss_limit_r":
            out[key] = max(value, derived[key])  # less negative = stricter
        else:
            out[key] = min(value, derived[key])
    return out


def apply_operator_caps(limits: PortfolioLimits, explicit: dict[str, Any]) -> PortfolioLimits:
    """Stricter operator settings override the researched limits (never looser).

    ``RISK_PCT_PER_TRADE`` (percent) caps ``risk_per_trade``; with soft sizing it caps the
    largest trade, ``risk_per_trade x soft_risk_max``, so the base risk is lowered to fit.
    ``MAX_CONCURRENT_POSITIONS`` caps ``max_positions``.  Only values the operator set
    explicitly count.
    """
    out = limits
    if "risk_pct_per_trade" in explicit:
        cap = float(explicit["risk_pct_per_trade"]) / 100
        if out.soft_sizing and out.soft_risk_max > 1:
            cap /= out.soft_risk_max
        out = replace(out, risk_per_trade=min(out.risk_per_trade, cap))
    if "max_concurrent_positions" in explicit:
        out = replace(
            out, max_positions=min(out.max_positions, int(explicit["max_concurrent_positions"]))
        )
    return out
