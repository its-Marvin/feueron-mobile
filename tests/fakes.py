"""In-memory stand-ins for the feueron gateway."""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
from dataclasses import replace

from feueron_mobile.feueron import (
    AccessDenied,
    FeatureNotReady,
    FeueronBusy,
    FeueronUnavailable,
    LoginFailed,
    LoginIncomplete,
    NotFound,
    PersonSummary,
    ReportNotSaved,
    SessionExpired,
)
from feueron_mobile.feueron.berichte import (
    ReportList,
    ReportPerson,
    ReportRow,
    ReportView,
    SearchOptions,
    Table,
)
from feueron_mobile.feueron.dienstbericht import Choice, Member, ReportOptions, ReportResult, Topic
from feueron_mobile.feueron.persons import NO_FILTER, FilterOptions, PersonFilter, PersonSections, detail_from_json
from feueron_mobile.feueron.sections import SECTIONS, section_from_json
from feueron_mobile.feueron.tauglichkeiten import TauglichkeitenData, entries_from_csv, persons_from_json

STAMMDATEN = {
    "id": "1", "titel": "", "vorname": "Max", "nachname": "Mustermann",
    "personalnummer": "00001234", "geburtsdatum": "1990-05-17", "geschlecht": "MALE",
    "erreichbarkeiten": {"mobilPrivat": "0171 1234567", "telefonPrivat": "",
                         "emailPrivat": "max@example.org"},
    "feuerwehr": {"dienstgrad": "Oberfeuerwehrmann", "dienststellung": "Atemschutzgeräteträger",
                  "einsatzfahrer": "UP_TO_7_5_TONS"},
    "organisation": {"id": "10", "name": "Musterdorf",
                     "abteilungen": [{"id": "5", "name": "Einsatzabteilung", "mitgliedSeit": "2008-03-01"}]},
    "adresse": {"strasse": "Hauptstraße", "hausnummer": "1", "plz": "12345", "ort": "Musterdorf"},
    "einstellungsDatum": "2008-03-01", "ausgetretenAm": None,
    "geburtsort": "Musterstadt", "geburtsname": "", "staatsangehoerigkeit": "deutsch",
    "spindNr": "12", "blutgruppe": None, "anzahlKinder": None,
    "lastChanged": {"editorFullName": "Gerätewart", "date": "2026-11-24T08:00:00.000Z"},
}

FILTER_OPTIONS = FilterOptions(
    abteilungen=("Einsatzabteilung", "Jugendfeuerwehr"),
    feuerwehren=(("11", "Musterdorf, OF"), ("12", "Beispielhausen, OF"), ("13", "– Drehleiter")),
    dienststellungen=("Atemschutzbeauftragter",),
    gruppen=("Atemschutz", "JFW und Betreuer/innen"),
    fwks=(("11", "DEF0001A"), ("12", "DEF0001B")),
)
#: Who is in which filter value (person ids), for the fake's filtering.
FILTER_MEMBERS = {"Atemschutz": {"1"}, "Einsatzabteilung": {"1", "2"}, "11": {"1", "2"}, "12": set()}

#: Dienstberichte as feueron's search lists them, and one of them read.
REPORT_ROWS = (
    ReportRow("4711", "2026-17", dt.datetime(2026, 12, 10, 19, 0), "Einsatzabteilung FF", "1. Zug",
              "Übungsdienst", "Technische Hilfe", "Musterdorf, OF", "DEF0001A", locked=True),
    ReportRow("4712", "2026-16", dt.datetime(2026, 12, 3, 18, 30), "Jugendfeuerwehr", "",
              "Jugendarbeit", "Spiele", "Nordheim, OF", "DEF0001B", locked=False),
)
REPORT_VIEW = ReportView(
    "4711",
    fields=(("Organisation", "Musterdorf, OF"), ("Berichtsnummer", "2026-17"),
            ("Beginn", "10.12.2026 19:00"), ("Ende", "10.12.2026 21:00"), ("Dienstart", "Übungsdienst"),
            ("Thema", "Technische Hilfe"),
            ("Bemerkung", "Rettungsschere geübt\nzweite Zeile")),
    vehicles=Table(("Fahrzeug", "Bes.", "Gef.km"), (("MD_HLF - 14-44-1", "1/8", "12"),)),
    persons=(ReportPerson("1", "Mustermann, Max", "Ausbilder/Leiter"),
             ReportPerson("2", "Musterfrau, Erika", "Teilnehmer", "10.12.2026 19:30 - 21:00", True,
                          "Einsatzübung unter Atemschutz")),
    closing=(("Verfasser", "Max Mustermann"),),
)

