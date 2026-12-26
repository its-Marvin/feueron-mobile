import datetime as dt

import pytest

from feueron_mobile.feueron.sections import (
    SECTIONS,
    SectionDef,
    format_value,
    humanize_key,
    section_from_json,
)

TODAY = dt.date(2026, 12, 13)
DIENSTGRADE = next(s for s in SECTIONS if s.endpoint == "dienstgrade")
EHRUNGEN = next(s for s in SECTIONS if s.endpoint == "ehrungen")


def test_ranges_active_first_then_newest():
    data = [
        {"id": "1", "bezeichnung": "Feuerwehrmann", "von": "2008-03-01", "bis": "2012-01-31"},
        {"id": "2", "bezeichnung": "Hauptfeuerwehrmann", "von": "2020-02-01", "bis": None,
         "befoerderungsgrund1": "Lehrgang", "personDokumente": [{"x": 1}]},
        {"id": "3", "bezeichnung": "Oberfeuerwehrmann", "von": "2012-02-01", "bis": "2020-01-31"},
    ]
    sec = section_from_json(DIENSTGRADE, data, TODAY)
    assert [e.title for e in sec.entries] == ["Hauptfeuerwehrmann", "Oberfeuerwehrmann", "Feuerwehrmann"]
    first = sec.entries[0]
    assert first.active and first.when == "seit 01.02.2020"
    assert first.facts == (("Beförderungsgrund", "Lehrgang"),)  # ids/docs hidden
    assert not sec.entries[1].active and sec.entries[1].when == "01.02.2012 – 31.01.2020"


def test_single_date_and_labels():
    data = [{"id": "9", "bezeichnung": "Ehrennadel Silber", "verliehenAm": "2021-03-12",
             "beantragtAm": "2020-11-01", "status": "VERLIEHEN", "ort": ""}]
    e = section_from_json(EHRUNGEN, data, TODAY).entries[0]
    assert e.title == "Ehrennadel Silber" and e.when == "12.03.2021"
    assert ("Beantragt am", "01.11.2020") in e.facts and ("Status", "Verliehen") in e.facts


def test_unknown_section_is_rendered_generically():
    defn = SectionDef("tauglichkeiten", "Tauglichkeiten", "Einsatzdienst")
    data = [{"id": "1", "art": "G26.3", "gueltigBis": "2027-05-01", "naechsteUntersuchung": "2027-04-01",
             "arzt": {"id": "4", "name": "Dr. Muster"}, "eingeschraenkt": False, "bemerkungAtemschutz": "ok",
             "untersuchungsart": "NACHUNTERSUCHUNG"}]
    e = section_from_json(defn, data, TODAY).entries[0]
    assert e.title == "G26.3" and e.when == "bis 01.05.2027" and e.active
    facts = dict(e.facts)
    assert facts["Naechste untersuchung"] == "01.04.2027"
    assert facts["Arzt"] == "Dr. Muster"
    assert facts["Untersuchungsart"] == "Nachuntersuchung"
    assert "Eingeschraenkt" not in facts  # False booleans are not shown


def test_empty_and_garbage_input():
    assert section_from_json(DIENSTGRADE, None, TODAY).entries == ()
    assert section_from_json(DIENSTGRADE, [None, "x", {"id": "1"}], TODAY).entries == ()


def test_entry_without_title_uses_first_fact():
    defn = SectionDef("x", "X", "Y")
    e = section_from_json(defn, [{"kennung": "ABC-1", "nummer": 7}], TODAY).entries[0]
    assert e.title == "ABC-1" and e.facts == (("Nummer", "7"),)


def test_helpers():
    assert humanize_key("verleiherGrund1") == "Verleiher grund 1"
    assert humanize_key("organisation.name") == "Organisation"
    assert format_value(True) == "Ja" and format_value(False) == ""
    assert format_value("2025-02-07T10:11:12.000Z") == "07.02.2025"
    assert format_value(["a", None, {"name": "b"}]) == "a, b"
    assert format_value("THW") == "THW" and format_value("ATEMSCHUTZ") == "Atemschutz"


def test_anchors_are_safe_and_unique():
    anchors = [s.anchor for s in SECTIONS]
    assert len(set(anchors)) == len(anchors)
    assert all(a.replace("-", "").isalnum() for a in anchors)


AUSBILDUNGEN = next(s for s in SECTIONS if s.endpoint == "ausbildungen")
TAUGLICHKEITEN = next(s for s in SECTIONS if s.endpoint == "tauglichkeiten")


