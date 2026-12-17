"""The page of open-source components (/komponenten)."""
import re
from pathlib import Path

from feueron_mobile import __version__
from feueron_mobile.components import PYTHON_PACKAGES, SOURCE_URL, components, htmx_version

from .conftest import login

PINNED = Path(__file__).parent.parent / "docker" / "requirements-docker.txt"
SPDX = re.compile(r"[A-Za-z0-9.\-]+( (AND|OR) [A-Za-z0-9.\-]+)*")


def test_the_list_names_exactly_the_packages_the_image_installs():
    pinned = {m.group(1).lower() for m in re.finditer(r"^([A-Za-z0-9_.\-]+)==", PINNED.read_text(), re.M)}
    listed = [name for name, *_ in PYTHON_PACKAGES]
    assert len(listed) == len(set(listed))
    assert set(listed) == pinned, "update feueron_mobile/components.py with docker/requirements-docker.txt"


def test_every_component_has_a_license_and_a_https_link():
    for group in components():
        for c in group.components:
            assert SPDX.fullmatch(c.license), c
            assert c.url.startswith("https://"), c


def test_versions_come_from_what_is_installed():
    by_name = {c.name: c for g in components() for c in g.components}
    assert by_name["fastapi"].version and by_name["jinja2"].version
    assert by_name["htmx"].version == htmx_version() and re.fullmatch(r"2\.\d+\.\d+", htmx_version())


def test_page_is_open_without_login_and_linked_from_the_login_page(client):
    assert 'href="/komponenten"' in client.get("/login").text
    r = client.get("/komponenten")
    assert r.status_code == 200
    assert "htmx" in r.text and "fastapi" in r.text and "0BSD" in r.text
    assert f"feueron mobil {__version__}" in r.text and SOURCE_URL in r.text
    assert 'href="/login"' in r.text and "Abmelden" not in r.text


def test_page_shows_the_navigation_when_logged_in(client):
    login(client)
    r = client.get("/komponenten")
    assert r.status_code == 200 and "Abmelden" in r.text and 'href="/login"' not in r.text
