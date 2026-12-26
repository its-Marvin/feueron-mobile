"""Dienstbericht: validation of the mobile form and parsing of feueron's pages (no browser)."""
import dataclasses
import datetime as dt

import pytest

from feueron_mobile.feueron.dienstbericht import (
    PERSON_TAUGLICHKEITEN,
    TEXT_MAX,
    Choice,
    Member,
    ModuleSlot,
    PersonTauglichkeit,
    ReportEntry,
    Topic,
    as_entries_from_grid,
    clean_text,
    entries_from_grid,
    entry_ids_by_label,
    entry_is_done,
    first_entries,
    grid_times,
    km_rows,
    max_modules,
    members_from_json,
    options_from_new_form,
    parse_duration,
    parse_minutes,
    places_from_json,
    report_number,
    roles_for,
    same_km,
    shows_report,
    shows_text,
    sorted_topics,
    split_duration,
    split_time,
    topics_from_menu,
    validate_draft,
    vehicles_from_json,
)

from .fakes import REPORT_MEMBERS, REPORT_OPTIONS, REPORT_TOPICS

TODAY = dt.date(2026, 12, 13)
ABT = "Einsatzabteilung FF"


TAUGLICHKEITEN = (Choice("53", "UVV"), Choice("1035", "Einweisungsfahrt"))


def _validate(**form):
    base = {"abteilung": ABT, "datum": "2026-12-13", "beginn": "19:00", "ende": "21:30",
            "thema": REPORT_TOPICS[ABT][0].key}
    base.update(form)
    lists = {k: v for k, v in base.items() if isinstance(v, list)}

    def get(name):
        value = base.get(name, "")
        return "" if isinstance(value, list) else value

    abt = base["abteilung"] if base["abteilung"] in REPORT_TOPICS else ABT
    return validate_draft(get, lambda n: lists.get(n, []), REPORT_OPTIONS,
                          REPORT_TOPICS[abt], REPORT_MEMBERS[abt], today=TODAY,
                          tauglichkeiten=TAUGLICHKEITEN)


def test_valid_minimal_report():
    draft, errors = _validate()
    assert errors == {}
    assert draft.beginn == dt.datetime(2026, 12, 13, 19, 0)
    assert draft.ende == dt.datetime(2026, 12, 13, 21, 30)
    assert draft.topic == Topic("Übungsdienst", "Modulare Grundlagenausbildung")
    assert draft.persons == () and draft.vehicles == () and draft.staff == ()


def test_end_after_midnight_is_next_day():
    draft, _ = _validate(beginn="19:00", ende="01:15")
    assert draft.ende == dt.datetime(2026, 12, 14, 1, 15)


def test_report_longer_than_12_hours_is_a_typo():
    _, errors = _validate(beginn="19:00", ende="18:00")  # would be 23 hours
    assert "12 Stunden" in errors["ende"]
    draft, errors = _validate(beginn="08:00", ende="20:00")  # 12 hours: still fine
    assert errors == {} and draft is not None


def test_required_and_invalid_fields_are_reported():
    _, errors = _validate(abteilung="Gibt es nicht", datum="13.12.2026", beginn="25:00", ende="",
                          thema="Erfunden||Thema")
    assert set(errors) == {"abteilung", "datum", "beginn", "ende", "thema"}


def test_topic_of_another_abteilung_is_rejected():
    _, errors = _validate(thema=REPORT_TOPICS["Jugendfeuerwehr"][0].key)
    assert "thema" in errors


def test_dates_far_away_are_rejected():
    assert "datum" in _validate(datum="2019-01-01")[1]
    assert "datum" in _validate(datum="2028-12-13")[1]


def test_only_offered_choices_are_accepted():
    _, errors = _validate(art="Party", ort_id="1", modul_1="999", fahrzeug=["501", "../1"],
                          person=["11", "99"], rolle_11="X")
    assert set(errors) == {"art", "ort_id", "modul_1", "fahrzeug", "person", "rolle_11"}