#: Vehicles of the person filter's Feuerwehren (feuerwehr_vehicles), private ones, trailers and buildings too.
TG_VEHICLES = {"11": (Choice("501", "MD_HLF - 14-44-1"), Choice("502", "MD_MTW - 14-17-1"),
                      Choice("503", "Privatfahrzeug"), Choice("504", "Anhänger Verkehrssicherung"),
                      Choice("505", "Feuerwehrhaus"))}

#: The Einsatzabteilung's people as /api/personen lists them (for the Tauglichkeiten page).
TG_PERSONS = [
    {"id": "1", "vorname": "Max", "nachname": "Mustermann"},
    {"id": "2", "vorname": "Erika", "nachname": "Musterfrau"},
    {"id": "3", "vorname": "Hans", "nachname": "Ohnefurcht"},
]


def tauglichkeiten_csv(today: dt.date) -> bytes:
    """feueron's report "Tauglichkeiten Übersicht" as it sends it (Windows-1252, ";")."""
    def d(days: int) -> str:
        return (today + dt.timedelta(days=days)).strftime("%d.%m.%Y")
    rows = [
        ("Mustermann, Max", "Unterweisung UVV Feuerwehren", d(-100), d(200)),
        ("Mustermann, Max", "Unterweisung Sonder- und Wegerechte nach §§ 35 und 38 StVO", d(-300), d(30)),
        ("Mustermann, Max", "Unterweisung Motorkettensägenführer/-in", d(-800), d(-10)),
        ("Mustermann, Max", "G26.3 - Atemschutz", d(-100), d(300)),
        ("Mustermann, Max", "Unterweisung Atemschutz", d(-200), d(160)),
        ("Mustermann, Max", "jährliche Belastungsübung (AS-ÜS)", d(-200), d(160)),
        ("Mustermann, Max", "Einsatzübung unter Atemschutzt", d(-100), d(260)),
        ("Musterfrau, Erika", "G26.3 - Atemschutz", d(-1200), d(-5)),
        ("Musterfrau, Erika", "E ASG (Eignung) Gruppe 3 (Atemschutzgeräte G3)", d(-5), d(1000)),
        ("Musterfrau, Erika", "Unterweisung Atemschutz", d(-300), d(50)),
        ("Musterfrau, Erika", "jährliche Belastungsübung (AS-ÜS)", d(-100), d(200)),
        ("Musterfrau, Erika", "Einsatz unter Atemschutz", d(-60), d(300)),
        ("Musterfrau, Erika", "Ausbildung in Erster Hilfe", d(-60), ""),
        ("Extern, Fritz", "Unterweisung UVV Feuerwehren", d(-10), d(355)),
        # Hans: a Führungszeugnis without "Bis" more than 3 years old (expired), Einweisungsfahrten
        ("Ohnefurcht, Hans", "Führungszeugnis", d(-1200), ""),
        ("Ohnefurcht, Hans", "Einweisungsfahrt", d(-400), "", "MD_HLF - 14-44-1"),
        ("Ohnefurcht, Hans", "Einweisungsfahrt", d(-300), "", ""),  # no vehicle: counts nowhere
        ("Mustermann, Max", "Einweisungsfahrt", d(-30), "", "md_mtw -  14-17-1"),  # spelt differently
        ("Musterfrau, Erika", "Einweisungsfahrt", d(-90), "", "Altes LF 8"),  # no vehicle of the list
    ]
    lines = ["Pos.;Name;Bezeichnung;Von;Bis;Ort;Auflagen Stichwort"]
    lines += [f"{n};{r[0]};{r[1]};{r[2]};{r[3]};;{r[4] if len(r) > 4 else ''}"
              for n, r in enumerate(rows, 1)]
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


GOOD_USER, GOOD_PASS = "max", "geheim"
OTHER_USER = "erika"  # a second account (same password)


