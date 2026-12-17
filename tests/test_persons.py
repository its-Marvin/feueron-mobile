from .conftest import SESSION_COOKIE, login


def test_persons_requires_login(client):
    r = client.get("/personen")
    assert r.status_code == 303 and r.headers["location"] == "/login?weiter=%2Fpersonen"


def test_htmx_request_without_session_gets_hx_redirect(client):
    r = client.get("/personen/suche?q=max", headers={"HX-Request": "true"})
    assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login"


def test_search_full_page_and_partial(client):
    login(client)
    r = client.get("/personen", params={"q": "muster"})
    assert "Max Mustermann" in r.text and "Erika Musterfrau" in r.text
    p = client.get("/personen/suche", params={"q": "erika"})
    assert "Erika Musterfrau" in p.text and "Max Mustermann" not in p.text
    assert "<html" not in p.text  # partial only


def test_short_query_does_not_hit_feueron(client, gateway):
    login(client)
    r = client.get("/personen/suche", params={"q": "m"})
    assert "Mindestens 2 Zeichen" in r.text
    assert gateway.sessions[0].queries == []


def test_query_is_sanitised(client, gateway):
    login(client)
    client.get("/personen/suche", params={"q": "  Max\x00​   Muster " + "x" * 200})
    q = gateway.sessions[0].queries[0]
    assert "\x00" not in q and "​" not in q and len(q) <= 60
    assert q.startswith("Max Muster")


def test_results_are_html_escaped(client, gateway):
    from feueron_mobile.feueron import PersonSummary
    gateway.next_persons = [PersonSummary("1", "<script>alert(1)</script>", "<b>x</b>")]
    login(client)
    r = client.get("/personen/suche", params={"q": "script"})
    assert "<script>alert(1)" not in r.text
    assert "&lt;script&gt;" in r.text


def test_feature_not_ready_is_shown_as_notice(client, gateway):
    gateway.next_mode = "not_ready"
    login(client)
    r = client.get("/personen/suche", params={"q": "max"})
    assert r.status_code == 200 and "noch nicht mit feueron verbunden" in r.text


def test_expired_feueron_session_ends_app_session(client, gateway):
    gateway.next_mode = "expired"
    login(client)
    r = client.get("/personen", params={"q": "max"})
    assert r.status_code == 303 and r.headers["location"] == "/login?grund=abgelaufen&weiter=%2Fpersonen"
    assert gateway.sessions[0].closed
    assert client.app.state.store.__len__() == 0


def test_expired_session_with_htmx(client, gateway):
    gateway.next_mode = "expired"
    login(client)
    r = client.get("/personen/suche", params={"q": "max"}, headers={"HX-Request": "true"})
    assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login?grund=abgelaufen"


def test_forged_session_cookie_is_ignored(client):
    client.cookies.set(SESSION_COOKIE, "forged")
    assert client.get("/personen").status_code == 303


def test_results_link_to_detail_and_keep_query(client):
    login(client)
    r = client.get("/personen/suche", params={"q": "max muster"})
    assert 'href="/personen/1?q=max%20muster"' in r.text


def sections(client, person_id="1"):
    return client.get(f"/personen/{person_id}/abschnitte", headers={"HX-Request": "true"})


def test_person_detail_page(client):
    login(client)
    r = client.get("/personen/1", params={"q": "max"})
    assert r.status_code == 200
    t = r.text
    assert "Max Mustermann" in t and "Oberfeuerwehrmann" in t and "Musterdorf" in t
    assert 'href="tel:01711234567"' in t and 'href="mailto:max@example.org"' in t
    assert "17.05.1990" in t and "bis 7,5 t" in t and "seit 01.03.2008" in t
    assert 'href="/personen?q=max"' in t  # back link keeps the search
    assert "Spind-Nr." in t and "Zuletzt in feueron geändert: 24.11.2026" in t
    # the sections come afterwards (htmx), with their links for the jump bar
    assert 'hx-get="/personen/1/abschnitte"' in t and "Leistungsabzeichen" not in t
    t = sections(client).text
    assert "Leistungsabzeichen Stufe 2" in t and 'href="#abzeichen"' in t
    assert 'id="sprung-abschnitte" class="jump-group" hx-swap-oob="true"' in t
    assert "Feuerwehrmann" in t and "01.03.2008 – 31.12.2014" in t
    # inactive entries are collapsed by default
    history = t.split('id="dienstgrade"')[1].split("</section>")[0]
    assert history.index("<details") < history.index("01.03.2008 – 31.12.2014")
    assert "1 früheren Eintrag anzeigen" in history
    # a rank that starts in the future is neither current nor history
    assert "1 künftigen Eintrag anzeigen" in history
    assert history.index("künftigen") < history.index("Hauptfeuerwehrmann")
    assert history.split("<details")[0].count("Hauptfeuerwehrmann") == 0
    # validity summary flags expired qualifications
    taugl = t.split('id="tauglichkeiten"')[1].split("</section>")[0]
    assert "validity-expired" in taugl and "abgelaufen 30.06.2025" in taugl
    assert "läuft bald ab: 01.02.2027" in taugl  # not only signalled by colour
    # expired more than two years ago: only in the collapsed history
    status = taugl.split("<details")[0]
    assert "G25" not in status and "G25" in taugl.split("<details")[1]
    assert 'href="#fahrerlaubnisse"' in t and "X12AB34CD56" in t and "seit 02.04.2012" in t
    assert 'id="ehrungen"' not in t


