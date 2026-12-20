"""Guarded Delta TESTNET check of the bot's own order path (places testnet orders).

    DELTA_MODE=testnet python -m scripts.delta_adapter_path_check --confirm-testnet-orders

The guarded fill and exit probes send their own raw requests.  This one sends an entry
through ``DeltaExchangeAdapter.place_order`` with an ``OrderRequest`` built the way
``ExecutionEngine`` builds it (IOC limit entry, bracket stop, bracket take-profit), so it
shows whether Delta accepts what the live bot will actually send, and what the bracket
legs look like on the exchange.

One contract of BTCUSD, at most USD 100 notional, testnet only, idle account required.
The position is closed and leftover orders are cancelled in ``finally``.  Exit code 0 means
the entry was accepted and filled, a stop and a take-profit were resting, and the account
ended flat with no orders.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from decimal import Decimal

from signal_bot.config import settings
from signal_bot.delta.client import DeltaClient
from signal_bot.execution.adapter import OrderRequest
from signal_bot.execution.delta_adapter import DeltaExchangeAdapter, _result
from signal_bot.execution.engine import ExecutionEngine

SYMBOL = "BTCUSDT"
MAX_NOTIONAL = Decimal("100")
KEEP = (
    "id", "state", "side", "size", "unfilled_size", "order_type", "time_in_force",
    "stop_order_type", "stop_price", "limit_price", "average_fill_price", "reduce_only",
    "stop_trigger_method", "bracket_stop_loss_price", "bracket_take_profit_price",
    "bracket_take_profit_limit_price", "bracket_stop_loss_limit_price", "client_order_id",
)


def brief(row: dict) -> dict:
    return {k: row[k] for k in KEEP if k in row and row[k] not in (None, "")}


async def product_orders(client: DeltaClient, product_id: int) -> list[dict]:
    rows = _result(await client.get_open_orders()) or []
    return [r for r in rows if int(r.get("product_id", -1)) == product_id]


async def main(args) -> int:
    if settings.delta_mode != "testnet":
        print("REFUSED: DELTA_MODE must be testnet")
        return 2
    results: dict[str, str] = {}
    async with DeltaClient(
        settings.delta_api_key, settings.delta_api_secret, "testnet", symbols=[SYMBOL]
    ) as client:
        adapter = DeltaExchangeAdapter(client)
        spec = adapter.instrument(SYMBOL)
        if await adapter.positions() or await product_orders(client, spec.product_id):
            print("REFUSED: the testnet account is not idle (open position or orders)")
            return 2
        book = await adapter.order_book(spec.symbol)
        mid = (book.best_bid + book.best_ask) / 2
        size = spec.lot_size
        notional = size * spec.contract_value * book.best_ask
        if notional > MAX_NOTIONAL:
            print(f"REFUSED: one contract is ${notional:.2f}, above the ${MAX_NOTIONAL} cap")
            return 2
        rt = ExecutionEngine.round_to_tick
        stop = rt(mid * (1 - Decimal(str(args.stop_pct)) / 100), spec.tick_size)
        target = rt(mid * (1 + Decimal(str(args.target_pct)) / 100), spec.tick_size)
        limit = ExecutionEngine.entry_limit_price(
            "buy", book.best_bid, book.best_ask, spec.tick_size, Decimal("10")
        )
        coid = f"pathchk_{uuid.uuid4().hex[:12]}"
        request = OrderRequest(
            client_order_id=coid,
            symbol=spec.symbol,
            side="buy",
            size=size,
            order_type=settings.order_type,  # what the engine sends ("limit_ioc" by default)
            limit_price=limit,
            stop_loss_price=stop,
            take_profit_price=target,
        )
        print(f"book bid {book.best_bid} ask {book.best_ask}; request {request}")
        opened = False
        try:
            try:
                await adapter.set_leverage(spec.symbol, args.leverage)
                results["Leverage set"] = "PASS"
            except Exception as exc:
                results["Leverage set"] = f"FAIL ({type(exc).__name__}: {str(exc)[:200]})"
            try:
                ack = await adapter.place_order(request)
            except Exception as exc:
                results["Entry accepted by Delta"] = f"FAIL ({type(exc).__name__}: {str(exc)[:300]})"
                return 1
            results["Entry accepted by Delta"] = "PASS"
            print("ack:", ack)
            await asyncio.sleep(2)
            raw = _result(await client.get_order_by_client_id(coid)) or {}
            print("entry on exchange:", json.dumps(brief(raw)))
            filled = Decimal(str(raw.get("size", 0))) - Decimal(str(raw.get("unfilled_size", 0)))
            results["Entry filled"] = "PASS" if filled == size else f"FAIL (filled {filled})"
            positions = await adapter.positions()
            opened = bool(positions)
            print("positions:", [(p.symbol, str(p.size), p.extra) for p in positions])
            legs = await product_orders(client, spec.product_id)
            for leg in legs:
                print("resting leg:", json.dumps(brief(leg)))
            stops = [x for x in legs if x.get("stop_order_type") == "stop_loss_order"]
            tps = [x for x in legs if x.get("stop_order_type") == "take_profit_order"]
            ok_stop = len(stops) == 1 and Decimal(str(stops[0]["stop_price"])) == stop
            ok_tp = len(tps) == 1 and Decimal(str(tps[0]["stop_price"])) == target
            results["Stop resting at the requested price"] = "PASS" if ok_stop else "FAIL"
            results["Take-profit resting at the requested price"] = "PASS" if ok_tp else "FAIL"
            if tps:
                results["Take-profit order type"] = (
                    f"{tps[0].get('order_type')} limit {tps[0].get('limit_price')}"
                )
            for p in positions:
                print("bot's view of the position:", json.dumps(p.to_payload("delta"), default=str))
            margined = _result(await client._request("GET", "/v2/positions/margined")) or []
            for row in margined:
                if int(row.get("product_id", -1)) == spec.product_id:
                    print("raw margined position:", json.dumps(row, default=str)[:900])
            print("equity seen by the bot:", await adapter.account_equity())
            seen = positions[0] if positions else None
            results["Bot sees the stop on the position"] = (
                "PASS"
                if seen is not None and seen.has_stop_loss and seen.stop_loss_price == stop
                else "FAIL"
            )
            results["Bot sees the take-profit on the position"] = (
                "PASS"
                if seen is not None and seen.has_take_profit and seen.take_profit_price == target
                else "FAIL"
            )
            if args.hold_seconds:
                print(f"holding {args.hold_seconds}s to watch the take-profit ...")
                for _ in range(int(args.hold_seconds)):
                    await asyncio.sleep(1)
                    if not await adapter.positions():
                        results["Position closed by an exchange exit while held"] = "PASS"
                        opened = False
                        await asyncio.sleep(2)
                        left_after = await product_orders(client, spec.product_id)
                        results["Sibling order cancelled by Delta after the exit"] = (
                            "PASS" if not left_after else f"FAIL ({len(left_after)} still resting)"
                        )
                        fills = await adapter.exit_fills(spec.symbol, coid)
                        for f in fills:
                            print("exit fill:", f)
                        break
                else:
                    results["Position closed by an exchange exit while held"] = (
                        "INCONCLUSIVE (price did not reach the target in the window)"
                    )
        finally:
            try:
                if opened or await adapter.positions():
                    await adapter.close_position(spec.symbol, f"{coid}_close")
                    await asyncio.sleep(2)
                await asyncio.sleep(1)
                left = await product_orders(client, spec.product_id)
                if left:
                    await client.cancel_all_orders(spec.product_id)
                    await asyncio.sleep(1)
                    left = await product_orders(client, spec.product_id)
                flat = not await adapter.positions()
                results["Account flat"] = "PASS" if flat else "FAIL: CLOSE THE TESTNET POSITION BY HAND"
                results["Remaining orders: 0"] = "PASS" if not left else f"FAIL ({len(left)} left)"
            except Exception as exc:
                results["Cleanup"] = f"FAIL ({type(exc).__name__}: {str(exc)[:200]}): CHECK THE TESTNET ACCOUNT"
            print("\nDELTA TESTNET: BOT ORDER PATH CHECK")
            for name, value in results.items():
                print(f"{name:44} {value}")
    bad = [v for v in results.values() if v.startswith("FAIL")]
    print(f"\nRESULT: {'FAIL' if bad else 'PASS'}")
    return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--confirm-testnet-orders", action="store_true")
    ap.add_argument("--stop-pct", type=float, default=2.0, help="stop distance below mid, percent")
    ap.add_argument("--target-pct", type=float, default=1.0, help="target distance above mid, percent")
    ap.add_argument("--leverage", type=int, default=5)
    ap.add_argument("--hold-seconds", type=int, default=0, help="keep the position to watch the target")
    a = ap.parse_args()
    if not a.confirm_testnet_orders:
        ap.error("--confirm-testnet-orders required; no network calls made")
    sys.exit(asyncio.run(main(a)))