class FakeSession:
    def __init__(self, persons=None, mode="ok"):
        self.persons = persons if persons is not None else [
            PersonSummary("1", "Max Mustermann", "Oberfeuerwehrmann"),
            PersonSummary("2", "Erika Musterfrau", "Löschmeisterin"),
        ]
        self.mode = mode
        self.closed = False
        self.queries: list[str] = []
        self.filters: list[PersonFilter] = []  # filters passed to search_persons
        self.filter_options_mode = ""  # "denied", "unavailable" or "notfound": loading the choices fails
        self.reports: list = []  # drafts passed to create_report
        self.report_outcome = "ok"  # ok | missing | not_saved | unavailable | ended | expired | denied
        self.report_delay = False  # True: create_report waits for report_release
        self.report_release = asyncio.Event()
        self.report_cancelled = False
        self.options_unavailable = False  # True: loading the report choices fails
        self.section_loads = 0
        self.sections_mode = ""  # "denied", "unavailable" or "partial" (one section failed)
        self.on_report_abteilung = None  # called while the choices load (to stage races)
        self.tauglichkeit_calls: list[str] = []  # the Ortsfeuerwehr asked for ("" = the login's)
        self.tauglichkeiten_mode = ""  # "denied", "unavailable" or "notfound"
        self.tg_persons = list(TG_PERSONS)
        self.tg_gruppen = {"Atemschutz": frozenset({"1", "2"})}  # {}: feueron has no such Gruppe
        self.trainee = False  # person 1 is in training: the page offers the Ausbildungsfortschritt
        self.trainee_ausbildungen = True  # the trainee has Ausbildungen (else: no such section)
        self.modules_mode = ""  # "denied", "unavailable" or "notfound": loading the modules fails
        self.feuerwehren = False  # a Samtgemeinde login: vehicles and people per Feuerwehr
        self.fire_loads: list[tuple[str, str]] = []  # ("personen"/"fahrzeuge"/"gruppe", fwk)
        self.fire_mode = ""  # "unavailable": loading one Feuerwehr's people or vehicles fails
        self.fire_delay = 0.0  # seconds loading one Feuerwehr's people takes (feueron's picker is slow)
        self.gruppe_calls: list[tuple[str, str]] = []  # (gruppe, fwk) asked for
        self.module_loads = 0
        self.filter_options = FILTER_OPTIONS  # what person_filter_options gives
        self.vehicle_calls: list[str] = []  # feuerwehr_vehicles: the Feuerwehr asked for
        self.vehicles_mode = ""  # "denied", "unavailable" or "notfound": loading the vehicles fails
        self.berichte_mode = ""  # "denied" or "unavailable": the Dienstbuch search fails
        self.bericht_mode = ""  # "notfound", "denied" or "unavailable": reading one report fails
        self.report_searches: list = []  # filters searched with
        self.report_reads: list[tuple[str, str]] = []  # (id, number) read
        self.report_beginn: list = []  # the Beginn each was asked for with
        self.report_rows = REPORT_ROWS  # what search_reports finds
        self.entering = False  # like the client: a report is being entered, its page is taken
        self.cached_choices = False  # like the client: the choices come from its cache, without feueron
        self.alive_checks = 0

    def _need_page(self) -> None:
        if self.entering:
            raise FeueronBusy()

    async def check_alive(self) -> None:
        self.alive_checks += 1
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "unreachable":
            raise FeueronUnavailable("down")

    async def search_persons(self, query: str, filters: PersonFilter = NO_FILTER):
        self.queries.append(query)
        self.filters.append(filters)
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "not_ready":
            raise FeatureNotReady()
        q = query.lower()
        found = [p for p in self.persons if q in p.name.lower()]
        for value in (filters.abteilung, filters.feuerwehr, filters.dienststellung, filters.gruppe):
            if value:
                found = [p for p in found if p.id in FILTER_MEMBERS.get(value, set())]
        return found

    async def person_filter_options(self):
        if self.mode == "expired" and not self.cached_choices:
            raise SessionExpired()
        if self.filter_options_mode == "denied":
            raise AccessDenied()
        if self.filter_options_mode == "unavailable":
            raise FeueronUnavailable()
        if self.filter_options_mode == "notfound":
            raise NotFound()
        return self.filter_options

    async def get_person(self, person_id: str):
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "denied":
            raise AccessDenied()
        if person_id != "1":
            raise NotFound()
        return detail_from_json(STAMMDATEN)

    async def get_person_sections(self, person_id: str):
        self.section_loads += 1
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "denied" or self.sections_mode == "denied":
            raise AccessDenied()
        if self.sections_mode == "unavailable":
            raise FeueronUnavailable()
        if person_id != "1":
            raise NotFound()
        data = dict(SECTION_DATA)
        if self.trainee and self.trainee_ausbildungen:
            data["ausbildungen"] = TRAINEE_AUSBILDUNGEN
        sections = tuple(section_from_json(d, data.get(d.endpoint, []), FIXTURE_TODAY) for d in SECTIONS)
        failed = ("Ausweise",) if self.sections_mode == "partial" else ()
        shown = tuple(x for x in sections if x.entries)
        # like the client: the Ausbildungen, or the last section before them
        before = [d.endpoint for d in SECTIONS][:[d.endpoint for d in SECTIONS].index("ausbildungen") + 1]
        after = [x.anchor for x in shown if x.defn.endpoint in before]
        return PersonSections(sections=shown, failed=failed, in_training=self.trainee,
                              progress_after=after[-1] if after else "")

    async def get_person_modules(self, person_id: str):
        from feueron_mobile.feueron.ausbildung import basic_levels, progress_from_json
        self.module_loads += 1
        if self.mode == "expired":
            raise SessionExpired()
        if self.modules_mode == "denied":
            raise AccessDenied()
        if self.modules_mode == "unavailable":
            raise FeueronUnavailable()
        if self.modules_mode == "notfound" or person_id != "1":
            raise NotFound()
        # like the client: the levels the person has passed (the trainee: QS1)
        return progress_from_json(MODULES_JSON, basic_levels(TRAINEE_AUSBILDUNGEN) or set())

    async def tauglichkeiten(self, feuerwehr: str = ""):
        from feueron_mobile import localtime
        self.tauglichkeit_calls.append(feuerwehr)
        if self.mode == "expired":
            raise SessionExpired()
        self._need_page()
        if self.tauglichkeiten_mode == "denied":
            raise AccessDenied()
        if self.tauglichkeiten_mode == "unavailable":
            raise FeueronUnavailable()
        if self.tauglichkeiten_mode == "notfound":
            raise NotFound()
        entries, names = entries_from_csv(tauglichkeiten_csv(localtime.today()))
        return TauglichkeitenData(persons_from_json([self.tg_persons]), entries, names, self.tg_gruppen)

    async def report_options(self):
        if self.options_unavailable:
            raise FeueronUnavailable()
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "denied":
            raise AccessDenied()
        if self.feuerwehren:  # like the client: no vehicles until a Feuerwehr is opened
            return replace(REPORT_OPTIONS, vehicles=(), feuerwehren=FIRE_CHOICES)
        return REPORT_OPTIONS

    async def report_abteilung(self, abteilung: str):
        if self.on_report_abteilung:
            self.on_report_abteilung()
        return REPORT_TOPICS.get(abteilung, ()), () if self.feuerwehren else REPORT_MEMBERS.get(abteilung, ())

    async def report_gruppe(self, gruppe: str, fwk: str = ""):
        self.gruppe_calls.append((gruppe, fwk))
        if fwk:
            self.fire_loads.append(("gruppe", fwk))
            return FIRE_GRUPPEN.get((fwk, gruppe), ())
        return REPORT_GRUPPEN.get(gruppe, ())

    def _fire(self, kind: str, fwk: str) -> None:
        if self.mode == "expired":
            raise SessionExpired()
        if fwk not in {c.value for c in FIRE_CHOICES}:
            raise NotFound()
        if self.fire_mode == "unavailable":
            raise FeueronUnavailable()
        self.fire_loads.append((kind, fwk))

    async def report_members(self, abteilung: str, fwk: str):
        self._fire("personen", fwk)
        if self.fire_delay:
            await asyncio.sleep(self.fire_delay)
        return FIRE_MEMBERS.get((fwk, abteilung), ())

    async def report_vehicles(self, fwk: str):
        self._fire("fahrzeuge", fwk)
        return FIRE_VEHICLES.get(fwk, ())

    async def feuerwehr_vehicles(self, feuerwehr: str = ""):
        self.vehicle_calls.append(feuerwehr)
        if self.cached_choices and not feuerwehr and self.filter_options.feuerwehren:
            raise NotFound()
        if self.mode == "expired":
            raise SessionExpired()
        self._need_page()
        if self.vehicles_mode == "denied":
            raise AccessDenied()
        if self.vehicles_mode == "unavailable":
            raise FeueronUnavailable()
        if self.vehicles_mode == "notfound":
            raise NotFound()
        if not feuerwehr:
            if self.filter_options.feuerwehren:  # like the client: a Samtgemeinde has no vehicles
                raise NotFound()
            return REPORT_OPTIONS.vehicles
        return TG_VEHICLES.get(feuerwehr, ())

    async def report_search_options(self):
        if not self.cached_choices:
            if self.mode == "expired":
                raise SessionExpired()
            self._need_page()
        if self.berichte_mode == "denied":
            raise AccessDenied()
        if self.berichte_mode == "unavailable":
            raise FeueronUnavailable()
        return SearchOptions(("Einsatzabteilung FF", "Jugendfeuerwehr", "Altersabteilung, Ehrenabteilung"))

    async def search_reports(self, f):
        self.report_searches.append(f)
        self._need_page()
        if self.berichte_mode == "search_unavailable":
            raise FeueronUnavailable()
        if f.abteilung == "Altersabteilung, Ehrenabteilung":  # more than the app shows
            return ReportList(REPORT_ROWS, 300)
        rows = [r for r in self.report_rows if (not f.abteilung or r.abteilung == f.abteilung)
                and (not f.status or r.locked == (f.status == "gesperrt"))
                and (not f.feuerwehr or r.fwk == f.feuerwehr)]
        return ReportList(tuple(rows), len(rows))

    async def read_report(self, report_id, number, f, beginn=None):
        self.report_reads.append((report_id, number))
        self.report_beginn.append(beginn)
        self._need_page()
        if self.bericht_mode == "notfound" or report_id != "4711" or number != "2026-17":
            raise NotFound()
        if self.bericht_mode == "denied":
            raise AccessDenied()
        if self.bericht_mode == "unavailable":
            raise FeueronUnavailable()
        if self.bericht_mode == "empty":  # read, but nothing entered
            return dataclasses.replace(REPORT_VIEW, vehicles=Table((), ()), persons=())
        if self.bericht_mode == "unreadable":  # those pages did not open
            return dataclasses.replace(REPORT_VIEW, vehicles=Table((), ()), persons=(),
                                       missing=("Fahrzeuge", "Personen"))
        return REPORT_VIEW

    async def create_report(self, draft, progress=None):
        self.reports.append(draft)
        self.entering = True
        try:
            return await self._create_report(progress)
        finally:
            self.entering = False

    async def _create_report(self, progress):
        if progress:
            progress("Bericht wird angelegt", 0, 3)
        if self.report_delay:  # lets tests see the progress page
            try:
                await self.report_release.wait()
            except asyncio.CancelledError:
                self.report_cancelled = True
                raise
        if self.report_outcome == "expired":
            raise SessionExpired()
        if self.report_outcome == "denied":
            raise AccessDenied()
        if self.report_outcome == "not_saved":
            raise ReportNotSaved("Beginn fehlt")
        if self.report_outcome == "unavailable":
            raise FeueronUnavailable("timeout")
        if self.report_outcome == "missing":
            return ReportResult("2026-42", ("Personen", "Abschluss"))
        if self.report_outcome == "ended":
            return ReportResult("2026-42", ("Abschluss",), session_ended=True)
        return ReportResult("2026-42")

    async def close(self) -> None:
        self.closed = True


