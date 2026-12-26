"""Person data: search term handling and parsing of feueron's JSON.

Pure functions only (no I/O), so this is tested without a browser.

feueron's own search is a literal substring match: "Mueller" does not find
"Müller". We improve on it by sending a few spelling variants of the most
specific search word to feueron (or a part of it that is spelled the same
either way), then filtering the merged result locally so
*every* word the user typed must match first name, last name or personnel
number, in any order.
"""
from __future__ import annotations

import datetime as dt
import itertools
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .. import localtime
from .sections import Section, format_value

MAX_RESULTS = 50
#: A filter without a name lists everyone who matches (feueron sent 446 for a Samtgemeinde).
MAX_FILTER_RESULTS = 500
FILTER_VALUE_MAX = 100
MAX_VARIANTS = 4

_UMLAUT_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def fold(text: str) -> str:
    """Comparison form: lower case, umlauts spelled out, other accents removed."""
    text = unicodedata.normalize("NFC", text).casefold().translate(_UMLAUT_FOLD)
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


_DIGRAPHS = {"ae": "ä", "oe": "ö", "ue": "ü", "ss": "ß"}
_AMBIGUOUS = re.compile("|".join(_DIGRAPHS))
MIN_FRAGMENT = 3


def search_terms(query: str) -> list[str]:
    """Spelling variants of the longest word in ``query`` to send to feueron.

    Every combination of spelled-out and real umlauts when there are few
    (``Mueller-Loewe`` → also ``Müller-Loewe``); with more, the longest part of
    the word that is spelled the same either way (the local filter still checks
    the whole query)."""
    words = query.split()
    if not words:
        return []
    word = max(words, key=len).casefold()
    folded = fold(word)
    parts = _AMBIGUOUS.split(folded)
    digraphs = _AMBIGUOUS.findall(folded)
    if len(digraphs) and 2 ** len(digraphs) > MAX_VARIANTS:
        fragment = max(parts, key=len)
        if len(fragment) >= MIN_FRAGMENT:
            return [fragment]
    combos = []
    # never build more than needed: 2^n combinations for a long query would block everyone
    all_choices = itertools.product(*[(d, _DIGRAPHS[d]) for d in digraphs])
    for choice in itertools.islice(all_choices, MAX_VARIANTS):
        combos.append(parts[0] + "".join(c + p for c, p in zip(choice, parts[1:], strict=True)))
    return list(dict.fromkeys(c for c in [word, *combos] if len(c) >= 2))[:MAX_VARIANTS]