def test_ausbildungen_nested_lehrgang():
    data = [{"id": "1", "status": "BESTANDEN", "statusAusLehrgang": "Bestanden (Kreis)",
             "anmeldedatum": "2019-01-10", "personDokumente": [{"id": "5"}],
             "lehrgang": {"bezeichnung": "Truppführer", "bezeichnungKurz": "TF", "von": "2019-03-01",
                          "bis": "2019-03-30", "dauerInMinuten": 2100, "lehrgangsort": "Kreisfeuerwehrzentrale",
                          "veranstalter": None}}]
    sec = section_from_json(AUSBILDUNGEN, data, TODAY)
    e = sec.entries[0]
    assert e.title == "Truppführer" and e.when == "01.03.2019 – 30.03.2019"
    facts = dict(e.facts)
    assert facts == {"Abkürzung": "TF", "Status": "Bestanden", "Ergebnis": "Bestanden (Kreis)",
                     "Ort": "Kreisfeuerwehrzentrale", "Dauer": "35 h", "Angemeldet am": "10.01.2019"}
    assert AUSBILDUNGEN.params == {"hideUnfinished": "true"}


def test_tauglichkeiten_summary_and_noise_suppression():
    data = [
        {"id": "1", "bezeichnung": "G26.3 - Atemschutz", "von": "2023-05-01", "bis": "2026-05-01",
         "voraussetzungenStatus": "ERFUELLT"},
        {"id": "2", "bezeichnung": "G26.3 - Atemschutz", "von": "2020-05-01", "bis": "2023-05-01"},
        {"id": "3", "bezeichnung": "Unterweisung Atemschutz", "von": "2026-01-10", "bis": "2027-01-10",
         "taetigkeit": "Unterweisung Atemschutz", "dauerInMinuten": 90},
        {"id": "4", "bezeichnung": "Belastungsübung", "von": "2025-12-01", "bis": "2027-12-01",
         "voraussetzungenStatus": "NICHT_ERFUELLT"},
    ]
    sec = section_from_json(TAUGLICHKEITEN, data, TODAY)
    assert [(v.title, v.state) for v in sec.summary] == [
        ("Belastungsübung", "unmet"), ("G26.3 - Atemschutz", "expired"), ("Unterweisung Atemschutz", "soon")]
    unterweisung = next(e for e in sec.entries if e.title == "Unterweisung Atemschutz")
    assert unterweisung.facts == (("Dauer", "1 h 30 min"),)  # Tätigkeit == title is dropped
    g26 = next(e for e in sec.entries if e.title.startswith("G26") and e.active is False and e.end.year == 2026)
    assert ("Voraussetzungen", "Erfuellt") not in g26.facts
    bel = next(e for e in sec.entries if e.title == "Belastungsübung")
    assert ("Voraussetzungen", "Nicht erfuellt") in bel.facts
    assert len(sec.current) == 1 and len(sec.past) == 3  # "nicht erfüllt" is not valid


def test_format_minutes():
    from feueron_mobile.feueron.sections import format_minutes
    assert format_minutes(45) == "45 min" and format_minutes(120) == "2 h"
    assert format_minutes(0) == "" and format_minutes(None) == "" and format_minutes(True) == ""


def test_summary_hides_validities_expired_over_two_years():
    data = [
        {"id": "1", "bezeichnung": "G26.3 - Atemschutz", "von": "2021-12-13", "bis": "2024-12-13"},
        {"id": "2", "bezeichnung": "G25", "von": "2019-12-12", "bis": "2024-12-12"},
    ]
    sec = section_from_json(TAUGLICHKEITEN, data, TODAY)
    assert [(v.title, v.state) for v in sec.summary] == [("G26.3 - Atemschutz", "expired")]
    assert len(sec.entries) == 2  # history keeps everything


def test_years_before_leap_day():
    from feueron_mobile.feueron.sections import years_before
    assert years_before(dt.date(2028, 2, 29), 2) == dt.date(2026, 2, 28)


