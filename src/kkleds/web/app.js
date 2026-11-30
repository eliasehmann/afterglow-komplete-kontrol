// Afterglow: the page. It talks to the engine through /api/... (see api.py).
"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const OFF = "#22252c";
const WEB = !!window.KKLEDS_WEB;  // set by the web version (webapp/kkleds-web.js)
const MOTION_LABEL = { still: "Still", flow: "Flow", waves: "Waves", pulse: "Pulse", flicker: "Flicker", twinkle: "Twinkle" };
let info = null, state = null, speed = 1, brightness = "high";
let custom = { colors: ["red", "orange", "fuchsia"], motion: "flow", name: null };
const hexMap = {};

// A short message at the bottom. `action` = [label, fn] adds a button to it, for example an undo.
function toast(msg, good, action) {
  const t = $("#toast"); t.textContent = ""; t.className = good ? "good" : "";
  t.setAttribute("role", good ? "status" : "alert");  // read out by screen readers; problems interrupt
  t.appendChild(Object.assign(document.createElement("span"), { textContent: msg }));
  if (action) {
    const b = document.createElement("button"); b.textContent = action[0];
    b.onclick = () => { t.style.display = "none"; action[1](); };
    t.appendChild(b);
  }
  t.style.display = "flex";
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.style.display = "none"), action ? 8000 : good ? 2500 : 5000);
}
// `fail` gets the message when it didn't work (default: show it).
async function post(path, body, fail) {
  try {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-KKLeds": "1" }, body: JSON.stringify(body || {}) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    if (j.state) render(j.state);
    return j;
  } catch (e) { (fail || toast)(e.message); return null; }
}
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const lit = h => h && h !== "#000000";
const hexOf = spec => (spec === "off" ? "#000000" : String(spec).startsWith("#") ? spec : hexMap[spec] || "#888888");
function el(tag, cls, attrs) { const e = document.createElement(tag); if (cls) e.className = cls; if (attrs) Object.assign(e.dataset, attrs); return e; }

function paint(node, hex) {  // LED dots and strip segments
  node.style.background = lit(hex) ? hex : OFF;
  node.style.boxShadow = lit(hex) ? `0 0 10px ${hex}, 0 0 2px ${hex}` : "none";
}
function paintButton(node, hex) {  // panel buttons: lit like the real backlight
  if (lit(hex)) {
    const n = parseInt(hex.slice(1), 16), lum = (0.3 * (n >> 16) + 0.59 * (n >> 8 & 255) + 0.11 * (n & 255)) / 255;
    node.style.background = hex; node.style.borderColor = hex;
    node.style.boxShadow = `0 0 12px ${hex}99`; node.style.color = lum > 0.45 ? "#111" : "#eee";
  } else {
    node.style.background = node.style.borderColor = node.style.boxShadow = node.style.color = "";
  }
}

// ------------------------------------------------------------------ building the drawing
// The drawing is laid out 1060px wide. In a narrower window it is zoomed down to fit,
// instead of scrolling sideways.
const STAGE_WIDTH = 1060;
function fitStage() {
  const stage = $("#stage"), cs = getComputedStyle(stage);
  const room = stage.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  $("#fit").style.zoom = room > 0 && room < STAGE_WIDTH ? room / STAGE_WIDTH : "";
}
if ("ResizeObserver" in window) new ResizeObserver(fitStage).observe($("#stage"));
else window.addEventListener("resize", fitStage);
function buildStage() {
  const leds = $("#leds"), keys = $("#keys");
  leds.innerHTML = keys.innerHTML = "";
  const k = info.keys;
  if (k) {
    k.black.forEach((_b, i) => { const d = el("div", "", { i }); d.title = k.names[i]; leds.appendChild(d); });
    const whites = k.black.filter(b => !b).length, w = 100 / whites;
    let wi = 0;
    k.black.forEach((isBlack, i) => {
      const d = el("div", isBlack ? "b" : "w", { i }); d.title = k.names[i];
      if (!isBlack && /^C-?\d/.test(k.names[i])) d.dataset.c = k.names[i];  // shown while a song is practised
      if (isBlack) { d.style.left = `calc(${wi * w}% - ${w * 0.3}%)`; d.style.width = `${w * 0.6}%`; } else wi++;
      keys.appendChild(d);
    });
  }
  buildPanel();
}

function hwButton(item) {
  const b = el("div", "hw" + (item.slot === null ? " dummy" : ""));
  b.textContent = item.label;
  if (item.slot === null) b.title = `${item.label}: lit by the keyboard itself`;
  else {
    b.dataset.slot = item.slot; b.dataset.name = item.name; b.dataset.kind = item.kind;
    b.title = item.kind === "single colour" ? `${item.label}: white light only (brightness)` : `${item.label}: any colour`;
  }
  return b;
}
// What a white-only LED shows for a brush: white at the brush's brightness.
function whiteFor(spec) {
  const hex = hexOf(spec);
  if (!lit(hex)) return "#000000";
  const m = /:(\d|pastel)$/.exec(spec);
  let level;
  if (m) level = m[1] === "pastel" ? 2 : Math.min(2, +m[1]);
  else {
    const n = parseInt(hex.slice(1), 16), v = Math.max(n >> 16, n >> 8 & 255, n & 255) / 255;
    level = Math.round(v * 3) - 1;
    if (level < 0) return "#000000";
    level = Math.min(2, level);
  }
  return hexMap["white:" + level] || "#ffffff";
}
function renderBlock(block) {
  const b = info.buttons;
  const wrap = el("div", "pblock" + (block.display ? " display" : "") + (block.gap ? " gap" : "") + (block.size ? " size-" + block.size : ""));
  if (block.title) wrap.appendChild(Object.assign(el("div", "ptitle"), { textContent: block.title }));
  const many = (cls, n) => { const s = el("div", cls + "s"); for (let i = 0; i < n; i++) s.appendChild(el("div", cls)); return s; };
  if (block.type === "buttons") {
    block.rows.forEach(r => { const row = el("div", "prow"); r.forEach(it => row.appendChild(hwButton(it))); wrap.appendChild(row); });
  } else if (block.type === "strip") {
    if (!b.strip.length) return null;
    const s = el("div", "hwstrip");
    b.strip.forEach((_slot, n) => s.appendChild(el("div", "", { k: n })));
    wrap.style.width = "100%"; wrap.appendChild(s);
  } else if (block.type === "screens") wrap.appendChild(many("screen", block.count || 1));
  else if (block.type === "knobs") wrap.appendChild(many("knob", block.count || 8));
  else if (block.type === "wheels") wrap.appendChild(many("wheel", block.count || 2));
  else if (block.type === "encoder") {
    const e = el("div", "enc"); e.appendChild(el("div", "core"));
    ["up", "down", "left", "right"].forEach(d => { if (block[d]) { const h = hwButton(block[d]); h.classList.add(d); e.appendChild(h); } });
    wrap.appendChild(e);
  }
  return wrap;
}
function buildPanel() {
  const box = $("#panel"), side = $("#side");
  box.innerHTML = side.innerHTML = "";
  const p = info.panel, b = info.buttons;
  box.style.display = b ? "" : "none";
  side.style.display = p && p.side.length ? "" : "none";
  if (!b) return;
  if (!p) {  // no drawing in the profile: plain button rows
    const col = el("div", "pcol"), row = el("div", "prow");
    row.style.flexWrap = "wrap";
    b.leds.forEach(l => row.appendChild(hwButton({ ...l, label: l.name.replace(/_/g, " ").toUpperCase() })));
    col.appendChild(row);
    const strip = renderBlock({ type: "strip", title: "Touch strip" });
    if (strip) col.appendChild(strip);
    box.appendChild(col);
    return;
  }
  p.columns.forEach(column => {
    const col = el("div", "pcol" + (column.some(x => x.type === "screens") ? " grow" : ""));
    column.forEach(block => { const node = renderBlock(block); if (node) col.appendChild(node); });
    box.appendChild(col);
  });
  p.side.forEach(block => { const node = renderBlock(block); if (node) side.appendChild(node); });
}

// ------------------------------------------------------------------ tiles
const PREVIEW_LEDS = 28;
function setLeds(sw, hexes) {
  [...sw.children].forEach((d, i) => {
    const h = hexes[i];
    d.style.background = lit(h) ? h : "";
    d.style.boxShadow = lit(h) ? `0 0 6px ${h}` : "";
  });
}
// swatch: an array of colours (static look) or a string key into /api/previews (live scene)
// actions: [[label, fn, "danger"?], ...] go into the tile's "more" menu
function tile(name, desc, swatch, onClick, actions) {
  const t = el("div", "tile"), b = el("button", "tmain");
  b.type = "button"; b.setAttribute("aria-pressed", "false");
  b.innerHTML = `<span class="sw"></span>
                 <span class="txt"><b>${esc(name)}</b><span class="desc">${esc(desc)}</span><span class="playing">● Playing</span></span>`;
  const sw = b.querySelector(".sw");
  if (swatch) {
    for (let i = 0; i < PREVIEW_LEDS; i++) sw.appendChild(document.createElement("i"));
    if (Array.isArray(swatch)) setLeds(sw, swatch); else sw.dataset.pv = swatch;
  }
  b.onclick = onClick;
  t.appendChild(b);
  if (actions) {
    const more = el("button", "more"); more.type = "button"; more.textContent = "…";
    more.setAttribute("aria-label", `More for ${name}`); more.setAttribute("aria-haspopup", "menu"); more.setAttribute("aria-expanded", "false");
    more.onclick = () => (menu && menu.opener === more ? closeMenu() : openMenu(more, actions));
    t.appendChild(more);
  }
  return t;
}
const mark = (t, on) => { t.classList.toggle("on", on); t.firstElementChild.setAttribute("aria-pressed", on); };
const setOn = (b, on) => { b.classList.toggle("on", on); b.setAttribute("aria-checked", on); };
const glide = node => node.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "nearest" });

// ------------------------------------------------------------------ the "more" menu of a tile
let menu = null;
function closeMenu(refocus) {
  if (!menu) return;
  const opener = menu.opener;
  menu.remove(); menu = null;
  opener.setAttribute("aria-expanded", "false");
  if (refocus) opener.focus();
}
// Show `node` as a pop-up under `opener`. One at a time; a click elsewhere or Escape closes it.
function popUp(opener, node) {
  closeMenu();
  menu = node; menu.opener = opener;
  document.body.appendChild(menu);
  const r = opener.getBoundingClientRect();
  menu.style.top = r.bottom + window.scrollY + 6 + "px";
  menu.style.left = Math.max(8, Math.min(r.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8)) + window.scrollX + "px";
  opener.setAttribute("aria-expanded", "true");
}
function openMenu(opener, items) {
  const box = el("div", "menu"); box.setAttribute("role", "menu");
  items.forEach(([label, fn, kind]) => {
    const b = el("button", kind || ""); b.type = "button"; b.setAttribute("role", "menuitem"); b.textContent = label;
    b.onclick = () => { closeMenu(); fn(); };
    box.appendChild(b);
  });
  popUp(opener, box);
  box.firstChild.focus();
}
document.addEventListener("pointerdown", e => { if (menu && !menu.contains(e.target) && e.target !== menu.opener) closeMenu(); });
document.addEventListener("keydown", e => {
  if (!menu) return;
  const isMenu = menu.getAttribute("role") === "menu";
  const items = [...menu.children], at = items.indexOf(document.activeElement);
  if (e.key === "Escape" || (e.key === "Tab" && isMenu)) { closeMenu(true); if (e.key === "Escape") e.preventDefault(); }
  else if (isMenu && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
    e.preventDefault();
    items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
  }
});

