"""The Tauglichkeiten page: Übersicht and Atemschutz of the Einsatzabteilung."""
import pytest

from feueron_mobile.config import Settings

from .conftest import login

HX = {"HX-Request": "true"}


def test_the_overview_leads_there(client):
    login(client)
    assert 'href="/tauglichkeiten"' in client.get("/").text


def test_the_page_loads_the_table_afterwards(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten")
    assert r.status_code == 200
    assert 'hx-get="/tauglichkeiten/tabelle" hx-trigger="load"' in r.text
    assert 'href="/tauglichkeiten/tabelle">Tauglichkeiten anzeigen</a>' in r.text  # without JavaScript
    assert '<option value="uebersicht" selected>Übersicht</option>' in r.text
    assert '<option value="11">Musterdorf, OF</option>' in r.text
    assert gateway.sessions[-1].tauglichkeit_calls == []  # the report is made for the table only


def test_the_overview_table(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", headers=HX)
    assert r.status_code == 200 and "<html" not in r.text
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten"
    assert "4 Personen" in r.text
    assert 'title="Sonder- und Wegerechte">' in r.text and '>Sonder­rechte</a>' in r.text
    assert '<a href="/personen/1">Max Mustermann</a>' in r.text
    assert '<th scope="row" role="rowheader">Fritz Extern</th>' in r.text  # only in the report: no link
    row = r.text.split("Max Mustermann")[1].split("</tr>")[0]
    assert [s.split('"')[0] for s in row.split('class="tg tg-')[1:]] == [
        "ok", "soon", "expired", "ok", "none", "none"]
    assert "läuft ab am" in row and "abgelaufen am" in row and "gültig bis" in row
    assert "Belastungsübung (Strecke): gültig bis" in row  # Atemschutz lists its parts
    assert gateway.sessions[-1].tauglichkeit_calls == [""]


def test_the_atemschutz_view_and_an_ortsfeuerwehr(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "atemschutz", "feuerwehr": "11"}, headers=HX)
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?ansicht=atemschutz&feuerwehr=11"
    assert ">G26.3</a>" in r.text and ">Übung</a>" in r.text and ">UVV</a>" not in r.text
    # only the Gruppe Atemschutz: not Hans (not in it) nor Fritz (only in the report, no id)
    assert "2 Personen der Gruppe „Atemschutz“" in r.text
    assert "Hans Ohnefurcht" not in r.text and "Fritz Extern" not in r.text
    row = r.text.split("Erika Musterfrau")[1].split("</tr>")[0]
    assert [s.split('"')[0] for s in row.split('class="tg tg-')[1:]] == ["ok", "soon", "ok", "ok"]
    assert gateway.sessions[-1].tauglichkeit_calls == ["11"]


def test_without_the_gruppe_atemschutz_everyone_with_an_entry(client, gateway):
    login(client)
    gateway.sessions[-1].tg_gruppen = {}
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "atemschutz"}, headers=HX)
    assert "2 Personen mit einem Eintrag dazu" in r.text
    assert "Max Mustermann" in r.text and "Erika Musterfrau" in r.text
    assert "Hans Ohnefurcht" not in r.text and "Fritz Extern" not in r.text  # Fritz: UVV only
    gateway.sessions[-1].tg_gruppen = {"Atemschutz": frozenset()}
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "atemschutz"}, headers=HX)
    assert "In der Gruppe „Atemschutz“ der Einsatzabteilung ist niemand eingetragen." in r.text


def test_unknown_choices_fall_back(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "x", "feuerwehr": "99"}, headers=HX)
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten"
    assert gateway.sessions[-1].tauglichkeit_calls == [""]  # only Ortsfeuerwehren feueron offers


def order(text: str) -> list[str]:
    names = ["Fritz Extern", "Erika Musterfrau", "Max Mustermann", "Hans Ohnefurcht"]
    return sorted((n for n in names if n in text), key=text.index)


def test_sorted_by_a_column(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"sort": "uvv"}, headers=HX)
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?sort=uvv"
    # nothing first, then by end date; same validity in name order
    assert order(r.text) == ["Erika Musterfrau", "Hans Ohnefurcht", "Max Mustermann", "Fritz Extern"]
    head = r.text.split('aria-sort="ascending"')[1].split("</th>")[0]
    assert ">UVV<" in head and "▲" in head and "sort=uvv&amp;richtung=ab" in head  # again: turned round
    assert r.text.count("aria-sort") == 1 and r.text.count("tg-arrow") == 1
    assert 'href="/tauglichkeiten/tabelle?sort=motorsaege"' in r.text
    assert 'href="/tauglichkeiten/tabelle?"' in r.text  # Name: back to the default order
    # the choice form keeps the order when the view or the Ortsfeuerwehr changes
    assert '<span id="tg-sort" hx-swap-oob="true"><input type="hidden" name="sort" value="uvv"></span>' in r.text

    r = client.get("/tauglichkeiten/tabelle", params={"sort": "uvv", "richtung": "ab"}, headers=HX)
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?sort=uvv&richtung=ab"
    assert order(r.text) == ["Fritz Extern", "Max Mustermann", "Erika Musterfrau", "Hans Ohnefurcht"]
    assert 'aria-sort="descending"' in r.text and "▼" in r.text
    assert 'href="/tauglichkeiten/tabelle?sort=uvv"' in r.text


