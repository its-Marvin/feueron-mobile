"""URLs, CSS selectors and internal API paths of feueron.

feueron has no public API. Login goes through its HTML form; data comes from
the internal JSON API (``/api/...``) that feueron's own React pages use. When
feueron changes, this is the file to update. Entries marked ``UNVERIFIED`` were
not yet confirmed against a logged-in session (see tools/discover.py).
"""

LOGIN_PATH = "/login.do"
#: feueron's own "Abmelden" menu just navigates to login.do (verified 2026-12-13).
LOGOUT_PATH = "/login.do"

# --- Login page (verified 2026-12-13 against the public login page) ----------
#: Hidden <select> behind the jqxDropDownList; option text == organisation name.
SEL_ORG_SELECT = "select[name='selectedOrganisationIndex']"
#: jqx widget container (used through the jqx JavaScript API when present).
SEL_ORG_WIDGET = "#selectedOrganisationIndex"
SEL_USER = "input[name='zmsLoginName']"
SEL_PASS = "input[name='zmsLoginPassword']"  # nosec B105 - CSS selector
SEL_LOGIN_BTN = "#loginButton"
#: Container for login error messages ("Benutzername oder Passwort falsch" etc.).
SEL_LOGIN_ERRORS = ".login-new-formerrors"

# --- Session expiry (verified 2026-12-13, anonymous request) -----------------
# Without a valid session feueron does NOT redirect: it answers HTTP 200 on the
# requested URL with a page titled "Timeout" that links to login.do.
EXPIRED_TITLES = ("Timeout",)

# UNVERIFIED: how /api/* answers without a session. We treat 401 and any
# redirect or non-JSON answer as "session expired".

# --- Internal JSON API (verified 2026-12-13, discovery session) ---------------
#: {userId, username, userRealname, organisation: {id, name, ...}, ...}
API_CONTEXT_INFO = "/api/context-info"
#: ?organisationId=<context org id>&search=<term>  -> [{id, vorname, nachname, ...}]
#: The search is a literal substring match ("oe" does not find "ö").
API_PERSON_SEARCH = "/api/personen"
#: Filters of feueron's person list (verified 2026-12-17, attended): the same endpoint with
#: abteilung, dienststellung and/or gruppe (exact names; all must match), with or
#: without search, and organisationId of one organisation of the tree below the login's.
#: feueron's "ort" filter is the place people live (63 people of two Ortsfeuerwehren): not used.
#: The parameter names are in persons.PersonFilter.api_params(). feueron also filters by "funktion"
#: (/api/personen/funktionen-used-values); the owner found it not needed.
#: The filters' choices: [{type, name}] for the Abteilungen, plain [str] for the others.
API_PERSON_ABTEILUNGEN = "/api/personen/abteilungen-values"
API_PERSON_DIENSTSTELLUNGEN = "/api/personen/dienststellungen-used-values"
API_PERSON_GRUPPEN = "/api/personen/gruppen-used-values"
#: ?fromOrganisationIdAndBelow=<login org id> -> {children: [{organisationId, bezeichnung,
#: selectable, children: [...]}]}; the first child is the login's own organisation.
API_ORGANISATION_TREE = "/api/organisationen-tree"
#: Master data incl. current rank, functions, departments, contact details, address.
API_PERSON_STAMMDATEN = "/api/personen/{id}/stammdaten"
#: One list per person tab; the endpoint names are in feueron/sections.py.
API_PERSON_SECTION = "/api/personen/{id}/{endpoint}"
#: A person's Ausbildungsmodule (verified 2026-12-21, attended): [{bezeichnung, status (ABSOLVIERT,
#: IN_ARBEIT), statusErreichtAm, qualifikationsstufe: {name}, geforderteLerneinheiten{Theorie,Praxis,
#: KatS}InMinuten, erbrachteLerneinheiten: [{art (THEORIE, PRAXIS, KATS), erbrachteDauerInMinuten, ...}]}].
#: Only modules with at least one entry. Slow in feueron: loaded only when asked for.
API_PERSON_MODULES = "/api/personen/{id}/ausbildungsmodule"
#: Parallel API requests per person page (be gentle with feueron).
API_PARALLEL = 6

