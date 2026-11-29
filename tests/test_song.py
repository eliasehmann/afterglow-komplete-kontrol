"""Practising a song: reading MIDI files, following along, and the engine and API around it."""

import base64
import io
import json
import struct
import time

import pytest

from kkleds import buttons as btn
from kkleds import colors, inputs, library, profile, song
from kkleds.api import dispatch
from kkleds.engine import Engine
from kkleds.errors import EngineError

REG = profile.load_registry()
BLUE, ORANGE = "blue", "orange"  # left hand, right hand


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(btn, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(library, "USER_PRESETS", tmp_path / "presets")
    monkeypatch.setattr(library, "USER_SCENES", tmp_path / "scenes")
    monkeypatch.setattr(library, "USER_SONGS", tmp_path / "songs")
    monkeypatch.setattr(inputs, "USER_DIR", tmp_path / "inputs")
    # a song opens the MIDI input by itself: never the real one of the computer the tests run on
    monkeypatch.setattr(Engine, "_open_play", lambda self: no_midi())


# ---- building MIDI files by hand ------------------------------------------------
def varlen(n):
    out = [n & 0x7F]
    while n > 0x7F:
        n >>= 7
        out.insert(0, (n & 0x7F) | 0x80)
    return bytes(out)


def track(*events):
    """events: (ticks since the last one, the event's bytes)"""
    body = b"".join(varlen(delta) + bytes(data) for delta, data in events) + b"\x00\xff\x2f\x00"
    return b"MTrk" + struct.pack(">I", len(body)) + body


def midi_file(*tracks, division=480, fmt=1):
    return b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), division) + b"".join(tracks)


def name(text):
    return bytes([0xFF, 0x03, len(text)]) + text.encode()


def tempo(bpm):
    return bytes([0xFF, 0x51, 3]) + round(60_000_000 / bpm).to_bytes(3, "big")


def on(pitch, channel=0, velocity=80):
    return [0x90 | channel, pitch, velocity]


def off(pitch, channel=0):
    return [0x80 | channel, pitch, 0]


def two_hands():
    """C4 E4 G4 in the right hand (a beat each at 120), a C3+G3 chord under the first two beats."""
    return midi_file(
        track((0, name("Little piece")), (0, tempo(120))),
        track((0, name("Piano right")), (0, on(60)), (480, off(60)), (0, on(64)), (480, off(64)),
              (0, on(67)), (480, off(67))),
        track((0, on(48)), (0, on(55)), (960, off(48)), (0, off(55))),
    )


def lit(player_or_keys, lowest=21):
    keys = player_or_keys.render() if hasattr(player_or_keys, "render") else player_or_keys
    return {lowest + i: colors.split(colors.to_palette(k)) for i, k in enumerate(keys) if not colors.is_off(k)}


# ---- reading MIDI files ---------------------------------------------------------
def test_reads_notes_tracks_and_title():
    s = song.parse(two_hands(), "file name")
    assert s.title == "Little piece"  # the first track holds only the name and the tempo
    assert [(p.name, p.notes) for p in s.parts] == [("Piano right", 3), ("Left hand", 2)]
    assert s.hands_by == "tracks" and s.right_part == 0
    assert [(n.pitch, round(n.start, 3), round(n.end, 3)) for n in s.notes if n.part == 0] == [
        (60, 0.0, 0.5), (64, 0.5, 1.0), (67, 1.0, 1.5)]
    assert s.duration == pytest.approx(1.5)


def test_reads_tempo_changes_running_status_and_note_on_as_note_off():
    data = midi_file(track(
        (0, tempo(120)), (0, on(60)),
        (480, [60, 0]),            # running status, and "note on with velocity 0" means released
        (0, tempo(60)),            # from here a beat lasts a whole second
        (0, [62, 80]), (480, [62, 0]),
        (0, [0xC0, 5]),            # an instrument change: one byte only
        (0, on(64)), (240, off(64)),
        (0, [0xF0, 3, 1, 2, 0xF7]),  # a device message in the middle
        (0, on(65)), (240, off(65)),
    ), fmt=0)
    s = song.parse(data, "My file")
    assert s.title == "My file" and [p.name for p in s.parts] == ["Track 1"]
    assert [(n.pitch, round(n.start, 3), round(n.end, 3)) for n in s.notes] == [
        (60, 0.0, 0.5), (62, 0.5, 1.5), (64, 1.5, 2.0), (65, 2.0, 2.5)]


