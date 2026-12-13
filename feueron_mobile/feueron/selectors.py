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
#: Master data incl. current rank, functions, departments, contact details, address.
API_PERSON_STAMMDATEN = "/api/personen/{id}/stammdaten"
#: One list per person tab; the endpoint names are in feueron/sections.py.
API_PERSON_SECTION = "/api/personen/{id}/{endpoint}"
#: Parallel API requests per person page (be gentle with feueron).
API_PARALLEL = 6
