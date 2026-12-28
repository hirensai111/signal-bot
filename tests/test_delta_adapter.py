"""Delta adapter: error classification and payload normalisation."""

import asyncio
from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from signal_bot.execution.adapter import (
    AmbiguousOrderOutcome,
    AuthenticationFailed,
    ExchangeUnavailable,
    OrderRejected,
    OrderRequest,
    VenueOrderState,
)
from signal_bot.execution.delta_adapter import (
    DeltaExchangeAdapter,
    normalize_ws_message,
    parse_book,
    parse_order,
)

REQ = OrderRequest(
    "sig_abc",
    "BTCUSD",
    "buy",
    Decimal("10"),
    "limit_ioc",
    Decimal("65000"),
    Decimal("64000"),
    Decimal("67000"),
)


def _adapter(**client_methods):
    client = MagicMock()
    for name, value in client_methods.items():
        setattr(client, name, value)
    return DeltaExchangeAdapter(client)


def _http_error(status):
    return aiohttp.ClientResponseError(MagicMock(), (), status=status, message=f"HTTP {status}")


@pytest.mark.parametrize(
    "exc,expected",
    [
        (TimeoutError(), AmbiguousOrderOutcome),
        (aiohttp.ServerDisconnectedError(), AmbiguousOrderOutcome),
        (_http_error(502), AmbiguousOrderOutcome),
        (_http_error(503), AmbiguousOrderOutcome),
        (_http_error(400), OrderRejected),
        (_http_error(429), OrderRejected),
        (_http_error(401), AuthenticationFailed),
        (_http_error(403), AuthenticationFailed),
        (aiohttp.ClientConnectorError(MagicMock(), OSError("refused")), OrderRejected),
    ],
)
async def test_placement_errors_are_classified(exc, expected):
    adapter = _adapter(place_bracket_order=AsyncMock(side_effect=exc))
    with pytest.raises(expected):
        await adapter.place_order(REQ)


async def test_success_without_order_id_is_ambiguous():
    adapter = _adapter(place_bracket_order=AsyncMock(return_value={"success": True, "result": {}}))
    with pytest.raises(AmbiguousOrderOutcome):
        await adapter.place_order(REQ)


async def test_success_false_is_rejected():
    adapter = _adapter(
        place_bracket_order=AsyncMock(return_value={"success": False, "error": {"code": "x"}})
    )
    with pytest.raises(OrderRejected):
        await adapter.place_order(REQ)


# What Delta answers for an order it no longer finds by client id (production, 28 Dec 2026).
GONE = aiohttp.ClientResponseError(
    MagicMock(), (), status=400, message="Delta API error (400): {'code': 'order_not_found'}"
)
ENTRY_ROW = {
    "id": 11,
    "client_order_id": "sig_abc",
    "product_symbol": "BTCUSD",
    "state": "closed",
    "size": 2,
    "unfilled_size": 0,
    "side": "sell",
    "average_fill_price": "65000",
}


@pytest.mark.parametrize("error", [_http_error(404), GONE])
async def test_an_order_in_neither_the_lookup_nor_the_history_is_not_found(error):
    history = AsyncMock(return_value={"result": [], "meta": {"after": None}})
    adapter = _adapter(
        get_order_by_client_id=AsyncMock(side_effect=error), get_order_history=history
    )
    assert await adapter.get_order("sig_abc") is None
    history.assert_awaited_once()


async def test_other_bad_requests_do_not_mean_not_found():
    adapter = _adapter(get_order_by_client_id=AsyncMock(side_effect=_http_error(400)))
    with pytest.raises(ExchangeUnavailable):
        await adapter.get_order("sig_abc")


async def test_an_old_filled_order_is_read_by_deltas_own_id():
    lookup = AsyncMock(return_value={"result": ENTRY_ROW})
    status = AsyncMock(return_value={"result": ENTRY_ROW})
    history = AsyncMock()
    adapter = _adapter(
        get_order_by_client_id=lookup, get_order_status=status, get_order_history=history
    )
    fresh = await adapter.get_order("sig_abc")
    lookup.side_effect = GONE  # about an hour later
    old = await adapter.get_order("sig_abc")
    assert old.state == fresh.state and old.exchange_order_id == "11" and old.filled_size == 2
    status.assert_awaited_once_with("11")
    history.assert_not_awaited()


