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

- **Credentials** go straight into feueron's login form inside the user's own browser context. They are never stored or logged. Playwright errors from the login are re-raised without their exception chain (`from None`), because Playwright's call log of `fill()` contains the typed value, and they are logged without a traceback. Validation errors get a plain `400` instead of FastAPI's default answer, which would echo the rejected input. Do not enable Playwright debug logging (`DEBUG=pw:api`) in production, because it prints form values.
- **Sessions**: a 256-bit random id in a `__Host-` cookie (HttpOnly, Secure, SameSite=Strict, no Max-Age). All state stays on the server. Every login gets a new id, so session fixation isn't possible. Sessions end on idle timeout, on max age, on logout, or **when feueron ends its session**. feueron answers expired requests with HTTP 200 and a page titled `Timeout` (no redirect); `is_logged_out()` detects that page and the login form.
- **Isolation**: one Playwright `BrowserContext` per user (separate cookies and storage), service workers blocked.
- **CSRF**: SameSite=Strict, plus synchronizer tokens on every POST (double-submit cookie for the anonymous login form).
- **XSS**: Jinja autoescaping. The CSP has no `unsafe-inline` or `unsafe-eval`. htmx is vendored with SRI and configured with `allowEval:false`, `allowScriptTags:false` and `selfRequestsOnly:true`.
- **Headers**: CSP, `frame-ancestors 'none'`/XFO, nosniff, `Referrer-Policy: no-referrer`, COOP/CORP, HSTS when secure, and `Cache-Control: no-store` on all non-static responses (pages contain personal data).
- **Brute force / DoS**: failed logins are throttled per IP, there's a cap on concurrent sessions, and input lengths are limited. A login reserves its throttle attempt and its session slot *before* it contacts feueron, so concurrent requests can neither guess more passwords than allowed nor start more browser contexts than the cap (an unreachable feueron gives the attempt back) (username ≤ 35 like feueron, search query 2–60 chars, with control characters stripped).
- **Misc**: OpenAPI and docs endpoints are disabled and the server header is suppressed. API responses are disposed right after parsing, so Playwright doesn't keep personal data in memory for the session's lifetime.
- **Container**: runs as non-root `pwuser`; the compose file makes the filesystem read-only (except a `/tmp` tmpfs, which is also `HOME` for Chromium), drops all Linux capabilities and sets `no-new-privileges`. The base image is pinned by digest.
- **OWASP Top 10 (2021) mapping**: A01 auth on every data route; A02 HTTPS-only cookies and HSTS; A03 autoescaping and no SQL; A04 rate limiting and session caps; A05 strict headers, no debug endpoints; A06 `pip-audit` in CI (weekly too), Dependabot, actions pinned to SHAs; A07 throttling, session rotation and timeouts; A08 SRI on vendored JS; A09 failed logins logged by IP, never with credentials; A10 the app only contacts the configured `FEUERON_BASE_URL`.

## Tests

```bash
.venv/bin/python -m pytest -q        # all tests
.venv/bin/bandit -q -r feueron_mobile
.venv/bin/pip-audit --skip-editable
```

- `tests/test_auth.py`, `test_persons.py`, `test_security.py` use the fake gateway.
- `tests/test_playwright_client.py` drives real Chromium against a local imitation of feueron's login page (org selection, failure detection, the `Timeout` expiry page). It is skipped if Chromium is missing.

## Docker

Everything Docker-related is in the [`docker/`](docker/) folder:

| File | Purpose |
|---|---|
| `docker-compose.yml` | Runs the app from `ghcr.io/its-marvin/feueron-mobile`, hardened (read-only, no capabilities, `init`, larger `/dev/shm` for Chromium) |
| `docker-compose.build.yml` | Override that builds the image from the checkout instead of pulling it |
| `.env.example` | Template for `.env` (organisation, version, port, proxy) |
| `Dockerfile`, `Dockerfile.dockerignore` | The image, on top of Microsoft's Playwright Python image (Chromium included); built with the repository root as context |
| `requirements-docker.txt` | `playwright` pinned to the base image's version; bump both together |

```bash
cd docker
cp .env.example .env      # set FEUERON_ORGANISATION
docker compose up -d                                                         # pulled image
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build   # or build locally
```

Without Compose: `docker build -f docker/Dockerfile .` from the repository root; run it with
`--init --shm-size=512m`. The app must stay a single process (sessions and browser contexts live in
memory), so don't scale it to several replicas without sticky sessions.

## Continuous integration

`.github/workflows/tests.yml` runs on every push to any branch, weekly, and before a release image
is published: pytest on Python 3.12 and 3.13 (with Chromium for the Playwright tests), bandit, and
`pip-audit` over what the image installs. Dependabot (`.github/dependabot.yml`) opens weekly update
PRs for Python packages, the base image and the actions (pinned to commit SHAs). `playwright` is
excluded: it has to move together with the base image tag.

`.github/workflows/docker.yml` builds the image for pull requests without publishing it: amd64
only and without the GitHub Actions cache, so the check stays quick (arm64 is emulated, and
restoring the large Playwright base layers from the cache was slower than pulling them and timed
out). Releases build amd64 and arm64 and cache only the layers built here (`mode=min`). An image is published only when a **GitHub release** is published, and only if its
tag is a semantic version (`v1.2.3`) on a commit on `main`. The tests run first, then `:1.2.3` is
pushed to GHCR. Afterwards, one run at a time, `.github/scripts/update-image-aliases.sh` points every
`:X.Y` and `:X` at the newest stable release in its line, and `:latest` at the release GitHub marks
as latest.

## Adding a feueron feature

1. Run `tools/discover.py`, log in, click through the feature, and take snapshots (`s`). Prefer the XHR/JSON endpoints that show up in `requests.jsonl` over DOM scraping.
2. Put URLs and selectors into `feueron/selectors.py`.
3. Add a method to `FeueronSession` (protocol and Playwright implementation, holding `self._lock`) and to `tests/fakes.py`.
4. Add a route and template, with tests.
5. Delete `.discovery/` afterwards. It contains personal data.
