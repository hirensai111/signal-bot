"""The phone app: one page for every bot, served next to them.

It reads each bot's ``/api/status`` over the private network, shapes it for the
phone (:mod:`signal_bot.phone.model`) and serves the app's files.  Stop and
restart are passed through to the chosen bot with the operator token the phone
sends; this service keeps no token of its own, so it cannot stop anything alone.

Endpoints
---------
``GET  /``                          the app (installable: add it to the home screen)
``GET  /api/overview``              every bot, shaped for the app (US dollars)
``GET  /api/candles``               candles for one coin (Delta India, public data);
                                   ``start``/``end`` (unix seconds) ask for a past window
``POST /api/bots/{n}/halt|resume``  passed to bot *n* (Bearer OPERATOR_TOKEN)
``*    /api/notify/...``             passed to the notifier (register a phone, its
                                   settings, the inbox); the notifier holds Apple's
                                   push key, this service still holds no secret
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

from signal_bot.phone.model import BotConfig, alert_rows, bot_view, next_decision

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = {
    "app.js": "text/javascript",
    "app.css": "text/css",
    "sw.js": "text/javascript",
    "manifest.webmanifest": "application/manifest+json",
    "icon.svg": "image/svg+xml",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "icon-maskable-512.png": "image/png",
    "apple-touch-icon.png": "image/png",
}
SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}$")
RESOLUTIONS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
MAX_CANDLES = 500  # per request; a longer window is refused
CANDLE_CACHE_SIZE = 200
# what the app may ask of the notifier, and how
NOTIFY_PATHS = {
    "GET": {"status", "prefs", "inbox"},
    "POST": {"register", "unregister", "test"},
    "PUT": {"prefs"},
}
CACHE_SECONDS = 4.0


def _json(data, status: int = 200) -> web.Response:
    return web.Response(
        text=json.dumps(data, default=str),
        status=status,
        content_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


class PhoneServer:
    def __init__(
        self,
        bots: list[BotConfig],
        usd_inr: float = 85.0,
        alertmanager_url: str = "",
        candles_url: str = "https://api.india.delta.exchange",
        notifier_url: str = "",
        host: str = "127.0.0.1",
        port: int = 8090,
        timeout: float = 5.0,
    ) -> None:
        self.bots = {b.number: b for b in bots}
        self.usd_inr = usd_inr
        self.alertmanager_url = alertmanager_url.rstrip("/")
        self.candles_url = candles_url.rstrip("/")
        self.notifier_url = notifier_url.rstrip("/")
        self.host = host
        self.port = port
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None
        self._overview: tuple[float, dict] | None = None
        self._overview_lock = asyncio.Lock()
        self._candles: dict[tuple, tuple[float, list]] = {}
        self._runner: web.AppRunner | None = None
        self.app = self.build_app()

    # ------------------------------------------------------------------
    def build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._security_headers], client_max_size=16 * 1024)
        app.add_routes(
            [
                web.get("/", self.index),
                web.get("/healthz", self.healthz),
                web.get("/api/overview", self.overview),
                web.get("/api/candles", self.candles),
                web.post("/api/bots/{n}/{action}", self.control),
                web.route("*", "/api/notify/{what}", self.notify),
                web.get("/{name}", self.static),
            ]
        )
        app.on_cleanup.append(self._close_session)
        return app

    @web.middleware
    async def _security_headers(self, request: web.Request, handler):
        response = await handler(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if response.content_type == "text/html":
            response.headers.setdefault(
                "Content-Security-Policy",
                # scripts only from this server; style attributes are allowed (the app
                # sizes text inline), as in the control room
                "default-src 'self'; script-src 'self'; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src https://fonts.gstatic.com; "
                "img-src 'self' data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
                "frame-ancestors 'none'",
            )
        return response

    async def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self.timeout)
        return self._session

    async def _close_session(self, _app=None) -> None:
        if self._session is not None:
            await self._session.close()

    async def start(self) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()
        logger.info("Phone app on http://%s:%d (%d bots)", self.host, self.port, len(self.bots))

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # ------------------------------------------------------------------ pages
    async def index(self, request: web.Request) -> web.Response:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return web.Response(
            text=html, content_type="text/html", headers={"Cache-Control": "no-cache"}
        )

    async def static(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        ctype = STATIC_FILES.get(name)
        if ctype is None:
            raise web.HTTPNotFound()
        headers = {"Cache-Control": "no-cache"}
        if name == "sw.js":
            headers["Service-Worker-Allowed"] = "/"
        return web.Response(
            body=(STATIC_DIR / name).read_bytes(), content_type=ctype, headers=headers
        )

    async def healthz(self, request: web.Request) -> web.Response:
        return _json({"status": "alive"})

    # ------------------------------------------------------------------ data
    async def _fetch_status(self, cfg: BotConfig) -> tuple[dict | None, str | None]:
        try:
            s = await self.session()
            async with s.get(f"{cfg.url}/api/status") as resp:
                if resp.status != 200:
                    return None, f"HTTP {resp.status}"
                return await resp.json(content_type=None), None
        except (TimeoutError, aiohttp.ClientError, ValueError) as exc:
            return None, type(exc).__name__

    async def _fetch_alerts(self) -> list[dict] | None:
        if not self.alertmanager_url:
            return None
        try:
            s = await self.session()
            url = f"{self.alertmanager_url}/api/v2/alerts"
            async with s.get(url, params={"active": "true"}) as r:
                if r.status != 200:
                    return None
                return alert_rows(await r.json(content_type=None), list(self.bots.values()))
        except (TimeoutError, aiohttp.ClientError, ValueError):
            return None

    async def build_overview(self) -> dict:
        configs = list(self.bots.values())
        results = await asyncio.gather(
            *(self._fetch_status(c) for c in configs), self._fetch_alerts()
        )
        now = datetime.now(timezone.utc)
        bots = [
            bot_view(c, snap, now, err)
            for c, (snap, err) in zip(configs, results[:-1], strict=True)
        ]
        return {
            "generated_at": now.isoformat(),
            "usd_inr": self.usd_inr,
            "next_decision": next_decision(now).isoformat(),
            "bots": bots,
            "alerts": results[-1],
        }

    async def overview(self, request: web.Request) -> web.Response:
        async with self._overview_lock:
            cached = self._overview
            if cached is None or time.monotonic() - cached[0] > CACHE_SECONDS:
                cached = (time.monotonic(), await self.build_overview())
                self._overview = cached
        return _json(cached[1])

    async def candles(self, request: web.Request) -> web.Response:
        symbol = request.query.get("symbol", "").upper()
        if symbol.endswith("USDT"):
            symbol = symbol[:-1]  # Binance BTCUSDT -> Delta BTCUSD (same coin)
        resolution = request.query.get("resolution", "4h").lower()
        if not SYMBOL_RE.match(symbol) or resolution not in RESOLUTIONS:
            return _json({"error": "symbol or resolution not allowed"}, 400)
        step = RESOLUTIONS[resolution]
        now = int(time.time())
        if "start" in request.query or "end" in request.query:
            # a past window, for a closed trade (unix seconds)
            try:
                start, end = int(request.query["start"]), int(request.query["end"])
            except (KeyError, ValueError):
                return _json({"error": "start and end must be whole seconds"}, 400)
            end = min(end, now)
            if start <= 0 or end <= start or (end - start) // step > MAX_CANDLES:
                return _json({"error": "window not allowed"}, 400)
            start -= start % step  # whole candles, so repeat requests share a cache entry
            key = (symbol, resolution, start, end - end % step)
            keep = 3600 if end < now - step else 60  # a finished window no longer changes
        else:
            end, start = now, now - step * 60
            key = (symbol, resolution)
            keep = 60
        hit = self._candles.get(key)
        if hit and time.monotonic() - hit[0] < keep:
            return _json({"symbol": symbol, "resolution": resolution, "candles": hit[1]})
        try:
            s = await self.session()
            async with s.get(
                f"{self.candles_url}/v2/history/candles",
                params={"symbol": symbol, "resolution": resolution, "start": start, "end": end},
            ) as r:
                body = await r.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError, ValueError) as exc:
            return _json({"error": f"candles unavailable: {type(exc).__name__}"}, 502)
        rows = body.get("result") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return _json({"error": "candles unavailable"}, 502)
        candles = sorted(
            (
                [
                    int(c["time"]),
                    float(c["open"]),
                    float(c["high"]),
                    float(c["low"]),
                    float(c["close"]),
                ]
                for c in rows
                if isinstance(c, dict)
                and all(k in c for k in ("time", "open", "high", "low", "close"))
            ),
            key=lambda c: c[0],
        )
        while len(self._candles) >= CANDLE_CACHE_SIZE:
            self._candles.pop(next(iter(self._candles)))  # oldest first
        self._candles[key] = (time.monotonic(), candles)
        return _json({"symbol": symbol, "resolution": resolution, "candles": candles})

    # ------------------------------------------------------------------ notifications
    async def notify(self, request: web.Request) -> web.Response:
        """Pass the app's request to the notifier and its answer back, unchanged."""
        what = request.match_info["what"]
        if what not in NOTIFY_PATHS.get(request.method, ()):
            return _json({"error": "unknown notification request"}, 404)
        if not self.notifier_url:
            return _json({"error": "notifications are not set up on this server"}, 503)
        body = await request.read() if request.can_read_body else None
        try:
            s = await self.session()
            async with s.request(
                request.method,
                f"{self.notifier_url}/{what}",
                params=request.query,
                data=body,
                headers={"Content-Type": "application/json"},
            ) as r:
                text = await r.text()
                return web.Response(
                    text=text,
                    status=r.status,
                    content_type="application/json",
                    headers={"Cache-Control": "no-store"},
                )
        except (TimeoutError, aiohttp.ClientError):
            return _json({"error": "the notifier is not answering"}, 502)

    # ------------------------------------------------------------------ control
    async def control(self, request: web.Request) -> web.Response:
        action = request.match_info["action"]
        if action not in ("halt", "resume"):
            raise web.HTTPNotFound()
        try:
            cfg = self.bots[int(request.match_info["n"])]
        except (KeyError, ValueError):
            return _json({"error": "no such bot"}, 404)
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            return _json({"error": "operator token required"}, 401)
        try:
            body = await request.json()
        except ValueError:
            return _json({"error": "JSON body required"}, 400)
        if not isinstance(body, dict):
            return _json({"error": "JSON object required"}, 400)
        forward = {"reason": str(body.get("reason") or "")[:500], "operator": "phone"}
        if action == "resume":
            forward["confirm"] = body.get("confirm")
        try:
            s = await self.session()
            async with s.post(
                f"{cfg.url}/api/risk/{action}", json=forward, headers={"Authorization": auth}
            ) as r:
                text = await r.text()
                status = r.status
        except (TimeoutError, aiohttp.ClientError) as exc:
            return _json({"error": f"bot {cfg.number} did not answer: {type(exc).__name__}"}, 502)
        self._overview = None  # show the new state on the next refresh
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = {"error": text[:200]}
        logger.info("phone %s for bot %d -> HTTP %d", action, cfg.number, status)
        return _json(data, status)
