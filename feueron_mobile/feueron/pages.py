"""Driving feueron's old Struts form pages (Dienstbuch) in a session's hidden page.

Every method here is called with the session's ``_lock`` held; the session parks the page
on ``about:blank`` afterwards.
"""
from __future__ import annotations

import base64
import contextlib
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit

from playwright.async_api import BrowserContext, Page
from playwright.async_api import Error as PlaywrightError

from ..config import Settings
from . import selectors as S
from .api import api_get, looks_expired
from .dienstbericht import report_number
from .errors import AccessDenied, FeueronUnavailable, NotFound, SessionExpired

log = logging.getLogger(__name__)


class _HasId(Protocol):
    @property
    def id(self) -> str: ...


Row = TypeVar("Row", bound=_HasId)

# JavaScript run inside one of feueron's old Struts pages: find the form whose
# action ends with the given path, set fields by name (creating hidden inputs for
# names the page does not have, adding missing <select> options), and, when a
# submitName is given, submit it like feueron's own buttons do. Values are passed
# as data (never built into the script). Returns "ok", "noform" or "badvalue:<names>".
_FORM_JS = """
([action, fields, submitName, strict]) => {
  const form = Array.from(document.forms)
    .find(f => (f.getAttribute('action') || '').split('?')[0].endsWith(action));
  if (!form) return 'noform';
  const bad = [];
  const set = (name, value) => {
    const els = Array.from(form.elements).filter(e => e.name === name);
    if (!els.length) {
      const input = document.createElement('input');
      input.type = 'hidden'; input.name = name; input.value = value;
      form.appendChild(input);
      return;
    }
    for (const el of els) {
      if (el.tagName === 'SELECT' && !Array.from(el.options).some(o => o.value === value)) {
        if (strict && value !== '') { bad.push(name); return; }  // feueron does not offer it
        el.add(new Option(value, value));  // clearing, or a picker search
      }
      el.value = value;
    }
  };
  for (const [name, value] of Object.entries(fields)) set(name, value);
  if (bad.length) return 'badvalue:' + bad.join(',');
  if (submitName !== null) {
    set('submitName', submitName);
    HTMLFormElement.prototype.submit.call(form);
  }
  return 'ok';
}
"""


# JavaScript run inside a feueron page: POST JSON to one of feueron's /api paths with
# XMLHttpRequest, as feueron's own pages do (CSRFGuard's script adds its token to such
# requests). The body is passed as data. Returns the status, content type, final URL and
# the answer's bytes in base64 (feueron's CSV is not UTF-8, so no text decoding here).
_POST_JS = """
([url, body, timeout, maxBytes]) => new Promise((resolve) => {
  const xhr = new XMLHttpRequest();
  const failed = () => resolve({status: 0, type: '', url: '', body: ''});
  xhr.open('POST', url);
  xhr.responseType = 'arraybuffer';
  xhr.timeout = timeout;
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.onerror = failed;
  xhr.ontimeout = failed;
  xhr.onload = () => {
    const bytes = new Uint8Array(xhr.response || new ArrayBuffer(0));
    if (bytes.length > maxBytes) {  // checked here: too much never crosses into Python
      return resolve({status: xhr.status, type: '', url: '', body: '', tooLarge: true});
    }
    let text = '';
    for (let i = 0; i < bytes.length; i += 0x8000) {
      text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    resolve({status: xhr.status, type: xhr.getResponseHeader('Content-Type') || '',
             url: xhr.responseURL || '', body: btoa(text)});
  };
  xhr.send(JSON.stringify(body));
})
"""

#: The largest report accepted from feueron (bytes; checked in the browser, before it is sent on).
MAX_REPORT_BYTES = 15_000_000


