"""Tests for RiskGovernor."""

import os
import tempfile
import uuid
from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from signal_bot.core.clock import ManualClock
from signal_bot.db.models import Base, RiskState, Signal
from signal_bot.observability import metrics
from signal_bot.risk.governor import RiskGovernor

# Shared temp-file SQLite engine so multiple sessions see the same data.
_fd, _DB_PATH = tempfile.mkstemp(suffix=".db")
os.close(_fd)
_TEST_ENGINE = create_async_engine(f"sqlite+aiosqlite:///{_DB_PATH}", echo=False)
_TestSessionLocal = async_sessionmaker(
    bind=_TEST_ENGINE, class_=AsyncSession, expire_on_commit=False
)


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_test_db() -> AsyncGenerator[None, None]:
    async with _TEST_ENGINE.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    await _TEST_ENGINE.dispose()
    try:
        os.unlink(_DB_PATH)
    except PermissionError:
        pass  # Windows may keep the file locked briefly


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with _TestSessionLocal() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def clean_tables(db_session: AsyncSession) -> None:
    """Truncate tables before every test to isolate state."""
    await db_session.execute(delete(RiskState))
    await db_session.execute(delete(Signal))
    await db_session.commit()


@pytest_asyncio.fixture
async def governor() -> AsyncGenerator[RiskGovernor, None]:
    g = RiskGovernor(
        session_factory=_TestSessionLocal,
        delta_client=None,
        telegram=None,
        daily_loss_limit_r=-3.0,
        max_trades_per_day=10,
        max_concurrent_positions=3,
        max_consecutive_losses=5,
        min_balance_usdt=50.0,
    )
    yield g


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


async def _seed_risk_state(session: AsyncSession, **kwargs) -> RiskState:
    existing = await session.get(RiskState, 1)
    if existing:
        for k, v in kwargs.items():
            setattr(existing, k, v)
        await session.commit()
        return existing
    state = RiskState(id=1, **kwargs)
    session.add(state)
    await session.commit()
    return state


async def _seed_signal(session: AsyncSession, status: str = "triggered") -> Signal:
    signal = Signal(
        symbol="BTCUSDT",
        side="long",
        entry=Decimal("65000"),
        stop_loss=Decimal("64000"),
        take_profit=Decimal("67000"),
        leverage=10,
        risk_pct=Decimal("1.0"),
        account_size_assumed=Decimal("10000"),
        est_hold_minutes=30,
        status=status,
    )
    session.add(signal)
    await session.commit()
    return signal


# ---------------------------------------------------------------------------
# 1. pre-trade checks — each limit breached individually
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_kill_switch_blocks(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, kill_switch_active=True, kill_switch_reason="panic")
    allowed, reason = await governor.check(None)
    assert not allowed
    assert "kill_switch_active" in reason


@pytest.mark.asyncio
async def test_daily_loss_limit_blocks(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, daily_pnl_r=Decimal("-4.0"))
    allowed, reason = await governor.check(None)
    assert not allowed
    assert "daily_loss_limit_r" in reason


@pytest.mark.asyncio
async def test_max_trades_per_day_blocks(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, daily_trade_count=10)
    allowed, reason = await governor.check(None)
    assert not allowed
    assert "max_trades_per_day" in reason


@pytest.mark.asyncio
async def test_max_concurrent_positions_blocks(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, current_open_positions=3)
    for _ in range(3):
        await _seed_signal(db_session, status="triggered")
    allowed, reason = await governor.check(None)
    assert not allowed
    assert "max_concurrent_positions" in reason


@pytest.mark.asyncio
async def test_max_consecutive_losses_blocks(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, consecutive_losses=5)
    allowed, reason = await governor.check(None)
    assert not allowed
    assert "max_consecutive_losses" in reason


@pytest.mark.asyncio
async def test_min_balance_blocks(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session)
    exchange = MagicMock()
    exchange.available_balance = AsyncMock(return_value=Decimal("10.0"))
    governor.exchange = exchange
    allowed, reason = await governor.check(None)
    assert not allowed
    assert "min_balance_usdt" in reason


