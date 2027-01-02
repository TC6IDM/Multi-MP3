"""Stands in for rustunes and a phone: keeps the "phone" in a JSON file, and prints what rustunes would (#384)."""

import json
import os
import re
import sys
import time
from pathlib import Path


def here(path: str) -> Path:
    """/c/Songs is C:\\Songs: the real one runs on Cygwin's Unix layer there."""
    return Path(re.sub(r"^/([a-z])/", r"\1:/", path) if sys.platform == "win32" else path)


def main() -> None:
    at = Path(os.environ["FAKE_PHONE"])
    phone = json.loads(at.read_text(encoding="utf-8"))
    args = [a for a in sys.argv[1:] if a not in ("--json", "--yes", "--song-covers")]
    for option in ("--device", "--message-format"):
        if option in args:
            i = args.index(option)
            del args[i:i + 2]
    phone.setdefault("asked", []).append(args[:2])

    def say(**record: object) -> None:
        print(json.dumps(record), flush=True)

    def report(kind: str, **what: object) -> None:
        say(type="report", kind=kind, report=what)

    def number() -> str:
        phone["last"] = phone.get("last", 0) + 1
        return f"{phone['last']:016x}"

    def option(name: str) -> str | None:
        return args[args.index(name) + 1] if name in args else None

    say(type="start")
    print("not JSON at all")
    if why := phone.get("fails", {}).get(" ".join(args[:2])) or phone.get("fails", {}).get(args[0]):
        say(type="result", ok=False, outcome="failed", exit_code=1, error={"message": why, "causes": []})
        at.write_text(json.dumps(phone), encoding="utf-8")
        sys.exit(1)
    if phone.get("busy_once") == args[0]:       # seen right after a change: it was still writing its library
        phone["busy_once"] = None
        say(type="result", ok=False, outcome="failed", exit_code=1,
            error={"message": "catalog capture retained", "causes": ["catalog files changed across capture"]})
        at.write_text(json.dumps(phone), encoding="utf-8")
        sys.exit(1)
    match args[:2]:
        case ["device", "list"]:
            report("devices", devices=phone.get("devices", [{"udid": "UDID-1", "name": "Test iPhone"}]))
        case ["device", "info"]:
            free = phone.get("free", 10**10)
            report("lockdown_domain", domain=option("--domain"), value={"TotalDataAvailable": free})
        case ["library", "list"]:
            report("library_list", data={"tracks": [dict(t, id=i) for i, t in phone["songs"].items()]})
        case ["playlist", "list"]:
            for i in range(1, 5 if phone.get("first_look") else 1):        # it reads every song, once
                say(type="progress", phase="index_audio", done=i, total=4, current={"reused": False})
                time.sleep(phone["first_look"])
            report("playlists", playlists=[
                {"playlist_id": i, "name": p["name"], "track_ids": p["songs"], "can_change": p.get("can_change", True),
                 "cover": p.get("cover")}
                for i, p in phone["lists"].items()], covers=not phone.get("old_tool"),
                **({} if phone.get("old_tool") else {"tracks": [dict(t, id=i) for i, t in phone["songs"].items()]}))
        case ["playlist", what]:
            songs = here(option("--tracks-from") or "").read_text(encoding="utf-8").split()
            assert all(s in phone["songs"] for s in songs) and len(set(songs)) == len(songs)
            id_ = number() if what == "create" else args[2]
            name = args[2] if what == "create" else option("--rename") or phone["lists"][id_]["name"]
            phone["lists"][id_] = {**phone["lists"].get(id_, {}), "name": name, "songs": songs}
            if cover := option("--cover"):
                picture = here(cover).read_bytes()
                assert picture.startswith(b"\xff\xd8") and not phone.get("old_tool")
                phone["lists"][id_]["cover"] = number()
            report("playlist_write", outcome="completed", playlist_id=id_, songs=len(songs),
                   cover=phone["lists"][id_].get("cover") if cover else None)
        case ["metadata", "set"] if phone.get("shared_artist") and "--artist" in args:
            say(type="result", ok=False, outcome="failed", exit_code=1, error={
                "message": "track 0x1", "causes": ['the track is not the representative of its artist group "Abba"']})
            at.write_text(json.dumps(phone), encoding="utf-8")
            sys.exit(1)
        case ["metadata", "set"]:
            song = phone["songs"][args[2]]
            song.update(title=option("--title") or song["title"], artist=option("--artist") or song["artist"])
        case ["push", _] if phone.get("unread"):
            say(type="notice", code="sync_blocked", holds=[{"path": "0001.m4a", "code": phone["unread"]}])
            say(type="result", ok=False, outcome="blocked", exit_code=3)
            at.write_text(json.dumps(phone), encoding="utf-8")
            sys.exit(3)
        case ["pull", *_]:
            phone["unread"] = phone.get("unread_after")
        case ["push", folder]:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from src.songfile import read_tag, seconds

            files, skipped = sorted(here(folder).iterdir()), []
            albums, own = {s.get("album") for s in phone["songs"].values()}, "--song-covers" in sys.argv
            assert not (own and phone.get("old_tool"))
            for i, f in enumerate(files):
                title, id_ = read_tag(f, "TIT2"), number()
                say(type="progress", phase="insert", done=i, total=len(files), bytes_done=0,
                    current={"path": f.name, "track_id": id_})
                time.sleep(phone.get("slow", 0))
                if title in phone.get("refuses", []):
                    skipped.append({"path": f.name, "code": "x", "reason": "not this one"})
                    continue
                phone["songs"][id_] = {"title": title, "artist": read_tag(f, "TPE1"),
                                       "sort_title": read_tag(f, "TSOT"), "album": read_tag(f, "TALB"),
                                       "size": f.stat().st_size,
                                       "own_cover": own or read_tag(f, "TALB") not in albums,
                                       "duration_ms": round((seconds(f) or 0) * 1000)}
            report("sync", outcome="completed", skipped=skipped)
        case ["delete", *_]:
            for id_ in args[1:]:
                del phone["songs"][id_]
                for p in phone["lists"].values():
                    p["songs"] = [s for s in p["songs"] if s != id_]
            report("removal", removed=len(args) - 1)
    at.write_text(json.dumps(phone), encoding="utf-8")
    say(type="result", ok=True, outcome="completed", exit_code=0)


main()
