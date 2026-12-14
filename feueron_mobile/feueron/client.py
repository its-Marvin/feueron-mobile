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
import time
from collections import Counter
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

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
from .dienstbericht import (
    Member,
    ReportDraft,
    ReportOptions,
    ReportResult,
    Staff,
    Topic,
    de_date,
    de_time,
    entry_ids_by_label,
    members_from_json,
    options_from_new_form,
    places_from_json,
    report_number,
    topics_from_menu,
    vehicles_from_json,
)
from .errors import (
    AccessDenied,
    FeueronUnavailable,
    LoginFailed,
    NotFound,
    ReportNotSaved,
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
    async def report_options(self) -> ReportOptions: ...
    async def report_abteilung(self, abteilung: str) -> tuple[tuple[Topic, ...], tuple[Member, ...]]: ...
    async def report_gruppe(self, gruppe: str) -> tuple[Member, ...]: ...
    async def create_report(self, draft: ReportDraft) -> ReportResult: ...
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


# JavaScript run inside one of feueron's old Struts pages: find the form whose
# action ends with the given path, set fields by name (creating hidden inputs for
# names the page does not have, adding missing <select> options), and, when a
# submitName is given, submit it like feueron's own buttons do. Values are passed
# as data (never built into the script). Returns "ok" or "noform".
_FORM_JS = """
([action, fields, submitName]) => {
  const form = Array.from(document.forms)
    .find(f => (f.getAttribute('action') || '').split('?')[0].endsWith(action));
  if (!form) return 'noform';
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
        el.add(new Option(value, value));
      }
      el.value = value;
    }
  };
  for (const [name, value] of Object.entries(fields)) set(name, value);
  if (submitName !== null) {
    set('submitName', submitName);
    HTMLFormElement.prototype.submit.call(form);
  }
  return 'ok';
}
"""

# Rows of vehicles on feueron's Fahrzeuge page: [[km field name, row text], ...]
_VEHICLE_ROWS_JS = """
() => Array.from(document.querySelectorAll('input[name^="fl["][name$="].gefKm"]'))
  .map(i => [i.name, (i.closest('tr') || i).innerText.replace(/\\s+/g, ' ').trim()])
"""

#: How long the choices of the report form are reused (feueron is slow to ask).
REPORT_CACHE_SECONDS = 600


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


class PlaywrightFeueronSession:
    """A logged-in feueron session; data is read from feueron's internal JSON API."""

    def __init__(self, settings: Settings, context: BrowserContext, page: Page, organisation_id: str,
                 user_name: str = ""):
        self._settings = settings
        self._context = context
        self._page = page
        self._organisation_id = organisation_id
        self._user_name = user_name
        self._lock = asyncio.Lock()  # guards the page (Dienstbericht pages, logout)
        self._cache: dict[str, tuple[float, Any]] = {}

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

    # --- Dienstbericht: feueron's old wizard pages, driven in the hidden page ------
    # Always called with self._lock held; the page is parked on about:blank afterwards.

    async def _check_page(self) -> None:
        if await is_logged_out(self._page):
            raise SessionExpired()

    def _path(self) -> str:
        return urlsplit(self._page.url).path

    async def _goto(self, path: str, params: dict[str, str] | None = None) -> None:
        url = self._settings.feueron_base_url + path
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        await self._page.goto(url, wait_until="load")
        await self._check_page()

    async def _error_text(self) -> str:
        errors = self._page.locator(S.SEL_DBU_ERRORS)
        with contextlib.suppress(PlaywrightError):
            if await errors.count():
                return " ".join((await errors.first.inner_text()).split())[:300]
        return ""

    async def _submit(self, action: str, submit_name: str, fields: dict[str, str],
                      expect: str) -> None:
        """Fill the page's form like a user and press one of feueron's buttons."""
        if await self._page.evaluate(_FORM_JS, [action, fields, None]) != "ok":
            await self._check_page()
            raise StepFailed("Formular nicht gefunden")
        async with self._page.expect_navigation(wait_until="load") as nav:
            await self._page.evaluate(_FORM_JS, [action, {}, submit_name])
        response = await nav.value
        await self._check_page()
        if response is not None and response.status >= 400:
            raise StepFailed(uncertain=True)
        if not self._path().endswith(expect):
            raise StepFailed(await self._error_text())

    async def _cached(self, key: str, load) -> Any:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < REPORT_CACHE_SECONDS:
            return hit[1]
        value = await load()
        self._cache[key] = (time.monotonic(), value)
        return value

    async def _open_new_report(self) -> None:
        """Bring the page to feueron's empty "new report" form."""
        await self._goto(S.DBU_START)
        path = self._path()
        if not path.endswith(S.DBU_NEW):
            # feueron reopens the report used last; its "Neuer Bericht" button leads on
            name = "/" + path.rsplit("/", 1)[-1]
            if "ea-standard-Dbu-" not in name:
                raise AccessDenied()  # no Dienstbuch for this user
            await self._submit(name, "ea-new", {}, S.DBU_NEW)

    async def _pick(self, path: str, params: dict[str, str], fields: dict[str, str]) -> Any:
        """Run one of feueron's picker searches and return its JSON hits."""
        await self._goto(path, params)
        await self._submit(path, "do_search", {**fields, "do_search": "Suche starten"}, path)
        return await self._api(path, S.PICK_LIST_PARAMS)

    async def _with_page(self, work) -> Any:
        async with self._lock:
            try:
                return await work()
            except StepFailed:
                raise FeueronUnavailable("unexpected page in feueron") from None
            except PlaywrightTimeout:
                raise FeueronUnavailable("feueron did not respond in time") from None
            except PlaywrightError:
                raise FeueronUnavailable("feueron page failed") from None
            finally:
                # feueron pages poll in the background and would keep the session alive
                with contextlib.suppress(PlaywrightError):
                    await self._page.goto("about:blank")

    async def report_options(self) -> ReportOptions:
        async def load() -> ReportOptions:
            async def work() -> ReportOptions:
                await self._open_new_report()
                options = options_from_new_form(await self._page.content())
                if options is None:
                    raise AccessDenied()
                vehicles = await self._pick(S.PICK_VEHICLES,
                                            {**S.PICK_VEHICLES_PARAMS, "fwk": options.fwk}, {})
                places = await self._pick(S.PICK_PLACES, S.PICK_PLACES_PARAMS, {})
                return dataclasses.replace(
                    options, vehicles=vehicles_from_json(vehicles),
                    places=places_from_json(places), verfasser=self._user_name)
            return await self._with_page(work)
        return await self._cached("options", load)

    async def report_abteilung(self, abteilung: str) -> tuple[tuple[Topic, ...], tuple[Member, ...]]:
        """Dienstart/Thema pairs and members of one Abteilung (the caller validates the name)."""
        options = await self.report_options()

        async def load():
            async def work():
                await self._goto(S.DBU_THEMEN, {**S.DBU_THEMEN_PARAMS, "abteilung": abteilung})
                topics = topics_from_menu(await self._page.content())
                members = await self._pick(S.PICK_PERSONS,
                                           {**S.PICK_PERSONS_PARAMS, "fwk": options.fwk},
                                           {"abt": abteilung})
                return topics, members_from_json(members)
            return await self._with_page(work)
        return await self._cached("abteilung:" + abteilung, load)

    async def report_gruppe(self, gruppe: str) -> tuple[Member, ...]:
        """Members of one Zug/Gruppe, from any Abteilung (the caller passes a known name)."""
        options = await self.report_options()

        async def load():
            async def work():
                members = await self._pick(S.PICK_PERSONS,
                                           {**S.PICK_PERSONS_PARAMS, "fwk": options.fwk},
                                           {"abt": "", "gruppe": gruppe})
                return members_from_json(members)
            return await self._with_page(work)
        return await self._cached("gruppe:" + gruppe, load)

    async def create_report(self, draft: ReportDraft) -> ReportResult:
        async with self._lock:
            try:
                return await self._enter_report(draft)
            except PlaywrightTimeout:
                raise FeueronUnavailable("feueron did not respond in time") from None
            except PlaywrightError:
                raise FeueronUnavailable("feueron page failed") from None
            finally:
                with contextlib.suppress(PlaywrightError):
                    await self._page.goto("about:blank")

    async def _enter_report(self, d: ReportDraft) -> ReportResult:
        # 1. Eröffnung: nothing exists in feueron until "save" succeeds.
        try:
            await self._open_new_report()
            if options_from_new_form(await self._page.content()) is None:
                raise AccessDenied()
            await self._submit(S.DBU_NEW, "dbuAbteilung", {"dbuAbteilung": d.abteilung}, S.DBU_NEW)
            if d.place_id:  # feueron fills in the address of the chosen object
                await self._submit(S.DBU_NEW, "search-selection",
                                   {"adressIdLandDbu": d.place_id}, S.DBU_NEW)
            fields = {
                "eaVDat.date": de_date(d.beginn), "eaVDat.time": de_time(d.beginn),
                "eaBDat.date": de_date(d.ende), "eaBDat.time": de_time(d.ende),
                "dbuDienstart": d.topic.dienstart, "dbuThema": d.topic.thema, "dbuArt": d.art,
                "dbuBemerkung": d.kurzbericht,  # Kurzbericht also as the Bemerkung on page 1
                "artEinsatz": "E", "selectedVorlage": "",
            }
            if not d.place_id:
                fields.update({"db1EiObjName": d.objekt, "db1EiPlz": d.plz, "db1EiOrt": d.ort,
                               "db1EiStrasse": d.strasse, "db1EiHausnr": d.hausnr})
            await self._submit(S.DBU_NEW, "save", fields, S.DBU_MAIN)
        except StepFailed as exc:
            if exc.uncertain:  # HTTP error on save: the report may exist after all
                raise FeueronUnavailable("unclear answer to save") from None
            raise ReportNotSaved(exc.reason) from None
        number = report_number(await self._page.content())

        # 2. The other pages. A failure there leaves a saved report: report what is missing.
        steps: list[tuple[str, Any]] = [("Bearbeitung", self._step_edit_start)]
        if d.modul:
            steps.append(("Ausbildungsmodul", lambda: self._step_training(d)))
        steps.append(("Fahrzeuge", lambda: self._step_vehicles(d)))
        steps.append(("Personen", lambda: self._step_persons(d)))
        for st in d.staff:
            steps.append((st.title, lambda st=st: self._step_staff(st)))
        steps.append(("Abschluss", lambda: self._step_finish(d)))
        # From here on the report exists: every failure must still return its number.
        skipped: list[str] = []
        for i, (title, step) in enumerate(steps):
            ended = False
            try:
                await step()
                continue
            except StepSkipped:
                skipped.append(title)
                continue
            except SessionExpired:
                ended = True
            except (StepFailed, PlaywrightError):  # PlaywrightError includes timeouts
                pass
            missing = tuple(skipped) + tuple(t for t, _ in steps[i:] if t != "Bearbeitung")
            log.warning("report step %d failed; %d part(s) missing", i, len(missing))
            if not ended:
                ended = await self._try_end_editing()
            return ReportResult(number, missing or ("Bearbeitung",), session_ended=ended)
        if skipped:
            log.warning("report entered; %d part(s) skipped", len(skipped))
        return ReportResult(number, tuple(skipped))

    async def _step_edit_start(self) -> None:
        await self._submit(S.DBU_MAIN, "ea-edit-start", {}, S.DBU_MAIN)

    async def _step_training(self, d: ReportDraft) -> None:
        await self._submit(S.DBU_MAIN, "selectedAusbildungsmodulId",
                           {"selectedAusbildungsmodulId": d.modul}, S.DBU_MAIN)
        fields = {"selectedLerneinheitArt": d.lerneinheit}
        if d.trainer:  # "Ausgebildet durch"
            fields["selectedPersonIdAusbilderLerneinheit"] = d.trainer.id
        await self._submit(S.DBU_MAIN, "search-selection", fields, S.DBU_MAIN)

    async def _step_vehicles(self, d: ReportDraft) -> None:
        await self._submit(S.DBU_MAIN, "fzg", {}, S.DBU_FZG)
        km_fields: dict[str, str] = {}
        if d.vehicles:
            await self._submit(S.DBU_FZG, "search-selection",
                               {"selectionIds": ",".join(v.id for v in d.vehicles)}, S.DBU_FZG)
            rows = await self._page.evaluate(_VEHICLE_ROWS_JS)
            if len(rows) < len(d.vehicles):
                raise StepFailed("Fahrzeuge wurden nicht übernommen")
            for v in d.vehicles:
                if not v.km:
                    continue
                for name, text in rows:
                    if v.label and v.label in text and name not in km_fields:
                        km_fields[name] = v.km
                        break
        # the vehicles' times default to the report's times
        await self._submit(S.DBU_FZG, "manns", km_fields, S.DBU_MANNS)

    async def _step_persons(self, d: ReportDraft) -> None:
        # Setting the Lerneinheit's Ausbilder on the first page puts that person on the
        # list already (seen live): don't add them twice. Entries only carry names, so
        # this is done only when the name is unambiguous.
        present = entry_ids_by_label(await self._page.content())
        labels = Counter(p.entry_label for p in d.persons)
        t = d.trainer if d.modul else None
        listed = {t.id} if (t and labels[t.entry_label] == 1
                            and len(present.get(t.entry_label, [])) == 1) else set()
        new = [p for p in d.persons if p.id not in listed]
        if not new:
            return
        await self._submit(S.DBU_MANNS, "search-selection", {
            "selectedTaetigkeit": "T",  # Teilnehmer; Ausbilder/Betreuer are changed afterwards
            "selectedAusbildungsmodulId": d.modul,
            "selectedLerneinheitArt": d.lerneinheit or "THEORIE",
            "selectionIds": ",".join(p.id for p in new),
        }, S.DBU_MANNS)
        entries = entry_ids_by_label(await self._page.content())
        if any(len(entries.get(label, [])) < n for label, n in labels.items()):
            raise StepFailed("Personen wurden nicht übernommen")

    async def _step_staff(self, st: Staff) -> None:
        """Mark one person entry as Ausbilder or Betreuer, with Vor-/Nachbereitungszeit."""
        ids = entry_ids_by_label(await self._page.content()).get(st.member.entry_label, [])
        if len(ids) != 1:  # not found, or two people with the same name
            raise StepSkipped("Person nicht eindeutig")
        await self._goto(S.DBU_MANNS, {"action": "select", "id": ids[0]})
        if not self._path().endswith(S.DBU_MANNS):
            raise StepFailed()
        await self._submit(S.DBU_MANNS, "change", {}, S.DBU_MANNS)
        await self._submit(S.DBU_MANNS, "ausbilderTaetigkeit", {"ausbilderTaetigkeit": st.role},
                           S.DBU_MANNS)
        fields = {"dauerVorNachbereitung": st.vorbereitung} if st.vorbereitung else {}
        await self._submit(S.DBU_MANNS, "save", fields, S.DBU_MANNS)

    async def _step_finish(self, d: ReportDraft) -> None:
        await self._submit(S.DBU_MANNS, "abschluss", {}, S.DBU_ABSCHLUSS)
        await self._submit(S.DBU_ABSCHLUSS, "ea-edit-end", {
            "absVerlauf": d.kurzbericht, "absBemerk": d.vorkommnisse, "verfasser": d.verfasser,
        }, S.DBU_ABSCHLUSS)

    async def _try_end_editing(self) -> bool:
        """Best effort: leave feueron's edit mode. True if feueron's session turned out to be over."""
        name = "/" + self._path().rsplit("/", 1)[-1]
        if "ea-standard-Dbu-" not in name:
            return False
        try:
            await self._submit(name, "ea-edit-end", {}, name)
        except SessionExpired:
            return True
        except (StepFailed, PlaywrightError):
            pass
        return False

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
            user_name = " ".join(str((info or {}).get("userRealname") or "").split())[:50]
            return PlaywrightFeueronSession(s, context, page, organisation_id=org_id,
                                            user_name=user_name)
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
