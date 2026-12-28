"""The read-only live readiness check: settings and limits (no network)."""

from __future__ import annotations

import tomllib
from datetime import datetime, timedelta, timezone

import pytest

from signal_bot.ops import live_check

OLD_H = "signal_bot/research/strategies/trend_portfolio_tp15_pause_h.toml"
START = "2026-12-31T18:30:00+00:00"


@pytest.fixture
def live_settings(monkeypatch):
    """The live Delta bot's environment (docker-compose bot-live), with fake keys."""
    s = live_check.settings
    for name, value in {
        "exec_mode": "live",
        "exec_venue": "delta",
        "delta_mode": "production",
        "delta_api_key": "k",
        "delta_api_secret": "s",
        "live_trading_acknowledged": True,
        "entries_not_before": START,
        "strategy_config": OLD_H,
        "risk_pct_per_trade": 1.5,
        "operator_token": "t",
    }.items():
        monkeypatch.setattr(s, name, value)
    # only the operator cap the compose service sets counts as explicitly set
    monkeypatch.setattr(s, "__pydantic_fields_set__", {"risk_pct_per_trade"})
    return s


def by_name(checks):
    return {c.name: c for c in checks}


def test_ready_settings_pass_and_show_the_start_in_ist(live_settings):
    now = datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)
    checks = by_name(live_check.check_settings(now))
    assert {c.status for c in checks.values()} == {"PASS"}
    start = checks["scheduled start"].detail
    assert "2026-12-31 18:30 UTC" in start and "01 Jan 2027 00:00 IST" in start
    assert "in 3d 12h 0m" in start
    assert "may trade real money" in checks["real-money switch"].detail


def test_missing_go_ahead_is_a_warning_and_wrong_mode_or_keys_fail(live_settings, monkeypatch):
    monkeypatch.setattr(live_settings, "live_trading_acknowledged", False)
    checks = by_name(live_check.check_settings())
    assert checks["real-money switch"].status == "WARN"
    assert "refuse to start" in checks["real-money switch"].detail
    assert checks["startup validation"].status == "PASS"  # reported once, as the switch

    monkeypatch.setattr(live_settings, "exec_mode", "paper")
    monkeypatch.setattr(live_settings, "delta_api_secret", "")
    checks = by_name(live_check.check_settings())
    assert checks["mode"].status == "FAIL" and checks["api key"].status == "FAIL"


def test_a_start_time_without_an_offset_fails_and_a_past_one_is_open(live_settings, monkeypatch):
    monkeypatch.setattr(live_settings, "entries_not_before", "2027-01-01T00:00:00")
    checks = by_name(live_check.check_settings())
    assert checks["startup validation"].status == "FAIL"
    assert "ENTRIES_NOT_BEFORE" in checks["startup validation"].detail

    monkeypatch.setattr(live_settings, "entries_not_before", START)
    after = datetime.fromisoformat(START) + timedelta(minutes=1)
    assert "has passed: open" in by_name(live_check.check_settings(after))["scheduled start"].detail

    monkeypatch.setattr(live_settings, "entries_not_before", "")
    assert by_name(live_check.check_settings())["scheduled start"].status == "WARN"


def test_limits_are_as_researched_with_only_the_compose_cap(live_settings):
    with open(OLD_H, "rb") as fh:
        doc = tomllib.load(fh)
    check = live_check.check_limits(doc)
    assert check.status == "PASS"
    assert "6 positions" in check.detail and "kill switch after 15 losses" in check.detail
    lim = live_check.limits_for(doc)
    assert lim.risk_per_trade == pytest.approx(0.01) and lim.max_positions == 6


def test_leftover_operator_settings_that_tighten_the_rules_are_called_out(
    live_settings, monkeypatch
):
    monkeypatch.setattr(live_settings, "max_concurrent_positions", 2)
    monkeypatch.setattr(live_settings, "max_consecutive_losses", 5)
    monkeypatch.setattr(live_settings, "risk_pct_per_trade", 0.75)
    monkeypatch.setattr(
        live_settings,
        "__pydantic_fields_set__",
        {"risk_pct_per_trade", "max_concurrent_positions", "max_consecutive_losses"},
    )
    with open(OLD_H, "rb") as fh:
        doc = tomllib.load(fh)
    check = live_check.check_limits(doc)
    assert check.status == "WARN"
    assert "positions 2 instead of 6" in check.detail
    assert "kill switch after losses in a row 5 instead of 15" in check.detail
    assert "base risk 0.50% instead of 1.00%" in check.detail


def test_the_strategy_file_is_found_from_any_working_directory(
    live_settings, tmp_path, monkeypatch
):
    """In the container the check runs outside the repository (seen on the server, 20 Dec)."""
    monkeypatch.chdir(tmp_path)
    doc = live_check._strategy()
    assert doc["name"] == "trend_portfolio_tp15_pause_h"
    assert live_check.check_limits(doc).status == "PASS"

    monkeypatch.setattr(
        live_settings, "strategy_config", "signal_bot/research/strategies/nope.toml"
    )
    with pytest.raises(OSError):
        live_check._strategy()


def test_the_check_names_the_running_build(live_settings, monkeypatch):
    sha = "0abac11ce40b18f35173685647af0a33bd8d2120"
    monkeypatch.setattr(live_check, "git_info", lambda: {"commit": sha, "dirty": False})
    code = by_name(live_check.check_settings())["code"]
    assert code.status == "PASS" and "0abac11ce40b" in code.detail
    monkeypatch.setattr(live_check, "git_info", lambda: {"commit": "unknown", "dirty": False})
    assert by_name(live_check.check_settings())["code"].status == "WARN"