async def test_after_a_restart_an_old_order_is_found_in_the_history_once():
    pages = [
        {"result": [{"id": 12, "client_order_id": None}], "meta": {"after": "next"}},
        {"result": [ENTRY_ROW], "meta": {"after": "more"}},
    ]
    history = AsyncMock(side_effect=pages)
    adapter = _adapter(
        get_order_by_client_id=AsyncMock(side_effect=GONE),
        get_order_history=history,
        get_order_status=AsyncMock(return_value={"result": ENTRY_ROW}),
    )
    assert (await adapter.get_order("sig_abc")).exchange_order_id == "11"
    assert [c.kwargs["after"] for c in history.await_args_list] == [None, "next"]
    assert (await adapter.get_order("sig_abc")).exchange_order_id == "11"
    assert history.await_count == 2  # its id is remembered now


async def test_a_history_that_was_not_fully_searched_proves_nothing():
    history = AsyncMock(return_value={"result": [], "meta": {"after": "more"}})
    adapter = _adapter(
        get_order_by_client_id=AsyncMock(side_effect=GONE), get_order_history=history
    )
    with pytest.raises(ExchangeUnavailable):
        await adapter.get_order("sig_abc")


async def test_the_exit_of_a_trade_held_for_days_is_still_found():
    """Without the entry order there was no exit fill, so the close was never recorded."""
    fill = {
        "id": "f1",
        "order_id": "20",
        "product_symbol": "BTCUSD",
        "side": "buy",
        "size": "2",
        "price": "66000",
        "commission": "0.1",
    }
    client = MagicMock()
    client.symbol_map._products = {"BTCUSD": {"id": 27}}
    client.get_order_by_client_id = AsyncMock(side_effect=GONE)
    client.get_order_history = AsyncMock(return_value={"result": [ENTRY_ROW], "meta": {}})
    client.get_fills = AsyncMock(return_value={"result": [fill]})
    client.get_order_status = AsyncMock(
        return_value={"result": {"id": 20, "stop_order_type": "stop_loss_order"}}
    )
    [found] = await DeltaExchangeAdapter(client).exit_fills("BTCUSD", "sig_abc")
    assert found.purpose == "stop_loss" and found.qty == 2


async def test_balance_reads_asset_symbol():
    adapter = _adapter(
        get_balance=AsyncMock(
            return_value={"result": [{"asset_symbol": "USD", "available_balance": "123.4"}]}
        )
    )
    assert await adapter.available_balance() == Decimal("123.4")


def test_parse_order_states():
    base = {"id": 1, "client_order_id": "sig_a", "size": 10, "side": "buy"}
    assert parse_order({**base, "state": "open", "unfilled_size": 10}).state == VenueOrderState.OPEN
    partial = parse_order({**base, "state": "open", "unfilled_size": 4})
    assert partial.state == VenueOrderState.PARTIALLY_FILLED and partial.filled_size == 6
    assert parse_order({**base, "state": "closed", "unfilled_size": 0}).state == "filled"
    ioc_rest = parse_order({**base, "state": "closed", "unfilled_size": 3})
    assert ioc_rest.state == VenueOrderState.CANCELLED and ioc_rest.filled_size == 7


def test_parse_book_accepts_both_shapes():
    v2 = parse_book(
        "BTCUSD",
        {"result": {"buy": [{"price": "1", "size": 2}], "sell": [{"price": "1.5", "size": 3}]}},
    )
    legacy = parse_book("BTCUSD", {"bids": [["1", "2"]], "asks": [["1.5", "3"]]})
    assert v2.best_bid == legacy.best_bid == Decimal("1")
    assert v2.best_ask == legacy.best_ask == Decimal("1.5")


