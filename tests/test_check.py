"""scripts/check.py: a check that fails, or never ran, is never "All good"."""

import subprocess
from types import SimpleNamespace

import pytest

from scripts import check


@pytest.fixture
def ran(monkeypatch):
    """Every command it starts. A test sets what they answer."""
    calls = SimpleNamespace(commands=[], code=0, said="[]")

    def run(command, **_):
        calls.commands.append(command)
        return subprocess.CompletedProcess(command, calls.code, calls.said, "")

    monkeypatch.setattr(check.subprocess, "run", run)
    return calls


def test_without_a_name_all_of_them_run(ran, capsys):
    assert check.main([]) == 0
    assert ran.commands == list(check.CHECKS.values()) and "All good" in capsys.readouterr().out


def test_what_follows_the_dashes_goes_to_the_last_one(ran):
    assert check.main(["lint", "tests", "--", "-k", "tidy"]) == 0
    assert ran.commands == [check.CHECKS["lint"], [*check.CHECKS["tests"], "-k", "tidy"]]


def test_one_that_fails_doesnt_hide_the_next(ran, capsys):
    ran.code = 1
    assert check.main(["lint", "types"]) == 1
    assert len(ran.commands) == 2 and "Failed: lint, types" in capsys.readouterr().out


@pytest.mark.parametrize("said", ["", "node: not found", '[{"rule": "gradient"}]'])
def test_the_page_passes_only_on_an_empty_list(ran, said):
    ran.said = said
    assert check.main(["page"]) == 1


def test_a_name_it_doesnt_know_runs_nothing(ran, capsys):
    assert check.main(["mypy"]) == 2 and not ran.commands
    assert "There are: lint, types, tests, page" in capsys.readouterr().out
