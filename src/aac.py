"""Turning an .m4a up or down without re-encoding it (what aacgain does).

AAC stores volume the way MP3 does: every channel of every frame carries an
8-bit "global gain", and one more makes it decode 2^(1/4) louder, 1.5 dB. The
hard part is finding it. In a stereo frame the second channel starts wherever
the first one happens to end, which nothing says: the first has to be read to
its last Huffman codeword. So this walks the AAC bitstream, decoding only as
much as it takes to know where things are.

Handles what YouTube, SoundCloud and ffmpeg make: AAC-LC, mono or stereo, 32 kHz
and up. Anything else raises UnsupportedError before a single byte is changed.
"""

from __future__ import annotations

import os
import signal
import struct
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from src.aac_tables import BANDS, SCALEFACTOR, SPECTRAL

# Scalefactors run 0-255, and 100 decodes a value as it stands. At or under this,
# even the largest value a codeword can hold (8191^(4/3) × 2^((60-100)/4), over the
# filterbank's 1024) is a fraction of the last bit of 16-bit audio: silence, and
# fade-outs. Clamping those at 0 can't be heard; letting them hold the whole
# track back can.
_INAUDIBLE_UP_TO = 60


class UnsupportedError(Exception):
    """Not a kind of AAC this can turn up or down."""


# ── The MP4 around it ───────────────────────────────────────────────────

def _boxes(buf: bytes | bytearray, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(type, content start, content end) of each box between two offsets."""
    while start + 8 <= end:
        size, kind, head = int.from_bytes(buf[start:start + 4], "big"), bytes(buf[start + 4:start + 8]), 8
        if size == 1:
            size, head = int.from_bytes(buf[start + 8:start + 16], "big"), 16
        elif size == 0:
            size = end - start
        if size < head or start + size > end:
            raise UnsupportedError("damaged MP4")
        yield kind, start + head, start + size
        start += size


def _find(buf: bytes | bytearray, start: int, end: int, *path: bytes) -> tuple[int, int] | None:
    for kind, a, b in _boxes(buf, start, end):
        if kind == path[0]:
            return (a, b) if len(path) == 1 else _find(buf, a, b, *path[1:])
    return None


def _ints(buf: bytes | bytearray, at: int, count: int, end: int, size: int = 4) -> list[int]:
    if count < 0 or at + count * size > end:
        raise UnsupportedError("damaged MP4")
    return [int.from_bytes(buf[i:i + size], "big") for i in range(at, at + count * size, size)]


def _config(buf: bytes | bytearray, a: int, b: int) -> tuple[int, int]:
    """(sample rate, channels) from the track's AudioSpecificConfig."""
    entry = a + 8                                   # version, flags, entry count
    if bytes(buf[entry + 4:entry + 8]) != b"mp4a":
        raise UnsupportedError(f"not AAC ({bytes(buf[entry + 4:entry + 8]).decode('latin-1').strip()})")
    esds = _find(buf, entry + 36, min(b, entry + int.from_bytes(buf[entry:entry + 4], "big")), b"esds")
    if esds is None:
        raise UnsupportedError("no AAC configuration")
    i, end = esds[0] + 4, esds[1]
    while i < end:                                  # nested descriptors: 3 > 4 > 5
        tag, size, i = buf[i], 0, i + 1
        while i < end:
            size, more, i = size << 7 | buf[i] & 0x7F, buf[i] & 0x80, i + 1
            if not more:
                break
        if tag == 3:
            flags, i = buf[i + 2], i + 3
            i += (2 if flags & 0x80 else 0) + (1 + buf[i] if flags & 0x40 else 0) + (2 if flags & 0x20 else 0)
        elif tag == 4:
            if buf[i] != 0x40:
                raise UnsupportedError("not AAC")
            i += 13
        elif tag == 5:
            return _audio_config(bytes(buf[i:min(i + size, end)]))
        else:
            i += size
    raise UnsupportedError("no AAC configuration")


_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)


def _audio_config(data: bytes) -> tuple[int, int]:
    r = _Bits(data)
    kind, rate_index, channels = r.read(5), r.read(4), r.read(4)
    rate = _RATES[rate_index] if rate_index < len(_RATES) else 0
    if kind != 2:
        raise UnsupportedError(f"AAC type {kind}, not LC")
    if rate not in BANDS or channels not in (1, 2):
        raise UnsupportedError(f"{rate} Hz, {channels} channels")
    if r.read(1):
        raise UnsupportedError("960-sample frames")
    if r.read(1):
        r.read(14)
    r.read(1)
    # "HE-AAC follows", said in a way that old players skip over.
    if r.left() >= 17 and r.read(11) == 0x2B7 and r.read(5) == 5 and r.read(1):
        raise UnsupportedError("HE-AAC")
    return rate, channels


