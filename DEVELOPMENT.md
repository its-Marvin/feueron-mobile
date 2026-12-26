# Development

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
cp .env.example .env   # edit FEUERON_ORGANISATION (Docker: see docker/)
set -a; . ./.env; set +a
FM_COOKIE_SECURE=false .venv/bin/python -m feueron_mobile   # http://127.0.0.1:8000
```

## Architecture

```
browser ──HTTPS──► FastAPI (Jinja + htmx) ──► SessionStore ──► FeueronSession ──Playwright──► feueron.de
                                                 (memory)      (1 BrowserContext per user)
                                                               login: HTML form
                                                               data:  feueron's internal /api/* JSON
                                                               Dienstbericht: feueron's old form wizard
```

| Module | Role |
| --- | --- |
| `feueron_mobile/app.py` | App factory `create_app(settings, gateway)`, routes, error mapping |
| `feueron_mobile/components.py` | Open-source components for `/komponenten`: names, licenses, links; versions read at startup |
| `feueron_mobile/sessions.py` | In-memory sessions: opaque id → feueron context, CSRF token, timestamps |
| `feueron_mobile/security.py` | Security headers middleware, login throttling, token helpers |
| `feueron_mobile/feueron/client.py` | `PlaywrightFeueronGateway` (one Chromium, started again when it died; the login) and `PlaywrightFeueronSession` (one context per user: person data, report choices with their cache, the page lock) |
| `feueron_mobile/feueron/api.py` | `api_get()`: feueron's JSON API with the context's cookies; maps statuses and HTML answers to `SessionExpired`/`AccessDenied`/`NotFound`/`FeueronUnavailable`; a dead browser is `SessionExpired` |
| `feueron_mobile/feueron/pages.py` | `FeueronPages`: drives feueron's old form pages in the hidden page (`submit()`, `goto()`, pickers, report grids); `StepFailed`/`StepSkipped` |
| `feueron_mobile/feueron/wizard.py` | `ReportWizard`: enters one report through all of feueron's report pages, with progress and the list of missing parts |
| `feueron_mobile/feueron/selectors.py` | **All** feueron URLs, CSS selectors and API paths. Update this file when feueron changes |
| `feueron_mobile/feueron/persons.py` | Pure logic: umlaut-tolerant search variants, result filtering, JSON → dataclasses |
| `feueron_mobile/feueron/tauglichkeiten.py` | Pure logic for the Tauglichkeiten page: feueron's report CSV → entries, the views and their columns (`VIEWS`, feueron's names per column), state per person and column |
| `feueron_mobile/feueron/berichte.py` | Pure logic for reading Dienstberichte: the search filter (`filter_from`, `search_fields`), feueron's result grid → `ReportRow`s, a report's read pages (label/value pairs, the vehicle table, the people grid) → `ReportView` |
| `feueron_mobile/feueron/ausbildung.py` | Pure logic for the Ausbildungsfortschritt: who is still in training (`in_training`), a person's Ausbildungsmodule → stages with open and done modules; the QS1/QS2 catalogue comes from `ausbildungsmodule.json` |
| `feueron_mobile/feueron/sections.py` | Generic list sections of the person page (`SECTIONS`): title/date/facts extraction, current vs. past, validity summary |
| `feueron_mobile/feueron/dienstbericht/` | Pure logic for reports: `models.py` (the report, its parts, rules per Abteilung), `validation.py` (the form against feueron's choices), `parsing.py` (feueron's wizard pages, pickers, grids and Dienstart/Thema menu). The package re-exports all of it |
| `tools/discover.py` | Attended discovery: visible browser, you log in, records XHR/JSON and snapshots |

The routes only talk to the `FeueronGateway`/`FeueronSession` protocols, so tests swap in `tests/fakes.py`.

### Routes

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/` | Overview of the app's features: the start page after a login and the PWA's `start_url` (the brand links here). Checks that feueron's session lives (`check_alive`; shown anyway when feueron is unreachable); unauthenticated → `/login` |
| GET/POST | `/login?weiter=` | Double-submit CSRF cookie; throttled per IP and username, per IP and per username. `weiter`: the page to go back to after the login (only the app's own pages, `security.login_target`; a query string only for the Tauglichkeiten choice) |
| GET | `/komponenten` | Open-source components with licenses; open without login (linked from the login page) |
| POST | `/logout` | Session CSRF token; also logs out of feueron |
| GET | `/personen?q=&abteilung=&gruppe=&dienststellung=&feuerwehr=` | Full page with the filters (works without JS). A filter works without a name (up to 500 people) |
| GET | `/personen/suche?q=&<filters>` | htmx partial; unauthenticated → `401` + `HX-Redirect` |
| GET | `/personen/{id}` | Person detail: master data, one feueron request (id must be digits) |
| GET | `/personen/{id}/ausbildungsfortschritt?q=` | htmx: the Ausbildungsfortschritt in place of its button (one slow feueron request, `/api/personen/{id}/ausbildungsmodule`); errors stay in the card. Without htmx: the whole person page with it |
| GET | `/personen/{id}/abschnitte?q=` | htmx: partial with the person's list sections (a feueron request each) and their links in the jump bar (`hx-swap-oob`); errors stay on the page (200, "Erneut laden" only when feueron was unreachable). Without htmx (the page's `<noscript>` link): the whole person page with the sections in it |
| GET | `/tauglichkeiten?ansicht=&feuerwehr=` | The Tauglichkeiten page (views `uebersicht`, `atemschutz`, `einweisungen`; Ortsfeuerwehr dropdown); the table follows through htmx. `einweisungen` has one column per vehicle of the chosen Feuerwehr (`feuerwehr_vehicles`, sort key `fzg-<id>`) |
| GET | `/tauglichkeiten/tabelle?ansicht=&feuerwehr=` | htmx: the table (feueron's report, people of the Einsatzabteilung); the answer replaces the address (`HX-Replace-Url`). Without htmx (the `<noscript>` link and the form's button): the whole page with it |
| GET | `/dienstbericht/neu` | Report form; choices come from feueron (cached 10 min per session). With the draft marker cookie (`fm_entwurf=1`, set by `report.js`) a small loading page instead, which sends the draft to `/dienstbericht/entwurf`; `?ohne_entwurf=1` skips it |
| GET | `/dienstbericht/abteilung?abteilung=` | htmx partial: Dienstart/Thema and people of one Abteilung (people via `hx-swap-oob`) |
| GET | `/dienstbericht/weitere?abteilung=&weitere=` | htmx partial: people of another Abteilung to add (appended; carries a hidden `weitere_abteilung`) |
| GET | `/dienstbericht/feuerwehr/personen?fwk=&fuer=&abteilung=` | htmx partial (several Feuerwehren): the people of Abteilung `fuer` in one Feuerwehr, when its group is opened (carries a hidden `geladen` = `<fwk>\|<Abteilung>`; the groups loaded before come along, so nobody is offered twice) |
| GET | `/dienstbericht/feuerwehr/fahrzeuge?fwk=` | htmx partial (several Feuerwehren): one Feuerwehr's vehicles (carries a hidden `fahrzeuge_geladen`) |
| POST | `/dienstbericht` | Session CSRF token + one-time form token; starts entering the report into feueron in the background, redirects to the progress page |
| POST | `/dienstbericht/entwurf` | Session CSRF token; the form again, filled in with a draft kept on the device (sent by `report.js` after a new login). Sends nothing to feueron |
| GET | a POST-only address (`/dienstbericht`, `/dienstbericht/entwurf`, `/logout`) | Opened as a page (reload, old tab): 303 to the form's page (`FORM_PAGES`) or `/`, which leads through the login when needed. Other wrong methods: plain 405 |
| GET | `/dienstbericht/fortschritt` | Progress while the report is entered (htmx polls it every 2 s, `HX-Redirect` when done); afterwards the outcome, or the form again with the error |
| GET | `/dienstberichte?abteilung=&von=&bis=&status=&feuerwehr=&suchen=1` | Search Dienstberichte (read only). Nothing is searched without `suchen`; only values the form offers are taken, `von` is required, at most three years; invalid filters → 422 with the messages. One feueron search (all rows in one answer), newest 200 shown |
| GET | `/dienstberichte/{id}?nr=&am=&<filters>` | One report, read only: fields, Fahrzeuge, Personen, Abschluss (parts that could not be read are named). `id` digits, `nr` `YYYY-N`, `am` the Beginn from the list; the opened report must show both (numbers are unique only per Ortsfeuerwehr), otherwise 404 |
| GET | `/healthz` | 200 while Chromium runs, else 503; then it also starts Chromium again in the background |

