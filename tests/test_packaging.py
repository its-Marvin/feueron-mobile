"""The Docker image installs only docker/requirements-docker.txt: it must cover the app."""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent


def _name(requirement: str) -> str:
    return re.split(r"[\[<>=!~; ]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_lock_file_pins_every_dependency_with_hashes():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    lock = (ROOT / "docker" / "requirements-docker.txt").read_text()
    pinned = dict(re.findall(r"^([a-z0-9._-]+)==(\S+) \\$", lock, re.MULTILINE))
    missing = {_name(d) for d in deps} - set(pinned)
    assert not missing, f"run pip-compile again (DEVELOPMENT.md); not in the lock: {missing}"
    entries = re.split(r"\n(?=[a-z])", lock)
    for entry in entries:
        if re.match(r"[a-z]", entry):
            assert "--hash=sha256:" in entry, entry.splitlines()[0]


def test_lock_file_pins_playwright_like_the_base_image():
    lock = (ROOT / "docker" / "requirements-docker.txt").read_text()
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    version = re.search(r"^playwright==(\S+) ", lock, re.MULTILINE).group(1)
    assert f"playwright/python:v{version}-" in dockerfile


def test_update_tools_and_lock_are_hash_pinned_and_wheels_only():
    """The weekly update (lock.yml) runs pip-tools from .github/pip-tools.txt: no unpinned code from PyPI."""
    for path in (ROOT / ".github" / "pip-tools.txt", ROOT / "docker" / "requirements-docker.txt"):
        text = path.read_text()
        assert re.search(r"^--only-binary :all:$", text, re.MULTILINE), path.name
        entries = [e for e in re.split(r"\n(?=[a-z])", text) if re.match(r"[a-z]", e)]
        assert entries, path.name
        for entry in entries:
            assert re.match(r"[a-z0-9._-]+==\S+ \\", entry), entry.splitlines()[0]
            assert "--hash=sha256:" in entry, entry.splitlines()[0]
    tools = (ROOT / ".github" / "pip-tools.txt").read_text()
    assert re.search(r"^pip-tools==", tools, re.MULTILINE)
    assert re.search(r"^setuptools==", tools, re.MULTILINE)  # build backend: --no-build-isolation


def test_every_setting_is_documented_and_reaches_the_container():
    names = set(re.findall(r'"((?:FM|FEUERON)_[A-Z_]+)"', (ROOT / "feueron_mobile" / "config.py").read_text()))
    assert "FM_FUEHRUNGSZEUGNIS_JAHRE" in names and len(names) > 15
    read = {f: (ROOT / f).read_text() for f in ("README.md", ".env.example", "docker/docker-compose.yml",
                                                "docker/.env.example")}
    in_image = {"FM_HOST", "FM_PORT"}  # set in the Dockerfile
    development = {"FM_DEBUG_DIR", "FM_HEADLESS"}  # never for a container

    def missing(file, wanted):
        return {n for n in wanted if not re.search(rf"{n}\b", read[file])}
    assert not missing("README.md", names)
    assert not missing(".env.example", names)
    assert not missing("docker/docker-compose.yml", names - in_image - development)
    assert not missing("docker/.env.example", names - in_image - development - {"FEUERON_BASE_URL"})
