"""The Docker files, read as text: nothing here starts Docker."""

import re
from pathlib import Path

import web_app

ROOT = Path(__file__).parent.parent


def test_a_missing_env_file_is_never_mounted():
    # Docker makes a folder in the place of a file that isn't there (#166).
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert not re.search(r"^\s*-\s*\./\.env:", compose, re.M) and "required: false" in compose
    for script, asks in (("run.sh", "[ -f .env ]"), ("run.ps1", 'Test-Path "./.env" -PathType Leaf')):
        text = (ROOT / script).read_text(encoding="utf-8")
        assert text.count("/.env:/app/.env:ro") == 1 and text.index(asks) < text.index("/.env:/app/.env:ro"), script


def test_only_this_computer_can_open_the_page_unless_asked():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert re.findall(r'^\s*- "(.*:8080)"$', compose, re.M) == ["${WEB_BIND:-127.0.0.1}:8080:8080"]


def test_a_closing_container_gives_the_run_time_to_stop():
    grace = re.search(r"stop_grace_period: (\d+)s", (ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    pages = re.search(r'"--timeout-graceful-shutdown", "(\d+)"', (ROOT / "Dockerfile.web").read_text(encoding="utf-8"))
    assert grace and pages and int(grace[1]) >= int(pages[1]) + web_app.SHUTDOWN_SECONDS + 5


def test_a_native_setups_paths_dont_reach_the_containers():
    # .env's values are real environment variables there now, so they'd win over the image's own.
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for name in ("Dockerfile", "Dockerfile.web"):
        [spotdl] = re.findall(r"^ENV (SPOTDL_BIN=\S+)", (ROOT / name).read_text(encoding="utf-8"), re.M)
        assert compose.count(f"- {spotdl}\n") == 2


def test_docker_is_sent_what_the_images_copy_and_nothing_else():
    sent = {line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
            if line.startswith("!")}
    copied = set()
    for name in ("Dockerfile", "Dockerfile.web"):
        for line in re.findall(r"^COPY (?!--from)(.+)$", (ROOT / name).read_text(encoding="utf-8"), re.M):
            copied |= {part.rstrip("/") for part in line.split()[:-1]}
    assert sent == copied and "\n*\n" in (ROOT / ".dockerignore").read_text(encoding="utf-8")
