"""Phone app: shaping each bot's status, the aggregating server and its compose service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from signal_bot.phone.model import (
    BotConfig,
    alert_rows,
    bot_state,
    bot_view,
    closed_trades,
    decisions,
    next_decision,
    parse_bots,
    watch,
)
from signal_bot.phone.server import STATIC_DIR, STATIC_FILES, PhoneServer

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2027, 1, 12, 16, 1, tzinfo=timezone.utc)  # 21:31 IST
LIVE = BotConfig(1, "Live (Old H)", "live", "http://bot-live:8080")
TOKEN = {"Authorization": "Bearer secret-token"}


def _snapshot(**over) -> dict:
    snap = {
        "generated_at": NOW.isoformat(),
        "overall": "healthy",
        "environment": {"bot_label": "LIVE Delta Old H", "venue": "delta", "strategy": "tp15"},
        "components": [{"name": "Risk governor", "status": "healthy", "detail": "gate open"}],
        "risk": {"kill_switch_active": False, "circuit_breakers": {}, "blocking_reason": None},
        "account": {"initial": 1411.76, "equity": 1452.71, "unrealized": 6.08},
        "equity_curve": [
            {"ts": "2027-01-11T12:00:00+00:00", "equity": 1430.0},
            {"ts": "2027-01-11T18:00:00+00:00", "equity": 1438.71},  # 23:30 IST
            {"ts": "2027-01-12T10:00:00+00:00", "equity": 1446.0},
        ],
        "trades": [
            {
                "symbol": "XRPUSD",
                "side": "buy",
                "net_pnl": 16.71,
                "fees": 0.4,
                "realized_r": 1.5,
                "exit_reason": "take_profit",
                "closed_at": "2027-01-12T16:00:00+00:00",
            },
            {
                "symbol": "DOGEUSD",
                "side": "buy",
                "net_pnl": -8.94,
                "fees": 0.3,
                "realized_r": -1.0,
                "exit_reason": "stop_loss",
                "closed_at": "2027-01-11T00:00:00+00:00",
            },
        ],
        "protection": [
            {
                "client_order_id": "sol-1",
                "symbol": "SOLUSD",
                "side": "buy",
                "size": "3",
                "contract_value": "1",
                "entry": "192.20",
                "mark": 195.68,
                "initial_stop": "186.40",
                "current_stop": "186.40",
                "take_profit": "200.90",
                "protective": "verified",
            },
            {
                "client_order_id": "eth-1",
                "symbol": "ETHUSD",
                "side": "sell",
                "size": "14",
                "contract_value": "0.01",
                "entry": "3514",
                "mark": 3483,
                "initial_stop": "3600",
                "current_stop": "3560",
                "take_profit": "3385",
                "protective": "verified",
            },
        ],
        "orders": [],
        "audit": [],
        "portfolio": {
            "open_risk_pct": 2.2,
            "positions": 2,
            "drawdown_pct": 0.0,
            "loss_streak": 0,
            "loss_pause_until": None,
            "entries_allowed": True,
            "peak_equity": 1452.71,
            "limits": {
                "max_open_risk": 0.06,
                "max_positions": 6,
                "loss_pause_after": 5,
                "loss_pause_hours": 48,
                "drawdown_reduce": 0.2,
                "drawdown_halt": 0.4,
                "risk_per_trade": 0.01,
            },
        },
    }
    snap.update(over)
    return snap


# ---------------------------------------------------------------------- model
def test_parse_bots_reads_the_compose_format_and_rejects_mistakes():
    bots = parse_bots("2|Main|paper|http://bot:8080/; 1|Live (Old H)|live|http://bot-live:8080")
    assert [b.number for b in bots] == [1, 2] and bots[1].url == "http://bot:8080"
    bad_specs = (
        "1|Main|paper",
        "1|Main|real|http://x",
        "1|Main|paper|ftp://x",
        "1|a|paper|http://x;1|b|paper|http://y",
    )
    for bad in bad_specs:
        with pytest.raises(ValueError):
            parse_bots(bad)


def test_bot_view_money_today_and_where_the_balance_comes_from():
    v = bot_view(LIVE, _snapshot(), NOW)
    assert v["online"] and v["state"]["state"] == "running"
    assert v["balance"] == 1452.71 and v["initial"] == 1411.76
    assert round(v["total"], 2) == 40.95
    # "today" is measured from the last balance before midnight IST (the 23:30 IST point)
    assert round(v["today"], 2) == round(1452.71 - 1438.71, 2)
    assert v["stats"]["count"] == 2 and v["stats"]["wins"] == 1 and v["stats"]["win_rate"] == 50.0
    # started with + closed trades + open trades + other = balance, exactly
    parts = v["initial"] + v["stats"]["net"] + v["open_pnl"] + v["other"]
    assert abs(parts - v["balance"]) < 1e-9
    assert v["limits"]["max_open_risk_pct"] == 6.0 and v["limits"]["drawdown_halt_pct"] == 40.0
    assert v["curve"][-1] == [int(NOW.timestamp() * 1000), 1452.71]


def test_open_positions_long_and_short_pnl_and_r():
    v = bot_view(LIVE, _snapshot(), NOW)
    eth, sol = v["open"]  # sorted by symbol
    assert sol["side"] == "Long" and round(sol["pnl"], 2) == 10.44 and round(sol["r"], 2) == 0.6
    assert sol["protected"] and round(sol["risk"], 2) == round((192.20 - 186.40) * 3, 2)
    # short: 14 contracts of 0.01 ETH, price fell 31 -> profit
    assert eth["side"] == "Short" and round(eth["units"], 4) == 0.14
    assert round(eth["pnl"], 2) == round(31 * 0.14, 2) and eth["r"] > 0
    assert round(eth["risk"], 2) == round((3560 - 3514) * 0.14, 2)


@pytest.mark.parametrize(
    "risk,overall,state",
    [
        ({"kill_switch_active": True, "kill_switch_reason": "travelling"}, "halted", "stopped"),
        (
            {
                "blocking_reason": "scheduled_start",
                "entries_not_before": "2026-12-31T18:30:00+00:00",
            },
            "halted",
            "waiting",
        ),
        ({"circuit_breakers": {"stream": "down"}}, "halted", "halted"),
        ({}, "degraded", "degraded"),
        ({}, "failed", "failed"),
    ],
)
def test_bot_state_in_plain_words(risk, overall, state):
    v = bot_view(LIVE, _snapshot(risk=risk, overall=overall), NOW)
    assert v["state"]["state"] == state


def _paused(breakers: dict, **portfolio) -> dict:
    pf = {
        "drawdown_pct": 4.52,
        "loss_streak": 7,
        "loss_pause_until": "2026-12-22T13:26:00+00:00",
        "limits": {"drawdown_halt": 0.2},
        **portfolio,
    }
    risk = {"kill_switch_active": False, "circuit_breakers": breakers}
    return bot_state(_snapshot(risk=risk, overall="halted", portfolio=pf))


def test_a_loss_pause_says_how_many_losses_and_when_it_ends():
    state = _paused({"portfolio_loss_pause": "7 losing trades in a row"})
    assert state["state"] == "halted" and state["text"] == "Paused after 7 losses in a row"
    assert state["reason"] == "It takes new trades again on 22 Dec, 18:56 IST."
    assert state["until"] == "2026-12-22T13:26:00+00:00"
    # a bot from before the pause had its own name reports it as a drawdown
    assert _paused({"portfolio_drawdown": "drawdown 4.52% >= halt 20.0%"}) == {
        **state,
        "checks": ["portfolio_drawdown"],
    }


def test_a_real_drawdown_halt_and_other_safety_checks_read_plainly():
    deep = _paused({"portfolio_drawdown": "x"}, drawdown_pct=21.3, loss_pause_until=None)
    assert deep["text"] == "Paused by a safety check" and deep["until"] is None
    assert deep["reason"] == (
        "The balance is 21.3% below its highest point (limit 20%). No new trades until it recovers."
    )
    both = _paused({"portfolio_drawdown": "x", "portfolio_loss_pause": "y"}, drawdown_pct=21.3)
    assert both["text"] == "Paused after 7 losses in a row"
    assert both["reason"].startswith("It takes new trades again on 22 Dec, 18:56 IST. The balance")
    other = _paused(
        {
            "orphan_position:SOLUSD": "",
            "exchange_stream": "",
            "unresolved_order:ab12": "",
            "odd_one": "",
        },
        loss_pause_until=None,
    )
    assert other["reason"] == (
        "It lost its live connection to the exchange. Odd one. "
        "There is a SOLUSD position on the exchange that the bot did not open. "
        "The result of one order is still unknown."
    )


def test_a_closed_trade_carries_its_plan_and_what_it_risked():
    snap = _snapshot(
        trades=[
            {
                "id": "abc",
                "symbol": "DOGEUSD",
                "side": "sell",
                "entry": "0.05",
                "exit": "0.052",
                "exit_reason": "sl_hit",
                "size": "250",
                "contract_value": "100",
                "net_pnl": -51.0,
                "fees": 0.6,
                "gross_pnl": -50.0,
                "funding": -0.4,
                "realized_r": -1.02,
                "intended_entry": "0.0501",
                "initial_stop": "0.052",
                "final_stop": None,
                "take_profit": "0.047",
                "stop_mode": "fixed",
                "opened_at": "2027-01-10T04:00:00+00:00",
                "closed_at": "2027-01-11T10:30:00+00:00",
            },
            {"symbol": "XRPUSD", "side": "buy", "net_pnl": 5, "exit_reason": "tp_hit"},
        ]
    )
    stopped, bare = closed_trades(snap)
    assert stopped["id"] == "abc" and stopped["side"] == "Short"
    assert stopped["why"] == "stop loss hit" and stopped["exit_kind"] == "stop"
    assert stopped["units"] == 25000 and stopped["target"] == 0.047
    assert stopped["risk"] == pytest.approx(50.0)  # 0.002 a unit on 25,000 units
    assert stopped["pct"] == pytest.approx(-4.0)
    assert stopped["held_seconds"] == 30 * 3600 + 1800
    assert stopped["slippage"] == pytest.approx(-2.5)  # sold 0.0001 lower than planned
    assert stopped["gross"] == -50.0 and stopped["funding"] == -0.4
    # a bot that sends only the basics still lists the trade
    assert bare["why"] == "target reached" and bare["exit_kind"] == "target"
    assert bare["risk"] is None and bare["held_seconds"] is None and bare["units"] is None


def test_decisions_say_taken_refused_or_missed_in_plain_words():
    def sig(status, reason=None, **more):
        return {
            "id": status + (reason or ""),
            "symbol": "SOLUSD",
            "side": "long",
            "status": status,
            "reason": reason,
            "bar_close": "2027-01-12T12:00:00+00:00",
            "created_at": "2027-01-12T12:00:08+00:00",
            "entry": "100",
            "stop": "96",
            "take_profit": None,
            **more,
        }

    rows = decisions(
        _snapshot(
            decisions=[
                sig("triggered", rank=1, batch_size=3, risk_pct=1.0),
                sig("sl"),
                sig("pending"),
                sig("cancelled", "portfolio:correlated_risk", rank=3, batch_size=3),
                sig("cancelled", "portfolio:loss_streak_pause:7 until 2026-12-22T13:"),
                sig("cancelled", "circuit_breaker:portfolio_loss_pause: 7 losing"),
                sig("cancelled", "portfolio:some_new_rule"),
                sig("cancelled", "ioc_no_liquidity"),
                sig("expired", "stale_on_restart"),
                sig("cancelled", "insufficient_margin"),
                sig("expired_no_fill", bar_close=None),
            ]
        )
    )
    assert [(r["outcome"], r["state"]) for r in rows[:3]] == [
        ("taken", "open"),
        ("taken", "closed"),
        ("taken", "placing"),
    ]
    assert rows[0]["rank"] == 1 and rows[0]["of"] == 3 and rows[0]["side"] == "Long"
    assert rows[0]["at"] == "2027-01-12T12:00:00+00:00" and rows[0]["why"] is None
    assert [(r["outcome"], r["why"]) for r in rows[3:]] == [
        ("refused", "it was too similar to trades already open"),
        ("refused", "the bot was paused after a run of losses"),
        ("refused", "a safety check was holding new trades back"),
        ("refused", "some new rule"),
        ("missed", "nobody was selling at that price, so the order was not filled"),
        ("missed", "the bot restarted before it could send the order"),
        ("missed", "the order was not filled (insufficient margin)"),
        ("missed", "the order was not filled"),
    ]
    assert rows[-1]["at"] == "2027-01-12T12:00:08+00:00"  # no bar recorded: when it was made
    assert decisions(_snapshot()) is None  # a bot from before it reported decisions
    assert len(decisions(_snapshot(decisions=[sig("sl")] * 500))) == 60


def test_watch_ranks_coins_by_how_close_they_are_to_a_trade():
    def coin(symbol, close, long_at, short_at, **more):
        return {
            "symbol": symbol,
            "tradable": True,
            "ready": True,
            "as_of": "2027-01-12T12:00:00+00:00",
            "close": close,
            "long_at": long_at,
            "short_at": short_at,
            **more,
        }

    snap = _snapshot(
        trend={
            "params": {"entry_lookback": 55, "breakout_volume_mult": 1.5},
            "watch": [
                coin("BTCUSDT", 100.0, 110.0, 95.0),  # 5% from a short
                coin("ETHUSDT", 200.0, 202.0, 150.0),  # 1% from a long: nearest
                coin("SOLUSDT", 50.0, 50.1, 40.0),  # nearer still, but already held
                coin("XRPUSDT", 2.0, 2.2, None),  # no shorts on this strategy
                coin("NEWUSDT", None, None, None, ready=False),
            ],
        }
    )
    out = watch(snap, [{"symbol": "SOLUSD"}])
    assert [c["symbol"] for c in out["coins"]] == [
        "ETHUSDT",
        "BTCUSDT",
        "XRPUSDT",
        "SOLUSDT",
        "NEWUSDT",
    ]
    eth, btc, xrp, sol, new = out["coins"]
    assert eth["side"] == "Long" and eth["gap_pct"] == pytest.approx(1.0) and not eth["held"]
    assert btc["side"] == "Short" and btc["gap_pct"] == pytest.approx(5.0)
    assert btc["long_gap_pct"] == pytest.approx(10.0)
    assert xrp["short_gap_pct"] is None and xrp["gap_pct"] == pytest.approx(10.0)
    assert sol["held"] and sol["ready"] and not new["ready"] and new["gap_pct"] is None
    assert out["as_of"] == "2027-01-12T12:00:00+00:00"
    assert out["volume_mult"] == 1.5 and out["lookback"] == 55
    assert watch(_snapshot(), []) is None  # a bot from before it reported the levels


def test_unreachable_bot_and_a_bot_with_no_account():
    off = bot_view(LIVE, None, NOW, "ClientConnectorError")
    assert not off["online"] and off["state"]["state"] == "offline" and "balance" not in off
    bare = bot_view(
        LIVE,
        _snapshot(account=None, equity_curve=[], trades=[], protection=[], portfolio=None),
        NOW,
    )
    assert bare["balance"] is None and bare["curve"] == [] and bare["limits"] is None


def test_a_short_curve_still_gives_today():
    snap = _snapshot(
        equity_curve=[{"ts": (NOW - timedelta(minutes=5)).isoformat(), "equity": 1450.0}], trades=[]
    )
    v = bot_view(LIVE, snap, NOW)
    assert v["today"] is not None and len(v["curve"]) >= 2


def test_next_decision_is_the_next_four_hour_close():
    assert next_decision(NOW) == datetime(2027, 1, 12, 20, 0, tzinfo=timezone.utc)
    late = datetime(2027, 1, 12, 22, 5, tzinfo=timezone.utc)
    assert next_decision(late) == datetime(2027, 1, 13, 0, 0, tzinfo=timezone.utc)


def test_alert_rows_keep_only_firing_alerts_newest_first():
    raw = [
        {
            "labels": {"alertname": "A", "bot": "Main"},
            "annotations": {"summary": "old"},
            "status": {"state": "active"},
            "startsAt": "2027-01-10T00:00:00Z",
        },
        {
            "labels": {"alertname": "B"},
            "annotations": {},
            "status": {"state": "suppressed"},
            "startsAt": "2027-01-11T00:00:00Z",
        },
        {
            "labels": {"alertname": "C"},
            "annotations": {"summary": "new"},
            "status": {"state": "active"},
            "startsAt": "2027-01-12T00:00:00Z",
        },
    ]
    assert [a["summary"] for a in alert_rows(raw)] == ["new", "old"]


def test_alerts_name_the_bot_and_mark_the_heartbeat():
    raw = [
        {
            "labels": {
                "alertname": "BotRestarted",
                "instance": "bot-live:8080",
                "severity": "warning",
            },
            "annotations": {"summary": "restarted", "action": "Check the logs."},
            "startsAt": "2027-01-12T00:00:00Z",
        },
        {
            "labels": {"alertname": "Watchdog", "severity": "none"},
            "annotations": {"summary": "Heartbeat"},
            "startsAt": "2027-01-01T00:00:00Z",
        },
        {
            "labels": {"alertname": "DiskFull", "instance": "node:9100", "severity": "critical"},
            "annotations": {},
            "startsAt": "2027-01-11T00:00:00Z",
        },
    ]
    restarted, disk, heartbeat = alert_rows(raw, [LIVE])
    assert restarted["bot"] == "Live (Old H)" and restarted["bot_n"] == 1
    assert restarted["action"] == "Check the logs." and restarted["heartbeat"] is False
    assert disk["bot"] == "node:9100" and disk["bot_n"] is None
    assert heartbeat["heartbeat"] is True


# ---------------------------------------------------------------------- server
async def _fake_bot(snapshot: dict, seen: list) -> TestServer:
    async def status(request):
        return web.json_response(snapshot)

    async def risk(request):
        seen.append(
            {
                "path": request.path,
                "auth": request.headers.get("Authorization"),
                "body": await request.json(),
            }
        )
        return web.json_response({"ok": True})

    app = web.Application()
    app.add_routes([web.get("/api/status", status), web.post("/api/risk/{action}", risk)])
    server = TestServer(app)
    await server.start_server()
    return server


def _url(server: TestServer) -> str:
    return str(server.make_url("")).rstrip("/")


async def test_overview_combines_bots_and_marks_the_unreachable_one():
    bot = await _fake_bot(_snapshot(), [])
    phone = PhoneServer(
        [
            BotConfig(1, "Live", "live", _url(bot)),
            BotConfig(2, "Main", "paper", "http://127.0.0.1:9"),  # nothing listens here
        ],
        timeout=2,
    )
    client = TestClient(TestServer(phone.app))
    await client.start_server()
    try:
        r = await client.get("/api/overview")
        body = await r.json()
        assert r.status == 200 and body["usd_inr"] == 85.0
        live, main = body["bots"]
        assert live["online"] and live["balance"] == 1452.71
        assert not main["online"] and main["state"]["state"] == "offline"
        assert body["alerts"] is None  # no Alertmanager configured
    finally:
        await client.close()
        await bot.close()


async def test_stop_and_restart_pass_the_phones_token_through():
    seen: list = []
    bot = await _fake_bot(_snapshot(), seen)
    phone = PhoneServer([BotConfig(1, "Live", "live", _url(bot))])
    client = TestClient(TestServer(phone.app))
    await client.start_server()
    try:
        r = await client.post("/api/bots/1/halt", json={"reason": "travelling"}, headers=TOKEN)
        assert r.status == 200
        body = {"reason": "back home", "confirm": "RESUME"}
        assert (await client.post("/api/bots/1/resume", json=body, headers=TOKEN)).status == 200
        assert seen[0] == {
            "path": "/api/risk/halt",
            "auth": "Bearer secret-token",
            "body": {"reason": "travelling", "operator": "phone"},
        }
        assert seen[1]["body"]["confirm"] == "RESUME"
        # no token: refused here, and the bot is never asked
        assert (await client.post("/api/bots/1/halt", json={"reason": "x"})).status == 401
        assert len(seen) == 2
        assert (await client.post("/api/bots/9/halt", json={}, headers=TOKEN)).status == 404
        assert (await client.post("/api/bots/1/delete", json={}, headers=TOKEN)).status == 404
    finally:
        await client.close()
        await bot.close()


async def test_app_files_are_served_with_a_strict_policy_and_nothing_else():
    client = TestClient(TestServer(PhoneServer([LIVE]).app))
    await client.start_server()
    try:
        r = await client.get("/")
        assert r.status == 200 and "script-src 'self'" in r.headers["Content-Security-Policy"]
        assert '<script src="/app.js"' in await r.text()
        for name in STATIC_FILES:
            assert (await client.get(f"/{name}")).status == 200, name
        assert (await client.get("/model.py")).status == 404
        assert (await client.get("/api/candles?symbol=../etc&resolution=4h")).status == 400
        assert (await client.get("/api/candles?symbol=BTCUSD&resolution=7m")).status == 400
    finally:
        await client.close()


async def test_candles_for_a_past_window_are_asked_once_and_bounded():
    asked: list[dict] = []

    async def history(request: web.Request) -> web.Response:
        asked.append(dict(request.query))
        start = int(request.query["start"])
        rows = [
            {"time": start + 3600, "open": 2, "high": 3, "low": 1, "close": 2.5},
            {"time": start, "open": 1, "high": 2, "low": 0.5, "close": 2},
            {"time": start + 7200, "open": "bad"},
        ]
        return web.json_response({"success": True, "result": rows})

    app = web.Application()
    app.add_routes([web.get("/v2/history/candles", history)])
    delta = TestServer(app)
    await delta.start_server()
    client = TestClient(TestServer(PhoneServer([LIVE], candles_url=_url(delta)).app))
    await client.start_server()
    try:
        url = "/api/candles?symbol=DOGEUSDT&resolution=1h&start=1767225700&end=1767312000"
        body = await (await client.get(url)).json()
        assert body["symbol"] == "DOGEUSD"
        assert body["candles"] == [
            [1767225600, 1.0, 2.0, 0.5, 2.0],
            [1767229200, 2.0, 3.0, 1.0, 2.5],
        ]
        assert asked[0]["start"] == "1767225600" and asked[0]["end"] == "1767312000"
        await client.get(url)
        assert len(asked) == 1  # a finished window is cached
        for bad in (
            "start=1767225600",  # no end
            "start=abc&end=1767312000",
            "start=1767312000&end=1767225600",  # backwards
            "start=1000000000&end=1767312000",  # far more than 500 candles
        ):
            r = await client.get(f"/api/candles?symbol=DOGEUSD&resolution=1h&{bad}")
            assert r.status == 400, bad
        assert len(asked) == 1
    finally:
        await client.close()
        await delta.close()


def test_every_app_file_exists_and_money_goes_through_one_formatter():
    for name in [*STATIC_FILES, "index.html"]:
        assert (STATIC_DIR / name).is_file(), name
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    # M() and MI() always print rupees with dollars beside them
    assert "function M(" in js and "const MI =" in js and "usd_inr" in js


# ---------------------------------------------------------------------- deploy
def test_phone_service_is_private_holds_no_secret_and_points_at_real_bots():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    phone = services["phone"]
    assert phone["ports"] == ["127.0.0.1:8090:8080"] and phone["restart"] == "unless-stopped"
    assert "env_file" not in phone, "the phone app must not get the bots' secrets"
    env = phone["environment"]
    assert not any(word in k for k in env for word in ("TOKEN", "SECRET", "KEY", "PASSWORD"))
    spec = env["PHONE_BOTS"].removeprefix("${PHONE_BOTS:-").removesuffix("}")
    bots = parse_bots(spec)
    assert [b.kind for b in bots].count("live") == 1
    for b in bots:
        host = b.url.split("//")[1].split(":")[0]
        assert host in services, f"{b.name} points at {host}, which is not a compose service"
    assert next(b for b in bots if b.kind == "live").url.startswith("http://bot-live:")


def test_the_notifier_alone_holds_apples_key_and_is_not_published():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    notifier, phone = services["notifier"], services["phone"]
    assert notifier["command"] == ["signal-bot-notify"] and notifier["restart"] == "unless-stopped"
    assert "ports" not in notifier, "the app reaches the notifier through the phone service only"
    assert "env_file" not in notifier, "the notifier must not get the bots' secrets"
    env = notifier["environment"]
    # it is told where the key file is; the key itself is never in the environment
    assert (
        env["APNS_KEY_DIR"] == "/run/apns" and "./secrets/apns:/run/apns:ro" in notifier["volumes"]
    )
    assert not any(
        word in k for k in env for word in ("TOKEN", "SECRET", "PASSWORD", "DELTA", "BINANCE")
    )
    assert env["NOTIFY_OVERVIEW_URL"] == "http://phone:8080/api/overview"
    assert phone["environment"]["PHONE_NOTIFIER_URL"] == f"http://notifier:{env['NOTIFY_PORT']}"
    assert "notifier-data" in compose["volumes"]
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "secrets/" in ignored, "Apple's push key must never be committed"


async def test_the_app_reaches_the_notifier_only_through_allowed_requests():
    client = TestClient(TestServer(PhoneServer([LIVE]).app))
    await client.start_server()
    try:
        # no notifier on this server: the app is told so
        assert (await client.get("/api/notify/inbox")).status == 503
        assert (await client.get("/api/notify/secrets")).status == 404
        assert (await client.delete("/api/notify/inbox")).status == 404
        assert (await client.get("/api/notify/register")).status == 404  # POST only
    finally:
        await client.close()
    down = TestClient(TestServer(PhoneServer([LIVE], notifier_url="http://127.0.0.1:9").app))
    await down.start_server()
    try:
        assert (await down.get("/api/notify/status")).status == 502
    finally:
        await down.close()