## Security model

- **Credentials** go straight into feueron's login form inside the user's own browser context. They are never stored or logged. Playwright errors from the login are re-raised without their exception chain (`from None`), because Playwright's call log of `fill()` contains the typed value, and they are logged without a traceback. Validation errors get a plain `400` instead of FastAPI's default answer, which would echo the rejected input. Do not enable Playwright debug logging (`DEBUG=pw:api`) in production, because it prints form values.
- **Sessions**: a 256-bit random id in a `__Host-` cookie (HttpOnly, Secure, SameSite=Strict, no Max-Age). All state stays on the server. Every login gets a new id, so session fixation isn't possible. Sessions end on idle timeout, on max age, on logout, or **when feueron ends its session**. feueron answers expired requests with HTTP 200 and a page titled `Timeout` (no redirect); `is_logged_out()` detects that page and the login form. An `/api` answer that is not JSON ends the session only when it is that page or the login form (`looks_expired`); a maintenance or proxy error page is `FeueronUnavailable`. Any `FeueronError` a route does not handle gets a plain 502 (403 for `AccessDenied`) instead of a bare 500.
- **Isolation**: one Playwright `BrowserContext` per user (separate cookies and storage), service workers blocked.
- **CSRF**: SameSite=Strict, plus synchronizer tokens on every POST (double-submit cookie for the anonymous login form).
- **XSS**: Jinja autoescaping. The CSP has no `unsafe-inline` or `unsafe-eval`. htmx is vendored with SRI and configured with `allowEval:false`, `allowScriptTags:false` and `selfRequestsOnly:true`.
- **Headers**: CSP, `frame-ancestors 'none'`/XFO, nosniff, `Referrer-Policy: no-referrer`, COOP/CORP, HSTS when secure, and `Cache-Control: no-store` on all non-static responses (pages contain personal data).
- **Brute force / DoS**: input lengths are limited (username ≤ 35 like feueron, search query 2–60 chars, with control characters stripped). Logins are limited in several ways, all reserved *before* the login contacts feueron, so concurrent requests can't slip past them. Each attempt is settled on its own (`LoginThrottle.reserve` returns it): an unreachable feueron gives back exactly that attempt, and a success clears earlier failures of the account (and of the client together with the account) but not other logins for the account that are still running. A success never clears the failures of the client alone: anyone in the organisation could log in with their own account between guesses and reset them. A login keeps its reservations until the sessions it ends (per-account cap) are closed:
  - failed logins per **client and username** (`login_max_attempts`, strict) and per **client** alone (`login_max_attempts_per_client`, loose). Many members share one address (the station's Wi-Fi, carrier NAT): one member's typos lock out only that username there. A client is an IPv4 address or a **/64 network** for IPv6 (one connection usually comes with a whole /64, so single addresses would cost an attacker nothing); IPv4-mapped IPv6 counts as IPv4 (`security.client_key`, `security.pair_key`);
  - failed logins per **username** across all clients (case-insensitive), so rotating addresses doesn't help against one account. The price: whoever knows a username can block that account's logins for one window (`login_window_seconds`); sessions that are already open keep working;
  - **a few logins at a time** per client (`logins_per_client`, 3); the login button is disabled while a login runs (`static/js/busy.js`), so a double tap doesn't leave a session behind whose cookie never arrives;
  - logins in progress have their own cap (`max_pending_logins`, below `max_sessions`): each starts a browser context, and failing logins alone must not take every slot;
  - **sessions per account** (`max_sessions_per_user`): a new login ends that account's oldest session, so one account can't hold every slot. Sessions entering a report go last, and are closed only once the report is done (`SessionStore.limit_user`): stopped half way, the report would stay unfinished in feueron and nobody would see its number.
  - **request bodies** (`security.BodyLimitMiddleware`): 16 KB for `/login`, 512 KB elsewhere, counted while they arrive (also without `Content-Length`); only `application/x-www-form-urlencoded`. Refused before Starlette parses them, which would accept 1 MB per field and spool multipart files to `/tmp`.
  - A request with `X-Forwarded-For` from a peer that is not in `FM_TRUSTED_PROXIES` is logged once per peer (`security.UntrustedProxyWarning`): behind an untrusted proxy all users share its address, and the per-client limits hit everybody.

  There is deliberately no global cap on failed logins: an attacker could use it up on purpose and lock everybody out. A flood of logins from very many addresses can still fill the pending slots for as long as it lasts (users who are logged in are not affected); the README recommends a rate limit on `POST /login` in the reverse proxy as a second layer.
- **Logs**: the uvicorn access log is filtered (`security.DropQueryString`) so query strings, which carry the names searched for, never reach the logs.
- **Dienstbericht (writes to feueron)**: every value is checked against the choices feueron offered (Abteilung, Dienstart/Thema pair, modules, vehicles, people, places); ids are digits only; free text is NFC-normalised, stripped of control characters and length-limited. Values reach feueron's page only as data arguments of `page.evaluate` (`_FORM_JS`), never built into a script; a dropdown value the page does not offer stops the step before anything is sent (only the read-only picker searches skip this check). A one-time token per form stops a double tap or reload from creating the report twice. The session keeps the last 5 open and the last 20 used tokens: a used token gets "Bereits gesendet"; a token too old to be known (more forms opened since) brings the form back with a new token, since nothing was sent. When feueron's answer is unclear, the user is told to check feueron before sending again. The result page shows names (people, missing parts) only after checking that feueron's session lives; if feueron does not answer, it shows the report number and that parts are missing, nothing more. feueron's error text is shown to the user but never logged; logs only say how many parts are missing.
- **Login redirects and drafts**: a page that needs a login sends the user to `/login?weiter=<path>` (the page itself; for htmx requests `HX-Current-URL`; for plain forms the page they belong to, `FORM_PAGES`, since the app sends no Referer). Only the app's own pages are accepted (`login_target`, an allowlist): no open redirect. Query strings only where they hold a choice and never free text: `/tauglichkeiten` keeps `ansicht`, `feuerwehr`, `sort`, `richtung` (each once, `[a-z0-9]{1,20}`); any other query string is dropped, so no search terms (names) get into URLs. The Tauglichkeiten table opened without JavaScript (`/tauglichkeiten/tabelle`) leads back to its page (`TABLE_PAGES`). An unsent report form is kept in the browser's `localStorage` (`report.js`), under an anonymous marker of the account (`draft_owner`, a hash of organisation and username). A fresh form posts it to `/dienstbericht/entwurf` only when the marker matches, so on a shared phone another account never sees it. The server keeps no drafts, and a draft is never sent to feueron without the user pressing "Absenden". A draft remembers its form's one-time report token: the progress and result pages name the token of the report they show, and only that draft is removed (once feueron has the report it must not come back as unsent; newer drafts and other accounts' drafts stay). A draft is marked as sent before its form leaves the phone, so a lost answer cannot make it look unsent; a form that comes back because nothing was saved (errors, a refusal from feueron) clears the mark. While a report's outcome is unclear, the form carries the mark itself (hidden `entwurf_gesendet`), and every restore shows the warning to check feueron first, until the draft is sent with a known outcome or discarded. All drafts go on logout and after 12 hours. While the device keeps a draft, `report.js` sets the cookie `fm_entwurf=1` (path `/dienstbericht`, 12 hours, no personal data): `/dienstbericht/neu` then shows a small loading page instead of the whole form, so the form is built once (one report token) when the draft comes back. If the draft is another account's, the page moves on to the empty form (`?ohne_entwurf=1`).
- **Sessions entering a report** never expire for being idle (nobody may be polling: phone locked, or the session is ending because the account logged in elsewhere), since a report stopped half way stays unfinished in feueron. The maximum session age still applies.
- **Person filters**: feueron filters `/api/personen` itself (`abteilung`, `dienststellung`, `gruppe` as
  exact names, all must match; an Ortsfeuerwehr is the `organisationId` from
  `/api/organisationen-tree`). Every value from a request is checked against feueron's own choice lists
  (`FilterOptions.validate`; loaded once per session and kept 10 minutes like the report choices) before it
  goes to feueron; anything else is dropped. A list the account may not read (403) or feueron no longer
  has (404) hides only its own filter; when feueron is unreachable the page shows no filters (not cached)
  and the name search still works. The filters travel in the links to a person and back
  (`search_qs`), and each search answer replaces the address (`HX-Replace-Url`), so both "Zurück zur Suche"
  and the browser's back button return to the filtered list (the dropdowns have `autocomplete="off"`: the
  browser never restores a filter the page doesn't show); like search terms, they never reach the
  access log. feueron's own "Ort" filter (where people live) and its "Funktion" filter are not offered.
