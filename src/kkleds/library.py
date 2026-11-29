"""Your saved looks, scenes and songs, as files.

Built-in looks ship with the package; yours live in ~/.kkleds/. A look
("preset") is a JSON file of key layers and button colours. A saved scene is
the colours and the motion of a custom scene. A song is a MIDI file you opened
(the built-in ones are written out as JSON, see song.notation).
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import colors, scenes
from . import song as song_mod
from .errors import EngineError

PRESETS_DIR = Path(__file__).parent / "presets"  # built-in looks (shipped with the package)
USER_PRESETS = Path.home() / ".kkleds" / "presets"
USER_SCENES = Path.home() / ".kkleds" / "scenes"
SONGS_DIR = Path(__file__).parent / "songs"  # built-in songs, written out as JSON
USER_SONGS = Path.home() / ".kkleds" / "songs"  # the MIDI files you opened
MAX_SONG_BYTES = 700_000  # a piano piece is a few thousand bytes; this also fits in one request to the app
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


# --------------------------------------------------------------------------- songs
_songs: Dict[str, Tuple[int, int, song_mod.Song]] = {}  # file -> (changed, size, the song): read each file once


def song_name(filename: str) -> str:
    """A name for a song from the name of its file: "Für Elise (easy).mid" -> "Fur Elise easy"."""
    stem = re.sub(r"\.(mid|midi|kar|rmi)$", "", str(filename).replace("\\", "/").rsplit("/", 1)[-1], flags=re.IGNORECASE)
    plain = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    name = " ".join(re.sub(r"[^A-Za-z0-9 _-]", " ", plain).split())[:60].strip()
    return name or "Song"


def song_path(name: str) -> Optional[Path]:
    check_name(name, "song")
    for p in (USER_SONGS / f"{name}.mid", SONGS_DIR / f"{name}.json"):
        if p.is_file():
            return p
    return None


def read_song(name: str) -> song_mod.Song:
    path = song_path(name)
    if path is None:
        raise EngineError(f"no song named {name!r}")
    stat = path.stat()
    known = _songs.get(str(path))
    if known and known[:2] == (stat.st_mtime_ns, stat.st_size):
        return known[2]
    if path.suffix == ".json":
        loaded = song_mod.notation(json.loads(path.read_text(encoding="utf-8")))
    else:
        loaded = song_mod.parse(path.read_bytes())
        loaded.title = name  # what you called the file; the name inside it is often "untitled" or the program's
    _songs[str(path)] = (stat.st_mtime_ns, stat.st_size, loaded)
    return loaded


def list_songs() -> List[Dict[str, str]]:
    """Yours first, then the built-in ones. A file that can't be read is left out."""
    seen, out = set(), []
    for d, pattern, source in ((USER_SONGS, "*.mid", "saved"), (SONGS_DIR, "*.json", "built-in")):
        if not d.is_dir():
            continue
        for p in sorted(d.glob(pattern), key=lambda p: p.stem.lower()):
            if p.stem.lower() in seen:
                continue
            try:
                read_song(p.stem)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            seen.add(p.stem.lower())
            out.append({"name": p.stem, "source": source})
    return out


def write_song(name: str, data: bytes) -> str:
    """Keep a MIDI file as one of your songs. It is read first: only a file that works is kept."""
    check_name(name, "song")
    if len(data) > MAX_SONG_BYTES:
        raise EngineError(f"that file is too big for a song (more than {MAX_SONG_BYTES // 1000} kB)")
    song_mod.parse(data, name)
    path = USER_SONGS / f"{name}.mid"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    _songs.pop(str(path), None)
    return str(path)


def delete_song(name: str) -> bytes:
    """Delete one of your songs (built-in ones can't be deleted).
    Returns the file, so the page can offer to undo."""
    check_name(name, "song")
    path = USER_SONGS / f"{name}.mid"
    if not path.is_file():
        raise EngineError(f"no saved song named {name!r}")
    data = path.read_bytes()
    path.unlink()
    _songs.pop(str(path), None)
    return data
