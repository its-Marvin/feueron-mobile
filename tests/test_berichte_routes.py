"""The Berichte page: Dienstberichte searched in feueron and read, never changed."""
import re

import pytest

from .conftest import login


def test_the_page_searches_nothing_until_asked(client, gateway):
    login(client)
    r = client.get("/dienstberichte")
    assert r.status_code == 200 and "Filter wählen und „Suchen“ tippen." in r.text
    assert gateway.sessions[-1].report_searches == []
    # feueron's preset: from the 1 January of this year; its Abteilungen and the Ortsfeuerwehren
    assert re.search(r'name="von" value="\d{4}-01-01"', r.text)
    assert '<option value="Jugendfeuerwehr">Jugendfeuerwehr</option>' in r.text
    assert '<option value="DEF0001A">Musterdorf, OF</option>' in r.text
    assert 'value="13"' not in r.text  # a Feuerwehr without a code can't be searched
    assert 'href="/dienstberichte"' in client.get("/").text


def test_a_search_lists_the_reports_and_links_them(client, gateway):
    login(client)
    r = client.get("/dienstberichte", params={"suchen": "1", "von": "2026-01-01", "abteilung": "Einsatzabteilung FF",
                                              "status": "gesperrt", "feuerwehr": "DEF0001A"})
    assert r.status_code == 200 and "1 Bericht<" in r.text.replace("1 Bericht</p>", "1 Bericht<")
    [f] = gateway.sessions[-1].report_searches
    assert (f.abteilung, f.von.isoformat(), f.bis, f.status, f.feuerwehr) == (
        "Einsatzabteilung FF", "2026-01-01", None, "gesperrt", "DEF0001A")
    assert "<strong>2026-17 · Übungsdienst – Technische Hilfe</strong>" in r.text
    assert "<small>10.12.2026 19:00 · Einsatzabteilung FF · 1. Zug · Musterdorf, OF</small>" in r.text
    # the answer opens at its hits, and the form sends there again
    assert 'id="treffer">1 Bericht' in r.text and 'action="/dienstberichte#treffer"' in r.text
    assert ('href="/dienstberichte/4711?nr=2026-17&amp;abteilung=Einsatzabteilung+FF&amp;von=2026-01-01'
            '&amp;status=gesperrt&amp;feuerwehr=DEF0001A&amp;suchen=1"') in r.text
    assert "Jugendarbeit" not in r.text


def test_values_feueron_does_not_offer_are_dropped(client, gateway):
    login(client)
    client.get("/dienstberichte", params={"suchen": "1", "von": "2026-01-01", "abteilung": "Gibt es nicht",
                                          "status": "egal", "feuerwehr": "DEF9999"})
    [f] = gateway.sessions[-1].report_searches
    assert (f.abteilung, f.status, f.feuerwehr) == ("", "", "")


@pytest.mark.parametrize(("params", "field", "text"), [
    ({"von": ""}, "von", "ab wann"),
    ({"von": "kaputt"}, "von", "gültiges Datum"),
    ({"von": "2026-02-01", "bis": "2026-01-01"}, "bis", "vor „Von“"),
    ({"von": "2019-01-01", "bis": "2026-01-01"}, "von", "drei Jahre"),
])
def test_wrong_dates_are_refused(client, gateway, params, field, text):
    login(client)
    r = client.get("/dienstberichte", params={"suchen": "1", **params})
    assert r.status_code == 422 and f'id="err-{field}"' in r.text and text in r.text
    assert 'id="treffer"' not in r.text  # stays at the form, with the error
    assert gateway.sessions[-1].report_searches == []


def test_too_many_reports_say_so(client):
    login(client)
    r = client.get("/dienstberichte", params={"suchen": "1", "von": "2026-01-01",
                                              "abteilung": "Altersabteilung, Ehrenabteilung"})
    assert "300 Berichte" in r.text and "bitte Filter enger wählen" in r.text


def test_nothing_found(client):
    login(client)
    r = client.get("/dienstberichte", params={"suchen": "1", "von": "2026-01-01", "abteilung": "Jugendfeuerwehr",
                                              "status": "gesperrt"})
    assert 'id="treffer">Keine Berichte mit diesen Filtern.' in r.text


