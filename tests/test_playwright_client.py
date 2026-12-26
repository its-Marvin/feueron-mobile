"""Drives the real Playwright gateway against a local imitation of feueron's login page.

Skipped automatically when Chromium for Playwright is not installed.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.async_api import Error as PlaywrightError

from feueron_mobile.config import Settings
from feueron_mobile.feueron import LoginFailed, LoginIncomplete, PlaywrightFeueronGateway, SessionExpired
from feueron_mobile.feueron.client import _login_incomplete
from feueron_mobile.feueron.errors import AccessDenied, FeueronUnavailable, NotFound
from feueron_mobile.feueron.persons import PersonFilter

from .fakes import MODULES_JSON, STAMMDATEN

ORGS = ["Achim, Stadt", "Musterstadt, FF", "Zeven, Stadt"]
PEOPLE = [
    {"id": "1", "vorname": "Max", "nachname": "Müller", "personalnummer": "1",
     "organisation": {"id": "10", "name": "Musterdorf"}},
    {"id": "2", "vorname": "Erika", "nachname": "Mueller", "personalnummer": "2",
     "organisation": {"id": "10", "name": "Musterdorf"}},
]

#: "Tauglichkeiten Übersicht" as feueron sends it: Windows-1252 although it says UTF-8.
REPORT_CSV = ("Pos.;Name;Bezeichnung;Von;Bis;Ort;Auflagen Stichwort\r\n"
              "1;Müller, Max;Unterweisung Atemschutz;01.01.2026;31.12.2099;;\r\n"
              "2;Mueller, Erika;G26.3 - Atemschutz;01.01.2020;01.01.2021;;\r\n").encode("cp1252")

LOGIN_HTML = """<!DOCTYPE html><html><body>
<form name="loginForm" method="post" action="/feueron/login.do">
  <div id="selectedOrganisationIndex"></div>
  <select name="selectedOrganisationIndex" style="display:none">{options}</select>
  <input type="text" name="zmsLoginName">
  <input type="password" name="zmsLoginPassword">
  <input type="submit" id="loginButton" value="Anmelden">
  <div class="login-new-formerrors">{error}</div>
