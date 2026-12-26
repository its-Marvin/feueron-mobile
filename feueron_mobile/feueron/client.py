"""Playwright based access to feueron.

One shared Chromium process; every app session gets its own isolated
``BrowserContext`` (own cookies/storage), so users can never see each other's
feueron session. Credentials are only typed into feueron's login form and are
not kept anywhere.

Reading goes through feueron's JSON API (``api.py``); the report form's choices and
the report itself go through feueron's old form pages (``pages.py``, ``wizard.py``).
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar, cast
from urllib.parse import urlsplit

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
from ..localtime import de_date, de_time
from . import selectors as S
from .api import api_get, browser_gone
from .ausbildung import ModuleProgress, basic_levels, in_training, progress_from_json
from .berichte import (
    MAX_ROWS,
    ReportFilter,
    ReportList,
    ReportView,
    SearchOptions,
    fields_from_page,
    newest_first,
    persons_from_grid,
    rows_from_json,
    search_fields,
    search_options_from_page,
    vehicles_from_page,
    with_missing,
)
from .dienstbericht import (
    Choice,
    Member,
    ReportDraft,
    ReportOptions,
    ReportResult,
    Topic,
    feuerwehren_from_tree,
    members_from_json,
    options_from_new_form,
    places_from_json,
    topics_from_menu,
    vehicles_from_json,
)
from .errors import (
    AccessDenied,
    FeueronBusy,
    FeueronUnavailable,
    LoginFailed,
    LoginIncomplete,
    NotFound,
    SessionExpired,
)
from .pages import FeueronPages, StepFailed, is_logged_out
from .persons import (
    MAX_FILTER_RESULTS,
    MAX_RESULTS,
    NO_FILTER,
    FilterOptions,
    PersonDetail,
    PersonFilter,
    PersonSections,
    PersonSummary,
    detail_from_json,
    filter_options_from_json,
    merge_and_filter,
    search_terms,
)
from .sections import SECTIONS, Section, SectionDef, section_from_json, with_fuehrungszeugnis_years
from .tauglichkeiten import (
    TAUGLICHKEIT_ABTEILUNGEN,
    VIEWS,
    TauglichkeitenData,
    entries_from_csv,
    persons_from_json,
)
from .wizard import Progress, ReportWizard

log = logging.getLogger(__name__)
T = TypeVar("T")


class FeueronSession(Protocol):
    async def check_alive(self) -> None: ...
    async def search_persons(self, query: str,
                             filters: PersonFilter = NO_FILTER) -> list[PersonSummary]: ...
    async def person_filter_options(self) -> FilterOptions: ...
    async def get_person(self, person_id: str) -> PersonDetail: ...
    async def get_person_sections(self, person_id: str) -> PersonSections: ...
    async def get_person_modules(self, person_id: str) -> ModuleProgress: ...
    async def tauglichkeiten(self, feuerwehr: str = "") -> TauglichkeitenData: ...
    async def report_options(self) -> ReportOptions: ...
    async def report_abteilung(self, abteilung: str) -> tuple[tuple[Topic, ...], tuple[Member, ...]]: ...
    async def report_gruppe(self, gruppe: str, fwk: str = "") -> tuple[Member, ...]: ...
    async def report_members(self, abteilung: str, fwk: str) -> tuple[Member, ...]: ...
    async def report_vehicles(self, fwk: str) -> tuple[Choice, ...]: ...
    async def feuerwehr_vehicles(self, feuerwehr: str = "") -> tuple[Choice, ...]: ...
    async def report_search_options(self) -> SearchOptions: ...
    async def search_reports(self, f: ReportFilter) -> ReportList: ...
    async def read_report(self, report_id: str, number: str, f: ReportFilter,
                          beginn: dt.datetime | None = None) -> ReportView: ...
    async def create_report(self, draft: ReportDraft,
                            progress: Progress | None = None) -> ReportResult: ...
    async def close(self) -> None: ...


class FeueronGateway(Protocol):
    async def login(self, username: str, password: str) -> FeueronSession: ...
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    def healthy(self) -> bool: ...
    async def recover(self) -> None: ...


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

#: How long a login that looks failed may still move on to feueron's start page (by script).
LOGIN_SETTLE_MS = 1500

#: How long starting the browser may take (ms).
LAUNCH_TIMEOUT_MS = 30_000

#: How long the choices of the report form are reused (feueron is slow to ask).
REPORT_CACHE_SECONDS = 600
#: How long a person's sections are reused within one session (back and forth from the search
#: list), and for how many people. Personal data: kept briefly, and gone with the session.
#: Shown again only after feueron confirmed that its session still lives.
PERSON_CACHE_SECONDS = 60
PERSON_CACHE_MAX = 20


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
        self._pages = FeueronPages(settings, context, page)
        self._cache: dict[str, tuple[float, Any]] = {}
        self._person_cache: dict[tuple[str, str], tuple[float, Any]] = {}
        self._entering = False  # a report is being entered: the page is taken for minutes
        self._crashed = False
        page.on("crash", self._on_crash)

    async def _api(self, path: str, params: dict[str, str] | None = None) -> Any:
        return await api_get(self._context, self._settings, path, params)

    async def check_alive(self) -> None:
        await self._api(S.API_CONTEXT_INFO)

    async def search_persons(self, query: str,
                             filters: PersonFilter = NO_FILTER) -> list[PersonSummary]:
        """By name, by filters (validated against person_filter_options() by the caller), or both."""
        organisation = filters.feuerwehr or self._organisation_id
        if not organisation.isdigit():
            raise ValueError("organisation id must be digits")
        base = {"organisationId": organisation, **filters.api_params()}
        terms = search_terms(query)
        if not terms and not filters.active():
            return []
        results = await asyncio.gather(*(
            self._api(S.API_PERSON_SEARCH, {**base, "search": term}) for term in terms
        )) if terms else [await self._api(S.API_PERSON_SEARCH, base)]
        return merge_and_filter(query, [r for r in results if isinstance(r, list)],
                                MAX_RESULTS if terms else MAX_FILTER_RESULTS)

    async def person_filter_options(self) -> FilterOptions:
        """The filters' choices: feueron's lists, kept like the report choices.

        Each list on its own: one the account may not read (403) or feueron no longer has (404)
        only hides its own filter. An ended session or an unreachable feueron fails the whole
        call, so a short outage is not kept for the cache's 10 minutes."""
        async def load() -> FilterOptions:
            answers = await asyncio.gather(
                self._api(S.API_PERSON_ABTEILUNGEN), self._api(S.API_PERSON_DIENSTSTELLUNGEN),
                self._api(S.API_PERSON_GRUPPEN),
                self._api(S.API_ORGANISATION_TREE, {"fromOrganisationIdAndBelow": self._organisation_id}),
                return_exceptions=True)
            for error in (SessionExpired, FeueronUnavailable):  # the session's end first
                for answer in answers:
                    if isinstance(answer, error):
                        raise answer
            for answer in answers:
                if isinstance(answer, BaseException) and not isinstance(answer, AccessDenied | NotFound):
                    raise answer
            abteilungen, dienststellungen, gruppen, tree = (
                None if isinstance(a, BaseException) else a for a in answers)
            return filter_options_from_json(abteilungen, dienststellungen, gruppen, tree,
                                            root_id=self._organisation_id)
        return await self._cached("person_filters", load)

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

        raw: dict[str, Any] = {}  # the answers the Ausbildungsfortschritt is decided on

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
            raw[defn.endpoint] = data
            return section_from_json(with_fuehrungszeugnis_years(defn, self._settings.fuehrungszeugnis_years),
                                     data)

        loaded = await asyncio.gather(*(fetch_section(d) for d in SECTIONS))
        sections = tuple(s for s in loaded if isinstance(s, Section) and s.entries)
        abteilungen = next((s for s in loaded if isinstance(s, Section) and s.defn.endpoint == "abteilungen"), None)
        training = (abteilungen is not None and "ausbildungen" in raw
                    and in_training((e.title for e in abteilungen.current), raw["ausbildungen"]))
        # the Ausbildungsfortschritt follows the Ausbildungen (or the last section before them)
        before = {d.endpoint for d in SECTIONS[:[d.endpoint for d in SECTIONS].index("ausbildungen") + 1]}
        after = [s.anchor for s in sections if s.defn.endpoint in before]
        return PersonSections(
            sections=sections,
            failed=tuple(s for s in loaded if isinstance(s, str)),
            in_training=training,
            progress_after=after[-1] if after else "",
        )

    async def get_person_modules(self, person_id: str) -> ModuleProgress:
        """The person's Ausbildungsmodule (one request; slow in feueron, so only when asked for)."""
        if not person_id.isdigit():  # never put user input into an API path unchecked
            raise NotFound()

        ausbildungen = next(d for d in SECTIONS if d.endpoint == "ausbildungen")

        async def passed_levels() -> set[int]:
            """The levels passed; none when unreadable: a QS stage is then never shown as finished."""
            try:
                data = await self._api(S.API_PERSON_SECTION.format(id=person_id, endpoint=ausbildungen.endpoint),
                                       ausbildungen.params or None)
            except (AccessDenied, NotFound, FeueronUnavailable):
                return set()
            return basic_levels(data) or set()

        async def load() -> ModuleProgress:
            # the Ausbildungen alongside: fast, and they tell whether a QS stage is really finished
            answers: list[Any] = list(await asyncio.gather(
                self._api(S.API_PERSON_MODULES.format(id=person_id)), passed_levels(), return_exceptions=True))
            for error in (SessionExpired, BaseException):  # the session's end first, whichever saw it
                for answer in answers:
                    if isinstance(answer, error):
                        raise answer
            modules, passed = answers
            return progress_from_json(modules, passed)
        return await self._person_cached("modules", person_id, load)

    async def tauglichkeiten(self, feuerwehr: str = "") -> TauglichkeitenData:
        """The Einsatzabteilung's people and feueron's report "Tauglichkeiten Übersicht" (one
        request each, whatever the number of people). `feuerwehr`: one of
        person_filter_options().feuerwehren (the caller validates it), else the login's own.
        Kept briefly like a person's sections: switching views asks feueron once."""
        organisation = feuerwehr or self._organisation_id
        if not organisation.isdigit():
            raise ValueError("organisation id must be digits")
        try:
            options = await self.person_filter_options()
        except (AccessDenied, NotFound):
            # The lists fail one by one (a missing list is empty), so this is not expected; if it
            # happens it must not read as "no Einsatzabteilung" or "report not allowed".
            raise FeueronUnavailable("filter lists") from None
        abteilungen = [a for a in options.abteilungen if a.startswith(TAUGLICHKEIT_ABTEILUNGEN)]
        if not abteilungen:
            raise NotFound()  # no Einsatzabteilung, or the account may not read the Abteilungen

        # the Gruppen the views need, where feueron has them (names from its own list)
        gruppen = sorted({v.gruppe for v in VIEWS if v.gruppe and v.gruppe in options.gruppen})

        async def load() -> TauglichkeitenData:
            lists = await asyncio.gather(*(
                self._api(S.API_PERSON_SEARCH, {"organisationId": organisation, "abteilung": a})
                for a in abteilungen))
            members = await asyncio.gather(*(
                self._api(S.API_PERSON_SEARCH, {"organisationId": organisation, "abteilung": a, "gruppe": g})
                for g in gruppen for a in abteilungen))
            body = {**S.TAUGLICHKEITEN_REPORT,
                    "filterParameters": {"organisationId": organisation, "abteilung": abteilungen}}
            data = await self._with_page(lambda p: p.person_report(body))
            try:
                entries, names = entries_from_csv(data)
                per_gruppe = {g: frozenset(p.id for p in persons_from_json(
                    list(members[i * len(abteilungen):(i + 1) * len(abteilungen)])))
                    for i, g in enumerate(gruppen)}
                return TauglichkeitenData(persons_from_json(list(lists)), entries, names, per_gruppe)
            except ValueError:
                raise FeueronUnavailable("unexpected answer from feueron") from None
        return await self._person_cached("tauglichkeiten", organisation, load)

    # --- Dienstbericht: feueron's old wizard pages, driven in the hidden page ------
    # Always with self._lock held; the page is parked on about:blank afterwards.

    async def _cached(self, key: str, load: Callable[[], Awaitable[T]]) -> T:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < REPORT_CACHE_SECONDS:
            return cast(T, hit[1])
        value = await load()
        self._cache[key] = (time.monotonic(), value)
        return value

    def _on_crash(self, _page: Page) -> None:
        log.warning("a session's page has crashed")
        self._crashed = True

    async def _working_page(self) -> None:
        """Replace the page if it has crashed (out of memory, say); feueron's session is in the
        context's cookies and goes on. Call with the lock held."""
        if not self._crashed and not self._page.is_closed():
            return
        old, page = self._page, await self._context.new_page()
        page.on("crash", self._on_crash)
        self._page = self._pages.page = page
        self._crashed = False
        with contextlib.suppress(PlaywrightError):
            await old.close()

    async def _with_page(self, work: Callable[[FeueronPages], Awaitable[T]]) -> T:
        """FeueronBusy while a report is being entered: waiting for the page would take minutes."""
        if self._entering:
            raise FeueronBusy()
        async with self._lock:
            try:
                await self._working_page()
                return await work(self._pages)
            except StepFailed:
                raise FeueronUnavailable("unexpected page in feueron") from None
            except NotFound:  # a list feueron's own pages use is gone: not the user's doing
                raise FeueronUnavailable("feueron list not found") from None
            except PlaywrightTimeout:
                raise FeueronUnavailable("feueron did not respond in time") from None
            except PlaywrightError:
                if await browser_gone(self._context):
                    raise SessionExpired() from None
                raise FeueronUnavailable("feueron page failed") from None
            finally:
                # feueron pages poll in the background and would keep the session alive
                with contextlib.suppress(PlaywrightError):
                    await self._page.goto("about:blank")

    async def report_options(self) -> ReportOptions:
        async def work(p: FeueronPages) -> ReportOptions:
            await p.open_new_report()
            options = options_from_new_form(await p.content())
            if options is None:
                raise AccessDenied()
            feuerwehren = await self._feuerwehren(p, options.fwk)
            vehicles: Any = []
            if len(feuerwehren) <= 1:  # one Feuerwehr: its vehicles at once, as the form shows them
                vehicles = await p.pick(S.PICK_VEHICLES, {**S.PICK_VEHICLES_PARAMS, "fwk": options.fwk}, {})
            places = await p.pick(S.PICK_PLACES, S.PICK_PLACES_PARAMS, {})
            return dataclasses.replace(
                options, vehicles=vehicles_from_json(vehicles), feuerwehren=feuerwehren,
                places=places_from_json(places), verfasser=self._user_name)
        return await self._cached("options", lambda: self._with_page(work))

    @staticmethod
    async def _feuerwehren(p: FeueronPages, fwk: str) -> tuple[Choice, ...]:
        """The Feuerwehren the pickers can search (their chooser's tree). A login without the
        chooser: none, and the form searches the report's own unit, as before. feueron not
        answering is not that: it goes up (nothing is cached, the user is told)."""
        try:
            await p.goto(S.FWK_CHOOSER, {**S.FWK_CHOOSER_PARAMS, "fwk": fwk})
            return feuerwehren_from_tree(await p.api(S.FWK_CHOOSER, {**S.FWK_TREE_PARAMS, "fwk": fwk}))
        except (AccessDenied, NotFound):
            return ()

    async def _fwk(self, fwk: str) -> tuple[ReportOptions, str]:
        """The options and the Feuerwehr to search: one the chooser offers, else the report's."""
        options = await self.report_options()
        if fwk and options.feuerwehr(fwk) is None:
            raise NotFound()  # never search a Feuerwehr feueron did not offer
        return options, fwk or options.fwk

    async def report_abteilung(self, abteilung: str) -> tuple[tuple[Topic, ...], tuple[Member, ...]]:
        """Dienstart/Thema pairs and members of one Abteilung (the caller validates the name).
        With several Feuerwehren no members: they come per Feuerwehr (report_members)."""
        options = await self.report_options()

        async def work(p: FeueronPages) -> tuple[tuple[Topic, ...], tuple[Member, ...]]:
            await p.goto(S.DBU_THEMEN, {**S.DBU_THEMEN_PARAMS, "abteilung": abteilung})
            topics = topics_from_menu(await p.content())
            if options.per_feuerwehr:
                return topics, ()
            members = await p.pick(S.PICK_PERSONS, {**S.PICK_PERSONS_PARAMS, "fwk": options.fwk},
                                   {"abt": abteilung})
            return topics, members_from_json(members)
        return await self._cached("abteilung:" + abteilung, lambda: self._with_page(work))

    async def report_gruppe(self, gruppe: str, fwk: str = "") -> tuple[Member, ...]:
        """Members of one Zug/Gruppe, from any Abteilung (the caller passes a known name); of one
        of the chooser's Feuerwehren if given."""
        options, search = await self._fwk(fwk)
        fields = {"abt": "", "gruppe": gruppe, **({S.PICK_FWK: search} if fwk else {})}

        async def work(p: FeueronPages) -> tuple[Member, ...]:
            members = await p.pick(S.PICK_PERSONS, {**S.PICK_PERSONS_PARAMS, "fwk": search}, fields)
            return members_from_json(members)
        return await self._cached(f"gruppe:{fwk}:{gruppe}", lambda: self._with_page(work))

    async def report_members(self, abteilung: str, fwk: str) -> tuple[Member, ...]:
        """Members of one Abteilung in one of the chooser's Feuerwehren (the caller passes a
        known Abteilung): the search with that Feuerwehr, as its chooser sets it."""
        if not fwk:
            raise NotFound()
        _, search = await self._fwk(fwk)

        async def work(p: FeueronPages) -> tuple[Member, ...]:
            members = await p.pick(S.PICK_PERSONS, {**S.PICK_PERSONS_PARAMS, "fwk": search},
                                   {"abt": abteilung, S.PICK_FWK: search})
            return members_from_json(members)
        return await self._cached(f"personen:{fwk}:{abteilung}", lambda: self._with_page(work))

    async def report_vehicles(self, fwk: str) -> tuple[Choice, ...]:
        """The vehicles of one of the chooser's Feuerwehren."""
        if not fwk:
            raise NotFound()
        _, search = await self._fwk(fwk)

        async def work(p: FeueronPages) -> tuple[Choice, ...]:
            vehicles = await p.pick(S.PICK_VEHICLES, {**S.PICK_VEHICLES_PARAMS, "fwk": search},
                                    {S.PICK_FWK: search})
            return vehicles_from_json(vehicles)
        return await self._cached("fahrzeuge:" + fwk, lambda: self._with_page(work))

    async def feuerwehr_vehicles(self, feuerwehr: str = "") -> tuple[Choice, ...]:
        """The vehicles of one of the person filter's Feuerwehren (organisation id), or of the
        login's own unit ("") where it has none below it. NotFound when feueron's vehicle list
        can't be searched for it (a Samtgemeinde itself has no vehicles)."""
        options = await self.report_options()
        if not feuerwehr:
            if options.per_feuerwehr:
                raise NotFound()
            return options.vehicles
        if not feuerwehr.isdigit():
            raise ValueError("organisation id must be digits")
        fwk = (await self.person_filter_options()).fwk_of(feuerwehr)
        if not fwk:
            raise NotFound()
        if options.feuerwehr(fwk) is None:  # not in the pickers' chooser
            if fwk == options.fwk and not options.per_feuerwehr:
                return options.vehicles
            raise NotFound()
        return await self.report_vehicles(fwk)

    # --- Reading Dienstberichte: feueron's Dienstbuch search, GET requests only ----------

    @staticmethod
    async def _open_report_search(p: FeueronPages) -> None:
        """The Dienstbuch tab of feueron's search. feueron opens the search on its general tab
        (Einsatzberichte); a login that may only read Dienstberichte does not get that one."""
        await p.goto(S.DBU_SEARCH_START)
        landed = p.path()
        if landed.endswith(S.DBU_SEARCH):
            await p.submit(S.DBU_SEARCH, S.DBU_SEARCH_TAB, {}, S.DBU_SEARCH)
            return
        if not landed.endswith(S.DBU_SEARCH_DBU):  # neither tab: ask for the Dienstbuch's itself
            await p.goto(S.DBU_SEARCH_DBU)
        if not p.path().endswith(S.DBU_SEARCH_DBU) or not await p.has_field(S.DBU_SEARCH_ABTEILUNG):
            # page names only, nothing personal: says where feueron led this login
            log.warning("no Dienstbuch search: feueron led to %s, then %s",
                        landed.rsplit("/", 1)[-1], p.path().rsplit("/", 1)[-1])
            await p.debug_dump("berichtesuche")
            raise AccessDenied()

    async def _run_report_search(self, p: FeueronPages, f: ReportFilter) -> None:
        await self._open_report_search(p)
        await p.submit(S.DBU_SEARCH_DBU, S.DBU_SEARCH_SUBMIT, search_fields(f), S.DBU_SEARCH_DBU)

    async def report_search_options(self) -> SearchOptions:
        async def work(p: FeueronPages) -> SearchOptions:
            await self._open_report_search(p)
            return search_options_from_page(await p.content())
        return await self._cached("berichte-suche", lambda: self._with_page(work))

    async def search_reports(self, f: ReportFilter) -> ReportList:
        """The reports the search finds, newest first; at most MAX_ROWS (`total` says how many)."""
        async def work(p: FeueronPages) -> ReportList:
            await self._run_report_search(p, f)
            try:  # all hits at once (verified); the newest MAX_ROWS are shown
                rows, total = rows_from_json(await p.api(S.DBU_SEARCH_DBU, S.DBU_SEARCH_LIST_PARAMS))
            except ValueError:
                raise FeueronUnavailable("unexpected report list") from None
            if f.feuerwehr:  # only the chosen Feuerwehr's, whatever feueron made of the choice
                rows = [r for r in rows if r.fwk == f.feuerwehr]
                total = len(rows)
            return ReportList(newest_first(rows)[:MAX_ROWS], max(total, len(rows)))
        return await self._with_page(work)

    async def read_report(self, report_id: str, number: str, f: ReportFilter,
                          beginn: dt.datetime | None = None) -> ReportView:
        """One report's pages, read only. `number`, `beginn`: its Berichtsnummer and Beginn from
        the list: a report that opens with others is not shown (the search runs again first).
        The number alone is not enough: each Ortsfeuerwehr counts its own."""
        if not report_id.isdigit() or len(report_id) > 12:
            raise ValueError("report id must be digits")

        async def open_it(p: FeueronPages) -> tuple[tuple[str, str], ...] | None:
            await p.goto(S.DBU_SEARCH_DBU, {"action": "select", "id": report_id})
            if not p.path().endswith(S.DBU_MAIN):
                return None
            fields = fields_from_page(await p.content())
            shown = {k: v for k, v in reversed(fields)}  # the first of each label
            p.last_read = shown.get("Berichtsnummer", "")
            same_time = beginn is None or shown.get("Beginn", "") == f"{de_date(beginn)} {de_time(beginn)}"
            return fields if p.last_read == number and same_time else None

        async def work(p: FeueronPages) -> ReportView | None:
            fields = await open_it(p)
            if fields is None:  # feueron may need its search first (or the list is old)
                await self._run_report_search(p, f)
                fields = await open_it(p)
                if fields is None:
                    return None
            view = ReportView(report_id, fields)
            vehicles = vehicles_from_page(await p.content()) if await tab(p, S.DBU_TAB_FZG, S.DBU_FZG) else None
            if vehicles is not None:
                view = dataclasses.replace(view, vehicles=vehicles)
            else:
                view = with_missing(view, "Fahrzeuge")
            try:
                if not await tab(p, S.DBU_TAB_MANNS, S.DBU_MANNS):
                    raise StepFailed()
                people = await p.grid(S.DBU_MANNS, S.DBU_MANNS_LIST_PARAMS, persons_from_grid, "Personen")
                view = dataclasses.replace(view, persons=tuple(people))
            except StepFailed:
                view = with_missing(view, "Personen")
            if await tab(p, S.DBU_TAB_ABSCHLUSS, S.DBU_ABSCHLUSS):
                view = dataclasses.replace(view, closing=fields_from_page(await p.content()))
            else:
                view = with_missing(view, "Abschluss")
            return view

        async def tab(p: FeueronPages, name: str, target: str) -> bool:
            """To another page of the open report with feueron's tab, as its read-only view does
            (the page's own form, nothing filled in). From the report page that is open; if that
            fails, once more from the report's first page (a tab that did not open leaves
            feueron elsewhere)."""
            here = "/" + p.path().rsplit("/", 1)[-1]
            if here.startswith("/ea-standard-Dbu-"):
                try:
                    await p.submit(here, name, {}, target)
                    return True
                except StepFailed:
                    if here == S.DBU_MAIN:
                        return False
            await p.goto(S.DBU_MAIN)
            if not p.path().endswith(S.DBU_MAIN):
                return False
            try:
                await p.submit(S.DBU_MAIN, name, {}, target)
            except StepFailed:
                return False
            return True

        found = await self._with_page(work)
        if found is None:
            raise NotFound()
        return found

    async def create_report(self, draft: ReportDraft,
                            progress: Progress | None = None) -> ReportResult:
        self._entering = True  # before the lock: nobody queues up behind this job
        try:
            async with self._lock:
                try:
                    await self._working_page()
                    result = await ReportWizard(self._pages, draft, progress).run()
                    if await browser_gone(self._context):  # what is saved stays; the session is over
                        result = dataclasses.replace(result, session_ended=True)
                    return result
                except PlaywrightTimeout:
                    raise FeueronUnavailable("feueron did not respond in time") from None
                except PlaywrightError:
                    raise FeueronUnavailable("feueron page failed") from None
                finally:
                    with contextlib.suppress(PlaywrightError):
                        await self._page.goto("about:blank")
        finally:
            self._entering = False

    async def close(self) -> None:
        async with self._lock:
            try:
                await self._working_page()
                # End the remote session too, so app logout == feueron logout.
                await self._page.goto(
                    self._settings.feueron_base_url + S.LOGOUT_PATH,
                    wait_until="domcontentloaded",
                    timeout=5_000,
                )
            except PlaywrightError:
                log.info("feueron logout request failed; closing context anyway")
            finally:
                with contextlib.suppress(PlaywrightError):  # the browser may be gone
                    await self._context.close()