// ------------------------------------------------------------------ how pressed keys light up
const STYLE_LABEL = { plain: "Plain", velocity: "Velocity", ripple: "Ripple", trail: "Trail" };
const STYLE_HINT = {
  plain: "The keys you press light up in the colour below.",
  velocity: "Soft notes are blue, hard notes are red.",
  ripple: "Every note sends a wave along the keyboard.",
  trail: "Keys fade out slowly after you let go.",
};
function openPlayOptions() {
  const box = el("div", "menu panel"); box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "How pressed keys light up");
  const add = (tag, cls, text) => { const n = el(tag, cls); if (text) n.textContent = text; box.appendChild(n); return n; };
  add("div", "ptl", "Pressed keys");
  const seg = add("div", "seg"); seg.setAttribute("role", "radiogroup"); seg.setAttribute("aria-label", "Style");
  info.play_styles.forEach(style => {
    const b = el("button", "", { style }); b.type = "button"; b.setAttribute("role", "radio"); b.textContent = STYLE_LABEL[style] || style;
    b.onclick = async () => { await post("/api/play", { style }); markPlayOptions(); };
    seg.appendChild(b);
  });
  add("div", "hint").id = "playHint";
  add("div", "ptl", "Colour");
  const pal = add("div", "pal"); pal.id = "playPal";
  info.custom_palette.forEach(p => {
    const b = el("button", "", { spec: p.spec }); b.type = "button"; b.style.background = p.hex;
    b.title = p.spec.replace("_", " "); b.setAttribute("aria-label", b.title);
    b.onclick = async () => { await post("/api/play", { color: p.spec }); markPlayOptions(); };
    pal.appendChild(b);
  });
  popUp($("#playOpts"), box);
  markPlayOptions();
  seg.querySelector(".on, button").focus();
}
function markPlayOptions() {
  if (!menu || !menu.classList.contains("panel") || !state) return;
  const play = state.play;
  menu.querySelectorAll(".seg button").forEach(b => setOn(b, b.dataset.style === play.style));
  menu.querySelectorAll("#playPal button").forEach(b => b.classList.toggle("sel", b.dataset.spec === play.color));
  menu.querySelector("#playPal").classList.toggle("off", play.style === "velocity");  // velocity picks its own colours
  menu.querySelector("#playHint").textContent = STYLE_HINT[play.style] || "";
}

// ------------------------------------------------------------------ sharing: links, files, import
// A link is the website's address plus "#share=<the look>". What follows "#" stays in the browser.
const SITE_URL = WEB ? location.href.split("#")[0] : (window.KKLEDS_SITE_URL || "https://eliasehmann.github.io/afterglow-komplete-kontrol/");
const WHAT = { scene: "scene", look: "look" };
async function shareLink(kind, name) {
  const res = await post("/api/share/export", { kind, name });
  if (!res) return;
  const link = SITE_URL + "#share=" + res.token;
  try {
    await navigator.clipboard.writeText(link);
    toast(`Link copied. Whoever opens it gets this ${WHAT[kind]}.`, true);
  } catch (e) { showLink(link); }  // no clipboard access: show it, ready to copy by hand
}
function showLink(link) {
  const box = el("div", "menu panel"); box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Link to share");
  box.appendChild(Object.assign(el("div", "ptl"), { textContent: "Copy this link" }));
  const field = Object.assign(document.createElement("input"), { type: "text", readOnly: true, value: link });
  field.setAttribute("aria-label", "Link to share");
  box.appendChild(field);
  popUp($("#more"), box);
  field.focus(); field.select();
}
async function exportFile(kind, name) {
  const res = await post("/api/share/export", { kind, name });
  if (!res) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(res.item, null, 2) + "\n"], { type: "application/json" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: `${res.item.name}.afterglow.json` });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
// item: a pasted link or the text of a file
async function importItem(item) {
  const res = await post("/api/share/import", { item });
  if (!res) return false;
  await loadInfo();
  const { kind, name } = res.item;
  showTab(kind === "scene" ? "scenes" : "looks");
  if (kind === "scene") { const c = info.custom_scenes.find(x => x.name === name); if (c) playSaved(c); }
  else post("/api/mode", { mode: "preset", name });
  toast(`Added “${name}” to your ${WHAT[kind]}s`, true);
  return true;
}
function openImport() {
  const box = el("div", "menu panel"); box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Import a look or scene");
  box.appendChild(Object.assign(el("div", "ptl"), { textContent: "Import a look or scene" }));
  const field = Object.assign(document.createElement("input"), { type: "text", placeholder: "Paste a link someone shared" });
  field.setAttribute("aria-label", "Paste a link someone shared");
  box.appendChild(field);
  const acts = el("div", "acts");
  const go = Object.assign(el("button", "primary"), { type: "button", textContent: "Import" });
  const pick = Object.assign(document.createElement("button"), { type: "button", textContent: "Choose a file…" });
  const file = Object.assign(document.createElement("input"), { type: "file", accept: ".json,application/json", hidden: true });
  acts.append(go, pick, file); box.appendChild(acts);
  box.appendChild(Object.assign(el("div", "hint"), { textContent: "Links and files come from Share link and Export file in the … menu of your own scenes and looks." }));
  const run = async item => { if (item && await importItem(item)) closeMenu(); };
  go.onclick = () => (field.value.trim() ? run(field.value.trim()) : toast("Paste a link first, or choose a file"));
  field.onkeydown = e => { if (e.key === "Enter") go.onclick(); };
  pick.onclick = () => file.click();
  file.onchange = async () => { if (file.files[0]) run(await file.files[0].text()); };
  popUp($("#more"), box);
  field.focus();
}

// A link was opened: show what was shared straight away, and offer to keep it.
let shared = null;
async function openSharedLink() {
  const m = /share=([\w-]+)/.exec(location.hash);
  if (!m) return;
  const res = await post("/api/share/open", { item: m[1] });
  if (res) { shared = { token: m[1], ...res.item }; showTab(shared.kind === "scene" ? "scenes" : "looks"); }
  forgetLink();
}
function forgetLink() { try { history.replaceState(null, "", location.pathname + location.search); } catch (e) { /* stays in the address */ } }
async function keepShared() { const item = shared.token; shared = null; await importItem(item); }

// ------------------------------------------------------------------ shortcuts on the keyboard's own buttons
const nice = name => name.replace(/_/g, " ").toUpperCase();
function openShortcuts() {
  const box = el("div", "menu panel"); box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Shortcuts on the keyboard");
  const add = (tag, cls, text) => { const n = el(tag, cls); if (text) n.textContent = text; box.appendChild(n); return n; };
  add("div", "ptl", "Shortcuts on the keyboard");
  if (!info.shortcuts.length) {
    add("div", "hint", "Afterglow doesn't know this keyboard's buttons yet. It can learn them: run “kkleds input-probe” once " +
      "and press each button when asked. After that, holding SHIFT with a button changes the scene or the brightness.");
  } else {
    const sw = add("button", "switch"); sw.type = "button"; sw.setAttribute("role", "switch");
    sw.innerHTML = '<span class="tg"></span>Use the keyboard\'s buttons';
    setOn(sw, state.shortcuts.enabled);
    sw.onclick = async () => { const on = !state.shortcuts.enabled; if (await post("/api/shortcuts", { enabled: on })) setOn(sw, on); };
    const list = add("div", "keys2");
    info.shortcuts.forEach(k => {
      list.appendChild(Object.assign(el("span", "combo"), { textContent: `${nice(k.modifier)} + ${nice(k.button)}` }));
      list.appendChild(Object.assign(el("span"), { textContent: k.label }));
    });
  }
  popUp($("#more"), box);
  (box.querySelector("button") || $("#more")).focus();
}

// ------------------------------------------------------------------ timers: sleep, shuffle, quiet hours, lock
const SLEEP_CHOICES = [0, 15, 30, 60, 120];
function openTimers() {
  const box = el("div", "menu panel timers"); box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Timers");
  const add = (parent, tag, cls, text) => { const n = el(tag, cls); if (text) n.textContent = text; parent.appendChild(n); return n; };
  const toggle = (label, isOn, change) => {
    const b = add(box, "button", "switch"); b.type = "button"; b.setAttribute("role", "switch");
    b.appendChild(el("span", "tg")); b.appendChild(document.createTextNode(label));
    b.refresh = () => setOn(b, isOn());
    b.onclick = async () => { await post("/api/auto", change(!isOn())); markTimers(); };
    return b;
  };
  add(box, "div", "ptl", "Sleep timer");
  const seg = add(box, "div", "seg"); seg.id = "sleepSeg"; seg.setAttribute("role", "radiogroup"); seg.setAttribute("aria-label", "Lights off after");
  SLEEP_CHOICES.forEach(min => {
    const b = add(seg, "button", "", min ? (min < 60 ? `${min} min` : `${min / 60} h`) : "Off");
    b.type = "button"; b.dataset.min = min; b.setAttribute("role", "radio");
    // set after the answer: a refresh that lands in between still sees "no timer" and would reset it
    b.onclick = async () => { if (await post("/api/auto", { sleep_minutes: min })) sleepChoice = min; markTimers(); };
  });
  add(box, "div", "hint").id = "sleepHint";

  add(box, "div", "ptl", "While a scene plays");
  toggle("Change the scene by itself", () => state.auto.shuffle.enabled, on => ({ shuffle: { enabled: on } }));
  const every = add(box, "label", "line", "every ");
  const sel = add(every, "select"); sel.id = "shuffleEvery";
  [1, 2, 5, 10, 30, 60].forEach(m => sel.appendChild(Object.assign(document.createElement("option"), { value: m, textContent: m === 1 ? "minute" : `${m} minutes` })));
  sel.onchange = () => post("/api/auto", { shuffle: { minutes: +sel.value } });

  add(box, "div", "ptl", "Quiet hours");
  toggle("Dim the lights at night", () => state.auto.quiet.enabled, on => ({ quiet: { enabled: on } }));
  const times = add(box, "div", "line");
  ["from", "to"].forEach(key => {
    const lab = add(times, "label", "", key === "from" ? "from " : " to ");
    const t = add(lab, "input"); t.type = "time"; t.id = "quiet-" + key;
    t.onchange = () => { if (t.value) post("/api/auto", { quiet: { [key]: t.value } }); };
  });
  add(box, "div", "hint").id = "quietHint";

  if (state.auto.lock_supported) {
    add(box, "div", "ptl", "When the PC is locked");
    toggle("Turn the lights off until I'm back", () => state.auto.lock_off, on => ({ lock_off: on }));
  }
  popUp($("#more"), box);
  markTimers(true);
  seg.querySelector(".on, button").focus();
}
let sleepChoice = 0;  // which button started the running timer (the engine only knows the time left)
function markTimers(fill) {
  if (!menu || !menu.classList.contains("timers") || !state) return;
  const a = state.auto;
  if (a.sleep_left === null) sleepChoice = 0;
  menu.querySelectorAll("#sleepSeg button").forEach(b => setOn(b, +b.dataset.min === sleepChoice && (sleepChoice === 0 || a.sleep_left !== null)));
  const left = a.sleep_left;
  menu.querySelector("#sleepHint").textContent = left === null ? "The lights stay on."
    : left >= 90 ? `Lights off in ${Math.round(left / 60)} minutes.` : `Lights off in ${left} seconds.`;
  menu.querySelectorAll(".switch").forEach(b => b.refresh && b.refresh());
  menu.querySelector("#quietHint").textContent = a.quiet.active ? "Quiet hours are on now: the lights are at low brightness." : "Low brightness between these times.";
  if (fill) {  // only when opening: never overwrite what is being typed
    menu.querySelector("#shuffleEvery").value = a.shuffle.minutes;
    menu.querySelector("#quiet-from").value = a.quiet.from; menu.querySelector("#quiet-to").value = a.quiet.to;
  }
}

