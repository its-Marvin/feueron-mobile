"""Drives the real Playwright gateway through an imitation of feueron's Dienstbuch wizard.

The fake pages are reduced to what the app relies on: forms with their action, a
hidden "submitName", the field names seen in the discovery sessions and the
redirects between the pages. Skipped when Chromium for Playwright is missing.
"""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import html
import json
import threading
import urllib.parse
from http.server import ThreadingHTTPServer

import pytest

from feueron_mobile.feueron.dienstbericht import Member, ReportDraft, Staff, Topic, VehicleUse
from feueron_mobile.feueron.errors import FeueronUnavailable, ReportNotSaved

from .test_playwright_client import FakeFeueron, _settings, _with_gateway

VEHICLES = {"501": "MD_HLF - 14-44-1", "502": "MD_MTW - 14-17-1"}
PEOPLE = {"11": ("Mustermann", "Max", "Einsatzabteilung FF"),
          "12": ("Musterfrau", "Erika", "Einsatzabteilung FF"),
          "21": ("Jung", "Lena", "Jugendfeuerwehr"),
          "13": ("Musterfrau", "Erika", "Musikzug")}  # same name as 12


GRUPPE = {"JFW und Betreuer/innen": ("11", "21")}


class W:
    """State of the fake wizard (reset for every test)."""

    @classmethod
    def reset(cls):
        cls.posts: list[tuple[str, str, dict]] = []
        cls.gets: list[str] = []
        cls.current_report = False
        cls.reject_save = False
        cls.drop_vehicles = False
        cls.break_at: tuple[str, str, str] | None = None  # (page, submitName, "500"|"expire"|"drop")
        cls.error = ""
        cls.abteilung = "Einsatzabteilung FF"
        cls.vehicles: list[str] = []
        cls.persons: list[str] = []
        cls.selected = ""
        cls.abt_filter = ""
        cls.gruppe_filter = ""


def _form(action: str, inner: str) -> str:
    return (f'<html><head><title>FeuerON</title></head><body>'
            f'<form name="f" method="post" action="/feueron/{action}">'
            f'<input type="hidden" name="submitName" value="">'
            f'<input type="hidden" name="OWASP-CSRFTOKEN" value="TOKEN-1">{inner}</form></body></html>')


def _select(name: str, options: list[str], selected: str = "") -> str:
    opts = "".join(f'<option value="{html.escape(o)}"{" selected" if o == selected else ""}>'
                   f'{html.escape(o)}</option>' for o in options)
    return f'<select name="{name}">{opts}</select>'


