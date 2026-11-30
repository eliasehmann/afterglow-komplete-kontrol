"""The web version: browser runtime (with a fake WebHID/Web MIDI bridge) and the site build."""

import json
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

from kkleds import buttons as btn
from kkleds import inputs, library
from kkleds.browser import Runtime, parse_midi

ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(btn, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(library, "USER_PRESETS", tmp_path / "presets")
    monkeypatch.setattr(library, "USER_SCENES", tmp_path / "scenes")
    monkeypatch.setattr(library, "USER_SONGS", tmp_path / "songs")
    monkeypatch.setattr(inputs, "USER_DIR", tmp_path / "inputs")


class FakeBridge:
    def __init__(self):
        self.device = None
        self.sent = []
        self.midi = None

    def hidDevice(self):
        return self.device

    def sendReport(self, report_id, data):
        self.sent.append((report_id, bytes(data)))

    def midiName(self):
        return self.midi

    # the sound the page listens to for the Music tab (a shared tab or screen, or the microphone)
    sound = None    # {id, name, rate} while the page is listening
    samples = None  # what was heard since the last read
    stopped = None  # ids the engine let go of

    def audioSource(self):
        return self.sound

    def audioRead(self):
        out, self.samples = self.samples, None
        return out

    def audioStop(self, sound_id):
        self.stopped = (self.stopped or []) + [sound_id]
        if self.sound is not None and self.sound.id == sound_id:
            self.sound = None


S88 = types.SimpleNamespace(vendorId=0x17CC, productId=0x1630, productName="KOMPLETE KONTROL S88 MK2")


def call(rt, method, path, body=None):
    res = json.loads(rt.api(method, path, json.dumps(body) if body is not None else ""))
    return res["code"], res["body"]


def test_runs_without_a_keyboard_until_connected(tmp_path):
    bridge = FakeBridge()
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    code, st = call(rt, "GET", "/api/state")
    assert code == 200 and st["dry_run"] is True and st["error"] is None  # preview mode: no keyboard needed
    assert st["mode"]["scene"] == "aurora"  # a first visit shows something playing, not a dark keyboard
    assert call(rt, "POST", "/api/mode", {"mode": "scene", "scene": "fire"})[0] == 200
    rt.step()
    first = call(rt, "GET", "/api/state")[1]["keys"]
    assert any(k != "#000000" for k in first) and bridge.sent == []  # shown on the drawing, nothing sent
    obj = rt.engine._scene["obj"]
    for _ in range(5):
        rt.step()
    assert rt.engine._scene["obj"] is obj  # the scene keeps running; it isn't restarted by reconnect attempts

    bridge.device = S88
    rt.hid_changed()  # the page connected the keyboard
    st = call(rt, "GET", "/api/state")[1]
    assert st["connected"] is True and st["dry_run"] is False
    assert bridge.sent[0] == (0xA0, b"\x00\x00")  # light guide init first

    bridge.sent.clear()
    code, _ = call(rt, "POST", "/api/mode", {"mode": "solid", "color": "red"})
    assert code == 200
    rt.step()
    keys = [s for s in bridge.sent if s[0] == 0x81]
    assert keys and keys[-1][1] == bytes([0x06]) * 88


def test_play_along_through_web_midi(tmp_path):
    bridge = FakeBridge()
    bridge.device = S88
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    call(rt, "POST", "/api/off")  # a first visit starts with a scene playing
    code, body = call(rt, "POST", "/api/play", {"enabled": True})
    assert code == 400 and "Allow MIDI" in body["error"]  # no permission yet
    bridge.midi = "KOMPLETE KONTROL - 1"
    assert call(rt, "POST", "/api/play", {"enabled": True})[0] == 200
    rt.midi_message([0x90, 60, 127])
    rt.step()
    assert call(rt, "GET", "/api/state")[1]["keys"][60 - 21] == "#ffffff"  # pressed keys light up white
    rt.midi_message([0x80, 60, 0])
    rt.step()
    assert call(rt, "GET", "/api/state")[1]["keys"][60 - 21] == "#000000"


def hear(rt, bridge, pitch=None, seconds=0.6, rate=48000, start=100.0):
    """Let the engine hear a tone (or silence) the way the page delivers it: a frame's worth at a time."""
    import math
    hop, w = rate // 30, 2 * math.pi * 440.0 * 2 ** (((pitch or 69) - 69) / 12) / rate
    for frame in range(int(seconds * 30)):
        bridge.samples = [0.3 * math.sin(w * (frame * hop + i)) if pitch else 0.0 for i in range(hop)]
        with rt.engine.lock:
            rt.engine._tick(start + frame / 30 + 1e-6 * frame)
    return start + seconds


def test_the_music_tab_listens_through_the_browser(tmp_path):
    bridge = FakeBridge()
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    music = call(rt, "GET", "/api/info")[1]["music"]
    assert music["available"] is True and music["outputs"] == []  # the page names what the browser can listen to
    code, body = call(rt, "POST", "/api/mode", {"mode": "music"})
    assert code == 400 and "Share a tab" in body["error"]  # nothing shared yet
    assert call(rt, "GET", "/api/state")[1]["mode"]["mode"] == "scene"  # and nothing changed

    bridge.sound = types.SimpleNamespace(id=1, name="what you shared", rate=48000)
    assert call(rt, "POST", "/api/mode", {"mode": "music", "style": "notes", "colors": ["blue"]})[0] == 200
    later = hear(rt, bridge, pitch=69)
    st = call(rt, "GET", "/api/state")[1]
    assert st["music"]["output"] == "what you shared" and st["music"]["level"] > 0
    assert st["keys"][69 - 21] != "#000000" and st["keys"][60 - 21] == "#000000"  # the A that sounds, and only it
    hear(rt, bridge, seconds=1.0, start=later)  # a browser delivers silence as zeros
    st = call(rt, "GET", "/api/state")[1]
    assert st["music"]["level"] == 0 and all(k == "#000000" for k in st["keys"])

    # another style keeps listening; the keyboard being connected does too
    assert call(rt, "POST", "/api/mode", {"mode": "music", "style": "eq"})[0] == 200
    bridge.device = S88
    rt.hid_changed()
    assert bridge.stopped is None and rt.sound.alive

    # the microphone instead: the page has switched before it tells the engine, and the new sound isn't let go of
    bridge.sound = types.SimpleNamespace(id=2, name="the microphone", rate=44100)
    assert call(rt, "POST", "/api/mode", {"mode": "music", "style": "eq", "device": "Microphone"})[0] == 200
    assert bridge.sound is not None and rt.sound.id == 2 and rt.sound.rate == 44100
    assert call(rt, "GET", "/api/state")[1]["music"]["output"] == "the microphone"

    # something else is chosen: the browser stops listening (and its "sharing" sign goes away)
    assert call(rt, "POST", "/api/mode", {"mode": "scene", "scene": "fire"})[0] == 200
    assert bridge.stopped == [2] and bridge.sound is None and rt.sound is None


def test_when_the_sharing_stops_the_look_from_before_comes_back(tmp_path):
    bridge = FakeBridge()
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    call(rt, "POST", "/api/mode", {"mode": "solid", "color": "red"})
    bridge.sound = types.SimpleNamespace(id=1, name="what you shared", rate=48000)
    assert call(rt, "POST", "/api/mode", {"mode": "music", "style": "pulse"})[0] == 200
    bridge.sound = None  # "Stop sharing" was clicked in the browser
    rt.audio_ended()
    st = call(rt, "GET", "/api/state")[1]
    assert st["mode"] == {"mode": "solid", "color": "red"} and st["music"] is None

    # A visit that ended following the music: the next one can't listen without a click, so it
    # starts with the look from before instead of a dark keyboard.
    bridge.sound = types.SimpleNamespace(id=2, name="what you shared", rate=48000)
    assert call(rt, "POST", "/api/mode", {"mode": "music"})[0] == 200
    rt.engine.close()
    again = Runtime(FakeBridge(), settings_file=tmp_path / "settings.json")
    assert call(again, "GET", "/api/state")[1]["mode"] == {"mode": "solid", "color": "red"}


def test_practise_a_song_through_web_midi(tmp_path):
    bridge = FakeBridge()
    bridge.device = S88
    bridge.midi = "KOMPLETE KONTROL - 1"
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    assert "ode-to-joy" in [s["name"] for s in call(rt, "GET", "/api/info")[1]["songs"]]  # the built-in songs are there
    assert call(rt, "POST", "/api/play", {"enabled": True})[0] == 200
    assert call(rt, "POST", "/api/mode", {"mode": "song", "name": "twinkle-twinkle"})[0] == 200
    rt.step()
    orange, green = (2 << 2) | 2, (7 << 2) | 2
    assert [s for s in bridge.sent if s[0] == 0x81][-1][1][60 - 21] == orange  # C4 is asked for, on the real keys
    rt.midi_message([0x90, 60, 100])
    rt.step()
    rt.step()
    assert [s for s in bridge.sent if s[0] == 0x81][-1][1][60 - 21] == green
    assert call(rt, "GET", "/api/state")[1]["song"]["step"] == 1
    # a MIDI file opened in the page is kept with the other files in the browser
    data = "TVRoZAAAAAYAAAABAeBNVHJrAAAAFgCQPFCDYIA8AACQPlCDYIA+AAD/LwA="  # C4, then D4
    code, res = call(rt, "POST", "/api/songs/import", {"name": "two notes.mid", "data": data})
    assert code == 200 and res["name"] == "two notes"
    assert call(rt, "POST", "/api/mode", {"mode": "song", "name": "two notes"})[1]["state"]["song"]["steps"] == 2


def test_settings_survive_a_reload(tmp_path):
    bridge = FakeBridge()
    bridge.device = S88
    rt = Runtime(bridge, settings_file=tmp_path / "settings.json")
    call(rt, "POST", "/api/mode", {"mode": "scene", "scene": "ocean"})
    rt.engine.close()
    again = Runtime(FakeBridge(), settings_file=tmp_path / "settings.json")
    assert call(again, "GET", "/api/state")[1]["mode"]["scene"] == "ocean"
    assert again.engine.play["enabled"] is False  # play-along always needs a click in the browser


def test_back_to_preview_when_the_keyboard_is_unplugged(tmp_path):
    bridge = FakeBridge()
    bridge.device = S88
    rt = Runtime(bridge, settings_file=tmp_path / "s.json")
    assert call(rt, "GET", "/api/state")[1]["dry_run"] is False
    bridge.device = None
    rt.hid_changed()
    st = call(rt, "GET", "/api/state")[1]
    assert st["dry_run"] is True and st["error"] is None


def test_unsupported_keyboard_is_explained(tmp_path):
    bridge = FakeBridge()
    bridge.device = types.SimpleNamespace(vendorId=0x17CC, productId=0x9999, productName="Mystery Board")
    rt = Runtime(bridge, settings_file=tmp_path / "s.json")
    assert "isn't supported" in call(rt, "GET", "/api/state")[1]["error"]


def test_parse_midi():
    assert parse_midi([0x91, 64, 100]).type == "note_on"
    assert parse_midi([0x80, 64, 0]).type == "note_off"
    cc = parse_midi([0xB0, 64, 127])
    assert (cc.type, cc.control, cc.value) == ("control_change", 64, 127)
    assert parse_midi([0xF8]) is None and parse_midi([0xE0, 0, 64]) is None


def test_site_build_with_public_address(tmp_path):
    out = tmp_path / "site"
    subprocess.run([sys.executable, str(ROOT / "webapp" / "build.py"), str(out), "--url", "https://example.org/afterglow"],
                   check=True, capture_output=True)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://example.org/afterglow/">' in html
    assert 'property="og:image" content="https://example.org/afterglow/card.png"' in html
    assert "Sitemap: https://example.org/afterglow/sitemap.xml" in (out / "robots.txt").read_text()
    assert "<loc>https://example.org/afterglow/</loc>" in (out / "sitemap.xml").read_text()


def test_site_build(tmp_path):
    out = tmp_path / "site"
    subprocess.run([sys.executable, str(ROOT / "webapp" / "build.py"), str(out)], check=True, capture_output=True)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<script src="kkleds-web.js"></script>' in html and "Afterglow" in html
    assert "<title>Afterglow: Komplete Kontrol light guide" in html and 'name="description"' in html
    # readable content for people and search engines: one heading, the FAQ, and the same FAQ as data
    assert html.count("<h1") == 1 and '<section class="about"' in html and "<!-- web:about -->" not in html
    assert '"@type": "FAQPage"' in html and html.count("<details>") == html.count('"@type": "Question"') >= 6
    for block in html.split('<script type="application/ld+json">')[1:]:
        json.loads(block.split("</script>")[0])
    manifest = json.loads((out / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone" and all((out / i["src"]).exists() for i in manifest["icons"])
    from PIL import Image

    assert Image.open(out / "card.png").size == (1200, 630)
    assert '"@type": "SoftwareApplication"' in html and 'property="og:title"' in html
    assert "canonical" not in html  # no address given: no absolute links
    assert html.index("kkleds-web.js") < html.index("app.js?v=")  # glue loads before the page's script
    worker = (out / "sw.js").read_text(encoding="utf-8")
    assert "__VERSION__" not in worker and "__SHELL__" not in worker and "afterglow-site-" in worker
    shell = json.loads(worker.split("const SHELL = ", 1)[1].split(";", 1)[0])
    assert all((out / name.split("?")[0]).exists() for name in shell if name != "./")
    assert all(f'"{name}"' in html for name in shell if "?v=" in name)  # the same addresses the page asks for
    for name in ("app.css", "app.js", "kkleds-web.js", "kkleds.zip", "icon.png", "screenshot.png", "card.png", ".nojekyll"):
        assert (out / name).exists(), name
    names = zipfile.ZipFile(out / "kkleds.zip").namelist()
    assert "kkleds/browser.py" in names and "kkleds/profiles/komplete-kontrol-s-mk2.json" in names
    assert "kkleds/presets/split-keyboard.json" in names
    assert "kkleds/song.py" in names and "kkleds/songs/ode-to-joy.json" in names  # songs work on the website too
    assert "kkleds/app.py" not in names and "kkleds/webui.py" not in names

    # The zipped package must work without the desktop-only bits a browser lacks.
    probe = (
        "import sys; sys.modules.update({m: None for m in ('http.server', 'webbrowser', 'hid', 'mido', 'pystray', 'PIL')});"
        f"sys.path.insert(0, {str(out / 'kkleds.zip')!r});"
        "import kkleds, kkleds.browser;"
        "print('ok' if 'kkleds.zip' in kkleds.__file__ else 'imported from the wrong place: ' + kkleds.__file__)"
    )
    run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True)
    assert run.stdout.strip() == "ok", run.stderr
