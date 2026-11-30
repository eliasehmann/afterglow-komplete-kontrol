"""Build the Afterglow website into site/ (static files, host anywhere with HTTPS).

    python webapp/build.py [OUTPUT_DIR] [--url https://where.it.will.live/]

The page is the app's own src/kkleds/web/ (index.html, app.css, app.js) plus webapp/kkleds-web.js,
and kkleds.zip holds the Python package that runs in the browser via Pyodide.
--url sets the site's address for search engines and link previews
(canonical link, Open Graph, sitemap); without it those absolute links are left out.
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "kkleds"
# Modules a browser can't use (tray, autostart, local web server, command line).
DESKTOP_ONLY = {"app.py", "autostart.py", "icon.py", "webui.py", "window.py", "system.py", "cli.py", "__main__.py"}

TITLE = "Afterglow: Komplete Kontrol light guide colors, LED scenes & play-along lights"
DESCRIPTION = ("Change the light guide colors (colours) of your Native Instruments Komplete Kontrol "
               "S88, S61 or S49 MK2. Ambient LED scenes (fire, ocean, aurora), paint every key, a scale "
               "guide and keys that light up as you play. Free, runs in Chrome or Edge, nothing to install.")
KEYWORDS = ("Komplete Kontrol, light guide, light guide colors, light guide colours, S88 MK2, S61 MK2, S49 MK2, "
            "Native Instruments, keyboard LED, RGB, LED scenes, scale guide, WebHID, MIDI")
REPO = "https://github.com/eliasehmann/afterglow-komplete-kontrol"
ABOUT_MARK = "<!-- web:about -->"

# The questions people search for. They are shown on the page (About section) and given
# to search engines as FAQ data. Answers are plain text.
FAQ = [
    ("How do I change the light guide colors on my Komplete Kontrol S88 MK2, S61 MK2 or S49 MK2?",
     "Open Afterglow, connect your keyboard and pick a scene, or use Paint to set the colour of every key "
     "yourself. The keyboard changes straight away."),
    ("Can I turn the light guide LEDs off completely?",
     "Yes. Click Turn off. The keys, the buttons and the touch strip all go dark."),
    ("Does it work without Komplete Kontrol, Maschine or a DAW?",
     "Yes. Afterglow talks to the keyboard directly over USB. It works with any music software open, "
     "or with none at all."),
    ("Which keyboards are supported?",
     "The Komplete Kontrol S-Series MK2: the S88 MK2 is tested, and the S61 MK2 and S49 MK2 share its design. "
     "On the older S-Series MK1 the key lights may work. The S-Series MK3, the A-Series and the M32 are not "
     "supported yet."),
    ("Do I need to install anything?",
     "No. This website drives the keyboard from Chrome or Edge on a computer. There is also a free Windows "
     "app that keeps the lights running in the background and brings them back after a restart."),
    ("Why do my colours flicker or get replaced?",
     "The Komplete Kontrol app and your music software's keyboard integration also control the lights. "
     "Close them while you use Afterglow."),
    ("Why do some buttons only light up white?",
     "That is the keyboard's hardware. On the S88 MK2 only the keys, the touch strip, M, S, the display "
     "buttons and the encoder arrows have coloured lights. The drawing shows exactly what your keyboard can do."),
    ("Is it free?",
     "Yes. Afterglow is a free, open-source hobby project under the MIT licence. It is not made by, "
     "endorsed by or affiliated with Native Instruments."),
]

FEATURES = [
    ("Scenes", "14 animated moods such as fire, ocean, aurora, rain and thunderstorm, with speed and brightness."),
    ("Your own colours", "Paint every key, every touch strip light and every button, then save it as a look."),
    ("Scale guide", "Light up the notes of any scale in any key, for practising."),
    ("Songs", "Open a MIDI file and practise it: the notes fall onto the keys, the keys to play light up, "
              "and the song waits for you or runs at tempo."),
    ("Light up what I play", "The keys you press light up, on top of whatever is showing."),
    ("Music", "The lights follow the music that is playing: single notes, the beat, or the spectrum like an "
              "equalizer. Share the tab that plays it with this page, or let the microphone listen."),
]

ABOUT_CSS = """
.about { margin-top: 34px; padding-top: 22px; border-top: 1px solid var(--line); color: var(--muted); max-width: 820px; }
.about h2 { font-size: 20px; letter-spacing: 0; text-transform: none; color: var(--text); margin: 0 0 10px; }
.about h3 { font-size: 15px; color: var(--text); margin: 26px 0 8px; }
.about p, .about li { font-size: 15px; line-height: 1.55; }
.about ul { padding-left: 20px; margin: 8px 0; }
.about b { color: var(--text); font-weight: 600; }
.about a { color: var(--accent); }
.about details { border-top: 1px solid var(--line); padding: 12px 0; }
.about summary { cursor: pointer; color: var(--text); font-weight: 600; }
.about details p { margin: 8px 0 0; }
"""


def about() -> str:
    """Readable content below the app: what it is, what it does and the common questions."""
    e = htmllib.escape
    features = "\n".join(f"<li><b>{e(name)}:</b> {e(text)}</li>" for name, text in FEATURES)
    faq = "\n".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in FAQ)
    return f"""<style>{ABOUT_CSS}</style>