def test_fahrerlaubnisse():
    defn = next(s for s in SECTIONS if s.endpoint == "fahrerlaubnisse")
    assert defn.params == {"hideOutdated": "true"}
    data = [{"id": "46174", "zweitOrganisation": None, "bezeichnung": "C", "von": "2010-09-11",
             "bis": None, "ausstellungsbehoerde": "Landkreis Gifhorn", "info1": "", "info2": "",
             "fuehrerscheinnummer": "B072RRE2I55", "personDokumente": []}]
    sec = section_from_json(defn, data, TODAY)
    e = sec.current[0]
    assert e.title == "C" and e.when == "seit 11.09.2010"
    assert e.facts == (("Ausstellungsbehörde", "Landkreis Gifhorn"), ("Führerscheinnummer", "B072RRE2I55"))


def test_summary_includes_open_ended_qualifications():
    data = [
        {"id": "1", "bezeichnung": "Atemschutz-Unterweisung", "von": "2026-01-01", "bis": None},
        {"id": "2", "bezeichnung": "Atemschutz-Unterweisung", "von": "2020-01-01", "bis": "2021-01-01"},
        {"id": "3", "bezeichnung": "G26.3 - Atemschutz", "von": "2025-01-01", "bis": "2028-01-01"},
        {"id": "4", "bezeichnung": "Künftig", "von": "2027-06-01", "bis": None},  # not started yet
    ]
    sec = section_from_json(TAUGLICHKEITEN, data, TODAY)
    assert [(v.title, v.until, v.state) for v in sec.summary] == [
        ("G26.3 - Atemschutz", dt.date(2028, 1, 1), "ok"),
        ("Atemschutz-Unterweisung", None, "ok"),
    ]


def test_future_start_is_upcoming_not_current():
    data = [
        {"id": "1", "bezeichnung": "G26.3 - Atemschutz", "von": "2022-01-01", "bis": "2025-01-01"},
        {"id": "2", "bezeichnung": "G26.3 - Atemschutz", "von": "2027-02-01", "bis": "2030-02-01"},
        {"id": "3", "bezeichnung": "Nur Ende", "bis": "2027-12-31"},
    ]
    sec = section_from_json(TAUGLICHKEITEN, data, TODAY)
    # the future one doesn't make an expired qualification look valid
    assert [(v.title, v.state) for v in sec.summary] == [
        ("G26.3 - Atemschutz", "expired"), ("Nur Ende", "ok")]
    assert [e.title for e in sec.upcoming] == ["G26.3 - Atemschutz"]
    assert len(sec.current) == 1 and len(sec.past) == 1  # end-only record counts as current
    rank = section_from_json(DIENSTGRADE, [{"id": "1", "bezeichnung": "HFM", "von": "2027-03-01"}], TODAY)
    assert rank.current == () and rank.past == () and len(rank.upcoming) == 1


def test_summary_counts_einweisungsfahrten_per_vehicle_and_the_fuehrungszeugnis_by_bis():
    data = [
        {"bezeichnung": "Einweisungsfahrt", "von": "2024-01-01", "bis": None, "auflagen": "MD_HLF - 14-44-1"},
        {"bezeichnung": "Einweisungsfahrt", "von": "2025-01-01", "bis": None, "auflagen": "MD_MTW - 14-17-1"},
        {"bezeichnung": "Einweisungsfahrt", "von": "2025-02-01", "bis": None},  # no vehicle named
        {"bezeichnung": "Führungszeugnis", "von": "2022-06-01", "bis": None},  # no Bis: 3 years
        {"bezeichnung": "Führungszeugnis", "bis": "2023-01-01"},  # Bis counts, even without Von
        {"bezeichnung": "Führungszeugnis"},  # neither: never valid
    ]
    sec = section_from_json(TAUGLICHKEITEN, data, TODAY)
    summary = {v.title: (v.state, v.until) for v in sec.summary}
    assert summary == {
        "Einweisungsfahrt – MD_HLF - 14-44-1": ("ok", None),
        "Einweisungsfahrt – MD_MTW - 14-17-1": ("ok", None),
        "Einweisungsfahrt": ("ok", None),
        "Führungszeugnis": ("expired", dt.date(2025, 6, 1)),
    }
    assert len(sec.entries) == 6  # the history keeps every entry
    data[3] = {"bezeichnung": "Führungszeugnis", "von": "2022-06-01", "bis": "2030-01-01"}
    summary = {v.title: v.until for v in section_from_json(TAUGLICHKEITEN, data, TODAY).summary}
    assert summary["Führungszeugnis"] == dt.date(2030, 1, 1)  # a Bis is taken as it is


