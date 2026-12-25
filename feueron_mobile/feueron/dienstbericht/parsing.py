"""Dienstbericht: reading feueron's pages, pickers and grids (pure functions, no I/O)."""
from __future__ import annotations

import datetime as dt
import html
import re
from collections import Counter
from collections.abc import Iterable
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote

from ...localtime import de_date, de_time
from ..selectors import DBU_NR_TEXT
from .models import (
    DEFAULT_LERNEINHEITEN,
    GRID_FUNKTION,
    AsEntry,
    Choice,
    Member,
    ModuleSlot,
    ReportDraft,
    ReportEntry,
    ReportOptions,
    Topic,
)


class _FormParser(HTMLParser):
    """Collects <select> options and <input> values of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.selects: dict[str, list[tuple[str, str, bool]]] = {}
        self.inputs_by_name: dict[str, str] = {}
        self.inputs_by_id: dict[str, str] = {}
        self._select: str | None = None
        self._option: list | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "select" and a.get("name"):
            self._select = a["name"]
            self.selects.setdefault(self._select, [])
        elif tag == "option" and self._select is not None:
            self._close_option()
            self._option = [a.get("value"), [], "selected" in a]
        elif tag == "input":
            if a.get("name"):
                self.inputs_by_name.setdefault(a["name"], a.get("value", ""))
            if a.get("id"):
                self.inputs_by_id.setdefault(a["id"], a.get("value", ""))

    def handle_data(self, data: str) -> None:
        if self._option is not None:
            self._option[1].append(data)

    def _close_option(self) -> None:
        if self._option is not None and self._select is not None:
            value, text, selected = self._option
            label = " ".join("".join(text).split())
            self.selects[self._select].append((label if value is None else value, label, selected))
        self._option = None

    def handle_endtag(self, tag: str) -> None:
        if tag == "option":
            self._close_option()
        elif tag == "select":
            self._close_option()
            self._select = None


def parse_form(page_html: str) -> _FormParser:
    parser = _FormParser()
    parser.feed(page_html)
    parser.close()
    return parser


def _choices(form: _FormParser, name: str, keep_empty: bool = False) -> tuple[Choice, ...]:
    return tuple(Choice(v, label) for v, label, _ in form.selects.get(name, [])
                 if keep_empty or v.strip())


def _selected(form: _FormParser, name: str) -> str:
    options = form.selects.get(name, [])
    for value, _, selected in options:
        if selected:
            return value
    return options[0][0] if options else ""


def options_from_new_form(page_html: str) -> ReportOptions | None:
    """Read the choices from feueron's "new report" page; None if it is not that page."""
    form = parse_form(page_html)
    if "dbuAbteilung" not in form.selects or "fwk" not in form.inputs_by_name:
        return None
    lerneinheiten = _choices(form, "selectedLerneinheitArt") or tuple(
        Choice(v, label) for v, label in DEFAULT_LERNEINHEITEN)
    return ReportOptions(
        fwk=form.inputs_by_name["fwk"],
        organisation=form.inputs_by_id.get("fwkName", ""),
        abteilungen=_choices(form, "dbuAbteilung"),
        abteilung=_selected(form, "dbuAbteilung"),
        arten=_choices(form, "dbuArt"),
        module=_choices(form, "selectedAusbildungsmodulId"),
        lerneinheiten=lerneinheiten,
    )


_TOPIC_ROW = re.compile(r"""select\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*\)""")


def _js_uri_decode(text: str) -> str:
    """Like JavaScript's decodeURIComponent (no "+" to space)."""
    return unquote(text.replace("\\'", "'"))


def topics_from_menu(page_html: str) -> tuple[Topic, ...]:
    """Dienstart/Thema pairs of feueron's kombimenu popup, in feueron's order."""
    seen: dict[str, Topic] = {}
    for m in _TOPIC_ROW.finditer(html.unescape(page_html)):
        dienstart = _js_uri_decode(m.group(1)).strip()
        thema = _js_uri_decode(m.group(2)).strip()
        if dienstart and thema:
            t = Topic(dienstart, thema)
            seen.setdefault(t.key, t)
    return tuple(seen.values())


def _rows(data: Any) -> list[dict]:
    rows = data.get("rows") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _id(row: dict) -> str:
    value = str(row.get("id", "")).strip()
    return value if value.isdigit() and len(value) <= 12 else ""


def _text(value: Any) -> str:
    return " ".join(str(value).split()) if value not in (None, "") else ""


def members_from_json(data: Any) -> tuple[Member, ...]:
    """Rows of the person picker: {nachname, vorname, geburt, id}, sorted by name."""
    out = []
    for r in _rows(data):
        if not _id(r):
            continue
        born = None
        raw = _text(r.get("geburt"))[:10]
        if raw:
            try:
                born = dt.date.fromisoformat(raw)
            except ValueError:
                born = None
        out.append(Member(_id(r), _text(r.get("vorname")), _text(r.get("nachname")), born))
    return tuple(sorted(out, key=lambda m: (m.nachname.casefold(), m.vorname.casefold(), m.id)))


