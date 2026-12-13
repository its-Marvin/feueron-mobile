"""Playwright based access to feueron.

One shared Chromium process; every app session gets its own isolated
``BrowserContext`` (own cookies/storage), so users can never see each other's
feueron session. Credentials are only typed into feueron's login form and are
not kept anywhere.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from typing import Any, Protocol

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from ..config import Settings
from . import selectors as S
from .errors import (
    AccessDenied,
    FeueronUnavailable,
    LoginFailed,
    NotFound,
    SessionExpired,
)
from .persons import (
    PersonDetail,
    PersonSummary,
    detail_from_json,
    merge_and_filter,
    search_terms,
)
from .sections import SECTIONS, Section, SectionDef, section_from_json

log = logging.getLogger(__name__)


class FeueronSession(Protocol):
    async def check_alive(self) -> None: ...
    async def search_persons(self, query: str) -> list[PersonSummary]: ...
    async def get_person(self, person_id: str) -> PersonDetail: ...
    async def close(self) -> None: ...


class FeueronGateway(Protocol):
    async def login(self, username: str, password: str) -> FeueronSession: ...
    async def start(self) -> None: ...
    async def stop(self) -> None: ...


# JavaScript run inside feueron's login page: select the organisation by its
# exact visible name. Uses the jqx widget API when available so the widget and
# the hidden <select> stay consistent. Returns the selected index or -1.
_SELECT_ORG_JS = """
([selectSel, widgetSel, name]) => {
  const sel = document.querySelector(selectSel);
  if (!sel) return -1;
  const idx = Array.from(sel.options).findIndex(o => o.text.trim() === name);
  if (idx < 0) return -1;
  sel.selectedIndex = idx;
  if (window.jQuery) {
    try { window.jQuery(widgetSel).jqxDropDownList('selectIndex', idx); } catch (e) {}
  }
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return idx;
}
"""


async def is_logged_out(page: Page) -> bool:
    """True when feueron shows its login form or its "Timeout" page."""
    if S.LOGIN_PATH in page.url:
        return True
    if await page.locator(S.SEL_PASS).count() > 0:
        return True
    return (await page.title()).strip() in S.EXPIRED_TITLES


class PlaywrightFeueronSession:
    """A logged-in feueron session; data is read from feueron's internal JSON API."""

    def __init__(self, settings: Settings, context: BrowserContext, page: Page, organisation_id: str):
        self._settings = settings
        self._context = context
        self._page = page
        self._organisation_id = organisation_id
        self._lock = asyncio.Lock()  # guards the page (used for logout only)

    async def _api(self, path: str, params: dict[str, str] | None = None) -> Any:
        return await api_get(self._context, self._settings, path, params)

    async def check_alive(self) -> None:
        await self._api(S.API_CONTEXT_INFO)

    async def search_persons(self, query: str) -> list[PersonSummary]:
        terms = search_terms(query)
        if not terms:
            return []
        results = await asyncio.gather(*(
            self._api(S.API_PERSON_SEARCH,
                      {"organisationId": self._organisation_id, "search": term})
            for term in terms
        ))
        return merge_and_filter(query, [r for r in results if isinstance(r, list)])

    async def get_person(self, person_id: str) -> PersonDetail:
        if not person_id.isdigit():  # never put user input into an API path unchecked
            raise NotFound()
        limit = asyncio.Semaphore(S.API_PARALLEL)

        async def fetch_section(defn: SectionDef) -> Section | str | None:
            async with limit:
                try:
                    data = await self._api(
                        S.API_PERSON_SECTION.format(id=person_id, endpoint=defn.endpoint),
                        defn.params or None)
                except (AccessDenied, NotFound):
                    return None  # not permitted for this user / tab not available
                except FeueronUnavailable:
                    return defn.title
            return section_from_json(defn, data)

        async def fetch_master() -> Any:
            async with limit:
                return await self._api(S.API_PERSON_STAMMDATEN.format(id=person_id))

        master, *sections = await asyncio.gather(
            fetch_master(), *(fetch_section(d) for d in SECTIONS))
        if not isinstance(master, dict):
            raise FeueronUnavailable("unexpected answer for person")
        return dataclasses.replace(
            detail_from_json(master),
            sections=tuple(s for s in sections if isinstance(s, Section) and s.entries),
            failed_sections=tuple(s for s in sections if isinstance(s, str)),
        )

    async def close(self) -> None:
        async with self._lock:
            try:
                # End the remote session too, so app logout == feueron logout.
                await self._page.goto(
                    self._settings.feueron_base_url + S.LOGOUT_PATH,
                    wait_until="domcontentloaded",
                    timeout=5_000,
                )
            except PlaywrightError:
                log.info("feueron logout request failed; closing context anyway")
            finally:
                await self._context.close()