// Deleting doesn't ask first: it happens, and the message offers to undo it.
async function deleteScene(c) {
  if (!await post("/api/scenes/delete", { name: c.name })) return;
  await loadInfo();
  toast(`Deleted “${c.name}”`, true, ["Undo", async () => {
    if (await post("/api/scenes/save", { name: c.name, colors: c.colors, motion: c.motion })) loadInfo();
  }]);
}
async function deleteLook(p) {
  const res = await post("/api/presets/delete", { name: p.name });
  if (!res) return;
  await loadInfo();
  toast(`Deleted “${p.title}”`, true, ["Undo", async () => {
    if (await post("/api/presets/import", { name: p.name, data: res.deleted })) loadInfo();
  }]);
}

function buildTiles() {
  const sc = $("#scenes"); sc.innerHTML = "";
  const add = tile("New scene", "Your colours, your motion", null, () => openEditor(null));
  add.classList.add("add"); add.dataset.custom = ""; add.querySelector(".sw").textContent = "+";
  sc.appendChild(add);
  info.scenes.forEach(s => { const t = tile(s.name, s.description, s.id, () => playScene(s.id)); t.dataset.scene = s.id; sc.appendChild(t); });

  const mine = $("#mine"); mine.innerHTML = "";
  $("#mineTitle").style.display = mine.style.display = info.custom_scenes.length ? "" : "none";
  info.custom_scenes.forEach(c => {
    const t = tile(c.name, MOTION_LABEL[c.motion] || c.motion, "custom:" + c.name, () => playSaved(c), [
      ["Edit", () => openEditor(c)],
      ["Share link", () => shareLink("scene", c.name)],
      ["Export file", () => exportFile("scene", c.name)],
      ["Delete", () => deleteScene(c), "danger"],
    ]);
    t.dataset.custom = c.name; mine.appendChild(t);
  });

  const lk = $("#looks"); lk.innerHTML = "";
  const pt = tile("Paint a new look", "Every key, the strip and buttons", null, () => showTab("paint"));
  pt.classList.add("add"); pt.querySelector(".sw").textContent = "✎";
  lk.appendChild(pt);
  info.presets.forEach(p => {
    const load = () => post("/api/mode", { mode: "preset", name: p.name });
    const actions = p.source !== "saved" ? null : [
      ["Edit", () => editLook(p)],
      ["Share link", () => shareLink("look", p.name)],
      ["Export file", () => exportFile("look", p.name)],
      ["Delete", () => deleteLook(p), "danger"],
    ];
    const t = tile(p.title, p.source === "saved" ? "Your look" : "Static look", p.swatch, load, actions);
    t.dataset.preset = p.name; lk.appendChild(t);
  });

  const seg = $("#bright"); seg.innerHTML = "";
  info.brightness.forEach(level => {
    const b = document.createElement("button"); b.textContent = level[0].toUpperCase() + level.slice(1); b.dataset.level = level;
    b.setAttribute("role", "radio");
    b.onclick = () => { brightness = level; markBrightness(); post("/api/brightness", { level }); };
    seg.appendChild(b);
  });
  markBrightness();
  watchPreviews();
}
function markBrightness() { $$("#bright button").forEach(b => setOn(b, b.dataset.level === brightness)); }

// ------------------------------------------------------------------ custom scene editor
function buildEditor() {
  info.custom_palette.forEach(p => (hexMap[p.spec] = p.hex));
  const pal = $("#edPal"); pal.innerHTML = "";
  info.custom_palette.forEach(p => {
    const b = document.createElement("button"); b.style.background = p.hex; b.title = p.spec.replace("_", " ");
    b.setAttribute("aria-label", "Add " + b.title);
    b.onclick = () => addColour(p.spec);
    pal.appendChild(b);
  });
  const seg = $("#edMotion"); seg.innerHTML = "";
  info.motions.forEach(m => {
    const b = document.createElement("button"); b.textContent = MOTION_LABEL[m] || m; b.dataset.motion = m;
    b.setAttribute("role", "radio");
    b.onclick = () => { custom.motion = m; renderEditor(); playCustom(); };
    seg.appendChild(b);
  });
}
function renderEditor() {
  $("#edTitle").textContent = custom.name ? `Editing “${custom.name}”` : "New scene";
  const box = $("#edColours"); box.innerHTML = "";
  custom.colors.forEach((c, i) => {
    const b = el("button", "col"); b.style.background = hexOf(c); b.title = "Remove";
    b.setAttribute("aria-label", `Remove colour ${i + 1} of ${custom.colors.length}`);
    b.onclick = () => { if (custom.colors.length > 1) { custom.colors.splice(i, 1); renderEditor(); playCustom(); } };
    box.appendChild(b);
  });
  $$("#edMotion button").forEach(b => setOn(b, b.dataset.motion === custom.motion));
}
function addColour(spec) {
  if (custom.colors.length >= 8) return toast("Up to 8 colours");
  custom.colors.push(spec); renderEditor(); playCustom();
}
function openEditor(saved) {
  showTab("scenes");
  if (saved) custom = { colors: saved.colors.slice(), motion: saved.motion, name: saved.name };
  $("#edName").value = custom.name || "";
  $("#editor").classList.add("open");
  renderEditor(); playCustom();
  glide($("#editor"));
}
function playCustom() {
  return post("/api/mode", { mode: "scene", scene: "custom", colors: custom.colors, motion: custom.motion, name: custom.name, speed });
}
function closeEditor() { $("#editor").classList.remove("open"); }
function playSaved(c) { closeEditor(); custom = { colors: c.colors.slice(), motion: c.motion, name: c.name }; renderEditor(); playCustom(); }

// ------------------------------------------------------------------ paint your own look
// The painting is kept here as colour names ("red:2", "#ff8800", "off"): paintKeys[] per key and
// paintButtons[] per LED of the button report. /api/design gives the engine's copy, as designed
// (not as dimmed by the brightness setting).
const brushes = { a: "red:2", b: "blue:2" };  // b is only the far end of a gradient
let slot = "a";            // which of the two the palette sets
let tool = "brush";        // brush | range | gradient | pick
let everyOctave = false;   // the brush paints the same note in every octave
let paintKeys = [], paintButtons = [], lastLocal = 0, keyTimer = null, pending = {}, btnTimer = null;
let dragging = false, lastHit = null;
let strokeFrom = null, strokeBase = null;  // where the current stroke began, and the keys before it
let paintLive = false;     // the keyboard is showing the painting (set with the first stroke)
let starting = null;       // the promise of a start that's still under way
let paintFrom = "paint";   // the tab a click on the drawing came from, for "Back to ..."
const undoStack = [], redoStack = [];
const SEND_EVERY = 35;     // ms between updates while painting
const TOOL_HINT = {
  brush: "Click or drag on the keys, the touch strip and the buttons of the drawing above.",
  range: "Drag from one key to another: every key in between gets the colour. Good for splitting the keyboard into zones.",
  gradient: "Drag from one key to another: the keys in between blend from the first colour to the second.",
  pick: "Click a key or a button on the drawing to take its colour.",
};

function buildPainter() {
  info.palette.forEach(h => h.levels.forEach(l => (hexMap[l.spec] = l.hex)));
  const g = $("#pPal"); g.innerHTML = "";
  for (let row = 0; row < 4; row++) {
    info.palette.forEach(h => {
      const l = h.levels[row], b = document.createElement("button");
      b.style.background = l.hex; b.title = l.spec.replace("_", " "); b.dataset.spec = l.spec;
      b.setAttribute("aria-label", "Colour: " + b.title);
      b.onclick = () => setBrush(l.spec);
      g.appendChild(b);
    });
  }
  $("#pBtnRow").style.display = info.buttons ? "" : "none";
  $("#pKeyRow").style.display = info.keys ? "" : "none";
  setTool(tool);
}
function setBrush(spec) {
  brushes[slot] = spec;
  markBrush();
}
function markBrush() {
  [["a", "#pBrush"], ["b", "#pBrush2"]].forEach(([key, sel]) => {
    const chip = $(sel), hex = hexOf(brushes[key]);
    chip.style.background = lit(hex) ? hex : OFF;
    chip.classList.toggle("sel", slot === key && tool === "gradient");
  });
  $$("#pPal button").forEach(b => b.classList.toggle("sel", b.dataset.spec === brushes[slot]));
  $("#pOff").classList.toggle("sel", brushes[slot] === "off");
}
function setTool(name) {
  tool = name;
  if (tool !== "gradient") slot = "a";
  $$("#pTool button").forEach(b => setOn(b, b.dataset.tool === tool));
  $("#pBrush2").hidden = tool !== "gradient";
  $("#pToolHint").textContent = TOOL_HINT[tool];
  $("#stage").classList.toggle("picking", tool === "pick");
  markBrush();
}
function markUndo() {
  $("#pUndo").disabled = !undoStack.length;
  $("#pRedo").disabled = !redoStack.length;
}

