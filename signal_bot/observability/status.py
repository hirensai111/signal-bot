"""Aggregates live system state for the control room and readiness checks.

Every section degrades independently: if the database is down, risk and order
sections report the error while positions (in-memory, from the venue stream)
and component health keep working.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from signal_bot.db.models import Fill, OperatorAudit, Order, Signal, TradeResult

logger = logging.getLogger(__name__)

# A live adapter reads the wallet every 1 to 5 minutes; three missed readings is a fault.
ACCOUNT_STALE_SECONDS = 900.0


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _text(value):
    return None if value is None else str(value)


def _trade_plan(order, opened: dict) -> dict[str, Any]:
    """What a closed trade was opened with (venue prices), from its order."""
    if order is None:
        return {
            "opened_at": None,
            "initial_stop": None,
            "final_stop": None,
            "take_profit": None,
            "contract_value": None,
            "stop_mode": None,
            "time_stop_at": None,
        }
    return {
        "opened_at": _iso(opened.get(order.id) or order.submitted_at or order.created_at),
        "initial_stop": _text(order.stop_loss_price),
        "final_stop": _text(order.current_stop_price),
        "take_profit": _text(order.take_profit_price),
        "contract_value": str(order.contract_value or 1),
        "stop_mode": {"stepped": "trailing", "native": "trailing"}.get(order.trail_mode, "fixed"),
        "time_stop_at": _iso(order.time_stop_at),
    }


@dataclass
class StatusService:
    environment: dict[str, Any]
    governor: Any
    bus: Any
    order_store: Any
    session_factory: Any
    reconciler: Any = None
    adapter: Any = None
    position_view: Any = None
    fanout: Any = None
    writer: Any = None
    engine: Any = None
    stream: Any = None  # object with .connected
    ingestor: Any = None  # object with .last_error
    replay_counts: dict[str, int] = field(default_factory=dict)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    max_candle_lag_seconds: float = 90.0
    trend: Any = None  # TrendPipeline
    trailing: Any = None  # TrailingStopManager

    # ------------------------------------------------------------------
    def market_data(self) -> dict[str, Any]:
        if self.fanout is None:
            return {}
        out: dict[str, dict[str, float]] = {}
        for (symbol, interval), age in self.fanout.ages(datetime.now(timezone.utc)).items():
            out.setdefault(symbol, {})[interval] = round(age, 1)
        return out

    def _account_component(self) -> dict[str, Any]:
        """The account's health line: the paper broker, or the real exchange account.

        A live adapter has no summary until its first balance reading, and reads the
        wallet every few minutes after that; a reading that stops arriving is degraded.
        """
        summary = self.adapter.account_summary() or {}
        if getattr(self.adapter, "venue", None) not in ("delta", "binance"):
            err = summary.get("book_source_error")
            return {
                "name": "Paper broker",
                "status": "degraded" if err else "healthy",
                "detail": err or "matching on live order books",
            }
        if not summary:
            return {
                "name": "Exchange account",
                "status": "starting",
                "detail": "no balance reading yet",
            }
        age = None
        curve = getattr(self.adapter, "equity_curve", None) or []
        try:
            read_at = datetime.fromisoformat(summary.get("as_of") or curve[-1]["ts"])
            age = (datetime.now(timezone.utc) - read_at).total_seconds()
        except (IndexError, KeyError, TypeError, ValueError):
            pass
        if age is None:
            return {"name": "Exchange account", "status": "healthy", "detail": "balance read"}
        stale = age > ACCOUNT_STALE_SECONDS
        return {
            "name": "Exchange account",
            "status": "degraded" if stale else "healthy",
            "detail": f"balance read {age:.0f}s ago" + (": no newer reading" if stale else ""),
        }

    def components(self) -> list[dict[str, Any]]:
        comps = []
        md = self.market_data()
        if self.fanout is not None:
            # The trend portfolio streams only 4h candles: judge freshness on that interval.
            interval, period = ("4h", 4 * 3600) if self.trend is not None else ("1m", 60)
            lags = [ages.get(interval) for ages in md.values() if ages.get(interval) is not None]
            worst = max(lags) if lags else None
            # A candle's age since close grows to one full period before the next arrives.
            allowed = self.max_candle_lag_seconds + (period - 60 if interval != "1m" else 0)
            ok = worst is not None and worst <= allowed
            error = getattr(self.ingestor, "last_error", None)
            if error:
                state, detail = "degraded", f"cannot connect: {error}"
            elif worst is None:
                state, detail = "starting", "no candles yet"
            else:
                state = "healthy" if ok else "degraded"
                detail = f"newest {interval} candle closed {worst:.0f}s ago"
            comps.append({"name": "Market data stream", "status": state, "detail": detail})
        if self.stream is not None:
            connected = bool(getattr(self.stream, "connected", False))
            comps.append(
                {
                    "name": "Exchange private stream",
                    "status": "healthy" if connected else "degraded",
                    "detail": "connected" if connected else "disconnected",
                }
            )
        if self.adapter is not None and hasattr(self.adapter, "account_summary"):
            comps.append(self._account_component())
        if self.governor is not None:
            gate_open, why = self.governor.gate_open()
            comps.append(
                {
                    "name": "Risk governor",
                    "status": "healthy" if self.governor.healthy else "failed",
                    "detail": "enforcing; gate open" if gate_open else f"enforcing; blocked: {why}",
                }
            )
        if self.reconciler is not None:
            comps.append(
                {
                    "name": "Order reconciliation",
                    "status": "healthy" if self.reconciler.last_ok else "degraded",
                    "detail": (
                        f"last run {_iso(self.reconciler.last_run_at)}; "
                        f"{len(self.reconciler.last_discrepancies)} discrepancies"
                    )
                    if self.reconciler.last_run_at
                    else "not run yet",
                }
            )
        if self.bus is not None:
            stats = self.bus.stats()
            backlog = sum(s["lag"] for s in stats["subscribers"].values())
            comps.append(
                {
                    "name": "Event journal",
                    "status": "healthy" if stats["journal_healthy"] else "degraded",
                    "detail": f"backlog {backlog}; {stats['journal_pending']} buffered writes",
                }
            )
        if self.writer is not None:
            comps.append(
                {
                    "name": "Candle storage",
                    "status": "healthy" if self.writer.healthy else "degraded",
                    "detail": "persisting" if self.writer.healthy else "flush failing; retrying",
                }
            )
        return comps

    async def risk(self) -> dict[str, Any]:
        if self.governor is None:
            return {"error": "no governor"}
        try:
            status = await self.governor.get_status()
            return {k: _iso(v) if not isinstance(v, dict) else v for k, v in status.items()}
        except Exception as exc:
            return {**self.governor.cached_status(), "error": f"risk state unavailable: {exc}"}

    async def orders(self, limit: int = 25) -> list[dict[str, Any]] | dict:
        try:
            rows: list[Order] = await self.order_store.recent(limit)
        except Exception as exc:
            return {"error": str(exc)}
        return [
            {
                "client_order_id": o.client_order_id,
                "symbol": o.symbol,
                "side": o.side,
                "state": o.state,
                "size": str(o.size),
                "filled": str(o.filled_size),
                "avg_price": None if o.avg_fill_price is None else str(o.avg_fill_price),
                "protective": o.protective_status,
                "reason": o.state_reason,
                "updated_at": _iso(o.updated_at),
            }
            for o in rows
        ]

    async def trades(self, limit: int = 500) -> list[dict[str, Any]] | dict:
        """Closed trades, newest first, with net P&L and realised R.

        500 covers the whole forward test (a few trades a week), so the control room
        shows every earlier closed trade and a complete closed-trade P&L curve.

        Each trade also carries the plan it was opened with (stops, target, when it
        opened), read from its order.  Those are extras: if they can't be read the
        trades are still listed, with the extras empty.
        """
        try:
            async with self.session_factory() as session:
                rows = await session.execute(
                    select(TradeResult).order_by(TradeResult.closed_at.desc()).limit(limit)
                )
                results = list(rows.scalars())
                orders, opened = await self._trade_orders(session, results)
                return [
                    {
                        "id": str(t.signal_id),
                        "symbol": t.symbol,
                        "side": t.side,
                        "entry": str(t.actual_entry),
                        "exit": str(t.exit_price),
                        "exit_reason": t.exit_reason,
                        "size": str(t.size_filled),
                        "net_pnl": float(t.net_pnl),
                        "fees": float(t.fees),
                        "realized_r": float(t.realized_r),
                        "closed_at": _iso(t.closed_at),
                        "gross_pnl": float(t.gross_pnl),
                        "funding": float(t.funding),
                        "intended_entry": str(t.intended_entry),
                        "entry_slippage_bps": float(t.entry_slippage_bps),
                        **_trade_plan(orders.get(t.signal_id), opened),
                    }
                    for t in results
                ]
        except Exception as exc:
            return {"error": str(exc)}

    async def decisions(self, limit: int = 150) -> list[dict[str, Any]] | dict:
        """Every entry the strategy considered, newest first: taken or refused, and why.

        One row per signal.  ``bar_close`` is the 4h close it was decided at; a refused
        signal keeps the rule that refused it in ``reason``.
        """
        try:
            async with self.session_factory() as session:
                rows = await session.execute(
                    select(Signal).order_by(Signal.created_at.desc()).limit(limit)
                )
                out = []
                for s in rows.scalars():
                    features = s.pattern_features if isinstance(s.pattern_features, dict) else {}
                    out.append(
                        {
                            "id": str(s.id),
                            "symbol": s.delta_symbol or s.symbol,
                            "side": s.side,
                            "status": s.status,
                            "reason": s.cancelled_reason,
                            "bar_close": features.get("bar_close"),
                            "created_at": _iso(s.created_at),
                            "rank": features.get("rank"),
                            "batch_size": features.get("batch_size"),
                            "strength": features.get("strength"),
                            "risk_pct": float(s.risk_pct),
                            "entry": str(s.entry),
                            "stop": str(s.stop_loss),
                            "take_profit": _text(s.take_profit),
                        }
                    )
                return out
        except Exception as exc:
            return {"error": str(exc)}

    async def _trade_orders(self, session, results: list) -> tuple[dict, dict]:
        """Each closed trade's order, and when that order first filled."""
        ids = [t.signal_id for t in results]
        if not ids:
            return {}, {}
        try:
            found = await session.execute(select(Order).where(Order.signal_id.in_(ids)))
            orders = {o.signal_id: o for o in found.scalars()}
            opened: dict = {}
            if orders:
                fills = await session.execute(
                    select(Fill.order_id, func.min(Fill.occurred_at))
                    .where(Fill.order_id.in_([o.id for o in orders.values()]))
                    .where(Fill.purpose == "entry")
                    .group_by(Fill.order_id)
                )
                opened = {order_id: at for order_id, at in fills.all()}
            return orders, opened
        except Exception:
            logger.exception("Closed trades: the orders' plan could not be read")
            return {}, {}

    def _mark(self, order) -> float | None:
        """Latest completed 4h close for the order's symbol, in the venue's price terms.

        The same price the portfolio limits and the trailing stop are judged on; it is
        not a tick-by-tick mark.
        """
        if self.trend is None:
            return None
        try:
            adapter = self.trend.portfolio.adapter
            symbol = adapter.binance_symbol(order.symbol) or order.symbol
            close = self.trend.history.last_close_price(symbol)
        except Exception:
            return None
        if close is None:
            return None
        return float(close) + float(order.price_basis or 0)

    def _live_mark(self, order) -> float | None:
        """The venue's current price for an open trade, or None without a recent reading.

        For display only: sizing, limits and trailing stops stay on completed 4h closes.
        """
        read = getattr(self.adapter, "live_mark", None)
        if read is None:
            return None
        try:
            mark = read(order.symbol)
        except Exception:
            return None
        return None if mark is None else float(mark)

    async def protection(self) -> list[dict[str, Any]] | dict:
        """Open positions' stops: mode, initial and current stop, trail, time stop."""
        from signal_bot.execution.orders import OrderState

        try:
            rows = await self.order_store.in_states(
                [OrderState.FILLED, OrderState.PARTIALLY_FILLED]
            )
        except Exception as exc:
            return {"error": str(exc)}
        out = []
        for o in rows:
            live = self._live_mark(o)
            target = None
            if self.trailing is not None and o.trail_mode == "stepped":
                try:
                    target = self.trailing.target_stop(o)[0]
                except Exception:
                    target = None
            out.append(
                {
                    "client_order_id": o.client_order_id,
                    "symbol": o.symbol,
                    "side": o.side,
                    "size": str(o.filled_size),
                    "entry": None if o.avg_fill_price is None else str(o.avg_fill_price),
                    "stop_mode": {
                        "stepped": "trailing (each 4h close)",
                        "native": "trailing (venue)",
                    }.get(o.trail_mode, "fixed"),
                    "initial_stop": str(o.stop_loss_price),
                    "current_stop": None
                    if o.current_stop_price is None
                    else str(o.current_stop_price),
                    "next_stop": None if target is None else str(target),
                    "take_profit": None
                    if o.take_profit_price is None
                    else str(o.take_profit_price),
                    "trail_distance": None if o.trail_distance is None else str(o.trail_distance),
                    "best_reference_price": None if o.best_price is None else str(o.best_price),
                    # venue price = reference price + basis; size x contract value = units
                    "price_basis": None if o.price_basis is None else str(o.price_basis),
                    "contract_value": str(o.contract_value or 1),
                    # the price now; without one, the last 4h close (mark_live says which)
                    "mark": self._mark(o) if live is None else live,
                    "mark_live": live is not None,
                    "stop_updated_at": _iso(o.stop_updated_at),
                    "time_stop_at": _iso(o.time_stop_at),
                    "protective": o.protective_status,
                    "opened_at": _iso(o.submitted_at or o.created_at),
                    "signal_id": str(o.signal_id),
                }
            )
        return out

    async def audit(self, limit: int = 20) -> list[dict[str, Any]] | dict:
        try:
            async with self.session_factory() as session:
                rows = await session.execute(
                    select(OperatorAudit).order_by(OperatorAudit.id.desc()).limit(limit)
                )
                return [
                    {
                        "at": _iso(r.created_at),
                        "actor": r.actor,
                        "action": r.action,
                        "reason": r.reason,
                        "succeeded": r.succeeded,
                    }
                    for r in rows.scalars()
                ]
        except Exception as exc:
            return {"error": str(exc)}

    async def snapshot(self) -> dict[str, Any]:
        comps = self.components()
        risk = await self.risk()
        halted = (
            bool(risk.get("kill_switch_active"))
            or bool(risk.get("circuit_breakers"))
            or bool(risk.get("blocking_reason"))
        )
        if any(c["status"] == "failed" for c in comps):
            overall = "failed"
        elif halted:
            overall = "halted"
        elif any(c["status"] in ("degraded", "starting") for c in comps):
            overall = "degraded"
        else:
            overall = "healthy"
        account = None
        curve: list = []
        if self.adapter is not None and hasattr(self.adapter, "account_summary"):
            account = self.adapter.account_summary()
            curve = list(getattr(self.adapter, "equity_curve", []))[-500:]
        bus_stats = self.bus.stats() if self.bus is not None else {}
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "uptime_seconds": int((datetime.now(timezone.utc) - self.started_at).total_seconds()),
            "environment": self.environment,
            "overall": overall,
            "components": comps,
            "risk": risk,
            "account": account,
            "equity_curve": curve,
            "positions": self.position_view.snapshot() if self.position_view else [],
            "orders": await self.orders(),
            "trades": await self.trades(),
            "decisions": await self.decisions(),
            "discrepancies": list(getattr(self.reconciler, "last_discrepancies", []) or []),
            "event_bus": bus_stats,
            "event_backlog": sum(s["lag"] for s in bus_stats.get("subscribers", {}).values()),
            "replay": self.replay_counts,
            "market_data_age_seconds": self.market_data(),
            "audit": await self.audit(),
            "protection": await self.protection(),
            "trend": self.trend.status() if self.trend is not None else None,
            "portfolio": self.trend.portfolio.last_summary if self.trend is not None else None,
            "trailing_last_sync": getattr(self.trailing, "last_sync", None),
        }

    def readiness(self) -> tuple[bool, list[str]]:
        reasons = []
        if self.governor is not None:
            ok, why = self.governor.gate_open()
            if not ok:
                reasons.append(why)
        for comp in self.components():
            if comp["status"] in ("failed",):
                reasons.append(f"{comp['name']}: {comp['detail']}")
        return (not reasons), reasons
