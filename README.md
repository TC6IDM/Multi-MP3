# Multi-MP3 — Playlist Downloader (Spotify / Apple Music / YouTube / SoundCloud)

Keep **Spotify** (playlists, albums, tracks, artists), **Apple Music** (shared playlists, albums, songs), **YouTube** (playlists, channels) and **SoundCloud** (playlists) downloaded as clean, tagged songs in a local `downloads/` folder.

- All services download at the same time.
- A rate limiter knows when to back off.
- A per-track record means every run only fetches what's missing.
- A track that's in several playlists is downloaded once.

Two ways to run it:

| Interface | Best for | Quick start |
|-----------|----------|-------------|
| 🌐 **Web UI** | Managing links, watching progress, browsing your library | `docker compose up -d --build web` → <http://localhost:8080> |
| ⌨️ **CLI** | Scripting, scheduled runs, headless servers | `./run.sh links.txt` |

**New here?** [Getting started](docs/getting-started.md) goes step by step from nothing to songs on your iPhone, on a Mac and on Windows. Also: [Troubleshooting](docs/troubleshooting.md) · [Upgrading, backups and moving to a new computer](docs/upgrading.md)

---

## Quick Start

**1. Copy `links.example.txt` to `links.txt`** and add your links to it (one per line), or paste them into the web UI's **Links** tab. `links.txt` is yours alone: git ignores it. Without Docker, the app makes the file by itself.

```text
# Comments and blank lines are kept as they are
https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M Speed Garage
[My Mix](https://www.youtube.com/playlist?list=PLxxxxxx)
https://soundcloud.com/user/sets/my-playlist gym
#https://soundcloud.com/user/sets/old-one   ← a leading # switches a link off
```

**2. Run it** with the Web UI or the CLI below.

No accounts or API keys are needed: spotdl reads Spotify without a developer app. Everything in `.env` is optional; see [`.env-example`](.env-example).

---

## 🌐 Running the Web UI

```bash
docker compose up -d --build web     # then open http://localhost:8080 (needs Compose 2.24 or later)
docker compose logs -f web           # follow the server log
docker compose down                  # stop
```

### Without Docker

The app and spotdl live in **two separate environments**. Every spotdl release pins old versions of `fastapi`, `uvicorn` and `rich`, which would hold the web app back if they shared one. The app only ever runs spotdl as a separate program. [uv](https://docs.astral.sh/uv/) installs exactly the versions pinned in `uv.lock` and `requirements-spotdl.txt`:

```powershell
uv sync --extra web                                        # the app → .venv
uv venv .venv-spotdl
uv pip install --python .venv-spotdl -r requirements-spotdl.txt
./web.ps1                                                  # every time; on Mac and Linux: ./web.sh
```

`web.ps1` says what is missing, starts the page and opens it. Only this computer can open it, unless you add `-Lan` (`--lan`). `-Port 8081` uses another port. If Windows won't run scripts: `powershell -ExecutionPolicy Bypass -File web.ps1`.

**As an app** (Windows): get the installer from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases), or double-click `Multi-MP3.cmd` in this folder. The page opens in a window of its own and there is no terminal to keep open, only an icon by the clock. Right-click it to open the songs' folder, to have it start when you log in, to put it in the Start menu, and to quit. What went wrong is in `downloads/.web/server.log`.

**On a Mac** (macOS 13 or later): get `Multi-MP3-mac.dmg` from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases) and drag the app into Applications. Its icon is in the menu bar. macOS refuses the first start: [how to open it anyway](docs/getting-started.md#the-easy-way-on-a-mac).

Edge and Chrome can also install the page itself, from Docker too: the install icon in the address bar. On an iPhone it is *Share → Add to Home Screen*. That gives it an icon and its own window; the app still has to be running on your computer.

(No uv? Plain pip works too: `pip install -e ".[web]"` into one venv, and `pip install -r requirements-spotdl.txt` into `.venv-spotdl`.)

The app finds `.venv-spotdl` by itself; set `SPOTDL_BIN` if spotdl lives elsewhere. `ffmpeg` must be on your PATH. **Deno**, which yt-dlp needs for YouTube's JavaScript challenge, comes as a pip package, so there's nothing else to install.

### Updating

*System → This app* says when a newer version is out and what is new in it. It asks GitHub for the list of releases, at most once a day, and sends nothing about you or your music.

**The Windows and the Mac app update themselves**, from version 2.1.2 on: when nothing is running and nobody has used the page for half an hour, or at once with **Update available**, a button at the top right of the page when a newer version is out. **Check for updates**, on System and in the menu of the app's icon, asks GitHub right away. The app closes and opens again, which takes a minute or two. It only takes the file from this repository's releases, and only when it is exactly the one GitHub lists (its SHA-256). `AUTO_UPDATE=0` in `.env` leaves only the button, and `UPDATE_CHECK=0` turns all of it off.

Playlists, settings and music always stay. By hand, for an older version or when that didn't work:

- **Windows installer:** download the new one from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases) and open it.
- **Mac app:** quit it, download the new one from the same page and drag it into Applications.
- **A git checkout:** close the app, `git pull`, then `uv sync --extra web`.
- **Docker:** `git pull`, then `docker compose up -d --build web`.

### Every day by itself

Windows can download what is new in your playlists once a day, without the page being open:

```powershell
./schedule.ps1                 # every day at 4:00; -At 21:30 for another time
./schedule.ps1 -Remove         # stop doing it
```

