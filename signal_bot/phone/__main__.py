"""Run the phone app: ``python -m signal_bot.phone``.

Settings (environment):
  PHONE_BOTS              "1|Live · Old H|live|http://bot-live:8080; 2|Main|paper|http://bot:8080"
  PHONE_HOST, PHONE_PORT  where to listen (default 127.0.0.1:8090)
  PHONE_USD_INR           rupees per dollar (default 85, Delta India's fixed rate)
  PHONE_ALERTMANAGER_URL  e.g. http://alertmanager:9093 (optional: shows firing alerts)
  PHONE_CANDLES_URL       public candle source (default https://api.india.delta.exchange)
  PHONE_NOTIFIER_URL      e.g. http://notifier:8080 (optional: the app's notifications)
"""

from __future__ import annotations

import asyncio
import os
import signal

from signal_bot.observability.logging import configure_logging
from signal_bot.phone.model import parse_bots
from signal_bot.phone.server import PhoneServer


async def _main() -> None:
    bots = parse_bots(os.environ.get("PHONE_BOTS", ""))
    if not bots:
        raise SystemExit("PHONE_BOTS is empty: list the bots the app should show")
    server = PhoneServer(
        bots,
        usd_inr=float(os.environ.get("PHONE_USD_INR", "85")),
        alertmanager_url=os.environ.get("PHONE_ALERTMANAGER_URL", ""),
        candles_url=os.environ.get("PHONE_CANDLES_URL", "https://api.india.delta.exchange"),
        notifier_url=os.environ.get("PHONE_NOTIFIER_URL", ""),
        host=os.environ.get("PHONE_HOST", "127.0.0.1"),
        port=int(os.environ.get("PHONE_PORT", "8090")),
    )
    await server.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    try:
        await stop.wait()
    finally:
        await server.stop()


def main() -> None:
    configure_logging(
        os.environ.get("LOG_LEVEL", "INFO"),
        os.environ.get("LOG_FORMAT", "text"),
        static={"service": "phone"},
    )
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
