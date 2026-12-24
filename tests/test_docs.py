"""The guides point at things that exist."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES = [*(ROOT / f"{n}.md" for n in ("README", "CONTRIBUTING", "SECURITY")),
         *(ROOT / "docs" / f"{n}.md" for n in ("getting-started", "troubleshooting", "upgrading"))]


def _anchors(page: Path) -> set[str]:
    """GitHub's own: lower case, no punctuation, a dash for each space."""
    text = re.sub(r"^```.*?^```", "", page.read_text(encoding="utf-8"), flags=re.S | re.M)
    heads = re.findall(r"^#+ (.+)$", text, re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in heads}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_link_goes_somewhere(page):
    for target in re.findall(r"\]\(([^)\s]+)\)", page.read_text(encoding="utf-8")):
        if target.startswith("http"):
            continue
        name, _, anchor = target.partition("#")
        there = (page.parent / name).resolve() if name else page
        assert there.exists(), target
        if anchor:
            assert anchor in _anchors(there), target


def test_claude_md_names_every_module():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    table = text.split("| File | Role |", 1)[1].split("\n### ", 1)[0]
    named = set(re.findall(r"`([\w/]+\.py)`", table))
    there = {p.relative_to(ROOT).as_posix() for p in [*(ROOT / "src").rglob("*.py"), *ROOT.glob("*.py")]
             if p.name != "__init__.py"}
    assert named == there


def test_the_readme_names_every_route():
    def plain(path):
        return re.sub(r"\{[^}]*\}", "{}", path)

    app = (ROOT / "web_app.py").read_text(encoding="utf-8")
    routes = re.findall(r'^@app\.(get|post|put|delete)\("([^"]+)"', app, re.M)
    listed = {(method.lower(), plain(path))
              for methods, paths in re.findall(r"^\| ((?:`[A-Z]+`(?: / )?)+) \| ([^|]+) \|",
                                               (ROOT / "README.md").read_text(encoding="utf-8"), re.M)
              for method in re.findall(r"[A-Z]+", methods) for path in re.findall(r"`([^`]+)`", paths)}
    assert routes and {(method, plain(path)) for method, path in routes} == listed
