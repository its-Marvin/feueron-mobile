"""Drives the real Playwright gateway through an imitation of feueron's Dienstbuch wizard.

The fake pages are reduced to what the app relies on: forms with their action, a
hidden "submitName", the field names seen in the discovery sessions and the
redirects between the pages. Skipped when Chromium for Playwright is missing.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import html
import threading
import urllib.parse
from http.server import ThreadingHTTPServer

import pytest
from playwright.async_api import Error as PlaywrightError

from feueron_mobile.feueron.dienstbericht import (
    PERSON_TAUGLICHKEITEN,
    Choice,
    Member,
    ModuleSlot,
    PersonTauglichkeit,
    ReportDraft,
    Staff,
    Topic,
    VehicleUse,
)
from feueron_mobile.feueron.errors import (
    FeueronBusy,
    FeueronUnavailable,
    NotFound,
    ReportNotSaved,
    SessionExpired,
)

from .test_playwright_client import FakeFeueron, _settings, _with_gateway

VEHICLES = {"501": "MD_HLF - 14-44-1", "502": "MD_MTW - 14-17-1"}
PEOPLE = {"11": ("Mustermann", "Max", "Einsatzabteilung FF"),
          "12": ("Musterfrau", "Erika", "Einsatzabteilung FF"),
          "21": ("Jung", "Lena", "Jugendfeuerwehr"),
          "13": ("Musterfrau", "Erika", "Musikzug")}  # same name as 12


GRUPPE = {"JFW und Betreuer/innen": ("11", "21")}
MODULES = {"1": "MGA - 1.1 Organisation der Feuerwehr", "13": "MGA - 5.1 Erste Hilfe"}
FUNKTION = {"": "Teilnehmer", "A": "Ausbilder/Leiter", "B": "Betreuer"}
TAUGLICHKEITEN = {"53": "Unterweisung UVV Feuerwehren", "1035": "Einweisungsfahrt",
                  "25": "Einsatzübung unter Atemschutz",
                  "1761": "Eignungsuntersuchung von Atemschutzgeräteträgern",
                  "42": "jährliche Belastungsübung (AS-ÜS)"}
AS_TAETIGKEITEN = ["", "Einsatzübung unter Atemschutz", "jährliche Belastungsübung (AS-ÜS)",
                   "Unterweisung Atemschutz"]


class W:
    """State of the fake wizard (reset for every test)."""

    @classmethod
    def reset(cls):
        cls.posts: list[tuple[str, str, dict]] = []
        cls.gets: list[str] = []
        cls.current_report = False
        cls.reject_save = False
        #: another report used last (read, say): (number, its first page), or None
        cls.used_last: tuple[str, dict] | None = None
        cls.save_lost = False  # True: the save is answered with an error page and saves nothing
        cls.km: dict[str, str] = {}  # vehicle id -> km as saved
        cls.km_refused = False  # True: feueron does not keep the km
        cls.closing: dict = {}  # the Abschluss page as saved
        cls.closing_refused: set[str] = set()  # its fields feueron does not keep
        cls.crash_after_save = ""  # as seen live: saved, then "Interner Fehler (Servlet/JSP)":
        # "redirect" to an error page, or "same" (answered on ea-standard-new.do, as seen live)
        cls.saved: dict = {}  # the first page as saved
        cls.other_report = False  # True: the report page shows another report
        cls.drop_vehicles = False
        cls.break_at: tuple[str, str, str] | None = None  # (page, submitName, "500"|"expire"|"drop")
        cls.error = ""
        cls.abteilung = "Einsatzabteilung FF"
        cls.vehicles: list[str] = []
        cls.persons: list[str] = []
        cls.entries: list[dict] = []  # person entries of the report, as feueron's grid lists them
        cls.strict = False  # True: an entry's save takes only after feueron's reloads (long way)
        cls.refuse: set[str] = set()  # entry ids whose saves never take
        cls.edit_steps: set[str] = set()
        cls.selected = ""
        cls.abt_filter = ""
        cls.gruppe_filter = ""
        cls.bulk_clobbers = False  # True: the bulk change also resets the role (feared, not seen)
        cls.as_entries: list[dict] = []  # the Atemschutz page's entries
        cls.as_selected = ""
        cls.as_refuse = False  # True: saves on the Atemschutz page don't take
        cls.pages_ignored = False  # True: with page_rows, "pagenum" is ignored (always the first rows)
        cls.page_rows = 0  # > 0: the grids send this many rows per page ("pagenum")
        cls.grid_broken = False  # True: the Personen grid answers 500
        cls.pick_missing = ""  # a picker page whose list answers 404
        cls.samtgemeinde = False  # True: the chooser offers Ortsfeuerwehren; only "DEF0001A" has people/vehicles
        cls.pick_fwk = ""  # the Feuerwehr of the last picker search (its form's "fwk")
        cls.tree_fails = 0  # the chooser's tree answers 500 this many times
        cls.drop_auflagen = False  # True: saves forget the Tauglichkeit's "Auflagen Stichwort"


def _read_row(label: str, *values: str) -> str:
    """A field of feueron's report page in read mode (layout as recorded)."""
    cells = "".join(f'<span class="requiredSpan">&nbsp;</span><span class="editSpan"> {v}</span>'
                    for v in values)
    return f'<div class="editDiv"><span class="labelSpan">\t{label}</span>{cells}</div>'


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
            + _select("dbuArt", ["", "Praxis"]) + _select("selectedAusbildungsmodulId", ["", "1", "13"])
            + _select("selectedLerneinheitArt", ["THEORIE", "PRAXIS"], "THEORIE")))

    def _manns_page(self):
        entries = "".join(f'<option value="{e["id"]}">{e["label"]}</option>' for e in W.entries)
        return self._html(_form("ea-standard-Dbu-Manns.do",
            '<input type="hidden" name="selectionIds" value="">'
            + _select("selectedTaetigkeit", ["T", "B"])
            + _select("selectedFunction", ["", "zeiten", "erlangteTauglichkeiten"])
            + '<select name="selectedMenuTauglichkeitIdListEdit"><option value=""></option>'
            + "".join(f'<option value="{k}">{v}</option>' for k, v in TAUGLICHKEITEN.items())
            + '</select>'
            + _select("tauglichkeitVoraussetzungenStatusListEdit", ["", "ERFUELLT", "NICHT_ERFUELLT"])
            + '<input type="hidden" name="recordListModel.selectedItems" value="">'
            + '<select name="selectedMenuTauglichkeitIdSingleEdit"><option value=""></option>'
            + "".join(f'<option value="{k}">{v}</option>' for k, v in TAUGLICHKEITEN.items())
            + '</select>'
            + _select("tauglichkeitVoraussetzungenStatusSingleEdit", ["", "ERFUELLT"])
            + '<input type="text" name="tauglichkeitAuflagenStichwortSingleEdit" maxlength="80" value="'
            + html.escape(next((e.get("auflagen", "") for e in W.entries if e["id"] == W.selected), ""))
            + '">'
            + '<input type="hidden" name="unterAs" value="false">'
            + f'<select name="selectedAusbildungsleiterId"><option value=""></option>{entries}</select>'))

    def _as_page(self):
        return self._html(_form("ea-standard-Dbu-As.do",
            '<input type="text" name="einsUaDat.date" value="14.12.2026">'
            '<input type="text" name="einsUaMin" value="">'
            + _select("tatigkeit", AS_TAETIGKEITEN)
            + _select("tauglichkeitVoraussetzungenStatus", ["ERFUELLT", "NICHT_ERFUELLT"])))

    def _grid(self, rows: list[dict], q: dict):
        """A grid's JSON; with W.page_rows only the requested page (assumed, UNVERIFIED live)."""
        if W.page_rows:
            page = 0 if W.pages_ignored else int(q.get("pagenum", "0"))
            return self._json({"totalrows": len(rows),
                               "rows": rows[page * W.page_rows:(page + 1) * W.page_rows]})
        return self._json({"totalrows": len(rows), "rows": rows})

    def _entry(self) -> dict:
        return next(e for e in W.entries if e["id"] == W.selected)

    def _save_entry(self, form: dict):
        entry = self._entry()
        if entry["id"] in W.refuse:
            return
        if "pending_taugl" in entry and form.get("tauglichkeitVoraussetzungenStatusSingleEdit") == "ERFUELLT":
            entry["taugl"] = entry.pop("pending_taugl")
        if "tauglichkeitAuflagenStichwortSingleEdit" in form and not W.drop_auflagen:
            entry["auflagen"] = form["tauglichkeitAuflagenStichwortSingleEdit"]
        if form.get("unterAs") == "true" and not entry.get("as"):
            entry["as"] = True  # feueron lists the entry on the Atemschutz page, still empty
            W.as_entries.append({"id": str(500000 + len(W.as_entries)), "label": entry["label"],
                                 "min": "", "taet": ""})
        if "pending_role" in entry:
            entry["role"] = entry.pop("pending_role")
        if "dauerVorNachbereitung" in form:
            entry["vn"] = form["dauerVorNachbereitung"]
        if "selectedPersonAusbildungsmodulId" not in form:
            return
        if W.strict and not {"zeitHerkunft", "selectedPersonAusbildungsmodulId"} <= W.edit_steps:
            return  # feueron needs its reloads first: the short way doesn't take
        if form.get("zeitHerkunft") == "frei":
            entry["zeiten"] = (f'{form["einsVDat.date"]} {form["einsVDat.time"]} - '
                               f'{form["einsBDat.date"]} {form["einsBDat.time"]}')
        entry.update(role=form.get("ausbilderTaetigkeit", ""), modul=form["selectedPersonAusbildungsmodulId"],
                     art=form["selectedPersonLerneinheitArt"], leiter=form["selectedPersonAusbildungsleiterId"])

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
        if name == "fehler.do":
            return self._html("<h2>Interner Fehler (Servlet/JSP)</h2>")
        if name == "ea-standard-Dbu-Main.do":
            # read mode: the number and the first page are plain text, as on the real page
            f = dict(W.saved, dbuThema="Atemschutz") if W.other_report else W.saved
            number = "7"
            if W.used_last and not W.saved:
                number, f = W.used_last
            return self._html(_form("ea-standard-Dbu-Main.do",
                '<span>Berichtsnummer:</span><span><div>\n 2026</div></span>&nbsp;</td>'
                f'<td> - </td><td><div>\n {number}</div></td>'
                + "".join(_read_row(label, *values) for label, values in (
                    ("Abteilung:", (f.get("dbuAbteilung"),)),
                    ("Beginn:", (f.get("eaVDat.date"), f.get("eaVDat.time"))),
                    ("Ende:", (f.get("eaBDat.date"), f.get("eaBDat.time"))),
                    ("Dienstart:", (f.get("dbuDienstart"),)),
                    ("Thema:", (f.get("dbuThema"),))))))
        if name == "ea-standard-Dbu-Fzg.do":
            # the crew follows the name, as recorded
            rows = "".join(f'<tr><td>{i + 1}. {VEHICLES[v]} - 0/1/5</td><td>'
                           f'<input name="fl[{i}].gefKm" value="{W.km.get(v, "")}"></td></tr>'
                           for i, v in enumerate(reversed(W.vehicles)))
            return self._html(_form("ea-standard-Dbu-Fzg.do", f"<table>{rows}</table>"))
        if name == "ea-standard-Dbu-Manns.do":
            if q.get("submitName") == "listdata.data":  # the grid of person entries
                rows = [{"id": e["id"], "person": e["label"], "funktion": FUNKTION[e["role"]],
                         "lerneinheiten": f'{MODULES[e["modul"]]}: {e["art"].title()}' if e["modul"] else "",
                         "zeiten": e["zeiten"], "dauerVorNachbereitung": e["vn"],
                         "unterAs": "Ja" if e.get("as") else "Nein",
                         **({"erlangteTauglichkeit": TAUGLICHKEITEN[e["taugl"]]} if e.get("taugl") else {})}
                        for e in W.entries]
                if W.grid_broken:
                    return self._json({}, 500)
                return self._grid(rows, q)
            if q.get("action") == "select":
                W.selected = q.get("id", "")
            return self._manns_page()
        if name == "ea-standard-Dbu-As.do":
            if q.get("submitName") == "listdata.data":
                rows = [{"id": a["id"], "person": a["label"], "einsUaMin": a["min"],
                         "tatigkeit": a["taet"]} for a in W.as_entries]
                return self._grid(rows, q)
            if q.get("action") == "select":
                W.as_selected = q.get("id", "")
            return self._as_page()
        if name == "ea-standard-Dbu-Abschluss.do":
            return self._html(_form("ea-standard-Dbu-Abschluss.do",
                f'<textarea name="absBemerk">{html.escape(W.closing.get("absBemerk", ""))}</textarea>'
                f'<textarea name="absVerlauf">{html.escape(W.closing.get("absVerlauf", ""))}</textarea>'
                f'<input name="verfasser" value="{html.escape(W.closing.get("verfasser", ""))}">'))
        if name == "kombimenu.do":
            W.abt_filter = q.get("abteilung", "")
            return self._html("<table><tr onClick=\"select('','')\"></tr>"
                              "<tr onClick=\"select('%C3%9Cbungsdienst','Modulare Grundlagenausbildung')\"></tr>"
                              "</table>")
        if name == "fwkedit.do":  # the pickers' Feuerwehr chooser: a popup, then its tree
            if "filterslength" not in q:
                return self._html("<html><body>Auswahl der Organisation</body></html>")
            if W.tree_fails:
                W.tree_fails -= 1
                return self._json({}, 500)
            own = {"label": "Musterdorf, OF", "value": {"caption": "Musterdorf, OF", "fwk": "DEF0001"}}
            if W.samtgemeinde:
                own = {"label": "«Musterdorf, SG»", "value": {"caption": "«Musterdorf, SG»", "fwk": "DEF000*****"},
                       "items": [{"label": "«Übergeordnete Einheiten»", "value": {"caption": "x", "fwk": "DEF000U****"},
                                  "items": [{"label": "ELW", "value": {"caption": "üE-ELW", "fwk": "DEF000U1"}}]},
                                 {"label": "Nordheim, OF", "value": {"caption": "Nordheim, OF", "fwk": "DEF0001A"}},
                                 {"label": "Musterdorf, SG", "value": {"caption": "Musterdorf, SG", "fwk": "DEF0001"}}]}
            return self._json([{"id": "rootNode", "label": "Auswahl der Organisation", "value": {}, "items": [own]}])
        if name in ("simple-pv-search.do", "simple-prStamm-search.do", "simple-adr-search.do"):
            if q.get("submitName") == "listdata.data":
                if name == W.pick_missing:
                    return self._json({}, 404)
                if W.samtgemeinde and name != "simple-adr-search.do" and W.pick_fwk != "DEF0001A":
                    return self._json({"totalrows": 0, "rows": []})  # the Samtgemeinde's own unit
                if name == "simple-pv-search.do":
                    rows = [{"nachname": n, "vorname": v, "geburt": "2000-01-01 00:00:00", "id": pid}
                            for pid, (n, v, abt) in PEOPLE.items()
                            if (abt == W.abt_filter if W.abt_filter else pid in GRUPPE.get(W.gruppe_filter, ()))]
                elif name == "simple-prStamm-search.do":
                    rows = [{"listCaption": c, "id": vid} for vid, c in VEHICLES.items()]
                else:
                    rows = [{"name1": "Feuerwehrhaus Musterdorf", "fwk": {"label": "Musterdorf, OF"}, "id": "900"}]
                return self._json({"totalrows": len(rows), "rows": rows})
            # like feueron: the search form's Feuerwehr comes from the address
            fwk = html.escape(q.get("fwk", ""))
            return self._html(_form(name, _select("abt", [""]) + f'<input type="hidden" name="fwk" value="{fwk}">'))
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
            if kind == "error_page":  # feueron's error page, away from the report's pages
                return self._redirect("/feueron/fehler.do")
            self.close_connection = True  # "drop": no answer at all
            return
        if name == "ea-standard-new.do":
            if sub == "dbuAbteilung":
                W.abteilung = form["dbuAbteilung"]
            if sub == "save":
                if W.reject_save:
                    W.error = "Beginn fehlt"
                    return self._new_page()
                if W.save_lost:
                    return self._html("<h2>Interner Fehler (Servlet/JSP)</h2>")
                W.current_report = True
                W.saved = dict(form)
                if W.crash_after_save == "same":
                    return self._html("<h2>Interner Fehler (Servlet/JSP)</h2>")
                if W.crash_after_save:
                    return self._redirect("/feueron/fehler.do")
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
                if not W.km_refused:
                    W.km = {v: form.get(f"fl[{i}].gefKm", "") for i, v in enumerate(reversed(W.vehicles))}
                return self._redirect("/feueron/ea-standard-Dbu-Manns.do?fl[0].x=1")
            return self._redirect("/feueron/ea-standard-Dbu-Fzg.do")
        if name == "ea-standard-Dbu-Manns.do":
            if sub == "search-selection":
                for pid in form["selectionIds"].split(","):
                    W.persons.append(pid)
                    n = sum(1 for e in W.entries if e["pid"] == pid)
                    W.entries.append({"id": str(1000 * (n + 1) + int(pid)), "pid": pid,
                                      "label": f"{PEOPLE[pid][0]}, {PEOPLE[pid][1]}", "role": "",
                                      "modul": "", "art": "", "zeiten": "wie Bericht...", "vn": "",
                                      "leiter": ""})
            if sub == "change":
                W.edit_steps = set()
            if sub == "selectedMenuTauglichkeitIdSingleEdit":
                self._entry()["pending_taugl"] = form[sub]
            if sub == "as":
                return self._redirect("/feueron/ea-standard-Dbu-As.do")
            if sub in ("zeitHerkunft", "ausbilderTaetigkeit", "selectedPersonAusbildungsmodulId"):
                W.edit_steps.add(sub)
                if sub == "ausbilderTaetigkeit":  # the old way (no modules) saves only the time
                    self._entry()["pending_role"] = form["ausbilderTaetigkeit"]
            if sub == "save":
                self._save_entry(form)
            if sub == "doit" and form.get("selectedFunction") == "erlangteTauglichkeiten":
                assert form["tauglichkeitVoraussetzungenStatusListEdit"] == "ERFUELLT"
                ids = form["recordListModel.selectedItems"].split(",")
                for e in W.entries:
                    if e["id"] in ids:
                        e["taugl"] = form["selectedMenuTauglichkeitIdListEdit"]
                        if W.bulk_clobbers:
                            e["role"] = ""
            if sub == "fzg":
                return self._redirect("/feueron/ea-standard-Dbu-Fzg.do")
            if sub == "abschluss":
                return self._redirect("/feueron/ea-standard-Dbu-Abschluss.do?x=1")
            return self._manns_page()
        if name == "ea-standard-Dbu-As.do":
            if sub == "manns":
                return self._redirect("/feueron/ea-standard-Dbu-Manns.do")
            if sub == "save" and not W.as_refuse:
                assert form["tauglichkeitVoraussetzungenStatus"] == "ERFUELLT"
                a = next(a for a in W.as_entries if a["id"] == W.as_selected)
                a.update(min=form["einsUaMin"], taet=form["tatigkeit"])
            return self._as_page()
        if name == "ea-standard-Dbu-Abschluss.do":
            W.closing = {k: v for k, v in form.items() if k not in W.closing_refused}
            return self._redirect("/feueron/ea-standard-Dbu-Abschluss.do")
        if name in ("simple-pv-search.do", "simple-prStamm-search.do") and sub == "do_search":
            W.pick_fwk = form.get("fwk", "")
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


