# Troubleshooting

The **System** tab shows which tools the app found and their versions. **Failed tracks** on the Library tab lists every song that couldn't be downloaded, with the reason. The log is under **Run log** on Live, in `docker compose logs web`, or in the window the app runs in.

## Starting

**The installer says "Multi-MP3 isn't complete yet"**
Something couldn't be downloaded. Open Multi-MP3 from the Start menu: it offers to try again, and says in its window what went wrong.

**Mac: "Apple could not verify Multi-MP3", or "Multi-MP3 Not Opened"**
Press **Done**. Then **System Settings → Privacy & Security**, scroll down, **Open Anyway**. The app isn't registered with Apple, which costs a yearly fee. [With pictures, and what to do when the button isn't there](getting-started.md#the-easy-way-on-a-mac).

**Mac: "Multi-MP3 isn't complete yet"**
Something couldn't be downloaded. **Try Again** carries on where it stopped. The whole story is in `setup.log`, in `~/Library/Application Support/Multi-MP3`.

**"spotdl not found", or "spotdl isn't working"**
Until spotdl works again, the app reads a Spotify playlist from Spotify's own page and searches YouTube for each song. That page shows the first 100 songs of a playlist (ten of an artist), so songs further down wait. Nothing leaves your playlists meanwhile.

To set spotdl up again:

- With the installer: close the app, delete the folder `.venv-spotdl` inside its folder and open it again. It offers to complete itself.
- With the Mac app: quit it, delete `.venv-spotdl` in `~/Library/Application Support/Multi-MP3` and open it again. (Shift+Cmd+. shows hidden folders.)
- Without Docker: delete `.venv-spotdl`, then run its two lines from [Getting started](getting-started.md#2-start-it).
- With Docker: get the newest version, then `docker compose up -d --build web`.

If it still fails, Spotify has probably changed something, and spotdl needs an update from its makers.

**ffmpeg is "not found" on the System tab**
Install it (`./setup.ps1` in the app's folder, or `winget install Gyan.FFmpeg`), open a new terminal and start the app from there. Without it most downloads fail, and the volume isn't evened out.

**deno is "not found", or YouTube fails with HTTP 403**
yt-dlp needs Deno for YouTube. It is installed with the app's packages, so this usually means that the app was started from another environment, or that `uv sync --extra web` hasn't run since an update.

**Port 8080 is already in use**
Something else has it, often an earlier copy of this app. Close that, or use another port: `./web.ps1 -Port 8090` (`./web.sh --port 8090`). With Docker, change the first `8080` in the `ports` line of `docker-compose.yml`, giving `:8090:8080`.

**Docker: "bind source path does not exist … links.txt"**
There is no `links.txt` yet. Copy `links.example.txt` to `links.txt`.

**Docker: there is a *folder* called `.env` or `links.txt`**
Older versions made one when the file was missing. Delete the empty folder and make the file.

**Docker: "Mounts denied", or the downloads folder stays empty**
Docker Desktop on a Mac has to be allowed to use the folder: Settings → Resources → File sharing.

**Docker on Linux: "The app can't write in …"**
The app runs as a normal user, number 1000, and the folder belongs to somebody else: often to root, from an older version. In the app's folder: `sudo chown -R 1000 downloads .spotdl`. If `id -u` says that you aren't 1000, put `APP_UID=` and your number in `.env`, use that number in the command, and build again.

**It says that only one of WEB_USERNAME and WEB_PASSWORD is set, and stops**
Set both, or neither. With Docker, put 'single quotes' around a value with a `$` or `#` in it.

**The page opens as localhost, but not under a name of your own**
Add the name to `ALLOWED_HOSTS` in `.env`. This keeps other websites from using your copy of the app. From another computer or a phone, `WEB_BIND` has to allow it too ([Getting started](getting-started.md#next)).

## Downloading

**"YouTube refuses this connection for now"**
YouTube has decided that your internet connection asks for too many videos, or shares its address with somebody who does (a VPN, for one). It then wants a sign-in, to "confirm you're not a bot", for nearly every video. Nothing is wrong with the song. The app stops asking for a while, and songs it didn't get to stay to do.

1. Wait. It often passes by itself, though it can take many hours, and the next run looks for those songs again. Trying again and again makes it last longer. **Careful** speed on the next run helps too.
2. Turn off a VPN, if you use one.
3. If it stays, press **Link YouTube** on the **System** tab and sign in with a spare Google account. YouTube can block an account that downloads a lot. More about it, and how it goes with Docker: [Age-restricted YouTube videos](../README.md#age-restricted-youtube-videos).

**SoundCloud keeps cooling down**
SoundCloud refused, so the app waits: carrying on would only make the block longer. Leave it, or use **Careful**. Nothing is lost: a later run continues where this one stopped. `SOUNDCLOUD_AUTH_TOKEN` gives a signed-in session with much higher limits.

**"No internet connection, so this run stops here"**
The app waited five minutes for it to come back. No song counts as failed: start the run again later and it carries on from there.

**Many songs fail that used to work**
Usually a site has changed. **System → Update yt-dlp**, then restart. With Docker that update lasts until the next build; a newer version of the app brings it for good.

**A song is "unavailable"**
It was removed, is private, or is blocked in your country. Or SoundCloud only streams it encrypted (DRM), which can't be downloaded. The app then looks for the same song on YouTube, and only takes a clear match. If there is none, the song is skipped from then on. When something came close, **Check matches** in the Library lets you choose. **Retry failed** in the Library looks again, and **Failed tracks** has search links to find it yourself. Found it? Open the playlist, then the song, and paste the link under **Use another source**. Don't want it at all? **Ignore this song**, in the same place.

**A song is the wrong version**
A live recording, a remix, or another song altogether. Open the playlist, then the song's details: **Use another source** takes a YouTube or SoundCloud link to the right one and puts it in its place.

**A YouTube video wants you to confirm your age**
See [Age-restricted YouTube videos](../README.md#age-restricted-youtube-videos).

**A Spotify playlist finds nothing**
Private playlists can't be read, and the ones Spotify makes just for you (Discover Weekly, Daily Mix) often can't either. Copy the songs to a public playlist of your own and use that link.

**A song is the wrong version**
Spotify songs come from YouTube, and spotdl picks the video, so downloading it again gives the same one. Put the right file in its place, under exactly the same name. The app keeps it, until you reset the playlist.

## Files

**A song's old file "couldn't be replaced", or a song keeps its old name**
Another program has the file open. Close it in your player or CopyTrans and run the playlist again.

**"The folder with your songs can't be reached"**
It is on a network or USB drive that isn't connected, or that dropped out during a run. Connect it and run again. Songs that are already there aren't downloaded twice.

**A folder can't be opened in PowerShell**
Its name ends in a space or a dot, because the playlist's name does. Windows Explorer opens it.

**"This playlist's name is so long that Windows may refuse its songs' files"**
Put the songs closer to the start of the drive, `C:\Music` for example: quit the app, move what is in the songs' folder there, start the app and choose it under **System → Songs and links file**.

**A progress record is damaged**
The app uses the copy from before the last save and keeps the damaged file next to it (`.corrupt-…`). Songs whose file is there count as done.

## The page

**It looks odd after an update**
Reload without the cache: Ctrl+Shift+R, or Cmd+Shift+R on a Mac.

**Something else**
Open an [issue](https://github.com/TC6IDM/Multi-MP3/issues) with the last lines of the log. Take out anything private first, like links to your own playlists.
