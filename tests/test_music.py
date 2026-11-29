"""Following the music: finding the pitches and beats in sound, the lights for them, and the engine around it."""

import math

import pytest

from kkleds import buttons as btn
from kkleds import colors, inputs, library, music, profile
from kkleds.api import dispatch
from kkleds.engine import Engine
from kkleds.errors import EngineError

REG = profile.load_registry()
LOW, HIGH = 21, 108  # an 88-key keyboard
FPS = 30


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(btn, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(library, "USER_PRESETS", tmp_path / "presets")
    monkeypatch.setattr(library, "USER_SCENES", tmp_path / "scenes")
    monkeypatch.setattr(library, "USER_SONGS", tmp_path / "songs")
    monkeypatch.setattr(inputs, "USER_DIR", tmp_path / "inputs")


# ---- made-up sound ------------------------------------------------------------
def tone(pitches, seconds, rate=12000, amp=0.3, overtones=(1.0,)):
    n = int(rate * seconds)
    out = [0.0] * n
    for p in pitches:
        for h, share in enumerate(overtones, 1):
            w = 2 * math.pi * music.frequency(p) * h / rate
            for i in range(n):
                out[i] += amp * share * math.sin(w * i)
    return out


def kicks(seconds, every, rate=12000):
    """A quiet held chord with a bass drum on top, every `every` seconds."""
    out = tone([60, 67], seconds, rate, amp=0.08)
    at = 0.0
    while at < seconds - 0.2:
        start = int(at * rate)
        for i in range(int(0.12 * rate)):
            out[start + i] += 0.6 * math.sin(2 * math.pi * 55 * i / rate) * math.exp(-i / (0.03 * rate))
        at += every
    return out


def play(target, samples, rate=12000, each=None):
    """Feed the sound the way the engine does, a thirtieth of a second at a time."""
    hop = rate // FPS
    for i in range(0, len(samples), hop):
        target.feed(samples[i:i + hop])
        if isinstance(target, music.Analyser):
            target.analyse(1 / FPS)
        else:
            keys = target.render(1 / FPS)
            if each:
                each(i / rate, keys)


def loudest(a, n=1):
    return sorted(sorted(range(a.count), key=lambda k: -a.levels[k])[:n])


def lit(keys):
    return {LOW + i: colors.split(c) for i, c in enumerate(keys) if not colors.is_off(c)}


# ---- hearing pitches ------------------------------------------------------------
@pytest.mark.parametrize("pitch", [45, 57, 60, 69, 81, 96, 108])
def test_a_tone_is_heard_on_its_own_key_and_hardly_on_the_ones_next_to_it(pitch):
    a = music.Analyser(12000, LOW, HIGH)
    play(a, tone([pitch], 0.7))
    k = pitch - LOW
    assert loudest(a) == [k] and a.levels[k] == pytest.approx(1.0)
    assert max(a.levels[j] for j in (k - 1, k + 1) if 0 <= j < a.count) < 0.1
    assert a.loudness > 0.9


def test_the_lowest_notes_blur_into_their_neighbours_but_stay_down_there():
    a = music.Analyser(12000, LOW, HIGH)
    play(a, tone([28], 1.2))  # E1
    assert abs(loudest(a)[0] - (28 - LOW)) <= 1 and max(a.levels[20:]) < 0.1


def test_a_chord_is_heard_as_its_notes_at_any_sample_rate():
    for rate in (44100, 48000):
        a = music.Analyser(rate, LOW, HIGH)
        play(a, tone([60, 64, 67], 0.5, rate), rate)
        assert loudest(a, 3) == [60 - LOW, 64 - LOW, 67 - LOW], rate
        assert min(a.levels[p - LOW] for p in (60, 64, 67)) > 0.6, rate


def test_quiet_music_is_turned_up_and_silence_is_not():
    a = music.Analyser(12000, LOW, HIGH)
    play(a, tone([69], 0.6, amp=0.02))
    assert a.levels[69 - LOW] == pytest.approx(1.0) and a.loudness > 0.9
    play(a, [0.0] * 12000 * 2)
    assert max(a.levels) < 0.01 and a.loudness == 0.0
    hiss = music.Analyser(12000, LOW, HIGH)
    play(hiss, tone([69], 0.6, amp=0.0005))  # far below anything one would call music
    assert max(hiss.levels) < 0.5 and hiss.loudness == 0.0


def test_sound_outputs_that_cannot_be_listened_to_are_refused():
    with pytest.raises(EngineError):
        music.Analyser(4000, LOW, HIGH)


# ---- finding beats ------------------------------------------------------------
def test_a_bass_drum_is_a_beat_and_a_held_chord_is_not():
    f = music.Follower(12000, LOW, HIGH, style="pulse")
    beats = []
    play(f, kicks(4.0, 0.5), each=lambda t, _keys: f.analyser.beat and beats.append(round(t, 1)))
    assert beats == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
    held = music.Follower(12000, LOW, HIGH, style="pulse")
    beats = []
    play(held, tone([60, 67], 3.0), each=lambda t, _keys: held.analyser.beat and beats.append(t))
    assert len(beats) <= 1  # only the moment it starts


# ---- the lights ------------------------------------------------------------
def test_notes_lights_the_keys_that_sound_and_lets_them_go_dark_afterwards():
    f = music.Follower(12000, LOW, HIGH, style="notes", specs=["blue", "orange"])
    seen = []
    play(f, tone([48, 72], 0.6), each=lambda _t, keys: seen.append(lit(keys)))
    # both sound equally loud, but music is weaker the higher it goes, so high notes count for more
    assert set(seen[-1]) == {48, 72} and seen[-1][72][1] == 2 and seen[-1][48][1] in (0, 1)
    assert seen[-1][48][0] != seen[-1][72][0]  # the colours run across the keyboard
    play(f, [0.0] * 6000, each=lambda _t, keys: seen.append(lit(keys)))
    assert seen[-1] == {}
    fading = [frame[72][1] for frame in seen[len(seen) - 6000 // (12000 // FPS):] if 72 in frame]
    assert fading == sorted(fading, reverse=True) and fading[0] > fading[-1]  # it steps down, it isn't cut off


def test_notes_shows_overtones_only_when_asked_to_be_sensitive():
    sound = tone([48], 0.6, overtones=(1.0, 0.45, 0.2))
    careful = music.Follower(12000, LOW, HIGH, sensitivity=0.0)
    eager = music.Follower(12000, LOW, HIGH, sensitivity=1.0)
    last = {}
    play(careful, sound, each=lambda _t, keys: last.update(careful=lit(keys)))
    play(eager, sound, each=lambda _t, keys: last.update(eager=lit(keys)))
    assert 48 in last["careful"] and len(last["eager"]) > len(last["careful"])
    assert set(last["careful"]) <= set(last["eager"])


def test_pulse_flashes_on_the_beat_and_draws_back_to_the_middle_in_colours_that_stay_put():
    f = music.Follower(12000, LOW, HIGH, style="pulse", specs=["red", "blue"])
    frames = []
    play(f, kicks(1.6, 0.5), each=lambda t, keys: frames.append((round(t, 2), keys)))
    by_time = dict(frames)
    first, second = by_time[0.0], by_time[0.5]
    assert len(lit(first)) == 88 and {level for _c, level in lit(first).values()} == {2}
    assert lit(first)[LOW][0] == "red" and lit(first)[HIGH][0] == "blue"  # the colours run across the keyboard
    assert [c for c, _l in lit(second).values()] == [c for c, _l in lit(first).values()]  # and don't change with the beat
    later = by_time[0.33]
    bright = sorted(p for p, (_c, level) in lit(later).items() if level > 0)
    assert bright and bright[0] > LOW and bright[-1] < HIGH and abs((bright[0] + bright[-1]) / 2 - 64.5) <= 1
    assert lit(later)[LOW] == ("red", 0)  # the rest glows dim while music is playing
    play(f, [0.0] * 12000 * 3, each=lambda t, keys: frames.append((t, keys)))
    assert lit(frames[-1][1]) == {}  # silence: dark


def test_the_equalizer_is_bright_where_the_music_is_and_falls_back_slowly():
    f = music.Follower(12000, LOW, HIGH, style="eq", specs=["red", "blue"])
    frames = []
    play(f, tone([40, 41, 84], 0.6, overtones=(1.0,)), each=lambda _t, keys: frames.append(lit(keys)))
    now = frames[-1]
    bass, treble = [p for p in now if p < 60], [p for p in now if p >= 60]
    assert bass and treble and 40 in now and 84 in now
    assert now[84] == ("blue", 2) or now[84][1] == 2  # the strongest part is bright
    assert all(p not in now for p in range(56, 76))  # nothing where the music has nothing
    # whole bands light up, not single keys
    assert {p for p in treble} == set(range(81, 85)) and len(bass) % 4 == 0
    assert now[40][0] != now[84][0]  # the colours run across the keyboard
    play(f, [0.0] * 3000, each=lambda _t, keys: frames.append(lit(keys)))
    assert frames[-1] and frames[-1][84][1] < 2  # a quarter of a second later: lower, but not gone
    play(f, [0.0] * 12000, each=lambda _t, keys: frames.append(lit(keys)))
    assert frames[-1] == {}


def test_the_equalizer_shows_more_of_the_quiet_parts_when_it_is_sensitive():
    sound = tone([48], 0.6, overtones=(1.0, 0.3, 0.12, 0.05))
    last = {}
    for name, sensitivity in (("careful", 0.0), ("eager", 1.0)):
        f = music.Follower(12000, LOW, HIGH, style="eq", sensitivity=sensitivity)
        play(f, sound, each=lambda _t, keys, name=name: last.update({name: lit(keys)}))
    assert set(last["careful"]) < set(last["eager"])


def test_a_style_can_be_changed_while_listening():
    f = music.Follower(12000, LOW, HIGH, style="notes")
    play(f, tone([60], 0.4))
    f.configure("pulse", ["green"], 0.9)
    assert f.style == "pulse" and f.sensitivity == 0.9
    with pytest.raises(EngineError):
        f.configure("disco", None, 0.5)
    with pytest.raises(ValueError):
        f.configure("notes", ["no such colour"], 0.5)
    assert f.style == "pulse"  # nothing changed


# ---- the engine ------------------------------------------------------------
class FakeSound:
    """A sound output that plays what the test puts into it."""

    def __init__(self, name="Speakers (Test)", rate=12000):
        self.name, self.rate, self.alive, self.closed = name, float(rate), True, False
        self.playing = []

    def read(self):
        out, self.playing = self.playing, []
        return out

    def close(self):
        self.closed, self.alive = True, False


@pytest.fixture
def heard():
    opened = []

    def opener(device):
        if device == "broken":
            raise EngineError("No sound output called 'broken'")
        opened.append(FakeSound(name=device or "Speakers (Test)"))
        return opened[-1]

    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, music_opener=opener)
    yield e, opened
    e.close()


def run(e, sound, samples, seconds=None):
    """Let the engine hear `samples` in real-time-sized pieces."""
    hop, now = 12000 // FPS, 100.0
    pieces = [samples[i:i + hop] for i in range(0, len(samples), hop)] if samples else [[]] * int(seconds * FPS)
    for piece in pieces:
        sound.playing.extend(piece)
        with e.lock:
            e._tick(now)
        now += 1 / FPS + 1e-6


def test_the_engine_follows_the_music(heard):
    e, opened = heard
    e.set_mode({"mode": "music", "style": "notes", "colors": ["blue"], "sensitivity": 0.4})
    assert e.state()["mode"] == {"mode": "music", "style": "notes", "colors": ["blue"], "sensitivity": 0.4, "device": None}
    run(e, opened[0], tone([60, 67], 0.6))
    assert set(lit(e.keys)) == {60, 67} and lit(e.keys)[67] == ("blue", 2)
    st = e.state()["music"]
    assert st["output"] == "Speakers (Test)" and st["level"] > 0.9
    run(e, opened[0], None, seconds=1.5)  # the music stops: a silent output delivers nothing at all
    assert lit(e.keys) == {} and e.state()["music"]["level"] == 0


def test_changing_the_style_keeps_listening_and_another_output_starts_again(heard):
    e, opened = heard
    e.set_mode({"mode": "music"})
    e.set_mode({"mode": "music", "style": "pulse", "sensitivity": 0.8})
    assert len(opened) == 1 and e.state()["mode"]["style"] == "pulse"
    e.set_mode({"mode": "music", "style": "pulse", "device": "Headphones"})
    assert len(opened) == 2 and opened[0].closed and e.state()["music"]["output"] == "Headphones"


def test_anything_else_stops_listening(heard):
    e, opened = heard
    e.set_mode({"mode": "music"})
    e.set_mode({"mode": "scene", "scene": "fire"})
    assert opened[0].closed and e.state()["music"] is None
    e.set_mode({"mode": "music"})
    e.all_off()
    with e.lock:
        e._tick(1.0)
    assert opened[1].closed


@pytest.mark.parametrize("spec", [
    {"style": "disco"}, {"colors": ["no such colour"]}, {"colors": ["red"] * 9}, {"sensitivity": "very"},
    {"device": 7}, {"device": "broken"},
])
def test_bad_music_specs_are_refused_and_nothing_changes(heard, spec):
    e, opened = heard
    e.set_mode({"mode": "music", "style": "pulse"})
    before = e.state()["mode"]
    with pytest.raises(ValueError):
        e.set_mode({"mode": "music", **spec})
    assert e.state()["mode"] == before and not opened[0].closed and len(opened) == 1


def test_an_output_that_went_away_is_listened_to_again_when_it_is_back(heard):
    e, opened = heard
    e.set_mode({"mode": "music"})
    opened[0].alive = False  # unplugged
    run(e, opened[0], None, seconds=0.2)
    assert len(opened) == 2 and opened[0].closed
    run(e, opened[1], tone([69], 0.5))
    assert 69 in lit(e.keys)


def test_music_comes_back_after_play_and_the_page_is_told_what_there_is(heard):
    e, opened = heard
    e.set_mode({"mode": "music", "style": "pulse"})
    e.set_mode({"mode": "play"})
    with e.lock:
        e._tick(1.0)
    assert opened[0].closed
    e.song_control({"action": "stop"})
    assert e.state()["mode"]["mode"] == "music" and e.state()["mode"]["style"] == "pulse" and len(opened) == 2
    info = dispatch(e, "GET", "/api/info")[1]["music"]
    assert info["available"] is True and [s["id"] for s in info["styles"]] == ["notes", "pulse", "eq"]
    first = info["colours"][0]
    assert first["colors"] == music.DEFAULT_COLOURS and all(h.startswith("#") for h in first["hex"])


def test_where_the_sound_cannot_be_heard_the_mode_says_so(monkeypatch):
    from kkleds import audio
    monkeypatch.setattr(audio.sys, "platform", "linux")
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    assert e.info()["music"]["available"] is False and e.info()["music"]["outputs"] == []
    with pytest.raises(EngineError, match="Windows app"):
        e.set_mode({"mode": "music"})
    assert e.state()["mode"]["mode"] != "music"
    e.close()
