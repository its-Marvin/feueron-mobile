"""Reading feueron's "Tauglichkeiten Übersicht" and judging each column."""
from __future__ import annotations

import datetime as dt

import pytest

from feueron_mobile.feueron.tauglichkeiten import (
    AS_G26,
    AS_UEBUNG,
    ATEMSCHUTZ,
    ERSTE_HILFE,
    FUEHRUNGSZEUGNIS,
    MOTORSAEGE,
    UVV,
    VIEW_BY_KEY,
    Entry,
    Row,
    Status,
    TauglichkeitenData,
    einweisung_vehicle,
    einweisungen_view,
    entries_from_csv,
    persons_from_json,
    rows_for,
    sort_rows,
    status_of,
    vehicle_auflagen,
)

from .fakes import TG_PERSONS, tauglichkeiten_csv

TODAY = dt.date(2026, 12, 18)


def d(days: int) -> dt.date:
    return TODAY + dt.timedelta(days=days)


def test_the_report_is_read_by_column_name_in_either_encoding():
    text = ("Name;Pos.;Von;Bis;Bezeichnung\r\n"
            "Müller, Max;1;01.02.2026;31.01.2027;Unterweisung Atemschutz\r\n"
            "kurz;2\r\n"  # too short: left out
            ";3;01.02.2026;;Unterweisung Atemschutz\r\n"  # no name: left out
            "Müller,  Max ;4;;;G26.3 - Atemschutz\r\n")
    for data in (text.encode("cp1252"), text.encode("utf-8"), b"\xef\xbb\xbf" + text.encode("utf-8")):
        entries, names = entries_from_csv(data)
        assert names == {"mueller, max": "Müller, Max"}
        assert entries["mueller, max"] == (
            Entry("Unterweisung Atemschutz", dt.date(2026, 2, 1), dt.date(2027, 1, 31)),
            Entry("G26.3 - Atemschutz", None, None))  # empty dates stay empty (unreadable ones: below)


def test_an_unexpected_report_is_refused():
    with pytest.raises(ValueError):
        entries_from_csv(b"Pos.;Name;Titel\r\n1;A, B;C\r\n")
    with pytest.raises(ValueError):
        entries_from_csv(b"")


def test_the_entry_valid_longest_counts():
    entries = (Entry("G26.3 - Atemschutz", d(-1200), d(-5)),
               Entry("E ASG (Eignung) Gruppe 3 (Atemschutzgeräte G3)", d(-5), d(1000)),
               Entry("G26.3 - Atemschutz", d(10), d(2000)))  # not valid yet: doesn't count
    s = status_of(AS_G26, entries, TODAY)
    assert (s.state, s.until) == ("ok", d(1000))


@pytest.mark.parametrize(("end", "state"), [(0, "soon"), (90, "soon"), (91, "ok"), (-1, "expired")])
def test_states(end, state):
    s = status_of(UVV, (Entry("Unterweisung UVV Feuerwehren", d(-100), d(end)),), TODAY)
    assert (s.state, s.until) == (state, d(end))


def _report(*rows: tuple[str, str, str]) -> bytes:
    lines = ["Pos.;Name;Bezeichnung;Von;Bis;Ort;Auflagen Stichwort"]
    lines += [f"{n};Mustermann, Max;{title};{start};{end};;" for n, (title, start, end) in enumerate(rows, 1)]
    return "\r\n".join(lines).encode("cp1252")


@pytest.mark.parametrize("end", ["31.12.25", "2025-12-31", "31.12.2025 00:00", "unbefristet", "31.02.2025"])
def test_an_end_date_that_cant_be_read_never_counts_as_valid(end):
    usual = [("Unterweisung UVV Feuerwehren", "01.01.2026", "31.12.2027")] * 3  # the format is still dd.mm.yyyy
    entries, _ = entries_from_csv(_report(("G26.3 - Atemschutz", "01.01.2024", end), *usual))
    g26 = status_of(AS_G26, entries["mustermann, max"], TODAY)
    assert g26.state == "none"  # left out: grey, never "unbefristet"
    assert status_of(UVV, entries["mustermann, max"], TODAY).state == "ok"


def test_an_unreadable_end_date_does_not_hide_an_older_expired_entry():
    entries, _ = entries_from_csv(_report(("G26.3 - Atemschutz", "01.01.2022", "31.12.2025"),
                                          ("G26.3 - Atemschutz", "01.01.2025", "31.12.25"),
                                          ("Unterweisung UVV Feuerwehren", "01.01.2026", "")))
    assert status_of(AS_G26, entries["mustermann, max"], TODAY).state == "expired"
    assert status_of(UVV, entries["mustermann, max"], TODAY).state == "ok"  # empty: unbefristet


