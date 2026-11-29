"""Live previews for the scene tiles.

Every tile shows a small row of LEDs animated by the real scene code and
snapped to the keyboard's palette, so a tile shows what the keys will do.
Previews have their own lock: they never wait for, or hold up, the keyboard.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from . import colors, library, scenes
from .profile import Profile


class ScenePreviews:
    LEDS = 28  # LEDs per tile

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._start: Optional[float] = None

    def frames(self, profile: Profile, only: Optional[Iterable[str]] = None) -> Dict[str, List[str]]:
        """One animation frame per scene tile, built-in and saved: {tile key: [hex, ...]}.
        `only` limits the work to the tiles that are on screen."""
        with self._lock:
            now = time.monotonic()
            if self._start is None:
                self._start = now
            t = now - self._start
            wanted = {sid: (sid, None) for sid in scenes.SCENES}
            for c in library.list_custom_scenes():
                wanted["custom:" + c["name"]] = ("custom", c)
            known = set(wanted)
            if only is not None:
                asked = set(only)
                wanted = {key: v for key, v in wanted.items() if key in asked}
            lg = profile.light_guide
            palette = lg is None or lg.encoding.name == "palette"
            out = {}
            for key, (sid, custom) in wanted.items():
                entry = self._entries.get(key)
                sig = json.dumps(custom, sort_keys=True) if custom else ""
                if entry is None or entry["sig"] != sig:
                    obj = scenes.make(sid, seed=7)
                    if custom:
                        try:
                            obj.configure(scenes.custom_colours(custom["colors"]), custom["motion"])
                        except ValueError:
                            continue
                    entry = self._entries[key] = {"obj": obj, "sig": sig, "last": t}
                dt = min(0.2, max(0.0, t - entry["last"]))
                entry["last"] = t
                entry["obj"].update(t, dt)
                out[key] = [colors.hex_of(v) for v in scenes.preview(entry["obj"], self.LEDS, palette)]
            for gone in set(self._entries) - known:
                del self._entries[gone]
            return out
