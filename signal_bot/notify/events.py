"""What changed on the bots since the last look, as notifications.

Pure functions: the phone service's overview and the state from the previous look go
in; the events to tell the owner about and the new state come out.  The first look at
a bot only records what is there, so starting the service never floods the phone.

Money is written rupees first with dollars beside, as the app writes it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))
OFFLINE_AFTER = timedelta(minutes=5)
UNPROTECTED_AFTER = timedelta(minutes=2)
# A bot that restarts (a server update) passes through "starting" for a moment. A
# fault is only news once it has lasted this long, and "working again" only after a
# fault that was told.
TROUBLE_AFTER = timedelta(minutes=3)
TROUBLE = ("halted", "failed", "degraded")
MAX_PER_KIND = 4  # a bot that reports dozens of "new" trades at once has been reset
KEEP_IDS = 800

DEFAULT_PREFS: dict[str, Any] = {
    "live_opened": True,
    "live_closed": True,
    "live_missed": True,
    "live_passed": False,
    "paper_trades": False,
    "daily_summary": True,
    "summary_time": "21:00",
    "quiet": True,
    "quiet_from": "23:00",
    "quiet_to": "07:00",
}
# which setting switches each kind of trade notification, for the real-money bot
LIVE_SWITCH = {
    "trade_opened": "live_opened",
    "trade_closed": "live_closed",
    "order_missed": "live_missed",
    "signal_passed": "live_passed",
}


@dataclass(frozen=True)
class Event:
    id: str
    kind: str
    bot: int | None
    bot_kind: str | None
    title: str
    body: str
    at: str
    safety: bool = False
    route: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------- money, words
def _group_indian(digits: str) -> str:
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join([*parts, tail])


def inr(usd: float | None, rate: float, sign: bool = False) -> str:
    """Rupees with Indian grouping: 1234567 -> ₹12,34,567."""
    if usd is None:
        return "—"
    value = usd * rate
    places = 2 if 0 < abs(value) < 100 else 0
    text = f"{abs(value):.{places}f}"
    whole, _, cents = text.partition(".")
    body = _group_indian(whole) + (f".{cents}" if cents else "")
    zero = float(text) == 0
    prefix = "" if zero else ("−" if value < 0 else ("+" if sign else ""))
    return f"{prefix}₹{body}"


def usd(value: float | None, sign: bool = False, price: bool = False) -> str:
    if value is None:
        return "—"
    places = 4 if price and 0 < abs(value) < 1 else 2
    text = f"{abs(value):,.{places}f}"
    zero = float(text.replace(",", "")) == 0
    prefix = "" if zero else ("−" if value < 0 else ("+" if sign else ""))
    return f"{prefix}${text}"


def both(value: float | None, rate: float, sign: bool = False, price: bool = False) -> str:
    """₹16,337 ($192.20)"""
    return f"{inr(value, rate, sign)} ({usd(value, sign, price)})"


def span_words(seconds: float | None) -> str:
    if seconds is None:
        return ""

    def count(n: int, word: str) -> str:
        return f"{n} {word}{'' if n == 1 else 's'}"

    minutes = round(seconds / 60)
    if minutes < 60:
        return count(max(minutes, 1), "minute")
    hours = round(seconds / 3600)
    if hours < 24:
        return count(hours, "hour")
    days, rest = divmod(hours, 24)
    return (
        count(days, "day")
        if rest == 0 or days >= 10
        else f"{count(days, 'day')} {count(rest, 'hour')}"
    )


def _coin(symbol: Any) -> str:
    text = str(symbol or "")
    for suffix in ("USDT", "USD"):
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text or "a coin"


def _short(name: Any, n: Any) -> str:
    text = str(name or f"Bot {n}")
    return text.split(" (")[0]


def _side(side: Any) -> str:
    return "short" if str(side or "").lower() == "short" else "long"


def _r(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return ""
    text = f"{abs(value):.2f}"
    return f"{'' if float(text) == 0 else ('−' if value < 0 else '+')}{text}R"


def _sentence(text: Any) -> str:
    text = str(text or "").strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ids(rows: Any, *keys: str) -> list[str]:
    out = []
    for row in rows if isinstance(rows, list) else []:
        out.append(_row_id(row, *keys))
    return out


def _row_id(row: dict, *keys: str) -> str:
    for key in keys:
        if row.get(key):
            return str(row[key])
    return "|".join(
        str(row.get(k) or "") for k in ("symbol", "side", "closed_at", "opened_at", "at")
    )


# ---------------------------------------------------------------------- one bot
def _mode(bot: dict) -> str:
    """The bot's state in one word; a pause with an end time is told apart from a fault."""
    state = bot.get("state") if isinstance(bot.get("state"), dict) else {}
    name = str(state.get("state") or "offline")
    if name == "halted" and state.get("until"):
        return "paused"
    return name


