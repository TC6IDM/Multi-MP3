"""The guides point at things that exist."""

import json
import re
from pathlib import Path

import pytest

import web_app
from scripts import settings_table
from src import __version__, iphone
from src.settings import known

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


@pytest.mark.parametrize("part", ["a Mac", "Windows"])
def test_the_page_about_the_iphone_says_what_the_guide_says(part):
    # What there is to press, in both: #343
    guide = (ROOT / "docs" / "getting-started.md").read_text(encoding="utf-8").replace("'", "’")
    mine = guide.split(f"## Onto your iPhone, from {part}\n", 1)[1].split("\n## ", 1)[0]
    press = set(re.findall(r"\*\*(.+?)\*\*", re.sub(r"^\*\*.+?\*\*", "", mine, flags=re.M))) - {"Cmd+A"}
    page = bytes(web_app.render_template("iphone.html", mac=part == "a Mac", folder="").body).decode()
    page = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", page)).replace("&amp;", "&")
    assert len(press) > 8 and {p for p in press if p not in page} == set()


def test_the_guide_has_the_straight_way_once_the_apps_do():
    """docs/getting-started.md is for people without the app: no word of a button it doesn't have yet (#381, #389)."""
    guide = (ROOT / "docs" / "getting-started.md").read_text(encoding="utf-8")
    assert ("Straight from Multi-MP3" in guide) == iphone._IN_THE_APPS


def test_claude_md_names_every_module():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    table = text.split("| File | Role |", 1)[1].split("\n### ", 1)[0]
    named = set(re.findall(r"`([\w/]+\.py)`", table))
    there = {p.relative_to(ROOT).as_posix() for p in [*(ROOT / "src").rglob("*.py"), *ROOT.glob("*.py")]
             if p.name != "__init__.py"}
    assert named == there


def test_every_skill_of_somebody_elses_is_listed_with_its_licence():
    # Updating one with `npx skills` replaces its folder, the licence with it (#191)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name, skill in json.loads((ROOT / "skills-lock.json").read_text(encoding="utf-8"))["skills"].items():
        assert f"`.claude/skills/{name}` | [{skill['source']}]" in readme, name
        there = list((ROOT / ".claude" / "skills" / name).glob("LICENSE*"))
        assert there, f"{name} has no licence file"


def test_every_setting_is_written_down():
    code = "\n".join(p.read_text(encoding="utf-8") for p in
                     [ROOT / "main.py", ROOT / "web_app.py", *(ROOT / "src").rglob("*.py")])
    read = set(re.findall(r'(?:getenv|environ\.get|read_env|environ\.pop)\(\s*"([A-Z_]+)"', code)) | set(known())
    read |= set(re.findall(r"\$\{([A-Z_]+)", (ROOT / "docker-compose.yml").read_text(encoding="utf-8")))
    listed = {name for names, _ in settings_table.ROWS for name in names.split()}
    assert listed == read
    example = (ROOT / ".env-example").read_text(encoding="utf-8")
    assert set(re.findall(r"^(?:# )?([A-Z_]+)=", example, re.M)) == listed


def test_the_settings_table_in_the_readme_is_the_one_the_code_gives():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert settings_table.written(readme) == readme, "run: python scripts/settings_table.py"


def test_there_is_one_version():
    assert f'\nversion = "{__version__}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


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
