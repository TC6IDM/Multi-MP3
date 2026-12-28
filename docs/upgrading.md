# Upgrading, backups and moving

## A new version

Wait for a running download to finish, or press **Stop run**. Nothing you have is downloaded again: the progress records and files stay as they are.

**With the Windows installer or the Mac app,** from version 2.1.2 on, there is nothing to do: the app gets a newer version by itself when nobody is using it. When one is out, **Update available** at the top right of the page does it now. **Check for updates** is on the System tab and in the menu of the app's icon.

By hand, for an older version:

- **Windows:** quit the app (right-click its icon by the clock) and run the new installer.
- **Mac:** quit it (from its icon in the menu bar), open the new `Multi-MP3-mac.dmg` and drag Multi-MP3 onto Applications. macOS asks for **Open Anyway** once more.

**With Docker:**

```powershell
git pull
docker compose up -d --build web
```

**Without Docker,** close the app, then:

```powershell
git pull
uv sync --extra web
uv pip install --python .venv-spotdl -r requirements-spotdl.txt
```

Start it again, and reload the page with Ctrl+Shift+R. The last line matters: the app can't tell that spotdl's own environment is out of date, and Spotify is what breaks.

**Once, for a copy from before 2027:** `links.txt` used to be part of the repository, with somebody else's playlists. The first `git pull` after that **deletes it, or stops** if you changed it. So, before pulling:

```powershell
Copy-Item links.txt ..\links-copy.txt
git checkout -- links.txt
git pull
Copy-Item ..\links-copy.txt links.txt
```

From then on git leaves it alone.

**Once, with Docker on Linux:** the app no longer runs as root, so give it the folders that root made: `sudo chown -R 1000 downloads .spotdl` (with your own `id -u`, see [Troubleshooting](troubleshooting.md#starting), if that isn't 1000). On Windows and Mac there is nothing to do.

**Once, with Docker:** the images have new names, `multi-mp3-web` and `multi-mp3-cli`. The old ones take up space until you delete them: `docker image rm playlist-downloader playlist-downloader-web`.

**Going back a version:** `git log` shows the versions, `git checkout <version>` goes to one, and the same commands as above install it. Copy `links.txt` aside first.

## What to back up

| | What it is | If you lose it |
|---|---|---|
| `downloads/` | The songs, and in `.state/` which song is which | Everything is downloaded again |
| `links.txt` | Your playlists | You add them again. The last three versions are in `downloads/.web/` |
| `.env` | Your settings, and passwords | You set them again |

The rest comes back by itself. Copy `downloads/` whole, hidden folders included. If it has a `youtube-cookies.txt` in `.cache/`, the backup holds a login: keep it private.

A backup folder *inside* `downloads/` shows up in the Library as a playlist. Put it somewhere else.

## A new computer

1. Set the app up there ([Getting started](getting-started.md)), and close it again.
2. Copy `downloads/`, `links.txt` and `.env` into its folder.
3. Start it. The Library shows everything as it was, and a run only downloads what is new.

Moving between Docker and running without it, or between Windows, Mac and Linux, works the same way: the records don't hold the folder's place. If `.env` has `OUTPUT_DIR` or a `YOUTUBE_COOKIES` path in it, check that it is right on the new computer.

## Newer versions of the packages

For developers. Everything is pinned in `uv.lock` and `requirements-spotdl.txt`, and Dependabot proposes updates to both every week. By hand:

```powershell
uv lock --upgrade-package yt-dlp          # one package; "uv lock --upgrade" for all
uv pip compile requirements-spotdl.in --universal --python-version 3.12 --upgrade-package yt-dlp -o requirements-spotdl.txt
```

Then install both as above and run the tests.
