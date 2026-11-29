"""Shortcuts on the keyboard's own buttons.

The real bit layout of the S MK2's input report isn't known yet (it has to be
learned with `kkleds input-probe` on a keyboard), so these tests use a made-up
layout: they cover the logic, not the hardware.
"""

import json

import pytest

from kkleds import buttons as btn
from kkleds import engine as engine_mod
from kkleds import inputs, library, profile
from kkleds.engine import Engine

REG = profile.load_registry()
S88 = REG.get("s88-mk2")
# a made-up layout: report 0x01, one bit per button
FAKE = {"report": "0x01", "buttons": {"shift": [1, 0], "preset_left": [1, 1], "preset_right": [1, 2],
                                      "preset_up": [1, 3], "preset_down": [1, 4], "stop": [2, 0], "play": [2, 1]}}


def report(*names, wheel=0x40):
    """An input report with these buttons held; byte 3 is a wheel that is never at zero."""
    data = [0x01, 0, 0, wheel]
    for name in names:
        byte, bit = FAKE["buttons"][name]
        data[byte] |= 1 << bit
    return bytes(data)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(btn, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(library, "USER_PRESETS", tmp_path / "presets")
    monkeypatch.setattr(library, "USER_SCENES", tmp_path / "scenes")
    monkeypatch.setattr(library, "USER_SONGS", tmp_path / "songs")
    monkeypatch.setattr(inputs, "USER_DIR", tmp_path / "inputs")


class Keyboard(engine_mod.MemoryDevice):
    """A keyboard that 'sends' the reports a test puts in its queue."""

    def __init__(self, prof):
        super().__init__(prof)
        self.queue = []

    def read_reports(self):
        out, self.queue = self.queue, []
        return out


@pytest.fixture
def rig(tmp_path):
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "s88-mk2.json").write_text(json.dumps(FAKE))
    kb = Keyboard(S88)
    e = Engine(REG, S88, device_factory=lambda registry, prof, path: kb)
    yield e, kb
    e.close()


def press(e, kb, *names):
    kb.queue.append(report(*names))
    e.step(0.0)


def test_input_map_and_changed_bits():
    m = inputs.InputMap.from_json(FAKE)
    assert m.report == 1 and m.pressed(report("shift", "play")) == {"shift", "play"}
    assert m.pressed(b"\x01") == frozenset()  # a short report: nothing pressed, no crash
    assert inputs.InputMap.from_json(m.to_json()).buttons == m.buttons
    assert inputs.changed_bits(report(), report("stop")) == [(2, 0, True)]
    assert inputs.changed_bits(report("stop"), report()) == [(2, 0, False)]
    with pytest.raises(ValueError):
        inputs.InputMap.from_json({"buttons": {"x": [1, 9]}})


def test_prober_finds_single_button_bits_only():
    p = inputs.Prober()
    assert p.feed(report()) is None                       # the first report only sets the starting point
    assert p.feed(report("shift")) == (1, 1, 0, True)
    assert p.feed(report()) == (1, 1, 0, False)
    assert p.feed(report(wheel=0x47)) is None             # a wheel moved: several bits, not a button
    assert p.feed(report("play", wheel=0x47)) == (1, 2, 1, True)
    assert p.feed(report("play", "stop", wheel=0x10)) is None  # a press while the wheel moves: ignored, not guessed


def test_shortcuts_need_the_modifier(rig):
    e, kb = rig
    assert e.state()["shortcuts"] == {"available": True, "enabled": True}
    assert {k["button"] for k in e.info()["shortcuts"]} == set(inputs.DEFAULT_BINDINGS)
    e.set_mode({"mode": "scene", "scene": "fire", "speed": 2.0})
    press(e, kb, "preset_right")               # without SHIFT: the button keeps its normal job
    assert e.mode["scene"] == "fire"
    press(e, kb)
    press(e, kb, "shift")
    press(e, kb, "shift", "preset_right")      # SHIFT + PRESET RIGHT = next scene
    order = [s["scene"] for s in e.scene_order()]
    assert e.mode["scene"] == order[order.index("fire") + 1] and e.mode["speed"] == 2.0
    press(e, kb, "shift", "preset_right")      # still held: no repeat
    assert e.mode["scene"] == order[order.index("fire") + 1]
    press(e, kb, "shift")
    press(e, kb, "shift", "preset_left")
    assert e.mode["scene"] == "fire"


def test_shortcut_actions(rig):
    e, kb = rig
    e.save_scene("Mine", ["red"], "still")
    e.set_mode({"mode": "solid", "color": "red"})
    e.do_action("next_scene")                  # nothing playing: starts with the first scene
    assert e.mode["scene"] == e.scene_order()[0]["scene"]
    e.do_action("previous_scene")              # wraps round to your own scenes
    assert e.mode["scene"] == "custom" and e.mode["name"] == "Mine"
    for action, want in (("dimmer", "medium"), ("dimmer", "low"), ("dimmer", "low"), ("brighter", "medium")):
        e.do_action(action)
        assert e.brightness == want
    press(e, kb, "shift")
    press(e, kb, "shift", "stop")
    assert e.mode["mode"] == "off"
    press(e, kb, "shift")
    press(e, kb, "shift", "play")              # play-along without MIDI available must not raise
    with pytest.raises(ValueError):
        e.do_action("self_destruct")


def test_shortcuts_can_be_switched_off_and_stay_off(rig, tmp_path):
    e, kb = rig
    e.set_mode({"mode": "scene", "scene": "fire"})
    e.set_shortcuts(False)
    press(e, kb, "shift")
    press(e, kb, "shift", "preset_right")
    assert e.mode["scene"] == "fire" and e.state()["shortcuts"]["enabled"] is False
    settings = tmp_path / "s.json"
    again = Engine(REG, S88, dry_run=True, settings_file=settings)
    again.set_shortcuts(False)
    again.close()
    assert Engine(REG, S88, dry_run=True, settings_file=settings).shortcuts_on is False


def test_nothing_is_read_without_a_map():
    kb = Keyboard(S88)
    e = Engine(REG, S88, device_factory=lambda registry, prof, path: kb)
    assert e.state()["shortcuts"]["available"] is False and e.info()["shortcuts"] == []
    kb.queue.append(report("shift", "stop"))
    e.step(0.0)
    assert len(kb.queue) == 1  # untouched: the keyboard isn't read at all
    e.close()


def test_half_a_map_is_not_enough(tmp_path):
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "s88-mk2.json").write_text(json.dumps({"report": 1, "buttons": {"play": [2, 1]}}))
    e = Engine(REG, S88, dry_run=True)  # no SHIFT in the map: no shortcut could ever fire
    assert e.state()["shortcuts"]["available"] is False
    (tmp_path / "inputs" / "s88-mk2.json").write_text("{broken")
    assert inputs.load_for(S88) is None
    e.close()


def test_web_version_passes_button_reports_on(tmp_path):
    import types

    from kkleds.browser import Runtime

    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "s88-mk2.json").write_text(json.dumps(FAKE))
    bridge = types.SimpleNamespace(
        hidDevice=lambda: types.SimpleNamespace(vendorId=0x17CC, productId=0x1630, productName="S88"),
        sendReport=lambda rid, data: None, midiName=lambda: None)
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    rt.engine.set_mode({"mode": "scene", "scene": "fire"})
    for held in (["shift"], ["shift", "stop"]):
        rt.hid_input(1, list(report(*held)[1:]))  # WebHID gives the report ID and the rest separately
        rt.step()
    assert rt.engine.mode["mode"] == "off"
