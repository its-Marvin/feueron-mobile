# Development

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
cp .env.example .env   # edit FEUERON_ORGANISATION
set -a; . ./.env; set +a
FM_COOKIE_SECURE=false .venv/bin/python -m feueron_mobile   # http://127.0.0.1:8000
```

## Architecture

```
browser ──HTTPS──► FastAPI (Jinja + htmx) ──► SessionStore ──► FeueronSession ──Playwright──► feueron.de
                                                 (memory)      (1 BrowserContext per user)
                                                               login: HTML form
                                                               data:  feueron's internal /api/* JSON
```

| Module | Role |
| --- | --- |
| `feueron_mobile/app.py` | App factory `create_app(settings, gateway)`, routes, error mapping |
| `feueron_mobile/sessions.py` | In-memory sessions: opaque id → feueron context, CSRF token, timestamps |
| `feueron_mobile/security.py` | Security headers middleware, login throttling, token helpers |
| `feueron_mobile/feueron/client.py` | `PlaywrightFeueronGateway` (one Chromium) and `PlaywrightFeueronSession` (one context per user) |
| `feueron_mobile/feueron/selectors.py` | **All** feueron URLs, CSS selectors and API paths. Update this file when feueron changes |
| `feueron_mobile/feueron/persons.py` | Pure logic: umlaut-tolerant search variants, result filtering, JSON → dataclasses |
| `feueron_mobile/feueron/sections.py` | Generic list sections of the person page (`SECTIONS`): title/date/facts extraction, current vs. past, validity summary |
| `tools/discover.py` | Attended discovery: visible browser, you log in, records XHR/JSON and snapshots |

The routes only talk to the `FeueronGateway`/`FeueronSession` protocols, so tests swap in `tests/fakes.py`.

### Routes

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/` | Redirects to `/personen` or `/login` |
| GET/POST | `/login` | Double-submit CSRF cookie; throttled per IP |
| POST | `/logout` | Session CSRF token; also logs out of feueron |
| GET | `/personen?q=` | Full page (works without JS) |
| GET | `/personen/suche?q=` | htmx partial; unauthenticated → `401` + `HX-Redirect` |
| GET | `/personen/{id}` | Person detail (id must be digits) |
| GET | `/healthz` | Liveness |

## Security model

- **Credentials** go straight into feueron's login form inside the user's own browser context. They are never stored or logged. Do not enable Playwright debug logging (`DEBUG=pw:api`) in production, because it prints form values.
- **Sessions**: a 256-bit random id in a `__Host-` cookie (HttpOnly, Secure, SameSite=Strict, no Max-Age). All state stays on the server. Every login gets a new id, so session fixation isn't possible. Sessions end on idle timeout, on max age, on logout, or **when feueron ends its session**. feueron answers expired requests with HTTP 200 and a page titled `Timeout` (no redirect); `is_logged_out()` detects that page and the login form.
- **Isolation**: one Playwright `BrowserContext` per user (separate cookies and storage), service workers blocked.
- **CSRF**: SameSite=Strict, plus synchronizer tokens on every POST (double-submit cookie for the anonymous login form).
- **XSS**: Jinja autoescaping. The CSP has no `unsafe-inline` or `unsafe-eval`. htmx is vendored with SRI and configured with `allowEval:false`, `allowScriptTags:false` and `selfRequestsOnly:true`.
- **Headers**: CSP, `frame-ancestors 'none'`/XFO, nosniff, `Referrer-Policy: no-referrer`, COOP/CORP, HSTS when secure, and `Cache-Control: no-store` on all non-static responses (pages contain personal data).
- **Brute force / DoS**: failed logins are throttled per IP, there's a cap on concurrent sessions, and input lengths are limited (username ≤ 35 like feueron, search query 2–60 chars, with control characters stripped).
- **Misc**: OpenAPI and docs endpoints are disabled, the server header is suppressed, and the Docker container runs as non-root `pwuser`.
- **OWASP Top 10 (2021) mapping**: A01 auth on every data route; A02 HTTPS-only cookies and HSTS; A03 autoescaping and no SQL; A04 rate limiting and session caps; A05 strict headers, no debug endpoints; A06 `pip-audit` in CI; A07 throttling, session rotation and timeouts; A08 SRI on vendored JS; A09 failed logins logged by IP, never with credentials; A10 the app only contacts the configured `FEUERON_BASE_URL`.

## Tests

```bash
.venv/bin/python -m pytest -q        # all tests
.venv/bin/bandit -q -r feueron_mobile
.venv/bin/pip-audit --skip-editable
```

- `tests/test_auth.py`, `test_persons.py`, `test_security.py` use the fake gateway.
- `tests/test_playwright_client.py` drives real Chromium against a local imitation of feueron's login page (org selection, failure detection, the `Timeout` expiry page). It is skipped if Chromium is missing.

CI (`.github/workflows/ci.yml`) runs the tests, bandit and pip-audit.

## Adding a feueron feature

1. Run `tools/discover.py`, log in, click through the feature, and take snapshots (`s`). Prefer the XHR/JSON endpoints that show up in `requests.jsonl` over DOM scraping.
2. Put URLs and selectors into `feueron/selectors.py`.
3. Add a method to `FeueronSession` (protocol and Playwright implementation, holding `self._lock`) and to `tests/fakes.py`.
4. Add a route and template, with tests.
5. Delete `.discovery/` afterwards. It contains personal data.
