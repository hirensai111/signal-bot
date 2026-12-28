"""Notifications: what counts as news, each phone's settings, Apple push, the notifier."""

from __future__ import annotations

import base64
import copy
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer
from Crypto.Hash import SHA256
from Crypto.PublicKey import ECC
from Crypto.Signature import DSS

from signal_bot.notify.__main__ import build_sender
from signal_bot.notify.apns import PRODUCTION, SANDBOX, ApnsSender
from signal_bot.notify.events import (
    DEFAULT_PREFS,
    Event,
    both,
    clean_prefs,
    detect,
    digest,
    held,
    in_quiet_hours,
    inr,
    span_words,
    summary,
    summary_due,
    usd,
    wanted,
)
from signal_bot.notify.service import NotifyService

NOON = datetime(2027, 1, 12, 6, 30, tzinfo=timezone.utc)  # 12:00 in India
DEVICE = "ab" * 32


def _bot(n=1, kind="live", name="Live (Old H)", **over) -> dict:
    bot = {
        "n": n,
        "name": name,
        "kind": kind,
        "online": True,
        "state": {"state": "running", "text": "Running"},
        "balance": 1411.76,
        "today": 14.59,
        "today_pct": 1.02,
        "open": [],
        "closed": [],
        "decisions": [],
    }
    bot.update(over)
    return bot


def _overview(*bots, alerts=None) -> dict:
    return {
        "usd_inr": 85.0,
        "bots": list(bots) or [_bot()],
        "alerts": [] if alerts is None else alerts,
    }


def _position(**over) -> dict:
    p = {
        "id": "ord-1",
        "signal": "sig-1",
        "symbol": "SOLUSD",
        "side": "Long",
        "units": 2.0,
        "entry": 192.20,
        "stop": 186.40,
        "initial_stop": 186.40,
        "target": 200.90,
        "protected": True,
        "protective": "verified",
    }
    p.update(over)
    return p


def _trade(**over) -> dict:
    t = {
        "id": "sig-9",
        "symbol": "XRPUSD",
        "side": "Long",
        "pnl": 20.17,
        "r": 1.5,
        "why": "target reached",
        "held_seconds": 8 * 3600,
        "closed_at": "2027-01-12T05:00:00+00:00",
    }
    t.update(over)
    return t


def _then(
    previous_overview: dict, new_overview: dict, at: datetime = NOON, gap: timedelta = timedelta(0)
):
    """Events between two looks: the first only records."""
    _, state = detect(None, previous_overview, at)
    return detect(state, new_overview, at + gap)


# ---------------------------------------------------------------------- wording
def test_money_is_rupees_first_with_indian_grouping():
    assert inr(1411.76, 85) == "₹1,20,000"
    assert inr(-20.17, 85, sign=True) == "−₹1,714" and inr(20.17, 85, sign=True) == "+₹1,714"
    assert inr(0.5, 85) == "₹42.50" and inr(0, 85, sign=True) == "₹0" and inr(None, 85) == "—"
    assert usd(192.2, price=True) == "$192.20" and usd(0.04692, price=True) == "$0.0469"
    assert usd(-53.035, sign=True) == "−$53.03" and usd(12345.6) == "$12,345.60"
    assert both(192.2, 85, price=True) == "₹16,337 ($192.20)"
    assert span_words(8 * 3600) == "8 hours" and span_words(90000) == "1 day 1 hour"
    assert span_words(45 * 60) == "45 minutes" and span_words(None) == ""


def test_the_first_look_only_records():
    busy = _overview(
        _bot(open=[_position()], closed=[_trade()], state={"state": "stopped", "text": "Stopped"})
    )
    events, state = detect(None, busy, NOON)
    assert events == []
    assert state["bots"]["1"]["open"] == ["sig-1"] and state["bots"]["1"]["closed"] == ["sig-9"]
    assert state["bots"]["1"]["mode"] == "stopped"
    assert detect(state, busy, NOON)[0] == []  # and nothing has changed since


def test_a_trade_opening_says_entry_stop_target_and_risk():
    [event], _ = _then(_overview(), _overview(_bot(open=[_position()])))
    assert event.kind == "trade_opened" and event.bot == 1 and not event.safety
    assert event.title == "Live opened SOL long"
    assert event.body == (
        "Entry ₹16,337 ($192.20). Stop ₹15,844. Target ₹17,076. Risking ₹986 (0.8%)."
    )
    assert event.route == {"kind": "position", "bot": 1, "id": "ord-1"}
    assert event.id == "trade_opened:1:sig-1"


def test_a_trade_closing_says_the_result_and_how():
    won, lost = (
        _trade(),
        _trade(
            id="sig-8",
            symbol="DOGEUSDT",
            side="Short",
            pnl=-53.04,
            r=-0.97,
            why="stop loss hit",
            held_seconds=30.5 * 3600,
        ),
    )
    events, _ = _then(_overview(), _overview(_bot(closed=[won, lost])))
    assert [e.title for e in events] == [
        "Live closed DOGE short: −₹4,508",
        "Live closed XRP long: +₹1,714",
    ]
    assert events[1].body == "Target reached after 8 hours. +1.50R (+$20.17)."
    assert (
        events[0].body == "Stop loss hit after 1 day 6 hours. −0.97R (−$53.04)."
    )  # 30.5h rounds to 30
    assert events[1].route == {"kind": "trade", "bot": 1, "id": "sig-9"}
    assert all(e.kind == "trade_closed" and not e.safety for e in events)


