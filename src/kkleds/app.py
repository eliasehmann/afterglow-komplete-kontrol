"""The desktop app.

Double-click it and the lights come on with your last look, the page opens in
a window of its own, and an icon sits in the system tray (Open, Scenes,
Brightness, Turn lights off, Start with Windows, Quit). Starting it again
while it's running just opens the window. Windows starts it with --background
at login (no window).
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.request
from pathlib import Path
from typing import List, Optional

from . import __version__, window

APP_NAME = "Afterglow"
DEFAULT_PORT = 8765
# Where the running app says which port it listens on. It isn't always DEFAULT_PORT:
# if another program has that port, the app takes a free one.
INSTANCE_FILE = Path.home() / ".kkleds" / "instance.json"


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1.5) as r:
            return "connected" in json.loads(r.read())
    except (OSError, ValueError):
        return False


def _recorded_port() -> Optional[int]:
    try:
        port = json.loads(INSTANCE_FILE.read_text(encoding="utf-8")).get("port")
    except (OSError, ValueError, AttributeError):
        return None
    return port if isinstance(port, int) and 0 < port < 65536 else None


def _find_running(port: int) -> Optional[int]:
    """The port of a copy of the app that's already running, if there is one."""
    for candidate in (port, _recorded_port()):
        if candidate and _already_running(candidate):
            return candidate
    return None


def _record_instance(port: int) -> None:
    try:
        INSTANCE_FILE.parent.mkdir(parents=True, exist_ok=True)
        INSTANCE_FILE.write_text(json.dumps({"port": port}), encoding="utf-8")
    except OSError:
        pass  # only costs the hand-over on a non-default port


def _forget_instance(port: int) -> None:
    if _recorded_port() == port:  # never remove another copy's record
        try:
            INSTANCE_FILE.unlink()
        except OSError:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="Afterglow", description=f"{APP_NAME} {__version__}")
    p.add_argument("--background", action="store_true", help="start without opening the browser (used at login)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--dry-run", action="store_true", help="preview only, don't touch the keyboard")
    p.add_argument("--tab", action="store_true", help="open the page as a browser tab instead of its own window")
    args = p.parse_args(argv)

    running = _find_running(args.port)
    if running:  # second launch: just show the running app
        if not args.background:
            window.open_window(f"http://127.0.0.1:{running}/", tab=args.tab)
        return 0

    from . import system
    from .engine import SETTINGS_FILE, Engine
    from .profile import load_registry
    from .webui import make_server, url_of

    engine = Engine(load_registry(), dry_run=args.dry_run, settings_file=SETTINGS_FILE,
                    lock_probe=system.screen_locked if system.lock_detection() else None)
    try:
        server = make_server(engine, args.port)
    except OSError:  # some other program uses the port: take any free one
        server = make_server(engine, 0)
    url = url_of(server)
    port = server.server_address[1]
    _record_instance(port)
    engine.start()
    threading.Thread(target=server.serve_forever, name="kkleds-web", daemon=True).start()
    if not args.background:
        window.open_window(url, tab=args.tab)

    try:
        _run_tray(engine, url, tab=args.tab)
    finally:
        _forget_instance(port)
        server.shutdown()
        server.server_close()
        engine.close()
    return 0


def _play_scene(engine, scene_id: str, custom: Optional[dict] = None) -> None:
    """Start a scene from the tray, at the speed the current one has."""
    spec = {"mode": "scene", "scene": scene_id}
    if engine.mode.get("mode") == "scene":
        spec["speed"] = engine.mode.get("speed", 1.0)
    if custom:
        spec.update(colors=custom["colors"], motion=custom["motion"], name=custom["name"])
    try:
        engine.set_mode(spec)
    except ValueError:
        pass  # e.g. a saved scene that was deleted since the menu was built


def build_menu(pystray, engine, url: str, tab: bool = False):
    """The tray menu. `pystray` is passed in so this can be tested without a tray."""
    from . import autostart, scenes
    from .library import list_custom_scenes

    item, menu = pystray.MenuItem, pystray.Menu

    def playing(scene_id: str, name: Optional[str] = None):
        def check(_item) -> bool:
            m = engine.mode
            return m.get("mode") == "scene" and m.get("scene") == scene_id and (name is None or m.get("name") == name)
        return check

    def play(scene_id: str, custom: Optional[dict] = None):
        # pystray only accepts handlers that take (icon, item), so the scene is bound here
        return lambda icon, it: _play_scene(engine, scene_id, custom)

    def scene_items():
        # Read when the menu opens, so scenes saved in the meantime are there.
        for s in scenes.SCENES.values():
            if s.id != "custom":
                yield item(s.name, play(s.id), checked=playing(s.id), radio=True)
        mine = list_custom_scenes()
        if mine:
            yield menu.SEPARATOR
        for c in mine:
            yield item(c["name"], play("custom", c), checked=playing("custom", c["name"]), radio=True)

    def level(name: str):
        return item(name.capitalize(), lambda icon, it: engine.set_brightness(name),
                    checked=lambda it: engine.brightness == name, radio=True)

    def quit_app(icon, it):
        engine.all_off()  # leave the keyboard dark rather than frozen on the last frame
        icon.stop()

    return menu(
        item(f"Open {APP_NAME}", lambda icon, it: window.open_window(url, tab=tab), default=True),
        menu.SEPARATOR,
        item("Scenes", menu(scene_items)),
        item("Brightness", menu(*(level(name) for name in scenes.BRIGHTNESS))),
        item("Turn lights off", lambda icon, it: engine.all_off()),
        menu.SEPARATOR,
        item("Start with Windows", lambda icon, it: autostart.set_enabled(not autostart.is_enabled()),
             checked=lambda it: autostart.is_enabled(), visible=autostart.supported()),
        item("Quit", quit_app),
    )


def _run_tray(engine, url: str, tab: bool = False) -> None:
    try:
        import pystray

        from .icon import make_icon
    except ImportError:  # no tray support installed: run until Ctrl+C
        print(f"{APP_NAME} is running at {url}  (Ctrl+C to quit)")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return

    from . import autostart

    try:
        autostart.migrate()  # 'Start with Windows' set under the old name keeps working
    except OSError:
        pass

    icon = pystray.Icon("afterglow", make_icon(64), APP_NAME, build_menu(pystray, engine, url, tab))
    stop = threading.Event()

    def keep_ticks_current() -> None:
        """The scene or brightness can change from the page: refresh the menu's ticks when they do."""
        seen = None
        while not stop.wait(1.5):
            now = (engine.mode.get("mode"), engine.mode.get("scene"), engine.mode.get("name"), engine.brightness)
            if now != seen:
                seen = now
                try:
                    icon.update_menu()
                except Exception:  # the tray isn't up yet, or is shutting down
                    pass

    threading.Thread(target=keep_ticks_current, name="kkleds-tray", daemon=True).start()
    try:
        icon.run()
    finally:
        stop.set()


if __name__ == "__main__":
    sys.exit(main())
