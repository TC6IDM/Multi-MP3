"""Puts songs into the real Music app: try_music.py <folder> <an .m4a>. For CI, from the app's folder.

Ends with 3 when macOS doesn't let us, 1 when something is wrong.
"""

import os
import pathlib
import subprocess
import sys

if not os.environ.get("CI"):
    sys.exit("This fills the real Music app. Only for a computer that is thrown away.")
sys.path.insert(0, os.getcwd())
from src import music_app  # noqa: E402
from src.state import DONE, StateStore  # noqa: E402

FFMPEG = ".tools/ffmpeg" if os.path.exists(".tools/ffmpeg") else "ffmpeg"
root, song = pathlib.Path(sys.argv[1], "for Music"), sys.argv[2]
st = StateStore(root).open("youtube", "https://www.youtube.com/playlist?list=TRY")
(root / "Zoë’s try").mkdir(parents=True)


def songs(*names):
    st.update_meta(name="Zoë’s try", folder="Zoë’s try")
    st.sync_tracks([{"key": n, "id": n, "index": i, "title": n} for i, n in enumerate(names, 1)])
    for i, n in enumerate(names, 1):
        path = root / "Zoë’s try" / f"({i:04d}) {n}.m4a"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", song, "-c", "copy", "-metadata", f"title={n}",
                        "-metadata", f"sort_name=({i:04d}) {n}", str(path)], check=True)
        st.mark(n, DONE, file=path)
    st.save()


app = music_app.MusicApp()


def sync():
    app.sync(root)
    told = app.about(root)
    print(told, flush=True)
    if told["error"]:
        sys.exit(3 if "Automation" in told["error"] or "didn't answer" in told["error"] else 1)
    [kept] = app._read(root)["playlists"].values()
    return sorted((s[3], s[1]) for s in music_app._listed(kept["id"]))


app.switch(root, True)
songs("Zebra", "Apple")
there = sync()
assert [n for _, n in there] == ["Zebra", "Apple"], there
songs("New", "Zebra", "Apple")
there = sync()
assert there == [("(0001) New", "New"), ("(0002) Zebra", "Zebra"), ("(0003) Apple", "Apple")], there
print("ok: once, and in order")
