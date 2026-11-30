# Changelog

## Unreleased

**New**
- **Music on the website:** the Music tab now works in the browser too. Pick
  a style and the browser asks what to share with the page: the tab that
  plays the music, or the whole screen, with its sound. The microphone can
  listen instead. Nothing is recorded or sent anywhere. The lights keep
  following while the page's tab is in the background.

**For developers**
- The page's bridge has `audioSource()`, `audioRead()` and `audioStop(id)`;
  `browser.WebSound` hands the sound to the engine as its `music_opener`.

## 1.3.0

**New**
- **Music:** in the Windows app, the lights can follow whatever music is
  playing on the computer (a new tab in Lights). **Notes** lights every key
  when its own pitch sounds in the music; **Pulse** makes the whole keyboard
  beat with it; **Equalizer** shows the spectrum, bass on the left and
  treble on the right, brighter where the music is stronger. Choose the colours, the sensitivity and which sound output
  to listen to. The sound is only listened to, never recorded. The website
  can't hear the computer's sound, so there the tab points to the app.
- **Songs:** open a MIDI file and practise it on the keys. The keys to play
  light up; the song waits until you have played them, or runs at its tempo,
  slowed down if you like. Right notes light up green, wrong notes red.
  On the page the notes fall onto a drawing of the keyboard and reach the
  keys when they are due, with the notes to play named above it and a count
  of right and wrong ones. Choose a hand, the tracks of the file and a colour
  for each hand. The notes after the current ones can be lit too, dim (off
  unless you switch it on: on the keys, "now" and "next" are easy to mix up).
  Three short songs are built in. It works on the website too, and without a
  keyboard the keys of the drawing can be clicked.
- **Lights and Play:** the page has two modes now, switched at the top. Lights
  is everything the keyboard shows (scenes, looks, painting, the scale
  guide). Play is for practising a song: the scene or look stops and every
  key is white until you start a song. There the song marks the keys you
  press, so "Light up what I play" and its effects are put away, and your
  setting for them is left as it was. Going back to Lights ends the song and
  brings back what was showing before, a scene included.

**For developers**
- New mode `{"mode": "music", "style": "notes" | "pulse" | "eq", ...}`. `music.py`
  finds pitches and beats with the standard library only; `audio.py`
  captures the sound output (WASAPI loopback, needs PyAudioWPatch, which is
  now part of the `app` extra on Windows).
- `song.py` reads MIDI files with the standard library only (so it runs in
  the browser) and follows along with a song. New mode
  `{"mode": "song", "name": ...}`; the files live in `~/.kkleds/songs/`.
- New mode `{"mode": "play"}`: Play without a song (every key white).
  `POST /api/song` with `"stop"` leaves Play. A song opens the MIDI input
  for itself; `state()["song"]["hears"]` says whether it could.
- `GET /api/song/notes` gives the notes that are practised, for the falling
  notes; `POST /api/song` pauses, restarts and moves around in the song.

## 1.2.0

**New**
- **Tabs:** Scenes, Looks, Paint and Scale guide, instead of everything on one
  long page. Click the drawing of the keyboard to start painting.
- **Brightness for everything:** the brightness control now dims whatever is
  showing, not only scenes.
- **Light up what I play, with style:** velocity colours, a ripple along the
  keyboard, or keys that fade out slowly; and a colour of your choice.
- **Share:** every scene and look of yours has a link and a file to give to
  someone else. "… > Import" adds one you were given.
- **Practice:** the Scale guide shows chords too, in colours you choose, and
  can check what you play: right notes green, wrong notes red.
- **Paint tools:** range fill, gradient, colour picker, "every octave", undo
  and redo.
- **Timers:** sleep timer, a new scene every few minutes, quiet hours, and
  (Windows app) lights off while the PC is locked.
- **Website:** works without a keyboard as a preview, on any browser and on
  phones; starts faster and works offline after the first visit.
- **Windows app:** opens in its own window; the tray menu has scenes and
  brightness.
- **Shortcuts on the keyboard itself** (SHIFT + PRESET arrows and more), once
  its buttons have been learned with `kkleds input-probe`. Not yet tried on a
  real keyboard.

**Better**
- Works with the keyboard, with a screen reader and by touch: visible focus,
  bigger targets, menus instead of hover-only buttons.
- Deleting offers Undo instead of asking first.
- The keyboard drawing fits narrow windows instead of scrolling sideways.

**Fixed**
- Starting the app a second time could start a second copy fighting over the
  keyboard, when another program was using port 8765.
- A look with an absurd key range (10-999999999999) could freeze the app.
- An invalid play-along colour was stored before it was refused.

**For developers**
- MIT licence; CONTRIBUTING, issue forms; tests and lint on every push; the
  exe is built by a workflow on a version tag.
- The page is split into `index.html`, `app.css` and `app.js`; saved looks,
  previews, sharing and button input have their own modules.

## 1.1.0

- **New name: Afterglow** (was Kontrol LEDs). The app is now `Afterglow.exe`.
  "Start with Windows" carries over from the old name.
- **Website version:** the same app in Chrome or Edge, with nothing to
  install. It talks to the keyboard over WebHID and to play-along over
  Web MIDI, runs the real Python engine in the page (Pyodide), and stores your
  looks in the browser. Build it with `python webapp\build.py`; see
  `docs/website.md`.
- The page's API now lives in one place (`api.dispatch`), shared by the app's
  local server and the website.
- **Light up what I play** now lights pressed keys plain white instead of
  colouring them by velocity.

## 1.0.0

The first release for everyone, as a Windows app: download, double-click, done.

- **Desktop app** (`KontrolLEDs.exe`). It runs in the system tray, with Open,
  Turn lights off, Start with Windows and Quit. Opening it a second time just
  shows the running app.
- **Scenes:** 14 animated moods with live previews on every tile, plus speed
  and brightness controls. Dithering gives smooth fades, even though the
  keyboard only has 3 brightness levels per colour.
- **Custom scenes:** your colours and a motion, saved as your own scenes.
- **Paint your own:** colour every key, touch strip light and button on a
  drawing laid out like the real keyboard. White-only buttons are shown
  honestly.
- **Scale guide:** light up the notes of any scale in any key.
- **Light up what I play:** keys light up as you play, coloured by velocity
  and held by the sustain pedal, on top of any scene or look.
- **Remembers your last look** and brings it back at the next start.
- **Reconnects by itself** when the keyboard is unplugged or switched off.
- Plain-language messages when the keyboard can't be found.

## 0.2.0

- Device support moved into JSON profiles (USB IDs, reports, button map,
  colour encoding), with per-model variants. Unverified S MK1 profile.
- Full button and touch strip map for the S88 MK2.

## 0.1.0

- First version: `kkleds` command line for the S88 MK2 light guide.
