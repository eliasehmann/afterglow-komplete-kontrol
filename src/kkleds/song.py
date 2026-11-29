"""Songs to practise: reading a MIDI file, and following along with one.

parse() reads a standard MIDI file (.mid) with nothing but the standard library, so the
website version can do it too. notation() reads the built-in songs (songs/*.json).

A Player turns a song into lights. With one row of LEDs there is no room for falling
notes, so it shows two things: the notes to play now, bright, and the notes after them,
dim, so a hand can get ready. It either waits until the bright notes are played, or runs
at the song's tempo.
"""

from __future__ import annotations

import itertools
import struct
from bisect import bisect_left, bisect_right
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from . import colors, notes
from .colors import ColorValue
from .errors import EngineError

NOT_MIDI = "that isn't a MIDI file Afterglow can read"
MAX_NOTES = 60_000
DRUMS = 9            # MIDI channel 10: its "notes" are drum sounds, not keys
MIN_LENGTH = 0.03    # seconds: no note is shorter than this
HANDS = ("both", "left", "right")
LEFT, RIGHT = 0, 1
MIDDLE_C = 60

CHORD = 0.04     # notes that start within this many seconds are played together: one step
LEAD_IN = 2.0    # at tempo: seconds before the first note, to get ready
AHEAD = 0.3      # at tempo: seconds before a note is due that its light goes from dim to medium
WINDOW = 0.3     # at tempo: how many seconds early or late a note still counts as played
GAP = 0.07       # a note's light goes out this long before the note ends: a repeated note blinks
MIN_SHOWN = 0.08  # but every note is lit at least this long
NEXT, SOON = 0.25, 0.5  # how strongly the notes after the current ones are lit


class Note(NamedTuple):
    start: float  # seconds from the beginning
    end: float
    pitch: int    # MIDI note number
    part: int     # index into Song.parts


class Part(NamedTuple):
    """One track of the file (or one channel of a track): usually one hand or one instrument."""

    name: str
    notes: int
    low: int
    high: int
    mean: float