# --- Person reports (verified 2026-12-18, attended) ---------------------------
# The Personen page's "Auswertungen": POST a JSON body to API_PERSON_REPORTS; feueron answers
# 201 with the file itself (CSV: ";"-separated, sent as Windows-1252 although the header says
# UTF-8). The page opens through PERSON_REPORT_START (302 to PERSON_REPORT_PAGE).
# UNVERIFIED: whether the POST needs CSRFGuard's token. The app sends it from inside
# PERSON_REPORT_PAGE with XMLHttpRequest, which CSRFGuard's script equips like feueron's own.
PERSON_REPORT_START = "/modul-switch.do?modul=personalverwaltung"
PERSON_REPORT_PAGE = "/personalverwaltung.do"
API_PERSON_REPORTS = "/api/person-reports"
#: "Tauglichkeiten Übersicht" as feueron's page sends it; filterParameters: organisationId (str)
#: and abteilung (list of names), like the person list's filters.
TAUGLICHKEITEN_REPORT = {
    "type": "TAUGLICHKEITEN_UEBERSICHT",
    "fileFormat": "CSV",
    "reportParameters": {"ausstellungVon": "", "ablaufBis": "", "ablaufVon": "", "ausstellungBis": ""},
    "reportSortParameters": [
        {"name": "nachname", "displayOrder": 0, "selected": True, "fixed": False},
        {"name": "vorname", "displayOrder": 1, "selected": True, "fixed": False},
        {"name": "personalnummer", "displayOrder": 2, "selected": True, "fixed": False},
    ],
}

# --- Dienstbericht (Dienstbuch) -----------------------------------------------
# Verified 2026-12-13 in three attended discovery sessions. The Dienstbuch is an
# old server-rendered (Struts) wizard, not part of the JSON API: every page is
# one HTML form; buttons set the hidden field "submitName" and submit it. A
# session-wide CSRF token (OWASP CSRFGuard) is injected into each form by
# feueron's JavaScript, so the forms are filled and submitted in the real page.
#: Opens the Dienstbuch module: the empty "new report" form, or the report that
#: was opened last in this feueron session (then "ea-new" leads to the form).
DBU_START = "/modul-switch.do?modul=ea-standard-DBU"
DBU_NEW = "/ea-standard-new.do"
DBU_MAIN = "/ea-standard-Dbu-Main.do"
DBU_FZG = "/ea-standard-Dbu-Fzg.do"
DBU_MANNS = "/ea-standard-Dbu-Manns.do"
DBU_ABSCHLUSS = "/ea-standard-Dbu-Abschluss.do"
# UNVERIFIED: how the Fahrzeuge page shows saved km ("12", "12,0", ...) when it is opened again
# (Manns -> "fzg" -> "manns") while the report is being edited, and that DBU_ABSCHLUSS
# shows its texts after "ea-edit-end". The wizard lists what it does not find there as missing.
#: Popup with every allowed Dienstart/Thema pair of one Abteilung:
#: rows like <tr onClick="select('<dienstart>','<thema>')"> (URI-encoded).
DBU_THEMEN = "/kombimenu.do"
DBU_THEMEN_PARAMS = {"menuName": "DBU_DIENSTART", "menuIndex": "1", "id": "DBU_DIENSTART",
                     "kombiId": "DBU_THEMA", "submitOnChange": ""}
#: Picker popups. Each is a search form ("do_search"); the hits then come as
#: JSON {totalrows, rows: [...]} from the same path with PICK_LIST_PARAMS. All
#: hits arrive at once (75 rows for pagesize=10 were observed).
#: The person picker's filters (form fields) include "abt" (Abteilung) and "gruppe"
#: (Zug/Gruppe, e.g. "JFW und Betreuer/innen"). UNVERIFIED: a search by "gruppe" alone
#: (abt empty) was not recorded; it is the same form as the Abteilung search.
PICK_PERSONS = "/simple-pv-search.do"
PICK_PERSONS_PARAMS = {"id": "selectionIds", "idProperty": "id", "multiselect": "true",
                       "modul": "einsatz"}  # + fwk
