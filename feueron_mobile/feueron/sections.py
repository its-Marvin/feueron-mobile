"""Person sections ("tabs" in feueron) rendered generically.

Every person tab in feueron is backed by ``GET /api/personen/{id}/{endpoint}``
returning a JSON list of entries. Instead of a hand-written template per tab,
each entry is turned into a small card: a title, a date line and the remaining
non-empty fields. ``SectionDef.labels`` only improves wording/order; unknown
fields are still shown with a readable label, so new feueron fields appear
automatically.
"""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from .. import localtime
from ..localtime import de_date

# What the person page and the Tauglichkeiten page both count by a rule of their own (owner):
#: feueron's name of a Führungszeugnis: without "Bis" valid some years after "Von"
FUEHRUNGSZEUGNIS = "Führungszeugnis"
#: Erste Hilfe under any of feueron's four names: the latest entry counts (2026-12-23)
ERSTE_HILFE = "Erste Hilfe"
ERSTE_HILFE_NAMES = ("Ausbildung in Erster Hilfe", "Erste Hilfe", "Erstausbildung Erste Hilfe",
                     "Fortbildung Erste Hilfe")
#: an Einweisungsfahrt never expires
EINWEISUNGSFAHRT = "Einweisungsfahrt"

# --- configuration --------------------------------------------------------------


@dataclass(frozen=True)
class SectionDef:
    endpoint: str  # path segment after /api/personen/{id}/
    title: str
    group: str
    #: preferred labels, in display order (json key or dotted path -> label)
    labels: dict[str, str] = field(default_factory=dict)
    #: query parameters for the endpoint
    params: dict[str, str] = field(default_factory=dict)
    #: where von/bis live, e.g. "lehrgang." for Ausbildungen
    date_prefix: str = ""
    #: values that carry no information and are not shown, e.g. {"voraussetzungenStatus": "ERFUELLT"}
    hide_values: dict[str, str] = field(default_factory=dict)
    #: show a "current status" list: latest validity per title (Tauglichkeiten)
    summarize: bool = False
    #: in that list, kinds counted per value of one of their facts: title -> the fact's label
    #: (an Einweisungsfahrt per vehicle, which stands in "Auflagen")
    summary_by: dict[str, str] = field(default_factory=dict)
    #: in that list, kinds that without "Bis" are valid this many years after "Von": title -> years
    summary_default_years: dict[str, int] = field(default_factory=dict)
    #: in that list, names shown as one kind of which the latest entry counts: kind -> the names
    summary_latest: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: in that list, kinds that never expire, whatever their "Bis"
    summary_never_expires: tuple[str, ...] = ()
    #: the key that says whether an entry's requirements are met; an entry with another value
    #: than the one in `hide_values` never counts as valid
    status_key: str = ""

    @property
    def anchor(self) -> str:
        return re.sub(r"[^a-z0-9]+", "-", self.endpoint.lower())


G_FW, G_ED, G_OTHER = "Feuerwehr", "Einsatzdienst", "Sonstiges"

