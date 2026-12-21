"""Back to the page that needed a login, and the form draft kept for the same account."""
from __future__ import annotations

import re

import pytest

from feueron_mobile.security import draft_owner, login_target

from .conftest import csrf_from, login
from .fakes import GOOD_PASS, OTHER_USER


@pytest.mark.parametrize("path", ["/personen", "/personen/12", "/personen/12/ausbildungsfortschritt",
                                  "/tauglichkeiten", "/dienstbericht/neu", "/dienstbericht/fortschritt"])
def test_app_pages_are_login_targets(path):
    assert login_target(path) == path


@pytest.mark.parametrize("path", [None, "", "/", "//evil.example/personen", "https://evil.example/",
                                  "/personen/abc", "/personen?q=Muster", "/dienstbericht",
                                  "/dienstbericht/neu/../../x", "/logout", "/personen/" + "1" * 13,
                                  "\\\\evil.example", "/personen\n", "/tauglichkeiten/tabelle",
                                  "/personen/ausbildungsfortschritt", "/personen/12/ausbildungsfortschritt/x",
                                  "/personen/12/abschnitte"])
def test_other_paths_are_not(path):
    assert login_target(path) is None


@pytest.mark.parametrize("target", ["/tauglichkeiten?ansicht=atemschutz",
                                    "/tauglichkeiten?ansicht=atemschutz&feuerwehr=11&sort=g26&richtung=ab"])
def test_the_tauglichkeiten_choice_comes_along(target):
    assert login_target(target) == target
    assert login_target("/tauglichkeiten?") == "/tauglichkeiten"


@pytest.mark.parametrize("target", [
    "/personen?q=muster",  # only a choice, and only where the page has one
    "/personen/12/ausbildungsfortschritt?q=muster",
    "/dienstbericht/neu?ansicht=x",
    "/tauglichkeiten?q=muster",  # names never
    "/tauglichkeiten?sort=Mustermann",
    "/tauglichkeiten?feuerwehr=Musterdorf%20OF",
    "/tauglichkeiten?sort=uvv&sort=g26",
    "/tauglichkeiten?sort=" + "a" * 21,
    "/tauglichkeiten?sort",
    "/tauglichkeiten?sort=uvv;weiter=//evil.example",
    "/tauglichkeiten?sort=uvv#x",
    "/tauglichkeiten?" + "&".join(f"sort{i}=a" for i in range(5)),
])
def test_other_query_strings_are_not(target):
    assert login_target(target) is None


def test_draft_owner_is_per_account_and_anonymous():
    a = draft_owner("Musterstadt, FF", "Max")
    assert a == draft_owner("Musterstadt, FF", " max ")  # same account, other spelling
    assert a != draft_owner("Musterstadt, FF", "erika")
    assert a != draft_owner("Anderswo, FF", "max")
    assert re.fullmatch(r"[0-9a-f]{32}", a) and "max" not in a


def _weiter(location: str) -> str | None:
    m = re.search(r"[?&]weiter=([^&]+)", location)
    return m.group(1) if m else None


def test_direct_link_leads_to_login_and_back(client):
    resp = client.get("/dienstbericht/neu")
    assert resp.headers["location"] == "/login?weiter=%2Fdienstbericht%2Fneu"
    page = client.get(resp.headers["location"])
    assert 'action="/login?weiter=/dienstbericht/neu"' in page.text
    resp = client.post("/login?weiter=%2Fdienstbericht%2Fneu", data={
        "username": "max", "password": GOOD_PASS, "csrf_token": csrf_from(page.text)})
    assert resp.status_code == 303 and resp.headers["location"] == "/dienstbericht/neu"


def test_failed_login_keeps_the_way_back(client):
    page = client.get("/login?weiter=%2Fpersonen%2F1")
    resp = client.post("/login?weiter=%2Fpersonen%2F1", data={
        "username": "max", "password": "falsch", "csrf_token": csrf_from(page.text)})
    assert resp.status_code == 401 and 'action="/login?weiter=/personen/1"' in resp.text


@pytest.mark.parametrize("weiter", ["%2F%2Fevil.example", "https%3A%2F%2Fevil.example%2F", "%2Flogout"])
def test_login_never_leads_elsewhere(client, weiter):
    page = client.get(f"/login?weiter={weiter}")
    assert "weiter" not in re.search(r'<form method="post" action="([^"]*)"', page.text).group(1)
    resp = client.post(f"/login?weiter={weiter}", data={
        "username": "max", "password": GOOD_PASS, "csrf_token": csrf_from(page.text)})
    assert resp.headers["location"] == "/"


