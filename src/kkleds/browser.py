"""Run Afterglow inside a web page (Pyodide).

The same engine, scenes and profiles as the desktop app. The page's JavaScript
(webapp/kkleds-web.js) gives us a small `bridge` object:

    bridge.hidDevice()          -> {vendorId, productId, productName} or null
    bridge.sendReport(id, data) -> queue a WebHID output report
    bridge.midiName()           -> name of the MIDI input in use, or null
    bridge.audioSource()        -> {id, name, rate} of the sound the page is listening to, or null
    bridge.audioRead()          -> the mono samples heard since the last call (floats), or null
    bridge.audioStop(id)        -> stop listening to that sound

and drives us by calling Runtime.step(), Runtime.api(), Runtime.hid_changed(),
Runtime.midi_message() and Runtime.audio_ended(). Nothing here imports anything browser-specific at
module level, so it's testable in normal Python with a fake bridge.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .api import dispatch
from .device import DeviceError, _Base
from .engine import SETTINGS_FILE, Engine, EngineError
from .profile import load_registry


def _to_js(data: bytes):
    try:
        from pyodide.ffi import to_js  # type: ignore
    except ImportError:  # tests
        return data
    return to_js(data)


FIRST_SCENE = "aurora"  # what a first-time visitor sees playing


class WebDevice(_Base):
    """Sends reports through the page's WebHID connection."""

    def __init__(self, profile, bridge, inbox=None):
        self.profile = profile
        self.bridge = bridge
        self.inbox = inbox if inbox is not None else []  # input reports the page pushed in
        self.info = {"product_string": profile.name}

    def read_reports(self):
        reports, self.inbox[:] = list(self.inbox), []
        return reports

    def write_report(self, data: bytes) -> None:
        data = bytes(data)
        self.bridge.sendReport(data[0], _to_js(data[1:]))

    def write_keys(self, keys) -> None:
        self.write_report(self.profile.keys_report(keys))

    def write_buttons(self, values) -> None:
        self.write_report(self.profile.buttons_report(values))


class _Msg:
    def __init__(self, type: str, **fields):
        self.type = type
        self.__dict__.update(fields)


def parse_midi(data: List[int]) -> Optional[_Msg]:
    """The few MIDI messages play-along needs, from raw Web MIDI bytes."""
    if len(data) < 3:
        return None
    status, a, b = data[0] & 0xF0, data[1], data[2]
    if status == 0x90:
        return _Msg("note_on", note=a, velocity=b)
    if status == 0x80:
        return _Msg("note_off", note=a, velocity=b)
    if status == 0xB0:
        return _Msg("control_change", control=a, value=b)
    return None


class WebMidiPort:
    """Looks like a mido input port to the engine; the page pushes messages in."""

    def __init__(self):
        self.queue: List[_Msg] = []

    def iter_pending(self):
        q, self.queue = self.queue, []
        return iter(q)

    def close(self) -> None:
        self.queue = []


NO_SOUND = "Share a tab or the screen with its sound, or allow the microphone, to let the lights follow the music."


class WebSound:
    """What the page hears (a shared tab or screen, or the microphone), for the lights that follow
    the music. Looks like audio.Listener to the engine; the page captures, we collect."""

    def __init__(self, runtime, source):
        self.runtime = runtime
        self.id = source.id
        self.name = str(source.name)
        self.rate = float(source.rate)

    @property
    def alive(self) -> bool:
        now = self.runtime.bridge.audioSource()
        return now is not None and now.id == self.id

    def read(self) -> List[float]:
        data = self.runtime.bridge.audioRead() if self.alive else None
        if data is None:
            return []
        if hasattr(data, "to_py"):
            data = data.to_py()
        return data.tolist() if hasattr(data, "tolist") else list(data)

    def close(self) -> None:
        # Only the listener in use lets go of the sound: the engine opens the next one before it closes the last.
        if self.runtime.sound is self:
            self.runtime.sound = None
            self.runtime.bridge.audioStop(self.id)