@pytest.mark.parametrize(
    "msg",
    [
        {
            "type": "orders",
            "id": 9,
            "client_order_id": "sig_a",
            "state": "closed",
            "size": 5,
            "unfilled_size": 0,
            "average_fill_price": "65000",
            "side": "buy",
            "product_symbol": "BTCUSD",
            "timestamp": 1704067200000000,
        },
        {
            "channel": "private_orders",
            "data": {
                "id": 9,
                "client_order_id": "sig_a",
                "state": "closed",
                "size": 5,
                "unfilled_size": 0,
                "side": "buy",
                "product_symbol": "BTCUSD",
                "timestamp": 1704067200000000,
            },
        },
    ],
)
def test_ws_order_messages_normalise_with_stable_ids(msg):
    [first] = normalize_ws_message(msg)
    [again] = normalize_ws_message(msg)
    assert first.event_type == "EXCHANGE_ORDER_UPDATE"
    assert first.event_id == again.event_id  # redelivery dedupes in the journal
    assert first.payload["state"] == "filled"


def test_ws_position_and_unknown_messages():
    [pos] = normalize_ws_message(
        {"type": "positions", "product_symbol": "BTCUSD", "size": 0, "timestamp": 1704067200000000}
    )
    assert pos.event_type == "EXCHANGE_POSITION_UPDATE" and pos.payload["size"] == "0"
    assert normalize_ws_message({"type": "heartbeat"}) == []


async def test_cancel_sends_product_with_order_id():
    from signal_bot.execution.delta_adapter import DeltaExchangeAdapter

    client = MagicMock()
    client.get_order_by_client_id = AsyncMock(
        return_value={
            "result": {
                "id": 9,
                "client_order_id": "sig_a",
                "product_symbol": "BTCUSD",
                "state": "open",
                "size": 1,
                "unfilled_size": 1,
                "side": "buy",
            }
        }
    )
    client.symbol_map._products = {"BTCUSD": {"id": 27}}
    client.cancel_order = AsyncMock(return_value={})
    await DeltaExchangeAdapter(client).cancel_order("sig_a", None)
    client.cancel_order.assert_awaited_once_with("9", product_id=27, product_symbol="BTCUSD")


async def test_ws_reports_down_once_while_never_connected():
    import aiohttp

    from signal_bot.delta.client import DeltaClient, DeltaWebSocket

    calls = []

    async def on_down(reason):
        calls.append(reason)

    ws = DeltaWebSocket(
        DeltaClient(api_key="k", api_secret="s", mode="testnet"), AsyncMock(), on_disconnect=on_down
    )
    for _ in range(5):
        await ws._mark_disconnected(f"error: {aiohttp.ClientError.__name__}")
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# Documented private-channel payloads (docs.delta.exchange, "Private Channels")
# ---------------------------------------------------------------------------

ORDER_UPDATE = {
    "type": "orders",
    "action": "update",
    "reason": "fill",
    "symbol": "BTCUSD",
    "product_id": 27,
    "order_id": 1234,
    "client_order_id": "sig_a",
    "size": 100,
    "unfilled_size": 0,
    "average_fill_price": "8999.00",
    "limit_price": "9000.00",
    "side": "buy",
    "stop_order_type": None,
    "bracket_order": True,
    "state": "closed",
    "seq_no": 2,
    "timestamp": 1594105083998848,
}


def test_documented_order_update_normalises():
    [event] = normalize_ws_message(ORDER_UPDATE)
    p = event.payload
    assert (p["client_order_id"], p["exchange_order_id"], p["symbol"]) == (
        "sig_a",
        "1234",
        "BTCUSD",
    )
    assert p["state"] == "filled" and p["filled_size"] == "100"
    assert p["updated_at"].startswith("2020-07-07")  # microsecond timestamp


