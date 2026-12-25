"""Reading Dienstberichte: feueron's search list and the read-only report pages (layout as
recorded 2026-12-23, values made up)."""
import datetime as dt

import pytest

from feueron_mobile.feueron.berichte import (
    MAX_DAYS,
    ReportFilter,
    SearchOptions,
    fields_from_page,
    filter_from,
    newest_first,
    persons_from_grid,
    rows_from_json,
    search_fields,
    search_options_from_page,
    vehicles_from_page,
)
from feueron_mobile.security import login_target

TODAY = dt.date(2026, 12, 23)

MAIN = """<html><body><form>
<div class="editDiv"><span class="labelSpan" style="width:140px"> Organisation:</span>
<script type="text/javascript"> $(function () { var fwk = "DEF0001"; }); </script>
<span class="requiredSpan"> &nbsp; </span><span class="editSpan" style="width:250px;">
<div id="">Musterdorf, OF</div> </span>
<span class="linkBtnSpan"> &nbsp; </span></div>
<table><tr><td><div class="editDiv"> <span class="labelSpan"> Berichtsnummer:</span>
<span class="requiredSpan"> &nbsp; </span><span class="rechts-dummy"> <span class="editSpan"> <div>2026
</div> </span>&nbsp;</span>
</div></td><td>-</td><td><div class="editDiv"><span class="rechts-dummy"><span class="editSpan"><div>17</div>
</span></span></div></td>
<td><input name="change-berichtnr" type="button" disabled value="Neue Bericht-Nr."></td></tr></table>
<div class="editDiv"><span class="labelSpan">Kostenpflichtig:</span><span class="requiredSpan">&nbsp;</span>
<input type="hidden" name="kostenpflichtig" value="false"><span class="editSpan">
<div class="checkBox" data-property="kostenpflichtig" data-value="false"></div></span></div>
<table><tr><td><div class="editDiv"><span class="labelSpan">Beginn:</span><span class="requiredSpan">&nbsp;
</span>
<span class="editSpan">10.12.2026</span><span class="editSpan">19:00</span></div></td></tr></table>
<div class="editDiv"><span class="labelSpan">Zug/Gruppe:</span><span class="requiredSpan">&nbsp;</span>
<span class="editSpan"> </span></div>
<div class="editDiv"><span class="labelSpan">Ebene:</span><span class="requiredSpan">&nbsp;</span>
<input type="hidden" name="dbuEbene" value="G" id="dbuEbene"><span class="editSpan" style="width:400">
<div class="radioBox" data-value="O"> </div><div> örtlich</div><div style='clear:both;'></div>
<div class="radioBox" data-value="G"> </div><div> Gemeinde</div><div style='clear:both;'></div></span></div>
<div class="editDiv"><span class="labelSpan">Bemerkung:</span><span class="requiredSpan">&nbsp;</span>
<span class="editSpan">Knoten geübt<br>zweite   Zeile</span></div>
</form></body></html>"""


def test_fields_of_a_read_only_page():
    assert fields_from_page(MAIN) == (
        ("Organisation", "Musterdorf, OF"),  # not the script beside the label
        ("Berichtsnummer", "2026-17"),  # year and number, in two spans
        ("Kostenpflichtig", "nein"),  # a checkbox
        ("Beginn", "10.12.2026 19:00"),
        ("Ebene", "Gemeinde"),  # only the chosen radio option
        ("Bemerkung", "Knoten geübt\nzweite Zeile"),  # empty Zug/Gruppe left out
    )
    assert fields_from_page("") == () and fields_from_page("<span class='labelSpan'>X:</span>") == ()


FZG = """<table class="formDataTable" id=fahrzeuge>
<tr class="recordListHeaderRow"><td class="recordListHeaderCell">Fahrzeug</td><td>Bes.</td>
<td>Ausrücken (3)</td><td>Gef.km</td><td>Kstpfl.</td><td></td></tr>
<tr><td>MD_HLF - 14-44-1</td><td>1/8</td>
<td><div class="editDiv"><span class="editSpan">10.12.2026 19:00</span></div></td>
<td>12</td><td><div class="box"><input type="checkbox" name="fl[0].kostenpflichtig"></div></td><td>x</td></tr>
<tr><td></td><td></td></tr></table>"""


