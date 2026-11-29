"""The 1.0 features: remembering settings, play-along overlay, auto-reconnect,
live tile previews and the desktop app pieces."""

import json
import time

import pytest

from kkleds import buttons as btn
from kkleds import colors, inputs, library, profile
from kkleds import engine as engine_mod
from kkleds import scenes as scenes_mod
from kkleds.engine import Engine

REG = profile.load_registry()


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(btn, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(library, "USER_PRESETS", tmp_path / "presets")
    monkeypatch.setattr(library, "USER_SCENES", tmp_path / "scenes")
    monkeypatch.setattr(library, "USER_SONGS", tmp_path / "songs")
    monkeypatch.setattr(inputs, "USER_DIR", tmp_path / "inputs")


@pytest.fixture(autouse=True)
def _no_real_windows(monkeypatch):
    """Tests must never launch a browser: pretend there is none that can open app windows."""
    from kkleds import window

    monkeypatch.setattr(window, "find_browser", lambda: None)
    monkeypatch.setattr(window.webbrowser, "open", lambda url: None)


def tick(e, now=None):
    with e.lock:
        e._tick(now if now is not None else time.monotonic())


# ---- remembering the last look -------------------------------------------------
def test_last_look_comes_back(tmp_path):
    settings = tmp_path / "settings.json"
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    e.set_mode({"mode": "scene", "scene": "aurora", "speed": 0.5, "brightness": "medium"})
    e.set_hold(False)
    e.close()  # saves
    data = json.loads(settings.read_text())
    assert data["mode"]["scene"] == "aurora" and data["hold"] is False

    again = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert again.state()["mode"] == {"mode": "scene", "scene": "aurora", "speed": 0.5, "brightness": "medium"}
    assert again.hold is False
    again.close()


def test_painting_is_remembered_too(tmp_path):
    settings = tmp_path / "settings.json"
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    e.set_mode({"mode": "custom", "keys": ["blue"] * 3})
    e.close()
    again = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert again.state()["keys"][:4] == ["#0000ff"] * 3 + ["#000000"]
    again.close()


def test_broken_or_stale_settings_are_ignored(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text("{not json")
    assert Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings).mode == {"mode": "off"}
    settings.write_text(json.dumps({"mode": {"mode": "preset", "name": "deleted-look"}}))
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert e.state()["mode"]["mode"] == "off"  # falls back instead of failing to start


# ---- light up what I play -------------------------------------------------------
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


@pytest.fixture
def played(monkeypatch):
    port = FakePort()
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    monkeypatch.setattr(e, "_open_play", lambda: {"port": port, "name": "Fake MIDI", "lit": {},
                                                  "sustained": set(), "pedal": False})
    yield e, port
    e.close()


def test_play_along_on_top_of_a_scene(played):
    e, port = played
    e.set_mode({"mode": "solid", "color": "blue:0"})
    e.set_play({"enabled": True, "velocity": True})
    assert e.state()["play"] == {"enabled": True, "style": "velocity", "color": "white", "velocity": True,
                                 "port": "Fake MIDI", "error": None}
    port.queue += [FakeMsg("note_on", note=60, velocity=127), FakeMsg("note_on", note=21, velocity=5)]
    tick(e)
    keys = e.state()["keys"]
    assert keys[60 - 21] == "#ff0000"   # hard = red
    assert keys[0] == "#0000ff"         # soft = blue
    assert keys[1] == "#000055"         # untouched key keeps the look
    port.queue.append(FakeMsg("note_off", note=60, velocity=0))
    tick(e)
    assert e.state()["keys"][60 - 21] == "#000055"


def test_play_along_is_white_by_default(played, tmp_path):
    e, port = played
    e.set_play({"enabled": True})
    port.queue.append(FakeMsg("note_on", note=60, velocity=127))
    tick(e)
    assert e.state()["keys"][60 - 21] == "#ffffff"
    # older saved settings with velocity colours don't bring them back
    settings = tmp_path / "old.json"
    settings.write_text(json.dumps({"play": {"enabled": False, "velocity": True, "color": "red"}}))
    restored = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert restored.play["velocity"] is False and restored.play["color"] == "white"


def test_ripple_runs_outwards_from_the_pressed_key(played):
    e, port = played
    e.set_play({"enabled": True, "style": "ripple", "color": "cyan"})
    t0 = time.monotonic()
    port.queue.append(FakeMsg("note_on", note=60, velocity=100))
    tick(e, t0)
    mid = 60 - 21
    lit = lambda: {i for i, k in enumerate(e.keys) if k}  # noqa: E731
    assert lit() == {mid}  # nothing has moved yet
    tick(e, t0 + 0.2)
    reach = round(0.2 * engine_mod.RIPPLE_SPEED)
    assert {mid - reach, mid, mid + reach} <= lit() and max(lit()) == mid + reach and min(lit()) == mid - reach
    assert colors.split(e.keys[mid + reach])[0] == "cyan"
    port.queue.append(FakeMsg("note_off", note=60, velocity=0))
    tick(e, t0 + 0.3)
    assert mid not in lit() and lit()  # the key is released, the wave carries on
    tick(e, t0 + engine_mod.RIPPLE_LIFE + 0.01)
    assert lit() == set()  # and dies out


def test_trail_fades_released_keys(played):
    e, port = played
    e.set_play({"enabled": True, "style": "trail", "color": "red"})
    t0 = time.monotonic()
    port.queue += [FakeMsg("note_on", note=60, velocity=100), FakeMsg("note_off", note=60, velocity=0)]
    tick(e, t0)
    levels = []
    for k in range(10):
        tick(e, t0 + k * engine_mod.TRAIL_LIFE / 10 + 0.001)
        levels.append(colors.split(e.keys[60 - 21])[1] if e.keys[60 - 21] else -1)
    assert levels == sorted(levels, reverse=True) and set(levels) == {2, 1, 0}  # bright, medium, dim
    tick(e, t0 + engine_mod.TRAIL_LIFE + 0.01)
    assert e.keys[60 - 21] == colors.OFF
    port.queue += [FakeMsg("note_on", note=62, velocity=100), FakeMsg("note_off", note=62, velocity=0),
                   FakeMsg("note_on", note=62, velocity=100)]
    tick(e, t0 + 2)
    tick(e, t0 + 2.5)
    assert colors.split(e.keys[62 - 21]) == ("red", 2)  # pressed again while fading: fully lit, no fade


def test_play_style_is_validated_and_remembered(tmp_path):
    settings = tmp_path / "s.json"
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    for bad in ({"style": "disco"}, {"color": "chartreuse"}):
        with pytest.raises(ValueError):
            e.set_play({"enabled": False, **bad})
    assert e.play["style"] == "plain" and e.play["color"] == "white"  # a refused change changes nothing
    e.set_play({"enabled": False, "style": "ripple", "color": "mint"})
    e.close()
    again = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert (again.play["style"], again.play["color"]) == ("ripple", "mint")
    assert again.info()["play_styles"] == list(engine_mod.PLAY_STYLES)
    again.close()


def test_practice_marks_right_and_wrong_notes(played):
    e, port = played
    e.set_play({"enabled": True, "style": "ripple", "color": "cyan"})
    e.set_mode({"mode": "scale", "root": "D", "scale": "major", "check": True})
    port.queue += [FakeMsg("note_on", note=62, velocity=90), FakeMsg("note_on", note=63, velocity=90),
                   FakeMsg("note_on", note=66 + 12, velocity=90)]
    tick(e)
    keys = e.state()["keys"]
    assert keys[62 - 21] == "#00ff00"       # D: in D major
    assert keys[63 - 21] == "#ff0000"       # D#: not in it
    assert keys[78 - 21] == "#00ff00"       # F# an octave up: in it
    assert sum(1 for k in e.keys if k) == sum(1 for k in e._static_keys if k) + 1  # just the wrong key: no ripples
    # without "check", and in other modes, pressed keys use the chosen colour again
    e.set_mode({"mode": "scale", "root": "D", "scale": "major"})
    port.queue.append(FakeMsg("note_on", note=63, velocity=90))
    tick(e)
    assert e.state()["keys"][63 - 21] == "#00ffff"
    e.set_mode({"mode": "scale", "root": "D", "scale": "major", "check": True})
    e.set_mode({"mode": "scene", "scene": "fire"})
    assert e._right_notes is None


def test_chords_light_up_in_every_octave():
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    e.set_mode({"mode": "scale", "root": "C", "chord": "minor_7", "color": "blue:1", "root_color": "red:2"})
    keys = e.state()["keys"]
    lit = {(21 + i) % 12 for i, k in enumerate(keys) if k != "#000000"}
    assert lit == {0, 3, 7, 10}  # C Eb G Bb
    assert keys[60 - 21] == "#ff0000" and keys[63 - 21] == "#0000aa" and keys[61 - 21] == "#000000"
    assert "minor_7" in e.info()["chords"]
    with pytest.raises(ValueError, match="unknown chord"):
        e.set_mode({"mode": "scale", "root": "C", "chord": "jazz"})
    e.close()


def test_play_along_sustain_pedal(played):
    e, port = played
    e.set_play({"enabled": True, "velocity": False, "color": "green"})
    port.queue += [FakeMsg("control_change", control=64, value=127), FakeMsg("note_on", note=64, velocity=80),
                   FakeMsg("note_off", note=64, velocity=0)]
    tick(e)
    assert e.state()["keys"][64 - 21] == "#00ff00"  # held by the pedal
    port.queue.append(FakeMsg("control_change", control=64, value=0))
    tick(e)
    assert e.state()["keys"][64 - 21] == "#000000"


def test_play_along_off_closes_port(played):
    e, port = played
    e.set_play({"enabled": True})
    e.set_play({"enabled": False})
    assert port.closed and e.state()["play"]["enabled"] is False


def test_play_along_without_midi_gives_friendly_error(monkeypatch):
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)

    def boom():
        raise engine_mod.midi.MidiError("MIDI support is not installed")

    monkeypatch.setattr(engine_mod.midi, "load_mido", boom)
    with pytest.raises(ValueError, match="not installed"):
        e.set_play({"enabled": True})
    assert e.state()["play"]["enabled"] is False