def test_by_name_both_ways(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", headers=HX)
    assert order(r.text) == ["Fritz Extern", "Erika Musterfrau", "Max Mustermann", "Hans Ohnefurcht"]
    assert 'href="/tauglichkeiten/tabelle?richtung=ab"' in r.text and "▲" in r.text
    r = client.get("/tauglichkeiten/tabelle", params={"richtung": "ab"}, headers=HX)
    assert order(r.text) == ["Hans Ohnefurcht", "Max Mustermann", "Erika Musterfrau", "Fritz Extern"]
    assert 'aria-sort="descending"' in r.text and "▼" in r.text


@pytest.mark.parametrize("params", [{"sort": "x"}, {"sort": "uvv", "ansicht": "atemschutz"}, {"richtung": "auf"}])
def test_a_sort_the_view_lacks_is_by_name(client, params):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params=params, headers=HX)
    assert "sort=" not in r.headers["HX-Replace-Url"] and "richtung" not in r.headers["HX-Replace-Url"]
    assert '<span id="tg-sort" hx-swap-oob="true"></span>' in r.text


def test_the_page_keeps_the_order(client):
    login(client)
    r = client.get("/tauglichkeiten", params={"sort": "atemschutz", "richtung": "ab"})
    assert 'hx-get="/tauglichkeiten/tabelle?sort=atemschutz&amp;richtung=ab"' in r.text  # the table, sorted
    fields = '<input type="hidden" name="sort" value="atemschutz"><input type="hidden" name="richtung" value="ab">'
    assert fields in r.text
    r = client.get("/tauglichkeiten/tabelle", params={"sort": "atemschutz"})  # without JavaScript
    assert r.text.count('id="tg-sort"') == 1 and "hx-swap-oob" not in r.text


def test_without_javascript_the_whole_page(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "atemschutz"})
    assert "<html" in r.text and '<option value="atemschutz" selected>' in r.text
    assert "2 Personen der Gruppe" in r.text and 'hx-trigger="load"' not in r.text


def test_the_filters_choices_missing_still_shows_the_table(client, gateway):
    login(client)
    gateway.sessions[-1].filter_options_mode = "unavailable"
    r = client.get("/tauglichkeiten")
    assert 'name="feuerwehr"' not in r.text and 'name="ansicht"' in r.text


@pytest.mark.parametrize(("mode", "text", "retry"), [
    ("notfound", "keine Einsatzabteilung", False),
    ("denied", "nicht abrufen", False),
    ("unavailable", "nicht erreichbar", True),
])
def test_when_the_report_fails(client, gateway, mode, text, retry):
    login(client)
    gateway.sessions[-1].tauglichkeiten_mode = mode
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "atemschutz"}, headers=HX)
    assert r.status_code == 200 and text in r.text and "<table" not in r.text
    assert ('href="/tauglichkeiten?ansicht=atemschutz">Erneut versuchen' in r.text) is retry


