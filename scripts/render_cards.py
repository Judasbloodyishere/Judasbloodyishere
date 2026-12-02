#!/usr/bin/env python3
"""Render the GitHub profile as a stack of self-contained animated SVG cards.

Only things that survive inside an <img> are used: SVG shapes, an inline
<style> block with CSS keyframes, embedded subset WOFF fonts, and a base64
portrait. No scripts, no external requests, no SMIL timelines that a
prefers-reduced-motion rule cannot stop.

    python scripts/render_cards.py
    STATIC=1 python scripts/render_cards.py    # final frame, for screenshots
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
CARD_DIR = ROOT / "cards"
PROFILE = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
DATA = json.loads((ROOT / "data" / "contributions.json").read_text(encoding="utf-8"))
STATIC = os.environ.get("STATIC", "").lower() in {"1", "true", "yes", "on"} or "--static" in sys.argv

# --------------------------------------------------------------------------- palette
PAPER = "#f7f5f0"
PAPER_LIGHT = "#fdfcf9"
PAPER_SHADOW = "#efede7"
PAPER_DEEP = "#e6e3dc"
INK = "#2b2b2b"
GRAPHITE = "#3b3a37"
HATCH = "#9d9c98"
HATCH_LIGHT = "#c9c7c1"
BRASS = "#b08a52"
BRAND = "#b9793f"
BRAND_DARK = "#8f552b"
BRAND_LIGHT = "#d7b188"
MUSTARD = "#c7a04b"
RED = "#b95a4a"
BLUE = "#7f9dae"
SAGE = "#8fa48d"

FILL = {
    "mustard": MUSTARD,
    "red": RED,
    "blue": BLUE,
    "sage": SAGE,
    "wood": BRAND,
}
INK_ACCENT = {
    "mustard": "#86661f",
    "red": "#9f4438",
    "blue": "#55788c",
    "sage": "#5c705a",
    "wood": "#8f552b",
}
GRID = ["#e6e3dc", "#ead9c4", "#d7b188", "#c08a55", "#a46632"]

FONT_FILES = {
    "display": ROOT / "fonts" / "londrina-solid-latin-900.woff2",
    "ui": ROOT / "fonts" / "shantell-sans-latin-variable.woff2",
    "hand": ROOT / "fonts" / "caveat-latin-600.woff2",
    "mono": ROOT / "fonts" / "dm-mono-latin-500.woff2",
}
FONT_FAMILY = {
    "display": "Londrina Solid",
    "ui": "Shantell Sans",
    "hand": "Caveat",
    "mono": "DM Mono",
}
FONT_WEIGHT = {"display": 900, "ui": 400, "hand": 600, "mono": 500}

BASE = {
    "hero": 0,
    "tile-github.svg": 360,
    "tile-securenet.svg": 470,
    "tile-portfolio.svg": 580,
    "contributions": 760,
    "repo-0": 1010,
    "repo-1": 1150,
    "graph": 1330,
}

TEXT_LOG: list[str] = []
FONT_CACHE: dict[tuple[str, str], str] = {}
METRIC_CACHE: dict[str, TTFont] = {}


# --------------------------------------------------------------------------- text
def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def tlog(value: object) -> str:
    TEXT_LOG.append(str(value))
    return esc(value)


def measure(text: str, font: str, size: float, weight: int | None = None) -> float:
    if not text:
        return 0.0
    if font not in METRIC_CACHE:
        METRIC_CACHE[font] = TTFont(FONT_FILES[font])
    tt = METRIC_CACHE[font]
    cmap = tt.getBestCmap()
    hmtx = tt["hmtx"]
    upem = tt["head"].unitsPerEm
    total = 0.0
    default = upem * 0.52
    for char in text:
        glyph = cmap.get(ord(char))
        advance = hmtx[glyph][0] if glyph else default
        total += advance
    width = total / upem * size
    if font == "ui":
        # Approximate the variable font's slightly wider semibold setting.
        width *= 1 + max(0, (weight or 400) - 400) / 2400
    return width


def fit_size(text: str, font: str, max_width: float, start: float, minimum: float = 12, weight: int | None = None) -> float:
    size = start
    while size > minimum and measure(text, font, size, weight) > max_width:
        size -= 0.5
    return round(size, 1)


def wrap(text: str, font: str, size: float, max_width: float, weight: int | None = None, max_lines: int = 4) -> list[str]:
    words = str(text).split()
    if not words:
        return [""]
    lines: list[str] = []
    line = words[0]
    for word in words[1:]:
        attempt = f"{line} {word}"
        if measure(attempt, font, size, weight) <= max_width:
            line = attempt
        else:
            lines.append(line)
            line = word
            if len(lines) >= max_lines:
                break
    if len(lines) < max_lines:
        lines.append(line)
    if len(lines) == max_lines and measure(" ".join(words), font, size, weight) > max_width:
        # Add an ellipsis only when the last line itself would overflow.
        last = lines[-1]
        while last and measure(last + "...", font, size, weight) > max_width:
            last = last[:-1]
        lines[-1] = last.rstrip(" ,.;") + "..."
    return lines[:max_lines]


def text(
    x: float,
    y: float,
    value: object,
    size: float,
    font: str = "ui",
    fill: str = INK,
    weight: int | None = None,
    anchor: str = "start",
    letter_spacing: float = 0,
    opacity: float = 1,
    cls: str = "",
    style: str = "",
) -> str:
    raw = tlog(value)
    weight = FONT_WEIGHT[font] if weight is None else weight
    attrs = [
        f'x="{x:.1f}"',
        f'y="{y:.1f}"',
        f'font-family="\'{FONT_FAMILY[font]}\'"',
        f'font-size="{size:.1f}"',
        f'font-weight="{weight}"',
        f'fill="{fill}"',
        f'text-anchor="{anchor}"',
    ]
    if letter_spacing:
        attrs.append(f'letter-spacing="{letter_spacing:.2f}"')
    if opacity != 1:
        attrs.append(f'opacity="{opacity}"')
    if cls:
        attrs.append(f'class="{cls}"')
    if style:
        attrs.append(f'style="{style}"')
    return f"<text {' '.join(attrs)}>{raw}</text>"


# --------------------------------------------------------------------------- sketch primitives
def rough_line(x1: float, y1: float, x2: float, y2: float, seed: int, bow: float = 0.9, over: float = 2.8) -> str:
    rng = random.Random(seed)
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    ax, ay = x1 - ux * over, y1 - uy * over
    bx, by = x2 + ux * over, y2 + uy * over
    c1x = ax + (bx - ax) * 0.32 + px * rng.uniform(-bow, bow)
    c1y = ay + (by - ay) * 0.32 + py * rng.uniform(-bow, bow)
    c2x = ax + (bx - ax) * 0.68 + px * rng.uniform(-bow, bow)
    c2y = ay + (by - ay) * 0.68 + py * rng.uniform(-bow, bow)
    return f"M{ax:.1f},{ay:.1f} C{c1x:.1f},{c1y:.1f} {c2x:.1f},{c2y:.1f} {bx:.1f},{by:.1f}"


def rough_rect(x: float, y: float, w: float, h: float, seed: int, bow: float = 0.75, over: float = 3.2) -> list[str]:
    return [
        rough_line(x, y, x + w, y, seed, bow, over),
        rough_line(x + w, y, x + w, y + h, seed + 1, bow, over),
        rough_line(x + w, y + h, x, y + h, seed + 2, bow, over),
        rough_line(x, y + h, x, y, seed + 3, bow, over),
    ]


def sketch_rect(x: float, y: float, w: float, h: float, seed: int, color: str = INK, width: float = 1.35, opacity: float = 0.78, delay: int = 0) -> str:
    paths = "".join(
        f'<path d="{d}" pathLength="1" style="--i:{delay + i * 55}ms"/>'
        for i, d in enumerate(rough_rect(x, y, w, h, seed))
    )
    ghost = "".join(
        f'<path d="{rough_line(a, b, c, d, seed + 20 + i, 1.3, 4)}"/>'
        for i, (a, b, c, d) in enumerate(
            [(x, y + 1.2, x + w, y + 1.2), (x + w - 1, y, x + w - 1, y + h), (x + w, y + h - 1, x, y + h - 1), (x + 1, y + h, x + 1, y)]
        )
    )
    return (
        f'<g class="draw" fill="none" stroke="{color}" stroke-width="{width}" '
        f'stroke-linecap="round" opacity="{opacity}">{paths}</g>'
        f'<g fill="none" stroke="{color}" stroke-width="0.65" stroke-linecap="round" opacity="0.28">{ghost}</g>'
    )


def arch_path(x: float, y: float, w: float, h: float) -> str:
    r = w / 2
    return f"M{x:.1f},{y + h:.1f} L{x:.1f},{y + r:.1f} A{r:.1f},{r:.1f} 0 0 1 {x + w:.1f},{y + r:.1f} L{x + w:.1f},{y + h:.1f} Z"


def arrow(x1: float, y1: float, x2: float, y2: float, seed: int, color: str = INK, width: float = 1.4, cls: str = "") -> str:
    angle = math.atan2(y2 - y1, x2 - x1)
    head = 7
    hx1 = x2 - head * math.cos(angle - 0.55)
    hy1 = y2 - head * math.sin(angle - 0.55)
    hx2 = x2 - head * math.cos(angle + 0.55)
    hy2 = y2 - head * math.sin(angle + 0.55)
    klass = f' class="{cls}"' if cls else ""
    return (
        f'<g{klass} stroke="{color}" stroke-width="{width}" stroke-linecap="round" fill="none">'
        f'<path d="{rough_line(x1, y1, x2, y2, seed, 0.7, 1)}"/>'
        f'<path d="{rough_line(x2, y2, hx1, hy1, seed + 1, 0.2, 0.6)}"/>'
        f'<path d="{rough_line(x2, y2, hx2, hy2, seed + 2, 0.2, 0.6)}"/>'
        "</g>"
    )


def tape(x: float, y: float, w: float, h: float, angle: float, seed: int, tint: str = "#e8dfc9") -> str:
    return (
        f'<g transform="rotate({angle} {x + w / 2:.1f} {y + h / 2:.1f})">'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{tint}" opacity="0.88" stroke="#d4c7a9" stroke-width="0.6"/>'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="url(#hatchWarm)" opacity="0.35"/>'
        f'<path d="{rough_line(x + 2, y + 1, x + w - 2, y + 1, seed, 0.3, 0.5)}" stroke="#c6b48f" stroke-width="0.55" fill="none" opacity="0.6"/>'
        "</g>"
    )


def stamp(x: float, y: float, w: float, label: str, color: str, seed: int, angle: float = -3.5) -> str:
    h = 23
    return (
        f'<g transform="rotate({angle} {x + w / 2:.1f} {y + h / 2:.1f})" opacity="0.9">'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h}" rx="2" fill="none" stroke="{color}" stroke-width="1.1"/>'
        f'<rect x="{x + 3:.1f}" y="{y + 3}" width="{w - 6:.1f}" height="{h - 6}" rx="1" fill="none" stroke="{color}" stroke-width="0.5" stroke-dasharray="2 3" opacity="0.65"/>'
        f'{text(x + w / 2, y + 15.3, label, 8.3, "mono", color, 500, "middle", 1.15)}'
        "</g>"
    )


def pill(x: float, y: float, label: str, color: str = INK, fill: str = PAPER_SHADOW, h: float = 21) -> tuple[str, float]:
    w = measure(label.upper(), "mono", 8.8, 500) + 20
    body = (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h}" rx="{h / 2:.1f}" '
        f'fill="{fill}" stroke="{color}" stroke-width="0.7" opacity="0.9"/>'
        f'{text(x + w / 2, y + h / 2 + 3.1, label.upper(), 8.8, "mono", color, 500, "middle", 0.6)}'
    )
    return body, w


def hatch_patterns() -> str:
    return f"""
    <pattern id="hatchWarm" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(36)">
      <line x1="0" y1="0" x2="0" y2="6" stroke="{BRASS}" stroke-width="0.9" opacity="0.35"/>
    </pattern>
    <pattern id="hatchInk" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(-35)">
      <line x1="0" y1="0" x2="0" y2="7" stroke="{HATCH}" stroke-width="0.9" opacity="0.28"/>
    </pattern>
    <pattern id="hatchBrand" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(38)">
      <line x1="0" y1="0" x2="0" y2="5" stroke="{BRAND_DARK}" stroke-width="0.8" opacity="0.22"/>
    </pattern>
    """


def card_defs(w: int, h: int) -> str:
    return f"""
    <defs>
      <filter id="sheet" x="-8%" y="-10%" width="116%" height="126%">
        <feDropShadow dx="0" dy="9" stdDeviation="11" flood-color="{INK}" flood-opacity="0.16"/>
      </filter>
      <filter id="grain" x="0" y="0" width="100%" height="100%">
        <feTurbulence type="fractalNoise" baseFrequency="0.82" numOctaves="2" seed="{(w * 7 + h * 13) % 997}" stitchTiles="stitch"/>
        <feColorMatrix type="saturate" values="0"/>
        <feComponentTransfer>
          <feFuncA type="linear" slope="0.055" intercept="0"/>
        </feComponentTransfer>
      </filter>
      <linearGradient id="photoWash" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0.58" stop-color="{PAPER}" stop-opacity="0"/>
        <stop offset="1" stop-color="{PAPER}" stop-opacity="0.58"/>
      </linearGradient>
      <linearGradient id="sheen" x1="0" y1="0" x2="1" y2="0">
        <stop offset="0" stop-color="#fff" stop-opacity="0"/>
        <stop offset="0.5" stop-color="#fff" stop-opacity="0.62"/>
        <stop offset="1" stop-color="#fff" stop-opacity="0"/>
      </linearGradient>
      <clipPath id="sheetClip"><rect x="9" y="9" width="{w - 18}" height="{h - 18}" rx="13"/></clipPath>
      {hatch_patterns()}
    </defs>
    """


def paper_sheet(w: int, h: int, seed: int, frame: tuple[float, float, float, float]) -> str:
    rng = random.Random(seed)
    creases = ""
    for i in range(2):
        y = rng.uniform(h * 0.28, h * 0.78)
        d = rough_line(rng.uniform(24, w * 0.2), y, rng.uniform(w * 0.72, w - 24), y + rng.uniform(-22, 22), seed + 30 + i, 2.4, 0)
        creases += f'<path d="{d}" stroke="{HATCH}" stroke-width="0.7" fill="none" opacity="0.16"/>'
    fx, fy, fw, fh = frame
    return (
        f'<rect x="3" y="4" width="{w - 8}" height="{h - 9}" rx="18" fill="{PAPER_DEEP}" opacity="0.9" filter="url(#sheet)"/>'
        f'<rect x="8" y="8" width="{w - 16}" height="{h - 16}" rx="14" fill="{PAPER_LIGHT}"/>'
        f'<rect x="9" y="9" width="{w - 18}" height="{h - 18}" rx="13" fill="{PAPER}"/>'
        f'<rect x="9" y="9" width="{w - 18}" height="{h - 18}" rx="13" fill="url(#grain)" style="mix-blend-mode:multiply" opacity="0.75"/>'
        + ("" if STATIC else f'<g clip-path="url(#sheetClip)"><rect class="sheen" x="{-w}" y="9" width="{2 * w}" height="{h - 18}" fill="url(#sheen)" opacity="0.46" style="mix-blend-mode:soft-light;transform:translateX(25%)"/></g>')
        + f"{creases}"
        f"{sketch_rect(fx, fy, fw, fh, seed, INK, 1.35, 0.74)}"
    )


def font_data_uri(font: str, chars: set[str]) -> str:
    charset = "".join(sorted(chars))
    digest = hashlib.sha1(charset.encode("utf-8")).hexdigest()[:16]
    key = (font, digest)
    if key in FONT_CACHE:
        return FONT_CACHE[key]
    with tempfile.TemporaryDirectory(prefix="profile-font-") as tmp:
        tmp_path = Path(tmp)
        text_file = tmp_path / "chars.txt"
        out_file = tmp_path / f"{font}.woff"
        text_file.write_text(charset, encoding="utf-8")
        commands = [
            ["pyftsubset", str(FONT_FILES[font])],
            [sys.executable, "-m", "fontTools.subset", str(FONT_FILES[font])],
        ]
        base = None
        for command in commands:
            candidate = command + [
                f"--text-file={text_file}",
                f"--output-file={out_file}",
                "--flavor=woff",
                "--layout-features=kern,liga,clig,calt",
                "--no-hinting",
                "--desubroutinize",
                "--drop-tables+=DSIG",
            ]
            try:
                subprocess.run(candidate, check=True, capture_output=True)
                base = base64.b64encode(out_file.read_bytes()).decode("ascii")
                break
            except (FileNotFoundError, subprocess.CalledProcessError):
                continue
        if base is None:
            raise RuntimeError(f"pyftsubset failed for {font}")
    FONT_CACHE[key] = base
    return base


def font_css() -> str:
    chars = {c for value in TEXT_LOG for c in value}
    chars.update(" 0123456789.,:;!?-+/%()'\"")
    faces = []
    for font in ("display", "ui", "hand", "mono"):
        uri = font_data_uri(font, chars)
        weight = FONT_WEIGHT[font]
        faces.append(
            "@font-face{font-family:'%s';font-style:normal;font-weight:%s;font-display:block;"
            "src:url(data:font/woff;base64,%s) format('woff')}" % (FONT_FAMILY[font], weight, uri)
        )
    return "\n".join(faces)


def card_css(delay: int) -> str:
    motion = "" if STATIC else f"""
  .fade {{ animation: card-fade .62s ease-out both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .rise {{ animation: card-rise .72s cubic-bezier(.2,.72,.2,1) both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .slide {{ animation: card-slide .72s cubic-bezier(.2,.72,.2,1) both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .pop {{ transform-box: fill-box; transform-origin: center; animation: card-pop .7s cubic-bezier(.2,.9,.25,1) both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .grow {{ transform-box: fill-box; transform-origin: center bottom; animation: card-grow .82s cubic-bezier(.2,.78,.2,1) both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .growx {{ transform-box: fill-box; transform-origin: left center; animation: card-growx .9s cubic-bezier(.2,.78,.2,1) both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .draw path, path.draw {{ stroke-dasharray: 1; stroke-dashoffset: 1; animation: card-draw .9s cubic-bezier(.3,.7,.2,1) both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .cellfade {{ animation: card-fade .45s ease-out both; animation-delay: calc({delay}ms + var(--i, 0ms)); }}
  .drift {{ animation: card-drift 8s ease-in-out infinite alternate; }}
  .blink {{ animation: card-blink 3.2s steps(1) infinite; }}
  /* Ambient loops: the entrance above only plays once, so cached images or
     client-side navigation would otherwise show a frozen final frame. */
  .sheen {{ animation: card-sheen 18s ease-in-out infinite alternate; }}
  .bob {{ animation: card-bob 5.4s ease-in-out infinite; animation-delay: var(--i, 0ms); }}
  .sway {{ transform-box: fill-box; transform-origin: center; animation: card-sway 8.4s ease-in-out infinite alternate; animation-delay: var(--i, 0ms); }}
  .nudge {{ animation: card-nudge 5.8s ease-in-out infinite; animation-delay: var(--i, 0ms); }}
  .pulse {{ animation: card-pulse 4.2s ease-in-out infinite; animation-delay: var(--i, 0ms); }}
  .ping {{ transform-box: fill-box; transform-origin: center; animation: card-ping 2.8s ease-out infinite; }}
  .caret {{ animation: card-caret 1.5s steps(1) infinite; }}
  .scan {{ animation: card-scan 9s linear infinite; }}
  .trace {{ animation: card-trace 6.5s linear infinite; }}
  .photo {{ transform-box: fill-box; transform-origin: center; animation: card-photo 18s ease-in-out infinite alternate; }}
@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{ animation: none !important; transition: none !important; }}
  .scan, .trace, .caret, .sheen {{ display: none !important; }}
}}
@keyframes card-fade {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
@keyframes card-rise {{ from {{ opacity: 0; transform: translateY(11px); }} to {{ opacity: 1; transform: translateY(0); }} }}
@keyframes card-slide {{ from {{ opacity: 0; transform: translateX(-10px); }} to {{ opacity: 1; transform: translateX(0); }} }}
@keyframes card-pop {{ from {{ opacity: 0; transform: scale(.82); }} to {{ opacity: 1; transform: scale(1); }} }}
@keyframes card-grow {{ from {{ transform: scaleY(.02); }} to {{ transform: scaleY(1); }} }}
@keyframes card-growx {{ from {{ transform: scaleX(.02); }} to {{ transform: scaleX(1); }} }}
@keyframes card-draw {{ from {{ stroke-dashoffset: 1; }} to {{ stroke-dashoffset: 0; }} }}
@keyframes card-drift {{ from {{ transform: translate(0,0); }} to {{ transform: translate(3px,-4px); }} }}
@keyframes card-blink {{ 0%, 74%, 100% {{ opacity: .25; }} 75%, 93% {{ opacity: 1; }} }}
@keyframes card-sheen {{ from {{ transform: translateX(-22%); }} to {{ transform: translateX(72%); }} }}
@keyframes card-bob {{ 0%, 100% {{ transform: translateY(0); }} 50% {{ transform: translateY(-6px); }} }}
@keyframes card-sway {{ from {{ transform: rotate(-0.8deg); }} to {{ transform: rotate(0.8deg); }} }}
@keyframes card-nudge {{ 0%, 100% {{ transform: translateX(0); }} 50% {{ transform: translateX(10px); }} }}
@keyframes card-pulse {{ 0%, 100% {{ opacity: .38; }} 50% {{ opacity: 1; }} }}
@keyframes card-ping {{ 0% {{ transform: scale(.72); opacity: .15; }} 70% {{ transform: scale(1.18); opacity: .95; }} 100% {{ transform: scale(1.28); opacity: 0; }} }}
@keyframes card-caret {{ 0%, 48% {{ opacity: 1; }} 49%, 100% {{ opacity: .06; }} }}
@keyframes card-scan {{ from {{ transform: translateX(-220px); }} to {{ transform: translateX(1250px); }} }}
@keyframes card-trace {{ from {{ stroke-dashoffset: 1; }} to {{ stroke-dashoffset: 0; }} }}
@keyframes card-photo {{ from {{ transform: scale(1); }} to {{ transform: scale(1.055); }} }}
"""
    return f"""
:root {{ --paper:{PAPER}; --ink:{INK}; --brand:{BRAND}; }}
* {{ transform-box: fill-box; }}
text {{ -webkit-font-smoothing: antialiased; text-rendering: geometricPrecision; }}
{motion}"""


def svg_doc(w: int, h: int, body: str, delay: int, title: str, desc: str) -> str:
    styles = font_css()
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-labelledby="title desc" preserveAspectRatio="xMidYMid meet">'
        f"<title id=\"title\">{esc(title)}</title><desc id=\"desc\">{esc(desc)}</desc>"
        f"<style>{styles}{card_css(delay)}</style>"
        f"{card_defs(w, h)}"
        f"{body}"
        "</svg>\n"
    )


# --------------------------------------------------------------------------- doodles
def icon_branch(x: float, y: float, scale: float, color: str) -> str:
    return f"""
    <g transform="translate({x} {y}) scale({scale})" class="draw" fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round">
      <circle cx="0" cy="0" r="4" fill="{PAPER_LIGHT}" pathLength="1"/>
      <circle cx="0" cy="26" r="4" fill="{PAPER_LIGHT}" pathLength="1"/>
      <circle cx="18" cy="13" r="4" fill="{PAPER_LIGHT}" pathLength="1"/>
      <path d="M0 4 L0 22" pathLength="1"/>
      <path d="M4 17 C10 17 10 13 14 13" pathLength="1"/>
    </g>"""


def icon_shield(x: float, y: float, scale: float, color: str) -> str:
    return f"""
    <g transform="translate({x} {y}) scale({scale})" class="draw" fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
      <path d="M14 0 C20 4 26 5 30 5 C30 18 25 27 14 32 C3 27 -2 18 -2 5 C2 5 8 4 14 0 Z" pathLength="1"/>
      <path d="M7 15 L12 20 L22 9" pathLength="1"/>
    </g>"""


def icon_door(x: float, y: float, scale: float, color: str) -> str:
    return f"""
    <g transform="translate({x} {y}) scale({scale})" class="draw" fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round">
      <path d="M0 0 L0 34 M0 0 C8 -2 16 -2 24 0 L24 34 M0 34 L24 34" pathLength="1"/>
      <rect x="5" y="7" width="14" height="10" rx="1" pathLength="1"/>
      <rect x="5" y="21" width="14" height="8" rx="1" pathLength="1"/>
      <circle cx="18" cy="18" r="1.3" fill="{color}"/>
      <path d="M-7 34 C-2 40 26 40 31 34" pathLength="1" opacity=".55"/>
    </g>"""


def icon_cards(x: float, y: float, scale: float, color: str) -> str:
    return f"""
    <g transform="translate({x} {y}) scale({scale})" class="draw" fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round">
      <rect x="7" y="0" width="26" height="17" rx="2" pathLength="1"/>
      <rect x="3" y="6" width="26" height="17" rx="2" pathLength="1"/>
      <rect x="0" y="12" width="26" height="17" rx="2" fill="{PAPER_LIGHT}" pathLength="1"/>
      <path d="M5 18 L18 18 M5 22 L14 22" pathLength="1" stroke-width="1.1"/>
    </g>"""


def motif(kind: str, x: float, y: float, scale: float, color: str) -> str:
    if kind == "shield":
        return icon_shield(x, y, scale, color)
    if kind == "door":
        return icon_door(x, y, scale, color)
    if kind == "cards":
        return icon_cards(x, y, scale, color)
    return icon_branch(x, y, scale, color)


def wifi(x: float, y: float, scale: float, color: str) -> str:
    return f"""
    <g transform="translate({x} {y}) scale({scale})" class="draw" fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round">
      <path d="M0 0 C16 12 34 12 50 0" pathLength="1" opacity=".45"/>
      <path d="M8 9 C21 18 33 18 42 9" pathLength="1" opacity=".7"/>
      <path d="M17 18 C24 23 30 23 35 18" pathLength="1"/>
      <circle cx="26" cy="27" r="2.2" fill="{color}" stroke="none"/>
    </g>"""


def network(x: float, y: float, scale: float, color: str) -> str:
    return f"""
    <g transform="translate({x} {y}) scale({scale})" class="draw" fill="none" stroke="{color}" stroke-width="1.1" stroke-linecap="round">
      <path d="M0 12 L22 0 L44 15 L24 29 Z" pathLength="1"/>
      <path d="M22 0 L24 29 M0 12 L44 15" pathLength="1" opacity=".5"/>
      <circle cx="0" cy="12" r="2.6" fill="{PAPER}" pathLength="1"/>
      <circle cx="22" cy="0" r="2.6" fill="{PAPER}" pathLength="1"/>
      <circle cx="44" cy="15" r="2.6" fill="{PAPER}" pathLength="1"/>
      <circle cx="24" cy="29" r="2.6" fill="{PAPER}" pathLength="1"/>
    </g>"""


# --------------------------------------------------------------------------- hero
def render_hero() -> str:
    w, h = 1180, 390
    parts = [paper_sheet(w, h, 11, (24, 22, 1132, 346))]
    parts.append(text(56, 57, "PROFILE / 01", 9.5, "mono", INK_ACCENT["mustard"], 500, letter_spacing=1.7, cls="fade", style="--i:20ms"))
    parts.append(text(1124, 57, "MARRAKECH / 2026", 9.5, "mono", "#6c6861", 500, "end", 1.5, cls="fade", style="--i:80ms"))

    full_name = PROFILE["name"].upper()
    name_size = fit_size(full_name, "display", 792, 78, 42)
    parts.append(text(56, 175, full_name, name_size, "display", INK, 900, letter_spacing=0.3, cls="rise", style="--i:90ms"))
    underline_w = min(measure(full_name, "display", name_size, 900) + 12, 780)
    underline_y = 200
    underline_d = rough_line(58, underline_y, 58 + underline_w, underline_y - 3, 71, 1.8, 2)
    parts.append(
        f'<g class="draw" stroke="{MUSTARD}" stroke-width="2.3" stroke-linecap="round" fill="none" opacity=".9">'
        f'<path d="{underline_d}" pathLength="1" style="--i:390ms"/>'
        f"</g>"
    )
    if not STATIC:
        parts.append(
            f'<path d="{underline_d}" pathLength="1" stroke="{MUSTARD}" stroke-width="2.9" stroke-linecap="round" '
            f'fill="none" stroke-dasharray="0.09 0.91" class="trace" opacity=".85"/>'
        )
    parts.append(f'<path d="{rough_line(58 + underline_w + 5, underline_y - 3, 58 + underline_w + 18, underline_y - 6, 72, 0.3, 0.2)}" stroke="{RED}" stroke-width="2.2" stroke-linecap="round" fill="none"/>')

    parts.append(text(56, 240, PROFILE["role"], 24.5, "ui", GRAPHITE, 400, cls="slide", style="--i:440ms"))
    parts.append(text(56, 284, PROFILE["tagline"], 27, "hand", INK_ACCENT["wood"], 600, cls="slide", style="--i:520ms"))
    tagline_w = measure(PROFILE["tagline"], "hand", 27, 600)
    if not STATIC:
        parts.append(f'<rect x="{56 + tagline_w + 6:.1f}" y="263" width="2.6" height="21" rx="1.2" fill="{INK}" class="caret"/>')

    tag_y = 326
    tag_x = 56
    for index, tag in enumerate(["NETWORKS", "CLOUD", "SECURITY"]):
        label = tag
        parts.append(text(tag_x, tag_y, label, 9.4, "mono", "#68645d", 500, letter_spacing=1.25, cls="fade", style=f"--i:{620 + index * 55}ms"))
        tag_x += measure(label, "mono", 9.4, 500) + 25
        if index < 2:
            parts.append(f'<circle cx="{tag_x - 11:.1f}" cy="{tag_y - 3.2:.1f}" r="1.5" fill="{MUSTARD}" class="pulse" style="--i:-{400 + index * 900}ms"/>')
    parts.append(text(56, 350, PROFILE["school"], 9.2, "mono", "#7b766d", 400, letter_spacing=0.55, cls="fade", style="--i:780ms"))

    parts.append(f'<g class="bob" style="--i:-1.1s">{network(716, 338, 0.8, INK_ACCENT["blue"])}</g>')
    parts.append(f'<g class="bob" style="--i:-3.4s">{wifi(815, 334, 1.05, INK_ACCENT["blue"])}</g>')

    # Portrait / door fallback.
    px, py, pw, ph = 936, 76, 178, 264
    parts.append(f'<g class="pop" style="--i:250ms">')
    parts.append(f'<path d="{arch_path(px + 7, py + 8, pw, ph)}" fill="{PAPER_DEEP}" opacity="0.9"/>')
    portrait = ROOT / "assets" / "portrait.jpg"
    if portrait.exists():
        b64 = base64.b64encode(portrait.read_bytes()).decode("ascii")
        parts.append(
            f'<defs><clipPath id="portraitClip"><path d="{arch_path(px, py, pw, ph)}"/></clipPath></defs>'
            f'<g clip-path="url(#portraitClip)">'
            f'<image href="data:image/jpeg;base64,{b64}" x="{px}" y="{py}" width="{pw}" height="{ph}" preserveAspectRatio="xMidYMid slice" class="photo"/>'
            f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" fill="url(#photoWash)"/>'
            f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" fill="url(#grain)" style="mix-blend-mode:multiply" opacity="0.35"/>'
            "</g>"
        )
    else:
        parts.append(
            f'<g clip-path="url(#portraitClip)">'
            f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" fill="{PAPER_SHADOW}"/>'
            f'<rect x="{px + 16}" y="{py + 36}" width="{pw - 32}" height="{ph - 50}" fill="{PAPER_LIGHT}" stroke="{INK}" stroke-width="1.2"/>'
            f'{text(px + pw / 2, py + 172, PROFILE["initials"], 48, "display", INK, 900, "middle")}'
            "</g>"
        )
    parts.append(
        f'<g transform="rotate(-0.7 {px + pw / 2:.1f} {py + ph / 2:.1f})" class="draw" fill="none" stroke="{INK}" stroke-width="1.55" stroke-linecap="round" opacity=".8">'
        f'<path d="{arch_path(px, py, pw, ph)}" pathLength="1" style="--i:300ms"/>'
        f'<path d="{arch_path(px + 5, py + 5, pw - 10, ph - 8)}" pathLength="1" opacity=".28" style="--i:340ms"/>'
        "</g>"
    )
    parts.append("</g>")
    parts.append(f'<g class="sway" style="--i:-1.6s">{tape(px - 32, py - 10, 62, 18, -8, 44)}</g>')
    parts.append(f'<g class="sway" style="--i:-4.2s">{tape(px + pw - 30, py - 8, 58, 17, 6, 45, "#e9e2cf")}</g>')
    parts.append(stamp(px + pw - 64, py + ph - 18, 74, "HELLO", INK_ACCENT["red"], 46, -7))
    parts.append(
        text(px + pw / 2, py + ph + 22, "PORTRAIT / OPTIONAL", 7.6, "mono", "#847f76", 500, "middle", 1.25, cls="fade", style="--i:850ms")
    )

    # A small marginal note and a drawn arrow.
    parts.append(text(782, 112, "open the door", 21, "hand", "#716c63", 600, "middle", 0, cls="fade", style="--i:700ms"))
    parts.append(arrow(804, 122, 890, 146, 91, INK_ACCENT["wood"], 1.1, "fade nudge"))
    return svg_doc(
        w,
        h,
        "".join(parts),
        BASE["hero"],
        f"{PROFILE['name']} — profile",
        f"{PROFILE['role']}. {PROFILE['tagline']}",
    )


# --------------------------------------------------------------------------- tiles
def render_tile(tile: dict, index: int, delay: int) -> str:
    w, h = 400, 260
    accent = tile.get("accent", "mustard")
    color = FILL.get(accent, MUSTARD)
    ink = INK_ACCENT.get(accent, "#86661f")
    parts = [paper_sheet(w, h, 200 + index, (18, 16, 364, 228))]
    parts.append(text(36, 47, f"0{index + 1} / {tile['eyebrow']}", 8.1, "mono", ink, 500, letter_spacing=1.15, cls="fade", style="--i:30ms"))
    parts.append(text(360, 89, f"0{index + 1}", 54, "display", PAPER_DEEP, 900, "end", 0, 0.9, "fade", "--i:80ms"))
    parts.append(f'<g class="bob" style="--i:-{500 + index * 700}ms">{motif(tile["icon"], 326, 38, 0.92, ink)}</g>')
    title_size = fit_size(tile["title"], "display", 268, 33, 24)
    parts.append(text(36, 102, tile["title"], title_size, "display", INK, 900, cls="rise", style="--i:90ms"))
    parts.append(
        f'<path d="{rough_line(38, 116, 38 + min(measure(tile["title"], "display", title_size, 900) + 10, 240), 113, 210 + index, 1.2, 1.5)}" '
        f'stroke="{color}" stroke-width="2.1" stroke-linecap="round" fill="none" opacity=".9" class="draw" pathLength="1" style="--i:210ms"/>'
    )
    desc_size = 14.2
    lines = wrap(tile["line"], "ui", desc_size, 318, 400, 3)
    while len(lines) > 2 and desc_size > 12.4:
        desc_size -= 0.5
        lines = wrap(tile["line"], "ui", desc_size, 318, 400, 3)
    for line_index, line in enumerate(lines):
        parts.append(text(36, 142 + line_index * 19, line, desc_size, "ui", "#514e49", 400, cls="fade", style=f"--i:{260 + line_index * 55}ms"))

    parts.append(text(36, 207, tile["meta"], 8.0, "mono", "#736e65", 500, letter_spacing=0.9, cls="fade", style="--i:390ms"))
    parts.append(text(306, 228, "OPEN", 8.2, "mono", ink, 500, letter_spacing=1.2, cls="fade", style="--i:430ms"))
    parts.append(arrow(338, 225, 364, 225, 220 + index, ink, 1.25, "fade nudge"))
    parts.append(f'<circle cx="344" cy="47" r="3.1" fill="{color}" opacity=".9" class="pulse" style="--i:-{200 + index * 800}ms"/>')
    return svg_doc(
        w,
        h,
        "".join(parts),
        delay,
        f"{tile['title']} — {tile['eyebrow']}",
        tile["line"],
    )


# --------------------------------------------------------------------------- chart
def nice_date(iso: str | None) -> str:
    if not iso:
        return "—"
    date = dt.date.fromisoformat(iso)
    return f"{date.strftime('%b')} {date.day}"


def render_chart() -> str:
    w, h = 1180, 430
    parts = [paper_sheet(w, h, 31, (24, 22, 1132, 386))]
    parts.append(text(56, 54, "CONTRIBUTIONS / 02", 9.5, "mono", INK_ACCENT["mustard"], 500, letter_spacing=1.7, cls="fade", style="--i:20ms"))
    parts.append(text(1124, 54, "ROLLING 12 MONTHS · UPDATED DAILY", 8.8, "mono", "#6c6861", 500, "end", 1.15, cls="fade", style="--i:70ms"))
    parts.append(text(56, 105, "THE YEAR IN INK", 37, "display", INK, 900, cls="rise", style="--i:60ms"))

    total = int(DATA.get("total", 0))
    quiet = total < 10
    subtitle = "a quiet year, mostly paper." if quiet else "every small mark leaves a trace."
    parts.append(text(56, 140, subtitle, 23.5, "hand", INK_ACCENT["wood"], 600, cls="fade", style="--i:150ms"))

    big = str(total)
    parts.append(text(56, 246, big, 92 if len(big) < 3 else 70, "display", INK, 900, cls="pop", style="--i:180ms"))
    total_x = 56 + measure(big, "display", 92 if len(big) < 3 else 70, 900) + 14
    parts.append(text(total_x, 212, "CONTRIBUTIONS", 8.4, "mono", "#716c63", 500, letter_spacing=1.25, cls="fade", style="--i:280ms"))
    parts.append(text(total_x, 230, f"SINCE {DATA['range']['from'][:4]}", 7.4, "mono", "#8b857b", 400, letter_spacing=0.9, cls="fade", style="--i:310ms"))

    streak = DATA.get("streak", {})
    busiest = DATA.get("busiest") or {}
    stats = [
        ("CURRENT STREAK", f"{streak.get('current', 0)}", "day" if streak.get("current", 0) == 1 else "days", f"longest {streak.get('longest', 0)}"),
        ("ACTIVE DAYS", f"{DATA.get('active_days', 0)}", "days", f"of 365"),
        ("BUSIEST DAY", nice_date(busiest.get("date")), "", f"{busiest.get('count', 0)} contribution" + ("s" if busiest.get("count", 0) != 1 else "")),
    ]
    for index, (label, value, unit, note) in enumerate(stats):
        x = 56 + index * 132
        parts.append(text(x, 300, label, 7.7, "mono", "#777168", 500, letter_spacing=0.95, cls="fade", style=f"--i:{350 + index * 55}ms"))
        value_size = 28 if len(value) <= 3 else 19
        parts.append(text(x, 332, value, value_size, "display", INK, 900, cls="rise", style=f"--i:{380 + index * 60}ms"))
        if unit:
            unit_x = x + measure(value, "display", value_size, 900) + 4
            parts.append(text(unit_x, 331, unit, 13, "hand", "#6b665e", 600, cls="fade", style=f"--i:{410 + index * 60}ms"))
        parts.append(text(x, 354, note, 14.5, "hand", "#6f6a61", 600, cls="fade", style=f"--i:{440 + index * 60}ms"))

    # Chart geometry.
    left, right = 492, 1118
    baseline, top = 350, 132
    months = DATA.get("months", [])
    if len(months) > 12:
        months = months[-12:]
    values = [int(m.get("count", 0)) for m in months]
    scale_max = max(4, max(values, default=0))
    slot = (right - left) / max(len(months), 1)
    bar_w = min(34, slot * 0.62)

    for line_index in range(5):
        y = baseline - (baseline - top) * line_index / 4
        parts.append(
            f'<path d="{rough_line(left, y, right, y, 300 + line_index, 0.6, 0)}" fill="none" '
            f'stroke="{"#b9b5ac" if line_index == 0 else "#d4d0c7"}" stroke-width="{1 if line_index == 0 else 0.7}" '
            f'stroke-dasharray="{"none" if line_index == 0 else "3 5"}" opacity="{0.75 if line_index == 0 else 0.65}"/>'
        )
        if line_index in (0, 2, 4):
            parts.append(text(left - 12, y + 3, str(round(scale_max * line_index / 4)), 8.2, "mono", "#8b857b", 500, "end"))

    current_month = dt.date.today().strftime("%Y-%m")
    for index, month in enumerate(months):
        x = left + index * slot + (slot - bar_w) / 2
        value = values[index] if index < len(values) else 0
        label = month["month"][5:7]
        month_name = dt.date(int(month["month"][:4]), int(month["month"][5:7]), 1).strftime("%b").upper()
        delay_start = 180 + index * 48
        if value > 0:
            height = max(16, value / scale_max * (baseline - top - 6))
            parts.append(
                f'<g class="grow" style="--i:{delay_start}ms">'
                f'<rect x="{x:.1f}" y="{baseline - height:.1f}" width="{bar_w:.1f}" height="{height:.1f}" rx="2.2" fill="{BRAND}"/>'
                f'<rect x="{x:.1f}" y="{baseline - height:.1f}" width="{bar_w:.1f}" height="{height:.1f}" rx="2.2" fill="url(#hatchBrand)"/>'
                f'<path d="{rough_line(x, baseline - height, x + bar_w, baseline - height, 400 + index, 0.5, 0.5)}" stroke="{BRAND_DARK}" stroke-width="0.9" fill="none" opacity=".65"/>'
                "</g>"
            )
            parts.append(text(x + bar_w / 2, baseline - height - 7, value, 9.0, "mono", BRAND_DARK, 500, "middle", 0, 1, "pop", f"--i:{delay_start + 260}ms"))
        else:
            parts.append(
                f'<g class="fade" style="--i:{delay_start}ms">'
                f'<path d="{rough_line(x, baseline - 1, x + bar_w, baseline - 1, 420 + index, 0.4, 0.8)}" stroke="{HATCH_LIGHT}" stroke-width="2" stroke-linecap="round" fill="none"/>'
                "</g>"
            )
        active_month = month["month"] == current_month
        parts.append(
            text(
                x + bar_w / 2,
                375,
                month_name,
                8.8,
                "mono",
                BRAND_DARK if active_month else "#6f6a61",
                500,
                "middle",
                0.5,
                1,
                "fade",
                f"--i:{330 + index * 19}ms",
            )
        )
        if active_month:
            parts.append(f'<circle cx="{x + bar_w / 2:.1f}" cy="{380:.1f}" r="1.7" fill="{RED}" class="pulse" style="--i:-1s"/>')

    parts.append(text(1118, 402, "INK / PAPER / QUIET PERSISTENCE", 7.5, "mono", "#8a847a", 500, "end", 1.15, cls="fade", style="--i:820ms"))
    return svg_doc(
        w,
        h,
        "".join(parts),
        BASE["contributions"],
        "Contributions per month",
        f"{total} contributions in the last year, {DATA.get('active_days', 0)} active days, "
        f"{streak.get('current', 0)}-day streak, busiest day {nice_date(busiest.get('date'))}.",
    )


# --------------------------------------------------------------------------- repository card
def render_repo(repo: dict, index: int) -> str:
    w, h = 1180, 250
    accent = repo.get("accent", "mustard")
    color = FILL.get(accent, MUSTARD)
    ink = INK_ACCENT.get(accent, "#86661f")
    parts = [paper_sheet(w, h, 500 + index, (24, 20, 1132, 208))]
    parts.append(text(56, 52, f"FEATURED REPOSITORY / 0{index + 1}", 8.8, "mono", ink, 500, letter_spacing=1.5, cls="fade", style="--i:30ms"))
    parts.append(text(56, 198, f"0{index + 1}", 86, "display", PAPER_DEEP, 900, "start", 0, 0.95, "fade", "--i:70ms"))
    parts.append(f'<g class="bob" style="--i:-{900 + index * 800}ms">{motif(repo["motif"], 206, 79, 1.55, ink)}</g>')
    parts.append(
        f'<g class="draw" fill="none" stroke="{INK}" stroke-width="1.2" stroke-linecap="round" opacity=".35">'
        f'<path d="{rough_line(296, 48, 294, 202, 510 + index, 1.1, 2)}" pathLength="1" style="--i:220ms"/>'
        "</g>"
    )

    parts.append(text(330, 62, repo["name"], 9.4, "mono", "#6f6a61", 500, letter_spacing=1.0, cls="fade", style="--i:90ms"))
    title_size = fit_size(repo["title"], "display", 526, 43, 30)
    parts.append(text(330, 108, repo["title"], title_size, "display", INK, 900, cls="rise", style="--i:110ms"))
    parts.append(
        f'<path d="{rough_line(332, 123, 332 + min(measure(repo["title"], "display", title_size, 900) + 8, 520), 120, 530 + index, 1.3, 1.5)}" '
        f'stroke="{color}" stroke-width="2.2" stroke-linecap="round" fill="none" opacity=".9" class="draw" pathLength="1" style="--i:250ms"/>'
    )
    desc_size = 16
    lines = wrap(repo["description"], "ui", desc_size, 536, 400, 2)
    while len(lines) > 2 and desc_size > 13:
        desc_size -= 0.5
        lines = wrap(repo["description"], "ui", desc_size, 536, 400, 2)
    for line_index, line in enumerate(lines):
        parts.append(text(330, 144 + line_index * 20, line, desc_size, "ui", "#4f4c47", 400, cls="fade", style=f"--i:{290 + line_index * 45}ms"))

    stack_x = 330
    for stack_index, label in enumerate(repo.get("stack", [])[:4]):
        body, width = pill(stack_x, 183, label, "#625e57", PAPER_SHADOW, 21)
        parts.append(f'<g class="fade" style="--i:{380 + stack_index * 45}ms">{body}</g>')
        stack_x += width + 7

    parts.append(stamp(1014, 38, 108, repo.get("status", "PUBLIC"), ink, 540 + index, -2.5))
    stars = int(repo.get("stars", 0))
    star_value = str(stars) if stars else "NEW"
    parts.append(text(1122, 96, star_value, 40 if len(star_value) <= 3 else 28, "display", INK, 900, "end", 0, 1, "rise", f"--i:{420 + index * 30}ms"))
    parts.append(text(1122, 116, "STARS" if stars else "REPOSITORY", 7.8, "mono", "#736e65", 500, "end", 1.15, cls="fade", style="--i:470ms"))
    parts.append(text(932, 154, repo.get("language", "CODE").upper(), 8.2, "mono", "#6a655d", 500, letter_spacing=0.9, cls="fade", style="--i:500ms"))
    parts.append(text(1122, 154, f"{repo.get('language_percent', 100)}%", 8.2, "mono", "#6a655d", 500, "end", 0.9, cls="fade", style="--i:500ms"))
    parts.append(f'<rect x="932" y="161" width="190" height="7" rx="3.5" fill="{PAPER_DEEP}"/>')
    pct = max(0, min(100, int(repo.get("language_percent", 100))))
    parts.append(
        f'<g class="growx" style="--i:{540 + index * 30}ms">'
        f'<rect x="932" y="161" width="{190 * pct / 100:.1f}" height="7" rx="3.5" fill="{color}"/>'
        f'<rect x="932" y="161" width="{190 * pct / 100:.1f}" height="7" rx="3.5" fill="url(#hatchBrand)"/>'
        "</g>"
    )
    parts.append(text(932, 209, "VIEW REPOSITORY", 8.2, "mono", ink, 500, letter_spacing=1.1, cls="fade", style="--i:590ms"))
    parts.append(arrow(1044, 206, 1122, 206, 550 + index, ink, 1.35, "fade nudge"))
    parts.append(f'<circle cx="1118" cy="209" r="3" fill="{color}" opacity=".9" class="pulse" style="--i:-{600 + index * 900}ms"/>')
    return svg_doc(
        w,
        h,
        "".join(parts),
        BASE.get(f"repo-{index}", 1000 + index * 120),
        f"{repo['title']} — featured repository",
        repo["description"],
    )


# --------------------------------------------------------------------------- contribution graph
def render_graph() -> str:
    w, h = 1180, 360
    parts = [paper_sheet(w, h, 61, (24, 20, 1132, 318))]
    parts.append(text(56, 52, "CONTRIBUTION GRAPH / 03", 9.5, "mono", INK_ACCENT["mustard"], 500, letter_spacing=1.7, cls="fade", style="--i:20ms"))
    parts.append(text(56, 98, "THE YEAR IN INK", 36, "display", INK, 900, cls="rise", style="--i:60ms"))
    total = int(DATA.get("total", 0))
    active_days = int(DATA.get("active_days", 0))
    streak = int(DATA.get("streak", {}).get("current", 0))
    parts.append(text(56, 132, f"{active_days} active days · {streak}-day streak", 22.5, "hand", INK_ACCENT["wood"], 600, cls="fade", style="--i:150ms"))
    parts.append(text(1124, 52, "LAST 365 DAYS", 8.8, "mono", "#6c6861", 500, "end", 1.15, cls="fade", style="--i:70ms"))

    # Legend.
    legend_y = 87
    parts.append(text(1016, legend_y, "LESS", 7.8, "mono", "#777168", 500, "end", 1.0, cls="fade", style="--i:100ms"))
    for i, fill in enumerate(GRID):
        parts.append(f'<rect x="{1026 + i * 17}" y="{legend_y - 11}" width="13" height="13" rx="2.5" fill="{fill}" stroke="#d2cec5" stroke-width="0.5"/>')
    parts.append(text(1124, legend_y, "MORE", 7.8, "mono", "#777168", 500, "start", 1.0, cls="fade", style="--i:100ms"))

    days = DATA.get("days", [])
    by_date = {d["date"]: int(d["count"]) for d in days}
    if not days:
        parts.append(text(590, 220, "NO PUBLIC CONTRIBUTIONS YET", 10, "mono", "#777168", 500, "middle", 1.4))
        return svg_doc(w, h, "".join(parts), BASE["graph"], "Contribution graph", "No contribution data.")

    start = dt.date.fromisoformat(days[0]["date"])
    end = dt.date.fromisoformat(days[-1]["date"])
    grid_start = start - dt.timedelta(days=(start.weekday() + 1) % 7)
    weeks: list[dt.date] = []
    cursor = grid_start
    while cursor <= end:
        weeks.append(cursor)
        cursor += dt.timedelta(days=7)
    # Keep a stable 53 columns even when the range rounds to 52.
    while len(weeks) < 53:
        weeks.append(cursor)
        cursor += dt.timedelta(days=7)
    weeks = weeks[:53]

    left = 90
    top = 166
    cell = 14
    gap = 5
    step = cell + gap
    max_day = max(1, int(DATA.get("max_day", 1)))
    colors = ["#e6e3dc", "#ead9c4", "#d7b188", "#c08a55", "#a46632"]

    month_labels = {}
    for week_index, week_start in enumerate(weeks):
        for day_index in range(7):
            date = week_start + dt.timedelta(days=day_index)
            if date < start or date > end:
                fill = "none"
                count = 0
            else:
                count = by_date.get(date.isoformat(), 0)
                if count <= 0:
                    level = 0
                else:
                    ratio = count / max_day
                    level = 1 if ratio <= 0.25 else 2 if ratio <= 0.5 else 3 if ratio <= 0.75 else 4
                fill = colors[level]
            x = left + week_index * step
            y = top + day_index * step
            if fill != "none":
                title = f"{date.isoformat()}: {count} contribution" + ("s" if count != 1 else "")
                parts.append(
                    f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="3" fill="{fill}" '
                    f'stroke="{"#c9c2b6" if count == 0 else "#9b6a40"}" stroke-width="0.45" '
                    f'class="cellfade" style="--i:{week_index * 24 + day_index * 4}ms"><title>{esc(title)}</title></rect>'
                )
            if day_index == 0 and date.day <= 7 and date.month not in month_labels:
                month_labels[date.month] = (week_index, date)
        # Month tick labels at the first full week of each month.
        for day_index in (0, 3):
            date = week_start + dt.timedelta(days=day_index)
            if date < start or date > end:
                continue
            actual = dt.date(date.year, date.month, 1)
            if actual.weekday() == 6 and actual == date:
                month_labels.setdefault(date.month, (week_index, date))

    # A slow ink scan: keeps the card alive after the one-shot entrance.
    if not STATIC:
        parts.append(
            "<defs><linearGradient id=\"scanGrad\" x1=\"0\" y1=\"0\" x2=\"1\" y2=\"0\">"
            f'<stop offset="0" stop-color="{BRAND_DARK}" stop-opacity="0"/>'
            f'<stop offset="0.5" stop-color="{BRAND_DARK}" stop-opacity="0.22"/>'
            f'<stop offset="1" stop-color="{BRAND_DARK}" stop-opacity="0"/>'
            "</linearGradient>"
            '<clipPath id="graphClip"><rect x="86" y="162" width="1016" height="138" rx="4"/></clipPath></defs>'
            '<g clip-path="url(#graphClip)">'
            '<rect class="scan" x="0" y="162" width="190" height="138" fill="url(#scanGrad)"/>'
            "</g>"
        )

    for month, (week_index, date) in sorted(month_labels.items(), key=lambda item: item[1][0]):
        x = left + week_index * step
        parts.append(text(x, 156, date.strftime("%b").upper(), 8.2, "mono", "#6f6a61", 500, letter_spacing=0.45))

    for day_index, label in ((1, "MON"), (3, "WED"), (5, "FRI")):
        parts.append(text(78, top + day_index * step + 10.5, label, 7.6, "mono", "#8a847a", 500, "end", 0.4))

    # Mark the latest active day, if it is recent enough to feel like "now".
    active = [d for d in days if int(d["count"]) > 0]
    if active:
        last = dt.date.fromisoformat(active[-1]["date"])
        if (end - last).days <= 14:
            week_index = (last - grid_start).days // 7
            day_index = (last.weekday() + 1) % 7
            cx = left + week_index * step + cell / 2
            cy = top + day_index * step + cell / 2
            parts.append(
                f'<g class="ping" fill="none" stroke="{INK_ACCENT["red"]}" stroke-width="1.35" stroke-linecap="round" opacity=".9" style="animation-delay:-1.2s">'
                f'<circle cx="{cx}" cy="{cy}" r="10.5" pathLength="1"/>'
                f"</g>"
            )
            label_x = cx - 4 if cx > w - 120 else cx + 14
            label_anchor = "end" if cx > w - 120 else "start"
            parts.append(text(label_x, cy - 13, "last mark", 17, "hand", INK_ACCENT["red"], 600, label_anchor, 0, 1, "fade", "--i:1650ms"))

    note = "the year is still mostly paper." if total < 10 else "every square is a day that counted."
    parts.append(text(56, 325, note, 20, "hand", "#6f6a61", 600, cls="fade", style="--i:1450ms"))
    parts.append(text(1124, 325, f"UPDATED {DATA.get('generated_at', '')[:10]}", 7.6, "mono", "#8a847a", 500, "end", 0.9, cls="fade", style="--i:1500ms"))
    return svg_doc(
        w,
        h,
        "".join(parts),
        BASE["graph"],
        "Contribution graph",
        f"{total} contributions across {active_days} active days, in door-wood ink.",
    )


# --------------------------------------------------------------------------- preview / main
def preview_html(files: list[dict]) -> str:
    cards = []
    tile_open = False
    for item in files:
        is_tile = item.get("group") == "tiles"
        if is_tile and not tile_open:
            cards.append('<div class="row">')
            tile_open = True
        if tile_open and not is_tile:
            cards.append("</div>")
            tile_open = False
        cards.append(
            f'<figure><a href="{esc(item["href"])}"><img src="{esc(item["file"])}" alt="{esc(item["alt"])}"></a>'
            f'<figcaption>{esc(item["caption"])}</figcaption></figure>'
        )
    if tile_open:
        cards.append("</div>")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>Profile cards preview</title>
<style>
  body {{ margin: 0; padding: 36px 20px 64px; background: #e9e5dc; font: 14px/1.5 ui-monospace, monospace; color: #4d4942; }}
  main {{ max-width: 1000px; margin: 0 auto; }}
  h1 {{ font: 400 15px/1.4 ui-monospace, monospace; letter-spacing: .16em; text-transform: uppercase; color: #6a655d; }}
  figure {{ margin: 0 0 26px; }}
  img {{ display: block; width: 100%; height: auto; }}
  figcaption {{ padding-top: 5px; font-size: 10px; letter-spacing: .08em; text-transform: uppercase; color: #847e74; }}
  .row {{ display: flex; gap: 8px; }}
  .row figure {{ flex: 1 1 0; }}
  .row img {{ width: 100%; }}
</style>
</head>
<body>
<main>
<h1>Profile cards / {'static final frame' if STATIC else 'animated preview'} / {dt.date.today().isoformat()}</h1>
{''.join(cards)}
</main>
</body>
</html>
"""


def main() -> None:
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    outputs: list[tuple[str, str, str]] = []

    def write(name: str, content: str) -> None:
        (CARD_DIR / name).write_text(content, encoding="utf-8")
        outputs.append((name, content, ""))

    global TEXT_LOG
    TEXT_LOG = []
    write("hero.svg", render_hero())

    for index, tile in enumerate(PROFILE["tiles"][:3]):
        TEXT_LOG = []
        delay = BASE.get(tile["file"], BASE["tile-github.svg"] + index * 110)
        write(tile["file"], render_tile(tile, index, delay))

    TEXT_LOG = []
    write("contributions.svg", render_chart())

    for index, repo in enumerate(PROFILE["featured"]):
        TEXT_LOG = []
        write(repo["file"], render_repo(repo, index))

    TEXT_LOG = []
    write("graph.svg", render_graph())

    # Validate every document before it is written into the README.
    for name, content, _ in outputs:
        ET.fromstring(content)

    files = [
        {"file": "hero.svg", "alt": f"{PROFILE['name']} — {PROFILE['role']}", "caption": "01 / Hero", "href": PROFILE["links"]["github"]},
        {"file": PROFILE["tiles"][0]["file"], "alt": "GitHub", "caption": "02 / GitHub", "href": PROFILE["tiles"][0]["href"], "group": "tiles"},
        {"file": PROFILE["tiles"][1]["file"], "alt": "SecureNet Monitor", "caption": "03 / SecureNet", "href": PROFILE["tiles"][1]["href"], "group": "tiles"},
        {"file": PROFILE["tiles"][2]["file"], "alt": "Portfolio", "caption": "04 / Portfolio", "href": PROFILE["tiles"][2]["href"], "group": "tiles"},
        {"file": "contributions.svg", "alt": "Contribution chart", "caption": "05 / Contributions", "href": PROFILE["links"]["github"]},
    ]
    for index, repo in enumerate(PROFILE["featured"]):
        files.append(
            {
                "file": repo["file"],
                "alt": repo["title"],
                "caption": f"0{6 + index} / {repo['title']}",
                "href": repo["href"],
            }
        )
    files.append({"file": "graph.svg", "alt": "Contribution graph", "caption": "08 / The year in ink", "href": PROFILE["links"]["github"]})
    (CARD_DIR / "preview.html").write_text(preview_html(files), encoding="utf-8")

    total_kb = sum(len(content.encode("utf-8")) for _, content, _ in outputs) / 1024
    mode = "static" if STATIC else "animated"
    print(f"Rendered {len(outputs)} {mode} cards into cards/ ({total_kb:.0f} KB total).")
    print("Preview: cards/preview.html")


if __name__ == "__main__":
    main()