PICK_VEHICLES = "/simple-prStamm-search.do"
PICK_VEHICLES_PARAMS = {"id": "selectionIds", "idProperty": "id", "multiselect": "true",
                        "modul": "600"}  # + fwk; form defaults: only vehicles in service
#: A picker searches one Feuerwehr: its form's hidden field "fwk", preset from the URL's "fwk"
#: (the report's). For a Samtgemeinde login that is the Samtgemeinde's own unit, which has no
#: vehicles and no people; the user picks an Ortsfeuerwehr in the Feuerwehr chooser, which only
#: sets that field before "do_search" (verified 2026-12-22, attended, Samtgemeinde login).
PICK_FWK = "fwk"
#: The pickers' Feuerwehr chooser (verified 2026-12-22): a popup page, then its tree as JSON
#: [{id: "rootNode", items: [{label, value: {caption, fwk}, items: [...]}]}]: the login's
#: organisation with its Ortsfeuerwehren, its own unit and groups such as "Übergeordnete Einheiten".
#: A node whose fwk holds "*" stands for all below it (UNVERIFIED as a search value; not used).
#: "pagesize" 20: the Samtgemeinde seen had 12 nodes and came whole; none with more than 20 units
#: below it is known, and logins above a Samtgemeinde are out of scope (owner, 2026-12-22).
FWK_CHOOSER = "/fwkedit.do"
FWK_CHOOSER_PARAMS = {"mode": "display", "id": "fwk", "fwkNameId": "fwkName"}  # + fwk
FWK_TREE_PARAMS = {"onlyFW": "", "completeTree": "", "completeTreeOrganisation": "",
                   "organisationTreeMode": "", "moduleIsWs": "", "rootFwk": "",
                   "filterslength": "0", "pagenum": "0", "pagesize": "20"}  # + fwk
PICK_PLACES = "/simple-adr-search.do"
PICK_PLACES_PARAMS = {"id": "adressId", "idProperty": "id"}
PICK_LIST_PARAMS = {"submitName": "listdata.data", "recordListModel": "recordListModel",
                    "filterscount": "0", "groupscount": "0", "pagenum": "0", "pagesize": "10",
                    "recordstartindex": "0", "recordendindex": "14"}
#: Report number. While editing it sits in inputs; on the saved report's pages
#: (read mode, seen in discovery) it is plain text: "Berichtsnummer: 2026 - 41".
SEL_DBU_NR_YEAR = "input[name='berichtnrJahr']"
SEL_DBU_NR = "input[name='berichtnr']"
DBU_NR_TEXT = r"Berichtsnummer:\s*(\d{4})\s*-\s*(\d{1,7})\b"
#: On the Personen page: one option per person entry of the report,
#: value = entry id, text = "Nachname, Vorname".
SEL_DBU_ENTRY_OPTIONS = "select[name='selectedAusbildungsleiterId'] option"
#: The Personen page's grid: JSON {totalrows, rows: [{id, person ("Nachname, Vorname"),
#: funktion, lerneinheiten ("<Modul>: <Art>"), zeiten ("dd.mm.yyyy hh:mm - dd.mm.yyyy hh:mm"
#: or "wie Bericht..."), dauerVorNachbereitung}]} from DBU_MANNS with PICK_LIST_PARAMS
#: (verified 2026-12-14). UNVERIFIED: paging with "pagenum" (all rows came at once).
DBU_MANNS_LIST_PARAMS = PICK_LIST_PARAMS
#: A row's "Erlangte Tauglichkeit" in that grid: its name as text, the key left out when there is
#: none (verified 2026-12-23: "Einweisungsfahrt", "Einsatzübung unter Atemschutz")
DBU_MANNS_TAUGLICHKEIT = "erlangteTauglichkeit"