def test_several_trainers_with_preparation_time():
    draft, errors = _validate(person=["12", "11", "12"], rolle_11="A", vn_11="0:30",
                              rolle_12="A", vn_12="90")
    assert errors == {}
    assert [p.id for p in draft.persons] == ["12", "11"]  # duplicates removed
    assert [(s.member.id, s.role, s.vorbereitung) for s in draft.staff] == [
        ("12", "A", "01:30"), ("11", "A", "00:30")]
    assert draft.trainer.entry_label == "Musterfrau, Erika"


def test_role_only_counts_for_people_who_took_part():
    draft, errors = _validate(person=["12"], rolle_11="A", vn_11="0:30")
    assert errors == {} and draft.staff == ()


def test_betreuer_only_in_youth_abteilungen():
    _, errors = _validate(person=["11"], rolle_11="B")
    assert "rolle_11" in errors
    jf = {"abteilung": "Jugendfeuerwehr", "thema": REPORT_TOPICS["Jugendfeuerwehr"][0].key}
    draft, errors = _validate(**jf, person=["21", "22"], rolle_21="B", vn_21="1,5", rolle_22="A")
    assert errors == {}
    assert draft.staff[0].role == "B" and draft.staff[0].vorbereitung == "01:30"
    assert draft.trainer.name == "Tim Trainer"


def test_youth_reports_need_an_ausbilder():
    jf = {"abteilung": "Jugendfeuerwehr", "thema": REPORT_TOPICS["Jugendfeuerwehr"][0].key}
    assert "ausbilder" in _validate(**jf)[1]
    assert "ausbilder" in _validate(**jf, person=["21"], rolle_21="B")[1]  # Betreuer is not enough
    assert "ausbilder" in _validate(**jf, person=["22"])[1]  # Teilnehmer is not enough
    assert "ausbilder" in _validate(**jf, rolle_22="A")[1]  # role without the tick does not count
    assert _validate(**jf, person=["22"], rolle_22="A")[1] == {}
    assert _validate()[1] == {}  # Einsatzabteilung: no Ausbilder needed


@pytest.mark.parametrize("raw,expected", [
    ("", ""), ("0:30", "00:30"), ("01:05", "01:05"), ("45", "00:45"), ("2.5", "02:30"),
    ("0", ""), ("abc", None), ("1:75", None), ("25:00", None), ("-5", None), ("12345", None),
])
def test_parse_duration(raw, expected):
    assert parse_duration(raw) == expected


def test_only_report_abteilungen_are_offered():
    options = dataclasses.replace(REPORT_OPTIONS, abteilungen=tuple(
        Choice(n, n) for n in ("Musikzug", "Kinderfeuerwehr", "Altersabteilung, Ehrenabteilung",
                               "Fördernde Mitglieder", "Einsatzabteilung FF", "Jugendfeuerwehr")),
        abteilung="Musikzug")
    assert [c.value for c in options.report_abteilungen] == [
        "Kinderfeuerwehr", "Altersabteilung, Ehrenabteilung", "Einsatzabteilung FF", "Jugendfeuerwehr"]
    assert options.default_abteilung == "Kinderfeuerwehr"
    assert [r.value for r in roles_for("Kinderfeuerwehr")] == ["T", "A", "B"]
    assert [r.value for r in roles_for("Einsatzabteilung FF")] == [
        "T", "A", "AGT_UEBUNG", "G26_3", "AGT_STRECKE", "EINWEISUNGSFAHRT"]  # Tauglichkeiten of single people
    assert [r.value for r in roles_for("Altersabteilung, Ehrenabteilung")] == ["T", "A"]
    _, errors = _validate(abteilung="Musikzug")
    assert "abteilung" in errors


def test_topics_are_labelled_and_sorted():
    topics = sorted_topics([Topic("Übungsdienst", "FwDV 3"), Topic("Einsatzübung", "THL"),
                            Topic("Einsatzübung", "Atemschutz")])
    assert [t.label for t in topics] == ["Einsatzübung – Atemschutz", "Einsatzübung – THL",
                                         "Übungsdienst – FwDV 3"]