class FakeGateway:
    def __init__(self):
        self.sessions: list[FakeSession] = []
        self.next_mode = "ok"
        self.next_persons = None
        self.next_sections_mode = ""
        self.next_trainee = False
        self.next_feuerwehren = False
        self.started = self.stopped = False
        self.login_calls = 0
        self.delay = 0.0  # seconds a login takes, to test concurrent requests
        self.unavailable = False
        self.incomplete = False  # feueron shows another page than its start page after the login
        self.browser_runs = self.browser_starts = True
        self.recoveries = 0

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    def healthy(self) -> bool:
        return self.browser_runs

    async def recover(self) -> None:
        self.recoveries += 1
        if self.browser_starts:
            self.browser_runs = True
        else:
            raise FeueronUnavailable("browser did not start")

    async def login(self, username: str, password: str) -> FakeSession:
        self.login_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.unavailable:
            raise FeueronUnavailable("feueron could not be reached")
        if self.incomplete:
            raise LoginIncomplete()
        if username.casefold() not in (GOOD_USER, OTHER_USER) or password != GOOD_PASS:
            raise LoginFailed("Benutzername oder Passwort falsch")
        s = FakeSession(self.next_persons, self.next_mode)
        s.sections_mode = self.next_sections_mode
        s.trainee = self.next_trainee
        s.feuerwehren = self.next_feuerwehren
        self.sessions.append(s)
        return s

