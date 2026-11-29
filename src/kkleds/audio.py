"""Hearing what the computer plays, for the lights that follow the music (music.py).

Windows only: every sound output has a "loopback" side that delivers what is
being played on it. PyAudioWPatch gives access to it. Nothing is recorded or
kept: the samples are handed to the analysis and forgotten.
"""

from __future__ import annotations

import sys
from array import array
from collections import deque
from typing import Deque, List, Optional

from .errors import EngineError

NO_SOUND = "Following the music needs the Windows app: only there can Afterglow hear what the computer plays."
LOOPBACK = " [Loopback]"  # how the library marks the listening side of an output


def _library():
    if sys.platform != "win32":
        raise EngineError(NO_SOUND)
    try:
        import pyaudiowpatch
    except ImportError as e:
        raise EngineError("Following the music needs PyAudioWPatch: pip install PyAudioWPatch") from e
    return pyaudiowpatch


def available() -> bool:
    try:
        _library()
    except EngineError:
        return False
    return True


def _plain(name: str) -> str:
    return name[:-len(LOOPBACK)] if name.endswith(LOOPBACK) else name


def outputs() -> List[str]:
    """The sound outputs that can be listened to, by name."""
    try:
        pa = _library()
        host = pa.PyAudio()
    except (EngineError, OSError):
        return []
    try:
        return [_plain(d["name"]) for d in host.get_loopback_device_info_generator()]
    except OSError:
        return []
    finally:
        host.terminate()


class Listener:
    """An open sound output. read() gives what was played since the last read()."""

    def __init__(self, pa, host, device) -> None:
        self.name = _plain(device["name"])
        self.rate = float(device["defaultSampleRate"])
        self.channels = max(1, int(device["maxInputChannels"]))
        self._host = host
        self._chunks: Deque[bytes] = deque(maxlen=400)  # a few seconds at most, if nobody reads
        self._stream = None

        def heard(data, _frames, _time, _status):
            self._chunks.append(data)
            return (None, pa.paContinue)

        try:
            self._stream = host.open(format=pa.paInt16, channels=self.channels, rate=int(self.rate), input=True,
                                     input_device_index=device["index"], frames_per_buffer=512, stream_callback=heard)
        except OSError as e:
            host.terminate()
            raise EngineError(f"Can't listen to {self.name}: {e}") from e

    @property
    def alive(self) -> bool:
        try:
            return self._stream is not None and self._stream.is_active()
        except OSError:
            return False

    def read(self) -> List[float]:
        """Mono samples, full scale is 1. Empty while nothing is playing: a silent output delivers nothing."""
        data = array("h")
        while self._chunks:
            data.frombytes(self._chunks.popleft())
        if not data:
            return []
        if self.channels == 1:
            return [v / 32768.0 for v in data]
        step = self.channels
        return [(left + right) / 65536.0 for left, right in zip(data[0::step], data[1::step])]

    def close(self) -> None:
        stream, self._stream = self._stream, None
        try:
            if stream is not None:
                stream.stop_stream()
                stream.close()
        except OSError:
            pass
        finally:
            self._host.terminate()


def open_loopback(wanted: Optional[str] = None) -> Listener:
    """Start listening to the sound output named `wanted` (or the one Windows plays on by default)."""
    pa = _library()
    try:
        host = pa.PyAudio()
    except OSError as e:
        raise EngineError(f"Can't reach the computer's sound: {e}") from e
    try:
        if wanted:
            found = [d for d in host.get_loopback_device_info_generator() if wanted.lower() in d["name"].lower()]
            if not found:
                raise EngineError(f"No sound output called {wanted!r}")
            device = found[0]
        else:
            device = host.get_default_wasapi_loopback()
    except (OSError, LookupError) as e:
        host.terminate()
        raise EngineError(f"Can't find a sound output to listen to: {e}") from e
    except EngineError:
        host.terminate()
        raise
    return Listener(pa, host, device)