def test_channels_of_one_track_are_parts_and_drums_are_left_out():
    data = midi_file(track(
        (0, name("Band")), (0, on(72, 0)), (0, on(40, 1)), (0, on(36, 9)),
        (480, off(72, 0)), (0, off(40, 1)), (0, off(36, 9)),
    ), fmt=0)
    s = song.parse(data)
    assert [p.name for p in s.parts] == ["Band (channel 1)", "Band (channel 2)"]
    assert sorted(n.pitch for n in s.notes) == [40, 72]  # the drum hit on channel 10 isn't a key


def test_a_file_cut_short_keeps_what_was_read_and_film_time_is_real_time():
    whole = two_hands()
    s = song.parse(whole[:-9])  # the left hand's releases are missing
    assert len(s.notes) == 5
    # 25 frames a second, 40 ticks a frame: 1000 ticks are one second, whatever the tempo says
    film = midi_file(track((0, tempo(30)), (0, on(60)), (500, off(60))), division=((256 - 25) << 8) | 40)
    assert song.parse(film).notes[0].end == pytest.approx(0.5)
    assert song.parse(b"RIFF\x00\x00\x00\x00RMIDdata\x00\x00\x00\x00" + whole).duration == pytest.approx(1.5)


@pytest.mark.parametrize("data", [
    b"", b"not a midi file at all", b"MThd" + b"\x00" * 10,  # no tracks, no notes
    midi_file(track((0, name("Empty")))),
    midi_file(track((0, [60, 80]))),          # a note without saying what it is
    midi_file(track((0, on(60)), (480, off(60))), division=0),
])
def test_refuses_what_is_not_a_song(data):
    with pytest.raises(ValueError):
        song.parse(data)


def test_agrees_with_mido():
    mido = pytest.importorskip("mido")
    mid = mido.MidiFile(type=1, ticks_per_beat=384)
    conductor, right, left = mido.MidiTrack(), mido.MidiTrack(), mido.MidiTrack()
    mid.tracks += [conductor, right, left]
    conductor += [mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(90), time=0),
                  mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(140), time=384 * 3)]
    for i, pitch in enumerate([72, 74, 76, 77, 79, 81, 83, 84]):
        right += [mido.Message("note_on", note=pitch, velocity=64 + i, time=0),
                  mido.Message("note_off", note=pitch, time=192 + 96 * (i % 3))]
    for pitch in (48, 43, 48):
        left += [mido.Message("note_on", note=pitch, velocity=70, time=96), mido.Message("note_off", note=pitch, time=700)]
    buffer = io.BytesIO()
    mid.save(file=buffer)
    ours = song.parse(buffer.getvalue())
    starts, clock = [], 0.0
    for msg in mido.MidiFile(file=io.BytesIO(buffer.getvalue())):  # mido yields real seconds between messages
        clock += msg.time
        if msg.type == "note_on" and msg.velocity:
            starts.append((clock, msg.note))
    mine = sorted((n.start, n.pitch) for n in ours.notes)
    assert [pitch for _t, pitch in mine] == [pitch for _t, pitch in sorted(starts)]
    assert [t for t, _pitch in mine] == pytest.approx([t for t, _pitch in sorted(starts)], abs=1e-5)
    assert ours.duration == pytest.approx(mid.length)


def test_built_in_songs_and_their_notation():
    names = [s["name"] for s in library.list_songs()]
    assert {"ode-to-joy", "twinkle-twinkle", "c-major-scale"} <= set(names)
    for n in names:
        s = library.read_song(n)
        ends = [max(x.end for x in s.notes if x.part == i) for i in range(len(s.parts))]
        assert max(ends) - min(ends) < 1e-6, n  # the hands end together: no bar is a beat short
    s = song.notation({"title": "T", "tempo": 60, "parts": [{"name": "R", "notes": "C4 | D4+F4:2 r:0.5 E4:0.5"}]})
    assert [(n.pitch, n.start, n.end) for n in s.notes] == [(60, 0, 1), (62, 1, 3), (65, 1, 3), (64, 3.5, 4)]
    with pytest.raises(ValueError):
        song.notation({"parts": [{"notes": "H4"}]})
    with pytest.raises(ValueError):
        song.notation({"title": "nothing in it"})