@dataclass
class _Track:
    rate: int
    channels: int
    frames: list[tuple[int, int]]        # (offset in the file, size)


def _track(buf: bytes | bytearray) -> _Track:
    """The first audio track, and where each of its frames is."""
    moov = _find(buf, 0, len(buf), b"moov")
    if moov is None:
        raise UnsupportedError("no MP4 index")
    for kind, a, b in _boxes(buf, *moov):
        if kind != b"trak":
            continue
        handler = _find(buf, a, b, b"mdia", b"hdlr")
        table = _find(buf, a, b, b"mdia", b"minf", b"stbl")
        if handler is None or table is None or bytes(buf[handler[0] + 8:handler[0] + 12]) != b"soun":
            continue
        box = {k: (s, e) for k, s, e in _boxes(buf, *table)}
        if not {b"stsd", b"stsz", b"stsc"} <= set(box) or not {b"stco", b"co64"} & set(box):
            raise UnsupportedError("no MP4 index")
        rate, channels = _config(buf, *box[b"stsd"])
        s, e = box[b"stsz"]
        fixed, count = _ints(buf, s + 4, 2, e)
        sizes = [fixed] * count if fixed else _ints(buf, s + 12, count, e)
        wide = b"co64" in box
        s, e = box[b"co64" if wide else b"stco"]
        chunks = _ints(buf, s + 8, _ints(buf, s + 4, 1, e)[0], e, 8 if wide else 4)
        s, e = box[b"stsc"]
        runs = _ints(buf, s + 8, 3 * _ints(buf, s + 4, 1, e)[0], e)
        frames: list[tuple[int, int]] = []
        for n, first in enumerate(runs[0::3]):
            last = runs[3 * n + 3] - 1 if 3 * n + 3 < len(runs) else len(chunks)
            for offset in chunks[first - 1:last]:
                for size in sizes[len(frames):len(frames) + runs[3 * n + 1]]:
                    frames.append((offset, size))
                    offset += size
        if not frames or len(frames) != len(sizes) or any(o + n > len(buf) for o, n in frames):
            # A fragmented file has an empty index; yt-dlp never leaves one.
            raise UnsupportedError("incomplete MP4 index")
        return _Track(rate, channels, frames)
    raise UnsupportedError("no audio track")


# ── Bits and codewords ──────────────────────────────────────────────────

class _Bits:
    """A frame as one big integer, read from the front."""

    __slots__ = ("value", "size", "pos")

    def __init__(self, data: bytes) -> None:
        # Padding, so looking ahead near the end needs no special case.
        self.value = int.from_bytes(data + b"\0\0\0\0", "big")
        self.size = len(data) * 8 + 32
        self.pos = 0

    def left(self) -> int:
        return self.size - 32 - self.pos

    def read(self, n: int) -> int:
        self.pos += n
        if self.pos > self.size - 32:
            raise UnsupportedError("a frame ends too early")
        return (self.value >> (self.size - self.pos)) & ((1 << n) - 1)

    def peek(self, n: int) -> int:
        return (self.value >> (self.size - self.pos - n)) & ((1 << n) - 1)


_LOOK = 16              # bits looked up at once: the longest spectral codeword
_ESCAPE = -1

_scalefactor_code = {(len(w), int(w, 2)): (len(w), i - 60) for i, w in enumerate(SCALEFACTOR)}


def _scalefactor(bits: int) -> tuple[int, int]:
    """(codeword length, difference from the scalefactor before) of the codeword
    that 19 bits start with."""
    return next(_scalefactor_code[n, bits >> (19 - n)] for n in range(1, 20)
                if (n, bits >> (19 - n)) in _scalefactor_code)


# Nearly every one is 10 bits or shorter: those are looked up, the rest worked out.
_scalefactor_short = [hit if (hit := _scalefactor(bits << 9))[0] <= 10 else None for bits in range(1 << 10)]


