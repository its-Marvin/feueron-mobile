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
import re
import time
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol, TypeVar, cast
from urllib.parse import parse_qsl, urlencode, urlsplit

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
    GRID_YES,
    ROLE_PARTICIPANT,
    AsEntry,
    Entry,
    Member,
    ModuleSlot,
    PersonTauglichkeit,
    ReportDraft,
    ReportOptions,
    ReportResult,
    Staff,
    Topic,
    as_entries_from_grid,
    de_date,
    de_time,
    entries_from_grid,
    entry_ids_by_label,
    entry_is_done,
    first_entries,
    members_from_json,
    options_from_new_form,
    parse_form,
    places_from_json,
    report_number,
    shows_report,
    split_duration,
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
    PersonSections,
    PersonSummary,
    detail_from_json,
    merge_and_filter,
    search_terms,
)
from .sections import SECTIONS, Section, SectionDef, section_from_json

log = logging.getLogger(__name__)
T = TypeVar("T")

#: Progress of entering a report: (what happens now, steps done, steps in all).
Progress = Callable[[str, int, int], None]


class FeueronSession(Protocol):
    async def check_alive(self) -> None: ...
    async def search_persons(self, query: str) -> list[PersonSummary]: ...
    async def get_person(self, person_id: str) -> PersonDetail: ...
    async def get_person_sections(self, person_id: str) -> PersonSections: ...
    async def report_options(self) -> ReportOptions: ...
    async def report_abteilung(self, abteilung: str) -> tuple[tuple[Topic, ...], tuple[Member, ...]]: ...
    async def report_gruppe(self, gruppe: str) -> tuple[Member, ...]: ...
    async def create_report(self, draft: ReportDraft,
                            progress: Progress | None = None) -> ReportResult: ...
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
([action, fields, submitName, strict]) => {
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
        if (strict && value !== '') { bad.push(name); return; }  // feueron does not offer it
        el.add(new Option(value, value));  // clearing, or a picker search
      }
      el.value = value;
    }
  };
  const bad = [];
  for (const [name, value] of Object.entries(fields)) set(name, value);
  if (bad.length) return 'badvalue:' + bad.join(',');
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

#: How long a login that looks failed may still move on to feueron's start page (by script).
LOGIN_SETTLE_MS = 1500

#: How long the choices of the report form are reused (feueron is slow to ask).
REPORT_CACHE_SECONDS = 600
#: How long a person's sections are reused within one session (back and forth from the search
#: list), and for how many people. Personal data: kept briefly, and gone with the session.
#: Shown again only after feueron confirmed that its session still lives.
PERSON_CACHE_SECONDS = 60
PERSON_CACHE_MAX = 20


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


class _Tracker:
    """Counts the steps of entering a report for the progress page."""

    def __init__(self, report: Progress | None, total: int):
        self._report = report
        self.total = max(1, total)
        self.done = 0

    def say(self, text: str) -> None:
        if self._report:
            self._report(text, self.done, self.total)

    def step(self, n: int = 1) -> None:
        self.done = min(self.total, self.done + n)
        self.say("")


