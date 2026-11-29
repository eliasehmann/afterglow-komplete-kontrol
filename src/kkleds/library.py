"""Your saved looks and scenes, as files.

Built-in looks ship with the package; yours live in ~/.kkleds/. A look
("preset") is a JSON file of key layers and button colours. A saved scene is
the colours and the motion of a custom scene.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import colors, scenes
from .errors import EngineError

PRESETS_DIR = Path(__file__).parent / "presets"  # built-in looks (shipped with the package)
USER_PRESETS = Path.home() / ".kkleds" / "presets"
USER_SCENES = Path.home() / ".kkleds" / "scenes"
_NAME = re.compile(r"^[A-Za-z0-9 _.-]{1,60}$")


def check_name(name: str, what: str) -> None:
    """Names become file names, so only harmless characters are allowed."""
    if not _NAME.match(name or "") or ".." in name:
        raise EngineError(f"{what} names may use letters, numbers, spaces, - _ and . (got {name!r})")


def _write_json(path: Path, data: Any) -> str:
    """Write through a temporary file, so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return str(path)


def free_name(kind: str, name: str) -> str:
    """`name`, or "name 2", "name 3"... if there already is a look / scene called that."""
    folders = (USER_SCENES,) if kind == "scene" else (USER_PRESETS, PRESETS_DIR)
    taken = {p.stem.lower() for d in folders if d.is_dir() for p in d.glob("*.json")}
    if name.lower() not in taken:
        return name
    for n in range(2, 1000):
        candidate = f"{name[:55]} {n}"
        if candidate.lower() not in taken:
            return candidate
    raise EngineError(f"too many things called {name!r}")


# --------------------------------------------------------------------------- looks
def preset_path(name: str) -> Optional[Path]:
    check_name(name, "look")
    for d in (USER_PRESETS, PRESETS_DIR):
        p = d / f"{name}.json"
        if p.is_file():
            return p
    return None


def read_preset(name: str) -> Dict[str, Any]:
    path = preset_path(name)
    if path is None:
        raise EngineError(f"no preset named {name!r}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"layers": data}


def list_presets() -> List[Dict[str, str]]:
    seen, out = set(), []
    for d, source in ((USER_PRESETS, "saved"), (PRESETS_DIR, "built-in")):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            if p.stem in seen:
                continue
            seen.add(p.stem)
            try:
                title = json.loads(p.read_text(encoding="utf-8")).get("name") or p.stem
            except (OSError, ValueError, AttributeError):
                title = p.stem
            out.append({"name": p.stem, "title": title, "source": source})
    return out


def write_preset(name: str, data: Dict[str, Any]) -> str:
    check_name(name, "look")
    return _write_json(USER_PRESETS / f"{name}.json", data)


def delete_preset(name: str) -> Dict[str, Any]:
    """Delete one of your saved looks (built-in ones can't be deleted).
    Returns what was in it, so the page can offer to undo."""
    check_name(name, "look")
    path = USER_PRESETS / f"{name}.json"
    if not path.is_file():
        raise EngineError(f"no saved look named {name!r}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    path.unlink()
    return data if isinstance(data, dict) else {"layers": data}


# --------------------------------------------------------------------------- scenes
def list_custom_scenes() -> List[Dict[str, Any]]:
    out = []
    if USER_SCENES.is_dir():
        for p in sorted(USER_SCENES.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                cols = list(data["colors"])
                swatch = [colors.hex_of(colors.parse(c)) for c in cols]
                out.append({"name": p.stem, "colors": cols, "motion": data.get("motion", "flow"), "swatch": swatch})
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return out


def write_scene(name: str, colours: List[str], motion: str) -> str:
    check_name(name, "scene")
    if motion not in scenes.Custom.MOTIONS:
        raise EngineError(f"unknown motion {motion!r}")
    scenes.custom_colours(colours)  # validates
    return _write_json(USER_SCENES / f"{name}.json", {"name": name, "colors": list(colours), "motion": motion})


def delete_scene(name: str) -> None:
    check_name(name, "scene")
    path = USER_SCENES / f"{name}.json"
    if not path.is_file():
        raise EngineError(f"no saved scene named {name!r}")
    path.unlink()