- **Tauglichkeiten page**: one feueron report instead of one request per person. The app POSTs feueron's
  own report request (`S.TAUGLICHKEITEN_REPORT`) to `/api/person-reports` from inside feueron's Personen
  page with `XMLHttpRequest` (`FeueronPages.person_report`, `_POST_JS`, with the page lock, parked on
  `about:blank` afterwards), so CSRFGuard's token goes along like with feueron's own requests; the body is
  a data argument of `page.evaluate`. The script refuses a report over `MAX_REPORT_BYTES` before it
  leaves the browser. Fails closed on dates: only an empty "Bis" is unbefristet; an entry with a date that
  is not dd.mm.yyyy is left out (grey or red, never green), and a report whose dates are mostly unreadable
  is refused as unexpected (`FeueronUnavailable`). Only the view (`VIEW_BY_KEY`) and an Ortsfeuerwehr from feueron's
  tree (`FilterOptions.feuerwehren`) are taken from the request; the Abteilung is always the Einsatzabteilung
  (names from feueron's list, prefix `TAUGLICHKEIT_ABTEILUNGEN`). The Atemschutz view lists only the members of
  the Zug/Gruppe `ATEMSCHUTZ_GRUPPE` (one more `/api/personen` request with `gruppe`, sent only when feueron's
  Gruppen list has it); without it, only people with an Atemschutz entry. The CSV (at most 20 MB, 50,000 rows) is
  read by column name; an unexpected one is `FeueronUnavailable`, an HTML answer is checked for feueron's
  Timeout page. The report has names but no ids: rows are matched to `/api/personen` by folded
  "Nachname, Vorname", and a name two people share is shown as unknown ("?") rather than guessed. Data is
  kept like a person's sections (60 s, `check_alive()` before a cached copy is shown). The tooltips need
  no JavaScript: the text is in the page for screen readers and shown on hover or focus (a tap).
- **Ausbildungsfortschritt**: offered (`PersonSections.in_training`) to current members of the
  Einsatzabteilung who lack a level of the basic training (level 1: QS1 or TM1, level 2: QS2 or TM2, the
  old GA covers both; passed Lehrgänge by short or full name, `ausbildung.py`), decided from the Abteilungen and Ausbildungen answers the sections
  load anyway. Unreadable Ausbildungen mean no button. The modules are loaded only when the button is
  tapped (feueron answers slowly) and kept like the sections. feueron lists only modules with at least
  one Lerneinheit; its status decides what counts as done (an unknown status counts as open), the minutes
  per kind only show what is missing. Each stage shows its done share, `(required - open) / required`
  minutes over its listed modules (an absolviert module counts in full, extra minutes of one kind don't
  make up for another), rounded down and capped at 99 % while a module is open (one may require no
  minutes). With the modules the Ausbildungen are loaded again (fast, in parallel): a QS1/QS2 stage whose
  level the person hasn't passed is never finished, as more of its modules may come (`Stage.unpassed`);
  it stays on top and says so instead of "100 %". Unreadable Ausbildungen count as nothing passed. Only
  finished stages go below and are hidden. For a QS1/QS2 level not passed, the catalogue
  (`feueron/ausbildungsmodule.json`: modules, minutes per kind, totals per module and stage) adds the
  modules nobody entered as not started (`Module.started`), after the started ones, and the stage's
  required minutes are the catalogue's total (plus any entered module it doesn't know). Modules match by
  name. A test checks the file's totals. To update it, record a person with both levels done (`tools/discover.py`)
  and take only names, stages and required minutes from `/api/personen/{id}/ausbildungsmodule`. The button sits in the
  Ausbildungen section; a trainee without Ausbildungen gets that section with only the button
  (`PersonSections.progress_after` says where it goes). Once asked for (without JS: the page with it), the
  overview or its error is shown whatever the sections say. If the modules are refused while the
  Ausbildungen see feueron's session ended, the ended session wins (`SessionExpired`).
