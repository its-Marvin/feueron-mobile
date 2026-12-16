import re
import socket
import threading
import time

import pytest
import uvicorn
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


@pytest.fixture
def served():
    """The app with the fake gateway on a local port, for tests in a real browser."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    gateway = FakeGateway()
    settings = Settings(feueron_organisation="Musterstadt, FF", cookie_secure=False)
    server = uvicorn.Server(uvicorn.Config(create_app(settings, gateway), host="127.0.0.1",
                                           port=port, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", gateway
    server.should_exit = True
    thread.join(5)