def test_order_and_position_snapshots_emit_one_event_per_row():
    orders = {
        "type": "orders",
        "action": "snapshot",
        "symbol": "BTCUSD",
        "meta": {"seq_no": 7, "timestamp": 1594149235554045},
        "result": [
            {
                "id": 1,
                "client_order_id": "sig_a",
                "side": "buy",
                "size": 1,
                "unfilled_size": 1,
                "state": "open",
            },
            {
                "id": 2,
                "client_order_id": "sig_b",
                "side": "sell",
                "size": 2,
                "unfilled_size": 2,
                "state": "open",
            },
        ],
        "success": True,
    }
    events = normalize_ws_message(orders)
    assert [e.payload["client_order_id"] for e in events] == ["sig_a", "sig_b"]
    assert all(e.payload["symbol"] == "BTCUSD" for e in events)

    positions = {
        "type": "positions",
        "action": "snapshot",
        "result": [
            {"product_symbol": "ZECUSD", "product_id": 357, "size": -1686, "entry_price": "238.02"}
        ],
        "success": True,
    }
    [pos] = normalize_ws_message(positions)
    assert pos.payload["symbol"] == "ZECUSD" and pos.payload["size"] == "-1686"


def test_v2_user_trades_short_keys_are_not_misread():
    """In v2/user_trades "c" is the client order id; there is no commission field."""
    msg = {
        "type": "v2/user_trades",
        "sy": "BTCUSD",
        "f": "1234-abcd-qwer-3456",
        "R": "normal",
        "u": 1998,
        "o": 3283999,
        "S": "buy",
        "s": 190,
        "p": "17289.2",
        "po": 5,
        "r": "maker",
        "c": "sig_a",
        "t": 1685794274866438,
        "se": 4,
    }
    [event] = normalize_ws_message(msg)
    p = event.payload
    assert p["fill_id"] == "delta:1234-abcd-qwer-3456"
    assert p["client_order_id"] == "sig_a"
    assert p["fee"] == "0" and p["liquidity"] == "maker"
    assert p["occurred_at"].startswith("2023-06-03") and p["purpose"] == "unknown"


def test_user_trades_with_commission_and_liquidation_reason():
    msg = {
        "type": "user_trades",
        "symbol": "BTCUSD",
        "fill_id": "f-1",
        "reason": "liquidation",
        "order_id": 9,
        "side": "sell",
        "size": 10,
        "price": "60000",
        "role": "taker",
        "client_order_id": "sig_a",
        "commission": "0.3",
        "timestamp": 1544091555086559,
    }
    [event] = normalize_ws_message(msg)
    assert event.payload["fee"] == "0.3" and event.payload["purpose"] == "liquidation"


def test_control_messages_are_ignored():
    for msg in (
        {"type": "heartbeat"},
        {"type": "subscriptions"},
        {"type": "key-auth", "success": True},
    ):
        assert normalize_ws_message(msg) == []


async def test_unknown_fills_are_classified_by_order_side_and_close_the_trade(tmp_path):
    """A Delta-style exit fill (no purpose, opposite side) closes the trade exactly once."""
    from datetime import datetime, timezone

    from signal_bot.execution.adapter import ExchangeFill, FillPurpose
    from signal_bot.execution.orders import OrderState
    from tests.harness import Harness

    h = await Harness.create(tmp_path)
    sig = await h.make_signal()
    await h.submit(sig)  # long BTCUSD, 100 contracts filled at 65000
    order = await h.order_for(sig)
    now = datetime.now(timezone.utc)

    def fill(fid, side, price):
        return ExchangeFill(
            fill_id=f"delta:{fid}",
            client_order_id=order.client_order_id,
            exchange_order_id="x",
            symbol="BTCUSD",
            side=side,
            qty=Decimal("100"),
            price=Decimal(price),
            fee=Decimal("1"),
            liquidity="taker",
            purpose=FillPurpose.UNKNOWN,
            occurred_at=now,
        )

    assert await h.store.record_fill(fill("entry-dup", "buy", "65000"), "delta")
    from sqlalchemy import select

    from signal_bot.db.models import Fill

    async with h.raw_factory() as s:
        stored = await s.scalar(select(Fill).where(Fill.fill_id == "delta:entry-dup"))
    assert stored.purpose == "entry"

    from signal_bot.events import Event, EventType

    exit_fill = fill("exit-1", "sell", "67000")
    for _ in range(2):  # delivered twice
        await h.monitor.handle_event(
            Event.create(EventType.EXCHANGE_FILL, exit_fill.to_payload("delta"), "delta")
        )
    assert (await h.order_for(sig)).state == OrderState.CLOSED
    [result] = await h.trade_results()
    assert result.exit_reason == "tp_hit" and result.gross_pnl == Decimal("200")
    await h.close()