- **Person page**: the master data comes first (one request, never cached: it is also the check that
  feueron's session lives); the list sections follow through htmx (`/personen/{id}/abschnitte`,
  12 requests, a few at a time; without JavaScript a `<noscript>` link opens the page with them). The
  sections are kept per session for 60 s and for at most 20 people (`PERSON_CACHE_SECONDS`,
  `PERSON_CACHE_MAX` in `client.py`), so going back and forth from the search list costs 2 requests
  instead of 13. A cached copy is shown only after `check_alive()`, so the app session still ends with
  feueron's. Errors and partly failed sections are not kept. The cached data is personal data: it lives
  only in the session's memory and goes with it.
- **While a report is entered** the job holds the session's page for minutes. Pages that need it (Berichte, the
  Tauglichkeiten table) get `FeueronBusy` at once and say so instead of waiting for the lock.
- **Outcome of a report**: `ReportJob.seen` is set once the user has seen the finished result. Until then
  `/dienstbericht/neu` leads to it, the overview points to it, and another form gets a 409 and keeps its token.
  The same form sent again (its token is the last job's) leads to that job's progress or outcome.
  When feueron's session ends first, any page shows an unseen result once (`last_outcome()`) and the app session
  ends; while the report is still being entered, the request leads to the progress page instead of stopping it.
- **Drafts of two reports**: when a report was not saved, the progress page shows its form again
  (`data-draft-of`: the token it was sent with). Another report's draft on the device is put aside
  (`<key>.danach`) and comes back once the first one is sent or discarded (`report.js`).
- **Chromium or Playwright's helper process dies** (all sessions share them): their sessions end
  (`SessionExpired`), the next login or `/healthz` starts them again (`gateway.recover()`, one attempt at a time).
  With a dead helper `is_connected()` stays true: `browser_gone()` therefore asks the context, and a browser that
  opens no context is dropped. `/healthz` notices a dead helper only after such a login.
- **Only a session's page crashes**: that request is an outage, the next one gets a new page in the same context
  (`_working_page()`); feueron's session goes on.
- **A login that feueron doesn't finish** (expired password: feueron shows a change-password page) raises
  `LoginIncomplete`: a message of its own, and no failed attempt, since feueron took the password. The page itself
  is not recorded yet; anything that is neither the login form nor a session counts.
- **Failed htmx requests** (`static/js/errors.js`): the message and "Erneut versuchen" in place of the old
  content; in the report form only the dropdown goes back to its last value.
- **Static files** are linked with their content hash (`static_url`, `?v=`), so a phone never keeps running an outdated `report.js` or stylesheet from its cache. Asked for with the current hash they are cached for a year (`immutable`); otherwise `no-cache`. Only static files are gzip-compressed: pages carry the CSRF token next to text a user controls, and compressing them would allow BREACH-style guessing of the token.
- **Misc**: OpenAPI and docs endpoints are disabled and the server header is suppressed. API responses are disposed right after parsing, so Playwright doesn't keep personal data in memory for the session's lifetime.
- **Container**: runs as non-root `pwuser`; the compose file makes the filesystem read-only (except a `/tmp` tmpfs, which is also `HOME` for Chromium), drops all Linux capabilities and sets `no-new-privileges`. The base image is pinned by digest.
- **OWASP Top 10 (2021) mapping**: A01 auth on every data route; A02 HTTPS-only cookies and HSTS; A03 autoescaping and no SQL; A04 rate limiting and session caps; A05 strict headers, no debug endpoints; A06 `pip-audit` in CI (weekly too), weekly lock updates and Dependabot, actions pinned to SHAs; A07 throttling per client and per account, session rotation, per-account session cap and timeouts; A08 SRI on vendored JS, image dependencies pinned with hashes and installed as wheels only, the lock update's tools pinned with hashes and run without a write token; A09 failed logins logged by IP, never with credentials, no query strings in access logs; A10 the app only contacts the configured `FEUERON_BASE_URL`.

## Tests

```bash
.venv/bin/python -m pytest -q        # all tests
.venv/bin/bandit -q -r feueron_mobile
.venv/bin/pip-audit --skip-editable
```

- `tests/test_auth.py`, `test_persons.py`, `test_security.py` use the fake gateway.
- `tests/test_playwright_client.py` drives real Chromium against a local imitation of feueron's login page (org selection, failure detection, the `Timeout` expiry page). It is skipped if Chromium is missing.
- `tests/test_dienstbericht_logic.py` covers report validation and the page parsers; `tests/test_reports.py` the report routes (fake gateway); `tests/test_playwright_report.py` drives real Chromium through an imitation of feueron's Dienstbuch wizard (step order, posted fields, km mapping, several Ausbilder/Betreuer, rejected save, failed and skipped steps).

## Docker

Everything Docker-related is in the [`docker/`](docker/) folder:

| File | Purpose |
|---|---|
| `docker-compose.yml` | Runs the app from `ghcr.io/its-marvin/feueron-mobile`, hardened (read-only, no capabilities, `init`, larger `/dev/shm` for Chromium) |
| `docker-compose.build.yml` | Override that builds the image from the checkout instead of pulling it |
| `.env.example` | Template for `.env` (organisation, version, port, proxy) |
| `Dockerfile`, `Dockerfile.dockerignore` | The image, on top of Microsoft's Playwright Python image (Chromium included); built with the repository root as context |
| `requirements-docker.in` | `playwright` pinned to the base image's version (`update-lock.sh compile` sets it) |
| `requirements-docker.txt` | Everything the image installs, pinned with hashes (`pip install --require-hashes`); generated, don't edit by hand |

The image installs only `requirements-docker.txt` and runs the app from `/app`, so a build
installs exactly the reviewed versions. After changing dependencies in `pyproject.toml` or
`requirements-docker.in`, regenerate it **in the base image** (same Python, same platform);
`tests/test_packaging.py` fails while a dependency is missing from it (and
`tests/test_components.py` fails while `components.py` does not list exactly its packages: add
a new one with its license and link):

```bash
.github/scripts/update-lock.sh compile            # only what the changed inputs need
.github/scripts/update-lock.sh compile --upgrade  # the newest allowed versions
```

The script runs pip-compile in the base image the Dockerfile pins, with the tools from
`.github/pip-tools.txt` (pip-tools and setuptools, pinned with hashes; `--no-build-isolation`, so
no build backend is fetched unpinned) and wheels only (`--only-binary :all:`, so no package's
`setup.py` runs; the lock carries that option, so the image build installs wheels only too). The
checkout is mounted read-only and only the generated files are copied back. It also sets `playwright`
in `requirements-docker.in` to the base image's version.

```bash
cd docker
cp .env.example .env      # set FEUERON_ORGANISATION
docker compose up -d                                                         # pulled image
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build   # or build locally
```

Without Compose: `docker build -f docker/Dockerfile .` from the repository root; run it with
`--init --shm-size=512m --stop-timeout=30`. The app must stay a single process (sessions and browser contexts live in
memory), so don't scale it to several replicas without sticky sessions.

**Stopping**: uvicorn waits at most 5 s for running requests (`SHUTDOWN_REQUESTS_SECONDS`), then every
session is ended at once (`SessionStore.close_all()`): a running report is stopped (up to 10 s) and the
user is logged out of feueron (up to 5 s). Compose gives the container 30 s (`stop_grace_period`;
Docker's default of 10 s would kill it before the feueron logouts).

## Continuous integration

`.github/workflows/tests.yml` runs on every push to any branch, weekly, and before a release image
is published: pytest on Python 3.12 and 3.13 (with Chromium for the Playwright tests; coverage must
stay at 95 % or more), bandit, ruff, mypy, and `pip-audit` over the image's pinned requirements. Those
test jobs take the newest versions `pyproject.toml` allows, as an early warning. A further job tests
exactly what the image ships: `docker/requirements-docker.txt` (hashes checked) on the image's Python
3.12, with the test tools held to the same pins. Dependabot (`.github/dependabot.yml`) opens weekly update
PRs for the base image and the actions (pinned to commit SHAs). When it proposes a new base image,
start the workflow "Docker dependencies" by hand on Dependabot's branch (Actions → Docker dependencies
→ Run workflow): it sets `playwright` in `requirements-docker.in` to the new image's version,
regenerates the lock in that image and commits both to the branch. `tests/test_packaging.py` fails
until both match.

Python packages are not Dependabot's: it compiled `requirements-docker.txt` without `pyproject.toml` and
dropped the app's dependencies. Instead `.github/workflows/lock.yml` (weekly, or by hand) regenerates the
lock with `--upgrade` in the base image (`.github/scripts/update-lock.sh`), the tools in
`.github/pip-tools.txt` included; a new version of them is used only once that PR is merged. The
workflow has two jobs, so that code from PyPI never runs next to a token that can write: `compile` runs pip-tools with
read-only permissions and no stored credentials and hands over only the generated files (an
artifact); `propose` runs only git and gh. When something changed, `propose` pushes the branch
`deps/lock-update` and opens a PR. It does not force-push over commits on that branch that it didn't
make (a code change a new version needs, for example); it skips that week with a warning instead.
Where Actions may not open PRs (Settings → Actions → General → Workflow permissions → "Allow GitHub Actions to create and approve pull requests"), it opens an issue with a
link to open the PR instead. Either way it starts Tests and Docker image on the branch by
`workflow_dispatch`: a push or a PR made with the workflow's own token starts no workflow, and the
image build (the lock installed with hashes in the real base image) is the check that matters most
for such a PR. The dispatched runs show up as checks on the PR.

`.github/workflows/htmx.yml` checks the vendored htmx, which Dependabot and pip-audit don't see
(`.github/scripts/check-htmx.sh`): weekly it fails when a newer htmx 2.x is out, and on every change
to the file or `base.html` it checks that the SRI hash in `base.html` matches the file. To update
htmx: download `htmx.min.js` of the new version from the release, replace
`feueron_mobile/static/js/htmx.min.js`, and put its hash into the `integrity` attribute in
`base.html` (`echo "sha384-$(openssl dgst -sha384 -binary feueron_mobile/static/js/htmx.min.js | openssl base64 -A)"`).
Read the release notes first; a new major version (htmx 4) needs a review of what changed.

`.github/workflows/docker.yml` builds the image for pull requests without publishing it: amd64
only and without the GitHub Actions cache, so the check stays quick (arm64 is emulated, and
restoring the large Playwright base layers from the cache was slower than pulling them and timed
out). Releases build amd64 and arm64 and cache only the layers built here (`mode=min`). An image is published only when a **GitHub release** is published, and only if its
tag is a semantic version (`v1.2.3`) on a commit on `main`. The tests run first, then `:1.2.3` is
pushed to GHCR. Afterwards, one run at a time, `.github/scripts/update-image-aliases.sh` points every
`:X.Y` and `:X` at the newest stable release in its line, and `:latest` at the release GitHub marks
as latest.

## Dienstbericht: how the wizard is driven

feueron's Dienstbuch is an old server-rendered wizard, not part of the JSON API. Each page is one form; feueron's
buttons set the hidden field `submitName` and submit it. A session-wide CSRF token (OWASP CSRFGuard) is put into
the forms by feueron's JavaScript, so the app opens each page in the user's hidden page, sets fields by name and
submits (`FeueronPages.submit()` in `pages.py`; the steps are in `wizard.py`). After each step it checks that feueron landed on the expected page.

| Step | Page | `submitName` | Fields |
| --- | --- | --- | --- |
| open | `modul-switch.do?modul=ea-standard-DBU` | (`ea-new` if feueron reopens the last report) | |
| Abteilung | `ea-standard-new.do` | `dbuAbteilung` | `dbuAbteilung` |
| Ort | `ea-standard-new.do` | `search-selection` | `adressIdLandDbu` (feueron fills the address) |
| save | `ea-standard-new.do` → Main | `save` | `eaVDat/eaBDat.date/time`, `dbuDienstart`, `dbuThema`, `dbuArt`, `dbuBemerkung` (= Kurzbericht), `db1Ei*` |
| edit | `ea-standard-Dbu-Main.do` | `ea-edit-start` | |
| Fahrzeuge | Main → `…-Fzg.do` | `fzg`, `search-selection`, `manns` | `selectionIds`, `fl[i].gefKm` |
| Personen (no modules) | `…-Manns.do` | `search-selection` | `selectionIds`, `selectedTaetigkeit=T` |
| Ausbilder / Betreuer (each, no modules) | `…-Manns.do?action=select&id=<entry>` | `change`, `ausbilderTaetigkeit`, `save` | `ausbilderTaetigkeit=A` or `B`, `dauerVorNachbereitung` (hh:mm) |
| each module (Einsatzabteilung) | `…-Manns.do` | `search-selection`, then per new entry: `change`, `save` | see below |
| Abschluss | `…-Abschluss.do` | `ea-edit-end` | `absVerlauf`, `absBemerk`, `verfasser` |

**Ausbildungsmodule** (verified 2026-12-14 in an attended session) are not set on the first page but on each
person entry: one entry per person and module, each with its own times. Adding people (`search-selection`)
ignores any module or times sent along, so for each module the app adds every person once more, finds the new
entries in the Personen grid (JSON from `…-Manns.do?submitName=listdata.data`, fields `id`, `person`,
`funktion`, `lerneinheiten`, `zeiten`, `dauerVorNachbereitung`) and edits each of them: `zeitHerkunft=frei`,
`einsVDat`/`einsBDat` (the module's slot; the report's time is split evenly), `selectedPersonAusbildungsmodulId`,
`selectedPersonLerneinheitArt`, `selectedPersonAusbildungsleiterId` (the first Ausbilder's entry in the same
module; an Ausbilder's own entry for themselves), `ausbilderTaetigkeit` and the Ausbilder's share of their
Vor-/Nachbereitungszeit. feueron's own page reloads after `zeitHerkunft`, `ausbilderTaetigkeit` and the module;
the app first tries the short way (`change` + one `save` with every field), then reads the grid and repeats the
full sequence for entries that don't show the module, slot, role and time yet. Entries that still fail are
listed as missing ("Modul 2 von 3: Name"). The first page's Lerneinheit (`selectedAusbildungsmodulId`,
`selectedPersonIdAusbilderLerneinheit`) is no longer used.

**Tauglichkeit für alle** (verified 2026-12-15 in an attended session): the Personen page's bulk change
"Erlangte Tauglichkeit": `doit` with `selectedFunction=erlangteTauglichkeiten`,
`selectedMenuTauglichkeitIdListEdit=<id>`, `tauglichkeitVoraussetzungenStatusListEdit=ERFUELLT` and the ticked
entries in `recordListModel.selectedItems`. The grid then lists it as `erlangteTauglichkeit` (feueron's label).
An entry holds one Tauglichkeit. The app picks one entry per person (the oldest: with modules, the first
module's), reads feueron's label from the page's dropdown, sends the bulk change, and checks in the grid that each
entry shows the Tauglichkeit and that nothing else of the entry changed (the bulk form also carries Tätigkeit,
Modul and other fields; that they are ignored for this function is not verified for Ausbilder entries). Which
Tauglichkeiten the form offers is configured (`FM_TAUGLICHKEITEN`, id and label): feueron's list exists only on
the Personen page of a saved report, not before the form is shown. An id feueron does not offer skips the part
(listed as missing; the rest of the report goes on).

**Tauglichkeit of one person** (AGT Übung, G26.3, AGT Strecke, Einweisungsfahrt; verified 2026-12-15 in an attended session
for AGT Übung): extra values in the person's Rolle dropdown (`PERSON_TAUGLICHKEITEN`, Einsatzabteilung only;
the feueron ids are in code, unlike the configured `FM_TAUGLICHKEITEN`: another organisation whose feueron uses other
ids would need them configurable too);
such a person is Teilnehmer, and the time field holds the minutes under breathing apparatus. On the person's
first entry: `change`, choose `selectedMenuTauglichkeitIdSingleEdit` (feueron reloads), `save` with
`tauglichkeitVoraussetzungenStatusSingleEdit=ERFUELLT`. For AGT Übung and AGT Strecke the entry is opened again
and saved with `unterAs=true`; feueron then lists it on the report's Atemschutz page (`ea-standard-Dbu-As.do`,
`as` from the Personen page, `manns` back) without Tätigkeit and minutes. There the app opens that entry and
saves `einsUaMin`, `tatigkeit` ("Einsatzübung unter Atemschutz" / "jährliche Belastungsübung (AS-ÜS)") and
`tauglichkeitVoraussetzungenStatus=ERFUELLT`; date and time come preset. Both grids are checked afterwards
(Personen: `erlangteTauglichkeit`, `unterAs` = "Ja", nothing else changed; Atemschutz: `einsUaMin`, `tatigkeit`).
People with the same name are skipped (entries only carry the name). G26.3 and Einweisungsfahrt have no Atemschutz entry. AGT Strecke's
Tätigkeit was chosen in the session, not saved; it follows AGT Übung as the owner described.

Entering a report takes one page load per step: with modules, about 3 per person and module (5 on the long
way). It runs as a background task (`ReportJob` in `sessions.py`, one per session) that reports its progress;
the phone polls `/dienstbericht/fortschritt`, so no request waits longer than a reverse proxy allows.
The job check is repeated right before the form token is used, with no `await` in between, so two forms
can't start two jobs. The finished result (it holds names) is shown only after `check_alive`. Ending a
session (logout, eviction, timeout) cancels a running job and waits at most `JOB_STOP_SECONDS` for it.
An entry counts as done only when the grid shows "<Modul>: <Art>" exactly (case aside).

Nothing exists in feueron before `save` succeeds (`ReportNotSaved`). After that a failed step ends with a
`ReportResult` listing the missing parts, and the app tries `ea-edit-end` so the report is not left in edit mode.
An Ausbilder/Betreuer whose name matches no or several entries ("Nachname, Vorname") is skipped before anything
is sent (`StepSkipped`); the remaining steps still run and the person is listed as missing.
An HTTP error answer counts as an unclear outcome (`StepFailed(uncertain=True)`): on `save` the user is told to
check feueron before sending again. A refused `save` shows the new-report form again; any other page counts as
unclear too. Seen live: feueron saved and answered with "Interner Fehler (Servlet/JSP)" (same URL, no form). The app then opens the
Dienstbuch again (`DBU_START` shows the report used last) and goes on only when that page shows the draft's
Abteilung, Beginn, Ende, Dienstart and Thema, each compared in full (`shows_report`), and a Berichtsnummer not
seen before: neither the report read last (`FeueronPages.last_read`) nor the one feueron had reopened before the
new form (`open_new_report()`). Otherwise the outcome is unclear and nothing is written.
What feueron keeps is read back: the km (the Fahrzeuge page opened again), role and Vor-/Nachbereitungszeit of
Ausbilder and Betreuer (the Personen grid), and the texts of the Abschluss page after saving. What doesn't show
is listed as missing ("Kilometer <Fahrzeug>", the person, "Abschluss: Kurzbericht"). How feueron shows km and
the Abschluss page after saving is not recorded yet, so a false "missing" is possible.
`FM_HEADLESS=false` (development only) shows the hidden browser. `FM_DEBUG_DIR` (development only) keeps a copy of
every page where a step went wrong. After `save`, browser errors and the end of feueron's session also return
the report number with the missing parts; if feueron's session ended, the app session ends too, after the
result was shown. The form token stays valid through validation errors and is checked before validation.
Choices come from the same pages and from feueron's pickers (`simple-*-search.do`: search form, then JSON from
`?submitName=listdata.data`) and the Dienstart/Thema popup `kombimenu.do`, which depends on the Abteilung.
People come from the person picker filtered by `abt` (Abteilung) or, for JF/KF's Ausbilder and Betreuer, by
`gruppe` (Zug/Gruppe "JFW und Betreuer/innen" / "KFW und Betreuer/innen").
A picker searches one Feuerwehr, its form's hidden `fwk` (preset from the report's). For a login with
Ortsfeuerwehren below it (a Samtgemeinde) that is its own unit, without vehicles or people. The report
choices therefore also read the pickers' Feuerwehr chooser (`fwkedit.do`, a tree; nodes with `*` in their
fwk stand for all below and are left out). More than one Feuerwehr (`ReportOptions.per_feuerwehr`): the form
shows one folded `<details>` per Feuerwehr for vehicles and for people (per Abteilung, also for added
Abteilungen), loaded when opened (`hx-trigger="toggle from:closest details"`; a loaded group replaces the
trigger, and a lost answer is tried again on the next opening). Groups load one after the other
(`hx-sync="closest section:queue all"`): a request collects the groups loaded before it when it starts, so
nobody gets two rows (and two role fields) when two groups are opened quickly. The search is sent with
that Feuerwehr's fwk as the chooser sets it (`report_members`, `report_vehicles`, `report_gruppe(…, fwk)`;
only a fwk the chooser offered). The loaded groups go along with the form (`geladen`,
`fahrzeuge_geladen`), so a draft or a corrected form has them again and the report is checked against
them. One Feuerwehr (an Ortsfeuerwehr login: its chooser lists only itself, checked by the owner): the form
as before. A chooser feueron doesn't answer is an error, not "one Feuerwehr", and is not cached. JF/KF's
staff group is then searched per Feuerwehr only. The form may carry hundreds of people (two fields each),
so the report routes read up to `FORM_FIELDS_MAX` fields; the body limit stays. The wizard adds vehicles
and people by id, whatever their Feuerwehr (feueron took a person and a vehicle of an Ortsfeuerwehr on a
Samtgemeinde report, 2026-12-22).