@pytest.mark.asyncio
async def test_all_clear_allows(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session)
    allowed, reason = await governor.check(None)
    assert allowed
    assert reason is None


# ---------------------------------------------------------------------------
# 2. outcome sequences
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_win_resets_consecutive_losses(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, consecutive_losses=3, daily_trade_count=2)
    sid = uuid.uuid4()
    await governor.record_outcome(sid, Decimal("2.0"), won=True)
    state = await db_session.get(RiskState, 1)
    assert state.consecutive_losses == 0
    assert state.daily_pnl_r == Decimal("2.0")
    # trades are counted at submission (record_submission), not on close
    assert state.daily_trade_count == 2


@pytest.mark.asyncio
async def test_loss_increments_streak(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, consecutive_losses=2, daily_trade_count=1)
    sid = uuid.uuid4()
    await governor.record_outcome(sid, Decimal("-1.0"), won=False)
    state = await db_session.get(RiskState, 1)
    assert state.consecutive_losses == 3
    assert state.daily_pnl_r == Decimal("-1.0")
    assert state.daily_trade_count == 1


@pytest.mark.asyncio
async def test_consecutive_losses_auto_trip_kill_switch(
    governor: RiskGovernor, db_session: AsyncSession
):
    await _seed_risk_state(db_session, consecutive_losses=4, daily_trade_count=4)
    sid = uuid.uuid4()
    await governor.record_outcome(sid, Decimal("-1.0"), won=False)
    state = await db_session.get(RiskState, 1)
    assert state.kill_switch_active is True
    assert "max_consecutive_losses" in (state.kill_switch_reason or "")


