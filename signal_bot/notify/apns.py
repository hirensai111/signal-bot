"""Sends notifications to Apple's push service (APNs), token-based.

Apple wants HTTP/2 and a short-lived token signed with the developer account's push
key (a ``.p8`` file).  The key is read from a file the owner places on the server;
it is never logged, and nothing here writes it anywhere.

A device registered by a development build lives on Apple's sandbox service, one from
a distribution build on the production service.  The app can't tell which it is, so
:meth:`ApnsSender.send` tries the one that last worked for that device and falls back
to the other when Apple answers ``BadDeviceToken``.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import dataclass

import httpx
from Crypto.Hash import SHA256
from Crypto.PublicKey import ECC
from Crypto.Signature import DSS

logger = logging.getLogger(__name__)

PRODUCTION = "https://api.push.apple.com"
SANDBOX = "https://api.sandbox.push.apple.com"
TOKEN_LIFE = 50 * 60  # Apple accepts a token for an hour; refresh before that


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@dataclass(frozen=True)
class PushResult:
    ok: bool
    status: int
    reason: str = ""
    sandbox: bool = False
    #: Apple says this device will never take a push again (app removed, token replaced)
    gone: bool = False


class ApnsSender:
    def __init__(
        self,
        key_pem: str,
        key_id: str,
        team_id: str,
        topic: str,
        client: httpx.AsyncClient | None = None,
        production: str = PRODUCTION,
        sandbox: str = SANDBOX,
    ) -> None:
        self._key = ECC.import_key(key_pem)
        self.key_id = key_id
        self.team_id = team_id
        self.topic = topic
        self.hosts = {False: production.rstrip("/"), True: sandbox.rstrip("/")}
        self._client = client
        self._token: tuple[float, str] | None = None

    # ------------------------------------------------------------------
    def provider_token(self, now: float | None = None) -> str:
        """The signed token Apple checks (ES256), reused for up to 50 minutes."""
        now = time.time() if now is None else now
        if self._token and now - self._token[0] < TOKEN_LIFE:
            return self._token[1]
        header = _b64(json.dumps({"alg": "ES256", "kid": self.key_id}).encode())
        claims = _b64(json.dumps({"iss": self.team_id, "iat": int(now)}).encode())
        signing_input = f"{header}.{claims}".encode()
        signature = DSS.new(self._key, "fips-186-3").sign(SHA256.new(signing_input))
        token = f"{header}.{claims}.{_b64(signature)}"
        self._token = (now, token)
        return token

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(http2=True, timeout=10.0)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    # ------------------------------------------------------------------
    @staticmethod
    def payload(
        title: str, body: str, thread: str | None = None, route: dict | None = None
    ) -> dict:
        aps: dict = {"alert": {"title": title, "body": body}, "sound": "default"}
        if thread:
            aps["thread-id"] = thread
        out: dict = {"aps": aps}
        if route:
            out["route"] = route
        return out

    async def _post(
        self, device: str, payload: dict, sandbox: bool, collapse: str | None
    ) -> PushResult:
        headers = {
            "authorization": f"bearer {self.provider_token()}",
            "apns-topic": self.topic,
            "apns-push-type": "alert",
            "apns-priority": "10",
        }
        if collapse:
            headers["apns-collapse-id"] = collapse[:64]
        try:
            response = await self.client().post(
                f"{self.hosts[sandbox]}/3/device/{device}", json=payload, headers=headers
            )
        except httpx.HTTPError as exc:
            return PushResult(False, 0, f"could not reach Apple: {type(exc).__name__}", sandbox)
        if response.status_code == 200:
            return PushResult(True, 200, "", sandbox)
        try:
            reason = str(response.json().get("reason") or "")
        except ValueError:
            reason = ""
        gone = response.status_code == 410 or reason in ("Unregistered", "DeviceTokenNotForTopic")
        return PushResult(
            False, response.status_code, reason or f"HTTP {response.status_code}", sandbox, gone
        )

    async def send(
        self,
        device: str,
        payload: dict,
        sandbox: bool | None = None,
        collapse: str | None = None,
    ) -> PushResult:
        """Send one notification; *sandbox* is the service that last worked for this device."""
        first = bool(sandbox)
        result = await self._post(device, payload, first, collapse)
        if not result.ok and result.reason == "BadDeviceToken":
            # the token belongs to the other service (a development or a distribution build)
            other = await self._post(device, payload, not first, collapse)
            if other.ok or other.reason != "BadDeviceToken":
                result = other
        if not result.ok:
            logger.warning("Push to a device failed: %s (%s)", result.reason, result.status)
        return result
