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
            }
        )
    return sorted(out, key=lambda x: x["symbol"])


# ---------------------------------------------------------------------- trades
def closed_trades(snapshot: dict) -> list[dict]:
    out = []
    for t in _list(snapshot.get("trades")):
        side = str(t.get("side") or "").lower()
        out.append(
            {
                "symbol": str(t.get("symbol") or ""),
                "side": "Long" if side in ("buy", "long") else "Short",
                "entry": _f(t.get("entry")),
                "exit": _f(t.get("exit")),
                "why": str(t.get("exit_reason") or "").replace("_", " "),
                "pnl": _f(t.get("net_pnl"), 0.0),
                "fees": _f(t.get("fees"), 0.0),
                "r": _f(t.get("realized_r")),
                "closed_at": t.get("closed_at"),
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
        names = ", ".join(sorted(risk["circuit_breakers"]))
        return {"state": "halted", "text": "Paused by a safety check", "reason": names}
    if overall == "halted":
        return {"state": "halted", "text": "Not taking new trades", "reason": blocking or None}
    if overall == "degraded":
        return {"state": "degraded", "text": "Has a problem"}
    return {"state": "running", "text": "Running"}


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
        "audit": _list(snapshot.get("audit")),
        "uptime_seconds": snapshot.get("uptime_seconds"),
        "generated_at": snapshot.get("generated_at"),
        "data_errors": [
            k for k in ("trades", "orders", "protection", "audit") if _err(snapshot.get(k))
        ],
    }


def alert_rows(raw: Any) -> list[dict]:
    """Firing alerts from Alertmanager's ``/api/v2/alerts``."""
    out = []
    for a in raw if isinstance(raw, list) else []:
        if (a.get("status") or {}).get("state") not in (None, "active"):
            continue
        labels, ann = a.get("labels") or {}, a.get("annotations") or {}
        out.append(
            {
                "name": labels.get("alertname"),
                "bot": labels.get("bot") or labels.get("instance"),
                "severity": labels.get("severity"),
                "summary": ann.get("summary") or ann.get("description") or labels.get("alertname"),
                "since": a.get("startsAt"),
            }
        )
    return sorted(out, key=lambda x: str(x.get("since") or ""), reverse=True)