<section class="about" id="about">
<h2>Custom light guide colors for Komplete Kontrol keyboards</h2>
<p>Afterglow is a free app that sets your own colours on the <b>light guide</b>, the LEDs above the keys of
Native Instruments <b>Komplete Kontrol S88 MK2, S61 MK2 and S49 MK2</b> keyboards. It also controls the button
lights and the touch strip, and it needs neither the Komplete Kontrol software nor a DAW.</p>
<ul>
{features}
</ul>
<p>This page runs in <b>Chrome or Edge</b> on a computer. Prefer an app that keeps running in the background?
<a href="{e(REPO)}/releases/latest">Download Afterglow for Windows</a>, or see the
<a href="{e(REPO)}">source code on GitHub</a>.</p>
<h3>Questions</h3>
{faq}
</section>"""


def make_card(icon):
    """The 1200x630 picture shown when the site is linked on social media and in chats."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

    w, h = 1200, 630
    img = Image.new("RGB", (w, h), (12, 13, 16))
    d = ImageDraw.Draw(img)
    img.paste(icon.resize((112, 112)), (80, 78), icon.resize((112, 112)))
    d.text((216, 76), "Afterglow", font=ImageFont.load_default(size=84), fill=(236, 238, 242))
    d.text((220, 172), "Free for Windows, Chrome and Edge", font=ImageFont.load_default(size=28), fill=(133, 140, 154))
    d.text((80, 250), "Your own light guide colours", font=ImageFont.load_default(size=62), fill=(236, 238, 242))
    d.text((80, 330), "for Komplete Kontrol S88, S61 and S49 MK2", font=ImageFont.load_default(size=40),
           fill=(255, 138, 61))

    # a light guide: a sunset-to-aurora sweep of LEDs over a strip of keys
    stops = [(255, 60, 40), (255, 138, 0), (255, 60, 160), (150, 70, 255), (60, 110, 255), (0, 200, 220), (60, 220, 130)]
    n, left, right = 52, 80, w - 80
    step = (right - left) / n
    glow = Image.new("RGB", (w, h), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    leds = []
    for i in range(n):
        t = i / (n - 1) * (len(stops) - 1)
        a, b = stops[int(t)], stops[min(len(stops) - 1, int(t) + 1)]
        col = tuple(round(a[k] + (b[k] - a[k]) * (t - int(t))) for k in range(3))
        box = [left + i * step + 2, 446, left + (i + 1) * step - 2, 464]
        leds.append((box, col))
        gd.rounded_rectangle(box, radius=8, fill=col)
    img = ImageChops.add(img, glow.filter(ImageFilter.GaussianBlur(18)))
    d = ImageDraw.Draw(img)
    for box, col in leds:
        d.rounded_rectangle(box, radius=8, fill=col)
        x0, x1 = box[0], box[2]
        d.rounded_rectangle([x0, 478, x1, 590], radius=4, fill=(236, 236, 232))
    for i in range(n):  # black keys, in the pattern of real octaves
        if i % 7 in (0, 1, 3, 4, 5) and i < n - 1:
            x = left + (i + 1) * step
            d.rectangle([x - step * 0.3, 478, x + step * 0.3, 548], fill=(12, 12, 14))
    return img


def head(url: str | None) -> str:
    e = htmllib.escape
    tags = [
        f'<meta name="description" content="{e(DESCRIPTION)}">',
        f'<meta name="keywords" content="{e(KEYWORDS)}">',
        '<meta name="theme-color" content="#0c0d10">',
        '<link rel="icon" href="icon.png">',
        '<link rel="apple-touch-icon" href="icon-192.png">',
        '<link rel="manifest" href="manifest.webmanifest">',
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="Afterglow">',
        f'<meta property="og:title" content="{e(TITLE)}">',
        f'<meta property="og:description" content="{e(DESCRIPTION)}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{e(TITLE)}">',
        f'<meta name="twitter:description" content="{e(DESCRIPTION)}">',
    ]
    app = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "Afterglow",
        "description": DESCRIPTION,
        "applicationCategory": "MultimediaApplication",
        "operatingSystem": "Windows, Chrome, Edge",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
        "keywords": KEYWORDS,
    }
    if url:
        url = url.rstrip("/") + "/"
        tags += [
            f'<link rel="canonical" href="{e(url)}">',
            f'<meta property="og:url" content="{e(url)}">',
            f'<meta property="og:image" content="{e(url)}card.png">',
            '<meta property="og:image:width" content="1200">',
            '<meta property="og:image:height" content="630">',
            '<meta property="og:image:alt" content="Afterglow: a Komplete Kontrol keyboard with a coloured light guide">',
            f'<meta name="twitter:image" content="{e(url)}card.png">',
        ]
        app.update(url=url, image=url + "card.png", screenshot=url + "screenshot.png")
    faq = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                       for q, a in FAQ],
    }
    for data in (app, faq):
        # "</" can't appear inside a script element
        text = json.dumps(data).replace("</", "<\\/")
        tags.append(f'<script type="application/ld+json">{text}</script>')
    tags.append('<script src="kkleds-web.js"></script>')
    return "\n".join(tags)