def test_an_ended_session_ends_the_app_session(client, gateway):
    login(client)
    gateway.sessions[-1].mode = "expired"
    r = client.get("/tauglichkeiten/tabelle", headers=HX)
    assert r.status_code == 401 and r.headers["HX-Redirect"].startswith("/login?grund=abgelaufen")
    r = client.get("/tauglichkeiten", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?weiter=%2Ftauglichkeiten"


def test_without_login(client):
    r = client.get("/tauglichkeiten", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?weiter=%2Ftauglichkeiten"


# --- Einweisungen: one column per vehicle ----------------------------------------------------

def test_einweisungen_have_one_column_per_vehicle_of_the_ortsfeuerwehr(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "einweisungen", "feuerwehr": "11"},
                   headers=HX)
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?ansicht=einweisungen&feuerwehr=11"
    assert ">MD_HLF - 14-44-1</a>" in r.text and ">MD_MTW - 14-17-1</a>" in r.text
    assert ">Privatfahrzeug<" not in r.text and "Anhänger Verkehrssicherung" not in r.text
    assert "Feuerwehrhaus" not in r.text
    assert "tg-vertical" in r.text and "Eine Einweisungsfahrt gilt unbefristet" in r.text
    row = r.text.split("Hans Ohnefurcht")[1].split("</tr>")[0]
    assert [s.split('"')[0] for s in row.split('class="tg tg-')[1:]] == ["ok", "ok", "none"]
    assert "Einweisungsfahrt MD_HLF - 14-44-1</strong>: unbefristet" in row
    # Allgemein: any Einweisungsfahrt, its tooltip lists what is entered, newest first
    assert ">Allgemein</a>" in r.text
    general = row.split("Einweisungsfahrt (jedes Fahrzeug)</strong>")[1].split('role="tooltip"')[0]
    assert general.index("ohne Fahrzeug, seit") < general.index("MD_HLF - 14-44-1, seit")
    erika = r.text.split("Erika Musterfrau")[1].split("</tr>")[0]
    assert [s.split('"')[0] for s in erika.split('class="tg tg-')[1:]] == ["ok", "none", "none"]
    assert "Altes LF 8, seit" in erika
    s = gateway.sessions[-1]
    assert s.vehicle_calls == ["11"] and s.tauglichkeit_calls == ["11"]


def test_einweisungen_sort_by_a_vehicle(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", headers=HX,
                   params={"ansicht": "einweisungen", "feuerwehr": "11", "sort": "fzg-501", "richtung": "ab"})
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?ansicht=einweisungen&feuerwehr=11&sort=fzg-501&richtung=ab"
    names = [n for n in ("Hans Ohnefurcht", "Max Mustermann") if n in r.text]
    assert r.text.index("Hans Ohnefurcht") < r.text.index("Max Mustermann") and len(names) == 2
    assert 'aria-sort="descending"' in r.text
    # a sort key of another view, or no vehicle key at all, sorts by name
    r = client.get("/tauglichkeiten/tabelle", headers=HX,
                   params={"ansicht": "einweisungen", "feuerwehr": "11", "sort": "uvv"})
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?ansicht=einweisungen&feuerwehr=11"


def test_einweisungen_of_a_samtgemeinde_need_an_ortsfeuerwehr(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "einweisungen"}, headers=HX)
    assert "Wähle eine Ortsfeuerwehr" in r.text and "<table" not in r.text
    s = gateway.sessions[-1]
    assert s.vehicle_calls == [] and s.tauglichkeit_calls == []  # nothing loaded for it


def test_einweisungen_of_a_login_without_ortsfeuerwehren_use_its_own_vehicles(client, gateway):
    from feueron_mobile.feueron.persons import FilterOptions
    login(client)
    gateway.sessions[-1].filter_options = FilterOptions(abteilungen=("Einsatzabteilung",))
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "einweisungen"}, headers=HX)
    assert ">MD_HLF - 14-44-1</a>" in r.text and "Hans Ohnefurcht" in r.text
    assert gateway.sessions[-1].vehicle_calls == [""]


@pytest.mark.parametrize(("mode", "text", "retry"), [
    ("notfound", "keine Fahrzeugliste", False),
    ("denied", "Fahrzeuge in feueron nicht abrufen", False),
    ("unavailable", "nicht erreichbar", True),
])
def test_einweisungen_when_the_vehicles_dont_load(client, gateway, mode, text, retry):
    login(client)
    gateway.sessions[-1].vehicles_mode = mode
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "einweisungen", "feuerwehr": "11"},
                   headers=HX)
    assert text in r.text and "<table" not in r.text
    assert ("Erneut versuchen" in r.text) == retry
    assert gateway.sessions[-1].tauglichkeit_calls == []


def test_einweisungen_of_a_feuerwehr_without_vehicles(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "einweisungen", "feuerwehr": "12"},
                   headers=HX)
    assert "keine Fahrzeuge" in r.text and "<table" not in r.text


def test_the_overview_has_erste_hilfe_and_fuehrungszeugnis(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", headers=HX)
    assert ">Erste Hilfe</a>" in r.text and ">Führungs­zeugnis</a>" in r.text
    assert "ist keins eingetragen, 3 Jahre ab" in r.text
    row = r.text.split("Hans Ohnefurcht")[1].split("</tr>")[0]
    assert "Führungszeugnis</strong>: abgelaufen am" in row


@pytest.mark.parametrize("settings", [Settings(feueron_organisation="Musterstadt, FF", max_sessions=3,
                                               fuehrungszeugnis_years=5)])
def test_the_length_of_a_fuehrungszeugnis_without_bis_is_configured(client):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", headers=HX)
    assert "ist keins eingetragen, 5 Jahre ab" in r.text
    row = r.text.split("Hans Ohnefurcht")[1].split("</tr>")[0]
    assert "Führungszeugnis</strong>: gültig bis" in row  # 1200 days old: within 5 years


def test_the_table_ends_with_feuerons_session_without_a_request_of_its_own(client, gateway):
    login(client)
    session = gateway.sessions[-1]
    session.cached_choices, session.mode = True, "expired"
    # no Ortsfeuerwehr chosen: nothing is loaded for the Einweisungen
    resp = client.get("/tauglichkeiten/tabelle?ansicht=einweisungen", headers={"HX-Request": "true"})
    assert resp.status_code == 401 and "grund=abgelaufen" in resp.headers["HX-Redirect"]