def _s(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _date(value: Any) -> dt.date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError:
        return None


@dataclass(frozen=True)
class PersonSummary:
    id: str
    name: str
    detail: str = ""  # second line in lists, e.g. the Ortsfeuerwehr
    sort_key: str = ""
    search_text: str = field(default="", repr=False)


def summary_from_json(item: dict) -> PersonSummary | None:
    pid = _s(str(item.get("id", "")))
    if not pid.isdigit():
        return None
    vorname, nachname = _s(item.get("vorname")), _s(item.get("nachname"))
    name = " ".join(p for p in (_s(item.get("titel")), vorname, nachname) if p)
    org = item.get("organisation") or {}
    return PersonSummary(
        id=pid,
        name=name or "(ohne Namen)",
        detail=_s(org.get("name")),
        sort_key=fold(f"{nachname} {vorname}"),
        search_text=fold(f"{vorname} {nachname} {_s(item.get('personalnummer'))}"),
    )


def merge_and_filter(query: str, result_lists: list[list[dict]],
                     limit: int = MAX_RESULTS) -> list[PersonSummary]:
    words = [fold(w) for w in query.split()]
    seen: dict[str, PersonSummary] = {}
    for results in result_lists:
        for item in results:
            if not isinstance(item, dict):
                continue
            person = summary_from_json(item)
            if person and person.id not in seen and all(w in person.search_text for w in words):
                seen[person.id] = person
    return sorted(seen.values(), key=lambda p: p.sort_key)[:limit]


# --- filters --------------------------------------------------------------------
# feueron's person list filters on the server (verified 2026-12-17, attended): /api/personen
# takes abteilung, dienststellung and gruppe as exact names (all must match), and
# organisationId for one Ortsfeuerwehr of the tree. Only values from feueron's own lists match
# ("Gruppenleiter 1. Gruppe" found nobody, "Gruppenleiter 1.Gruppe" one person).


@dataclass(frozen=True)
class PersonFilter:
    abteilung: str = ""
    feuerwehr: str = ""  # an organisation id from the tree; "" = the whole login organisation
    dienststellung: str = ""
    gruppe: str = ""

    def active(self) -> bool:
        return any((self.abteilung, self.feuerwehr, self.dienststellung, self.gruppe))

    def count(self) -> int:
        return sum(1 for v in (self.abteilung, self.feuerwehr, self.dienststellung, self.gruppe) if v)

    def api_params(self) -> dict[str, str]:
        """The name filters as feueron's query parameters (the organisation goes separately)."""
        params = {"abteilung": self.abteilung, "dienststellung": self.dienststellung,
                  "gruppe": self.gruppe}
        return {k: v for k, v in params.items() if v}


NO_FILTER = PersonFilter()


@dataclass(frozen=True)
class FilterOptions:
    abteilungen: tuple[str, ...] = ()
    feuerwehren: tuple[tuple[str, str], ...] = ()  # (organisation id, label), below the login's
    dienststellungen: tuple[str, ...] = ()
    gruppen: tuple[str, ...] = ()
    #: (organisation id, feueron's old unit code "fwk"), for the Feuerwehren that have one
    fwks: tuple[tuple[str, str], ...] = ()

    def fwk_of(self, feuerwehr: str) -> str:
        """The unit code of one of the Feuerwehren (the old pages search by it), or ""."""
        return next((code for oid, code in self.fwks if oid == feuerwehr), "")

    def validate(self, f: PersonFilter) -> PersonFilter:
        """Only values feueron offers: anything else is dropped (it would only find nobody)."""
        return PersonFilter(
            abteilung=f.abteilung if f.abteilung in self.abteilungen else "",
            feuerwehr=f.feuerwehr if any(f.feuerwehr == i for i, _ in self.feuerwehren) else "",
            dienststellung=f.dienststellung if f.dienststellung in self.dienststellungen else "",
            gruppe=f.gruppe if f.gruppe in self.gruppen else "",
        )


def _names(items: Any, key: str | None = None) -> tuple[str, ...]:
    """A value list: unique, non-empty, sorted like a person would look for them."""
    out: dict[str, None] = {}
    for item in items if isinstance(items, list) else []:
        if key:
            value = _s(item.get(key)) if isinstance(item, dict) else ""
        else:
            value = _s(item)
        if value and len(value) <= FILTER_VALUE_MAX:
            out[value] = None
    return tuple(sorted(out, key=fold))


_FWK = re.compile(r"^[A-Za-z0-9]{1,30}$")


def _fwks(tree: Any) -> tuple[tuple[str, str], ...]:
    """(organisation id, legacyFwk) of every organisation of the tree that has a plain code."""
    out: list[tuple[str, str]] = []

    def walk(node: dict) -> None:
        for child in node.get("children") or []:
            if not isinstance(child, dict):
                continue
            oid, code = _s(str(child.get("organisationId", ""))), _s(child.get("legacyFwk"))
            if oid.isdigit() and len(oid) <= 12 and _FWK.match(code):
                out.append((oid, code))
            walk(child)

    if isinstance(tree, dict):
        walk(tree)
    return tuple(out)


def _feuerwehren(tree: Any, root_id: str) -> tuple[tuple[str, str], ...]:
    """The selectable organisations below the login's, in feueron's order; deeper ones indented."""
    out: list[tuple[str, str]] = []

    def walk(node: dict, depth: int) -> None:
        for child in node.get("children") or []:
            if not isinstance(child, dict):
                continue
            oid, label = _s(str(child.get("organisationId", ""))), _s(child.get("bezeichnung"))
            if oid == root_id:  # the login's own organisation is "Alle", not an option
                walk(child, depth)
                continue
            if oid.isdigit() and len(oid) <= 12 and label and child.get("selectable", True):
                out.append((oid, "– " * depth + label))
            walk(child, depth + 1)

    if isinstance(tree, dict):
        walk(tree, 0)
    return tuple(out)


def filter_options_from_json(abteilungen: Any, dienststellungen: Any, gruppen: Any,
                             tree: Any, root_id: str) -> FilterOptions:
    return FilterOptions(
        abteilungen=_names(abteilungen, "name"),
        feuerwehren=_feuerwehren(tree, root_id),
        dienststellungen=_names(dienststellungen),
        gruppen=_names(gruppen),
        fwks=_fwks(tree),
    )


# --- detail -------------------------------------------------------------------

_CONTACTS = [  # (json key, label, kind)
    ("mobilPrivat", "Mobil privat", "tel"),
    ("mobilDienstlich", "Mobil dienstlich", "tel"),
    ("telefonPrivat", "Telefon privat", "tel"),
    ("telefonDienstlich", "Telefon dienstlich", "tel"),
    ("emailPrivat", "E-Mail privat", "mail"),
    ("emailDienstlich", "E-Mail dienstlich", "mail"),
]

_EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")


@dataclass(frozen=True)
class Contact:
    label: str
    kind: str  # "tel" | "mail"
    value: str
    href: str


@dataclass(frozen=True)
class Department:
    name: str
    since: dt.date | None


@dataclass(frozen=True)
class PersonSections:
    """A person's list sections (qualifications, courses, ...): loaded after the master data."""
    #: all list sections with at least one entry, in page order
    sections: tuple[Section, ...] = ()
    #: titles of sections that could not be loaded (feueron error)
    failed: tuple[str, ...] = ()
    #: still in training (ausbildung.in_training): the page offers the Ausbildungsfortschritt
    in_training: bool = False
    #: anchor of the section the Ausbildungsfortschritt follows ("": before all sections)
    progress_after: str = ""


@dataclass(frozen=True)
class PersonDetail:
    id: str
    name: str
    personalnummer: str = ""
    organisation: str = ""
    dienstgrad: str = ""
    dienststellung: str = ""
    einsatzfahrer: str = ""
    departments: list[Department] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)
    address_lines: list[str] = field(default_factory=list)
    geburtsdatum: dt.date | None = None
    eintritt: dt.date | None = None
    ausgetreten: dt.date | None = None
    #: further personal master data as (label, value), only non-empty ones
    personal_facts: tuple[tuple[str, str], ...] = ()
    #: "24.11.2026 von <editor>" if feueron reports it
    last_changed: str = ""

    def age(self, today: dt.date | None = None) -> int | None:
        if not self.geburtsdatum:
            return None
        today = today or localtime.today()
        b = self.geburtsdatum
        return today.year - b.year - ((today.month, today.day) < (b.month, b.day))