def test_vehicles_with_km():
    draft, errors = _validate(fahrzeug=["502", "501"], km_502="012", km_501="")
    assert errors == {}
    assert [(v.id, v.km) for v in draft.vehicles] == [("502", "12"), ("501", "")]
    assert draft.vehicles[0].label == "MD_MTW - 14-17-1"
    assert "km_501" in _validate(fahrzeug=["501"], km_501="12,5")[1]


def test_chosen_place_wins_over_typed_address():
    draft, _ = _validate(ort_id="900", objekt="Sportplatz", plz="12345", ort="Musterdorf")
    assert draft.place_id == "900" and draft.objekt == "" and draft.plz == ""
    draft, _ = _validate(objekt=" Sport\x00platz ", plz="12345")
    assert draft.objekt == "Sport platz" and draft.plz == "12345"
    assert "plz" in _validate(plz="12a45")[1]


def test_training_fields():
    draft, _ = _validate(modul_1="13", lerneinheit_1="PRAXIS", person=["11"])
    (slot,) = draft.modules
    assert (slot.modul, slot.label, slot.lerneinheit) == ("13", "MGA - 5.1 Erste Hilfe", "PRAXIS")
    assert (slot.beginn, slot.ende) == (draft.beginn, draft.ende)  # one module: the whole time
    draft, _ = _validate(modul_1="", lerneinheit_1="PRAXIS")
    assert draft.modules == ()  # no module: no learning unit
    assert "lerneinheit_1" in _validate(modul_1="13", lerneinheit_1="KAFFEE")[1]


def test_several_modules_share_the_time():
    draft, errors = _validate(beginn="19:00", ende="21:30", modul_1="1", lerneinheit_1="THEORIE",
                              modul_3="13", lerneinheit_3="PRAXIS", person=["11"])  # gaps don't matter
    assert errors == {}
    assert [(m.modul, m.lerneinheit, m.lerneinheit_label) for m in draft.modules] == [
        ("1", "THEORIE", "Theorie"), ("13", "PRAXIS", "Praxis")]
    assert draft.art == ""  # a module's Art der Lerneinheit is not the report's Art (crashed feueron live)
    assert [(m.beginn.time(), m.ende.time()) for m in draft.modules] == [
        (dt.time(19, 0), dt.time(20, 15)), (dt.time(20, 15), dt.time(21, 30))]


def test_number_of_modules_follows_the_duration():
    two = {"modul_1": "1", "modul_2": "13"}
    assert "module" not in _validate(beginn="19:00", ende="20:30", **two)[1]  # 90 min: 2
    _, errors = _validate(beginn="19:00", ende="20:29", **two)  # 89 min: only 1
    assert errors["module"].startswith("Für diese Dauer ist höchstens 1 Modul möglich")
    assert "module" not in _validate(beginn="19:00", ende="19:20", modul_1="1")[1]  # always 1


def test_a_module_is_chosen_only_once():
    _, errors = _validate(modul_1="13", modul_2="13", person=["11"])
    assert errors == {"modul_2": "Dieses Modul ist schon gewählt."}


def test_modules_only_for_the_einsatzabteilung():
    draft, errors = _validate(abteilung="Jugendfeuerwehr", thema=REPORT_TOPICS["Jugendfeuerwehr"][0].key,
                              person=["21"], rolle_21="A", modul_1="13", modul_2="999")
    assert errors == {} and draft.modules == ()


def test_max_modules():
    start = dt.datetime(2026, 12, 14, 19, 0)
    after = lambda minutes: start + dt.timedelta(minutes=minutes)  # noqa: E731
    assert [max_modules(start, after(m)) for m in (20, 45, 89, 90, 120, 150, 180)] == [
        1, 1, 1, 2, 2, 3, 4]
    assert max_modules(start, after(24 * 60)) == 8  # MODULES_MAX


def test_split_time_is_back_to_back_in_whole_minutes():
    start = dt.datetime(2026, 12, 14, 23, 0)
    slots = split_time(start, start + dt.timedelta(minutes=125), 3)
    assert [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in slots] == [
        ("23:00", "23:42"), ("23:42", "00:23"), ("00:23", "01:05")]
    assert slots[-1][1].date() == dt.date(2026, 12, 15)  # after midnight