def version() -> str:
    text = (SRC / "__init__.py").read_text(encoding="utf-8")
    return text.split('__version__ = "', 1)[1].split('"', 1)[0]


def build(out: Path, url: str | None = None) -> Path:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    page = (SRC / "web" / "index.html").read_text(encoding="utf-8")
    if "<title>Afterglow</title>" not in page:
        raise SystemExit("index.html has no <title>Afterglow</title> to replace")
    page = page.replace("<title>Afterglow</title>", f"<title>{htmllib.escape(TITLE)}</title>\n{head(url)}", 1)
    if ABOUT_MARK not in page:
        raise SystemExit(f"index.html has no {ABOUT_MARK} to replace")
    page = page.replace(ABOUT_MARK, about(), 1)
    # The page's own files, with the version in their address so an update is never served stale.
    for name in ("app.css", "app.js"):
        ref = f'"{name}"'
        if ref not in page:
            raise SystemExit(f"index.html doesn't load {name}")
        page = page.replace(ref, f'"{name}?v={version()}"', 1)
        shutil.copy(SRC / "web" / name, out / name)
    (out / "index.html").write_text(page, encoding="utf-8")
    shutil.copy(ROOT / "webapp" / "kkleds-web.js", out / "kkleds-web.js")
    worker = (ROOT / "webapp" / "sw.js").read_text(encoding="utf-8")
    if "__VERSION__" not in worker:
        raise SystemExit("sw.js has no __VERSION__ to replace")
    shell = ["./", f"app.css?v={version()}", f"app.js?v={version()}", "kkleds-web.js", "kkleds.zip", "icon.png",
             "manifest.webmanifest"]
    worker = worker.replace("__VERSION__", version()).replace("__SHELL__", json.dumps(shell))
    (out / "sw.js").write_text(worker, encoding="utf-8")
    shutil.copy(ROOT / "docs" / "screenshot.png", out / "screenshot.png")

    with zipfile.ZipFile(out / "kkleds.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(SRC.rglob("*")):
            if p.is_dir() or "__pycache__" in p.parts or p.suffix not in (".py", ".json"):
                continue
            if p.parent == SRC and p.name in DESKTOP_ONLY:
                continue
            z.write(p, p.relative_to(SRC.parent).as_posix())

    sys.path.insert(0, str(SRC.parent))
    from kkleds.icon import make_icon  # needs Pillow (the [app] extra)

    make_icon(128).save(out / "icon.png")
    for size in (192, 512):
        make_icon(size).save(out / f"icon-{size}.png")
    make_card(make_icon(256)).save(out / "card.png", optimize=True)  # link previews
    manifest = {
        "name": "Afterglow",
        "short_name": "Afterglow",
        "description": DESCRIPTION,
        "start_url": ".",
        "scope": ".",
        "display": "standalone",
        "background_color": "#0c0d10",
        "theme_color": "#0c0d10",
        "icons": [{"src": f"icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"} for size in (192, 512)],
    }
    (out / "manifest.webmanifest").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (out / ".nojekyll").touch()  # GitHub Pages: serve files as they are
    if url:
        base = url.rstrip("/") + "/"
        (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}sitemap.xml\n", encoding="utf-8")
        (out / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<url><loc>{htmllib.escape(base)}</loc></url></urlset>\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build the Afterglow website")
    ap.add_argument("out", nargs="?", default=str(ROOT / "site"))
    ap.add_argument("--url", help="the site's public address, e.g. https://example.github.io/afterglow/")
    args = ap.parse_args()
    target = build(Path(args.out), args.url)
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"Built {target} ({size // 1024} KB, plus Pyodide from the CDN)")
