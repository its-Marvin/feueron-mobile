"""Reading Dienstberichte: feueron's Dienstbuch search and the pages of one report.

Verified 2026-12-23 in two attended sessions. The search is an old Struts page: its
Dienstbuch tab is a form (Abteilung, Beginn von/bis, Status, ...), "do_search" runs it and
the hits come as grid JSON:

    {totalrows, rows: [{id, berichtnrFull, eaVDat ("2026-12-21 18:00:00"), dbuAbteilung,
      dbuZugGruppe, dbuDienstart, dbuThema, eaClosed {label, value}, eaArt {label, value},
      fwk {label, value}, db1EiObjName, db1EiStrasse}]}

A report opens with ?action=select&id= and shows its pages read only: label/value pairs
(<span class="labelSpan">, then <span class="editSpan">), the vehicles as a table.
Only GET requests: reading never sends one of the report's forms.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode

from . import selectors as S
from .dienstbericht.parsing import parse_form

#: Rows shown for one search at most (feueron sends all at once); more: the user narrows it.
MAX_ROWS = 200
#: The longest a search may span (from - to); feueron's own preset is the current year.
MAX_DAYS = 3 * 366
#: The longest text shown (the app's own fields take 4000); a longer one says that it was cut.
_TEXT_MAX = 5000
_CELL_MAX = 300
_CUT = " … (gekürzt, vollständig in feueron)"
#: A report's number as feueron's list gives it ("2026-123").
REPORT_NUMBER = re.compile(r"[0-9]{4}-[0-9]{1,8}")
_SPACES = re.compile(r"\s+")

#: The status choice: the app's value -> feueron's eaClosed value (and the label shown).
STATUS = {"": ("", "Alle"), "offen": ("0", "nicht gesperrt"), "gesperrt": ("1", "gesperrt")}


def _text(value: Any, limit: int = 300) -> str:
    return _SPACES.sub(" ", str(value)).strip()[:limit] if value not in (None, "") else ""


def _shown(value: str, limit: int) -> str:
    """A text to show: too long, it is cut and says so."""
    text = _text(value, limit + 1)
    return text[:limit].rstrip() + _CUT if len(text) > limit else text


def _label(value: Any) -> str:
    """feueron's {label, value} objects (or a plain value)."""
    return _text(value.get("label")) if isinstance(value, dict) else _text(value)


def _code(value: Any) -> str:
    """The value of a {label, value} object."""
    return _text(value.get("value"), 30) if isinstance(value, dict) else ""


# --- the search ---------------------------------------------------------------

@dataclass(frozen=True)
class ReportFilter:
    """What the user narrows the list by: only values of feueron's own lists, and dates."""
    abteilung: str = ""
    von: dt.date | None = None
    bis: dt.date | None = None
    status: str = ""  # a key of STATUS
    feuerwehr: str = ""  # fwk of one of the pickers' chooser's Feuerwehren ("" = the login's)

    def qs(self) -> str:
        pairs = [("abteilung", self.abteilung)] if self.abteilung else []
        pairs += [("von", self.von.isoformat())] if self.von else []
        pairs += [("bis", self.bis.isoformat())] if self.bis else []
        pairs += [("status", self.status)] if self.status else []
        pairs += [("feuerwehr", self.feuerwehr)] if self.feuerwehr else []
        return urlencode([*pairs, ("suchen", "1")])


@dataclass(frozen=True)
class SearchOptions:
    """The choices of feueron's Dienstbuch search form."""
    abteilungen: tuple[str, ...] = ()


def default_filter(today: dt.date) -> ReportFilter:
    """As feueron presets its search: from the 1 January of this year."""
    return ReportFilter(von=today.replace(month=1, day=1))