def vehicles_from_json(data: Any) -> tuple[Choice, ...]:
    """Rows of the vehicle picker: {listCaption, typBezeichnung, id}."""
    out = [Choice(_id(r), _text(r.get("listCaption")) or _text(r.get("typBezeichnung")))
           for r in _rows(data) if _id(r)]
    return tuple(sorted(out, key=lambda c: c.label.casefold()))


def feuerwehren_from_tree(data: Any) -> tuple[Choice, ...]:
    """The Feuerwehren of the pickers' chooser tree: every node with a search value of its own
    (a fwk without "*", which stands for all below it), level by level in feueron's order, so the
    Ortsfeuerwehren come before groups such as "Übergeordnete Einheiten". Unreadable: none."""
    out: dict[str, Choice] = {}
    level = data if isinstance(data, list) else []
    while level:
        below: list[Any] = []
        for node in level:
            if not isinstance(node, dict):
                continue
            value = node.get("value")
            if isinstance(value, dict):
                fwk, caption = _text(value.get("fwk")), _text(value.get("caption"))
                if fwk and caption and "*" not in fwk and fwk.isalnum() and len(fwk) <= 30:
                    out.setdefault(fwk, Choice(fwk, caption))
            items = node.get("items")
            if isinstance(items, list):
                below.extend(items)
        level = below
    return tuple(out.values())


def places_from_json(data: Any) -> tuple[Choice, ...]:
    """Rows of the address picker: {name1, fwk: {label}, id}."""
    out = []
    for r in _rows(data):
        if not _id(r) or not _text(r.get("name1")):
            continue
        fwk = r.get("fwk")
        owner = _text(fwk.get("label")) if isinstance(fwk, dict) else ""
        out.append(Choice(_id(r), _text(r.get("name1")) + (f" ({owner})" if owner else "")))
    return tuple(sorted(out, key=lambda c: c.label.casefold()))


def entry_ids_by_label(page_html: str) -> dict[str, list[str]]:
    """Person entries of a report on feueron's Personen page: "Nachname, Vorname" -> entry ids."""
    out: dict[str, list[str]] = {}
    for value, label, _ in parse_form(page_html).selects.get("selectedAusbildungsleiterId", []):
        if value.isdigit():
            out.setdefault(label, []).append(value)
    return out


def entries_from_grid(data: Any) -> tuple[list[ReportEntry], int]:
    """Entries of one page of the Personen grid and the grid's total number of rows."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError("unexpected grid data")
    out = []
    for row in data["rows"]:
        if not isinstance(row, dict) or not str(row.get("id", "")).isdigit():
            continue
        out.append(ReportEntry(
            id=str(row["id"]), label=" ".join(str(row.get("person") or "").split()),
            funktion=str(row.get("funktion") or ""),
            lerneinheiten=" ".join(str(row.get("lerneinheiten") or "").split()),
            zeiten=" ".join(str(row.get("zeiten") or "").split()),
            vorbereitung=str(row.get("dauerVorNachbereitung") or ""),
            tauglichkeit=" ".join(str(row.get("erlangteTauglichkeit") or "").split()),
            unter_as=str(row.get("unterAs") or "")))
    total = str(data.get("totalrows"))
    return out, int(total) if total.isdigit() else len(out)


def as_entries_from_grid(data: Any) -> tuple[list[AsEntry], int]:
    """Entries of one page of the Atemschutz grid and the grid's total number of rows."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError("unexpected grid data")
    out = [AsEntry(id=str(row["id"]), label=" ".join(str(row.get("person") or "").split()),
                   minutes=str(row.get("einsUaMin") or "").strip(),
                   taetigkeit=" ".join(str(row.get("tatigkeit") or "").split()))
           for row in data["rows"]
           if isinstance(row, dict) and str(row.get("id", "")).isdigit()]
    total = str(data.get("totalrows"))
    return out, int(total) if total.isdigit() else len(out)


def first_entries(entries: Iterable[ReportEntry], persons: Iterable[Member]) -> list[ReportEntry]:
    """One entry per person: the oldest (with modules, the first module's).

    Entries only carry the name: for people with the same name, as many entries as there
    are such people."""
    wanted = Counter(p.entry_label for p in persons)
    out: list[ReportEntry] = []
    for e in sorted(entries, key=lambda e: e.number):
        if wanted[e.label] > 0:
            wanted[e.label] -= 1
            out.append(e)
    return out


def grid_times(beginn: dt.datetime, ende: dt.datetime) -> str:
    """How the grid shows an entry's own times."""
    return f"{de_date(beginn)} {de_time(beginn)} - {de_date(ende)} {de_time(ende)}"


