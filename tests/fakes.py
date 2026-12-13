"""In-memory stand-ins for the feueron gateway."""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt

from feueron_mobile.feueron import (
    AccessDenied,
    FeatureNotReady,
    FeueronUnavailable,
    LoginFailed,
    NotFound,
    PersonSummary,
    SessionExpired,
)
from feueron_mobile.feueron.persons import detail_from_json
from feueron_mobile.feueron.sections import SECTIONS, section_from_json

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

GOOD_USER, GOOD_PASS = "max", "geheim"


class FakeSession:
    def __init__(self, persons=None, mode="ok"):
        self.persons = persons if persons is not None else [
            PersonSummary("1", "Max Mustermann", "Oberfeuerwehrmann"),
            PersonSummary("2", "Erika Musterfrau", "Löschmeisterin"),
        ]
        self.mode = mode
        self.closed = False
        self.queries: list[str] = []

    async def check_alive(self) -> None:
        if self.mode == "expired":
            raise SessionExpired()

    async def search_persons(self, query: str):
        self.queries.append(query)
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "not_ready":
            raise FeatureNotReady()
        q = query.lower()
        return [p for p in self.persons if q in p.name.lower()]

    async def get_person(self, person_id: str):
        if self.mode == "expired":
            raise SessionExpired()
        if self.mode == "denied":
            raise AccessDenied()
        if person_id != "1":
            raise NotFound()
        sections = tuple(section_from_json(d, SECTION_DATA.get(d.endpoint, []), FIXTURE_TODAY)
                         for d in SECTIONS)
        return dataclasses.replace(detail_from_json(STAMMDATEN),
                                   sections=tuple(x for x in sections if x.entries))

    async def close(self) -> None:
        self.closed = True


class FakeGateway:
    def __init__(self):
        self.sessions: list[FakeSession] = []
        self.next_mode = "ok"
        self.next_persons = None
        self.started = self.stopped = False
        self.login_calls = 0
        self.delay = 0.0  # seconds a login takes, to test concurrent requests
        self.unavailable = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def login(self, username: str, password: str) -> FakeSession:
        self.login_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.unavailable:
            raise FeueronUnavailable("feueron could not be reached")
        if (username, password) != (GOOD_USER, GOOD_PASS):
            raise LoginFailed("Benutzername oder Passwort falsch")
        s = FakeSession(self.next_persons, self.next_mode)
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
