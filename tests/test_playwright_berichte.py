"""The client reading Dienstberichte from a local fake of feueron's search and report pages
(layout as recorded 2026-12-23, values made up). Reading moves between the report's pages with
feueron's tabs only, as its read-only view does: no edit mode, nothing saved."""
from __future__ import annotations

import asyncio
import datetime as dt
import threading
import urllib.parse
from http.server import ThreadingHTTPServer

import pytest

from feueron_mobile.feueron.berichte import ReportFilter
from feueron_mobile.feueron.errors import AccessDenied, FeueronUnavailable, NotFound

from .test_playwright_client import FakeFeueron, _settings, _with_gateway
from .test_playwright_report import FakeDienstbuch, W, _form, _select

FILTER = ReportFilter(abteilung="Einsatzabteilung FF", von=dt.date(2026, 1, 1))
REPORTS = {
    "4711": ("2026-17", "2026-12-10 19:00:00", "DEF0001A"),
    "4712": ("2026-18", "2026-12-12 18:00:00", "DEF0001B"),
}


class B:
    """The fake's state for the search."""

    @classmethod
    def reset(cls):
        cls.searches: list[dict] = []  # the search forms sent
        cls.searched = False  # this feueron session ran the search
        cls.select_needs_search = False  # True: "select" only finds a report after a search
        cls.opened = ""  # the report opened
        cls.wrong_number = False  # True: an opened report shows another number
        cls.no_search_module = False
        #: a login without Einsatzberichte: "dbu" feueron leads to the Dienstbuch's search,
        #: "start" to its start page (the Dienstbuch's search opens by its own address only)
        cls.only_dbu = ""
        cls.list_broken = False
        cls.abschluss_missing = False
        cls.page = ""  # the report page feueron's tabs led to (a plain GET shows it empty)
        cls.no_fzg_tab = False
        cls.no_vehicle_table = False  # True: the Fahrzeuge page without its table