# the fixture dates below are fixed, so they are evaluated on a fixed day as well
FIXTURE_TODAY = dt.date(2026, 12, 13)

SECTION_DATA = {
    "dienstgrade": [{"id": "1", "bezeichnung": "Oberfeuerwehrmann", "von": "2015-01-01", "bis": None},
                    {"id": "2", "bezeichnung": "Feuerwehrmann", "von": "2008-03-01", "bis": "2014-12-31"},
                    {"id": "7", "bezeichnung": "Hauptfeuerwehrmann", "von": "2027-03-01", "bis": None}],
    "fahrerlaubnisse": [{"id": "6", "bezeichnung": "CE", "von": "2012-04-02", "bis": None,
                         "fuehrerscheinnummer": "X12AB34CD56"}],
    "tauglichkeiten": [{"id": "4", "bezeichnung": "G26.3 - Atemschutz", "von": "2022-06-30", "bis": "2025-06-30"},
                       {"id": "8", "bezeichnung": "Unterweisung", "von": "2026-02-01", "bis": "2027-02-01"},
                       {"id": "5", "bezeichnung": "G25 - Fahr-, Steuer- und Überwachungstätigkeiten",
                        "von": "2015-01-01", "bis": "2020-01-01"}],
    "abzeichen": [{"id": "3", "bezeichnung": "Leistungsabzeichen Stufe 2", "vergebenAm": "2019-06-15",
                   "ort": "Musterdorf"}],
}