def test_the_length_of_a_fuehrungszeugnis_without_bis_is_configured():
    from feueron_mobile.feueron.sections import SECTIONS, with_fuehrungszeugnis_years
    data = [{"bezeichnung": "Führungszeugnis", "von": "2022-06-01", "bis": None}]
    five = with_fuehrungszeugnis_years(TAUGLICHKEITEN, 5)
    assert five.summary_default_years == {"Führungszeugnis": 5}
    assert TAUGLICHKEITEN.summary_default_years == {"Führungszeugnis": 3}  # unchanged
    summary = {v.title: (v.state, v.until) for v in section_from_json(five, data, TODAY).summary}
    assert summary == {"Führungszeugnis": ("ok", dt.date(2027, 6, 1))}
    other = next(d for d in SECTIONS if d is not TAUGLICHKEITEN)
    assert with_fuehrungszeugnis_years(other, 5) is other


@pytest.mark.parametrize("bis", ["31.12.2020", "2020-13-45", "abgelaufen", 20201231, "0000-00-00"])
def test_an_unreadable_date_never_counts_as_valid(bis):
    sec = section_from_json(TAUGLICHKEITEN, [
        {"id": "1", "bezeichnung": "G26.3 - Atemschutz", "von": "2023-05-01", "bis": bis}], TODAY)
    assert sec.summary == () and sec.current == ()  # not "unbefristet"
    [entry] = sec.entries
    assert ("Bis (nicht lesbar)", str(bis)) in entry.facts  # but nothing is hidden
    sec = section_from_json(TAUGLICHKEITEN, [
        {"id": "1", "bezeichnung": "G25", "von": "bald", "bis": "2030-01-01"}], TODAY)
    assert sec.summary == ()


def test_requirements_not_met_until_a_later_entry_counts():
    failed = {"id": "1", "bezeichnung": "Belastungsübung", "von": "2026-11-01", "bis": "2027-11-01",
              "voraussetzungenStatus": "NICHT_ERFUELLT"}

    def summary(*data):
        return [(v.title, v.state) for v in section_from_json(TAUGLICHKEITEN, list(data), TODAY).summary]
    before = {"id": "2", "bezeichnung": "Belastungsübung", "von": "2026-01-01", "bis": "2027-06-01"}
    after = {"id": "3", "bezeichnung": "Belastungsübung", "von": "2026-12-01", "bis": "2027-12-01"}
    assert summary(failed) == [("Belastungsübung", "unmet")]
    assert summary(failed, before) == [("Belastungsübung", "unmet"), ("Belastungsübung", "ok")]
    assert summary(failed, after) == [("Belastungsübung", "ok")]
    assert summary(dict(failed, bis="2024-01-01")) == []  # long ago


@pytest.mark.parametrize(("entries", "state"), [
    # Erste Hilfe: the newest entry under any of the four names, not the one valid longest
    ([("Erste Hilfe", "2010-01-01", ""), ("Fortbildung Erste Hilfe", "2023-01-01", "2025-01-01")], "expired"),
    ([("Erste Hilfe", "2010-01-01", "2012-01-01"), ("Ausbildung in Erster Hilfe", "2026-01-01", "")], "ok"),
    # an Einweisungsfahrt never expires, whatever its "Bis"
    ([("Einweisungsfahrt", "2020-01-01", "2021-01-01")], "ok"),
    ([("Führungszeugnis", "2022-06-01", "")], "expired"),
    ([("Führungszeugnis", "2025-01-01", "")], "ok"),
])
def test_person_page_and_tauglichkeiten_page_agree(entries, state):
    from feueron_mobile.feueron import tauglichkeiten as tg
    data = [{"id": str(i), "bezeichnung": name, "von": von, "bis": bis or None}
            for i, (name, von, bis) in enumerate(entries)]
    [shown] = section_from_json(TAUGLICHKEITEN, data, TODAY).summary
    parts = {p.title: p for p in (tg.ERSTE_HILFE, tg.FUEHRUNGSZEUGNIS, tg.EINWEISUNG_ALLE)}
    title = "Erste Hilfe" if "Hilfe" in entries[0][0] else entries[0][0]
    part = parts.get(title) or tg.EINWEISUNG_ALLE
    day = dt.date.fromisoformat
    rows = [tg.Entry(name, day(von), day(bis) if bis else None) for name, von, bis in entries]
    assert shown.title == title and shown.state == state
    assert (tg.status_of(part, rows, TODAY).state, tg.status_of(part, rows, TODAY).until) == (state, shown.until)
