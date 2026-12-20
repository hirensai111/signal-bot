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
    bot_view,
    next_decision,
    parse_bots,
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
