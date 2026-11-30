// Afterglow in the browser.
//
// Loads Python (Pyodide) with the same kkleds package the desktop app uses,
// connects the keyboard over WebHID and play-along over Web MIDI, hears the music
// for the Music tab (the sound of a tab or screen you share, or the microphone), keeps your
// settings and saved looks in the browser (IndexedDB), and answers the page's
// /api/... requests locally, so the page itself is the very same file as in the app.
//
// Without a keyboard (or in a browser without WebHID, such as Firefox, Safari
// or any phone) everything still works on the drawing: the engine runs in
// preview mode until a keyboard is connected.
(() => {
  "use strict";
  window.KKLEDS_WEB = true;
  window.KKLEDS_APP_URL = window.KKLEDS_APP_URL || "https://github.com/eliasehmann/afterglow-komplete-kontrol/releases/latest";
  const HAS_HID = "hid" in navigator;
  window.KKLEDS_NO_HID = !HAS_HID;  // the page then explains how to get a real keyboard lit
  const MEDIA = navigator.mediaDevices || {};
  // What the Music tab can listen to here: "share" (the sound of a tab or screen) and "mic".
  window.KKLEDS_SOUND = { share: !!MEDIA.getDisplayMedia && !/Android|iPhone|iPad/i.test(navigator.userAgent), mic: !!MEDIA.getUserMedia };
  const MIC = "Microphone";  // the "device" of the music mode that means the microphone

  const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
  // sha384 of pyodide.js at that address: the browser refuses the file if it was changed.
  const PYODIDE_SRI = "sha384-i3R37b3tF+HWudsUf1VSEOY2YxwSNMqY8DQa9Z0O3xh+NkJ9o+yjcGyIi5huj+nB";
  const NI_VENDOR = 0x17cc;
  const HOME = "/home/pyodide/.kkleds";  // Path.home() / ".kkleds" inside Pyodide

  let py = null, runtime = null, hid = null, midiInput = null;

  // ------------------------------------------------------------------ loading screen
  const STEPS = ["Getting ready", "Loading the light engine", "Loading your looks", "Looking for your keyboard"];
  const overlay = document.createElement("div");
  overlay.setAttribute("role", "status");
  overlay.style.cssText = "position:fixed;inset:0;z-index:50;display:grid;place-items:center;background:#0c0d10;" +
    "color:#eceef2;font:16px system-ui,-apple-system,'Segoe UI',sans-serif;text-align:center;padding:24px";
  overlay.innerHTML = `<div style="width:min(340px,100%)">
    <div style="font-weight:700;font-size:22px;margin-bottom:18px">Afterglow</div>
    <div style="height:6px;border-radius:3px;background:#1c1f26;overflow:hidden">
      <div id="kkBar" style="height:100%;width:4%;border-radius:3px;background:#ff8a3d;transition:width .4s"></div></div>
    <div id="kkLoad" style="margin-top:14px;color:#858c9a;font-size:14px">${STEPS[0]}…</div></div>`;
  const showOverlay = () => document.body.appendChild(overlay);
  if (document.body) showOverlay(); else document.addEventListener("DOMContentLoaded", showOverlay);
  const say = html => { const n = overlay.querySelector("#kkLoad"); if (n) n.innerHTML = html; };
  function step(n, note) {
    const bar = overlay.querySelector("#kkBar");
    if (bar) bar.style.width = Math.round((n + 0.6) / STEPS.length * 100) + "%";
    say(STEPS[n] + "…" + (note ? `<br><span style="font-size:12px">${note}</span>` : ""));
  }

  // ------------------------------------------------------------------ offline cache (service worker)
  // Keeps the page and Python in the browser, so later visits start fast and work offline.
  async function startCache() {
    const local = location.hostname === "localhost" || location.hostname === "127.0.0.1";
    if (!("serviceWorker" in navigator) || (location.protocol !== "https:" && !local)) return;
    try {
      await navigator.serviceWorker.register("sw.js");
      if (!navigator.serviceWorker.controller) {  // first visit: wait a moment so the downloads below get cached
        await Promise.race([
          new Promise(ok => navigator.serviceWorker.addEventListener("controllerchange", ok, { once: true })),
          new Promise(ok => setTimeout(ok, 2000)),
        ]);
      }
    } catch (e) { console.warn("no offline cache", e); }
  }

  // ------------------------------------------------------------------ WebHID
  // Only the newest report per ID is kept while one is in flight, so a busy
  // animation never builds a backlog.
  const pending = new Map();
  let pumping = false;
  async function pump() {
    if (pumping) return;
    pumping = true;
    try {
      while (pending.size && hid) {
        const [id, data] = pending.entries().next().value;
        pending.delete(id);
        try { await hid.sendReport(id, data); }
        catch (e) { console.warn("sendReport failed", e); if (!hid.opened) { hid = null; notify(); } }
      }
    } finally { pumping = false; }
  }
  const bridge = {
    hidDevice: () => (hid && hid.opened ? { vendorId: hid.vendorId, productId: hid.productId, productName: hid.productName } : null),
    sendReport: (id, data) => { pending.set(id, new Uint8Array(data)); pump(); },
    midiName: () => (midiInput ? midiInput.name : null),
    audioSource: () => (sound ? { id: sound.id, name: sound.name, rate: sound.rate } : null),
    audioRead: () => heard(),
    audioStop: id => { if (sound && sound.id === id) stopSound(); },
  };
  function notify() { if (runtime) runtime.hid_changed(); }
  const listening = new WeakSet();
  async function useDevice(d) {
    try {
      if (!d.opened) await d.open();
      if (!listening.has(d)) {  // button presses, for shortcuts on the keyboard itself
        listening.add(d);
        d.addEventListener("inputreport", e => {
          if (runtime && d === hid) runtime.hid_input(e.reportId, Array.from(new Uint8Array(e.data.buffer, e.data.byteOffset, e.data.byteLength)));
        });
      }
      hid = d; pending.clear(); notify();
    } catch (e) { console.warn("could not open", e); }
  }
  async function connectKeyboard() {
    if (!HAS_HID) return;
    const [d] = await navigator.hid.requestDevice({ filters: [{ vendorId: NI_VENDOR }] });
    if (d) await useDevice(d);
  }

  // ------------------------------------------------------------------ Web MIDI (play-along)
  async function enableMidi() {
    if (midiInput) return;
    if (!navigator.requestMIDIAccess) throw new Error("This browser has no MIDI support.");
    const access = await navigator.requestMIDIAccess();
    const inputs = [...access.inputs.values()];
    midiInput = inputs.find(i => /mk2 midi/i.test(i.name))
      || inputs.find(i => /kontrol/i.test(i.name) && !/ext/i.test(i.name))
      || inputs[0] || null;
    if (!midiInput) throw new Error("No MIDI input found.");
    midiInput.onmidimessage = m => { if (runtime) runtime.midi_message(Array.from(m.data)); };
  }

  // ------------------------------------------------------------------ sound (the Music tab)
  // A website can't simply hear the computer, but the browser can share the sound of a tab or
  // of the whole screen with it, and there is the microphone. The sound is mixed to mono in
  // an audio worklet and handed to the engine, which forgets it once it has looked at it.
  // Nothing is recorded, played back or sent anywhere.
  const TAP = `registerProcessor("afterglow-tap", class extends AudioWorkletProcessor {
    constructor() { super(); this.buf = new Float32Array(512); this.n = 0; }
    process(inputs) {
      const ch = inputs[0];
      if (!ch || !ch.length) return true;
      const len = ch[0].length, scale = 1 / ch.length;
      for (let i = 0; i < len; i++) {
        let v = 0;
        for (let c = 0; c < ch.length; c++) v += ch[c][i];
        this.buf[this.n++] = v * scale;
        if (this.n === this.buf.length) { this.port.postMessage(this.buf); this.buf = new Float32Array(512); this.n = 0; }
      }
      return true;
    }
  });`;
  const PLAIN = { echoCancellation: false, noiseSuppression: false, autoGainControl: false };  // music, not a phone call
  let sound = null, soundIds = 0, lastStep = 0;

  function heard() {  // everything since the last call, as one piece
    if (!sound || !sound.chunks.length) return null;
    const out = new Float32Array(sound.held);
    let at = 0;
    for (const c of sound.chunks) { out.set(c, at); at += c.length; }
    sound.chunks = []; sound.held = 0;
    return out;
  }
  function stopSound() {
    const s = sound;
    sound = null;
    if (!s) return;
    s.stream.getTracks().forEach(t => { t.onended = null; t.stop(); });
    s.ctx.close().catch(() => {});
  }
  function soundError(text) { const e = new Error(text); e.friendly = true; return e; }
  async function startSound(kind) {
    let stream;
    if (kind === "mic") {
      if (!MEDIA.getUserMedia) throw soundError("This browser has no microphone to listen with.");
      try { stream = await MEDIA.getUserMedia({ audio: PLAIN }); }
      catch (e) { throw soundError("Allow the microphone in the browser, so the lights can follow what it hears."); }
    } else {
      if (!window.KKLEDS_SOUND.share) throw soundError("This browser can't share its sound. Choose the microphone under “Listen to”.");
      try {
        // The picture is asked for because browsers insist on it; it is thrown away at once.
        stream = await MEDIA.getDisplayMedia({ video: true, audio: { ...PLAIN, suppressLocalAudioPlayback: false }, systemAudio: "include" });
      } catch (e) { throw soundError("Nothing was shared, so there is nothing to listen to."); }
      if (!stream.getAudioTracks().length) {
        stream.getTracks().forEach(t => t.stop());
        throw soundError("That was shared without its sound. Share a tab or the whole screen, and switch on “Also share audio” in the same pop-up.");
      }
      stream.getVideoTracks().forEach(t => { stream.removeTrack(t); t.stop(); });
    }
    let ctx;
    try {
      ctx = new AudioContext();
      const url = URL.createObjectURL(new Blob([TAP], { type: "text/javascript" }));
      try { await ctx.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
      if (ctx.state !== "running") await ctx.resume();
      const tap = new AudioWorkletNode(ctx, "afterglow-tap", { numberOfInputs: 1, numberOfOutputs: 1 });
      const mute = ctx.createGain();
      mute.gain.value = 0;  // heard by the engine only: nothing is played back
      ctx.createMediaStreamSource(stream).connect(tap).connect(mute).connect(ctx.destination);
      const mine = { id: ++soundIds, kind, stream, ctx, rate: ctx.sampleRate, chunks: [], held: 0,
                     name: kind === "mic" ? "the microphone" : "what you shared" };
      tap.port.onmessage = e => {
        if (sound !== mine) return;
        mine.chunks.push(e.data); mine.held += e.data.length;
        while (mine.held > mine.rate * 2) mine.held -= mine.chunks.shift().length;  // nobody listening: keep 2 seconds at most
        // A tab in the background gets its timers slowed down to one a second, and that is where
        // this page usually is while the music plays in another tab. The sound keeps arriving,
        // so it drives the lights too.
        if (runtime && performance.now() - lastStep > 28) stepNow();
      };
      // "Stop sharing" in the browser, the shared tab was closed, or the microphone was unplugged.
      stream.getAudioTracks().forEach(t => { t.onended = () => { if (sound === mine) { stopSound(); if (runtime) runtime.audio_ended(); } }; });
      stopSound();  // what was listened to before
      sound = mine;
    } catch (e) {
      stream.getTracks().forEach(t => t.stop());
      if (ctx) ctx.close().catch(() => {});
      console.warn("no sound", e);
      throw soundError("This browser couldn't listen to that sound.");
    }
  }

  // ------------------------------------------------------------------ storage (saved looks, scenes, settings)
  const syncfs = populate => new Promise((ok, fail) => py.FS.syncfs(populate, err => (err ? fail(err) : ok())));

  // ------------------------------------------------------------------ start
  function loadScript(src, integrity) {
    return new Promise((ok, fail) => {
      const s = document.createElement("script");
      s.src = src; s.crossOrigin = "anonymous";
      if (integrity) s.integrity = integrity;
      s.onload = ok; s.onerror = () => fail(new Error("Couldn't load " + src));
      document.head.appendChild(s);
    });
  }
  function stepNow() {  // let the engine send the next frame; it says how long it can wait for the one after
    lastStep = performance.now();
    try { return runtime.step(); } catch (e) { console.error(e); return 0.02; }
  }
  const ready = (async () => {
    await startCache();
    step(1, "The first visit downloads about 10 MB.");
    await loadScript(PYODIDE + "pyodide.js", PYODIDE_SRI);
    py = await loadPyodide({ indexURL: PYODIDE });
    step(2);
    py.FS.mkdirTree(HOME);
    py.FS.mount(py.FS.filesystems.IDBFS, {}, HOME);
    await syncfs(true);
    const zip = await (await fetch("kkleds.zip", { cache: "no-cache" })).arrayBuffer();
    py.unpackArchive(zip, "zip", { extractDir: "/lib/kkleds-web" });
    py.runPython("import sys; sys.path.insert(0, '/lib/kkleds-web')");
    runtime = py.pyimport("kkleds.browser").Runtime(bridge);

    if (HAS_HID) {
      step(3);
      // A keyboard allowed on an earlier visit reconnects without the pop-up.
      const known = (await navigator.hid.getDevices()).find(d => d.vendorId === NI_VENDOR);
      if (known) await useDevice(known);
      navigator.hid.addEventListener("connect", e => { if (!hid && e.device.vendorId === NI_VENDOR) useDevice(e.device); });
      navigator.hid.addEventListener("disconnect", e => { if (e.device === hid) { hid = null; pending.clear(); notify(); } });
    }

    (function loop() {
      setTimeout(loop, Math.max(4, stepNow() * 1000));
    })();
    setInterval(() => syncfs(false).catch(() => {}), 3000);
    window.addEventListener("pagehide", () => syncfs(false).catch(() => {}));
    overlay.remove();
  })();
  ready.catch(e => {
    console.error(e);
    say("Afterglow couldn't start: " + String(e.message || e).replace(/</g, "&lt;") +
        '<br><br><a style="color:#ff8a3d" href="">Try again</a> &nbsp;·&nbsp; ' +
        `<a style="color:#ff8a3d" href="${window.KKLEDS_APP_URL}">Get the Windows app</a>`);
  });

  // ------------------------------------------------------------------ the page's /api/... calls
  const realFetch = window.fetch.bind(window);
  const reply = (code, obj) => new Response(JSON.stringify(obj), { status: code, headers: { "Content-Type": "application/json" } });
  window.fetch = async (input, opts = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    if (!url.pathname.startsWith("/api/")) return realFetch(input, opts);
    await ready;
    const method = (opts.method || "GET").toUpperCase(), path = url.pathname, body = opts.body || "";
    if (path === "/api/connect") {
      try { await connectKeyboard(); } catch (e) { /* closed the pop-up */ }
    }
    if (path === "/api/play" && JSON.parse(body || "{}").enabled) {
      try { await enableMidi(); }
      catch (e) { return reply(400, { error: "Allow MIDI access in the browser to light up what you play." }); }
    }
    if (path === "/api/mode" && JSON.parse(body || "{}").mode === "song" && !midiInput) {
      // a song hears the keyboard by itself; without a keyboard its notes are clicked on the drawing
      const now = JSON.parse(runtime.api("GET", "/api/state", "")).body;
      if (!now.dry_run) { try { await enableMidi(); } catch (e) { /* not allowed, or no MIDI: the drawing still works */ } }
    }
    if (path === "/api/mode" && JSON.parse(body || "{}").mode === "music") {
      // the browser asks what to share (or for the microphone) the first time, and when the source changes
      const kind = JSON.parse(body).device === MIC ? "mic" : "share";
      if (!sound || sound.kind !== kind) {
        try { await startSound(kind); }
        catch (e) { return reply(400, { error: e.friendly ? e.message : "This browser couldn't listen to the sound." }); }
      }
    }
    const res = JSON.parse(runtime.api(method, path + url.search, body));
    return reply(res.code, res.body);
  };
})();