#: Verified endpoints (discovery 2026-12-13, two accounts with different
#: permissions). Tabs a user may not see answer 403 and are skipped. Not yet
#: captured: Fahrerlaubnisse, Dokumente. Order = page order.
SECTIONS: tuple[SectionDef, ...] = (
    SectionDef("abteilungen", "Arten / Abteilungen", G_FW,
               {"abteilung": "Abteilung", "organisation.name": "Organisation",
                "austrittsgrund": "Austrittsgrund"}),
    SectionDef("dienstgrade", "Dienstgrade", G_FW,
               {"bezeichnung": "Dienstgrad", "bezeichnungKurz": "Abkürzung", "ort": "Ort",
                "befoerderungsgrund1": "Beförderungsgrund", "befoerderungsgrund2": "Beförderungsgrund 2"}),
    SectionDef("dienststellungen", "Dienststellungen", G_ED,
               {"bezeichnung": "Dienststellung", "endeDerWahlperiode": "Ende der Wahlperiode",
                "ort": "Ort", "funktion1": "Funktion", "funktion2": "Funktion 2"}),
    SectionDef("ausbildungen", "Ausbildungen", G_FW,
               {"lehrgang.bezeichnung": "Lehrgang", "lehrgang.bezeichnungKurz": "Abkürzung",
                "status": "Status", "statusAusLehrgang": "Ergebnis", "lehrgang.lehrgangsort": "Ort",
                "lehrgang.veranstalter": "Veranstalter", "lehrgang.dauerInMinuten": "Dauer",
                "anmeldedatum": "Angemeldet am", "anmerkungen": "Anmerkungen",
                "begruendungStatus": "Begründung", "begruendungRueckstellung": "Grund der Rückstellung",
                "anzahlRueckstellungen": "Rückstellungen"},
               params={"hideUnfinished": "true"}, date_prefix="lehrgang."),
    SectionDef("abzeichen", "Abzeichen / Nachweise", G_FW,
               {"bezeichnung": "Abzeichen", "vergebenAm": "Vergeben am", "ort": "Ort",
                "inhalt1": "Inhalt", "inhalt2": "Inhalt 2"}),
    SectionDef("ehrungen", "Ehrungen", G_FW,
               {"bezeichnung": "Ehrung", "verliehenAm": "Verliehen am", "beantragtAm": "Beantragt am",
                "status": "Status", "ort": "Ort", "verleiherGrund1": "Grund",
                "verleiherGrund2": "Grund 2"}),
    SectionDef("ausweise", "Ausweise", G_FW),
    SectionDef("gruppen", "Züge / Gruppen", G_ED,
               {"bezeichnung": "Zug / Gruppe", "ort": "Ort", "funktion1": "Funktion",
                "funktion2": "Funktion 2"}),
    SectionDef("tauglichkeiten", "Tauglichkeiten", G_ED,
               {"bezeichnung": "Tauglichkeit", "taetigkeit": "Tätigkeit", "dauerInMinuten": "Dauer",
                "ort": "Ort", "einsatzNr": "Einsatz-Nr.", "auflagen": "Auflagen", "info1": "Info",
                "info2": "Info 2", "infoAtemschutz": "Info Atemschutz",
                "extendedOrganisationName": "Organisation", "voraussetzungenStatus": "Voraussetzungen"},
               hide_values={"voraussetzungenStatus": "ERFUELLT"}, summarize=True,
               # as on the Tauglichkeiten page (owner, 2026-12-23 and 2026-12-25)
               summary_by={EINWEISUNGSFAHRT: "Auflagen"}, summary_never_expires=(EINWEISUNGSFAHRT,),
               summary_latest={ERSTE_HILFE: ERSTE_HILFE_NAMES}, status_key="voraussetzungenStatus",
               summary_default_years={FUEHRUNGSZEUGNIS: 3}),  # see `with_fuehrungszeugnis_years`
    SectionDef("fahrerlaubnisse", "Fahrerlaubnisse", G_ED,
               {"bezeichnung": "Klasse", "ausstellungsbehoerde": "Ausstellungsbehörde",
                "fuehrerscheinnummer": "Führerscheinnummer", "info1": "Info", "info2": "Info 2"},
               params={"hideOutdated": "true"}),
    SectionDef("persoenliche-ausruestung", "Persönliche Ausrüstung", G_ED,
               {"art": "Art", "typ": "Typ", "identifikation": "Identifikation",
                "inventarnummer": "Inventarnummer", "ausgabedatum": "Ausgegeben am"}),
    SectionDef("kleiderkammer", "Kleiderkammer", G_ED),
)

#: Keys that are never shown (technical or redundant).
_HIDDEN = {
    "id", "readable", "zweitOrganisation", "personDokumente", "organisationAusserhalbVonLand",
    "nichtInStatistikAuswerten", "showErreichbarkeitenInReports", "instanzfremdeOrganisationName",
    "bundesland", "naehereInformationen1", "naehereInformationen2",
}
_TITLE_KEYS = ("bezeichnung", "abteilung", "art", "name", "typ", "titel")
_FROM_KEYS, _TO_KEYS = ("von", "gueltigVon", "beginn"), ("bis", "gueltigBis", "ende")
_DATE_KEYS = ("vergebenAm", "verliehenAm", "ausgabedatum", "datum", "erworbenAm",
              "bestandenAm", "ausgestelltAm")

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(T[\d:.]+Z?)?$")


# --- formatting helpers -----------------------------------------------------------

def _get(item: dict, path: str) -> Any:
    cur: Any = item
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def parse_date(value: Any) -> dt.date | None:
    if isinstance(value, str) and _ISO_DATE.match(value):
        try:
            return dt.date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def format_minutes(value: Any) -> str:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        return ""
    h, m = divmod(value, 60)
    return " ".join(p for p in (f"{h} h" if h else "", f"{m} min" if m else "") if p)


def humanize_key(key: str) -> str:
    """'verleiherGrund1' -> 'Verleiher grund 1', 'organisation.name' -> 'Organisation'."""
    if key.endswith(".name"):
        key = key[: -len(".name")]
    words = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", key.split(".")[-1]).lower()
    return words[:1].upper() + words[1:]