# ---- following along ------------------------------------------------------------
def player(text="C4 D4 C4 C4", lowest=21, highest=108, **more):
    """One part at 60 beats a minute: a beat is a second."""
    p = song.Player(song.notation({"tempo": 60, "parts": [{"notes": text}]}), lowest, highest)
    if more:
        p.configure(**more)
    return p


def test_wait_for_me_shows_now_and_next_and_moves_on_when_played():
    p = song.Player(song.parse(two_hands()), 21, 108)
    # now: C4 (right, orange) with C3+G3 (left, blue), bright. Next: E4, dim.
    assert lit(p) == {60: (ORANGE, 2), 48: (BLUE, 2), 55: (BLUE, 2), 64: (ORANGE, 0)}
    assert p.press(61) is False and p.state()["wrong"] == 1 and p.state()["step"] == 0  # a wrong note: it waits
    assert p.press(55) is True  # any order
    assert lit(p) == {60: (ORANGE, 2), 48: (BLUE, 2), 64: (ORANGE, 0)}  # what is played goes out
    assert p.press(55) is True and p.state()["right"] == 1  # the same key again: fine, counted once
    assert p.press(60) is True and p.press(48) is True
    assert lit(p) == {64: (ORANGE, 2), 67: (ORANGE, 0)} and p.state()["step"] == 1
    assert p.press(64) is True and p.press(67) is True
    st = p.state()
    assert st["finished"] and (st["right"], st["wrong"], st["steps"]) == (5, 1, 3) and lit(p) == {}
    assert p.press(60) is None  # the song is over: nothing is asked for
    p.restart()
    assert not p.state()["finished"] and p.state()["right"] == 0 and 60 in lit(p)


def test_choosing_a_hand_or_a_track():
    p = song.Player(song.parse(two_hands()), 21, 108)
    p.configure(hand="left")
    assert lit(p) == {48: (BLUE, 2), 55: (BLUE, 2)} and p.state()["steps"] == 1
    p.configure(hand="right")
    assert lit(p) == {60: (ORANGE, 2), 64: (ORANGE, 0)}
    p.configure(parts=[1])  # only the second track, whichever hand
    assert lit(p) == {48: (BLUE, 2), 55: (BLUE, 2)}
    p.configure(parts=[1], hand="right")
    assert p.state()["steps"] == 0 and lit(p) == {} and p.press(60) is None  # nothing to play: nothing is wrong
    p.configure()
    p.seek(1.0)
    p.configure(hand="left")   # the left hand has nothing left to play from here...
    assert lit(p) == {} and p.state()["finished"]
    p.configure(hand="right")  # ...and choosing the other hand again finds the place as it was
    assert lit(p) == {67: (ORANGE, 2)}
    # one track for both hands: split where you say
    one = player("C3+C4 D3+D4")
    assert lit(one) == {48: (BLUE, 2), 60: (ORANGE, 2), 50: (BLUE, 0), 62: (ORANGE, 0)}
    one.configure(split=49)
    assert lit(one)[50] == (ORANGE, 0)
    one.configure(colours=[colors.make("plum"), colors.make("lime")])
    assert lit(one)[48] == ("plum", 2) and lit(one)[60] == ("lime", 2)


def test_changing_what_is_practised_keeps_the_place():
    p = song.Player(song.parse(two_hands()), 21, 108)
    for pitch in (60, 48, 55, 64):
        p.press(pitch)
    assert p.state()["step"] == 2 and p.state()["position"] == 1.0
    p.configure(hand="right")
    assert p.state()["step"] == 2 and lit(p) == {67: (ORANGE, 2)}
    p.seek(0.4)  # the bar under the song: on to the next note from there
    assert lit(p) == {64: (ORANGE, 2), 67: (ORANGE, 0)} and p.state()["position"] == 0.5


