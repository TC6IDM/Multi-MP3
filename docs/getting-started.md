# Getting started

From nothing to your playlists on your iPhone. No terminal, and nothing to know beforehand. It takes about 20 minutes, most of it waiting.

1. Put Multi-MP3 on your computer: [on a Mac](#the-easy-way-on-a-mac) or [on Windows](#the-easy-way-on-windows)
2. [Download your first playlist](#your-first-playlist)
3. Put it on your iPhone: [from a Mac](#onto-your-iphone-from-a-mac) or [from Windows](#onto-your-iphone-from-windows)

You need a Mac with macOS 13 or later, or a PC with Windows 10 or 11, and the cable of your iPhone. (Docker, Linux or a terminal: [further down](#with-docker-or-a-terminal).)

The windows below are drawings, so yours look a little different. The words on the buttons are what to look for.

## The easy way, on a Mac

**Get it**

1. Download **Multi-MP3-mac.dmg** from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases/latest). It is under *Assets*, and works on every Mac, with Apple's own chip or with Intel.
2. Open the file from your Downloads. A window shows Multi-MP3 and the Applications folder: drag **Multi-MP3** onto **Applications**.
3. Close that window. Open **Applications** in the Finder and double-click **Multi-MP3** there.

**Allow it.** macOS refuses the first time. Nothing is broken: Apple only knows apps whose makers pay for a yearly registration, and this one is free and isn't registered. macOS is right to ask, so only do this with an app you trust, from the page above.

4. This window comes up. Press **Done**. (*Move to Trash* would throw the app away.)

   ![The first window: “Multi-MP3” Not Opened. Press Done, not Move to Trash](images/mac-1-not-opened.svg)

5. Open **System Settings** (in the Apple menu at the top left of the screen). Choose **Privacy & Security** on the left, and scroll all the way down to **Security**.
6. It says that Multi-MP3 was blocked. Press **Open Anyway** beside it.

   ![System Settings, Privacy & Security, scrolled down to Security, with the button Open Anyway](images/mac-2-open-anyway.svg)

7. macOS asks once more. Press **Open Anyway** again, and give your Mac's password or your fingerprint.

From then on it opens like any other app.

**Set it up**

8. It asks where the music should go. **Use the Music Folder** is fine.
9. It fetches what it needs, about half a gigabyte. That takes a few minutes, and then the page opens in your browser.

Multi-MP3 is now the small icon with the music notes in the menu bar, at the top right of the screen. It isn't in the Dock. Click it to open the page or the songs' folder, to have it start when you log in, or to quit. Go on with [your first playlist](#your-first-playlist).

**When it goes differently**

- **There is no Open Anyway.** It is only there for about an hour after macOS refused the app. Double-click Multi-MP3 in Applications again, press **Done**, and go back to Privacy & Security.
- **On macOS 13 or 14** there is a shorter way: hold **Control**, click Multi-MP3 in Applications, choose **Open**, and press **Open** in the window that follows.
- **It still won't open, or it is a Mac from work or school.** Whoever looks after that Mac may have turned this off, and then only they can allow it.
- **"Multi-MP3 isn't complete yet".** Something couldn't be downloaded. Check the internet and press **Try Again**.

To uninstall it, drag it to the Trash, and delete the folder `Multi-MP3` in `~/Library/Application Support` (in the Finder: **Go → Go to Folder**). `links.txt`, your list of playlists, is in there too. The music stays where it is.

## The easy way, on Windows

1. Download **Multi-MP3-setup.exe** from the [Releases page](https://github.com/TC6IDM/Multi-MP3/releases/latest). It is under *Assets*. If your browser says that the file isn't often downloaded, choose to keep it.
2. Open it. Windows doesn't know the program and stops it, for the same reason as above: it isn't registered. Press **More info**, and then **Run anyway**, which only appears after that.

   ![Windows protected your PC. First press More info, then Run anyway](images/windows-more-info.svg)

3. It asks where the music should go. `Documents\Multi-MP3` is fine. (It proposes `Music\Multi-MP3` when OneDrive backs up your documents, so that it doesn't upload every song.)
4. It fetches what it needs, about half a gigabyte. That takes a few minutes, and then the app opens.

Multi-MP3 is now the small icon by the clock, at the bottom right. It can be behind the little arrow **^** there. Click it to open the page; right-click it for the songs' folder, to have it start when you log in, or to quit.

Uninstalling it (Windows Settings → Apps) never touches the music.

## Your first playlist

1. Open the page, from the icon. (Its address is <http://localhost:8080>.)
2. In Spotify, Apple Music, YouTube or SoundCloud, open a playlist and copy its link: **Share → Copy link**. The playlist has to be public, or open to anyone with the link.
3. On **Links**, paste it and press **Check**. It says what is behind the link; then press **Add playlist**.
4. Leave the speed on **Balanced** and press **Download**.
5. **Live** shows every song as it goes. You can close the page: the run carries on, and the page picks it up again when you come back.

Start with a small playlist. A few hundred songs take a while, because every service limits how fast anyone may download.

**Links** says where the songs are saved, just above the Download button. Each playlist is a folder with songs named `(0001) Song.m4a`, and beside it a file of the same name ending in `.m3u8`, which is the playlist itself: its songs, in order. Run the same playlist again any time: only new songs are downloaded, and songs that left the playlist move to `_removed`.

*Library → Onto your iPhone* in the app has the same steps as the next parts, for the computer you are on.

## Onto your iPhone, from a Mac

The songs go into Apple's **Music** app on the Mac, and from there to the phone.

**Into Music, by itself**

On Multi-MP3's **System** tab, under **Music app**, press **Do this from now on**. When macOS asks whether Multi-MP3 may control Music, choose **Allow**. All your playlists show up in the Music app, and after every run the new songs follow. Go on with [the cable](#onto-the-phone-with-the-cable), or read *Do you pay for Apple Music?* first.

- It only adds. A song or a playlist that you delete in Music stays away, and one that leaves the playlist on Spotify or YouTube stays in Music until you delete it there.
- Music keeps its own copy of every song, so they take up their space twice. Leave **Copy files to Music Media folder when adding to library** on (Music → Settings → Files): Multi-MP3 renames its files when a playlist changes, and Music would lose them.
- You pressed **Don't Allow**? Turn Multi-MP3 on in **System Settings → Privacy & Security → Automation**.

**Into Music, by hand**

1. Click Multi-MP3's icon in the menu bar and choose **Open the Songs' Folder**. That is the folder to look for in the next step.
2. Open the **Music** app. Choose **File → Import…** (some Macs say **Add to Library…**), and pick the playlist's file, `<playlist>.m3u8`. Its songs come with it.
3. The playlist is now on the left in Music, under *Playlists*.

If only the songs arrive and no playlist: choose **File → New → Playlist** and give it its name. Then open the playlist's folder in the Finder, select every song (**Cmd+A**) and drag them into the empty playlist.

**Do you pay for Apple Music?** Then you may not need the cable. With **Sync Library** on, your Mac uploads the songs and the playlist shows up on the phone by itself. Turn it on in both places, with the same Apple Account: on the Mac in **Music → Settings → General**, on the iPhone in **Settings → Apps → Music**. A long playlist takes a while. Apple may play its own copy of a song it knows. If this is you, you are done.

### Onto the phone, with the cable

4. Connect the iPhone and unlock it. If it asks, tap **Trust** and enter its code.
5. Open a **Finder** window and choose your iPhone on the left.
6. Choose **Music** at the top, and tick **Sync music onto** your iPhone. Choose **Selected artists, albums, genres, and playlists**, and tick your playlist.
7. Press **Apply**, and wait until it is done before you unplug the phone.

> [!WARNING]
> If it says that the iPhone is **synced with another library**, and offers **Erase and Sync**: that removes the music that is on the phone now and replaces it with this Mac's. Press **Cancel** unless that is what you want.

If the Finder won't sync music because **Sync Library** is on, use that instead (above). Turning it off on the phone also takes the Apple Music songs you saved off it, until you turn it on again.

**Every time you plug the phone in**

8. In the same window choose **General**, tick **Automatically sync when this iPhone is connected**, and press **Apply**. From now on, plugging the phone in is enough to bring it up to date with the Music app.
9. No cable at all: tick **Show this iPhone when on Wi-Fi** there too. It then syncs whenever the phone is charging on the same Wi-Fi as the Mac.

With **Music app** switched on in Multi-MP3 (above), that is everything: a run brings the new songs, Music gets them, and the phone takes them along when you plug it in. Without it, drag the new songs from the playlist's folder into the playlist in Music after a run.

## Onto your iPhone, from Windows

**With CopyTrans Manager**, a free program by another company. It adds songs to the phone and leaves alone what is on it, Apple Music included.

1. Get it from [copytrans.net](https://www.copytrans.net/copytransmanager/), install it and open it.
2. Connect the iPhone and unlock it. If it asks, tap **Trust** and enter its code. If CopyTrans doesn't see the phone, it needs Apple's drivers: [its own guide](https://www.copytrans.net/support/product-related-faqs/copytrans-drivers-installer/) has them.
3. Under *Playlists* on the left, press **+** and type the playlist's name.
4. Right-click Multi-MP3's icon by the clock, choose **Open the songs' folder**, and drag the playlist's folder onto that new playlist.
5. Press **Update** at the top, and wait until it is done before you unplug the phone.

New songs later: drag only those into the same playlist, and press **Update** again. CopyTrans has nothing that does it when you plug the phone in.

**With Apple's own apps,** which can sync by themselves. Take either this way or CopyTrans, not both: this one replaces the music on the phone with what is on the PC.

1. Get **Apple Music** and **Apple Devices** from the Microsoft Store.
2. In Apple Music, add the playlist's folder to your library and make a playlist of it.
3. Connect the iPhone and unlock it. In **Apple Devices** choose it, then **Music**, tick **Sync music onto** your iPhone and your playlist, and press **Apply**.
4. For every time you plug it in: choose **General**, tick **Automatically sync when this iPhone is connected**, and press **Apply**.

It doesn't work while **Sync Library** is on in Apple Music. With a subscription that is on, and brings the songs to the phone without a cable.

## On the iPhone

Open the playlist in the Music app. If the songs aren't in order, sort it by **Title** (the button with the three dots, or the one with the lines): every song has a hidden sort title with its number, so by title means in playlist order.

To see new names or tags on songs that are already on the phone, remove the playlist there and add it again.

## With Docker or a terminal

For Linux, for a computer that is always on, or to change the code.

### 1. Get the app

```powershell
git clone https://github.com/TC6IDM/Multi-MP3.git
cd Multi-MP3
```

Without git: **Code → Download ZIP** on GitHub, and unpack it. Updating is easier with git.

### 2. Start it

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

## Next

- **A newer version:** the app gets it by itself when nobody is using it, or at once with **Update available** at the top right of the page. Your playlists, settings and music stay. (Version 2.1.1 and older can't do that yet: install the new one over it once, on a Mac after quitting the app.)
- **The songs somewhere else:** quit the app, move everything in that folder to the new one (the hidden folders too, they remember what is done), start the app again and choose the new folder under **System → Songs and links file**. The file with your playlists, `links.txt`, is chosen there too. It only works on the computer the app runs on, not from your phone.
- Settings are in a file called `.env`: copy `.env-example` to `.env` and change what you need. The [README](../README.md#configuration) lists them all. Restart the app afterwards (with Docker: `docker compose up -d web`).
- **Open the page on your phone:** set `WEB_USERNAME` and `WEB_PASSWORD` first, or anyone on your network can use it. Then set `WEB_BIND=0.0.0.0` (Docker) or start it with `./web.ps1 -Lan`, and open `http://<your computer's name or IP address>:8080`.
- Something doesn't work: [Troubleshooting](troubleshooting.md). A new version or a new computer: [Upgrading, backups and moving](upgrading.md).