def format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Ja" if value else ""
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        return format_value(value.get("name") or value.get("bezeichnung"))
    if isinstance(value, list):
        parts = [format_value(v) for v in value]
        return ", ".join(p for p in parts if p)
    text = str(value).strip()
    d = parse_date(text)
    if d:
        return de_date(d)
    # enum constants (UP_TO_X, VERLIEHEN); short ones are abbreviations (THW, ABC),
    # letters mixed with digits and no underscore are identifiers (licence numbers)
    if re.fullmatch(r"[A-Z][A-Z0-9_]+", text) and ("_" in text or (len(text) >= 6 and text.isalpha())):
        return text.replace("_", " ").capitalize()
    return text


# --- model --------------------------------------------------------------------------

@dataclass(frozen=True)
class Entry:
    title: str
    when: str = ""  # "seit 01.01.2020" / "01.01.2020 – 07.02.2025" / "12.03.2021"
    facts: tuple[tuple[str, str], ...] = ()
    active: bool = True
    sort_date: dt.date = dt.date.min
    start: dt.date | None = None
    end: dt.date | None = None
    upcoming: bool = False  # starts after today
    unreadable: bool = False  # a "Von" or "Bis" is set but can't be read: never counts as valid
    unmet: bool = False  # "Voraussetzungen nicht erfüllt": never counts as valid


SOON_DAYS = 90
EXPIRED_VISIBLE_YEARS = 2  # expired validities stay in the summary this long, then only in the history


@dataclass(frozen=True)
class Validity:
    title: str
    until: dt.date | None  # None: no end date (unbefristet)
    state: str  # "ok" | "soon" | "expired" | "unmet" (requirements not met)


@dataclass(frozen=True)
class Section:
    defn: SectionDef
    entries: tuple[Entry, ...] = ()
    summary: tuple[Validity, ...] = ()

    @property
    def current(self) -> tuple[Entry, ...]:
        return tuple(e for e in self.entries if e.active)

    @property
    def past(self) -> tuple[Entry, ...]:
        return tuple(e for e in self.entries if not e.active and not e.upcoming)

    @property
    def upcoming(self) -> tuple[Entry, ...]:
        return tuple(e for e in self.entries if e.upcoming)

    @property
    def title(self) -> str:
        return self.defn.title

    @property
    def anchor(self) -> str:
        return self.defn.anchor


def entry_from_json(item: dict, defn: SectionDef, today: dt.date) -> Entry | None:
    if not isinstance(item, dict):
        return None
    used: set[str] = set()

    title_key = next((k for k in [*defn.labels.keys(), *_TITLE_KEYS]
                      if format_value(_get(item, k))), None)
    title = format_value(_get(item, title_key)) if title_key else ""
    if title_key:
        used.add(title_key)

    pre = defn.date_prefix
    start = next((d for k in _FROM_KEYS if (d := parse_date(_get(item, pre + k)))), None)
    end = next((d for k in _TO_KEYS if (d := parse_date(_get(item, pre + k)))), None)
    used.update(pre + k for k in _FROM_KEYS + _TO_KEYS)
    # Only an empty "Bis" is unbefristet. A date that can't be read is shown as feueron sent it.
    unread = [(label, str(raw)) for label, keys in (("Von", _FROM_KEYS), ("Bis", _TO_KEYS)) for k in keys
              if (raw := _get(item, pre + k)) not in (None, "") and parse_date(raw) is None]
    status = _get(item, defn.status_key) if defn.status_key else None
    unmet = status not in (None, "") and status != defn.hide_values.get(defn.status_key)
    single = None
    if not start and not end:
        single_key = next((k for k in [*defn.labels.keys(), *_DATE_KEYS]
                           if parse_date(_get(item, k))), None)
        if single_key:
            single = parse_date(_get(item, single_key))
            used.add(single_key)

    if start and end:
        when = f"{de_date(start)} – {de_date(end)}"
    elif start:
        when = f"seit {de_date(start)}"
    elif end:
        when = f"bis {de_date(end)}"
    else:
        when = de_date(single) if single else ""
    upcoming = start is not None and start > today
    active = not upcoming and (end is None or end >= today)
    if defn.summarize and (unread or unmet):
        active = False

    # nested objects whose fields are configured individually are not shown as a whole
    parents = {k.split(".")[0] for k in [*defn.labels, pre.rstrip(".")] if "." in k or k == pre.rstrip(".")}
    facts: list[tuple[str, str]] = [(f"{label} (nicht lesbar)", text[:100]) for label, text in unread]
    keys = [*defn.labels.keys(), *[k for k in item if k not in defn.labels and k not in parents]]
    for key in keys:
        if key in used or key.split(".")[0] in _HIDDEN:
            continue
        used.add(key)
        raw = _get(item, key)
        if key in defn.hide_values and raw == defn.hide_values[key]:
            continue
        text = format_minutes(raw) if key.endswith("InMinuten") else format_value(raw)
        if text and len(text) <= 500 and text != title:
            facts.append((defn.labels.get(key) or humanize_key(key), text))

    if not title:
        if not facts:
            return None
        title = facts.pop(0)[1]
    return Entry(title=title, when=when, facts=tuple(facts), active=active,
                 sort_date=start or single or end or dt.date.min, start=start, end=end,
                 upcoming=upcoming, unreadable=bool(unread), unmet=unmet)