It needs the set-up [without Docker](#without-docker), and works on the same `links.txt` and `downloads` as the page. If the computer is asleep at that time, it runs as soon as it is on again. While it runs, the page can't start a download, and it skips a day when one is going on already. The result comes to your phone if `NOTIFY_URL` is set, and is in `downloads/multi-mp3.log`.

On Mac and Linux, cron does it: `0 4 * * * cd /path/to/Multi-MP3 && .venv/bin/python main.py links.txt downloads --skip-if-busy`

### The tabs

| Tab | What it's for |
|-----|---------------|
| **Links** | Your playlists. Add by pasting a link, on any tab (it says first what is behind it, or why it isn't a playlist), rename with a label, switch one off without deleting it, take one off the list (**Undo**, or Ctrl+Z, puts the line back where it was), move one by its handle (drag it, use the arrow keys, or press it for buttons; comments in `links.txt` stay where they are), and see at a glance which are up to date (`Up to date · 182`, `14 of 182 to do`, `New`). Pick providers and a **Speed**, then **Download**. **Groups** (such as *Gym* or *Study*) show some playlists by themselves, and **Download** then takes only the ones in that group that are on; a playlist can be in several. **Combine** makes [one playlist of several](#several-playlists-as-one). *Spotify Liked Songs* brings those in [from a file](#spotifys-liked-songs). *Edit links.txt as text* is there for bulk changes. |
| **Live** | The run in progress: one section per provider with its download rate or rate-limit countdown and, once five songs are through, about how long is left (from how fast this run really goes), one row per playlist, and every track's state (downloaded, downloading, to do, failed with the reason, unavailable). **Refreshing the page mid-run rebuilds all of it**, and other tabs or devices can watch the same run. The browser's own tab shows how far it is (`42% · Multi-MP3`, with a ring for an icon), and how it ended until you look. |
| **Library** | Every playlist with its cover, progress, size and failures. **Resume**, **Retry failed**, **Reset**, search, sort (name, size, last change, failures), show one service, one group or only those with failures, **pin** the ones that matter most (they stay at the top, and go first among their service's playlists in every run), **Save as spreadsheet** (every song with its artist, playlist, service, status and link, as a CSV for Excel or Numbers), and **Failed tracks**: everything that couldn't be downloaded, why, and YouTube/SoundCloud search links to find it by hand. Click a playlist to play it in the browser. |
| **History** | Past runs: result, tracks done/failed/left, speed, and how long they took. Open one to see, for each playlist, which songs were new, came from YouTube, failed, or left the playlist, with a **Retry failed** of its own. |
| **System** | Whether a newer Multi-MP3 is out and what is new in it, where the songs and the links file are kept, versions, a one-click **yt-dlp update**, light or dark (automatic follows the device), notifications, a key to [start a run from your iPhone](#start-a-run-from-your-iphone), how much space everything uses, songs that left their playlists, and leftover cleanup. |

**Starting a run while one is going queues it.** It starts automatically when the current one finishes, and you can drop it from *Up next* on the Live tab. Starting the same run twice gives you the one that is already there. Only one run downloads at a time on purpose: two at once would double the request rate the limiters manage.

**Stop run really stops.** Tracks that are mid-download are dropped, everything finished is saved, and the rest stays recorded as still to do. Runs waiting in *Up next* wait until you press **Resume** there or start another run. Closing the server (Ctrl+C, `docker compose stop`) does the same first, for up to 45 seconds; runs waiting in *Up next* are dropped.

### Notifications

- **Browser:** allow notifications (System tab, or when you first press Download). You'll get one when a run finishes while the tab is in the background.
- **Phone:** set `NOTIFY_URL` to an [ntfy](https://ntfy.sh) topic (`https://ntfy.sh/<your-topic>`, then subscribe to it in the ntfy app) or a Discord webhook URL. *System → Send a test* checks it works. Runs from the command line send one too.

### Listen on your phone

**Listen**, at the top of the page, plays everything that is downloaded: your playlists by their covers, all songs, and a search. The music goes on while you look around.

On a phone the page has to be reachable first: start it with `./web.ps1 -Lan` (Docker: `WEB_BIND=0.0.0.0` in `.env`), set `WEB_USERNAME` and `WEB_PASSWORD`, and open `http://<your computer's address>:8080/listen` while the phone is on the same network. The songs stay on the computer, so it has to be on.

*Share → Add to Home Screen* on that page gives Listen an icon of its own. If the next song doesn't start there while the iPhone is locked, add it again with **Open as Web App** switched off (iOS 26): it then plays in Safari.

### Start a run from your iPhone

A Shortcut on the phone can start a run of everything that is on in Links, and say how it goes.

1. The phone has to reach the page: start it with `./web.ps1 -Lan` (Docker: `WEB_BIND=0.0.0.0` in `.env`), and set `WEB_USERNAME` and `WEB_PASSWORD` first. Open the page on your phone, at `http://<your computer's address>:8080`. If that works, the Shortcut will too.
2. On the phone, go to **System → Start from your iPhone → Make a key**, and copy the key. It is shown only once.
3. In the **Shortcuts** app, make a new Shortcut and add the action **Get Contents of URL**. The URL is `http://<your computer's address>:8080/api/shortcut`.
4. Open the action's options with the arrow. Set **Method** to **POST**. Under **Headers**, add one called `Authorization` with the key as its text.
5. Add the action **Show Notification**, showing **Contents of URL**. Name the Shortcut, and run it. The first time, the phone asks if it may connect to your computer.
6. To ask how a run goes, make a second Shortcut the same way, with the Method left at **GET**.

From there you can put it on the Home Screen, say its name to Siri, or let an Automation run it at a fixed time. The computer has to be on, and the phone on the same network.

The key can only do these two things. The page keeps a fingerprint of it, never the key itself. **Take it back** on System ends it at once. It travels unencrypted, like the login, so use it on a network you trust.

### REST API

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `GET` | `/`, `/playlist/{name}`, `/listen`, `/iphone` | The pages: the app, one playlist, everything to listen to, and how the songs get onto an iPhone |
| `GET` | `/api/status` | Running job, queue, tooling checks |
| `GET` / `PUT` | `/api/links` | links.txt as text and as entries (with each playlist's sync state). `PUT` takes `{text}` or `{entries}` (`moved: true` on one that was dragged to its place), plus the `version` that `GET` gave: 409 if the file has changed since |
| `POST` | `/api/links/restore` | Undo a removal: one of the `removed` that `PUT /api/links` answers with goes back to its place in the file |
| `POST` | `/api/links/parse` | Count the links in unsaved text |
| `POST` | `/api/liked` | Spotify's Liked Songs from a file, sent as the body: what it would add. With `?save=true` it does, and `&drop=true` takes out the songs it doesn't have |
| `POST` | `/api/links/check` | What pasted links lead to: name, songs and cover (Spotify's come with the first run) |
| `POST` | `/api/preview` | What such a run would do, changing nothing; takes the same as `/api/jobs` |
| `GET` / `DELETE` | `/api/preview/{id}` | How far that is and what it found / stop it |
| `POST` | `/api/jobs` | Start (or queue) a run: `{links, providers, speed, quality, format}` |
| `GET` | `/api/jobs`, `/api/jobs/{id}` | History / one run |
| `DELETE` | `/api/jobs/{id}` | Stop the running job and pause the queue, or remove a queued one |
| `POST` | `/api/queue/resume` | Go on with the queue after a stop |
| `GET` | `/api/jobs/{id}/changes` | What that run did in each playlist: songs new, from YouTube, failed, removed |
| `GET` | `/api/jobs/{id}/events` | SSE stream, replayable from the start; honours `Last-Event-ID` |
| `GET` | `/api/library` | Playlists with progress, size and cover |
| `GET` | `/api/state`, `/api/state/{provider}/{key}` | Progress records |
| `POST` | `/api/state/reset` | Forget progress: `{targets: [{provider, key}]}`, or `{}` for all |
| `POST` | `/api/state/retry` | Give failed and unavailable tracks another go |
| `POST` | `/api/state/song` | Ignore one missing song (`do: ignore`), or give it another go (`do: again`) |
| `POST` | `/api/state/song/name` | Give one song another title or artist: `{folder, provider, key, title, artist}`; an empty one goes back to the source's. 502 when its file couldn't be changed |
| `POST` | `/api/state/song/again` | Look for one missing song now: `{folder, provider, key}`, and `format` and `quality` as for a run. Answers when it is there, or 502 with why not; 503 while its service is refusing downloads |
| `POST` | `/api/state/song/link` | Download one song now from another YouTube or SoundCloud link: `{folder, provider, key, url}` |
| `POST` | `/api/live/matches` | The best five videos for one missing song of a playlist: `{provider, link, key}`. From its record, or with one search (always with `again: true`); 503 while YouTube is refusing |
| `POST` | `/api/live/retry` | Download that song from one of them, or from another link: `{provider, link, key, url, title}`, and `format` and `quality` as for a run. Answers when it is there, or `{waiting: true}` during a run, which then takes it along |
| `GET` | `/api/matches` | Missing songs YouTube has something close for, with up to three videos each. The answer goes to `/api/state/song/link`, or to `/api/state/song` (`do: none`) |
| `GET` | `/api/groups` | The groups of playlists |
| `PUT` | `/api/groups` | Make a group, or change the one called `was`: `{"name": …, "was": …, "playlists": [{"provider": …, "key": …}]}` |
| `DELETE` | `/api/groups` | Delete the group called `?name=…`; its playlists stay |
| `GET` | `/api/combined` | The combined playlists, each with its playlists and counts |
| `POST` | `/api/combined/look` | How many songs these would be as one, and how many are in more than one: `{"playlists": [{"provider": …, "key": …}]}` |
| `PUT` | `/api/combined` | Combine playlists, or change the combination called `was`: `{"name": …, "was": …, "playlists": [{"provider": …, "key": …}]}`. Not during a run |
| `DELETE` | `/api/combined` | Take the one called `?name=…` apart; no song is deleted |
| `PUT` | `/api/library/pin` | Pin a playlist, or unpin it: `{"provider": …, "key": …, "pinned": true}` |
| `GET` | `/api/library.csv` | Every song on record, as a spreadsheet |
| `GET` | `/api/listen` | Every playlist with the songs that are there, to play |
| `GET` | `/api/report/failed`, `/api/report/failed.txt` | Everything that couldn't be downloaded, with search links |
| `GET` | `/api/system`, `/api/system/levelling` | Versions and tools / how far "Remove levelling" is |
| `GET` / `POST` | `/api/system/places` | Where the songs and the links file are kept, and other places for them. Changing them only works from the same computer |
| `POST` | `/api/system/places/pick` | Opens the computer's own dialog to choose one in |
| `GET` / `POST` / `DELETE` | `/api/system/youtube` | Is a YouTube account linked (never the sign-in itself), link one with a `cookies.txt` as `{"text"}`, and unlink it. Changing it only works from the same computer |
| `POST` / `DELETE` | `/api/system/youtube/window` | Opens a browser window to sign in to YouTube, and closes it |
| `GET` | `/api/system/app` | Whether a newer Multi-MP3 is out, what is new in it, and how this copy is updated. `?check=true` asks GitHub now |
| `POST` | `/api/system/update-app` | Get it now: the Windows and the Mac app only. The app closes and opens again |
| `GET` / `DELETE` | `/api/iphone` | What is going on with the iPhone / forget how it ended |
| `POST` | `/api/iphone/look` | What sending a playlist would change on the iPhone: `{folder}`. Writes nothing there |
| `POST` | `/api/iphone/send` | Do what that look said: `{look, delete}`. `delete` also takes the songs off it that left the playlist |
| `POST` | `/api/iphone/stop` | Stop after the songs in hand |
| `GET` / `POST` | `/api/iphone/auto` | Which iPhones are updated when they are plugged in, and how that went / switch one: `{id, on}` |
| `POST` | `/api/iphone/left` | Songs that left their playlists meanwhile: take them off the iPhone or keep them, `{id, delete}` |
| `GET` / `POST` | `/api/system/music-app` | Do new songs go into Apple's Music app on this Mac / switch it: `{on: true}` |
| `GET` | `/api/system/space` | How much space the songs, removed songs, unfinished downloads and the rest use, and what is free. `?again=true` counts anew |
| `GET` | `/api/system/removed` | What is in `_removed/`, and how much of it left over 30, 90 or 365 days ago |
| `POST` | `/api/system/empty-removed` | Delete those: `{days: 30, 90 or 365}` |
| `GET` / `POST` / `DELETE` | `/api/system/shortcut` | The key for an iPhone Shortcut: when it was made and last used / make a new one, answered once / take it back |
| `POST` / `GET` | `/api/shortcut` | With that key as the `Authorization` header: start a run of everything that is on in Links / how it goes. Answers in one plain sentence |
| `POST` | `/api/system/update-ytdlp`, `/api/system/cleanup`, `/api/system/remove-levelling`, `/api/system/test-notification` | Maintenance |
| `GET` | `/api/files`, `/api/files/{path}/download`, `/api/files/{path}/tags`, `/api/covers/{name}` | File browser, song streaming, a song's tags in words, cover art |

A request with something wrong in it gets an error status and `{"detail": "what is wrong"}`. A body can be 1 MB at most. Interactive docs are served at `/docs`.

---

## ⌨️ Running from the Command Line

```bash
./run.sh                        # Docker: builds the image, uses links.txt
./run.sh links.txt --speed fast
./run.ps1 -InputFile "links.txt" --speed careful
docker compose --profile cli run --rm cli
python main.py links.txt downloads/        # without Docker (see setup above)
```

```
python main.py [input] [output] [options]
```

| Argument / Flag | Default | Description |
|-----------------|---------|-------------|
| `input` / `output` | `links.txt` / `downloads` | Links file / output directory (`-i` / `-o` also work) |
| `-s`, `--speed` | `balanced` | `careful`, `balanced` or `fast` |
| `-q`, `--quality` | `standard` | `small`, `standard` or `best` (see [Audio quality](#audio-quality)) |
| `-p`, `--parallel` | — | Does nothing; kept so that old scripts still start |
| `--max-workers N` | per speed | Tracks (SoundCloud/YouTube/Apple Music) or playlists (Spotify) each provider works on at once |
| `--providers ...` | `all` | Any of `spotify`, `applemusic`, `youtube`, `soundcloud`, `all` |
| `--tui` | off | Rich progress bars in the terminal, with the song and pace of each provider |
| `--dry-run` | — | Say what a run would download, copy, rename and move to `_removed/`, and stop. Reads the playlists online; downloads and changes nothing |
| `--status` | — | Show what every playlist has and still needs, and stop. Asks nobody online |
| `--skip-if-busy` | — | Do nothing if a run is already going on in that folder. For a run on a schedule |
| `--reset KEY\|URL` | — | Have the next run download that playlist again, and stop. A link, or the key that `--status` shows |

Ctrl-C stops cleanly: finished tracks are saved and the rest stay to do.

---

## Output Layout

```
downloads/
├── My Spotify Playlist/(0001) Song.m4a
├── My YouTube Playlist/(0001) Song.m4a
├── My SoundCloud Set/(0001) Song.m4a
├── My SoundCloud Set.m3u8   # each playlist as a playlist file: its songs, in order
├── _removed/     # songs that left their source playlist (moved here, not deleted)
├── .state/       # progress records: one JSON file per playlist
├── .metadata/    # playlist info
├── .icons/       # cover art
├── .cache/       # SoundCloud client id, learned rate limits, yt-dlp cache
├── .partial/     # downloads in progress; old copies kept safe during a re-download
├── .errors/      # spotdl error lists
├── .web/         # web UI job history, and the last three versions of links.txt (links.txt.bak1 is the newest)
└── multi-mp3.log # what command-line runs did (2 MB at most, and the three before it as .1 to .3)
```

Every file is named `(position) Song.m4a`: the playlist position (an album's track number for Spotify albums), then the song's name. Spotify artist pages and single tracks have no position and are named `Song.m4a`. Folder names are the ones yt-dlp and spotdl have always produced.

**Playlist files:** next to each folder is a `.m3u8` that lists its songs in playlist order, written again after each run. Open it in a player to play the playlist, or import it (in iTunes: *File → Library → Import Playlist*) to get a playlist instead of loose songs. It has to stay next to the folder. A `.m3u8` that you made yourself is never replaced.

---

## Apple Music (CopyTrans)

How to get them there: [from a Mac](docs/getting-started.md#onto-your-iphone-from-a-mac), [from Windows](docs/getting-started.md#onto-your-iphone-from-windows). The files are made to be copied onto an iPhone and played in Apple Music:

- **Title:** just the song's name. No uploader in front, and no `(Official Video)`, `[FREE DL]` or `.wav` left over from the upload. An `Artist - Song` upload title is split, and the artist goes in the artist tag.
- **Sort title:** `(0001) Song`. Apple Music sorts by this, so a playlist sorted by title plays in playlist order, while the title you see stays clean.
- **Album:** for SoundCloud, YouTube and Apple Music, the playlist is the album (with one album artist, so it doesn't split up), and the position is the track number. Spotify songs keep their real album and artwork.
- **Volume:** every track is evened out to −14 LUFS, so a loud club master doesn't follow a quiet upload at twice the volume. It's done the way mp3gain and aacgain do it, by adjusting the file's own gain values in 1.5 dB steps: **lossless**, nothing is re-encoded, and it works in every player (Apple Music ignores ReplayGain tags, and Sound Check isn't run on files copied over with CopyTrans). The change is recorded in a `MULTIMP3_GAIN` tag and checked with ffmpeg before the file is replaced. Set `LEVEL_VOLUME=0` to turn it off, `LEVEL_TARGET_LUFS` to change the target: songs you have move to the new one the next time their playlist runs.
- **Cover:** the one the song has where the playlist is from, also when its audio had to come from YouTube.
- **Lyrics** are put in the file when they are found: see [Lyrics](#lyrics).
- **Don't like the volume?** Set `LEVEL_VOLUME=0` in `.env`, restart, and press **Remove levelling** on the System tab. Every song gets back exactly the volume it was downloaded with.

New downloads arrive finished. Files already on disk are renamed the next time their playlist runs, and are tagged and levelled in the background. That's a one-off for the library, at a second or two a song. **Stop** leaves the rest for the next run.

Songs already on your iPhone keep their old tags. To get the clean titles and the order there, remove the playlist on the phone and add the folder again.

**Format:** AAC (`.m4a`), kept exactly as YouTube and SoundCloud serve it. Earlier versions converted everything to MP3, which loses quality and made files half as big again. Spotify songs come from YouTube, so they are kept the same way. Set `AUDIO_FORMAT=mp3` in `.env` to go back to MP3. Changing the format only affects new downloads: songs you have are never converted or fetched again, and one playlist can hold both. Resetting a playlist re-downloads it in the current format.

### Spotify's Liked Songs

Only you can open your Liked Songs, so there is no link to paste. Two kinds of file have them:

- **A CSV from [Exportify](https://exportify.app/)** ([exportify.net](https://exportify.net) works too), a free website by other people. Sign in to Spotify there, and export *Liked*. It takes a minute, and has the date of each like, so your oldest like is number 1. Leave the site in English.
- **Your data from Spotify.** Ask for *Account data* on [Spotify's privacy page](https://www.spotify.com/account/privacy/). A zip arrives after some days: use it as it is, or the `YourLibrary.json` in it. It doesn't say in which order you liked the songs.

On **Links**, open *Spotify Liked Songs* and choose the file. It says how many songs are in it, and adds a playlist called *Liked Songs*, which runs like any other: its link in `links.txt` is `https://open.spotify.com/collection/tracks`.

It can't see what you like later. Choose a newer file for that: new songs go at the end. Songs the newer file doesn't have stay, unless you tick that they should go, because some tools export only the first few hundred. Only the songs are read and kept (title, artists, length and date, in `downloads/.state/liked-songs.json`), nothing else in the file.

### Playlists that are gone

When a playlist was deleted or made private, the run says so once and later runs skip it. Its files stay where they are, and the Library shows *Gone at YouTube, deleted or made private. Files kept, runs skip it*. **Check again** there (or a run with only that playlist) looks whether it's back.

### Several playlists as one

**Combine**, on the Links tab, makes one playlist of several, also of different services: one folder, one numbering
and one `.m3u8`, in the order you tick them. Files that are there already only move, so nothing is downloaded again.
New songs join the part they belong to, and a song that is in two of them is kept once (the other file waits in
`.doubles/`). Links, the Library and Listen show it as one; its page has a heading for each playlist.

Open its row on Links to **Change** it (the name, the order, which playlists) or to **Take apart**: each playlist then
gets its own folder and numbers back, and no song is deleted. Neither works during a run. *Send to iPhone* doesn't
send a combined playlist yet.

### Songs removed from a playlist

When a song disappears from its playlist, its file is moved to `downloads/_removed/<playlist>/` rather than left in the folder or deleted. That way the folder always holds exactly the playlist. If the song is added back, it's moved back with no download. Numbered files that don't belong to any song in the playlist (removals from before this existed) are moved there too. Anything that even looks like a current track is left alone. **System** shows how many there are, and can delete the ones that left more than 30 days, 90 days or a year ago. Nothing is ever deleted by itself.

---

## Configuration

Everything is optional. Settings go in a file called `.env`: copy `.env-example` to `.env`, change what you need and restart the app.

<!-- settings: scripts/settings_table.py writes this table -->
| Variable | Default | Purpose |
|----------|---------|---------|
| `OUTPUT_DIR` | downloads | Where the songs go, for the web UI and for a command line that isn't told |
| `LINKS_FILE` | links.txt | The links file the Links tab edits, and the command line reads |
| `NOTIFY_URL` | — | ntfy topic or Discord webhook for "run finished" pings. Anyone who guesses the name of a topic on ntfy.sh can read it, so pick an odd one |
| `NOTIFY_TOKEN` | — | Access token, if your ntfy server asks for one |
| `WEB_USERNAME` / `WEB_PASSWORD` | — | Require a login. Set both or neither: with only one, it doesn't start. The browser sends it unencrypted with every request, so use it on a network you trust, or behind a proxy that adds HTTPS |
| `WEB_BIND` | 127.0.0.1 | Docker only: who can open the web UI. By default only this computer; `0.0.0.0` lets in your whole network, a phone included. Without Docker, `web.ps1 -Lan` does the same |
| `ALLOWED_HOSTS` | — | Extra names the page may be opened under, separated by commas (`music.example.com`). `localhost`, IP addresses, plain computer names and `.local` names always work |
| `APP_UID` | 1000 | Docker on Linux only: your own user id (`id -u`). Build again after changing it |
| `AUDIO_FORMAT` | m4a | `m4a` or `mp3`, see [Apple Music](#apple-music-copytrans) |
| `AUDIO_QUALITY` | standard | `small`, `standard` or `best`, for MP3 only: see [Audio quality](#audio-quality) |
| `LEVEL_VOLUME` | 1 | Even out the volume of every song. `0` turns it off |
| `LEVEL_TARGET_LUFS` | -14 | How loud, in LUFS, from -30 to -5 |
| `LEVEL_WORKERS` | half the processor's cores, 4 at most | Songs levelled at once, 1 to 16 |
| `LYRICS` | 1 | Look up each song's [lyrics](#lyrics) and put them in its file. `0` turns it off |
| `ACOUSTID_KEY` / `ACOUSTID_USER_KEY` | — | Check that a song [found on YouTube](#is-it-the-right-song) is the right one |
| `SOUNDCLOUD_WORKERS` / `YOUTUBE_WORKERS` | 3 | Songs downloading at once, 1 to 16 |
| `SOUNDCLOUD_RATE` / `YOUTUBE_RATE` | 20 / 30 | Songs a minute to start with (instead of the learned rate) |
| `SOUNDCLOUD_MIN_RATE` / `YOUTUBE_MIN_RATE` | 4 / 6 | The slowest it backs off to, songs a minute |
| `SOUNDCLOUD_MAX_RATE` / `YOUTUBE_MAX_RATE` | 40 / 60 | The fastest it goes, songs a minute |
| `SOUNDCLOUD_MAX_ATTEMPTS` / `YOUTUBE_MAX_ATTEMPTS` | 3 | Tries per song before it is recorded as failed |
| `SPOTIFY_WORKERS` / `SPOTIFY_THREADS` | 2 / 6 | Spotify playlists at once, and spotdl's `--threads` |
| `APPLEMUSIC_WORKERS` | 3 | Apple Music songs searched for on YouTube at once, 1 to 16 |
| `SOUNDCLOUD_AUTH_TOKEN` | — | Optional OAuth token. A signed-in session gets much higher limits |
| `SOUNDCLOUD_CLIENT_ID` / `SOUNDCLOUD_CLIENT_ID_TIMEOUT` | — / 90 | Skip looking up SoundCloud's client id, or allow it more time (seconds, in all) |
| `YOUTUBE_COOKIES` | — | A `cookies.txt`, see [Age-restricted videos](#age-restricted-youtube-videos) |
| `YOUTUBE_SPONSORBLOCK` | 1 | Leave out [what isn't music](#the-parts-of-a-music-video-that-arent-music) in a music video. `0` turns it off |
| `YOUTUBE_YTDLP_OPTS` / `SOUNDCLOUD_YTDLP_OPTS` | — | Your own yt-dlp options, see [Speed and rate limiting](#speed-and-rate-limiting) |
| `CLIENTID` / `CLIENTSECRET` | — | Optional Spotify developer app, passed to spotdl (its owner needs Premium) |
| `UPDATE_CHECK` | 1 | Ask GitHub, at most once a day, whether a newer Multi-MP3 is out. System shows it. `0` turns it off, and updating by itself too |
| `AUTO_UPDATE` | 1 | The Windows and the Mac app [update by themselves](#updating) when nobody uses them. `0` leaves it to the button on System |
| `SPOTDL_BIN` / `SPOTDL_PYTHON` | found by itself | Where spotdl and its environment's Python are |
| `RUSTUNES_BIN` | — | Where the program that talks to an iPhone is. With it, a playlist's page has Send to iPhone |
<!-- /settings -->

A value that makes no sense, like `SOUNDCLOUD_WORKERS=300`, is replaced by the default. The start of the run's log and *System* say so, and show what is in use. The port is the `ports` line in `docker-compose.yml`, or `web.ps1`'s `-Port`.

---

## Speed and rate limiting

The services always run **at the same time**. They're different ones, so there's no reason for one to wait. Each then sets its own pace.

**SoundCloud and YouTube** run through yt-dlp inside the app, with a pool of workers per provider downloading in parallel. **One shared rate limiter** decides when the next track may start, across every playlist in the run:

- After each stretch of clean downloads it raises the rate a little, so it finds the real limit instead of guessing.
- When the service refuses (HTTP 429/403, or YouTube's "confirm you're not a bot"), it **halves the rate and pauses every worker at once**. It waits as long as the service asks, or else 60 seconds, then 180, then 600.
- It remembers the rate it settled on, and the next run starts just below it.
- One track that is refused every time only pauses the others twice. After that it is retried like any failed track, and the rest carry on.
- If the service is still refusing after five cooldowns in a row, it stops. Everything not yet downloaded stays recorded as still to do.

**Spotify** runs through spotdl, with several playlists at once and spotdl's own threads. spotdl hands the app the playlist's song list as soon as it has read it. The app answers with the songs already done, so spotdl only works on what's missing. A 135-track playlist that's already downloaded is checked in about 20 seconds. When spotdl itself doesn't work, the app reads the playlist from Spotify's public page (its first 100 songs) and searches YouTube for each song that is missing.

**Apple Music** gives the app only the list, from the playlist's public page. Its own songs are encrypted, so each one is searched for on YouTube by title, length and artist, at YouTube's pace. A song without a close match is left out and looked for again after a week. The playlist has to be shared: in the Music app, open it and use **Share > Copy Link**.

| Speed | SoundCloud | YouTube | Spotify |
|-------|-----------|---------|---------|
| `careful` | 1 worker, 8 tracks/min | 1 worker, 15/min | 1 playlist, 3 threads |
| `balanced` (default) | 3 workers, starts at 20/min (max 40) | 3 workers, 30/min (max 60) | 2 playlists, 6 threads |
| `fast` | 4 workers, 30/min (max 60) | 4 workers, 45/min (max 90) | 3 playlists, 8 threads |

The `_WORKERS`, `_THREADS` and `_RATE` [settings](#configuration) tune the balanced preset. `fast` is derived from it, and `careful` ignores them.

**Your own yt-dlp options** are a way out for when a site changes and the fix is a yt-dlp setting. Write them as JSON, with the names yt-dlp uses [in Python](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/YoutubeDL.py) (`socket_timeout`, not `--socket-timeout`), and in single quotes: `YOUTUBE_YTDLP_OPTS='{"proxy": "http://localhost:8118"}'`. yt-dlp ignores a name it doesn't know, without a word. The options that decide where files go and how failures are noticed can't be changed. spotdl doesn't get these.

### Lyrics

Every song's lyrics are looked up on [LRCLIB](https://lrclib.net), a free and open collection, and put in its file, where Apple Music shows them. LRCLIB is sent the title and the artist. Lyrics are only used when the name, the artist and the length all fit, so remixes and lesser-known uploads often have none. Songs you already have get theirs in the background, some more on every run. `LYRICS=0` turns it off; lyrics already in your files stay.

### Is it the right song?

A song that SoundCloud or spotdl can't deliver, and every Apple Music song, is searched on YouTube by title, length and artist. That can still be a wrong version. [AcoustID](https://acoustid.org), a free and open collection, recognises recordings by their sound and can check those songs. It is off until you set it up:

1. Sign in on acoustid.org. Register an application there (any name) and put its key in `.env` as `ACOUSTID_KEY`. Your own key is on the *API key* page: that is `ACOUSTID_USER_KEY`. AcoustID wants both.
2. Get `fpcalc`: `./setup.ps1 -ToolsOnly` on Windows, `./setup.sh --tools-only` on a Mac (the Mac app has it), `apt install libchromaprint-tools` on Linux. Docker's image has it.
3. Restart the app.

A song that sounds like another one is named in the log and on *Live*, and `main.py --status` counts them. Nothing is deleted: listen to it and decide. AcoustID gets a fingerprint and the length, never the music. Many remixes and small uploads aren't in its collection, and nothing is said about those.

### The parts of a music video that aren't music

A song that comes from a music video is saved without its skit or spoken credits, where viewers have marked them on [SponsorBlock](https://sponsor.ajay.app). The audio isn't encoded again. SponsorBlock is asked about each YouTube song with the first four characters of a scrambled video id, so it can't tell which video it was. If it doesn't answer, or more than half of the video is marked, the song stays whole. `YOUTUBE_SPONSORBLOCK=0` turns it off. Songs you already have don't change.

### Age-restricted YouTube videos

YouTube only gives these to someone who is signed in. The same helps when it asks you to "confirm you're not a bot": it then gives a guest hardly any video, and allows more to an account.

**Link an account** on the **System** tab, under "YouTube account", on the computer the app runs on. Press **Link YouTube**, sign in in the window that opens, and close it (on a Mac, press ⌘Q in it). That needs Chrome or Edge. Or press **Use a cookies.txt** and choose a file you exported ([how, by yt-dlp](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies)). The account is used only when YouTube refuses a guest or a video has an age limit. The sign-in is kept in your own user folder on this computer, not with your songs, and **Unlink** deletes it. Do that before you uninstall the app.

**With Docker, or to use an account for every song,** export your YouTube cookies to a `cookies.txt` ([how, by yt-dlp](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies)), save it as `downloads/.cache/youtube-cookies.txt` and set `YOUTUBE_COOKIES=.cache/youtube-cookies.txt` in `.env`. A full path works too, except in Docker.

- **Use a spare account.** YouTube can block an account that downloads a lot.
- **A cookies.txt is a login.** Anyone who has it can use that account, so don't share it.
- Songs already marked unavailable are tried again after **Retry failed** in the Library.
- It covers YouTube playlists, Spotify's songs, and the YouTube search for songs from the other services.

### Two playlists with the same name

Each playlist gets a folder named after it. When two have the same name, on the same service or not, the one you added first keeps the name and the other goes in `Music (2)`. If an earlier version mixed them in one folder, the next run moves the second playlist's songs out; nothing is downloaded again.

### Audio quality

This only matters with `AUDIO_FORMAT=mp3`: `.m4a` files keep the source's own rate, about 128–160 kbps, whichever quality is set. One setting for every download, whichever service it comes from: `--quality` on the command line, `quality` in `POST /api/jobs`, or `AUDIO_QUALITY` in `.env`.

| Quality | SoundCloud / YouTube | Spotify |
|---------|----------------------|---------|
| `small` | about 130–160 kbps | 96 kbps |
| `standard` (default) | about 225–250 kbps | 128 kbps |
| `best` | about 245–285 kbps | about 245 kbps |

Where it says "about", the rate varies with the song. The setting only applies to new downloads: songs you already have stay as they are until you reset them. A SoundCloud track that is already an MP3 at the source is kept as it is at every setting. The setting replaces a `bitrate` in spotdl's own `config.json`.

---

## Progress records, resume, reset

Every playlist has a record at `downloads/.state/<provider>/<playlist>.json` listing each track as **done**, **failed**, **still to do**, **unavailable** (removed, private or region-locked) or **ignored** (you said not to bother). Each track is written to the record the moment it finishes, so a run that dies partway leaves an exact list of what's left.

- **Resume** by running the same link again, or with **Resume** in the Library. Finished tracks cost nothing.
- **Delete a song's file** and the next run fetches it again.
- **The same song in two playlists** is downloaded once and copied into the second, re-tagged for that playlist. A song you have from Spotify is also copied into SoundCloud, YouTube and Apple Music playlists, when the title, the artist and the length (within 2 seconds) all fit. To get the upload itself, **Reset** that playlist.
- **Retry failed** gives failed and unavailable tracks another go. Runs otherwise skip unavailable ones so they don't cost a request every time, and ask for each once more after a week: some are only private for a while.
- **Try again**, for one song in the failed list or on the playlist's page, looks for just that song at once, without a run: at its own service first, then on YouTube. The row says what came of it. When the service is refusing downloads for now, it says how long to wait, and the try doesn't count.
- **The arrow beside a missing song on Live** opens the five closest videos YouTube has for it. Pick one, listen to it if you like, and **Retry with this one** downloads just that song. Is none of them right? **Paste a link** takes your own. During a run it gets in line and downloads when the other songs of its playlist are done. When a playlist is done, its missing songs are at the top of its list.
- **Ignore this song**, under a missing song on the playlist's page, ends that for good: runs leave it out, nothing counts it, and a reset doesn't bring it back. **Stop ignoring** does.
- **Check matches** in the Library appears when YouTube had something close for a missing song, but not close enough to download without asking: another recording, another length, another artist. **Use this** downloads that one at once. After **None of these**, those videos are never offered or taken for that song again. It fills up as runs search, so songs that failed before this was added show up after their next search (**Retry failed**).
- **Change title or artist**, in a song's details on the playlist's page, is for a name that came out wrong. The file's name, its tags and its place in the sorting change at once, and later runs, a reset and new copies in other playlists keep yours. Empty a field to go back to what the playlist says.
- **Use another source**, in a song's details on the playlist's page, is for when the app has the wrong version of a song, or found none. Paste a YouTube or SoundCloud link to that one song: it is downloaded at once, with the playlist's own name, number, tags and volume. What you had stays until the new one is complete, and a reset takes the song from your link again.
- **Reset** (per playlist, or **Reset all**) makes the next run **re-download every track and replace the existing files**. Old files stay in place until each replacement has *completely* downloaded, so a reset run that's stopped or rate-limited never leaves you with fewer files.
- **Several at once:** **Select** in the Library, choose the playlists, then **Run**, **Retry failed** or **Reset** them together. It is one run for all of them, and only what the list shows is touched: one that a search hides is left alone.
- **Upgrading:** the first time a playlist is seen, files already on disk (and the old `.archive/` files) count as done, so nothing you have is fetched again.

---

## Maintenance

- **yt-dlp** breaks whenever a site changes, and fixes ship within days. *System → Update yt-dlp* upgrades it for the app and for spotdl's environment; restart the app afterwards. The app watches for this: if a run fails far more tracks than that provider usually does (and the errors look like extraction failures), the run summary, the notification and the System tab suggest updating, and say how old the installed yt-dlp is. Everything else is pinned exactly by `uv.lock` (app) and `requirements-spotdl.txt` (spotdl).
- **Cleanup** (*System → Clean up leftovers*, also run at startup) removes finished jobs' input files, old spotdl error lists and downloads that were interrupted more than six hours ago. Music and records are never touched, nor anything unfinished while a run is going on, here or in another window or container.

---

## Project Structure

```
├── main.py / web_app.py          # CLI / FastAPI app
├── links.example.txt             # what your links.txt starts as
├── .env-example                  # every setting, to copy to .env
├── docker-compose.yml            # the web UI in Docker; run.ps1 and run.sh are the command line in it
├── web.ps1 / web.sh              # the web UI without Docker
├── Multi-MP3.cmd / tray.ps1      # the same with an icon by the clock (Windows)
├── setup.ps1 / setup.sh          # fetches Python, spotdl and ffmpeg into this folder (Windows / Mac)
├── installer/                    # the Windows installer, and its try-out in CI
├── mac/                          # the Mac app: its icon in the menu bar, how it is built, and its try-out in CI
├── schedule.ps1                  # a daily run, by Windows' Task Scheduler
├── Dockerfile                    # Python 3.13 + uv images: web and cli
├── pyproject.toml / uv.lock      # app dependencies, pinned
├── requirements-spotdl.txt       # spotdl's environment, pinned
├── scripts/                      # check.py runs the checks; settings_table.py writes the table under Configuration
├── src/
│   ├── coordinator.py            # one lane per provider, all at once
│   ├── state.py                  # per-playlist progress records
│   ├── ratelimit.py              # shared adaptive rate limiter
│   ├── shortcut_key.py           # the key an iPhone Shortcut starts a run with
│   ├── page_files.py             # serves the page's scripts and stylesheet, one version at a time
│   ├── reach.py                  # is the songs' folder there, and the internet
│   ├── dedupe.py                 # download each track once, copy into other playlists
│   ├── playlist_file.py          # the .m3u8 beside each playlist's folder
│   ├── naming.py                 # "(0001) Song.m4a", clean titles and tags
│   ├── tidy.py                   # each folder matches its playlist; _removed/
│   ├── finisher.py               # writes tags, lyrics, covers and volume, in the background
│   ├── lyrics.py                 # each song's lyrics, from LRCLIB
│   ├── acoustid.py               # is a song found on YouTube the right one? by its sound
│   ├── loudness.py               # lossless volume levelling (global gain); aac.py does .m4a, unlevel.py undoes it
│   ├── health.py                 # failure trends → "update yt-dlp" advice
│   ├── links.py                  # links.txt ↔ the Links tab, keeping its shape
│   ├── link_check.py             # What a link leads to, before it is added
│   ├── liked.py                  # Spotify's Liked Songs, from a file
│   ├── link_kinds.py             # A channel, an artist, Liked Songs: links that aren't a playlist
│   ├── combined.py               # Which playlists are combined into one
│   ├── combined_page.py          # What the pages show of them
│   ├── combining.py              # Their songs in one folder, with one numbering and one .m3u8
│   ├── groups.py                 # Groups of playlists, to show or download by themselves
│   ├── pins.py                   # Pinned playlists: on top, and first in a run
│   ├── spreadsheet.py            # The library as a CSV
│   ├── listening.py              # Every song that is there, to play on a phone
│   ├── playlist_page.py          # The songs a playlist's page lists
│   ├── preview.py                # What a run would do, worked out in a copy (--dry-run)
│   ├── settings.py               # speed presets + environment overrides
│   ├── event_bus.py              # replayable event log behind the live stream
│   ├── events.py                 # the types of event it carries
│   ├── desktop.py                # the server behind the icon by the clock
│   ├── site_guard.py             # refuses requests from other websites
│   ├── layout.py                 # the names under downloads/; covers.py fetches the pictures
│   ├── job_manager.py            # job lifecycle, queue, history
│   ├── notify.py                 # ntfy / Discord notifications
│   ├── maintenance.py            # versions, yt-dlp update, cleanup
│   ├── places.py                 # where the songs and the links file are, chosen on System
│   ├── new_version.py            # is a newer Multi-MP3 out, and what is new in it
│   ├── space.py                  # how much space everything uses
│   ├── music_app.py              # new songs go into Apple's Music app on a Mac
│   ├── updater.py                # the Windows and the Mac app get a newer version themselves
│   ├── removed.py                # what is in _removed/, and emptying it
│   ├── match.py                  # is this YouTube upload the song? (scoring)
│   └── downloaders/
│       ├── ytdlp_engine.py       # in-app yt-dlp worker pool (SoundCloud, YouTube, Apple Music)
│       ├── applemusic.py         # Apple Music playlists from their public page
│       ├── page.py               # reading a service's web page
│       ├── soundcloud.py         # client id, title + length backfill
│       ├── youtube.py            # YouTube profile + search-and-match fallback
│       ├── spotify_lane.py       # the Spotify flow, step by step
│       ├── spotify.py            # spotdl + records against disk
│       ├── spotify_page.py       # a playlist's songs from Spotify's page, when spotdl doesn't work
│       ├── spotdl_runner.py      # spotdl with the track-list handshake
│       ├── spotdl_output.py      # what the lines spotdl prints mean
│       └── base.py               # starts, watches and stops spotdl
├── templates/ static/            # UI: pages, scripts (static/js, one per tab), stylesheet, fonts
├── tests/                        # pytest, offline
└── docs/                         # getting started, troubleshooting, upgrading; the UI audit
```

These are the parts to start with. [CLAUDE.md](CLAUDE.md) has every file and what it does.

---

## Troubleshooting

[docs/troubleshooting.md](docs/troubleshooting.md) goes through the things that go wrong: a missing tool, a port in use, SoundCloud cooling down, songs that are unavailable. The System tab shows which tools were found.

---

## Development

```bash
uv sync --extra web --extra dev
uv run python scripts/check.py                        # everything CI checks in the code and the page, two or three minutes
uv run python scripts/check.py lint types             # only these; also: tests, page
uv run python scripts/check.py tests -- -m "not slow" # what comes after -- goes to pytest
```

CI runs lint, type checks and tests on Python 3.12 and 3.13, the tests on Windows and a Mac as well, and builds and starts both Docker images. `CLAUDE.md` has the architecture notes and the problems each provider has caused so far.

---

## Responsible use

Multi-MP3 is for music you are allowed to download: your own, music that is free to share, or where the law where you live allows a private copy. Spotify, Apple Music, YouTube and SoundCloud each have terms that restrict downloading, and following them is up to you. It doesn't decrypt protected songs: what SoundCloud only streams encrypted isn't downloaded from there, and nothing is from Apple Music. If you like an artist, buy their music or see them play.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) has how to report something or send a change, [SECURITY.md](SECURITY.md) where to report a security problem in private.

## License

MIT, see [LICENSE](LICENSE). Some things in this repository were made by others and keep their own licence:

| What | From | Licence |
|---|---|---|
| Fonts in `static/fonts` | Bricolage Grotesque, JetBrains Mono | [SIL Open Font License](static/fonts) |
| Most icons in `templates/_icons.html` | [Lucide](https://github.com/lucide-icons/lucide) | [ISC and MIT](static/LICENSE-lucide.txt) |
| `.claude/skills/fastapi` | [fastapi/fastapi](https://github.com/fastapi/fastapi) | [MIT](.claude/skills/fastapi/LICENSE) |
| `.claude/skills/find-skills` | [vercel-labs/skills](https://github.com/vercel-labs/skills) | [MIT](.claude/skills/find-skills/LICENSE) |
| `.claude/skills/frontend-design` | [anthropics/skills](https://github.com/anthropics/skills) | [Apache 2.0](.claude/skills/frontend-design/LICENSE.txt) |
| `.claude/skills/hallmark` | [nutlope/hallmark](https://github.com/nutlope/hallmark) | [MIT](.claude/skills/hallmark/LICENSE) |
| `.claude/skills/impeccable` | [pbakaus/impeccable](https://github.com/pbakaus/impeccable), with [modern-screenshot](https://github.com/qq15725/modern-screenshot) | [Apache 2.0](.claude/skills/impeccable/LICENSE) ([notices](.claude/skills/impeccable/NOTICE.md)), [MIT](.claude/skills/impeccable/scripts/modern-screenshot.LICENSE) |
| `.claude/skills/python-testing-patterns` | [wshobson/agents](https://github.com/wshobson/agents) | [MIT](.claude/skills/python-testing-patterns/LICENSE) |
| `.claude/skills/reverse-engineer-anything` | [morluto/rea](https://github.com/morluto/rea) | [MIT](.claude/skills/reverse-engineer-anything/LICENSE) |

The Windows and the Mac app also fetch [rustunes](https://github.com/TC6IDM/rustunes), our fork of [fbiba/rustunes](https://github.com/fbiba/rustunes) (MIT), which talks to an iPhone. On Windows it comes with the [Cygwin](https://cygwin.com/licensing.html) library (LGPL 3) as MSYS2 builds it. All its licences are in `.tools/rustunes/licenses`.

The skills are tools for working on the code with Claude Code: the app doesn't use them. The logos of Spotify, Apple Music, YouTube and SoundCloud belong to those companies, which have nothing to do with this project.