class FakeDienstbuch(FakeFeueron):
    def _redirect(self, location: str):
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def _new_page(self):
        errors = f'<div class="errors">{W.error}</div>' if W.error else ""
        inputs = "".join(f'<input type="text" name="{n}" value="">' for n in (
            "eaVDat.date", "eaVDat.time", "eaBDat.date", "eaBDat.time", "dbuDienstart", "dbuThema",
            "db1EiObjName", "db1EiPlz", "db1EiOrt", "db1EiStrasse", "db1EiHausnr"))
        return self._html(_form("ea-standard-new.do", errors + inputs
            + '<input type="hidden" name="fwk" value="DEF0001"><input type="text" id="fwkName" value="Musterdorf, OF">'
            + '<input type="hidden" name="adressIdLandDbu" value="">'
            + _select("dbuAbteilung", ["Einsatzabteilung FF", "Jugendfeuerwehr"], W.abteilung)
            + _select("dbuArt", ["", "Praxis"]) + _select("selectedAusbildungsmodulId", ["", "1", "13"])))

    def _manns_page(self):
        entries = "".join(f'<option value="{1000 + int(p)}">{PEOPLE[p][0]}, {PEOPLE[p][1]}</option>'
                          for p in W.persons)
        return self._html(_form("ea-standard-Dbu-Manns.do",
            '<input type="hidden" name="selectionIds" value="">'
            + _select("selectedTaetigkeit", ["T", "B"])
            + f'<select name="selectedAusbildungsleiterId"><option value=""></option>{entries}</select>'))

    def do_GET(self):
        path, _, qs = self.path.partition("?")
        q = dict(urllib.parse.parse_qsl(qs))
        name = path.rsplit("/", 1)[-1]
        if path.startswith("/feueron/api/") or name in ("login.do", "start.do", "logout.do"):
            return super().do_GET()
        W.gets.append(self.path)
        if not FakeFeueron.logged_in:
            return self._html("<html><head><title>Timeout</title></head><body></body></html>")
        if name == "modul-switch.do":
            return self._redirect("/feueron/ea-standard-Dbu-Main.do" if W.current_report
                                  else "/feueron/ea-standard-new.do")
        if name == "ea-standard-new.do":
            return self._new_page()
        if name == "ea-standard-Dbu-Main.do":
            # read mode: the number is plain text, as on the real page
            return self._html(_form("ea-standard-Dbu-Main.do",
                '<span>Berichtsnummer:</span><span><div>\n 2026</div></span>&nbsp;</td>'
                '<td> - </td><td><div>\n 7</div></td>'))
        if name == "ea-standard-Dbu-Fzg.do":
            rows = "".join(f'<tr><td>{i + 1}. {VEHICLES[v]}</td><td><input name="fl[{i}].gefKm"></td></tr>'
                           for i, v in enumerate(reversed(W.vehicles)))
            return self._html(_form("ea-standard-Dbu-Fzg.do", f"<table>{rows}</table>"))
        if name == "ea-standard-Dbu-Manns.do":
            if q.get("action") == "select":
                W.selected = q.get("id", "")
            return self._manns_page()
        if name == "ea-standard-Dbu-Abschluss.do":
            return self._html(_form("ea-standard-Dbu-Abschluss.do",
                '<textarea name="absBemerk"></textarea><textarea name="absVerlauf"></textarea>'
                '<input name="verfasser" value="">'))
        if name == "kombimenu.do":
            W.abt_filter = q.get("abteilung", "")
            return self._html("<table><tr onClick=\"select('','')\"></tr>"
                              "<tr onClick=\"select('%C3%9Cbungsdienst','Modulare Grundlagenausbildung')\"></tr>"
                              "</table>")
        if name in ("simple-pv-search.do", "simple-prStamm-search.do", "simple-adr-search.do"):
            if q.get("submitName") == "listdata.data":
                if name == "simple-pv-search.do":
                    rows = [{"nachname": n, "vorname": v, "geburt": "2000-01-01 00:00:00", "id": pid}
                            for pid, (n, v, abt) in PEOPLE.items()
                            if (abt == W.abt_filter if W.abt_filter else pid in GRUPPE.get(W.gruppe_filter, ()))]
                elif name == "simple-prStamm-search.do":
                    rows = [{"listCaption": c, "id": vid} for vid, c in VEHICLES.items()]
                else:
                    rows = [{"name1": "Feuerwehrhaus Musterdorf", "fwk": {"label": "Musterdorf, OF"}, "id": "900"}]
                return self._json({"totalrows": len(rows), "rows": rows})
            return self._html(_form(name, _select("abt", [""])))
        return self._html("<html><body>unbekannt</body></html>", 404)

    def do_POST(self):
        path = self.path.partition("?")[0]
        name = path.rsplit("/", 1)[-1]
        if name == "login.do":
            return super().do_POST()
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        form = dict(urllib.parse.parse_qsl(body, keep_blank_values=True))
        sub = form.get("submitName", "")
        W.posts.append((name, sub, form))
        assert form.get("OWASP-CSRFTOKEN") == "TOKEN-1"  # the page's own token goes along
        if W.break_at and W.break_at[:2] == (name, sub):
            kind = W.break_at[2]
            if kind == "500":
                return self._html("<html><body>Interner Fehler</body></html>", 500)
            if kind == "expire":
                return self._html("<html><head><title>Timeout</title></head><body></body></html>")
            self.close_connection = True  # "drop": no answer at all
            return
        if name == "ea-standard-new.do":
            if sub == "dbuAbteilung":
                W.abteilung = form["dbuAbteilung"]
            if sub == "save":
                if W.reject_save:
                    W.error = "Beginn fehlt"
                    return self._new_page()
                W.current_report = True
                return self._redirect("/feueron/ea-standard-Dbu-Main.do")
            return self._new_page()
        if name == "ea-standard-Dbu-Main.do":
            if sub == "search-selection" and form.get("selectedPersonIdAusbilderLerneinheit"):
                # assumed (seen once live): feueron lists the Lerneinheit's Ausbilder as a person
                W.persons.append(form["selectedPersonIdAusbilderLerneinheit"])
            if sub == "fzg":
                return self._redirect("/feueron/ea-standard-Dbu-Fzg.do?dbuThema=x")
            if sub == "ea-new":
                return self._redirect("/feueron/ea-standard-new.do")
            return self._redirect("/feueron/ea-standard-Dbu-Main.do")
        if name == "ea-standard-Dbu-Fzg.do":
            if sub == "search-selection" and not W.drop_vehicles:
                W.vehicles = form["selectionIds"].split(",")
            if sub == "manns":
                return self._redirect("/feueron/ea-standard-Dbu-Manns.do?fl[0].x=1")
            return self._redirect("/feueron/ea-standard-Dbu-Fzg.do")
        if name == "ea-standard-Dbu-Manns.do":
            if sub == "search-selection":
                W.persons += form["selectionIds"].split(",")
            if sub == "abschluss":
                return self._redirect("/feueron/ea-standard-Dbu-Abschluss.do?x=1")
            return self._manns_page()
        if name == "ea-standard-Dbu-Abschluss.do":
            return self._redirect("/feueron/ea-standard-Dbu-Abschluss.do")
        if name == "simple-pv-search.do" and sub == "do_search":
            W.abt_filter = form.get("abt", "")
            W.gruppe_filter = form.get("gruppe", "")
        return self._html(_form(name, ""))  # picker searches stay on their page