def test_scene_keeps_its_frame_rate_while_play_along_runs(played):
    e, port = played
    e.set_mode({"mode": "scene", "scene": "fire"})
    e.set_play({"enabled": True})
    calls = []
    real = e._scene_tick
    e._scene_tick = lambda now: calls.append(now) or real(now)
    t0 = time.monotonic()
    for k in range(12):  # 12 ticks at 120 Hz = 0.1 s
        tick(e, t0 + k / 120)
    assert len(calls) == 3  # rendered at ~30 fps, not 120


# ---- timers: sleep, lock, quiet hours, shuffle -----------------------------------
def test_sleep_timer_turns_the_lights_off():
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    e.set_mode({"mode": "solid", "color": "red"})
    e.set_auto({"sleep_minutes": 30})
    assert 1790 <= e.state()["auto"]["sleep_left"] <= 1800
    e.step(time.monotonic() + 29 * 60)
    assert e.mode["mode"] == "solid"
    e.step(time.monotonic() + 31 * 60)
    assert e.mode["mode"] == "off" and e.state()["auto"]["sleep_left"] is None
    e.set_auto({"sleep_minutes": 30})
    e.set_auto({"sleep_minutes": 0})  # cancelled
    assert e.state()["auto"]["sleep_left"] is None
    with pytest.raises(ValueError):
        e.set_auto({"sleep_minutes": -5})
    e.close()