def test_signals_not_taken_are_told_apart():
    decided = [
        {
            "id": "d1",
            "symbol": "BNBUSDT",
            "side": "Long",
            "outcome": "missed",
            "why": "nobody was selling at that price, so the order was not filled",
        },
        {
            "id": "d2",
            "symbol": "AVAXUSDT",
            "side": "Short",
            "outcome": "refused",
            "why": "it was too similar to trades already open",
        },
        {"id": "d3", "symbol": "SOLUSDT", "side": "Long", "outcome": "taken", "state": "open"},
    ]
    events, _ = _then(_overview(), _overview(_bot(decisions=decided)))
    assert [(e.kind, e.title) for e in events] == [
        ("signal_passed", "Live passed on AVAX short"),
        ("order_missed", "Live missed BNB long"),
    ]
    assert events[0].body == "Because it was too similar to trades already open."
    assert events[1].body == "Nobody was selling at that price, so the order was not filled."
    assert events[0].route == {"kind": "decisions", "bot": 1}


@pytest.mark.parametrize(
    "before, after, kind, title",
    [
        (
            {"state": "running"},
            {"state": "stopped", "reason": "travelling"},
            "bot_stopped",
            "Live was stopped",
        ),
        ({"state": "stopped"}, {"state": "running"}, "bot_restarted", "Live was restarted"),
        (
            {"state": "running"},
            {
                "state": "halted",
                "text": "Paused after 7 losses in a row",
                "until": "2027-01-14T00:00:00+00:00",
                "reason": "It takes new trades again on 14 Jan, 05:30 IST.",
            },
            "bot_paused",
            "Live: paused after 7 losses in a row",
        ),
        (
            {"state": "halted", "until": "2027-01-14T00:00:00+00:00"},
            {"state": "running"},
            "pause_ended",
            "Live is trading again",
        ),
        ({"state": "waiting"}, {"state": "running"}, "bot_started", "Live has started trading"),
    ],
)
def test_a_change_of_state_is_safety_news(before, after, kind, title):
    [event], _ = _then(_overview(_bot(state=before)), _overview(_bot(state=after)))
    assert (event.kind, event.title) == (kind, title)
    assert event.safety and event.route == {"kind": "bot", "bot": 1}


def test_a_fault_is_news_only_once_it_has_lasted_and_recovery_only_after_a_told_fault():
    lost = {
        "state": "halted",
        "text": "Paused by a safety check",
        "reason": "It lost its live connection to the exchange.",
    }
    _, state = detect(None, _overview(), NOON)
    events, state = detect(state, _overview(_bot(state=lost)), NOON + timedelta(seconds=30))
    assert events == []
    events, state = detect(
        state, _overview(_bot(state={"state": "failed"})), NOON + timedelta(minutes=2)
    )
    assert events == []  # still under three minutes, whatever kind of fault it is now
    events, state = detect(
        state, _overview(_bot(state={"state": "failed"})), NOON + timedelta(minutes=4)
    )
    assert [(e.kind, e.title, e.safety) for e in events] == [
        ("bot_problem", "Live is not working", True)
    ]
    assert (
        detect(state, _overview(_bot(state={"state": "failed"})), NOON + timedelta(minutes=9))[0]
        == []
    )
    events, state = detect(state, _overview(), NOON + timedelta(minutes=10))
    assert [(e.kind, e.title) for e in events] == [("bot_recovered", "Live is working again")]

    held = detect(state, _overview(_bot(state=lost)), NOON + timedelta(minutes=20))[1]
    events, _ = detect(held, _overview(_bot(state=lost)), NOON + timedelta(minutes=24))
    assert [(e.kind, e.title) for e in events] == [("bot_halted", "Live: paused by a safety check")]
    assert events[0].body.startswith("It lost its live connection to the exchange.")


def test_a_bot_restarting_during_a_server_update_says_nothing():
    starting = _overview(_bot(state={"state": "degraded", "text": "Has a problem"}))
    # the notifier's first look finds it starting up, and a minute later it is running
    _, state = detect(None, starting, NOON)
    assert detect(state, _overview(), NOON + timedelta(minutes=1))[0] == []
    # the same while the notifier was already watching: down for a moment, starting, up
    _, state = detect(None, _overview(), NOON)
    down = _overview({"n": 1, "name": "Live (Old H)", "kind": "live", "online": False})
    events, state = detect(state, down, NOON + timedelta(seconds=20))
    more, state = detect(state, starting, NOON + timedelta(seconds=50))
    last, state = detect(state, _overview(), NOON + timedelta(seconds=110))
    assert events + more + last == []
    # but a bot found in trouble at the first look that stays so is reported
    _, state = detect(None, starting, NOON)
    events, _ = detect(state, starting, NOON + timedelta(minutes=3, seconds=1))
    assert [e.title for e in events] == ["Live has a problem"]