</form></body></html>"""


class FakeFeueron(BaseHTTPRequestHandler):
    posts: list[dict] = []
    api_calls: list[str] = []
    logged_in = False
    api_html: str | None = None  # answer every API call with this HTML page
    ausweise_fails = True  # one section of person 1 fails (feueron error)
    polling = False  # the start page polls in the background, like feueron's own pages
    forward = ""  # "script"/"meta": a login is answered on login.do, which moves on by itself
    #: a login ends on another page: "login" (on login.do), "page" (elsewhere, no session yet)
    password_page = ""
    status_of: dict[str, int] = {}  # API path -> an error status to answer it with
    reports: list[dict] = []  # bodies of POST /api/person-reports (with the CSRF header seen)
    report_answer: tuple[int, str, bytes] | None = None  # (status, content type, body) instead of the CSV
    extra_ausbildungen: list[dict] = []  # more Ausbildungen of person 2

    def log_message(self, *args):  # silence
        pass

    def _html(self, body: str, status: int = 200):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _login_page(self, error=""):
        options = "".join(f'<option value="{i}">{o}</option>' for i, o in enumerate(ORGS))
        self._html(LOGIN_HTML.format(options=options, error=error))

    def _json(self, obj, status: int = 200):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _api(self, path: str, query: dict):
        FakeFeueron.api_calls.append(self.path)
        if FakeFeueron.api_html is not None:
            return self._html(FakeFeueron.api_html)
        if not FakeFeueron.logged_in:
            return self._json({"error": "unauthorized"}, 401)
        if path in FakeFeueron.status_of:
            return self._json({}, FakeFeueron.status_of[path])
        if path == "/feueron/api/context-info":
            return self._json({"userId": "1", "organisation": {"id": "10", "name": "Musterdorf"}})
        if path == "/feueron/api/personen":
            if query.get("organisationId") not in ("10", "11"):
                return self._json([], 400)
            term = query.get("search", "").lower()  # literal match, like feueron
            found = [p for p in PEOPLE if term in f"{p['vorname']} {p['nachname']}".lower()]
            if query.get("organisationId") == "11":  # one Ortsfeuerwehr below the login's
                found = [p for p in found if p["id"] == "2"]
            if query.get("gruppe"):  # exact names, like feueron
                found = [p for p in found if query["gruppe"] == "Atemschutz" and p["id"] == "1"]
            return self._json(found)
        if path == "/feueron/api/personen/abteilungen-values":
            return self._json([{"type": "SONSTIGES", "name": "Einsatzabteilung"}])
        if path == "/feueron/api/personen/dienststellungen-used-values":
            return self._json(["Zugführer"])
        if path == "/feueron/api/personen/gruppen-used-values":
            return self._json(["Atemschutz"])
        if path == "/feueron/api/organisationen-tree":
            if query.get("fromOrganisationIdAndBelow") != "10":
                return self._json({}, 400)
            return self._json({"children": [{"organisationId": "10", "bezeichnung": "Musterdorf",
                                             "selectable": True, "children": [
                {"organisationId": "11", "bezeichnung": "Musterdorf-Nord, OF", "selectable": True,
                 "legacyFwk": "DEF0001A", "children": []},
                {"organisationId": "12", "bezeichnung": "Musterdorf-Süd, OF", "selectable": True,
                 "legacyFwk": "DEF0009", "children": []},
                {"organisationId": "13", "bezeichnung": "Ohne Code", "selectable": True,
                 "legacyFwk": "DEF 0001*", "children": []}]}]})
        if path == "/feueron/api/personen/1/stammdaten":
            return self._json(STAMMDATEN)
        if path == "/feueron/api/personen/1/abzeichen":
            return self._json([{"id": "7", "bezeichnung": "Leistungsabzeichen", "vergebenAm": "2019-06-15"}])
        if path == "/feueron/api/personen/1/ehrungen":
            return self._json({}, 403)  # not permitted -> section silently omitted
        if path == "/feueron/api/personen/1/ausweise" and FakeFeueron.ausweise_fails:
            return self._json({}, 500)  # feueron error -> listed as not loaded
        if path == "/feueron/api/personen/2/abteilungen":  # a trainee of the Einsatzabteilung
            return self._json([{"id": "1", "abteilung": "Einsatzabteilung", "von": "2024-01-01", "bis": None},
                               {"id": "2", "abteilung": "Jugendfeuerwehr", "von": "2018-01-01",
                                "bis": "2023-12-31"}])
        if path == "/feueron/api/personen/2/ausbildungen":
            return self._json([{"id": "1", "status": "BESTANDEN", "lehrgang": {
                "bezeichnung": "Sprechfunker Digitalfunk", "bezeichnungKurz": "SF-D",
                "von": "2025-03-01", "bis": "2025-03-02"}}] + FakeFeueron.extra_ausbildungen)
        if path == "/feueron/api/personen/2/ausbildungsmodule":
            return self._json(MODULES_JSON)
        if path.startswith(("/feueron/api/personen/1/", "/feueron/api/personen/2/",
                            "/feueron/api/personen/3/")) and not path.endswith("/stammdaten"):
            return self._json([])
        if path == "/feueron/api/personen/3/stammdaten":
            return self._json({}, 403)
        return self._json({}, 404)

    def do_GET(self):
        path, _, qs = self.path.partition("?")
        if path.startswith("/feueron/api/"):
            return self._api(path, dict(urllib.parse.parse_qsl(qs)))
        if path == "/feueron/modul-switch.do" and FakeFeueron.logged_in:
            self.send_response(302)
            self.send_header("Location", "/feueron/personalverwaltung.do")
            self.end_headers()
            return None
        if path == "/feueron/personalverwaltung.do" and FakeFeueron.logged_in:
            # like CSRFGuard's script: every XMLHttpRequest of the page carries the token
            return self._html("<html><head><title>FeuerON</title><script>"
                              "const send = XMLHttpRequest.prototype.send;"
                              "XMLHttpRequest.prototype.send = function (b) {"
                              "  this.setRequestHeader('OWASP-CSRFTOKEN', 'TOKEN-1'); return send.call(this, b); };"
                              "</script></head><body>Personal</body></html>")
        if path == "/feueron/start.do":
            if FakeFeueron.logged_in:
                poll = ("<script>setInterval(() => fetch('/feueron/api/context-info'), 100)</script>"
                        if FakeFeueron.polling else "")
                self._html(f"<html><head><title>FeuerON</title></head><body>Willkommen{poll}</body></html>")
            else:  # like real feueron: HTTP 200 "Timeout" page, no redirect
                self._html('<html><head><title>Timeout</title></head>'
                           '<body><a href="/feueron/login.do">Login</a></body></html>')
        elif path == "/feueron/passwort.do":
            self._html("<html><head><title>FeuerON</title></head><body>Neues Passwort</body></html>")
        elif path == "/feueron/logout.do":
            FakeFeueron.logged_in = False
            self._login_page()
        else:
            self._login_page()

    def _report(self, body: bytes):
        if not FakeFeueron.logged_in:
            return self._html('<html><head><title>Timeout</title></head><body></body></html>')
        FakeFeueron.reports.append({"body": json.loads(body),
                                    "token": self.headers.get("OWASP-CSRFTOKEN"),
                                    "type": self.headers.get("Content-Type")})
        if self.headers.get("OWASP-CSRFTOKEN") != "TOKEN-1":
            return self._json({}, 403)
        status, ctype, data = FakeFeueron.report_answer or (201, "text/csv;charset=UTF-8", REPORT_CSV)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        return None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if self.path == "/feueron/api/person-reports":
            return self._report(self.rfile.read(length))
        form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode()))
        FakeFeueron.posts.append(form)
        if form.get("zmsLoginName") == "max" and form.get("zmsLoginPassword") == "geheim" \
                and form.get("selectedOrganisationIndex") == "1":
            if FakeFeueron.password_page:  # made up: feueron's own page was not recorded yet
                page = "<html><head><title>FeuerON</title></head><body><input type=password name=neu></body></html>"
                if FakeFeueron.password_page == "login":
                    return self._html(page)
                self.send_response(302)
                self.send_header("Location", "/feueron/passwort.do")
                self.end_headers()
                return None
            FakeFeueron.logged_in = True
            if FakeFeueron.forward == "script":
                return self._html("<html><body><script>setTimeout(() => "
                                  "location.href = '/feueron/start.do', 300)</script></body></html>")
            if FakeFeueron.forward == "meta":
                return self._html('<html><head><meta http-equiv="refresh" content="0; url=/feueron/start.do">'
                                  "</head><body></body></html>")
            self.send_response(302)
            self.send_header("Location", "/feueron/start.do")
            self.end_headers()
        else:
            self._login_page("Benutzername oder Passwort falsch")


@pytest.fixture(scope="module")
def fake_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeFeueron)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/feueron"
    server.shutdown()


def _settings(base, org="Musterstadt, FF"):
    return Settings(feueron_base_url=base, feueron_organisation=org, browser_timeout_ms=5000)


async def _with_gateway(settings, fn):
    gw = PlaywrightFeueronGateway(settings)
    try:
        await gw.start()
    except PlaywrightError as exc:
        # only a missing browser on a developer machine is a reason to skip; CI installs it
        if "Executable doesn't exist" in str(exc) and not os.environ.get("CI"):
            await gw.stop()
            pytest.skip("Playwright Chromium not installed (playwright install chromium)")
        raise
    try:
        return await fn(gw)
    finally:
        await gw.stop()


def test_login_selects_org_and_detects_success_and_expiry(fake_server):
    FakeFeueron.posts.clear()

    async def run(gw):
        session = await gw.login("max", "geheim")
        await session.check_alive()
        assert FakeFeueron.posts[-1]["selectedOrganisationIndex"] == "1"
        FakeFeueron.logged_in = False  # remote session ends
        with pytest.raises(SessionExpired):
            await session.check_alive()
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_search_and_detail_via_api(fake_server):
    FakeFeueron.api_calls.clear()

    async def run(gw):
        session = await gw.login("max", "geheim")
        # Umlaut variants find both spellings although the server matches literally.
        found = await session.search_persons("mueller")
        assert sorted(p.name for p in found) == ["Erika Mueller", "Max Müller"]
        assert [p.name for p in await session.search_persons("max müller")] == ["Max Müller"]
        person = await session.get_person("1")
        assert person.name == "Max Mustermann"
        parts = await session.get_person_sections("1")
        assert [s.title for s in parts.sections] == ["Abzeichen / Nachweise"]
        assert parts.sections[0].entries[0].when == "15.06.2019"
        assert parts.failed == ("Ausweise",)
        with pytest.raises(NotFound):
            await session.get_person("../context-info")
        with pytest.raises(NotFound):
            await session.get_person_sections("../context-info")
        with pytest.raises(NotFound):
            await session.get_person("99")
        from feueron_mobile.feueron import AccessDenied
        with pytest.raises(AccessDenied):
            await session.get_person("3")
        FakeFeueron.logged_in = False  # remote session ends -> API answers 401
        with pytest.raises(SessionExpired):
            await session.search_persons("max")
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))
    assert not any(".." in c for c in FakeFeueron.api_calls)


def test_person_filters_via_api(fake_server):
    FakeFeueron.api_calls.clear()

    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.person_filter_options()
        assert options.abteilungen == ("Einsatzabteilung",) and options.gruppen == ("Atemschutz",)
        assert options.feuerwehren == (("11", "Musterdorf-Nord, OF"), ("12", "Musterdorf-Süd, OF"),
                                       ("13", "Ohne Code"))
        # their codes for feueron's old pages; one that isn't a plain code is left out
        assert options.fwks == (("11", "DEF0001A"), ("12", "DEF0009"))
        calls = len(FakeFeueron.api_calls)
        assert await session.person_filter_options() == options  # kept for a while
        assert len(FakeFeueron.api_calls) == calls
        # a filter without a name: one request with the filter, everyone who matches
        found = await session.search_persons("", PersonFilter(gruppe="Atemschutz"))
        assert [p.name for p in found] == ["Max Müller"]
        last = urllib.parse.urlsplit(FakeFeueron.api_calls[-1])
        assert dict(urllib.parse.parse_qsl(last.query)) == {"organisationId": "10", "gruppe": "Atemschutz"}
        # an Ortsfeuerwehr is the organisation; a name goes along with every spelling
        found = await session.search_persons("mueller", PersonFilter(feuerwehr="11"))
        assert [p.name for p in found] == ["Erika Mueller"]
        assert all("organisationId=11" in c for c in FakeFeueron.api_calls[-2:])
        calls = len(FakeFeueron.api_calls)
        assert await session.search_persons("") == []  # neither: no request
        assert len(FakeFeueron.api_calls) == calls
        with pytest.raises(ValueError):
            await session.search_persons("", PersonFilter(feuerwehr="1/../2"))
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


@pytest.mark.parametrize("status", [403, 404])
def test_a_choice_list_that_fails_hides_only_its_own_filter(fake_server, status):
    FakeFeueron.status_of = {"/feueron/api/personen/gruppen-used-values": status}

    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.person_filter_options()
        assert options.gruppen == () and options.abteilungen == ("Einsatzabteilung",)
        assert options.feuerwehren[0] == ("11", "Musterdorf-Nord, OF")
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.status_of = {}


def test_an_outage_while_loading_the_choices_is_not_kept(fake_server):
    FakeFeueron.status_of = {"/feueron/api/personen/gruppen-used-values": 503}

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(FeueronUnavailable):
            await session.person_filter_options()
        FakeFeueron.status_of = {}  # feueron is back: the next page loads them
        assert (await session.person_filter_options()).gruppen == ("Atemschutz",)
        FakeFeueron.status_of = {"/feueron/api/organisationen-tree": 503}
        assert (await session.person_filter_options()).gruppen == ("Atemschutz",)  # now kept
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.status_of = {}


def test_an_ended_session_while_loading_the_choices_ends_it(fake_server):
    FakeFeueron.status_of = {"/feueron/api/personen/abteilungen-values": 403,
                             "/feueron/api/organisationen-tree": 401}

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(SessionExpired):
            await session.person_filter_options()
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.status_of = {}


def test_login_failure_is_detected(fake_server):
    async def run(gw):
        with pytest.raises(LoginFailed):
            await gw.login("max", "falsch")

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_unknown_organisation(fake_server):
    async def run(gw):
        with pytest.raises(FeueronUnavailable):
            await gw.login("max", "geheim")

    asyncio.run(_with_gateway(_settings(fake_server, org="Gibt es nicht"), run))


def test_unreachable_feueron_is_unavailable_without_chained_details():
    import socket
    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    async def run(gw):
        with pytest.raises(FeueronUnavailable) as info:
            await gw.login("max", "geheim")
        # nothing from Playwright (whose call logs can contain typed values) is attached
        assert info.value.__cause__ is None and info.value.__suppress_context__

    asyncio.run(_with_gateway(_settings(f"http://127.0.0.1:{port}/feueron"), run))


def test_api_answer_without_data_ends_the_session_only_when_feueron_says_so(fake_server):
    """SEC-6: a maintenance or proxy page is not an ended session."""
    async def run(gw):
        session = await gw.login("max", "geheim")
        FakeFeueron.api_html = "<html><head><title>Wartung</title></head><body>Bald zurück</body></html>"
        with pytest.raises(FeueronUnavailable):
            await session.search_persons("max")
        FakeFeueron.api_html = '<html><head><title> Timeout </title></head></html>'
        with pytest.raises(SessionExpired):
            await session.search_persons("max")
        FakeFeueron.api_html = LOGIN_HTML.format(options="", error="")
        with pytest.raises(SessionExpired):
            await session.search_persons("max")
        FakeFeueron.api_html = None
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.api_html = None


def test_login_does_not_wait_for_a_page_that_keeps_polling(fake_server):
    """PERF-1: feueron's start page polls. Waiting for the network to go quiet ("networkidle")
    would run into the browser timeout and fail the login: that it succeeds is the proof."""
    FakeFeueron.polling = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        await session.check_alive()
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.polling = False


@pytest.mark.parametrize("how", ["script", "meta"])
def test_login_answered_by_a_page_that_moves_on_by_itself(fake_server, how):
    """The answer to the login form could lead to the start page by script, still on login.do."""
    FakeFeueron.forward = how

    async def run(gw):
        session = await gw.login("max", "geheim")
        await session.check_alive()
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.forward = ""


def _calls(person_id, part):
    return sum(1 for c in FakeFeueron.api_calls if c.startswith(f"/feueron/api/personen/{person_id}/{part}"))


def test_person_sections_are_kept_briefly_per_session(fake_server, monkeypatch):
    """PERF-2: back and forth from the search list asks feueron 2 times instead of 13."""
    from feueron_mobile.feueron import client

    FakeFeueron.api_calls.clear()

    async def run(gw):
        session = await gw.login("max", "geheim")
        # the master data is never kept: it is also the check that feueron's session lives
        await session.get_person("1")
        await session.get_person("1")
        assert _calls(1, "stammdaten") == 2
        # a section failed: not kept, the next open asks again
        assert (await session.get_person_sections("1")).failed == ("Ausweise",)
        await session.get_person_sections("1")
        assert _calls(1, "abzeichen") == 2
        FakeFeueron.ausweise_fails = False
        first = await session.get_person_sections("1")
        alive = FakeFeueron.api_calls.count("/feueron/api/context-info")
        assert await session.get_person_sections("1") == first and not first.failed
        assert _calls(1, "abzeichen") == 3  # kept ...
        assert FakeFeueron.api_calls.count("/feueron/api/context-info") == alive + 1  # ... once alive
        # another session has its own
        other = await gw.login("max", "geheim")
        await other.get_person_sections("1")
        assert _calls(1, "abzeichen") == 4
        # after the time is up: asked again
        monkeypatch.setattr(client, "PERSON_CACHE_SECONDS", 0)
        await session.get_person_sections("1")
        assert _calls(1, "abzeichen") == 5
        await other.close()
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.ausweise_fails = True


def test_kept_sections_are_not_shown_once_feuerons_session_ended(fake_server):
    """App session must end when the feueron session ends: a cache hit asks feueron first."""
    FakeFeueron.ausweise_fails = False

    async def run(gw):
        session = await gw.login("max", "geheim")
        await session.get_person_sections("1")
        FakeFeueron.logged_in = False  # feueron's session ends (timeout, logout in feueron)
        with pytest.raises(SessionExpired):
            await session.get_person_sections("1")
        with pytest.raises(SessionExpired):
            await session.get_person("1")
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.ausweise_fails = True


def test_person_cache_keeps_only_a_few_people(fake_server, monkeypatch):
    from feueron_mobile.feueron import client
    monkeypatch.setattr(client, "PERSON_CACHE_MAX", 2)
    FakeFeueron.ausweise_fails = False
    FakeFeueron.api_calls.clear()

    async def run(gw):
        session = await gw.login("max", "geheim")
        for person_id in ("1", "2", "3"):  # 1 goes when 3 comes in
            await session.get_person_sections(person_id)
        await session.get_person_sections("3")
        await session.get_person_sections("2")
        assert _calls(3, "abzeichen") == 1 and _calls(2, "abzeichen") == 1  # both still kept
        await session.get_person_sections("1")
        assert _calls(1, "abzeichen") == 2  # asked again
        with pytest.raises(NotFound):
            await session.get_person_sections("x1")
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.ausweise_fails = True


def test_tauglichkeiten_via_the_report(fake_server):
    """The report is requested from inside feueron's Personen page (CSRFGuard's token goes along),
    decoded from Windows-1252 and matched to the person list; the page is parked afterwards."""
    FakeFeueron.reports.clear()
    FakeFeueron.api_calls.clear()
    FakeFeueron.report_answer = None
    FakeFeueron.status_of = {}

    async def run(gw):
        session = await gw.login("max", "geheim")
        data = await session.tauglichkeiten()
        assert [p.name for p in data.persons] == ["Erika Mueller", "Max Müller"]
        assert [e.title for e in data.entries["mueller, max"]] == ["Unterweisung Atemschutz"]
        assert data.gruppen == {"Atemschutz": frozenset({"1"})}  # the Atemschutz view's people
        asked = [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(c).query))
                 for c in FakeFeueron.api_calls if c.startswith("/feueron/api/personen?")]
        assert {"organisationId": "10", "abteilung": "Einsatzabteilung", "gruppe": "Atemschutz"} in asked
        sent = FakeFeueron.reports[-1]
        assert sent["token"] == "TOKEN-1" and sent["type"].startswith("application/json")
        assert sent["body"]["type"] == "TAUGLICHKEITEN_UEBERSICHT" and sent["body"]["fileFormat"] == "CSV"
        assert sent["body"]["filterParameters"] == {"organisationId": "10", "abteilung": ["Einsatzabteilung"]}
        assert session._page.url == "about:blank"  # feueron's page would keep its session alive
        assert await session.tauglichkeiten() == data  # kept briefly: switching views asks once
        assert len(FakeFeueron.reports) == 1
        await session.tauglichkeiten("11")  # one Ortsfeuerwehr
        assert FakeFeueron.reports[-1]["body"]["filterParameters"]["organisationId"] == "11"
        with pytest.raises(ValueError):
            await session.tauglichkeiten("1/../2")
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


@pytest.mark.parametrize(("answer", "error"), [
    ((403, "application/json", b"{}"), AccessDenied),
    ((500, "application/json", b"{}"), FeueronUnavailable),
    ((201, "text/csv", b"Spalte;Andere\r\n1;2\r\n"), FeueronUnavailable),  # not the expected report
    ((200, "text/html", b"<html><head><title>Timeout</title></head></html>"), SessionExpired),
    ((200, "text/html", b"<html><head><title>Wartung</title></head></html>"), FeueronUnavailable),
])
def test_a_failed_report_says_why(fake_server, answer, error):
    FakeFeueron.report_answer = answer
    FakeFeueron.status_of = {}

    async def run(gw):
        session = await gw.login("max", "geheim")
        try:
            with pytest.raises(error):
                await session.tauglichkeiten()
            assert session._page.url == "about:blank"
        finally:
            FakeFeueron.report_answer = None
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_no_einsatzabteilung_no_report(fake_server):
    FakeFeueron.reports.clear()
    FakeFeueron.status_of = {"/feueron/api/personen/abteilungen-values": 403}

    async def run(gw):
        session = await gw.login("max", "geheim")
        try:
            with pytest.raises(NotFound):
                await session.tauglichkeiten()
        finally:
            FakeFeueron.status_of = {}
        assert FakeFeueron.reports == []
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


@pytest.mark.parametrize("error", [AccessDenied, NotFound])
def test_the_filter_lists_failing_is_not_the_reports_fault(fake_server, error):
    FakeFeueron.reports.clear()

    async def run(gw):
        session = await gw.login("max", "geheim")

        async def fails():
            raise error()
        session.person_filter_options = fails
        with pytest.raises(FeueronUnavailable):  # not "no Einsatzabteilung" nor "report not allowed"
            await session.tauglichkeiten()
        assert FakeFeueron.reports == []
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_a_report_too_large_stays_in_the_browser(fake_server, monkeypatch):
    from feueron_mobile.feueron import pages
    monkeypatch.setattr(pages, "MAX_REPORT_BYTES", 100)
    FakeFeueron.report_answer = (201, "text/csv", REPORT_CSV + b"x" * 200)

    async def run(gw):
        session = await gw.login("max", "geheim")
        calls = []
        evaluate = session._page.evaluate

        async def spy(script, arg=None):
            result = await evaluate(script, arg)
            calls.append(result)
            return result
        session._page.evaluate = spy
        try:
            with pytest.raises(FeueronUnavailable, match="too large"):
                await session.tauglichkeiten()
        finally:
            FakeFeueron.report_answer = None
        answers = [c for c in calls if isinstance(c, dict) and "tooLarge" in c]
        assert answers and answers[0]["body"] == ""  # nothing of it was sent on
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_ausbildungsfortschritt_for_a_trainee_only_when_asked_for(fake_server):
    FakeFeueron.api_calls.clear()
    FakeFeueron.extra_ausbildungen = []

    async def run(gw):
        session = await gw.login("max", "geheim")
        # a current member of the Einsatzabteilung without QS1/QS2/TM1/TM2/GA
        parts = await session.get_person_sections("2")
        assert parts.in_training is True
        assert parts.progress_after == "ausbildungen"  # right after the Ausbildungen
        assert not any("ausbildungsmodule" in c for c in FakeFeueron.api_calls)  # not before asked
        progress = await session.get_person_modules("2")
        assert [s.name for s in progress.stages][:2] == ["QS1 – Einsatzfähigkeit", "QS2 – Truppmitglied"]
        assert progress.stages[0].unpassed and progress.stages[1].unpassed  # neither level passed
        assert sum("/personen/2/ausbildungsmodule" in c for c in FakeFeueron.api_calls) == 1
        await session.get_person_modules("2")  # kept briefly, like the sections
        assert sum("/personen/2/ausbildungsmodule" in c for c in FakeFeueron.api_calls) == 1
        with pytest.raises(NotFound):
            await session.get_person_modules("../context-info")
        # person 1: no Einsatzabteilung among its (empty) Abteilungen
        assert (await session.get_person_sections("1")).in_training is False
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))
    assert not any(".." in c for c in FakeFeueron.api_calls)


def test_ausbildungsfortschritt_not_offered_after_both_levels(fake_server):
    FakeFeueron.extra_ausbildungen = [{"id": "2", "status": "BESTANDEN", "lehrgang": {
        "bezeichnung": "Truppmannausbildung Teil 1", "bezeichnungKurz": "TM1", "von": "2001-01-01",
        "bis": "2001-02-01"}}]
    level_2 = {"id": "3", "status": "BESTANDEN", "lehrgang": {
        "bezeichnung": "Truppmannausbildung Teil 2", "bezeichnungKurz": "TM2", "von": "2002-01-01",
        "bis": "2002-02-01"}}

    async def run(gw):
        session = await gw.login("max", "geheim")
        assert (await session.get_person_sections("2")).in_training is True  # TM2 still missing
        stages = {s.name: s for s in (await session.get_person_modules("2")).stages}
        assert not stages["QS1 – Einsatzfähigkeit"].unpassed and stages["QS2 – Truppmitglied"].unpassed
        FakeFeueron.extra_ausbildungen.append(level_2)
        session._person_cache.clear()
        assert (await session.get_person_sections("2")).in_training is False
        FakeFeueron.status_of = {"/feueron/api/personen/2/ausbildungen": 403}
        session._person_cache.clear()
        # the Ausbildungen can't be read: no button rather than a wrong one
        assert (await session.get_person_sections("2")).in_training is False
        # ... and the modules still load, with no level counted as passed
        assert all(s.unpassed for s in (await session.get_person_modules("2")).stages if "QS" in s.name)
        FakeFeueron.status_of = {"/feueron/api/personen/2/ausbildungsmodule": 403}
        session._person_cache.clear()
        from feueron_mobile.feueron import AccessDenied
        with pytest.raises(AccessDenied):
            await session.get_person_modules("2")
        await session.close()

    try:
        asyncio.run(_with_gateway(_settings(fake_server), run))
    finally:
        FakeFeueron.extra_ausbildungen = []
        FakeFeueron.status_of = {}


@pytest.mark.parametrize("first", ["modules", "ausbildungen"])
def test_ausbildungsfortschritt_an_ended_session_wins_over_a_refusal(fake_server, first):
    # the two requests run in parallel: the modules are refused, the Ausbildungen see the session
    # ended. Whichever answers first, the app session must end (not "Du darfst … nicht sehen").
    async def run(gw):
        session = await gw.login("max", "geheim")

        async def api(path, params=None):
            modules = path.endswith("/ausbildungsmodule")
            if (first == "modules") != modules:
                await asyncio.sleep(0.05)  # the other one answers first
            raise AccessDenied() if modules else SessionExpired()
        session._api = api
        with pytest.raises(SessionExpired):
            await session.get_person_modules("2")
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


@pytest.mark.parametrize("where", ["login", "page"])
def test_a_login_that_ends_on_another_page_is_no_wrong_password(fake_server, monkeypatch, caplog, where):
    FakeFeueron.logged_in = False
    monkeypatch.setattr(FakeFeueron, "password_page", where)

    async def run(gw):
        with pytest.raises(LoginIncomplete):
            await gw.login("max", "geheim")
        with pytest.raises(LoginFailed):  # the form again: a wrong password
            await gw.login("max", "falsch")

    asyncio.run(_with_gateway(_settings(fake_server), run))
    assert "geheim" not in caplog.text
    assert ("login.do" if where == "login" else "passwort.do") in caplog.text


@pytest.mark.parametrize("answer", [b"Pos.;Name;Bezeichnung;Von;Bis\r\n1;\"M\"x;" + b"a" * 200_000, b"\x00\r\n;"])
def test_a_garbled_tauglichkeiten_report_is_an_outage(fake_server, monkeypatch, answer):
    FakeFeueron.logged_in = False
    monkeypatch.setattr(FakeFeueron, "report_answer", (201, "text/csv", answer))

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(FeueronUnavailable):
            await session.tauglichkeiten()
        await session.close()

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_feuerons_session_id_in_an_address_never_reaches_the_log(caplog):
    page = type("Page", (), {"url": "https://feueron.test/feueron/passwort.do;jsessionid=AB/C1?x=1"})()
    assert isinstance(_login_incomplete(page), LoginIncomplete)
    assert "passwort.do" in caplog.text and "jsessionid" not in caplog.text and "C1" not in caplog.text


def _helper_pids():
    """This test process's own Playwright helper (a node process)."""
    out = subprocess.run(["pgrep", "-P", str(os.getpid()), "-f", "playwright/driver"],
                         capture_output=True, text=True, check=False).stdout
    return [int(pid) for pid in out.split()]


