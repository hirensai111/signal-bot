"""Run the phone app against five made-up bots, to look at it without a server.

    python scripts/phone_demo.py            # then open http://127.0.0.1:8090/

Everything shown is sample data (one live bot, three paper bots, one demo bot that has
lost its price feed). Stop and Restart work against the fake bots with token "demo".
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from signal_bot.phone.model import BotConfig  # noqa: E402
from signal_bot.phone.server import PhoneServer  # noqa: E402

FAKE_PORT, PHONE_PORT = 8091, 8090
DEMO_TOKEN = "demo"
COINS = [
    "XRPUSD",
    "DOGEUSD",
    "BTCUSD",
    "ADAUSD",
    "LINKUSD",
    "AVAXUSD",
    "ETHUSD",
    "BNBUSD",
    "LTCUSD",
]
COMPONENTS = [
    {
        "name": "Market data stream",
        "status": "healthy",
        "detail": "newest 4h candle closed 61s ago",
    },
    {"name": "Exchange private stream", "status": "healthy", "detail": "connected"},
    {"name": "Risk governor", "status": "healthy", "detail": "enforcing; gate open"},
    {
        "name": "Order reconciliation",
        "status": "healthy",
        "detail": "last run 21:30; 0 discrepancies",
    },
    {"name": "Event journal", "status": "healthy", "detail": "backlog 0; 0 buffered writes"},
    {"name": "Candle storage", "status": "healthy", "detail": "persisting"},
]
LIMITS = {
    "max_open_risk": 0.06,
    "max_positions": 6,
    "loss_pause_after": 5,
    "loss_pause_hours": 48,
    "drawdown_reduce": 0.2,
    "drawdown_halt": 0.4,
    "risk_per_trade": 0.01,
}


def _curve(start: float, end: float, days: int, seed: int, now: datetime) -> list[dict]:
    rng = random.Random(seed)
    n = days * 24
    out = []
    for i in range(n + 1):
        level = start + (end - start) * i / n
        wobble = math.sin(i / 17) * start * 0.004 + rng.gauss(0, start * 0.0012)
        ts = (now - timedelta(hours=n - i)).isoformat()
        out.append({"ts": ts, "equity": level + (wobble if i < n else 0)})
    return out


# rough prices, only so the sample trades have sensible entries, stops and targets
PRICES = {
    "XRPUSD": 2.31,
    "DOGEUSD": 0.318,
    "BTCUSD": 97200.0,
    "ADAUSD": 0.94,
    "LINKUSD": 22.9,
    "AVAXUSD": 39.4,
    "ETHUSD": 3490.0,
    "BNBUSD": 688.0,
    "LTCUSD": 104.0,
}


def _trades(seed: int, scale: float, now: datetime) -> list[dict]:
    """Closed trades as a bot reports them: the result plus the plan it opened with."""
    rng = random.Random(seed)
    out = []
    for i, coin in enumerate(COINS):
        win = i % 2 == 0
        r = 1.5 if win else -1.0
        risk = scale * (0.9 + rng.random() * 0.3)
        side = "sell" if coin == "ADAUSD" else "buy"
        sign = 1 if side == "buy" else -1
        entry = PRICES[coin] * (1 + rng.uniform(-0.03, 0.03))
        gap = entry * 0.035
        stop, target = entry - sign * gap, entry + sign * gap * 1.5
        closed = now - timedelta(hours=6 + i * 30)
        fees = round(0.05 * scale, 2)
        net = round(r * risk - fees, 2)
        out.append(
            {
                "id": f"demo-{seed}-{i}",
                "symbol": coin,
                "side": side,
                "entry": f"{entry:.6g}",
                "exit": f"{target if win else stop:.6g}",
                "exit_reason": "tp_hit" if win else "sl_hit",
                "size": f"{risk / gap:.6g}",
                "contract_value": "1",
                "net_pnl": net,
                "fees": fees,
                "gross_pnl": round(net + fees + 0.02 * scale, 2),
                "funding": round(-0.02 * scale, 2),
                "realized_r": r,
                "intended_entry": f"{entry * (1 - sign * 0.0004):.6g}",
                "entry_slippage_bps": 4.0,
                "initial_stop": f"{stop:.6g}",
                "final_stop": None,
                "take_profit": f"{target:.6g}",
                "stop_mode": "fixed",
                "time_stop_at": None,
                "opened_at": (closed - timedelta(hours=8 + (i * 13) % 60)).isoformat(),
                "closed_at": closed.isoformat(),
            }
        )
    return out


def _decisions(seed: int, trades: list[dict], positions: list[dict], now: datetime) -> list[dict]:
    """Signals as a bot reports them: the ones behind its trades, and some it turned down."""
    close = now.replace(minute=0, second=0, microsecond=0)
    close -= timedelta(hours=close.hour % 4)

    def row(i, symbol, side, status, reason=None, bars_ago=0, rank=1, of=1):
        return {
            "id": f"sig-{seed}-{i}",
            "symbol": symbol,
            "side": side,
            "status": status,
            "reason": reason,
            "bar_close": (close - timedelta(hours=4 * bars_ago)).isoformat(),
            "created_at": (
                close - timedelta(hours=4 * bars_ago) + timedelta(seconds=8)
            ).isoformat(),
            "rank": rank,
            "batch_size": of,
            "strength": 1.2,
            "risk_pct": 0.0 if reason else 1.0,
            "entry": "100",
            "stop": "96",
            "take_profit": "106",
        }

    out = [
        row(f"p{i}", p["symbol"], p["side"], "triggered", bars_ago=5)
        for i, p in enumerate(positions)
    ]
    out.append(row("r1", "AVAXUSD", "buy", "cancelled", "portfolio:correlated_risk", 5, 3, 3))
    out.append(row("r2", "LTCUSD", "sell", "cancelled", "portfolio:max_entries_per_bar", 2, 2, 2))
    out.append(row("r3", "BNBUSD", "buy", "cancelled", "ioc_no_liquidity", 9))
    for i, t in enumerate(trades[:4]):
        kind = {"tp_hit": "tp", "sl_hit": "sl"}[t["exit_reason"]]
        opened = datetime.fromisoformat(t["opened_at"])
        bars = max(0, int((close - opened).total_seconds() // 14400) + 1)
        out.append({**row(i, t["symbol"], t["side"], kind, bars_ago=bars), "id": t["id"]})
    return sorted(out, key=lambda d: d["created_at"], reverse=True)


def _watch(seed: int, now: datetime) -> list[dict]:
    """Each coin's last close and the prices that would open a trade."""
    rng = random.Random(seed * 7)
    close_at = now.replace(minute=0, second=0, microsecond=0)
    close_at -= timedelta(hours=close_at.hour % 4)
    out = []
    for coin, price in {"SOLUSD": 195.68, **PRICES}.items():
        up, down = rng.uniform(0.002, 0.09), rng.uniform(0.004, 0.12)
        out.append(
            {
                "symbol": coin,
                "tradable": True,
                "ready": True,
                "as_of": close_at.isoformat(),
                "close": price,
                "long_at": price * (1 + up),
                "short_at": price * (1 - down),
            }
        )
    return out


