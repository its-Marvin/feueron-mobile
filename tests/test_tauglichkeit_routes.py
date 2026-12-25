"""The report form's "Tauglichkeit für alle" (configured with FM_TAUGLICHKEITEN)."""
import re

import pytest
from fastapi.testclient import TestClient

from feueron_mobile.app import create_app
from feueron_mobile.config import Settings
from feueron_mobile.feueron.dienstbericht import PERSON_TAUGLICHKEITEN, Choice

from .conftest import login
from .test_reports import _form, send

CONFIGURED = (("53", "UVV Feuerwehren"), ("1035", "Einweisungsfahrt"))


@pytest.fixture
def settings():
    return Settings(feueron_organisation="Musterstadt, FF", tauglichkeiten=CONFIGURED)


def test_form_offers_the_configured_tauglichkeiten(client):
    login(client)
    page, _ = _form(client)
    assert 'name="tauglichkeit"' in page.text and "Tauglichkeit für alle" in page.text
    assert re.search(r'<option value="53"\s*>UVV Feuerwehren</option>', page.text)
    assert "Einweisungsfahrt" in page.text


def test_form_without_configuration_has_no_tauglichkeit(gateway):
    app = create_app(Settings(feueron_organisation="Musterstadt, FF"), gateway)
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as c:
        login(c)
        assert 'name="tauglichkeit"' not in _form(c)[0].text


def test_chosen_tauglichkeit_goes_to_feueron_and_shows_in_the_result(client, gateway):
    login(client)
    _, data = _form(client)
    page = send(client, dict(data, tauglichkeit="1035", person=["11"]))
    assert gateway.sessions[0].reports[0].tauglichkeit == Choice("1035", "Einweisungsfahrt")
    assert "<dt>Tauglichkeit</dt><dd>Einweisungsfahrt</dd>" in page.text


def test_unknown_tauglichkeit_is_refused(client, gateway):
    login(client)
    _, data = _form(client)
    resp = send(client, dict(data, tauglichkeit="25"))  # feueron knows it, but not configured
    assert resp.status_code == 422 and "Ungültige Tauglichkeit." in resp.text
    assert gateway.sessions[0].reports == []


def test_person_tauglichkeiten_are_offered_in_the_rolle_dropdown(client, gateway):
    login(client)
    page, data = _form(client)
    assert re.search(r'<option value="AGT_UEBUNG"\s*>AGT Übung</option>', page.text)
    assert "AGT Strecke" in page.text and "G26.3" in page.text
    page = send(client, dict(data, person=["11", "12"], rolle_11="AGT_UEBUNG", vn_11="25",
                             rolle_12="G26_3"))
    [(max_, agt), (erika, g26)] = [(pt.member.id, pt.kind) for pt in
                                   gateway.sessions[0].reports[0].person_tauglichkeiten]
    assert (max_, agt, erika, g26) == ("11", PERSON_TAUGLICHKEITEN[0], "12", PERSON_TAUGLICHKEITEN[1])
    assert "<dt>AGT Übung</dt><dd>Max Mustermann · 25 Minuten unter Atemschutz</dd>" in page.text
    assert "<dt>G26.3</dt><dd>Erika Musterfrau</dd>" in page.text


def test_tauglichkeit_for_all_and_of_one_person_is_refused(client, gateway):
    login(client)
    _, data = _form(client)
    resp = send(client, dict(data, tauglichkeit="53", person=["11"], rolle_11="G26_3"))
    assert resp.status_code == 422 and "Nur eine Tauglichkeit pro Person" in resp.text
    assert gateway.sessions[0].reports == []


def test_einweisungsfahrt_names_one_of_the_reports_vehicles(client, gateway):
    login(client)
    page, data = _form(client)
    # every person row offers the form's vehicles for an Einweisungsfahrt
    assert page.text.count('name="fzg_11"') == 1 and 'data-einweisung-fahrzeug' in page.text
    assert re.search(r'<option value="501"\s*>MD_HLF - 14-44-1</option>', page.text.split('name="fzg_11"')[1])
    assert 'name="fahrzeug" value="501"  data-einweisung' in page.text
    # without a ticked vehicle: refused, the field says why
    resp = send(client, dict(data, person=["11"], rolle_11="EINWEISUNGSFAHRT", fzg_11="501"))
    assert resp.status_code == 422 and 'id="err-fzg_11"' in resp.text
    assert re.search(r'<option value="501"\s*selected>', resp.text.split('name="fzg_11"')[1])  # kept
    assert gateway.sessions[0].reports == []
    page = send(client, dict(data, person=["11"], rolle_11="EINWEISUNGSFAHRT", fzg_11="501",
                             fahrzeug=["501"]))
    [pt] = gateway.sessions[0].reports[0].person_tauglichkeiten
    assert (pt.member.id, pt.kind.code, pt.vehicle) == ("11", "EINWEISUNGSFAHRT", "MD_HLF - 14-44-1")
    assert "<dt>Einweisungsfahrt</dt><dd>Max Mustermann · MD_HLF - 14-44-1</dd>" in page.text


def test_youth_rows_have_no_vehicle_for_an_einweisungsfahrt(client):
    login(client)
    r = client.get("/dienstbericht/abteilung", params={"abteilung": "Jugendfeuerwehr"},
                   headers={"HX-Request": "true"})
    assert r.status_code == 200 and "data-einweisung-fahrzeug" not in r.text
