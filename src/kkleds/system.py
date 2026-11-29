"""What the engine needs to know about the PC: is the screen locked?"""

from __future__ import annotations

import os


def lock_detection() -> bool:
    """Whether screen_locked() can tell on this system."""
    return os.name == "nt"


def screen_locked() -> bool:
    """True while Windows shows the lock screen (or another secure screen, such as a
    permission prompt). Windows refuses to switch to the user's desktop then; when the
    desktop is already showing, asking to switch to it changes nothing."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.SwitchDesktop.argtypes = [ctypes.c_void_p]
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        desktop = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desktop:
            return True
        try:
            return not user32.SwitchDesktop(desktop)
        finally:
            user32.CloseDesktop(desktop)
    except (OSError, AttributeError):
        return False