class FakeBerichte(FakeDienstbuch):
    def do_GET(self):
        path, _, qs = self.path.partition("?")
        q = dict(urllib.parse.parse_qsl(qs))
        name = path.rsplit("/", 1)[-1]
        if not FakeFeueron.logged_in or path.startswith("/feueron/api/") or name in ("login.do", "start.do"):
            return super().do_GET()
        if name == "modul-switch.do" and q.get("modul") == "ea-standard-search":
            W.gets.append(self.path)
            page = {"": "ea-standard-search-filter.do", "dbu": "ea-standard-search-dienstbuch-filter.do",
                    "start": "start.do"}[B.only_dbu]
            return self._redirect("/feueron/" + ("start.do" if B.no_search_module else page))
        if name == "ea-standard-search-filter.do":
            W.gets.append(self.path)
            return self._html(_form("ea-standard-search-filter.do", '<input type="hidden" name="x" value="">'))
        if name == "ea-standard-search-dienstbuch-filter.do":
            W.gets.append(self.path)
            if q.get("submitName") == "listdata.data":
                if B.list_broken:
                    return self._json({"error": "x"})
                rows = [{"id": rid, "berichtnrFull": nr, "eaVDat": when, "dbuAbteilung": "Einsatzabteilung FF",
                         "dbuDienstart": "Übungsdienst", "dbuThema": f"Thema {rid}",
                         "eaClosed": {"label": "gesperrt", "value": "1"},
                         "fwk": {"label": fwk, "value": fwk}} for rid, (nr, when, fwk) in REPORTS.items()]
                return self._json({"totalrows": len(rows), "rows": rows})  # all at once, as feueron
            if q.get("action") == "select":
                rid = q.get("id", "")
                if rid not in REPORTS or (B.select_needs_search and not B.searched):
                    return self._redirect("/feueron/ea-standard-search-filter.do")
                B.opened, B.page = rid, "ea-standard-Dbu-Main.do"
                return self._redirect("/feueron/ea-standard-dispatch-DBU.do")
            if not B.only_dbu:
                return self._redirect("/feueron/start.do")
            return self._search_form()
        if name == "ea-standard-dispatch-DBU.do":
            W.gets.append(self.path)
            return self._redirect("/feueron/ea-standard-Dbu-Main.do")
        if B.opened and name in ("ea-standard-Dbu-Main.do", "ea-standard-Dbu-Fzg.do", "ea-standard-Dbu-Abschluss.do",
                                 "ea-standard-Dbu-Manns.do"):
            W.gets.append(self.path)
            if name == "ea-standard-Dbu-Manns.do" and q.get("submitName") == "listdata.data":
                if B.page != name:  # as feueron: nothing without its tab
                    return self._json({"totalrows": 0, "rows": []})
                return super().do_GET()
            if name == "ea-standard-Dbu-Main.do":
                B.page = name
            return self._read_page(name)
        return super().do_GET()

    def _read_page(self, name: str):
        if name != "ea-standard-Dbu-Main.do" and B.page != name:  # a plain GET: empty, as seen in feueron
            return self._html(_form(name, '<table id=fahrzeuge><tr><td>Fahrzeug</td></tr></table>'))
        nr, when, _ = REPORTS[B.opened]
        beginn = dt.datetime.fromisoformat(when)
        if B.wrong_number:
            nr = "2026-99"
        year, number = nr.split("-")
        if name == "ea-standard-Dbu-Main.do":
            return self._html(_form("ea-standard-Dbu-Main.do",
                '<div class="editDiv"><span class="labelSpan">Berichtsnummer:</span><span class="requiredSpan"> </span>'
                f'<span class="editSpan"><div>{year}</div></span></div>-<div class="editDiv">'
                f'<span class="editSpan"><div>{number}</div></span></div>'
                '<div class="editDiv"><span class="labelSpan">Beginn:</span>'
                f'<span class="editSpan"> {beginn:%d.%m.%Y}</span><span class="editSpan"> {beginn:%H:%M}</span></div>'
                '<table><tr><td><div class="editDiv"><span class="labelSpan">Dienstart:</span>'
                '<span class="editSpan">Übungsdienst</span></div></td></tr></table>'
                '<div class="editDiv"><span class="labelSpan">Thema:</span>'
                f'<span class="editSpan">Thema {B.opened}</span></div>'))
        if name == "ea-standard-Dbu-Fzg.do" and B.no_vehicle_table:
            return self._html(_form("ea-standard-Dbu-Fzg.do", "<p>Neues Layout</p>"))
        if name == "ea-standard-Dbu-Fzg.do":
            return self._html(_form("ea-standard-Dbu-Fzg.do",
                '<table id=fahrzeuge><tr><td class="recordListHeaderCell">Fahrzeug</td><td>Bes.</td></tr>'
                '<tr><td>MD_HLF - 14-44-1</td><td>1/8</td></tr></table>'))
        if name == "ea-standard-Dbu-Manns.do":
            return self._html(_form(name, '<div id="grid"></div>'))
        return self._html(_form("ea-standard-Dbu-Abschluss.do",
            '<div class="editDiv"><span class="labelSpan">Verfasser:</span>'
            '<span class="editSpan">Max Mustermann</span></div>'))

    TABS = {"fzg": "ea-standard-Dbu-Fzg.do", "manns": "ea-standard-Dbu-Manns.do",
            "abschluss": "ea-standard-Dbu-Abschluss.do"}

    def do_POST(self):
        name = self.path.partition("?")[0].rsplit("/", 1)[-1]
        if B.opened and name.startswith("ea-standard-Dbu-"):  # feueron's tabs in the read-only view
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            form = dict(urllib.parse.parse_qsl(body, keep_blank_values=True))
            W.posts.append((name, form.get("submitName", ""), form))
            assert form.get("OWASP-CSRFTOKEN") == "TOKEN-1"
            target = self.TABS.get(form.get("submitName", ""))
            if target is None or name != B.page or (B.no_fzg_tab and target.endswith("Fzg.do")):
                return self._redirect("/feueron/fehler.do")
            if target.endswith("Abschluss.do") and B.abschluss_missing:
                return self._redirect("/feueron/fehler.do")
            B.page = target
            return self._redirect("/feueron/" + target)
        if name not in ("ea-standard-search-filter.do", "ea-standard-search-dienstbuch-filter.do"):
            return super().do_POST()
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        form = dict(urllib.parse.parse_qsl(body, keep_blank_values=True))
        W.posts.append((name, form.get("submitName", ""), form))
        assert form.get("OWASP-CSRFTOKEN") == "TOKEN-1"
        assert not (B.only_dbu and name == "ea-standard-search-filter.do")  # not for this login
        if form.get("submitName") == "do_search":
            B.searches.append(form)
            B.searched = True
        # the Dienstbuch tab, answered on the address it was sent to (as recorded)
        return self._search_form()

    def _search_form(self):
        return self._html(_form("ea-standard-search-dienstbuch-filter.do",
            _select("artEinsatz", ["E", "P", "V"], "E")
            + _select("dbuAbteilung", ["", "Einsatzabteilung FF", "Jugendfeuerwehr"])
            + '<input type="text" name="eaVDat" value="01.01.2026"><input type="text" name="eaVDatBis" value="">'
            + _select("eaClosed", ["", "0", "1"])
            + '<input type="hidden" name="fwk" value="DEF0001"><input type="hidden" name="do_search" value="">'))