@pytest.mark.parametrize("total,n,parts", [
    ("01:00", 2, ["00:30", "00:30"]), ("00:45", 2, ["00:23", "00:22"]),
    ("00:01", 3, ["00:01", "", ""]), ("", 3, ["", "", ""]), ("02:00", 1, ["02:00"])])
def test_split_duration(total, n, parts):
    assert split_duration(total, n) == parts


GRID = {"totalrows": 2, "rows": [
    {"person": "Mustermann, Max", "funktion": "Ausbilder/Leiter",
     "lerneinheiten": "MGA - 5.1 Erste Hilfe: Praxis", "zeiten": "14.12.2026 19:00 - 14.12.2026 20:00",
     "dauerVorNachbereitung": "00:30", "id": "1001"},
    {"person": "Musterfrau, Erika", "funktion": "Teilnehmer", "zeiten": "wie Bericht...", "id": "1002"},
    {"person": "kaputt", "id": "../x"}]}


def test_entries_from_grid():
    entries, total = entries_from_grid(GRID)
    assert total == 2 and [e.id for e in entries] == ["1001", "1002"]
    assert entries[1] == ReportEntry("1002", "Musterfrau, Erika", "Teilnehmer", "", "wie Bericht...", "")
    with pytest.raises(ValueError):
        entries_from_grid({"rows": "nein"})


def test_entry_is_done_checks_module_times_role_and_preparation():
    start = dt.datetime(2026, 12, 14, 19, 0)
    slot = ModuleSlot("13", "MGA - 5.1 Erste Hilfe", "PRAXIS", start, start + dt.timedelta(hours=1),
                      "Praxis")
    entry, other = entries_from_grid(GRID)[0]
    theorie = dataclasses.replace(slot, lerneinheit="THEORIE", lerneinheit_label="Theorie")
    assert not entry_is_done(entry, theorie, "A")  # right module, wrong Art
    assert entry_is_done(entry, dataclasses.replace(slot, lerneinheit_label=""), "A")
    assert grid_times(slot.beginn, slot.ende) == "14.12.2026 19:00 - 14.12.2026 20:00"
    assert entry_is_done(entry, slot, "A", "00:30")
    assert not entry_is_done(entry, slot, "A", "00:15")
    assert not entry_is_done(entry, slot, "T")
    assert not entry_is_done(other, slot, "T")  # no Lerneinheit, report's times
    later = dataclasses.replace(slot, beginn=slot.ende, ende=slot.ende + dt.timedelta(hours=1))
    assert not entry_is_done(entry, later, "A")


def test_texts_are_cleaned_and_limited():
    draft, _ = _validate(kurzbericht="Zeile 1\r\n\r\n\r\n\r\nZeile\t2\x07", verfasser="  Max\nMuster  " * 10)
    assert draft.kurzbericht == "Zeile 1\n\nZeile 2"
    assert "\n" not in draft.verfasser and len(draft.verfasser) <= 50
    assert len(clean_text("x" * (TEXT_MAX + 10), TEXT_MAX, multiline=True)) == TEXT_MAX


NEW_FORM = """<html><body>
<form name="eaStandardNewBerichtForm" method="post" action="/feueron/ea-standard-new.do">
<input type="hidden" name="fwk" value="DEF0009990001" id="fwk">
<input type="text" id="fwkName" value="Musterdorf, OF">
<select name="dbuAbteilung"><option value="Einsatzabteilung FF">Einsatzabteilung FF</option>
  <option value="Jugendfeuerwehr" selected="selected">Jugendfeuerwehr</option></select>
<select name="dbuArt"><option value=""></option><option value="Praxis">Praxis</option>
  <option value="Theorie+Praxis">Theorie + Praxis</option></select>
<select name="selectedAusbildungsmodulId"><option value=""></option>
  <option value="1">MGA - 1.1 Organisation der Feuerwehr</option>
  <option value="44">MGA - 11.5 Sprechfunk &amp; Praxis</option></select>
</form></body></html>"""