@dataclasses.dataclass(frozen=True)
class _EntryPlan:
    """What one person entry of one module must get."""
    id: str
    name: str
    role: str  # ROLE_PARTICIPANT, ROLE_TRAINER, ROLE_CARER
    vorbereitung: str  # "hh:mm" or ""
    trainer_entry: str  # "Ausgebildet durch": entry id, or ""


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
        self._person_cache: dict[tuple[str, str], tuple[float, Any]] = {}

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

    async def _person_cached(self, kind: str, person_id: str, load: Callable[[], Awaitable[T]],
                             keep: Callable[[T], bool] = lambda value: True) -> T:
        key = (kind, person_id)
        now = time.monotonic()
        for k in [k for k, (at, _) in self._person_cache.items() if now - at >= PERSON_CACHE_SECONDS]:
            del self._person_cache[k]
        hit = self._person_cache.get(key)
        if hit:
            # Nothing is shown from the cache once feueron's session has ended (SessionExpired
            # ends the app session too): one request instead of the twelve it saves.
            await self.check_alive()
            return cast(T, hit[1])
        value = await load()
        if keep(value):
            self._person_cache.pop(key, None)
            while len(self._person_cache) >= PERSON_CACHE_MAX:  # the oldest goes
                del self._person_cache[next(iter(self._person_cache))]
            self._person_cache[key] = (time.monotonic(), value)
        return value

    async def get_person(self, person_id: str) -> PersonDetail:
        """The person's master data (one request, never cached: it is also the check that
        feueron's session lives); the sections come separately."""
        if not person_id.isdigit():  # never put user input into an API path unchecked
            raise NotFound()
        master = await self._api(S.API_PERSON_STAMMDATEN.format(id=person_id))
        if not isinstance(master, dict):
            raise FeueronUnavailable("unexpected answer for person")
        return detail_from_json(master)

    async def get_person_sections(self, person_id: str) -> PersonSections:
        """The person's list sections, a request each, a few at a time. Kept only when all came."""
        if not person_id.isdigit():  # never put user input into an API path unchecked
            raise NotFound()
        return await self._person_cached("sections", person_id,
                                         lambda: self._load_sections(person_id),
                                         keep=lambda value: not value.failed)

    async def _load_sections(self, person_id: str) -> PersonSections:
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

        sections = await asyncio.gather(*(fetch_section(d) for d in SECTIONS))
        return PersonSections(
            sections=tuple(s for s in sections if isinstance(s, Section) and s.entries),
            failed=tuple(s for s in sections if isinstance(s, str)),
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
                      expect: str, strict: bool = True) -> None:
        """Fill the page's form like a user and press one of feueron's buttons.

        strict: a dropdown value feueron does not offer stops the step before anything is
        sent (a wrong value made feueron crash after saving). Only the read-only searches
        of feueron's pickers are filled without this check."""
        filled = await self._page.evaluate(_FORM_JS, [action, fields, None, strict])
        if filled.startswith("badvalue:"):  # nothing was sent
            log.warning("feueron does not offer the value for %s", filled.split(":", 1)[1])
            raise StepFailed("feueron bietet einen gewählten Wert nicht an "
                             f"({filled.split(':', 1)[1]})")
        if filled != "ok":
            await self._check_page()
            raise StepFailed("Formular nicht gefunden")
        async with self._page.expect_navigation(wait_until="load") as nav:
            await self._page.evaluate(_FORM_JS, [action, {}, submit_name, strict])
        response = await nav.value
        await self._check_page()
        if response is not None and response.status >= 400:
            raise StepFailed(uncertain=True)
        if not self._path().endswith(expect):
            sent = ""
            if response is not None and self._settings.debug_dir:
                first = response.request
                while first.redirected_from is not None:
                    first = first.redirected_from
                sent = first.post_data or ""
            await self._debug_dump(submit_name, sent)
            raise StepFailed(await self._error_text())

    async def _debug_dump(self, what: str, sent: str = "") -> None:
        """Development only (FM_DEBUG_DIR): keep a copy of a page where a step went wrong."""
        if not self._settings.debug_dir:
            return
        with contextlib.suppress(Exception):  # never let debugging break the step
            folder = Path(self._settings.debug_dir)
            folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 - development only
            name = time.strftime("%Y%m%d-%H%M%S-") + "".join(c for c in what if c.isalnum())[:30]
            (folder / (name + ".html")).write_text(
                f"<!-- {self._page.url} -->\n" + await self._page.content(), encoding="utf-8")
            await self._page.screenshot(path=str(folder / (name + ".png")), full_page=True)
            if sent:  # what the app sent, one field per line (the CSRF token left out)
                lines = [f"{k}={v}" for k, v in parse_qsl(sent, keep_blank_values=True)
                         if k != "OWASP-CSRFTOKEN"]
                (folder / (name + ".sent.txt")).write_text("\n".join(lines) + "\n", encoding="utf-8")
            log.warning("step %s went wrong: page saved in %s", what, folder)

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
        await self._submit(path, "do_search", {**fields, "do_search": "Suche starten"}, path,
                           strict=False)
        return await self._api(path, S.PICK_LIST_PARAMS)

    async def _with_page(self, work) -> Any:
        async with self._lock:
            try:
                return await work()
            except StepFailed:
                raise FeueronUnavailable("unexpected page in feueron") from None
            except NotFound:  # a list feueron's own pages use is gone: not the user's doing
                raise FeueronUnavailable("feueron list not found") from None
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

    async def create_report(self, draft: ReportDraft,
                            progress: Progress | None = None) -> ReportResult:
        async with self._lock:
            try:
                return await self._enter_report(draft, progress)
            except PlaywrightTimeout:
                raise FeueronUnavailable("feueron did not respond in time") from None
            except PlaywrightError:
                raise FeueronUnavailable("feueron page failed") from None
            finally:
                with contextlib.suppress(PlaywrightError):
                    await self._page.goto("about:blank")

    async def _enter_report(self, d: ReportDraft, progress: Progress | None = None) -> ReportResult:
        n = len(d.modules)
        people = (n * (1 + len(d.persons))) if n else (1 + len(d.staff))
        people += 1 if d.tauglichkeit and d.persons else 0
        with_as = any(pt.kind.atemschutz for pt in d.person_tauglichkeiten)
        people += len(d.person_tauglichkeiten) + (1 if with_as else 0)
        track = _Tracker(progress, 4 + people)  # Eröffnung, Bearbeitung, Fahrzeuge, Abschluss
        track.say("Bericht wird angelegt")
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
                # No Lerneinheit on the first page (modules go on the person entries), as the
                # owner demonstrated; feueron presets "Art der Lerneinheit" there.
                "selectedAusbildungsmodulId": "", "selectedLerneinheitArt": "",
                "selectedPersonIdAusbilderLerneinheit": "",
            }
            if not d.place_id:
                fields.update({"db1EiObjName": d.objekt, "db1EiPlz": d.plz, "db1EiOrt": d.ort,
                               "db1EiStrasse": d.strasse, "db1EiHausnr": d.hausnr})
            try:
                await self._submit(S.DBU_NEW, "save", fields, S.DBU_MAIN)
            except StepFailed as exc:
                # feueron keeps a refused form on its own page. Anywhere else (an error page
                # after the save, as seen live) the report may exist after all.
                # A refused save shows the form again. Seen live: feueron saved the report and
                # answered the save with "Interner Fehler (Servlet/JSP)" (no form, same URL).
                # Like a user, open the Dienstbuch again: it shows the report used last.
                if (self._path().endswith(S.DBU_NEW)
                        and options_from_new_form(await self._page.content()) is not None):
                    raise
                await self._goto(S.DBU_START)
                if not (self._path().endswith(S.DBU_MAIN)
                        and shows_report(await self._page.content(), d)):
                    await self._debug_dump("reopen")
                    raise StepFailed(exc.reason, uncertain=True) from None
                log.warning("feueron showed an error page after saving; report found again")
        except StepFailed as exc:
            if exc.uncertain:  # HTTP error or strange page after save: the report may exist
                raise FeueronUnavailable("unclear answer to save") from None
            raise ReportNotSaved(exc.reason) from None
        number = report_number(await self._page.content())
        track.step()

        # 2. The other pages. A failure there leaves a saved report: report what is missing.
        # A step returns the parts it could not enter (or nothing), and moves the progress on.
        steps: list[tuple[str, Any]] = [("Bearbeitung", self._step_edit_start)]
        steps.append(("Fahrzeuge", lambda: self._step_vehicles(d)))
        if d.modules:  # one entry per person and module, each with its own times
            for i, slot in enumerate(d.modules):
                steps.append((f"Modul {i + 1} ({slot.label})",
                              lambda i=i, slot=slot: self._step_module(d, i, slot, track)))
        else:
            steps.append(("Personen", lambda: self._step_persons(d)))
            for st in d.staff:
                steps.append((st.title, lambda st=st: self._step_staff(st)))
        if d.tauglichkeit and d.persons:
            steps.append((f"Tauglichkeit ({d.tauglichkeit.label})",
                          lambda: self._step_tauglichkeit(d)))
        under_as: list[PersonTauglichkeit] = []  # people whose entry reached the Atemschutz page
        for pt in d.person_tauglichkeiten:
            steps.append((pt.title, lambda pt=pt: self._step_person_tauglichkeit(d, pt, under_as)))
        if with_as:
            steps.append(("Atemschutz", lambda: self._step_atemschutz(under_as)))
        steps.append(("Abschluss", lambda: self._step_finish(d)))
        titles = {"Bearbeitung": "Bearbeitung beginnen", "Fahrzeuge": "Fahrzeuge eintragen",
                  "Personen": "Personen eintragen", "Abschluss": "Abschluss eintragen"}
        # From here on the report exists: every failure must still return its number.
        skipped: list[str] = []
        for i, (title, step) in enumerate(steps):
            ended = False
            try:
                track.say(titles.get(title, f"{title} eintragen"))
                skipped += await step() or []
                if not title.startswith("Modul"):  # a module counts its own steps
                    track.step()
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

    async def _add_persons(self, d: ReportDraft) -> None:
        await self._submit(S.DBU_MANNS, "search-selection", {
            "selectedTaetigkeit": "T",  # Teilnehmer; Ausbilder/Betreuer are changed afterwards
            "selectionIds": ",".join(p.id for p in d.persons),
        }, S.DBU_MANNS)

    async def _step_persons(self, d: ReportDraft) -> None:
        """Reports without modules: every person once, with the report's times."""
        if not d.persons:
            return
        await self._add_persons(d)
        entries = entry_ids_by_label(await self._page.content())
        labels = Counter(p.entry_label for p in d.persons)
        if any(len(entries.get(label, [])) < n for label, n in labels.items()):
            raise StepFailed("Personen wurden nicht übernommen")

    async def _entries(self) -> list[Entry]:
        """The report's person entries, from the grid of the Personen page."""
        return await self._grid(S.DBU_MANNS, S.DBU_MANNS_LIST_PARAMS, entries_from_grid,
                                "Personenliste")

    async def _as_entries(self) -> list[AsEntry]:
        """The entries of the report's Atemschutz page."""
        return await self._grid(S.DBU_AS, S.DBU_AS_LIST_PARAMS, as_entries_from_grid,
                                "Atemschutzliste")

    async def _grid(self, path: str, list_params: dict[str, str], parse, what: str) -> list[Any]:
        """All rows of one of the report's grids (rows have an `id`)."""
        rows: list[Any] = []
        seen: set[str] = set()
        for page in range(50):
            params = dict(list_params)
            if page:  # UNVERIFIED: feueron sent all rows at once so far
                params.update(pagenum=str(page), recordstartindex=str(page * 10),
                              recordendindex=str(page * 10 + 10))
            try:
                entries, total = parse(await self._api(path, params))
            except (ValueError, AccessDenied, NotFound, FeueronUnavailable):
                raise StepFailed(f"{what} nicht lesbar") from None
            fresh = [e for e in entries if e.id not in seen]
            rows += fresh
            seen.update(e.id for e in fresh)
            if len(rows) >= total or not fresh:
                break
        return rows

    async def _step_module(self, d: ReportDraft, i: int, slot: ModuleSlot,
                           track: _Tracker) -> list[str]:
        """Add every person once more and give the new entries this module and its time slot.

        Returns what could not be entered ("Modul 2: Max Mustermann")."""
        n = len(d.modules)
        prefix = f"Modul {i + 1} von {n}" if n > 1 else "Modul"
        if not d.persons:
            track.step(1)
            return []
        track.say(f"{prefix}: Personen hinzufügen")
        before = {e.id for e in await self._entries()}
        await self._add_persons(d)
        new = [e for e in await self._entries() if e.id not in before]
        if len(new) != len(d.persons):
            raise StepFailed("Personen wurden nicht übernommen")
        track.step()

        # Entries only carry the name: people with the same name can't be told apart.
        by_label: dict[str, list[Member]] = defaultdict(list)
        for p in d.persons:
            by_label[p.entry_label].append(p)
        problems: list[str] = []
        trainer = d.trainer
        trainer_entry = ""
        if trainer and len(by_label[trainer.entry_label]) == 1:
            trainer_entry = next((e.id for e in new if e.label == trainer.entry_label), "")
        plans: list[_EntryPlan] = []
        for e in new:
            namesakes = by_label.get(e.label, [])
            member = namesakes[0] if len(namesakes) == 1 else None
            staff = d.role_of(member.id) if member else None
            if member is None:
                for m in namesakes:  # can't say which entry is theirs: their role stays open
                    if (st := d.role_of(m.id)) and f"{st.title} ({prefix})" not in problems:
                        problems.append(f"{st.title} ({prefix})")
            role = staff.role if staff else ROLE_PARTICIPANT
            share = split_duration(staff.vorbereitung, n)[i] if staff else ""
            plans.append(_EntryPlan(e.id, member.name if member else e.label, role, share,
                                    e.id if role != ROLE_PARTICIPANT and staff else trainer_entry))

        # First the short way (open, save with every field), then check feueron's list
        # and give the entries that didn't take the long way, step by step as in feueron.
        for k, plan in enumerate(plans):
            track.say(f"{prefix}: {plan.name} ({k + 1} von {len(plans)})")
            with contextlib.suppress(StepFailed):
                await self._edit_entry(plan, slot, full=False)
            track.step()
        todo = self._not_done(plans, slot, await self._entries())
        for plan in todo:
            track.say(f"{prefix}: {plan.name} (zweiter Versuch)")
            with contextlib.suppress(StepFailed):
                await self._edit_entry(plan, slot, full=True)
        if todo:
            todo = self._not_done(todo, slot, await self._entries())
        problems += [f"{prefix}: {plan.name}" for plan in todo]
        return problems

    @staticmethod
    def _not_done(plans: list[_EntryPlan], slot: ModuleSlot, entries: list[Entry]) -> list[_EntryPlan]:
        by_id = {e.id: e for e in entries}
        return [p for p in plans
                if not ((e := by_id.get(p.id)) and entry_is_done(e, slot, p.role, p.vorbereitung))]

    async def _edit_entry(self, plan: _EntryPlan, slot: ModuleSlot, full: bool) -> None:
        """Open one person entry and save it with its module, times and role.

        `full`: the way feueron's page goes, every change reloading the page first."""
        await self._goto(S.DBU_MANNS, {"action": "select", "id": plan.id})
        if not self._path().endswith(S.DBU_MANNS):
            raise StepFailed()
        await self._submit(S.DBU_MANNS, "change", {}, S.DBU_MANNS)
        role = "" if plan.role == ROLE_PARTICIPANT else plan.role
        if full:
            await self._submit(S.DBU_MANNS, S.ENTRY_TIME_ORIGIN,
                               {S.ENTRY_TIME_ORIGIN: S.ENTRY_TIME_OWN}, S.DBU_MANNS)
            if role:
                await self._submit(S.DBU_MANNS, S.ENTRY_ROLE, {S.ENTRY_ROLE: role}, S.DBU_MANNS)
            await self._submit(S.DBU_MANNS, S.ENTRY_MODULE, {S.ENTRY_MODULE: slot.modul}, S.DBU_MANNS)
        fields = {
            S.ENTRY_TIME_ORIGIN: S.ENTRY_TIME_OWN,
            S.ENTRY_FROM_DATE: de_date(slot.beginn), S.ENTRY_FROM_TIME: de_time(slot.beginn),
            S.ENTRY_TO_DATE: de_date(slot.ende), S.ENTRY_TO_TIME: de_time(slot.ende),
            S.ENTRY_ROLE: role,
            S.ENTRY_MODULE: slot.modul, S.ENTRY_LERNEINHEIT: slot.lerneinheit,
            S.ENTRY_TRAINER: plan.trainer_entry,
        }
        if plan.vorbereitung:
            fields[S.ENTRY_PREPARATION] = plan.vorbereitung
        await self._submit(S.DBU_MANNS, "save", fields, S.DBU_MANNS)

    async def _step_tauglichkeit(self, d: ReportDraft) -> list[str]:
        """Give everyone in the report the general Tauglichkeit, on one entry per person
        (with modules: the first module's), with feueron's bulk change.

        Returns the people it did not reach ("Tauglichkeit: Mustermann, Max")."""
        if d.tauglichkeit is None:
            return []
        feueron_label = await self._tauglichkeit_label(d.tauglichkeit.value)
        before = first_entries(await self._entries(), d.persons)
        if not before:
            raise StepSkipped("Personen nicht gefunden")
        await self._submit(S.DBU_MANNS, S.BULK_SUBMIT, {
            S.BULK_FUNCTION: S.BULK_TAUGLICHKEIT_FUNCTION,
            S.BULK_TAUGLICHKEIT: d.tauglichkeit.value,
            S.BULK_TAUGLICHKEIT_STATUS: S.BULK_TAUGLICHKEIT_DONE,
            S.BULK_ENTRIES: ",".join(e.id for e in before),
        }, S.DBU_MANNS)
        after = {e.id: e for e in await self._entries()}
        problems = []
        for e in before:
            now = after.get(e.id)
            # it must carry the Tauglichkeit, and nothing else of the entry may have changed
            if (now is None or now.tauglichkeit.casefold() != feueron_label.casefold()
                    or dataclasses.replace(now, tauglichkeit=e.tauglichkeit) != e):
                problems.append(f"Tauglichkeit: {e.label}")
        if len(before) < len(d.persons):
            problems.append("Tauglichkeit: nicht alle Personen gefunden")
        return problems

    async def _tauglichkeit_label(self, tauglichkeit_id: str) -> str:
        """feueron's name of a Tauglichkeit, read on the Personen page (the page stays open).

        StepSkipped when feueron does not offer it (an id not, or no longer, in its list)."""
        await self._goto(S.DBU_MANNS)
        if not self._path().endswith(S.DBU_MANNS):
            raise StepFailed()
        offered = {value: " ".join(label.split()) for value, label, _ in
                   parse_form(await self._page.content()).selects.get(S.BULK_TAUGLICHKEIT, [])}
        label = offered.get(tauglichkeit_id, "")
        if not label:
            log.warning("Tauglichkeit %s is not offered by feueron", tauglichkeit_id)
            raise StepSkipped("feueron bietet diese Tauglichkeit nicht an")
        return label

    async def _open_entry(self, path: str, entry_id: str) -> None:
        """Select one entry of a report page's grid and open it for editing."""
        await self._goto(path, {"action": "select", "id": entry_id})
        if not self._path().endswith(path):
            raise StepFailed()
        await self._submit(path, "change", {}, path)

    async def _step_person_tauglichkeit(self, d: ReportDraft, pt: PersonTauglichkeit,
                                        under_as: list[PersonTauglichkeit]) -> list[str]:
        """Give one Teilnehmer their own Tauglichkeit, on their first entry, as the owner
        showed it: choose it (feueron reloads), save; with Atemschutz open the entry again
        and save it "unter Atemschutz". Adds the person to `under_as` when that took."""
        if sum(1 for p in d.persons if p.entry_label == pt.member.entry_label) != 1:
            raise StepSkipped("Person nicht eindeutig")  # entries only carry the name
        feueron_label = await self._tauglichkeit_label(pt.kind.tauglichkeit)
        mine = first_entries(await self._entries(), [pt.member])
        if not mine:
            raise StepSkipped("Person nicht gefunden")
        before = mine[0]
        with contextlib.suppress(StepFailed):  # the check below decides
            await self._open_entry(S.DBU_MANNS, before.id)
            await self._submit(S.DBU_MANNS, S.ENTRY_TAUGLICHKEIT,
                               {S.ENTRY_TAUGLICHKEIT: pt.kind.tauglichkeit}, S.DBU_MANNS)
            await self._submit(S.DBU_MANNS, "save",
                               {S.ENTRY_TAUGLICHKEIT_STATUS: S.BULK_TAUGLICHKEIT_DONE}, S.DBU_MANNS)
            if pt.kind.atemschutz:
                await self._open_entry(S.DBU_MANNS, before.id)
                await self._submit(S.DBU_MANNS, "save", {S.ENTRY_UNDER_AS: "true"}, S.DBU_MANNS)
        now = next((e for e in await self._entries() if e.id == before.id), None)
        await self._goto(S.DBU_MANNS)  # leave a form feueron may still hold open
        # it must carry the Tauglichkeit (and be under Atemschutz), and nothing else may change
        if (now is None or now.tauglichkeit.casefold() != feueron_label.casefold()
                or (pt.kind.atemschutz and now.unter_as != GRID_YES)
                or dataclasses.replace(now, tauglichkeit=before.tauglichkeit,
                                       unter_as=before.unter_as) != before):
            return [pt.title]
        if pt.kind.atemschutz:
            under_as.append(pt)
        return []

    async def _step_atemschutz(self, under_as: list[PersonTauglichkeit]) -> list[str]:
        """On the Atemschutz page, give the entries feueron made for `under_as` their
        Tätigkeit and time. Returns the people that did not get them."""
        if not under_as:  # the people's own steps already list who is missing
            return []
        await self._goto(S.DBU_MANNS)
        await self._submit(S.DBU_MANNS, "as", {}, S.DBU_AS)
        rows = await self._as_entries()
        problems: list[str] = []
        todo: list[tuple[PersonTauglichkeit, AsEntry]] = []
        for pt in under_as:
            free = [r for r in rows if r.label == pt.member.entry_label and not r.taetigkeit]
            if len(free) == 1:
                todo.append((pt, free[0]))
            else:
                problems.append(f"Atemschutz: {pt.member.name}")
        for pt, row in todo:
            with contextlib.suppress(StepFailed):  # the check below decides
                await self._open_entry(S.DBU_AS, row.id)
                await self._submit(S.DBU_AS, "save", {
                    S.AS_MINUTES: pt.minutes, S.AS_TAETIGKEIT: pt.kind.atemschutz,
                    S.AS_STATUS: S.BULK_TAUGLICHKEIT_DONE}, S.DBU_AS)
        after = {r.id: r for r in await self._as_entries()}
        for pt, row in todo:
            r = after.get(row.id)
            if r is None or r.minutes != pt.minutes or r.taetigkeit != pt.kind.atemschutz:
                problems.append(f"Atemschutz: {pt.member.name}")
        await self._goto(S.DBU_AS)  # leave a form feueron may still hold open
        await self._submit(S.DBU_AS, "manns", {}, S.DBU_MANNS)  # Abschluss starts there
        return problems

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