@pytest.fixture
def wizard():
    W.reset()
    FakeFeueron.logged_in = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeDienstbuch)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/feueron"
    server.shutdown()


DRAFT = ReportDraft(
    abteilung="Jugendfeuerwehr",
    beginn=dt.datetime(2026, 12, 13, 19, 0), ende=dt.datetime(2026, 12, 14, 0, 30),
    topic=Topic("Übungsdienst", "Modulare Grundlagenausbildung"), art="Praxis",
    objekt="Sportplatz", plz="12345", ort="Musterdorf",
    modul="13", lerneinheit="PRAXIS",
    vehicles=(VehicleUse("501", VEHICLES["501"], "12"), VehicleUse("502", VEHICLES["502"], "")),
    persons=(Member("11", "Max", "Mustermann"), Member("12", "Erika", "Musterfrau"),
             Member("21", "Lena", "Jung")),
    staff=(Staff(Member("11", "Max", "Mustermann"), "A", "00:30"),
           Staff(Member("21", "Lena", "Jung"), "B", "")),
    kurzbericht="Knoten geübt", vorkommnisse="keine", verfasser="Max Mustermann",
)


def _steps():
    return [(name, sub) for name, sub, _ in W.posts]


def _post(name, sub):
    return next(f for n, s, f in W.posts if (n, s) == (name, sub))


