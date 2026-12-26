"""feueron's internal JSON API (``/api/...``), called with a browser context's session cookies."""
from __future__ import annotations

import asyncio
import contextlib
import re
from typing import Any

from playwright.async_api import BrowserContext
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from ..config import Settings
from . import selectors as S
from .errors import AccessDenied, FeueronUnavailable, NotFound, SessionExpired

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def looks_expired(html: str) -> bool:
    """True for feueron's "Timeout" page or its login form (an answer without a session)."""
    m = _TITLE.search(html[:20_000])
    if m and m.group(1).strip() in S.EXPIRED_TITLES:
        return True
    return 'name="zmsLoginName"' in html or "name='zmsLoginName'" in html


async def browser_gone(context: BrowserContext) -> bool:
    """True when the browser behind a session has died, and feueron's session with it.

    Playwright's own helper process may have died instead: is_connected() stays true then, but
    nothing answers any more. So the context is asked for something harmless."""
    if context.browser is not None and not context.browser.is_connected():
        return True
    try:
        await asyncio.wait_for(context.cookies("http://localhost"), timeout=5)
    except PlaywrightError:
        return True
    except TimeoutError:  # slow, not gone
        return False
    return False


async def api_get(context: BrowserContext, settings: Settings, path: str,
                  params: dict[str, str] | None = None) -> Any:
    """GET a feueron /api endpoint with the context's session cookies."""
    query: dict[str, str | float | bool] | None = dict(params) if params else None
    try:
        resp = await context.request.get(
            settings.feueron_base_url + path,
            params=query,
            max_redirects=0,
            timeout=settings.browser_timeout_ms,
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
    except PlaywrightTimeout:
        raise FeueronUnavailable("feueron did not respond in time") from None
    except PlaywrightError:
        if await browser_gone(context):
            raise SessionExpired() from None
        raise FeueronUnavailable("request to feueron failed") from None
    # Playwright keeps response bodies (personal data) until they are disposed.
    try:
        if resp.status == 401 or 300 <= resp.status < 400:
            raise SessionExpired()
        if resp.status == 403:
            raise AccessDenied()
        if resp.status == 404:
            raise NotFound()
        if not resp.ok:
            raise FeueronUnavailable(f"feueron answered {resp.status}")
        if "json" not in resp.headers.get("content-type", ""):
            # feueron's HTML "Timeout" or login page instead of data: the session is gone.
            # Anything else (a maintenance or proxy error page) leaves the session alone.
            if looks_expired(await resp.text()):
                raise SessionExpired()
            raise FeueronUnavailable("feueron answered without data")
        try:
            return await resp.json()
        except (ValueError, PlaywrightError):
            raise FeueronUnavailable("invalid JSON from feueron") from None
    finally:
        with contextlib.suppress(PlaywrightError):
            await resp.dispose()
