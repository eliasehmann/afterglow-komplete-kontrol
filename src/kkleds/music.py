"""Lights that follow the music playing on the computer.

This module only does the listening part that needs no sound card: it takes the
samples (audio.py captures them), finds out how strongly every key's own pitch
is sounding and where the beats are, and turns that into key colours. It uses
the standard library only, like the rest of the engine.

How the pitches are found: the sound is halved in rate again and again (each
time through a small low-pass filter), which gives one stream per octave. In
each stream the twelve keys of that octave lie at the same relative
frequencies, so a short window is enough to tell neighbouring keys apart
(Goertzel's algorithm, one frequency per key). Low octaves get windows that
are short in samples but long in time; below about C2 neighbouring keys blur
into each other, which is how bass sounds anyway.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Deque, Dict, List, Optional, Sequence

from . import colors
from .colors import ColorValue
from .errors import EngineError

STYLES = {
    "notes": ("Notes", "Every key lights up when its own pitch sounds in the music"),
    "pulse": ("Pulse", "The whole keyboard beats with the music"),
    "eq": ("Equalizer", "Bass on the left, treble on the right: brighter where the music is stronger"),
}
# Colour sets to choose from. In every style the colours run across the keyboard, from the low keys to the high ones.
COLOUR_SETS = {
    "aurora": ("Aurora", ["blue", "violet", "magenta", "orange"]),
    "fire": ("Fire", ["red", "orange", "warm_yellow"]),
    "ocean": ("Ocean", ["blue", "cyan", "mint"]),
    "rainbow": ("Rainbow", ["red", "yellow", "green", "cyan", "blue", "magenta"]),
    "white": ("White", ["white"]),
}
DEFAULT_COLOURS = COLOUR_SETS["aurora"][1]

BASE_RATE = 12000.0   # the rate the top octave is listened to at (the sound card's rate, halved until it is near this)
BAND = 0.36           # a key is listened to in the slowest stream whose rate is still 1/BAND times its pitch
WINDOW = 256          # samples a pitch is measured over ...
WINDOW_SECONDS = 0.34  # ... but never longer than this, so low keys don't lag
MIN_WINDOW = 24
TILT = 0.5            # music is quieter the higher it goes: every octave up counts this much more (as a power of two)
QUIET = 0.003         # below this (full scale is 1) it is silence, not something to turn up
REFERENCE_FALL = 0.7  # how fast the "loudest right now" falls when the music gets quieter, per second
BEAT_STREAM_RATE = 400.0  # beats are looked for in the stream nearest to this rate: the bass
BEAT_GAP = 0.2        # no two beats closer together than this, seconds


def frequency(pitch: int) -> float:
    return 440.0 * 2 ** ((pitch - 69) / 12)


class _Halver:
    """Halves the rate of a stream: a 5-tap low-pass (1 4 6 4 1) and every second sample."""

    __slots__ = ("tail",)

    def __init__(self) -> None:
        self.tail: List[float] = [0.0, 0.0, 0.0, 0.0]

    def feed(self, samples: Sequence[float]) -> List[float]:
        buf = self.tail + list(samples)
        end = len(buf) - 4
        out = [(buf[i] + buf[i + 4] + 4.0 * (buf[i + 1] + buf[i + 3]) + 6.0 * buf[i + 2]) * 0.0625 for i in range(0, end, 2)]
        self.tail = buf[len(out) * 2:]
        return out

    @staticmethod
    def gain(freq: float, rate_in: float) -> float:
        """How much of a tone of `freq` is left after the filter."""
        return math.cos(math.pi * freq / rate_in) ** 4


class _Stream:
    """One octave's worth of keys, listened to at one rate."""

    def __init__(self, rate: float, keys: List[int], lowest: int, chain_gain) -> None:
        self.rate = rate
        self.keys = keys  # indexes of the keys (0 = the keyboard's first key)
        self.size = max(MIN_WINDOW, min(WINDOW, int(WINDOW_SECONDS * rate)))
        self.buffer: Deque[float] = deque([0.0] * self.size, maxlen=self.size)
        self.fresh = 0  # samples that came in since the keys were last measured
        self.hann = [0.5 - 0.5 * math.cos(2 * math.pi * n / (self.size - 1)) for n in range(self.size)]
        self.coefficients = [2.0 * math.cos(2 * math.pi * frequency(lowest + k) / rate) for k in keys]
        # what turns a measured power into the tone's loudness: the window, the filters before it, and the tilt
        self.scale = []
        for k in keys:
            f = frequency(lowest + k)
            self.scale.append(4.0 / self.size / chain_gain(f) * (f / 440.0) ** TILT)

    def measure(self, out: List[float]) -> None:
        self.fresh = 0
        windowed = [x * w for x, w in zip(self.buffer, self.hann)]
        for k, c, scale in zip(self.keys, self.coefficients, self.scale):
            s1 = s2 = 0.0
            for x in windowed:
                s1, s2 = x + c * s1 - s2, s1
            out[k] = math.sqrt(max(0.0, s1 * s1 + s2 * s2 - c * s1 * s2)) * scale