class Song:
    def __init__(self, title: str, song_notes: Sequence[Note], names: Sequence[str]):
        self.title = title
        self.notes: List[Note] = sorted(song_notes)
        if not self.notes:
            raise EngineError("that file has no notes to play")
        if len(self.notes) > MAX_NOTES:
            raise EngineError(f"that file has more than {MAX_NOTES} notes: too long to practise")
        self.duration = max(n.end for n in self.notes)
        self._spreads: Dict[tuple, List[Tuple[int, int]]] = {}
        pitches: List[List[int]] = [[] for _ in names]
        for n in self.notes:
            pitches[n.part].append(n.pitch)
        self.parts = [Part(name, len(p), min(p), max(p), sum(p) / len(p)) for name, p in zip(names, pitches)]
        # A file with exactly two parts is taken to be two hands: the higher one is the right hand.
        # Anything else is split by pitch (see hand()).
        self.right_part: Optional[int] = None
        if len(self.parts) == 2:
            self.right_part = 0 if self.parts[0].mean >= self.parts[1].mean else 1
            for i, part in enumerate(self.parts):
                if not part.name:
                    self.parts[i] = part._replace(name="Right hand" if i == self.right_part else "Left hand")
        for i, part in enumerate(self.parts):
            if not part.name:
                self.parts[i] = part._replace(name=f"Track {i + 1}")

    @property
    def hands_by(self) -> str:
        """"tracks" if each hand has its own track, "split" if hands are told apart by pitch."""
        return "tracks" if self.right_part is not None else "split"

    def hand(self, note: Note, split: int = MIDDLE_C) -> int:
        if self.right_part is not None:
            return RIGHT if note.part == self.right_part else LEFT
        return RIGHT if note.pitch >= split else LEFT

    def spread(self, bins: int, lowest: int, highest: int, split: int = MIDDLE_C) -> List[Tuple[int, int]]:
        """How many notes of the left and of the right hand fall into each of `bins` equal
        stretches of the keyboard: a little picture of the song."""
        asked = (bins, lowest, highest, split)
        if asked not in self._spreads:
            out = [[0, 0] for _ in range(bins)]
            span = highest - lowest + 1
            for n in self.notes:
                if lowest <= n.pitch <= highest:
                    out[(n.pitch - lowest) * bins // span][self.hand(n, split)] += 1
            self._spreads[asked] = [(a, b) for a, b in out]
        return self._spreads[asked]


# --------------------------------------------------------------------------- reading a MIDI file
def _varlen(data: bytes, pos: int) -> Tuple[int, int]:
    """A MIDI variable-length number: 7 bits per byte, the top bit says another byte follows."""
    value = 0
    for _ in range(4):
        byte = data[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, pos
    raise EngineError(NOT_MIDI)


def _text(raw: bytes) -> str:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return " ".join(text.replace("\x00", " ").split())[:60]


def _read_track(chunk: bytes, track: int, tempos: List[Tuple[int, int]], raw: List[tuple], names: Dict[int, str]) -> None:
    tick = pos = running = 0
    sounding: Dict[Tuple[int, int], List[int]] = {}  # (channel, pitch) -> the ticks it was pressed at
    try:
        while pos < len(chunk):
            delta, pos = _varlen(chunk, pos)
            tick += delta
            byte = chunk[pos]
            if byte >= 0xF0:  # not a note: tempo, names, lyrics, device messages...
                pos += 1
                if byte == 0xFF:
                    kind = chunk[pos]
                    size, pos = _varlen(chunk, pos + 1)
                    body = chunk[pos:pos + size]
                    pos += size
                    if kind == 0x51 and len(body) == 3:
                        tempos.append((tick, int.from_bytes(body, "big")))
                    elif kind == 0x03 and track not in names:
                        names[track] = _text(body)
                    elif kind == 0x2F:
                        break
                elif byte in (0xF0, 0xF7):
                    size, pos = _varlen(chunk, pos)
                    pos += size
                continue
            if byte & 0x80:
                running = byte
                pos += 1
            elif not running:
                raise EngineError(NOT_MIDI)
            kind, channel = running & 0xF0, running & 0x0F
            if kind in (0xC0, 0xD0):  # instrument and pressure: one byte
                pos += 1
                continue
            pitch, velocity = chunk[pos], chunk[pos + 1]
            pos += 2
            if kind == 0x90 and velocity > 0:
                sounding.setdefault((channel, pitch), []).append(tick)
            elif kind in (0x80, 0x90):
                started = sounding.get((channel, pitch))
                if started:
                    raw.append((started.pop(0), tick, pitch, track, channel))
    except IndexError:
        pass  # the file is cut short: keep what was read
    for (channel, pitch), started in sounding.items():  # never released: they last until the track ends
        raw.extend((start, max(start, tick), pitch, track, channel) for start in started)


def _clock(division: int, tempos: List[Tuple[int, int]]):
    """A function from the file's ticks to seconds."""
    if division & 0x8000:  # ticks are fractions of a film frame: real time already
        frames = 256 - (division >> 8)
        per_second = (29.97 if frames == 29 else frames) * (division & 0xFF)
        if per_second <= 0:
            raise EngineError(NOT_MIDI)
        return lambda tick: tick / per_second
    if division == 0:
        raise EngineError(NOT_MIDI)
    changes = sorted(set(tempos))
    ticks, seconds, beats = [0], [0.0], [500_000]  # 120 beats a minute until the file says otherwise
    for tick, beat in changes:
        if beat <= 0:
            continue
        seconds.append(seconds[-1] + (tick - ticks[-1]) * beats[-1] / division / 1e6)
        ticks.append(tick)
        beats.append(beat)

    def at(tick: int) -> float:
        k = bisect_right(ticks, tick) - 1
        return seconds[k] + (tick - ticks[k]) * beats[k] / division / 1e6

    return at


def parse(data: bytes, title: str = "") -> Song:
    """Read a standard MIDI file. `title` is used when the file doesn't name itself."""
    data = bytes(data)
    if data[:4] == b"RIFF":  # a MIDI file wrapped the Windows way (.rmi)
        data = data[max(0, data.find(b"MThd")):]
    if data[:4] != b"MThd" or len(data) < 14:
        raise EngineError(NOT_MIDI)
    length, _format, _count, division = struct.unpack(">IHHH", data[4:14])
    pos = 8 + length
    tempos: List[Tuple[int, int]] = []
    raw: List[tuple] = []  # (start tick, end tick, pitch, track, channel)
    names: Dict[int, str] = {}
    track = 0
    while pos + 8 <= len(data):
        kind, size = data[pos:pos + 4], struct.unpack(">I", data[pos + 4:pos + 8])[0]
        pos += 8
        if kind == b"MTrk":
            _read_track(data[pos:pos + size], track, tempos, raw, names)
            track += 1
        pos += size
    seconds = _clock(division, tempos)

    raw = [r for r in raw if r[4] != DRUMS]
    keys = sorted({(r[3], r[4]) for r in raw})  # every track, and every channel in it, that has notes
    channels: Dict[int, int] = {}
    for t, _c in keys:
        channels[t] = channels.get(t, 0) + 1
    part_names = []
    for t, c in keys:
        name = names.get(t, "")
        part_names.append(f"{name or f'Track {t + 1}'} (channel {c + 1})" if channels[t] > 1 else name)
    index = {key: i for i, key in enumerate(keys)}
    song_notes = []
    for start, end, pitch, t, c in raw:
        begin = seconds(start)
        song_notes.append(Note(begin, max(seconds(end), begin + MIN_LENGTH), pitch, index[(t, c)]))
    # The first track of most files holds no notes, only the tempo and the name of the piece.
    with_notes = {t for t, _c in keys}
    own = names.get(0, "") if 0 not in with_notes else ""
    return Song(own or title or "Song", song_notes, part_names)


# --------------------------------------------------------------------------- the built-in songs
def notation(data: Dict[str, Any]) -> Song:
    """A song written out by hand (songs/*.json):

        {"title": "...", "tempo": 100, "parts": [{"name": "Right hand", "notes": "E4 E4 F4:2 | C4+E4 r:0.5"}]}

    Every word is a note and how many beats it lasts (1 if not given). "+" joins the notes
    of a chord, "r" is a rest, and "|" is only there to make the bars readable.
    """
    try:
        beat = 60.0 / float(data.get("tempo", 100))
        song_notes, names = [], []
        for index, part in enumerate(data["parts"]):
            names.append(str(part.get("name", "")))
            at = 0.0
            for word in str(part["notes"]).split():
                if word == "|":
                    continue
                what, _, beats = word.partition(":")
                length = float(beats or 1) * beat
                if length <= 0:
                    raise ValueError(f"bad length in {word!r}")
                if what.lower() != "r":
                    for name in what.split("+"):
                        song_notes.append(Note(at, at + length, notes.to_midi(name), index))
                at += length
        return Song(str(data.get("title") or "Song"), song_notes, names)
    except (KeyError, TypeError, AttributeError) as e:
        raise EngineError(f"that song file has something Afterglow can't read: {e}") from e


# --------------------------------------------------------------------------- following along
class Step:
    """The notes that are played together at one moment."""

    __slots__ = ("time", "notes")

    def __init__(self, time: float):
        self.time = time
        self.notes: Dict[int, Tuple[int, float]] = {}  # pitch -> (hand, when it ends)


_builds = itertools.count(1)  # every set of notes a player has had gets its own number (see Player.roll)


class Player:
    """Where you are in a song, what to light for it, and whether a pressed key is right.

    Only notes the keyboard has are used: `lowest`..`highest` are its first and last key.
    """

    def __init__(self, song: Song, lowest: int, highest: int):
        self.song, self.lowest, self.highest = song, lowest, highest
        self.parts: Optional[List[int]] = None  # None = every part
        self.hand = "both"
        self.split = MIDDLE_C
        self.wait = True
        self.speed = 1.0
        self.colours: Tuple[ColorValue, ColorValue] = (colors.make("blue"), colors.make("orange"))  # left, right
        self.ahead = True  # also light the notes that come next, dim
        self.playing = True
        self._build()
        self.restart()

    # -- choosing what to practise
    def configure(self, parts: Optional[Sequence[int]] = None, hand: str = "both", split: int = MIDDLE_C,
                  wait: bool = True, speed: float = 1.0, colours: Optional[Sequence[ColorValue]] = None,
                  ahead: bool = True) -> None:
        """Change what is practised and how. The place in the song is kept."""
        parts = None if parts is None else sorted(set(parts))
        if parts is not None and len(parts) == len(self.song.parts):
            parts = None
        where = self.t
        rebuild = (parts, hand, split) != (self.parts, self.hand, self.split)
        switched = bool(wait) != self.wait
        self.parts, self.hand, self.split = parts, hand, split
        self.wait, self.speed = bool(wait), float(speed)
        self.ahead = bool(ahead)
        if colours is not None:
            self.colours = (colours[0], colours[1])
        if rebuild:
            self._build()
        if rebuild or switched:
            playing = self.playing
            # going on at tempo: start a moment earlier, to get into it
            self.seek(where if self.wait or not switched else where - LEAD_IN * self.speed)
            self.playing = playing or switched

    def _build(self) -> None:
        song = self.song
        chosen = set(range(len(song.parts))) if self.parts is None else set(self.parts)
        wanted = {"both": (LEFT, RIGHT), "left": (LEFT,), "right": (RIGHT,)}[self.hand]
        steps: List[Step] = []
        outside = 0
        for n in song.notes:
            hand = song.hand(n, self.split)
            if n.part not in chosen or hand not in wanted:
                continue
            if not self.lowest <= n.pitch <= self.highest:
                outside += 1  # the keyboard has no such key
                continue
            if not steps or n.start - steps[-1].time > CHORD:
                steps.append(Step(n.start))
            had = steps[-1].notes.get(n.pitch)
            steps[-1].notes[n.pitch] = (hand, max(n.end, had[1]) if had else n.end)
        self.steps = steps
        self.outside = outside
        self.built = next(_builds)
        self.times = [s.time for s in steps]
        self.reach: List[float] = []  # reach[k]: when the last note of steps 0..k ends
        latest = 0.0
        for s in steps:
            latest = max(latest, max(end for _hand, end in s.notes.values()))
            self.reach.append(latest)

    # -- moving around
    def seek(self, t: float) -> None:
        """Go to `t` seconds into the song. The count of right and wrong notes starts again."""
        self.t = t
        self.i = bisect_left(self.times, t - 1e-6)  # the step to play next
        self.pending: Set[int] = set(self.steps[self.i].notes) if self.i < len(self.steps) else set()
        if self.wait and self.i < len(self.steps):
            self.t = self.times[self.i]
        self.passed = self.i
        self.hit: Set[Tuple[int, int]] = set()  # at tempo: (step, pitch) of every note played in time
        self.right = self.wrong = self.missed = 0
        self.finished = bool(self.steps) and self.i >= len(self.steps)

    def restart(self) -> None:
        start = self.times[0] if self.times else 0.0
        self.seek(start if self.wait else start - LEAD_IN * self.speed)
        self.playing = True

    def play(self) -> None:
        if self.finished:
            self.restart()
        self.playing = True

    def pause(self) -> None:
        self.playing = False

    def advance(self, dt: float) -> None:
        """At tempo: `dt` seconds have passed."""
        if self.wait or not self.playing or self.finished or not self.steps:
            return
        self.t += dt * self.speed
        late = self.t - WINDOW * self.speed
        while self.passed < len(self.steps) and self.times[self.passed] < late:
            self.missed += sum(1 for pitch in self.steps[self.passed].notes if (self.passed, pitch) not in self.hit)
            self.passed += 1
        if self.t >= self.reach[-1]:
            self.finished = True

    # -- playing
    def press(self, pitch: int) -> Optional[bool]:
        """A key was pressed: True if it is a right note, False if it is a wrong one,
        None if nothing is being asked for (the song is over or paused)."""
        if self.finished or not self.steps or not (self.wait or self.playing):
            return None
        if self.wait:
            if pitch in self.pending:
                self.pending.discard(pitch)
                self.right += 1
                if not self.pending:  # the whole step is played: on to the next one
                    self.i += 1
                    if self.i < len(self.steps):
                        self.pending = set(self.steps[self.i].notes)
                        self.t = self.times[self.i]
                    else:
                        self.finished = True
                        self.t = self.song.duration
                return True
            if pitch in self.steps[self.i].notes:  # a note of this chord, pressed again
                return True
            self.wrong += 1
            return False
        t, window = self.t, WINDOW * self.speed
        best = None
        k = bisect_right(self.reach, t - window)  # the first step that may still count
        while k < len(self.steps) and self.times[k] <= t + window:
            note = self.steps[k].notes.get(pitch)
            # due around now, or still sounding (played late, but played)
            if note and (k, pitch) not in self.hit and (self.times[k] >= t - window or note[1] > t):
                if best is None or abs(self.times[k] - t) < abs(self.times[best] - t):
                    best = k
            k += 1
        if best is None:
            self.wrong += 1
            return False
        self.hit.add((best, pitch))
        self.right += 1
        if best < self.passed:  # it had already been counted as missed
            self.missed -= 1
        return True

    # -- the lights
    def render(self, levels: int = 3) -> List[ColorValue]:
        """The colour of every key. `levels` is how many steps of brightness can be told apart
        right now (3 normally, fewer when the lights are dimmed): with one, only the notes
        to play are lit."""
        keys: List[ColorValue] = [colors.OFF] * (self.highest - self.lowest + 1)
        if self.finished or not self.steps:
            return keys

        def hint(step: Step, strength: float) -> None:
            for pitch, (hand, _end) in step.notes.items():
                keys[pitch - self.lowest] = colors.fade(self.colours[hand], strength)

        if not self.ahead:
            levels = 1  # only the notes to play
        if self.wait:
            if levels > 1 and self.i + 1 < len(self.steps):
                hint(self.steps[self.i + 1], NEXT)
            step = self.steps[self.i]
            for pitch in self.pending:
                keys[pitch - self.lowest] = self.colours[step.notes[pitch][0]]
            return keys
        t = self.t
        coming = bisect_right(self.times, t)  # the first step that is still to come
        if levels > 1 and coming < len(self.steps):
            soon = levels > 2 and self.times[coming] - t <= AHEAD * self.speed
            hint(self.steps[coming], SOON if soon else NEXT)
        for step in self.steps[bisect_right(self.reach, t):coming]:  # everything that may be sounding
            for pitch, (hand, end) in step.notes.items():
                if t < max(step.time + MIN_SHOWN * self.speed, end - GAP * self.speed):
                    keys[pitch - self.lowest] = self.colours[hand]
        return keys

    def roll(self) -> List[List[Any]]:
        """Every note that is practised, for a picture of the song: [pitch, start, end, hand], in the
        order they are played. It only changes when state()["roll"] does."""
        return [[pitch, round(step.time, 3), round(end, 3), hand]
                for step in self.steps for pitch, (hand, end) in sorted(step.notes.items())]

    def state(self) -> Dict[str, Any]:
        steps = len(self.steps)
        return {
            "wait": self.wait,
            "playing": self.playing and not self.finished,
            "finished": self.finished,
            "position": round(max(0.0, min(self.t, self.song.duration)), 2),
            "time": round(self.t, 3),  # the same, but before the first note it is below zero (the lead-in)
            "roll": self.built,
            # waiting for you: the keys that are asked for right now, [pitch, hand]
            "now": sorted([pitch, self.steps[self.i].notes[pitch][0]] for pitch in self.pending)
            if self.wait and not self.finished and self.i < steps else [],
            "duration": round(self.song.duration, 2),
            "step": min(self.i, steps) if self.wait else bisect_right(self.times, self.t),
            "steps": steps,
            "right": self.right, "wrong": self.wrong, "missed": self.missed,
            "outside": self.outside,
        }