def test_dark_while_the_pc_is_locked_and_back_at_unlock():
    locked = [False]
    sent = []
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, lock_probe=lambda: locked[0])
    e.dev.write_keys = lambda keys: sent.append(list(keys))
    e.set_mode({"mode": "solid", "color": "red"})
    e.set_auto({"lock_off": True})
    assert e.state()["auto"]["lock_supported"] is True
    t = time.monotonic()
    e.step(t)
    assert set(sent[-1]) == {colors.make("red")}
    locked[0] = True
    e.step(t + 3)
    assert set(sent[-1]) == {colors.OFF} and e.state()["auto"]["locked"] and set(e.state()["keys"]) == {"#000000"}
    assert e.mode == {"mode": "solid", "color": "red"}  # nothing is forgotten: only the output is dark
    locked[0] = False
    e.step(t + 6)
    assert set(sent[-1]) == {colors.make("red")}
    e.set_auto({"lock_off": False})
    locked[0] = True
    e.step(t + 9)
    assert set(sent[-1]) == {colors.make("red")}  # switched off: a locked screen changes nothing
    e.close()
    assert Engine(REG, REG.get("s88-mk2"), dry_run=True).state()["auto"]["lock_supported"] is False  # e.g. the website


def test_quiet_hours_dim_without_changing_the_setting(tmp_path):
    from datetime import datetime

    settings = tmp_path / "s.json"
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    clock = [datetime(2026, 1, 1, 23, 30)]
    e.now_local = lambda: clock[0]
    e.set_mode({"mode": "solid", "color": "blue"})
    e.set_auto({"quiet": {"enabled": True, "from": "22:00", "to": "07:00"}})  # spans midnight
    t = time.monotonic()
    e.step(t)
    st = e.state()
    assert st["keys"][0] == "#000055" and st["brightness"] == "high" and st["auto"]["quiet"]["active"] is True
    e.set_mode({"mode": "scene", "scene": "fire"})
    assert e._scene["brightness"] == scenes_mod.brightness_factor("low")  # scenes started at night are dim too
    e.set_mode({"mode": "solid", "color": "blue"})
    for hour, dim in ((6, True), (7, False), (12, False), (22, True)):
        clock[0] = datetime(2026, 1, 2, hour, 0)
        t += 3
        e.step(t)
        assert (e.state()["keys"][0] == "#000055") is dim, hour
    for bad in ("25:00", "7pm", "07:60", ""):
        with pytest.raises(ValueError):
            e.set_auto({"quiet": {"from": bad}})
    assert e.auto["quiet"]["from"] == "22:00"
    e.close()
    again = Engine(REG, REG.get("s88-mk2"), dry_run=True, settings_file=settings)
    assert again.auto["quiet"] == {"enabled": True, "from": "22:00", "to": "07:00"}  # remembered
    again.close()