def _state_event(bot: dict, was: str, now_mode: str) -> tuple[str, str, str] | None:
    """(kind, title, body) for a change of state worth telling, else None."""
    state = bot.get("state") if isinstance(bot.get("state"), dict) else {}
    who = _short(bot.get("name"), bot.get("n"))
    reason = _sentence(state.get("reason"))
    stops = "Open trades keep their stops on the exchange."
    if now_mode == "stopped":
        return (
            "bot_stopped",
            f"{who} was stopped",
            f"{reason} No new trades until it is restarted. {stops}".strip(),
        )
    if now_mode == "paused":
        return (
            "bot_paused",
            f"{who}: {str(state.get('text') or 'paused').lower()}",
            f"{reason} {stops}".strip(),
        )
    if now_mode == "halted":
        return (
            "bot_halted",
            f"{who}: {str(state.get('text') or 'paused by a safety check').lower()}",
            f"{reason} {stops}".strip(),
        )
    if now_mode in ("failed", "degraded"):
        word = "is not working" if now_mode == "failed" else "has a problem"
        return (
            "bot_problem",
            f"{who} {word}",
            f"Open the app's Health tab for the details. {stops}",
        )
    if now_mode in ("running", "waiting"):
        if was == "stopped":
            return ("bot_restarted", f"{who} was restarted", "It takes new trades again.")
        if was == "paused":
            return ("pause_ended", f"{who} is trading again", "Its pause has ended.")
        if was == "waiting" and now_mode == "running":
            return (
                "bot_started",
                f"{who} has started trading",
                "Its start time has passed. It takes trades from the next 4-hour close.",
            )
        if was in ("halted", "failed", "degraded"):
            return ("bot_recovered", f"{who} is working again", "The problem has cleared.")
    return None


def _opened(bot: dict, p: dict, rate: float) -> tuple[str, str]:
    who = _short(bot.get("name"), bot.get("n"))
    title = f"{who} opened {_coin(p.get('symbol'))} {_side(p.get('side'))}"
    parts = [f"Entry {both(p.get('entry'), rate, price=True)}."]
    stop = p.get("initial_stop") or p.get("stop")
    if stop:
        parts.append(f"Stop {inr(stop, rate)}.")
    if p.get("target"):
        parts.append(f"Target {inr(p['target'], rate)}.")
    entry, units = p.get("entry"), p.get("units")
    if entry and stop and units:
        risk = abs(entry - stop) * units
        share = f" ({risk / bot['balance'] * 100:.1f}%)" if bot.get("balance") else ""
        parts.append(f"Risking {inr(risk, rate)}{share}.")
    return title, " ".join(parts)


def _closed(bot: dict, t: dict, rate: float) -> tuple[str, str]:
    who = _short(bot.get("name"), bot.get("n"))
    title = f"{who} closed {_coin(t.get('symbol'))} {_side(t.get('side'))}: {inr(t.get('pnl'), rate, sign=True)}"
    held = span_words(t.get("held_seconds"))
    why = str(t.get("why") or "closed")
    first = _sentence(f"{why} after {held}" if held else why)
    tail = " ".join(x for x in (_r(t.get("r")), f"({usd(t.get('pnl'), sign=True)})") if x)
    return title, f"{first} {tail}.".strip()


def _decision(bot: dict, d: dict) -> tuple[str, str, str] | None:
    who = _short(bot.get("name"), bot.get("n"))
    what = f"{_coin(d.get('symbol'))} {_side(d.get('side'))}"
    if d.get("outcome") == "missed":
        return (
            "order_missed",
            f"{who} missed {what}",
            _sentence(d.get("why") or "the order was not filled"),
        )
    if d.get("outcome") == "refused":
        return (
            "signal_passed",
            f"{who} passed on {what}",
            _sentence(f"Because {d.get('why') or 'a rule refused it'}"),
        )
    return None