class _Book:
    """One spectral codebook, as "how many bits to skip"."""

    def __init__(self, number: int) -> None:
        self.values = 4 if number <= 4 else 2        # coefficients per codeword
        base = {1: 3, 2: 3, 3: 3, 4: 3, 5: 9, 6: 9, 7: 8, 8: 8, 9: 13, 10: 13, 11: 17}[number]
        self.codes: dict[tuple[int, int], int] = {}
        for i, word in enumerate(SPECTRAL[number - 1]):
            digits = [i // base ** k % base for k in range(self.values)]
            # Books 3, 4 and 7 up code the size alone; a sign bit follows for
            # each value that isn't 0. In book 11, 16 means "longer, see below".
            signs = sum(d > 0 for d in digits) if number in (3, 4) or number >= 7 else 0
            self.codes[len(word), int(word, 2)] = \
                _ESCAPE if number == 11 and 16 in digits else len(word) + signs
        # What the next 16 bits hold: (whole codewords, bits they take), and the
        # same for the first codeword alone. Worked out when first met.
        self.many: list[tuple[int, int] | None] = [None] * (1 << _LOOK)
        self.one: list[int] = [0] * (1 << _LOOK)

    def _code(self, bits: int, at: int) -> tuple[int, int] | None:
        """(codeword length, bits to skip) of the codeword at bit `at` of 16."""
        for n in range(1, _LOOK - at + 1):
            skip = self.codes.get((n, (bits >> (_LOOK - at - n)) & ((1 << n) - 1)))
            if skip is not None:
                return n, skip
        return None

    def look(self, bits: int) -> tuple[int, int]:
        count = at = 0
        while at < _LOOK and (code := self._code(bits, at)) is not None and code[1] != _ESCAPE:
            count, at = count + 1, at + code[1]
            if count == 1:
                self.one[bits] = at
        self.many[bits] = (count, at)
        return count, at

    def skip(self, r: _Bits, words: int) -> None:
        value, size, pos, many = r.value, r.size, r.pos, self.many
        while words:
            bits = (value >> (size - pos - _LOOK)) & 0xFFFF if size - pos >= _LOOK else -1
            if bits < 0:
                raise UnsupportedError("a frame ends too early")
            count, used = many[bits] or self.look(bits)
            if 0 < count <= words:
                words -= count
                pos += used
            elif count:
                words -= 1
                pos += self.one[bits]
            else:
                r.pos = pos
                self._escape(r, bits)
                pos = r.pos
                words -= 1
        r.pos = pos

    def _escape(self, r: _Bits, bits: int) -> None:
        """A book 11 codeword with a value over 15 in it."""
        code = self._code(bits, 0)
        if code is None:
            raise UnsupportedError("an unknown codeword")
        r.pos += code[0]
        digits = divmod(SPECTRAL[10].index(format(bits >> (_LOOK - code[0]), f"0{code[0]}b")), 17)
        r.read(sum(d > 0 for d in digits))
        for d in digits:
            if d == 16:
                ones = 0
                while r.read(1):
                    ones += 1
                r.read(ones + 4)


_books: dict[int, _Book] = {}


def _book(number: int) -> _Book:
    if number not in _books:
        _books[number] = _Book(number)
    return _books[number]


# ── One frame ───────────────────────────────────────────────────────────

@dataclass
class _Window:
    short: bool
    max_band: int
    groups: list[int]           # how many short windows share each set of scalefactors


@dataclass
class _Gain:
    """One channel of one frame."""
    bit: int                    # where its global gain is, from the frame's start
    value: int
    low: int                    # the smallest and largest scalefactor built on it
    high: int                   # -1: there are none, the channel is empty


def _window(r: _Bits) -> _Window:
    r.read(1)
    short = r.read(2) == 2
    r.read(1)
    if not short:
        w = _Window(False, r.read(6), [1])
        if r.read(1):
            raise UnsupportedError("prediction, which AAC-LC doesn't have")
        return w
    w, grouping = _Window(True, r.read(4), [1]), r.read(7)
    for bit in range(6, -1, -1):
        if grouping >> bit & 1:
            w.groups[-1] += 1
        else:
            w.groups.append(1)
    return w


def _channel(r: _Bits, w: _Window | None, rate: int, *, last: bool) -> _Gain:
    """Read one channel. The `last` one only as far as its scalefactors: what
    comes after doesn't matter to anyone."""
    at = r.pos
    gain = r.read(8)
    w = w or _window(r)
    bands = BANDS[rate][w.short]
    if w.max_band >= len(bands):
        raise UnsupportedError("more bands than there are")

    sections: list[tuple[int, int, int, int]] = []          # (windows, codebook, from band, to band)
    width = 3 if w.short else 5
    for windows in w.groups:
        band = 0
        while band < w.max_band:
            book, start = r.read(4), band
            while (more := r.read(width)) == (1 << width) - 1:
                band += more
            band += more
            if band > w.max_band or book == 12 or band == start:
                raise UnsupportedError("damaged section data")
            sections.append((windows, book, start, band))

    level, low, high, noise = gain, 256, -1, False
    for _, book, start, end in sections:
        if not book:
            continue
        if book == 13 and not noise:
            r.read(9)                       # noise starts from the global gain too,
            noise, start = True, start + 1  # and follows it by itself
        # The busiest loop here: about 80 a frame, 9,000 frames a song.
        value, shift = r.value, r.size - r.pos - 19
        for _ in range(start, end):
            if shift < 0:
                raise UnsupportedError("a frame ends too early")
            bits = (value >> shift) & 0x7FFFF
            length, step = _scalefactor_short[bits >> 9] or _scalefactor(bits)
            shift -= length
            if book < 12:
                level += step
                if level < low:
                    low = level
                if level > high:
                    high = level
        r.pos = r.size - 19 - shift
    if high > 255 or (high >= 0 and low < 0):
        raise UnsupportedError("scalefactors out of range")
    found = _Gain(at, gain, min(low, gain) if high >= 0 else gain, max(high, gain) if high >= 0 or noise else -1)
    if last:
        return found

    if r.read(1):                           # pulses
        count = r.read(2) + 1
        r.read(6)
        r.read(9 * count)
    if r.read(1):                           # temporal noise shaping
        for _ in range(8 if w.short else 1):
            filters = r.read(1 if w.short else 2)
            fine = r.read(1) if filters else 0
            for _ in range(filters):
                r.read(4 if w.short else 6)
                order = r.read(3 if w.short else 5)
                if order:
                    r.read(1)
                    r.read((3 + fine - r.read(1)) * order)
    if r.read(1):
        raise UnsupportedError("gain control, which AAC-LC doesn't have")
    for windows, book, start, end in sections:
        if 0 < book < 12:
            b = _book(book)
            b.skip(r, windows * (bands[end] - bands[start]) // b.values)
    if r.left() < 0:
        raise UnsupportedError("a frame ends too early")
    return found


def _frame(data: bytes, rate: int, channels: int, *, whole: bool = False) -> list[_Gain]:
    """Each channel's gain in one frame. `whole` reads to the frame's very end,
    which proves every length on the way was right, and spots HE-AAC."""
    r, found = _Bits(data), list[_Gain]()
    while True:
        kind = r.read(3)
        if kind in (0, 1) and not found:                    # one channel, or a pair
            if kind + 1 != channels:
                raise UnsupportedError("channels don't match")
            r.read(4)
            w = None
            if kind == 1 and r.read(1):
                w = _window(r)
                mask = r.read(2)
                if mask == 1:
                    r.read(len(w.groups) * w.max_band)
            for n in range(channels):
                found.append(_channel(r, w, rate, last=n == channels - 1 and not whole))
            if not whole:
                return found
        elif kind == 4:                                     # data
            r.read(4)
            align, count = r.read(1), r.read(8)
            count += r.read(8) if count == 255 else 0
            if align:
                r.pos += -r.pos % 8
            r.read(8 * count)
        elif kind == 6:                                     # filler
            count = r.read(4)
            count += r.read(8) - 1 if count == 15 else 0
            if count and r.peek(4) in (13, 14):
                raise UnsupportedError("HE-AAC")
            r.read(8 * count)
        elif kind == 7 and found:
            if r.left() >= 8:
                raise UnsupportedError("a frame ends too late")
            return found
        else:
            raise UnsupportedError("an unexpected block")


# ── Turning it up or down ───────────────────────────────────────────────

def shift_gain(buf: bytearray, steps: int) -> int:
    """Turn every frame up (or down) by `steps` × 1.5 dB, in place, and return
    the steps applied: fewer when something audible would leave its range.
    Raises UnsupportedError, with nothing changed, if any frame can't be read."""
    try:
        track = _track(buf)
    except IndexError:
        raise UnsupportedError("damaged MP4") from None
    gains: list[tuple[int, _Gain]] = []
    for n, (offset, size) in enumerate(track.frames):
        # The first second is read to the last bit, as a check on the rest.
        for g in _frame(bytes(buf[offset:offset + size]), track.rate, track.channels, whole=n < 50):
            gains.append((offset * 8 + g.bit, g))
    audible = [g for _, g in gains if g.high > _INAUDIBLE_UP_TO]
    if not audible:
        return 0
    steps = max(-min(g.low for g in audible), min(255 - max(g.high for g in audible), steps))
    if steps:
        for bit, g in gains:
            if g.high < 0:
                continue                # nothing in this channel, so nothing to turn up
            own = steps if g.high > _INAUDIBLE_UP_TO else max(steps, -g.low)
            byte, shift = bit >> 3, 8 - (bit & 7)
            pair = int.from_bytes(buf[byte:byte + 2], "big")
            pair = pair & ~(0xFF << shift) | (min(255, g.value + own) << shift)
            buf[byte:byte + 2] = pair.to_bytes(2, "big")
    return steps


# ── In processes of their own ───────────────────────────────────────────

# Reading a song is a second or two of pure Python. In the app's own process
# that is one song at a time, with the web page and the downloads waiting their
# turn too: SoundCloud and YouTube bring in a song every second or so, and
# levelling was slower than that. So it happens in up to four helper processes.
# They stay for the whole run: a fresh one spends another second filling the
# codebook tables, which are then ready for every song after the first.
_HEADER = struct.Struct("<?iI")     # song: (True, steps, size). Reply: (read?, steps applied, size)
_ROOT = Path(__file__).resolve().parent.parent
_at_once = threading.BoundedSemaphore(max(1, min(4, os.cpu_count() or 1)))
_idle: list[subprocess.Popen[bytes]] = []
_idle_lock = threading.Lock()
_here = threading.Lock()


def _read(pipe: IO[bytes], size: int) -> bytes:
    data = pipe.read(size)
    if len(data) != size:
        raise EOFError("the other end is gone")
    return data


def _fill(pipe: Any, buf: bytearray) -> None:
    """_read, into a buffer that is there already."""
    if pipe.readinto(buf) != len(buf):
        raise EOFError("the other end is gone")


class _TornError(Exception):
    """The helper stopped while it was handing the song back."""


def _ask(helper: subprocess.Popen[bytes], buf: bytearray, steps: int) -> tuple[int, str]:
    """The steps applied, with the song changed in `buf`; or why it can't be done."""
    assert helper.stdin is not None and helper.stdout is not None
    helper.stdin.write(_HEADER.pack(True, steps, len(buf)))
    helper.stdin.write(buf)
    helper.stdin.flush()
    ok, applied, size = _HEADER.unpack(_read(helper.stdout, _HEADER.size))
    if not ok:
        return 0, _read(helper.stdout, size).decode("utf-8")
    try:
        _fill(helper.stdout, buf)               # over the old one: a long mix needn't be here twice (#134)
    except (OSError, EOFError) as e:
        raise _TornError("the helper that levels the song stopped half way") from e
    return applied, ""


def _start_helper() -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "src.aac"], cwd=_ROOT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        # Windows only: behind the page and the downloads, with no console window.
        creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _stop(helper: subprocess.Popen[bytes]) -> None:
    helper.kill()
    helper.wait()
    for pipe in (helper.stdin, helper.stdout):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass


def shift_gain_apart(buf: bytearray, steps: int) -> int:
    """shift_gain, in a helper process. The song goes there and back through
    pipes, so no file is touched; if the helper fails, it is done here instead."""
    with _at_once:
        with _idle_lock:
            helper = _idle.pop() if _idle else None
        try:
            helper = helper or _start_helper()
            applied, refusal = _ask(helper, buf, steps)
        except (OSError, EOFError, _TornError) as e:
            if helper is not None:
                _stop(helper)
            if isinstance(e, _TornError):
                raise                   # part of buf is changed already, so it can't be done again here
        else:
            with _idle_lock:
                _idle.append(helper)
            if refusal:
                raise UnsupportedError(refusal)
            return applied
    with _here:
        return shift_gain(buf, steps)


def close_helpers() -> None:
    """Let the helpers go: the run is over. The next song starts new ones."""
    with _idle_lock:
        helpers, _idle[:] = _idle[:], []
    for helper in helpers:
        _stop(helper)


def _main() -> None:
    """A helper: songs in on stdin and out on stdout, until the app closes the pipe
    (or is gone, which closes it too)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)     # Ctrl-C is the app's to handle
    songs, replies = sys.stdin.buffer, sys.stdout.buffer
    while head := songs.read(_HEADER.size):
        _, steps, size = _HEADER.unpack(head)
        buf = bytearray(size)
        _fill(songs, buf)
        try:
            ok, applied, data = True, shift_gain(buf, steps), buf
        except UnsupportedError as e:
            ok, applied, data = False, 0, bytearray(str(e).encode("utf-8"))
        replies.write(_HEADER.pack(ok, applied, len(data)))
        replies.write(data)
        replies.flush()


if __name__ == "__main__":
    _main()