def years_before(d: dt.date, years: int) -> dt.date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # 29 February
        return d.replace(year=d.year - years, day=28)


def years_after(d: dt.date, years: int) -> dt.date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def valid_until(dates: Iterable[tuple[dt.date | None, dt.date | None]], today: dt.date, *,
                latest: bool = False, never_expires: bool = False, default_years: int = 0) -> dt.date | None:
    """Until when a kind of Tauglichkeit is valid, from its entries' "Von" and "Bis". The one rule
    of the person page and the Tauglichkeiten page. dt.date.max: unbefristet; None: no entry counts.

    The entry valid longest counts, or with `latest` the one with the latest "Von". One that starts
    after today doesn't count yet. `never_expires`: valid once there is an entry. `default_years`:
    without "Bis" valid that long after "Von", and never without either."""
    found = [(start, end) for start, end in dates
             if not (start and start > today) and (start or end or not default_years)]
    if not found:
        return None
    if never_expires:
        return dt.date.max
    if latest:
        found = [max(found, key=lambda d: (d[0] or dt.date.min, d[1] or dt.date.max))]
    return max(end or (years_after(start, default_years) if default_years and start else dt.date.max)
               for start, end in found)


def validity_state(until: dt.date, today: dt.date) -> str:
    if until < today:
        return "expired"
    return "soon" if until != dt.date.max and (until - today).days <= SOON_DAYS else "ok"


def summarize(entries: list[Entry], today: dt.date, defn: SectionDef) -> tuple[Validity, ...]:
    """What is valid per kind, by the rules of `defn` (see SectionDef.summary_*); expired and
    soon-expiring first.

    Kinds that expired more than EXPIRED_VISIBLE_YEARS ago are left out (still in the history).
    An entry with an unreadable date never counts. One whose requirements are not met doesn't
    either, and shows as such until a later entry counts."""
    kind_of = {name: kind for kind, names in defn.summary_latest.items() for name in names}
    kinds: dict[tuple[str, str], list[Entry]] = {}  # (kind, detail) -> its entries
    for e in entries:
        kind = kind_of.get(e.title, e.title)
        by = defn.summary_by.get(kind, "")
        detail = next((v for label, v in e.facts if by and label == by), "")
        kinds.setdefault((kind, detail), []).append(e)
    cutoff = years_before(today, EXPIRED_VISIBLE_YEARS)
    out = []
    for (kind, detail), found in kinds.items():
        title = f"{kind} – {detail}" if detail else kind
        counting = [e for e in found if not e.unreadable and not e.unmet]
        until = valid_until(((e.start, e.end) for e in counting), today, latest=kind in defn.summary_latest,
                            never_expires=kind in defn.summary_never_expires,
                            default_years=defn.summary_default_years.get(kind, 0))
        if until is not None and until >= cutoff:
            out.append(Validity(title, None if until == dt.date.max else until, validity_state(until, today)))
        newest = max((e.start or dt.date.min for e in counting if not e.upcoming), default=dt.date.min)
        if any(e.unmet and not e.upcoming and (e.start or dt.date.max) >= newest
               and (e.end is None or e.end >= cutoff) for e in found):
            out.append(Validity(title, None, "unmet"))
    order = {"unmet": 0, "expired": 1, "soon": 2, "ok": 3}
    return tuple(sorted(out, key=lambda v: (order[v.state], v.until or dt.date.max, v.title)))


def with_fuehrungszeugnis_years(defn: SectionDef, years: int) -> SectionDef:
    """The section with the configured length of a Führungszeugnis without "Bis"
    (FM_FUEHRUNGSZEUGNIS_JAHRE)."""
    if FUEHRUNGSZEUGNIS not in defn.summary_default_years:
        return defn
    return replace(defn, summary_default_years={**defn.summary_default_years, FUEHRUNGSZEUGNIS: years})


def section_from_json(defn: SectionDef, data: Any, today: dt.date | None = None) -> Section:
    today = today or localtime.today()
    items = data if isinstance(data, list) else []
    entries = [e for e in (entry_from_json(i, defn, today) for i in items) if e]
    entries.sort(key=lambda e: (not e.active, -e.sort_date.toordinal()))  # current first
    summary = summarize(entries, today, defn) if defn.summarize else ()
    return Section(defn, tuple(entries), summary)
