# Contributing

Bug reports, ideas and pull requests are welcome. This is one person's spare-time project, so it can take a while before you hear back, and not everything fits.

**A bug or an idea:** open an issue. For a bug, say what you did and what you expected, and paste the lines around it from **Run log** on the Live tab. Leave out passwords, tokens and links to private playlists. Something that could harm other people's computers: see [SECURITY.md](SECURITY.md).

**A pull request:** for anything bigger than a small fix, open an issue first, so you don't build something that won't be merged. One subject per pull request.

## Set it up

Without Docker, as in [Getting started](docs/getting-started.md#2-start-it), with the tools for developers added:

```bash
uv sync --extra web --extra dev
```

## Before you send it

```bash
uv run python scripts/check.py
```

That is the linter, the types, the tests and a look for design slips in the page (which needs [Node](https://nodejs.org)). CI runs them too, the tests also on Windows, and opens every tab of the page in a real browser.

- A change comes with a test. Tests never go online: the ones here show how to stand in for YouTube, SoundCloud and spotdl.
- Anything that writes, renames or moves songs must not lose one when it fails halfway. [CLAUDE.md](CLAUDE.md), "Never lose an existing file", has the ways that has gone wrong.
- `CLAUDE.md` also has how it all fits together, and what each music service does that you wouldn't expect. It is written for Claude Code and just as useful to people.
- Changed the page? Look at it at phone width too, in dark and light.

## Publishing a version

Every merge into `main` that changes the app is published by itself: GitHub builds the Windows installer and the Mac app, tries both, and puts them on the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases) about 10 minutes later. If one of them doesn't work, nothing is published.

It waits for an Intel Mac, not for one with Apple's chip: GitHub has too few of those. One of them tries the release right after it is out (**Actions → After a release**). If that run turns red, people already have a version that may not work on those Macs, so it comes before anything else.

When GitHub has no Mac free, it gives the job up after about 15 minutes. **Ask again** then asks for it again by itself, up to 20 times, as long as nothing really failed and no newer run has taken its place.

**Not waiting for a Mac at all.** GitHub sometimes has no Mac free for a long time, and then a release waits with it. To let it go: **Actions → Installer → Run workflow**, on `main`, and choose **Publish it now, and try it on the Macs afterwards** (or `gh workflow run installer.yml --ref main -f "publish=Publish it now, and try it on the Macs afterwards"`). It builds both files, tries the Windows one, and publishes them; the release says that the Mac app hadn't been tried yet. This needs no Mac at all: Linux puts the new files around the compiled program of the last release (`mac/build-linux.sh`). Only when that program itself has changed (`mac/main.swift`, `mac/build.sh` or the icon) does a Mac have to build it first. The Macs still try it, and that run turns red when something is wrong. Doing nothing means waiting, as always. Only the owner of the repository can choose this.

The number goes up by itself: 2.1.0, 2.1.1, 2.1.2. For a bigger step, change `version` in `pyproject.toml` and `__version__` in `src/__init__.py` to, say, 2.2.0 in what you merge.

`setup.ps1` and `setup.sh` name the versions of uv, ffmpeg and fpcalc they fetch, each with its checksum. Dependabot doesn't see those: change them by hand, uv in both together with `UV_VERSION` in `ci.yml`.

What you send is published under the project's [MIT License](LICENSE).
