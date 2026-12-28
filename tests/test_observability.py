"""Ops server, status aggregation, structured logs and dashboard/metric consistency."""

import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import func, select

from signal_bot.db.models import Fill, Order, Signal, TradeResult
from signal_bot.observability import metrics
from signal_bot.observability.logging import JsonFormatter, bind
from signal_bot.observability.positions import PositionView
from signal_bot.observability.server import OpsServer
from signal_bot.observability.status import StatusService
from signal_bot.phone.model import BotConfig, bot_view
from tests.harness import Harness

TOKEN = "t0ken-for-tests"


@pytest.fixture
async def ops(tmp_path):
    h = await Harness.create(tmp_path)
    view = PositionView(h.bus)
    status = StatusService(
        environment={"exec_mode": "simulation", "venue": "sim"},
        governor=h.governor,
        bus=h.bus,
        order_store=h.store,
        session_factory=h.raw_factory,
        reconciler=h.reconciler,
        adapter=h.venue,
        position_view=view,
    )
    server = OpsServer(status, h.governor, h.raw_factory, operator_token=TOKEN)
    client = TestClient(TestServer(server.app))
    await client.start_server()
    yield h, client, view
    await client.close()
    await h.close()


def _auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


async def test_metrics_health_and_dashboard(ops):
    _, client, _ = ops
    r = await client.get("/metrics")
    assert r.status == 200 and "signalbot_kill_switch_active" in await r.text()
    assert (await client.get("/healthz")).status == 200
    page = await client.get("/")
    assert page.status == 200 and "Halt trading" in await page.text()
    assert page.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]


async def test_status_reports_trades_positions_and_components(ops):
    h, client, view = ops
    sig = await h.make_signal()
    await h.submit(sig)
    await view.drain()
    body = await (await client.get("/api/status")).json()
    assert body["overall"] in ("healthy", "degraded")
    assert body["positions"][0]["symbol"] == "BTCUSD"
    assert body["orders"][0]["state"] == "filled"
    assert {c["name"] for c in body["components"]} >= {"Risk governor", "Event journal"}
    held = body["protection"][0]
    assert float(held["contract_value"]) > 0
    assert held["mark"] is None  # no trend pipeline here: no 4h close to mark against
    assert body["trades"] == []


async def test_halt_requires_token_and_reason_and_is_audited(ops):
    h, client, _ = ops
    assert (await client.post("/api/risk/halt", json={"reason": "x"})).status == 401
    assert (
        await client.post("/api/risk/halt", json={"reason": "x"}, headers=_auth("nope"))
    ).status == 401
    assert (await client.post("/api/risk/halt", json={"reason": ""}, headers=_auth())).status == 400
    r = await client.post(
        "/api/risk/halt", json={"reason": "spread blew out", "operator": "ana"}, headers=_auth()
    )
    assert r.status == 200
    ready = await client.get("/readyz")
    assert ready.status == 503
    assert "kill_switch_active" in (await ready.json())["reasons"][0]
    audit = (await (await client.get("/api/status")).json())["audit"]
    assert [a["succeeded"] for a in audit] == [True, False, False]
    assert audit[0]["actor"] == "ops:ana"


async def test_resume_requires_typed_confirmation(ops):
    h, client, _ = ops
    await client.post("/api/risk/halt", json={"reason": "drill"}, headers=_auth())
    r = await client.post("/api/risk/resume", json={"reason": "checked"}, headers=_auth())
    assert r.status == 400 and h.governor.gate_open()[0] is False
    r = await client.post(
        "/api/risk/resume", json={"reason": "checked", "confirm": "RESUME"}, headers=_auth()
    )
    assert r.status == 200 and h.governor.gate_open() == (True, None)


async def test_repeated_bad_tokens_throttle_resume_from_that_address(ops):
    _, client, _ = ops
    for _ in range(10):
        await client.post("/api/risk/halt", json={"reason": "xyz"}, headers=_auth("bad"))
    r = await client.post(
        "/api/risk/resume", json={"reason": "xyz", "confirm": "RESUME"}, headers=_auth()
    )
    assert r.status == 429


async def test_control_endpoints_disabled_without_token(tmp_path):
    h = await Harness.create(tmp_path)
    status = StatusService({}, h.governor, h.bus, h.store, h.raw_factory)
    client = TestClient(TestServer(OpsServer(status, h.governor, h.raw_factory, "").app))
    await client.start_server()
    r = await client.post("/api/risk/halt", json={"reason": "abc"}, headers=_auth(""))
    assert r.status == 403
    await client.close()
    await h.close()