def _bot_events(
    bot: dict, was: dict | None, now: datetime, rate: float
) -> tuple[list[Event], dict]:
    n, kind = bot.get("n"), bot.get("kind")
    at = now.isoformat()
    who = _short(bot.get("name"), n)
    events: list[Event] = []

    def event(
        key: str, what: str, title: str, body: str, safety: bool = False, route: dict | None = None
    ) -> None:
        events.append(Event(f"{what}:{n}:{key}", what, n, kind, title, body, at, safety, route))

    bot_route = {"kind": "bot", "bot": n}
    if not bot.get("online"):
        # nothing can be read from it: keep what was known and time the silence
        # a bot that was already silent at the first look is not news, and its trades
        # are not yet known (unseeded), so they are only recorded when it answers
        state = dict(was or {"mode": "offline", "unseeded": True, "offline_told": True})
        since = _ts(state.get("offline_since")) or now
        state["offline_since"] = since.isoformat()
        if was is not None and not state.get("offline_told") and now - since >= OFFLINE_AFTER:
            state["offline_told"] = True
            event(
                since.isoformat(),
                "bot_offline",
                f"{who} is not answering",
                "No reply for 5 minutes. Open trades keep their stops on the exchange.",
                True,
                bot_route,
            )
        return events, state

    mode = _mode(bot)
    opens = bot.get("open") if isinstance(bot.get("open"), list) else []
    closed = bot.get("closed") if isinstance(bot.get("closed"), list) else []
    decided = bot.get("decisions") if isinstance(bot.get("decisions"), list) else []
    state = {
        "mode": mode,
        "open": _ids(opens, "signal", "id"),
        "closed": _ids(closed, "id")[:KEEP_IDS],
        "decisions": _ids(decided, "id")[:KEEP_IDS],
        "unprotected": {},
        "unprotected_told": [],
    }
    if was is None:
        if mode in TROUBLE:
            state["trouble_since"], state["trouble_told"] = at, False
        return events, state  # the first look only records

    if was.get("offline_told") and not was.get("unseeded"):
        event(
            at,
            "bot_online",
            f"{who} is answering again",
            "The server can reach it again.",
            True,
            bot_route,
        )
    if was.get("unseeded"):
        return events, state  # first time its trades can be read: record them
    old_mode = str(was.get("mode") or mode)
    if mode in TROUBLE:
        # time the fault from when it began, whichever kind of fault it turns into
        since = (_ts(was.get("trouble_since")) if old_mode in TROUBLE else None) or now
        state["trouble_since"] = since.isoformat()
        state["trouble_told"] = bool(was.get("trouble_told")) and old_mode in TROUBLE
        if not state["trouble_told"] and now - since >= TROUBLE_AFTER:
            state["trouble_told"] = True
            told = _state_event(bot, "running", mode)
            if told:
                event(f"{mode}:{since.isoformat()}", told[0], told[1], told[2], True, bot_route)
    elif old_mode != mode:
        told = _state_event(bot, old_mode, mode)
        # "working again" is only said about a fault the owner was told of
        if told and not (told[0] == "bot_recovered" and not was.get("trouble_told")):
            event(f"{mode}:{at}", told[0], told[1], told[2], True, bot_route)

    seen = set(was.get("open") or [])
    new = [p for p in opens if _row_id(p, "signal", "id") not in seen]
    for p in new[:MAX_PER_KIND]:
        title, body = _opened(bot, p, rate)
        event(
            _row_id(p, "signal", "id"),
            "trade_opened",
            title,
            body,
            route={"kind": "position", "bot": n, "id": str(p.get("id") or "")},
        )

    seen = set(was.get("closed") or [])
    new = [t for t in closed if _row_id(t, "id") not in seen]
    for t in reversed(new[:MAX_PER_KIND]):  # oldest of them first
        title, body = _closed(bot, t, rate)
        event(
            _row_id(t, "id"),
            "trade_closed",
            title,
            body,
            route={"kind": "trade", "bot": n, "id": _row_id(t, "id")},
        )
    if len(new) > MAX_PER_KIND:
        event(
            at,
            "trade_closed",
            f"{who} closed {len(new) - MAX_PER_KIND} more trades",
            "Open History in the app to see them.",
            route={"kind": "bot", "bot": n},
        )

    seen = set(was.get("decisions") or [])
    new = [
        d
        for d in decided
        if _row_id(d, "id") not in seen and d.get("outcome") in ("missed", "refused")
    ]
    for d in reversed(new[:MAX_PER_KIND]):
        told = _decision(bot, d)
        if told:
            event(
                _row_id(d, "id"), told[0], told[1], told[2], route={"kind": "decisions", "bot": n}
            )

    # a trade whose stop is not confirmed on the exchange, once it has lasted a while
    waiting = was.get("unprotected") or {}
    told_already = set(was.get("unprotected_told") or [])
    for p in opens:
        pid = str(p.get("id") or "")
        if p.get("protected") is not False:
            continue
        first = _ts(waiting.get(pid)) or now
        state["unprotected"][pid] = first.isoformat()
        if pid in told_already:
            state["unprotected_told"].append(pid)
        elif now - first >= UNPROTECTED_AFTER:
            state["unprotected_told"].append(pid)
            event(
                pid,
                "unprotected",
                f"{who}: {_coin(p.get('symbol'))} has no stop on the exchange",
                f"Protection reads {p.get('protective') or 'unknown'}. Check the position now.",
                True,
                {"kind": "position", "bot": n, "id": pid},
            )
    return events, state