def test_report_choices_are_read_from_feueron(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.report_options()
        assert options.fwk == "DEF0001" and options.organisation == "Musterdorf, OF"
        assert [a.value for a in options.abteilungen] == ["Einsatzabteilung FF", "Jugendfeuerwehr"]
        assert [v.label for v in options.vehicles] == ["MD_HLF - 14-44-1", "MD_MTW - 14-17-1"]
        assert options.places[0].label == "Feuerwehrhaus Musterdorf (Musterdorf, OF)"
        topics, members = await session.report_abteilung("Jugendfeuerwehr")
        assert topics == (Topic("Übungsdienst", "Modulare Grundlagenausbildung"),)
        assert [m.name for m in members] == ["Lena Jung"]
        assert _post("simple-pv-search.do", "do_search")["abt"] == "Jugendfeuerwehr"
        staff = await session.report_gruppe("JFW und Betreuer/innen")
        assert [m.name for m in staff] == ["Lena Jung", "Max Mustermann"]
        search = [f for n, sub, f in W.posts if (n, sub) == ("simple-pv-search.do", "do_search")][-1]
        assert (search["abt"], search["gruppe"]) == ("", "JFW und Betreuer/innen")
        # cached: asking again does not load feueron's pages again
        count = len(W.gets)
        await session.report_options()
        await session.report_abteilung("Jugendfeuerwehr")
        assert len(W.gets) == count
        assert session._page.url == "about:blank"  # feueron's pages are left again
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_report_is_entered_page_by_page(wizard):
    W.current_report = True  # feueron reopens the last report: "Neuer Bericht" is pressed

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert (result.number, result.missing) == ("2026-7", ())
        assert session._page.url == "about:blank"
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert _steps() == [
        ("ea-standard-Dbu-Main.do", "ea-new"),
        ("ea-standard-new.do", "dbuAbteilung"),
        ("ea-standard-new.do", "save"),
        ("ea-standard-Dbu-Main.do", "ea-edit-start"),
        ("ea-standard-Dbu-Main.do", "selectedAusbildungsmodulId"),
        ("ea-standard-Dbu-Main.do", "search-selection"),
        ("ea-standard-Dbu-Main.do", "fzg"),
        ("ea-standard-Dbu-Fzg.do", "search-selection"),
        ("ea-standard-Dbu-Fzg.do", "manns"),
        ("ea-standard-Dbu-Manns.do", "search-selection"),
        ("ea-standard-Dbu-Manns.do", "change"),
        ("ea-standard-Dbu-Manns.do", "ausbilderTaetigkeit"),
        ("ea-standard-Dbu-Manns.do", "save"),
        ("ea-standard-Dbu-Manns.do", "change"),
        ("ea-standard-Dbu-Manns.do", "ausbilderTaetigkeit"),
        ("ea-standard-Dbu-Manns.do", "save"),
        ("ea-standard-Dbu-Manns.do", "abschluss"),
        ("ea-standard-Dbu-Abschluss.do", "ea-edit-end"),
    ]
    save = _post("ea-standard-new.do", "save")
    assert save["dbuAbteilung"] == "Jugendfeuerwehr"
    assert (save["eaVDat.date"], save["eaVDat.time"]) == ("13.12.2026", "19:00")
    assert (save["eaBDat.date"], save["eaBDat.time"]) == ("14.12.2026", "00:30")
    assert (save["dbuDienstart"], save["dbuThema"], save["dbuArt"]) == (
        "Übungsdienst", "Modulare Grundlagenausbildung", "Praxis")
    assert (save["db1EiObjName"], save["db1EiPlz"], save["db1EiOrt"]) == ("Sportplatz", "12345", "Musterdorf")
    assert save["dbuBemerkung"] == "Knoten geübt"  # the Kurzbericht, also on the first page
    assert _post("ea-standard-Dbu-Main.do", "selectedAusbildungsmodulId")["selectedAusbildungsmodulId"] == "13"
    training = _post("ea-standard-Dbu-Main.do", "search-selection")
    assert training["selectedPersonIdAusbilderLerneinheit"] == "11"
    assert training["selectedLerneinheitArt"] == "PRAXIS"
    assert _post("ea-standard-Dbu-Fzg.do", "search-selection")["selectionIds"] == "501,502"
    km = _post("ea-standard-Dbu-Fzg.do", "manns")
    # the fake lists the vehicles in reverse order: km must go to the HLF's row
    assert km["fl[1].gefKm"] == "12" and km.get("fl[0].gefKm", "") == ""
    persons = _post("ea-standard-Dbu-Manns.do", "search-selection")
    # 11 is already listed as the Lerneinheit's Ausbilder: not added a second time
    assert (persons["selectionIds"], persons["selectedTaetigkeit"]) == ("12,21", "T")
    assert sorted(W.persons) == ["11", "12", "21"]
    selects = [g for g in W.gets if "action=select" in g]
    assert selects == ["/feueron/ea-standard-Dbu-Manns.do?action=select&id=1011",
                       "/feueron/ea-standard-Dbu-Manns.do?action=select&id=1021"]
    roles = [f["ausbilderTaetigkeit"] for n, sub, f in W.posts if sub == "ausbilderTaetigkeit"]
    assert roles == ["A", "B"]
    saves = [f.get("dauerVorNachbereitung") for n, sub, f in W.posts
             if (n, sub) == ("ea-standard-Dbu-Manns.do", "save")]
    assert saves == ["00:30", None]  # no time given: the field is left alone
    final = _post("ea-standard-Dbu-Abschluss.do", "ea-edit-end")
    assert (final["absVerlauf"], final["absBemerk"], final["verfasser"]) == (
        "Knoten geübt", "keine", "Max Mustermann")


def test_rejected_save_creates_nothing(wizard):
    W.reject_save = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(ReportNotSaved) as info:
            await session.create_report(DRAFT)
        assert info.value.reason == "Beginn fehlt"
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert _steps()[-1] == ("ea-standard-new.do", "save")


def test_failed_step_reports_missing_parts_and_ends_editing(wizard):
    W.drop_vehicles = True  # feueron does not take the vehicles

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert result.number == "2026-7"
        assert result.missing == ("Fahrzeuge", "Personen", "Ausbilder Max Mustermann",
                                  "Betreuer Lena Jung", "Abschluss")
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert _steps()[-1] == ("ea-standard-Dbu-Fzg.do", "ea-edit-end")
    assert not any(n == "ea-standard-Dbu-Manns.do" for n, _ in _steps())


def test_unclear_person_is_skipped_and_listed(wizard):
    draft = dataclasses.replace(
        DRAFT, modul="", vehicles=(),
        persons=(Member("12", "Erika", "Musterfrau"), Member("13", "Erika", "Musterfrau"),
                 Member("11", "Max", "Mustermann")),
        staff=(Staff(Member("12", "Erika", "Musterfrau"), "A", "00:15"),
               Staff(Member("11", "Max", "Mustermann"), "A", "")))

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(draft)
        assert result.missing == ("Ausbilder Erika Musterfrau",)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert [g for g in W.gets if "action=select" in g] == [
        "/feueron/ea-standard-Dbu-Manns.do?action=select&id=1011"]
    assert _steps()[-1] == ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")


def test_http_error_on_save_is_an_unclear_outcome(wizard):
    W.break_at = ("ea-standard-new.do", "save", "500")

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(FeueronUnavailable):  # not ReportNotSaved: it may exist after all
            await session.create_report(DRAFT)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_browser_error_after_save_keeps_the_number(wizard):
    W.break_at = ("ea-standard-Dbu-Fzg.do", "manns", "drop")

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert result.number == "2026-7" and not result.session_ended
        assert result.missing[0] == "Fahrzeuge" and result.missing[-1] == "Abschluss"
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_session_end_after_save_keeps_the_number(wizard):
    W.break_at = ("ea-standard-Dbu-Manns.do", "abschluss", "expire")

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert (result.number, result.missing, result.session_ended) == ("2026-7", ("Abschluss",), True)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_namesake_of_the_trainer_is_still_added(wizard):
    # 12 is the Lerneinheit's Ausbilder (feueron lists her already); 13 has the same name
    draft = dataclasses.replace(
        DRAFT, vehicles=(),
        persons=(Member("12", "Erika", "Musterfrau"), Member("13", "Erika", "Musterfrau")),
        staff=(Staff(Member("12", "Erika", "Musterfrau"), "A", ""),))

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(draft)
        # both are added; with three entries of that name the role cannot be placed safely
        assert result.missing == ("Ausbilder Erika Musterfrau",)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert _post("ea-standard-Dbu-Manns.do", "search-selection")["selectionIds"] == "12,13"