const getDesign = async () => (await fetch("/api/design")).json();
// Painting starts with the first stroke, not when the Paint tab opens: looking at the tools
// never changes the lights. `quiet` leaves out the "back to ..." message.
const STILL = ["preset", "scale", "solid", "gradient", "piano", "layers"];
function ensurePaintMode(quiet) {
  if (paintLive || !state) return starting || Promise.resolve();
  paintLive = true; lastLocal = Date.now();
  undoStack.length = redoStack.length = 0; markUndo();
  starting = (async () => {
    const before = state.mode, count = info.keys ? info.keys.count : 0;
    if (info.keys) {
      // paint on top of a still look, or carry on after a reload: take over what the engine has
      if (STILL.includes(before.mode) || (before.mode === "custom" && paintKeys.length !== count)) paintKeys = (await getDesign()).keys;
      else if (paintKeys.length !== count) paintKeys = info.keys.black.map(() => "off");  // a scene was playing: start blank
      if (before.mode !== "custom") await sendKeys();  // switch the keyboard to the painting (stops any scene)
    }
    paintButtons = (await getDesign()).buttons;  // asked after the switch: a scene's own button colours are gone by now
    lastLocal = Date.now();
    if (!quiet && before.mode !== "custom" && before.mode !== "off") {
      const from = paintFrom;
      toast("Now showing your painting", true, ["Back to " + labelOf(before), () => {
        paintLive = false; post("/api/mode", before); showTab(from);
      }]);
    }
  })().finally(() => { starting = null; });
  return starting;
}
async function editLook(p) {
  if (!await post("/api/mode", { mode: "preset", name: p.name })) return;
  showTab("paint");
  $("#pName").value = p.name;
  paintLive = false; await ensurePaintMode(true);
  glide($("#stage"));
}

// -- sending
function sendKeys() { clearTimeout(keyTimer); keyTimer = null; return post("/api/mode", { mode: "custom", keys: paintKeys }); }
function flushButtons() {
  clearTimeout(btnTimer); btnTimer = null;
  if (!Object.keys(pending).length) return null;
  const map = pending; pending = {};
  return post("/api/buttons", { assign: map });
}

// -- changing the painting (here and on the drawing; the keyboard follows a moment later)
function setKeys(next) {
  const leds = $$("#leds div");
  next.forEach((spec, i) => {
    if (spec === paintKeys[i]) return;
    paintKeys[i] = spec;
    if (leds[i]) paint(leds[i], hexOf(spec));
  });
  lastLocal = Date.now();
  if (!keyTimer) keyTimer = setTimeout(sendKeys, SEND_EVERY);
}
function setSlots(map, now) {  // {LED slot: colour}
  const strip = info.buttons.strip, dots = $$(".hwstrip div");
  Object.entries(map).forEach(([s, spec]) => {
    paintButtons[s] = spec;
    const n = strip.indexOf(+s);
    if (n >= 0) { if (dots[n]) paint(dots[n], hexOf(spec)); }
    else $$(`#stage .hw[data-slot="${s}"]`).forEach(b => paintButton(b, b.dataset.kind === "single colour" ? whiteFor(spec) : hexOf(spec)));
  });
  lastLocal = Date.now();
  Object.assign(pending, map);
  if (now) flushButtons(); else if (!btnTimer) btnTimer = setTimeout(flushButtons, SEND_EVERY);
}
function paintKey(i) {
  const next = paintKeys.slice();
  // "every octave": the same note in all octaves
  for (let j = everyOctave ? i % 12 : i; j < next.length; j += everyOctave ? 12 : next.length) next[j] = brushes.a;
  setKeys(next);
}
const paintStrip = n => setSlots({ [info.buttons.strip[n]]: brushes.a });
const paintSlot = s => setSlots({ [s]: brushes.a });

// A colour between two colours, going the short way round the colour wheel (so red to blue
// passes through purple, not through a dull grey). t = 0..1.
function blend(specA, specB, t) {
  const hsv = spec => {
    const n = parseInt(hexOf(spec).slice(1), 16), r = (n >> 16) / 255, g = (n >> 8 & 255) / 255, b = (n & 255) / 255;
    const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
    const h = !d ? 0 : max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return [h / 6, max ? d / max : 0, max];
  };
  let [h1, s1, v1] = hsv(specA), [h2, s2, v2] = hsv(specB);
  if (!v1) [h1, s1] = [h2, s2];  // fading from or to "off" keeps the other end's colour
  if (!v2) [h2, s2] = [h1, s1];
  let dh = h2 - h1; if (dh > 0.5) dh -= 1; else if (dh < -0.5) dh += 1;
  const h = ((h1 + dh * t) % 1 + 1) % 1, s = s1 + (s2 - s1) * t, v = v1 + (v2 - v1) * t;
  if (v < 0.02) return "off";
  const f = k => { const x = (k + h * 6) % 6; return Math.round(255 * (v - v * s * Math.max(0, Math.min(x, 4 - x, 1)))); };
  return "#" + [f(5), f(3), f(1)].map(c => c.toString(16).padStart(2, "0")).join("");
}
// Range and Gradient: everything between the key the stroke began on and the key it is on now.
function spanKeys(from, to) {
  const next = strokeBase.slice(), lo = Math.min(from, to), hi = Math.max(from, to);
  for (let i = lo; i <= hi; i++) next[i] = tool === "gradient" ? blend(brushes.a, brushes.b, from === to ? 0 : (i - from) / (to - from)) : brushes.a;
  setKeys(next);
}
async function fillKeys(which) {
  await ensurePaintMode(); pushUndo();
  const black = info.keys.black;
  setKeys(paintKeys.map((v, i) => which === "clear" ? "off" : which === "all" || (which === "black") === black[i] ? brushes.a : v));
  sendKeys();
}
async function fillSlots(slots, spec) {
  await ensurePaintMode(); pushUndo();
  setSlots(Object.fromEntries(slots.map(s => [s, spec])), true);
}
const stripSlots = () => info.buttons.strip;
const buttonSlots = () => info.buttons.leds.map(l => l.slot);

// -- undo
const snapshot = () => ({ keys: paintKeys.slice(), buttons: paintButtons.slice() });
function pushUndo() {
  undoStack.push(snapshot());
  if (undoStack.length > 60) undoStack.shift();
  redoStack.length = 0;
  markUndo();
}
function restore(snap) {
  if (info.keys) { setKeys(snap.keys); sendKeys(); }
  const changed = {};
  snap.buttons.forEach((spec, s) => { if (spec !== paintButtons[s]) changed[s] = spec; });
  if (Object.keys(changed).length) setSlots(changed, true);
}
function stepBack(from, to) {  // undo: from = undoStack, to = redoStack; redo: the other way round
  if (!from.length || !paintLive || starting || dragging) return;
  to.push(snapshot());
  restore(from.pop());
  markUndo();
}
const undo = () => stepBack(undoStack, redoStack), redo = () => stepBack(redoStack, undoStack);

// -- the pointer on the drawing
function hitAt(x, y) {
  const node = document.elementFromPoint(x, y);
  if (!node || !node.closest("#stage")) return null;
  const d = node.dataset;
  if (d.i !== undefined) return { kind: "key", n: +d.i };
  if (d.k !== undefined) return { kind: "strip", n: +d.k };
  if (d.slot !== undefined) return { kind: "slot", n: +d.slot };
  return null;
}
async function pickAt(h) {  // take the colour under the pointer; never changes the lights
  const d = paintLive && !starting ? { keys: paintKeys, buttons: paintButtons } : await getDesign();
  const spec = h.kind === "key" ? d.keys[h.n] : d.buttons[h.kind === "strip" ? info.buttons.strip[h.n] : h.n];
  setTool("brush");
  setBrush(spec || "off");
}
function paintHit(h) {
  if (!h) return;
  const same = lastHit && lastHit.kind === h.kind;
  if (same && lastHit.n === h.n) return;  // still on the same key / dot / button
  if ((tool === "range" || tool === "gradient") && strokeFrom.kind === "key") {
    if (h.kind === "key") { spanKeys(strokeFrom.n, h.n); lastHit = h; }
    return;
  }
  // fast drags skip keys between two pointer events: fill in everything in between
  if (same && h.kind !== "slot") {
    const lo = Math.min(lastHit.n, h.n), hi = Math.max(lastHit.n, h.n);
    for (let n = lo + 1; n < hi; n++) (h.kind === "key" ? paintKey : paintStrip)(n);
  }
  if (h.kind === "key") paintKey(h.n); else if (h.kind === "strip") paintStrip(h.n); else paintSlot(h.n);
  lastHit = h;
}
function endStroke() {
  lastHit = strokeFrom = strokeBase = null;
  if (keyTimer) sendKeys();
  flushButtons();
}

// ------------------------------------------------------------------ scale guide
const SCALE_LABEL = {
  major: "Major", minor: "Minor", major_pentatonic: "Pentatonic (major)", minor_pentatonic: "Pentatonic (minor)",
  blues: "Blues", harmonic_minor: "Harmonic minor", melodic_minor: "Melodic minor", dorian: "Dorian",
  phrygian: "Phrygian", lydian: "Lydian", mixolydian: "Mixolydian", locrian: "Locrian", whole_tone: "Whole tone",
};
const CHORD_LABEL = {
  major: "Major", minor: "Minor", diminished: "Diminished", augmented: "Augmented", sus2: "Sus2", sus4: "Sus4",
  major_6: "6", minor_6: "Minor 6", dominant_7: "7", major_7: "Major 7", minor_7: "Minor 7",
  half_diminished_7: "Half-diminished 7", diminished_7: "Diminished 7", add9: "Add 9",
};
// what the Scale guide tab is set to; `pick` remembers the last scale and the last chord
const scaleOpt = { what: "scale", pick: { scale: "major", chord: "major" }, color: "white", rootColor: "red", check: false };
function fillKinds() {
  const labels = scaleOpt.what === "chord" ? CHORD_LABEL : SCALE_LABEL;
  const known = scaleOpt.what === "chord" ? info.chords : info.scales;
  $("#sKind").innerHTML = Object.keys(labels).filter(k => known.includes(k))
    .map(k => `<option value="${k}">${labels[k]}</option>`).join("");
  $("#sKind").value = scaleOpt.pick[scaleOpt.what];
}
function buildScaler() {
  $("#sRoot").innerHTML = info.roots.map(r => `<option>${r}</option>`).join("");
  fillKinds();
  [["#sColour", "color", "Notes"], ["#sRootColour", "rootColor", "Root notes"]].forEach(([sel, key, what]) => {
    const pal = $(sel); pal.innerHTML = "";
    info.custom_palette.forEach(p => {
      const b = el("button", "", { spec: p.spec }); b.type = "button"; b.style.background = p.hex;
      b.title = p.spec.replace("_", " "); b.setAttribute("aria-label", `${what}: ${b.title}`);
      b.onclick = () => { scaleOpt[key] = p.spec; markScaler(); applyScale(); };
      pal.appendChild(b);
    });
  });
  markScaler();
}
function markScaler() {
  $$("#sWhat button").forEach(b => setOn(b, b.dataset.what === scaleOpt.what));
  $$("#sColour button").forEach(b => b.classList.toggle("sel", b.dataset.spec === scaleOpt.color));
  $$("#sRootColour button").forEach(b => b.classList.toggle("sel", b.dataset.spec === scaleOpt.rootColor));
  setOn($("#sCheck"), scaleOpt.check);
}
// Take over what the engine is showing (at start, or when it was changed elsewhere).
function readScale(m) {
  scaleOpt.what = m.chord ? "chord" : "scale";
  scaleOpt.pick[scaleOpt.what] = m.chord || m.scale || "major";
  scaleOpt.color = String(m.color || "white").split(":")[0];
  scaleOpt.rootColor = String(m.root_color || "red").split(":")[0];
  scaleOpt.check = !!m.check;
  fillKinds(); $("#sRoot").value = m.root || "C"; markScaler();
}
function applyScale() {
  // notes at medium and roots at full brightness, so roots stand out even in the same colour
  const spec = { mode: "scale", root: $("#sRoot").value, color: scaleOpt.color + ":1", root_color: scaleOpt.rootColor + ":2",
                 check: scaleOpt.check };
  spec[scaleOpt.what] = scaleOpt.pick[scaleOpt.what] = $("#sKind").value;
  return post("/api/mode", spec);
}
async function toggleCheck() {
  scaleOpt.check = !scaleOpt.check;
  // checking needs to hear the keyboard: switch "Light up what I play" on with it
  if (scaleOpt.check && !(state && state.play.enabled) && !await post("/api/play", { enabled: true })) scaleOpt.check = false;
  markScaler(); applyScale();
}