async def test_status_survives_database_outage(ops):
    h, client, view = ops
    sig = await h.make_signal()
    await h.submit(sig)
    await view.drain()
    h.factory.down = True
    h.governor.session_factory = h.factory
    body = await (await client.get("/api/status")).json()
    assert "error" in body["risk"]
    assert body["positions"][0]["symbol"] == "BTCUSD"  # visibility kept


def test_a_real_exchange_account_is_not_called_a_paper_broker():
    """The live bot's health list names the exchange account and survives having no reading."""

    class Account:
        venue = "delta"

        def __init__(self):
            self.equity_curve = []
            self.summary = None

        def account_summary(self):
            return self.summary

    account = Account()
    status = StatusService(
        environment={},
        governor=None,
        bus=None,
        order_store=None,
        session_factory=None,
        adapter=account,
    )

    def line():
        [comp] = [c for c in status.components() if c["name"] in names]
        return comp

    names = ("Exchange account", "Paper broker")

    # before the first wallet reading the adapter has no summary: no crash, and it says so
    assert line() == {
        "name": "Exchange account",
        "status": "starting",
        "detail": "no balance reading yet",
    }

    now = datetime.now(timezone.utc)
    account.summary = {"initial": 100.0, "equity": 100.0, "book_source_error": None}
    account.equity_curve = [{"ts": (now - timedelta(seconds=30)).isoformat(), "equity": 100.0}]
    fresh = line()
    assert fresh["name"] == "Exchange account" and fresh["status"] == "healthy"
    assert "balance read" in fresh["detail"]

    account.equity_curve = [{"ts": (now - timedelta(hours=1)).isoformat(), "equity": 100.0}]
    assert line()["status"] == "degraded"

    # the paper broker keeps its own name
    account.venue = "paper"
    assert line() == {
        "name": "Paper broker",
        "status": "healthy",
        "detail": "matching on live order books",
    }


def test_json_logs_carry_correlation_context():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "order %s", ("sent",), None)
    with bind(correlation_id="sig-1", order_id="sig_abc"):
        doc = json.loads(JsonFormatter(static={"env": "paper"}).format(record))
    assert doc["msg"] == "order sent"
    assert (
        doc["correlation_id"] == "sig-1" and doc["order_id"] == "sig_abc" and doc["env"] == "paper"
    )


def test_dashboards_and_alerts_only_reference_real_metrics():
    names = set()
    for m in metrics.REGISTRY.collect():
        names |= {m.name, m.name + "_total", m.name + "_bucket"}
    text = (
        Path("deploy/grafana/dashboards/signal-bot.json").read_text()
        + Path("deploy/prometheus/alerts.yml").read_text()
    )
    used = set(re.findall(r"signalbot_[a-z_]+", text))
    # Written by deploy/backup/backup.sh and exported by node-exporter, not by the bot
    # (tests/test_deploy.py checks the script really emits them).
    external = {
        "signalbot_backup_last_success_timestamp_seconds",
        "signalbot_backup_last_size_bytes",
    }
    assert used and used - external <= names, used - external - names


async def test_body_cannot_override_audited_actor_or_ip(ops):
    h, client, _ = ops
    await client.post(
        "/api/risk/halt",
        json={"reason": "drill", "operator": "ana", "actor": "execution_engine", "ip": "10.9.9.9"},
        headers=_auth(),
    )
    audit = (await (await client.get("/api/status")).json())["audit"]
    assert audit[0]["actor"] == "ops:ana"


async def test_failed_guesses_never_block_a_valid_halt(ops):
    h, client, _ = ops
    for _ in range(12):
        await client.post("/api/risk/halt", json={"reason": "xyz"}, headers=_auth("bad"))
    r = await client.post("/api/risk/halt", json={"reason": "real emergency"}, headers=_auth())
    assert r.status == 200 and h.governor.gate_open()[0] is False