def _unit(art: str, minutes: int, day: str) -> dict:
    return {"id": f"u{art}{minutes}{day}", "art": art, "erbrachteDauerInMinuten": minutes, "ort": "Musterdorf",
            "ausgebildetDurch": "Ausbilder", "erreichtAm": day, "bemerkung": None,
            "organisation": {"id": "10", "name": "Musterdorf"},
            "source": {"id": "1", "type": "DIENSTBUCH", "bezeichnung": "Dienst"}}


def _module(name: str, stage: str, status: str, required: tuple[int, int, int], units: list[dict],
            reached: str = "") -> dict:
    return {"id": name[:9], "zweitOrganisation": None, "bezeichnung": name, "status": status,
            "statusErreichtAm": reached, "geforderteLerneinheitenTheorieInMinuten": required[0],
            "geforderteLerneinheitenPraxisInMinuten": required[1],
            "geforderteLerneinheitenKatSInMinuten": required[2], "erbrachteLerneinheiten": units,
            "bemerkung": None, "qualifikationsstufe": {"id": stage[6:9], "name": stage},
            "ausgebildetDurch": None}


QS1, QS2, QSE = "MGA - QS1 - Einsatzfähigkeit", "MGA - QS2 - Truppmitglied", "MGA - Ergänzungsmodule"
#: /api/personen/{id}/ausbildungsmodule of a trainee (shape as feueron answers, 2026-12-21)
MODULES_JSON = [
    _module("MGA - 9.2 Einsatzübung", QS2, "IN_ARBEIT", (45, 180, 135),
            [_unit("PRAXIS", 200, "2026-10-01"), _unit("KATS", 75, "2026-10-08")]),
    _module("MGA - 4.10 Testmodul", QS1, "IN_ARBEIT", (45, 90, 0), [_unit("THEORIE", 60, "2026-11-02")]),
    _module("MGA - 4.4 Rettungsgeräte - Knoten und Stiche", QS1, "ABSOLVIERT", (0, 90, 0),
            [_unit("PRAXIS", 90, "2026-09-01")], reached="2026-09-01"),
    _module("MGA - 4.2 Löschgeräte, Schläuche, Armaturen", QS1, "IN_ARBEIT", (45, 45, 0),
            [_unit("THEORIE", 45, "2026-08-01"), _unit("PRAXIS", 60, "2026-08-08")]),
    _module("MGA - E05 Kartenkunde - Geodaten für die Feuerwehr", QSE, "ABSOLVIERT", (45, 45, 0),
            [_unit("THEORIE", 45, "2026-05-01"), _unit("PRAXIS", 45, "2026-05-01")], reached="2026-05-02"),
]

