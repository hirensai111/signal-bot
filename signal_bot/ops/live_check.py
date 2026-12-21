"""Live readiness check for a Delta Exchange India account.  Read-only: places no orders.

    docker compose exec bot-live python -m signal_bot.ops.live_check    # in the running bot
    SIGNAL_BOT_COMMIT=$(git rev-parse HEAD) docker compose --profile live run --rm --no-deps \\
        bot-live python -m signal_bot.ops.live_check                    # bot not running
    python -m signal_bot.ops.live_check            # with the same environment as the bot

Run it with the live bot's own settings (keys, DELTA_MODE, strategy) before real money
trades.  Each line is PASS / WARN / FAIL; the exit code is 1 on any FAIL.

* settings: live mode on Delta, keys present, the production acknowledgement, the
  strategy and its risk per trade, the scheduled start (ENTRIES_NOT_BEFORE);
* Delta private REST: the key signs in (a rejected key usually means the server's IP is
  not whitelisted for it) and the wallet answers; balance in USD and rupees;
* every coin of the strategy is a live perpetual on this Delta environment;
* the account is clean: no open positions and no resting orders (the bot refuses to
  trade next to positions it does not own);
* Delta private WebSocket: key-auth succeeds (fills and stops arrive on it);
* the one check it cannot make is whether the key may trade: Delta shows that
  permission only in its API-key settings page.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tomllib
from datetime import timedelta, timezone
from decimal import Decimal

from signal_bot.config import settings
from signal_bot.core.clock import SYSTEM_CLOCK
from signal_bot.delta.client import DeltaClient, DeltaWebSocket, DeltaWebSocketAuthError
from signal_bot.execution.delta_adapter import DeltaExchangeAdapter
from signal_bot.ops.preflight import Check
from signal_bot.provenance import git_info
from signal_bot.risk.portfolio import PortfolioLimits, apply_operator_caps, governor_defaults

IST = timezone(timedelta(hours=5, minutes=30))


def _strategy() -> dict:
    """The strategy document, found the way the bot finds it.

    In the Docker image the working directory is not the repository and the TOMLs ship
    inside the installed package, so the configured path is resolved as main does.
    """
    from signal_bot.main import resolve_strategy_config

    with resolve_strategy_config(settings.strategy_config).open("rb") as fh:
        return tomllib.load(fh)


def check_code() -> Check:
    """Which build is this?  A container started from an old image runs old rules."""
    commit = str(git_info().get("commit") or "unknown")
    known = commit not in ("", "unknown")
    return Check(
        "code",
        "PASS" if known else "WARN",
        f"commit {commit[:12]} (must be the commit you deployed)"
        if known
        else "commit unknown: this build was not made by deploy/update.sh",
    )


def check_settings(now=None) -> list[Check]:
    now = now or SYSTEM_CLOCK.now()
    out = [check_code()]
    live = settings.exec_mode == "live" and settings.exec_venue == "delta"
    out.append(
        Check(
            "mode",
            "PASS" if live else "FAIL",
            f"EXEC_MODE={settings.exec_mode} EXEC_VENUE={settings.exec_venue} "
            f"DELTA_MODE={settings.delta_mode}"
            + ("" if live else " (the live Delta bot needs EXEC_MODE=live, EXEC_VENUE=delta)"),
        )
    )
    keys = bool(settings.delta_api_key and settings.delta_api_secret)
    out.append(
        Check(
            "api key", "PASS" if keys else "FAIL", "set" if keys else "DELTA_API_KEY/SECRET empty"
        )
    )
    if settings.delta_mode == "production":
        ack = settings.live_trading_acknowledged
        out.append(
            Check(
                "real-money switch",
                "PASS" if ack else "WARN",
                "LIVE_TRADING_ACKNOWLEDGED=true: the bot may trade real money"
                if ack
                else "LIVE_TRADING_ACKNOWLEDGED is not true: the bot will refuse to start "
                "until you set it",
            )
        )
    else:
        out.append(Check("real-money switch", "PASS", "testnet: practice funds only"))
    problems = [p for p in settings.validate_for_startup() if "LIVE_TRADING_ACKNOWLEDGED" not in p]
    out.append(
        Check("startup validation", "FAIL" if problems else "PASS", "; ".join(problems) or "ok")
    )
    try:
        at = settings.entries_not_before_at()
    except ValueError:
        at = None  # already reported by startup validation
    if at is None:
        out.append(Check("scheduled start", "WARN", "not set: entries open as soon as it runs"))
    elif now >= at:
        out.append(Check("scheduled start", "PASS", f"{at:%Y-%m-%d %H:%M} UTC has passed: open"))
    else:
        left = at - now
        out.append(
            Check(
                "scheduled start",
                "PASS",
                f"entries open at {at:%Y-%m-%d %H:%M} UTC = {at.astimezone(IST):%d %b %Y %H:%M} IST "
                f"(in {left.days}d {left.seconds // 3600}h {left.seconds % 3600 // 60}m)",
            )
        )
    out.append(
        Check(
            "operator token",
            "PASS" if settings.operator_token else "WARN",
            "set (halt/resume enabled)"
            if settings.operator_token
            else "OPERATOR_TOKEN empty: the control room cannot halt",
        )
    )
    return out


def limits_for(doc: dict) -> PortfolioLimits:
    explicit = {k: getattr(settings, k) for k in settings.model_fields_set}
    return apply_operator_caps(PortfolioLimits.from_mapping(doc.get("portfolio")), explicit)


def check_limits(doc: dict) -> Check:
    """Do operator settings in the environment tighten the researched rules?

    RISK_PCT_PER_TRADE, MAX_CONCURRENT_POSITIONS, DAILY_LOSS_LIMIT_R, MAX_TRADES_PER_DAY and
    MAX_CONSECUTIVE_LOSSES only ever make the bot stricter, so a leftover value changes
    which trades it takes without any error (a kill switch after 5 losses, for example).
    """
    explicit = {k: getattr(settings, k) for k in settings.model_fields_set}
    researched = PortfolioLimits.from_mapping(doc.get("portfolio"))
    capped = apply_operator_caps(researched, explicit)
    want = governor_defaults(researched, {})
    have = governor_defaults(capped, explicit)
    changed = []
    if abs(capped.risk_per_trade - researched.risk_per_trade) > 1e-12:
        changed.append(
            f"base risk {capped.risk_per_trade:.2%} instead of {researched.risk_per_trade:.2%} "
            f"(RISK_PCT_PER_TRADE={settings.risk_pct_per_trade:g})"
        )
    names = {
        "max_concurrent_positions": "positions",
        "daily_loss_limit_r": "daily loss limit (R)",
        "max_trades_per_day": "trades a day",
        "max_consecutive_losses": "kill switch after losses in a row",
    }
    for key, label in names.items():
        if float(have[key]) != float(want[key]):
            changed.append(f"{label} {have[key]:g} instead of {want[key]:g} ({key.upper()})")
    if changed:
        return Check(
            "limits",
            "WARN",
            "settings in the environment tighten the researched rules: " + "; ".join(changed),
        )
    return Check(
        "limits",
        "PASS",
        f"as researched: {want['max_concurrent_positions']:g} positions, "
        f"{want['daily_loss_limit_r']:g}R a day, {want['max_trades_per_day']:g} trades a day, "
        f"kill switch after {want['max_consecutive_losses']:g} losses in a row",
    )


async def check_account(client: DeltaClient, doc: dict) -> list[Check]:
    out = []
    adapter = DeltaExchangeAdapter(client)
    universe = list(doc.get("universe", {}).get("symbols") or settings.symbols)
    tradable = [s for s in universe if s in client.symbol_map._binance_to_delta]
    missing = [s for s in universe if s not in tradable]
    all_listed = not missing
    out.append(
        Check(
            "coins",
            "PASS" if all_listed else ("WARN" if tradable else "FAIL"),
            f"{len(tradable)}/{len(universe)} tradable on Delta {settings.delta_mode}"
            + (f" (not listed: {', '.join(missing)})" if missing else ""),
        )
    )
    try:
        equity = await adapter.account_equity()
        available = await adapter.available_balance()
    except Exception as exc:
        out.append(
            Check(
                "wallet",
                "FAIL",
                f"{type(exc).__name__}: {str(exc)[:160]} (a rejected key usually means this "
                "server's IP is not whitelisted for the key, or the key is for the other "
                "Delta environment)",
            )
        )
        return out
    inr = equity * Decimal("85")
    floor = Decimal(str(settings.min_balance_usdt))
    out.append(
        Check(
            "wallet",
            "PASS" if available >= floor else "FAIL",
            f"equity ${equity:,.2f} (about Rs {inr:,.0f} at Delta's fixed Rs 85), "
            f"available ${available:,.2f}"
            + (
                ""
                if available >= floor
                else f": below the ${floor} minimum, the bot will not trade"
            ),
        )
    )
    lim = limits_for(doc)
    base = equity * Decimal(str(lim.risk_per_trade))
    if lim.soft_sizing:
        sizing = (
            f"${base * Decimal(str(lim.soft_risk_min)):,.2f} to "
            f"${base * Decimal(str(lim.soft_risk_max)):,.2f} a trade by breakout strength "
            f"(base {lim.risk_per_trade:.2%})"
        )
    else:
        sizing = f"${base:,.2f} a trade ({lim.risk_per_trade:.2%})"
    out.append(
        Check(
            "risk",
            "PASS",
            f"{doc.get('name')}: {sizing}, up to {lim.max_positions} positions, "
            f"{lim.max_open_risk:.0%} open risk, entries stop at {lim.drawdown_halt:.0%} drawdown",
        )
    )
    positions = await adapter.positions()
    out.append(
        Check(
            "open positions",
            "PASS" if not positions else "FAIL",
            "none"
            if not positions
            else f"{len(positions)} open ({', '.join(str(p.symbol) for p in positions)}): the bot "
            "blocks new entries next to positions it does not own; close them first",
        )
    )
    orders = await adapter.open_orders()
    out.append(
        Check(
            "resting orders",
            "PASS" if not orders else "WARN",
            "none" if not orders else f"{len(orders)} resting order(s) on the account: cancel them",
        )
    )
    return out


async def check_socket(client: DeltaClient, seconds: float) -> Check:
    async def sink(event: dict) -> None:
        return None

    ws = DeltaWebSocket(client, sink)
    ws._running = True
    task = asyncio.create_task(ws._connect_and_listen())
    try:
        for _ in range(int(seconds * 10)):
            if ws.last_auth_response is not None or task.done():
                break
            await asyncio.sleep(0.1)
        if task.done() and task.exception() is not None:
            exc = task.exception()
            kind = "key-auth refused" if isinstance(exc, DeltaWebSocketAuthError) else "failed"
            return Check("private socket", "FAIL", f"{kind}: {str(exc)[:160]}")
        auth = ws.last_auth_response
        if auth is None:
            return Check("private socket", "FAIL", f"no key-auth answer within {seconds:.0f}s")
        ok = bool(auth.get("success"))
        return Check(
            "private socket",
            "PASS" if ok else "FAIL",
            "key-auth accepted: order, position and fill updates will arrive"
            if ok
            else f"key-auth refused: {str(auth)[:160]}",
        )
    finally:
        ws._running = False
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


async def run(socket_seconds: float = 15.0) -> list[Check]:
    checks = check_settings()
    if not (settings.delta_api_key and settings.delta_api_secret):
        return checks
    try:
        doc = _strategy()
    except OSError as exc:
        return checks + [
            Check("strategy", "FAIL", f"cannot read {settings.strategy_config}: {exc}")
        ]
    symbols = list(doc.get("universe", {}).get("symbols") or settings.symbols)
    checks.append(check_limits(doc))
    try:
        async with DeltaClient(
            settings.delta_api_key, settings.delta_api_secret, settings.delta_mode, symbols=symbols
        ) as client:
            checks += await check_account(client, doc)
            checks.append(await check_socket(client, socket_seconds))
    except Exception as exc:
        checks.append(Check("delta", "FAIL", f"{type(exc).__name__}: {str(exc)[:200]}"))
    return checks


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--socket-seconds", type=float, default=15.0)
    args = ap.parse_args()
    checks = asyncio.run(run(args.socket_seconds))
    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f"{c.status:4}  {c.name:<{width}}  {c.detail}")
    failed = [c for c in checks if c.status == "FAIL"]
    warned = sum(c.status == "WARN" for c in checks)
    print(
        f"\n{'NOT READY' if failed else 'READY'}: {len(failed)} failed, {warned} warnings. "
        "This check placed no orders."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