// ------------------------------------------------------------------ songs: practise with a MIDI file
// The engine follows the song (song.py). Here: the list of songs, opening a file, and the
// choices: wait or at tempo, which hand, which tracks, the colour of each hand.
const songOpt = { wait: true, speed: 1, hand: "both", split: 60, parts: null, left: "blue", right: "orange", next: false };
let songName = null;      // the song the choices belong to
let songSeen = "";        // the engine's song mode as last taken over (see renderSong)
let placing = false;      // the place slider is being dragged
let tempoTimer = null;   // the tempo slider is being moved: its value is sent in a moment
let heldKey = null, heldSent = null;  // the key of the drawing that is held down, and its "pressed" on the way
let songMore = false;      // the song's options are open
let songWas = false;       // the engine was in Play when it was last heard from
const inPlay = st => !!st && (st.mode.mode === "song" || st.mode.mode === "play");
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const songNow = () => (state && state.mode.mode === "song" ? state.song : null);

function buildSongs() {
  const grid = $("#songs"); grid.innerHTML = "";
  const open = tile("Open a MIDI file…", "Any .mid file. You can also drop it here.", null, () => $("#gFile").click());
  open.classList.add("add"); open.querySelector(".sw").textContent = "+";
  grid.appendChild(open);
  info.songs.forEach(s => {
    const what = s.hands === "tracks" ? "Both hands" : s.parts.length > 1 ? `${s.parts.length} tracks` : "One track";
    const t = tile(s.title, `${what} · ${clock(s.duration)}`, s.swatch, () => startSong(s.name),
      s.source === "saved" ? [["Delete", () => deleteSong(s), "danger"]] : null);
    t.dataset.song = s.name; grid.appendChild(t);
  });
  [["#gLeft", "left", "Left hand"], ["#gRight", "right", "Right hand"]].forEach(([sel, key, what]) => {
    const pal = $(sel); pal.innerHTML = "";
    info.custom_palette.forEach(p => {
      const b = el("button", "", { spec: p.spec }); b.type = "button"; b.style.background = p.hex;
      b.title = p.spec.replace("_", " "); b.setAttribute("aria-label", `${what}: ${b.title}`);
      b.onclick = () => { songOpt[key] = p.spec; markSong(); applySong(); };
      pal.appendChild(b);
    });
  });
  // the hands can be split at any white key
  const k = info.keys;
  $("#gSplit").innerHTML = k ? k.names.map((n, i) => (k.black[i] ? "" : `<option value="${k.lowest + i}">${n}</option>`)).join("") : "";
  $("#gSpeed").min = info.song_speed[0]; $("#gSpeed").max = info.song_speed[1];
  songSeen = "";  // the tracks are drawn again with the next state
}
function markSong() {
  const s = info.songs.find(x => x.name === songName);
  $$("#gHow button").forEach(b => setOn(b, (b.dataset.wait === "1") === songOpt.wait));
  $$("#gHand button").forEach(b => setOn(b, b.dataset.hand === songOpt.hand));
  $$("#gNext button").forEach(b => setOn(b, (b.dataset.next === "1") === songOpt.next));
  $$("#gLeft button").forEach(b => b.classList.toggle("sel", b.dataset.spec === songOpt.left));
  $$("#gRight button").forEach(b => b.classList.toggle("sel", b.dataset.spec === songOpt.right));
  $$("#gParts button").forEach(b => setOn(b, !songOpt.parts || songOpt.parts.includes(+b.dataset.part)));
  $("#gSpeedCtl").hidden = songOpt.wait;
  $("#gSpeedVal").textContent = Math.round(songOpt.speed * 100) + " %";
  $("#gSplitCtl").hidden = !s || s.hands !== "split";  // only where the hands don't have a track each
  $("#gPartRow").hidden = !s || s.parts.length < 2;
}
// Take over what the engine is playing (at start, or when it was changed elsewhere).
function readSong(m) {
  songName = m.name;
  Object.assign(songOpt, { wait: m.wait, hand: m.hand, split: m.split, parts: m.parts, left: m.left, right: m.right, next: m.next });
  if (!tempoTimer) { songOpt.speed = m.speed; $("#gSpeed").value = m.speed; }  // not while the slider is being moved
  $("#gSplit").value = m.split;
  const s = info.songs.find(x => x.name === m.name), box = $("#gParts");
  box.innerHTML = "";
  (s ? s.parts : []).forEach((part, i) => {
    const b = el("button", "small", { part: i }); b.type = "button"; b.setAttribute("role", "switch"); b.textContent = part.name;
    b.title = `${part.notes} notes`;
    b.onclick = () => {
      const all = s.parts.map((_p, n) => n), now = new Set(songOpt.parts || all);
      if (now.has(i)) now.delete(i); else now.add(i);
      if (!now.size) return toast("A song needs at least one track");
      songOpt.parts = now.size === all.length ? null : [...now].sort((a, c) => a - c);
      markSong(); applySong();
    };
    box.appendChild(b);
  });
  markSong();
}
function applySong() { return post("/api/mode", { mode: "song", name: songName, ...songOpt }); }
async function startSong(name, fresh) {
  if (!fresh && songNow() && state.mode.name === name) return post("/api/song", { action: "restart" });  // the same tile again
  songName = name; songOpt.parts = null;  // tracks belong to one file
  if (!await applySong()) return;
  glide($("#stage"));
}
async function openSongFile(file) {
  if (!file) return;
  if (file.size > 700000) return toast("That file is too big for a song");
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  const res = await post("/api/songs/import", { name: file.name, data: btoa(text) });
  if (!res) return;
  await loadInfo();
  startSong(res.name, true);
}
async function deleteSong(s) {
  const res = await post("/api/songs/delete", { name: s.name });
  if (!res) return;
  await loadInfo();
  toast(`Deleted “${s.title}”`, true, ["Undo", async () => {
    if (await post("/api/songs/import", res.deleted)) loadInfo();
  }]);
}
// What to do, in words: the big line above the falling notes, the keys to play, and a smaller line under it.
let promptSeen = "";
function sayPrompt(st, m, s) {
  const names = info.keys.names, low = info.keys.lowest;
  const marks = `${s.right} right, ${s.wrong} wrong` + (s.wait ? "" : `, ${s.missed} missed`);
  const played = s.right + s.wrong + (s.wait ? 0 : s.missed);
  const where = `Step ${Math.min(s.step + 1, s.steps)} of ${s.steps}`;
  let say, sub, now = [];
  if (!s.steps) { say = "Nothing to play"; sub = "These hands and tracks have no notes. Choose other ones below."; }
  else if (s.finished) {
    say = "Done!";
    sub = played ? `${marks} · ${Math.round(100 * s.right / played)} % right` : "That was the whole song.";
  } else if (s.wait) {
    say = "Play"; now = s.now;
    sub = s.step || s.right ? where
      : "The song waits for you: press the glowing key" + (now.length > 1 ? "s" : "") +
        (st.dry_run ? ", or click on the keys below." : s.hears ? " on your keyboard." : ".") +
        (s.hears || st.dry_run ? "" : " Afterglow can't hear your keyboard, so click on the keys below.");
  } else if (!s.playing) { say = "Paused"; sub = `${where} · press Play to go on`; }
  else if (roll.notes.length && s.time < roll.notes[0][1] - 0.05) { say = "Get ready…"; sub = "Play each note when it reaches the line."; }
  else { say = "Play along"; sub = `${where} · play each note when it reaches the line`; }
  if (s.outside && !s.finished) sub += ` · ${s.outside} notes are outside your keyboard and left out`;
  const seen = JSON.stringify([say, sub, now, m.left, m.right]);
  if (seen === promptSeen) return;
  promptSeen = seen;
  $("#gStatus").textContent = say; $("#gSub").textContent = sub;
  const box = $("#gNow"); box.innerHTML = "";
  now.slice(0, 8).forEach(([pitch, hand]) => {
    const b = el("b"); b.textContent = names[pitch - low]; b.style.setProperty("--c", hexOf(hand ? m.right : m.left));
    box.appendChild(b);
  });
  if (now.length > 8) box.appendChild(document.createTextNode("…"));
}
// While a song is practised, a lit key is coloured as a whole on the drawing, not only its small light.
// `due`: keys whose note has just reached the line (the engine's lights say so a moment later).
let tinted = [];
function tintKeys(colours, due) {
  if (!colours && !tinted.length) return;
  const keys = $("#keys").children, was = tinted;
  tinted = [];
  if (colours) for (let i = 0; i < keys.length; i++) tinted.push(lit(colours[i]) ? colours[i] : (due && due[i]) || "");
  for (let i = 0; i < keys.length; i++) {
    const hex = tinted[i] || "";
    if (hex === (was[i] || "")) continue;
    if (hex) keys[i].style.setProperty("--lit", hex);
    keys[i].classList.toggle("lit", !!hex);
  }
}
function renderSong(st) {
  const m = st.mode, s = m.mode === "song" ? st.song : null, showing = !!s && tab === "songs";
  $("#stage").classList.toggle("playable", showing);
  $("#songer").classList.toggle("open", !!s && songMore);
  $("#gMore").setAttribute("aria-expanded", songMore);
  setOn($("#gMore"), songMore);
  $("#gIntro").hidden = !!s;
  $$("#songs .tile[data-song]").forEach(t => mark(t, !!s && t.dataset.song === m.name));
  if (!showing) tintKeys(null);  // while it shows, drawRoll does it with every frame
  // The page follows the engine: in Play while it practises (or waits for a song), in Lights otherwise.
  if (inPlay(st) !== songWas) {
    songWas = inPlay(st);
    if (songWas && tab !== "songs") showTab("songs"); else if (!songWas && tab === "songs") showTab(lightsTab);
  }
  if (!s) { songSeen = promptSeen = ""; songMore = false; return; }
  const seen = JSON.stringify(m);
  if (seen !== songSeen) { songSeen = seen; readSong(m); }
  $("#gTitle").textContent = m.title;
  followRoll(st);
  sayPrompt(st, m, s);
  $("#gLegend").hidden = m.hand !== "both";
  $("#gDotL").style.background = hexOf(m.left); $("#gDotR").style.background = hexOf(m.right);
  $("#gRightN").textContent = s.right; $("#gWrongN").textContent = s.wrong; $("#gMissedN").textContent = s.missed;
  $("#gMissedBox").hidden = s.wait;
  if (!placing) { $("#gPlace").max = s.duration; $("#gPlace").value = s.position; }
  $("#gTime").textContent = `${clock(s.position)} / ${clock(s.duration)}`;
  $("#gPlay").hidden = s.wait;
  $("#gPlay").textContent = s.playing ? "Pause" : s.finished ? "Play again" : "Play";
  $("#gRestart").classList.toggle("primary", s.wait && s.finished);  // the one thing left to do
}
// ------------------------------------------------------------------ music: the lights follow what the computer plays
// The engine listens and lights the keys (music.py). Here: the styles as tiles, and what can be chosen for them.
// On the website the browser does the listening (webapp/kkleds-web.js): the sound of a tab or screen that is
// shared with the page (device null), or the microphone (device "Microphone").
const SOUND = WEB ? window.KKLEDS_SOUND || {} : null;
const MIC = "Microphone";
const musicOpt = { style: "notes", colors: null, sensitivity: 0.5, device: SOUND && !SOUND.share ? MIC : null };
let musicSeen = "", sensTimer = null;
const SENS_HINT = { notes: "How easily a key lights up", pulse: "How easily a beat counts", eq: "How much the quieter parts light up" };
function musicSwatch(style) {  // a still picture of the style for its tile
  const hex = info.music.colours[0].hex, n = PREVIEW_LEDS;
  const across = i => hex[Math.min(hex.length - 1, Math.floor(i / n * hex.length))];
  if (style === "pulse") return Array.from({ length: n }, (_x, i) => (Math.abs(i - (n - 1) / 2) < n / 4 ? across(i) : "#000000"));
  if (style === "eq") return Array.from({ length: n }, (_x, i) => ([0, 1, 2, 3, 6, 7, 8, 12, 13, 16, 20, 21, 22].includes(i) ? across(i) : "#000000"));
  return Array.from({ length: n }, (_x, i) => ([2, 5, 6, 11, 14, 15, 19, 24].includes(i) ? across(i) : "#000000"));
}
function buildMusic() {
  const m = info.music, grid = $("#musics"); grid.innerHTML = "";
  $("#mIntro").hidden = !m.available; $("#mNeedsApp").hidden = m.available;
  $("#mWhy").textContent = "Following the music isn't available on this computer: it needs Windows.";
  if (WEB) $("#mIntro").textContent = SOUND.share
    ? "Pick how the keys should follow the music. Your browser then asks what to share: choose the tab that plays the music, " +
      "or the whole screen, and leave its sound switched on. Afterglow only listens; nothing is recorded or sent anywhere."
    : "Pick how the keys should follow the music. This browser listens through the microphone; nothing is recorded or sent anywhere.";
  m.styles.forEach(s => {
    const t = tile(s.name, s.about, musicSwatch(s.id), () => startMusic(s.id));
    t.dataset.music = s.id; t.classList.toggle("unavailable", !m.available); t.firstElementChild.disabled = !m.available;
    grid.appendChild(t);
  });
  const box = $("#mColours"); box.innerHTML = "";
  m.colours.forEach(c => {
    const b = el("button", "small", { set: c.id }); b.type = "button"; b.setAttribute("role", "radio");
    const band = el("span", "band"); band.style.background = c.hex.length > 1 ? `linear-gradient(90deg, ${c.hex.join(", ")})` : c.hex[0];
    b.append(band, c.name);
    b.onclick = () => { musicOpt.colors = c.colors; markMusic(); applyMusic(); };
    box.appendChild(b);
  });
  $("#mOut").innerHTML = WEB
    ? (SOUND.share ? `<option value="">A tab or the screen, shared with this page</option>` : "") + (SOUND.mic ? `<option value="${MIC}">The microphone</option>` : "")
    : `<option value="">Whatever Windows plays on</option>` + m.outputs.map(o => `<option value="${esc(o)}">${esc(o)}</option>`).join("");
  musicSeen = "";
}
function markMusic() {
  const now = JSON.stringify(musicOpt.colors || info.music.colours[0].colors);
  $$("#mColours button").forEach(b => setOn(b, JSON.stringify(info.music.colours.find(c => c.id === b.dataset.set).colors) === now));
  $("#mSensHint").textContent = SENS_HINT[musicOpt.style] || "";
}
function applyMusic() { return post("/api/mode", { mode: "music", ...musicOpt }); }
function startMusic(style) { musicOpt.style = style; return applyMusic(); }
function renderMusic(st) {
  const m = st.mode, on = m.mode === "music";
  $("#musicer").classList.toggle("open", on);
  $$("#musics .tile[data-music]").forEach(t => mark(t, on && t.dataset.music === m.style));
  if (!on) { musicSeen = ""; return; }
  const seen = JSON.stringify(m);
  if (seen !== musicSeen) {  // take over what the engine is doing (at start, or when it was changed elsewhere)
    musicSeen = seen;
    Object.assign(musicOpt, { style: m.style, colors: m.colors, device: m.device });
    if (!sensTimer) { musicOpt.sensitivity = m.sensitivity; $("#mSens").value = m.sensitivity; }  // not while the slider is moved
    $("#mOut").value = m.device || "";
    markMusic();
  }
  const style = info.music.styles.find(s => s.id === m.style), level = st.music ? st.music.level : 0;
  $("#mTitle").textContent = style ? style.name : m.style;
  $("#mStatus").textContent = !st.music ? "" : `Listening to ${st.music.output}` + (level > 0 ? "" : " · nothing is playing");
  $("#mMeter").firstElementChild.style.width = Math.round(level * 100) + "%";
}