def test_a_start_date_that_cant_be_read_leaves_the_entry_out():
    entries, _ = entries_from_csv(_report(("G26.3 - Atemschutz", "gestern", "31.12.2027"),
                                          *[("Unterweisung UVV Feuerwehren", "01.01.2026", "31.12.2027")] * 2))
    assert status_of(AS_G26, entries["mustermann, max"], TODAY).state == "none"


def test_a_report_with_mostly_unreadable_dates_is_refused():
    with pytest.raises(ValueError, match="date format"):  # feueron changed its format: say so
        entries_from_csv(_report(("G26.3 - Atemschutz", "2024-01-01", "2025-12-31"),
                                 ("Unterweisung UVV Feuerwehren", "2026-01-01", "")))


def test_without_end_date_it_stays_valid_and_other_kinds_dont_count():
    entries = (Entry("Unterweisung Motorkettensägenführer/-in", d(-100), None),
               Entry("Unterweisung UVV Feuerwehren", d(-100), d(100)))
    assert status_of(MOTORSAEGE, entries, TODAY).state == "ok"
    assert status_of(MOTORSAEGE, entries, TODAY).until is None
    assert status_of(AS_UEBUNG, entries, TODAY).state == "none"


def test_uebung_counts_either_spelling_and_an_einsatz():
    for name in ("Einsatzübung unter Atemschutz", "Einsatzübung unter Atemschutzt", "Einsatz unter Atemschutz"):
        assert status_of(AS_UEBUNG, (Entry(name, d(-1), d(200)),), TODAY).state == "ok"


def test_atemschutz_needs_all_four_parts():
    full = (Entry("G26.3 - Atemschutz", d(-1), d(400)), Entry("Unterweisung Atemschutz", d(-1), d(50)),
            Entry("jährliche Belastungsübung (AS-ÜS)", d(-1), d(300)),
            Entry("Einsatz unter Atemschutz", d(-1), d(-3)))
    s = status_of(ATEMSCHUTZ, full, TODAY)
    assert (s.state, s.until) == ("expired", d(-3))  # the worst part, and the first end
    assert [sub.state for _, sub in s.parts] == ["ok", "soon", "ok", "expired"]
    s = status_of(ATEMSCHUTZ, full[:3] + (Entry("Einsatz unter Atemschutz", d(-1), d(200)),), TODAY)
    assert (s.state, s.until) == ("soon", d(50))
    s = status_of(ATEMSCHUTZ, full[:3], TODAY)  # no Übung
    assert (s.state, s.until, s.partial) == ("none", None, True)
    s = status_of(ATEMSCHUTZ, (), TODAY)
    assert (s.state, s.partial) == ("none", False)


def test_rows_follow_the_person_list_and_add_names_only_the_report_has():
    entries, names = entries_from_csv(tauglichkeiten_csv(TODAY))
    data = TauglichkeitenData(persons_from_json([TG_PERSONS]), entries, names)
    rows = rows_for(data, VIEW_BY_KEY["uebersicht"], TODAY)
    assert [(r.name, r.person_id) for r in rows] == [
        ("Fritz Extern", None), ("Erika Musterfrau", "2"), ("Max Mustermann", "1"), ("Hans Ohnefurcht", "3")]
    # UVV, Sonderrechte, Motorsäge, Atemschutz, Erste Hilfe, Führungszeugnis
    assert [c.state for c in rows[2].cells] == ["ok", "soon", "expired", "ok", "none", "none"]
    assert [c.state for c in rows[1].cells] == ["none", "none", "none", "soon", "ok", "none"]
    assert [c.state for c in rows[3].cells] == ["none"] * 5 + ["expired"]


def test_the_atemschutz_view_lists_its_gruppe_or_else_who_has_an_entry():
    entries, names = entries_from_csv(tauglichkeiten_csv(TODAY))
    view = VIEW_BY_KEY["atemschutz"]
    persons = persons_from_json([TG_PERSONS])
    data = TauglichkeitenData(persons, entries, names, {"Atemschutz": frozenset({"1", "3"})})
    assert [r.name for r in rows_for(data, view, TODAY)] == ["Max Mustermann", "Hans Ohnefurcht"]
    data = TauglichkeitenData(persons, entries, names)  # feueron has no such Gruppe
    assert [r.name for r in rows_for(data, view, TODAY)] == ["Erika Musterfrau", "Max Mustermann"]
    # the overview stays with everyone
    assert len(rows_for(data, VIEW_BY_KEY["uebersicht"], TODAY)) == 4


