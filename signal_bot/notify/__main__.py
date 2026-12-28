"""Starts the notifier (``signal-bot-notify``).

Settings come from the environment:

``NOTIFY_OVERVIEW_URL``  the phone service's overview (default http://phone:8080/api/overview)
``NOTIFY_STATE``         where to keep what was seen, the phones and the inbox
``NOTIFY_HOST`` / ``NOTIFY_PORT`` / ``NOTIFY_POLL_SECONDS``
``APNS_KEY_DIR``         a folder holding Apple's push key, ``AuthKey_<KEY ID>.p8``
``APNS_KEY_ID``          the key's id (read from the file name when not set)
``APNS_TEAM_ID``         the Apple developer team id
``APNS_TOPIC``           the app's bundle id (default com.signalbot.phone)

Without a key and a team id the notifier still runs: it records what happened for the
app's inbox and says in ``/status`` that push is not set up.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from signal_bot.notify.apns import ApnsSender
from signal_bot.notify.service import NotifyService
from signal_bot.observability.logging import configure_logging

logger = logging.getLogger(__name__)


def build_sender(key_dir: str, key_id: str, team_id: str, topic: str) -> ApnsSender | None:
    """The Apple sender, or None (with the reason logged) when push is not set up."""
    folder = Path(key_dir)
    keys = sorted(folder.glob("*.p8")) if folder.is_dir() else []
    if not keys:
        logger.warning("Push is not set up: no .p8 key file in %s", key_dir)
        return None
    key_file = keys[0]
    if not key_id:
        match = re.fullmatch(r"AuthKey_([A-Z0-9]+)", key_file.stem)
        key_id = match.group(1) if match else ""
    if not key_id or not team_id:
        logger.warning("Push is not set up: APNS_TEAM_ID or the key id is missing")
        return None
    try:
        return ApnsSender(key_file.read_text(encoding="utf-8"), key_id, team_id, topic)
    except (OSError, ValueError) as exc:
        logger.error("Push is not set up: the key file could not be read (%s)", type(exc).__name__)
        return None


def main() -> None:
    configure_logging()
    sender = build_sender(
        os.environ.get("APNS_KEY_DIR", "/run/apns"),
        os.environ.get("APNS_KEY_ID", "").strip(),
        os.environ.get("APNS_TEAM_ID", "").strip(),
        os.environ.get("APNS_TOPIC", "com.signalbot.phone").strip(),
    )
    service = NotifyService(
        os.environ.get("NOTIFY_OVERVIEW_URL", "http://phone:8080/api/overview"),
        os.environ.get("NOTIFY_STATE", "/home/bot/data/notify.json"),
        sender,
        poll_seconds=float(os.environ.get("NOTIFY_POLL_SECONDS", "20")),
        host=os.environ.get("NOTIFY_HOST", "127.0.0.1"),
        port=int(os.environ.get("NOTIFY_PORT", "8095")),
    )
    try:
        asyncio.run(service.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