def test_state_changes_that_are_not_news():
    for before, after in [("running", "waiting"), ("waiting", "waiting"), ("running", "running")]:
        events, _ = _then(
            _overview(_bot(state={"state": before})), _overview(_bot(state={"state": after}))
        )
        assert events == []
    stopped, _ = _then(
        _overview(), _overview(_bot(state={"state": "stopped", "reason": "travelling"}))
    )
    assert stopped[0].body.startswith("Travelling. No new trades until it is restarted.")


def test_a_silent_bot_is_reported_once_after_five_minutes_and_again_when_back():
    up = _overview(_bot(closed=[_trade()]))
    down = _overview({"n": 1, "name": "Live (Old H)", "kind": "live", "online": False})
    _, state = detect(None, up, NOON)
    events, state = detect(state, down, NOON + timedelta(minutes=1))
    assert events == []
    events, state = detect(state, down, NOON + timedelta(minutes=4))
    assert events == []
    events, state = detect(state, down, NOON + timedelta(minutes=6, seconds=1))
    assert [e.title for e in events] == ["Live is not answering"] and events[0].safety
    assert detect(state, down, NOON + timedelta(minutes=9))[0] == []  # told once
    # it comes back with one more closed trade: both are news, the old trade is not
    back = _overview(_bot(closed=[_trade(id="sig-10"), _trade()]))
    events, state = detect(state, back, NOON + timedelta(minutes=12))
    assert [e.kind for e in events] == ["bot_online", "trade_closed"] and len(
        state["bots"]["1"]["closed"]
    ) == 2
    # a blip shorter than five minutes is never mentioned
    _, state = detect(state, down, NOON + timedelta(minutes=13))
    assert detect(state, back, NOON + timedelta(minutes=14))[0] == []


def test_a_bot_that_was_already_silent_is_not_news_and_does_not_flood_when_it_starts():
    down = _overview({"n": 4, "name": "Pause + H", "kind": "paper", "online": False})
    _, state = detect(None, down, NOON)
    assert detect(state, down, NOON + timedelta(hours=1))[0] == []
    up = _overview(_bot(4, "paper", "Pause + H", closed=[_trade(id=f"t{i}") for i in range(30)]))
    events, state = detect(state, up, NOON + timedelta(hours=2))
    assert events == [] and len(state["bots"]["4"]["closed"]) == 30
    events, _ = detect(
        state,
        _overview(
            _bot(4, "paper", "Pause + H", closed=[_trade(id="new")] + up["bots"][0]["closed"])
        ),
        NOON + timedelta(hours=3),
    )
    assert [e.title for e in events] == ["Pause + H closed XRP long: +₹1,714"]


def test_a_trade_without_its_stop_is_urgent_once_it_has_lasted_two_minutes():
    bare = _position(protected=False, protective="pending")
    _, state = detect(None, _overview(_bot(open=[_position()])), NOON)
    events, state = detect(state, _overview(_bot(open=[bare])), NOON + timedelta(seconds=30))
    assert events == []  # the stop is often a moment behind the entry
    events, state = detect(state, _overview(_bot(open=[bare])), NOON + timedelta(minutes=3))
    assert [e.kind for e in events] == ["unprotected"] and events[0].safety
    assert events[0].title == "Live: SOL has no stop on the exchange"
    assert events[0].body == "Protection reads pending. Check the position now."
    assert detect(state, _overview(_bot(open=[bare])), NOON + timedelta(minutes=9))[0] == []
    # protected again, then bare again: that is a new problem
    _, state = detect(state, _overview(_bot(open=[_position()])), NOON + timedelta(minutes=10))
    _, state = detect(state, _overview(_bot(open=[bare])), NOON + timedelta(minutes=11))
    events, _ = detect(state, _overview(_bot(open=[bare])), NOON + timedelta(minutes=14))
    assert [e.kind for e in events] == ["unprotected"]


def test_critical_alerts_are_sent_once_and_the_heartbeat_never():
    quiet = _overview(alerts=[{"name": "Watchdog", "severity": "none", "heartbeat": True}])
    loud = _overview(
        alerts=[
            {"name": "Watchdog", "severity": "none", "heartbeat": True},
            {
                "name": "BotRestarted",
                "bot": "Main",
                "bot_n": 2,
                "severity": "warning",
                "summary": "restarted",
            },
            {
                "name": "ExchangeAuth",
                "bot": "Live (Old H)",
                "bot_n": 1,
                "severity": "critical",
                "summary": "The exchange refused the sign-in",
                "action": "Check the API key",
                "since": "2027-01-12T06:00:00Z",
            },
        ]
    )
    _, state = detect(None, quiet, NOON)
    events, state = detect(state, loud, NOON)
    assert [(e.kind, e.title, e.body) for e in events] == [
        ("alert", "Live (Old H): The exchange refused the sign-in", "Check the API key.")
    ]
    assert events[0].safety and events[0].route == {"kind": "bot", "bot": 1}
    assert detect(state, loud, NOON)[0] == []
    # alerts that cannot be read (None) keep what was known, so they don't fire again
    _, state = detect(state, {**loud, "alerts": None}, NOON)
    assert detect(state, loud, NOON)[0] == []
    # an alert already firing at the first look is not news
    assert detect(detect(None, loud, NOON)[1], loud, NOON)[0] == []


