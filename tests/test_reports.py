"""Dienstbericht routes with the fake gateway."""
import re
import time

import pytest

from .conftest import csrf_from, login
from .fakes import REPORT_TOPICS

ABT = "Einsatzabteilung FF"


MARK = '<input type="hidden" name="entwurf_gesendet" value="1">'


def _form(client):
    page = client.get("/dienstbericht/neu")
    assert page.status_code == 200
    token = re.search(r'name="report_token" value="([^"]+)"', page.text).group(1)
    return page, {"csrf_token": csrf_from(page.text), "report_token": token, "abteilung": ABT,
                  "datum": "2026-12-13", "beginn": "19:00", "ende": "21:00",
                  "thema": REPORT_TOPICS[ABT][1].key}


def send(client, data):
    """POST the form; a report then runs in the background: follow its progress page to the end."""
    resp = client.post("/dienstbericht", data=data)
    if resp.status_code != 303 or resp.headers["location"] != "/dienstbericht/fortschritt":
        return resp
    for _ in range(300):
        page = client.get("/dienstbericht/fortschritt")
        if "Bericht wird eingetragen" not in page.text:
            return page
        time.sleep(0.01)
    raise AssertionError("the report did not finish")


def test_report_pages_need_login(client):
    assert client.get("/dienstbericht/neu").headers["location"] == "/login?weiter=%2Fdienstbericht%2Fneu"
    assert client.post("/dienstbericht", data={}).headers["location"] == "/login?weiter=%2Fdienstbericht%2Fneu"


def test_form_shows_choices_from_feueron(client):
    login(client)
    page, _ = _form(client)
    html = page.text
    assert "Musterdorf, OF" in html
    assert 'href="/dienstbericht/neu"' in html  # main navigation
    assert ">Einsatzübung – Technische Hilfeleistung</option>" in html  # Dienstart and Thema together
    # only report Abteilungen can be chosen; the others are there to add people from
    abt_select = re.search(r'<select name="abteilung".*?</select>', html, re.S).group(0)
    assert "Musikzug" not in abt_select and "Jugendfeuerwehr" in abt_select
    more = re.search(r'<select name="weitere".*?</select>', html, re.S).group(0)
    assert "Musikzug" in more and "Einsatzabteilung FF" not in more
    assert re.search(r'<option value="A"\s*>Ausbilder</option>', html)
    assert not re.search(r'<option value="B"\s*>Betreuer', html)  # no Betreuer outside JF/KF
    assert 'src="/static/js/report.js?v=' in html
    assert "MD_HLF - 14-44-1" in html and "Feuerwehrhaus Musterdorf" in html
    assert "Mustermann, Max" in html and "Jung, Lena" not in html
    assert 'value="Max Mustermann"' in html  # Verfasser preset with the feueron user
    assert "MGA - 5.1 Erste Hilfe" in html


def test_a_draft_on_the_device_gets_a_loading_page_instead_of_a_second_form(client, gateway):
    login(client)
    session = gateway.sessions[-1]

    async def no_feueron(*args, **kwargs):
        raise AssertionError("the loading page must not ask feueron")
    session.report_options = no_feueron
    client.cookies.set("fm_entwurf", "1", path="/dienstbericht")
    page = client.get("/dienstbericht/neu")
    assert page.status_code == 200 and "data-draft-loading" in page.text
    assert 'name="report_token"' not in page.text and csrf_from(page.text)
    assert 'href="/dienstbericht/neu?ohne_entwurf=1"' in page.text  # without script
    del session.report_options
    page = client.get("/dienstbericht/neu?ohne_entwurf=1")
    assert 'name="report_token"' in page.text and "data-draft-loading" not in page.text