@pytest.fixture
def berichte():
    W.reset()
    B.reset()
    FakeFeueron.logged_in = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBerichte)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    W.entries = [{"id": "9001", "pid": "11", "label": "Mustermann, Max", "role": "A", "modul": "", "art": "",
                  "zeiten": "wie Bericht", "vn": "", "leiter": ""},
                 {"id": "9002", "pid": "12", "label": "Musterfrau, Erika", "role": "", "modul": "", "art": "",
                  "zeiten": "wie Bericht", "vn": "", "leiter": "", "taugl": "1035"}]
    yield f"http://127.0.0.1:{server.server_address[1]}/feueron"
    server.shutdown()


def _report_posts():
    """Forms sent to a report's own pages: reading sends only feueron's tabs."""
    return [(n, s) for n, s, _ in W.posts if n.startswith("ea-standard-Dbu-") or n == "ea-standard-new.do"]


#: The tabs a read takes: Main -> Fahrzeuge -> Personen -> Abschluss
READ_TABS = [("ea-standard-Dbu-Main.do", "fzg"), ("ea-standard-Dbu-Fzg.do", "manns"),
             ("ea-standard-Dbu-Manns.do", "abschluss")]


def test_the_search_gives_feuerons_choices_and_its_hits(berichte):
    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.report_search_options()
        assert options.abteilungen == ("Einsatzabteilung FF", "Jugendfeuerwehr")
        result = await session.search_reports(FILTER)
        assert result.total == 2 and [r.id for r in result.rows] == ["4712", "4711"]  # newest first
        [form] = B.searches
        assert (form["artEinsatz"], form["dbuAbteilung"], form["eaVDat"], form["eaVDatBis"], form["eaClosed"]) == (
            "E", "Einsatzabteilung FF", "01.01.2026", "", "")
        assert form["fwk"] == "DEF0001"  # the login's, as preset
        # one Feuerwehr: sent to feueron, and only its reports are kept
        result = await session.search_reports(ReportFilter(von=dt.date(2026, 1, 1), feuerwehr="DEF0001A"))
        assert B.searches[-1]["fwk"] == "DEF0001A" and [r.id for r in result.rows] == ["4711"]
        assert _report_posts() == []
        assert session._page.url == "about:blank"
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