def test_a_reset_bot_does_not_send_dozens_of_notifications():
    many = [_trade(id=f"t{i}") for i in range(40)]
    events, _ = _then(_overview(), _overview(_bot(closed=many)))
    assert len(events) == 5 and events[-1].title == "Live closed 36 more trades"


# ---------------------------------------------------------------------- settings
def _event(kind="trade_closed", bot_kind="live", safety=False) -> Event:
    return Event(f"{kind}:1:x", kind, 1, bot_kind, "t", "b", NOON.isoformat(), safety)


def test_settings_decide_what_a_phone_gets():
    prefs = dict(DEFAULT_PREFS)
    assert wanted(_event("trade_opened"), prefs) and wanted(_event("trade_closed"), prefs)
    assert wanted(_event("order_missed"), prefs) and not wanted(_event("signal_passed"), prefs)
    assert not wanted(_event("trade_closed", "paper"), prefs) and not wanted(
        _event("trade_closed", "demo"), prefs
    )
    assert wanted(_event("summary"), prefs)
    everything_off = {k: False for k in DEFAULT_PREFS}
    assert not wanted(_event("trade_closed"), everything_off) and not wanted(
        _event("summary"), everything_off
    )
    # safety news cannot be switched off, for any bot
    assert wanted(_event("bot_stopped", "paper", safety=True), everything_off)
    paper_on = {**prefs, "paper_trades": True, "live_passed": True}
    assert wanted(_event("trade_opened", "demo"), paper_on) and not wanted(
        _event("signal_passed", "paper"), paper_on
    )
    assert wanted(_event("signal_passed"), paper_on)


def test_quiet_hours_hold_trade_news_but_never_safety_news():
    prefs = dict(DEFAULT_PREFS)  # 23:00 to 07:00 in India

    def at(hour, minute=0):
        return datetime(2027, 1, 12, hour, minute, tzinfo=timezone(timedelta(hours=5, minutes=30)))

    assert (
        in_quiet_hours(prefs, at(23))
        and in_quiet_hours(prefs, at(2))
        and in_quiet_hours(prefs, at(6, 59))
    )
    assert not in_quiet_hours(prefs, at(7)) and not in_quiet_hours(prefs, at(22, 59))
    daytime = {**prefs, "quiet_from": "13:00", "quiet_to": "15:00"}
    assert in_quiet_hours(daytime, at(14)) and not in_quiet_hours(daytime, at(15))
    assert not in_quiet_hours({**prefs, "quiet": False}, at(2))
    assert not in_quiet_hours({**prefs, "quiet_to": "23:00"}, at(2))  # same start and end: off
    assert held(_event(), prefs, at(2)) and not held(_event(), prefs, at(12))
    assert not held(_event("bot_stopped", safety=True), prefs, at(2))
    assert not held(_event("summary"), prefs, at(2))


def test_settings_from_the_app_are_cleaned():
    got = clean_prefs(
        {
            "live_closed": False,
            "paper_trades": "yes",
            "summary_time": "7:5",
            "quiet_from": "25:00",
            "quiet_to": "06:30",
            "made_up": True,
        }
    )
    assert got == {
        **DEFAULT_PREFS,
        "live_closed": False,
        "summary_time": "07:05",
        "quiet_to": "06:30",
    }
    assert clean_prefs(None) == DEFAULT_PREFS and clean_prefs("junk") == DEFAULT_PREFS


def test_the_morning_digest_names_the_first_three():
    kept = [{"title": f"Live closed {c} long: +₹100"} for c in ("XRP", "SOL", "ETH", "BTC", "ADA")]
    event = digest(kept, NOON)
    assert event.title == "While it was quiet: 5 updates" and event.route == {"kind": "inbox"}
    assert event.body == (
        "Live closed XRP long: +₹100. Live closed SOL long: +₹100. "
        "Live closed ETH long: +₹100. And 2 more."
    )
    assert digest(kept[:1], NOON).title == "While it was quiet: 1 update"


def test_the_daily_summary_goes_once_a_day_at_its_time():
    prefs = dict(DEFAULT_PREFS)  # 21:00 in India = 15:30 UTC
    before, after = (
        datetime(2027, 1, 12, 15, 29, tzinfo=timezone.utc),
        datetime(2027, 1, 12, 15, 30, tzinfo=timezone.utc),
    )
    assert summary_due(prefs, None, before) is None
    assert summary_due(prefs, None, after) == "2027-01-12"
    assert summary_due(prefs, "2027-01-12", after + timedelta(hours=1)) is None
    assert summary_due(prefs, "2027-01-12", after + timedelta(days=1)) == "2027-01-13"
    assert summary_due({**prefs, "daily_summary": False}, None, after) is None