def test_logged_in_user_goes_straight_to_the_target(client):
    login(client)
    assert client.get("/login?weiter=%2Fdienstbericht%2Fneu").headers["location"] == "/dienstbericht/neu"


def test_htmx_request_leads_back_to_its_page(client):
    resp = client.get("/dienstbericht/abteilung?abteilung=x", headers={
        "HX-Request": "true", "HX-Current-URL": "https://testserver/dienstbericht/neu"})
    assert resp.headers["HX-Redirect"] == "/login?weiter=%2Fdienstbericht%2Fneu"
    resp = client.get("/personen/suche?q=x", headers={
        "HX-Request": "true", "HX-Current-URL": "https://evil.example/dienstbericht/neu"})
    assert resp.headers["HX-Redirect"] == "/login"


def test_the_tauglichkeiten_choice_survives_a_login(client):
    resp = client.get("/tauglichkeiten?ansicht=atemschutz&sort=g26&richtung=ab")
    weiter = "%2Ftauglichkeiten%3Fansicht%3Datemschutz%26sort%3Dg26%26richtung%3Dab"
    assert resp.headers["location"] == f"/login?weiter={weiter}"
    page = client.get(resp.headers["location"])
    assert 'action="/login?weiter=/tauglichkeiten%3Fansicht%3Datemschutz%26sort%3Dg26%26richtung%3Dab"' in page.text
    resp = client.post(f"/login?weiter={weiter}", data={
        "username": "max", "password": GOOD_PASS, "csrf_token": csrf_from(page.text)})
    assert resp.headers["location"] == "/tauglichkeiten?ansicht=atemschutz&sort=g26&richtung=ab"


def test_the_tauglichkeiten_table_leads_back_to_the_page_with_its_choice(client):
    # htmx: the page's address; without JavaScript: the table's own address
    resp = client.get("/tauglichkeiten/tabelle?sort=uvv", headers={
        "HX-Request": "true", "HX-Current-URL": "https://testserver/tauglichkeiten?feuerwehr=11&sort=uvv"})
    assert resp.headers["HX-Redirect"] == "/login?weiter=%2Ftauglichkeiten%3Ffeuerwehr%3D11%26sort%3Duvv"
    resp = client.get("/tauglichkeiten/tabelle?ansicht=atemschutz")
    assert resp.headers["location"] == "/login?weiter=%2Ftauglichkeiten%3Fansicht%3Datemschutz"
    # a query that isn't a choice: the page alone; the person search's names never
    resp = client.get("/personen?q=Mustermann")
    assert resp.headers["location"] == "/login?weiter=%2Fpersonen"
    resp = client.get("/tauglichkeiten?q=Mustermann")
    assert resp.headers["location"] == "/login?weiter=%2Ftauglichkeiten"


@pytest.mark.parametrize("path", ["/dienstbericht", "/dienstbericht/entwurf"])
def test_sent_form_leads_back_to_its_page(client, path):
    # no Referer: the app itself sends Referrer-Policy: no-referrer
    resp = client.post(path, data={"kurzbericht": "x"})
    assert _weiter(resp.headers["location"]) == "%2Fdienstbericht%2Fneu"


def test_static_files_carry_their_content_hash(client):
    page = client.get("/login").text
    url = re.search(r'href="(/static/css/app\.css\?v=[0-9a-f]{12})"', page).group(1)
    assert client.get(url).status_code == 200
    assert "/static/js/htmx.min.js?v=" in page


def test_expired_feueron_session_leads_back(client, gateway):
    login(client)
    gateway.sessions[0].mode = "expired"
    resp = client.get("/dienstbericht/neu")
    assert resp.headers["location"] == "/login?grund=abgelaufen&weiter=%2Fdienstbericht%2Fneu"


def test_logout_does_not_lead_back_and_clears_drafts(client):
    page = client.get("/personen") if login(client) else None
    resp = client.post("/logout", data={"csrf_token": csrf_from(page.text)},
                       headers={"Referer": "https://testserver/dienstbericht/neu"})
    assert resp.headers["location"] == "/login?grund=abgemeldet"
    page = client.get(resp.headers["location"])
    assert "data-draft-clear" in page.text and "/static/js/report.js?v=" in page.text
    assert "data-draft-sent" not in page.text
    assert "data-draft-clear" not in client.get("/login").text


def _owner(html: str) -> str:
    return re.search(r'data-draft-owner="([0-9a-f]{32})"', html).group(1)


