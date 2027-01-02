# CLAUDE.md — Multi-MP3

Keeps Spotify, Apple Music, YouTube and SoundCloud playlists downloaded as clean, tagged songs
(AAC .m4a, or MP3) under `downloads/`. The owner moves the files to their iPhone with CopyTrans and
plays them in Apple Music, so names and tags matter: `(0001) Song.m4a`, title =
the song's name only, sort title (TSOT) = `(0001) Song` so playlists sort in
order, and even volume (see "Apple Music output"). Two front ends share one
engine: a CLI (`main.py`) and a FastAPI web UI (`web_app.py`).

The owner runs it on Windows 11, natively (`.venv`) and through Docker
(`run.ps1`, `docker compose`). Their playlists are in `links.txt` (not in git since #165), which they
edit constantly — never rewrite or reformat it except through the Links tab's
own save path (`src/links.py`, which preserves comments and blank lines).

## Working agreements

- **Never `git commit` or `git push` without asking.** Summarise the change, say
  what the commit would contain, and wait for a yes. Approval covers that one
  action only.
- Never start a long, full-library download run on your own initiative — it
  spends the owner's real SoundCloud/YouTube budget. Small targeted test runs
  are fine when verifying a change; say what you are about to run.
- **Every release works on Windows, on a Mac and on the web** (the page in a browser, also from Docker; the
  owner, 2026-12-28). `installer.yml` tries both apps on every PR that changes the app, runs `ci.yml`
  before it publishes, and publishes everything or nothing: never skip or loosen one to get a release out.
  A release waits for an Intel Mac. One with Apple's chip tries it right after (`after-release.yml`), because GitHub
  is short of those (the owner, 2026-12-28, #350): when that is red, people already have it, so fix it first.
  `ask-again.yml` asks again for the Macs GitHub dropped (#358): a run it left alone really failed, or was stopped or replaced.
  Only the owner may let one go out before any Mac has tried it, each time ("Publish it now", #337), when they say
  they are short on time: `mac/build-linux.sh` then puts the Mac app together without a Mac (#354). Not said: the regular way.
  A feature that touches the system (icon, set-up, paths, scheduling) is built for all of them, or the PR
  says what one of them lacks.
- **The full tests run on the PR only, never on this computer** (the owner, 2027-01-02: they took up too much time,
  most of all with the iPhone plugged in). Here: the test files of what you changed, plus `check.py lint types`.
  GitHub runs everything on each push to a PR: read that, and fix a red one before new work. The same goes for
  our fork of rustunes. While the iPhone is plugged in, run nothing that isn't needed for the next step on it.
- Comments explain *why*, usually with the incident that forced the code
  ("a 460-track playlist died at ~102"). Keep that style; don't strip the
  history out of existing comments when editing near them.
- Match the surrounding code: type hints, `pathlib`, f-strings, emoji-prefixed
  log lines (`✅ ⚠️ 💥 🔁 ⏳`) in *logs* (never in UI chrome — see Design system).
- Claude's memory is in the repo, one folder per person: `docs/claude-memory/<login>/`.
  If this session's memory folder is anywhere else, say so and offer the set-up in
  [docs/claude-memory/README.md](docs/claude-memory/README.md). The repo is public: nothing
  private goes in it.

## Running it

```powershell
# Native (Windows)
uv sync --extra web --extra dev                 # app env → .venv (pinned by uv.lock)
uv venv .venv-spotdl
uv pip install --python .venv-spotdl -r requirements-spotdl.txt
.\web.ps1                                       # the web UI: checks the set-up, opens the browser; -Lan, -Port, -NoBrowser, -Restart
.\Multi-MP3.cmd                                  # the same as an app: tray.ps1, an icon by the clock
.venv\Scripts\python main.py links.txt downloads --speed balanced

# Docker (Python 3.13 + uv)
docker compose up -d --build web
.\run.ps1 -InputFile links.txt
.\schedule.ps1                                  # a daily run by Task Scheduler. The owner's to start: it downloads
```

Requires `ffmpeg` on PATH. Deno (yt-dlp's JS runtime for YouTube) is the
`deno` pip wheel — `tools.deno_path()` finds it, `tools.subprocess_env()` puts
it on PATH for child tools.

**spotdl lives in its own virtualenv** (`.venv-spotdl/`, `/opt/spotdl` in
Docker): every spotdl release pins `uvicorn<0.24` and `rich<14` (and an old `fastapi`, until 4.6.0).
The app never imports spotdl; it runs `src/downloaders/spotdl_runner.py` with
spotdl's Python (`tools.spotdl_python()`), falling back to the plain `spotdl`
executable (`SPOTDL_BIN`) without the handshake.

## Verification

```powershell
.venv\Scripts\python scripts/check.py             # all four, as CI runs them: lint, types, tests, page (the Impeccable detector)
.venv\Scripts\python scripts/check.py lint types  # some of them; tests take ~2 min, offline. A warning fails
.venv\Scripts\python scripts/check.py tests -- -m "not slow"   # 1 min; after -- comes what pytest gets (--cov: what they miss)
uv run --extra web --extra browser python -X utf8 tests/browser_smoke.py --channel msedge   # every tab, in Edge
```

CI runs the same, and the tests of `.claude/`'s synced scripts, on Python 3.12 (the oldest it supports) and 3.13 (Docker, the owner's `.venv`, and the Windows tests), via `uv sync --locked`, which fails when `uv.lock` no longer fits `pyproject.toml` (#174). The loudness tests
encode real MP3s with ffmpeg and skip where it's missing; CI (Linux, and Windows for the tests) installs ffmpeg and sets
`REQUIRE_FFMPEG=1`, so there they fail instead of skipping. `tests/test_random_names.py` tries thousands of made-up titles (Hypothesis, the same ones each run), and `tests/test_whole_run.py` does whole runs against a made-up service on this computer (#311). Dependabot proposes updates weekly, yt-dlp in both lock files at once (#178), and `audit.yml` looks both up for known holes (#179). UI changes: check in a
browser at 1280px and 390px, dark and light (the browser's `prefers-color-scheme`), and the
detector must stay at 0 findings. Network-touching checks (a real resolve or a
small download) are manual, never in the test suite.

## Architecture

```
main.py / web_app.py
  └─ Coordinator (src/coordinator.py)       one lane per provider, all concurrent
       ├─ Spotify    → SpotifyLane → SpotifyDownloader → spotdl_runner.py (spotdl's venv)
       │                 handshake: spotdl prints the song list, we answer with
       │                 which to skip, it downloads only the rest
       ├─ YouTube    ─┐
       ├─ Apple Music ┤    (only the list is Apple's: every song goes to YouTubeMatcher)
       └─ SoundCloud ─┴─ YtDlpEngine (in-process yt-dlp, worker pool)
                              └─ AdaptiveRateLimiter (one per provider)
       YouTubeMatcher (downloaders/youtube.py + src/match.py): songs the source
       can't deliver (SoundCloud DRM, gone, blocked; spotdl's failed pick) are
       searched on YouTube, scored, and downloaded only if clearly the same song
       DoneIndex (src/dedupe.py): a track in several playlists is fetched once,
       then copied (and retagged) into the others
       tidy_playlist (src/tidy.py): each playlist's files renamed to "(0001) Song",
       leavers moved to _removed/ — on resolve, and for Spotify after reconcile
       Finisher (src/finisher.py): background pool writing tags + levelling volume
       (src/loudness.py); the run waits for it at the end
       settle (src/combining.py): combined playlists' songs to their one folder, before and after the lanes
       health (src/health.py): per-provider failure rate → "update yt-dlp" advice
  progress → WebProgress → EventBus (replayable, seq-numbered) → SSE → index.html
  records  → StateStore (src/state.py)      downloads/.state/<provider>/*.json
  jobs     → JobManager: one running, the rest queued; history in .web/jobs.json
```

| File | Role |
|---|---|
| `src/coordinator.py` | Starts one lane per provider, cancel, the Finisher, totals, health advice. |
| `src/lanes.py` | What both kinds of lane do the same way: the page's track list, a playlist's first and last log line. |
| `src/state.py` | Per-playlist records — the source of truth for "done / still to do". Reset lives here. |
| `src/models.py` | The providers and their names, the outcome codes, `LinkResult`. |
| `src/settings.py` | Speed and quality presets; `read_env` and the tables with every variable's default and range. |
| `src/tools.py` | Finding the programs we run (`deno_path`, `spotdl_python`), and `subprocess_env`: what they see of our settings. |
| `src/utils.py` | Logging, `write_safely`, `disk_is_full`, `clean_url` / `provider_for`. |
| `src/reach.py` | Is the folder with the songs there, and the internet (#307)? A lost network drive isn't 5,000 deleted songs (`heal`, `UnreachableError`), an outage is waited for and said once for all lanes (`Internet`), and `disk_time` is the clock file times are in. |
| `src/ratelimit.py` | Adaptive token bucket shared by all workers of a provider; AIMD + global cooldown. |
| `src/dedupe.py` | Done-track index across all records; copy + retag into another playlist. Spotify's songs also go into SoundCloud and YouTube playlists (`find_song`, #50; `spotify_id` on the track), never the other way. |
| `src/naming.py` | Clean titles, `(0001) Song.mp3` names, tags: `plan_for` a track. A title or artist typed on the playlist page (#295, `Coordinator.rename_song`) is `my_title` / `my_artist` on the track, beside the source's: names and tags go by it (`song_for`), searches by the source's, and matching a file by either. |
| `src/tidy.py` | A folder made to match its record: renames, `_removed/`, matching files to tracks. |
| `src/finisher.py` | `finish_file` (tags, lyrics, cover, volume in one rewrite) and the background `Finisher`. A file that came from elsewhere (`match`, `spotify_id`) gets the cover its playlist's own service has (#396): `cover_url` on the track, and `cover` says which one is in the file. |
| `src/playlist_file.py` | The `.m3u8` beside each playlist's folder, after tidy (#45). |
| `src/layout.py` / `src/covers.py` | The names under `downloads/` (every other module asks it), and fetching a cover: a playlist's (`save_cover`), a song's own (`song_cover`). |
| `src/in_use.py` | Tells every other process that a run is writing here. Cleanup asks it, and the page, before it starts anything beside the daily sync (#15). |
| `src/folders.py` | Which folder a playlist gets when another has its name (`claim_folder`), or when its name can't be a folder (`usable_folder`, #303). |
| `src/songfile.py` | Which files count as songs (`.mp3`, `.m4a`), and reading/writing their tags in either container. |
| `src/loudness.py` | Lossless levelling: ffmpeg ebur128 measure, MP3 global_gain shift (mp3gain's method). |
| `src/unlevel.py` | System's "Remove levelling": every song on record back to its own volume, exactly. |
| `src/aac.py` / `src/aac_tables.py` | The same for .m4a: walks the AAC bitstream to find each global gain (aacgain's method). |
| `src/lyrics.py` | Lyrics from LRCLIB for every song (#51), asked by the Finisher once per file (`lyrics` on the track: true, false = none). spotdl's own search is off (`--lyrics` with nothing after it): its sites answer nothing, at 5 s a song, and `synced` puts timestamps in an .m4a. |
| `src/acoustid.py` | Is a song our own YouTube search found really that song (#46)? `fpcalc` makes a fingerprint, AcoustID names it, `verdict` compares; asked by the Finisher once per file, noted as `match.heard` on the track. Only a doubt (`as`) is told, and the file stays. The list to go through is #42. |
| `src/match.py` | Pure scoring of YouTube search results against a wanted song (title, length, artist, version words); `ACCEPT` threshold. |
| `src/health.py` | Per-provider failure history in `.cache/health.json` → "update yt-dlp" advice. |
| `src/links.py` | links.txt ⇄ entries (label, on/off, markdown) preserving raw lines. A dragged link (#301) goes right beside the one it was dropped at, into that one's block; comments, blank lines and all other links stay (`_moved`). |
| `src/link_check.py` | The Links tab's Check (#33): name, songs and cover of a pasted link, one request each through `YtDlpEngine.peek`. Never asks Spotify, nor SoundCloud during a run. |
| `src/link_kinds.py` | What a link leads to, from its address alone (#305): `cant_read` (a run fails it at once, unasked), `is_everything` (a channel, user or artist: Check counts up to 100, the page asks twice), `is_list` (a playlist among a page's songs is left out: it came down as one song). |
| `src/liked.py` | Spotify's Liked Songs (#314) from a file: Spotify's own data or an Exportify CSV. The list we keep stands in for the playlist's page: the lane gives it to spotdl as a `.spotdl` file, and to the YouTube search without spotdl. Numbers are the place in it, so new songs go last; songs a newer file hasn't got leave only when the person says so. |
| `src/chosen.py` | "Use another source" (#41): one song from a link a person gave, downloaded at once by `Coordinator.use_link`, no run. Kept as `chosen` on the track, so after a reset both lanes take it from there (`YtDlpEngine.fetch_one`), and from nowhere else when that fails. |
| `src/try_again.py` | "Try again" (#293): one missing song, looked for at once by `Coordinator.try_again`, no run: its own service, then YouTube. A service that refuses isn't asked again until its cooldown is over (`_until`, for the whole server: each press is a new Coordinator), and the record stays as it was. |
| `src/in_line.py` | A match picked on Live for a missing song (#356). While a run is going, `InLine` keeps it until the songs of its playlist are done, then fetches just that one, before the Finisher closes; after Stop it is `chosen` on the track for the next run. With no run it is `Coordinator.use_link`, and `EventBus.add_before_end` puts it in the log of the run that is over, so a refreshed page has it. The matches are on record or cost one search a press (`try_again.look_around`), never while YouTube refuses. |
| `src/to_check.py` | The Library's "Check matches" (#42): a search that isn't sure keeps its best five on the track (`close`, from a score of 0.5 up); three are shown there, all five on Live (#356). "Use this" is `chosen`; "None of these" adds them to `not_these`, which `find` leaves out from then on. |
| `src/playlist_page.py` | The rows of a playlist's page (#206): the files in its folder, with the names and places its record has for them. |
| `src/listening.py` | Every playlist with the songs that are there (#327), for the page that plays them: the playlist page's own rows, no song file read. |
| `src/combined.py` | Which playlists are combined into one (#386), in `.web/combined.json`: a name, a folder nobody else has, and the playlists in order. |
| `src/combining.py` | Makes the files follow it: `settle`, before the lanes start and after them, never beside them. Each playlist keeps its own record, folder name and files; the record says `combined`, its songs `place` (the number in the combination, which `plan_for` goes by) or `double` (another one has it: the file waits in `.doubles/`, never deleted). New songs land in their playlist's own folder first. Renames only, written down in `.state/combining.json` before the first: a test cuts it off at every step. |
| `src/combined_page.py` | What the pages say about them (#387): one row in Links and the Library, and one page with a heading for each playlist, whose own pages lead there. A song's row names its own playlist's folder, because two of one service can have the same song. `PuttingInOrder` makes the files follow a change at once: the page waits for the moves, and a run that starts meanwhile takes over the tags. |
| `src/groups.py` | Groups of playlists (#292), in `.web/groups.json`. The page does the rest: Links shows one and its run bar sends that group's links. Links forgets which one was shown on a reload, so a forgotten group never leaves playlists out. |
| `src/pins.py` | Pinned playlists (#291): at the top of the Library, and first in their service's lane (`Coordinator.process_all`). In `.web/pins.json`. |
| `src/spreadsheet.py` | The Library's "Save as spreadsheet" (#296): every song on record as a CSV that Excel reads as UTF-8 and never as formulas. |
| `src/run_report.py` | What a run did in each playlist, names included (#36): kept with the job in `jobs.json` (`changes`), shown under its row in History. |
| `src/preview.py` | What a run would do (#34): Preview and `--dry-run`. The lanes' own `plan()`, in a temporary copy of `downloads/` with empty files for songs, so the real folder is only read. |
| `src/event_bus.py` | Replayable log: every event has a seq; readers keep cursors. |
| `src/events.py` | Every event type, and which ones may be shed. |
| `src/web_progress.py` / `src/tui.py` | What a run reports as it goes (`DownloadProgress`): to the EventBus for the page, or the CLI's `--tui` bars. |
| `src/web_handler.py` | A run's log lines, to its EventBus. |
| `src/job_manager.py` | Singleton: current job, FIFO queue, cancel event, history. |
| `setup.ps1` / `installer/` | Everything the app needs into its own folder (`.tools/`, both environments), and Inno Setup's wrapper around it for people without a terminal (#269). `installer.yml` builds, installs, updates and uninstalls it on a throwaway Windows, also as somebody who isn't an administrator (`try-plain.ps1`, #346), and after a merge into `main` it publishes both through `publish.yml`, the only job in the repo that may write to it (#281). The .dmg is made on an Intel Mac (`mac-build`): GitHub runs out of those with Apple's chip (#337). A new top-level file the app needs goes in `multi-mp3.iss` too (a test compares). Both propose `Documents\Multi-MP3` for the songs (`Music` where OneDrive has Documents); a set-up with a `.env` or a `downloads` folder keeps its own (#282). |
| `setup.sh` / `mac/` | The same for a Mac. `main.swift` is the menu bar app (`tray.ps1` and the installer in one): it copies the code it carries to `~/Library/Application Support/Multi-MP3` and runs `setup.sh` there, because macOS runs a fresh download from a read-only place and an update replaces the app. `.mac-app` there holds the version that is set up. Songs go to `~/Music/Multi-MP3`, not Documents, which iCloud can have. `build.sh` makes the .dmg on macOS only; from Windows, WSL's `swiftc -typecheck` with xtool's macOS SDK checks the Swift. Signed ad hoc, so macOS wants "Open Anyway". A new top-level file goes in `FILES` in `build.sh` too. |
| `src/desktop.py` | The server behind `tray.ps1`'s icon by the clock (#28) and the Mac's. Stops when its standard input closes: Windows can't send Ctrl-C to a program without a window. That input is kept from the programs it starts, which would hang on it. |
| `src/site_guard.py` | Refuses requests from other websites (Origin) and under names that aren't ours (Host), and puts the security headers on every answer. A page's own `<script>` needs `nonce="{{ nonce }}"`, and inline `on…=` handlers don't run. |
| `src/shortcut_key.py` | The key an iPhone Shortcut starts a run with (#309): `/api/shortcut` and nothing else, which `BasicAuth` lets through because it asks for the key itself. Only the key's hash is kept, in `.web/shortcut-key.json`. |
| `src/web_input.py` | The size of a request (1 MB) and the shape of each JSON body; a wrong one gets a 422 in a sentence. |
| `src/notify.py` | ntfy / Discord ping on run end (`NOTIFY_URL`). |
| `src/places.py` | System's "Songs and links file" (#348): `OUTPUT_DIR` and `LINKS_FILE`, checked, written to `.env` and used at once (`api_move` in `web_app.py` puts `DEFAULT_OUTPUT` and `DEFAULT_LINKS` somewhere else, so read those when they are needed, never keep a copy). Moves nothing. Only from the same computer: who can change these can have any folder written to. |
| `src/youtube_account.py` | System's "YouTube account" (#367): the linked sign-in, in the user's own folder (never `downloads/`), and `Account`, one per run, which says who asks YouTube. A guest first; after "not a bot" the account for the rest of the run, after an age limit for that song only (the owner's pick: YouTube can block an account). `YOUTUBE_COOKIES` goes before it, for every song. No cookie in a log, an answer or an error. Only from the same computer. |
| `src/youtube_window.py` | Its sign-in window: Chrome or Edge with an empty profile, and nothing connected to it while a person signs in, because Google can refuse a window a program is connected to. Read after it is closed, then the profile is deleted. On a Mac closing a window doesn't quit the browser, hence ⌘Q. |
| `src/new_version.py` | System's first block (#308): is a newer release out, and the titles of the PRs in it. Asks GitHub at most once a day, or when somebody presses "Check for updates" (#342), and a newer one is a button at the top right of every tab (#347, `showNewer` in `system.js`). The number only counts in an installed copy, where `installer.yml` writes it; a checkout asks git, Docker and other copies go by the date of their files. |
| `src/updater.py` | The Windows and the Mac app update themselves (#336): the file of the newest release, checked against GitHub's SHA-256, when nobody has used the page for half an hour (`LastUse` in `src/desktop.py`) or from System's button. The server then ends with `EXIT_CODE`, and `tray.ps1 -Install` or `main.swift`'s `takeOver` puts it in place. On a Mac only the code in Application Support is replaced, never the app in Applications, which macOS guards: a change to `main.swift` itself reaches people only with a new .dmg by hand. |
| `src/music_app.py` | On a Mac, new songs go into the playlist of the same name in Apple's Music app (#338), after a run from the page and off until switched on (`.web/music-app.json`). By AppleScript, so macOS asks once. It only adds: `given` holds what went in, and what a person deletes there never comes back. Windows has nothing like it: Apple's app there can't be scripted. |
| `src/iphone.py` | The playlist page's "Send to iPhone" (#384): `look` says what would change, `send` does exactly that look. Drives rustunes, one run of it per step, songs in groups (#400: fifty, or 200 MB); Stop waits for the group in hand, because a transfer that is cut off has to be settled on the phone. YouTube's chapters and the number in the sort title go out of the copy that is sent. The playlist's cover goes along with every change of it (#397), square and as a JPEG; one that somebody put on it there stays, told apart by its number. A song is deleted there only when its better copy has arrived, or when the box that names it was ticked. Tested against a made-up phone in `tests/`. The program is our fork's release `multi-mp3-N`, which GitHub builds from one commit and `setup.ps1` and `setup.sh` fetch by its SHA-256 (#382): to bring a change in the fork to people, tag it there and change those lines. On Windows it runs on Cygwin's DLL, so paths go as `/c/…` and its folders are named for it (`tools.rustunes_env`); its record of each phone is in the user's own folder. Both installers' tries run it without a phone (`scripts/try_phone`). A later sync by Apple's own program (the Finder, Apple Devices) can delete what was sent, so the first look at a phone and `/iphone` say so, and neither ever says to press Sync there or to untick its music (#389). |
| `src/on_phone.py` | Which songs and playlists are on an iPhone (#383), one record per phone, and what a second send has to change (`OnPhone.plan`). It counts only as far as the phone still lists the numbers in it; anything else is looked for there by title, artist and length before it is sent. CopyTrans sent a song once for each playlist, so a playlist keeps the copy it has. What a person added on the phone stays. Talks to no phone itself. |
| `src/plugged_in.py` | System's "Update your iPhone" (#390): a thread asks Apple's service on this computer which iPhones are on a cable, every 10 s and only while a switch is on, and calls `IPhone.bring_up_to_date`. Nobody has seen what that would do, so it only adds songs and orders playlists: what left a playlist is kept in the phone's record (`left`) until somebody says delete or keep, a better file waits for a press, and a playlist with files missing here is left alone. It waits for a run and for CopyTrans. Its messages are lines of JSON on the server's output (`--notices`), which `tray.ps1` and `main.swift` show. |
| `src/space.py` | System's "Space" (#310): the size of songs, `_removed/`, `.partial/` and the rest. Counted by a thread and kept 10 minutes; the page shows the last count meanwhile. |
| `src/removed.py` | System's "Removed songs" (#141): what is in `_removed/`, and deleting what left over N days ago. A stray counts from the day it was first seen there (`.cache/removed-seen.json`), never from its file date. |
| `src/maintenance.py` | Versions, one-click yt-dlp update (pip, or uv in uv-built envs), cleanup. |
| `src/downloaders/ytdlp_engine.py` | yt-dlp as a library: resolve → reconcile → queue → workers → staging → promote. |
| `src/downloaders/spotify.py` | spotdl command, track list from songs, file matching, set-aside/restore, reconcile, YouTube-search recovery. |
| `src/downloaders/spotify_lane.py` | The Spotify flow: handshake → record → tidy → copy duplicates → set aside → spotdl → recovery → reconcile → restore → tidy → finish. |
| `src/downloaders/spotify_page.py` | A link's songs from Spotify's embed page, for when spotdl never got as far as listing them (#48): `SpotifyLane._without_spotdl` then searches YouTube for each one still to do. |
| `src/downloaders/spotdl_runner.py` | Runs inside spotdl's venv; must not import `src`. |
| `src/downloaders/soundcloud.py` | client_id resolution/cache, title + length backfill, engine profile. |
| `src/downloaders/applemusic.py` | Apple Music engine profile (#47): `read_playlist` gets the songs from the shared playlist's page, and the engine searches YouTube for each (failure kind `search`). At YouTube's pace, on its limiter. |
| `src/downloaders/page.py` | Fetching a service's web page and the JSON in it, for the two above. |
| `src/downloaders/youtube.py` | YouTube engine profile (`youtube_args`), and `YouTubeMatcher`: search → score → download, for the fallback and Spotify recovery. |
| `src/downloaders/sponsorblock.py` | `open_ydl`: a YoutubeDL that asks SponsorBlock what to cut, and never fails because of it. |
| `src/downloaders/base.py` | Subprocess runner (spotdl) with handshake, kill-tree. |
| `src/downloaders/spotdl_output.py` | What spotdl's lines mean (`SpotdlOutput.parse`), its errors file, the handshake's markers. |
| `main.py` | The command line: a run, `--status` and `--reset`. |
| `web_app.py` | REST + SSE + pages. User paths go through `_safe_path()`. Optional `BasicAuth` (pure ASGI). |
| `templates/index.html` / `static/style.css` | The SPA's page and its single token-based stylesheet. |
| `static/js/` | The page's scripts (vanilla JS, no build step), one per tab (#312): `helpers.js` (what Listen uses too), `common.js` (the tabs, the status at the top), `links.js`, `live.js` (`handleLiveEvent`), `pick.js` (Live's missing songs: first in the list, open to their matches), `library.js`, `history.js`, `system.js`, and `start.js`, which opens the page. Plain scripts that share their names and load in that order: at the top level a script can only use what an earlier one has. `playlist.js` is the playlist page's, with `iphone.js` for its "Send to iPhone" panel, and `listen.js` that of `/listen` (#328, `templates/listen.html`): one page whose views are hashes, so the music goes on; the drawings are in `design-archive/2026-12-27-listen/`. |
| `src/page_files.py` | Serves those and the stylesheet from memory, as they were at the start, under an address with their fingerprint (`{{ own('js/links.js') }}`): a page never runs with a script of another version. So a change to them needs a restart, like one to a template. |
| `templates/iphone.html` | `/iphone` (#343): the guide's steps from the songs to the phone, for Windows and for a Mac, without a script. A test compares what it says to press with `docs/getting-started.md`: change both. |
| `templates/_*.html` | What the pages share: the start of the head, the icon sprite, the brand mark. |

### Event protocol (backend → UI)

SSE at `/api/jobs/{id}/events`. Every message has `id: <seq>`; a fresh
connection replays from 0 (that's how a refreshed page rebuilds the Live tab),
`Last-Event-ID` resumes. The bus stays readable 15 min after the job ends.
A browser has six connections for all its tabs, and a stream keeps one: hidden tabs share two
(`followRun`), and the others ask with `?after=<seq>&once=true` at each poll (#306).

- `job.started {links: {provider: [urls]}, speed}` — lays out every playlist.
- `link.started {provider, link, name, total_tracks, queued}` — `queued: true`
  when resolved, again without it when the first track starts.
- `link.metadata {provider, link, tracks:[{num,key,title,placeholder,artists,id,status,error}]}`
  — full list with saved statuses; Spotify re-sends it after reconciling.
- `link.complete {provider, link, name, code}` — 0 done, 1 failed, 2 partial,
  3 cancelled, 4 gone at the source (`src/models.py`).
- `track.progress {provider, link, event, ...}` — `track`, `track_active`,
  `track_complete` (engine: exact `index`; may carry `copied`/`recovered`, and
  `match {url,title,channel,score}` when the file came from a YouTube search),
  `track_failed` (`unavailable: true` for gone-at-source), `track_retry`,
  `searching`, `tally`, `error`. A song picked by hand (#356) is named by its `key` in the record: `track_waiting`
  (in line, with the match's `title`), `track_picked` (downloading), then `track_complete` or `track_failed`.
- `track.log {provider, link, line}` — per-playlist output. Sheddable.
- `provider.cooldown {provider, seconds, rate, reason}` / `provider.rate`.
- `youtube.refused {linked}`: once a run, when YouTube refuses and there is no account to go on with
  (`linked`: there is one, and YouTube no longer accepts it). Live's "Link YouTube" notice.
- `log {message}` — global log.
- `job.completed|partial|failed|cancelled {status, title, summary, counts, started_at, finished_at, advice}`,
  then `done`.

The types are listed once, in `src/events.py`: `EventBus` keeps every state event and
caps the log lines. Add a new type there and to `handleLiveEvent`; the tests check both.

### UI rules (`index.html`, `static/js/`)

- **Performance:** nodes are built once (`mk()`, `icon()`) and patched with
  `setText` / `setAttr` / `setIcon` / `setWidth`. Per-event work is O(1) (title
  and id indexes, `_pendingCursor`, `_dirty` sets); track rows are only built
  when a playlist is expanded. No `innerHTML`, `DOMParser` or the like — ever: the browser refuses them (trusted types, `render_template`). No `<form>` in every row
  of a list: 5,000 took Edge 87 s (#306).
- **Accessibility:** expanders are `<button aria-expanded aria-controls>`, tabs
  are a real `tablist` with arrow keys, status changes go through
  `#run-status` / `announce()`, failure reasons are visible text (not
  tooltips), touch targets ≥44px on coarse pointers (the From and speed chips 40px; `tests/browser_smoke.py` measures them). Lighthouse a11y is 100.

### Design system (`static/style.css`)

Committed direction, verified with the Impeccable and Hallmark audits
(`docs/design-audit.md`):

- **Tokens only.** Every colour is a `:root` variable, redefined once for light
  under `:root[data-theme="light"]`, which `_head.html` sets from the device or System's choice (#302). Warm graphite neutrals, one ice-cyan
  accent (deliberately none of the provider brand colours), `--ok` / `--warn` /
  `--bad` only for state. All pairs ≥4.5:1 in both themes.
- **Type:** Bricolage Grotesque (headings, controls), system UI (dense lists),
  JetBrains Mono only for counters that tick, columns of numbers and logs, never
  for a number inside a line of text (#257). Fonts self-hosted in `static/fonts`.
- **Icons:** the inline SVG sprite (Lucide geometry) + real provider logos.
  No emoji or Unicode glyphs as icons in the UI.
- **Banned (Hallmark/Impeccable tells):** coloured side stripes, gradients,
  coloured glow shadows, hover lifts, `transition: all`, nested bordered
  cards, uppercase letter-spaced labels, eyebrows, "..." instead of "…".
- Motion: only the in-flight track/playlist spins; `prefers-reduced-motion`
  stops it (state stays readable from colour + word).

## downloads/ layout

```
downloads/
├── <Playlist>/(0001) Song.mp3          every provider (Spotify albums: track number)
├── <Playlist>.m3u8                     its songs in order, relative paths (ours only if it has our mark)
├── .doubles/<Playlist>/                songs a combination has from another of its playlists (`src/combining.py`)
├── _removed/<Playlist>/                songs that left the source playlist
├── multi-mp3.log                       command-line runs, 2 MB and three older ones (was spotdl.log)
├── .state/liked-songs.json             the songs of Spotify's Liked Songs, from the file brought in (`src/liked.py`)
├── .web/iphone.json                   which iPhones are updated when plugged in, and how that went (`src/plugged_in.py`)
├── .state/iphone-<hash>.json           what is on that iPhone (`src/on_phone.py`); only a hash of the phone's number
├── .state/<provider>/<slug>-<hash>.json  progress records (.bak: before the last save; .corrupt-<time>: a damaged one, kept)
├── .archive/      legacy SoundCloud archives — imported into .state once
├── .cache/        soundcloud-client-id.txt, ratelimit-<provider>[-careful].json, yt-dlp/
├── .partial/      engine staging (<provider>/, chosen/ for a song from a link) + spotify-set-aside/<key>/
├── .metadata/     playlist JSON
├── .icons/        cover art (Spotify: first song's art; engine: playlist thumbnail)
├── .errors/       spotdl --save-errors files
└── .web/          jobs.json, pins.json, groups.json, combined.json, shortcut-key.json, links.txt.bak1-3 (before each save from the Links tab) + per-job input files (deleted when the job ends) + running-<id>.lock, one per run, so no other process cleans up after it (`src/in_use.py`)
```

Folder names must stay byte-identical to what earlier versions produced, or a
run re-downloads the whole playlist into a new folder. The engine computes them
with yt-dlp's own `%(playlist)s` / `%(playlist_title)s` templates; a dry run
against the real library confirmed every folder matches.

A name that never worked is changed (`usable_folder`, #303): "..", "???" on Spotify, one of our own
folders ("_removed"), over 255 letters, and on Windows "nul" or a new folder ending in dots.
A full disk (`disk_is_full`, the `full` failure kind) stops the lane: what is left stays to do.

Two playlists of one name (`src/folders.py`): the older record keeps the plain
folder, the other gets `Music (2)` for good. Only the folder is suffixed, never the
album tag. `claim_folder` runs under `store.folder_lock` with the tidying after it,
and hands tidy the `foreign` files (other records' own), which are copied, never
moved, renamed or replaced. One playlist under two links (two records) still shares.
spotdl is told the suffixed folder in the handshake's reply.

File names are free to change. The engine still downloads with the old outtmpl
(that template is what computes the folder), spotdl still writes
`NNN Title - Artist.mp3`, and `tidy` renames to the final name. Files from
earlier versions are renamed the first time their playlist runs.

### Apple Music output (`src/naming.py`, `src/finisher.py`, `src/loudness.py`)

- **Plan per track** (`plan_for`): TIT2 = clean title (`clean_title` strips
  "(Official Video)", "[FREE DL]", ".wav", splits "Artist - Song"), TSOT =
  `(0001) Song`, engine providers also TALB = playlist, TPE2 = playlist
  uploader, TRCK = position. Spotify keeps spotdl's album/track tags. The plan's
  `sig` is stored on the track (`tagged`) so unchanged tracks cost nothing.
- **Tags are named by ID3 frame everywhere** (plans, records); `src/songfile.py` maps them
  to MP4 atoms for an .m4a (TSOT is `sonm`, the gain marker a freeform atom). It tells the
  two apart by content, because tags are written to temp files whose suffix says nothing.
  Ask `is_song()`, never `suffix == ".mp3"`.
- **Tags stay ID3v2.3** (what the library and iTunes use). mutagen's v2.3
  conversion deletes TSOT, so `write_tags` loads with `translate=False` and
  saves in the tag's own version. Never use `update_to_v23()`.
- **Levelling** shifts every granule's global_gain (1.5 dB/step) toward
  −14 LUFS, capped by sample peak when turning up; granules with gain < 56 are
  inaudible and clamped. Every change is re-measured before the swap, and the
  original mtime is kept. `TXXX:MULTIMP3_GAIN` marks a file as done (record:
  `gain`). A measurement that fails raises `MeasureError` and marks nothing, so the next
  run tries again; only real silence is `+0` (#120). After three such runs the song is left alone
  until its file or its tags change (`stuck` on the track, #133). New engine downloads are finished in staging before `_promote`;
  everything else goes through the `Finisher` pool, which the run waits for at
  the end (Stop leaves the rest for next run).
- **Undoing it** (#131): the marker holds all steps applied and the target, so another
  `LEVEL_TARGET_LUFS` levels a song again from where it is, and "Remove levelling" on System
  takes the steps off again. Only with `LEVEL_VOLUME=0`: the next run would put them back.
  Nothing else may write meanwhile, so runs and resets are refused until it is done.
- **Levelling an .m4a** (`src/aac.py`): the second channel's gain sits after the first
  channel's last Huffman codeword, so each frame has to be read, ~1.5 s of pure Python a
  song. That was slower than two providers download, and it held up the web page, so it runs
  in up to four helper processes that live as long as the run (`shift_gain_apart`, #18).
  AAC-LC, mono or stereo, 32 kHz and up; anything else raises `UnsupportedError` before a
  byte changes and is marked `+0 (left as is: …)`.
- **Matching files to tracks** (`match_files`) needs the number *and* a name
  that fits the title. Number-only matching handed files to whatever song had
  moved into that position, and tidying would retitle them as the wrong song.
- **Removed songs**: `sync_tracks` moves dropped tracks (with files) to the
  record's `removed`; `tidy_playlist` moves their files to `_removed/` and
  back if they return. It also sweeps numbered files that fit no track, but
  never on first sight, never in a folder another record shares, and never a
  file newer than the run's start.
- **The spotdl runner runs with `-X utf8`** and prints the song list
  ASCII-escaped: under `-I` on Windows it printed cp1252, and "Inéz" was
  recorded as "In\ufffdz". Titles containing U+FFFD are never written to files
  (`known()`).

### Never lose an existing file

Reset means "re-download over the existing MP3s", and the old copy must survive
until its replacement is complete. This bit us once:

- **Engine:** yt-dlp with `overwrites=True` deletes the existing file *before*
  downloading. Workers download into `.partial/<provider>/`;
  `YtDlpEngine._promote()` atomically replaces the real file when done.
- **Spotify:** spotdl's ffmpeg writes in place and deletes the output if
  conversion fails; a hard-link backup would be truncated too (same inode). So
  `set_aside_stale()` *moves* old copies of to-do tracks into
  `.partial/spotify-set-aside/<key>/` (with a manifest) and `restore_stale()`
  moves back any without a fresh replacement. After an unclean exit,
  `reconcile(check_truncation=True)` deletes files much shorter than the song.
- **Copies between playlists** (`dedupe.copy_track`) and **recovery searches**
  write to a temp name and swap in only when complete.
- **Tagging and levelling** (`finish_file`) build the new file beside the old
  one (`.<name>.finishing`), re-measure it, check the original didn't change
  meanwhile, then `os.replace`. Cleanup removes leftover `.finishing` /
  `.copying` temp files.
- **Renames** (`tidy._move`) use `os.rename`, which refuses to overwrite on
  Windows, plus a unique-name fallback. Nothing tidy does deletes a file:
  strays go to `_removed/`, which only the owner empties (System, behind a confirm). The one delete is `replace_superseded`, the old copy
  of a re-downloaded track under its old name, only after the new file is in
  place and only if no other track owns it.
- **Reset keeps each track's `file`**, so a re-download under a new name
  replaces the old copy instead of sitting next to it.

## Provider gotchas (each one cost a debugging session)

**SoundCloud**
- Rate-limits hard. Once tripped, *every* further request fails (403/429) and
  continuing extends the block — stop fast and cool down; never keep going.
  yt-dlp's source estimates ~600 API requests / 10 min; a track costs ~2–3.
- `client_id` is scraped from soundcloud.com's JS; that page is heavy. We
  resolve it ourselves (90s timeout), cache it daily in `.cache/`, and seed
  yt-dlp's cache with it.
- The playlist API returns full data for only the first few tracks; titles are
  backfilled via `/tracks?ids=` in batches of 50.
- Files are tagged album = playlist, album artist = playlist owner, track =
  position (`plan_for`); copies into another playlist are retagged.
- **DRM:** SoundCloud streams many label/distributor releases only as
  `ctr-`/`cbc-` encrypted HLS, and yt-dlp refuses them ("This video is DRM
  protected" — 13 of GYM BANGERS' 182, mostly Ryan C.). That's the `drm`
  failure kind: never retried on SoundCloud, looked for on YouTube instead
  (`YtDlpEngine._from_youtube`); the record keeps `drm: true` so later runs
  skip SoundCloud for it. The uploader is often the producer ("Darko" by Ryan
  C. is Freddie Dredd's), which is why matching leans on the length.
- Playlist entries carry no length; the backfill's `/tracks?ids=` call records
  `duration_ms` (0 = asked, SoundCloud didn't say), once per track.
- yt-dlp's SoundCloud `track` field is just the upload title again; only its
  `artists` (a label's publisher metadata) adds anything. YouTube's `track` is
  the real song (YouTube Music / "Music in this video") and is used as the title.

**YouTube**
- yt-dlp prints `Destination:` twice per track; needs Deno + `yt-dlp-ejs`.
- Playlist URLs are usually `watch?v=…&list=…` — the key is the `list` id.
- **Search** (`YouTubeMatcher.find`): a flat `ytsearch10:` is one request and
  carries title, channel, length and views. YouTube Music's search URL returns
  titles only (no artist, no length) — useless for matching. A query with a
  swear word in it returns *nothing*, so the second query leaves those out.
- The searches and their downloads go through the YouTube lane's own limiter (`Coordinator._matcher`,
  `YouTubeMatcher.turn`). Only "nothing close found" makes a song unavailable for good; a YouTube that
  refuses or a dropped connection leaves it failed, so the next run looks again (#65).
- Recovery used to take `ytsearch1:` on trust. Never go back to a blind first
  result: it's often a music video with a skit, or a slowed + reverb edit.

**Apple Music** (#47)
- The shared playlist's page has everything as JSON (`serialized-server-data`), `trackCount` included. When it
  lists fewer songs than that, none on record counts as gone (`with_known`). Its audio is encrypted: never touch it.
- `subtitleLinks` has the artists one by one; `artistName` joins them with commas and "&", which can't be undone.
- **Bandcamp** is not here because it answers yt-dlp with a bot check (yt-dlp#17618). Don't work around that.

**A playlist that is gone** (#38)
- A 404, "does not exist" or "is private" for the whole playlist sets `gone_at` on its record: said once,
  then skipped, files kept. A run of that one playlist alone, Retry, or a reset looks again. A link with no
  record yet stays a failure (more likely a typo).
- spotdl says "not available or not accessible" for every odd answer, so `spotdl_runner.py` reads Spotify's
  own `NotFound` (`tell_when_gone`). YouTube answers a malformed list id with HTTP 400, which isn't "gone".

**Spotify**
- **spotdl is the primary source** — no Spotify developer app needed. Spotify
  refuses development-mode apps whose owner lacks Premium (`403 … Active
  premium subscription required`), so the app no longer calls Spotify's API
  itself; `CLIENTID`/`CLIENTSECRET` are optional pass-throughs.
- **spotdl gets a second try** when it ends before listing the songs (#285): one timeout sent a 67-song playlist to the
  YouTube search. **Without spotdl** (#48) the list is Spotify's embed page: the first 100 songs, and nothing says there are
  more. Never take a song that isn't on it for one that left the playlist (`with_known`).
- **spotdl doesn't pace itself** (#369): six threads a playlist, and after a refusal it asks for every other song too.
  Three "confirm you're not a bot" in a row stop it (`SpotdlOutput.watch`). With a linked account it starts again;
  without one YouTube's limiter pauses, the songs stay to do, and the next playlist waits before any file is set aside.
- The track list comes from `spotdl_runner.py`'s handshake inside the same
  spotdl run. A separate `spotdl save` took 25+ min for 137 songs — never add a
  second metadata pass.
- **Run the runner with `-I -X utf8`.** As a plain script, its folder
  (`src/downloaders/`) goes first on `sys.path`, and spotdl's
  `import soundcloud` found our `soundcloud.py` — spotdl died on import. The
  runner also strips its own folder from `sys.path` as a second guard. `-X utf8`
  because `-I` ignores `PYTHONIOENCODING` (see Apple Music output).
- Must run spotdl with `--simple-tui` (the Rich TUI wraps lines and breaks
  parsing).
- Old flow: spotdl searched YouTube for every song *before* noticing the file
  existed (~10s/song). With the skip list, a fully-downloaded 135-track
  playlist re-checks in ~20s.
- spotdl only writes its own archive at the end of a run; the files on disk are
  the truth (`reconcile`).

## Configuration (env / `.env`)

README's table is written by `scripts/settings_table.py`: a new variable goes there, in `.env-example` and here (#184).

| Variable | Default | Purpose |
|---|---|---|
| `OUTPUT_DIR` / `LINKS_FILE` | `downloads` / `links.txt` | The page's paths, and the command line's when it isn't told (the daily sync, #269) |
| `NOTIFY_URL` / `NOTIFY_TOKEN` | — | ntfy topic or Discord webhook / access token for an ntfy server that asks for one |
| `WEB_USERNAME` / `WEB_PASSWORD` | — | Optional login |
| `WEB_BIND` | 127.0.0.1 | Compose only: the address the web UI's port is published on; `0.0.0.0` = the network (#169) |
| `ALLOWED_HOSTS` | — | Extra names the page may be opened under (`src/site_guard.py`) |
| `SPOTDL_BIN` / `SPOTDL_PYTHON` | auto | spotdl executable / its venv's Python |
| `RUSTUNES_BIN` | — | Our fork of rustunes, for "Send to iPhone" (`src/iphone.py`). Without it the one in `.tools/rustunes/`, once `_IN_THE_APPS` is on (#381) |
| `CLIENTID` / `CLIENTSECRET` | — | Optional, passed to spotdl |
| `SPOTIFY_WORKERS` / `SPOTIFY_THREADS` | 2 / 6 | Playlists at once / spotdl `--threads` |
| `YOUTUBE_WORKERS` / `_RATE` / `_MAX_RATE` | 3 / 30 / 60 | Engine workers, start + max tracks/min |
| `SOUNDCLOUD_WORKERS` / `_RATE` / `_MAX_RATE` | 3 / 20 / 40 | Same for SoundCloud |
| `APPLEMUSIC_WORKERS` | 3 | Apple Music songs searched for at once, at YouTube's rate |
| `SOUNDCLOUD_MIN_RATE` / `YOUTUBE_MIN_RATE` | 4 / 6 | The slowest the limiter backs off to, tracks/min |
| `SOUNDCLOUD_MAX_ATTEMPTS` / `YOUTUBE_MAX_ATTEMPTS` | 3 | Tries per track before failed |
| `SOUNDCLOUD_CLIENT_ID` / `_TIMEOUT` / `_AUTH_TOKEN` | — / 90 / — | client-id override, lookup timeout, OAuth |
| `YOUTUBE_YTDLP_OPTS` / `SOUNDCLOUD_YTDLP_OPTS` | — | yt-dlp options as JSON, merged under the engine's own (#54). Never log their values: a proxy can hold a password |
| `YOUTUBE_SPONSORBLOCK` | 1 | Cut the non-music parts out of music videos (#53). `sponsorblock.py` wraps yt-dlp's own step, which fails the song when the service is down |
| `YOUTUBE_COOKIES` | — | A cookies.txt for age-restricted videos (#52), relative to the cwd or `downloads/`. Each yt-dlp instance gets a copy in memory: given the file, yt-dlp rewrites it |
| `AUDIO_QUALITY` / `AUDIO_FORMAT` | standard / m4a | `small`, `standard`, `best` (MP3 only); the map is `_QUALITY` in `src/settings.py`. Format: `mp3` or `m4a`, see below |
| `LYRICS` | 1 | Look up lyrics on/off (`src/lyrics.py`) |
| `UPDATE_CHECK` | 1 | Ask GitHub for a newer release (`src/new_version.py`) |
| `AUTO_UPDATE` | 1 | The Windows and the Mac app install it by themselves (`src/updater.py`) |
| `ACOUSTID_KEY` / `ACOUSTID_USER_KEY` | — | The application's key and the person's (`src/acoustid.py`). From 2027 AcoustID refuses a lookup without the second |
| `LEVEL_VOLUME` / `LEVEL_TARGET_LUFS` / `LEVEL_WORKERS` | 1 / −14 / half the cores, ≤4 | Lossless volume levelling on/off, target (−30 to −5), parallel ffmpeg (1 to 16) |

Numbers, choices and switches go through `settings.read_env`, whose tables hold each one's default and range:
add a new one there. A value that makes no sense means the default, and `problems()` says so at the start of
a run and on System (#132).

**Format:** AAC .m4a since #219; `AUDIO_FORMAT=mp3` goes back to MP3. The owner tested AAC
.m4a (and Apple Lossless) through CopyTrans → Apple Music on 2026-12-19: plays, clean title,
artist, album, cover, and the sort title (`sonm`) keeps playlist order (#16), and said to make
it the default once the engine and tags (#218), spotdl (#220) and levelling (#219) were built.
AAC is SoundCloud's (160 kbps) and YouTube's (128 kbps) native codec, so keeping it skips a
lossy re-encode and is ~35-45% smaller. spotdl gets `--format m4a --bitrate disable`: any
bitrate there makes it encode again. Existing MP3s are never converted, and a playlist can hold
both. A source with no AAC is encoded to it (never Opus: Apple Music can't play it), except an
MP3-only SoundCloud track, which stays an MP3. `--quality` only matters for MP3 and that encode.

## Windows notes

- Shell is PowerShell 5.1: no `&&`; use `;` or `if ($?) { … }`. The Monitor
  tool runs **bash**, not PowerShell.
- **Never rewrite source files with `Get-Content`/`Set-Content`** — PowerShell
  5.1 reads UTF-8 as cp1252 and writes it back mangled. Use the editor tools.
- Python printing emoji to a pipe needs `-X utf8` (isolated `-I` ignores
  `PYTHONIOENCODING`).
- A folder whose name ends in a space (`downloads/Summer better sound like
  this `) can't be opened by PowerShell, and `Path.is_dir()` says False, though
  `os.listdir` works. Windows trims trailing spaces and dots from paths.
- `npx skills add … --copy` (symlinks need Developer Mode).

## Known issues and next steps

The to-do list is [GitHub issues](https://github.com/TC6IDM/Multi-MP3/issues), on the
[Multi-MP3 board](https://github.com/users/TC6IDM/projects/6): the `mmp-issues` skill logs and
works them, `mmp-sprint` works through them unattended. Don't keep a second list here. This file
holds the why and the gotchas, and names an issue where one matters (the list that used to be here,
logged 2026-10-10, became #4 to #18).

- **Built but not seen for real yet (#4):** the first full run with renaming and levelling (#5),
  playlist order in Apple Music on the iPhone (#6), accents in the Spotify record (#7) and the
  YouTube fallback (#8). Don't describe these as proven.
- **The owner's library** has backup and test folders in `downloads/` (#17). That's the owner's
  call; never delete without asking.

## Installed skills (`.claude/skills/`)

| Skill | Use it for |
|---|---|
| `impeccable` | `audit`, `polish`, … (its detector is `check.py page`); read `reference/craft-floor.md` before UI edits |
| `hallmark` | `hallmark audit <target>` — anti-AI-slop punch list |
| `frontend-design` | General frontend design guidance |
| `fastapi` | FastAPI idioms for `web_app.py` |
| `python-testing-patterns` | pytest patterns for `tests/` |
| `find-skills` | `npx skills find <query>` |
| `reverse-engineer-anything` | REA: how a built program works, from its files. Its tools are a separate MCP server (`npx rea-agents@latest setup`), set up per computer |
| `mmp-issues` | Log, pick up, finish and close GitHub issues; the Inbox; this repo's `config.mjs` |
| `mmp-sprint` | Work the board unattended within the usage budget |
| `mmp-untangle` | A read-only pass over one area, which logs each fix as an issue |
| `mmp-research` | An overnight look for what to fix or add, filed as issues |
| `mmp-visual-redesign` | Redesign a screen: mock-ups, the owner's pick, then build it (`design-archive/`) |
| `mmp-new-skill` | Start a skill, or share one through claude-workflow |
| `mmp-workflow-sync` | Release claude-workflow and sync every repo |

## Shared workflow library (claude-workflow)

The issue, Inbox and sprint scripts, the commit guard hook, their tests are **not written in this repo**: they come from the owner's `claude-workflow` repo (https://github.com/TC6IDM/claude-workflow, public) and are copied in by its `sync.mjs`. `.claude/workflow.lock.json` says which version this repo has.

- **Synced files (never edit them here):** `.claude/skills/mmp-issues/*.mjs` except `config.mjs`, `.claude/skills/mmp-sprint/*.mjs`, the `SKILL.md` files (generated, `mmp-workflow-sync` included), `.claude/hooks/guard*.mjs`, `.claude/hooks/permission*.mjs`, `.claude/hooks/repo.mjs`, `.claude/hooks/stay-awake.mjs`, `.claude/tests/*.test.mjs`. A hand edit is overwritten by the next sync, and `node <claude-workflow>/sync.mjs . --check` fails on it.
- **This repo's own files (edit freely, a sync never touches them):** `.claude/skills/mmp-issues/config.mjs` (repo, board, milestones, labels, names), `.claude/skills/mmp-issues/SKILL.repo.md` and `.claude/skills/mmp-sprint/SKILL.repo.md` (the repo-specific half of each SKILL.md: change these, then sync to regenerate `SKILL.md`).
- **To change how the shared system behaves** (a script bug, a new sprint flag, a guard rule, shared SKILL text): change it in `claude-workflow`, not here. There: edit and `npm test`; then the `mmp-workflow-sync` skill (`sync-all.mjs`) releases it and opens or updates a sync PR in every repo, on the owner's standing yes, without asking (2026-12-24). Fixing it only in this repo would be lost on the next sync, and the other repos would never get it.
- **To change only what is specific to this repo** (a label, a milestone, the Project number, the checks a sprint runs, the repo's rules in the SKILL text): edit `config.mjs` or the `SKILL.repo.md` file here. No library change.
- **Something in a shared skill or script wrong, missing or slow?** Fix it in `claude-workflow` yourself, without being asked, and release it when it is ready. How, and what still needs a yes (anything that loosens a guard, a permission or a "never"): the `mmp-workflow-sync` skill, "The library improves itself". Never patch the synced copy here except as a throwaway test, and revert it.
- **Behind?** `node <path to claude-workflow>/sync.mjs . --check` says whether this repo's synced files match the library. Run it before starting a sprint on a long-idle repo, and after pulling the library.
- **claude-workflow is public: nothing about this repo's users, secrets, data or private details goes into it (files, issues, PRs or commit messages). This repo's own values stay in its config.mjs and SKILL.repo.md files. Describe a problem by its shape.**
- The first-time setup of another repo is in `claude-workflow`'s README ("Adding a repo").