def test_the_daily_summary_reads_the_real_money_bot():
    live = _bot(
        open=[_position()],
        closed=[
            _trade(),
            _trade(id="b", closed_at="2027-01-12T01:00:00+00:00"),
            _trade(id="old", closed_at="2027-01-11T17:00:00+00:00"),
        ],  # 22:30 the day before, in India
    )
    event = summary(_overview(live, _bot(2, "paper", "Main")), NOON)
    assert event.kind == "summary" and event.id == "summary:2027-01-12" and not event.safety
    assert event.title == "Today: +₹1,240 (+1.02%)"
    assert event.body == "2 trades closed, 1 open. Balance ₹1,20,000 ($1,411.76). All bots OK."
    paused = _bot(
        3, "paper", "Third", state={"state": "halted", "until": "2027-01-14T00:00:00+00:00"}
    )
    assert summary(_overview(live, paused), NOON).body.endswith("1 bot on a planned pause.")
    broken = _bot(2, "paper", "Main", state={"state": "failed"})
    assert summary(_overview(live, paused, broken), NOON).body.endswith("1 bot needs a look.")
    flat = summary(_overview(_bot(today=0.0, today_pct=0.0)), NOON)
    assert flat.title == "Today: ₹0 (0.00%)" and flat.body.startswith("0 trades closed, 0 open.")
    assert summary(_overview(_bot(2, "paper", "Main")), NOON) is None  # no real-money bot
    assert summary(_overview({"n": 1, "kind": "live", "online": False}), NOON) is None


# ---------------------------------------------------------------------- Apple push
KEY = ECC.generate(curve="P-256")
KEY_PEM = KEY.export_key(format="PEM")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _apple(answers: dict[str, tuple[int, dict]], seen: list) -> httpx.AsyncClient:
    """A stand-in for Apple: answers per host, records every request."""

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        status, body = answers.get(f"https://{request.url.host}", (200, {}))
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def test_the_provider_token_is_signed_with_the_key_and_reused():
    sender = ApnsSender(KEY_PEM, "ABC123DEFG", "TEAM123456", "com.signalbot.phone")
    token = sender.provider_token(now=1_800_000_000)
    header, claims, signature = token.split(".")
    assert json.loads(_unb64(header)) == {"alg": "ES256", "kid": "ABC123DEFG"}
    assert json.loads(_unb64(claims)) == {"iss": "TEAM123456", "iat": 1_800_000_000}
    verifier = DSS.new(KEY.public_key(), "fips-186-3")
    verifier.verify(SHA256.new(f"{header}.{claims}".encode()), _unb64(signature))  # raises if wrong
    assert len(_unb64(signature)) == 64
    assert sender.provider_token(now=1_800_000_000 + 49 * 60) == token
    assert sender.provider_token(now=1_800_000_000 + 51 * 60) != token


async def test_a_push_carries_the_notification_and_where_it_opens():
    seen: list[httpx.Request] = []
    sender = ApnsSender(
        KEY_PEM, "ABC123DEFG", "TEAM123456", "com.signalbot.phone", client=_apple({}, seen)
    )
    payload = sender.payload(
        "Live opened SOL long",
        "Entry ₹16,337 ($192.20).",
        thread="bot-1",
        route={"kind": "position", "bot": 1, "id": "ord-1"},
    )
    result = await sender.send(DEVICE, payload, collapse="trade_opened:1:sig-1")
    assert result.ok and not result.sandbox
    [request] = seen
    assert str(request.url) == f"{PRODUCTION}/3/device/{DEVICE}"
    assert request.headers["apns-topic"] == "com.signalbot.phone"
    assert request.headers["apns-push-type"] == "alert" and request.headers["apns-priority"] == "10"
    assert request.headers["apns-collapse-id"] == "trade_opened:1:sig-1"
    assert request.headers["authorization"] == f"bearer {sender.provider_token()}"
    assert json.loads(request.content) == {
        "aps": {
            "alert": {"title": "Live opened SOL long", "body": "Entry ₹16,337 ($192.20)."},
            "sound": "default",
            "thread-id": "bot-1",
        },
        "route": {"kind": "position", "bot": 1, "id": "ord-1"},
    }


async def test_a_development_build_is_found_on_apples_sandbox():
    seen: list[httpx.Request] = []
    answers = {PRODUCTION: (400, {"reason": "BadDeviceToken"}), SANDBOX: (200, {})}
    sender = ApnsSender(KEY_PEM, "K", "T", "topic", client=_apple(answers, seen))
    result = await sender.send(DEVICE, {"aps": {}})
    assert (
        result.ok
        and result.sandbox
        and [r.url.host for r in seen] == ["api.push.apple.com", "api.sandbox.push.apple.com"]
    )
    seen.clear()
    again = await sender.send(
        DEVICE, {"aps": {}}, sandbox=True
    )  # remembered: straight to the sandbox
    assert again.ok and [r.url.host for r in seen] == ["api.sandbox.push.apple.com"]