# ---------------------------------------------------------------------- everything
def detect(previous: dict | None, overview: dict, now: datetime) -> tuple[list[Event], dict]:
    """Events since *previous* (the state this function returned last time) and the new state."""
    previous = previous if isinstance(previous, dict) else {}
    known = previous.get("bots") if isinstance(previous.get("bots"), dict) else {}
    rate = float(overview.get("usd_inr") or 85.0)
    events: list[Event] = []
    bots: dict[str, dict] = {}
    for bot in overview.get("bots") or []:
        if not isinstance(bot, dict) or bot.get("n") is None:
            continue
        found, state = _bot_events(bot, known.get(str(bot["n"])), now, rate)
        events += found
        bots[str(bot["n"])] = state

    # the alert system's critical alerts, once each while they fire
    firing = []
    was_firing = set(previous.get("alerts") or [])
    raw = overview.get("alerts")
    for alert in raw if isinstance(raw, list) else []:
        if alert.get("severity") != "critical" or alert.get("heartbeat"):
            continue
        key = f"{alert.get('name')}|{alert.get('bot') or ''}"
        firing.append(key)
        if key not in was_firing and "alerts" in previous:
            about = f"{alert['bot']}: " if alert.get("bot") else ""
            route = (
                {"kind": "bot", "bot": alert["bot_n"]} if alert.get("bot_n") else {"kind": "health"}
            )
            events.append(
                Event(
                    f"alert:{key}:{alert.get('since') or now.isoformat()}",
                    "alert",
                    alert.get("bot_n"),
                    None,
                    f"{about}{alert.get('summary') or alert.get('name') or 'Alert'}",
                    _sentence(alert.get("action") or "Open the app's Health tab for the details"),
                    now.isoformat(),
                    True,
                    route,
                )
            )
    alerts = (
        firing if isinstance(raw, list) else list(was_firing)
    )  # unreadable: keep what was known
    return events, {"bots": bots, "alerts": alerts}


# ---------------------------------------------------------------------- settings
def clean_prefs(raw: Any) -> dict:
    """A device's settings: known keys only, right types, anything else at its default."""
    prefs = dict(DEFAULT_PREFS)
    for key, default in DEFAULT_PREFS.items():
        value = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(default, bool):
            if isinstance(value, bool):
                prefs[key] = value
        elif _clock(value) is not None:
            prefs[key] = f"{_clock(value)[0]:02d}:{_clock(value)[1]:02d}"
    return prefs


