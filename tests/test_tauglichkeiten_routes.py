"""The Tauglichkeiten page: Übersicht and Atemschutz of the Einsatzabteilung."""
import pytest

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
    assert 'title="Sonder- und Wegerechte">Sonder­rechte</th>' in r.text
    assert '<a href="/personen/1">Max Mustermann</a>' in r.text
    assert "<th scope=\"row\">Fritz Extern</th>" in r.text  # only in the report: no link
    row = r.text.split("Max Mustermann")[1].split("</tr>")[0]
    assert [s.split('"')[0] for s in row.split('class="tg tg-')[1:]] == ["ok", "soon", "expired", "ok"]
    assert "läuft ab am" in row and "abgelaufen am" in row and "gültig bis" in row
    assert "Belastungsübung (Strecke): gültig bis" in row  # Atemschutz lists its parts
    assert gateway.sessions[-1].tauglichkeit_calls == [""]


def test_the_atemschutz_view_and_an_ortsfeuerwehr(client, gateway):
    login(client)
    r = client.get("/tauglichkeiten/tabelle", params={"ansicht": "atemschutz", "feuerwehr": "11"}, headers=HX)
    assert r.headers["HX-Replace-Url"] == "/tauglichkeiten?ansicht=atemschutz&feuerwehr=11"
    assert ">G26.3</th>" in r.text and ">Übung</th>" in r.text and ">UVV</th>" not in r.text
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