def test_shuffle_moves_to_another_scene():
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    e.set_auto({"shuffle": {"enabled": True, "minutes": 1}})
    e.set_mode({"mode": "scene", "scene": "fire", "speed": 2.0})
    t = time.monotonic()
    e.step(t)
    e.step(t + 30)
    assert e.mode["scene"] == "fire"
    e.step(t + 61)
    first = e.mode["scene"]
    assert first != "fire" and e.mode["speed"] == 2.0
    e.step(t + 90)
    assert e.mode["scene"] == first                 # not before a full minute has passed again
    e.set_mode({"mode": "scene", "scene": "ocean"})  # chosen by hand at 1:30...
    e.step(t + 125)
    assert e.mode["scene"] == "ocean"               # ...so it stays for a full minute
    e.set_mode({"mode": "solid", "color": "red"})
    e.step(t + 1000)
    assert e.mode["mode"] == "solid"                # shuffle only touches scenes
    with pytest.raises(ValueError):
        e.set_auto({"shuffle": {"minutes": 0}})
    e.close()


# ---- reconnecting --------------------------------------------------------------
def test_reconnects_when_keyboard_comes_back(monkeypatch):
    attempts = []

    def fake_open(registry, prof=None, path=None):
        attempts.append(1)
        if len(attempts) < 3:
            raise engine_mod.DeviceError("No supported keyboard found")
        return engine_mod.MemoryDevice(REG.get("s88-mk2"))

    monkeypatch.setattr(engine_mod.HidDevice, "open", staticmethod(fake_open))
    monkeypatch.setattr(engine_mod, "RECONNECT_INTERVAL", 0.02)
    e = Engine(REG, None, dry_run=False)
    assert not e.state()["connected"]
    e.start()
    deadline = time.time() + 3
    while not e.state()["connected"] and time.time() < deadline:
        time.sleep(0.02)
    e.close()
    assert len(attempts) >= 3 and e.error is None