def test_a_dead_playwright_helper_is_noticed_and_replaced(fake_server):
    """Chromium still counts as connected then (is_connected() stays true)."""
    async def run(gw):
        old, idle = await gw.login("max", "geheim"), await gw.login("max", "geheim")
        [helper] = _helper_pids()
        os.kill(helper, signal.SIGKILL)
        await asyncio.sleep(0.3)
        with pytest.raises(SessionExpired):
            await old.check_alive()
        with pytest.raises(SessionExpired):
            await idle.report_options()
        await old.close()  # no error, no waiting
        first, second = await asyncio.gather(gw.login("max", "geheim"), gw.login("max", "geheim"))
        assert gw.healthy()
        await first.check_alive()
        await second.check_alive()
        assert len(_helper_pids()) == 1  # the two logins started one browser

    asyncio.run(_with_gateway(_settings(fake_server), run))


def test_a_browser_that_opens_no_context_is_not_healthy(fake_server, monkeypatch):
    async def run(gw):
        working = gw._browser

        async def broken(pw):
            return Broken()
        gw._browser = Broken()
        monkeypatch.setattr(gw, "_launch", broken)
        with pytest.raises(FeueronUnavailable):
            await gw.login("max", "geheim")
        assert not gw.healthy()  # /healthz says so and starts another one
        gw._browser = working

    class Broken:
        def is_connected(self):
            return True

        async def new_context(self, **_):
            raise PlaywrightError("closed")

    asyncio.run(_with_gateway(_settings(fake_server), run))