def test_notes_the_keyboard_does_not_have_are_left_out():
    p = player("C1 C4 C7 D4", lowest=36, highest=84)  # a 49-key keyboard: C2 to C6
    assert p.state()["outside"] == 2 and p.state()["steps"] == 2
    assert lit(p, 36) == {60: (ORANGE, 2), 62: (ORANGE, 0)}


def test_at_tempo_lights_get_brighter_as_a_note_comes_up():
    p = player("C4 D4:2", wait=False)
    assert p.state()["playing"] and p.t == pytest.approx(-song.LEAD_IN)  # a moment to get ready
    assert lit(p) == {60: (ORANGE, 0)}                        # coming up: dim
    p.advance(song.LEAD_IN - song.AHEAD + 0.01)
    assert lit(p) == {60: (ORANGE, 1)}                        # nearly due: medium
    p.advance(song.AHEAD)
    assert lit(p) == {60: (ORANGE, 2), 62: (ORANGE, 0)}       # due: bright, and the next one shows up
    p.advance(1.0)
    assert lit(p) == {62: (ORANGE, 2)} and p.state()["step"] == 2
    p.pause()
    p.advance(5)
    assert lit(p) == {62: (ORANGE, 2)} and p.press(62) is None  # paused: nothing moves, nothing is judged
    p.play()
    p.advance(2.0)
    assert p.state()["finished"] and not p.state()["playing"] and lit(p) == {}
    p.play()  # play again after the end starts over
    assert not p.state()["finished"] and p.t < 0


def test_at_tempo_a_repeated_note_blinks_and_speed_slows_it_down():
    p = player("C4 C4", wait=False, speed=0.5)
    p.advance(song.LEAD_IN + 0.1)  # the lead-in is real time, whatever the speed
    assert p.t == pytest.approx(0.05) and lit(p) == {60: (ORANGE, 2)}
    p.advance((0.98 - 0.05) / 0.5)  # just before the first C4 ends and the second begins
    assert lit(p) == {60: (ORANGE, 1)}  # not bright for a moment: that is the next C4 coming up
    p.advance(0.1)
    assert p.t == pytest.approx(1.03) and lit(p) == {60: (ORANGE, 2)}


def test_at_tempo_counts_right_wrong_and_missed():
    p = player("C4 D4 E4 F4:4", wait=False)
    p.advance(song.LEAD_IN)
    assert p.press(60) is True          # on time
    assert p.press(60) is False         # the same note twice: only one was asked for
    p.advance(1.0 - 0.2)
    assert p.press(62) is True          # a little early
    assert p.press(72) is False
    p.advance(0.2 + 1.0 + song.WINDOW + 0.05)  # E4 came and went
    assert (p.state()["right"], p.state()["wrong"], p.state()["missed"]) == (2, 2, 1)
    p.advance(1.0)                      # F4 began 1.35 s ago and is still held
    assert p.state()["missed"] == 2 and p.press(65) is True  # late, but played
    assert (p.state()["right"], p.state()["missed"]) == (3, 1)


def test_switching_between_waiting_and_tempo_keeps_the_place():
    p = player("C4 D4 E4 F4")
    p.press(60), p.press(62)
    p.configure(wait=False)
    assert p.t == pytest.approx(2.0 - song.LEAD_IN) and p.state()["playing"]
    p.advance(song.LEAD_IN + 0.5)
    p.configure(wait=True)
    assert p.state()["step"] == 3 and lit(p) == {65: (ORANGE, 2)}


def test_dimmed_lights_keep_now_and_next_apart():
    p = player("C4 D4")
    assert lit(p.render(2)) == {60: (ORANGE, 2), 62: (ORANGE, 0)}
    assert lit(p.render(1)) == {60: (ORANGE, 2)}  # one level left: only what to play now


# ---- the engine -----------------------------------------------------------------
class FakeMsg:
    def __init__(self, type, **kw):
        self.type = type
        self.__dict__.update(kw)


class FakePort:
    def __init__(self):
        self.queue = []
        self.closed = False

    def iter_pending(self):
        q, self.queue = self.queue, []
        return iter(q)

    def close(self):
        self.closed = True


def no_midi():
    raise EngineError("no MIDI input in the tests")


