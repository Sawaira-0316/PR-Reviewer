"""Let the dashboard, which lives at another address, call the API with its login cookie.

Only the one address in FRONTEND_ORIGIN is allowed, never "any site". This is written as a plain
ASGI layer, not Starlette's ready-made one, for two reasons: the address is read when a request
arrives (so the app can be imported without settings), and it does not buffer the live feed.
"""

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings


class DashboardCors:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if origin is None or origin != get_settings().frontend_origin.rstrip("/"):
            await self.app(scope, receive, send)
            return

        allowed = [
            (b"access-control-allow-origin", origin.encode()),
            (b"access-control-allow-credentials", b"true"),
            (b"vary", b"Origin"),
        ]
        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        *allowed,
                        (b"access-control-allow-methods", b"GET, POST, PATCH"),
                        (b"access-control-allow-headers", b"Content-Type"),
                        (b"access-control-max-age", b"600"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for name, value in allowed:
                    response_headers.append(name.decode(), value.decode())
            await send(message)

        await self.app(scope, receive, send_with_cors)