async def test_apples_refusals_are_reported_and_a_dead_phone_is_marked_gone():
    bad_key = ApnsSender(
        KEY_PEM,
        "K",
        "T",
        "topic",
        client=_apple({PRODUCTION: (403, {"reason": "InvalidProviderToken"})}, []),
    )
    result = await bad_key.send(DEVICE, {"aps": {}})
    assert not result.ok and result.reason == "InvalidProviderToken" and not result.gone
    removed = ApnsSender(
        KEY_PEM,
        "K",
        "T",
        "topic",
        client=_apple({PRODUCTION: (410, {"reason": "Unregistered"})}, []),
    )
    assert (await removed.send(DEVICE, {"aps": {}})).gone
    both_bad = {
        PRODUCTION: (400, {"reason": "BadDeviceToken"}),
        SANDBOX: (400, {"reason": "BadDeviceToken"}),
    }
    neither = await ApnsSender(KEY_PEM, "K", "T", "topic", client=_apple(both_bad, [])).send(
        DEVICE, {"aps": {}}
    )
    assert not neither.ok and neither.reason == "BadDeviceToken" and not neither.gone

    def broken(request):
        raise httpx.ConnectError("no route")

    offline = ApnsSender(
        KEY_PEM, "K", "T", "topic", client=httpx.AsyncClient(transport=httpx.MockTransport(broken))
    )
    result = await offline.send(DEVICE, {"aps": {}})
    assert not result.ok and result.reason == "could not reach Apple: ConnectError"


def test_the_key_is_read_from_a_folder_and_its_id_from_the_file_name(tmp_path):
    assert build_sender(str(tmp_path / "missing"), "", "TEAM", "topic") is None
    assert build_sender(str(tmp_path), "", "TEAM", "topic") is None  # empty folder
    (tmp_path / "AuthKey_ABC123DEFG.p8").write_text(KEY_PEM, encoding="utf-8")
    sender = build_sender(str(tmp_path), "", "TEAM123456", "com.signalbot.phone")
    assert sender.key_id == "ABC123DEFG" and sender.team_id == "TEAM123456"
    assert build_sender(str(tmp_path), "OTHERKEY", "TEAM123456", "t").key_id == "OTHERKEY"
    assert build_sender(str(tmp_path), "", "", "topic") is None  # no team id
    other = tmp_path / "odd"
    other.mkdir()
    (other / "push.p8").write_text("not a key", encoding="utf-8")
    assert build_sender(str(other), "", "TEAM", "topic") is None  # no id in the name
    assert build_sender(str(other), "KEYID", "TEAM", "topic") is None  # unreadable key


# ---------------------------------------------------------------------- the notifier
class _World:
    """A bot world the tests change between looks, and a clock they move."""

    def __init__(self):
        self.overview: dict | None = _overview()
        self.now = NOON

    async def fetch(self):
        return copy.deepcopy(self.overview)

    def clock(self):
        return self.now


def _service(tmp_path, world, pushes=None, answers=None, configured=True) -> NotifyService:
    sender = None
    if configured:
        sender = ApnsSender(
            KEY_PEM,
            "K",
            "T",
            "com.signalbot.phone",
            client=_apple(answers or {}, pushes if pushes is not None else []),
        )
    return NotifyService(
        "http://phone/api/overview",
        tmp_path / "notify.json",
        sender,
        fetch=world.fetch,
        clock=world.clock,
    )


def _titles(pushes: list[httpx.Request]) -> list[str]:
    return [json.loads(r.content)["aps"]["alert"]["title"] for r in pushes]


async def _client(service: NotifyService) -> TestClient:
    client = TestClient(TestServer(service.app))
    await client.start_server()
    return client


async def test_a_phone_registers_and_gets_what_its_settings_ask_for(tmp_path):
    world, pushes = _World(), []
    service = _service(tmp_path, world, pushes)
    client = await _client(service)
    try:
        assert (await client.post("/register", json={"token": "nope"})).status == 400
        body = await (await client.post("/register", json={"token": DEVICE.upper()})).json()
        assert (
            body["prefs"] == DEFAULT_PREFS and body["configured"] is True and body["devices"] == 1
        )
        world.overview = _overview(_bot(), _bot(2, "paper", "Main"))
        await service.tick()  # the first look only records
        assert pushes == []

        world.overview = _overview(
            _bot(open=[_position()], closed=[_trade()]),
            _bot(2, "paper", "Main", closed=[_trade(id="p1")]),
        )
        events = await service.tick()
        assert {e.kind for e in events} == {"trade_opened", "trade_closed"} and len(events) == 3
        # the paper bot's trade is not sent (its switch is off) and not in the inbox
        assert _titles(pushes) == ["Live opened SOL long", "Live closed XRP long: +₹1,714"]
        assert json.loads(pushes[0].content)["route"] == {
            "kind": "position",
            "bot": 1,
            "id": "ord-1",
        }
        inbox = await (await client.get("/inbox")).json()
        assert [e["title"] for e in inbox["events"]] == [
            "Live closed XRP long: +₹1,714",
            "Live opened SOL long",
        ]

        # switch the paper bots on, and the next paper trade arrives
        changed = await (
            await client.put("/prefs", json={"token": DEVICE, "prefs": {"paper_trades": True}})
        ).json()
        assert changed["prefs"]["paper_trades"] is True
        assert (await (await client.get(f"/prefs?token={DEVICE}")).json())["prefs"][
            "paper_trades"
        ] is True
        world.overview["bots"][1]["closed"].insert(0, _trade(id="p2", symbol="ETHUSD"))
        await service.tick()
        assert _titles(pushes)[-1] == "Main closed ETH long: +₹1,714"

        # the state survives a restart: nothing is sent twice
        again = _service(tmp_path, world, pushes)
        before = len(pushes)
        await again.tick()
        assert len(pushes) == before and DEVICE in again.devices
        assert (await client.get("/prefs?token=" + "cd" * 32)).status == 404
    finally:
        await client.close()


