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


def _workflow(name: str) -> str:
    return next(p for p in WORKFLOWS if p.name == name).read_text(encoding="utf-8")


def _releases() -> dict[str, str]:
    jobs = re.split(r"\n  (?=[\w-]+:\n)", _workflow("installer.yml"))
    return {j.split(":")[0]: j for j in jobs if j.startswith("release")}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_a_workflow_can_only_read_and_never_runs_for_hours(path):
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^permissions:\n  contents: read$", text, re.M)
    if path.name not in ("installer.yml", "publish.yml", "ask-again.yml"):       # below
        assert not re.search(r": write\b", text)
    assert text.count("runs-on:") == text.count("timeout-minutes:") and "\nconcurrency:\n" in text
    used = re.findall(r"uses: (?!\./)(\S+)(.*)", text)         # one of our own has no version
    assert used or path.name == "ask-again.yml"         # it needs nobody's
    for action, comment in used:
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", action) and re.fullmatch(r" # v[\d.]+", comment), action


def test_a_release_works_on_windows_on_a_mac_and_on_the_web():
    # The owner's rule (2026-12-28): all of them, or nothing is published, and a pull request already tells.
    # Only a Mac with Apple's chip comes after it: the next test
    text = _workflow("installer.yml")
    pull, push = (set(found.split(", ")) for found in re.findall(r"^    paths: \[(.+?)\]$", text, re.M))
    assert pull == push | {".github/workflows/installer.yml", ".github/workflows/publish.yml"}
    for system, script in (("windows-latest", "installer/try.ps1"), ("windows-latest", "installer/try-plain.ps1"),
                           ("macos-15", "mac/try.sh"),
                           ("macos-15-intel", "mac/try.sh")):
        jobs = [j for j in re.split(r"\n  (?=[\w-]+:\n)", text) if f"runs-on: {system}\n" in j]
        assert any(f"./{script}" in j for j in jobs) and "continue-on-error" not in text
    assert "Multi-MP3-setup.exe Multi-MP3-mac.dmg --repo" in _workflow("publish.yml")
    # And the page and Docker
    assert "uses: ./.github/workflows/ci.yml" in text
    ci = _workflow("ci.yml")
    assert "\n  workflow_call:" in ci and "tests/browser_smoke.py" in ci and "docker compose up" in ci


def test_apples_chip_tries_every_release_after_it_is_out():
    # GitHub is short of those Macs, and releases sat waiting for one for hours (#350)
    text, after = _workflow("installer.yml"), _workflow("after-release.yml")
    mac = next(j for j in re.split(r"\n  (?=[\w-]+:\n)", text) if j.startswith("mac:"))
    assert "    if: github.event_name != 'push'\n" in mac and "runs-on: macos-15\n" in mac       # a pull request has it
    assert "    workflows: [Installer]\n" in after and "    branches: [main]\n" in after
    assert "workflow_run.event == 'push'" in after and "workflow_run.conclusion == 'success'" in after
    assert "runs-on: macos-15\n" in after and "./mac/try.sh" in after and "continue-on-error" not in after
    # The tests before a release are on an Intel one, those of a pull request on both
    both, intel = '["macos-15-intel", "macos-15"]', '["macos-15-intel"]'
    assert f"github.workflow == 'CI' && '{both}' || '{intel}'" in _workflow("ci.yml")


def test_a_dropped_mac_is_asked_for_again_and_nothing_else_is():
    # By hand each time until #358. It can restart runs, so it reads GitHub's reason and runs nothing of the repo
    text = _workflow("ask-again.yml")
    assert "    workflows: [CI, Installer, After a release]\n" in text
    assert "uses:" not in text and "checkout" not in text
    names = [re.search(r"^name: (.+)$", _workflow(f"{w}.yml"), re.M) for w in ("ci", "installer", "after-release")]
    assert [n and n[1] for n in names] == ["CI", "Installer", "After a release"]
    assert re.findall(r"([\w-]+): write\b", text) == ["actions"]
    assert "head_repository.full_name == github.repository" in text and "run_attempt < 20" in text
    # A branch can be called anything, so nothing from outside is written into the script itself
    script = text.split("        run: |\n")[1]
    assert "${{" not in script and script.count("exit 0") == 4
    for before in ('"$newest" != "$RUN"', "(failure|timed_out)", "not acquired by Runner"):
        assert script.index(before) < script.index("gh run rerun")


def test_only_a_release_can_write_and_it_runs_nothing_of_the_repo():
    # The owner asked for a release at every merge (#281). A pull request never gets there
    text, publish = _workflow("installer.yml"), _workflow("publish.yml")
    assert re.search(r"^  push:\n    branches: \[main\]$", text, re.M)
    assert re.findall(r"([\w-]+): write\b", text) == ["contents"] * 2 and text.count("publish.yml\n    with:") == 2
    for job in _releases().values():
        assert "contents: write" in job and "    if: github.ref == 'refs/heads/main' && " in job and "run:" not in job
    assert re.findall(r"([\w-]+): write\b", publish) == ["contents"]
    assert "checkout" not in publish and publish.count("run:") == 1
    assert re.findall(r"^on:\n  (\w+):\n(?=    )", publish, re.M) == ["workflow_call"]


def test_what_makes_the_mac_app_on_linux_is_pinned():
    script = (WORKFLOWS[0].parents[2] / "mac" / "build-linux.sh").read_text(encoding="utf-8")
    assert re.search(r"^SIGN_SHA256=[0-9a-f]{64}$", script, re.M) and "sha256sum --check" in script
    assert re.search(r"^DMG_COMMIT=[0-9a-f]{40}$", script, re.M) and '"$DMG_REPO" "$DMG_COMMIT"' in script
    assert "eval \"$(grep '^FILES=(' mac/build.sh)\"" in script          # one list of files for both


def test_it_goes_out_before_the_macs_tried_it_only_when_somebody_chose_that():
    # GitHub had no Mac for hours, and a release was put up by hand (#337)
    text, jobs = _workflow("installer.yml"), _releases()
    assert "needs: [build, plain, mac-intel, checks]\n" in jobs["release"]
    assert "github.event_name == 'push'" in jobs["release"]
    now = "Publish it now, and try it on the Macs afterwards"
    assert "needs: [build, plain, mac-build]\n" in jobs["release-now"] and "'push'" not in jobs["release-now"]
    assert f"inputs.publish == '{now}'" in jobs["release-now"] and "      also: " in jobs["release-now"]
    assert f"          - {now}\n" in text and "        default: Only try it\n" in text
    # Linux puts that Mac app together (#354), but only around a compiled program that is still the same, and
    # only then: after a merge a Mac makes it. A Mac tries the file either way
    maker = text.split("- name: Who makes the Mac app\n")[1].split("\n  plain:")[0]
    assert f"NOW: ${{{{ inputs.publish == '{now}' }}}}" in maker and "on=macos-15-intel\n" in maker
    same = r"mac/main\.swift mac/build\.sh static/icons/icon-512\.png; then on=ubuntu-latest; fi\n +fi\n"
    assert re.search(r'if \[ "\$NOW" = true \]; then\n.+?git diff --quiet "\$last" HEAD -- ' + same, maker, re.S)
    assert "runs-on: ${{ needs.build.outputs.mac }}\n" in text
    assert "    needs: mac-build\n    runs-on: macos-15-intel\n" in text
    # It has to get past the run that waits, which then finds its version out already
    assert "group: installer-${{ github.ref }}-${{ inputs.publish || 'merge' }}" in text
    assert "exit 0" in _workflow("publish.yml")
