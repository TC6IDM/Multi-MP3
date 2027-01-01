"""What is on an iPhone and what a second send changes (#383), with a made-up phone."""

import json
from itertools import count

import pytest

from src import on_phone
from src.layout import phone_file
from src.on_phone import Library, OnPhone, PhoneList, PhoneSong
from src.songfile import audio_hash
from src.state import DONE, StateStore

YT = "https://www.youtube.com/playlist?list="


class Phone:
    """Does what a plan says, as rustunes would, and tells the record."""

    def __init__(self, root, number="UDID-1"):
        self.root, self.number = root, number
        self.songs, self.lists, self._ids = {}, {}, count(1)
        self.sent = []

    def put(self, title, artist="Abba", length=200.0):
        id_ = f"{next(self._ids):016x}"
        self.songs[id_] = PhoneSong(id_, title, artist, length)
        return id_

    def make(self, name, songs, can_change=True):
        id_ = f"{next(self._ids):016x}"
        self.lists[id_] = PhoneList(id_, name, tuple(songs), can_change)
        return id_

    @property
    def library(self):
        return Library(dict(self.songs), dict(self.lists))

    def plan(self, st):
        return OnPhone(self.root, self.number).plan(st, self.library)

    def send(self, st, stop_after=None):
        record = OnPhone(self.root, self.number)         # each time from disk, as after a restart
        plan = record.plan(st, self.library)
        new = {}
        for s in plan.send + plan.replace:
            if stop_after is not None and len(new) == stop_after:
                return plan
            new[s.key] = self.put(*on_phone._tags(s))
            self.sent.append(s.title)
            record.arrived(plan, s, new[s.key])
            if s.phone:
                del self.songs[s.phone]
        for s in plan.retag:
            title, artist = on_phone._tags(s)
            self.songs[s.phone] = PhoneSong(s.phone, title, artist, 200.0)
            record.arrived(plan, s, s.phone)
        order = plan.order(new)
        id_ = plan.on_phone or self.make(plan.name, [])
        self.lists[id_] = PhoneList(id_, plan.name, tuple(order))
        record.settled(plan, id_, order)
        return plan

    def titles(self, name):
        return [self.songs[i].title for p in self.lists.values() if p.name == name for i in p.songs]


@pytest.fixture(autouse=True)
def tags(monkeypatch):
    """The files are a line "title|artist|audio", so no ffmpeg is needed."""
    def read(path, frame):
        return path.read_text(encoding="utf-8").split("|")[{"TIT2": 0, "TPE1": 1}[frame]]

    monkeypatch.setattr(on_phone, "read_tag", read)
    monkeypatch.setattr(on_phone, "audio_hash", lambda p: p.read_text(encoding="utf-8").split("|")[2])
    monkeypatch.setattr(on_phone, "seconds", lambda p: 200.5)


@pytest.fixture
def phone(tmp_path):
    return Phone(tmp_path)


def save(root, link, titles, name="Music", **extra):
    """A playlist here. A song's id is its title, so the same one can be in two playlists."""
    st = StateStore(root).open("youtube", YT + link)
    st.update_meta(name=name, folder=link)
    st.sync_tracks([{"key": t, "id": t, "index": i, "title": t, "artists": ["Abba"]} for i, t in enumerate(titles, 1)])
    (root / link).mkdir(exist_ok=True)
    for i, t in enumerate(titles, 1):
        path = root / link / f"({i:04d}) {t}.m4a"
        if not path.exists():
            path.write_text(f"{t}|Abba|sound of {t}", encoding="utf-8")
        st.mark(t, DONE, file=path, save=False)
    st.save()
    return st