def test_fresh_form_may_take_a_draft_of_its_own_account(client):
    login(client)
    page = client.get("/dienstbericht/neu")
    assert 'data-draft="fresh"' in page.text
    assert _owner(page.text) == draft_owner("Musterstadt, FF", "max")


def test_draft_comes_back_into_the_form(client):
    login(client)
    page = client.get("/dienstbericht/neu")
    resp = client.post("/dienstbericht/entwurf", data={
        "csrf_token": csrf_from(page.text), "abteilung": "Einsatzabteilung FF",
        "kurzbericht": "Knoten <geübt>", "person": ["12"], "rolle_12": "A", "vn_12": "0:30",
        "modul_1": "1", "modul_2": "13", "report_token": "alt"})
    assert resp.status_code == 200
    assert 'data-draft="restored"' in resp.text and "Deine Eingaben von vorhin" in resp.text
    assert "Knoten &lt;geübt&gt;</textarea>" in resp.text  # escaped like every value
    assert re.search(r'name="person" value="12"\s+checked', resp.text)
    assert 'value="alt"' not in resp.text  # a new one-time token, not the draft's
    assert re.search(r'<li class="module stack"\s*>\s*<label>2\. Ausbildungsmodul', resp.text)
    # nothing went to feueron
    assert client.app.state.store and resp.text.count("Dienstbericht angelegt") == 0


def test_draft_needs_the_csrf_token(client, gateway):
    login(client)
    resp = client.post("/dienstbericht/entwurf", data={"csrf_token": "falsch", "kurzbericht": "x"})
    assert resp.status_code == 400 and gateway.sessions[0].reports == []


def test_draft_owner_differs_for_another_account(client):
    login(client)
    first = _owner(client.get("/dienstbericht/neu").text)
    client.cookies.clear()
    login(client, OTHER_USER)
    assert _owner(client.get("/dienstbericht/neu").text) != first


def test_sent_report_clears_the_draft(client):
    from .test_reports import _form, send
    login(client)
    _, data = _form(client)
    page = send(client, data)
    assert "Dienstbericht angelegt" in page.text and "data-draft-clear" not in page.text
    # only the draft of this form goes: newer drafts and other accounts' drafts stay
    assert f'data-draft-sent="{data["report_token"]}"' in page.text
    assert send(client, data).status_code == 409  # "Bereits gesendet" names it too
    assert f'data-draft-sent="{data["report_token"]}"' in client.post("/dienstbericht", data=data).text


def test_progress_page_keeps_the_sent_draft_until_the_outcome_is_known(client, gateway):
    from .test_reports import _form
    login(client)
    gateway.sessions[0].report_delay = True  # still being entered
    _, data = _form(client)
    client.post("/dienstbericht", data=data)
    page = client.get("/dienstbericht/fortschritt")
    assert "Bericht wird eingetragen" in page.text
    # marked as sent, not removed: if the outcome gets lost, the form comes back (UX-3)
    assert f'data-draft-pending="{data["report_token"]}"' in page.text and "report.js?v=" in page.text
    assert "data-draft-sent" not in page.text
    client.portal.call(gateway.sessions[0].report_release.set)


@pytest.mark.parametrize("shown_at", ["/dienstbericht", "/dienstbericht/entwurf"])
def test_htmx_from_a_form_shown_after_sending_leads_back(client, shown_at):
    resp = client.get("/dienstbericht/abteilung?abteilung=x", headers={
        "HX-Request": "true", "HX-Current-URL": f"https://testserver{shown_at}"})
    assert resp.headers["HX-Redirect"] == "/login?weiter=%2Fdienstbericht%2Fneu"


@pytest.mark.parametrize(("path", "page"), [("/dienstbericht", "/dienstbericht/neu"),
                                            ("/dienstbericht/entwurf", "/dienstbericht/neu"),
                                            ("/logout", "/")])
def test_form_address_opened_as_a_page_leads_to_its_page(client, path, page):
    # e.g. reloading the form after a validation error, or an old tab
    resp = client.get(path)
    assert resp.status_code == 303 and resp.headers["location"] == page
    resp = client.get(path, follow_redirects=True)
    assert resp.status_code == 200 and "/login" in str(resp.url)
    if page != "/":
        assert "weiter=%2Fdienstbericht%2Fneu" in str(resp.url)
    login(client)
    assert client.get(path, follow_redirects=True).status_code == 200


def test_other_methods_stay_not_allowed(client):
    resp = client.put("/dienstbericht")
    assert resp.status_code == 405 and "location" not in resp.headers