def test_changing_abteilung_reloads_topics_and_people(client):
    login(client)
    part = client.get("/dienstbericht/abteilung", params={"abteilung": "Jugendfeuerwehr"},
                      headers={"HX-Request": "true"})
    assert part.status_code == 200
    assert 'id="thema-feld"' in part.text and "(DJF-Statistik)" in part.text
    assert 'id="personen" hx-swap-oob="true"' in part.text and "Jung, Lena" in part.text
    assert "Mustermann" not in part.text
    assert re.search(r'<option value="B"\s*>Betreuer</option>', part.text)  # JF has Betreuer
    # JF: the "JFW und Betreuer/innen" group is always offered, without people listed twice
    assert "<h3>JFW und Betreuer/innen</h3>" in part.text and "Jugendwart, Jan" in part.text
    assert part.text.count("Jung, Lena") == 1
    assert 'name="weitere_abteilung" value="JFW' not in part.text
    # unknown names fall back to feueron's default Abteilung
    part = client.get("/dienstbericht/abteilung", params={"abteilung": "<script>"})
    assert "Mustermann, Max" in part.text and "<script>" not in part.text


def test_report_is_entered(client, gateway):
    login(client)
    _, data = _form(client)
    data.update({"fahrzeug": ["502"], "km_502": "7", "person": ["11", "12"],
                 "rolle_11": "A", "vn_11": "0:30", "rolle_12": "A", "vn_12": "",
                 "modul_1": "13", "lerneinheit_1": "PRAXIS", "kurzbericht": "Knoten geübt",
                 "verfasser": "Max Mustermann"})
    resp = send(client, data)
    assert resp.status_code == 200
    assert "Bericht <strong>2026-42</strong> steht jetzt in feueron" in resp.text
    draft = gateway.sessions[0].reports[0]
    assert draft.topic.thema == "Technische Hilfeleistung"
    assert [p.id for p in draft.persons] == ["11", "12"]
    assert [(st.member.id, st.vorbereitung) for st in draft.staff] == [("11", "00:30"), ("12", "")]
    assert "Vor-/Nachbereitung 00:30" in resp.text
    assert draft.vehicles[0].km == "7" and [m.modul for m in draft.modules] == ["13"]
    assert "MGA - 5.1 Erste Hilfe · Praxis · 19:00–21:00" in resp.text
    assert draft.kurzbericht == "Knoten geübt"


def test_form_is_only_entered_once(client, gateway):
    login(client)
    _, data = _form(client)
    assert send(client, data).status_code == 200
    # sent again (a lost answer, the back button): what became of it, not only "schon abgeschickt"
    again = client.post("/dienstbericht", data=data)
    assert (again.status_code, again.headers["location"]) == (303, "/dienstbericht/fortschritt")
    assert "Bericht <strong>2026-42</strong>" in send(client, data).text
    _, newer = _form(client)
    assert send(client, newer).status_code == 200
    # an older form than the last one: its outcome is not kept any more
    old = send(client, data)
    assert old.status_code == 409 and "schon abgeschickt" in old.text
    assert f'data-draft-sent="{data["report_token"]}"' in old.text
    assert len(gateway.sessions[0].reports) == 2


def test_invalid_input_keeps_the_form(client, gateway):
    login(client)
    _, data = _form(client)
    data.update({"thema": "Gibt||es nicht", "kurzbericht": "Mein Text", "person": ["12"]})
    resp = send(client, data)
    assert resp.status_code == 422
    assert "Bitte Dienstart und Thema wählen." in resp.text
    assert "Mein Text" in resp.text
    assert re.search(r'value="12" checked', resp.text)
    assert gateway.sessions[0].reports == []
    # the same token is still usable after fixing the input
    data["thema"] = REPORT_TOPICS[ABT][0].key
    assert send(client, data).status_code == 200


