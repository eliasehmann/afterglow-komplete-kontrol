# The website version

The same Afterglow, in the browser, with nothing to install. It's a static
site: any web host with HTTPS works.

## How it works

- **The page** is the app's own `src/kkleds/web/` (`index.html`, `app.css`, `app.js`).
  `webapp/kkleds-web.js` is added in front of it, and the build marks the page
  as the web version (`window.KKLEDS_WEB`).
- **Python in the browser:** the glue script loads Pyodide from the jsDelivr
  CDN and runs the real `kkleds` package (from `kkleds.zip`) in the browser.
  Scenes, dithering, profiles and saved looks are the same code as in the
  desktop app. `src/kkleds/browser.py` adapts the engine to the browser.
- **The keyboard** connects over **WebHID**. After the first visit, it
  reconnects without the pop-up.
- **"Light up what I play"** uses **Web MIDI**. The browser asks for permission
  the first time it's switched on.
- **Settings, saved looks, saved scenes and the MIDI files you open as songs**
  are stored in the browser (IndexedDB), so your last look comes back when you
  open the page again. A MIDI file is read by the page itself and never
  uploaded anywhere.
- **Music** (the lights follow what is playing): a website can't simply hear
  the computer, so the browser shares sound with it. The first click on a
  style opens the browser's sharing pop-up (`getDisplayMedia`): a tab with
  its sound, or the whole screen with the system's sound. The picture that
  comes with it is thrown away at once. The other source is the microphone
  (`getUserMedia`). An audio worklet mixes the sound to mono and the engine
  pulls it in through the bridge (`audioSource`, `audioRead`, `audioStop`);
  `music.py` does the listening, as in the app. Nothing is recorded, played
  back or sent anywhere. While it listens, the arriving sound also drives the
  engine's frames, so the lights keep up when the page's tab is in the
  background (where browsers slow timers down to one a second).
- **The page's `/api/...` calls** are answered inside the page by the same
  `api.dispatch()` the desktop app's local server uses.

- **Without a keyboard** the engine runs in preview mode: scenes, painting,
  the scale guide and songs all work on the drawing (a song is played by
  clicking the drawing's keys). Connecting a keyboard switches to the real
  thing.
- **Offline:** a service worker (`webapp/sw.js`) keeps the page and Python in
  the browser. The site's own files are still fetched fresh whenever there is
  a connection, so an update is never held back.

## Limits (compared to the app)

- **Browsers:** a real keyboard needs Chrome, Edge or Opera on a computer.
  Firefox, Safari and phones don't have WebHID; they get the preview.
- **Animations need the tab:** scenes run only while the tab is open. A static
  look stays on the keyboard after you close it.
- **After a reboot:** nothing happens until the page is opened again. Then it
  reconnects and restores the last look by itself.
- **Music asks every time:** the browser has to be told what to share on
  every visit, so after a reload the look from before the music comes back.
  What can be shared depends on the browser and the system: Chrome and Edge
  share a tab's sound everywhere and the whole system's sound on Windows;
  Firefox and Safari share no sound, there the microphone is the way.

## Build

```powershell
python webapp\build.py          # writes site\ (about 360 KB; Pyodide comes from the CDN)
```

Try it locally. `http://localhost` counts as secure, so WebHID works there:

```powershell
python -m http.server 8800 --bind 127.0.0.1 --directory site
# open http://localhost:8800 in Chrome or Edge
```

## Hosting

The site is live at
https://eliasehmann.github.io/afterglow-komplete-kontrol/.
`.github/workflows/pages.yml` rebuilds and publishes it on GitHub Pages every
time `master` changes, with that address passed as `--url`.

The built `site\` also works on any other static host with HTTPS, such as
Netlify or Cloudflare Pages.

The "Windows app" link on the page points to this repo's latest release. Set
`window.KKLEDS_APP_URL` in `webapp/kkleds-web.js` if the app is published
somewhere else.