def test_options_from_new_form():
    o = options_from_new_form(NEW_FORM)
    assert o.fwk == "DEF0009990001" and o.organisation == "Musterdorf, OF"
    assert [a.value for a in o.abteilungen] == ["Einsatzabteilung FF", "Jugendfeuerwehr"]
    assert o.abteilung == "Jugendfeuerwehr"
    assert [(a.value, a.label) for a in o.arten] == [("Praxis", "Praxis"), ("Theorie+Praxis", "Theorie + Praxis")]
    assert o.module[1].label == "MGA - 11.5 Sprechfunk & Praxis"
    # the learning unit select only appears after a reload in feueron: defaults are used
    assert [c.value for c in o.lerneinheiten] == ["THEORIE", "PRAXIS", "KATS"]
    assert options_from_new_form("<html><title>Timeout</title></html>") is None


def test_topics_from_menu():
    page = """<table>
    <tr onClick="select('','')"><td>-leeren-</td></tr>
    <tr onClick="select('Einsatz%C3%BCbung','Modulare Grundlagenausbildung')"><td></td></tr>
    <tr onClick="select('Sitzung %2F Tagung','Sitzung %2F Tagung')"><td></td></tr>
    <tr onClick="select('Feuerwehrtechnische Ausbildung','%28DJF-Statistik%29')"><td></td></tr>
    <tr onClick="select('Einsatz%C3%BCbung','Modulare Grundlagenausbildung')"><td></td></tr>
    </table><script>function select(text1, text2) {}</script>"""
    assert topics_from_menu(page) == (
        Topic("Einsatzübung", "Modulare Grundlagenausbildung"),
        Topic("Sitzung / Tagung", "Sitzung / Tagung"),
        Topic("Feuerwehrtechnische Ausbildung", "(DJF-Statistik)"),
    )


def test_picker_rows():
    members = members_from_json({"totalrows": 3, "rows": [
        {"nachname": "Zander", "vorname": "Anna", "geburt": "2008-02-03 00:00:00", "id": "700001"},
        {"nachname": "Albers", "vorname": "Ben", "geburt": "", "id": "700002"},
        {"nachname": "Evil", "vorname": "Eve", "id": "1/../2"},
    ]})
    assert [(m.id, m.name, m.geburt) for m in members] == [
        ("700002", "Ben Albers", None), ("700001", "Anna Zander", dt.date(2008, 2, 3))]
    vehicles = vehicles_from_json({"rows": [
        {"listCaption": "BSP_MTW - 99-17-1 - 0/1/8", "typBezeichnung": "MTW", "id": "800001"},
        {"listCaption": "", "typBezeichnung": "Anhänger", "id": "800002"}]})
    assert [(v.value, v.label) for v in vehicles] == [("800002", "Anhänger"),
                                                      ("800001", "BSP_MTW - 99-17-1 - 0/1/8")]
    places = places_from_json({"rows": [
        {"name1": "Feuerwehrhaus Beispielhausen", "fwk": {"label": "Beispielhausen, OF"}, "id": "4711"},
        {"name1": "", "id": "1"}]})
    assert [(p.value, p.label) for p in places] == [("4711", "Feuerwehrhaus Beispielhausen (Beispielhausen, OF)")]
    assert members_from_json(None) == () and vehicles_from_json({"rows": "x"}) == ()


def test_entries_and_report_number():
    page = """<form><input name="berichtnrJahr" value="2026"><input name="berichtnr" value="41">
    <select name="selectedAusbildungsleiterId"><option value=""></option>
      <option value="90000001">Beispiel, Bea</option><option value="90000002">Muster, Max</option>
      <option value="90000003">Muster, Max</option></select></form>"""
    assert entry_ids_by_label(page) == {"Beispiel, Bea": ["90000001"],
                                        "Muster, Max": ["90000002", "90000003"]}
    assert report_number(page) == "2026-41"
    assert report_number("<form></form>") == ""
    # read mode (saved report): plain text
    text = """<span class="labelSpan">Berichtsnummer:</span><span class="editSpan"><div>
        2026</div></span>&nbsp;</td><td valign="top">\n - \n</td><td><div style="x">
        41</div></td>"""
    assert report_number(text) == "2026-41"
    assert report_number("<p>Berichtsnummer: 2026 - </p>") == ""