def test_a_shared_name_is_not_guessed():
    people = [{"id": "1", "vorname": "Max", "nachname": "Mustermann"},
              {"id": "7", "vorname": "Max", "nachname": "Mustermann"}]
    entries, names = entries_from_csv(tauglichkeiten_csv(TODAY))
    rows = rows_for(TauglichkeitenData(persons_from_json([people]), entries, names),
                    VIEW_BY_KEY["uebersicht"], TODAY)
    shared = [r for r in rows if r.name == "Max Mustermann"]
    assert len(shared) == 2
    assert all(c.state == "unknown" for r in shared for c in r.cells)
    assert all(sub.state == "unknown" for r in shared for _, sub in r.cells[3].parts)


def test_only_valid_people_from_the_list():
    people = persons_from_json([[{"id": "1/2", "vorname": "A", "nachname": "B"},
                                 {"id": "5", "vorname": "", "nachname": ""}, "x",
                                 {"id": "6", "vorname": "Eva", "nachname": "Zett"},
                                 {"id": "6", "vorname": "Eva", "nachname": "Zett"}]])
    assert [(p.id, p.name, p.key) for p in people] == [("6", "Eva Zett", "zett, eva")]
    # a part of the people missing: two of the same name could pass for one
    for broken in (None, {"error": "x"}, "x"):
        with pytest.raises(ValueError):
            persons_from_json([[{"id": "6", "vorname": "Eva", "nachname": "Zett"}], broken])


def test_sorting_by_a_part_puts_the_least_valid_first():
    view = VIEW_BY_KEY["uebersicht"]

    def row(name: str, status: Status) -> Row:
        return Row(name, None, (status, Status("none"), Status("none"), Status("none")))
    rows = (row("A", Status("ok")), row("B", Status("unknown")), row("C", Status("ok", d(400))),
            row("D", Status("none")), row("E", Status("soon", d(20))), row("F", Status("expired", d(-3))),
            row("G", Status("expired", d(-300))), row("H", Status("none")))

    def names(key: str, descending: bool = False) -> str:
        return "".join(r.name for r in sort_rows(rows, view, key, descending))
    assert names("uvv") == "DHGFECAB"  # unbefristet last, a shared name below everything
    assert names("uvv", descending=True) == "ACEFGDHB"  # same validity: still in name order
    assert names("name") == "ABCDEFGH" and names("name", descending=True) == "HGFEDCBA"
    assert names("strecke") == "ABCDEFGH"  # not a part of this view: by name


# --- v1.4.0: Erste Hilfe, Führungszeugnis, Einweisungsfahrten -------------------------------

def test_erste_hilfe_counts_the_latest_entry_under_any_of_its_names():
    older_longer = Entry("Erstausbildung Erste Hilfe", d(-900), d(400))
    newer_shorter = Entry("Fortbildung Erste Hilfe", d(-30), d(60))
    s = status_of(ERSTE_HILFE, (older_longer, newer_shorter), TODAY)
    assert (s.state, s.until) == ("soon", d(60))  # the latest, not the one valid longest
    assert status_of(ERSTE_HILFE, (Entry("Erste Hilfe", d(-10), None),), TODAY).state == "ok"
    s = status_of(ERSTE_HILFE, (Entry("Ausbildung in Erster Hilfe", d(-800), d(-1)),), TODAY)
    assert s.state == "expired"
    assert status_of(ERSTE_HILFE, (Entry("Erste-Hilfe-Kurs", d(-1), None),), TODAY).state == "none"
    # one that starts later does not count yet
    assert status_of(ERSTE_HILFE, (older_longer, Entry("Erste Hilfe", d(5), d(800))), TODAY).until == d(400)


def test_a_fuehrungszeugnis_counts_until_bis_or_three_years_without_one():
    def fz(start, end):
        return status_of(FUEHRUNGSZEUGNIS, (Entry("Führungszeugnis", start, end),), TODAY)
    assert (fz(dt.date(2025, 3, 1), dt.date(2027, 1, 1)).until) == dt.date(2027, 1, 1)  # Bis first
    assert fz(dt.date(2025, 3, 1), None).until == dt.date(2028, 3, 1)  # no Bis: 3 years
    assert fz(dt.date(2025, 3, 1), dt.date(2035, 1, 1)).until == dt.date(2035, 1, 1)  # Bis as it is
    assert fz(dt.date(2023, 12, 1), None).state == "expired"
    assert fz(dt.date(2024, 2, 29), None).until == dt.date(2027, 2, 28)
    assert fz(None, dt.date(2030, 1, 1)).until == dt.date(2030, 1, 1)  # Bis without Von
    assert fz(None, None).state == "none"  # neither: never valid (fail closed)


