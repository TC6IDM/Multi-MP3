"""The checks a change has to pass: python scripts/check.py [lint] [types] [tests] [page]

All of them without a name. CI, the sprint (.claude/skills/mmp-issues/config.mjs) and
the guides call this: the commands were written out in four places, each a bit
different (#192). What comes after -- goes to the last one: check.py tests -- -k tidy
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ["src/", "main.py", "web_app.py"]
DETECTOR = ".claude/skills/impeccable/scripts/impeccable"
CHECKS = {
    "lint": [sys.executable, "-m", "ruff", "check", *APP, "tests/", "scripts/"],
    "types": [sys.executable, "-m", "mypy", *APP],
    "tests": [sys.executable, "-m", "pytest", "-q"],
    "page": [*([str(ROOT / f"{DETECTOR}.cmd")] if os.name == "nt" else ["sh", DETECTOR]), "detect", "--json",
             "templates/index.html", "templates/playlist.html", "static/style.css",
             *sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob("static/js/*.js"))],
}


def passes(name: str, extra: list[str]) -> bool:
    command = [*CHECKS[name], *extra]
    if name != "page":
        return subprocess.run(command, cwd=ROOT).returncode == 0
    # It answers with a list of what it found, and has to have looked: no answer isn't "nothing"
    said = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    try:
        found = json.loads(said.stdout)
    except ValueError:
        found = None
    if found != []:
        print(said.stdout, said.stderr, sep="\n")
    return found == []


def main(args: list[str]) -> int:
    cut = args.index("--") if "--" in args else len(args)
    names, extra = args[:cut] or list(CHECKS), args[cut + 1:]
    if unknown := [n for n in names if n not in CHECKS]:
        print(f"No such check: {', '.join(unknown)}. There are: {', '.join(CHECKS)}")
        return 2
    failed = []
    for name in names:
        print(f"== {name}", flush=True)
        if not passes(name, extra if name == names[-1] else []):
            failed.append(name)
    print(f"Failed: {', '.join(failed)}" if failed else "All good.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