class PlaywrightFeueronGateway:
    """All sessions share one Chromium. When it dies (out of memory, say) its sessions are lost;
    it is started again at the next login or health check."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._launching = asyncio.Lock()
        self._stopped = False

    async def start(self) -> None:
        self._stopped = False
        self._pw = await async_playwright().start()
        self._browser = await self._launch(self._pw)

    async def _launch(self, pw: Playwright) -> Browser:
        return await pw.chromium.launch(headless=self._settings.headless, timeout=LAUNCH_TIMEOUT_MS)

    async def stop(self) -> None:
        self._stopped = True
        if self._browser:
            with contextlib.suppress(PlaywrightError):
                await self._browser.close()
        if self._pw:
            await self._pw.stop()

    def healthy(self) -> bool:
        """Whether the browser runs: without it nobody can log in."""
        return self._browser is not None and self._browser.is_connected()

    async def recover(self) -> None:
        """Start the browser again if it is gone (one attempt at a time). FeueronUnavailable:
        it doesn't start."""
        async with self._launching:
            if self.healthy():
                return
            if self._pw is None or self._stopped:
                raise FeueronUnavailable("browser not started")
            log.error("the browser is gone, starting it again")
            try:
                self._browser = await self._launch(self._pw)
            except Exception as exc:  # noqa: BLE001 - Playwright's own process may be gone too
                log.warning("browser did not start (%s), restarting Playwright", type(exc).__name__)
                try:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(self._pw.stop(), timeout=5)
                    self._pw = await async_playwright().start()
                    self._browser = await self._launch(self._pw)
                except Exception as exc:  # noqa: BLE001
                    log.error("browser did not start: %s", type(exc).__name__)
                    raise FeueronUnavailable("browser did not start") from None

    async def _new_context(self) -> BrowserContext:
        for _ in range(2):
            if not self.healthy():
                await self.recover()
            browser = self._browser
            if browser is None:
                break
            try:
                return await browser.new_context(
                    locale="de-DE",
                    timezone_id="Europe/Berlin",
                    service_workers="block",
                )
            except PlaywrightError:
                # When Playwright's own helper process dies, is_connected() stays true. So a
                # browser that opens no context counts as gone; the next round starts a new one.
                log.warning("the browser opens no context")
                if self._browser is browser:  # else another login has replaced it already
                    self._browser = None
        raise FeueronUnavailable("browser failed")

    async def login(self, username: str, password: str) -> FeueronSession:
        s = self._settings
        context = await self._new_context()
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

            if S.LOGIN_PATH in page.url and await page.locator(S.SEL_PASS).count() == 0 \
                    and (await page.title()).strip() not in S.EXPIRED_TITLES:
                # A wrong password brings the login form again; this is another page.
                raise _login_incomplete(page)
            if await is_logged_out(page):
                message = ""
                errors = page.locator(S.SEL_LOGIN_ERRORS)
                if await errors.count() > 0:
                    message = (await errors.first.inner_text()).strip()
                raise LoginFailed(message or "login rejected")

            try:
                info = await api_get(context, s, S.API_CONTEXT_INFO)
            except (SessionExpired, AccessDenied):  # neither the login form nor a session
                if await browser_gone(context):
                    raise FeueronUnavailable("browser failed") from None
                raise _login_incomplete(page) from None
            org_id = str(((info or {}).get("organisation") or {}).get("id", ""))
            if not org_id.isdigit():
                raise FeueronUnavailable("no organisation id in context-info")
            # Leave feueron's page: its background polling would otherwise keep
            # the feueron session alive on its own.
            await page.goto("about:blank")
            user_name = " ".join(str((info or {}).get("userRealname") or "").split())[:50]
            return PlaywrightFeueronSession(s, context, page, organisation_id=org_id,
                                            user_name=user_name)
        except PlaywrightTimeout:
            await _close(context)
            # no exception chain: Playwright's call log of fill() contains the typed value
            raise FeueronUnavailable("feueron did not respond in time") from None
        except PlaywrightError:
            # connection refused, DNS, TLS, ... (same reason for dropping the chain)
            await _close(context)
            raise FeueronUnavailable("feueron could not be reached") from None
        except BaseException:
            await _close(context)
            raise


async def _close(context: BrowserContext) -> None:
    with contextlib.suppress(PlaywrightError):  # the browser may be gone
        await context.close()


def _login_incomplete(page: Page) -> LoginIncomplete:
    # only the page's name: its content or query could hold what was typed, and ";jsessionid=..."
    # behind the path would be feueron's session
    path = urlsplit(page.url).path.split(";", 1)[0]
    log.warning("login not finished: feueron led to %s", path.rsplit("/", 1)[-1])
    return LoginIncomplete()