# ---------------------------------------------------------------------------
# trailing stops, stop amendment, equity (Signal Bot 2.1)
# ---------------------------------------------------------------------------


def _mapped_adapter(**methods):
    adapter = _adapter(**methods)
    sm = adapter.client.symbol_map
    sm._products = {
        "BTCUSD": {
            "id": 27,
            "contract_value": "0.001",
            "tick_size": "0.5",
            "position_size_limit": "125000",
        }
    }
    sm._delta_to_binance = {"BTCUSD": "BTCUSDT"}
    sm.get_product = lambda s: sm._products["BTCUSD"]
    sm.get_delta_symbol = lambda s: "BTCUSD"
    return adapter


STOP_CHILD = {
    "id": 777,
    "product_symbol": "BTCUSD",
    "side": "sell",
    "size": 5,
    "unfilled_size": 5,
    "state": "open",
    "stop_order_type": "stop_loss_order",
    "stop_price": "64500.5",
    "trail_amount": None,
    "reduce_only": True,
}
# /v2/positions carries size and entry price only; /v2/positions/margined adds the P&L.
POSITION = {"product_symbol": "BTCUSD", "size": 5, "entry_price": "65000"}
MARGINED = {**POSITION, "unrealized_pnl": "12.5", "mark_price": "67500"}
WALLET = {"result": [{"asset_symbol": "USD", "balance": "1000", "available_balance": "700"}]}


async def test_place_order_sends_the_trail_amount():
    adapter = _mapped_adapter(
        place_bracket_order=AsyncMock(
            return_value={"success": True, "result": {"id": 1, "state": "open", "size": 10}}
        )
    )
    from dataclasses import replace

    await adapter.place_order(
        replace(REQ, stop_loss_price=None, take_profit_price=None, trail_amount=Decimal("450"))
    )
    kwargs = adapter.client.place_bracket_order.call_args.kwargs
    assert kwargs["trail_amount"] == Decimal("450")
    assert kwargs["stop_loss_price"] is None and kwargs["take_profit_price"] is None


async def test_amend_stop_edits_the_resting_stop_order():
    adapter = _mapped_adapter(
        get_open_orders=AsyncMock(return_value={"result": [STOP_CHILD]}),
        get_open_positions=AsyncMock(return_value={"result": [POSITION]}),
        edit_order=AsyncMock(return_value={"success": True, "result": {}}),
        attach_position_bracket=AsyncMock(),
    )
    pos = await adapter.amend_stop("BTCUSD", "sig_x", Decimal("65000"))
    adapter.client.edit_order.assert_awaited_once_with("777", 27, stop_price=Decimal("65000"))
    adapter.client.attach_position_bracket.assert_not_awaited()
    assert pos is not None and pos.has_stop_loss


async def test_amend_stop_attaches_a_stop_when_none_is_resting():
    adapter = _mapped_adapter(
        get_open_orders=AsyncMock(return_value={"result": []}),
        get_open_positions=AsyncMock(return_value={"result": [POSITION]}),
        edit_order=AsyncMock(),
        attach_position_bracket=AsyncMock(return_value={"success": True, "result": {}}),
    )
    await adapter.amend_stop("BTCUSD", "sig_x", Decimal("65000"))
    adapter.client.attach_position_bracket.assert_awaited_once_with(27, Decimal("65000"))


@pytest.mark.parametrize("status,expected", [(400, OrderRejected), (502, AmbiguousOrderOutcome)])
async def test_amend_stop_classifies_errors(status, expected):
    adapter = _mapped_adapter(
        get_open_orders=AsyncMock(return_value={"result": [STOP_CHILD]}),
        edit_order=AsyncMock(side_effect=_http_error(status)),
    )
    with pytest.raises(expected):
        await adapter.amend_stop("BTCUSD", "sig_x", Decimal("65000"))


