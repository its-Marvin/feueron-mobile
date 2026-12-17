"""The open-source components the app is built on, for the page /komponenten.

Licenses and links are listed here (package metadata is not uniform); versions are read from
what is installed. tests/test_components.py checks that the Python packages are exactly the
ones the Docker image installs (docker/requirements-docker.txt).
"""
from __future__ import annotations

import platform
import re
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

HTMX_FILE = Path(__file__).parent / "static" / "js" / "htmx.min.js"
SOURCE_URL = "https://github.com/its-Marvin/feueron-mobile"


@dataclass(frozen=True)
class Component:
    name: str
    license: str  # SPDX expression
    url: str
    purpose: str = ""
    version: str = ""


@dataclass(frozen=True)
class Group:
    title: str
    components: tuple[Component, ...]
    note: str = ""


#: Python packages: (distribution name, SPDX license, project URL, purpose).
PYTHON_PACKAGES: tuple[tuple[str, str, str, str], ...] = (
    ("fastapi", "MIT", "https://github.com/fastapi/fastapi", "Web-Framework"),
    ("starlette", "BSD-3-Clause", "https://github.com/Kludex/starlette", "Web-Grundlage von FastAPI"),
    ("uvicorn", "BSD-3-Clause", "https://github.com/Kludex/uvicorn", "Webserver"),
    ("jinja2", "BSD-3-Clause", "https://github.com/pallets/jinja", "Seitenvorlagen"),
    ("markupsafe", "BSD-3-Clause", "https://github.com/pallets/markupsafe", "sichere Ausgabe in Vorlagen"),
    ("playwright", "Apache-2.0", "https://github.com/microsoft/playwright-python", "steuert Chromium"),
    ("python-multipart", "Apache-2.0", "https://github.com/Kludex/python-multipart", "Formulare"),
    ("pydantic", "MIT", "https://github.com/pydantic/pydantic", "Datenprüfung"),
    ("pydantic-core", "MIT", "https://github.com/pydantic/pydantic", "Datenprüfung"),
    ("annotated-doc", "MIT", "https://github.com/fastapi/annotated-doc", ""),
    ("annotated-types", "MIT", "https://github.com/annotated-types/annotated-types", ""),
    ("anyio", "MIT", "https://github.com/agronholm/anyio", ""),
    ("click", "BSD-3-Clause", "https://github.com/pallets/click", ""),
    ("greenlet", "MIT AND PSF-2.0", "https://github.com/python-greenlet/greenlet", ""),
    ("h11", "MIT", "https://github.com/python-hyper/h11", ""),
    ("httptools", "MIT", "https://github.com/MagicStack/httptools", ""),
    ("idna", "BSD-3-Clause", "https://github.com/kjd/idna", ""),
    ("opentelemetry-api", "Apache-2.0", "https://github.com/open-telemetry/opentelemetry-python", ""),
    ("python-dotenv", "BSD-3-Clause", "https://github.com/theskumar/python-dotenv", ""),
    ("pyyaml", "MIT", "https://github.com/yaml/pyyaml", ""),
    ("typing-extensions", "PSF-2.0", "https://github.com/python/typing_extensions", ""),
    ("typing-inspection", "MIT", "https://github.com/pydantic/typing-inspection", ""),
    ("uvloop", "MIT OR Apache-2.0", "https://github.com/MagicStack/uvloop", ""),
    ("watchfiles", "MIT", "https://github.com/samuelcolvin/watchfiles", ""),
    ("websockets", "BSD-3-Clause", "https://github.com/python-websockets/websockets", ""),
)


def _installed(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return ""


def htmx_version() -> str:
    m = re.search(r'version:"([0-9][0-9A-Za-z.\-]*)"', HTMX_FILE.read_text(encoding="utf-8"))
    return m.group(1) if m else ""


def components() -> tuple[Group, ...]:
    """Read once at startup: the versions don't change while the app runs."""
    python = tuple(Component(name, lic, url, purpose, _installed(name))
                   for name, lic, url, purpose in PYTHON_PACKAGES)
    return (
        Group("Im Browser", (
            Component("htmx", "0BSD", "https://github.com/bigskysoftware/htmx",
                      "lädt Teile von Seiten nach", htmx_version()),
        )),
        Group("Auf dem Server", (
            Component("Python", "PSF-2.0", "https://www.python.org", "Programmiersprache",
                      platform.python_version()),
            Component("Chromium", "BSD-3-Clause", "https://www.chromium.org",
                      "öffnet feueron im Hintergrund (von Playwright mitgeliefert)"),
        )),
        Group("Python-Pakete", python,
              note="Mit den Paketen, die sie selbst benötigen. Chromium und die Pakete enthalten "
                   "weitere Komponenten unter deren eigenen Lizenzen."),
        Group("Docker-Image", (
            Component("Playwright for Python (Image)", "Apache-2.0",
                      "https://github.com/microsoft/playwright-python",
                      "Grundlage des Images: Ubuntu 24.04 mit Chromium"),
        ), note="Die Ubuntu-Pakete im Image stehen unter ihren eigenen Lizenzen."),
    )
