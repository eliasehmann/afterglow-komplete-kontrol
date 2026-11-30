# Developing Afterglow

Everything the app does is also available from Python and a command line
called `kkleds`. Support for each keyboard comes from **profiles**, JSON files
in `src/kkleds/profiles/`. To add a keyboard, you write a profile, not code: see
[adding-a-device.md](adding-a-device.md).

## Setup

```powershell
git clone https://github.com/eliasehmann/afterglow-komplete-kontrol.git
cd afterglow-komplete-kontrol
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[app,dev]"
python -m kkleds.app        # the app, from source
pytest
```

## Command line

```powershell
kkleds list                          # what's connected, and which profile it uses
kkleds ui                            # the app's page without the tray icon (--dry-run = no keyboard)
kkleds scene fire --speed 0.8        # play a scene (--list for all)
kkleds preset split-keyboard         # show a look (--list for all)
kkleds fill blue                     # colours: red, red:0-2, red:pastel, #ff8800, 0x2B
kkleds set A0-B2=blue C3-C8=green    # keys: all, white, black, C, C4, A0-C4, "C,E,G"
kkleds scale D dorian
kkleds buttons play=on display=blue  # --list for every name and group
kkleds strip rainbow
kkleds follow --velocity --sustain   # play-along without the app
kkleds devices                       # every known keyboard profile
kkleds input-probe                   # teach Afterglow the keyboard's buttons (for shortcuts on the keyboard)
```

`--dry-run` works with every command and draws the result in the terminal
instead of on the keyboard.

## Building the app

```powershell
.\scripts\build-windows.ps1          # runs the tests, then builds dist\Afterglow.exe
```

## The website version

The same app also runs in the browser, with no install, over WebHID and
Web MIDI. Python runs inside the page via Pyodide.

```powershell
python webapp\build.py               # builds site\, a static site for any HTTPS host
```

See [website.md](website.md) for how it works, its limits and
hosting.

## How it works

- **USB:** the keyboard's lights are driven over USB HID. For the S MK2 there
  are three messages: an init, the light guide (one palette colour per key),
  and the buttons plus touch strip. Details:
  [komplete-kontrol-s-mk2.md](komplete-kontrol-s-mk2.md).
- **Smooth fades:** the S MK2 only has 3 brightness levels per colour, so
  scenes use dithering. In a fade, the keys move to the next level one by one
  instead of all jumping in steps.
- **Local only:** the app's page is served only to your own computer
  (127.0.0.1), and its API refuses requests that come from other websites.
- **Your files:** settings, saved looks, saved scenes and the MIDI files you
  opened as songs live in `~/.kkleds/`.

| Module | What it does |
|---|---|
| `profile.py`, `profiles/*.json` | keyboard profiles: USB IDs, reports, button map, panel drawing |
| `encodings.py` | colour formats on the wire: palette, rgb, mono |
| `colors.py`, `notes.py` | NI palette, RGB, gradients; note names, scales, key selectors |
| `layout.py`, `buttons.py` | painting keys, buttons and the touch strip |
| `scenes.py`, `effects.py` | ambient scenes (with dithering) and simple animations |
| `engine.py` | keeps the keyboard connected and runs the current mode, play-along and settings |
| `music.py`, `audio.py` | the lights that follow the music: finding pitches and beats in sound (standard library only), and hearing what the computer plays (Windows, through PyAudioWPatch; on the website the browser listens, see `browser.py` and [website.md](website.md)) |
| `song.py`, `songs/*.json` | practising a song: reads MIDI files (no extra library), decides which notes to light and whether a pressed key is right; the built-in songs |
| `library.py`, `previews.py` | saved looks, scenes and songs on disk; the live tile previews |
| `inputs.py` | the keyboard's own buttons as shortcuts, and the probe that maps them |
| `share.py` | looks and scenes as links and files, and the checks on what comes in |
| `api.py`, `webui.py`, `web/` | the page, its API, and the local server the app uses |
| `browser.py`, `webapp/` | the website version: the engine in the browser over WebHID and Web MIDI |
| `app.py`, `window.py`, `system.py`, `autostart.py`, `icon.py` | the desktop app: tray icon, single instance, start with Windows |
| `device.py`, `midi.py`, `cli.py` | HID access, MIDI input, the `kkleds` command |

## Checks

```powershell
ruff check .                         # lint
pytest                               # tests (no keyboard needed)
```

Both run on every push and pull request (`.github/workflows/tests.yml`).

## Releasing

1. Set the version in `src/kkleds/__init__.py` and `pyproject.toml`, and add
   the changes to `CHANGELOG.md`.
2. Tag it: `git tag v1.2.0`, then push the tag.
3. `.github/workflows/release.yml` builds `Afterglow.exe` and attaches it, with
   its SHA-256 checksum, to a **draft** release. Check the draft, then publish.
