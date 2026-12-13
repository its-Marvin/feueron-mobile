"""Security helpers: response headers, login throttling, CSRF for anonymous forms."""
from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque
from typing import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class SecurityHeadersMiddleware:
    """Adds security headers to every response; HSTS only when served via HTTPS."""

    def __init__(self, app: ASGIApp, hsts: bool):
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                for k, v in SECURITY_HEADERS.items():
                    headers.append((k.lower().encode(), v.encode()))
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=31536000"))
                if not path.startswith("/static/"):
                    # Pages may contain personal data: never cache them.
                    headers.append((b"cache-control", b"no-store"))
            await send(message)

        await self.app(scope, receive, send_wrapper)


class LoginThrottle:
    """Sliding window counter of failed logins per key (client IP)."""

    def __init__(self, max_attempts: int, window_seconds: int,
                 clock: Callable[[], float] = time.monotonic):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._clock = clock
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str) -> deque[float]:
        q = self._failures[key]
        cutoff = self._clock() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            del self._failures[key]
        return q

    def blocked(self, key: str) -> bool:
        return len(self._prune(key)) >= self.max_attempts

    def fail(self, key: str) -> None:
        self._failures[key].append(self._clock())

    def reserve(self, key: str) -> bool:
        """Count an attempt *before* it is made; False when the key is blocked.

        Without this, concurrent requests could all pass ``blocked()`` while their
        logins are still running and guess more passwords than allowed. Call
        ``reset()`` after a success and ``release()`` when the attempt didn't count."""
        if self.blocked(key):
            return False
        self.fail(key)
        return True

    def release(self, key: str) -> None:
        """Take back one reserved attempt (e.g. feueron was unreachable)."""
        q = self._failures.get(key)
        if q:
            q.pop()
            if not q:
                del self._failures[key]

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


LOGIN_CSRF_COOKIE = "fm_login_csrf"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def tokens_match(a: str | None, b: str | None) -> bool:
    # compared as bytes: compare_digest raises TypeError for non-ASCII str
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())
