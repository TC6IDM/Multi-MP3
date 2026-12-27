import errno
import logging
import os
import random
from pathlib import Path

import pytest

import web_app
from src import links
from src.state import playlist_key
from src.utils import clean_url, provider_for

LOG = logging.getLogger("test-links")

TEXT = """#https://open.spotify.com/playlist/AAA?si=1 metal?

# --- soundcloud ---
https://soundcloud.com/me/sets/gym-bangers?si=x gym bangers
[My Mix](https://www.youtube.com/playlist?list=PL1)
not a link at all
"""


def test_a_missing_file_starts_as_the_example(tmp_path):
    path = tmp_path / "links.txt"
    assert links.create_missing(path) and path.read_bytes() == links.EXAMPLE.read_bytes()
    assert links.entries(path.read_text(encoding="utf-8")) == []      # its sample links showed up in the Links tab
    path.write_text("https://soundcloud.com/me/sets/mine\n")
    assert not links.create_missing(path)
    assert path.read_text() == "https://soundcloud.com/me/sets/mine\n"
    assert not links.create_missing(tmp_path / "gone" / "links.txt")


def test_parse_reads_labels_toggles_and_markdown():
    entries = links.entries(TEXT)
    assert [(e.provider, e.enabled, e.label, e.markdown) for e in entries] == [
        ("spotify", False, "metal?", False),
        ("soundcloud", True, "gym bangers", False),
        ("youtube", True, "My Mix", True),
    ]
    assert entries[1].line == 3


def test_round_trip_without_edits_is_lossless():
    edited = [e.to_dict() for e in links.entries(TEXT)]
    assert links.apply_edits(TEXT, edited) == TEXT


def test_toggle_relabel_remove_and_add_keep_comments_in_place():
    entries = [e.to_dict() for e in links.entries(TEXT)]
    entries[0]["enabled"] = True                      # switch metal? on
    entries[1]["label"] = "GYM"                       # relabel
    del entries[2]                                    # remove the YouTube mix
    entries.append({"url": "https://soundcloud.com/x/sets/new", "label": "new one", "enabled": True})
    out = links.apply_edits(TEXT, entries)
    assert out.splitlines() == [
        "https://open.spotify.com/playlist/AAA?si=1 metal?",
        "",
        "# --- soundcloud ---",
        "https://soundcloud.com/me/sets/gym-bangers?si=x GYM",
        "not a link at all",
        "https://soundcloud.com/x/sets/new new one",
    ]


def test_invalid_urls_are_ignored():
    out = links.apply_edits("", [{"url": "https://example.com/nope", "label": "x"}])
    assert out == ""


OFF = ["  #https://soundcloud.com/a/sets/b", "\ufeff#https://soundcloud.com/a/sets/b",
       "\t## https://soundcloud.com/a/sets/b x", "\ufeff  # [b](https://www.youtube.com/playlist?list=PL2)"]


@pytest.mark.parametrize("line", OFF)
def test_a_link_shown_as_off_is_never_downloaded(tmp_path, line):
    on = "https://open.spotify.com/playlist/AAA"
    text = f"{line}\n{on}\n"
    assert [e.enabled for e in links.entries(text)] == [False, True]
    assert web_app.parse_link_text(text) == [on]
    path = tmp_path / "some.txt"
    path.write_text(text, encoding="utf-8")
    assert links.read_links(path, LOG) == {"spotify": [on], "applemusic": [], "youtube": [], "soundcloud": []}