@pytest.fixture
def eng():
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    yield e
    e.close()


@pytest.fixture
def played(eng, monkeypatch):
    port = FakePort()
    monkeypatch.setattr(eng, "_open_play", lambda: {"port": port, "name": "Fake MIDI", "lit": {},
                                                    "sustained": set(), "pedal": False})
    eng.set_play({"enabled": True, "style": "trail", "color": "cyan"})
    return eng, port


def tick(e, now=None):
    with e.lock:
        e._tick(now if now is not None else time.monotonic())


def press(port, *pitches):
    port.queue += [FakeMsg("note_on", note=p, velocity=90) for p in pitches]


def release(port, *pitches):
    port.queue += [FakeMsg("note_off", note=p, velocity=0) for p in pitches]


def test_song_mode_lights_the_next_notes(eng):
    eng.set_mode({"mode": "song", "name": "ode-to-joy", "next": True})
    tick(eng)
    st = eng.state()
    assert st["mode"] == {"mode": "song", "name": "ode-to-joy", "title": "Ode to Joy", "wait": True, "speed": 1.0,
                          "hand": "both", "split": 60, "parts": None, "left": "blue", "right": "orange",
                          "next": True}
    assert st["song"]["name"] == "ode-to-joy" and st["song"]["step"] == 0 and st["song"]["steps"] > 40
    assert lit(eng.keys) == {64: (ORANGE, 2), 48: (BLUE, 2), 55: (BLUE, 2)}  # E4 over C3+G3; the next E4 is the same key
    assert st["keys"][64 - 21] == "#ff4600" and st["keys"][48 - 21] == "#0000ff"
    eng.set_mode({"mode": "song", "name": "ode-to-joy", "hand": "right", "left": "plum", "right": "mint", "next": True})
    tick(eng)
    assert lit(eng.keys) == {64: ("mint", 2)}
    eng.set_mode({"mode": "solid", "color": "red"})
    assert eng.state()["song"] is None and eng._song is None


def test_pressed_keys_are_marked_right_or_wrong_and_the_song_moves_on(played):
    e, port = played
    e.set_mode({"mode": "song", "name": "twinkle-twinkle", "next": True})
    press(port, 61)
    tick(e)
    assert lit(e.keys)[61] == ("red", 2) and e.state()["song"]["wrong"] == 1
    release(port, 61)
    press(port, 60)
    tick(e)
    tick(e)
    assert lit(e.keys) == {60: ("green", 2), 67: (ORANGE, 0)}  # held: green. Under it waits the next C4
    assert e.state()["song"]["step"] == 1
    release(port, 60)
    tick(e)
    assert lit(e.keys) == {60: (ORANGE, 2), 67: (ORANGE, 0)}  # no trail: a fading key would hide the next note
    # the sustain pedal doesn't keep keys lit either
    port.queue.append(FakeMsg("control_change", control=64, value=127))
    press(port, 60)
    release(port, 60)
    tick(e)
    tick(e)
    assert lit(e.keys) == {67: (ORANGE, 2)} and e.state()["song"]["right"] == 2


def test_song_at_tempo_runs_by_itself_and_can_be_paused_and_moved(eng):
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "wait": False, "speed": 2.0, "next": True})
    t0 = time.monotonic()
    tick(eng, t0)
    assert eng.state()["song"]["playing"] and lit(eng.keys) == {60: (ORANGE, 0)}
    tick(eng, t0 + 0.2)
    tick(eng, t0 + 0.4)  # the engine never jumps more than a quarter of a second at once
    assert eng._song["player"].t == pytest.approx(-song.LEAD_IN * 2 + 0.4 * 2)
    eng.song_control({"action": "pause"})
    tick(eng, t0 + 9)
    assert not eng.state()["song"]["playing"] and eng.state()["song"]["position"] == 0
    eng.song_control({"action": "seek", "position": 10})
    eng.song_control({"action": "play"})
    assert eng.state()["song"]["position"] == 10 and eng.state()["song"]["playing"]
    eng.song_control({"action": "restart"})
    assert eng._song["player"].t < 0
    eng.set_mode({"mode": "solid", "color": "red"})
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "next": True})
    eng.song_control({"action": "stop"})  # back to the look from before the song
    assert eng.state()["mode"] == {"mode": "solid", "color": "red"} and eng.state()["song"] is None
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "wait": False, "next": True})
    assert eng.step(time.monotonic()) == pytest.approx(1 / 60)
    with pytest.raises(ValueError, match="unknown action"):
        eng.song_control({"action": "rewind"})
    eng.all_off()
    with pytest.raises(ValueError, match="no song"):
        eng.song_control({"action": "pause"})