// The falling notes: the song's notes come down a strip above the drawing, each onto the key it is
// played with, and reach the bottom line when they are due. The engine says where the song is
// eight times a second; between two answers the strip moves on by itself.
const ROLL_SECONDS = 4;   // how far ahead the strip shows, in seconds of the song
const roll = { id: null, asked: null, notes: [], longest: 0, lanes: [], width: 0,
               t: 0, stamp: 0, rate: 0, shown: null, last: 0, frame: 0, left: "#0055ff", right: "#ff4600" };
async function loadRoll(id) {
  roll.asked = id;
  try {
    const res = await (await fetch("/api/song/notes")).json();
    if (res.roll === null) return;
    roll.id = res.roll; roll.notes = res.notes;
    roll.longest = res.notes.reduce((most, n) => Math.max(most, n[2] - n[1]), 0);
  } catch (e) { roll.asked = null; }  // asked again with the next state
}
function followRoll(st) {
  const m = st.mode, s = st.song;
  if (s.roll !== roll.id && s.roll !== roll.asked) loadRoll(s.roll);
  roll.t = s.time; roll.stamp = performance.now();
  roll.rate = s.playing && !s.wait ? m.speed : 0;
  roll.left = hexOf(m.left); roll.right = hexOf(m.right);
  if (!roll.frame) { roll.last = 0; roll.frame = requestAnimationFrame(drawRoll); }
}
function rollLanes(canvas) {  // where every key is, across the strip
  const keys = $("#keys").children;
  if (roll.width === canvas.clientWidth && roll.lanes.length === keys.length) return;
  roll.width = canvas.clientWidth;
  roll.lanes = [...keys].map(k => ({ x: k.offsetLeft, w: k.offsetWidth, black: k.classList.contains("b") }));
}
function drawRoll(now) {
  roll.frame = 0;
  const canvas = $("#roll"), s = songNow();
  if (!s || tab !== "songs" || !canvas.clientWidth) { roll.shown = null; tintKeys(null); return; }  // followRoll starts it again
  roll.frame = requestAnimationFrame(drawRoll);
  const W = canvas.clientWidth, H = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  }
  rollLanes(canvas);
  // Where the song is right now: what the engine said, moved on by the time since. The strip glides
  // there instead of jumping (in "wait for me" the song moves a whole step at once).
  const target = roll.t + (now - roll.stamp) / 1000 * roll.rate, dt = roll.last ? Math.min(0.1, (now - roll.last) / 1000) : 0;
  roll.last = now;
  if (roll.shown === null || calm.matches || Math.abs(target - roll.shown) > ROLL_SECONDS) roll.shown = target;
  else { roll.shown += dt * roll.rate; roll.shown += (target - roll.shown) * (1 - Math.exp(-dt / 0.07)); }
  const t = roll.shown, c = canvas.getContext("2d"), names = info.keys.names, low = info.keys.lowest;
  const LINE = H - 4, yOf = at => LINE - (at - t) / ROLL_SECONDS * LINE;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, W, H);
  roll.lanes.forEach((lane, i) => {  // a line at every C, a fainter one at every F: the groups of black keys
    if (lane.black || !"CF".includes(names[i][0])) return;
    c.fillStyle = names[i][0] === "C" ? "#ffffff14" : "#ffffff08"; c.fillRect(lane.x - 1, 0, 1, LINE);
  });
  let i = 0, hi = roll.notes.length;  // the first note that can still be seen
  while (i < hi) { const mid = (i + hi) >> 1; if (roll.notes[mid][1] < t - roll.longest - 0.01) i = mid + 1; else hi = mid; }
  const seen = [];
  for (; i < roll.notes.length; i++) {
    const [pitch, start, end, hand] = roll.notes[i], lane = roll.lanes[pitch - low];
    if (start > t + ROLL_SECONDS) break;
    if (end <= t || !lane || (s.wait && start < roll.t - 0.005)) continue;  // over, or already played
    const bottom = Math.min(LINE, yOf(start));
    seen.push({ lane, hand, key: pitch - low, name: names[pitch - low], due: start <= t + 0.005, bottom, top: Math.min(bottom - 6, yOf(end) + 1.5) });
  }
  const due = {};
  if (!s.wait && roll.rate) seen.forEach(n => { if (n.due) due[n.key] = n.hand ? roll.right : roll.left; });
  tintKeys(state.keys, due);
  // a note that is to be played now: a soft beam down its lane, so the eye finds the key
  seen.forEach(n => {
    if (!n.due) return;
    const beam = c.createLinearGradient(0, 0, 0, LINE), colour = n.hand ? roll.right : roll.left;
    beam.addColorStop(0, colour + "00"); beam.addColorStop(1, colour + "3c");
    c.fillStyle = beam; c.fillRect(n.lane.x, 0, n.lane.w, LINE);
  });
  c.font = "700 9px system-ui, sans-serif"; c.textAlign = "center"; c.textBaseline = "alphabetic";
  seen.forEach(n => {
    const x = n.lane.x + (n.lane.black ? 0 : 1), w = n.lane.w - (n.lane.black ? 0 : 2), colour = n.hand ? roll.right : roll.left;
    c.beginPath();
    if (c.roundRect) c.roundRect(x, n.top, w, n.bottom - n.top, Math.min(4, w / 2)); else c.rect(x, n.top, w, n.bottom - n.top);
    c.shadowColor = colour; c.shadowBlur = n.due ? 16 : 0;
    c.fillStyle = colour; c.globalAlpha = n.due ? 1 : 0.8; c.fill();
    c.shadowBlur = 0; c.globalAlpha = 1;
    if (n.lane.black) { c.fillStyle = "#00000052"; c.fill(); }  // black keys' notes are darker, to tell neighbours apart
    if (n.due) { c.fillStyle = "#ffffff40"; c.fill(); }
    if (n.bottom - n.top >= 15 && w >= 11) { c.fillStyle = "#000000b8"; c.fillText(n.name[0], x + w / 2, n.bottom - 4); }
  });
  const fade = c.createLinearGradient(0, 0, 0, 46);  // notes come out of the dark at the top
  fade.addColorStop(0, "#0a0b0e"); fade.addColorStop(1, "#0a0b0e00");
  c.fillStyle = fade; c.fillRect(0, 0, W, 46);
  c.shadowColor = "#ffffff"; c.shadowBlur = 8; c.fillStyle = "#ffffffe6"; c.fillRect(0, LINE, W, 2);  // where a note is played
  c.shadowBlur = 0;
  // at tempo, before the first note: count down to it
  const first = roll.notes.length ? roll.notes[0][1] : 0;
  if (roll.rate && t < first - 0.05 && !s.finished) {
    c.font = "700 76px system-ui, sans-serif"; c.textBaseline = "middle"; c.fillStyle = "#ffffff2e";
    c.fillText(String(Math.min(9, Math.ceil((first - t) / roll.rate))), W / 2, LINE / 2);
  }
}

