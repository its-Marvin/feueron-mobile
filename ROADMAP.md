# This file contains the roadmap of planned features and ideas.

- Login happens with the real login data, app validates the login against https://feueron.de
- feueron does not have an api afaik, everything needs playwright
- Session in app ends with feueron session
- first feature: search and show a person by name

## Status

### v0.1 (done)
- [x] Login against feueron (organisation fixed by config), credentials never stored
- [x] Server-side sessions, one isolated browser context each; idle (30 min) / max (12 h) timeout
- [x] App session ends when feueron session ends (feueron "Timeout" page detected); logout also logs out of feueron
- [x] Mobile-first UI (German), dark mode, installable (PWA manifest), works without JS
- [x] Security baseline: CSP, CSRF, login throttling, hardened cookies, no-store; tests, bandit, pip-audit in CI
- [x] `tools/discover.py` for attended discovery sessions

### v0.2 (done)
- [x] Discovery session: login flow and logout URL verified; feueron's internal JSON API found (`/api/personen`, `/api/personen/{id}/stammdaten`, `/api/context-info`)
- [x] Person search via the API. Improves on feueron: umlaut-insensitive ("Mueller" finds "Müller"), several words in any order, personnel number
- [x] Person detail page: tap-to-call/mail contacts first, then rank, functions, departments, driver licence class, birthday/age, address

### v0.3 (done)
- [x] Live test: login, search (incl. first names) and person page work against real feueron
- [x] Comprehensive person page: every person tab visible to the account (Arten/Abteilungen, Dienstgrade,
      Ausweise, Ehrungen, Abzeichen/Nachweise, Dienststellungen, Persönliche Ausrüstung, Kleiderkammer) plus all
      master data; jump bar, current entries first, empty sections hidden; unknown fields rendered generically

### v0.4 (done)
- [x] Broader account captured: Ausbildungen, Züge/Gruppen, Tauglichkeiten added
- [x] Tauglichkeiten: "current status" list, latest validity per kind, expired red, due within 90 days orange
- [x] Inactive entries (ended Dienststellungen, old Dienstgrade, expired Tauglichkeiten, …) collapsed by default
- [x] Expired Tauglichkeiten stay in the status list for two years, then only in the history

- [x] Fahrerlaubnisse (current licence classes, `hideOutdated=true` as feueron's UI requests them)

### Docker / CI (done)
- [x] Image on GHCR (amd64, arm64), published by GitHub releases; hardened compose file in `docker/`
- [x] Tests on every push and weekly, Dependabot, actions pinned to SHAs

### Next
- [ ] Verify how `/api/*` answers an expired session (assumed: 401 / redirect / HTML)
- [ ] Decide on caching of search results per session (speed vs. freshness)

### Out of scope (for now)
- Dokumente (Sonstige): file downloads