async def test_positions_take_the_stop_price_and_trail_from_the_resting_stop_order():
    child = {**STOP_CHILD, "stop_price": "64100", "trail_amount": "450"}
    adapter = _mapped_adapter(
        get_open_orders=AsyncMock(return_value={"result": [child]}),
        get_open_positions=AsyncMock(return_value={"result": [POSITION]}),
    )
    [pos] = await adapter.positions()
    assert pos.has_stop_loss and pos.stop_loss_price == Decimal("64100")
    assert pos.trail_amount == Decimal("450")


@pytest.mark.parametrize(
    "size,mark,expected",
    [
        (5, "67500", "1012.5"),  # long in profit: 5 x 0.001 BTC x 2500
        (5, "64000", "995"),
        (-5, "64000", "1005"),  # short in profit
        (-5, "67500", "987.5"),
    ],
)
async def test_account_equity_adds_the_open_pnl_at_the_mark_price(size, mark, expected):
    """Sizing and the drawdown limit use this; /v2/positions has no P&L field to read."""
    adapter = _mapped_adapter(
        get_balance=AsyncMock(return_value=WALLET),
        get_open_orders=AsyncMock(return_value={"result": []}),
        get_open_positions=AsyncMock(return_value={"result": [{**POSITION, "size": size}]}),
        get_ticker=AsyncMock(return_value={"result": {"symbol": "BTCUSD", "mark_price": mark}}),
    )
    assert await adapter.account_equity() == Decimal(expected)
    assert await adapter.available_balance() == Decimal("700")


@pytest.mark.parametrize("ticker", [{"result": None}, {"result": {"symbol": "BTCUSD"}}])
async def test_account_equity_refuses_to_guess_without_a_mark_price(ticker):
    adapter = _mapped_adapter(
        get_balance=AsyncMock(return_value=WALLET),
        get_open_orders=AsyncMock(return_value={"result": []}),
        get_open_positions=AsyncMock(return_value={"result": [POSITION]}),
        get_ticker=AsyncMock(return_value=ticker),
    )
    with pytest.raises(ExchangeUnavailable):
        await adapter.account_equity()


async def test_a_reading_updates_the_shown_account_and_prices(monkeypatch):
    adapter = _mapped_adapter(
        get_balance=AsyncMock(return_value=WALLET),
        get_margined_positions=AsyncMock(return_value={"result": [MARGINED]}),
    )
    assert adapter.live_mark("BTCUSD") is None
    await adapter.read_account()
    shown = adapter.account_summary()
    assert (shown["cash"], shown["unrealized"], shown["equity"]) == (1000.0, 12.5, 1012.5)
    assert datetime.fromisoformat(shown["as_of"]).tzinfo is not None
    assert adapter.live_mark("BTCUSD") == Decimal("67500")
    assert adapter.live_mark("ETHUSD") is None
    assert adapter.equity_curve == []  # the history has its own, slower pace

    adapter.client.get_margined_positions.return_value = {
        "result": [{**MARGINED, "unrealized_pnl": "-4", "mark_price": "64200"}]
    }
    await adapter.read_account()
    assert adapter.account_summary()["equity"] == 996.0
    assert adapter.live_mark("BTCUSD") == Decimal("64200")

    # a price that stopped updating is not passed off as live
    monkeypatch.setattr(adapter, "_marks_at", adapter._marks_at - 61)
    assert adapter.live_mark("BTCUSD") is None


async def test_a_position_without_its_pnl_is_an_error_not_a_zero():
    adapter = _mapped_adapter(
        get_balance=AsyncMock(return_value=WALLET),
        get_margined_positions=AsyncMock(return_value={"result": [POSITION]}),
    )
    with pytest.raises(ExchangeUnavailable):
        await adapter.read_account()
    assert adapter.account_summary() is None