class Analyser:
    """Listens to mono samples (floats, full scale is 1) and knows, for a keyboard from
    `lowest` to `highest`, how strongly every key's pitch sounds."""

    def __init__(self, rate: float, lowest: int, highest: int) -> None:
        if rate < 8000:
            raise EngineError(f"a sound output with {rate:.0f} samples a second is too slow to listen to")
        self.lowest, self.count = lowest, highest - lowest + 1
        halvings = max(0, round(math.log2(rate / BASE_RATE)))
        self._pre = [_Halver() for _ in range(halvings)]
        base = rate / 2 ** halvings
        top = frequency(highest)
        if top > base * 0.45:
            raise EngineError("this sound output can't carry the keyboard's highest notes")
        # which stream every key is listened to in: the slowest one that still carries its pitch well
        deepest = max(0, int(math.log2(base * BAND / frequency(lowest))))
        groups: Dict[int, List[int]] = {}
        for k in range(self.count):
            g = min(deepest, max(0, int(math.log2(base * BAND / frequency(lowest + k)))))
            groups.setdefault(g, []).append(k)
        self._halvers = [_Halver() for _ in range(deepest)]

        def chain_gain(g: int):
            def gain(f: float) -> float:
                total, r = 1.0, rate
                for _ in range(halvings + g):
                    total *= _Halver.gain(f, r)
                    r /= 2
                return total
            return gain

        self._streams = [_Stream(base / 2 ** g, groups.get(g, []), lowest, chain_gain(g)) for g in range(deepest + 1)]
        self.base_rate = base
        self._raw = [0.0] * self.count
        self._reference = QUIET
        self.levels = [0.0] * self.count  # every key: 0 = silent .. 1 = the loudest pitch right now
        self.loudness = 0.0               # how loud the music is as a whole, 0..1 (1 = as loud as it gets)
        self.beat = False                 # a beat fell since analyse() was last called
        # beats: jumps in the energy of the bass
        self._beat_stream = min(range(len(self._streams)), key=lambda g: abs(self._streams[g].rate - BEAT_STREAM_RATE))
        self._bass: List[float] = []
        self._bass_average = 0.0
        self._since_beat = 1.0
        self._peak = QUIET

    def feed(self, samples: Sequence[float]) -> None:
        for halver in self._pre:
            samples = halver.feed(samples)
        for g, stream in enumerate(self._streams):
            if g:
                samples = self._halvers[g - 1].feed(samples)
            if not samples:
                break
            stream.buffer.extend(samples)
            stream.fresh += len(samples)
            if g == self._beat_stream:
                self._bass.extend(samples)

    def analyse(self, dt: float, sharpness: float = 1.5) -> None:
        """Bring levels, loudness and beat up to date. `dt`: seconds since the last call.
        `sharpness`: how much louder than usual the bass has to get to count as a beat."""
        for stream in self._streams:
            if stream.keys and stream.fresh >= max(1, stream.size // 8):
                stream.measure(self._raw)
        loudest = max(self._raw)
        self._reference = max(QUIET, loudest, self._reference * REFERENCE_FALL ** dt)
        self.levels = [v / self._reference for v in self._raw]
        self._peak = max(QUIET, loudest, self._peak * 0.97 ** dt)  # falls slowly: remembers how loud this music gets
        self.loudness = 0.0 if loudest < QUIET else min(1.0, loudest / self._peak)
        # a beat: the bass is suddenly much stronger than it was on average over the last second or so
        self._since_beat += dt
        self.beat = False
        if self._bass:
            energy = sum(x * x for x in self._bass) / len(self._bass)
            self._bass = []
            if energy > sharpness * self._bass_average and energy > QUIET * QUIET and self._since_beat >= BEAT_GAP:
                self.beat = True
                self._since_beat = 0.0
            keep = 0.5 ** (dt / 0.6)
            self._bass_average = self._bass_average * keep + energy * (1 - keep)


def palette(specs: Sequence, count: int) -> List[ColorValue]:
    """The chosen colours as key colours."""
    if not specs:
        raise EngineError("choose at least one colour")
    if len(specs) > 8:
        raise EngineError("at most 8 colours")
    return [colors.parse(s) for s in specs][:count or None]


class Notes:
    """Every key lights up when its own pitch sounds: the louder, the brighter."""

    FALL = 0.22  # seconds a key takes to go dark after its pitch has stopped

    def __init__(self, count: int, specs: Sequence) -> None:
        self.colours = colors.gradient(palette(specs, 0), count)
        self.glow = [0.0] * count

    def render(self, a: Analyser, dt: float, sensitivity: float) -> List[ColorValue]:
        floor = 0.62 - 0.5 * sensitivity  # how strong a pitch has to be, compared with the loudest one, to light its key
        levels, glow, last = a.levels, self.glow, len(self.glow) - 1
        fall = dt / self.FALL
        for k, level in enumerate(levels):
            # only the peaks: a pitch also shows up, weaker, on the keys next to it
            peak = level >= floor and level >= levels[k - 1 if k else 0] and level >= levels[k + 1 if k < last else last]
            strength = 0.34 + 0.66 * (level - floor) / (1.0 - floor) if peak else 0.0
            glow[k] = max(strength, glow[k] - fall)
        return [colors.fade(c, g) if g > 0.05 else colors.OFF for c, g in zip(self.colours, glow)]


class Pulse:
    """The whole keyboard flashes on every beat and the flash draws back to the middle.
    Between beats the keys glow dim while music is playing. The colours stay where they are."""

    FALL = 0.45  # seconds a flash lasts

    def __init__(self, count: int, specs: Sequence) -> None:
        self.colours = colors.gradient(palette(specs, 0), count)
        self.count = count
        self.flash = 0.0

    def render(self, a: Analyser, dt: float, sensitivity: float) -> List[ColorValue]:
        self.flash = 1.0 if a.beat else max(0.0, self.flash - dt / self.FALL)
        resting = 0.2 if a.loudness > 0.05 else 0.0
        if self.flash <= 0.0:
            return [colors.fade(c, resting) for c in self.colours]
        # the first moment everything is bright; then the bright part shrinks towards the middle
        middle, reach = (self.count - 1) / 2, (self.count / 2 + 1) * min(1.0, self.flash * 1.6)
        strength = 0.5 + self.flash
        return [colors.fade(c, strength if abs(k - middle) <= reach else resting) for k, c in enumerate(self.colours)]


class Equalizer:
    """The spectrum of the music along the keyboard: bass on the left, treble on the right. The keys
    are taken together in small bands; a band is brighter the stronger the music is there, jumps up
    at once and falls back slowly."""

    BAND = 4     # keys in a band
    FALL = 0.4   # seconds a band takes to fall from bright to dark

    def __init__(self, count: int, specs: Sequence) -> None:
        self.colours = colors.gradient(palette(specs, 0), count)
        self.count = count
        self.bands = [range(start, min(count, start + self.BAND)) for start in range(0, count, self.BAND)]
        self.height = [0.0] * len(self.bands)

    def render(self, a: Analyser, dt: float, sensitivity: float) -> List[ColorValue]:
        # Quieter parts of the spectrum are lifted (the more, the higher the sensitivity), or only the
        # loudest band would ever be lit.
        lift, gain = 0.85 - 0.5 * sensitivity, 0.8 + 0.6 * sensitivity
        levels, fall = a.levels, dt / self.FALL
        keys: List[ColorValue] = [colors.OFF] * self.count
        for b, band in enumerate(self.bands):
            strongest = max(levels[k] for k in band)
            target = min(1.0, gain * strongest ** lift) if strongest > 0.02 else 0.0
            height = self.height[b] = max(target, self.height[b] - fall)
            if height > 0.12:
                for k in band:
                    keys[k] = colors.fade(self.colours[k], height)
        return keys


RENDERERS = {"notes": Notes, "pulse": Pulse, "eq": Equalizer}


def sharpness(sensitivity: float) -> float:
    """Sensitivity 0..1 as "how much louder than usual counts as a beat"."""
    return 2.4 - 1.4 * sensitivity


class Follower:
    """Samples in, key colours out: the analyser and one style's lights together.

    `rate`: the sound output's samples per second. Feed it mono floats with feed();
    quiet(seconds) says that nothing was played for that long (a silent sound
    output delivers nothing at all).
    """

    def __init__(self, rate: float, lowest: int, highest: int, style: str = "notes",
                 specs: Optional[Sequence] = None, sensitivity: float = 0.5) -> None:
        self.rate = rate
        self.analyser = Analyser(rate, lowest, highest)
        self.count = highest - lowest + 1
        self.style = ""
        self.specs: List = []
        self.sensitivity = 0.5
        self.configure(style, specs, sensitivity)

    def configure(self, style: str, specs: Optional[Sequence], sensitivity: float) -> None:
        if style not in RENDERERS:
            raise EngineError(f"unknown style {style!r}; choose from: {', '.join(RENDERERS)}")
        specs = list(specs) if specs else list(DEFAULT_COLOURS)
        lights = RENDERERS[style](self.count, specs)  # validates the colours before anything changes
        self.sensitivity = max(0.0, min(1.0, float(sensitivity)))
        if (style, specs) != (self.style, self.specs):
            self.style, self.specs, self.lights = style, specs, lights

    def feed(self, samples: Sequence[float]) -> None:
        self.analyser.feed(samples)

    def quiet(self, seconds: float) -> None:
        self.analyser.feed([0.0] * int(min(seconds, 0.5) * self.rate))

    def render(self, dt: float) -> List[ColorValue]:
        self.analyser.analyse(dt, sharpness(self.sensitivity))
        return self.lights.render(self.analyser, dt, self.sensitivity)