def test_leap_day_does_not_break_the_date_check():
    get = {"abteilung": ABT, "datum": "2028-02-29", "beginn": "19:00", "ende": "21:00",
           "thema": REPORT_TOPICS[ABT][0].key}.get
    draft, errors = validate_draft(lambda n: get(n, ""), lambda n: [], REPORT_OPTIONS,
                                   REPORT_TOPICS[ABT], REPORT_MEMBERS[ABT], today=dt.date(2028, 2, 29))
    assert errors == {} and draft.beginn.date() == dt.date(2028, 2, 29)


def test_report_page_is_recognised_by_its_first_page():
    from feueron_mobile.feueron.dienstbericht import ReportDraft, Topic
    draft = ReportDraft(abteilung="Einsatzabteilung FF", beginn=dt.datetime(2026, 12, 14, 19, 0),
                        ende=dt.datetime(2026, 12, 14, 21, 0),
                        topic=Topic("Dienstabend", "Modulare Grundlagenausbildung"))
    page = ("<td>Abteilung:</td><td>Einsatzabteilung FF</td>"
            "<td>Beginn:</td><td>14.12.2026 19:00</td><td>Ende:</td><td>14.12.2026 21:00</td>"
            "<td>Dauer:</td><td>02 Std.</td><td>Dienstart:</td><td>Dienstabend</td>"
            "<td>Thema:</td><td>Modulare Grundlagenausbildung</td>")
    assert shows_report(page, draft)
    assert not shows_report(page.replace("21:00", "21:30"), draft)
    assert not shows_report(page.replace("Einsatzabteilung FF", "Jugendfeuerwehr"), draft)
    assert not shows_report(page.replace("Dienstabend", "Übungsdienst"), draft)
    assert not shows_report("<h2>Interner Fehler (Servlet/JSP)</h2>", draft)
    # a Thema that only starts the same is another report
    assert not shows_report(page.replace("Grundlagenausbildung<", "Grundlagenausbildung Zusatz<"),
                            draft)
    # as feueron lays it out: label, required mark, date and time in separate spans
    span = ('<div class="editDiv"><span class="labelSpan">{}</span>'
            '<span class="requiredSpan">&nbsp;</span>{}</div>')
    value = '<span class="editSpan"> {}</span>'
    feueron = "".join((
        span.format("Abteilung:", value.format("Einsatzabteilung FF")),
        span.format("Beginn:", value.format("14.12.2026") + span.format("", "") + value.format("19:00")),
        span.format("Ende:", value.format("14.12.2026") + value.format("21:00")),
        span.format("Dienstart:", value.format("Dienstabend")),
        span.format("Thema:", value.format("Modulare Grundlagenausbildung"))))
    assert shows_report(feueron, draft)
    assert not shows_report(feueron.replace("21:00", "21:15"), draft)


def test_tauglichkeit_must_be_a_configured_one():
    draft, errors = _validate(tauglichkeit="1035", person=["11"])
    assert errors == {} and draft.tauglichkeit == Choice("1035", "Einweisungsfahrt")
    assert _validate()[0].tauglichkeit is None
    for bad in ("25", "53;", "x"):  # not configured (even if feueron knows it)
        draft, errors = _validate(tauglichkeit=bad)
        assert draft is None and "tauglichkeit" in errors


def test_grid_lists_the_tauglichkeit():
    entries, _ = entries_from_grid({"rows": [
        {"id": "7", "person": "Mustermann, Max", "erlangteTauglichkeit": " Unterweisung  UVV "},
        {"id": "8", "person": "Musterfrau, Erika"}]})
    assert [e.tauglichkeit for e in entries] == ["Unterweisung UVV", ""]


def test_first_entries_take_one_per_person_the_oldest():
    max_, erika, erika2 = (Member("11", "Max", "Mustermann"), Member("12", "Erika", "Musterfrau"),
                           Member("13", "Erika", "Musterfrau"))
    entries = [ReportEntry(i, label) for i, label in (
        ("2011", "Mustermann, Max"), ("1011", "Mustermann, Max"), ("1012", "Musterfrau, Erika"),
        ("2012", "Musterfrau, Erika"), ("1013", "Musterfrau, Erika"), ("999", "Anders, Otto"))]
    assert [e.id for e in first_entries(entries, [max_, erika])] == ["1011", "1012"]
    # namesakes: as many entries as people of that name
    assert [e.id for e in first_entries(entries, [erika, erika2])] == ["1012", "1013"]
    assert first_entries(entries, []) == []


