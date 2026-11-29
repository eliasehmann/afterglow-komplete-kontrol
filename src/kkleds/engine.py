"""The LED engine behind the UI.

It keeps the device open and runs the current mode on a background thread:
static looks are re-sent now and then (so NI software can't overwrite them),
animations, play-along and song practice run at their frame rate, and the touch
strip can mirror the keys or show a velocity meter. Everything is driven by the device
profile, so the engine works with any supported keyboard.
"""

from __future__ import annotations

import base64
import json
import random
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import audio, colors, inputs, library, midi, music, notes, scenes, share, song
from . import buttons as btn
from .colors import ColorValue, hex_of
from .device import DeviceError, HidDevice, MemoryDevice
from .effects import EFFECTS
from .errors import EngineError
from .layout import Frame
from .library import list_custom_scenes, list_presets
from .previews import ScenePreviews
from .profile import DEFAULT_DRY_RUN, Profile, Registry

__all__ = ["Engine", "EngineError", "hex_of", "list_custom_scenes", "list_presets", "value"]

SETTINGS_FILE = Path.home() / ".kkleds" / "settings.json"
HOLD_INTERVAL = 1.0       # re-send static looks this often, so NI software can't overwrite them
RECONNECT_INTERVAL = 2.0  # look for an unplugged keyboard this often
SCENE_FPS = 30.0
MUSIC_FPS = 30.0  # following the music: how often the sound is looked at
SONG_FPS = 60.0  # a song at tempo: often enough for a repeated note to blink
MAX_LOOK_BYTES = 64_000  # a look is a few hundred bytes; anything huge isn't one
PLAY_MODES = ("song", "play")  # practising: a song, or Play waiting for one ({"mode": "play"})
STATIC_MODES = ("off", "solid", "gradient", "scale", "piano", "layers", "custom", "preset")
_LEVEL_CAP = {"low": 0, "medium": 1, "high": 2}  # brightness -> highest palette level sent
# How pressed keys light up ("Light up what I play").
PLAY_STYLES = ("plain", "velocity", "ripple", "trail")
RIPPLE_SPEED = 45.0  # keys per second, in both directions
RIPPLE_LIFE = 0.7    # seconds until a ripple has faded out
TRAIL_LIFE = 0.9     # seconds a released key takes to fade out
RIGHT, WRONG = colors.make("green"), colors.make("red")  # practice: right and wrong notes
SONG_SPEED = (0.25, 2.0)  # how much slower or faster than written a song can be played
AUTO_INTERVAL = 2.0  # seconds between looks at the lock screen and the clock
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
STRIP_MODES = ("off", "solid", "gradient", "rainbow", "bar", "mirror", "meter")


def value(spec) -> ColorValue:
    return btn.parse_value(spec)