@pytest.mark.parametrize("led_to", ["dbu", "start"])
def test_a_login_without_einsatzberichte_searches_and_reads_dienstberichte(berichte, led_to):
    B.only_dbu = led_to

    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.report_search_options()
        assert options.abteilungen == ("Einsatzabteilung FF", "Jugendfeuerwehr")
        result = await session.search_reports(FILTER)
        assert [r.id for r in result.rows] == ["4712", "4711"]
        assert [(n, s) for n, s, _ in W.posts] == [("ea-standard-search-dienstbuch-filter.do", "do_search")]
        view = await session.read_report("4711", "2026-17", FILTER)
        assert view.field("Berichtsnummer") == "2026-17" and view.persons
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_a_report_is_read_with_feuerons_tabs_only(berichte):
    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4711", "2026-17", FILTER)
        assert view.title == "Übungsdienst – Thema 4711" and view.field("Berichtsnummer") == "2026-17"
        assert view.vehicles.rows == (("MD_HLF - 14-44-1", "1/8"),)
        assert [(p.name, p.funktion, p.tauglichkeit) for p in view.persons] == [
            ("Mustermann, Max", "Ausbilder/Leiter", ""), ("Musterfrau, Erika", "Teilnehmer", "Einweisungsfahrt")]
        assert view.closing == (("Verfasser", "Max Mustermann"),) and view.missing == ()
        assert B.searches == []  # opened straight away
        assert _report_posts() == READ_TABS  # no edit mode, no save
        assert all(set(form) == {"submitName", "OWASP-CSRFTOKEN"} for page, _, form in W.posts
                   if page.startswith("ea-standard-Dbu-"))  # nothing filled in
        assert session._page.url == "about:blank"
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_a_report_feueron_opens_only_after_its_search(berichte):
    B.select_needs_search = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4712", "2026-18", FILTER)
        assert view.field("Thema") == "Thema 4712"
        assert len(B.searches) == 1 and B.searches[0]["dbuAbteilung"] == "Einsatzabteilung FF"
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_another_report_than_asked_for_is_not_shown(berichte):
    B.wrong_number = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(NotFound):
            await session.read_report("4711", "2026-17", FILTER)
        assert len(B.searches) == 1  # tried again after a search
        with pytest.raises(NotFound):
            await session.read_report("9999", "2026-17", FILTER)
        with pytest.raises(ValueError):
            await session.read_report("47 11", "2026-17", FILTER)
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_a_page_of_the_report_that_does_not_open_is_named(berichte):
    B.abschluss_missing = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4711", "2026-17", FILTER)
        assert view.missing == ("Abschluss",) and view.persons
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_without_the_vehicles_tab_the_people_are_still_read(berichte):
    B.no_fzg_tab = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4711", "2026-17", FILTER)
        assert view.missing == ("Fahrzeuge",) and view.vehicles.rows == ()
        assert [p.name for p in view.persons] == ["Mustermann, Max", "Musterfrau, Erika"]  # from Main, its tab
        assert view.closing == (("Verfasser", "Max Mustermann"),)
        assert _report_posts() == [("ea-standard-Dbu-Main.do", "fzg"), ("ea-standard-Dbu-Main.do", "manns"),
                                   ("ea-standard-Dbu-Manns.do", "abschluss")]
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_without_the_search_module_or_with_a_broken_list(berichte, caplog):
    async def run(gw):
        session = await gw.login("max", "geheim")
        B.no_search_module = True
        with pytest.raises(AccessDenied):
            await session.report_search_options()
        assert "feueron led to start.do, then start.do" in caplog.text
        B.no_search_module, B.list_broken = False, True
        with pytest.raises(FeueronUnavailable):
            await session.search_reports(FILTER)
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_a_report_with_the_number_but_another_beginn_is_not_shown(berichte):
    """Each Ortsfeuerwehr counts its own reports: the number alone does not say which one it is."""
    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4711", "2026-17", FILTER, dt.datetime(2026, 12, 10, 19, 0))
        assert view.field("Beginn") == "10.12.2026 19:00"
        assert session._pages.last_read == "2026-17"  # feueron may reopen it for a new report
        with pytest.raises(NotFound):
            await session.read_report("4711", "2026-17", FILTER, dt.datetime(2026, 12, 11, 19, 0))
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_vehicles_that_cannot_be_read_are_not_shown_as_none(berichte):
    B.no_vehicle_table = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4711", "2026-17", FILTER)
        assert view.missing == ("Fahrzeuge",) and len(view.persons) == 2
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))


def test_people_missing_from_the_grid_are_not_left_out_silently(berichte):
    W.page_rows, W.pages_ignored = 1, True  # one of two sent, whatever page is asked for

    async def run(gw):
        session = await gw.login("max", "geheim")
        view = await session.read_report("4711", "2026-17", FILTER)
        assert view.missing == ("Personen",) and view.persons == ()
        await session.close()

    asyncio.run(_with_gateway(_settings(berichte), run))