async def test_status_lists_closed_trades_newest_first(ops):
    h, client, _ = ops
    t0 = datetime(2026, 11, 20, 8, tzinfo=timezone.utc)
    async with h.raw_factory() as session:
        for i, (pnl, r) in enumerate([(-50, "-1"), (120, "2.4")]):
            session.add(
                TradeResult(
                    signal_id=uuid.uuid4(),
                    venue="paper",
                    symbol="ETHUSD",
                    side="long",
                    intended_entry=Decimal("100"),
                    actual_entry=Decimal("100.5"),
                    exit_price=Decimal("110"),
                    exit_reason="trail",
                    size_requested=Decimal("2"),
                    size_filled=Decimal("2"),
                    gross_pnl=Decimal(pnl),
                    fees=Decimal("1.25"),
                    funding=Decimal("0"),
                    net_pnl=Decimal(pnl),
                    signal_r=Decimal(r),
                    realized_r=Decimal(r),
                    entry_slippage_bps=Decimal("0"),
                    closed_at=t0 + timedelta(hours=i),
                )
            )
        await session.commit()
    body = await (await client.get("/api/status")).json()
    newest, older = body["trades"]
    assert newest["net_pnl"] == 120 and newest["realized_r"] == 2.4
    assert float(newest["entry"]) == 100.5 and newest["exit_reason"] == "trail"
    assert older["net_pnl"] == -50 and older["realized_r"] == -1
    assert newest["closed_at"].startswith("2026-11-20T09:00")


async def test_a_closed_trade_carries_the_plan_it_was_opened_with(ops):
    h, client, view = ops
    sig = await h.make_signal()
    await h.submit(sig)
    await view.drain()
    held = (await (await client.get("/api/status")).json())["protection"][0]
    assert held["opened_at"]
    async with h.raw_factory() as session:
        order = (await session.execute(select(Order).where(Order.signal_id == sig.id))).scalar_one()
        first_fill = (
            await session.execute(
                select(func.min(Fill.occurred_at)).where(Fill.order_id == order.id)
            )
        ).scalar_one()
        session.add(
            TradeResult(
                signal_id=sig.id,
                venue="paper",
                symbol=order.symbol,
                side="long",
                intended_entry=order.intended_entry,
                actual_entry=order.avg_fill_price,
                exit_price=order.stop_loss_price,
                exit_reason="sl_hit",
                size_requested=order.size,
                size_filled=order.filled_size,
                gross_pnl=Decimal("-48"),
                fees=Decimal("1.5"),
                funding=Decimal("-0.5"),
                net_pnl=Decimal("-50"),
                signal_r=Decimal("-1"),
                realized_r=Decimal("-1"),
                entry_slippage_bps=Decimal("1.5"),
                closed_at=datetime(2026, 11, 20, 8, tzinfo=timezone.utc),
            )
        )
        # a trade whose order is gone still lists, with the plan empty
        session.add(
            TradeResult(
                signal_id=uuid.uuid4(),
                venue="paper",
                symbol="ETHUSD",
                side="long",
                intended_entry=Decimal("100"),
                actual_entry=Decimal("100"),
                exit_price=Decimal("110"),
                exit_reason="tp_hit",
                size_requested=Decimal("2"),
                size_filled=Decimal("2"),
                gross_pnl=Decimal("20"),
                fees=Decimal("0"),
                funding=Decimal("0"),
                net_pnl=Decimal("20"),
                signal_r=Decimal("1"),
                realized_r=Decimal("1"),
                entry_slippage_bps=Decimal("0"),
                closed_at=datetime(2026, 11, 19, 8, tzinfo=timezone.utc),
            )
        )
        await session.commit()
    stopped, orphan = (await (await client.get("/api/status")).json())["trades"]
    assert stopped["id"] == str(sig.id)
    assert float(stopped["initial_stop"]) == float(order.stop_loss_price)
    assert float(stopped["take_profit"]) == float(order.take_profit_price)
    assert float(stopped["contract_value"]) == float(order.contract_value)
    assert stopped["opened_at"] == first_fill.replace(tzinfo=timezone.utc).isoformat() or (
        stopped["opened_at"] == first_fill.isoformat()
    )
    assert stopped["gross_pnl"] == -48 and stopped["funding"] == -0.5
    assert stopped["entry_slippage_bps"] == 1.5 and stopped["stop_mode"] == "fixed"
    assert orphan["net_pnl"] == 20 and orphan["opened_at"] is None
    assert orphan["initial_stop"] is None and orphan["take_profit"] is None