# One person entry, edited on the Personen page (verified 2026-12-14, attended):
# GET DBU_MANNS?action=select&id=<entry> selects it, "change" opens it for editing.
# feueron reloads the page on these changes: "zeitHerkunft" (frei = own times),
# "ausbilderTaetigkeit" (A/B), "selectedPersonAusbildungsmodulId". "save" stores it.
# Adding people ("search-selection") ignores the module and times sent along: the new
# entries have no Lerneinheit and the report's times until they are edited.
ENTRY_TIME_ORIGIN = "zeitHerkunft"
ENTRY_TIME_OWN = "frei"
ENTRY_FROM_DATE, ENTRY_FROM_TIME = "einsVDat.date", "einsVDat.time"
ENTRY_TO_DATE, ENTRY_TO_TIME = "einsBDat.date", "einsBDat.time"
ENTRY_MODULE = "selectedPersonAusbildungsmodulId"
ENTRY_LERNEINHEIT = "selectedPersonLerneinheitArt"
#: "Ausgebildet durch": another entry of the report (its entry id)
ENTRY_TRAINER = "selectedPersonAusbildungsleiterId"
ENTRY_ROLE = "ausbilderTaetigkeit"
ENTRY_PREPARATION = "dauerVorNachbereitung"
# "Erlangte Tauglichkeit" for several entries at once: the Personen page's bulk change
# (verified 2026-12-15, attended): "doit" with the function, the Tauglichkeit, its status
# and the ticked entries. The grid then lists it as "erlangteTauglichkeit" (feueron's label).
# The options of BULK_TAUGLICHKEIT (value = id, text = label) exist only on this page.
# UNVERIFIED: that the bulk form's other fields (Tätigkeit, Modul, ...) stay untouched for
# Ausbilder entries; the app compares the entries before and after.
BULK_FUNCTION = "selectedFunction"
BULK_TAUGLICHKEIT_FUNCTION = "erlangteTauglichkeiten"
BULK_TAUGLICHKEIT = "selectedMenuTauglichkeitIdListEdit"
BULK_TAUGLICHKEIT_STATUS = "tauglichkeitVoraussetzungenStatusListEdit"
BULK_TAUGLICHKEIT_DONE = "ERFUELLT"
BULK_ENTRIES = "recordListModel.selectedItems"
BULK_SUBMIT = "doit"
# A Tauglichkeit for one entry (verified 2026-12-15, attended): after "change", choosing it
# reloads the page ("submitName" = the field's name), then "save" with its status.
# "unterAs" (hidden "true"/"false", the grid shows "Ja") puts the entry on the report's
# Atemschutz page; feueron then lists it there without Tätigkeit and minutes.
ENTRY_TAUGLICHKEIT = "selectedMenuTauglichkeitIdSingleEdit"
ENTRY_TAUGLICHKEIT_STATUS = "tauglichkeitVoraussetzungenStatusSingleEdit"
# The Tauglichkeit's "Auflagen Stichwort" on one entry (verified 2026-12-23, attended: a text
# field, maxlength 80, sent with "save"); an Einweisungsfahrt's vehicle goes there (owner).
# Its siblings: tauglichkeit{Von,Bis,Ort,Info1,Info2}SingleEdit, and ...ListEdit for the bulk
# change. feueron fills fields left empty from the report when it is locked ("Sperren").
# UNVERIFIED: when feueron copies the value to the person's Tauglichkeit (seen there only
# for entries made in feueron, of reports already locked).
ENTRY_TAUGLICHKEIT_AUFLAGEN = "tauglichkeitAuflagenStichwortSingleEdit"
ENTRY_UNDER_AS = "unterAs"