class Engine:
    def __init__(self, registry: Registry, profile: Optional[Profile] = None, dry_run: bool = False,
                 path: Optional[str] = None, settings_file: Optional[Path] = None, device_factory=None,
                 play_opener=None, lock_probe=None, music_opener=None):
        self.settings_file = settings_file  # None = don't remember anything (tests, CLI dry runs)
        # device_factory(registry, profile, path) -> device: lets something other than USB HID
        # provide the keyboard (the web version uses WebHID). Raises DeviceError if none.
        self.device_factory = device_factory
        # play_opener() -> the play-along state with an open MIDI input: lets something other
        # than mido provide the notes (the web version uses Web MIDI). Raises EngineError.
        self.play_opener = play_opener
        # music_opener(device) -> something that hears what the computer plays (audio.Listener): lets
        # the tests provide the sound. Raises EngineError. Without one, audio.py listens (Windows only).
        self.music_opener = music_opener
        # lock_probe() -> True while the PC's screen is locked (the desktop app passes one in).
        self.lock_probe = lock_probe
        self.now_local = datetime.now  # the time of day, for quiet hours (replaced in tests)
        # Things the lights do by themselves: see set_auto().
        self.auto: Dict[str, Any] = {"lock_off": False, "quiet": {"enabled": False, "from": "22:00", "to": "07:00"},
                                     "shuffle": {"enabled": False, "minutes": 5}}
        self._sleep_at: Optional[float] = None    # sleep timer: lights off at this moment
        self._shuffle_at: Optional[float] = None  # next change of scene
        self._blank = False                       # dark because the screen is locked
        self._quiet = False                       # dimmed because it's quiet hours
        self._auto_checked = -1e9
        self.registry = registry
        self.requested = profile
        self._previews = ScenePreviews()
        self.dry_run = dry_run
        self.path = path
        self.lock = threading.RLock()
        self.dev = None
        self.profile: Profile = profile or registry.get(DEFAULT_DRY_RUN)
        self.error: Optional[str] = None
        self.hold = True
        self.brightness = "high"  # low / medium / high: dims everything, in every mode
        self.mode: Dict[str, Any] = {"mode": "off"}
        self.last_static: Dict[str, Any] = {"mode": "off"}
        # What was showing when Play was entered (a song, or waiting for one): it comes back afterwards.
        self._before_play: Optional[Dict[str, Any]] = None
        self.keys: List[ColorValue] = []
        self._static_keys: List[ColorValue] = []
        self._gen = None
        self._fps = 30.0
        self._follow: Optional[Dict[str, Any]] = None
        self._scene: Optional[Dict[str, Any]] = None
        # Following the music (see music.py), while the mode is "music".
        self._music: Optional[Dict[str, Any]] = None
        self._outputs: Optional[List[str]] = None  # the sound outputs, looked up once: it takes a moment
        self._buttons: Optional[btn.ButtonFrame] = None
        self.strip_mode: Dict[str, Any] = {"mode": "static"}
        self._meter = (0, 0.0)
        self._sent_keys = None
        self._sent_buttons = None
        self._last_write = 0.0
        self._base_cache: Optional[List[ColorValue]] = None  # last scene/animation frame
        self._base_t = 0.0
        # "Light up what I play": settings, and the open MIDI port while it's on
        self.play: Dict[str, Any] = {"enabled": False, "style": "plain", "velocity": False, "color": "white",
                                     "port": None}
        self._play: Optional[Dict[str, Any]] = None
        # Practice: with a scale or chord showing and "check" on, the pitch classes that are
        # right. Pressed keys then light green or red instead of the play-along colour.
        self._right_notes: Optional[frozenset] = None
        # Practising a song: the player that follows along (see song.py), while the mode is "song".
        self._song: Optional[Dict[str, Any]] = None
        # Shortcuts on the keyboard's own buttons (see inputs.py); None until its buttons are mapped.
        self.shortcuts_on = True
        self._shortcuts: Optional[inputs.Shortcuts] = None
        self.play_error: Optional[str] = None
        self._dirty = False
        self._last_save = 0.0
        self._last_attempt = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._restore_settings()
        self.connect()
        if self.play["enabled"]:
            self._try_open_play()

    # ------------------------------------------------------------------ remembering settings
    def _restore_settings(self) -> None:
        if not self.settings_file:
            return
        try:
            data = json.loads(Path(self.settings_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data.get("mode"), dict):
            self.mode = data["mode"]
        if isinstance(data.get("last_static"), dict):
            self.last_static = data["last_static"]
        self.hold = bool(data.get("hold", True))
        if data.get("brightness") in scenes.BRIGHTNESS:
            self.brightness = data["brightness"]
        self.shortcuts_on = bool(data.get("shortcuts", True))
        if isinstance(data.get("auto"), dict):
            try:
                self._merge_auto(data["auto"])
            except (ValueError, TypeError, AttributeError):
                pass
        if isinstance(data.get("play"), dict):
            # Only on/off and the MIDI port come back; the look of pressed keys (white)
            # isn't taken from older saved settings.
            saved = data["play"]
            self.play.update({k: v for k, v in saved.items() if k in ("enabled", "port")})
            # Style and colour come back only from settings that have a style: files written
            # before styles existed could hold velocity colours nobody chose.
            if saved.get("style") in PLAY_STYLES:
                self.play["style"] = saved["style"]
                self.play["velocity"] = saved["style"] == "velocity"
                try:
                    value(saved.get("color") or "white")
                    self.play["color"] = saved.get("color") or "white"
                except (ValueError, TypeError, AttributeError):
                    pass

    def _save_settings(self) -> None:
        self._dirty = False
        if not self.settings_file:
            return
        # A song isn't a look to come back to: after a restart the look from before it is showing.
        mode = self.mode
        if mode.get("mode") in PLAY_MODES:
            mode = self._before_play or self.last_static
        if mode.get("mode") == "follow":
            mode = self.last_static
        data = {"mode": mode, "last_static": self.last_static, "hold": self.hold, "play": self.play,
                "brightness": self.brightness, "shortcuts": self.shortcuts_on, "auto": self.auto}
        path = Path(self.settings_file)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass

    # ------------------------------------------------------------------ lifecycle
    def connect(self, model: Optional[str] = None) -> None:
        with self.lock:
            if model is not None:
                self.requested = None if model in ("", "auto") else self.registry.get(model)
            self._close_follow()
            if self.dev is not None:
                self.dev.close()
                self.dev = None
            try:
                if self.dry_run:
                    self.dev = MemoryDevice(self.requested or self.registry.get(DEFAULT_DRY_RUN))
                elif self.device_factory is not None:
                    self.dev = self.device_factory(self.registry, self.requested, self.path)
                else:
                    self.dev = HidDevice.open(self.registry, self.requested, self.path)
                self.profile = self.dev.profile
                self.error = None
            except (DeviceError, ValueError) as e:
                self.dev = None
                self.error = str(e)
                self.profile = self.requested or self.profile
            p = self.profile
            found = inputs.load_for(p)
            self._shortcuts = inputs.Shortcuts(found) if found else None
            if self._shortcuts is not None and not self._shortcuts.usable:
                self._shortcuts = None
            self.keys = [colors.OFF] * p.key_count
            self._buttons = None
            if p.buttons:
                self._buttons = btn.ButtonFrame(p.buttons) if self.dry_run else btn.load_state(p)
            self.strip_mode = {"mode": "static"}
            self._scene = None  # rebuilt below for the (possibly new) device
            if p.light_guide is None:
                self._song = None
            self._sent_keys = self._sent_buttons = None
            self._last_write = 0.0
            try:
                self._apply_mode(self.mode if self.mode.get("mode") != "follow" else self.last_static)
            except ValueError:
                self._apply_mode({"mode": "off"}) if p.light_guide else None
            if self.mode.get("mode") == "song" and self._song is None:  # this keyboard can't show the song
                self.mode = {"mode": "off"}

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="kkleds-engine", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        with self.lock:
            if self._dirty:
                self._save_settings()
            self._close_follow()
            self._close_play()
            self._stop_music()
            if self.dev is not None:
                self.dev.close()
                self.dev = None

    # ------------------------------------------------------------------ light guide modes
    def set_mode(self, spec: Dict[str, Any]) -> None:
        with self.lock:
            self._apply_mode(dict(spec))
            if self.mode.get("mode") != "music":
                self._stop_music()  # stop listening to the computer's sound straight away
            self._shuffle_at = None  # chosen by hand: shuffle waits a full interval again
            self._push_now()

    def _push_now(self) -> None:
        """Send a change straight away instead of waiting for the next loop tick."""
        if self._thread is None:  # not running (tests, or before start): the loop isn't sending anyway
            return
        try:
            self._tick(time.monotonic())
        except (DeviceError, OSError) as e:
            self.error = f"Lost the device: {e}"

    def _apply_mode(self, spec: Dict[str, Any]) -> None:
        m = spec.get("mode")
        self._base_cache = None
        self._dirty = True
        if m in PLAY_MODES and self.mode.get("mode") not in PLAY_MODES:
            self._before_play = self.mode
        if m == "music":
            self._start_music(spec)
            return
        if m == "scene":
            self._right_notes = None
            self._start_scene(spec)
            return
        if self.profile.light_guide is None:
            if m == "off":
                self._scene = None
                self.mode = spec
                return
            raise EngineError(f"{self.profile.name} has no light guide")
        if m == "song":
            self._start_song(spec)
            return
        if m == "play":  # Play, before a song is started: every key white, nothing moves
            frame = self._build_static({"mode": "solid", "color": "white"})
            self._close_follow()
            self._gen = None
            self._scene = self._song = None
            self._static_keys = list(frame.keys)
            self.keys = list(frame.keys)
            self.mode = {"mode": "play"}
            self._right_notes = None
            return
        if m in STATIC_MODES:
            frame = self._build_static(spec)
            if m == "preset":
                self._apply_preset_buttons(spec)
            self._close_follow()
            self._gen = None
            self._scene = self._song = None
            self._static_keys = list(frame.keys)
            self.keys = list(frame.keys)
            self.mode = spec
            self.last_static = spec
            self._right_notes = None
            if m == "scale" and spec.get("check"):
                root = notes.pitch_class(spec.get("root", "C"))
                self._right_notes = frozenset((root + i) % 12 for i in self._scale_intervals(spec))
        elif m == "animate":
            name = spec.get("effect", "rainbow")
            if name not in EFFECTS:
                raise EngineError(f"unknown effect {name!r}; choose from: {', '.join(EFFECTS)}")
            fps = max(1.0, min(60.0, float(spec.get("fps") or 30)))
            speed = max(0.0, min(10.0, float(spec.get("speed", 1.0))))
            color = value(spec["color"]) if spec.get("color") else None
            gen = EFFECTS[name](self.profile, fps=fps, speed=speed, color=color)
            self._close_follow()
            self._scene = self._song = None
            self._gen, self._fps, self.mode = gen, fps, spec
            self._right_notes = None
        elif m == "follow":
            base = self._build_static(spec.get("base") or self.last_static)
            self._close_follow()
            self._gen = None
            self._scene = self._song = None
            self._follow = self._open_follow(spec, base.keys)
            self.mode = spec
        else:
            raise EngineError(f"unknown mode {m!r}")

    def _start_scene(self, spec: Dict[str, Any]) -> None:
        scene_id = spec.get("scene", "fire")
        speed = max(0.0, min(4.0, float(spec.get("speed", 1.0))))
        # Brightness is one setting for everything (set_brightness). A scene spec may still
        # name a level, which sets it, or give a number 0..1 for that scene alone.
        given = spec.get("brightness")
        scenes.brightness_factor(given if given is not None else self.brightness)  # validates
        if isinstance(given, str):
            self.brightness = given
        brightness = given if isinstance(given, (int, float)) else scenes.brightness_factor(self._level())
        brightness = scenes.brightness_factor(brightness)
        custom = None
        if scene_id == "custom":
            specs = list(spec["colors"]) if spec.get("colors") is not None else ["red", "blue"]
            motion = spec.get("motion", "flow")
            if motion not in scenes.Custom.MOTIONS:
                raise EngineError(f"unknown motion {motion!r}; choose from: {', '.join(scenes.Custom.MOTIONS)}")
            custom = {"colors": specs, "motion": motion, "rgb": scenes.custom_colours(specs)}
        elif scene_id not in scenes.SCENES:
            raise EngineError(f"unknown scene {scene_id!r}")
        current = self._scene
        if current is not None and current["id"] == scene_id:
            current["speed"], current["brightness"] = speed, brightness  # live tweak, no restart
        else:
            current = self._scene = {"id": scene_id, "obj": scenes.make(scene_id), "speed": speed,
                                     "brightness": brightness, "t": 0.0, "last": None, "buttons": None}
        if custom:
            current["obj"].configure(custom["rgb"], custom["motion"])
        self._close_follow()
        self._gen = self._song = None
        self.mode = {"mode": "scene", "scene": scene_id, "speed": speed,
                     "brightness": self.brightness if given is None or isinstance(given, str) else given}
        if custom:
            self.mode.update(colors=custom["colors"], motion=custom["motion"], name=spec.get("name"))

    def set_brightness(self, level: str) -> None:
        """Dim everything: keys, buttons and touch strip, whatever is showing."""
        if level not in scenes.BRIGHTNESS:
            raise EngineError(f"brightness must be one of: {', '.join(scenes.BRIGHTNESS)}")
        with self.lock:
            self.brightness = level
            if self._scene is not None:
                self.mode["brightness"] = level
            self._brightness_changed()
            self._dirty = True
            self._push_now()

    def _level(self) -> str:
        """The brightness in effect: what was set, or low during quiet hours."""
        return "low" if self._quiet else self.brightness

    def _brightness_changed(self) -> None:
        if self._scene is not None:  # scenes fade smoothly within the level instead of being cut off
            self._scene["brightness"] = scenes.brightness_factor(self._level())
        self._base_cache = None

    def _shown(self, values: List[ColorValue]) -> List[ColorValue]:
        """What goes to the LEDs: dimmed to the brightness, or dark while the screen is locked."""
        return [colors.OFF] * len(values) if self._blank else self._dimmed(values)

    def _dimmed(self, values: List[ColorValue]) -> List[ColorValue]:
        """What actually goes to the LEDs at the current brightness."""
        cap = _LEVEL_CAP[self._level()]
        return values if cap >= colors.DEFAULT_BRIGHTNESS else [colors.dim(v, cap) for v in values]

    # ------------------------------------------------------------------ what the lights do by themselves
    def _merge_auto(self, spec: Dict[str, Any]) -> None:
        """Check and take over the parts of `spec` that are there. Raises before changing anything."""
        new = json.loads(json.dumps(self.auto))
        if "lock_off" in spec:
            new["lock_off"] = bool(spec["lock_off"])
        quiet = spec.get("quiet") or {}
        if "enabled" in quiet:
            new["quiet"]["enabled"] = bool(quiet["enabled"])
        for key in ("from", "to"):
            if key in quiet:
                if not _CLOCK.match(str(quiet[key])):
                    raise EngineError(f"{quiet[key]!r} isn't a time of day like 22:30")
                new["quiet"][key] = str(quiet[key])
        shuffle = spec.get("shuffle") or {}
        if "enabled" in shuffle:
            new["shuffle"]["enabled"] = bool(shuffle["enabled"])
        if "minutes" in shuffle:
            minutes = float(shuffle["minutes"])
            if not 0.5 <= minutes <= 600:
                raise EngineError("shuffle can change the scene every 0.5 to 600 minutes")
            new["shuffle"]["minutes"] = minutes
        self.auto = new

    def set_auto(self, spec: Dict[str, Any]) -> None:
        """Sleep timer, lights off while the PC is locked, quiet hours and shuffle.

        {"sleep_minutes": 30}  lights off in 30 minutes (0 cancels)
        {"lock_off": true}     dark while the screen is locked, back at unlock
        {"quiet": {"enabled": true, "from": "22:00", "to": "07:00"}}  low brightness between these times
        {"shuffle": {"enabled": true, "minutes": 5}}  another scene every few minutes, while a scene plays
        """
        with self.lock:
            sleep = spec.get("sleep_minutes")
            if sleep is not None:
                sleep = float(sleep)
                if not 0 <= sleep <= 24 * 60:
                    raise EngineError("the sleep timer takes 0 to 1440 minutes")
            self._merge_auto(spec)
            if sleep is not None:
                self._sleep_at = time.monotonic() + sleep * 60 if sleep > 0 else None
            self._shuffle_at = None
            self._auto_checked = -1e9  # look at lock and quiet hours again straight away
            self._dirty = True

    def _quiet_hours_now(self) -> bool:
        q = self.auto["quiet"]
        if not q["enabled"]:
            return False
        now = self.now_local()
        minute = now.hour * 60 + now.minute
        start, end = (int(t[:2]) * 60 + int(t[3:]) for t in (q["from"], q["to"]))
        return start <= minute < end if start <= end else (minute >= start or minute < end)  # may span midnight

    def _automation(self, now: float) -> None:
        if self._sleep_at is not None and now >= self._sleep_at:
            self._sleep_at = None
            self.all_off()
        if now - self._auto_checked >= AUTO_INTERVAL:  # these two change rarely: no need to ask every frame
            self._auto_checked = now
            blank = bool(self.auto["lock_off"] and self.lock_probe is not None and self.lock_probe())
            if blank != self._blank:
                self._blank = blank
            quiet = self._quiet_hours_now()
            if quiet != self._quiet:
                self._quiet = quiet
                self._brightness_changed()
        shuffle = self.auto["shuffle"]
        if not shuffle["enabled"] or self.mode.get("mode") != "scene":
            self._shuffle_at = None
        elif self._shuffle_at is None:
            self._shuffle_at = now + shuffle["minutes"] * 60
        elif now >= self._shuffle_at:
            current = (self.mode.get("scene"), self.mode.get("name"))
            others = [s for s in self.scene_order() if (s["scene"], s.get("name")) != current]
            if others:
                spec = dict(random.choice(others), speed=self.mode.get("speed", 1.0))
                try:
                    self._apply_mode(spec)
                except ValueError:
                    pass  # a saved scene that no longer loads: try another one next time
            self._shuffle_at = now + shuffle["minutes"] * 60

    # ------------------------------------------------------------------ your own scenes
    def save_scene(self, name: str, colours: List[str], motion: str) -> str:
        return library.write_scene(name, colours, motion)

    def delete_scene(self, name: str) -> None:
        library.delete_scene(name)

    def delete_preset(self, name: str) -> Dict[str, Any]:
        return library.delete_preset(name)

    def import_preset(self, name: str, data: Any) -> str:
        """Save a look that came from outside (an undone delete, a file, a link) after checking
        that every layer and button colour in it is something the engine understands."""
        library.check_name(name, "look")
        if not isinstance(data, dict) or len(json.dumps(data)) > MAX_LOOK_BYTES:
            raise EngineError("that isn't a look Afterglow can read")
        layers = data.get("layers", [])
        if not isinstance(layers, list) or not all(isinstance(layer, dict) for layer in layers):
            raise EngineError("that isn't a look Afterglow can read")
        try:
            if self.profile.light_guide is not None:
                Frame(self.profile).apply_preset({"layers": [self._normalise_layer(layer) for layer in layers]})
            if data.get("buttons") is not None and self.profile.buttons is not None:
                btn.ButtonFrame(self.profile.buttons).apply(data["buttons"])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise EngineError(f"that look has something Afterglow can't read: {e}") from e
        clean = {"name": str(data.get("name") or name)[:60], "layers": layers}
        if data.get("buttons") is not None:
            clean["buttons"] = data["buttons"]
        return library.write_preset(name, clean)

    # ------------------------------------------------------------------ sharing (see share.py)
    def export_item(self, kind: str, name: str) -> Dict[str, Any]:
        """One of your scenes or looks as a shareable item."""
        if kind == "scene":
            for c in list_custom_scenes():
                if c["name"] == name:
                    return share.check({"kind": "scene", "name": name, "colors": c["colors"], "motion": c["motion"]})
            raise EngineError(f"no saved scene named {name!r}")
        if kind == "look":
            data = library.read_preset(name)
            return share.check({"kind": "look", "name": data.get("name") or name, "data": data})
        raise EngineError(f"can't share a {kind!r}")

    def _checked_item(self, item: Any) -> Dict[str, Any]:
        """A shared item from outside, fully validated for this keyboard."""
        item = share.decode(item)
        if item["kind"] == "scene":
            if item["motion"] not in scenes.Custom.MOTIONS:
                raise EngineError(f"unknown motion {item['motion']!r}")
            try:
                scenes.custom_colours(item["colors"])
            except (ValueError, TypeError, AttributeError) as e:
                raise EngineError(f"that scene has something Afterglow can't read: {e}") from e
            return item
        data = item["data"]
        layers = data.get("layers")
        if (not isinstance(layers, list) or not all(isinstance(layer, dict) for layer in layers)
                or len(json.dumps(data)) > MAX_LOOK_BYTES):
            raise EngineError(share.NOT_OURS)
        try:
            item["data"]["layers"] = layers = [self._normalise_layer(layer) for layer in layers]
            if self.profile.light_guide is not None:
                Frame(self.profile).apply_preset({"layers": layers})
            if data.get("buttons") is not None and self.profile.buttons is not None:
                btn.ButtonFrame(self.profile.buttons).apply(data["buttons"])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise EngineError(f"that look has something Afterglow can't read: {e}") from e
        return item

    def open_item(self, item: Any) -> Dict[str, str]:
        """Show a shared item on the keyboard without saving it."""
        item = self._checked_item(item)
        with self.lock:
            if item["kind"] == "scene":
                self._apply_mode({"mode": "scene", "scene": "custom", "colors": item["colors"],
                                  "motion": item["motion"], "name": None})
            else:
                self._apply_mode({"mode": "layers", "layers": item["data"]["layers"], "name": item["name"]})
                if item["data"].get("buttons") is not None and self.profile.buttons is not None:
                    self._buttons = btn.ButtonFrame(self.profile.buttons).apply(item["data"]["buttons"])
                    self.strip_mode = {"mode": "static"}
            self._push_now()
        return {"kind": item["kind"], "name": item["name"]}

    def import_item(self, item: Any) -> Dict[str, str]:
        """Save a shared item as one of your own. A name that's taken gets a number."""
        item = self._checked_item(item)
        name = library.free_name(item["kind"], item["name"])
        if item["kind"] == "scene":
            library.write_scene(name, item["colors"], item["motion"])
        else:
            self.import_preset(name, dict(item["data"], name=name))
        return {"kind": item["kind"], "name": name}

    # ------------------------------------------------------------------ following the music (see music.py)
    def _open_music(self, device: Optional[str]):
        return self.music_opener(device) if self.music_opener is not None else audio.open_loopback(device)

    def _start_music(self, spec: Dict[str, Any]) -> None:
        """{"mode": "music", "style": "notes"}: the lights follow what the computer is playing.

        "style": "notes" (every key lights up when its own pitch sounds), "pulse" (the keyboard
                 beats with the music) or "eq" (the spectrum: bass on the left, treble on the right)
        "colors": ["blue", "magenta"]  they run across the keyboard, from the low keys to the high ones
        "sensitivity": 0..1  how easily a key lights up, or a beat counts (0.5 if left out)
        "device": "Speakers"  the sound output to listen to; leave out for the one Windows plays on
        """
        p = self.profile
        if p.light_guide is None:
            raise EngineError(f"{p.name} has no light guide")
        style = spec.get("style", "notes")
        if style not in music.STYLES:
            raise EngineError(f"unknown style {style!r}; choose from: {', '.join(music.STYLES)}")
        specs = list(spec.get("colors") or music.DEFAULT_COLOURS)
        music.palette(specs, 0)  # validates, before anything is opened or changed
        try:
            sensitivity = max(0.0, min(1.0, float(spec.get("sensitivity", 0.5))))
        except (TypeError, ValueError):
            raise EngineError("sensitivity is a number from 0 to 1") from None
        device = spec.get("device") or None
        if device is not None and not isinstance(device, str):
            raise EngineError("device is the name of a sound output")
        current, keyboard = self._music, (p.lowest_note, p.highest_note)
        if (current is None or current["device"] != device or current["keyboard"] != keyboard
                or not current["listener"].alive):
            listener = self._open_music(device)  # raises a friendly error where the sound can't be heard
            try:
                follower = music.Follower(listener.rate, *keyboard, style, specs, sensitivity)
            except ValueError:
                listener.close()
                raise
            self._stop_music()
            current = {"listener": listener, "follower": follower, "device": device, "keyboard": keyboard,
                       "last": None, "heard": None, "retry": 0.0}
        else:
            current["follower"].configure(style, specs, sensitivity)
        self._close_follow()
        self._gen = self._scene = self._song = None
        self._right_notes = None
        self._music = current
        self.mode = {"mode": "music", "style": style, "colors": specs, "sensitivity": sensitivity, "device": device}

    def _stop_music(self) -> None:
        current, self._music = self._music, None
        if current is not None:
            try:
                current["listener"].close()
            except Exception:
                pass  # the sound output went away: nothing left to close

    def _music_tick(self, now: float) -> List[ColorValue]:
        m = self._music
        dt = 0.0 if m["last"] is None else min(0.25, now - m["last"])
        m["last"] = now
        listener, follower = m["listener"], m["follower"]
        try:
            samples = listener.read()
        except Exception:
            samples = []
        if samples:
            follower.feed(samples)
            m["heard"] = now
        else:
            # A silent sound output delivers nothing at all: tell the analysis that time went by.
            if m["heard"] is None or now - m["heard"] > 0.1:
                follower.quiet(dt)
            # The output was unplugged or switched off: try to listen again every couple of seconds.
            if not listener.alive and now >= m["retry"]:
                m["retry"] = now + 2.0
                try:
                    fresh = self._open_music(m["device"])
                except ValueError:
                    fresh = None
                if fresh is not None and fresh.rate == listener.rate:
                    try:
                        listener.close()
                    except Exception:
                        pass
                    m["listener"] = fresh
                elif fresh is not None:
                    fresh.close()
        return follower.render(dt)

    def _music_info(self) -> Dict[str, Any]:
        if self._outputs is None:
            self._outputs = audio.outputs() if self.music_opener is None else []
        return {
            "available": self.music_opener is not None or audio.available(),
            "styles": [{"id": i, "name": name, "about": about} for i, (name, about) in music.STYLES.items()],
            "colours": [{"id": i, "name": name, "colors": specs, "hex": [hex_of(value(s)) for s in specs]}
                        for i, (name, specs) in music.COLOUR_SETS.items()],
            "outputs": self._outputs,
        }

    def _scene_tick(self, now: float) -> List[ColorValue]:
        s = self._scene
        dt = 0.0 if s["last"] is None else min(0.2, now - s["last"])
        s["last"] = now
        s["t"] += dt * s["speed"]
        s["obj"].update(s["t"], dt * s["speed"])
        keys, s["buttons"] = scenes.render(s["obj"], self.profile, s["brightness"])
        return keys

    def _build_static(self, spec: Dict[str, Any]) -> Frame:
        f = Frame(self.profile)
        m = spec.get("mode")
        if m == "off":
            pass
        elif m == "solid":
            f.fill(value(spec.get("color", "white")))
        elif m == "gradient":
            stops = [value(c) for c in (spec.get("colors") or ["red", "blue"])]
            f.gradient(f.select(spec.get("keys") or "all"), stops)
        elif m == "scale":
            f.scale(
                f.select(spec.get("keys") or "all"),
                notes.pitch_class(spec.get("root", "C")),
                self._scale_intervals(spec),
                value(spec.get("color", "white:1")),
                value(spec["root_color"]) if spec.get("root_color") else None,
                value(spec["other"]) if spec.get("other") else None,
            )
        elif m == "piano":
            f.paint(f.select("white"), value(spec.get("white", "white:0")))
            f.paint(f.select("black"), value(spec.get("black", "blue")))
        elif m == "layers":
            f.apply_preset({"layers": [self._normalise_layer(layer) for layer in spec.get("layers") or []]})
        elif m == "custom":
            for i, v in enumerate((spec.get("keys") or [])[: len(f.keys)]):
                f.keys[i] = colors.OFF if v in (None, "") else value(v)
        elif m == "preset":
            f.apply_preset(library.read_preset(spec.get("name", "")))
        else:
            raise EngineError(f"{m!r} is not a static mode")
        return f

    @staticmethod
    def _scale_intervals(spec: Dict[str, Any]):
        """The notes of a "scale" mode: a scale, or with "chord" the notes of a chord."""
        if spec.get("chord"):
            return notes.chord(spec["chord"])
        return notes.scale(spec.get("scale", "major"))

    @staticmethod
    def _normalise_layer(layer: Dict[str, Any]) -> Dict[str, Any]:
        """Let layers use the same words as everything else (on, dim...)."""
        out = dict(layer)
        for k in ("fill", "color", "root", "other"):
            if k in out and out[k] is not None:
                out[k] = colors.describe(value(out[k]))
        if "gradient" in out:
            out["gradient"] = [colors.describe(value(c)) for c in out["gradient"]]
        return out

    def _apply_preset_buttons(self, spec: Dict[str, Any]) -> None:
        data = library.read_preset(spec.get("name", ""))
        if "buttons" in data and self.profile.buttons:
            self._buttons = btn.ButtonFrame(self.profile.buttons).apply(data["buttons"])
            self.strip_mode = {"mode": "static"}
            self._save_buttons()

    # ------------------------------------------------------------------ play-along
    def _open_follow(self, spec: Dict[str, Any], base: List[ColorValue]) -> Dict[str, Any]:
        mido = midi.load_mido()
        name = midi.pick_port(spec.get("port") or None)
        try:
            port = mido.open_input(name)
        except Exception as e:
            raise EngineError(f"could not open MIDI port {name!r}: {e}") from e
        return {
            "port": port, "name": name, "base": list(base), "lit": {},
            "sustained": set(), "pedal": False,
            "color": value(spec.get("color", "white")),
            "velocity": bool(spec.get("velocity")),
            "sustain": bool(spec.get("sustain")),
            "shift": int(spec.get("shift") or 0),
        }

    def _close_follow(self) -> None:
        if self._follow:
            try:
                self._follow["port"].close()
            except Exception:
                pass
            self._follow = None

    def _follow_tick(self, now: float) -> List[ColorValue]:
        f = self._follow
        lowest, count = self.profile.lowest_note, self.profile.key_count
        for msg in f["port"].iter_pending():
            if msg.type in ("note_on", "note_off"):
                i = msg.note - f["shift"] - lowest
                if not 0 <= i < count:
                    continue
                if msg.type == "note_on" and msg.velocity > 0:
                    f["sustained"].discard(i)
                    f["lit"][i] = colors.make(midi.velocity_hue(msg.velocity)) if f["velocity"] else f["color"]
                    self._meter = (msg.velocity, now)
                elif f["sustain"] and f["pedal"]:
                    f["sustained"].add(i)
                else:
                    f["lit"].pop(i, None)
            elif msg.type == "control_change" and msg.control == 64 and f["sustain"]:
                f["pedal"] = msg.value >= 64
                if not f["pedal"]:
                    for i in f["sustained"]:
                        f["lit"].pop(i, None)
                    f["sustained"].clear()
        keys = list(f["base"])
        for i, c in f["lit"].items():
            keys[i] = c
        return keys

    # ------------------------------------------------------------------ "light up what I play"
    def set_play(self, spec: Dict[str, Any]) -> None:
        """Turn the play-along overlay on/off and choose how pressed keys light up
        (style: plain, velocity, ripple or trail; color). It lies on top of any mode."""
        with self.lock:
            style = spec.get("style")
            if style is None and "velocity" in spec:  # older callers: velocity true/false
                style = "velocity" if spec["velocity"] else ("plain" if self.play["style"] == "velocity" else None)
            if style is not None and style not in PLAY_STYLES:
                raise EngineError(f"unknown style {style!r}; choose from: {', '.join(PLAY_STYLES)}")
            if "color" in spec:
                value(spec["color"])  # validate before anything is changed
                self.play["color"] = spec["color"]
            if "port" in spec:
                self.play["port"] = spec["port"]
            if style is not None:
                self.play["style"] = style
                self.play["velocity"] = style == "velocity"
            enabled = bool(spec.get("enabled", self.play["enabled"]))
            if enabled:
                if self._play is None or "port" in spec:
                    self._close_play()
                    self._play = self._open_play()  # raises a friendly error if MIDI isn't available
            elif self._song is None:
                self._close_play()
            self.play["enabled"] = enabled
            self.play_error = None
            self._dirty = True
            self._push_now()

    def _open_play(self) -> Dict[str, Any]:
        if self.play_opener is not None:
            return self.play_opener()
        mido = midi.load_mido()
        name = midi.pick_port(self.play.get("port") or None)
        try:
            port = mido.open_input(name)
        except Exception as e:
            raise EngineError(f"could not open the keyboard's MIDI input {name!r}: {e}") from e
        return {"port": port, "name": name, "lit": {}, "sustained": set(), "pedal": False}

    def _try_open_play(self) -> None:
        try:
            self._play = self._open_play()
            self.play_error = None
        except ValueError as e:
            self._play = None
            self.play_error = str(e)

    def _close_play(self) -> None:
        if self._play:
            try:
                self._play["port"].close()
            except Exception:
                pass
            self._play = None

    def _play_tick(self, keys: List[ColorValue], now: float) -> List[ColorValue]:
        p = self._play
        lowest, count = self.profile.lowest_note, self.profile.key_count
        try:
            messages = list(p["port"].iter_pending())
        except Exception as e:  # MIDI device went away
            self._close_play()
            self.play_error = f"Lost the MIDI input: {e}"
            return keys
        # A song marks keys its own way: no ripples or trails, whatever "Light up what I play" is set to.
        style = self.play.get("style", "plain") if self._song is None else "plain"
        colour = value(self.play.get("color") or "white")
        ripples: List[tuple] = p.setdefault("ripples", [])   # (key, started, colour)
        fading: Dict[int, tuple] = p.setdefault("fading", {})  # key -> (released, colour)

        def release(i: int) -> None:
            was = p["lit"].pop(i, None)
            if was is not None and style == "trail" and self._song is None:
                fading[i] = (now, was)

        for msg in messages:
            if msg.type in ("note_on", "note_off"):
                i = msg.note - lowest
                if not 0 <= i < count:
                    continue
                if msg.type == "note_on" and msg.velocity > 0:
                    p["sustained"].discard(i)
                    fading.pop(i, None)
                    verdict = self._judge(msg.note)
                    if verdict is not None:  # practising: right or wrong, whatever the style
                        p["lit"][i] = RIGHT if verdict else WRONG
                    else:
                        p["lit"][i] = colors.make(midi.velocity_hue(msg.velocity)) if style == "velocity" else colour
                    if style == "ripple" and verdict is None:
                        ripples.append((i, now, colour))
                    self._meter = (msg.velocity, now)
                elif p["pedal"] and self._song is None:  # in a song, a held key would hide the next note
                    p["sustained"].add(i)
                else:
                    release(i)
            elif msg.type == "control_change" and msg.control == 64:
                p["pedal"] = msg.value >= 64
                if not p["pedal"]:
                    for i in p["sustained"]:
                        release(i)
                    p["sustained"].clear()
        ripples[:] = [r for r in ripples if now - r[1] < RIPPLE_LIFE]
        for i in [i for i, (t0, _c) in fading.items() if now - t0 >= TRAIL_LIFE]:
            del fading[i]
        if not (p["lit"] or ripples or fading):
            return keys
        keys = list(keys)
        for i, (t0, c) in fading.items():
            keys[i] = colors.fade(c, 1.0 - (now - t0) / TRAIL_LIFE)
        for origin, t0, c in ripples:  # two fronts run outwards, each with a dimmer key behind it
            age = now - t0
            reach, strength = age * RIPPLE_SPEED, 1.0 - age / RIPPLE_LIFE
            for side in (-1, 1):
                head = round(origin + side * reach)
                for j, k in ((head, strength), (head - side, strength * 0.5)):
                    if 0 <= j < count and j != origin and (j - origin) * side > 0:
                        keys[j] = colors.fade(c, k)
        for i, c in p["lit"].items():
            keys[i] = c
        return keys

    def _judge(self, note: int) -> Optional[bool]:
        """Practising: is this pressed note right (True) or wrong (False)? None if nothing is checked."""
        if self._song is not None:
            return self._song["player"].press(note)
        if self._right_notes is not None:
            return note % 12 in self._right_notes
        return None

    # ------------------------------------------------------------------ practising a song (see song.py)
    def _start_song(self, spec: Dict[str, Any]) -> None:
        """{"mode": "song", "name": "ode-to-joy"}: the lights show the next notes of the song.

        "wait": true   wait until the notes are played (the default); false plays at tempo
        "speed": 0.5   at tempo: half as fast as written
        "hand": "both", "left" or "right"
        "parts": [0, 2]  only these tracks of the file (see info()["songs"]); leave out for all
        "next": True   also light the notes that come after these, dim (off unless asked for: with only
                       three steps of brightness, "now" and "next" are easy to mix up on the keys)
        "split": 60    where the left hand ends, for songs that don't have a track per hand
        "left", "right": the colour of each hand
        """
        name = str(spec.get("name") or "")
        loaded = library.read_song(name)
        p = self.profile
        hand = spec.get("hand") or "both"
        if hand not in song.HANDS:
            raise EngineError(f"unknown hand {hand!r}; choose from: {', '.join(song.HANDS)}")
        parts = spec.get("parts")
        if parts is not None:
            known = range(len(loaded.parts))
            if not isinstance(parts, list) or not parts or not all(type(i) is int and i in known for i in parts):
                raise EngineError("choose at least one of the song's tracks")
        split = spec.get("split", song.MIDDLE_C)
        if not isinstance(split, (int, str)):
            raise EngineError(f"{split!r} is not a note the hands can be split at")
        split = notes.to_midi(split)  # 60 or "C4"
        if not 0 <= split <= 127:
            raise EngineError(f"{split} is not a note the hands can be split at")
        low, high = SONG_SPEED
        speed = max(low, min(high, float(spec.get("speed") or 1.0)))
        left, right = spec.get("left") or "blue", spec.get("right") or "orange"
        colours = (value(left), value(right))
        wait = bool(spec.get("wait", True))
        ahead = bool(spec.get("next", False))
        current, keyboard = self._song, (p.lowest_note, p.highest_note)
        # The same song again (another hand, another speed): carry on where it is.
        if current is None or current["song"] is not loaded or current["name"] != name or current["keyboard"] != keyboard:
            current = {"name": name, "song": loaded, "keyboard": keyboard, "last": None, "touched": {},
                       "player": song.Player(loaded, *keyboard)}
        player = current["player"]
        player.configure(parts, hand, split, wait, speed, colours, ahead)
        self._close_follow()
        self._gen = self._scene = None
        self._right_notes = None
        self._song = current
        if self._play is None:  # a song always hears the keyboard, also with "Light up what I play" off
            try:
                self._play = self._open_play()
            except Exception:  # also a computer with no MIDI at all, where the MIDI library itself gives up
                pass  # no keyboard to hear: the keys of the page's drawing still play it (state()["song"]["hears"])
        self.mode = {"mode": "song", "name": name, "title": loaded.title, "wait": wait, "speed": speed, "hand": hand,
                     "split": split, "parts": player.parts, "left": left, "right": right, "next": ahead}

    def _song_tick(self, now: float) -> List[ColorValue]:
        s = self._song
        dt = 0.0 if s["last"] is None else min(0.25, now - s["last"])
        s["last"] = now
        s["player"].advance(dt)
        # Dimmed lights have fewer steps of brightness left to tell "now" from "next".
        keys = s["player"].render(_LEVEL_CAP[self._level()] + 1)
        for i, c in s["touched"].items():
            keys[i] = c
        return keys

    def _playing_song(self) -> Dict[str, Any]:
        if self._song is None:
            raise EngineError("no song is playing")
        return self._song

    def song_notes(self) -> Dict[str, Any]:
        """The notes of the song that is practised, for the page's falling notes:
        {"roll": the state()["song"]["roll"] they belong to, "notes": [[pitch, start, end, hand], ...]}
        with hand 0 for the left and 1 for the right one. Nothing is playing: no notes."""
        with self.lock:
            if self._song is None:
                return {"roll": None, "notes": []}
            player = self._song["player"]
            return {"roll": player.built, "notes": player.roll()}

    def song_control(self, spec: Dict[str, Any]) -> None:
        """{"action": "restart"}, "pause", "play", {"action": "seek", "position": seconds},
        or "stop": leave Play, back to what was showing before it (also from {"mode": "play"}, without a song)."""
        with self.lock:
            action = spec.get("action")
            if action == "stop" and self.mode.get("mode") in PLAY_MODES:
                before = self._before_play if self._before_play is not None else self.last_static
                if before.get("mode") == "follow":
                    before = self.last_static
                try:
                    self._apply_mode(before)
                except ValueError:  # that look was deleted in the meantime
                    self._apply_mode({"mode": "off"})
                self._push_now()
                return
            player = self._playing_song()["player"]
            if action == "restart":
                player.restart()
            elif action == "pause":
                player.pause()
            elif action == "play":
                player.play()
            elif action == "seek":
                player.seek(max(0.0, min(player.song.duration, float(spec.get("position") or 0))))
            else:
                raise EngineError(f"unknown action {action!r}")
            self._push_now()

    def song_key(self, note: int, down: bool) -> None:
        """A key played on the page's drawing instead of on the keyboard (to try a song without one)."""
        with self.lock:
            s = self._playing_song()
            i = int(note) - self.profile.lowest_note
            if not 0 <= i < self.profile.key_count:
                raise EngineError("the keyboard has no such key")
            if down:
                verdict = s["player"].press(int(note))
                plain = value(self.play.get("color") or "white")
                s["touched"][i] = plain if verdict is None else RIGHT if verdict else WRONG
            else:
                s["touched"].pop(i, None)
            self._push_now()

    def import_song(self, filename: str, data: Any) -> str:
        """Keep a MIDI file (its bytes as base64) as one of your songs. Returns the song's name."""
        if not isinstance(data, str) or len(data) > library.MAX_SONG_BYTES * 4 // 3 + 4:
            raise EngineError(song.NOT_MIDI if not isinstance(data, str) else "that file is too big for a song")
        try:
            raw = base64.b64decode(data, validate=True)
        except ValueError as e:
            raise EngineError(song.NOT_MIDI) from e
        name = library.song_name(filename)
        library.write_song(name, raw)
        return name

    def delete_song(self, name: str) -> Dict[str, str]:
        """Delete one of your songs. Returns what import_song needs to bring it back."""
        with self.lock:
            raw = library.delete_song(name)
            if self._song is not None and self._song["name"] == name:  # it was playing: back to the look before it
                self.song_control({"action": "stop"})
        return {"name": name, "data": base64.b64encode(raw).decode("ascii")}

    def _songs_info(self) -> List[Dict[str, Any]]:
        p = self.profile
        low, high = (p.lowest_note, p.highest_note) if p.light_guide else (21, 108)
        left, right = colors.make("blue"), colors.make("orange")
        out = []
        for entry in library.list_songs():
            loaded = library.read_song(entry["name"])
            spread = loaded.spread(self.PREVIEW_LEDS, low, high)
            most = max(a + b for a, b in spread) or 1
            # where on the keyboard the song is played, and by which hand
            swatch = [colors.OFF if not a + b else colors.fade(left if a > b else right, max(0.34, (a + b) / most))
                      for a, b in spread]
            out.append({"name": entry["name"], "title": loaded.title, "source": entry["source"],
                        "duration": round(loaded.duration, 1), "notes": len(loaded.notes), "hands": loaded.hands_by,
                        "parts": [{"name": part.name, "notes": part.notes} for part in loaded.parts],
                        "swatch": self._preview(swatch, p.light_guide.encoding if p.light_guide else None)})
        return out

    # ------------------------------------------------------------------ buttons
    def set_buttons(self, spec: Dict[str, Any]) -> None:
        with self.lock:
            section = self.profile.require_buttons()
            frame = self._buttons or btn.ButtonFrame(section)
            if spec.get("reset"):
                frame = btn.ButtonFrame(section)
                self.strip_mode = {"mode": "static"}
            if spec.get("base") is not None:
                frame = btn.ButtonFrame(section, value(spec["base"]))
            for name, v in (spec.get("assign") or {}).items():
                frame.set(name, value(v))
            self._buttons = frame
            if spec.get("strip"):
                self._set_strip(spec["strip"])
            self._save_buttons()
            self._push_now()

    def _set_strip(self, s: Dict[str, Any]) -> None:
        mode = s.get("mode", "off")
        if mode not in STRIP_MODES:
            raise EngineError(f"unknown strip mode {mode!r}; choose from: {', '.join(STRIP_MODES)}")
        if not self.profile.buttons.strip:
            raise EngineError(f"{self.profile.name} has no touch strip")
        f = self._buttons
        if mode in ("mirror", "meter"):
            self.strip_mode = dict(s)
            return
        if mode == "off":
            f.strip([colors.OFF])
        elif mode == "solid":
            f.strip([value(s.get("color", "white"))])
        elif mode == "gradient":
            f.strip([value(c) for c in (s.get("colors") or ["blue", "orange"])])
        elif mode == "rainbow":
            f.strip([colors.make(h) for h in colors.RAINBOW])
        elif mode == "bar":
            f.strip_bar(float(s.get("percent", 50)) / 100, value(s.get("color", "green")))
        self.strip_mode = {"mode": "static", "last": mode}

    def _save_buttons(self) -> None:
        if self._buttons is not None and not self.dry_run:
            btn.save_state(self.profile, self._buttons)

    def _compose_buttons(self, keys: List[ColorValue], now: float) -> Optional[List[ColorValue]]:
        if self._buttons is None:
            return None
        if self._scene is not None and self._scene.get("buttons") is not None:
            return list(self._scene["buttons"])
        values = list(self._buttons.values)
        strip = self.profile.buttons.strip
        mode = self.strip_mode.get("mode")
        if strip and mode == "mirror" and keys:
            n = len(keys)
            for k, slot in enumerate(strip):
                values[slot] = keys[min(n - 1, int((k + 0.5) * n / len(strip)))]
        elif strip and mode == "meter":
            velocity, t = self._meter
            level = velocity * max(0.0, 1.0 - (now - t) / 1.2)
            lit = round(level / 127 * len(strip))
            ramp = colors.gradient([colors.make(c) for c in ("green", "yellow", "red")], len(strip))
            for k, slot in enumerate(strip):
                values[slot] = ramp[k] if k < lit else colors.OFF
        return values

    # ------------------------------------------------------------------ misc actions
    def set_hold(self, hold: bool) -> None:
        with self.lock:
            self.hold = bool(hold)
            self._dirty = True

    # ------------------------------------------------------------------ shortcuts on the keyboard's buttons
    def set_shortcuts(self, enabled: bool) -> None:
        with self.lock:
            self.shortcuts_on = bool(enabled)
            self._dirty = True

    def _poll_shortcuts(self) -> None:
        """Read the keyboard's button presses and do what they are bound to."""
        if self._shortcuts is None or not self.shortcuts_on or self.dev is None:
            return
        for report in self.dev.read_reports():
            for action in self._shortcuts.feed(report):
                try:
                    self.do_action(action)
                except ValueError:
                    pass  # e.g. play-along without MIDI: a button press shouldn't raise

    def scene_order(self) -> List[Dict[str, Any]]:
        """Every scene as a mode spec, in the order the page shows them: built-in, then yours."""
        order = [{"mode": "scene", "scene": sid} for sid in scenes.SCENES if sid != "custom"]
        order += [{"mode": "scene", "scene": "custom", "colors": c["colors"], "motion": c["motion"], "name": c["name"]}
                  for c in list_custom_scenes()]
        return order

    def do_action(self, action: str) -> None:
        with self.lock:
            if action in ("next_scene", "previous_scene"):
                order = self.scene_order()
                now = (self.mode.get("scene"), self.mode.get("name")) if self.mode.get("mode") == "scene" else None
                at = next((i for i, s in enumerate(order) if (s["scene"], s.get("name")) == now), None)
                step = 1 if action == "next_scene" else -1
                spec = dict(order[0 if at is None else (at + step) % len(order)])
                if self.mode.get("mode") == "scene":
                    spec["speed"] = self.mode.get("speed", 1.0)
                self.set_mode(spec)
            elif action in ("brighter", "dimmer"):
                levels = list(scenes.BRIGHTNESS)
                at = levels.index(self.brightness) + (1 if action == "brighter" else -1)
                self.set_brightness(levels[max(0, min(len(levels) - 1, at))])
            elif action == "lights_off":
                self.all_off()
            elif action == "toggle_play":
                self.set_play({"enabled": not (self.play["enabled"] and self._play is not None)})
            else:
                raise EngineError(f"unknown action {action!r}")

    def all_off(self) -> None:
        with self.lock:
            self._apply_mode({"mode": "off"})
            if self.profile.buttons:
                self._buttons = btn.ButtonFrame(self.profile.buttons)
                self.strip_mode = {"mode": "static"}
                self._save_buttons()
            self._push_now()

    def save_preset(self, name: str) -> str:
        library.check_name(name, "look")
        with self.lock:
            data: Dict[str, Any] = {"name": name, "layers": [{"fill": "off"}]}
            keys, low = self.keys, self.profile.lowest_note
            i = 0
            while i < len(keys):
                j = i
                while j + 1 < len(keys) and keys[j + 1] == keys[i]:
                    j += 1
                if not colors.is_off(keys[i]):
                    sel = notes.name(low + i) if i == j else f"{notes.name(low + i)}-{notes.name(low + j)}"
                    data["layers"].append({"keys": sel, "color": colors.describe(keys[i])})
                i = j + 1
            if self._buttons is not None:
                section = self.profile.buttons
                current = self._compose_buttons(keys, time.monotonic()) or []
                assigned = {}
                for slot, v in enumerate(current):
                    if not colors.is_off(v):
                        label = section.name_of(slot)
                        assigned[label if not label.startswith("slot_") else str(slot)] = colors.describe(v)
                data["buttons"] = assigned
        return library.write_preset(name, data)

    # ------------------------------------------------------------------ loop
    def _loop(self) -> None:
        while not self._stop.is_set():
            start = time.monotonic()
            interval = self.step(start)
            self._stop.wait(max(0.0, interval - (time.monotonic() - start)))

    def step(self, start: float) -> float:
        """One round of the engine; returns how many seconds until the next one is due.
        Runs on the background thread, or is called by the web page's timer."""
        with self.lock:
            if self.dev is None and not self.dry_run and start - self._last_attempt >= RECONNECT_INTERVAL:
                self._last_attempt = start
                self.connect()  # keyboard unplugged or switched off: keep trying
            try:
                self._automation(start)
                self._tick(start)
                self._poll_shortcuts()
            except (DeviceError, OSError) as e:
                self.error = f"Lost the device: {e}"
                try:
                    self.dev.close()
                except Exception:
                    pass
                self.dev = None
            except Exception as e:  # a broken mode must not kill the engine
                self.error = f"{type(e).__name__}: {e}"
                self._close_follow()
                self._gen = None
                self._scene = self._song = None
                self.mode = {"mode": "off"}
                self._static_keys = [colors.OFF] * self.profile.key_count
            if self._dirty and start - self._last_save >= 1.0:
                self._last_save = start
                self._save_settings()
            if self._play is not None or self._follow is not None:
                return 1.0 / 120  # react to playing right away
            if self._song is not None:
                return 1.0 / SONG_FPS
            if self._scene is not None:
                return 1.0 / SCENE_FPS
            if self._music is not None:
                return 1.0 / MUSIC_FPS
            if self._gen is not None:
                return 1.0 / self._fps
            if self.strip_mode.get("mode") in ("mirror", "meter"):
                return 1.0 / 30
            return 0.1

    def _base_keys(self, now: float) -> List[ColorValue]:
        """The current mode's key colours. Scenes and animations render at their own
        frame rate even when the loop runs faster for play-along."""
        if self._song is not None:
            return self._song_tick(now)
        if self._music is not None:
            if self._base_cache is None or now - self._base_t >= 1.0 / MUSIC_FPS:
                self._base_cache = self._music_tick(now)
                self._base_t = now
            return self._base_cache
        if self._scene is not None or self._gen is not None:
            fps = SCENE_FPS if self._scene is not None else self._fps
            if self._base_cache is None or now - self._base_t >= 1.0 / fps:
                self._base_cache = self._scene_tick(now) if self._scene is not None else next(self._gen)
                self._base_t = now
            return self._base_cache
        if self._follow is not None:
            return self._follow_tick(now)
        return self._static_keys

    def _tick(self, now: float) -> None:
        if self._play is not None and self._song is None and not self.play["enabled"]:
            self._close_play()  # it was only open for a song, and that is over
        if self._music is not None and self.mode.get("mode") != "music":
            self._stop_music()  # something else is showing: stop listening to the computer's sound
        base = self._base_keys(now)
        self.keys = self._play_tick(base, now) if self._play is not None else list(base)
        buttons = self._compose_buttons(self.keys, now)
        if self.dev is None:
            return
        # self.keys stays as designed (that's what a saved look records); the LEDs get it dimmed.
        keys = self._shown(self.keys)
        if buttons is not None:
            buttons = self._shown(buttons)
        due = self.hold and now - self._last_write >= HOLD_INTERVAL
        if self.profile.light_guide and (keys != self._sent_keys or due):
            self.dev.write_keys(keys)
            self._sent_keys = keys
        if buttons is not None and (buttons != self._sent_buttons or due):
            self.dev.write_buttons(buttons)
            self._sent_buttons = buttons
        if due:
            self._last_write = now

    # ------------------------------------------------------------------ live tile previews
    PREVIEW_LEDS = ScenePreviews.LEDS

    def previews(self, only=None) -> Dict[str, List[str]]:
        """One animation frame for every scene tile, or just for the ones in `only` (see previews.py)."""
        return self._previews.frames(self.profile, only)

    # ------------------------------------------------------------------ views for the UI
    def _panel_info(self) -> Optional[Dict[str, Any]]:
        """The profile's panel drawing, with every LED name resolved to its slot."""
        panel, section = self.profile.panel, self.profile.buttons
        if not panel or not section:
            return None
        labels = panel.get("labels", {})

        def item(name: str) -> Dict[str, Any]:
            if name.startswith("#"):
                return {"label": labels.get(name[1:], name[1:].replace("_", " ").upper()), "slot": None}
            slot = section.leds[name]
            return {"name": name, "slot": slot, "kind": section.kind(slot),
                    "label": labels.get(name, name.replace("_", " ").upper())}

        def resolve(block: Dict[str, Any]) -> Dict[str, Any]:
            b = dict(block)
            if b.get("type") == "buttons":
                b["rows"] = [[item(n) for n in row] for row in block.get("rows", [])]
            elif b.get("type") == "encoder":
                for d in ("up", "down", "left", "right"):
                    if d in block:
                        b[d] = item(block[d])
            return b

        return {
            "columns": [[resolve(block) for block in column] for column in panel.get("columns", [])],
            "side": [resolve(block) for block in panel.get("side", [])],
            "note": panel.get("note", ""),
        }

    def _preset_swatch(self, name: str) -> List[str]:
        """The look's real key colours, sampled down to a tile-sized row of LEDs."""
        try:
            keys = self._build_static({"mode": "preset", "name": name}).keys
        except Exception:
            return []
        n = self.PREVIEW_LEDS
        picks = [keys[int((k + 0.5) * len(keys) / n)] for k in range(n)] if keys else []
        return self._preview(picks, self.profile.light_guide.encoding if self.profile.light_guide else None)

    @staticmethod
    def _preview(values, encoding, white_only=frozenset()) -> List[str]:
        """Hex colours as the device will actually show them.

        Palette devices snap RGB to the palette, and white-only LEDs (single-colour
        buttons) show just the brightness, in white, whatever colour was sent.
        """
        out = []
        for slot, v in enumerate(values):
            if encoding is not None and encoding.name == "palette":
                v = colors.to_palette(v)
            if slot in white_only:
                hue, level = colors.split(colors.to_palette(v))
                v = colors.OFF if hue is None else colors.make("white", min(level, 2))
            out.append(hex_of(v))
        return out

    def _white_only_slots(self) -> frozenset:
        b = self.profile.buttons
        if b is None or b.color_slots is None:
            return frozenset()
        return frozenset(range(b.size)) - b.color_slots

    def design(self) -> Dict[str, List[str]]:
        """What is showing, as colour names and as designed: not snapped to what the page can
        draw and not dimmed by the brightness. The painter starts from this."""
        with self.lock:
            buttons = self._compose_buttons(self.keys, time.monotonic()) or []
            return {"keys": [colors.describe(v) for v in self.keys], "buttons": [colors.describe(v) for v in buttons]}

    def state(self) -> Dict[str, Any]:
        with self.lock:
            buttons = self._compose_buttons(self.keys, time.monotonic()) or []
            mode = {k: v for k, v in self.mode.items() if k != "keys"}
            p = self.profile
            key_enc = p.light_guide.encoding if p.light_guide else None
            btn_enc = p.buttons.encoding if p.buttons else None
            return {
                "connected": self.dev is not None,
                "dry_run": self.dry_run,
                "error": self.error,
                "profile": self.profile.key,
                "mode": mode,
                "follow_port": self._follow["name"] if self._follow else None,
                # (a song opens the MIDI input for itself: that doesn't switch "Light up what I play" on)
                "play": {"enabled": bool(self.play["enabled"]) and self._play is not None,
                         "style": self.play.get("style", "plain"),
                         "color": self.play.get("color") or "white", "velocity": bool(self.play.get("velocity")),
                         "port": self._play["name"] if self._play else None, "error": self.play_error},
                "hold": self.hold,
                "shortcuts": {"available": self._shortcuts is not None, "enabled": self.shortcuts_on},
                "brightness": self.brightness,
                "strip": self.strip_mode,
                "song": dict(self._song["player"].state(), name=self._song["name"],
                             hears=self._play is not None) if self._song else None,
                # following the music: what is listened to, and how loud it is right now (0 = silence)
                "music": {"output": self._music["listener"].name,
                          "level": round(self._music["follower"].analyser.loudness, 2)} if self._music else None,
                "auto": {
                    "sleep_left": None if self._sleep_at is None else max(0, round(self._sleep_at - time.monotonic())),
                    "lock_off": self.auto["lock_off"], "lock_supported": self.lock_probe is not None,
                    "locked": self._blank, "quiet": dict(self.auto["quiet"], active=self._quiet),
                    "shuffle": dict(self.auto["shuffle"]),
                },
                "keys": self._preview(self._shown(self.keys), key_enc),
                "buttons": self._preview(self._shown(buttons), btn_enc, self._white_only_slots()),
            }

    def info(self) -> Dict[str, Any]:
        with self.lock:
            p = self.profile
            keys = None
            if p.light_guide:
                rng = range(p.lowest_note, p.highest_note + 1)
                keys = {
                    "count": p.key_count,
                    "lowest": p.lowest_note,
                    "names": [notes.name(n) for n in rng],
                    "black": [notes.is_black(n) for n in rng],
                    "encoding": p.light_guide.encoding.name,
                }
            buttons = None
            if p.buttons:
                b = p.buttons
                strip = set(b.strip)
                buttons = {
                    "leds": [{"name": n, "slot": s, "kind": b.kind(s)}
                             for n, s in sorted(b.leds.items(), key=lambda kv: kv[1]) if s not in strip],
                    "groups": [g for g in b.groups if g not in ("everything", "colour", "rgb")],
                    "strip": list(b.strip),
                }
            palette = []
            for hue in colors.HUES:
                levels = []
                for lv, label in ((2, "2"), (1, "1"), (0, "0"), (3, "pastel")):
                    spec = f"{hue}:{label}"
                    levels.append({"spec": spec, "hex": hex_of(colors.make(hue, lv))})
                palette.append({"hue": hue, "levels": levels})
            from . import __version__

            return {
                "version": __version__,
                "profile": {"key": p.key, "name": p.name, "status": p.status, "usb": p.usb_id},
                "requested": self.requested.key if self.requested else "auto",
                "profiles": [{"key": q.key, "name": q.name, "status": q.status} for q in self.registry],
                "keys": keys,
                "buttons": buttons,
                "panel": self._panel_info(),
                "palette": palette,
                "scales": list(notes.SCALES),
                "chords": list(notes.CHORDS),
                "roots": list(notes.NAMES),
                "effects": sorted(EFFECTS),
                "scenes": [{"id": s.id, "name": s.name, "description": s.description, "swatch": list(s.swatch)}
                           for s in scenes.SCENES.values()],
                "brightness": list(scenes.BRIGHTNESS),
                "motions": list(scenes.Custom.MOTIONS),
                "play_styles": list(PLAY_STYLES),
                "shortcuts": self._shortcuts.describe() if self._shortcuts else [],
                "custom_scenes": list_custom_scenes(),
                "custom_palette": [{"spec": h, "hex": hex_of(colors.make(h, 2))} for h in colors.HUES],
                "strip_modes": list(STRIP_MODES),
                "presets": [dict(pr, swatch=self._preset_swatch(pr["name"])) for pr in list_presets()],
                "songs": self._songs_info(),
                "music": self._music_info(),
                "song_speed": list(SONG_SPEED),
                "midi_ports": midi.input_names(),
            }
