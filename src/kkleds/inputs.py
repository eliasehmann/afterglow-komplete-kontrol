"""Buttons pressed on the keyboard itself, so it can control Afterglow.

The keyboard reports its buttons over the same HID connection the lights use.
Which bit of that report belongs to which button isn't documented, so it is
learned once per model with `kkleds input-probe`: you press each button and
the command writes the map to ~/.kkleds/inputs/<model>.json. A profile can also
ship a map in its "inputs" section:

    "inputs": {"report": "0x01", "buttons": {"shift": [1, 0], "preset_up": [2, 3]}}

([byte in the report, bit in that byte]; byte 0 is the report ID.)

Without a map nothing is read and nothing happens: the feature is simply off.
Shortcuts are a modifier held down plus a button, so the buttons keep their
normal jobs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

USER_DIR = Path.home() / ".kkleds" / "inputs"

ACTIONS = {
    "next_scene": "Next scene",
    "previous_scene": "Previous scene",
    "brighter": "Brighter",
    "dimmer": "Dimmer",
    "lights_off": "Lights off",
    "toggle_play": "Light up what I play: on / off",
}
DEFAULT_MODIFIER = "shift"
DEFAULT_BINDINGS = {
    "preset_right": "next_scene",
    "preset_left": "previous_scene",
    "preset_up": "brighter",
    "preset_down": "dimmer",
    "stop": "lights_off",
    "play": "toggle_play",
}


class InputMap:
    """Which bit of the keyboard's input report is which button."""

    def __init__(self, report: Optional[int] = None, buttons: Optional[Dict[str, Tuple[int, int]]] = None):
        self.report = report
        self.buttons: Dict[str, Tuple[int, int]] = dict(buttons or {})

    @classmethod
    def from_json(cls, data: Any) -> "InputMap":
        if not isinstance(data, dict):
            raise ValueError("an input map must be an object")
        report = data.get("report")
        if isinstance(report, str):
            report = int(report, 0)
        buttons = {}
        for name, where in (data.get("buttons") or {}).items():
            byte, bit = (int(x) for x in where)
            if byte < 0 or not 0 <= bit <= 7:
                raise ValueError(f"bad position for {name!r}: {where!r}")
            buttons[str(name)] = (byte, bit)
        return cls(report, buttons)

    def to_json(self) -> Dict[str, Any]:
        return {"report": None if self.report is None else f"0x{self.report:02X}",
                "buttons": {name: list(where) for name, where in sorted(self.buttons.items(), key=lambda kv: kv[1])}}

    def pressed(self, report: Sequence[int]) -> FrozenSet[str]:
        """The buttons held down according to one input report."""
        return frozenset(name for name, (byte, bit) in self.buttons.items()
                         if byte < len(report) and report[byte] >> bit & 1)


def user_file(profile) -> Path:
    return USER_DIR / f"{profile.key}.json"


def load_for(profile) -> Optional[InputMap]:
    """The input map of a keyboard: yours from `kkleds input-probe` if there is one, else the profile's."""
    for source in (user_file(profile), None):
        try:
            data = json.loads(source.read_text(encoding="utf-8")) if source else getattr(profile, "inputs", None)
            if data:
                found = InputMap.from_json(data)
                if found.buttons:
                    return found
        except (OSError, ValueError, TypeError):
            continue
    return None


def save_for(profile, found: InputMap) -> Path:
    path = user_file(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found.to_json(), indent=2) + "\n", encoding="utf-8")
    return path


def changed_bits(before: Sequence[int], after: Sequence[int]) -> List[Tuple[int, int, bool]]:
    """(byte, bit, is now set) for every bit that differs. Byte 0 (the report ID) is skipped."""
    out = []
    for i in range(1, min(len(before), len(after))):
        diff = before[i] ^ after[i]
        for bit in range(8):
            if diff >> bit & 1:
                out.append((i, bit, bool(after[i] >> bit & 1)))
    return out


class Prober:
    """Finds the bit a button press switches on, from the stream of input reports.

    Wheels, knobs and the touch strip change several bits at once; a button changes
    exactly one. The first report of each kind only sets the starting point.
    """

    def __init__(self) -> None:
        self._last: Dict[int, bytes] = {}

    def feed(self, report: Sequence[int]) -> Optional[Tuple[int, int, int, bool]]:
        """(report ID, byte, bit, pressed) when exactly one bit changed, else None."""
        report = bytes(report)
        if not report:
            return None
        before = self._last.get(report[0])
        self._last[report[0]] = report
        if before is None or len(before) != len(report):
            return None
        bits = changed_bits(before, report)
        if len(bits) != 1:
            return None
        byte, bit, on = bits[0]
        return report[0], byte, bit, on


class Shortcuts:
    """Turns input reports into actions: modifier held + a bound button pressed."""

    def __init__(self, found: InputMap, modifier: str = DEFAULT_MODIFIER, bindings: Optional[Dict[str, str]] = None):
        self.map = found
        self.modifier = modifier
        self.bindings = dict(DEFAULT_BINDINGS if bindings is None else bindings)
        self.down: FrozenSet[str] = frozenset()

    @property
    def usable(self) -> bool:
        """The modifier and at least one bound button are in the map."""
        return self.modifier in self.map.buttons and any(b in self.map.buttons for b in self.bindings)

    def feed(self, report: Sequence[int]) -> List[str]:
        if not report or (self.map.report is not None and report[0] != self.map.report):
            return []
        now = self.map.pressed(report)
        fresh, self.down = now - self.down, now
        if self.modifier not in now:
            return []
        return [self.bindings[b] for b in sorted(fresh) if b != self.modifier and b in self.bindings]

    def describe(self) -> List[Dict[str, str]]:
        """What works on this keyboard, for the page."""
        return [{"modifier": self.modifier, "button": button, "action": action, "label": ACTIONS.get(action, action)}
                for button, action in self.bindings.items() if button in self.map.buttons]