def test_person_detail_invalid_and_unknown_ids(client, gateway):
    login(client)
    assert client.get("/personen/abc").status_code == 404
    assert client.get("/personen/12345678901234").status_code == 404
    assert client.get("/personen/999").status_code == 404


def test_person_detail_access_denied(client, gateway):
    gateway.next_mode = "denied"
    login(client)
    r = client.get("/personen/1")
    assert r.status_code == 403 and "nicht sehen" in r.text


def test_person_detail_requires_login_and_handles_expiry(client, gateway):
    assert client.get("/personen/1").status_code == 303
    gateway.next_mode = "expired"
    login(client)
    r = client.get("/personen/1")
    assert r.headers["location"] == "/login?grund=abgelaufen&weiter=%2Fpersonen%2F1"


def test_person_list_without_query_ends_with_feueron_session(client, gateway):
    login(client)
    gateway.sessions[-1].mode = "expired"
    r = client.get("/personen")
    assert r.status_code == 303 and r.headers["location"] == "/login?grund=abgelaufen&weiter=%2Fpersonen"


def test_person_sections_errors_stay_on_the_page(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    # trying again is offered only where it can help
    for mode, text, retry in (("unavailable", "nicht erreichbar", True), ("denied", "nicht sehen", False)):
        fake.sections_mode = mode
        r = sections(client)
        assert r.status_code == 200 and text in r.text and ("Erneut laden" in r.text) is retry
    fake.sections_mode = "partial"
    assert "Nicht geladen (feueron antwortete nicht): Ausweise" in sections(client).text
    fake.sections_mode = ""
    r = sections(client, "999")
    assert r.status_code == 200 and "gibt es nicht" in r.text and "Erneut laden" not in r.text


def test_person_sections_check_the_id(client, gateway):
    login(client)
    assert sections(client, "1x").status_code == 404
    assert sections(client, "1234567890123").status_code == 404
    assert client.get("/personen/1x/abschnitte").status_code == 404
    assert gateway.sessions[0].section_loads == 0


def test_person_page_without_javascript_offers_the_sections(client, gateway):
    """Without JS the lazy part never loads: a <noscript> link leads to the page with them."""
    login(client)
    t = client.get("/personen/1", params={"q": "max"}).text
    assert '<noscript><p class="card section"><a class="btn-secondary" ' \
           'href="/personen/1/abschnitte?q=max">Weitere Angaben anzeigen</a>' in t
    r = client.get("/personen/1/abschnitte", params={"q": "max"})  # what the link opens
    assert r.status_code == 200
    t = r.text
    assert "Max Mustermann" in t and "Leistungsabzeichen Stufe 2" in t and 'href="/personen?q=max"' in t
    # the jump links are in the page itself; nothing is loaded afterwards
    assert '<span id="sprung-abschnitte" class="jump-group"><a href="#' in t
    assert "hx-swap-oob" not in t and "hx-trigger" not in t and "noscript" not in t
    # errors: of the person (no sections asked), or of the sections only
    loads = gateway.sessions[0].section_loads
    assert client.get("/personen/999/abschnitte").status_code == 404
    assert gateway.sessions[0].section_loads == loads
    gateway.sessions[0].sections_mode = "unavailable"
    r = client.get("/personen/1/abschnitte")
    assert r.status_code == 200 and "Max Mustermann" in r.text and "nicht erreichbar" in r.text
    assert 'href="/personen/1/abschnitte" hx-get=' in r.text  # retry works without JS too


def test_person_sections_need_a_session_and_end_with_feueron_session(client, gateway):
    r = sections(client)
    assert r.status_code == 401 and r.headers["HX-Redirect"].startswith("/login")
    login(client)
    gateway.sessions[0].mode = "expired"
    r = client.get("/personen/1/abschnitte",
                   headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/personen/1"})
    assert r.headers["HX-Redirect"] == "/login?grund=abgelaufen&weiter=%2Fpersonen%2F1"