_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def looks_expired(html: str) -> bool:
    """True for feueron's "Timeout" page or its login form (an answer without a session)."""
    m = _TITLE.search(html[:20_000])
    if m and m.group(1).strip() in S.EXPIRED_TITLES:
        return True
    return 'name="zmsLoginName"' in html or "name='zmsLoginName'" in html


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
            # "load", not "networkidle" (PERF-1): the organisations are in the page's HTML, and
            # the jqx widget is set up in jQuery's ready handler, which runs before "load"
            # (verified 2026-12-16 against the public login page).
            await page.goto(s.feueron_base_url + S.LOGIN_PATH, wait_until="load")

            idx = await page.evaluate(
                _SELECT_ORG_JS, [S.SEL_ORG_SELECT, S.SEL_ORG_WIDGET, s.feueron_organisation]
            )
            if idx < 0:
                raise FeueronUnavailable(
                    "configured organisation not found on feueron login page"
                )

            await page.fill(S.SEL_USER, username)
            await page.fill(S.SEL_PASS, password)
            # The page after the login polls in the background and never goes quiet, so no
            # "networkidle". Wait for the outcome instead: a page without the login form is
            # a success at once.
            async with page.expect_navigation(wait_until="domcontentloaded"):
                await page.click(S.SEL_LOGIN_BTN)
            if await is_logged_out(page):
                # Looks like the form again. Before calling it a failure: let the page load,
                # and give a page that moves on by script (location.href, meta refresh) a
                # moment to do so. Only failed logins wait here.
                with contextlib.suppress(PlaywrightTimeout):
                    await page.wait_for_load_state("load", timeout=LOGIN_SETTLE_MS)
                    await page.wait_for_url(lambda url: S.LOGIN_PATH not in url, timeout=LOGIN_SETTLE_MS)
                    await page.wait_for_load_state("domcontentloaded")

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