async def test_quiet_hours_hold_trades_for_one_morning_notification_but_not_safety_news(tmp_path):
    world, pushes = _World(), []
    service = _service(tmp_path, world, pushes)
    service.devices[DEVICE] = {
        "prefs": dict(DEFAULT_PREFS),
        "sandbox": None,
        "held": [],
        "summary_sent": "2027-01-12",
    }
    await service.tick()
    world.now = datetime(2027, 1, 12, 20, 0, tzinfo=timezone.utc)  # 01:30 in India
    world.overview = _overview(
        _bot(
            closed=[_trade(), _trade(id="b", symbol="SOLUSD")],
            state={"state": "stopped", "reason": "by hand"},
        )
    )
    await service.tick()
    assert _titles(pushes) == ["Live was stopped"]  # safety news comes through at once
    assert len(service.devices[DEVICE]["held"]) == 2
    world.now = datetime(2027, 1, 13, 1, 31, tzinfo=timezone.utc)  # 07:01 in India
    await service.tick()
    assert _titles(pushes)[-1] == "While it was quiet: 2 updates"
    assert json.loads(pushes[-1].content)["aps"]["alert"]["body"] == (
        "Live closed SOL long: +₹1,714. Live closed XRP long: +₹1,714."
    )
    assert service.devices[DEVICE]["held"] == []
    await service.tick()
    assert len(pushes) == 2  # and only once


async def test_the_daily_summary_is_sent_once_and_kept_in_the_inbox(tmp_path):
    world, pushes = _World(), []
    service = _service(tmp_path, world, pushes)
    service.devices[DEVICE] = {
        "prefs": dict(DEFAULT_PREFS),
        "sandbox": None,
        "held": [],
        "summary_sent": None,
    }
    await service.tick()
    assert pushes == []  # noon: not yet
    world.now = datetime(2027, 1, 12, 15, 31, tzinfo=timezone.utc)  # 21:01 in India
    await service.tick()
    await service.tick()
    assert _titles(pushes) == ["Today: +₹1,240 (+1.02%)"]
    assert service.state["inbox"][0]["kind"] == "summary"
    world.now += timedelta(days=1)
    await service.tick()
    assert len(pushes) == 2


async def test_without_a_key_nothing_is_sent_but_the_inbox_still_fills(tmp_path):
    world = _World()
    service = _service(tmp_path, world, configured=False)
    client = await _client(service)
    try:
        await service.tick()
        world.overview = _overview(_bot(closed=[_trade()]))
        await service.tick()
        inbox = await (await client.get("/inbox")).json()
        assert inbox["configured"] is False and [e["kind"] for e in inbox["events"]] == [
            "trade_closed"
        ]
        await client.post("/register", json={"token": DEVICE})
        test = await (await client.post("/test", json={"token": DEVICE})).json()
        assert test == {"ok": False, "reason": "push is not set up on the server yet"}
        assert (await (await client.get("/status")).json())["devices"] == 1
        assert (await (await client.get("/healthz")).json()) == {"status": "alive"}
    finally:
        await client.close()


async def test_a_test_push_reports_apples_answer_and_a_dead_phone_is_forgotten(tmp_path):
    world, pushes = _World(), []
    service = _service(
        tmp_path, world, pushes, answers={PRODUCTION: (400, {"reason": "BadDeviceToken"})}
    )
    client = await _client(service)
    try:
        await client.post("/register", json={"token": DEVICE})
        test = await (await client.post("/test", json={"token": DEVICE})).json()
        assert test == {"ok": True, "reason": ""}  # found on the sandbox
        assert service.devices[DEVICE]["sandbox"] is True
        assert (await client.post("/test", json={"token": "ef" * 32})).status == 404
        await client.post("/unregister", json={"token": DEVICE})
        assert service.devices == {}
    finally:
        await client.close()
    gone = _service(tmp_path / "b", world, answers={PRODUCTION: (410, {"reason": "Unregistered"})})
    gone.devices[DEVICE] = {
        "prefs": dict(DEFAULT_PREFS),
        "sandbox": None,
        "held": [],
        "summary_sent": "2027-01-12",
    }
    await gone.tick()
    world.overview = _overview(_bot(closed=[_trade()]))
    await gone.tick()
    assert gone.devices == {}