# ---- previews ------------------------------------------------------------------
def test_live_previews_follow_the_real_scenes():
    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    e.save_scene("Mine", ["red", "blue"], "still")
    first = e.previews()
    assert set(first) == set(engine_mod.scenes.SCENES) | {"custom:Mine"}
    assert all(len(v) == Engine.PREVIEW_LEDS for v in first.values())
    assert first["custom:Mine"][0] == "#ff0000" and first["custom:Mine"][-1] == "#0000ff"
    # palette device: every preview colour is one the keyboard can actually show
    shown = {engine_mod.hex_of(v) for v in range(0x48)}
    assert all(h in shown for row in first.values() for h in row)
    time.sleep(0.3)
    assert e.previews()["rainbow"] != first["rainbow"]  # it moves
    # only what the page asks for is rendered; the others keep their place in the animation
    assert set(e.previews(["fire", "custom:Mine", "no-such-scene"])) == {"fire", "custom:Mine"}
    assert e.previews([]) == {}
    from kkleds.api import dispatch

    code, some = dispatch(e, "GET", "/api/previews?only=ocean,custom%3AMine")
    assert code == 200 and set(some) == {"ocean", "custom:Mine"}
    assert set(dispatch(e, "GET", "/api/previews")[1]) == set(first)
    e.delete_scene("Mine")
    assert "custom:Mine" not in e.previews()


# ---- app pieces ----------------------------------------------------------------
def test_second_server_cannot_steal_the_port():
    from kkleds.webui import make_server

    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    first = make_server(e, 0)
    try:
        with pytest.raises(OSError):
            make_server(e, first.server_address[1])
    finally:
        first.server_close()


def test_app_hands_over_to_a_running_copy(monkeypatch):
    from kkleds import app

    opened = []
    monkeypatch.setattr(app, "_already_running", lambda port: True)
    monkeypatch.setattr(app.window.webbrowser, "open", opened.append)
    assert app.main(["--port", "9999"]) == 0
    assert opened == ["http://127.0.0.1:9999/"]
    assert app.main(["--background"]) == 0 and len(opened) == 1  # login start: no window


def test_app_finds_a_copy_on_another_port(monkeypatch, tmp_path):
    """Port 8765 was taken, so the first copy runs elsewhere: a second launch must still find it."""
    from kkleds import app

    monkeypatch.setattr(app, "INSTANCE_FILE", tmp_path / "instance.json")
    opened = []
    monkeypatch.setattr(app.window.webbrowser, "open", opened.append)
    monkeypatch.setattr(app, "_already_running", lambda port: port == 51234)
    assert app._find_running(8765) is None  # nothing recorded yet

    app._record_instance(51234)
    assert app._find_running(8765) == 51234
    assert app.main([]) == 0 and opened == ["http://127.0.0.1:51234/"]

    app._forget_instance(40000)  # another copy's port: the record stays
    assert app._recorded_port() == 51234
    app._forget_instance(51234)
    assert app._recorded_port() is None


def test_stale_instance_record_is_ignored(monkeypatch, tmp_path):
    from kkleds import app

    monkeypatch.setattr(app, "INSTANCE_FILE", tmp_path / "instance.json")
    monkeypatch.setattr(app, "_already_running", lambda port: False)  # that copy crashed
    app._record_instance(51234)
    assert app._find_running(8765) is None
    (tmp_path / "instance.json").write_text("{broken")
    assert app._recorded_port() is None