def test_vehicles_of_a_report():
    t = vehicles_from_page(FZG)
    assert t.head == ("Fahrzeug", "Bes.", "Ausrücken (3)", "Gef.km", "Kstpfl.")
    assert t.rows == (("MD_HLF - 14-44-1", "1/8", "10.12.2026 19:00", "12", ""),)
    # feueron shows the table with its head without vehicles too: no table is not "no vehicles"
    assert vehicles_from_page("<table id='other'><tr><td>x</td></tr></table>") is None
    assert vehicles_from_page("<table id='fahrzeuge'><tr><td>Fahrzeug</td></tr></table>").rows == ()


LIST = {"totalrows": 3, "rows": [
    {"id": "4711", "berichtnrFull": "2026-17", "eaVDat": "2026-12-10 19:00:00", "dbuAbteilung": "Einsatzabteilung FF",
     "dbuZugGruppe": "", "dbuDienstart": "Übungsdienst", "dbuThema": "Technik",
     "eaClosed": {"label": "gesperrt", "value": "1"}, "eaArt": {"label": "Hauptbericht", "value": "H"},
     "fwk": {"label": "Musterdorf, OF", "value": "DEF0001"}, "db1EiObjName": "Gerätehaus", "db1EiStrasse": ""},
    {"id": "4712", "berichtnrFull": "2026-18", "eaVDat": "2026-12-12 18:00:00",
     "eaClosed": {"label": "", "value": "0"}, "fwk": {"label": "Nordheim, OF", "value": "DEF0002"}},
    {"id": "../4713", "berichtnrFull": "2026-19"},  # not an id: left out
    "garbage",
]}


def test_the_search_list():
    rows, total = rows_from_json(LIST)
    assert total == 3 and [r.id for r in rows] == ["4711", "4712"]
    first = rows[0]
    assert (first.number, first.beginn, first.locked, first.fwk, first.feuerwehr, first.art, first.ort) == (
        "2026-17", dt.datetime(2026, 12, 10, 19), True, "DEF0001", "Musterdorf, OF", "Hauptbericht", "Gerätehaus")
    assert first.title == "Übungsdienst – Technik" and rows[1].title == "Dienstbericht"
    assert not rows[1].locked
    assert [r.id for r in newest_first(rows)] == ["4712", "4711"]
    with pytest.raises(ValueError):
        rows_from_json({"rows": None})


def test_the_reports_people():
    people, total = persons_from_grid({"totalrows": 2, "rows": [
        {"id": "9001", "person": "Mustermann, Max", "funktion": "Ausbilder/Leiter", "zeiten": "wie Bericht",
         "unterAs": "Ja"}, {"id": "x", "person": "Kein, Id"}]})
    assert total == 2 and len(people) == 1
    assert (people[0].name, people[0].funktion, people[0].unter_as) == ("Mustermann, Max", "Ausbilder/Leiter", True)


SEARCH = SearchOptions(("Einsatzabteilung FF", "Jugendfeuerwehr"))


def test_the_filter_takes_only_what_the_form_offers():
    f, errors = filter_from({"abteilung": "Jugendfeuerwehr", "von": "2026-01-01", "bis": "2026-06-30",
                             "status": "offen", "feuerwehr": "DEF0002"}, SEARCH, ("DEF0002",), TODAY)
    assert errors == {}
    assert f == ReportFilter("Jugendfeuerwehr", dt.date(2026, 1, 1), dt.date(2026, 6, 30), "offen", "DEF0002")
    assert search_fields(f) == {"artEinsatz": "E", "dbuAbteilung": "Jugendfeuerwehr", "eaVDat": "01.01.2026",
                                "eaVDatBis": "30.06.2026", "eaClosed": "0", "do_search": "Suche starten",
                                "fwk": "DEF0002"}
    f, _ = filter_from({"abteilung": "Musikzug", "von": "2026-01-01", "status": "x", "feuerwehr": "DEF9"},
                       SEARCH, ("DEF0002",), TODAY)
    assert (f.abteilung, f.status, f.feuerwehr) == ("", "", "")
    assert "fwk" not in search_fields(f) and search_fields(f)["eaVDatBis"] == ""