AGT, G26, STRECKE, EINWEISUNG = PERSON_TAUGLICHKEITEN


def test_person_tauglichkeiten_make_teilnehmer_with_their_time():
    draft, errors = _validate(person=["11", "12"], rolle_11="AGT_UEBUNG", vn_11="0:20",
                              rolle_12="G26_3", vn_12="5:00")
    assert errors == {}
    max_, erika = REPORT_MEMBERS[ABT]
    assert draft.person_tauglichkeiten == (PersonTauglichkeit(max_, AGT, "20"),
                                           PersonTauglichkeit(erika, G26, ""))  # no time for G26.3
    assert draft.staff == () and draft.persons == (max_, erika)  # both are Teilnehmer
    assert (AGT.tauglichkeit, G26.tauglichkeit, STRECKE.tauglichkeit) == ("25", "1761", "42")
    assert STRECKE.atemschutz == "jährliche Belastungsübung (AS-ÜS)" and not G26.atemschutz
    assert (EINWEISUNG.tauglichkeit, EINWEISUNG.atemschutz) == ("1035", "")
    draft, errors = _validate(person=["11"], rolle_11="AGT_STRECKE", vn_11="45")
    assert draft.person_tauglichkeiten[0].minutes == "45"


@pytest.mark.parametrize("raw", ["", "0", "0:00", "abc", "25:00"])
def test_agt_needs_a_time_under_breathing_apparatus(raw):
    draft, errors = _validate(person=["11"], rolle_11="AGT_UEBUNG", vn_11=raw)
    assert draft is None and errors == {
        "vn_11": "Zeit unter Atemschutz angeben, z. B. 20 (Minuten) oder 0:20."}


def test_one_tauglichkeit_per_person():
    draft, errors = _validate(tauglichkeit="53", person=["11", "12"], rolle_11="G26_3",
                              rolle_12="A")
    assert draft is None and set(errors) == {"rolle_11"}
    assert "Nur eine Tauglichkeit pro Person" in errors["rolle_11"]


def test_person_tauglichkeiten_only_in_the_einsatzabteilung():
    _, errors = _validate(abteilung="Jugendfeuerwehr", person=["21", "22"], rolle_22="A",
                          rolle_21="G26_3")
    assert errors["rolle_21"] == "Ungültige Rolle." and "rolle_22" not in errors


@pytest.mark.parametrize("raw,expected", [("20", "20"), ("0:20", "20"), ("1:05", "65"),
                                          ("1,5", "90"), ("", ""), ("0", ""), ("x", "")])
def test_parse_minutes(raw, expected):
    assert parse_minutes(raw) == expected


def test_grids_show_atemschutz():
    entries, _ = entries_from_grid({"rows": [{"id": "7", "person": "M, M", "unterAs": "Ja"}]})
    assert entries[0].unter_as == "Ja"
    rows, total = as_entries_from_grid({"totalrows": 2, "rows": [
        {"id": "585353", "person": "Mustermann,  Max", "einsUaMin": "20",
         "tatigkeit": "Einsatzübung unter Atemschutz"},
        {"id": "585354", "person": "Musterfrau, Erika"}, {"id": "x"}]})
    assert total == 2
    assert [(r.id, r.label, r.minutes, r.taetigkeit) for r in rows] == [
        ("585353", "Mustermann, Max", "20", "Einsatzübung unter Atemschutz"),
        ("585354", "Musterfrau, Erika", "", "")]
    with pytest.raises(ValueError):
        as_entries_from_grid([])