def test_missing_parts_are_listed(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "missing"
    _, data = _form(client)
    resp = send(client, data)
    assert resp.status_code == 200
    assert "Nicht alles konnte eingetragen werden" in resp.text
    assert "<li>Personen</li>" in resp.text and "<li>Abschluss</li>" in resp.text


def test_report_not_saved_shows_reason_and_keeps_input(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "not_saved"
    _, data = _form(client)
    data["kurzbericht"] = "Mein Text"
    resp = send(client, data)
    assert resp.status_code == 502
    assert "feueron hat den Bericht nicht gespeichert. feueron meldet: Beginn fehlt" in resp.text
    assert "Mein Text" in resp.text


def test_unclear_outcome_warns_before_sending_again(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "unavailable"
    _, data = _form(client)
    resp = send(client, data)
    assert resp.status_code == 502 and "bevor du ihn noch einmal sendest" in resp.text


def test_csrf_is_checked(client, gateway):
    login(client)
    _, data = _form(client)
    data["csrf_token"] = "falsch"
    assert send(client, data).status_code == 400
    assert gateway.sessions[0].reports == []


def test_no_permission(client, gateway):
    gateway.next_mode = "denied"
    login(client)
    page = client.get("/dienstbericht/neu")
    assert page.status_code == 403 and "keine Dienstberichte anlegen" in page.text


def test_expired_feueron_session_ends_app_session(client, gateway):
    gateway.next_mode = "expired"
    login(client)
    resp = client.get("/dienstbericht/neu")
    assert resp.headers["location"] == "/login?grund=abgelaufen&weiter=%2Fdienstbericht%2Fneu"


def test_people_of_another_abteilung(client, gateway):
    login(client)
    part = client.get("/dienstbericht/weitere", params={"abteilung": ABT, "weitere": "Musikzug"},
                      headers={"HX-Request": "true"})
    assert part.status_code == 200
    assert 'name="weitere_abteilung" value="Musikzug"' in part.text
    assert "Posaune, Paul" in part.text
    assert "Musterfrau" not in part.text  # already listed with the main Abteilung
    # unknown or the main Abteilung itself: nothing
    for name in ("<script>", ABT):
        part = client.get("/dienstbericht/weitere", params={"abteilung": ABT, "weitere": name})
        assert part.status_code == 200 and part.text.strip() == ""

    _, data = _form(client)
    data.update({"weitere_abteilung": "Musikzug", "person": ["31", "11"], "rolle_31": "A",
                 "vn_31": "1:00"})
    resp = send(client, data)
    assert resp.status_code == 200
    draft = gateway.sessions[0].reports[0]
    assert [p.id for p in draft.persons] == ["31", "11"]
    assert draft.staff[0].member.name == "Paul Posaune"


def test_people_of_another_abteilung_need_that_abteilung(client, gateway):
    login(client)
    _, data = _form(client)
    data.update({"person": ["31"]})  # Musikzug was not loaded
    resp = send(client, data)
    assert resp.status_code == 422 and "Ungültige Person." in resp.text
    # after a failed check the loaded Abteilung and the choices stay on the form
    data.update({"weitere_abteilung": "Musikzug", "person": ["31"], "vn_31": "x", "rolle_31": "A"})
    resp = send(client, data)
    assert resp.status_code == 422
    assert 'name="weitere_abteilung" value="Musikzug"' in resp.text
    assert re.search(r'value="31" checked', resp.text)
    assert "Zeit als h:mm angeben" in resp.text
    assert '<option value="Musikzug" disabled>' in resp.text
    assert gateway.sessions[0].reports == []


def test_youth_staff_group_can_be_ausbilder(client, gateway):
    login(client)
    _, data = _form(client)
    assert "JFW und Betreuer/innen" not in client.get("/dienstbericht/neu").text  # not for the EA
    data.update({"abteilung": "Jugendfeuerwehr", "thema": REPORT_TOPICS["Jugendfeuerwehr"][0].key,
                 "person": ["21", "41"], "rolle_41": "B", "vn_41": "0:45"})
    resp = send(client, data)
    assert resp.status_code == 422  # a Betreuer alone is not enough
    assert "mindestens ein Ausbilder" in resp.text
    data.update({"person": ["21", "41", "22"], "rolle_22": "A"})
    resp = send(client, data)
    assert resp.status_code == 200
    draft = gateway.sessions[0].reports[0]
    assert [p.id for p in draft.persons] == ["21", "41", "22"]
    assert (draft.staff[0].member.name, draft.staff[0].role) == ("Jan Jugendwart", "B")


def test_people_already_loaded_are_not_offered_again(client):
    login(client)
    part = client.get("/dienstbericht/weitere", params=[
        ("abteilung", ABT), ("weitere", "Besondere Abteilung"), ("weitere_abteilung", "Musikzug")])
    assert "Besonders, Bernd" in part.text and "Posaune" not in part.text  # Paul came with Musikzug
    # an Abteilung that is already on the form is not loaded twice
    part = client.get("/dienstbericht/weitere", params=[
        ("abteilung", ABT), ("weitere", "Musikzug"), ("weitere_abteilung", "Musikzug")])
    assert part.text.strip() == ""


def test_validation_error_keeps_the_form_token(client, gateway):
    login(client)
    _, data = _form(client)
    data["thema"] = "Gibt||es nicht"
    resp = send(client, data)
    assert resp.status_code == 422
    assert f'name="report_token" value="{data["report_token"]}"' in resp.text


def test_used_token_is_rejected_before_validation(client, gateway):
    login(client)
    _, data = _form(client)
    assert send(client, data).status_code == 200
    data["thema"] = "Gibt||es nicht"  # an old form, sent again with other input
    resp = client.post("/dienstbericht", data=data)
    assert resp.status_code == 303 and resp.headers["location"] == "/dienstbericht/fortschritt"
    assert len(gateway.sessions[0].reports) == 1


def test_too_old_form_comes_back_instead_of_already_sent(client, gateway):
    """Its token was dropped (more forms opened since): nothing was sent, the draft stays."""
    from feueron_mobile.sessions import REPORT_TOKENS_KEPT
    login(client)
    _, data = _form(client)
    for _ in range(REPORT_TOKENS_KEPT):
        _form(client)
    data["kurzbericht"] = "Knoten geübt"
    resp = send(client, data)
    assert resp.status_code == 409 and gateway.sessions[0].reports == []
    assert "zu alt" in resp.text and "Knoten geübt" in resp.text
    assert "data-draft-sent" not in resp.text
    new_token = re.search(r'name="report_token" value="([^"]+)"', resp.text).group(1)
    assert new_token != data["report_token"]
    assert send(client, dict(data, report_token=new_token)).status_code == 200  # now it goes
    assert len(gateway.sessions[0].reports) == 1


def test_unreachable_feueron_hides_the_missing_parts_too(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    fake.report_outcome = "missing"
    _, data = _form(client)
    assert "Personen" in send(client, data).text
    fake.mode = "unreachable"
    page = client.get("/dienstbericht/fortschritt")
    assert page.status_code == 503 and "Nicht alles konnte eingetragen werden" in page.text
    assert "<li>Personen</li>" not in page.text and "<li>Abschluss</li>" not in page.text


def test_report_choices_check_that_feueron_session_lives(client, gateway):
    login(client)
    assert client.get("/dienstbericht/neu").status_code == 200  # choices now cached
    gateway.sessions[0].mode = "expired"
    resp = client.get("/dienstbericht/abteilung", params={"abteilung": "Jugendfeuerwehr"})
    assert resp.headers["location"] == "/login?grund=abgelaufen"


def test_session_end_while_entering_shows_number_and_logs_out(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "ended"
    _, data = _form(client)
    resp = send(client, data)
    assert resp.status_code == 200
    assert "2026-42" in resp.text and "neu an" in resp.text
    assert client.get("/dienstbericht/neu").headers["location"].startswith("/login")


def test_module_rows_only_for_the_einsatzabteilung(client):
    login(client)
    page, _ = _form(client)
    assert 'name="modul_1"' in page.text and 'id="modul-dazu"' in page.text
    assert re.search(r'<li class="module stack"\s*hidden>\s*<label>2\. Ausbildungsmodul', page.text)
    part = client.get("/dienstbericht/abteilung", params={"abteilung": "Jugendfeuerwehr"},
                      headers={"HX-Request": "true"})
    # the section is swapped out of band: empty for the Jugendfeuerwehr
    assert '<div id="ausbildung" hx-swap-oob="true">' in part.text and "modul_1" not in part.text
    part = client.get("/dienstbericht/abteilung", params={"abteilung": ABT},
                      headers={"HX-Request": "true"})
    assert '<div id="ausbildung" hx-swap-oob="true">' in part.text and "modul_1" in part.text


def test_several_modules(client, gateway):
    login(client)
    _, data = _form(client)  # 19:00-21:00: two modules at most
    data.update({"person": ["11", "12"], "rolle_11": "A", "vn_11": "1:00",
                 "modul_1": "1", "lerneinheit_1": "THEORIE", "modul_2": "13",
                 "lerneinheit_2": "PRAXIS", "modul_3": "999"})
    resp = send(client, data)
    assert resp.status_code == 422 and "Ungültiges Ausbildungsmodul." in resp.text
    data["modul_3"] = ""
    resp = send(client, data)
    assert resp.status_code == 200
    draft = gateway.sessions[0].reports[0]
    assert [(m.modul, m.beginn.strftime("%H:%M"), m.ende.strftime("%H:%M")) for m in draft.modules] == [
        ("1", "19:00", "20:00"), ("13", "20:00", "21:00")]
    assert "1. Modul" in resp.text and "2. Modul" in resp.text


def test_too_many_modules_for_the_duration(client, gateway):
    login(client)
    _, data = _form(client)
    data.update({"ende": "20:00", "modul_1": "1", "modul_2": "13"})
    resp = send(client, data)
    assert resp.status_code == 422
    assert "höchstens 1 Modul möglich" in resp.text
    # the second row stays visible with its choice, so it can be removed
    assert re.search(r'<li class="module stack"\s*>\s*<label>2\. Ausbildungsmodul', resp.text)
    assert gateway.sessions[0].reports == []


def test_progress_page_while_the_report_is_entered(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    fake.report_delay = True
    _, data = _form(client)
    _, other = _form(client)  # a second tab
    resp = client.post("/dienstbericht", data=data)
    assert resp.status_code == 303 and resp.headers["location"] == "/dienstbericht/fortschritt"
    page = client.get("/dienstbericht/fortschritt")
    assert page.status_code == 200 and "Bericht wird eingetragen" in page.text
    assert f'data-draft-pending="{data["report_token"]}"' in page.text  # the draft stays
    # a new form waits until this report is done
    assert client.get("/dienstbericht/neu").headers["location"] == "/dienstbericht/fortschritt"
    assert "Bericht wird angelegt" in page.text and '<progress max="3" value="0">' in page.text
    part = client.get("/dienstbericht/fortschritt", headers={"HX-Request": "true"})
    assert 'hx-trigger="every 2s"' in part.text and "<html" not in part.text
    # a second form can't start another report meanwhile; its token stays usable
    resp = client.post("/dienstbericht", data=other)
    assert resp.headers["location"] == "/dienstbericht/fortschritt" and len(fake.reports) == 1
    client.portal.call(fake.report_release.set)
    for _ in range(300):
        part = client.get("/dienstbericht/fortschritt", headers={"HX-Request": "true"})
        if part.headers.get("HX-Redirect"):
            break
        time.sleep(0.01)
    assert part.headers["HX-Redirect"] == "/dienstbericht/fortschritt"
    assert "2026-42" in client.get("/dienstbericht/fortschritt").text
    # the next fresh form names the report entered last: the phone drops its draft
    assert f'data-draft-sent="{data["report_token"]}"' in client.get("/dienstbericht/neu").text
    assert send(client, other).status_code == 200 and len(fake.reports) == 2


def test_progress_page_without_a_report(client):
    login(client)
    assert client.get("/dienstbericht/fortschritt").headers["location"] == "/dienstbericht/neu"
    part = client.get("/dienstbericht/fortschritt", headers={"HX-Request": "true"})
    assert part.headers["HX-Redirect"] == "/dienstbericht/neu"


def test_session_expiring_before_the_save_logs_out(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "expired"
    _, data = _form(client)
    resp = send(client, data)
    assert "Sitzung abgelaufen" in resp.text and "bevor du ihn noch einmal sendest" in resp.text
    assert 'href="/login"' in resp.text
    assert client.get("/dienstbericht/neu").headers["location"].startswith("/login")


def test_permission_denied_while_entering(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "denied"
    _, data = _form(client)
    resp = send(client, data)
    assert resp.status_code == 403 and "keine Dienstberichte anlegen" in resp.text


def _app_session(client):
    (session,) = client.app.state.store._sessions.values()
    return session


def test_a_job_started_while_the_form_loads_keeps_this_forms_token(client, gateway):
    from feueron_mobile.sessions import ReportJob
    login(client)
    fake = gateway.sessions[0]
    _, data = _form(client)
    session = _app_session(client)
    other = ReportJob(draft=None, form={})  # another form's report, started meanwhile

    def start_other():
        session.report_job = session.report_job or other
    fake.on_report_abteilung = start_other
    resp = client.post("/dienstbericht", data=data)
    assert resp.headers["location"] == "/dienstbericht/fortschritt"
    assert session.report_job is other and fake.reports == []
    assert session.has_report_token(data["report_token"])  # not used up


def test_result_needs_a_live_feueron_session(client, gateway):
    login(client)
    _, data = _form(client)
    assert "2026-42" in send(client, data).text
    gateway.sessions[0].mode = "expired"  # feueron's session ended afterwards
    resp = client.get("/dienstbericht/fortschritt")
    assert resp.status_code == 303 and resp.headers["location"].startswith("/login")
    assert client.get("/dienstbericht/fortschritt").headers["location"].startswith("/login")


def test_saved_report_is_shown_when_feueron_is_briefly_unreachable(client, gateway):
    login(client)
    _, data = _form(client)
    assert "2026-42" in send(client, data).text
    gateway.sessions[0].mode = "unreachable"
    page = client.get("/dienstbericht/fortschritt")
    assert page.status_code == 503 and "2026-42" in page.text
    assert "nicht noch einmal senden" in page.text
    assert REPORT_TOPICS[ABT][1].thema not in page.text  # details only with a live session
    assert f'data-draft-sent="{data["report_token"]}"' in page.text


def test_unclear_save_warning_survives_feueron_being_unreachable(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    fake.report_outcome = "unavailable"
    fake.report_delay = True
    _, data = _form(client)
    client.post("/dienstbericht", data=data)
    fake.options_unavailable = True  # the form can't be rebuilt either
    client.portal.call(fake.report_release.set)
    for _ in range(300):
        if _app_session(client).report_job.finished:
            break
        time.sleep(0.01)
    resp = client.get("/dienstbericht/fortschritt")
    assert resp.status_code == 502 and "nicht erreichbar" in resp.text
    assert "bevor du ihn noch einmal sendest" in resp.text


def test_logout_stops_a_report_being_entered(client, gateway):
    login(client)
    fake = gateway.sessions[0]
    fake.report_delay = True
    page, data = _form(client)
    client.post("/dienstbericht", data=data)
    resp = client.post("/logout", data={"csrf_token": data["csrf_token"]})
    assert resp.status_code == 303
    assert fake.report_cancelled and fake.closed


def test_unexpected_feueron_error_is_no_bare_500(client, gateway):
    """SEC-7: an error a route does not expect still gets a proper answer."""
    from feueron_mobile.feueron import NotFound

    from .conftest import login
    login(client)

    async def gone(*args, **kwargs):
        raise NotFound()
    gateway.sessions[0].report_abteilung = gone
    r = client.get("/dienstbericht/neu")
    assert r.status_code == 502 and "nicht erreichbar" in r.text


def test_result_shows_the_end_date_of_a_report_past_midnight(client):
    login(client)
    _, data = _form(client)
    page = send(client, {**data, "beginn": "22:00", "ende": "01:30"})
    assert "13.12.2026 22:00 – 14.12.2026 01:30" in page.text


def test_restored_draft_of_a_report_sent_without_known_outcome_warns(client):
    login(client)
    page, data = _form(client)
    resp = client.post("/dienstbericht/entwurf", data={
        "csrf_token": data["csrf_token"], "kurzbericht": "Leitern geübt", "entwurf_gesendet": "1"})
    assert resp.status_code == 200 and "bevor du ihn noch einmal sendest" in resp.text
    assert "Leitern geübt" in resp.text
    # the form keeps the mark: its draft, saved again from it, still warns after the next restore
    assert MARK in resp.text


def test_restored_draft_without_the_mark_has_none(client):
    login(client)
    _, data = _form(client)
    resp = client.post("/dienstbericht/entwurf", data={"csrf_token": data["csrf_token"], "kurzbericht": "x"})
    assert resp.status_code == 200 and MARK not in resp.text and "bevor du" not in resp.text


def test_marked_form_keeps_the_mark_when_it_needs_correcting(client):
    login(client)
    _, data = _form(client)
    resp = send(client, {**data, "entwurf_gesendet": "1", "beginn": ""})
    assert resp.status_code == 422 and MARK in resp.text


def test_unclear_outcome_marks_the_form_but_a_refused_one_does_not(client, gateway):
    login(client)
    gateway.sessions[0].report_outcome = "unavailable"
    _, data = _form(client)
    assert MARK in send(client, data).text
    gateway.sessions[0].report_outcome = "not_saved"  # feueron said no: nothing to check there
    _, data = _form(client)
    resp = send(client, data)
    assert resp.status_code == 502 and MARK not in resp.text


# --- review of 2026-12-25: the outcome of a report is seen before anything else -------------

def _finished(client, gateway, outcome):
    """A report that ended while its user was elsewhere; returns the form's data."""
    login(client)
    _, data = _form(client)
    gateway.sessions[0].report_outcome = outcome
    assert client.post("/dienstbericht", data=data).status_code == 303
    for _ in range(300):
        if "Ergebnis ansehen" in client.get("/").text:
            return data
        time.sleep(0.01)
    raise AssertionError("no notice on the overview")


@pytest.mark.parametrize(("outcome", "shown"), [
    ("missing", "Bitte in feueron ergänzen"), ("ok", "2026-42"), ("not_saved", "nicht gespeichert"),
    ("unavailable", "bevor du ihn noch einmal sendest")])
def test_an_outcome_nobody_saw_comes_before_a_new_form(client, gateway, outcome, shown):
    _finished(client, gateway, outcome)
    page = client.get("/dienstbericht/neu")
    assert (page.status_code, page.headers["location"]) == (303, "/dienstbericht/fortschritt")
    assert shown in client.get("/dienstbericht/fortschritt").text
    assert "Ergebnis ansehen" not in client.get("/").text  # seen now
    assert client.get("/dienstbericht/neu").status_code == 200


def test_missing_parts_wait_until_feueron_answers_again(client, gateway):
    _finished(client, gateway, "missing")
    gateway.sessions[0].mode = "unreachable"
    assert "sobald feueron wieder antwortet" in client.get("/dienstbericht/fortschritt").text
    gateway.sessions[0].mode = "ok"
    assert client.get("/dienstbericht/neu").status_code == 303  # the parts were not shown yet
    assert "<li>Abschluss</li>" in client.get("/dienstbericht/fortschritt").text
    assert client.get("/dienstbericht/neu").status_code == 200


def test_a_refused_report_comes_back_once_feueron_answers_again(client, gateway):
    _finished(client, gateway, "not_saved")
    gateway.sessions[0].options_unavailable = True
    assert "nicht gespeichert" in client.get("/dienstbericht/fortschritt").text
    gateway.sessions[0].options_unavailable = False
    assert client.get("/dienstbericht/neu").status_code == 303
    assert 'name="report_token"' in client.get("/dienstbericht/fortschritt").text


def test_another_form_does_not_replace_an_unseen_outcome(client, gateway):
    login(client)
    _, other = _form(client)  # open in a second tab
    _, data = _form(client)
    gateway.sessions[0].report_outcome = "missing"
    client.post("/dienstbericht", data=data)
    for _ in range(300):
        if "Ergebnis ansehen" in client.get("/").text:
            break
        time.sleep(0.01)
    other["kurzbericht"] = "Zweiter Bericht"
    resp = client.post("/dienstbericht", data=other)
    assert resp.status_code == 409 and "Zweiter Bericht" in resp.text
    assert "noch nicht gesendet" in resp.text and 'href="/dienstbericht/fortschritt">Ergebnis ansehen' in resp.text
    assert len(gateway.sessions[0].reports) == 1
    assert "<li>Personen</li>" in client.get("/dienstbericht/fortschritt").text
    gateway.sessions[0].report_outcome = "ok"
    assert "2026-42" in send(client, other).text  # the same form, its token still good
    assert len(gateway.sessions[0].reports) == 2


@pytest.mark.parametrize(("outcome", "shown"), [("not_saved", "nicht gespeichert"), ("missing", "<li>Personen</li>"),
                                                ("unavailable", "bevor du ihn noch einmal sendest")])
def test_a_form_sent_again_after_a_lost_answer_shows_what_became_of_it(client, gateway, outcome, shown):
    data = _finished(client, gateway, outcome)
    page = send(client, data)  # the browser sends the same form again
    assert shown in page.text and "schon abgeschickt" not in page.text
    assert ("data-draft-sent" in page.text) == (outcome == "missing")  # else the draft stays
    assert len(gateway.sessions[0].reports) == 1


def test_a_module_without_people_is_refused(client, gateway):
    login(client)
    _, data = _form(client)
    resp = send(client, dict(data, modul_1="13", lerneinheit_1="PRAXIS"))
    assert resp.status_code == 422 and "bei den Personen eingetragen" in resp.text
    assert gateway.sessions[0].reports == []


def test_the_overview_leads_to_a_report_being_entered(client, gateway):
    login(client)
    _, data = _form(client)
    gateway.sessions[0].report_delay = True
    client.post("/dienstbericht", data=data)
    assert "Fortschritt ansehen" in client.get("/").text
    client.portal.call(gateway.sessions[0].report_release.set)


# --- second review (2026-12-26): the outcome survives the end of feueron's session ----------

@pytest.mark.parametrize("path", ["/", "/personen/2", "/dienstbericht/fortschritt"])
def test_an_unseen_outcome_is_shown_when_feuerons_session_has_ended(client, gateway, path):
    data = _finished(client, gateway, "missing")
    gateway.sessions[0].mode = "expired"
    page = client.get(path)
    assert page.status_code == 200
    assert "2026-42" in page.text and "<li>Personen</li>" in page.text and "Neu anmelden" in page.text
    assert f'data-draft-sent="{data["report_token"]}"' in page.text
    assert gateway.sessions[0].closed  # the app session is over all the same
    assert client.get("/").headers["location"].startswith("/login")


def test_htmx_leads_to_the_unseen_outcome_as_a_whole_page(client, gateway):
    _finished(client, gateway, "missing")
    gateway.sessions[0].mode = "expired"
    resp = client.get("/personen/suche?q=muster", headers={"HX-Request": "true"})
    assert resp.headers["HX-Redirect"] == "/dienstbericht/fortschritt" and "2026-42" not in resp.text
    assert "<li>Personen</li>" in client.get("/dienstbericht/fortschritt").text
    assert gateway.sessions[0].closed


@pytest.mark.parametrize("outcome", ["ok", "not_saved"])
def test_an_outcome_seen_before_or_without_a_report_leads_to_the_login(client, gateway, outcome):
    _finished(client, gateway, outcome)
    if outcome == "ok":
        assert "2026-42" in client.get("/dienstbericht/fortschritt").text  # seen
    gateway.sessions[0].mode = "expired"
    assert client.get("/").headers["location"].startswith("/login?grund=abgelaufen")
    assert gateway.sessions[0].closed


@pytest.mark.parametrize("headers", [{}, {"HX-Request": "true"}])
def test_a_running_report_is_not_stopped_when_feuerons_session_has_ended(client, gateway, headers):
    login(client)
    _, data = _form(client)
    session = gateway.sessions[0]
    session.report_delay, session.report_outcome = True, "ended"
    assert client.post("/dienstbericht", data=data).status_code == 303
    session.mode = "expired"
    resp = client.get("/personen/suche?q=muster", headers=headers)
    assert resp.headers["HX-Redirect" if headers else "location"] == "/dienstbericht/fortschritt"
    assert not session.closed and not session.report_cancelled
    client.portal.call(session.report_release.set)
    for _ in range(300):
        page = client.get("/dienstbericht/fortschritt")
        if "Bericht wird eingetragen" not in page.text:
            break
        time.sleep(0.01)
    assert "2026-42" in page.text and "<li>Abschluss</li>" in page.text and session.closed
