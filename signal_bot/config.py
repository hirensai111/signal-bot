"""Application configuration loaded from environment via pydantic-settings."""

import hashlib
import json
import logging
from datetime import datetime, timezone

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Never included in provenance hashes, reports or the status API.
SECRET_FIELDS = frozenset(
    {
        "database_url",
        "binance_api_key",
        "binance_api_secret",
        "telegram_bot_token",
        "telegram_chat_id",
        "delta_api_key",
        "delta_api_secret",
        "binance_futures_api_key",
        "binance_futures_api_secret",
        "operator_token",
    }
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "postgresql+asyncpg://user:password@localhost:5432/signal_bot"

    # Binance
    binance_api_key: str = ""
    binance_api_secret: str = ""
    # Market data only (no orders are ever sent to Binance).  The testnet feed is
    # synthetic, so strategies researched on production data must not read it.
    binance_testnet: bool = False

    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    # Shown as "[label] " before every Telegram message (set when several bots share a chat).
    bot_label: str = ""
    # Answer Telegram commands (/status).  Only one bot per Telegram token may do this.
    telegram_commands: bool = True

    # Risk defaults
    account_size_usdt: float = 10000.0
    risk_pct_per_trade: float = 1.0
    max_leverage: int = 20

    # Logging
    log_level: str = "INFO"
    log_format: str = "json"  # "json" | "text"

    # Watched symbols
    symbols: list[str] = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "LINKUSDT", "AVAXUSDT", "ADAUSDT"]

    # Delta Exchange India
    delta_mode: str = "testnet"  # "testnet" or "production"
    delta_api_key: str = ""
    delta_api_secret: str = ""
    delta_ws_origin: str = ""  # overridden by model_validator below
    delta_ws_url: str = ""  # override the documented private socket for DELTA_MODE
    delta_ws_auth_path: str = "/live"  # key-auth signs "GET" + timestamp + this path
    # Sign of bracket_trail_amount: "positive" or "negative_for_long" (confirm on testnet).
    delta_trail_amount_sign: str = "positive"

    # Order venue for EXEC_MODE=live: "delta" (Delta Exchange India) or "binance"
    # (Binance USD-M futures; signals still come from production Binance market data).
    exec_venue: str = "delta"
    # Binance USD-M futures orders: "demo" (demo-fapi.binance.com, practice funds) or
    # "production" (real money; also needs LIVE_TRADING_ACKNOWLEDGED=true).
    binance_trade_mode: str = "demo"
    # Trading keys, separate from the (unused, optional) market-data BINANCE_API_KEY.
    binance_futures_api_key: str = ""
    binance_futures_api_secret: str = ""
    # Private user-data socket path before the listenKey; empty = the documented default.
    binance_user_ws_path: str = ""

    # Execution: "paper" (realistic simulated fills on live Delta books) or "live".
    # "dry_run" is accepted as a deprecated alias for "paper".
    exec_mode: str = "paper"
    # Required in addition to exec_mode=live when delta_mode=production.
    live_trading_acknowledged: bool = False
    # Deployment lock: a paper-only deployment refuses to start with EXEC_MODE=live.
    paper_only: bool = False
    # Scheduled start: no new entries before this moment (ISO 8601 with a UTC offset, for
    # example 2026-12-31T18:30:00+00:00).  The bot runs, connects and reconciles as usual
    # and opens entries on its own once the time has passed.  Empty = no waiting.
    entries_not_before: str = ""
    order_type: str = "limit_ioc"
    # How far past the best price an IOC entry may fill (basis points).  0 = one tick.
    entry_limit_slippage_bps: float = 10.0
    no_fill_timeout_seconds: float = 60.0
    max_candle_lag_seconds: float = 90.0
    max_book_age_seconds: float = 10.0

    # Paper broker
    paper_initial_equity: float | None = None  # defaults to account_size_usdt
    paper_taker_fee: float = 0.0005
    paper_maker_fee: float = 0.0002
    paper_latency_ms: float = 150.0
    paper_funding_rate: float = 0.0001
    paper_state_path: str = "data/paper_state.json"

    # Risk governor limits
    daily_loss_limit_r: float = -3.0
    max_trades_per_day: int = 10
    max_concurrent_positions: int = 3
    max_consecutive_losses: int = 5
    min_balance_usdt: float = 50.0

    # Reconciliation
    reconcile_interval_seconds: float = 300.0
    unknown_order_grace_seconds: float = 300.0
    block_on_orphan_positions: bool = True

    # Ops server (metrics, health, control room)
    ops_host: str = "127.0.0.1"
    ops_port: int = 8080
    operator_token: str = ""  # empty => control endpoints disabled

    # Strategy release.  The config's ``strategy`` field selects the live signal source:
    # "trend_breakout" (4h trend portfolio) or "liquidity_sweep" (the 2.0 strategy).
    strategy_config: str = "signal_bot/research/strategies/trend_portfolio.toml"

    # Trailing stops: "stepped" moves the exchange-resident stop at each completed bar,
    # exactly as researched; "native" uses Delta's bracket_trail_amount (continuous,
    # not the researched exit; enable only after the testnet trail check).
    trail_mode: str = "stepped"
    # Trend pipeline: how long after a 4h close to wait for every symbol's candle before
    # deciding the batch with whatever has arrived.
    trend_batch_timeout_seconds: float = 120.0
    # Completed 4h bars required before a symbol may trade (EMA200 warm-up).
    trend_min_history_bars: int = 1000

    @model_validator(mode="after")
    def set_default_ws_origin(self):
        if not self.delta_ws_origin:
            self.delta_ws_origin = (
                "https://demo.delta.exchange"
                if self.delta_mode == "testnet"
                else "https://india.delta.exchange"
            )
        if self.exec_mode == "dry_run":
            self.exec_mode = "paper"
        return self

    def public_dict(self) -> dict:
        """Settings with secrets removed (safe for reports, logs and the status API)."""
        return {k: v for k, v in self.model_dump().items() if k not in SECRET_FIELDS}

    def fingerprint(self) -> str:
        """Stable hash of the non-secret configuration, recorded with every run."""
        blob = json.dumps(self.public_dict(), sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]

    def entries_not_before_at(self) -> datetime | None:
        """The scheduled start as an aware UTC datetime, or None when not set.

        Raises ValueError for a value that is not ISO 8601 or carries no UTC offset: a
        start time read in the wrong time zone would open trading hours early or late.
        """
        raw = self.entries_not_before.strip()
        if not raw:
            return None
        at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if at.tzinfo is None:
            raise ValueError("no UTC offset")
        return at.astimezone(timezone.utc)

    def validate_for_startup(self) -> list[str]:
        """Return fatal configuration problems (empty list = OK to start)."""
        problems = []
        try:
            self.entries_not_before_at()
        except ValueError as exc:
            problems.append(
                "ENTRIES_NOT_BEFORE must be ISO 8601 with a UTC offset, for example "
                f"2026-12-31T18:30:00+00:00 (got {self.entries_not_before!r}: {exc})"
            )
        if self.exec_mode not in ("paper", "live"):
            problems.append(f"EXEC_MODE must be paper or live, got {self.exec_mode!r}")
        if self.paper_only and self.exec_mode != "paper":
            problems.append(
                f"PAPER_ONLY=true: this deployment only runs EXEC_MODE=paper (got {self.exec_mode!r})"
            )
        if self.exec_venue not in ("delta", "binance"):
            problems.append(f"EXEC_VENUE must be delta or binance, got {self.exec_venue!r}")
        if self.binance_trade_mode not in ("demo", "production"):
            problems.append(
                f"BINANCE_TRADE_MODE must be demo or production, got {self.binance_trade_mode!r}"
            )
        refuse_production = (
            "Refusing production trading: set LIVE_TRADING_ACKNOWLEDGED=true after "
            "completing the go-live checklist in docs/runbook.md"
        )
        if self.exec_mode == "live" and self.exec_venue == "binance":
            if not (self.binance_futures_api_key and self.binance_futures_api_secret):
                problems.append(
                    "EXEC_MODE=live with EXEC_VENUE=binance requires BINANCE_FUTURES_API_KEY "
                    "and BINANCE_FUTURES_API_SECRET"
                )
            if self.binance_trade_mode == "production" and not self.live_trading_acknowledged:
                problems.append(refuse_production)
        elif self.exec_mode == "live":
            if not (self.delta_api_key and self.delta_api_secret):
                problems.append("EXEC_MODE=live requires DELTA_API_KEY and DELTA_API_SECRET")
            if self.delta_mode == "production" and not self.live_trading_acknowledged:
                problems.append(refuse_production)
        if self.trail_mode not in ("stepped", "native"):
            problems.append(f"TRAIL_MODE must be stepped or native, got {self.trail_mode!r}")
        if self.delta_trail_amount_sign not in ("positive", "negative_for_long"):
            problems.append(
                "DELTA_TRAIL_AMOUNT_SIGN must be positive or negative_for_long, "
                f"got {self.delta_trail_amount_sign!r}"
            )
        if self.ops_host not in ("127.0.0.1", "localhost", "::1") and not self.operator_token:
            problems.append(
                "OPS_HOST is non-local; set OPERATOR_TOKEN to protect control endpoints"
            )
        return problems


settings = Settings()
