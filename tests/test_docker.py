"""The Docker files, read as text: nothing here starts Docker."""

import re
from pathlib import Path

import web_app

ROOT = Path(__file__).parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")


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
    pages = re.search(r'"--timeout-graceful-shutdown", "(\d+)"', DOCKERFILE)
    assert grace and pages and int(grace[1]) >= int(pages[1]) + web_app.SHUTDOWN_SECONDS + 5


def test_a_native_setups_paths_dont_reach_the_containers():
    # .env's values are real environment variables there now, so they'd win over the image's own.
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    [spotdl] = re.findall(r"^ENV (SPOTDL_BIN=\S+)", DOCKERFILE, re.M)
    assert compose.count(f"- {spotdl}\n") == 2


def test_docker_is_sent_what_the_images_copy_and_nothing_else():
    sent = {line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
            if line.startswith("!")}
    copied = set()
    for line in re.findall(r"^COPY (?!--from)(.+)$", DOCKERFILE, re.M):
        copied |= {part.rstrip("/") for part in line.split()[:-1]}
    assert sent == copied and "\n*\n" in (ROOT / ".dockerignore").read_text(encoding="utf-8")


def test_every_place_builds_a_stage_that_exists():
    stages = re.findall(r"^FROM \S+ AS (\w+)$", DOCKERFILE, re.M)
    assert stages == ["base", "web", "cli"]             # the last is what a plain "docker build ." makes
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    for text, image in ((compose, "image"), (ci, "tags")):
        assert re.findall(rf"target: (\w+)\n(?: +(?!{image}).+\n)*? +{image}: multi-mp3-(\w+):latest", text)
        assert all(target == name for target, name in re.findall(
            rf"target: (\w+)\n(?: +(?!{image}).+\n)*? +{image}: multi-mp3-(\w+):latest", text))
        assert set(re.findall(r"target: (\w+)$", text, re.M)) == {"web", "cli"}


def test_the_app_isnt_root_and_its_folders_are_its_own():
    before, after = DOCKERFILE.split("\nUSER app\n")
    assert "useradd" in before and "uv venv" not in before and "uv sync" not in before      # made by the app's user
    assert "USER" not in after
    for name in ("docker-compose.yml", "run.sh", "run.ps1"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "/root/" not in text and ".spotdl:/home/app/.config/spotdl" in text, name