def entry_is_done(entry: ReportEntry, slot: ModuleSlot, role: str, vorbereitung: str = "") -> bool:
    """True when feueron lists the entry with the module, its time slot, the role and
    (when one is given) the Vor-/Nachbereitungszeit."""
    # the grid shows "<Modul>: <Art>" (verified with "Theorie"); the Art must match too
    lerneinheit = entry.lerneinheiten.casefold()
    if slot.lerneinheit_label:
        matches = lerneinheit == f"{slot.label}: {slot.lerneinheit_label}".casefold()
    else:  # Art label unknown: the module at least
        matches = lerneinheit.startswith(slot.label.casefold())
    return (matches
            and entry.zeiten == grid_times(slot.beginn, slot.ende)
            and entry.funktion.startswith(GRID_FUNKTION[role])
            and (not vorbereitung or entry.vorbereitung == vorbereitung))


def _page_text(page_html: str) -> str:
    text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", " ", page_html, flags=re.S | re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _text_blocks(page_html: str) -> list[str]:
    """The page's text, one entry per element (whitespace normalised, empty ones dropped)."""
    text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", "<>", page_html, flags=re.S | re.I)
    blocks = (" ".join(html.unescape(part).split()) for part in re.split(r"<[^>]*>", text))
    return [b for b in blocks if b]


def _shows_value(blocks: list[str], label: str, value: str) -> bool:
    """True when an element reading `label` is followed by elements reading exactly `value`
    (one element, or several such as date and time)."""
    value = " ".join(value.split())
    for i, block in enumerate(blocks):
        if block != label:
            continue
        seen = ""
        for following in blocks[i + 1:]:
            seen = f"{seen} {following}" if seen else following
            if seen == value:
                return True
            if not value.startswith(seen + " "):
                break
    return False


def shows_report(page_html: str, draft: ReportDraft) -> bool:
    """True when feueron's report page (read mode) shows this draft's Abteilung, times,
    Dienstart and Thema.

    Used to find the report again after feueron crashed on the page that follows its save.
    Every value must match completely: a report whose Thema only starts the same is another one."""
    blocks = _text_blocks(page_html)
    return all(_shows_value(blocks, label, value) for label, value in (
        ("Abteilung:", draft.abteilung),
        ("Beginn:", f"{de_date(draft.beginn)} {de_time(draft.beginn)}"),
        ("Ende:", f"{de_date(draft.ende)} {de_time(draft.ende)}"),
        ("Dienstart:", draft.topic.dienstart), ("Thema:", draft.topic.thema)))


def shows_text(page_html: str, text: str) -> bool:
    """True when a page of the report shows this text: as text (read mode, a textarea) or in one
    of its inputs. Only whitespace may differ."""
    wanted = " ".join(text.split())
    shown = [_page_text(page_html), *(" ".join(v.split()) for v in parse_form(page_html).inputs_by_name.values())]
    return any(wanted in part for part in shown)


def km_rows(rows: Iterable[tuple[str, str]], labels: Iterable[str]) -> dict[str, str]:
    """Which row of feueron's Fahrzeuge page is which vehicle: label -> the row's km field.

    `rows`: (km field, row text such as "2. MD_HLF - 14-44-1 - 0/1/5"). A name can be the start of
    another one ("... 14-17-1", "... 14-17-10"), so the name must end there, and the longest names
    take their rows first. A vehicle without exactly one row of its own is left out."""
    free = [(name, " ".join(text.split())) for name, text in rows]
    out: dict[str, str] = {}
    names = Counter(" ".join(label.split()) for label in labels)
    for label in sorted(names, key=len, reverse=True):
        if not label:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(label)}(?!\w)")
        mine = [row for row in free if pattern.search(row[1])]
        if len(mine) == names[label]:  # as many rows as vehicles of that name: theirs
            free = [row for row in free if row not in mine]
        if len(mine) == names[label] == 1:
            out[label] = mine[0][0]
    return out


def same_km(sent: str, shown: str) -> bool:
    """Whether feueron shows the kilometres sent. How it writes them back was not recorded, so
    "12,0" for 12 and "1.200" for 1200 count too; an empty field is 0."""
    text = shown.strip()
    readings = (text, re.sub(r"[.,]0+$", "", text), text.replace(".", ""))
    return any((r.lstrip("0") or "0") == (sent.lstrip("0") or "0") for r in readings)


def report_number(page_html: str) -> str:
    """The report's number ("2026-41") from its edit inputs or, in read mode, from the page text."""
    form = parse_form(page_html)
    year = form.inputs_by_name.get("berichtnrJahr", "").strip()
    number = form.inputs_by_name.get("berichtnr", "").strip()
    if year.isdigit() and number.isdigit():
        return f"{year}-{number}"
    m = re.search(DBU_NR_TEXT, _page_text(page_html))
    return f"{m.group(1)}-{m.group(2)}" if m else ""