def test_vehicles_without_einweisung_and_their_names():
    assert not einweisung_vehicle("Privat-PKW Müller") and not einweisung_vehicle("PRIVATFAHRZEUG")
    assert not einweisung_vehicle("Anhänger Ölschaden") and not einweisung_vehicle("TSA-ANHÄNGER")
    assert not einweisung_vehicle("Feuerwehrhaus") and not einweisung_vehicle("Haus 1")
    assert einweisung_vehicle("MD_HLF - 14-44-1")
    assert vehicle_auflagen("  MD_HLF  -  14-44-1 ") == "MD_HLF - 14-44-1"
    assert len(vehicle_auflagen("X" * 120)) == 80
    view = einweisungen_view([("501", "MD_HLF - 14-44-1"), ("9", "Anhänger"), ("x1", "Bad id"),
                              ("501", "twice"), ("502", "MD_MTW - 14-17-1")])
    assert [(p.key, p.label) for p in view.parts] == [("fzg-alle", "Allgemein"),
                                                     ("fzg-501", "MD_HLF - 14-44-1"),
                                                     ("fzg-502", "MD_MTW - 14-17-1")]
    assert [p.key for p in einweisungen_view([]).parts] == ["fzg-alle"]


def test_einweisungen_per_vehicle_never_expire_and_need_the_vehicle_in_auflagen():
    entries, names = entries_from_csv(tauglichkeiten_csv(TODAY))
    data = TauglichkeitenData(persons_from_json([TG_PERSONS]), entries, names)
    view = einweisungen_view([("501", "MD_HLF - 14-44-1"), ("502", "MD_MTW - 14-17-1")])
    rows = {r.name: [c.state for c in r.cells] for r in rows_for(data, view, TODAY)}
    # Allgemein, HLF, MTW: an entry without or with an unknown vehicle counts for Allgemein only
    assert rows["Hans Ohnefurcht"] == ["ok", "ok", "none"]
    assert rows["Max Mustermann"] == ["ok", "none", "ok"]  # case and spaces don't matter
    assert rows["Erika Musterfrau"] == ["ok", "none", "none"]
    assert rows["Fritz Extern"] == ["none", "none", "none"]
    assert status_of(view.parts[1], (Entry("Einweisungsfahrt", d(-900), d(-800), "MD_HLF - 14-44-1"),),
                     TODAY).state == "ok"  # never expires, whatever its Bis


def test_the_general_einweisungsfahrt_lists_its_entries_newest_first():
    from feueron_mobile.feueron.tauglichkeiten import EINWEISUNG_ALLE, is_vehicle_key
    old = Entry("Einweisungsfahrt", d(-400), None, "MD_HLF - 14-44-1")
    new = Entry("Einweisungsfahrt", d(-10), d(-5), "")
    s = status_of(EINWEISUNG_ALLE, (old, new, Entry("G26.3", d(-1), None)), TODAY)
    assert s.state == "ok" and s.entries == (new, old)
    assert status_of(EINWEISUNG_ALLE, (), TODAY).state == "none"
    assert is_vehicle_key("fzg-alle") and is_vehicle_key("fzg-501") and not is_vehicle_key("fzg-x")


def test_the_length_of_a_fuehrungszeugnis_without_bis_is_configured():
    from feueron_mobile.feueron.tauglichkeiten import VIEWS, with_fuehrungszeugnis_years
    overview = VIEWS[0]
    assert with_fuehrungszeugnis_years(overview, 3) is overview
    assert with_fuehrungszeugnis_years(VIEWS[1], 5) is VIEWS[1]  # no Führungszeugnis there
    five = with_fuehrungszeugnis_years(overview, 5)
    part = next(p for p in five.parts if p.key == "fuehrungszeugnis")
    assert part.default_years == 5 and [p.key for p in five.parts] == [p.key for p in overview.parts]
    entry = Entry("Führungszeugnis", dt.date(2025, 3, 1), None)
    assert status_of(part, (entry,), TODAY).until == dt.date(2030, 3, 1)
    with_bis = Entry("Führungszeugnis", dt.date(2025, 3, 1), dt.date(2026, 1, 1))
    assert status_of(part, (with_bis,), TODAY).until == dt.date(2026, 1, 1)  # a Bis still counts