@pytest.mark.parametrize("shared, link, provider", [
    ("https://music.youtube.com/playlist?list=PL1&si=x", "https://www.youtube.com/playlist?list=PL1&si=x", "youtube"),
    ("https://m.youtube.com/watch?v=a&list=PL1", "https://www.youtube.com/watch?v=a&list=PL1", "youtube"),
    ("http://m.soundcloud.com/a/sets/b", "http://soundcloud.com/a/sets/b", "soundcloud"),
    ("[Gym](https://m.soundcloud.com/a/sets/b)", "https://soundcloud.com/a/sets/b", "soundcloud"),
    ("this one: https://soundcloud.com/a/sets/b.", "https://soundcloud.com/a/sets/b", "soundcloud"),
    ("https://open.spotify.com/playlist/1?si=2,", "https://open.spotify.com/playlist/1?si=2", "spotify"),
    ("https://embed.music.apple.com/us/album/x/1?i=2", "https://music.apple.com/us/album/x/1?i=2", "applemusic"),
])
def test_links_as_a_phone_shares_them(shared, link, provider):
    assert clean_url(shared) == link and provider_for(link) == provider
    # One playlist, whichever way it was shared
    assert playlist_key(provider, link) == playlist_key(provider, link.replace("https://www.", "https://"))


@pytest.mark.parametrize("line", ["https://notyoutube.com/x", "https://m.example.com/youtube.com/x",
                                  "https://music.soundcloud.com/x", "https://evil-soundcloud.com/a"])
def test_other_addresses_are_still_no_links(line):
    assert clean_url(line) == ""


def test_a_first_line_behind_a_byte_order_mark_is_still_a_link():
    [e] = links.entries("\ufeffhttps://soundcloud.com/a/sets/b mine")
    assert (e.enabled, e.url, e.label) == (True, "https://soundcloud.com/a/sets/b", "mine")


def test_a_links_file_that_isnt_there_is_no_links(tmp_path, caplog):
    assert not any(links.read_links(tmp_path / "none.txt", LOG).values())
    assert "Failed to read links" in caplog.text


def test_a_playlist_pasted_twice_runs_once_and_the_first_link_wins(tmp_path, caplog):
    a, b = "https://soundcloud.com/a/sets/b", "https://www.youtube.com/watch?v=1&list=PL9"
    text = f"{a}?si=1 mine\n#{a}\n{b}\n{a}\nhttps://www.youtube.com/playlist?list=PL9 again\n"
    assert web_app.parse_link_text(text) == [f"{a}?si=1", b]
    assert web_app.parse_link_counts(text)["total"] == 2
    path = tmp_path / "some.txt"
    path.write_text(text, encoding="utf-8")
    assert links.read_links(path, LOG) == {"spotify": [], "applemusic": [], "youtube": [b], "soundcloud": [f"{a}?si=1"]}
    assert caplog.text.count("this run already has") == 2


HAND_WRITTEN = """\ufeff# My lists
# old: https://soundcloud.com/a/sets/b
[X](https://www.youtube.com/playlist?list=PL1) trailing note
https://soundcloud.com/a/sets/c\t# tab    and   spaces
   ##  https://open.spotify.com/playlist/AAA   indented
note first https://open.spotify.com/playlist/BBB


# the end"""


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("ending", ["", "\n", "\n\n"])
def test_a_save_leaves_every_other_line_as_it_was(tmp_path, newline, ending):
    path = tmp_path / "some.txt"
    before = (HAND_WRITTEN + ending).replace("\n", newline).encode("utf-8")
    path.write_bytes(before)

    def save(change):
        text = path.read_text(encoding="utf-8")
        edited = [e.to_dict() for e in links.entries(text)]
        change(edited)
        links.save(path, links.apply_edits(text, edited), tmp_path)

    save(lambda edited: None)
    assert path.read_bytes() == before
    save(lambda edited: edited[2].update(enabled=False))
    after = path.read_bytes().split(newline.encode())
    old = before.split(newline.encode())
    assert [i for i, (a, b) in enumerate(zip(old, after, strict=True)) if a != b] == [3]
    save(lambda edited: edited.append({"url": "https://soundcloud.com/new/sets/x"}))
    assert path.read_bytes().endswith(newline.encode() + b"https://soundcloud.com/new/sets/x" + newline.encode())
    assert path.read_bytes().split(newline.encode())[:9] == after[:9]


def test_removing_everything_leaves_an_empty_file():
    assert links.apply_edits("https://soundcloud.com/a/sets/b\n", []) == ""
    assert links.apply_edits("", [{"url": "https://soundcloud.com/a/sets/b"}]) == "https://soundcloud.com/a/sets/b\n"


