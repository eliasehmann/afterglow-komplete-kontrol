"""Show the app's page in a window of its own.

Edge and Chrome can open a page as an "app": a plain window without tabs or an
address bar, which is what a desktop app should look like. Edge is part of
Windows 10 and 11, so this works on nearly every PC; without either browser
the page opens as a normal tab in the default browser.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import List, Optional

WINDOW_SIZE = "1320,960"


def _candidates() -> List[Path]:
    if os.name == "nt":
        roots = [os.environ.get(v) for v in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        tails = [Path("Microsoft/Edge/Application/msedge.exe"), Path("Google/Chrome/Application/chrome.exe")]
        return [Path(root) / tail for tail in tails for root in roots if root]
    names = ("microsoft-edge", "google-chrome", "chromium", "chromium-browser")
    return [Path(found) for found in (shutil.which(n) for n in names) if found]


def find_browser() -> Optional[Path]:
    """A browser that can open app windows, or None."""
    for path in _candidates():
        if path.is_file():
            return path
    return None


def open_window(url: str, tab: bool = False) -> str:
    """Open the page: as an app window when possible, otherwise (or with tab=True) as a
    browser tab. Returns "window" or "tab"."""
    browser = None if tab else find_browser()
    if browser is not None:
        try:
            subprocess.Popen([str(browser), f"--app={url}", f"--window-size={WINDOW_SIZE}"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "window"
        except OSError:
            pass  # fall back to a tab
    webbrowser.open(url)
    return "tab"
