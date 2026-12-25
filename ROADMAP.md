# Roadmap

Planned features and open topics. What the app does today is in [README.md](README.md) (for users and
admins) and [DEVELOPMENT.md](DEVELOPMENT.md) (technical); the changes of each version are in the
[GitHub releases](https://github.com/its-Marvin/feueron-mobile/releases).

## Planned features

- Dienstbericht: edit your own reports
- Nebenbericht (Einsatzbericht)

## Open topics: verify against real feueron

Each needs an attended session (`tools/discover.py`); the matching entries in `feueron/selectors.py` are
marked `UNVERIFIED`.

- Tauglichkeiten of single people: AGT Strecke and G26.3 have not been saved in feueron once
  (AGT Übung has); for AGT Strecke also the Atemschutz Tätigkeit "jährliche Belastungsübung (AS-ÜS)"
- Ausbildungsmodule: watch further reports with modules: how often the short way (one `save` per entry)
  is enough and how often the full sequence is needed, and how long a report takes
- How feueron shows validation errors in the Dienstbuch forms (`SEL_DBU_ERRORS` is a guess)
- How `/api/*` answers an expired session (assumed: 401, a redirect or HTML)
- The person picker searched by Zug/Gruppe alone (without Abteilung), used for "JFW/KFW und Betreuer/innen"
- Paging of the Personen grid (`pagenum`): so far all rows came at once
- Whether `/api/personen` stops at some number of people: a filter without a name relies on getting
  everyone (446 for the Samtgemeinde came in one answer; the app shows at most 500)
- The person filters with an account that has fewer rights (a Jugendwart, a single Ortsfeuerwehr):
  which choice lists it may read
- Tauglichkeiten page: the exact names of "Unterweisung UVV Feuerwehren" and "Unterweisung Sonder- und
  Wegerechte nach §§ 35 und 38 StVO" (taken from `FM_TAUGLICHKEITEN`; the recorded Ortsfeuerwehr had no
  such entries), and whether the report needs CSRFGuard's token (the app sends the request from inside
  feueron's Personen page, so it goes along either way)
- The report "Tauglichkeiten Übersicht" with an account that has fewer rights
- Ausbildungsfortschritt: the names and statuses of QS2 and of the old Truppmannausbildung Teil 1/2 and
  Grundausbildung in the Ausbildungen tab (only QS1 was seen); `ausbildung.BASIC_TRAINING_*`
- Einweisungsfahrt per vehicle: when feueron copies the person entry's "Auflagen Stichwort" to the
  person's Tauglichkeit (assumed: when the report is locked), and that the Einweisungen view then shows it
- Reading Dienstberichte: the search with another Feuerwehr (`fwk`), whether the tab "abschluss" opens
  Dbu-Abschluss in the read-only view, and whether opening a report needs a search in the same session first (the app
  searches again when the Berichtsnummer does not match)
- The page feueron shows after the login when the password has expired (address, title, fields), and whether
  `/api` already answers there: then the app would take the login as complete
- Dienstbericht: what the Dienstbuch shows after a failed save; how the Fahrzeuge page shows saved km; whether
  the Abschluss page shows its texts after saving (the app lists what it doesn't find as missing)
- Tauglichkeit für alle: that the bulk change leaves the other fields of Ausbilder entries untouched
  (the app compares the entries before and after)

## To decide

- Caching search results per session (speed vs. freshness)
- The feueron ids of the Tauglichkeiten of single people are in code; another organisation whose feueron
  uses other ids would need them configurable, like `FM_TAUGLICHKEITEN`

## Out of scope (for now)

- Dokumente (Sonstige): file downloads
