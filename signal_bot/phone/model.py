"""Turn each bot's ``/api/status`` snapshot into what the phone app shows.

Everything here is pure (no I/O) so it can be tested with made-up snapshots.
Money stays in US dollars (the bots' own unit); the app shows rupees beside it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))
CURVE_POINTS = 240


@dataclass(frozen=True)
class BotConfig:
    number: int
    name: str
    kind: str  # live | paper | demo
    url: str


def parse_bots(spec: str) -> list[BotConfig]:
    """``"1|Live · Old H|live|http://bot-live:8080; 2|Main|paper|http://bot:8080"``."""
    bots: list[BotConfig] = []
    for chunk in (spec or "").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [p.strip() for p in chunk.split("|")]
        if len(parts) != 4:
            raise ValueError(f"PHONE_BOTS entry needs number|name|kind|url, got {chunk!r}")
        number, name, kind, url = parts
        if kind not in ("live", "paper", "demo"):
            raise ValueError(f"PHONE_BOTS kind must be live, paper or demo, got {kind!r}")
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"PHONE_BOTS url must be http(s), got {url!r}")
        bots.append(BotConfig(int(number), name, kind, url.rstrip("/")))
    numbers = [b.number for b in bots]
    if len(set(numbers)) != len(numbers):
        raise ValueError("PHONE_BOTS numbers must be unique")
    return sorted(bots, key=lambda b: b.number)


def _f(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _err(section: Any) -> bool:
    return isinstance(section, dict) and "error" in section


def _list(section: Any) -> list:
    return section if isinstance(section, list) else []


def ist_midnight(now: datetime) -> datetime:
    local = now.astimezone(IST)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def next_decision(now: datetime) -> datetime:
    """Next 4-hour candle close (00, 04, 08 ... UTC)."""
    now = now.astimezone(timezone.utc)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(hours=(now.hour // 4 + 1) * 4)


def _downsample(points: list[list], limit: int = CURVE_POINTS) -> list[list]:
    if len(points) <= limit:
        return points
    step = (len(points) - 1) / (limit - 1)
    picked = [points[round(i * step)] for i in range(limit)]
    picked[-1] = points[-1]
    return picked


# ---------------------------------------------------------------------- positions
def open_positions(snapshot: dict) -> list[dict]:
    """Open trades with entry, price now, stop, target, P&L and R (venue prices)."""
    out = []
    for p in _list(snapshot.get("protection")):
        side = str(p.get("side") or "").lower()
        sign = 1 if side in ("buy", "long") else -1
        cv = _f(p.get("contract_value"), 1.0) or 1.0
        units = (_f(p.get("size"), 0.0) or 0.0) * cv
        entry = _f(p.get("entry"))
        mark = _f(p.get("mark"))
        initial_stop = _f(p.get("initial_stop"))
        stop = _f(p.get("current_stop")) or initial_stop
        target = _f(p.get("take_profit"))
        pnl = r = pct = value = risk = None
        if entry and mark is not None:
            pnl = (mark - entry) * units * sign
            pct = (mark / entry - 1) * 100 * sign
            value = mark * units
        if entry and initial_stop:
            one_r = abs(entry - initial_stop) * units
            if one_r and pnl is not None:
                r = pnl / one_r
        if entry and stop:
            risk = max(0.0, (entry - stop) * units * sign)
        protective = str(p.get("protective") or "").lower()
        out.append(
            {
                "id": str(p.get("client_order_id") or ""),
                "symbol": str(p.get("symbol") or ""),
                "side": "Long" if sign > 0 else "Short",
                "units": units,
                "entry": entry,
                "mark": mark,
                # False: the bot had no live price, so this is the last 4-hour close
                "mark_live": p.get("mark_live") is True,
                "stop": stop,
                "initial_stop": initial_stop,
                "target": target,
                "pnl": pnl,
                "r": r,
                "pct": pct,
                "value": value,
                "risk": risk,
                "stop_mode": p.get("stop_mode"),
                "protected": protective in ("verified", "placed", "ok", "protected", "confirmed"),
                "protective": p.get("protective"),
                "stop_updated_at": p.get("stop_updated_at"),
                "time_stop_at": p.get("time_stop_at"),
                "opened_at": p.get("opened_at"),
                "signal": p.get("signal_id"),
            }
        )
    return sorted(out, key=lambda x: x["symbol"])


# ---------------------------------------------------------------------- trades
EXIT_WORDS = {
    "sl_hit": "stop loss hit",
    "sl": "stop loss hit",
    "trail_hit": "trailing stop hit",
    "trail": "trailing stop hit",
    "tp_hit": "target reached",
    "tp": "target reached",
    "time_stop": "time limit reached",
    "manual_close": "closed by hand",
    "liquidation": "liquidated",
}
# how each exit counts in the app: the plan worked, the plan was stopped, or neither
EXIT_KINDS = {
    "tp_hit": "target",
    "tp": "target",
    "sl_hit": "stop",
    "sl": "stop",
    "trail_hit": "trail",
    "trail": "trail",
    "time_stop": "time",
    "manual_close": "manual",
    "liquidation": "liquidation",
}


def closed_trades(snapshot: dict) -> list[dict]:
    """Closed trades, newest first, each with the plan it was opened with when known."""
    out = []
    for t in _list(snapshot.get("trades")):
        side = str(t.get("side") or "").lower()
        sign = 1 if side in ("buy", "long") else -1
        entry, exit_ = _f(t.get("entry")), _f(t.get("exit"))
        initial_stop = _f(t.get("initial_stop"))
        size = _f(t.get("size"))
        units = None if size is None else size * (_f(t.get("contract_value"), 1.0) or 1.0)
        opened, closed = _ts(t.get("opened_at")), _ts(t.get("closed_at"))
        reason = str(t.get("exit_reason") or "")
        intended = _f(t.get("intended_entry"))
        out.append(
            {
                "id": t.get("id"),
                "symbol": str(t.get("symbol") or ""),
                "side": "Long" if sign > 0 else "Short",
                "entry": entry,
                "exit": exit_,
                "why": EXIT_WORDS.get(reason, reason.replace("_", " ")),
                "exit_kind": EXIT_KINDS.get(reason, "other"),
                "pnl": _f(t.get("net_pnl"), 0.0),
                "fees": _f(t.get("fees"), 0.0),
                "r": _f(t.get("realized_r")),
                "closed_at": t.get("closed_at"),
                "opened_at": t.get("opened_at"),
                "held_seconds": None
                if not opened or not closed
                else max(0, int((closed - opened).total_seconds())),
                "units": units,
                "initial_stop": initial_stop,
                "final_stop": _f(t.get("final_stop")),
                "target": _f(t.get("take_profit")),
                "stop_mode": t.get("stop_mode"),
                "time_stop_at": t.get("time_stop_at"),
                "gross": _f(t.get("gross_pnl")),
                "funding": _f(t.get("funding")),
                # money put at risk: entry to the first stop, on the whole size
                "risk": None
                if not entry or not initial_stop or not units
                else abs(entry - initial_stop) * units,
                "pct": None if not entry or not exit_ else (exit_ / entry - 1) * 100 * sign,
                # what a worse fill than planned cost (negative = it cost money)
                "slippage": None
                if not entry or not intended or not units
                else (intended - entry) * units * sign,
            }
        )
    return out  # newest first, as the bot sends them


def trade_stats(trades: list[dict]) -> dict:
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    return {
        "count": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(trades) * 100) if trades else None,
        "won": sum(wins),
        "lost": sum(losses),
        "avg_win": (sum(wins) / len(wins)) if wins else None,
        "avg_loss": (sum(losses) / len(losses)) if losses else None,
        "net": sum(t["pnl"] for t in trades),
        "fees": sum(t["fees"] for t in trades),
        "total_r": sum(t["r"] for t in trades if t["r"] is not None),
    }


# ---------------------------------------------------------------------- decisions
DECISION_LIMIT = 60
# why the bot did not take a signal, to finish the sentence "Not taken: ..."
REFUSAL_WORDS = {
    "no_equity": "the account had no money to size the trade",
    "portfolio_drawdown_halt": "the balance was too far below its highest point",
    "loss_streak_pause": "the bot was paused after a run of losses",
    "weak_breakout": "the breakout was too weak",
    "invalid_stop": "the stop price was not usable",
    "symbol_exposed": "it already had a trade on this coin",
    "symbol_busy_this_bar": "it had only just closed a trade on this coin",
    "symbol_unmapped": "this coin cannot be traded on the exchange",
    "max_entries_per_bar": "it had already taken its limit of new trades at that close",
    "max_positions": "it was already holding the most trades allowed",
    "stop_beyond_margin_buffer": "the stop was too far away for the leverage",
    "below_min_contract": "the trade would have been smaller than the exchange's minimum",
    "max_open_risk": "it would have put too much money at risk at once",
    "correlated_risk": "it was too similar to trades already open",
    "max_gross_leverage": "it would have made the total position too large",
    "portfolio_state_unavailable": "the account could not be read",
    "portfolio_unavailable": "the account could not be read",
    "circuit_breaker": "a safety check was holding new trades back",
    "scheduled_start": "the bot had not reached its start date",
    "kill_switch_active": "the bot was stopped",
    "daily_loss_limit_r": "the day's loss limit had been reached",
    "max_trades_per_day": "the day's trade limit had been reached",
    "balance_unavailable": "the balance could not be read",
    "min_balance_usdt": "the balance was below the minimum",
    "risk_state_unavailable": "the risk limits could not be read",
}
# the order went out but no trade came of it
MISSED_WORDS = {
    "stale_on_restart": "the bot restarted before it could send the order",
    "ioc_no_liquidity": "nobody was selling at that price, so the order was not filled",
    "expired": "the order ran out of time before it was filled",
}
TAKEN_STATES = {
    "pending": "placing",
    "submitted": "placing",
    "triggered": "open",
    "submission_unknown": "checking",
    "reconcile_required": "checking",
}


def decisions(snapshot: dict) -> list[dict] | None:
    """Each signal the strategy saw, newest first: taken, refused or missed, and why."""
    raw = snapshot.get("decisions")
    if not isinstance(raw, list):
        return None  # a bot from before it reported them
    out = []
    for d in raw[:DECISION_LIMIT]:
        status = str(d.get("status") or "")
        reason = str(d.get("reason") or "")
        rule = reason.removeprefix("portfolio:").split(":")[0].strip()
        side = str(d.get("side") or "").lower()
        state = None
        if status in ("cancelled", "expired", "expired_no_fill"):
            plain = rule.replace("_", " ")
            if reason.startswith("portfolio:") or rule in REFUSAL_WORDS:
                # the bot's own rules said no
                outcome = "refused"
                why = REFUSAL_WORDS.get(rule) or plain or "no reason was recorded"
            else:
                # it tried, and no trade came of it
                outcome = "missed"
                why = MISSED_WORDS.get(rule) or (
                    f"the order was not filled ({plain})" if plain else "the order was not filled"
                )
        else:
            outcome, why = "taken", None
            state = TAKEN_STATES.get(status, "closed")
        out.append(
            {
                "id": d.get("id"),
                "symbol": str(d.get("symbol") or ""),
                "side": "Long" if side in ("buy", "long") else "Short",
                "at": d.get("bar_close") or d.get("created_at"),
                "outcome": outcome,
                "state": state,
                "why": why,
                "rule": rule or None,
                "rank": d.get("rank"),
                "of": d.get("batch_size"),
                "risk_pct": _f(d.get("risk_pct")),
                "entry": _f(d.get("entry")),
                "stop": _f(d.get("stop")),
                "target": _f(d.get("take_profit")),
            }
        )
    return out


def watch(snapshot: dict, opens: list[dict]) -> dict | None:
    """How far each coin's last 4h close is from the price that would open a trade.

    Sorted nearest first; coins the bot already holds or cannot judge yet come last.
    """
    trend = snapshot.get("trend") if isinstance(snapshot.get("trend"), dict) else {}
    rows = trend.get("watch")
    if not isinstance(rows, list):
        return None
    params = trend.get("params") if isinstance(trend.get("params"), dict) else {}
    held = {_coin(p["symbol"]) for p in opens}
    coins = []
    for w in rows:
        close, long_at, short_at = _f(w.get("close")), _f(w.get("long_at")), _f(w.get("short_at"))
        up = None if not close or long_at is None else (long_at / close - 1) * 100
        down = None if not close or short_at is None else (1 - short_at / close) * 100
        gaps = [(g, side) for g, side in ((up, "Long"), (down, "Short")) if g is not None]
        gap, side = min(gaps) if gaps else (None, None)
        coins.append(
            {
                "symbol": str(w.get("symbol") or ""),
                "close": close,
                "long_at": long_at,
                "short_at": short_at,
                "long_gap_pct": up,
                "short_gap_pct": down,
                "gap_pct": gap,
                "side": side,
                "ready": bool(w.get("ready")) and bool(w.get("tradable", True)) and gap is not None,
                "held": _coin(str(w.get("symbol") or "")) in held,
            }
        )
    coins.sort(
        key=lambda c: (
            not c["ready"],
            c["held"],
            c["gap_pct"] if c["gap_pct"] is not None else 1e9,
            c["symbol"],
        )
    )
    times = sorted(str(w.get("as_of")) for w in rows if w.get("as_of"))
    return {
        "as_of": times[-1] if times else None,
        "volume_mult": _f(params.get("breakout_volume_mult")) or None,
        "lookback": params.get("entry_lookback"),
        "coins": coins,
    }


def _coin(symbol: str) -> str:
    """Binance says BTCUSDT, Delta BTCUSD: the same coin."""
    return symbol[:-1] if symbol.endswith("USDT") else symbol


# ---------------------------------------------------------------------- balance
def balance_curve(
    snapshot: dict,
    trades: list[dict],
    equity: float | None,
    initial: float | None,
    now: datetime,
) -> list[list]:
    """[[ms, equity], ...] oldest first.

    Closed trades give the long history (start + running P&L); the bot's own equity
    snapshots, which also carry open-trade P&L, replace it where they exist.
    """
    snaps = []
    for pt in snapshot.get("equity_curve") or []:
        ts, eq = _ts(pt.get("ts")), _f(pt.get("equity"))
        if ts and eq is not None:
            snaps.append([_ms(ts), eq])
    snaps.sort()
    first_snap = snaps[0][0] if snaps else None
    points: list[list] = []
    if initial is not None:
        closes = sorted(
            ((_ts(t["closed_at"]), t["pnl"]) for t in trades if _ts(t["closed_at"])),
            key=lambda x: x[0],
        )
        if closes:
            start = _ms(closes[0][0] - timedelta(hours=4))
            if first_snap is None or start < first_snap:
                points.append([start, initial])
            running = initial
            for ts, pnl in closes:
                running += pnl
                if first_snap is None or _ms(ts) < first_snap:
                    points.append([_ms(ts), running])
    points += snaps
    if equity is not None and (not points or points[-1][0] < _ms(now)):
        points.append([_ms(now), equity])
    if len(points) == 1:
        start_value = initial if initial is not None else points[0][1]
        points.insert(0, [points[0][0] - 3_600_000, start_value])
    return _downsample(points)


def value_at(curve: list[list], ms: int) -> float | None:
    """Equity at or just before *ms* (None if the curve starts later)."""
    best = None
    for t, v in curve:
        if t <= ms:
            best = v
        else:
            break
    return best


# ---------------------------------------------------------------------- state
def bot_state(snapshot: dict) -> dict:
    risk = snapshot.get("risk") if isinstance(snapshot.get("risk"), dict) else {}
    overall = str(snapshot.get("overall") or "unknown")
    blocking = str(risk.get("blocking_reason") or "")
    if risk.get("kill_switch_active"):
        return {
            "state": "stopped",
            "text": "Stopped",
            "reason": risk.get("kill_switch_reason"),
            "since": risk.get("kill_switch_set_at"),
        }
    if blocking.startswith("scheduled_start") and risk.get("entries_not_before"):
        return {
            "state": "waiting",
            "text": "Waiting to start",
            "since": risk.get("entries_not_before"),
        }
    if overall == "failed":
        return {"state": "failed", "text": "Not working"}
    if risk.get("circuit_breakers"):
        return _breaker_state(risk["circuit_breakers"], snapshot.get("portfolio"))
    if overall == "halted":
        return {"state": "halted", "text": "Not taking new trades", "reason": blocking or None}
    if overall == "degraded":
        return {"state": "degraded", "text": "Has a problem"}
    return {"state": "running", "text": "Running"}


def _when_ist(value: Any) -> str | None:
    dt = _ts(value)
    if dt is None:
        return None
    local = dt.astimezone(IST)
    return f"{local.day} {local:%b}, {local:%H:%M} IST"


BREAKER_WORDS = {
    "exchange_stream": "It lost its live connection to the exchange.",
    "exchange_auth": "The exchange refused the bot's sign-in.",
    "task_crashed": "A part of the bot crashed and it is shutting down.",
}


def _breaker_state(breakers: Any, portfolio: Any) -> dict:
    """Say in plain words why a safety check is holding new trades back."""
    names = sorted(breakers) if isinstance(breakers, (dict, list)) else [str(breakers)]
    pf = portfolio if isinstance(portfolio, dict) else {}
    lim = pf.get("limits") if isinstance(pf.get("limits"), dict) else {}
    paused_until = pf.get("loss_pause_until")
    drawdown, halt = _f(pf.get("drawdown_pct")), _f(lim.get("drawdown_halt"))
    past_halt = drawdown is not None and halt is not None and drawdown >= halt * 100 - 1e-4
    # bots from before the pause had its own breaker report it as the drawdown one
    on_pause = "portfolio_loss_pause" in names or (
        "portfolio_drawdown" in names and paused_until and not past_halt
    )
    text, until, lines = "Paused by a safety check", None, []
    for name in names:
        if name == "portfolio_loss_pause" or (name == "portfolio_drawdown" and not past_halt):
            if not on_pause:
                lines.append("The account limits are holding new trades back.")
            continue
        if name == "portfolio_drawdown":
            lines.append(
                f"The balance is {drawdown:.1f}% below its highest point (limit "
                f"{halt * 100:.0f}%). No new trades until it recovers."
            )
        elif name.startswith("orphan_position:"):
            lines.append(
                f"There is a {name.split(':', 1)[1]} position on the exchange that the bot "
                "did not open."
            )
        elif name.startswith("unresolved_order:"):
            lines.append("The result of one order is still unknown.")
        else:
            lines.append(BREAKER_WORDS.get(name, name.replace("_", " ").capitalize() + "."))
    if on_pause:
        streak = pf.get("loss_streak")
        text = f"Paused after {streak} losses in a row" if streak else "Paused after a losing run"
        until = paused_until
        when = _when_ist(paused_until)
        lines.insert(
            0,
            f"It takes new trades again on {when}."
            if when
            else "It takes new trades again when the pause ends.",
        )
    return {
        "state": "halted",
        "text": text,
        "reason": " ".join(lines),
        "until": until,
        "checks": names,
    }


def components(snapshot: dict) -> list[dict]:
    return [
        {"name": c.get("name"), "status": c.get("status"), "detail": c.get("detail")}
        for c in _list(snapshot.get("components"))
    ]


def limits(snapshot: dict) -> dict | None:
    pf = snapshot.get("portfolio")
    if not isinstance(pf, dict):
        return None
    lim = pf.get("limits") if isinstance(pf.get("limits"), dict) else {}

    def pct(v):
        v = _f(v)
        return None if v is None else v * 100

    return {
        "open_risk_pct": _f(pf.get("open_risk_pct")),
        "max_open_risk_pct": pct(lim.get("max_open_risk")),
        "positions": pf.get("positions"),
        "max_positions": lim.get("max_positions"),
        "loss_streak": pf.get("loss_streak"),
        "loss_pause_after": lim.get("loss_pause_after"),
        "loss_pause_hours": lim.get("loss_pause_hours"),
        "loss_pause_until": pf.get("loss_pause_until"),
        "drawdown_pct": _f(pf.get("drawdown_pct")),
        "drawdown_reduce_pct": pct(lim.get("drawdown_reduce")),
        "drawdown_halt_pct": pct(lim.get("drawdown_halt")),
        "peak_equity": _f(pf.get("peak_equity")),
        "entries_allowed": pf.get("entries_allowed"),
        "risk_per_trade_pct": pct(lim.get("risk_per_trade")),
    }


def orders(snapshot: dict) -> list[dict]:
    return [
        {
            "id": o.get("client_order_id"),
            "symbol": o.get("symbol"),
            "side": o.get("side"),
            "state": o.get("state"),
            "price": _f(o.get("avg_price")),
            "reason": o.get("reason"),
            "at": o.get("updated_at"),
        }
        for o in _list(snapshot.get("orders"))
    ]


def bot_view(
    cfg: BotConfig, snapshot: dict | None, now: datetime, error: str | None = None
) -> dict:
    base = {"n": cfg.number, "name": cfg.name, "kind": cfg.kind}
    if snapshot is None:
        return {
            **base,
            "online": False,
            "error": error or "no answer",
            "state": {"state": "offline", "text": "Not reachable"},
        }
    account = snapshot.get("account") if isinstance(snapshot.get("account"), dict) else {}
    trades = closed_trades(snapshot)
    opens = open_positions(snapshot)
    equity = _f(account.get("equity"))
    initial = _f(account.get("initial"))
    open_pnl = _f(account.get("unrealized"))
    if open_pnl is None and opens:
        open_pnl = sum(p["pnl"] or 0.0 for p in opens)
    curve = balance_curve(snapshot, trades, equity, initial, now)
    start_of_day = value_at(curve, _ms(ist_midnight(now)))
    if start_of_day is None and curve:
        start_of_day = curve[0][1]
    stats = trade_stats(trades)
    other = None
    if equity is not None and initial is not None:
        # funding, rounding and anything the trade records don't carry
        other = equity - initial - stats["net"] - (open_pnl or 0.0)
    env = snapshot.get("environment") if isinstance(snapshot.get("environment"), dict) else {}
    return {
        **base,
        "online": True,
        "label": env.get("bot_label"),
        "strategy": env.get("strategy"),
        "venue": env.get("venue"),
        "state": bot_state(snapshot),
        "overall": snapshot.get("overall"),
        "balance": equity,
        "initial": initial,
        "open_pnl": open_pnl,
        "today": None if equity is None or start_of_day is None else equity - start_of_day,
        "today_pct": None
        if equity is None or not start_of_day
        else (equity / start_of_day - 1) * 100,
        "total": None if equity is None or initial is None else equity - initial,
        "total_pct": None if equity is None or not initial else (equity / initial - 1) * 100,
        "other": other,
        "curve": curve,
        "open": opens,
        "closed": trades,
        "stats": stats,
        "limits": limits(snapshot),
        "components": components(snapshot),
        "orders": orders(snapshot),
        "decisions": decisions(snapshot),
        "watch": watch(snapshot, opens),
        "audit": _list(snapshot.get("audit")),
        "uptime_seconds": snapshot.get("uptime_seconds"),
        "generated_at": snapshot.get("generated_at"),
        "data_errors": [
            k for k in ("trades", "orders", "protection", "audit") if _err(snapshot.get(k))
        ],
    }


def alert_rows(raw: Any, bots: list[BotConfig] | None = None) -> list[dict]:
    """Firing alerts from Alertmanager's ``/api/v2/alerts``.

    ``bot`` is the bot's own name when the alert's instance is one of *bots*.  The
    always-firing heartbeat (severity ``none``) is marked so the app doesn't count it
    as a problem.
    """
    by_host = {b.url.split("://", 1)[-1].rstrip("/"): b for b in bots or []}
    out = []
    for a in raw if isinstance(raw, list) else []:
        if (a.get("status") or {}).get("state") not in (None, "active"):
            continue
        labels, ann = a.get("labels") or {}, a.get("annotations") or {}
        source = labels.get("bot") or labels.get("instance")
        known = by_host.get(str(source or ""))
        out.append(
            {
                "name": labels.get("alertname"),
                "bot": known.name if known else source,
                "bot_n": known.number if known else None,
                "severity": labels.get("severity"),
                "heartbeat": labels.get("severity") == "none",
                "summary": ann.get("summary") or ann.get("description") or labels.get("alertname"),
                "action": ann.get("action"),
                "since": a.get("startsAt"),
            }
        )
    return sorted(out, key=lambda x: str(x.get("since") or ""), reverse=True)
