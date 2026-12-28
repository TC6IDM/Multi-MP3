# Getting started

From nothing to songs on your iPhone. It takes about 15 minutes, most of it waiting for the first build.

## The easy way, on Windows

No terminal, no Docker. The first start fetches what the app needs (Python, spotdl, ffmpeg), which takes a few minutes and about half a gigabyte. All of it stays in the app's own folder.

1. Download **Multi-MP3-setup.exe** from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases) and open it. Windows doesn't know the program yet and warns about it: **More info → Run anyway**. It asks where the music should go (it proposes `Documents\Multi-MP3`), and then opens the app.
2. No installer on that page? On the [front page](https://github.com/TC6IDM/Multi-MP3) choose **Code → Download ZIP**, unpack it into a folder that can stay, and double-click **Multi-MP3.cmd** in it. The songs then go to `Documents\Multi-MP3`.

The app is the small icon by the clock: click it to open the page, right-click it to quit. Go on with [step 3](#3-download-a-playlist).

A newer version is installed over the old one the same way; your playlists and settings stay. Uninstalling it (Windows Settings → Apps) never touches the music.

## The easy way, on a Mac

For macOS 13 or later, on Apple's own chips and on Intel. No terminal, no Homebrew.

1. Download **Multi-MP3-mac.dmg** from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases), open it and drag **Multi-MP3** onto **Applications**.
2. Open it from Applications. macOS refuses the first time, because the app isn't registered with Apple: press **Done**, then go to **System Settings → Privacy & Security**, scroll down and press **Open Anyway**. That is needed again after an update.
3. It asks where the music should go (it proposes `Music/Multi-MP3` in your home folder) and fetches what it needs, which takes a few minutes and about half a gigabyte. Then it opens the page in your browser.

The app is the small icon in the menu bar at the top: open the page or the songs' folder from it, have it start when you log in, or quit. Go on with [step 3](#3-download-a-playlist).

For a newer version, quit the app and drag the new one over the old one; your playlists and settings stay. To uninstall it, drag it to the Trash, and delete the folder `Multi-MP3` in `~/Library/Application Support` (in the Finder: **Go → Go to Folder**). `links.txt`, your list of playlists, is in there too. The music stays where it is.

## 1. Get the app

```powershell
git clone https://github.com/TC6IDM/Multi-MP3.git
cd Multi-MP3
```

Without git: **Code → Download ZIP** on GitHub, and unpack it. Updating is easier with git.

## 2. Start it

**With Docker** (the simplest: everything it needs is inside). Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it. Then:

```powershell
Copy-Item links.example.txt links.txt
docker compose up -d --build web
```

On a Mac or Linux the first line is `cp links.example.txt links.txt`. On Linux, also run `mkdir -p downloads .spotdl` before the second: made by Docker they would belong to root, and the app doesn't run as root. The first build takes a few minutes. After that the app starts together with Docker Desktop.

**Without Docker** you need [uv](https://docs.astral.sh/uv/getting-started/installation/) (it brings Python, 3.12 or later) and ffmpeg. On Windows: `winget install astral-sh.uv`, `winget install Gyan.FFmpeg`, and open a new terminal. Then:

```powershell
uv sync --extra web
uv venv .venv-spotdl
uv pip install --python .venv-spotdl -r requirements-spotdl.txt
./web.ps1
```

(`./setup.ps1` does all of it at once on Windows, and `./setup.sh` on a Mac, uv and ffmpeg included, without installing anything outside this folder.)

The last line is the one to use every time (on Mac and Linux: `./web.sh`). On Windows you can double-click `Multi-MP3.cmd` instead: it opens the page in a window of its own and puts an icon by the clock, which also closes the app and can start it when you log in.

`web.ps1` does it in a terminal. It opens the page in your browser. The app runs until you press Ctrl+C or close the window. If Windows won't run scripts, use `powershell -ExecutionPolicy Bypass -File web.ps1`.

## 3. Download a playlist

1. Open <http://localhost:8080>.
2. On **Links**, paste the link of a Spotify, Apple Music, YouTube or SoundCloud playlist and press **Check**. It says what is behind the link; then press **Add playlist**. The playlist has to be public, or open to anyone with the link.
3. Leave the speed on **Balanced** and press **Download**.
4. **Live** shows every song as it goes. You can close the page: the run carries on, and the page picks it up again when you come back.

Start with a small playlist. A few hundred songs take a while, because every service limits how fast anyone may download.

**Links** says where the songs are saved, just above the Download button. There is one folder per playlist, with songs named `(0001) Song.m4a`. Run the same playlist again any time: only new songs are downloaded, and songs that left the playlist move to `_removed`.

To save them somewhere else: close the app, move everything in that folder to the new one (the hidden folders too, they remember what is done), put `OUTPUT_DIR=D:/Music/Multi-MP3` in the file `.env` in the app's folder, and start the app again. On Windows, `Documents\Multi-MP3` becomes `Music\Multi-MP3` when OneDrive backs up your documents, so that it doesn't upload every song.

## 4. Copy it to your iPhone

1. In CopyTrans, add the playlist's folder and let it copy.
2. In Apple Music, open the playlist and sort it by **title**. The songs have a hidden sort title with their number, so they play in playlist order.

To see new names or tags on songs that are already on the phone, remove the playlist there and add the folder again.

## Next

- Settings are in a file called `.env`: copy `.env-example` to `.env` and change what you need. The [README](../README.md#configuration) lists them all. Restart the app afterwards (with Docker: `docker compose up -d web`).
- **Open the page on your phone:** set `WEB_USERNAME` and `WEB_PASSWORD` first, or anyone on your network can use it. Then set `WEB_BIND=0.0.0.0` (Docker) or start it with `./web.ps1 -Lan`, and open `http://<your computer's name or IP address>:8080`.
- Something doesn't work: [Troubleshooting](troubleshooting.md). A new version or a new computer: [Upgrading, backups and moving](upgrading.md).