def _contact(label: str, kind: str, value: str) -> Contact | None:
    if kind == "tel":
        digits = re.sub(r"[^\d+]", "", value)
        if len(re.sub(r"\D", "", digits)) < 3:
            return None
        digits = digits[0] + digits[1:].replace("+", "")  # "+" only at the start
        return Contact(label, kind, value, f"tel:{digits}")
    if _EMAIL_RE.match(value):
        return Contact(label, kind, value, f"mailto:{value}")
    return None


def einsatzfahrer_label(code: str) -> str:
    """UP_TO_3_5_TONS -> 'bis 3,5 t'; unknown codes are made readable."""
    if not code:
        return ""
    m = re.fullmatch(r"UP_TO_(\d+)(?:_(\d+))?_TONS", code)
    if m:
        return f"bis {m.group(1)}{',' + m.group(2) if m.group(2) else ''} t"
    m = re.fullmatch(r"(?:OVER|MORE_THAN|ABOVE)_(\d+)(?:_(\d+))?_TONS", code)
    if m:
        return f"über {m.group(1)}{',' + m.group(2) if m.group(2) else ''} t"
    if code in {"NONE", "NO", "NEIN"}:
        return "nein"
    return code.replace("_", " ").capitalize()


_GENDER = {"MALE": "männlich", "FEMALE": "weiblich", "DIVERSE": "divers"}