async def test_status_lists_decisions_taken_and_refused(ops):
    h, client, view = ops
    taken = await h.make_signal()
    await h.submit(taken)
    await view.drain()
    async with h.raw_factory() as session:
        session.add(
            Signal(
                id=uuid.uuid4(),
                symbol="DOGEUSDT",
                side="short",
                entry=Decimal("0.05"),
                stop_loss=Decimal("0.052"),
                take_profit=Decimal("0.047"),
                leverage=5,
                risk_pct=Decimal("0"),
                account_size_assumed=Decimal("10000"),
                est_hold_minutes=240,
                pattern_features={
                    "bar_close": "2026-11-20T08:00:00+00:00",
                    "rank": 2,
                    "batch_size": 3,
                    "strength": 1.4,
                },
                created_at=datetime(2031, 1, 1, tzinfo=timezone.utc),  # newest
                status="cancelled",
                cancelled_reason="portfolio:correlated_risk",
                strategy="trend_breakout",
            )
        )
        await session.commit()
    refused, accepted = (await (await client.get("/api/status")).json())["decisions"]
    assert refused["symbol"] == "DOGEUSDT" and refused["status"] == "cancelled"
    assert refused["reason"] == "portfolio:correlated_risk" and refused["rank"] == 2
    assert refused["bar_close"] == "2026-11-20T08:00:00+00:00"
    assert float(refused["take_profit"]) == 0.047
    assert accepted["id"] == str(taken.id) and accepted["status"] == "triggered"
    assert accepted["reason"] is None and accepted["bar_close"] is None


async def test_the_phone_app_reads_what_a_real_bot_reports(ops):
    """The bot's own status, not sample data, through the phone service's shaping."""
    h, client, view = ops
    sig = await h.make_signal()
    await h.submit(sig)
    await view.drain()
    snapshot = await (await client.get("/api/status")).json()
    cfg = BotConfig(2, "Main", "paper", "http://bot:8080")
    shaped = bot_view(cfg, snapshot, datetime.now(timezone.utc))
    [decision] = shaped["decisions"]
    assert decision["id"] == str(sig.id) and decision["outcome"] == "taken"
    assert decision["state"] == "open" and decision["side"] == "Long" and decision["why"] is None
    [held] = shaped["open"]
    assert held["signal"] == str(sig.id) and held["opened_at"]  # the decision finds its position
    assert shaped["watch"] is None  # no trend pipeline in this harness
    assert shaped["closed"] == [] and shaped["online"] is True


def test_position_mark_is_latest_4h_close_in_venue_prices():
    history = SimpleNamespace(last_close_price=lambda s: {"BTCUSDT": 60000.0}.get(s))
    adapter = SimpleNamespace(binance_symbol=lambda s: {"BTCUSD": "BTCUSDT"}.get(s))
    trend = SimpleNamespace(history=history, portfolio=SimpleNamespace(adapter=adapter))
    status = StatusService({}, None, None, None, None, trend=trend)
    order = SimpleNamespace(symbol="BTCUSD", price_basis=25)
    assert status._mark(order) == 60025.0
    assert status._mark(SimpleNamespace(symbol="XYZUSD", price_basis=None)) is None
    assert StatusService({}, None, None, None, None)._mark(order) is None


async def test_open_trades_show_the_live_price_and_say_when_it_is_only_the_4h_close():
    order = SimpleNamespace(
        client_order_id="sig_1", symbol="BTCUSD", side="sell", filled_size=Decimal("5"),
        avg_fill_price=Decimal("65000"), trail_mode=None, stop_loss_price=Decimal("66000"),
        current_stop_price=None, take_profit_price=None, trail_distance=None, best_price=None,
        price_basis=25, contract_value=Decimal("0.001"), stop_updated_at=None, time_stop_at=None,
        protective_status="confirmed", submitted_at=None, created_at=None, signal_id="s",
    )  # fmt: skip

    class Store:
        async def in_states(self, states):
            return [order]

    history = SimpleNamespace(last_close_price=lambda s: 60000.0)
    prices = {"BTCUSD": Decimal("61234.5")}
    adapter = SimpleNamespace(binance_symbol=lambda s: "BTCUSDT", live_mark=prices.get)
    trend = SimpleNamespace(history=history, portfolio=SimpleNamespace(adapter=adapter))
    status = StatusService({}, None, None, Store(), None, adapter=adapter, trend=trend)
    [row] = await status.protection()
    assert row["mark"] == 61234.5 and row["mark_live"] is True
    prices.clear()  # no recent reading
    [row] = await status.protection()
    assert row["mark"] == 60025.0 and row["mark_live"] is False