# ---------------------------------------------------------------------------
# 3. daily reset
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_daily_reset_zeros_counters(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(
        db_session,
        daily_pnl_r=Decimal("-5.0"),
        daily_trade_count=7,
        consecutive_losses=3,
        last_reset_date=_utc_today() - timedelta(days=1),
    )
    await governor._do_daily_reset()
    state = await db_session.get(RiskState, 1)
    assert state.daily_pnl_r == Decimal("0")
    assert state.daily_trade_count == 0
    assert state.consecutive_losses == 0
    assert state.last_reset_date == _utc_today()


@pytest.mark.asyncio
async def test_daily_reset_preserves_kill_switch(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(
        db_session,
        kill_switch_active=True,
        kill_switch_reason="manual",
        daily_pnl_r=Decimal("-5.0"),
        last_reset_date=_utc_today() - timedelta(days=1),
    )
    await governor._do_daily_reset()
    state = await db_session.get(RiskState, 1)
    assert state.kill_switch_active is True
    assert state.kill_switch_reason == "manual"


# ---------------------------------------------------------------------------
# 4. management API
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_set_and_clear_kill_switch(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session)
    await governor.set_kill_switch("operator panic")
    state = await db_session.get(RiskState, 1)
    await db_session.refresh(state)
    assert state.kill_switch_active is True
    assert state.kill_switch_reason == "operator panic"

    await governor.clear_kill_switch()
    state = await db_session.get(RiskState, 1)
    await db_session.refresh(state)
    assert state.kill_switch_active is False
    assert state.kill_switch_reason is None


@pytest.mark.asyncio
async def test_get_status(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(
        db_session,
        daily_pnl_r=Decimal("-1.5"),
        daily_trade_count=3,
        consecutive_losses=1,
    )
    status = await governor.get_status()
    assert status["kill_switch_active"] is False
    assert status["daily_pnl_r"] == Decimal("-1.5")
    assert status["daily_trade_count"] == 3
    assert status["consecutive_losses"] == 1


# ---------------------------------------------------------------------------
# 5. alert rate limiting
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_alert_rate_limit(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, kill_switch_active=True)
    assert governor._should_alert("kill_switch_active: reason1") is True
    assert governor._should_alert("kill_switch_active: reason2") is False
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    governor._alert_cooldown["kill_switch_active"] = past
    assert governor._should_alert("kill_switch_active: reason3") is True


# ---------------------------------------------------------------------------
# 6. Signal Bot 2.0: fail-closed behaviour, breakers, submission counting
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_record_submission_counts_trades(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session, daily_trade_count=9)
    await governor.record_submission(uuid.uuid4())
    allowed, reason = await governor.check(None)
    assert not allowed and "max_trades_per_day" in reason


@pytest.mark.asyncio
async def test_circuit_breaker_blocks_until_cleared(governor: RiskGovernor, db_session):
    await _seed_risk_state(db_session)
    governor.set_breaker("exchange_stream_down", "ws disconnected")
    allowed, reason = await governor.check(None)
    assert not allowed and "exchange_stream_down" in reason
    assert governor.gate_open()[0] is False
    governor.clear_breaker("exchange_stream_down")
    assert (await governor.check(None))[0] is True
    assert governor.gate_open() == (True, None)


@pytest.mark.asyncio
async def test_state_store_failure_fails_closed_and_marks_unhealthy():
    class BrokenSession:
        async def __aenter__(self):
            raise ConnectionError("database is down")

        async def __aexit__(self, *a):
            return False

    gov = RiskGovernor(session_factory=lambda: BrokenSession(), exchange=None)
    allowed, reason = await gov.check(None)
    assert not allowed and reason == "risk_state_unavailable"
    assert gov.healthy is False
    assert gov.gate_open()[0] is False


@pytest.mark.asyncio
async def test_balance_error_fails_closed(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(db_session)
    exchange = MagicMock()
    exchange.available_balance = AsyncMock(side_effect=TimeoutError("venue slow"))
    governor.exchange = exchange
    allowed, reason = await governor.check(None)
    assert not allowed and reason == "balance_unavailable"


@pytest.mark.asyncio
async def test_missed_midnight_rolls_counters(governor: RiskGovernor, db_session: AsyncSession):
    await _seed_risk_state(
        db_session,
        daily_pnl_r=Decimal("-5"),
        daily_trade_count=10,
        last_reset_date=_utc_today() - timedelta(days=2),
    )
    allowed, reason = await governor.check(None)
    assert allowed, reason


@pytest.mark.asyncio
async def test_kill_switch_engages_in_memory_even_if_db_write_fails():
    class BrokenSession:
        async def __aenter__(self):
            raise ConnectionError("database is down")

        async def __aexit__(self, *a):
            return False

    gov = RiskGovernor(session_factory=lambda: BrokenSession())
    with pytest.raises(ConnectionError):
        await gov.set_kill_switch("protective order failed")
    assert gov.gate_open()[0] is False


@pytest.mark.asyncio
async def test_submitted_and_unknown_orders_count_as_exposure(governor, db_session):
    await _seed_risk_state(db_session)
    for status in ("submitted", "submission_unknown", "triggered"):
        await _seed_signal(db_session, status=status)
    allowed, reason = await governor.check(None)
    assert not allowed and "max_concurrent_positions" in reason


@pytest.mark.asyncio
async def test_open_risk_counts_against_daily_loss_budget(governor, db_session):
    """-1.5R realised + one open trade + the new one = -3.5R worst case > -3R budget."""
    await _seed_risk_state(db_session, daily_pnl_r=Decimal("-1.5"))
    await _seed_signal(db_session, status="triggered")
    allowed, reason = await governor.check(None)
    assert not allowed and reason.startswith("daily_loss_budget")


@pytest.mark.asyncio
async def test_daily_loss_budget_allows_when_room_remains(governor, db_session):
    await _seed_risk_state(db_session, daily_pnl_r=Decimal("-1.0"))
    await _seed_signal(db_session, status="triggered")
    assert (await governor.check(None))[0] is True  # -1 - 2 = -3, not beyond -3


@pytest.mark.asyncio
async def test_trend_portfolio_replaces_the_open_risk_projection(governor, db_session):
    """With the portfolio's own open-risk cap wired in, the 1R-per-position projection is off."""
    await _seed_risk_state(db_session, daily_pnl_r=Decimal("-1.5"))
    await _seed_signal(db_session, status="triggered")
    governor.project_open_risk = False
    allowed, reason = await governor.check(None)
    assert allowed, reason


@pytest.mark.asyncio
async def test_portfolio_recheck_gates_trend_signals_and_fails_closed(governor, db_session):
    await _seed_risk_state(db_session)
    sig = type("Sig", (), {"strategy": "trend_breakout"})()

    async def refuse(signal):
        return False, "portfolio:correlated_risk"

    governor.portfolio_check = refuse
    assert await governor.check(sig) == (False, "portfolio:correlated_risk")

    async def broken(signal):
        raise RuntimeError("venue down")

    governor.portfolio_check = broken
    assert await governor.check(sig) == (False, "portfolio_unavailable")
    # other strategies are not subject to the portfolio rules
    other = type("Sig", (), {"strategy": "liquidity_sweep"})()
    assert (await governor.check(other))[0] is True


@pytest.mark.asyncio
async def test_portfolio_drawdown_breaker_opens_and_clears(governor):
    summary = {"entries_allowed": False, "drawdown_pct": 21.0, "limits": {"drawdown_halt": 0.2}}

    async def monitor():
        return summary

    governor.portfolio_monitor = monitor
    await governor.check_portfolio_drawdown()
    assert "portfolio_drawdown" in governor.breakers
    summary["entries_allowed"] = True
    await governor.check_portfolio_drawdown()
    assert "portfolio_drawdown" not in governor.breakers


@pytest.mark.asyncio
async def test_loss_pause_opens_its_own_breaker_not_the_drawdown_one(governor):
    until = "2026-12-22T13:26:00+00:00"
    summary = {
        "entries_allowed": False,
        "drawdown_pct": 4.52,
        "loss_streak": 7,
        "loss_pause_until": until,
        "limits": {"drawdown_halt": 0.2},
    }

    async def monitor():
        return summary

    governor.portfolio_monitor = monitor
    await governor.check_portfolio_drawdown()
    assert set(governor.breakers) == {"portfolio_loss_pause"}
    assert governor.breakers["portfolio_loss_pause"] == (
        f"7 losing trades in a row: no new entries until {until}"
    )
    assert governor.gate_open()[0] is False

    # a deep drawdown during the pause shows both causes
    summary["drawdown_pct"] = 20.0
    await governor.check_portfolio_drawdown()
    assert set(governor.breakers) == {"portfolio_loss_pause", "portfolio_drawdown"}

    # the pause ends but the drawdown still blocks
    summary["loss_pause_until"] = None
    await governor.check_portfolio_drawdown()
    assert set(governor.breakers) == {"portfolio_drawdown"}

    summary.update(entries_allowed=True, drawdown_pct=3.0)
    await governor.check_portfolio_drawdown()
    assert governor.breakers == {}


@pytest.mark.asyncio
async def test_an_open_breaker_does_not_read_as_an_unhealthy_governor(governor):
    """A bot that starts inside a pause must not page "cannot evaluate limits"."""
    metrics.GOVERNOR_HEALTHY.set(0)  # as at start-up, before any check
    governor.set_breaker("portfolio_loss_pause", "7 losing trades in a row")
    assert (await governor.check(None))[0] is False
    assert metrics.GOVERNOR_HEALTHY._value.get() == 1
    # a state store that really failed still reads unhealthy while the breaker is open
    governor._state_store_ok = False
    await governor.check(None)
    assert metrics.GOVERNOR_HEALTHY._value.get() == 0


@pytest.mark.asyncio
async def test_a_block_with_no_known_cause_still_opens_a_breaker(governor):
    async def monitor():
        return {"entries_allowed": False}

    governor.portfolio_monitor = monitor
    await governor.check_portfolio_drawdown()
    assert set(governor.breakers) == {"portfolio_drawdown"}


# ---------------------------------------------------------------------------
# scheduled start (ENTRIES_NOT_BEFORE)
# ---------------------------------------------------------------------------

START = datetime(2026, 12, 31, 18, 30, tzinfo=timezone.utc)  # 1 Jan 2027, 00:00 IST


def _waiting_governor(now: datetime) -> tuple[RiskGovernor, ManualClock]:
    clock = ManualClock(now)
    g = RiskGovernor(
        session_factory=_TestSessionLocal,
        telegram=None,
        daily_loss_limit_r=-3.0,
        max_trades_per_day=10,
        max_concurrent_positions=3,
        max_consecutive_losses=5,
        min_balance_usdt=50.0,
        clock=clock,
    )
    g.entries_not_before = START
    return g, clock


@pytest.mark.asyncio
async def test_scheduled_start_refuses_entries_until_the_time_then_opens(db_session):
    await _seed_risk_state(db_session)
    g, clock = _waiting_governor(START - timedelta(days=3))
    signal = await _seed_signal(db_session, status="pending")

    allowed, reason = await g.check(signal)
    assert not allowed and reason == "scheduled_start: entries open at 2026-12-31 18:30 UTC"
    assert g.gate_open() == (False, reason)  # the last-moment gate agrees
    status = await g.get_status()
    assert status["entries_not_before"] == START.isoformat()
    assert status["blocking_reason"] == reason

    clock.set(START - timedelta(seconds=1))
    assert not (await g.check(signal))[0]

    clock.set(START)  # the moment itself is open
    assert await g.check(signal) == (True, None)
    assert g.gate_open() == (True, None)
    assert (await g.get_status())["entries_not_before"] is None
    assert g.cached_status()["entries_not_before"] is None


@pytest.mark.asyncio
async def test_real_problems_show_as_themselves_while_waiting_to_start(db_session):
    await _seed_risk_state(db_session)
    g, _clock = _waiting_governor(START - timedelta(hours=1))

    g.set_breaker("exchange_auth", "key rejected")
    assert "exchange_auth" in (await g.check(None))[1]
    g.clear_breaker("exchange_auth")

    exchange = MagicMock()
    exchange.available_balance = AsyncMock(return_value=Decimal("10.0"))
    g.exchange = exchange
    assert "min_balance_usdt" in (await g.check(None))[1]

    exchange.available_balance = AsyncMock(return_value=Decimal("1400.0"))
    g._balance_cache = None
    assert (await g.check(None))[1].startswith("scheduled_start")


@pytest.mark.asyncio
async def test_no_scheduled_start_means_no_waiting(governor, db_session):
    await _seed_risk_state(db_session)
    assert governor.entries_not_before is None
    assert governor.scheduled_start_pending() is None
    assert await governor.check(None) == (True, None)
    assert (await governor.get_status())["entries_not_before"] is None


@pytest.mark.asyncio
async def test_periodic_loop_does_not_alert_while_waiting_and_announces_the_start(db_session):
    await _seed_risk_state(db_session)
    g, clock = _waiting_governor(START - timedelta(minutes=5))
    g.telegram = MagicMock()
    g._send_alert = AsyncMock()
    g.check_interval = 0

    async def one_pass():
        g._running = True
        calls = 0
        real_check = g.check

        async def check_once(signal=None):
            nonlocal calls
            calls += 1
            if calls >= 1:
                g._running = False
            return await real_check(signal)

        g.check = check_once
        await g._periodic_check_loop()
        g.check = real_check

    await one_pass()
    g._send_alert.assert_not_awaited()  # waiting is not a failure

    clock.set(START + timedelta(seconds=30))
    await one_pass()
    g._send_alert.assert_awaited_once()
    assert "Scheduled start reached" in g._send_alert.await_args.args[0]

    await one_pass()  # said once only
    g._send_alert.assert_awaited_once()