def _clock(value: Any) -> tuple[int, int] | None:
    try:
        hour, minute = str(value).split(":")
        hour, minute = int(hour), int(minute)
    except (ValueError, AttributeError):
        return None
    return (hour, minute) if 0 <= hour < 24 and 0 <= minute < 60 else None


def wanted(event: Event, prefs: dict) -> bool:
    """Does a device with these settings get this event at all?"""
    if event.safety:
        return True  # stops, pauses, faults and unprotected trades are never switched off
    if event.kind == "summary":
        return bool(prefs.get("daily_summary", True))
    if event.bot_kind == "live":
        return bool(prefs.get(LIVE_SWITCH.get(event.kind, ""), False))
    # paper and demo bots: their trades are one switch; what they pass on is never sent
    return bool(prefs.get("paper_trades")) and event.kind in (
        "trade_opened",
        "trade_closed",
        "order_missed",
    )


def in_quiet_hours(prefs: dict, now: datetime) -> bool:
    if not prefs.get("quiet"):
        return False
    start, end = _clock(prefs.get("quiet_from")), _clock(prefs.get("quiet_to"))
    if start is None or end is None or start == end:
        return False
    local = now.astimezone(IST)
    at = (local.hour, local.minute)
    return start <= at < end if start < end else (at >= start or at < end)


def held(event: Event, prefs: dict, now: datetime) -> bool:
    """Kept back for the morning? Only ordinary trade news, and only in quiet hours."""
    return not event.safety and event.kind != "summary" and in_quiet_hours(prefs, now)


def digest(events: list[dict], now: datetime) -> Event:
    """One notification for everything held back during quiet hours."""
    count = len(events)
    lines = [e["title"] for e in events[:3]]
    more = f" And {count - 3} more." if count > 3 else ""
    return Event(
        f"digest:{now.isoformat()}",
        "digest",
        None,
        None,
        f"While it was quiet: {count} update{'' if count == 1 else 's'}",
        ". ".join(lines) + "." + more,
        now.isoformat(),
        False,
        {"kind": "inbox"},
    )


# ---------------------------------------------------------------------- daily summary
def summary_due(prefs: dict, last_sent: str | None, now: datetime) -> str | None:
    """Today's date (India) if the daily summary should go out now, else None."""
    at = _clock(prefs.get("summary_time"))
    if not prefs.get("daily_summary", True) or at is None:
        return None
    local = now.astimezone(IST)
    today = local.date().isoformat()
    return today if (local.hour, local.minute) >= at and last_sent != today else None


def summary(overview: dict, now: datetime) -> Event | None:
    """The day in one notification: the real-money bot's result, its trades, whether all is well."""
    bots = [b for b in overview.get("bots") or [] if isinstance(b, dict)]
    live = next((b for b in bots if b.get("kind") == "live"), None)
    if live is None or not live.get("online"):
        return None
    rate = float(overview.get("usd_inr") or 85.0)
    start = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    closed_today = [
        t
        for t in live.get("closed") or []
        if (_ts(t.get("closed_at")) or start - timedelta(1)) >= start
    ]
    opens = len(live.get("open") or [])
    unwell = [b for b in bots if _mode(b) not in ("running", "waiting", "paused")]
    paused = [b for b in bots if _mode(b) == "paused"]
    if unwell:
        health = f"{len(unwell)} bot{'' if len(unwell) == 1 else 's'} need{'s' if len(unwell) == 1 else ''} a look."
    elif paused:
        health = f"{len(paused)} bot{'' if len(paused) == 1 else 's'} on a planned pause."
    else:
        health = "All bots OK."
    today = live.get("today")
    pct = live.get("today_pct")
    change = (
        f" ({'' if not pct or abs(pct) < 0.005 else ('−' if pct < 0 else '+')}{abs(pct or 0):.2f}%)"
        if pct is not None
        else ""
    )
    trades = (
        f"{len(closed_today)} trade{'' if len(closed_today) == 1 else 's'} closed, {opens} open."
    )
    return Event(
        f"summary:{start.date().isoformat()}",
        "summary",
        live.get("n"),
        "live",
        f"Today: {inr(today, rate, sign=True)}{change}",
        f"{trades} Balance {both(live.get('balance'), rate)}. {health}",
        now.isoformat(),
        False,
        {"kind": "home"},
    )