TRAINEE_AUSBILDUNGEN = [{"id": "9", "status": "BESTANDEN", "statusAusLehrgang": "Bestanden (Gemeinde)",
                         "lehrgang": {"bezeichnung": "Qualifikationsstufe Einsatzfähigkeit", "bezeichnungKurz": "QS1",
                                      "von": "2026-03-01", "bis": "2026-04-30"}}]

REPORT_OPTIONS = ReportOptions(
    fwk="DEF0001", organisation="Musterdorf, OF",
    abteilungen=(Choice("Einsatzabteilung FF", "Einsatzabteilung FF"),
                 Choice("Musikzug", "Musikzug"),
                 Choice("Besondere Abteilung", "Besondere Abteilung"),
                 Choice("Jugendfeuerwehr", "Jugendfeuerwehr")),
    abteilung="Einsatzabteilung FF",
    arten=(Choice("Praxis", "Praxis"), Choice("Theorie", "Theorie")),
    module=(Choice("1", "MGA - 1.1 Organisation der Feuerwehr"), Choice("13", "MGA - 5.1 Erste Hilfe")),
    lerneinheiten=(Choice("THEORIE", "Theorie"), Choice("PRAXIS", "Praxis")),
    vehicles=(Choice("501", "MD_HLF - 14-44-1"), Choice("502", "MD_MTW - 14-17-1")),
    places=(Choice("900", "Feuerwehrhaus Musterdorf (Musterdorf, OF)"),),
    verfasser="Max Mustermann",
)
REPORT_TOPICS = {
    "Einsatzabteilung FF": (Topic("Übungsdienst", "Modulare Grundlagenausbildung"),
                            Topic("Einsatzübung", "Technische Hilfeleistung")),
    "Jugendfeuerwehr": (Topic("Sport", "(DJF-Statistik)"),),
}
#: A Samtgemeinde login: the Feuerwehren of feueron's chooser (value: fwk)
FIRE_CHOICES = (Choice("DEF0001A", "Nordheim, OF"), Choice("DEF0001B", "Südheim, OF"),
                Choice("DEF0001", "Musterdorf, Samtgemeinde"))
FIRE_MEMBERS = {
    ("DEF0001A", "Einsatzabteilung FF"): (Member("61", "Nora", "Nord"), Member("12", "Erika", "Musterfrau")),
    ("DEF0001B", "Einsatzabteilung FF"): (Member("71", "Sven", "Süd"), Member("12", "Erika", "Musterfrau")),
    ("DEF0001A", "Jugendfeuerwehr"): (Member("81", "Jana", "Jung"),),
    ("DEF0001B", "Musikzug"): (Member("91", "Tom", "Tuba"),),
}
FIRE_GRUPPEN = {("DEF0001A", "JFW und Betreuer/innen"): (Member("82", "Wolf", "Wart"), Member("81", "Jana", "Jung"))}
FIRE_VEHICLES = {"DEF0001A": (Choice("601", "NH_LF - 14-42-1"),), "DEF0001B": (Choice("701", "SH_TSF - 14-47-1"),)}

REPORT_MEMBERS = {
    "Einsatzabteilung FF": (Member("11", "Max", "Mustermann"), Member("12", "Erika", "Musterfrau")),
    "Jugendfeuerwehr": (Member("21", "Lena", "Jung"), Member("22", "Tim", "Trainer")),
    "Musikzug": (Member("31", "Paul", "Posaune"), Member("12", "Erika", "Musterfrau")),
    "Besondere Abteilung": (Member("31", "Paul", "Posaune"), Member("51", "Bernd", "Besonders")),
}
REPORT_GRUPPEN = {
    # Jugendwart from the Einsatzabteilung, and a member already in the Jugendfeuerwehr list
    "JFW und Betreuer/innen": (Member("41", "Jan", "Jugendwart"), Member("21", "Lena", "Jung")),
}