## Verified against real feueron

feueron has no public API and changes without notice, so it matters what has been seen working in real
feueron (attended sessions, owner's account) and what is only assumed (`UNVERIFIED` in
`feueron/selectors.py`; the open points are in ROADMAP.md).

- Login, logout and the expiry page (`Timeout`); the internal JSON API (`/api/personen`,
  `/api/personen/{id}/stammdaten`, `/api/context-info`) (2026-12-13)
- Person search (also by first name) and the person page with every tab the account can see
- Dienstbericht for the Einsatzabteilung, including a report with two Ausbildungsmodule (2026-12-14)
- The person list's filters on `/api/personen` and their choice lists (2026-12-17)
- The report "Tauglichkeiten Übersicht" (`/api/person-reports`, CSV, one Ortsfeuerwehr's Einsatzabteilung) and the
  names of the Atemschutz and Motorkettensäge Tauglichkeiten in it (2026-12-18); requested by feueron's
  own page there. The app's request from inside that page (`person_report`) is not yet tried live
- A dropdown value feueron does not offer: feueron saved and then crashed, hence `strict` in
  `FeueronPages.submit()`
- Tauglichkeit für alle, and AGT Übung as a person's own Tauglichkeit (2026-12-15)
- A person's Ausbildungsmodule (`/api/personen/{id}/ausbildungsmodule`) and QS1's name in the Ausbildungen
  ("Qualifikationsstufe Einsatzfähigkeit", `QS1`) (2026-12-21)
- The pickers' Feuerwehr chooser (`fwkedit.do`) and searching an Ortsfeuerwehr with a Samtgemeinde login
  (2026-12-22)
- The Dienstbericht search (`ea-standard-search`, tab Dienstbuch, its fields and the grid JSON with all rows
  at once), opening a report (`?action=select&id=`) and reading Dbu-Main, Dbu-Fzg and Dbu-Manns, reached
  with feueron's tabs (the page's form with submitName `fzg`/`manns`, as its read-only view does; a plain
  GET of those pages showed them empty); the
  person entry's field "Auflagen Stichwort" of a Tauglichkeit (text, at most 80 characters), and that the
  organisation tree's `legacyFwk` is the pickers' Feuerwehr code (2026-12-23)

## Adding a feueron feature

1. Run `tools/discover.py` (`--auto` snapshots every page, popups included, and saves the HTML of every page feueron sends), log in, click through the feature, and take snapshots (`s`). Prefer the XHR/JSON endpoints that show up in `requests.jsonl` over DOM scraping. Bodies of all write requests (POST/PUT/…) except the login are recorded too.
2. Put URLs and selectors into `feueron/selectors.py`.
3. Add a method to `FeueronSession` (protocol and Playwright implementation, holding `self._lock`) and to `tests/fakes.py`.
4. Add a route and template, with tests.
5. Delete `.discovery/` afterwards. It contains personal data.