def test_a_second_send_has_nothing_to_do(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two"])
    assert phone.plan(st).state == "new"
    first = phone.send(st)
    assert [s.title for s in first.send] == ["One", "Two"] and first.size > 0
    again = phone.plan(st)
    assert again.state == "same" and not again.size
    assert phone.titles("Music") == ["One", "Two"]


def test_only_what_changed_is_sent(tmp_path, phone):
    phone.send(save(tmp_path, "a", ["One", "Two", "Three"]))
    st = save(tmp_path, "a", ["New", "Three", "One"])
    plan = phone.plan(st)
    assert ([s.title for s in plan.send], plan.replace, plan.retag) == (["New"], [], [])
    assert [phone.songs[i].title for i in plan.taken_out] == ["Two"] and plan.reorder
    phone.send(st)
    assert phone.titles("Music") == ["New", "Three", "One"]
    assert "Two" in {s.title for s in phone.songs.values()}     # out of the list, still on the phone
    assert phone.plan(st).state == "same"


def test_a_song_in_two_playlists_goes_over_once(tmp_path, phone):
    phone.send(save(tmp_path, "a", ["One", "Two"], "First"))
    phone.send(save(tmp_path, "b", ["Two", "Three"], "Second"))
    assert phone.sent == ["One", "Two", "Three"]
    assert phone.titles("First") == ["One", "Two"] and phone.titles("Second") == ["Two", "Three"]


def test_a_song_twice_in_one_playlist_is_in_it_once(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two"])
    st.data["tracks"]["Two"]["id"] = "One"
    st.save()
    phone.send(st)
    assert phone.sent == ["One"]


def test_a_song_copied_in_from_spotify_is_that_song(tmp_path):
    st = save(tmp_path, "a", ["One"])
    assert on_phone.song_key(st, {"id": "x", "spotify_id": "abc", "key": "x"}) == "spotify:abc"
    assert on_phone.song_key(st, {"key": "x"}) == f"youtube:{st.key}:x"


def test_a_replaced_file_replaces_the_one_on_the_phone(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two"])
    phone.send(st)
    other = save(tmp_path, "b", ["One"], "Other")
    phone.send(other)
    old = next(i for i, s in phone.songs.items() if s.title == "One")
    (tmp_path / "a" / "(0001) One.m4a").write_text("One|Abba|a better one", encoding="utf-8")
    plan = phone.plan(st)
    assert [(s.title, s.phone) for s in plan.replace] == [("One", old)] and not plan.send
    assert [phone.lists[i].name for i in plan.also_in] == ["Other"]     # it would lose the song
    assert plan.order()[0] == old                                      # until the new one is there
    phone.send(st)
    assert phone.titles("Music") == ["One", "Two"] and len(phone.songs) == 2
    assert phone.plan(st).state == "same"


def test_a_renamed_file_or_song_is_not_sent_again(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two"])
    phone.send(st)
    file = tmp_path / "a" / "(0001) One.m4a"
    moved = file.rename(tmp_path / "a" / "(0007) One.m4a")
    st.mark("One", DONE, file=moved)
    st.note("One", tagged="another number")
    assert phone.plan(st).state == "same"
    moved.write_text("One (Live)|Abba|sound of One", encoding="utf-8")
    plan = phone.plan(st)
    assert [s.key for s in plan.retag] == ["youtube:One"] and not plan.send and not plan.replace
    phone.send(st)
    assert phone.titles("Music") == ["One (Live)", "Two"] and phone.sent == ["One", "Two"]
    assert phone.plan(st).state == "same"


def test_two_playlists_do_not_take_turns_changing_a_song(tmp_path, phone):
    """Each has a file of its own, and the phone has one song."""
    a, b = save(tmp_path, "a", ["One"], "A"), save(tmp_path, "b", ["One"], "B")
    (tmp_path / "b" / "(0001) One.m4a").write_text("One|Abba|another rip", encoding="utf-8")
    phone.send(a)
    phone.send(b)
    assert phone.sent == ["One"]
    b.note("One", chosen="https://youtu.be/x")          # asked for, so now it counts
    assert [s.title for s in phone.send(b).replace] == ["One"]
    assert phone.plan(a).replace == [] and phone.plan(b).state == "same"


def test_a_restored_phone_starts_again_without_doubles(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two", "Three"])
    phone.send(st)
    phone.songs.clear()
    phone.lists.clear()
    had = phone.put("Two", "ABBA, Cher", 201.0)         # put back by another program
    phone.put("One", "Somebody Else")                   # and another song of that name
    phone.put("Three", length=150.0)                    # and another edit
    plan = phone.send(st)
    assert plan.state == "new" and [s.title for s in plan.send] == ["One", "Three"]
    assert next(s.phone for s in plan.songs if s.title == "Two") == had
    assert phone.plan(st).state == "same"


def test_another_phone_has_a_record_of_its_own(tmp_path, phone):
    st = save(tmp_path, "a", ["One"])
    phone.send(st)
    other = Phone(tmp_path, "UDID-2")
    assert [s.title for s in other.plan(st).send] == ["One"]
    other.send(st)
    assert phone.plan(st).state == other.plan(st).state == "same"
    assert len(list((tmp_path / ".state").glob("iphone-*.json"))) == 2
    assert not any("UDID" in p.name + p.read_text(encoding="utf-8") for p in (tmp_path / ".state").glob("*.json"))
    assert len(StateStore(tmp_path).all()) == 1         # it isn't taken for a playlist


def test_what_copytrans_sent_is_taken_over(tmp_path, phone):
    """It sends a song once for each playlist: each list keeps the copy it has."""
    one_a, two, one_b = phone.put("One"), phone.put("Two"), phone.put("One")
    a_list, b_list = phone.make("A", [one_a, two]), phone.make("B", [one_b])
    a, b = save(tmp_path, "a", ["One", "Two"], "A"), save(tmp_path, "b", ["One"], "B")
    for st, list_id in ((a, a_list), (b, b_list), (a, a_list), (b, b_list)):
        plan = phone.send(st)
        assert (plan.state, plan.on_phone, plan.kept) == ("same", list_id, [])
    assert not phone.sent and phone.lists[b_list].songs == (one_b,)


def test_songs_somebody_added_on_the_phone_stay(tmp_path, phone):
    phone.send(save(tmp_path, "a", ["One", "Two"]))
    (id_, there), = phone.lists.items()
    theirs = phone.put("Their own")
    phone.lists[id_] = PhoneList(id_, "Music", (theirs, *there.songs))
    plan = phone.send(save(tmp_path, "a", ["Two", "New"]))
    assert plan.kept == [theirs] and len(plan.taken_out) == 1
    assert phone.titles("Music") == ["Two", "New", "Their own"]
    assert phone.plan(save(tmp_path, "a", ["Two", "New"])).kept == [theirs]


def test_a_playlist_that_cannot_be_changed_or_told_apart_is_left_alone(tmp_path, phone):
    st = save(tmp_path, "a", ["One"])
    made_there = phone.make("Music", [], can_change=False)
    assert phone.plan(st).state == "new"
    phone.make("Music", [])
    assert phone.plan(st).on_phone not in ("", made_there)
    phone.make("Music", [])
    assert phone.plan(st).state == "new"


def test_another_name_here_is_another_name_there(tmp_path, phone):
    phone.send(save(tmp_path, "a", ["One"]))
    st = save(tmp_path, "a", ["One"], "Renamed")
    plan = phone.plan(st)
    assert plan.rename and plan.state == "changed"
    phone.send(st)
    assert [p.name for p in phone.lists.values()] == ["Renamed"]


def test_a_send_that_was_cut_off_goes_on_where_it_was(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two", "Three"])
    phone.send(st, stop_after=1)
    phone.put("Two")                # arrived, and the cable came out before it was noted
    assert [s.title for s in phone.send(st).send] == ["Three"]
    assert phone.titles("Music") == ["One", "Two", "Three"]


def test_a_song_that_is_missing_here_is_not_sent(tmp_path, phone):
    st = save(tmp_path, "a", ["One", "Two"])
    (tmp_path / "a" / "(0002) Two.m4a").unlink()
    assert [s.title for s in phone.plan(st).send] == ["One"]


@pytest.mark.parametrize("text", ["", "{", "[]", '{"songs": [], "playlists": 3}',
                                  '{"songs": {"a": 1}, "playlists": {}}'])
def test_a_damaged_record_costs_nothing(tmp_path, phone, text):
    st = save(tmp_path, "a", ["One"])
    phone.send(st)
    phone_file(tmp_path, phone.number).write_text(text, encoding="utf-8")
    plan = phone.send(st)
    assert plan.state == "same" and phone.sent == ["One"]


def test_a_reset_playlist_is_still_what_it_was(tmp_path, phone):
    """Its songs are to do again, and their files are still there. This emptied it on the phone."""
    st = save(tmp_path, "a", ["One", "Two"])
    phone.send(st)
    st.reset()
    assert [t["status"] for t in st.ordered()] == ["pending", "pending"]
    assert phone.plan(st).state == "same" and on_phone.since_last_time(tmp_path, st) == "same"


def test_looking_writes_nothing(tmp_path, phone):
    phone.plan(save(tmp_path, "a", ["One"]))
    assert not phone_file(tmp_path, phone.number).exists()


def test_what_rustunes_prints():
    tracks = {"data": {"tracks": [
        {"id": "01", "title": "One", "artist": None, "duration_ms": 1500, "availability": {"placeholder": False}},
        {"id": "02", "title": "In the cloud", "artist": "A", "duration_ms": 1, "availability": {"placeholder": True}}]}}
    lists = {"playlists": [{"playlist_id": "0a", "name": "Mine", "songs": 1, "track_ids": ["01"],
                            "can_change": False, "reason": "made on the iPhone"}]}
    library = Library.read(json.loads(json.dumps(tracks)), lists)
    assert library.songs == {"01": PhoneSong("01", "One", "", 1.5)}
    assert library.lists == {"0a": PhoneList("0a", "Mine", ("01",), False)}


def box(kind, body):
    return (len(body) + 8).to_bytes(4, "big") + kind + body


def test_the_sound_of_a_file_is_not_its_tags(tmp_path):
    def same(a, b):
        (tmp_path / "a").write_bytes(a)
        (tmp_path / "b").write_bytes(b)
        return audio_hash(tmp_path / "a") == audio_hash(tmp_path / "b")

    start, sound = box(b"ftyp", b"M4A "), box(b"mdat", b"sound" * 50)
    long = (1).to_bytes(4, "big") + b"mdat" + (16 + 250).to_bytes(8, "big") + b"sound" * 50
    assert same(start + box(b"moov", b"tags") + sound, start + sound + box(b"moov", b"other, longer tags"))
    assert same(start + sound, start + long)
    assert not same(start + sound, start + box(b"mdat", b"Sound" * 50))
    assert not same(start + sound[:-9], start + sound[:-9] + b"x")      # cut off: all of it counts
    id3 = b"ID3\x03\x00\x00\x00\x00\x01\x00" + b"t" * 128
    mp3 = b"\xff\xfb" + b"frames" * 60
    assert same(mp3, id3 + mp3) and same(mp3, mp3 + b"TAG" + b"x" * 125)
    assert not same(mp3, mp3 + b"more")