// Keys of the drawing, played with the mouse or a finger while a song is practised.
function touchKey(i) {
  releaseKey();
  heldKey = info.keys.lowest + i;
  heldSent = post("/api/song/key", { note: heldKey, down: true });
}
function releaseKey() {
  if (heldKey === null) return;
  const note = heldKey;
  heldKey = null;
  // after the "pressed" has arrived, never before it; if the song was stopped meanwhile there is nothing to release
  heldSent.then(() => post("/api/song/key", { note, down: false }, () => {}));
}

// ------------------------------------------------------------------ tabs
// Two modes. Lights: what the keyboard shows (the tabs). Play: practising a song, which is the "songs" tab
// without a tab of its own; there the song marks the keys you press, so "Light up what I play" is put away.
const TABS = ["scenes", "looks", "paint", "scale", "music", "songs"];
const LIGHT_TABS = TABS.filter(t => t !== "songs");
let lightsTab = "scenes";  // where Lights was left
const TAB_OF_MODE = { scene: "scenes", preset: "looks", custom: "paint", scale: "scale", music: "music", song: "songs", play: "songs" };
let tab = "scenes";
function showTab(name, focus) {
  tab = TABS.includes(name) ? name : "scenes";
  $$("#tabs [role=tab]").forEach(b => {
    const on = b.dataset.tab === tab;
    b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1;
    if (on && focus) b.focus();
  });
  const play = tab === "songs";
  if (!play) lightsTab = tab;
  document.body.classList.toggle("playmode", play);
  setOn($("#mode-lights"), !play); setOn($("#tab-songs"), play);
  if (play && menu && menu.opener === $("#playOpts")) closeMenu();
  $$(".view").forEach(v => (v.hidden = v.id !== "view-" + tab));
  $("#stage").classList.toggle("painting", tab === "paint");
  $("#stage").classList.toggle("playable", tab === "songs" && !!songNow());
  try { localStorage.setItem("afterglow.tab", tab); } catch (e) { /* private window: just not remembered */ }
}
function savedTab() { try { return localStorage.getItem("afterglow.tab"); } catch (e) { return null; } }

// ------------------------------------------------------------------ live tile previews
// Only the tiles on screen are animated, and none while the tab is in the background.
const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
const onScreen = new Set();
const watcher = "IntersectionObserver" in window ? new IntersectionObserver(entries => {
  entries.forEach(en => (en.isIntersecting ? onScreen.add(en.target) : onScreen.delete(en.target)));
}, { rootMargin: "80px" }) : null;
function watchPreviews() {  // call after the tiles were rebuilt
  onScreen.clear();
  if (watcher) watcher.disconnect();
  $$(".sw[data-pv]").forEach(sw => (watcher ? watcher.observe(sw) : onScreen.add(sw)));
}
async function pollPreviews() {
  const tiles = [...onScreen].filter(sw => sw.isConnected);
  if (!document.hidden && tiles.length) {
    try {
      const only = tiles.map(sw => encodeURIComponent(sw.dataset.pv)).join(",");
      const pv = await (await fetch("/api/previews?only=" + only)).json();
      tiles.forEach(sw => { if (pv[sw.dataset.pv]) setLeds(sw, pv[sw.dataset.pv]); });
    } catch (e) { /* server stopped: the status line says so */ }
  }
  setTimeout(pollPreviews, calm.matches ? 1500 : 90);  // "reduce motion": a slow slideshow instead of animation
}

// ------------------------------------------------------------------ playing
function playScene(id) { closeEditor(); return post("/api/mode", { mode: "scene", scene: id, speed }); }
function retune() {
  if (!state || state.mode.mode !== "scene") return;
  if (state.mode.scene === "custom") playCustom(); else playScene(state.mode.scene);
}

// The message under the header. `key` says what it shows, so the 8-times-a-second
// refresh doesn't rebuild it (and its buttons) while nothing changed.
let bannerKey = null;
function setBanner(key, text, actions, kind) {
  if (key === bannerKey) return;
  bannerKey = key;
  const banner = $("#banner");
  banner.innerHTML = "";
  banner.className = "banner" + (kind ? " " + kind : "");
  banner.style.display = key ? "flex" : "none";
  if (!key) return;
  banner.appendChild(Object.assign(el("span"), { textContent: text }));
  (actions || []).forEach(([label, fn, primary]) => {
    const b = el("button", primary ? "primary" : ""); b.textContent = label; b.onclick = fn;
    banner.appendChild(b);
  });
}
// What a mode is called in the header and in messages.
function labelOf(m) {
  if (m.mode === "scene" && m.scene === "custom") return m.name || "Custom scene";
  if (m.mode === "scene") { const sc = info && info.scenes.find(x => x.id === m.scene); return sc ? sc.name : m.scene; }
  if (m.mode === "preset") { const p = info && info.presets.find(x => x.name === m.name); return p ? p.title : m.name; }
  if (m.mode === "custom") return "Your painting";
  if (m.mode === "song") return m.title;
  if (m.mode === "music") { const s = info && info.music.styles.find(x => x.id === m.style); return "Music: " + (s ? s.name : m.style); }
  if (m.mode === "layers") return m.name || "A shared look";
  if (m.mode === "scale" && m.chord) return `${m.root} ${CHORD_LABEL[m.chord] || m.chord} chord`;
  if (m.mode === "scale") return `${m.root} ${SCALE_LABEL[m.scale] || m.scale} scale`;
  return m.mode === "off" || m.mode === "play" ? "" : m.mode;
}
async function connectKeyboard() { await post("/api/connect", {}); loadInfo(); }
const getApp = () => { location.href = window.KKLEDS_APP_URL; };

function render(st) {
  state = st;
  const s = $("#status");
  const trying = WEB && st.dry_run;  // the website without a keyboard: everything works on the drawing
  if (st.error && !st.connected) { s.className = "status bad"; $("#statusText").textContent = "Keyboard not connected"; }
  else if (trying) { s.className = "status dry"; $("#statusText").textContent = "Preview · no keyboard connected"; }
  else if (st.dry_run) { s.className = "status dry"; $("#statusText").textContent = `${info ? info.profile.name : ""} · preview only`; }
  else { s.className = "status ok"; $("#statusText").textContent = info ? info.profile.name : "Connected"; }
  $("#reconnect").hidden = st.connected;
  if (shared) {
    setBanner("shared:" + shared.token, `“${shared.name}” was shared with you: it's showing now. Keep it?`,
      [[`Save to my ${WHAT[shared.kind]}s`, keepShared, true], ["No thanks", () => { shared = null; }]], "cta");
  } else if (trying && window.KKLEDS_NO_HID) {
    setBanner("no-hid", "This is a preview: try everything on the drawing below. To light up a real keyboard, open " +
      "this page in Chrome or Edge on a computer, or get the free Windows app.", [["Get the Windows app", getApp, true]], "cta");
  } else if (trying) {
    setBanner("try", "Try everything on the drawing below, or connect your Komplete Kontrol to see it on the real keys.",
      [["Connect keyboard", connectKeyboard, true]], "cta");
  } else if (!st.connected && !st.dry_run) {
    if (WEB) setBanner("web:" + st.error, st.error || "The keyboard isn't connected.", [["Connect keyboard", connectKeyboard, true]]);
    else setBanner("lost", "Can't find your keyboard. Plug it in and switch it on: it connects by itself. " +
      "If it's already on, close the Komplete Kontrol app for a moment and it will connect.");
  } else if (st.play.error) {
    setBanner("play:" + st.play.error, "“Light up what I play” can't hear the keyboard: " + st.play.error);
  } else setBanner(null);
  setOn($("#playBtn"), st.play.enabled);

  if (Date.now() - lastLocal > 600) {  // don't overwrite strokes that are still on their way
    const leds = $$("#leds div");
    st.keys.forEach((h, i) => leds[i] && paint(leds[i], h));
    if (info && info.buttons) {
      const dots = $$(".hwstrip div");
      info.buttons.strip.forEach((slot, n) => dots[n] && paint(dots[n], st.buttons[slot]));
      $$("#stage .hw[data-slot]").forEach(b => paintButton(b, st.buttons[+b.dataset.slot]));
    }
  }

  const m = st.mode, isCustom = m.mode === "scene" && m.scene === "custom";
  $$("#scenes .tile").forEach(t => mark(t,
    t.dataset.scene ? m.mode === "scene" && t.dataset.scene === m.scene : isCustom && !m.name));
  $$("#mine .tile").forEach(t => mark(t, isCustom && t.dataset.custom === m.name));
  $$("#looks .tile[data-preset]").forEach(t => mark(t, m.mode === "preset" && t.dataset.preset === m.name));
  $$("#tabs [role=tab]").forEach(b => b.classList.toggle("live", TAB_OF_MODE[m.mode] === b.dataset.tab));
  markTimers();
  renderSong(st);
  renderMusic(st);
  // Brightness belongs to everything; Speed only means something while a scene plays.
  if (st.brightness && st.brightness !== brightness) { brightness = st.brightness; markBrightness(); }
  $("#speedCtl").hidden = m.mode !== "scene";
  const scaleOn = m.mode === "scale";
  $("#sShow").hidden = scaleOn; $("#sLive").hidden = !scaleOn;
  if (m.mode !== "custom" && !starting && Date.now() - lastLocal > 600) paintLive = false;  // something else took over the keys
  let now = labelOf(m);
  if (now && st.auto.locked) now += " (off while the PC is locked)";
  else if (now && st.auto.quiet.active) now += " (dimmed: quiet hours)";
  else if (now && st.auto.sleep_left !== null) now += ` (off in ${Math.max(1, Math.round(st.auto.sleep_left / 60))} min)`;
  $("#now").textContent = now ? "· " + now : "";
}