def test_the_last_three_versions_are_kept(tmp_path):
    path, web = tmp_path / "links.txt", tmp_path / "downloads" / ".web"
    for i in range(6):
        links.save(path, f"# {i}\n", web)
        links.save(path, f"# {i}\n", web)              # nothing changed: not a version
    assert path.read_text() == "# 5\n"
    assert {p.name: p.read_text() for p in web.iterdir()} == {
        "links.txt.bak1": "# 4\n", "links.txt.bak2": "# 3\n", "links.txt.bak3": "# 2\n"}
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("code, saved", [(errno.EBUSY, True), (errno.ENOSPC, False)])
def test_a_links_file_that_cant_be_swapped(tmp_path, monkeypatch, code, saved):
    # EBUSY: docker compose mounts links.txt itself. A full disk: the old file stays.
    path, web = tmp_path / "links.txt", tmp_path / "web"
    links.save(path, "# old\n", web)
    swap = os.replace

    def refuses(src, dst):
        if Path(dst) == path:
            raise OSError(code, "no")
        swap(src, dst)

    monkeypatch.setattr(os, "replace", refuses)
    if saved:
        links.save(path, "# new\n", web)
    else:
        with pytest.raises(OSError):
            links.save(path, "# new\n", web)
    assert path.read_text() == ("# new\n" if saved else "# old\n")
    assert (web / "links.txt.bak1").read_text() == "# old\n" and not list(tmp_path.glob("*.tmp"))


def test_what_is_pasted_in_the_field():
    # The field for one address joined a list into one long one, and a wrong link was wiped (#198).
    found, rejected = links.pasted(
        "https://soundcloud.com/me/sets/a Gym mix\r\n"
        "\n# my lists\n"
        "https://youtu.be/x, https://open.spotify.com/album/2\n"
        "#https://soundcloud.com/me/sets/off\n"
        "music.apple.com/us/playlist/x/pl.1\n"
        "https://www.youtub.com/playlist?list=PL1\n"
        "https://on.soundcloud.com/abc\n"
        "hello there")
    assert [(e.url, e.label, e.enabled) for e in found] == [
        ("https://soundcloud.com/me/sets/a", "Gym mix", True),
        ("https://youtu.be/x", "", True),
        ("https://open.spotify.com/album/2", "", True),
        ("https://soundcloud.com/me/sets/off", "", False),
        ("https://music.apple.com/us/playlist/x/pl.1", "", True)]
    assert [r["text"].split("/")[-1] for r in rejected] == ["playlist?list=PL1", "abc", "hello there"]
    assert rejected[0]["why"].endswith("Did you mean youtube.com?")
    assert "short link" in rejected[1]["why"] and "Did you mean" not in rejected[2]["why"]


BLOCKS = """# --- gym ---
https://soundcloud.com/me/sets/a?si=1 one

# --- study ---
#https://soundcloud.com/me/sets/b two
# a note
[Three](https://www.youtube.com/playlist?list=PL3)
https://soundcloud.com/me/sets/d four
"""


def _moved(text, line, to):
    """The list with one link taken to another's place, as the Links tab sends it (#301)."""
    left = [e.to_dict() for e in links.entries(text)]
    left.insert(to, {**left.pop(line), "moved": True})
    after = links.apply_edits(text, left)
    assert [e.url for e in links.entries(after)] == [e["url"] for e in left]
    return after


@pytest.mark.parametrize("line, to, order", [
    (3, 2, "#g A . #s B #n D C ."),         # one step, inside its block
    (3, 0, "#g D A . #s B #n C ."),         # up into the first block, under its heading
    (2, 1, "#g A . #s C B #n D ."),         # the note stays, and so does the heading
    (0, 1, "#g . #s B A #n C D ."),         # down past a heading: it is in the next block
    (0, 3, "#g . #s B #n C D A .")])