async def api_get(context: BrowserContext, settings: Settings, path: str,
                  params: dict[str, str] | None = None) -> Any:
    """GET a feueron /api endpoint with the context's session cookies."""
    try:
        resp = await context.request.get(
            settings.feueron_base_url + path,
            params=params,
            max_redirects=0,
            timeout=settings.browser_timeout_ms,
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
    except PlaywrightTimeout:
        raise FeueronUnavailable("feueron did not respond in time") from None
    except PlaywrightError:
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
            # feueron's HTML "Timeout" page instead of data
            raise SessionExpired()
        try:
            return await resp.json()
        except (ValueError, PlaywrightError):
            raise FeueronUnavailable("invalid JSON from feueron") from None
    finally:
        with contextlib.suppress(PlaywrightError):
            await resp.dispose()


class PlaywrightFeueronGateway:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(headless=self._settings.headless)

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    async def login(self, username: str, password: str) -> FeueronSession:
        if self._browser is None:
            raise FeueronUnavailable("browser not started")
        s = self._settings
        context = await self._browser.new_context(
            locale="de-DE",
            timezone_id="Europe/Berlin",
            service_workers="block",
        )
        context.set_default_timeout(s.browser_timeout_ms)
        try:
            page = await context.new_page()
            await page.goto(s.feueron_base_url + S.LOGIN_PATH, wait_until="networkidle")

            idx = await page.evaluate(
                _SELECT_ORG_JS, [S.SEL_ORG_SELECT, S.SEL_ORG_WIDGET, s.feueron_organisation]
            )
            if idx < 0:
                raise FeueronUnavailable(
                    "configured organisation not found on feueron login page"
                )

            await page.fill(S.SEL_USER, username)
            await page.fill(S.SEL_PASS, password)
            async with page.expect_navigation(wait_until="networkidle"):
                await page.click(S.SEL_LOGIN_BTN)

            if await is_logged_out(page):
                message = ""
                errors = page.locator(S.SEL_LOGIN_ERRORS)
                if await errors.count() > 0:
                    message = (await errors.first.inner_text()).strip()
                raise LoginFailed(message or "login rejected")

            info = await api_get(context, s, S.API_CONTEXT_INFO)
            org_id = str(((info or {}).get("organisation") or {}).get("id", ""))
            if not org_id.isdigit():
                raise FeueronUnavailable("no organisation id in context-info")
            # Leave feueron's page: its background polling would otherwise keep
            # the feueron session alive on its own.
            await page.goto("about:blank")
            return PlaywrightFeueronSession(s, context, page, organisation_id=org_id)
        except LoginFailed:
            await context.close()
            raise
        except PlaywrightTimeout:
            await context.close()
            # no exception chain: Playwright's call log of fill() contains the typed value
            raise FeueronUnavailable("feueron did not respond in time") from None
        except PlaywrightError:
            # connection refused, DNS, TLS, ... (same reason for dropping the chain)
            await context.close()
            raise FeueronUnavailable("feueron could not be reached") from None
        except BaseException:
            await context.close()
            raise