# The report's Atemschutz page (verified 2026-12-15, attended): "as" on DBU_MANNS opens it,
# "manns" goes back. Grid JSON {totalrows, rows: [{id, person ("Nachname, Vorname"),
# einsUaMin, tatigkeit, ...}]} with PICK_LIST_PARAMS. An entry is edited like a person
# entry (GET ?action=select&id=, "change", "save"); date and time come preset from the report.
DBU_AS = "/ea-standard-Dbu-As.do"
DBU_AS_LIST_PARAMS = PICK_LIST_PARAMS
AS_MINUTES = "einsUaMin"
AS_TAETIGKEIT = "tatigkeit"  # option value = its text
AS_STATUS = "tauglichkeitVoraussetzungenStatus"
AS_UEBUNG = "Einsatzübung unter Atemschutz"
AS_BELASTUNG = "jährliche Belastungsübung (AS-ÜS)"  # UNVERIFIED: chosen, not yet saved once
# UNVERIFIED: how feueron shows validation errors in the Dienstbuch forms. A
# step that does not reach the expected page counts as failed; this text, if
# present, is shown as the reason.
SEL_DBU_ERRORS = ".errors, .error, .formerrors, .fehler, .meldung-fehler"

# --- Reading Dienstberichte (verified 2026-12-23, attended) --------------------
# feueron's search module opens on its general search (DBU_SEARCH); its tab "Dienstbuch"
# (submitName DBU_SEARCH_TAB, answered on the same address) shows the Dienstbuch's search
# form, whose action is DBU_SEARCH_DBU. "do_search" runs it with the fields below; the hits
# come as grid JSON from DBU_SEARCH_DBU with DBU_SEARCH_LIST_PARAMS. A hit opens with
# GET DBU_SEARCH_DBU?action=select&id=<id> (302 via ea-standard-dispatch-DBU.do to DBU_MAIN).
# Its other pages are reached as feueron's own read-only view does: the page's form with one of
# the tab names below as submitName (recorded: Main -> "manns"/"fzg", Fzg -> "manns",
# Manns -> "fzg"; no ea-edit-start, so nothing is changed). A plain GET of DBU_FZG or DBU_MANNS
# right after opening showed no vehicles and no people (owner, 2026-12-23).
# feueron sends all hits at once, whatever the page size (235 of 235 with pagesize 10).
# DBU_SEARCH_START goes through ea-standard-search-dispatch.do, which chooses the tab. A login that
# may read Dienstberichte but no Einsatzberichte does not end on DBU_SEARCH; the app then uses
# DBU_SEARCH_DBU, where feueron led there or else with a plain GET. Works with such a login (owner,
# 2026-12-25); which of the two ways feueron takes was not recorded.
# UNVERIFIED: DBU_SEARCH_FWK with another Feuerwehr than the login's
# (the form has feueron's Feuerwehr chooser, like the pickers); Manns -> "abschluss" in a report
# opened read only (used by the wizard in edit mode); whether "select" needs the search in the
# same feueron session (the app runs it again when the report did not open).
DBU_TAB_FZG, DBU_TAB_MANNS, DBU_TAB_ABSCHLUSS = "fzg", "manns", "abschluss"
DBU_SEARCH_START = "/modul-switch.do?modul=ea-standard-search"
DBU_SEARCH = "/ea-standard-search-filter.do"
DBU_SEARCH_TAB = "tab_dienstbuch"
DBU_SEARCH_DBU = "/ea-standard-search-dienstbuch-filter.do"
DBU_SEARCH_SUBMIT = "do_search"
DBU_SEARCH_ABTEILUNG = "dbuAbteilung"  # select: feueron's Abteilungen ("" = all)
DBU_SEARCH_FROM, DBU_SEARCH_TO = "eaVDat", "eaVDatBis"  # Beginn von/bis, "dd.mm.yyyy"
DBU_SEARCH_CLOSED = "eaClosed"  # select: "" all, "0" nicht gesperrt, "1" gesperrt
DBU_SEARCH_KIND = "artEinsatz"  # select: "E" Dienstbuch (preset), "P" Dienstplan, "V" Vorlage
DBU_SEARCH_KIND_REPORTS = "E"
DBU_SEARCH_FWK = "fwk"  # hidden: the Feuerwehr searched (preset: the login's)
DBU_SEARCH_LIST_PARAMS = PICK_LIST_PARAMS
