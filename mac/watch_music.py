"""Throwaway (#353): does a song Music said yes to sometimes not go in, or only show up late?"""
import collections, pathlib, subprocess, sys, time
sys.path.insert(0, ".")
from src import music_app
root = pathlib.Path(sys.argv[1]) / "watch"; root.mkdir()
seen = collections.Counter()
for round_ in range(int(sys.argv[2])):
    p = music_app._tell("open", "", f"Watch {round_}")
    files = []
    for n in ("Zebra", "Apple", "Mango"):
        f = root / f"{round_} {n}.m4a"
        subprocess.run([".tools/ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine={300 + round_ * 7 + len(files) * 50}:d=3", "-c:a", "aac",
                        "-metadata", f"title={n} {round_}", "-metadata", "artist=Zoë", str(f)], check=True)
        files.append(str(f))
    began = time.monotonic()
    said = music_app._tell("add", p, *files).split("\n")
    looks = []
    for wait in (0, 1, 3, 6):
        time.sleep(wait)
        have = sorted(s[1] for s in music_app._listed(p))
        looks.append(f"{time.monotonic() - began:.1f}s:{len(have)}")
        if len(have) == 3 and wait >= 3:
            break
    seen[(len(have), looks[0].split(":")[1])] += 1
    print("WATCH", round_, looks, "" if len(have) == 3 and looks[0].endswith(":3") else (said, have), flush=True)
print("WATCH total (in the end, at once):", dict(seen))