def test_keys_on_the_drawing_play_the_song_without_a_keyboard(eng):
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    eng.song_key(62, True)
    tick(eng)
    assert lit(eng.keys)[62] == ("red", 2)
    eng.song_key(62, False)
    eng.song_key(60, True)
    eng.song_key(60, False)
    tick(eng)
    assert eng.state()["song"]["step"] == 1 and eng.state()["song"]["wrong"] == 1 and 62 not in lit(eng.keys)
    with pytest.raises(ValueError):
        eng.song_key(5, True)


@pytest.mark.parametrize("spec", [
    {"name": "no-such-song"}, {"name": "../../etc/passwd"}, {"name": "ode-to-joy", "hand": "third"},
    {"name": "ode-to-joy", "parts": [7]}, {"name": "ode-to-joy", "parts": []}, {"name": "ode-to-joy", "parts": "all"},
    {"name": "ode-to-joy", "left": "chartreuse"}, {"name": "ode-to-joy", "split": 400},
    {"name": "ode-to-joy", "speed": "fast"}, {"name": "ode-to-joy", "split": None}, {"name": "ode-to-joy", "split": "H9"},
])
def test_bad_song_specs_are_refused_and_nothing_changes(eng, spec):
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "hand": "right"})
    eng.song_key(60, True)
    with pytest.raises(ValueError):
        eng.set_mode({"mode": "song", **spec})
    assert eng.state()["mode"]["name"] == "twinkle-twinkle" and eng.state()["song"]["step"] == 1


def test_brightness_low_shows_only_the_notes_to_play(eng):
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "next": True})
    eng.song_key(60, True)
    eng.song_key(60, False)
    eng.song_key(60, True)
    eng.song_key(60, False)
    tick(eng)
    assert lit(eng.keys) == {67: (ORANGE, 2), }  # G4 now, G4 next: the same key
    eng.song_key(67, True)
    eng.song_key(67, False)
    tick(eng)
    assert lit(eng.keys) == {67: (ORANGE, 2), 69: (ORANGE, 0)}
    eng.set_brightness("low")
    tick(eng)
    assert lit(eng.keys) == {67: (ORANGE, 2)}  # dim would look the same as "now": the hint is left out
    assert eng.state()["keys"][67 - 21] == "#551700"


def test_a_song_is_not_what_comes_back_after_a_restart(tmp_path):
    settings = tmp_path / "settings.json"
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    e.set_mode({"mode": "solid", "color": "blue"})
    e.set_mode({"mode": "song", "name": "ode-to-joy"})
    e.close()
    assert json.loads(settings.read_text())["mode"] == {"mode": "solid", "color": "blue"}
    again = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert again.state()["mode"]["mode"] == "solid" and again.state()["song"] is None
    again.close()


def test_another_keyboard_or_a_reconnect_during_a_song(eng):
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    eng.song_key(60, True)
    eng.connect()  # the same keyboard again: the place is kept
    assert eng.state()["song"]["step"] == 1
    eng.connect("s49-mk2")  # fewer keys: the song starts over for them
    assert len(eng.state()["keys"]) == 49 and eng.state()["song"]["step"] == 0
    tick(eng)
    assert lit(eng.keys, 36) == {60: (ORANGE, 2)}


