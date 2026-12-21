"""The notifier: watches the bots through the phone service and tells the phone.

One loop: read the phone service's overview, work out what changed
(:mod:`signal_bot.notify.events`), and for every registered iPhone send what its
settings ask for through Apple (:mod:`signal_bot.notify.apns`).  Ordinary trade news
that falls in a phone's quiet hours is held and sent as one notification when they
end.  Everything sent is also kept in an inbox the app can read.

The app reaches the small HTTP interface below through the phone service
(``/api/notify/...``), so the notifier itself is not published anywhere.

``GET  /healthz``     liveness
``GET  /status``      is push set up, how many phones, last look, last error
``POST /register``    {token, prefs?}: add or refresh an iPhone
``POST /unregister``  {token}
``GET  /prefs``       ?token=...: that phone's settings
``PUT  /prefs``       {token, prefs}
``GET  /inbox``       what was sent, newest first (``?limit=``, default 100)
``POST /test``        {token}: send a test notification now
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

from signal_bot.notify.apns import ApnsSender, PushResult
from signal_bot.notify.events import (
    DEFAULT_PREFS,
    Event,
    clean_prefs,
    detect,
    digest,
    held,
    in_quiet_hours,
    summary,
    summary_due,
    wanted,
)

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"^[0-9a-fA-F]{32,200}$")
INBOX_SIZE = 300
MAX_DEVICES = 10
MAX_HELD = 100

Fetch = Callable[[], Awaitable[dict | None]]


def _json(data, status: int = 200) -> web.Response:
    return web.Response(
        text=json.dumps(data, default=str),
        status=status,
        content_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


class NotifyService:
    def __init__(
        self,
        overview_url: str,
        state_path: str | Path,
        sender: ApnsSender | None = None,
        poll_seconds: float = 20.0,
        host: str = "127.0.0.1",
        port: int = 8095,
        fetch: Fetch | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.overview_url = overview_url
        self.state_path = Path(state_path)
        self.sender = sender
        self.poll_seconds = poll_seconds
        self.host, self.port = host, port
        self._fetch = fetch or self._fetch_overview
        self.clock = clock
        self.state = self._load()
        self.last_look: str | None = None
        self.last_error: str | None = None
        self._session: aiohttp.ClientSession | None = None
        self._runner: web.AppRunner | None = None
        self.app = self.build_app()

    # ------------------------------------------------------------------ state
    def _load(self) -> dict:
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state.setdefault("seen", None)
        state.setdefault("devices", {})
        state.setdefault("inbox", [])
        return state

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            logger.exception("Could not save the notifier's state")

    @property
    def devices(self) -> dict[str, dict]:
        return self.state["devices"]

    # ------------------------------------------------------------------ http
    def build_app(self) -> web.Application:
        app = web.Application(client_max_size=16 * 1024)
        app.add_routes(
            [
                web.get("/healthz", self.healthz),
                web.get("/status", self.status),
                web.post("/register", self.register),
                web.post("/unregister", self.unregister),
                web.get("/prefs", self.get_prefs),
                web.put("/prefs", self.put_prefs),
                web.get("/inbox", self.inbox),
                web.post("/test", self.test),
            ]
        )
        app.on_cleanup.append(self._close)
        return app

    async def _close(self, _app=None) -> None:
        if self._session is not None:
            await self._session.close()
        if self.sender is not None:
            await self.sender.close()

    async def healthz(self, _request: web.Request) -> web.Response:
        return _json({"status": "alive"})

    def _status(self) -> dict:
        return {
            "configured": self.sender is not None,
            "devices": len(self.devices),
            "last_look": self.last_look,
            "last_error": self.last_error,
        }

    async def status(self, _request: web.Request) -> web.Response:
        return _json(self._status())

    @staticmethod
    async def _body(request: web.Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @staticmethod
    def _token(value) -> str | None:
        text = str(value or "").strip().lower()
        return text if TOKEN_RE.match(text) else None

    async def register(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        token = self._token(body.get("token"))
        if token is None:
            return _json({"error": "that is not a device token"}, 400)
        device = self.devices.get(token)
        if device is None:
            if len(self.devices) >= MAX_DEVICES:
                return _json({"error": "too many phones are registered"}, 409)
            device = {
                "prefs": dict(DEFAULT_PREFS),
                "sandbox": None,
                "held": [],
                "summary_sent": None,
            }
            device["added"] = self.clock().isoformat()
            self.devices[token] = device
            logger.info("Registered a phone for notifications (%d in all)", len(self.devices))
        if isinstance(body.get("prefs"), dict):
            device["prefs"] = clean_prefs(body["prefs"])
        self._save()
        return _json({"prefs": device["prefs"], **self._status()})

    async def unregister(self, request: web.Request) -> web.Response:
        token = self._token((await self._body(request)).get("token"))
        if token and self.devices.pop(token, None) is not None:
            self._save()
        return _json({"ok": True})

    async def get_prefs(self, request: web.Request) -> web.Response:
        device = self.devices.get(self._token(request.query.get("token")) or "")
        if device is None:
            return _json({"error": "this phone is not registered"}, 404)
        return _json({"prefs": device["prefs"], **self._status()})

    async def put_prefs(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        device = self.devices.get(self._token(body.get("token")) or "")
        if device is None:
            return _json({"error": "this phone is not registered"}, 404)
        device["prefs"] = clean_prefs(body.get("prefs"))
        self._save()
        return _json({"prefs": device["prefs"], **self._status()})

    async def inbox(self, request: web.Request) -> web.Response:
        try:
            limit = min(max(int(request.query.get("limit", "100")), 1), INBOX_SIZE)
        except ValueError:
            limit = 100
        return _json({"events": self.state["inbox"][:limit], **self._status()})

    async def test(self, request: web.Request) -> web.Response:
        token = self._token((await self._body(request)).get("token"))
        if token is None or token not in self.devices:
            return _json({"error": "this phone is not registered"}, 404)
        if self.sender is None:
            return _json({"ok": False, "reason": "push is not set up on the server yet"})
        now = self.clock()
        event = Event(
            f"test:{now.isoformat()}",
            "test",
            None,
            None,
            "Notifications are working",
            "This is a test from your Signal Bot server.",
            now.isoformat(),
            False,
            {"kind": "inbox"},
        )
        result = await self._push(token, event)
        self._save()
        return _json({"ok": bool(result and result.ok), "reason": result.reason if result else ""})

    # ------------------------------------------------------------------ sending
    async def _push(self, token: str, event: Event | dict) -> PushResult | None:
        """Send one event to one phone; forget the phone if Apple says it is gone."""
        device = self.devices.get(token)
        if self.sender is None or device is None:
            return None
        e = event.to_dict() if isinstance(event, Event) else event
        thread = (
            f"bot-{e['bot']}" if e.get("bot") is not None else str(e.get("kind") or "signal-bot")
        )
        payload = self.sender.payload(e["title"], e["body"], thread=thread, route=e.get("route"))
        result = await self.sender.send(
            token, payload, sandbox=device.get("sandbox"), collapse=e["id"]
        )
        if result.ok:
            device["sandbox"] = result.sandbox
            device["last_ok"] = self.clock().isoformat()
            device.pop("last_error", None)
        elif result.gone:
            self.devices.pop(token, None)
            logger.info("A phone no longer takes notifications; removed it")
        else:
            device["last_error"] = result.reason
            self.last_error = f"Apple refused a notification: {result.reason}"
        return result

    def _record(self, event: Event) -> None:
        box = self.state["inbox"]
        if any(e["id"] == event.id for e in box[:50]):
            return
        box.insert(0, event.to_dict())
        del box[INBOX_SIZE:]

    # ------------------------------------------------------------------ the loop
    async def _fetch_overview(self) -> dict | None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        try:
            async with self._session.get(self.overview_url) as response:
                if response.status != 200:
                    self.last_error = f"the phone service answered {response.status}"
                    return None
                body = await response.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError, ValueError) as exc:
            self.last_error = f"could not read the bots: {type(exc).__name__}"
            return None
        return body if isinstance(body, dict) else None

    async def tick(self) -> list[Event]:
        """One look at the bots. Returns the events it found (for tests and logs)."""
        overview = await self._fetch()
        now = self.clock()
        if overview is None:
            return []
        self.last_look = now.isoformat()
        if self.last_error and self.last_error.startswith(("could not read", "the phone service")):
            self.last_error = None
        events, self.state["seen"] = detect(self.state["seen"], overview, now)
        for event in events:
            await self._deliver(event, now)
        await self._flush_held(now)
        await self._daily_summary(overview, now)
        self._save()
        return events

    async def _deliver(self, event: Event, now: datetime) -> None:
        phones = list(self.devices.items())
        takers = [(t, d) for t, d in phones if wanted(event, d["prefs"])]
        # with no phone registered yet the inbox follows the default settings
        if takers or (not phones and wanted(event, DEFAULT_PREFS)):
            self._record(event)
        for token, device in takers:
            if held(event, device["prefs"], now):
                device.setdefault("held", []).append(event.to_dict())
                del device["held"][:-MAX_HELD]
            else:
                await self._push(token, event)

    async def _flush_held(self, now: datetime) -> None:
        """Quiet hours over: one notification for everything that was kept back."""
        for token, device in list(self.devices.items()):
            kept = device.get("held") or []
            if kept and not in_quiet_hours(device["prefs"], now):
                device["held"] = []
                await self._push(token, kept[0] if len(kept) == 1 else digest(kept, now))

    async def _daily_summary(self, overview: dict, now: datetime) -> None:
        for token, device in list(self.devices.items()):
            day = summary_due(device["prefs"], device.get("summary_sent"), now)
            if day is None:
                continue
            event = summary(overview, now)
            if event is None:
                continue  # the real-money bot can't be read right now: try again next look
            device["summary_sent"] = day
            self._record(event)
            await self._push(token, event)

    async def run(self) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()
        logger.info(
            "Notifier on http://%s:%d (push %s, %d phones)",
            self.host,
            self.port,
            "set up" if self.sender else "NOT set up: inbox only",
            len(self.devices),
        )
        try:
            while True:
                try:
                    await self.tick()
                except Exception:
                    logger.exception("A look at the bots failed")
                await asyncio.sleep(self.poll_seconds)
        finally:
            await self._runner.cleanup()