def test_einweisungsfahrt_is_given_to_single_people_without_a_time():
    draft, errors = _validate(person=["11"], rolle_11="EINWEISUNGSFAHRT", vn_11="",
                              fahrzeug=["501"], fzg_11="501")
    assert errors == {}
    assert draft.person_tauglichkeiten == (
        PersonTauglichkeit(REPORT_MEMBERS[ABT][0], EINWEISUNG, "", "MD_HLF - 14-44-1"),)
    assert draft.person_tauglichkeiten[0].title == "Einweisungsfahrt Max Mustermann (MD_HLF - 14-44-1)"


@pytest.mark.parametrize("form", [
    {},  # no vehicle chosen
    {"fzg_11": "502"},  # a vehicle of the form, but not ticked in this report
    {"fzg_11": "999"},  # not on the form at all
])
def test_einweisungsfahrt_needs_one_of_the_reports_vehicles(form):
    draft, errors = _validate(person=["11"], rolle_11="EINWEISUNGSFAHRT", fahrzeug=["501"], **form)
    assert draft is None and errors == {
        "fzg_11": "Fahrzeug der Einweisungsfahrt wählen: eines der Fahrzeuge dieses Berichts."}


def test_einweisungsfahrt_not_on_a_trailer():
    options = dataclasses.replace(REPORT_OPTIONS, vehicles=(*REPORT_OPTIONS.vehicles, Choice("509", "Anhänger 1")))
    base = {"abteilung": ABT, "datum": "2026-12-13", "beginn": "19:00", "ende": "21:30",
            "thema": REPORT_TOPICS[ABT][0].key, "rolle_11": "EINWEISUNGSFAHRT", "fzg_11": "509"}
    lists = {"person": ["11"], "fahrzeug": ["509"]}
    draft, errors = validate_draft(lambda n: base.get(n, ""), lambda n: lists.get(n, []), options,
                                   REPORT_TOPICS[ABT], REPORT_MEMBERS[ABT], today=TODAY)
    assert draft is None and "fzg_11" in errors


def test_modules_and_the_general_tauglichkeit_need_people():
    """feueron keeps both on the person entries: without people they would be lost."""
    for form in ({"modul_1": "13", "lerneinheit_1": "PRAXIS"}, {"tauglichkeit": "53"}):
        draft, errors = _validate(**form)
        assert draft is None and set(errors) == {"person"}
        assert _validate(**form, person=["11"])[1] == {}
    assert _validate()[1] == {}  # a report without people stays possible


@pytest.mark.parametrize("raw", ["1.30", "0,20", "²", "1²", "٣٠"])
def test_ambiguous_times_and_odd_digits_are_refused(raw):
    assert parse_duration(raw) is None


def test_odd_digits_in_kilometres_and_plz_are_refused():
    _, errors = _validate(fahrzeug=["501"], km_501="²", plz="1²345")
    assert {"km_501", "plz"} <= set(errors)


def test_kilometre_rows_belong_to_exactly_one_vehicle():
    rows = [("a", "1. MTW - 14-17-10 - 0/1/5"), ("b", "2. MTW -  14-17-1 - 0/1/8"), ("c", "3. LF")]
    assert km_rows(rows, ["MTW - 14-17-1", "MTW - 14-17-10", "LF"]) == {
        "MTW - 14-17-1": "b", "MTW - 14-17-10": "a", "LF": "c"}
    # nobody can tell which row is meant: no km rather than wrong ones
    assert km_rows([("a", "1. LF"), ("b", "2. LF")], ["LF"]) == {}
    assert km_rows([("a", "1. LF"), ("b", "2. LF")], ["LF", "LF"]) == {}
    assert km_rows([("a", "1. LF 8")], ["DLK", ""]) == {}


def test_kilometres_read_back():
    assert all(same_km("1200", shown) for shown in ("1200", " 1200 ", "1.200", "1200,0", "1200.00"))
    assert same_km("0", "") and same_km("12", "012")
    assert not any(same_km("12", shown) for shown in ("", "120", "1", "x"))


def test_texts_shown_on_a_page():
    page = '<p>Knoten<br>geübt &amp; mehr</p><input name="verfasser" value="Max  Mustermann"><script>geheim</script>'
    assert shows_text(page, "Knoten\r\ngeübt & mehr") and shows_text(page, "Max Mustermann")
    assert not shows_text(page, "geheim") and not shows_text(page, "Erika")