def test_a_moved_link_joins_the_block_it_is_dropped_in(line, to, order):
    lines = dict(zip(["#g", "A", ".", "#s", "B", "#n", "C", "D"], BLOCKS.split("\n"), strict=False))
    assert _moved(BLOCKS, line, to) == "\n".join(lines[name] for name in order.split())


@pytest.mark.parametrize("text", [TEXT, BLOCKS, BLOCKS.rstrip("\n"), chr(0xFEFF) + BLOCKS.split("\n", 1)[1]])
def test_moving_never_loses_a_line(text):
    lots, n = random.Random(301), len(links.entries(text))
    now = text
    for _ in range(60):
        now = _moved(now, lots.randrange(n), lots.randrange(n))
        assert sorted(now.lstrip(chr(0xFEFF)).split("\n")) == sorted(text.lstrip(chr(0xFEFF)).split("\n"))
        assert now.startswith(chr(0xFEFF)) == text.startswith(chr(0xFEFF))


def test_two_moves_a_switch_and_a_removal_in_one_save():
    a, b, c, d = (e.to_dict() for e in links.entries(BLOCKS))
    now = links.apply_edits(BLOCKS, [{**d, "moved": True}, {**c, "moved": True}, {**a, "enabled": False}])
    assert [(e.url[-1], e.enabled) for e in links.entries(now)] == [("d", True), ("3", True), ("1", False)]
    assert [x for x in now.split("\n") if x.startswith("# ")] == ["# --- gym ---", "# --- study ---", "# a note"]
    # Dragged there and back before the save: nothing to do. Another order without a drag: neither
    assert links.apply_edits(BLOCKS, [a, {**b, "moved": True}, c, d]) == BLOCKS
    assert links.apply_edits(BLOCKS, [d, c, b, a]) == BLOCKS


def _without(text, *lines):
    """Saved without the links on these lines: the file then, and what it takes to undo each."""
    left = [e.to_dict() for e in links.entries(text) if e.line not in lines]
    return links.apply_edits(text, left), {r.pop("url"): r for r in links.removed_by(text, left)}


@pytest.mark.parametrize("text", [TEXT, TEXT.rstrip("\n"), chr(0xFEFF) + TEXT, TEXT + "\n\n# the end\n",
                                  "https://soundcloud.com/me/sets/only"])
def test_an_undo_gives_the_same_file(text):
    for e in links.entries(text):
        less, gone = _without(text, e.line)
        [was] = gone.values()
        assert less != text and links.put_back(less, **was) == text


def test_two_undone_in_either_order():
    both = [3, 4]           # neighbours: each was the other's landmark
    for order in (both, both[::-1]):
        less, gone = _without(TEXT, *both)
        by_line = {r["line"]: r for r in gone.values()}
        for line in order:
            less = links.put_back(less, **by_line[line])
        assert less == TEXT


def test_an_undo_after_the_file_was_changed():
    less, gone = _without(TEXT, 3)
    [was] = gone.values()
    changed = "# new at the top\nhttps://soundcloud.com/me/sets/new\n" + less.replace("not a link at all", "a note")
    back = links.put_back(changed, **was)
    lines = back.split("\n")
    assert lines[lines.index("# --- soundcloud ---") + 1] == was["raw"]
    assert sorted(lines) == sorted([*changed.split("\n"), was["raw"]])       # and nothing else touched
    # Put back by hand meanwhile, written another way: not twice
    by_hand = less + "https://soundcloud.com/me/sets/gym-bangers\n"
    assert links.put_back(by_hand, **was) == by_hand
    # Nothing left of where it was: by its number, or at the end before the last line break
    assert links.put_back("a\nb\nc\nd\ne\n", **was).split("\n")[3] == was["raw"]
    assert links.put_back("a\n", **was) == f"a\n{was['raw']}\n"
    assert links.put_back("", **was) in (was["raw"], was["raw"] + "\n")


def test_one_of_two_lines_for_a_playlist_can_be_undone():
    text = "https://soundcloud.com/me/sets/a one\n# between\nhttps://soundcloud.com/me/sets/a two\n"
    less, gone = _without(text, 2)
    assert links.put_back(less, **next(iter(gone.values()))) == text