def test_your_own_songs_come_and_go_through_the_api(eng):
    def call(path, body=None):
        return dispatch(eng, "POST" if body is not None else "GET", path, body)

    data = base64.b64encode(two_hands()).decode()
    code, res = call("/api/songs/import", {"name": "C:\\Music\\My Piece (v2).mid", "data": data})
    assert code == 200 and res["name"] == "My Piece v2"
    mine = call("/api/info")[1]["songs"][0]  # yours come first
    assert mine["name"] == mine["title"] == "My Piece v2" and mine["source"] == "saved"  # called what the file is called
    assert mine["hands"] == "tracks"
    assert mine["parts"] == [{"name": "Piano right", "notes": 3}, {"name": "Left hand", "notes": 2}]
    assert len(mine["swatch"]) == eng.PREVIEW_LEDS and {"#0000ff", "#ff4600"} <= set(mine["swatch"])
    code, res = call("/api/mode", {"mode": "song", "name": "My Piece v2", "parts": [0]})
    assert code == 200 and res["state"]["song"]["steps"] == 3
    assert call("/api/song/key", {"note": 60})[1]["state"]["song"]["step"] == 1
    assert call("/api/song", {"action": "restart"})[1]["state"]["song"]["step"] == 0
    # the same file again replaces it, and the song starts over with the new notes
    assert call("/api/songs/import", {"name": "My Piece (v2).mid", "data": data})[0] == 200
    assert len([s for s in call("/api/info")[1]["songs"] if s["source"] == "saved"]) == 1
    # deleting gives the file back, so the page can undo it; a song that was playing stops
    eng.set_mode({"mode": "solid", "color": "red"})
    call("/api/mode", {"mode": "song", "name": "My Piece v2"})
    code, res = call("/api/songs/delete", {"name": "My Piece v2"})
    assert code == 200 and res["deleted"] == {"name": "My Piece v2", "data": data}
    assert res["state"]["mode"] == {"mode": "solid", "color": "red"} and res["state"]["song"] is None
    assert call("/api/songs/import", res["deleted"])[0] == 200
    for bad in ({"name": "x.mid", "data": "!!!"}, {"name": "x.mid", "data": base64.b64encode(b"hello").decode()},
                {"name": "x.mid"}, {"name": "x.mid", "data": "A" * 2_000_000}):
        code, res = call("/api/songs/import", bad)
        assert code == 400 and ("MIDI file" in res["error"] or "too big" in res["error"])
    assert call("/api/songs/delete", {"name": "ode-to-joy"})[0] == 400  # built-in songs stay
    assert call("/api/song", {"action": "pause"})[0] == 400  # nothing is playing


def test_scale_check_still_works_next_to_songs(played):
    e, port = played
    e.set_mode({"mode": "scale", "root": "C", "scale": "major", "check": True})
    press(port, 60, 61)
    tick(e)
    assert lit(e.keys)[60] == ("green", 2) and lit(e.keys)[61] == ("red", 2)


def test_the_page_gets_the_notes_for_its_falling_notes(eng):
    assert dispatch(eng, "GET", "/api/song/notes")[1] == {"roll": None, "notes": []}  # nothing is playing
    eng.set_mode({"mode": "song", "name": "c-major-scale"})
    state = eng.state()["song"]
    got = dispatch(eng, "GET", "/api/song/notes")[1]
    assert got["roll"] == state["roll"]
    assert {n[3] for n in got["notes"]} == {song.LEFT, song.RIGHT}
    assert all(lo <= hi for lo, hi in zip([n[1] for n in got["notes"]], [n[1] for n in got["notes"]][1:]))  # in order
    assert all(end > start for _pitch, start, end, _hand in got["notes"])
    # another hand: other notes, and the page is told so
    eng.set_mode({"mode": "song", "name": "c-major-scale", "hand": "right"})
    one = dispatch(eng, "GET", "/api/song/notes")[1]
    assert one["roll"] == eng.state()["song"]["roll"] != got["roll"]
    assert {n[3] for n in one["notes"]} == {song.RIGHT} and len(one["notes"]) < len(got["notes"])
    # at tempo the song starts before its first note, and says so
    eng.set_mode({"mode": "song", "name": "c-major-scale", "wait": False})
    eng.song_control({"action": "restart"})
    assert eng.state()["song"]["time"] < 0 == eng.state()["song"]["position"]