def _pos(coid, symbol, side, size, cv, entry, mark, stop, target) -> dict:
    return {
        "client_order_id": coid,
        "symbol": symbol,
        "side": side,
        "size": str(size),
        "contract_value": str(cv),
        "entry": str(entry),
        "mark": mark,
        "initial_stop": str(stop),
        "current_stop": str(stop),
        "take_profit": str(target),
        "stop_mode": "fixed",
        "protective": "verified",
        "opened_at": (datetime.now(timezone.utc) - timedelta(hours=19)).isoformat(),
    }


def _unrealized(p: dict) -> float:
    sign = 1 if p["side"] == "buy" else -1
    units = float(p["size"]) * float(p["contract_value"])
    return (p["mark"] - float(p["entry"])) * units * sign


def _snapshot(kind, label, initial, equity, seed, positions, now, **extra) -> dict:
    return {
        "generated_at": now.isoformat(),
        "overall": extra.get("overall", "healthy"),
        "environment": {
            "bot_label": label,
            "venue": "binance" if kind == "demo" else "delta",
            "strategy": {
                "name": "trend_portfolio_tp15_pause_h",
                "version": "0.1.0",
                "strategy": "trend_breakout",
                "config_path": "signal_bot/research/strategies/trend_portfolio_tp15_pause_h.toml",
            },
        },
        "components": extra.get("components", COMPONENTS),
        "risk": {"kill_switch_active": False, "circuit_breakers": {}, "blocking_reason": None},
        "account": {
            "initial": initial,
            "equity": equity,
            "unrealized": sum(_unrealized(p) for p in positions),
        },
        "equity_curve": _curve(initial, equity, 12, seed, now),
        "trades": (trades := _trades(seed, initial * 0.0105, now)),
        "decisions": _decisions(seed, trades, positions, now),
        "trend": {
            "params": {"entry_lookback": 55, "breakout_volume_mult": 0.0},
            "watch": _watch(seed, now),
        },
        "protection": [{**p, "signal_id": f"sig-{seed}-p{i}"} for i, p in enumerate(positions)],
        "orders": [
            {
                "client_order_id": p["client_order_id"],
                "symbol": p["symbol"],
                "side": p["side"],
                "state": "filled",
                "avg_price": p["entry"],
                "reason": None,
                "updated_at": (now - timedelta(hours=4)).isoformat(),
            }
            for p in positions
        ],
        "audit": extra.get("audit", []),
        "portfolio": {
            "open_risk_pct": 2.2,
            "positions": len(positions),
            "drawdown_pct": 0.4,
            "loss_streak": 0,
            "loss_pause_until": None,
            "entries_allowed": True,
            "peak_equity": equity,
            "limits": LIMITS,
        },
        "uptime_seconds": 950_000,
    }


