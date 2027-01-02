"""Does the iPhone program that the set-up brought start, and read a song, the way src/iphone.py runs it (#382)?
For CI, from the installed app's folder and with its Python. No phone needed, and none is written to."""

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from src import iphone, tools  # noqa: E402
from src.songfile import write_tags  # noqa: E402

command = tools.rustunes_command()
assert command and ".tools" in command[0], command
tools.use_own_tools()
with tempfile.TemporaryDirectory() as tmp:
    song = Path(tmp) / "Zoë’s songs" / "(0001) Inéz 夜.m4a"
    song.parent.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=3", "-c:a", "aac", str(song)], check=True)
    write_tags(song, {"TIT2": "Inéz 夜", "TPE1": "Zoë", "TALB": "Music"})
    said = iphone._run("validate", tools.rustunes_path(song), limit=120)
    title = said["validation"]["projected_tags"]["title"]
    assert title == "Inéz 夜", title
# CI has no phone: a list with nothing in it, or the sentence that says why not
try:
    print("phones:", iphone._run("device", "list", "--json", limit=120))
except iphone.PhoneError as e:
    print("no phone:", e, "| Apple's service is there:", iphone._service_is_there())
print("ok: the iPhone program runs and reads a song")
