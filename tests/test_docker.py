"""The Docker files, read as text: nothing here starts Docker."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_a_missing_env_file_is_never_mounted():
    # Docker makes a folder in the place of a file that isn't there (#166).
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert not re.search(r"^\s*-\s*\./\.env:", compose, re.M) and "required: false" in compose
    for script, asks in (("run.sh", "[ -f .env ]"), ("run.ps1", 'Test-Path "./.env" -PathType Leaf')):
        text = (ROOT / script).read_text(encoding="utf-8")
        assert text.count("/.env:/app/.env:ro") == 1 and text.index(asks) < text.index("/.env:/app/.env:ro"), script


def test_a_native_setups_paths_dont_reach_the_containers():
    # .env's values are real environment variables there now, so they'd win over the image's own.
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for name in ("Dockerfile", "Dockerfile.web"):
        [spotdl] = re.findall(r"^ENV (SPOTDL_BIN=\S+)", (ROOT / name).read_text(encoding="utf-8"), re.M)
        assert compose.count(f"- {spotdl}\n") == 2