def build_bots(now: datetime) -> dict[int, dict]:
    def sol(c):
        return _pos(f"sol-{c}", "SOLUSD", "buy", 3, 1, 192.20, 195.68, 186.40, 200.90)

    def eth(c):
        return _pos(f"eth-{c}", "ETHUSD", "buy", 14, 0.01, 3514, 3483, 3412, 3667)

    link = _pos("link-2", "LINKUSD", "buy", 40, 1, 22.46, 23.27, 21.84, 24.0)
    btc = _pos("btc-5", "BTCUSDT", "buy", 0.01, 1, 97480, 97750, 96150, 99475)
    audit = [
        {
            "at": "2026-12-20T15:50:00+00:00",
            "action": "resume",
            "reason": "server update",
            "succeeded": True,
        },
        {
            "at": "2026-12-20T15:35:00+00:00",
            "action": "halt",
            "reason": "server update",
            "succeeded": True,
        },
    ]
    feed_down = [
        {"name": "Market data stream", "status": "degraded", "detail": "cannot connect: reset"},
        {"name": "Risk governor", "status": "healthy", "detail": "enforcing; gate open"},
    ]
    return {
        1: _snapshot("live", "LIVE Delta Old H", 1411.76, 1452.71, 1, [sol(1), eth(1)], now),
        2: _snapshot("paper", "Main", 10000, 10250, 2, [sol(2), eth(2), link], now),
        3: _snapshot(
            "paper", "TP 1.5R + pause", 10000, 9920, 3, [dict(link, client_order_id="l3")], now
        ),
        4: _snapshot("paper", "Pause + H 1%", 5000, 5080, 4, [sol(4), eth(4)], now, audit=audit),
        5: _snapshot(
            "demo",
            "Binance demo 1%",
            5000,
            4928.24,
            5,
            [btc],
            now,
            overall="degraded",
            components=feed_down,
        ),
    }


async def fake_bots(now: datetime) -> web.AppRunner:
    bots = build_bots(now)

    async def status(request):
        snap = bots[int(request.match_info["n"])]
        return web.json_response(snap, dumps=lambda o: json.dumps(o, default=str))

    async def risk(request):
        if request.headers.get("Authorization") != f"Bearer {DEMO_TOKEN}":
            return web.json_response({"error": "unauthorised"}, status=401)
        snap = bots[int(request.match_info["n"])]
        body = await request.json()
        halt = request.match_info["action"] == "halt"
        at = datetime.now(timezone.utc).isoformat()
        snap["risk"] = {
            "kill_switch_active": halt,
            "kill_switch_reason": body.get("reason") if halt else None,
            "kill_switch_set_at": at if halt else None,
            "circuit_breakers": {},
        }
        snap["overall"] = "halted" if halt else "healthy"
        action = request.match_info["action"]
        snap["audit"] = [
            {"at": at, "action": action, "reason": body.get("reason"), "succeeded": True},
            *snap["audit"],
        ]
        return web.json_response({"ok": True})

    async def candles(request):
        """Made-up candles for the asked window, like Delta's ``/v2/history/candles``."""
        sym = request.query.get("symbol", "SOLUSD")
        steps = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
        step = steps.get(request.query.get("resolution", "4h"), 14400)
        base = {"SOLUSD": 188.5, **PRICES}.get(sym, 100)
        end = int(request.query.get("end", now.timestamp())) // step * step
        start = int(request.query.get("start", end - 59 * step)) // step * step
        rng = random.Random(f"{sym}{step}")
        rows, price = [], base
        for t in range(start, end + 1, step):
            o = price
            price = o * (1 + rng.gauss(0.0002, 0.004))
            hi = max(o, price) * (1 + rng.random() * 0.003)
            lo = min(o, price) * (1 - rng.random() * 0.003)
            rows.append({"time": t, "open": o, "high": hi, "low": lo, "close": price})
        return web.json_response({"result": rows})

    app = web.Application()
    app.add_routes(
        [
            web.get("/bot/{n}/api/status", status),
            web.post("/bot/{n}/api/risk/{action}", risk),
            web.get("/v2/history/candles", candles),
        ]
    )
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", FAKE_PORT).start()
    return runner


async def main() -> None:
    now = datetime.now(timezone.utc)
    runner = await fake_bots(now)
    base = f"http://127.0.0.1:{FAKE_PORT}/bot"
    phone = PhoneServer(
        [
            BotConfig(1, "Live (Old H)", "live", f"{base}/1"),
            BotConfig(2, "Main", "paper", f"{base}/2"),
            BotConfig(3, "Third", "paper", f"{base}/3"),
            BotConfig(4, "Pause + H", "paper", f"{base}/4"),
            BotConfig(5, "Binance demo", "demo", f"{base}/5"),
        ],
        candles_url=f"http://127.0.0.1:{FAKE_PORT}",
        port=PHONE_PORT,
    )
    await phone.start()
    print(f"Phone app (sample data): http://127.0.0.1:{PHONE_PORT}/   operator token: {DEMO_TOKEN}")
    try:
        await asyncio.Event().wait()
    finally:
        await phone.stop()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
