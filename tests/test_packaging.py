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
