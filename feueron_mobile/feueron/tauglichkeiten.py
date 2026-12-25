"""Tauglichkeiten of many people at once: feueron's report "Tauglichkeiten Übersicht".

feueron answers the report as CSV (verified 2026-12-18, attended): one row per Tauglichkeit
entry, history included, with the person's name ("Nachname, Vorname") but no person id:

    Pos.;Name;Bezeichnung;Von;Bis;Ort;Auflagen Stichwort

"Pos." only numbers the rows. An Einweisungsfahrt names its vehicle in "Auflagen Stichwort"
(owner, 2026-12-23): the Dienstbericht writes it there. The rows are matched to the people of feueron's person list by
name; a name two people share can't be matched and is shown as unknown for both.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from .persons import fold
from .sections import FUEHRUNGSZEUGNIS as FUEHRUNGSZEUGNIS_NAME
from .sections import SOON_DAYS

#: Only these Abteilungen are listed (owner): matched by name prefix ("Einsatzabteilung FF").
TAUGLICHKEIT_ABTEILUNGEN = ("Einsatzabteilung",)

#: The Atemschutz view lists the Atemschutzgeräteträger: the Zug/Gruppe of this name (owner).
ATEMSCHUTZ_GRUPPE = "Atemschutz"

#: The most rows read from one report (a Samtgemeinde's Einsatzabteilung has a few thousand).
MAX_ROWS = 50_000

_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Part:
    """One column: a Tauglichkeit, or several of feueron's names that count the same.

    With `parts`, a combination: valid only while every part is (Atemschutz)."""
    key: str
    label: str  # short, for the column head (soft hyphens where it may break)
    title: str  # full, for the legend and tooltips
    names: tuple[str, ...] = ()  # feueron's Bezeichnung, exact; the one valid longest counts
    parts: tuple[Part, ...] = ()
    #: the entry with the latest "Von" counts, not the one valid longest
    latest: bool = False
    #: without a "Bis", valid this many years after "Von" (0: an empty "Bis" is unbefristet)
    default_years: int = 0
    #: valid once there is an entry, whatever its "Bis"
    never_expires: bool = False
    #: only entries with this "Auflagen Stichwort" (folded, see `name_key`); "" = any
    auflagen: str = ""
    #: the tooltip lists the entries found (their "Auflagen Stichwort" and "Von")
    details: bool = False


@dataclass(frozen=True)
class View:
    key: str
    title: str
    parts: tuple[Part, ...]
    #: only the members of this Zug/Gruppe; where feueron has no such Gruppe, only people with an
    #: entry of one of the view's kinds (expired ones too)
    gruppe: str = ""


# feueron's names, as in the report (verified 2026-12-18) or as the owner gave them
# (UVV, Sonder- und Wegerechte: the same labels as FM_TAUGLICHKEITEN).
UVV = Part("uvv", "UVV", "Unterweisung UVV", ("Unterweisung UVV Feuerwehren",))
SONDERRECHTE = Part("sonderrechte", "Sonder\u00adrechte", "Sonder- und Wegerechte",
                    ("Unterweisung Sonder- und Wegerechte nach §§ 35 und 38 StVO",))
MOTORSAEGE = Part("motorsaege", "Motor\u00adsäge", "Motorkettensäge",
                  ("Unterweisung Motorkettensägenführer/-in",))
# Atemschutz: the medical examination under either name (E ASG G3 is the newer one), the
# Unterweisung, the Strecke, and an Übung or an Einsatz. "Atemschutzt" is a second, misspelled
# Tauglichkeit in feueron that is in use (owner: counts as well).
AS_G26 = Part("g26", "G26.3", "G26.3 / Eignung Atemschutz",
              ("G26.3 - Atemschutz", "E ASG (Eignung) Gruppe 3 (Atemschutzgeräte G3)"))
AS_UNTERWEISUNG = Part("unterweisung", "Unter\u00adweisung", "Unterweisung Atemschutz", ("Unterweisung Atemschutz",))
AS_STRECKE = Part("strecke", "Strecke", "Belastungsübung (Strecke)", ("jährliche Belastungsübung (AS-ÜS)",))
AS_UEBUNG = Part("uebung", "Übung", "Übung oder Einsatz unter Atemschutz",
                 ("Einsatzübung unter Atemschutz", "Einsatzübung unter Atemschutzt",
                  "Einsatz unter Atemschutz"))
ATEMSCHUTZ = Part("atemschutz", "Atem\u00adschutz", "Atemschutz (alle vier Teile)",
                  parts=(AS_G26, AS_UNTERWEISUNG, AS_STRECKE, AS_UEBUNG))
# Erste Hilfe under any of feueron's four names, the latest entry counts (owner, 2026-12-23).
ERSTE_HILFE = Part("erste-hilfe", "Erste Hilfe", "Erste Hilfe",
                   ("Ausbildung in Erster Hilfe", "Erste Hilfe", "Erstausbildung Erste Hilfe",
                    "Fortbildung Erste Hilfe"), latest=True)
#: A Führungszeugnis counts until its "Bis"; without one 3 years after "Von" (owner, 2026-12-23).
#: The length is configured (FM_FUEHRUNGSZEUGNIS_JAHRE, see `with_fuehrungszeugnis_years`).
FUEHRUNGSZEUGNIS_YEARS = 3
FUEHRUNGSZEUGNIS = Part("fuehrungszeugnis", "Führungs\u00adzeugnis", "Führungszeugnis",
                        (FUEHRUNGSZEUGNIS_NAME,), default_years=FUEHRUNGSZEUGNIS_YEARS)
EINWEISUNGSFAHRT = "Einweisungsfahrt"
#: The Einweisungen view's first column: any Einweisungsfahrt, whatever its "Auflagen Stichwort"
#: says, even nothing or a name that is no vehicle of the list (owner, 2026-12-23).
EINWEISUNG_ALLE = Part("fzg-alle", "Allgemein", "Einweisungsfahrt (jedes Fahrzeug)", (EINWEISUNGSFAHRT,),
                       never_expires=True, details=True)
#: Vehicles whose name contains one of these get no column (owner): private cars, trailers,
#: buildings ("haus").
EINWEISUNG_EXCLUDED = ("privat", "anhänger", "haus")
#: feueron's "Auflagen Stichwort" holds at most this many characters (maxlength, 2026-12-23).
AUFLAGEN_MAX = 80
#: The view of the Einweisungsfahrten: its parts are the vehicles, see `einweisungen_view`.
EINWEISUNGEN = "einweisungen"

VIEWS = (
    View("uebersicht", "Übersicht", (UVV, SONDERRECHTE, MOTORSAEGE, ATEMSCHUTZ, ERSTE_HILFE,
                                     FUEHRUNGSZEUGNIS)),
    View("atemschutz", "Atemschutz", ATEMSCHUTZ.parts, gruppe=ATEMSCHUTZ_GRUPPE),
    View(EINWEISUNGEN, "Einweisungen", ()),
)
VIEW_BY_KEY = {v.key: v for v in VIEWS}
_VEHICLE_KEY = re.compile(r"^fzg-(?:\d{1,12}|alle)$")


def with_fuehrungszeugnis_years(view: View, years: int) -> View:
    """The view with the configured length of a Führungszeugnis without "Bis"."""
    if years == FUEHRUNGSZEUGNIS_YEARS or FUEHRUNGSZEUGNIS not in view.parts:
        return view
    parts = tuple(replace(p, default_years=years) if p is FUEHRUNGSZEUGNIS else p for p in view.parts)
    return replace(view, parts=parts)


def vehicle_auflagen(label: str) -> str:
    """What an Einweisungsfahrt carries in "Auflagen Stichwort" for a vehicle: its name, as
    feueron's vehicle list shows it, cut to the field's length."""
    return _SPACES.sub(" ", label).strip()[:AUFLAGEN_MAX].strip()


def einweisung_vehicle(label: str) -> bool:
    """Whether a vehicle gets an Einweisungsfahrt (column and choice): see EINWEISUNG_EXCLUDED."""
    folded = label.casefold()
    return not any(word in folded for word in EINWEISUNG_EXCLUDED)


def is_vehicle_key(key: str) -> bool:
    return bool(_VEHICLE_KEY.match(key))


def einweisungen_view(vehicles: Iterable[tuple[str, str]]) -> View:
    """The Einweisungen view: the general column, then one per vehicle (id, name), in the given
    order. Only the general column: feueron gave no vehicle to show."""
    parts: list[Part] = [EINWEISUNG_ALLE]
    seen: set[str] = set()
    for vid, label in vehicles:
        name = vehicle_auflagen(label)
        if not vid.isdigit() or len(vid) > 12 or not name or vid in seen or not einweisung_vehicle(name):
            continue
        seen.add(vid)
        parts.append(Part(f"fzg-{vid}", name, f"Einweisungsfahrt {name}", (EINWEISUNGSFAHRT,),
                          never_expires=True, auflagen=name_key(name), details=True))
    return View(EINWEISUNGEN, VIEW_BY_KEY[EINWEISUNGEN].title, tuple(parts))


@dataclass(frozen=True)
class Entry:
    title: str
    start: dt.date | None
    end: dt.date | None  # None: no end date (unbefristet)
    auflagen: str = ""  # "Auflagen Stichwort" (an Einweisungsfahrt's vehicle)


@dataclass(frozen=True)
class Person:
    id: str
    name: str  # "Vorname Nachname", as in the person list
    key: str  # the report's "Nachname, Vorname", folded


@dataclass(frozen=True)
class TauglichkeitenData:
    """What feueron sent: the people and the report's entries by folded name."""
    persons: tuple[Person, ...]
    entries: dict[str, tuple[Entry, ...]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)  # folded name -> name as in the report
    #: person ids per Zug/Gruppe a view needs; a Gruppe feueron doesn't have is missing
    gruppen: dict[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Status:
    state: str  # "ok" | "soon" | "expired" | "none" | "unknown"
    until: dt.date | None = None  # None with "ok": unbefristet
    parts: tuple[tuple[Part, Status], ...] = ()  # a combination's parts
    entries: tuple[Entry, ...] = ()  # with `Part.details`: the entries found, newest first

    @property
    def partial(self) -> bool:
        """A combination of which some parts are there, but not all."""
        return self.state == "none" and any(s.state != "none" for _, s in self.parts)


@dataclass(frozen=True)
class Row:
    name: str
    person_id: str | None  # None: not in the person list, or the name is not unique
    cells: tuple[Status, ...]


def display_name(report_name: str) -> str:
    """The report's "Nachname, Vorname" as the person list shows names: "Vorname Nachname"."""
    nachname, sep, vorname = report_name.partition(",")
    return f"{vorname.strip()} {nachname.strip()}".strip() if sep else report_name


def name_key(text: str) -> str:
    return fold(_SPACES.sub(" ", text).strip())


def _de_date(value: str) -> dt.date | None:
    m = _DATE.match(value.strip())
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _decode(data: bytes) -> str:
    # feueron says UTF-8 but sent Windows-1252 (verified 2026-12-18); accept both
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def entries_from_csv(data: bytes) -> tuple[dict[str, tuple[Entry, ...]], dict[str, str]]:
    """The report's rows by folded person name. ValueError when it is not the expected report."""
    reader = csv.reader(io.StringIO(_decode(data)), delimiter=";")
    header = [h.strip() for h in next(reader, [])]
    try:
        i_name, i_title, i_from, i_to = (header.index(h) for h in ("Name", "Bezeichnung", "Von", "Bis"))
    except ValueError:
        raise ValueError("unexpected report columns") from None
    i_auflagen = header.index("Auflagen Stichwort") if "Auflagen Stichwort" in header else -1
    width = max(i_name, i_title, i_from, i_to) + 1
    found: dict[str, list[Entry]] = {}
    names: dict[str, str] = {}
    dated = unreadable = 0  # date fields with a value; of these, ones that aren't dd.mm.yyyy
    for n, row in enumerate(reader):
        if n >= MAX_ROWS:
            break
        if len(row) < width:
            continue
        name, title = _SPACES.sub(" ", row[i_name]).strip(), _SPACES.sub(" ", row[i_title]).strip()
        if not name or not title:
            continue
        # Only an empty "Bis" is unbefristet. A date that can't be read must never count as
        # valid: the entry is left out (grey or red, never green).
        raw = (row[i_from].strip(), row[i_to].strip())
        start, end = _de_date(raw[0]), _de_date(raw[1])
        bad = sum(1 for text, date in zip(raw, (start, end), strict=True) if text and date is None)
        dated += sum(1 for text in raw if text)
        unreadable += bad
        if bad:
            continue
        key = name_key(name)
        names.setdefault(key, name)
        auflagen = row[i_auflagen] if 0 <= i_auflagen < len(row) else ""
        found.setdefault(key, []).append(Entry(title, start, end, _SPACES.sub(" ", auflagen).strip()))
    if unreadable and unreadable * 2 >= dated:  # mostly unreadable: feueron changed the format
        raise ValueError("unexpected date format")
    return {k: tuple(v) for k, v in found.items()}, names


def person_from_json(item: object) -> Person | None:
    if not isinstance(item, dict):
        return None
    pid = str(item.get("id", "")).strip()
    vorname = item.get("vorname") if isinstance(item.get("vorname"), str) else ""
    nachname = item.get("nachname") if isinstance(item.get("nachname"), str) else ""
    if not pid.isdigit() or len(pid) > 12 or not (vorname or nachname):
        return None
    name = _SPACES.sub(" ", f"{vorname} {nachname}").strip()
    return Person(pid, name, name_key(f"{nachname}, {vorname}"))


def persons_from_json(lists: list[object]) -> tuple[Person, ...]:
    seen: dict[str, Person] = {}
    for items in lists:
        for item in items if isinstance(items, list) else []:
            p = person_from_json(item)
            if p and p.id not in seen:
                seen[p.id] = p
    return tuple(sorted(seen.values(), key=lambda p: (p.key, p.id)))


def _state(until: dt.date | None, today: dt.date) -> str:
    if until is None:
        return "ok"
    if until < today:
        return "expired"
    return "soon" if (until - today).days <= SOON_DAYS else "ok"


def status_of(part: Part, entries: tuple[Entry, ...], today: dt.date) -> Status:
    if part.parts:
        subs = tuple((p, status_of(p, entries, today)) for p in part.parts)
        order = ("unknown", "none", "expired", "soon", "ok")
        worst = min((s.state for _, s in subs), key=order.index)
        ends = [s.until for _, s in subs if s.state != "none" and s.until is not None]
        return Status(worst, min(ends) if ends and worst != "none" else None, subs)
    found = [e for e in entries
             if e.title in part.names and not (e.start and e.start > today)  # not valid yet
             and (not part.auflagen or name_key(e.auflagen) == part.auflagen)]
    if part.default_years:  # without "Bis" counted from "Von": never valid without either
        found = [e for e in found if e.end or e.start]
    if not found:
        return Status("none")
    if part.never_expires:
        shown = tuple(sorted(found, key=lambda e: e.start or dt.date.min, reverse=True))
        return Status("ok", entries=shown if part.details else ())
    if part.latest:
        found = [max(found, key=lambda e: (e.start or dt.date.min, e.end or dt.date.max))]
    untils = [_until(e, part.default_years) for e in found]
    dated = [end for end in untils if end is not None]
    if len(dated) < len(untils):  # one without an end: unbefristet
        return Status("ok")
    best = max(dated)
    return Status(_state(best, today), best)


def add_years(d: dt.date, years: int) -> dt.date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def _until(e: Entry, default_years: int) -> dt.date | None:
    """Until when an entry counts: its "Bis"; without one, `default_years` after "Von"."""
    if e.end or not default_years or e.start is None:
        return e.end
    return add_years(e.start, default_years)


def _unknown(part: Part) -> Status:
    return Status("unknown", parts=tuple((p, _unknown(p)) for p in part.parts))


def rows_for(data: TauglichkeitenData, view: View, today: dt.date) -> tuple[Row, ...]:
    """One row per person of the list, then names only the report has (no link).

    A view with a Gruppe: only its members (nobody from the report alone, the report has no ids);
    where feueron has no such Gruppe, only names with an entry of one of the view's kinds."""
    count: dict[str, int] = {}
    for p in data.persons:
        count[p.key] = count.get(p.key, 0) + 1
    members = data.gruppen.get(view.gruppe) if view.gruppe else None
    kinds = {n for part in view.parts for sub in (part, *part.parts) for n in sub.names}

    def wanted(key: str, person_id: str | None) -> bool:
        if not view.gruppe:
            return True
        if members is not None:
            return person_id is not None and person_id in members
        return any(e.title in kinds for e in data.entries.get(key, ()))

    rows: list[tuple[str, Row]] = []
    for p in data.persons:
        if not wanted(p.key, p.id):
            continue
        if count[p.key] > 1:  # the report can't tell them apart
            rows.append((p.key, Row(p.name, p.id, tuple(_unknown(part) for part in view.parts))))
        else:
            entries = data.entries.get(p.key, ())
            rows.append((p.key, Row(p.name, p.id,
                                    tuple(status_of(part, entries, today) for part in view.parts))))
    for key, entries in data.entries.items():
        if key not in count and wanted(key, None):
            rows.append((key, Row(display_name(data.names.get(key, key)), None,
                                  tuple(status_of(part, entries, today) for part in view.parts))))
    return tuple(row for _, row in sorted(rows, key=lambda r: r[0]))


def ambiguous_count(rows: tuple[Row, ...]) -> int:
    """Rows that can't be filled in: their name is shared by another person."""
    return sum(1 for r in rows if r.cells and r.cells[0].state == "unknown")


#: Sorting by name; any other sort key is the key of one of the view's parts.
SORT_NAME = "name"

#: A part's states from the least to the most valid.
_VALIDITY = {"none": 0, "expired": 1, "soon": 2, "ok": 3}


def sort_rows(rows: tuple[Row, ...], view: View, key: str, descending: bool = False) -> tuple[Row, ...]:
    """The rows by name (as `rows_for` gives them), or by one part of the view.

    By a part, ascending: nothing first, then expired, about to expire and valid, each by its
    end date (unbefristet last). Rows that can't be filled in (shared name) stay at the bottom;
    rows with the same validity keep their name order. An unknown key sorts by name."""
    index = next((i for i, part in enumerate(view.parts) if part.key == key), None)
    if index is None:
        return tuple(reversed(rows)) if descending else rows

    def validity(row: Row) -> tuple[int, dt.date]:
        status = row.cells[index]
        return _VALIDITY[status.state], status.until or dt.date.max

    known = [r for r in rows if r.cells[index].state != "unknown"]
    unknown = [r for r in rows if r.cells[index].state == "unknown"]
    return (*sorted(known, key=validity, reverse=descending), *unknown)  # sorted() is stable