@pytest.mark.parametrize(("mode", "text"), [("denied", "keine Dienstberichte suchen"),
                                            ("unavailable", "nicht erreichbar")])
def test_without_the_search(client, gateway, mode, text):
    login(client)
    gateway.sessions[-1].berichte_mode = mode
    r = client.get("/dienstberichte", params={"suchen": "1", "von": "2026-01-01"})
    assert text in r.text and 'name="abteilung"' not in r.text
    assert gateway.sessions[-1].report_searches == []


def test_a_report_reads_its_pages(client, gateway):
    login(client)
    r = client.get("/dienstberichte/4711", params={"nr": "2026-17", "suchen": "1", "von": "2026-01-01"})
    assert r.status_code == 200
    assert "<h1 class=\"page-title\">Übungsdienst – Technische Hilfe</h1>" in r.text
    assert "<dt>Bemerkung</dt><dd class=\"pre-line\">Rettungsschere geübt\nzweite Zeile</dd>" in r.text
    assert "<strong>MD_HLF - 14-44-1</strong>" in r.text and "Bes.: 1/8 · Gef.km: 12" in r.text
    assert "Musterfrau, Erika</strong> · Teilnehmer · unter Atemschutz" in r.text
    assert '<small class="block">Tauglichkeit: Einsatzübung unter Atemschutz</small>' in r.text
    assert r.text.count("Tauglichkeit:") == 1  # Max has none
    assert '<p class="muted">2026-17 · 10.12.2026 19:00 – 21:00</p>' in r.text
    assert "10.12.2026 19:30 - 21:00" in r.text
    assert "<dt>Verfasser</dt>" in r.text
    assert 'href="/dienstberichte?von=2026-01-01&amp;suchen=1#treffer"' in r.text  # back to the list
    assert gateway.sessions[-1].report_reads == [("4711", "2026-17")]



def test_a_report_without_vehicles_or_people_says_so(client, gateway):
    login(client)
    gateway.sessions[-1].bericht_mode = "empty"
    r = client.get("/dienstberichte/4711", params={"nr": "2026-17"})
    assert "Keine Fahrzeuge eingetragen." in r.text and "Keine Personen eingetragen." in r.text
    assert "Nicht lesbar" not in r.text
    gateway.sessions[-1].bericht_mode = "unreadable"
    r = client.get("/dienstberichte/4711", params={"nr": "2026-17"})
    assert "Nicht lesbar: Fahrzeuge, Personen." in r.text
    assert "Keine Fahrzeuge" not in r.text and "<h2>Personen" not in r.text

@pytest.mark.parametrize(("report_id", "nr"), [("47x1", "2026-17"), ("4711", ""), ("4711", "17"),
                                                ("4711", "2026-17; DROP"), ("1" * 13, "2026-17")])
def test_bad_report_addresses_are_not_read(client, gateway, report_id, nr):
    login(client)
    r = client.get(f"/dienstberichte/{report_id}", params={"nr": nr})
    assert r.status_code == 404 and "Bitte aus der Liste öffnen" in r.text
    assert gateway.sessions[-1].report_reads == []


@pytest.mark.parametrize(("mode", "status", "text"), [
    ("notfound", 404, "zeigt diesen Bericht nicht"), ("denied", 403, "nicht sehen"),
    ("unavailable", 503, "nicht erreichbar")])
def test_a_report_that_cant_be_read(client, gateway, mode, status, text):
    login(client)
    gateway.sessions[-1].bericht_mode = mode
    r = client.get("/dienstberichte/4711", params={"nr": "2026-17"})
    assert r.status_code == status and text in r.text


def test_a_login_leads_back_to_the_list_without_its_filters(client):
    r = client.get("/dienstberichte", params={"suchen": "1", "abteilung": "Einsatzabteilung FF"})
    assert r.status_code == 303
    assert r.headers["location"] in ("/login?weiter=%2Fdienstberichte", "/login?weiter=/dienstberichte")