def parse_iso_date(value: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


def filter_from(params: Any, options: SearchOptions, feuerwehren: tuple[str, ...],
                today: dt.date) -> tuple[ReportFilter, dict[str, str]]:
    """The filter as sent, only values the form offers; errors by field."""
    errors: dict[str, str] = {}
    abteilung = _text(params.get("abteilung"), 100)
    if abteilung and abteilung not in options.abteilungen:
        abteilung = ""
    status = _text(params.get("status"), 10)
    if status not in STATUS:
        status = ""
    feuerwehr = _text(params.get("feuerwehr"), 30)
    if feuerwehr not in feuerwehren:
        feuerwehr = ""
    von, bis = parse_iso_date(params.get("von")), parse_iso_date(params.get("bis"))
    earliest, latest = dt.date(1990, 1, 1), today + dt.timedelta(days=366)
    if params.get("von") and (von is None or not earliest <= von <= latest):
        errors["von"], von = "Bitte ein gültiges Datum angeben.", None
    if params.get("bis") and (bis is None or not earliest <= bis <= latest):
        errors["bis"], bis = "Bitte ein gültiges Datum angeben.", None
    if von is None and "von" not in errors:
        errors["von"] = "Bitte angeben, ab wann gesucht wird."
    if von and bis and bis < von:
        errors["bis"] = "„Bis“ liegt vor „Von“."
    elif von and (bis or today) - von > dt.timedelta(days=MAX_DAYS):
        errors["von"] = "Höchstens drei Jahre auf einmal."
    return ReportFilter(abteilung, von, bis, status, feuerwehr), errors


def de(d: dt.date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


def search_fields(f: ReportFilter) -> dict[str, str]:
    """The search form's fields for a filter (feueron's names, German dates)."""
    fields = {S.DBU_SEARCH_KIND: S.DBU_SEARCH_KIND_REPORTS, S.DBU_SEARCH_ABTEILUNG: f.abteilung,
              S.DBU_SEARCH_FROM: de(f.von), S.DBU_SEARCH_TO: de(f.bis),
              S.DBU_SEARCH_CLOSED: STATUS[f.status][0], S.DBU_SEARCH_SUBMIT: "Suche starten"}
    if f.feuerwehr:
        fields[S.DBU_SEARCH_FWK] = f.feuerwehr
    return fields


def search_options_from_page(page_html: str) -> SearchOptions:
    form = parse_form(page_html)
    abteilungen = tuple(dict.fromkeys(
        v for v, _, _ in form.selects.get(S.DBU_SEARCH_ABTEILUNG, []) if v and len(v) <= 100))
    return SearchOptions(abteilungen)


@dataclass(frozen=True)
class ReportRow:
    id: str
    number: str
    beginn: dt.datetime | None
    abteilung: str = ""
    gruppe: str = ""
    dienstart: str = ""
    thema: str = ""
    feuerwehr: str = ""
    fwk: str = ""  # the Feuerwehr's code
    locked: bool = False
    art: str = ""  # Hauptbericht, ...
    ort: str = ""  # Objektname / Straße

    @property
    def title(self) -> str:
        return " – ".join(t for t in (self.dienstart, self.thema) if t) or "Dienstbericht"

    @property
    def link(self) -> str:
        """The query string that opens it: number and Beginn, which the opened report must show
        (each Ortsfeuerwehr has numbers of its own). "" without a number: it can't be checked."""
        if not REPORT_NUMBER.fullmatch(self.number):
            return ""
        beginn = [("am", self.beginn.strftime("%Y-%m-%dT%H:%M"))] if self.beginn else []
        return urlencode([("nr", self.number), *beginn])


@dataclass(frozen=True)
class ReportList:
    rows: tuple[ReportRow, ...]
    total: int  # feueron's count; more than rows when the search found too many


def _datetime(value: Any) -> dt.datetime | None:
    text = _text(value, 40)
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(text, pattern)
        except ValueError:
            continue
    return None


def parse_beginn(value: str) -> dt.datetime | None:
    """The Beginn from a list link ("2026-12-10T19:00"); None: not one of ours."""
    try:
        return dt.datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None


def rows_from_json(data: Any) -> tuple[list[ReportRow], int]:
    """One page of the search's grid and its total number of rows. ValueError: not a grid."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError("unexpected grid data")
    out: list[ReportRow] = []
    for r in data["rows"]:
        if not isinstance(r, dict):
            continue
        rid = _text(r.get("id"), 20)
        if not rid.isdigit() or len(rid) > 12:
            continue
        closed = r.get("eaClosed")
        locked = (closed.get("value") if isinstance(closed, dict) else closed) in ("1", 1, True)
        ort = ", ".join(t for t in (_text(r.get("db1EiObjName")), _text(r.get("db1EiStrasse"))) if t)
        out.append(ReportRow(
            id=rid, number=_text(r.get("berichtnrFull"), 30), beginn=_datetime(r.get("eaVDat")),
            abteilung=_text(r.get("dbuAbteilung")), gruppe=_text(r.get("dbuZugGruppe")),
            dienstart=_text(r.get("dbuDienstart")), thema=_text(r.get("dbuThema")),
            feuerwehr=_label(r.get("fwk")), fwk=_code(r.get("fwk")), locked=locked,
            art=_label(r.get("eaArt")), ort=ort))
    total = _text(data.get("totalrows"), 10)
    return out, int(total) if total.isdigit() else len(out)


def newest_first(rows: list[ReportRow]) -> tuple[ReportRow, ...]:
    return tuple(sorted(rows, key=lambda r: (r.beginn or dt.datetime.min, r.number), reverse=True))


# --- one report ---------------------------------------------------------------

class _FieldParser(HTMLParser):
    """Label/value pairs of a read-only feueron page, and the rows of one table."""

    def __init__(self, table_id: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.pairs: list[tuple[str, str]] = []
        self.table_rows: list[list[str]] = []
        self.table_found = False
        self._f_table_id = table_id
        self._f_label: list[str] | None = None  # collecting a label
        self._f_value: list[str] | None = None  # collecting a value
        self._f_pending = ""  # a label waiting for its value (or a further part of it)
        self._f_parts: list[str] = []  # the label's values so far (a number in two spans)
        self._f_hidden = ""  # the last hidden input since the label: a radio group's choice
        self._f_radios: list[list[str]] = []  # a radio group's options: [value, text...]
        self._f_span_depth = 0  # spans inside the label/value span
        self._f_skip = 0  # inside <script>/<style>
        self._f_in_table = 0  # table depth inside the wanted table
        self._f_row: list[str] | None = None
        self._f_cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in ("script", "style"):
            self._f_skip += 1
            return
        classes = a.get("class", "").split()
        if tag == "span":
            if self._f_label is not None or self._f_value is not None:
                self._f_span_depth += 1
            elif "labelSpan" in classes:
                self._close_value()
                self._flush()
                self._f_label, self._f_span_depth = [], 0
            elif "editSpan" in classes and self._f_pending:
                self._f_value, self._f_span_depth, self._f_radios = [], 0, []
        if tag == "input" and a.get("type") == "hidden" and self._f_pending and self._f_value is None:
            self._f_hidden = a.get("value", "")
        if tag == "div" and self._f_value is not None and "checkBox" in classes:
            self._f_value.append({"true": " ja ", "false": " nein "}.get(a.get("data-value", ""), ""))
        if tag == "div" and self._f_value is not None and "radioBox" in classes:
            self._f_radios.append([a.get("data-value", "")])
        if tag == "table":
            if self._f_in_table:
                self._f_in_table += 1
            elif self._f_table_id and a.get("id") == self._f_table_id:
                self._f_in_table = 1
                self.table_found = True
        if self._f_in_table == 1:
            if tag == "tr":
                self._f_row = []
            elif tag == "td" and self._f_row is not None:
                self._f_cell = []
        if tag == "br" and self._f_value is not None:
            self._f_value.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._f_skip = max(0, self._f_skip - 1)
            return
        if tag == "span":
            if self._f_span_depth:
                self._f_span_depth -= 1
            elif self._f_label is not None:
                self._f_pending = _text("".join(self._f_label), 100).rstrip(":").strip()
                self._f_label, self._f_hidden = None, ""
            elif self._f_value is not None:
                self._close_value()
        if self._f_in_table == 1:
            if tag == "td" and self._f_row is not None and self._f_cell is not None:
                self._f_row.append(_shown("".join(self._f_cell), _CELL_MAX))
                self._f_cell = None
            elif tag == "tr" and self._f_row is not None:
                self.table_rows.append(self._f_row)
                self._f_row = None
        if tag == "tr" and self._f_value is None:  # a label's parts stay in its row
            self._flush()
        if tag == "table" and self._f_in_table:
            self._f_in_table -= 1

    def _close_value(self) -> None:
        if self._f_value is not None and self._f_pending:
            if self._f_radios:  # only the chosen option (the hidden input before them)
                value = next((_text(" ".join(r[1:])) for r in self._f_radios if r[0] == self._f_hidden), "")
            else:
                lines = [_SPACES.sub(" ", line).strip() for line in "".join(self._f_value).split("\n")]
                value = "\n".join(line for line in lines if line)
                if len(value) > _TEXT_MAX:
                    value = value[:_TEXT_MAX].rstrip() + _CUT
            if value:
                self._f_parts.append(value)
        self._f_value, self._f_radios = None, []

    def _flush(self) -> None:
        if self._f_pending and self._f_parts:
            self.pairs.append((self._f_pending, " ".join(self._f_parts)))
        self._f_pending, self._f_parts = "", []

    def handle_data(self, data: str) -> None:
        if self._f_skip:
            return
        if self._f_label is not None:
            self._f_label.append(data)
        elif self._f_value is not None:
            if self._f_radios:
                self._f_radios[-1].append(data)
            else:
                self._f_value.append(data)
        if self._f_cell is not None:
            self._f_cell.append(data)

    def close(self) -> None:
        super().close()
        self._close_value()
        self._flush()


_NUMBER = re.compile(r"^(\d{4}) (\d+)$")


def fields_from_page(page_html: str) -> tuple[tuple[str, str], ...]:
    """The page's label/value pairs with a value, in order; a label shown twice keeps both.
    A value in several parts is joined (the Berichtsnummer: year and number, "2026-123")."""
    parser = _FieldParser()
    parser.feed(page_html)
    parser.close()
    return tuple((k, _NUMBER.sub(r"\1-\2", v) if k == "Berichtsnummer" else v) for k, v in parser.pairs)


@dataclass(frozen=True)
class Table:
    head: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()


def vehicles_from_page(page_html: str) -> Table | None:
    """The report's vehicles (table "fahrzeuge"): columns with a heading, rows with a vehicle.
    None without that table: feueron shows it with its head for a report without vehicles too."""
    parser = _FieldParser("fahrzeuge")
    parser.feed(page_html)
    parser.close()
    if not parser.table_found:
        return None
    if not parser.table_rows:
        return Table()
    head, *rows = parser.table_rows
    keep = [i for i, h in enumerate(head) if h]
    return Table(tuple(head[i] for i in keep),
                 tuple(tuple(r[i] if i < len(r) else "" for i in keep) for r in rows if r and r[0]))


@dataclass(frozen=True)
class ReportPerson:
    id: str
    name: str  # "Nachname, Vorname", as feueron's grid lists it
    funktion: str = ""
    zeiten: str = ""
    unter_as: bool = False
    #: the entry's "Erlangte Tauglichkeit" (feueron's grid leaves the key out when there is none)
    tauglichkeit: str = ""


def persons_from_grid(data: Any) -> tuple[list[ReportPerson], int]:
    """One page of the report's Personen grid."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError("unexpected grid data")
    out = []
    for r in data["rows"]:
        if not isinstance(r, dict):
            continue
        rid = _text(r.get("id"), 20)
        if not rid.isdigit() or len(rid) > 12:
            continue
        out.append(ReportPerson(rid, _text(r.get("person")), _text(r.get("funktion")),
                                _text(r.get("zeiten")), _text(r.get("unterAs")).casefold() == "ja",
                                _text(r.get(S.DBU_MANNS_TAUGLICHKEIT))))
    total = _text(data.get("totalrows"), 10)
    return out, int(total) if total.isdigit() else len(out)


@dataclass(frozen=True)
class ReportView:
    id: str
    fields: tuple[tuple[str, str], ...] = ()  # the first page (Bericht)
    vehicles: Table = field(default_factory=Table)
    persons: tuple[ReportPerson, ...] = ()
    closing: tuple[tuple[str, str], ...] = ()  # the Abschluss page
    #: parts that could not be read (shown as such)
    missing: tuple[str, ...] = ()

    def field(self, label: str) -> str:
        return next((v for k, v in self.fields if k == label), "")

    @property
    def title(self) -> str:
        parts = [self.field("Dienstart"), self.field("Thema")]
        return " – ".join(p for p in parts if p) or "Dienstbericht"

    @property
    def when(self) -> str:
        """Beginn and Ende ("21.12.2026 18:00 – 19:00"; the end's date only on another day)."""
        start, end = self.field("Beginn"), self.field("Ende")
        if not end or end == start:
            return start
        day, _, time = end.partition(" ")
        if time and start.partition(" ")[0] == day:
            end = time
        return f"{start} – {end}" if start else f"bis {end}"


def with_missing(view: ReportView, what: str) -> ReportView:
    return replace(view, missing=(*view.missing, what))
