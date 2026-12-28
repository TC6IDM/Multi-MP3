"""The workflows, read as text: nothing here runs them."""

import re
from pathlib import Path

import pytest

WORKFLOWS = sorted((Path(__file__).parent.parent / ".github" / "workflows").glob("*.yml"))


def test_the_lock_file_is_checked_wherever_it_is_used():
    # --frozen installs an old lock without a word about pyproject.toml (#174)
    root = Path(__file__).parent.parent
    for path in (root / "Dockerfile", *WORKFLOWS):
        text = path.read_text(encoding="utf-8")
        assert "--frozen" not in text and text.count("uv sync") == text.count("uv sync --locked"), path.name


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_a_workflow_can_only_read_and_never_runs_for_hours(path):
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^permissions:\n  contents: read$", text, re.M)
    if path.name != "installer.yml":        # its release job, below
        assert not re.search(r": write\b", text)
    assert text.count("runs-on:") == text.count("timeout-minutes:") and "\nconcurrency:\n" in text
    used = re.findall(r"uses: (\S+)(.*)", text)
    assert used
    for action, comment in used:
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", action) and re.fullmatch(r" # v[\d.]+", comment), action


def test_only_the_release_job_can_write_and_it_runs_nothing_of_the_repo():
    # The owner asked for a release at every merge (#281). A pull request never gets there
    text = next(p for p in WORKFLOWS if p.name == "installer.yml").read_text(encoding="utf-8")
    build, release = text.split("\n  release:\n")
    assert not re.search(r": write\b", build) and re.findall(r"([\w-]+): write\b", release) == ["contents"]
    assert "\n    if: github.event_name == 'push'\n    needs: [build, mac, mac-intel]\n" in "\n" + release
    assert "checkout" not in release and release.count("run:") == 1
    assert re.search(r"^  push:\n    branches: \[main\]$", text, re.M)