async def test_account_refresh_survives_an_outage_and_keeps_the_history_slow(caplog):
    replies = [WALLET, TimeoutError(), TimeoutError(), WALLET, WALLET]
    adapter = _mapped_adapter(
        get_balance=AsyncMock(side_effect=replies + [asyncio.CancelledError()]),
        get_margined_positions=AsyncMock(return_value={"result": [MARGINED]}),
    )
    with caplog.at_level("INFO"), pytest.raises(asyncio.CancelledError):
        await adapter.run_equity_snapshots(interval=300, refresh=0)
    assert adapter.client.get_margined_positions.await_count == 3
    assert len(adapter.equity_curve) == 1
    assert caplog.text.count("Delta account reading failed") == 1  # once per outage
    assert "readings are back" in caplog.text


def test_a_stream_position_message_does_not_claim_the_stop_is_missing():
    [event] = normalize_ws_message(
        {"type": "positions", "symbol": "DOTUSD", "size": -280, "entry_price": "0.5143"}
    )
    assert event.payload["size"] == "-280"
    assert event.payload["has_stop_loss"] is None and event.payload["has_take_profit"] is None


def test_instrument_carries_the_venue_position_limit():
    adapter = _mapped_adapter()
    spec = adapter.instrument("BTCUSDT")
    assert spec.contract_value == Decimal("0.001") and spec.max_contracts == Decimal("125000")


def test_parse_order_reads_stop_and_trail_fields():
    order = parse_order({**STOP_CHILD, "trail_amount": "450", "client_order_id": "x"})
    assert order.stop_price == Decimal("64500.5") and order.trail_amount == Decimal("450")


# As seen on Delta testnet, 20 Dec 2026: the bracket target is its own resting order, a
# reduce-only limit at the target price with stop_order_type take_profit_order.
TARGET_CHILD = {
    "id": 778,
    "product_symbol": "BTCUSD",
    "side": "sell",
    "size": 5,
    "unfilled_size": 5,
    "state": "pending",
    "order_type": "limit_order",
    "stop_order_type": "take_profit_order",
    "stop_price": "66500",
    "limit_price": "66500",
    "reduce_only": True,
}


async def test_positions_report_the_resting_take_profit_order_too():
    adapter = _mapped_adapter(
        get_open_orders=AsyncMock(return_value={"result": [STOP_CHILD, TARGET_CHILD]}),
        get_open_positions=AsyncMock(return_value={"result": [POSITION]}),
    )
    [pos] = await adapter.positions()
    assert pos.has_stop_loss and pos.stop_loss_price == Decimal("64500.5")
    assert pos.has_take_profit and pos.take_profit_price == Decimal("66500")


async def test_a_position_with_only_a_stop_reports_no_take_profit():
    adapter = _mapped_adapter(
        get_open_orders=AsyncMock(return_value={"result": [STOP_CHILD]}),
        get_open_positions=AsyncMock(return_value={"result": [POSITION]}),
    )
    [pos] = await adapter.positions()
    assert pos.has_stop_loss and not pos.has_take_profit and pos.take_profit_price is None


async def test_equity_history_and_account_summary(tmp_path):
    adapter = _adapter(
        get_balance=AsyncMock(
            return_value={"result": [{"asset_symbol": "USD", "balance": "1411.76"}]}
        ),
        get_margined_positions=AsyncMock(return_value={"result": []}),
    )
    adapter.load_equity_curve(tmp_path / "delta_equity.json")
    assert adapter.account_summary() is None
    await adapter.snapshot_equity()
    adapter.client.get_balance = AsyncMock(
        return_value={"result": [{"asset_symbol": "USD", "balance": "1450.00"}]}
    )
    await adapter.snapshot_equity()
    summary = adapter.account_summary()
    # the first snapshot ever taken is the starting balance, and it survives a restart
    assert summary["initial"] == 1411.76 and summary["equity"] == 1450.0
    assert summary["fees_paid"] is None and round(summary["return_pct"], 2) == 2.71
    again = _adapter()
    again.load_equity_curve(tmp_path / "delta_equity.json")
    assert len(again.equity_curve) == 2 and again._initial == 1411.76
