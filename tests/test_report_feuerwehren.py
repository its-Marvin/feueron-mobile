"""Dienstbericht with a Samtgemeinde login: vehicles and people per Feuerwehr, loaded when opened."""
import re

from .conftest import csrf_from, login
from .fakes import REPORT_TOPICS
from .test_reports import ABT, send

PEOPLE = "/dienstbericht/feuerwehr/personen"
VEHICLES = "/dienstbericht/feuerwehr/fahrzeuge"
HX = {"HX-Request": "true"}


def samtgemeinde(client, gateway):
    gateway.next_feuerwehren = True
    login(client)
    return gateway.sessions[0]


def people(client, fwk, fuer=ABT, geladen=(), abteilung=ABT, **extra):
    params = [("fwk", fwk), ("fuer", fuer), ("abteilung", abteilung), *(("geladen", g) for g in geladen),
              *extra.items()]
    return client.get(PEOPLE, params=params, headers=HX)


def test_one_feuerwehr_loads_directly_as_before(client, gateway):
    login(client)
    t = client.get("/dienstbericht/neu").text
    assert "fire-group" not in t and "Erika" in t and "MD_HLF" in t
    assert gateway.sessions[0].fire_loads == []


def test_several_feuerwehren_are_folded_and_nothing_loads_before_one_is_opened(client, gateway):
    fake = samtgemeinde(client, gateway)
    t = client.get("/dienstbericht/neu").text
    # one group per Feuerwehr, for the vehicles and for the people; all folded
    assert t.count('<details class="fire-group" >') == 6 and "fire-group\" open" not in t
    assert t.count("<summary>Nordheim, OF</summary>") == 2 and "Musterdorf, Samtgemeinde" in t
    assert f'hx-get="{PEOPLE}?fwk=DEF0001A&amp;fuer=Einsatzabteilung%20FF"' in t
    assert f'hx-get="{VEHICLES}?fwk=DEF0001B"' in t
    # one after the other, so a group knows the ones loaded before it
    assert 'hx-trigger="toggle from:closest details"' in t and 'hx-sync="closest section:queue all"' in t
    assert "Erika" not in t and "NH_LF" not in t and fake.fire_loads == []


def test_opening_a_feuerwehr_loads_its_people_and_nobody_twice(client, gateway):
    fake = samtgemeinde(client, gateway)
    t = people(client, "DEF0001A").text
    assert '<input type="hidden" name="geladen" value="DEF0001A|Einsatzabteilung FF">' in t
    assert "Nord, Nora" in t and "Musterfrau, Erika" in t
    assert 'name="rolle_61"' in t  # with the roles of the report's Abteilung
    # Südheim also lists Erika: she is on the form already
    t = people(client, "DEF0001B", geladen=["DEF0001A|" + ABT]).text
    assert "Süd, Sven" in t and "Erika" not in t
    assert ("personen", "DEF0001B") in fake.fire_loads


def test_only_the_feuerwehren_and_abteilungen_of_the_form_are_loaded(client, gateway):
    fake = samtgemeinde(client, gateway)
    assert people(client, "DEF9999").text == ""  # not in feueron's chooser
    assert people(client, "DEF0001A", fuer="Musikzug").text == ""  # not an Abteilung of the form
    assert client.get(VEHICLES, params={"fwk": "../x"}, headers=HX).text == ""
    assert fake.fire_loads == []


def test_opening_a_feuerwehr_loads_its_vehicles(client, gateway):
    samtgemeinde(client, gateway)
    t = client.get(VEHICLES, params={"fwk": "DEF0001A"}, headers=HX).text
    assert '<input type="hidden" name="fahrzeuge_geladen" value="DEF0001A">' in t
    assert 'name="fahrzeug" value="601"' in t and 'name="km_601"' in t
    t = client.get(VEHICLES, params={"fwk": "DEF0001"}, headers=HX).text
    assert "feueron liefert hier keine Fahrzeuge." in t


def test_a_failed_load_says_so_and_can_be_retried(client, gateway):
    fake = samtgemeinde(client, gateway)
    fake.fire_mode = "unavailable"
    r = people(client, "DEF0001A")
    assert r.status_code == 200 and "feueron ist gerade nicht erreichbar." in r.text
    assert "Erneut laden" in r.text and 'hx-target="closest .fire-load"' in r.text
    r = client.get(VEHICLES, params={"fwk": "DEF0001A"}, headers=HX)
    assert "nicht erreichbar" in r.text and 'hx-get="/dienstbericht/feuerwehr/fahrzeuge?fwk=DEF0001A"' in r.text


def test_an_ended_session_ends_the_app_session(client, gateway):
    fake = samtgemeinde(client, gateway)
    fake.mode = "expired"
    r = people(client, "DEF0001A")
    assert r.status_code in (200, 401) and "Nord" not in r.text
    assert client.get("/dienstbericht/neu").headers["location"].startswith("/login")