async function loadInfo() {
  info = await (await fetch("/api/info")).json();
  buildStage(); buildTiles(); buildEditor(); renderEditor(); buildPainter(); buildScaler(); buildSongs(); buildMusic();
  $("#version").textContent = `Afterglow ${info.version}`;
  if (state) render(state);
}

let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  if (document.hidden) return;  // nobody is looking: visibilitychange starts it again
  try { render(await (await fetch("/api/state")).json()); }
  catch (e) { $("#status").className = "status bad"; $("#statusText").textContent = "Afterglow has stopped"; }
  pollTimer = setTimeout(poll, 120);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });

// ------------------------------------------------------------------ wiring
let speedT = null;
$("#speed").oninput = e => { speed = +e.target.value; clearTimeout(speedT); speedT = setTimeout(retune, 120); };
$("#off").onclick = () => post("/api/off");
$("#reconnect").onclick = connectKeyboard;
$("#edClose").onclick = closeEditor;
$$("#tabs [role=tab]").forEach(b => (b.onclick = () => showTab(b.dataset.tab)));
$("#tabs").addEventListener("keydown", e => {  // arrow keys move between tabs, as in any tab bar
  const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  showTab(LIGHT_TABS[(LIGHT_TABS.indexOf(tab) + step + LIGHT_TABS.length) % LIGHT_TABS.length], true);
});
// Play: the scene or look stops and every key is white until a song is started. Lights: what was showing
// before comes back; a song doesn't go on behind it.
$("#tab-songs").onclick = async () => {
  if (!inPlay(state) && !await post("/api/mode", { mode: "play" })) return;
  showTab("songs");
};
$("#mode-lights").onclick = async () => {
  if (inPlay(state)) await post("/api/song", { action: "stop" });
  showTab(lightsTab);
};
$("#edRgb").onchange = e => addColour(e.target.value);
$("#edSave").onclick = async () => {
  const name = $("#edName").value.trim();
  if (!name) return toast("Give your scene a name");
  if (await post("/api/scenes/save", { name, colors: custom.colors, motion: custom.motion })) {
    custom.name = name; toast(`Saved “${name}”`, true); await loadInfo(); playCustom();
  }
};

$("#stage").addEventListener("pointerdown", async e => {
  const h = hitAt(e.clientX, e.clientY);
  if (!h) return;
  if (tab === "songs") {  // Play: the drawing's keys play the song, nothing is painted
    if (songNow() && h.kind === "key") { e.preventDefault(); touchKey(h.n); }
    return;
  }
  if (tab !== "paint") {
    // A mouse click on the drawing just starts painting. A finger doesn't: it may only be scrolling.
    if (e.pointerType === "touch") return;
    paintFrom = tab;
    showTab("paint");
  } else if (!paintLive) paintFrom = "paint";
  e.preventDefault();
  if (tool === "pick") return pickAt(h);
  dragging = true; lastHit = null;
  await ensurePaintMode();
  pushUndo();
  strokeFrom = h; strokeBase = paintKeys.slice();
  paintHit(h);
  if (!dragging) endStroke();  // the button was already released while painting started
});
window.addEventListener("pointermove", e => { if (dragging && strokeFrom) paintHit(hitAt(e.clientX, e.clientY)); });
window.addEventListener("pointercancel", releaseKey);
window.addEventListener("pointerup", () => {
  releaseKey();
  if (!dragging) return;
  dragging = false;
  if (strokeFrom) endStroke();
});
document.addEventListener("keydown", e => {  // Ctrl+Z / Ctrl+Y (Cmd on a Mac) in the Paint tab
  if (tab !== "paint" || !(e.ctrlKey || e.metaKey) || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) return;
  const key = e.key.toLowerCase();
  if (key === "z" && !e.shiftKey) { e.preventDefault(); undo(); }
  else if (key === "y" || (key === "z" && e.shiftKey)) { e.preventDefault(); redo(); }
});
$("#pUndo").onclick = undo;
$("#pRedo").onclick = redo;
$$("#pTool button").forEach(b => (b.onclick = () => setTool(b.dataset.tool)));
$("#pOctaves").onclick = () => { everyOctave = !everyOctave; setOn($("#pOctaves"), everyOctave); };
$("#pBrush").onclick = () => { slot = "a"; markBrush(); };
$("#pBrush2").onclick = () => { slot = "b"; markBrush(); };
$("#sShow").onclick = applyScale;
$("#sRoot").onchange = applyScale;
$("#sKind").onchange = applyScale;
$$("#sWhat button").forEach(b => (b.onclick = () => { scaleOpt.what = b.dataset.what; fillKinds(); markScaler(); applyScale(); }));
$("#sCheck").onclick = toggleCheck;
$$("#gHow button").forEach(b => (b.onclick = () => { songOpt.wait = b.dataset.wait === "1"; markSong(); applySong(); }));
$$("#gHand button").forEach(b => (b.onclick = () => { songOpt.hand = b.dataset.hand; markSong(); applySong(); }));
$$("#gNext button").forEach(b => (b.onclick = () => { songOpt.next = b.dataset.next === "1"; markSong(); applySong(); }));
$("#gSplit").onchange = e => { songOpt.split = +e.target.value; applySong(); };
$("#gSpeed").oninput = e => {
  songOpt.speed = +e.target.value; markSong();
  clearTimeout(tempoTimer); tempoTimer = setTimeout(() => { tempoTimer = null; applySong(); }, 120);
};
$("#gPlace").oninput = () => { placing = true; };
$("#gPlace").onchange = async e => { await post("/api/song", { action: "seek", position: +e.target.value }); placing = false; };
$("#gPlay").onclick = () => post("/api/song", { action: songNow() && songNow().playing ? "pause" : "play" });
$("#gRestart").onclick = () => post("/api/song", { action: "restart" });
$("#mSens").oninput = e => {  // while it is dragged: often enough to hear the difference, not with every pixel
  musicOpt.sensitivity = +e.target.value;
  clearTimeout(sensTimer); sensTimer = setTimeout(() => { sensTimer = null; applyMusic(); }, 120);
};
$("#mOut").onchange = e => { musicOpt.device = e.target.value || null; applyMusic(); };
$("#gStop").onclick = () => post("/api/mode", { mode: "play" });  // back to the list of songs
$("#gMore").onclick = $("#gLess").onclick = () => {
  songMore = !songMore; renderSong(state);
  if (songMore) glide($("#songer"));
};
$("#gFile").onchange = e => { openSongFile(e.target.files[0]); e.target.value = ""; };
$("#view-songs").addEventListener("dragover", e => e.preventDefault());
$("#view-songs").addEventListener("drop", e => { e.preventDefault(); openSongFile(e.dataTransfer.files[0]); });
$("#playBtn").onclick = () => post("/api/play", { enabled: !(state && state.play.enabled) });
$("#more").onclick = () => (menu && menu.opener === $("#more") ? closeMenu() : openMenu($("#more"), [
  ["Import a look or scene…", openImport],
  ["Timers: sleep, shuffle, quiet hours…", openTimers],
  ["Shortcuts on the keyboard…", openShortcuts],
]));
$("#playOpts").onclick = () => (menu && menu.opener === $("#playOpts") ? closeMenu() : openPlayOptions());
$("#pOff").onclick = () => setBrush("off");
$("#pRgb").onchange = e => setBrush(e.target.value);
$$("[data-fill]").forEach(b => (b.onclick = () => fillKeys(b.dataset.fill)));
$("#pStripFill").onclick = () => fillSlots(stripSlots(), brushes.a);
$("#pStripClear").onclick = () => fillSlots(stripSlots(), "off");
$("#pBtnAll").onclick = () => fillSlots(buttonSlots(), brushes.a);
$("#pBtnClear").onclick = () => fillSlots(buttonSlots(), "off");
$("#pSave").onclick = async () => {
  const name = $("#pName").value.trim();
  if (!name) return toast("Give your look a name");
  if (keyTimer) await sendKeys();
  await flushButtons();
  if (await post("/api/presets/save", { name })) { toast(`Saved “${name}”`, true); loadInfo(); }
};

if (WEB) {
  const rc = $("#reconnect");
  rc.textContent = "Connect keyboard"; rc.className = "";
  rc.style.borderColor = "var(--accent)";
  $("#tipApp").innerHTML = "This page drives the lights while it's open; a static look stays when you close it. " +
    "For scenes that keep running and lights that come back after a restart, use the " +
    `<a href="${esc(window.KKLEDS_APP_URL || "#")}" style="color:var(--accent)">Windows app</a>.`;
}

showTab("scenes");
(async () => {
  try {
    await loadInfo();
    const st = await (await fetch("/api/state")).json();
    if (st.mode.mode === "scene") {
      speed = st.mode.speed || 1;
      $("#speed").value = speed;
      if (st.mode.scene === "custom") custom = { colors: st.mode.colors, motion: st.mode.motion, name: st.mode.name };
      renderEditor();
    }
    if (st.mode.mode === "scale") readScale(st.mode);
    const saved = savedTab();  // Play is never opened from memory: only when the engine is in it
    showTab(inPlay(st) ? "songs" : saved && saved !== "songs" ? saved : TAB_OF_MODE[st.mode.mode]);
    render(st);
    await openSharedLink();
  } catch (e) {
    toast("Problem starting the page: " + e.message);
  }
  poll();  // keep updating even if something above failed
  pollPreviews();
})();