def test_page_opens_in_its_own_window_when_it_can(monkeypatch, tmp_path):
    from kkleds import window

    started, tabs = [], []
    monkeypatch.setattr(window.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    monkeypatch.setattr(window.webbrowser, "open", tabs.append)
    browser = tmp_path / "msedge.exe"
    browser.write_bytes(b"")
    monkeypatch.setattr(window, "find_browser", lambda: browser)
    assert window.open_window("http://127.0.0.1:8765/") == "window"
    assert started == [[str(browser), "--app=http://127.0.0.1:8765/", f"--window-size={window.WINDOW_SIZE}"]] and not tabs
    assert window.open_window("http://127.0.0.1:8765/", tab=True) == "tab" and len(tabs) == 1  # asked for a tab

    def broken(cmd, **kw):
        raise OSError("blocked")

    monkeypatch.setattr(window.subprocess, "Popen", broken)
    assert window.open_window("http://x/") == "tab" and len(tabs) == 2  # couldn't start it: still opens
    monkeypatch.setattr(window, "find_browser", lambda: None)
    assert window.open_window("http://x/") == "tab" and len(tabs) == 3  # no such browser


class FakeTray:
    """Just enough of pystray to build and walk the menu."""

    class Menu:
        SEPARATOR = "---"

        def __init__(self, *items):
            self.items = items

        def all(self):
            if len(self.items) == 1 and callable(self.items[0]):
                return list(self.items[0]())
            return list(self.items)

    class MenuItem:
        def __init__(self, text, action, checked=None, radio=False, default=False, visible=True):
            # like the real pystray: a handler may take (icon, item) and nothing more
            assert not callable(action) or isinstance(action, FakeTray.Menu) or action.__code__.co_argcount <= 2, text
            self.text, self.action, self.checked, self.radio = text, action, checked, radio


def test_tray_menu_plays_scenes_and_sets_brightness(tmp_path):
    from kkleds import app

    e = Engine(REG, REG.get("s88-mk2"), dry_run=True)
    e.save_scene("Mine", ["red", "blue"], "pulse")
    menu = app.build_menu(FakeTray, e, "http://127.0.0.1:1/")
    top = {i.text: i for i in menu.all() if i != "---"}
    assert list(top) == ["Open Afterglow", "Scenes", "Brightness", "Turn lights off", "Start with Windows", "Quit"]

    scene_items = {i.text: i for i in top["Scenes"].action.all() if i != "---"}
    assert "Fire" in scene_items and "Mine" in scene_items and "Custom" not in scene_items
    e.set_mode({"mode": "scene", "scene": "ocean", "speed": 2.0})
    scene_items["Fire"].action(None, None)
    assert e.mode["scene"] == "fire" and e.mode["speed"] == 2.0  # keeps the speed
    assert scene_items["Fire"].checked(None) and not scene_items["Ocean"].checked(None)
    scene_items["Mine"].action(None, None)
    assert e.mode["scene"] == "custom" and e.mode["name"] == "Mine" and e.mode["motion"] == "pulse"
    assert scene_items["Mine"].checked(None) and not scene_items["Fire"].checked(None)

    levels = {i.text: i for i in top["Brightness"].action.all()}
    levels["Low"].action(None, None)
    assert e.brightness == "low" and levels["Low"].checked(None) and not levels["High"].checked(None)
    top["Turn lights off"].action(None, None)
    assert e.mode["mode"] == "off"
    e.close()


def test_autostart_command():
    from kkleds import autostart

    cmd = autostart.command()
    assert cmd.endswith("--background") and "kkleds.app" in cmd  # running from source


def test_icon():
    from kkleds.icon import make_icon

    img = make_icon(32)
    assert img.size == (32, 32) and img.getpixel((0, 0))[3] == 0  # transparent rounded corner