class Runtime:
    def __init__(self, bridge, settings_file=SETTINGS_FILE):
        self.bridge = bridge
        self.port: Optional[WebMidiPort] = None
        self.inbox: List[bytes] = []  # the keyboard's button reports, for shortcuts
        self.sound: Optional[WebSound] = None  # what the Music tab listens to
        first_visit = not Path(settings_file).exists()
        # A visit that ended following the music: listening needs a click in the browser, so the
        # look from before the music comes back instead (see below).
        before_music = None
        try:
            saved = json.loads(Path(settings_file).read_text(encoding="utf-8"))
            if saved["mode"]["mode"] == "music":
                before_music = saved.get("last_static") or {"mode": "off"}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # Until a keyboard is connected the engine runs in preview mode: everything works on
        # the page's drawing. That is also all there is in browsers without WebHID.
        self.engine = Engine(load_registry(), dry_run=bridge.hidDevice() is None, settings_file=settings_file,
                             device_factory=self._open_device, play_opener=self._open_play,
                             music_opener=self._open_music)
        # Play-along needs a MIDI permission click in the browser, so it starts off.
        self.engine.play["enabled"] = False
        self.engine.play_error = None
        if first_visit:  # show what it does straight away instead of a dark keyboard
            self.engine.set_mode({"mode": "scene", "scene": FIRST_SCENE})
        elif before_music is not None and self.engine.mode.get("mode") == "off":
            try:
                self.engine.set_mode(before_music)
            except (ValueError, TypeError, AttributeError):
                pass

    # -- keyboard -------------------------------------------------------------
    def _open_device(self, registry, requested, path):
        d = self.bridge.hidDevice()
        if d is None:
            raise DeviceError("Click “Connect keyboard” and choose your Komplete Kontrol.")
        profile = requested or registry.by_usb(int(d.vendorId), int(d.productId))
        if profile is None:
            raise DeviceError(f"{d.productName} isn't supported yet.")
        self.inbox.clear()
        dev = WebDevice(profile, self.bridge, self.inbox)
        for report in profile.init:
            dev.write_report(report)
        return dev

    def hid_changed(self) -> None:
        """The page connected, lost or switched the keyboard."""
        self.engine.dry_run = self.bridge.hidDevice() is None
        self.engine.connect()

    def hid_input(self, report_id, data) -> None:
        """The page received an input report (a button was pressed or released)."""
        if hasattr(data, "to_py"):
            data = data.to_py()
        if len(self.inbox) < 256:  # nobody reading (shortcuts off): don't pile up
            self.inbox.append(bytes([int(report_id) & 0xFF]) + bytes(int(x) & 0xFF for x in data))

    # -- play-along -------------------------------------------------------------
    def _open_play(self) -> Dict[str, Any]:
        name = self.bridge.midiName()
        if name is None:
            raise EngineError("Allow MIDI access in the browser to light up what you play.")
        self.port = WebMidiPort()
        return {"port": self.port, "name": str(name), "lit": {}, "sustained": set(), "pedal": False}

    def midi_message(self, data) -> None:
        if hasattr(data, "to_py"):
            data = data.to_py()
        msg = parse_midi([int(x) for x in data])
        if msg is not None and self.port is not None and self.engine._play is not None:
            self.port.queue.append(msg)

    # -- following the music --------------------------------------------------------
    def _open_music(self, device):
        source = self.bridge.audioSource()
        if source is None:
            raise EngineError(NO_SOUND)
        self.sound = WebSound(self, source)
        return self.sound

    def _leave_music(self) -> None:
        try:
            self.engine.set_mode(self.engine.last_static)
        except ValueError:
            self.engine.set_mode({"mode": "off"})

    def audio_ended(self) -> None:
        """The sharing was stopped in the browser, or the microphone went away."""
        if self.engine.mode.get("mode") == "music":
            self._leave_music()

    # -- driving ----------------------------------------------------------------
    def step(self) -> float:
        return self.engine.step(time.monotonic())

    def api(self, method: str, path: str, body: str = "") -> str:
        try:
            parsed = json.loads(body) if body else {}
        except ValueError as e:
            return json.dumps({"code": 400, "body": {"error": f"bad JSON: {e}"}})
        code, obj = dispatch(self.engine, method, path, parsed if isinstance(parsed, dict) else {})
        return json.dumps({"code": code, "body": obj})
