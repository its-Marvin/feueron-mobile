"""The Ausbildungsfortschritt on the person page: offered to trainees, loaded only when asked for."""
from __future__ import annotations

from .conftest import login


def sections(client, person_id="1"):
    return client.get(f"/personen/{person_id}/abschnitte", headers={"HX-Request": "true"})


def progress(client, person_id="1"):
    return client.get(f"/personen/{person_id}/ausbildungsfortschritt", headers={"HX-Request": "true"})


def test_only_trainees_get_the_button_and_nothing_loads_before_it_is_tapped(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    assert "Ausbildungsfortschritt" not in sections(client).text
    fake.trainee = True
    t = sections(client).text
    assert 'id="ausbildungsfortschritt"' in t and "Ausbildungsfortschritt anzeigen" in t
    assert 'hx-get="/personen/1/ausbildungsfortschritt"' in t
    # inside the Ausbildungen section, after its entries
    section = t[t.index('<section class="card section" id="ausbildungen">'):]
    section = section[:section.index("</section>")]
    assert "Qualifikationsstufe Einsatzfähigkeit" in section
    assert section.index("Qualifikationsstufe Einsatzfähigkeit") < section.index('id="ausbildungsfortschritt"')
    assert t.count('id="ausbildungen"') == 1
    assert fake.module_loads == 0


def test_a_trainee_without_ausbildungen_gets_the_section_for_it(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    fake.trainee, fake.trainee_ausbildungen = True, False
    t = sections(client).text
    assert t.count('id="ausbildungen"') == 1 and "Ausbildungsfortschritt anzeigen" in t
    # in page order: after the sections before the Ausbildungen (Dienstgrade), before the later ones
    assert t.index('id="dienstgrade"') < t.index('id="ausbildungen"') < t.index('id="abzeichen"')


def test_the_overview_by_stage(client, gateway):
    login(client)
    r = progress(client)
    t = r.text
    assert r.status_code == 200 and "<html" not in t
    assert t.index("QS1 – Einsatzfähigkeit") < t.index("QS2 – Truppmitglied") < t.index("Ergänzungsmodule")
    assert "1 absolviert · 2 offen · noch 1 h 30 min von 5 h 15 min" in t  # QS1
    assert '<span class="stage-percent">71 % erledigt</span>' in t
    assert '<progress class="stage-bar" max="100" value="71" aria-label=' in t
    assert '<span class="stage-percent">100 % erledigt</span>' in t  # the Ergänzungsmodule
    assert "4.2 Löschgeräte, Schläuche, Armaturen" in t and "✓ 4.4 Rettungsgeräte – Knoten und Stiche" in t
    assert "01.09.2026" in t  # absolviert am
    # QS2's 9.2: per kind done of required, with what is missing
    assert "Theorie</dt><dd>0 min von 45 min <span class=\"missing\">· fehlt 45 min</span>" in t
    assert "Praxis</dt><dd>3 h 20 min von 3 h</dd>" in t
    assert "4 h 15 min von 6 h" in t and '<progress class="module-bar" max="360" value="255" aria-label=' in t
    assert "Zeit erreicht, in feueron noch nicht absolviert." in t  # 4.2: feueron's status decides
    # QS2 (not passed) lists the catalogue's modules nobody entered yet, after 9.2
    assert t.count("· nicht begonnen</span>") == 19 and t.index("9.2 Einsatzübung") < t.index("nicht begonnen")
    assert "1.1 Organisation der Feuerwehr</strong>" in t and "Theorie</dt><dd>45 min</dd>" in t
    assert "noch 75 h 58 min von 80 h 13 min" in t  # QS2: 9.2 is 105 of 360 open, the other 19 all (4453)
    assert "führt feueron hier nicht auf" not in t  # the Ergänzungsmodule are done; QS1/QS2 are complete
    assert gateway.sessions[0].module_loads == 1


def test_errors_stay_in_the_card(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    for mode, text, retry in (("unavailable", "nicht erreichbar", True), ("denied", "nicht sehen", False),
                              ("notfound", "gibt es nicht", False)):
        fake.modules_mode = mode
        r = progress(client)
        assert r.status_code == 200 and text in r.text and ("Erneut laden" in r.text) is retry
        assert 'id="fortschritt"' in r.text  # the retry replaces it again


def test_the_id_is_checked_before_feueron_is_asked(client, gateway):
    login(client)
    for bad in ("1x", "1234567890123", "..%2Fcontext-info"):
        assert client.get(f"/personen/{bad}/ausbildungsfortschritt").status_code == 404
    assert gateway.sessions[0].module_loads == 0


def test_without_javascript_the_link_opens_the_page_with_the_overview(client, gateway):
    gateway.next_trainee = True
    login(client)
    t = client.get("/personen/1/abschnitte", params={"q": "max"}).text  # the page without JS
    assert 'href="/personen/1/ausbildungsfortschritt?q=max#ausbildungsfortschritt"' in t
    r = client.get("/personen/1/ausbildungsfortschritt", params={"q": "max"})
    assert r.status_code == 200 and "<html" in r.text and "Max Mustermann" in r.text
    assert "QS1 – Einsatzfähigkeit" in r.text and "Ausbildungsfortschritt anzeigen" not in r.text
    assert 'href="/personen?q=max"' in r.text  # back to the search
    assert client.get("/personen/999/ausbildungsfortschritt").status_code == 404
    assert gateway.sessions[0].module_loads == 1  # not for a person that doesn't exist


def test_without_javascript_the_requested_overview_shows_whatever_the_sections_say(client, gateway):
    # asked for, but the sections no longer show a trainee (e.g. the Ausbildungen now refused), or
    # fail altogether: the overview, or its error with the retry, is still on the page
    login(client)
    fake = gateway.sessions[0]
    assert fake.trainee is False
    t = client.get("/personen/1/ausbildungsfortschritt").text
    assert "QS1 – Einsatzfähigkeit" in t and t.count('id="ausbildungsfortschritt"') == 1
    fake.sections_mode = "denied"
    t = client.get("/personen/1/ausbildungsfortschritt").text
    assert "weiteren Angaben dieser Person in feueron nicht sehen" in t and "QS1 – Einsatzfähigkeit" in t
    fake.modules_mode = "unavailable"
    t = client.get("/personen/1/ausbildungsfortschritt").text
    assert "feueron ist gerade nicht erreichbar." in t and 'href="/personen/1/ausbildungsfortschritt"' in t
    # not asked for: no button for someone not in training
    fake.sections_mode = ""
    assert "Ausbildungsfortschritt" not in client.get("/personen/1/abschnitte").text


def test_progress_bars_say_what_they_measure(client, gateway):
    login(client)
    t = progress(client).text
    assert '<progress class="stage-bar" max="100" value="71" aria-label="QS1 – Einsatzfähigkeit: erledigt">' in t
    assert 'aria-label="QS2 – Truppmitglied, 9.2 Einsatzübung: erledigt"' in t


def test_without_login(client):
    r = client.get("/personen/1/ausbildungsfortschritt")
    assert r.status_code == 303
    assert r.headers["location"] == "/login?weiter=%2Fpersonen%2F1%2Fausbildungsfortschritt"
    r = progress(client)
    assert r.status_code == 401 and r.headers["HX-Redirect"].startswith("/login")


def test_an_ended_session_ends_the_app_session(client, gateway):
    login(client)
    gateway.sessions[0].mode = "expired"
    r = progress(client)
    assert r.status_code == 401 and "abgelaufen" in r.headers["HX-Redirect"]


def test_finished_stages_are_hidden_behind_a_toggle(client, gateway):
    login(client)
    t = progress(client).text
    assert '<input type="checkbox" id="abgeschlossene" class="sr-only toggle-done">' in t
    assert ">Abgeschlossene anzeigen<" in t and ">Abgeschlossene ausblenden<" in t
    # the Ergänzungsmodule are done, QS1 and QS2 still have open modules
    assert t.count('class="stage-group stage-done"') == 1
    assert t.index("QS2 – Truppmitglied") < t.index('class="stage-group stage-done"') < t.index("Ergänzungsmodule")
    assert "Alle aufgeführten Stufen sind abgeschlossen." not in t


def test_no_toggle_without_finished_stages_and_a_note_when_all_are(client, gateway):
    from feueron_mobile.feueron import ausbildung

    from .fakes import MODULES_JSON
    login(client)
    open_only = [m for m in MODULES_JSON if m["status"] == "IN_ARBEIT"]
    fake = gateway.sessions[0]

    async def modules(person_id):
        return ausbildung.progress_from_json(open_only)
    fake.get_person_modules = modules
    t = progress(client).text
    assert "toggle-done" not in t and "stage-done" not in t

    async def all_done(person_id):
        return ausbildung.progress_from_json([m for m in MODULES_JSON if m["status"] == "ABSOLVIERT"], {1, 2})
    fake.get_person_modules = all_done
    t = progress(client).text
    assert "Alle aufgeführten Stufen sind abgeschlossen." in t and t.count("stage-done") == 2


def test_a_stage_whose_level_is_missing_is_not_shown_as_finished(client, gateway):
    # QS1 not passed, and the only QS1 module entered is absolviert: more are still to come
    from feueron_mobile.feueron import ausbildung

    from .fakes import MODULES_JSON
    login(client)

    async def modules(person_id):
        # without the catalogue: a stage feueron lists only with its entered modules
        return ausbildung.progress_from_json([m for m in MODULES_JSON if m["status"] == "ABSOLVIERT"],
                                             stages_of={})
    gateway.sessions[0].get_person_modules = modules
    t = progress(client).text
    qs1 = t.index("QS1 – Einsatzfähigkeit")
    assert t.count("stage-done") == 1 and qs1 < t.index("stage-done")  # only the Ergänzungsmodule hide
    assert "nicht abgeschlossen" in t and "100 % erledigt" not in t[:t.index("stage-done")]
    assert "Das eingetragene Modul ist absolviert; weitere Module dieser Stufe sind in feueron noch" in t
    assert "Alle aufgeführten Stufen sind abgeschlossen." not in t


def test_open_ergaenzungsmodule_say_that_only_entered_modules_are_listed(client, gateway):
    from feueron_mobile.feueron import ausbildung

    from .fakes import MODULES_JSON
    login(client)
    extra = dict(MODULES_JSON[4], status="IN_ARBEIT")

    async def modules(person_id):
        return ausbildung.progress_from_json([extra], {1, 2})
    gateway.sessions[0].get_person_modules = modules
    t = progress(client).text
    assert "Ergänzungsmodule: Module, für die noch nichts eingetragen ist, führt feueron hier nicht auf" in t