class StepFailed(Exception):
    """A page of feueron's report wizard did not end where expected.

    `uncertain`: feueron answered with an HTTP error, so whether the step took
    effect is unknown.
    """

    def __init__(self, reason: str = "", uncertain: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.uncertain = uncertain


class StepSkipped(StepFailed):
    """A step was left out before anything was sent; the following steps can go on."""


async def is_logged_out(page: Page) -> bool:
    """True when feueron shows its login form or its "Timeout" page."""
    if S.LOGIN_PATH in page.url:
        return True
    if await page.locator(S.SEL_PASS).count() > 0:
        return True
    return (await page.title()).strip() in S.EXPIRED_TITLES


class FeueronPages:
    """One session's hidden page on feueron's form pages, and its JSON API."""

    def __init__(self, settings: Settings, context: BrowserContext, page: Page):
        self.settings = settings
        self.context = context
        self.page = page
        #: the number of the report read last: feueron may reopen it instead of a new one
        self.last_read = ""

    async def api(self, path: str, params: dict[str, str] | None = None) -> Any:
        return await api_get(self.context, self.settings, path, params)

    async def content(self) -> str:
        return await self.page.content()

    async def check(self) -> None:
        if await is_logged_out(self.page):
            raise SessionExpired()

    def path(self) -> str:
        return urlsplit(self.page.url).path

    async def has_field(self, name: str) -> bool:
        """Whether the page has a form field of that name (one of ours, never user input)."""
        return await self.page.locator(f"[name='{name}']").count() > 0

    async def goto(self, path: str, params: dict[str, str] | None = None) -> None:
        url = self.settings.feueron_base_url + path
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        await self.page.goto(url, wait_until="load")
        await self.check()

    async def error_text(self) -> str:
        errors = self.page.locator(S.SEL_DBU_ERRORS)
        with contextlib.suppress(PlaywrightError):
            if await errors.count():
                return " ".join((await errors.first.inner_text()).split())[:300]
        return ""

    async def submit(self, action: str, submit_name: str, fields: dict[str, str],
                     expect: str, strict: bool = True) -> None:
        """Fill the page's form like a user and press one of feueron's buttons.

        strict: a dropdown value feueron does not offer stops the step before anything is
        sent (a wrong value made feueron crash after saving). Only the read-only searches
        of feueron's pickers are filled without this check."""
        filled = await self.page.evaluate(_FORM_JS, [action, fields, None, strict])
        if filled.startswith("badvalue:"):  # nothing was sent
            log.warning("feueron does not offer the value for %s", filled.split(":", 1)[1])
            raise StepFailed("feueron bietet einen gewählten Wert nicht an "
                             f"({filled.split(':', 1)[1]})")
        if filled != "ok":
            await self.check()
            raise StepFailed("Formular nicht gefunden")
        async with self.page.expect_navigation(wait_until="load") as nav:
            await self.page.evaluate(_FORM_JS, [action, {}, submit_name, strict])
        response = await nav.value
        await self.check()
        if response is not None and response.status >= 400:
            raise StepFailed(uncertain=True)
        if not self.path().endswith(expect):
            sent = ""
            if response is not None and self.settings.debug_dir:
                first = response.request
                while first.redirected_from is not None:
                    first = first.redirected_from
                sent = first.post_data or ""
            await self.debug_dump(submit_name, sent)
            raise StepFailed(await self.error_text())

    async def debug_dump(self, what: str, sent: str = "") -> None:
        """Development only (FM_DEBUG_DIR): keep a copy of a page where a step went wrong."""
        if not self.settings.debug_dir:
            return
        with contextlib.suppress(Exception):  # never let debugging break the step
            folder = Path(self.settings.debug_dir)
            folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 - development only
            name = time.strftime("%Y%m%d-%H%M%S-") + "".join(c for c in what if c.isalnum())[:30]
            (folder / (name + ".html")).write_text(
                f"<!-- {self.page.url} -->\n" + await self.page.content(), encoding="utf-8")
            await self.page.screenshot(path=str(folder / (name + ".png")), full_page=True)
            if sent:  # what the app sent, one field per line (the CSRF token left out)
                lines = [f"{k}={v}" for k, v in parse_qsl(sent, keep_blank_values=True)
                         if k != "OWASP-CSRFTOKEN"]
                (folder / (name + ".sent.txt")).write_text("\n".join(lines) + "\n", encoding="utf-8")
            log.warning("step %s went wrong: page saved in %s", what, folder)

    async def open_new_report(self) -> str | None:
        """Bring the page to feueron's empty "new report" form.

        feueron reopens the report used last, also one that was only read. Returns that report's
        number ("" when it can't be read), or None when the empty form came at once."""
        await self.goto(S.DBU_START)
        path = self.path()
        if path.endswith(S.DBU_NEW):
            return None
        name = "/" + path.rsplit("/", 1)[-1]
        if "ea-standard-Dbu-" not in name:
            raise AccessDenied()  # no Dienstbuch for this user
        reopened = report_number(await self.content())
        await self.submit(name, "ea-new", {}, S.DBU_NEW)  # its "Neuer Bericht" button leads on
        return reopened

    async def pick(self, path: str, params: dict[str, str], fields: dict[str, str]) -> Any:
        """Run one of feueron's picker searches and return its JSON hits."""
        await self.goto(path, params)
        await self.submit(path, "do_search", {**fields, "do_search": "Suche starten"}, path,
                          strict=False)
        return await self.api(path, S.PICK_LIST_PARAMS)

    async def person_report(self, body: dict[str, Any]) -> bytes:
        """One of the Personen page's reports (a file), requested from inside that page."""
        await self.goto(S.PERSON_REPORT_START)
        if not self.path().endswith(S.PERSON_REPORT_PAGE):
            raise AccessDenied()  # no Personalverwaltung for this user
        answer = await self.page.evaluate(
            _POST_JS, [self.settings.feueron_base_url + S.API_PERSON_REPORTS, body,
                       self.settings.browser_timeout_ms, MAX_REPORT_BYTES])
        status = int(answer.get("status") or 0)
        if status == 0:
            raise FeueronUnavailable("report request failed")
        if answer.get("tooLarge"):
            raise FeueronUnavailable("report too large")
        if status == 401 or S.LOGIN_PATH in str(answer.get("url") or ""):
            raise SessionExpired()
        if status == 403:
            raise AccessDenied()
        if status == 404:
            raise NotFound()
        if not 200 <= status < 300:
            raise FeueronUnavailable(f"feueron answered {status}")
        encoded = str(answer.get("body") or "")
        if len(encoded) > (MAX_REPORT_BYTES + 2) // 3 * 4:  # the script's check, should it be bypassed
            raise FeueronUnavailable("report too large")
        data = base64.b64decode(encoded)
        if "html" in str(answer.get("type") or "").lower():
            # feueron's "Timeout" or login page instead of the file: the session is gone
            if looks_expired(data.decode("utf-8", errors="replace")):
                raise SessionExpired()
            raise FeueronUnavailable("feueron answered without the report")
        return data

    async def open_entry(self, path: str, entry_id: str) -> None:
        """Select one entry of a report page's grid and open it for editing."""
        await self.goto(path, {"action": "select", "id": entry_id})
        if not self.path().endswith(path):
            raise StepFailed()
        await self.submit(path, "change", {}, path)

    async def grid(self, path: str, list_params: dict[str, str],
                   parse: Callable[[Any], tuple[list[Row], int]], what: str) -> list[Row]:
        """All rows of one of the report's grids (rows have an `id`). StepFailed when fewer
        arrive than feueron counts: a part of the list must not pass for all of it."""
        rows: list[Row] = []
        seen: set[str] = set()
        total = 0
        for page in range(50):
            params = dict(list_params)
            if page:  # UNVERIFIED: feueron sent all rows at once so far
                params.update(pagenum=str(page), recordstartindex=str(page * 10),
                              recordendindex=str(page * 10 + 10))
            try:
                entries, total = parse(await self.api(path, params))
            except (ValueError, AccessDenied, NotFound, FeueronUnavailable):
                raise StepFailed(f"{what} nicht lesbar") from None
            fresh = [e for e in entries if e.id not in seen]
            rows += fresh
            seen.update(e.id for e in fresh)
            if len(rows) >= total or not fresh:
                break
        if len(rows) < total:
            raise StepFailed(f"{what} nicht vollständig")
        return rows

    async def end_editing(self) -> bool:
        """Best effort: leave feueron's edit mode. True if feueron's session turned out to be over."""
        name = "/" + self.path().rsplit("/", 1)[-1]
        if "ea-standard-Dbu-" not in name:
            return False
        try:
            await self.submit(name, "ea-edit-end", {}, name)
        except SessionExpired:
            return True
        except (StepFailed, PlaywrightError):
            pass
        return False
