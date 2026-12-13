import re

import pytest
from fastapi.testclient import TestClient

from feueron_mobile.app import create_app
from feueron_mobile.config import Settings

from .fakes import GOOD_PASS, GOOD_USER, FakeGateway

SESSION_COOKIE = "__Host-fm_session"


@pytest.fixture
def settings():
    return Settings(feueron_organisation="Musterstadt, FF", max_sessions=3)


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def client(settings, gateway):
    app = create_app(settings, gateway)
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as c:
        yield c


def csrf_from(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "no csrf token in page"
    return m.group(1)


def login(client, username=GOOD_USER, password=GOOD_PASS):
    page = client.get("/login")
    return client.post("/login", data={
        "username": username, "password": password, "csrf_token": csrf_from(page.text),
    })
