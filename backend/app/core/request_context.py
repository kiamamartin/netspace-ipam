"""Per-request correlation IDs (M12-AC-010).

Every HTTP request gets a correlation ID: a well-formed inbound
``X-Request-ID`` is reused, anything else is replaced with a fresh one. The ID
is echoed on the response and recorded on audit events written while the
request is handled, so a change can be traced across services and logs.
"""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar

HEADER = b"x-request-id"
_VALID = re.compile(r"[A-Za-z0-9._:-]{1,64}")

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def current_correlation_id() -> str | None:
    return _correlation_id.get()


class RequestIdMiddleware:
    def __init__(self, app: object) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        inbound = next((v for k, v in scope.get("headers", []) if k == HEADER), b"").decode("latin-1")
        value = inbound if _VALID.fullmatch(inbound) else uuid.uuid4().hex
        token = _correlation_id.set(value)

        async def send_with_id(message):  # type: ignore[no-untyped-def]
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (HEADER, value.encode("latin-1"))]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            _correlation_id.reset(token)
