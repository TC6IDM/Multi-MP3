"""Throwaway (#353): does a song Music said yes to sometimes not go in, or only show up late?"""
import collections, pathlib, subprocess, sys, time
sys.path.insert(0, ".")
from src import music_app
root = pathlib.Path(sys.argv[1]) / "watch"; root.mkdir()
ADD = '''
on run argv
    set answers to ""
    repeat with i from 2 to count of argv
        set answers to answers & addSong(item i of argv, item 1 of argv) & linefeed
    end repeat
    return answers
end run
on addSong(thePath, theList)
    try
        set theFile to (POSIX file thePath) as alias
        tell application "Music"
            set t to add theFile to (first user playlist whose persistent ID is theList)
            try
                return "1 " & (persistent ID of t) & " " & (name of t)
            on error why number n
                return "1 none " & n & " " & why
            end try
        end tell
    on error why number n
        return "0 " & n & " " & why
    end try
end addSong
'''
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
    out = subprocess.run(["osascript", "-", p, *files], input=ADD, capture_output=True, text=True)
    said = out.stdout.strip().split("\n")
    looks = []
    for wait in (0, 0.5, 1, 2, 4, 8, 15):
        time.sleep(wait)
        have = sorted(s[1] for s in music_app._listed(p))
        looks.append(f"{time.monotonic() - began:.1f}s:{len(have)}")
        if len(have) == 3 and wait >= 1:
            break
    seen[(len(have), looks[0].split(":")[1])] += 1
    print("WATCH", round_, looks, "" if len(have) == 3 and looks[0].endswith(":3") else (said, have, out.stderr.strip()[-300:]), flush=True)
print("WATCH total (in the end, at once):", dict(seen))