async def test_a_look_that_cannot_read_the_bots_changes_nothing(tmp_path):
    world, pushes = _World(), []
    service = _service(tmp_path, world, pushes)
    service.devices[DEVICE] = {
        "prefs": dict(DEFAULT_PREFS),
        "sandbox": None,
        "held": [],
        "summary_sent": "2027-01-12",
    }
    await service.tick()
    seen = copy.deepcopy(service.state["seen"])
    world.overview = None
    assert await service.tick() == [] and service.state["seen"] == seen and pushes == []


# ---------------------------------------------------------------------- all of it together
async def test_from_a_bot_to_the_phone_through_every_service(tmp_path):
    """A fake bot, the real phone service, the real notifier and a stand-in for Apple.

    The app registers through the phone service, a bot is stopped through the phone
    service, and the notification about it comes out at Apple's door.
    """
    from aiohttp import web

    from signal_bot.phone.model import BotConfig
    from signal_bot.phone.server import PhoneServer

    bot_state = {"stopped": False}

    async def status(_request):
        return web.json_response(
            {
                "generated_at": NOON.isoformat(),
                "overall": "halted" if bot_state["stopped"] else "healthy",
                "environment": {"bot_label": "LIVE", "venue": "delta"},
                "components": [],
                "risk": {
                    "kill_switch_active": bot_state["stopped"],
                    "kill_switch_reason": "travelling" if bot_state["stopped"] else None,
                    "circuit_breakers": {},
                    "blocking_reason": None,
                },
                "account": {"initial": 1411.76, "equity": 1411.76, "unrealized": 0.0},
                "trades": [],
                "protection": [],
                "orders": [],
                "decisions": [],
                "audit": [],
            }
        )

    async def halt(request):
        assert request.headers["Authorization"] == "Bearer operator-secret"
        bot_state["stopped"] = True
        return web.json_response({"ok": True})

    bot_app = web.Application()
    bot_app.add_routes([web.get("/api/status", status), web.post("/api/risk/halt", halt)])
    bot = TestServer(bot_app)
    await bot.start_server()

    pushes: list[httpx.Request] = []
    world = _World()
    sender = ApnsSender(KEY_PEM, "K", "T", "com.signalbot.phone", client=_apple({}, pushes))
    notifier_server = None
    phone_client = None
    try:
        # the notifier needs the phone service's address and the other way round: the
        # phone service is started first on its own port, then told where the notifier is
        phone = PhoneServer(
            [BotConfig(1, "Live (Old H)", "live", str(bot.make_url("")).rstrip("/"))]
        )
        phone_client = TestClient(TestServer(phone.app))
        await phone_client.start_server()
        overview_url = str(phone_client.make_url("/api/overview"))
        notifier = NotifyService(overview_url, tmp_path / "notify.json", sender, clock=world.clock)
        notifier_server = TestServer(notifier.app)
        await notifier_server.start_server()
        phone.notifier_url = str(notifier_server.make_url("")).rstrip("/")

        # the app registers and reads its settings, all through the phone service
        registered = await (
            await phone_client.post("/api/notify/register", json={"token": DEVICE})
        ).json()
        assert registered["configured"] is True and registered["prefs"]["live_closed"] is True
        saved = await phone_client.put(
            "/api/notify/prefs", json={"token": DEVICE, "prefs": {"quiet": False}}
        )
        assert (await saved.json())["prefs"]["quiet"] is False

        assert await notifier.tick() == [] and pushes == []  # first look: records only

        # the bot is stopped from the phone (Control tab), with the operator token
        stopped = await phone_client.post(
            "/api/bots/1/halt",
            json={"reason": "travelling"},
            headers={"Authorization": "Bearer operator-secret"},
        )
        assert stopped.status == 200
        phone._overview = None  # the phone service's 4-second cache
        events = await notifier.tick()
        assert [e.kind for e in events] == ["bot_stopped"]
        [push] = pushes
        assert push.url.path == f"/3/device/{DEVICE}"
        sent = json.loads(push.content)
        assert sent["aps"]["alert"]["title"] == "Live was stopped"
        assert sent["aps"]["alert"]["body"].startswith(
            "Travelling. No new trades until it is restarted."
        )
        assert sent["route"] == {"kind": "bot", "bot": 1} and sent["aps"]["thread-id"] == "bot-1"

        # and the app's inbox, again through the phone service, has it
        inbox = await (await phone_client.get("/api/notify/inbox")).json()
        assert [e["title"] for e in inbox["events"]] == ["Live was stopped"]
        test = await (await phone_client.post("/api/notify/test", json={"token": DEVICE})).json()
        assert test["ok"] is True and len(pushes) == 2
    finally:
        if phone_client is not None:
            await phone_client.close()
        if notifier_server is not None:
            await notifier_server.close()
        await bot.close()