def _form(client):
    page = client.get("/dienstbericht/neu")
    token = re.search(r'name="report_token" value="([^"]+)"', page.text).group(1)
    return {"csrf_token": csrf_from(page.text), "report_token": token, "abteilung": ABT,
            "datum": "2026-12-13", "beginn": "19:00", "ende": "21:00", "thema": REPORT_TOPICS[ABT][1].key}


def test_a_report_with_people_and_vehicles_of_opened_feuerwehren(client, gateway):
    fake = samtgemeinde(client, gateway)
    data = {**_form(client), "geladen": ["DEF0001A|" + ABT, "DEF0001B|" + ABT],
            "fahrzeuge_geladen": "DEF0001B", "person": ["61", "71"], "rolle_61": "T", "rolle_71": "T",
            "fahrzeug": "701", "km_701": "12"}
    send(client, data)
    draft = fake.reports[-1]
    assert sorted(p.id for p in draft.persons) == ["61", "71"]
    assert [v.id for v in draft.vehicles] == ["701"]


def test_people_of_a_feuerwehr_not_loaded_are_not_accepted(client, gateway):
    fake = samtgemeinde(client, gateway)
    data = {**_form(client), "person": "61", "fahrzeug": "601"}
    r = send(client, data)
    assert r.status_code == 422 and not fake.reports


def test_the_form_comes_back_with_the_feuerwehren_loaded(client, gateway):
    samtgemeinde(client, gateway)
    form = _form(client)
    data = {"csrf_token": form["csrf_token"], "abteilung": ABT, "geladen": "DEF0001A|" + ABT,
            "fahrzeuge_geladen": "DEF0001A", "person": "61", "fahrzeug": "601"}
    t = client.post("/dienstbericht/entwurf", data=data).text
    # the loaded groups open, with their people and vehicles, the others still folded
    assert t.count('<details class="fire-group" open>') == 2 and t.count('<details class="fire-group" >') == 4
    assert 'name="person" value="61" checked' in t and 'name="fahrzeug" value="601" checked' in t


def test_another_abteilung_is_offered_per_feuerwehr(client, gateway):
    fake = samtgemeinde(client, gateway)
    t = client.get("/dienstbericht/weitere", params={"abteilung": ABT, "weitere": "Musikzug"},
                   headers=HX).text
    assert '<input type="hidden" name="weitere_abteilung" value="Musikzug">' in t
    assert t.count('<details class="fire-group" >') == 3 and "fuer=Musikzug" in t
    t = people(client, "DEF0001B", fuer="Musikzug", weitere_abteilung="Musikzug").text
    assert "Tuba, Tom" in t and '<input type="hidden" name="geladen" value="DEF0001B|Musikzug">' in t
    assert ("personen", "DEF0001B") in fake.fire_loads


def test_youth_reports_bring_the_feuerwehrs_staff_along(client, gateway):
    samtgemeinde(client, gateway)
    t = people(client, "DEF0001A", fuer="Jugendfeuerwehr", abteilung="Jugendfeuerwehr").text
    # the Jugendfeuerwehr and its Warte and Betreuer of that Feuerwehr, each once
    assert "Jung, Jana" in t and "Wart, Wolf" in t and t.count("Jung, Jana") == 1


def test_an_abteilung_the_form_does_not_have_loads_nothing(client, gateway):
    fake = samtgemeinde(client, gateway)
    # passed along as an added Abteilung, but feueron doesn't offer it
    assert people(client, "DEF0001A", fuer="Foo", weitere_abteilung="Foo").text == ""
    assert fake.fire_loads == []


def test_youth_forms_ask_for_the_staff_only_per_feuerwehr(client, gateway):
    fake = samtgemeinde(client, gateway)
    t = client.get("/dienstbericht/abteilung", params={"abteilung": "Jugendfeuerwehr"}, headers=HX).text
    # not the Samtgemeinde's own unit: the Warte and Betreuer come in each Feuerwehr's group
    assert all(fwk for _, fwk in fake.gruppe_calls) and "JFW und Betreuer/innen" not in t
    assert '<span class="count">' not in t.split('id="personen"', 1)[1].split("</h2>", 1)[0]


def test_many_people_on_the_form_are_not_refused(client, gateway):
    # two fields per person on the form (role, time), ticked or not: hundreds with several Feuerwehren
    samtgemeinde(client, gateway)
    form = _form(client)
    many = {f"{k}_{i}": "" for i in range(1000, 1600) for k in ("rolle", "vn")}
    r = client.post("/dienstbericht/entwurf", data={"csrf_token": form["csrf_token"], "abteilung": ABT, **many})
    assert r.status_code == 200 and "<form" in r.text
    r = client.post("/dienstbericht", data={**form, **many})
    assert r.status_code == 303  # taken as a report, not refused for its size