def test_a_samtgemeinde_login_searches_each_feuerwehr_when_asked(wizard):
    W.samtgemeinde = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.report_options()
        # the chooser's Feuerwehren, the Ortsfeuerwehren first; not the "*" groups
        assert [(f.value, f.label) for f in options.feuerwehren] == [
            ("DEF0001A", "Nordheim, OF"), ("DEF0001", "Musterdorf, SG"), ("DEF000U1", "üE-ELW")]
        assert options.per_feuerwehr and options.vehicles == ()
        assert not any(n == "simple-prStamm-search.do" for n, _, _ in W.posts)  # none loaded yet
        topics, members = await session.report_abteilung("Einsatzabteilung FF")
        assert topics and members == ()  # people come per Feuerwehr
        assert not any(n == "simple-pv-search.do" for n, _, _ in W.posts)
        # a Feuerwehr: its search sends its fwk, as feueron's chooser sets it
        people = await session.report_members("Einsatzabteilung FF", "DEF0001A")
        assert sorted(m.name for m in people) == ["Erika Musterfrau", "Max Mustermann"]
        search = _post("simple-pv-search.do", "do_search")
        assert (search["fwk"], search["abt"]) == ("DEF0001A", "Einsatzabteilung FF")
        assert any("simple-pv-search.do?" in g and "fwk=DEF0001A" in g for g in W.gets)
        vehicles = await session.report_vehicles("DEF0001A")
        assert [v.label for v in vehicles] == ["MD_HLF - 14-44-1", "MD_MTW - 14-17-1"]
        assert _post("simple-prStamm-search.do", "do_search")["fwk"] == "DEF0001A"
        assert await session.report_vehicles("DEF0001") == ()  # the Samtgemeinde's own unit
        staff = await session.report_gruppe("JFW und Betreuer/innen", "DEF0001A")
        assert [m.name for m in staff] == ["Lena Jung", "Max Mustermann"]
        # never a Feuerwehr the chooser did not offer
        for bad in ("DEF0002", "DEF000*****", ""):
            with pytest.raises(NotFound):
                await session.report_vehicles(bad)
            with pytest.raises(NotFound):
                await session.report_members("Einsatzabteilung FF", bad)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_vehicles_of_a_feuerwehr_for_the_einweisungen(wizard):
    W.samtgemeinde = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        assert (await session.person_filter_options()).fwk_of("11") == "DEF0001A"
        vehicles = await session.feuerwehr_vehicles("11")  # organisation id -> its unit code
        assert [v.label for v in vehicles] == ["MD_HLF - 14-44-1", "MD_MTW - 14-17-1"]
        assert _post("simple-prStamm-search.do", "do_search")["fwk"] == "DEF0001A"
        for bad in ("", "12", "13", "99"):  # the Samtgemeinde itself; not in the chooser; no code
            with pytest.raises(NotFound):
                await session.feuerwehr_vehicles(bad)
        with pytest.raises(ValueError):
            await session.feuerwehr_vehicles("1 OR 1")
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_vehicles_of_a_login_with_one_feuerwehr(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        assert [v.label for v in await session.feuerwehr_vehicles("")] == [
            "MD_HLF - 14-44-1", "MD_MTW - 14-17-1"]
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_a_failed_chooser_is_not_taken_for_one_feuerwehr(wizard):
    # feueron not answering must not give a Samtgemeinde the empty form for the cache's 10 minutes
    W.samtgemeinde = True
    W.tree_fails = 1

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(FeueronUnavailable):
            await session.report_options()
        options = await session.report_options()  # nothing was kept: read again
        assert options.per_feuerwehr and len(options.feuerwehren) == 3
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_one_feuerwehr_loads_as_before(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        options = await session.report_options()
        assert [f.value for f in options.feuerwehren] == ["DEF0001"] and not options.per_feuerwehr
        assert len(options.vehicles) == 2
        assert any("fwkedit.do" in g for g in W.gets)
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
        ("ea-standard-Dbu-Main.do", "fzg"),
        ("ea-standard-Dbu-Fzg.do", "search-selection"),
        ("ea-standard-Dbu-Fzg.do", "manns"),
        ("ea-standard-Dbu-Manns.do", "fzg"),  # back once, to see which km feueron kept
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
    assert save.get("selectedAusbildungsmodulId", "") == ""  # no Lerneinheit on the first page any more
    assert save["selectedLerneinheitArt"] == ""  # feueron presets it; no Lerneinheit on page 1
    assert _post("ea-standard-Dbu-Fzg.do", "search-selection")["selectionIds"] == "501,502"
    km = _post("ea-standard-Dbu-Fzg.do", "manns")
    # the fake lists the vehicles in reverse order: km must go to the HLF's row
    assert km["fl[1].gefKm"] == "12" and km.get("fl[0].gefKm", "") == ""
    persons = _post("ea-standard-Dbu-Manns.do", "search-selection")
    assert (persons["selectionIds"], persons["selectedTaetigkeit"]) == ("11,12,21", "T")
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


def test_value_feueron_does_not_offer_stops_before_saving(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(ReportNotSaved) as info:  # seen live: such a value crashed feueron
            await session.create_report(dataclasses.replace(DRAFT, art="KATS"))
        assert "dbuArt" in info.value.reason
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert ("ea-standard-new.do", "save") not in _steps() and not W.current_report


def test_debug_dir_keeps_the_page_of_a_failed_step(wizard, tmp_path):
    W.reject_save = True

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(ReportNotSaved):
            await session.create_report(DRAFT)
        await session.close()

    settings = dataclasses.replace(_settings(wizard), debug_dir=str(tmp_path / "dumps"))
    asyncio.run(_with_gateway(settings, run))
    pages = sorted(p.name for p in (tmp_path / "dumps").iterdir())
    assert [p.split(".", 1)[1] for p in pages] == ["html", "png", "sent.txt"]
    assert pages[0].endswith("save.html")
    sent = (tmp_path / "dumps" / pages[2]).read_text(encoding="utf-8").splitlines()
    assert "submitName=save" in sent and "dbuThema=Modulare Grundlagenausbildung" in sent
    assert not any(line.startswith("OWASP-CSRFTOKEN") for line in sent)
    assert "Beginn fehlt" in (tmp_path / "dumps" / pages[0]).read_text(encoding="utf-8")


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
        DRAFT, vehicles=(),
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


@pytest.mark.parametrize("crash", ["same", "redirect"])
def test_error_page_after_save_finds_the_report_again(wizard, crash):
    W.crash_after_save = crash

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert (result.number, result.missing) == ("2026-7", ())
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert ("ea-standard-Dbu-Main.do", "ea-edit-start") in _steps()


def test_error_page_after_save_with_another_report_is_an_unclear_outcome(wizard):
    W.crash_after_save = "same"
    W.other_report = True  # the Dienstbuch reopens a report that is not ours

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(FeueronUnavailable):  # ours may exist: never "not saved"
            await session.create_report(DRAFT)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert ("ea-standard-Dbu-Main.do", "ea-edit-start") not in _steps()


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


# --- Ausbildungsmodule: one entry per person and module ------------------------

START = dt.datetime(2026, 12, 14, 19, 0)
EA_DRAFT = dataclasses.replace(
    DRAFT, abteilung="Einsatzabteilung FF", vehicles=(),
    beginn=START, ende=START + dt.timedelta(hours=2),
    modules=(ModuleSlot("1", MODULES["1"], "THEORIE", START, START + dt.timedelta(hours=1)),
             ModuleSlot("13", MODULES["13"], "PRAXIS", START + dt.timedelta(hours=1),
                        START + dt.timedelta(hours=2))),
    persons=(Member("11", "Max", "Mustermann"), Member("12", "Erika", "Musterfrau")),
    staff=(Staff(Member("11", "Max", "Mustermann"), "A", "01:00"),))


def _entered(draft):
    progress = []

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(draft, lambda *p: progress.append(p))
        await session.close()
        return result
    return asyncio.run(_with_gateway(_settings(wizard_url[0]), run)), progress


wizard_url: list[str] = [""]


@pytest.fixture
def ea(wizard):
    wizard_url[0] = wizard
    return wizard


def _entries():
    return [(e["label"], e["modul"], e["art"], e["zeiten"], e["role"], e["vn"], e["leiter"])
            for e in W.entries]


def test_modules_give_every_person_an_entry_per_module(ea):
    result, progress = _entered(EA_DRAFT)
    assert (result.number, result.missing) == ("2026-7", ())
    assert _entries() == [
        ("Mustermann, Max", "1", "THEORIE", "14.12.2026 19:00 - 14.12.2026 20:00", "A", "00:30", "1011"),
        ("Musterfrau, Erika", "1", "THEORIE", "14.12.2026 19:00 - 14.12.2026 20:00", "", "", "1011"),
        ("Mustermann, Max", "13", "PRAXIS", "14.12.2026 20:00 - 14.12.2026 21:00", "A", "00:30", "2011"),
        ("Musterfrau, Erika", "13", "PRAXIS", "14.12.2026 20:00 - 14.12.2026 21:00", "", "", "2011"),
    ]  # "Ausgebildet durch": the Ausbilder's entry of the same module; 1:00 split in two
    manns = [sub for n, sub in _steps() if n == "ea-standard-Dbu-Manns.do"]
    # the short way took: open, change, save; no reloads of feueron's page
    assert manns == ["search-selection"] + ["change", "save"] * 2 + ["search-selection"] \
        + ["change", "save"] * 2 + ["abschluss"]
    assert not any(n == "ea-standard-Dbu-Main.do" and sub == "selectedAusbildungsmodulId"
                   for n, sub in _steps())
    texts = [t for t, _, _ in progress if t]
    assert "Modul 1 von 2: Personen hinzufügen" in texts and "Modul 2 von 2: Erika Musterfrau (2 von 2)" in texts
    done, total = progress[-1][1:]
    assert done == total == 4 + 2 * 3  # Eröffnung, Bearbeitung, Fahrzeuge, Abschluss; 2 × (add + 2)


def test_entries_take_the_long_way_when_the_short_one_does_not_take(ea):
    W.strict = True
    result, _ = _entered(EA_DRAFT)
    assert result.missing == ()
    assert [e[1:5] for e in _entries()] == [
        ("1", "THEORIE", "14.12.2026 19:00 - 14.12.2026 20:00", "A"),
        ("1", "THEORIE", "14.12.2026 19:00 - 14.12.2026 20:00", ""),
        ("13", "PRAXIS", "14.12.2026 20:00 - 14.12.2026 21:00", "A"),
        ("13", "PRAXIS", "14.12.2026 20:00 - 14.12.2026 21:00", "")]
    # the Ausbilder's entry went through every reload feueron's own page does
    first = [sub for n, sub in _steps() if n == "ea-standard-Dbu-Manns.do"][:12]
    assert first == ["search-selection", "change", "save", "change", "save",
                     "change", "zeitHerkunft", "ausbilderTaetigkeit",
                     "selectedPersonAusbildungsmodulId", "save", "change", "zeitHerkunft"]


def test_an_entry_that_never_takes_is_listed(ea):
    W.refuse = {"2012"}  # Erika's entry of the second module
    result, _ = _entered(EA_DRAFT)
    assert result.missing == ("Modul 2 von 2: Erika Musterfrau",)
    assert _steps()[-1] == ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")  # the rest went on


def test_namesakes_in_modules_lose_only_their_role(ea):
    draft = dataclasses.replace(
        EA_DRAFT, modules=EA_DRAFT.modules[:1], ende=START + dt.timedelta(hours=1),
        persons=(Member("12", "Erika", "Musterfrau"), Member("13", "Erika", "Musterfrau")),
        staff=(Staff(Member("12", "Erika", "Musterfrau"), "A", ""),))
    draft = dataclasses.replace(draft, modules=(dataclasses.replace(
        draft.modules[0], ende=draft.ende),))
    result, _ = _entered(draft)
    assert result.missing == ("Ausbilder Erika Musterfrau (Modul)",)
    assert [(e[1], e[4]) for e in _entries()] == [("1", ""), ("1", "")]  # both in the module


def test_people_not_added_stop_the_module(ea):
    W.break_at = ("ea-standard-Dbu-Manns.do", "search-selection", "drop")
    result, _ = _entered(EA_DRAFT)
    assert result.missing == (f"Modul 1 ({MODULES['1']})", f"Modul 2 ({MODULES['13']})", "Abschluss")


def test_namesake_of_the_trainer_is_still_added(wizard):
    # 12 is an Ausbilder; 13 has the same name
    draft = dataclasses.replace(
        DRAFT, vehicles=(),
        persons=(Member("12", "Erika", "Musterfrau"), Member("13", "Erika", "Musterfrau")),
        staff=(Staff(Member("12", "Erika", "Musterfrau"), "A", ""),))

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(draft)
        # both are added; with two entries of that name the role cannot be placed safely
        assert result.missing == ("Ausbilder Erika Musterfrau",)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert _post("ea-standard-Dbu-Manns.do", "search-selection")["selectionIds"] == "12,13"


UVV = Choice("53", "UVV")


def _tauglichkeiten():
    return {e["id"]: e.get("taugl", "") for e in W.entries}


def test_tauglichkeit_goes_on_the_first_module_entries_only(ea):
    result, progress = _entered(dataclasses.replace(EA_DRAFT, tauglichkeit=UVV))
    assert result.missing == ()
    assert _tauglichkeiten() == {"1011": "53", "1012": "53", "2011": "", "2012": ""}
    bulk = [f for n, sub, f in W.posts if sub == "doit"]
    assert [f["recordListModel.selectedItems"] for f in bulk] == ["1011,1012"]
    assert [e[4] for e in _entries()] == ["A", "", "A", ""]  # roles untouched
    assert _steps()[-2:] == [("ea-standard-Dbu-Manns.do", "abschluss"),
                             ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")]
    done, total = progress[-1][1:]
    assert done == total == 4 + 2 * 3 + 1
    assert "Tauglichkeit (UVV) eintragen" in [t for t, _, _ in progress]


def test_tauglichkeit_without_modules_reaches_everyone(wizard):
    wizard_url[0] = wizard
    result, _ = _entered(dataclasses.replace(DRAFT, tauglichkeit=UVV))
    assert result.missing == ()
    assert set(_tauglichkeiten().values()) == {"53"} and len(W.entries) == len(DRAFT.persons)


def test_tauglichkeit_feueron_does_not_offer_is_missing(ea):
    result, _ = _entered(dataclasses.replace(EA_DRAFT, tauglichkeit=Choice("99", "Gibt es nicht")))
    assert result.missing == ("Tauglichkeit (Gibt es nicht)",)
    assert not any(sub == "doit" for _, sub, _ in W.posts)
    assert _steps()[-1] == ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")  # the rest went on


def test_tauglichkeit_that_changes_an_entry_is_reported(ea):
    W.bulk_clobbers = True  # the bulk change also reset the Ausbilder's role
    result, _ = _entered(dataclasses.replace(EA_DRAFT, tauglichkeit=UVV))
    assert result.missing == ("Tauglichkeit: Mustermann, Max",)



# --- Tauglichkeiten of single people (AGT Übung, G26.3, AGT Strecke) ------------

AGT, G26, STRECKE, EINWEISUNG = PERSON_TAUGLICHKEITEN
MAX, ERIKA = Member("11", "Max", "Mustermann"), Member("12", "Erika", "Musterfrau")
OWN_DRAFT = dataclasses.replace(
    EA_DRAFT, staff=(), persons=(MAX, ERIKA),
    person_tauglichkeiten=(PersonTauglichkeit(MAX, AGT, "20"), PersonTauglichkeit(ERIKA, G26)))


def test_einweisungsfahrt_names_its_vehicle_in_auflagen(ea):
    draft = dataclasses.replace(OWN_DRAFT, person_tauglichkeiten=(
        PersonTauglichkeit(MAX, EINWEISUNG, "", "MD_HLF - 14-44-1"),))
    result, _ = _entered(draft)
    assert result.missing == ()
    first = next(e for e in W.entries if e["id"] == "1011")
    assert (first["taugl"], first.get("auflagen")) == ("1035", "MD_HLF - 14-44-1")
    assert all(not e.get("auflagen") for e in W.entries if e["id"] != "1011")
    save = [f for n, sub, f in W.posts if (n, sub) == ("ea-standard-Dbu-Manns.do", "save")
            and f.get("tauglichkeitVoraussetzungenStatusSingleEdit") == "ERFUELLT"][0]
    assert save["tauglichkeitAuflagenStichwortSingleEdit"] == "MD_HLF - 14-44-1"
    # the entry is opened again to read what feueron kept, then left
    steps = _steps()
    i = steps.index(("ea-standard-Dbu-Manns.do", "selectedMenuTauglichkeitIdSingleEdit"))
    assert steps[i:i + 3] == [("ea-standard-Dbu-Manns.do", "selectedMenuTauglichkeitIdSingleEdit"),
                              ("ea-standard-Dbu-Manns.do", "save"), ("ea-standard-Dbu-Manns.do", "change")]


def test_einweisungsfahrt_whose_vehicle_feueron_does_not_keep_is_missing(ea):
    W.drop_auflagen = True
    draft = dataclasses.replace(OWN_DRAFT, person_tauglichkeiten=(
        PersonTauglichkeit(MAX, EINWEISUNG, "", "MD_HLF - 14-44-1"),))
    result, _ = _entered(draft)
    assert result.missing == ("Einweisungsfahrt Max Mustermann (MD_HLF - 14-44-1)",)


def _atemschutz():
    return [(a["label"], a["min"], a["taet"]) for a in W.as_entries]


def test_own_tauglichkeiten_go_on_the_first_entry_with_the_agt_time(ea):
    result, progress = _entered(OWN_DRAFT)
    assert result.missing == ()
    assert _tauglichkeiten() == {"1011": "25", "1012": "1761", "2011": "", "2012": ""}
    assert [e.get("as", False) for e in W.entries] == [True, False, False, False]
    assert _atemschutz() == [("Mustermann, Max", "20", "Einsatzübung unter Atemschutz")]
    assert [e[4] for e in _entries()] == ["", "", "", ""]  # both are Teilnehmer
    # as the owner showed it: choose (feueron reloads), save; open again, save unter Atemschutz
    steps = _steps()
    first = steps.index(("ea-standard-Dbu-Manns.do", "selectedMenuTauglichkeitIdSingleEdit"))
    assert steps[first:first + 4] == [
        ("ea-standard-Dbu-Manns.do", "selectedMenuTauglichkeitIdSingleEdit"),
        ("ea-standard-Dbu-Manns.do", "save"), ("ea-standard-Dbu-Manns.do", "change"),
        ("ea-standard-Dbu-Manns.do", "save")]
    assert _post("ea-standard-Dbu-Manns.do", "selectedMenuTauglichkeitIdSingleEdit")[
        "selectedMenuTauglichkeitIdSingleEdit"] == "25"
    assert steps[-6:] == [
        ("ea-standard-Dbu-Manns.do", "as"), ("ea-standard-Dbu-As.do", "change"),
        ("ea-standard-Dbu-As.do", "save"), ("ea-standard-Dbu-As.do", "manns"),
        ("ea-standard-Dbu-Manns.do", "abschluss"), ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")]
    done, total = progress[-1][1:]
    assert done == total == 4 + 2 * 3 + 2 + 1  # + one per person + Atemschutz
    assert "AGT Übung Max Mustermann eintragen" in [t for t, _, _ in progress]


def test_agt_strecke_without_modules(wizard):
    wizard_url[0] = wizard
    draft = dataclasses.replace(DRAFT, abteilung="Einsatzabteilung FF", staff=(), persons=(MAX,),
                                person_tauglichkeiten=(PersonTauglichkeit(MAX, STRECKE, "45"),))
    result, _ = _entered(draft)
    assert result.missing == ()
    assert _tauglichkeiten() == {"1011": "42"}
    assert _atemschutz() == [("Mustermann, Max", "45", "jährliche Belastungsübung (AS-ÜS)")]


def test_atemschutz_entry_that_does_not_take_is_missing(ea):
    W.as_refuse = True
    result, _ = _entered(OWN_DRAFT)
    assert result.missing == ("Atemschutz: Max Mustermann",)
    assert _tauglichkeiten()["1011"] == "25"
    assert _steps()[-1] == ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")  # the rest went on


def test_own_tauglichkeit_feueron_does_not_offer_is_missing(ea):
    unknown = dataclasses.replace(AGT, tauglichkeit="99")
    draft = dataclasses.replace(OWN_DRAFT, person_tauglichkeiten=(
        PersonTauglichkeit(MAX, unknown, "20"), PersonTauglichkeit(ERIKA, G26)))
    result, _ = _entered(draft)
    assert result.missing == ("AGT Übung Max Mustermann",)
    assert _tauglichkeiten()["1012"] == "1761" and W.as_entries == []
    assert not any(n == "ea-standard-Dbu-As.do" for n, _ in _steps())  # nobody to enter there
    assert _steps()[-1] == ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")


def test_own_tauglichkeit_of_a_namesake_is_missing(ea):
    twin = Member("13", "Erika", "Musterfrau")
    draft = dataclasses.replace(OWN_DRAFT, persons=(MAX, ERIKA, twin),
                                person_tauglichkeiten=(PersonTauglichkeit(ERIKA, G26),))
    result, _ = _entered(draft)
    assert result.missing == ("G26.3 Erika Musterfrau",)
    assert set(_tauglichkeiten().values()) == {""}


# --- paths of the wizard that only go wrong live ---------------------------------


def test_grid_rows_on_several_pages_are_all_read(ea):
    W.page_rows = 1  # one row per page: every list takes several requests
    result, _ = _entered(OWN_DRAFT)
    assert result.missing == ()
    assert _tauglichkeiten() == {"1011": "25", "1012": "1761", "2011": "", "2012": ""}
    assert _atemschutz() == [("Mustermann, Max", "20", "Einsatzübung unter Atemschutz")]
    assert any("pagenum=3" in g for g in W.gets)


def test_unreadable_grid_stops_the_module(ea):
    W.grid_broken = True
    result, _ = _entered(EA_DRAFT)
    assert result.number == "2026-7"
    assert result.missing[0].startswith("Modul 1") and result.missing[-1] == "Abschluss"
    assert _steps()[-1] == ("ea-standard-Dbu-Manns.do", "ea-edit-end")  # editing ended


def test_atemschutz_with_two_free_rows_for_one_person_is_missing(ea):
    # an entry for Max is already on the Atemschutz page without a Tätigkeit
    W.as_entries.append({"id": "499999", "label": "Mustermann, Max", "min": "", "taet": ""})
    result, _ = _entered(OWN_DRAFT)
    assert result.missing == ("Atemschutz: Max Mustermann",)
    assert all(a["taet"] == "" for a in W.as_entries)  # neither row was guessed
    assert _steps()[-1] == ("ea-standard-Dbu-Abschluss.do", "ea-edit-end")


def test_session_ending_while_leaving_edit_mode_is_reported(wizard):
    W.drop_vehicles = True  # the step fails ...
    W.break_at = ("ea-standard-Dbu-Fzg.do", "ea-edit-end", "expire")  # ... and so does the way out

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert (result.number, result.session_ended) == ("2026-7", True)
        assert result.missing[0] == "Fahrzeuge"
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_step_ending_on_an_error_page_does_not_try_to_end_editing_there(wizard):
    W.break_at = ("ea-standard-Dbu-Fzg.do", "manns", "error_page")

    async def run(gw):
        session = await gw.login("max", "geheim")
        result = await session.create_report(DRAFT)
        assert (result.number, result.session_ended) == ("2026-7", False)
        assert result.missing[0] == "Fahrzeuge"
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
    assert not any(sub == "ea-edit-end" for _, sub in _steps())


@pytest.mark.parametrize("trouble", ["list_404", "500", "drop", "error_page"])
def test_picker_trouble_is_feueron_unavailable(wizard, trouble):
    if trouble == "list_404":
        W.pick_missing = "simple-prStamm-search.do"
    else:
        W.break_at = ("simple-prStamm-search.do", "do_search", trouble)

    async def run(gw):
        session = await gw.login("max", "geheim")
        with pytest.raises(FeueronUnavailable):
            await session.report_options()
        # feueron's pages are left again (after a dropped connection: Chrome's error page)
        assert not session._page.url.startswith(wizard)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


# --- review of 2026-12-25 ------------------------------------------------------------------

def _enter(url, draft=DRAFT):
    """The result of entering `draft`."""
    async def run(gw):
        session = await gw.login("max", "geheim")
        out.append(await session.create_report(draft))
        await session.close()
    out: list = []
    asyncio.run(_with_gateway(_settings(url), run))
    return out[0]


#: The first page of somebody else's report of the same evening: DRAFT's values.
SAME_EVENING = {"dbuAbteilung": "Jugendfeuerwehr", "eaVDat.date": "13.12.2026", "eaVDat.time": "19:00",
                "eaBDat.date": "14.12.2026", "eaBDat.time": "00:30", "dbuDienstart": "Übungsdienst",
                "dbuThema": "Modulare Grundlagenausbildung"}


@pytest.mark.parametrize("number", ["5", "?"])  # "?": the reopened report shows no number
def test_a_failed_save_never_writes_into_the_report_read_before(wizard, number):
    W.current_report, W.used_last, W.save_lost = True, (number, SAME_EVENING), True
    with pytest.raises(FeueronUnavailable):  # unclear: the user is asked to check
        _enter(wizard)
    assert ("ea-standard-Dbu-Main.do", "ea-edit-start") not in _steps()
    assert W.vehicles == [] and W.persons == []


def test_a_crash_after_saving_finds_the_new_report_although_another_was_read(wizard):
    W.current_report, W.used_last, W.crash_after_save = True, ("5", SAME_EVENING), "same"
    result = _enter(wizard)
    assert (result.number, result.missing) == ("2026-7", ())


def test_the_report_read_last_is_not_taken_for_the_new_one(wizard):
    W.crash_after_save = "same"

    async def run(gw):
        session = await gw.login("max", "geheim")
        session._pages.last_read = "2026-7"
        with pytest.raises(FeueronUnavailable):
            await session.create_report(DRAFT)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_kilometres_go_to_the_vehicle_with_exactly_that_name(wizard, monkeypatch):
    # one name is the start of the other, and feueron lists the longer one first
    monkeypatch.setitem(VEHICLES, "501", "MD_MTW - 14-17-1")
    monkeypatch.setitem(VEHICLES, "502", "MD_MTW - 14-17-10")
    draft = dataclasses.replace(DRAFT, vehicles=(VehicleUse("501", VEHICLES["501"], "12"),
                                                 VehicleUse("502", VEHICLES["502"], "34")))
    assert _enter(wizard, draft).missing == ()
    assert W.km == {"501": "12", "502": "34"}


def test_kilometres_feueron_does_not_keep_are_missing(wizard):
    W.km_refused = True
    result = _enter(wizard)
    assert result.missing == ("Kilometer MD_HLF - 14-44-1",) and len(W.persons) == 3  # the rest went on


def test_kilometres_that_cannot_be_read_back_are_missing(wizard):
    W.break_at = ("ea-standard-Dbu-Manns.do", "fzg", "500")
    result = _enter(wizard)
    assert result.missing == ("Kilometer MD_HLF - 14-44-1",) and len(W.persons) == 3


def test_a_role_feueron_does_not_keep_is_missing(wizard):
    W.refuse = {"1011"}  # Max's entry: his saves never take
    assert _enter(wizard).missing == ("Ausbilder Max Mustermann",)


def test_closing_texts_feueron_does_not_keep_are_missing(wizard):
    W.closing_refused = {"absBemerk"}
    draft = dataclasses.replace(DRAFT, vorkommnisse="Schlauch geplatzt")
    assert _enter(wizard, draft).missing == ("Abschluss: Besondere Vorkommnisse",)


def test_a_grid_with_rows_missing_is_not_taken_for_all(wizard):
    W.page_rows, W.pages_ignored = 1, True  # three people, always the first one sent
    result = _enter(wizard)
    assert "Ausbilder Max Mustermann" in result.missing


def test_nobody_waits_for_a_report_being_entered(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        await session.report_options()  # kept
        job = asyncio.create_task(session.create_report(DRAFT))
        await asyncio.sleep(0.05)
        assert not job.done()
        assert (await session.report_options()).fwk == "DEF0001"  # from the cache, at once
        with pytest.raises(FeueronBusy):
            await asyncio.wait_for(session.report_search_options(), 1)
        await session.check_alive()  # feueron's API needs no page
        assert (await job).missing == ()
        await session.report_abteilung("Jugendfeuerwehr")  # and the page is free again
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


async def _kill_browser(gw):
    """As when the system kills Chromium for lack of memory (this test's own one only)."""
    cdp = await gw._browser.new_browser_cdp_session()
    with contextlib.suppress(PlaywrightError):
        await cdp.send("Browser.crash")
    for _ in range(100):
        if not gw.healthy():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("the browser still runs")


def test_a_dead_browser_ends_its_sessions_and_is_started_again(wizard):
    async def run(gw):
        old, idle = await gw.login("max", "geheim"), await gw.login("max", "geheim")
        assert gw.healthy()
        await _kill_browser(gw)
        with pytest.raises(SessionExpired):
            await old.check_alive()
        with pytest.raises(SessionExpired):
            await idle.report_options()
        await old.close()  # no error
        first, second = await asyncio.gather(gw.login("max", "geheim"), gw.login("max", "geheim"))
        assert gw.healthy()
        await first.check_alive()
        await second.check_alive()
        await _kill_browser(gw)
        await gw._pw.stop()  # Playwright's own process gone as well
        await gw.recover()
        assert gw.healthy()
        await (await gw.login("max", "geheim")).check_alive()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_a_browser_that_does_not_start_is_an_outage(wizard, monkeypatch):
    async def run(gw):
        await _kill_browser(gw)

        async def broken(pw):
            raise PlaywrightError("no memory")
        monkeypatch.setattr(gw, "_launch", broken)
        with pytest.raises(FeueronUnavailable):
            await gw.login("max", "geheim")
        assert not gw.healthy()
        monkeypatch.undo()
        await gw.recover()
        assert gw.healthy()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_a_browser_that_dies_while_entering_keeps_the_number(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        killed: list[asyncio.Task] = []

        def progress(text, done, total):
            if text.startswith("Personen") and not killed:
                killed.append(asyncio.ensure_future(_kill_browser(gw)))
        result = await session.create_report(DRAFT, progress)
        await killed[0]
        assert result.number == "2026-7" and result.session_ended and "Abschluss" in result.missing

    asyncio.run(_with_gateway(_settings(wizard), run))


async def _crash(session):
    """The page's own process dies, as when memory runs out; Chromium goes on."""
    with contextlib.suppress(PlaywrightError):
        await session._page.goto("chrome://crash")
    for _ in range(100):  # Chromium reports it a moment later
        if session._crashed:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the page did not crash")


def test_a_crashed_page_is_replaced(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")
        for use in (session.report_options, lambda: session.report_abteilung("Jugendfeuerwehr")):
            await _crash(session)
            await use()
        await _crash(session)
        assert (await session.create_report(DRAFT)).number == "2026-7"
        assert len(session._context.pages) == 1  # the dead ones are closed
        await _crash(session)
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))


def test_a_page_that_crashes_in_use_is_an_outage_once(wizard):
    async def run(gw):
        session = await gw.login("max", "geheim")

        async def work(pages):
            await _crash(session)
            await pages.content()
        with pytest.raises(FeueronUnavailable):  # not the end of the session
            await session._with_page(work)
        await session.report_options()
        await session.close()

    asyncio.run(_with_gateway(_settings(wizard), run))