def test_the_lights_show_only_the_notes_to_play_unless_the_next_ones_are_asked_for(eng):
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    assert eng.state()["mode"]["next"] is False
    eng.song_key(60, True)
    eng.song_key(60, False)
    eng.song_key(60, True)
    eng.song_key(60, False)
    eng.song_key(67, True)
    eng.song_key(67, False)
    tick(eng)
    assert lit(eng.keys) == {67: (ORANGE, 2)}  # G4 again; the A4 after it stays dark
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "next": True})
    tick(eng)
    assert lit(eng.keys) == {67: (ORANGE, 2), 69: (ORANGE, 0)}
    assert eng.state()["song"]["step"] == 3  # the place is kept
    # at tempo: dark until a note is due
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle", "wait": False})
    eng.song_control({"action": "restart"})
    tick(eng)
    assert lit(eng.keys) == {}


def test_a_song_hears_the_keyboard_by_itself_and_marks_keys_its_own_way(eng, monkeypatch):
    port = FakePort()
    monkeypatch.setattr(eng, "_open_play", lambda: {"port": port, "name": "Fake MIDI", "lit": {},
                                                    "sustained": set(), "pedal": False})
    eng.set_play({"enabled": False, "style": "ripple", "color": "cyan"})
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    st = eng.state()
    assert st["song"]["hears"] is True and st["play"]["enabled"] is False  # "Light up what I play" stays as it was
    press(port, 60)
    tick(eng)
    assert lit(eng.keys) == {60: ("green", 2)} and eng.state()["song"]["right"] == 1  # marked, and no ripple beside it
    eng.set_play({"enabled": False})  # switching it off again doesn't make the song deaf
    port.queue.append(FakeMsg("note_off", note=60, velocity=0))
    press(port, 61)
    tick(eng)
    assert eng.state()["song"]["wrong"] == 1
    eng.song_control({"action": "stop"})
    tick(eng)
    assert port.closed and eng.state()["play"]["enabled"] is False  # it was only open for the song


@pytest.mark.parametrize("failure", [EngineError("no MIDI input found"), RuntimeError("no MIDI system on this computer")])
def test_a_song_without_a_keyboard_to_hear_still_starts(eng, monkeypatch, failure):
    def broken():
        raise failure
    monkeypatch.setattr(eng, "_open_play", broken)
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    st = eng.state()
    assert st["song"]["hears"] is False and st["play"]["error"] is None
    eng.song_key(60, True)
    assert eng.state()["song"]["right"] == 1


def test_light_up_what_i_play_stays_on_after_a_song_but_without_its_effects_during_it(played):
    e, port = played  # style "trail"
    e.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    press(port, 60)
    tick(e)
    port.queue.append(FakeMsg("note_off", note=60, velocity=0))
    tick(e)
    assert lit(e.keys) == {60: (ORANGE, 2)}  # released: no green trail left behind, only the next C4
    e.song_control({"action": "stop"})
    tick(e)
    assert e.state()["play"]["enabled"] is True and not port.closed


def test_play_stops_the_scene_and_lights_brings_it_back(eng, tmp_path):
    eng.set_mode({"mode": "scene", "scene": "fire"})
    eng.set_mode({"mode": "play"})
    tick(eng)
    assert eng.state()["mode"] == {"mode": "play"} and eng.state()["song"] is None
    assert set(lit(eng.keys).values()) == {("white", 2)} and len(lit(eng.keys)) == 88  # every key white, nothing moves
    eng.set_mode({"mode": "song", "name": "twinkle-twinkle"})
    tick(eng)
    assert lit(eng.keys) == {60: (ORANGE, 2)}
    eng.set_mode({"mode": "play"})  # the song is closed: back to waiting for one
    tick(eng)
    assert len(lit(eng.keys)) == 88
    eng.song_control({"action": "stop"})  # leaving Play
    assert eng.state()["mode"]["mode"] == "scene" and eng.state()["mode"]["scene"] == "fire"
    with pytest.raises(ValueError):
        eng.song_control({"action": "pause"})  # no song to pause


def test_play_is_not_what_comes_back_after_a_restart(tmp_path):
    settings = tmp_path / "settings.json"
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    e.set_mode({"mode": "scene", "scene": "ocean"})
    e.set_mode({"mode": "play"})
    e._save_settings()
    e.close()
    again = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert again.state()["mode"]["scene"] == "ocean"
    again.close()