def test_the_filters_dates():
    def errors(**params):
        return filter_from(params, SEARCH, (), TODAY)[1]
    assert errors(von="2026-01-01") == {}
    assert "von" in errors() and "von" in errors(von="1.1.2026") and "von" in errors(von="1989-12-31")
    assert "bis" in errors(von="2026-03-01", bis="2026-02-01")
    too_long = (TODAY - dt.timedelta(days=MAX_DAYS + 1)).isoformat()
    assert "drei Jahre" in errors(von=too_long)["von"]


def test_the_search_form_gives_its_abteilungen():
    page = ('<select name="dbuAbteilung"><option value=""></option><option value="Einsatzabteilung FF">'
            'Einsatzabteilung FF</option><option value="Musikzug">Musikzug</option></select>')
    assert search_options_from_page(page).abteilungen == ("Einsatzabteilung FF", "Musikzug")


def test_login_targets_of_the_new_pages():
    assert login_target("/dienstberichte") == "/dienstberichte"
    assert login_target("/dienstberichte?abteilung=Einsatzabteilung+FF") is None  # names: not kept
    assert login_target("/dienstberichte/4711") is None
    assert login_target("/tauglichkeiten?ansicht=einweisungen&feuerwehr=11&sort=fzg-501") == \
        "/tauglichkeiten?ansicht=einweisungen&feuerwehr=11&sort=fzg-501"
    assert login_target("/tauglichkeiten?sort=-x") is None


def test_a_reports_time_span_and_its_peoples_tauglichkeiten():
    from feueron_mobile.feueron.berichte import ReportView, persons_from_grid

    def when(*fields):
        return ReportView("1", fields).when
    assert when(("Beginn", "21.12.2026 18:00"), ("Ende", "21.12.2026 19:00")) == "21.12.2026 18:00 – 19:00"
    assert when(("Beginn", "21.12.2026 22:00"), ("Ende", "22.12.2026 01:00")) == \
        "21.12.2026 22:00 – 22.12.2026 01:00"  # another day: with its date
    assert when(("Beginn", "21.12.2026 18:00")) == "21.12.2026 18:00"
    assert when(("Ende", "21.12.2026 19:00")) == "bis 21.12.2026 19:00" and when() == ""
    rows, total = persons_from_grid({"totalrows": 2, "rows": [
        {"id": 1, "person": "Mustermann, Max", "funktion": "Teilnehmer", "erlangteTauglichkeit": "Einweisungsfahrt"},
        {"id": 2, "person": "Musterfrau, Erika", "funktion": "Teilnehmer"}]})  # none: the key is left out
    assert [p.tauglichkeit for p in rows] == ["Einweisungsfahrt", ""] and total == 2


def test_long_texts_say_that_they_were_cut():
    def fields(text):
        return dict(fields_from_page(f'<span class="labelSpan">Bemerkung:</span><span class="editSpan">{text}</span>'))
    assert fields("x" * 4000)["Bemerkung"] == "x" * 4000  # as long as the app's own form allows
    cut = fields("x" * 5001)["Bemerkung"]
    assert cut.startswith("x" * 5000) and cut.endswith("(gekürzt, vollständig in feueron)")
    row = f"<table id='fahrzeuge'><tr><td>Fahrzeug</td></tr><tr><td>{'y' * 400}</td></tr></table>"
    assert "gekürzt" in vehicles_from_page(row).rows[0][0]