#: (json key, label) of further master data shown under "Persönliches"
_PERSONAL = [
    ("geburtsname", "Geburtsname"), ("geburtsort", "Geburtsort"), ("geschlecht", "Geschlecht"),
    ("staatsangehoerigkeit", "Staatsangehörigkeit"), ("familienstand", "Familienstand"),
    ("anzahlKinder", "Kinder"), ("blutgruppe", "Blutgruppe"), ("spindNr", "Spind-Nr."),
    ("anrede", "Anrede"), ("brieftitel", "Brieftitel"), ("austrittsgrund", "Austrittsgrund"),
]


def _personal_facts(data: dict) -> tuple[tuple[str, str], ...]:
    facts = []
    for key, label in _PERSONAL:
        raw = data.get(key)
        text = _GENDER.get(str(raw), "") if key == "geschlecht" else format_value(raw)
        if text:
            facts.append((label, text))
    reach = data.get("erreichbarkeiten") or {}
    for key, label in (("telefaxPrivat", "Fax privat"), ("telefaxDienstlich", "Fax dienstlich")):
        if _s(reach.get(key)):
            facts.append((label, _s(reach.get(key))))
    return tuple(facts)


def _last_changed(data: dict) -> str:
    info = data.get("lastChanged") or {}
    when = _date(info.get("date"))
    if not when:
        return ""
    who = _s(info.get("editorFullName"))
    return when.strftime("%d.%m.%Y") + (f" von {who}" if who else "")


def detail_from_json(data: dict) -> PersonDetail:
    pid = _s(str(data.get("id", "")))
    name = " ".join(p for p in (_s(data.get("titel")), _s(data.get("vorname")),
                                _s(data.get("nachname"))) if p)
    fw = data.get("feuerwehr") or {}
    org = data.get("organisation") or {}
    reach = data.get("erreichbarkeiten") or {}
    contacts = [c for key, label, kind in _CONTACTS
                if (v := _s(reach.get(key))) and (c := _contact(label, kind, v))]
    adr = data.get("adresse") or {}
    street = " ".join(p for p in (_s(adr.get("strasse")), _s(adr.get("hausnummer"))) if p)
    town = " ".join(p for p in (_s(adr.get("plz")), _s(adr.get("ort"))) if p)
    if _s(adr.get("ortsteil")):
        town = f"{town} ({_s(adr.get('ortsteil'))})" if town else _s(adr.get("ortsteil"))
    departments = [Department(_s(a.get("name")), _date(a.get("mitgliedSeit")))
                   for a in org.get("abteilungen") or [] if isinstance(a, dict) and _s(a.get("name"))]
    return PersonDetail(
        id=pid,
        name=name or "(ohne Namen)",
        personalnummer=_s(data.get("personalnummer")),
        organisation=_s(org.get("name")),
        dienstgrad=_s(fw.get("dienstgrad")),
        dienststellung=_s(fw.get("dienststellung")),
        einsatzfahrer=einsatzfahrer_label(_s(fw.get("einsatzfahrer"))),
        departments=departments,
        contacts=contacts,
        address_lines=[line for line in (street, town) if line],
        geburtsdatum=_date(data.get("geburtsdatum")),
        eintritt=_date(data.get("einstellungsDatum")),
        ausgetreten=_date(data.get("ausgetretenAm")),
        personal_facts=_personal_facts(data),
        last_changed=_last_changed(data),
    )
