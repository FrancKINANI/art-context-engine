"""The reader view (§7). Server-rendered HTML, no build step.

The document is the page; the context rail sits beside it and the deepening
expands inline. Nothing here is a framework: the MVP needs one view, and a
template engine would be more code than the view.

Two rendering rules from the spec are enforced in code:

* citation pins are numbers from `render.citation_index`, so a footnote in the
  text always matches the attribution list;
* a source card with `LINK_ONLY`/`METADATA_ONLY` shows *"read at source"* where a
  quote would be — never text, never a paraphrase presented as a quotation
  (§7.2).

The visual language is in `CSS` below: a printed edition. Warm stock with a
fibre grain, ink for rules and buttons, one red for the marks that matter, and
hairlines doing the work that shadows do on a screen. Fraunces sets the display
type and Newsreader the reading column; a dark "night edition" is the same
layout on inverted stock. Everything is a file under /static so the
Content-Security-Policy can keep forbidding inline code; see `src/api/app.py`.
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from urllib.parse import urlparse

from src import rights
from src.answer.render import citation_index
from src.models import (
    Answer,
    Block,
    BlockKind,
    Conflict,
    ConflictKind,
    ContextPack,
    Deepening,
    Gap,
    Source,
    Sufficiency,
    TimelineEvent,
    Work,
)
from src.temporal import describe

# ═══════════════════════════════════════════════════════════════════════════
# DESIGN SYSTEM
# ═══════════════════════════════════════════════════════════════════════════

CSS = """
/* ── Faces ──────────────────────────────────────────────────────────────
   Self-hosted (OFL). No CDN: the CSP allows fonts from 'self' only, and a
   reading product should not phone a third party to render its text.        */
@font-face {
  font-family: "Fraunces"; font-style: normal; font-weight: 100 900;
  font-display: swap;
  src: url("/static/fonts/fraunces-latin.woff2") format("woff2");
}
@font-face {
  font-family: "Newsreader"; font-style: normal; font-weight: 200 700;
  font-display: swap;
  src: url("/static/fonts/newsreader-latin.woff2") format("woff2");
}
@font-face {
  font-family: "Newsreader"; font-style: italic; font-weight: 200 500;
  font-display: swap;
  src: url("/static/fonts/newsreader-italic-latin.woff2") format("woff2");
}

/* ── Tokens ───────────────────────────────────────────────────────────────
   Squared paper: warm stock, a 24px grid, ink, one red. There are no rules
   in this sheet — no hairline runs the width of the page — so division is
   done by space, tint and vertical marks instead. --ink is the strongest
   contrast and is what buttons and text-heavy borders are cut from, so a
   theme is a swap of a few values rather than a second stylesheet.          */
:root {
  color-scheme: light;
  --paper: #f3eee1;
  --paper-hi: #fcf9f0;
  --tint: rgba(22, 19, 15, .055);
  --grid: rgba(22, 19, 15, .042);
  --grid-strong: rgba(22, 19, 15, .075);
  --ink: #16130f;
  --text: #1a1611;
  --dim: #4b4238;
  --faint: #6a6154;
  --accent: #9d2f1c;
  --accent-2: #21364f;
  --accent-soft: rgba(157, 47, 28, .09);
  --rule: rgba(22, 19, 15, .34);
  --rule-soft: rgba(22, 19, 15, .16);
  --shadow-1: 0 1px 0 rgba(22, 19, 15, .05), 0 16px 30px -26px rgba(22, 19, 15, .55);
  --shadow-2: 0 2px 2px rgba(22, 19, 15, .05), 0 40px 60px -44px rgba(22, 19, 15, .5);
  --btn-bg: #16130f;
  --btn-fg: #fcf9f0;

  --masthead-h: 72px;
  --wrap: 1400px;
  --pad: clamp(16px, 2.6vw, 40px);
  --grid-step: 24px;

  --font-display: "Fraunces", ui-serif, Georgia, "Times New Roman", serif;
  --font-body: "Newsreader", ui-serif, Georgia, serif;
  --font-mono: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace;

  --ease: cubic-bezier(.22, .61, .36, 1);
  --ease-out: cubic-bezier(.16, 1, .3, 1);
}

/* The night edition: same sheet, unlit. */
:root[data-theme="dark"] {
  color-scheme: dark;
  --paper: #12100e;
  --paper-hi: #1a1714;
  --tint: rgba(238, 231, 216, .055);
  --grid: rgba(238, 231, 216, .038);
  --grid-strong: rgba(238, 231, 216, .07);
  --ink: #eee7d8;
  --text: #e9e2d3;
  --dim: #b6ab98;
  --faint: #948a79;
  --accent: #e0795f;
  --accent-2: #93b2d6;
  --accent-soft: rgba(224, 121, 95, .12);
  --rule: rgba(238, 231, 216, .3);
  --rule-soft: rgba(238, 231, 216, .16);
  --shadow-1: 0 1px 0 rgba(0, 0, 0, .4), 0 16px 30px -26px rgba(0, 0, 0, .9);
  --shadow-2: 0 2px 2px rgba(0, 0, 0, .4), 0 40px 60px -44px rgba(0, 0, 0, .9);
  --btn-bg: #eee7d8;
  --btn-fg: #12100e;
}

/* ── Reset ─────────────────────────────────────────────────────────────── */
*, *::before, *::after { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; scroll-behavior: smooth; }
@media (prefers-reduced-motion: reduce) { html { scroll-behavior: auto; } }
body {
  margin: 0;
  background-color: var(--paper);
  /* Squared paper: a fine 24px grid, every fifth line heavier — the sheet a
     school exercise is written on. It is texture, at 4% ink, not a rule. */
  background-image:
    linear-gradient(to right, var(--grid-strong) 1px, transparent 1px),
    linear-gradient(to bottom, var(--grid-strong) 1px, transparent 1px),
    linear-gradient(to right, var(--grid) 1px, transparent 1px),
    linear-gradient(to bottom, var(--grid) 1px, transparent 1px);
  background-size:
    calc(var(--grid-step) * 5) calc(var(--grid-step) * 5),
    calc(var(--grid-step) * 5) calc(var(--grid-step) * 5),
    var(--grid-step) var(--grid-step),
    var(--grid-step) var(--grid-step);
  color: var(--text);
  font-family: var(--font-body);
  font-size: 1.0625rem;
  line-height: 1.7;
  font-optical-sizing: auto;
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
  overflow-x: hidden;
}
/* Fibre on top of the grid: what stops it reading as a CSS background. */
body::after {
  content: "";
  position: fixed; inset: 0; z-index: 60; pointer-events: none;
  opacity: .5; mix-blend-mode: multiply;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='p'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23p)' opacity='.11'/%3E%3C/svg%3E");
}
:root[data-theme="dark"] body::after { opacity: .2; }

img, svg { max-width: 100%; }
h1, h2, h3, h4 {
  font-family: var(--font-display);
  font-weight: 500;
  font-variation-settings: "SOFT" 18, "WONK" 0;
  letter-spacing: -.032em;
  line-height: 1.06;
  margin: 0;
  text-wrap: balance;
  color: var(--text);
}
p { margin: 0 0 1.05em; text-wrap: pretty; }
a { color: var(--accent); text-decoration-thickness: 1px; text-underline-offset: .18em; }
a:hover { color: var(--ink); }
::selection { background: var(--ink); color: var(--paper); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
button { font: inherit; color: inherit; }
[hidden] { display: none !important; }

main { position: relative; z-index: 1; }
.wrap {
  width: 100%;
  max-width: var(--wrap);
  margin-inline: auto;
  padding-inline: var(--pad);
}
.sr-only {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0;
}
.skip {
  position: fixed; top: -100px; left: 16px; z-index: 100;
  background: var(--btn-bg); color: var(--btn-fg); padding: 10px 16px;
  font: 500 12px/1 var(--font-mono); letter-spacing: .1em; text-transform: uppercase;
}
.skip:focus { top: 12px; }

/* ── Primitives ───────────────────────────────────────────────────────── */
/* A kicker is the line above a headline on a printed page: caps, spaced,
   marked with a red square. A square, not a dash — this sheet draws no
   horizontal rules. */
.kicker {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .17em;
  text-transform: uppercase; color: var(--dim);
  margin: 0 0 20px;
}
.kicker::before {
  content: ""; width: 7px; height: 7px; background: var(--accent); flex: none;
}
.kicker > span { color: var(--faint); }
.label {
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .15em;
  text-transform: uppercase; color: var(--faint);
}
.meta {
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint); margin: 0 0 12px;
}
/* The masthead is sticky: anything jumped to from a pin or a redirect has to
   land below it, or the heading the reader asked for is hidden behind it. */
:target { scroll-margin-top: calc(var(--masthead-h) + 16px); }

/* Classification stamps, as tinted squares rather than boxes with outlines. */
.chip {
  display: inline-flex; align-items: center; gap: 6px;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .13em;
  text-transform: uppercase; padding: 5px 8px 4px;
  color: var(--dim); background: var(--tint); white-space: nowrap;
}
.chip-ok { color: var(--paper-hi); background: var(--ink); }
.chip-thin { color: var(--dim); background: var(--tint); }
.chip-warn { color: var(--paper-hi); background: var(--accent); }
.chip-verdigris { color: var(--accent-2); background: color-mix(in srgb, var(--accent-2) 12%, transparent); }

/* ── Masthead ─────────────────────────────────────────────────────────── */
.masthead {
  position: sticky; top: 0; z-index: 50;
  /* Nearly the sheet, not a bar: the grid keeps showing through, so there is
     no seam and no rule under it. */
  background: color-mix(in srgb, var(--paper) 88%, transparent);
  -webkit-backdrop-filter: saturate(140%) blur(10px);
  backdrop-filter: saturate(140%) blur(10px);
  transition: box-shadow .3s var(--ease);
}
.masthead.scrolled { box-shadow: 0 22px 30px -30px rgba(22, 19, 15, .6); }
.masthead-in {
  display: flex; align-items: center; gap: 26px;
  min-height: var(--masthead-h);
  transition: min-height .3s var(--ease);
}
.masthead.scrolled .masthead-in { min-height: 60px; }
.brand {
  display: inline-flex; align-items: center; gap: 12px; flex: none;
  text-decoration: none; color: var(--ink);
  font-family: var(--font-display); font-weight: 600;
  font-size: 1.7rem; line-height: 1;
  letter-spacing: -.05em; text-transform: uppercase;
  font-variation-settings: "SOFT" 0, "WONK" 0;
  transition: font-size .3s var(--ease), color .2s var(--ease);
}
.masthead.scrolled .brand { font-size: 1.34rem; }
.brand:hover { color: var(--accent); }
.brand .brand-rule {
  width: 9px; height: 9px; background: var(--accent); flex: none;
  align-self: center; transition: transform .35s var(--ease);
}
.brand:hover .brand-rule { transform: scale(1.3); }
.masthead-note {
  margin: 0; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .16em; text-transform: uppercase; color: var(--faint);
  white-space: nowrap; padding-left: 26px;
  transition: opacity .25s var(--ease);
}
.masthead.scrolled .masthead-note { opacity: 0; }
.menu { display: flex; align-items: center; gap: 24px; margin-left: auto; }
.menu a {
  position: relative; padding-block: 3px;
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .15em;
  text-transform: uppercase; text-decoration: none;
  color: var(--dim);
  transition: color .18s var(--ease);
}
.menu a:hover { color: var(--ink); }
.menu a[aria-current="page"] { color: var(--ink); }
.menu a[aria-current="page"]::after {
  content: ""; position: absolute; left: 50%; bottom: -7px; transform: translateX(-50%);
  width: 5px; height: 5px; background: var(--accent);
}
.theme-toggle {
  width: 30px; height: 30px; flex: none; display: grid; place-items: center;
  border: 0; background: none; padding: 0; cursor: pointer;
  color: var(--faint);
  transition: color .2s var(--ease);
}
.theme-toggle:hover { color: var(--accent); }
.theme-toggle .glyph { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; }
/* Paper is the default, so the button offers the night. */
.theme-toggle .sun { display: none; }
.theme-toggle .moon { display: block; }
:root[data-theme="dark"] .theme-toggle .sun { display: block; }
:root[data-theme="dark"] .theme-toggle .moon { display: none; }
@media (max-width: 900px) {
  .masthead-note { display: none; }
  .menu { gap: 16px; }
}
@media (max-width: 560px) {
  .masthead-in { gap: 12px; min-height: 60px; }
  .brand { font-size: 1.26rem; gap: 8px; }
  .brand .brand-rule { width: 7px; height: 7px; }
  .menu { gap: 13px; }
  .menu a { font-size: 9.5px; letter-spacing: .1em; }
}
@media (max-width: 400px) {
  /* Brand, switch and three links do not fit a 320px phone. Plans and
     Account are still in the colophon, so they leave the bar. */
  .menu a[href="/pricing"], .menu a[href="/account"] { display: none; }
  .display { font-size: 2.3rem; }
}

/* ── The front-page flag ──────────────────────────────────────────────── */
.flag { padding-block: clamp(24px, 3vw, 38px) clamp(6px, 1vw, 12px); }
.flag-meta {
  display: flex; flex-wrap: wrap; gap: 6px 24px; align-items: baseline;
  justify-content: space-between;
  margin: 0 0 10px;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .17em;
  text-transform: uppercase; color: var(--faint);
}
.flag-name {
  font-family: var(--font-display); font-weight: 600;
  font-size: clamp(3.4rem, .8rem + 12vw, 10.5rem);
  line-height: .78; letter-spacing: -.06em; text-transform: uppercase;
  font-variation-settings: "SOFT" 0, "WONK" 0;
  margin: 0; color: var(--ink);
}
/* On the front page the flag is the nameplate, so the bar carries only the
   navigation until the flag scrolls away. visibility, not opacity: an
   invisible link is still a tab stop. */
.page-home .masthead .brand { visibility: hidden; }
.page-home .masthead .masthead-note { visibility: hidden; }
.page-home .masthead.scrolled .brand { visibility: visible; }
.page-home .masthead.scrolled .masthead-note { visibility: visible; }

/* ── Buttons and fields ──────────────────────────────────────────────── */
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 9px;
  padding: 13px 22px; cursor: pointer;
  border: 0; background: var(--btn-bg); color: var(--btn-fg);
  font-family: var(--font-mono); font-size: 10px; font-weight: 500;
  letter-spacing: .14em; text-transform: uppercase; text-decoration: none;
  transition: background .18s var(--ease), color .18s var(--ease), transform .18s var(--ease);
}
.btn:hover { background: var(--accent); color: var(--paper-hi); transform: translateY(-1px); }
.btn-ghost { background: var(--tint); color: var(--text); }
.btn-ghost:hover { background: var(--ink); color: var(--paper-hi); }

/* Fields are tinted blocks, not underlines: this sheet draws no rules. */
.ask { display: flex; gap: 12px; align-items: stretch; }
.ask input[type="text"], .ask input[type="email"], .rate-form input[type="email"] {
  flex: 1; min-width: 0;
  padding: 14px 16px;
  border: 0;
  background: var(--tint);
  color: var(--text);
  font-family: var(--font-body);
  font-size: clamp(1.08rem, 1rem + .3vw, 1.2rem);
  transition: background .18s var(--ease);
}
.ask input::placeholder { color: var(--faint); font-style: italic; }
.ask input:focus { outline: 2px solid var(--accent); outline-offset: -2px; background: var(--paper-hi); }
.ask button {
  flex: none; display: inline-flex; align-items: center; gap: 10px;
  padding: 14px 22px; cursor: pointer;
  border: 0; background: var(--btn-bg); color: var(--btn-fg);
  font-family: var(--font-mono); font-size: 10px; font-weight: 500;
  letter-spacing: .14em; text-transform: uppercase;
  transition: background .18s var(--ease), transform .18s var(--ease);
}
.ask button:hover { background: var(--accent); color: var(--paper-hi); }
.ask button svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.8; transition: transform .25s var(--ease); }
.ask button:hover svg { transform: translateX(3px); }
@media (max-width: 560px) {
  .ask { flex-direction: column; }
  .ask button { justify-content: center; padding: 14px 18px; }
}

/* ── The lead: headline, deck, the question, today's document ─────────── */
.hero {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) minmax(0, .88fr);
  gap: clamp(32px, 4.4vw, 84px);
  align-items: start;
  padding-block: clamp(26px, 3.4vw, 46px) clamp(38px, 5vw, 74px);
}
.hero-copy { min-width: 0; }
.display {
  font-size: clamp(2.7rem, 1.1rem + 4.9vw, 5rem);
  line-height: .95;
  letter-spacing: -.048em;
  font-weight: 500;
  font-variation-settings: "SOFT" 10, "WONK" 1;
  margin: 0 0 24px;
}
.display em {
  font-style: italic;
  color: var(--accent);
  font-variation-settings: "SOFT" 90, "WONK" 1;
}
.display .line { display: block; }
.lede {
  font-size: clamp(1.06rem, .99rem + .34vw, 1.19rem);
  line-height: 1.68;
  color: var(--dim);
  max-width: 44ch;
  margin-bottom: 30px;
}
.lede b { color: var(--text); font-weight: 600; }

/* The record's live numbers, under the lede. Typographic, not a stat card. */
.register-line {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 16px;
  margin: -14px 0 26px;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
}
.register-line b { color: var(--ink); font-weight: 400; }
.register-scope { color: var(--dim); }
.register-scope::before {
  content: ""; display: inline-block; width: 6px; height: 6px;
  background: var(--accent-2); margin-right: 9px; vertical-align: 1px;
}
.register-line a { color: var(--accent); text-decoration: none; }
.register-line a:hover { text-decoration: underline; text-underline-offset: 2px; }

/* ── The clipping: a sheet of the paper, laid on the page ────────────── */
.plate-col { position: relative; min-width: 0; max-width: 620px; }
.plate-wrap { position: relative; perspective: 1600px; padding: 0 6px 42px; }
.plate {
  position: relative; z-index: 1;
  /* flat, deliberately: a preserve-3d parent paints coplanar children in
     depth order, which put the stamp behind the sheet. */
  transform: rotateX(var(--rx, 2deg)) rotateY(var(--ry, -2.5deg)) rotateZ(var(--rz, -.4deg));
  transition: transform .7s var(--ease-out), box-shadow .7s var(--ease-out);
  background: var(--paper-hi);
  color: var(--text);
  padding: clamp(20px, 2.2vw, 30px) clamp(18px, 2.2vw, 28px) clamp(20px, 2.4vw, 26px);
  box-shadow: var(--shadow-2);
}
.plate::before {
  content: ""; position: absolute; inset: 0;
  pointer-events: none; opacity: .45; mix-blend-mode: multiply;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='140'%3E%3Cfilter id='p'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='140' height='140' filter='url(%23p)' opacity='.12'/%3E%3C/svg%3E");
}
.plate a { color: var(--accent); }
.plate-head {
  position: relative;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  margin-bottom: 18px;
}
.plate-head .label { color: var(--ink); }
.plate-q {
  position: relative;
  font-family: var(--font-display); font-size: clamp(1.2rem, 1.5vw, 1.62rem);
  line-height: 1.1; letter-spacing: -.032em; margin: 0 0 14px;
  font-weight: 500; color: var(--ink);
}
.plate-link { text-decoration: none; display: block; }
.plate-link:hover .plate-q { text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 4px; }
.plate-thesis {
  position: relative;
  font-family: var(--font-body); font-size: 15.5px; line-height: 1.55;
  color: var(--dim); margin: 0 0 18px;
}
.plate-srcs { position: relative; list-style: none; margin: 0 0 16px; padding: 0; }
.plate-srcs li {
  display: grid; grid-template-columns: 18px 1fr; gap: 8px;
  padding: 6px 0;
  font-size: 13.5px; line-height: 1.34; color: var(--dim);
}
.plate-srcs .n { font-family: var(--font-mono); font-size: 9.5px; color: var(--accent); padding-top: 2px; }
.plate-foot {
  position: relative;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding-right: 68px;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .14em;
  text-transform: uppercase; color: var(--faint);
}
/* The stamp: a rubber mark, not a badge. Plain 2D — inside a preserve-3d
   parent a translated child can be painted behind the sheet, and a stamp
   that disappears is worse than no stamp. */
.plate-seal {
  position: absolute; right: -22px; bottom: -22px; z-index: 3;
  width: 84px; height: 84px; border-radius: 50%;
  display: grid; place-items: center;
  transform: rotate(-10deg);
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 7%, var(--paper-hi));
  text-align: center;
  border: 2px solid var(--accent);
  font-family: var(--font-mono); font-size: 7px; letter-spacing: .13em;
  text-transform: uppercase; line-height: 1.5;
  box-shadow: 0 10px 22px -16px rgba(22, 19, 15, .85);
}
.plate-seal::before {
  content: ""; position: absolute; inset: 7px; border-radius: 50%;
  border: 1px dashed var(--accent); opacity: .45;
}
.plate-seal b { display: block; font-family: var(--font-display); font-size: 18px; letter-spacing: .01em; line-height: 1; }
.plate-note {
  margin: 12px 0 0;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .13em;
  text-transform: uppercase; color: var(--faint);
}
.plate-note a { color: var(--accent); text-underline-offset: 3px; }
.plate-glare {
  position: absolute; inset: 0; z-index: 2;
  pointer-events: none; opacity: 0;
  transition: opacity .5s var(--ease-out);
  background: radial-gradient(220px 220px at var(--mx, 50%) var(--my, 0%),
    rgba(255, 255, 255, .55), rgba(255, 255, 255, 0) 62%);
  mix-blend-mode: soft-light;
}
.plate-shadow { display: none; }

/* ── Bands: sections of the edition ────────────────────────────────────
   No rules between sections: the space does it, and every section opens on
   a heading with a red square, which is the only mark on the sheet.        */
.band { padding-block: clamp(40px, 5.2vw, 86px); }
.band-grid {
  display: grid; grid-template-columns: minmax(0, .78fr) minmax(0, 1.22fr);
  gap: clamp(26px, 4.6vw, 88px); align-items: start;
}
.band-head h2 {
  font-size: clamp(1.5rem, 1.05rem + 1.7vw, 2.35rem);
  margin-bottom: 14px; letter-spacing: -.04em;
  padding-left: 22px; position: relative;
}
.band-head h2::before {
  content: ""; position: absolute; left: 0; top: .42em;
  width: 9px; height: 9px; background: var(--accent);
}
.band-head p { color: var(--dim); margin: 0; max-width: 36ch; font-size: 1.02rem; }
.clauses { list-style: none; margin: 0; padding: 0; counter-reset: clause; }
.clauses li {
  counter-increment: clause;
  display: grid; grid-template-columns: 34px minmax(0, 1fr);
  gap: 4px 16px; padding: 0 0 26px;
  margin: 0 0 26px;
}
.clauses li:last-child { padding-bottom: 0; margin-bottom: 0; }
.clauses li::before {
  content: counter(clause, decimal-leading-zero);
  grid-row: span 2;
  font-family: var(--font-mono); font-size: 11px; letter-spacing: .08em;
  color: var(--accent); padding-top: 4px;
}
.clauses h3 { font-size: 1.18rem; margin: 0 0 7px; letter-spacing: -.026em; }
.clauses p { color: var(--dim); font-size: 1rem; margin: 0; max-width: 54ch; }

.sec-head {
  display: flex; align-items: baseline; justify-content: space-between;
  gap: 18px; margin-bottom: 18px;
}
.sec-head h2 {
  font-size: clamp(1.35rem, 1.1rem + .95vw, 1.95rem);
  letter-spacing: -.038em; padding-left: 22px; position: relative;
}
.sec-head h2::before {
  content: ""; position: absolute; left: 0; top: .42em;
  width: 9px; height: 9px; background: var(--accent);
}
.sec-head a {
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .12em;
  text-transform: uppercase; text-decoration: none; color: var(--faint);
  white-space: nowrap;
}
.sec-head a:hover { color: var(--accent); }

/* ── Also in this edition: the news list, two columns, no rules ───────── */
.news { padding-block: clamp(8px, 1.4vw, 18px) clamp(36px, 4.6vw, 70px); }
.ledger {
  list-style: none; margin: 0; padding: 0;
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: clamp(26px, 4vw, 72px);
}
.ledger li { margin: 0; }
.doc-row {
  display: grid; grid-template-columns: 28px minmax(0, 1fr);
  gap: 4px 14px; align-items: start;
  padding: 13px 12px 13px 0;
  text-decoration: none; color: var(--text);
  transition: background .18s var(--ease), padding-left .18s var(--ease);
}
.doc-row:hover { background: var(--tint); padding-left: 12px; color: var(--text); }
.doc-row .i {
  font-family: var(--font-mono); font-size: 10px; color: var(--accent);
  letter-spacing: .1em; padding-top: 3px;
}
.doc-row .body { display: grid; gap: 5px; min-width: 0; }
.doc-row .q {
  font-family: var(--font-display); font-weight: 500;
  font-size: clamp(1.02rem, .95rem + .32vw, 1.18rem);
  line-height: 1.24; letter-spacing: -.024em;
}
.doc-row .w {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.doc-row .meta-line {
  display: flex; flex-wrap: wrap; gap: 4px 14px;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
}
.doc-row:hover .s { color: var(--accent); }
.doc-empty {
  display: grid; grid-template-columns: 28px minmax(0, 1fr); gap: 14px;
  padding: 18px 0; color: var(--faint);
}
@media (max-width: 860px) {
  .ledger { grid-template-columns: 1fr; }
}

/* ── Document page ────────────────────────────────────────────────────── */
.doc-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: clamp(30px, 3.8vw, 68px);
  align-items: start;
  /* The front page can use the whole screen; a document keeps a measure a
     person can read without turning their head. */
  max-width: 1200px;
  padding-block: clamp(24px, 3.2vw, 44px) clamp(50px, 7vw, 96px);
}
.doc { position: relative; min-width: 0; }

.doc-head { margin-bottom: clamp(26px, 3.4vw, 42px); }
.doc-title {
  font-size: clamp(2.05rem, 1.2rem + 2.2vw, 3.15rem);
  line-height: 1.04;
  letter-spacing: -.045em;
  font-weight: 500;
  font-variation-settings: "SOFT" 12, "WONK" 1;
  margin: 0 0 20px;
}
/* The deck: one sentence, set larger and quieter than the headline. */
.standfirst {
  font-family: var(--font-display);
  font-size: clamp(1.2rem, 1rem + .62vw, 1.5rem);
  font-weight: 400;
  line-height: 1.44;
  letter-spacing: -.022em;
  font-variation-settings: "SOFT" 44, "WONK" 0;
  color: var(--dim);
  margin: 0 0 22px;
  max-width: 30em;
}
.standfirst .pins { font-size: 10px; vertical-align: baseline; margin-left: 6px; }
.doc-work {
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .13em;
  text-transform: uppercase; color: var(--ink);
  margin: 0 0 10px;
}
.doc-work-link {
  margin-left: 12px; color: var(--faint); text-decoration: none;
  letter-spacing: .1em;
}
.doc-work-link:hover { color: var(--accent); text-decoration: underline; }

/* ── A work's drift: what the sources changed ────────────────────────── */
.work-head h1 {
  font-size: clamp(2.3rem, 1.2rem + 3vw, 3.8rem);
  line-height: .98; letter-spacing: -.05em; margin: 0 0 14px;
  font-variation-settings: "SOFT" 12, "WONK" 1;
}
.work-credit {
  margin: 0 0 10px; font-family: var(--font-mono); font-size: 10px;
  letter-spacing: .12em; text-transform: uppercase; color: var(--dim);
}
.work-dateline {
  display: flex; flex-wrap: wrap; gap: 5px 22px;
  margin: 0; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .13em; text-transform: uppercase; color: var(--faint);
}
.work-dateline span:first-child { color: var(--dim); }
.drift { padding-block: clamp(30px, 4vw, 52px) 0; }
.drift-note, .drift-empty {
  margin: 0 0 20px; max-width: 56ch;
  font-size: .93rem; line-height: 1.6; color: var(--dim);
}
.drift-list { list-style: none; margin: 0; padding: 0; }
.drift-event {
  margin: 0 0 18px; padding-left: clamp(14px, 2vw, 22px);
  border-left: 2px solid var(--rule-soft);
}
.drift-event.is-lost { border-left-color: var(--accent); }
.drift-event.is-unreachable { border-left-style: dashed; border-left-color: var(--rule); }
.drift-kind {
  display: flex; flex-wrap: wrap; gap: 4px 14px; align-items: baseline;
  margin: 0 0 5px;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .13em;
  text-transform: uppercase; color: var(--faint);
}
.drift-event.is-lost .drift-kind { color: var(--accent); }
.drift-claim {
  margin: 0 0 5px; font-family: var(--font-display); font-weight: 500;
  font-size: 1.01rem; line-height: 1.34; letter-spacing: -.018em;
  color: var(--ink); max-width: 44em;
}
.drift-event.is-lost .drift-claim {
  text-decoration: line-through;
  text-decoration-color: color-mix(in srgb, var(--accent) 60%, transparent);
}
.drift-src, .drift-in {
  margin: 0; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .1em; text-transform: uppercase; color: var(--faint);
}
.drift-src a { color: var(--accent); text-decoration: none; }
.drift-src a:hover { text-decoration: underline; }
.drift-in { margin-top: 5px; text-transform: none; letter-spacing: 0; font-family: var(--font-body); font-size: .88rem; }
.drift-in a { color: var(--dim); }
.work-docs { padding-block: clamp(34px, 4.4vw, 60px) clamp(48px, 6vw, 90px); }
/* The byline: who assembled it, from what, when — the credit line of the
   piece, set under the deck the way a paper sets it. */
.byline {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px 18px;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--faint);
}
.byline .who { color: var(--dim); }
.copy-link {
  margin-left: auto; display: inline-flex; align-items: center; gap: 7px;
  background: none; border: 0; padding: 3px 0; cursor: pointer;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--faint);
}
.copy-link:hover { color: var(--accent); }
.copy-link svg { width: 11px; height: 11px; fill: none; stroke: currentColor; stroke-width: 1.7; }

/* ── The evidence line: checked, not claimed ───────────────────────────
   One line under the byline that says when the sources were last re-read and
   what survived. It is a tinted block, not a bar with a rule: this sheet
   divides by space.                                                       */
.verify {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 18px;
  margin: 0 0 clamp(22px, 2.6vw, 32px);
  padding: 13px 16px 12px;
  background: var(--tint);
}
.verify-line {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 16px;
  flex: 1 1 320px; margin: 0;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
}
.verify-mark { color: var(--ink); }
.verify-mark::before {
  content: ""; display: inline-block; width: 6px; height: 6px;
  background: var(--accent); margin-right: 9px; vertical-align: 1px;
}
.verify-tally { color: var(--dim); }
.verify-bad { color: var(--accent); text-decoration: none; }
.verify-bad:hover { text-decoration: underline; text-underline-offset: 2px; }
.verify-warn { color: var(--dim); }
.verify-note {
  flex-basis: 100%; margin: 7px 0 0;
  font-family: var(--font-body); font-size: .87rem; line-height: 1.55; color: var(--faint);
}
.verify-form { margin: 0; }
.verify-run {
  padding: 0; border: 0; background: none; cursor: pointer;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .13em;
  text-transform: uppercase; color: var(--accent);
}
.verify-run:hover { color: var(--ink); }

/* The record band: what a document adds to a record people share. A strip of
   facts under the byline, not a badge — a thin rule and a second accent mark,
   so it reads as provenance rather than decoration. */
.record {
  margin: 0 0 clamp(20px, 2.4vw, 30px);
  padding: 11px 0 0;
  border-top: 1px solid var(--rule);
}
.record-line {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 18px;
  margin: 0;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
}
.record-mark { color: var(--ink); }
.record-mark::before {
  content: ""; display: inline-block; width: 6px; height: 6px;
  background: var(--accent-2); margin-right: 9px; vertical-align: 1px;
}
.record-link { color: var(--accent); text-decoration: none; }
.record-link:hover { text-decoration: underline; text-underline-offset: 2px; }
.record-note {
  margin: 7px 0 0; max-width: 62ch;
  font-family: var(--font-body); font-size: .87rem; line-height: 1.55; color: var(--faint);
}

/* Section headings inside the article (corrections, matrix). */
.sec-h {
  display: block; margin: 0 0 12px;
  font-family: var(--font-mono); font-weight: 400; font-size: 9.5px;
  letter-spacing: .16em; text-transform: uppercase; color: var(--ink);
}
.sec-h::before {
  content: ""; display: inline-block; width: 6px; height: 6px;
  background: var(--accent); margin-right: 9px; vertical-align: 1px;
}

/* ── Corrections: what the sources say now ───────────────────────────── */
.corrections {
  margin: clamp(28px, 3.6vw, 46px) 0;
  padding-left: clamp(14px, 2vw, 22px);
  border-left: 2px solid var(--accent);
}
.corrections .sec-h { color: var(--accent); }
.corrections-note {
  margin: 0 0 18px; max-width: 44em;
  font-size: .93rem; line-height: 1.6; color: var(--dim);
}
.correction-list { list-style: none; margin: 0; padding: 0; }
.correction { margin: 0 0 18px; }
.correction:last-child { margin-bottom: 0; }
.correction-claim {
  margin: 0 0 5px;
  font-family: var(--font-display); font-weight: 500; font-size: 1.02rem;
  line-height: 1.34; letter-spacing: -.018em; color: var(--ink);
  text-decoration: line-through;
  text-decoration-color: color-mix(in srgb, var(--accent) 65%, transparent);
  text-decoration-thickness: 1px;
}
.correction.is-unreachable .correction-claim { text-decoration: none; }
.correction-src {
  margin: 0; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .1em; text-transform: uppercase; color: var(--faint);
}
.correction-src a { color: var(--accent); text-decoration: none; }
.correction-src a:hover { text-decoration: underline; }
.correction-why {
  margin: 6px 0 0; max-width: 46em;
  font-size: .89rem; line-height: 1.55; color: var(--dim);
}

/* ── Matrix: claims down, sources across, silence visible ────────────── */
.matrix { margin: clamp(30px, 4vw, 52px) 0 0; }
.matrix-note {
  margin: 0 0 18px; max-width: 58ch;
  font-size: .92rem; line-height: 1.6; color: var(--dim);
}
.matrix-scroll { overflow-x: auto; overscroll-behavior-x: contain; }
.matrix-table {
  width: 100%; min-width: 720px; table-layout: fixed;
  border-collapse: separate; border-spacing: 0 2px; text-align: left;
}
.matrix-table th, .matrix-table td { padding: 10px 12px; vertical-align: top; }
.matrix-table thead th {
  font-family: var(--font-mono); font-weight: 400; font-size: 8.5px;
  letter-spacing: .12em; text-transform: uppercase; color: var(--faint);
}
.matrix-table thead th:first-child { color: var(--ink); }
.matrix-n { display: block; margin-bottom: 4px; color: var(--accent); font-size: 9.5px; }
.matrix-src { display: block; max-width: 18ch; }
.matrix-table thead th:first-child, .matrix-table tbody th { width: 22%; }
.matrix-table tbody th { font-weight: 400; }
.matrix-claim {
  display: block; font-family: var(--font-display); font-weight: 500;
  font-size: .98rem; letter-spacing: -.018em; color: var(--ink);
}
.matrix-subject {
  display: block; margin-top: 3px;
  font-family: var(--font-mono); font-size: 8.5px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
}
.matrix-table td { font-size: .88rem; line-height: 1.45; color: var(--dim); }
.matrix-table td.has { background: var(--tint); color: var(--text); }
.matrix-table td.empty { text-align: center; color: var(--faint); }
.cell-text {
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 4;
  overflow: hidden;
}
.cell-link { color: inherit; text-decoration: none; }
.cell-link:hover { color: var(--accent); text-decoration: underline; text-underline-offset: 2px; }
.cell-flag {
  display: block; margin-top: 7px;
  font-family: var(--font-mono); font-size: 8px; letter-spacing: .12em;
  text-transform: uppercase; color: var(--accent);
}
.matrix-table td.is-changed .cell-text {
  text-decoration: line-through;
  text-decoration-color: color-mix(in srgb, var(--accent) 60%, transparent);
}
.matrix-table td.is-unreachable .cell-flag { color: var(--faint); }
.matrix-table td.is-reworded .cell-flag { color: var(--dim); }

.prose { font-size: clamp(1.05rem, .98rem + .24vw, 1.15rem); }
.prose > .block { margin-bottom: 28px; }
.prose > .block > p { line-height: 1.75; color: var(--text); max-width: 36em; margin-bottom: 6px; }
.prose p { line-height: 1.72; }
.prose .dropcap::first-letter {
  float: left; font-family: var(--font-display); font-weight: 600;
  font-size: 3.4em; line-height: .8;
  padding: .06em .1em 0 0; color: var(--ink);
}

.pins {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .04em;
  vertical-align: super; margin-left: 4px; line-height: 0;
}
.pins a {
  display: inline-block; padding: 1px 3px;
  color: var(--accent); text-decoration: none;
  transition: background .15s var(--ease), color .15s var(--ease);
}
.pins a:hover, .pins a.lit { background: var(--accent); color: var(--paper-hi); }

/* Quotes: an indented block from another book, ruled on the left */
.quote {
  position: relative; margin: 0 0 26px; padding: 2px 0 2px clamp(18px, 2.4vw, 26px);
  border-left: 3px solid var(--ink);
  font-size: 1.1rem; line-height: 1.66;
  color: var(--text); white-space: pre-wrap; max-width: 36em;
}
.quote .src {
  display: block; margin-top: 12px;
  font-family: var(--font-mono); font-style: normal; font-size: 9.5px;
  letter-spacing: .1em; text-transform: uppercase; color: var(--faint);
}
.quote-note {
  margin: -14px 0 26px; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .12em; text-transform: uppercase; color: var(--faint);
}

/* Conflicts: two positions, a vertical rule between them, a verdict below. */
.conflict {
  margin: 0 0 30px; overflow: hidden; background: var(--tint);
}
.conflict-head {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding: 14px 18px;
}
.conflict-q {
  font-family: var(--font-display); font-size: 1.02rem; font-weight: 500; color: var(--text);
  margin: 0; flex: 1 1 220px; line-height: 1.3; letter-spacing: -.018em;
}
.positions {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 1px; background: var(--rule-soft);
}
.pos { background: var(--paper-hi); padding: 18px; min-width: 0; }
.pos-value {
  font-family: var(--font-display); font-size: 1.04rem; font-weight: 500; line-height: 1.34;
  margin: 0 0 10px; color: var(--text); letter-spacing: -.018em;
}
.pos-src {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint); margin: 0 0 10px;
}
.pos blockquote {
  margin: 0; padding-left: 12px; border-left: 2px solid var(--accent);
  font-size: .94rem; line-height: 1.55; color: var(--dim);
}
.verdict {
  margin: 0; padding: 11px 18px;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--dim);
}
.conflict.readings .chip { color: var(--accent-2); background: color-mix(in srgb, var(--accent-2) 12%, transparent); }

/* Gaps: what nobody recorded, set as a note in the margin of the page */
.gaps {
  margin: 0 0 30px; padding: 4px 0 4px clamp(16px, 2.2vw, 22px);
  border-left: 2px dashed var(--rule);
}
.gaps h3 {
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .16em;
  text-transform: uppercase; color: var(--ink); margin-bottom: 10px; font-weight: 400;
}
.gaps ul { margin: 0; padding: 0; list-style: none; }
.gaps li {
  position: relative; padding-left: 16px; margin-bottom: 8px;
  font-size: .98rem; line-height: 1.5; color: var(--dim); max-width: 34em;
}
.gaps li::before { content: "—"; position: absolute; left: 0; color: var(--accent); }
.gaps li:last-child { margin-bottom: 0; }

/* Block tools: deepening and the claim's evidence permalink. */
.block-tools {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px 22px;
}
.claim-link {
  display: inline-flex; align-items: center; margin-top: 6px;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .13em;
  text-transform: uppercase; text-decoration: none; color: var(--faint);
}
.claim-link:hover { color: var(--accent); }

/* ── A claim's evidence page ─────────────────────────────────────────── */
.claim-wrap { max-width: 1080px; padding-block: clamp(28px, 4vw, 52px) clamp(50px, 6vw, 90px); }
.claim-head h1 {
  font-size: clamp(1.85rem, 1.1rem + 2vw, 2.9rem);
  line-height: 1.1; letter-spacing: -.042em; margin: 0 0 16px; max-width: 26em;
  font-variation-settings: "SOFT" 16, "WONK" 1;
}
.claim-meta {
  margin: 0 0 12px; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .11em; text-transform: uppercase; color: var(--faint);
}
.claim-meta a { color: var(--dim); text-decoration: none; }
.claim-meta a:hover { color: var(--accent); }
.claim-state {
  margin: 0; padding: 11px 14px; max-width: 60ch;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--ink); background: var(--tint);
}
.claim-state.is-changed { background: var(--accent-soft); color: var(--accent); }
.claim-state.is-unreachable { color: var(--dim); }
.claim-rests { padding-block: clamp(30px, 4vw, 48px) 0; }
.evidence-list { list-style: none; margin: 0; padding: 0; }
.evidence { margin: 0 0 22px; max-width: 44em; }
.evidence-quote {
  margin: 0 0 10px; padding-left: clamp(14px, 2vw, 20px);
  border-left: 3px solid var(--ink);
  font-size: 1.05rem; line-height: 1.58; color: var(--text);
}
.evidence-quote.is-gated {
  border-left-color: var(--rule); font-style: italic;
  font-size: .95rem; color: var(--dim);
}
.evidence-src {
  margin: 0 0 6px; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .1em; text-transform: uppercase; color: var(--faint);
}
.evidence-src .pin, .field-src .pin { color: var(--accent); margin-right: 8px; }
.evidence-open {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .12em;
  text-transform: uppercase; text-decoration: none; color: var(--accent);
}
.evidence-open:hover { text-decoration: underline; }
.claim-field { padding-block: clamp(30px, 4vw, 48px) 0; }
.claim-note {
  margin: 0 0 18px; max-width: 56ch;
  font-size: .93rem; line-height: 1.6; color: var(--dim);
}
.claim-note strong { color: var(--ink); font-weight: 500; }
.field-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 16px; }
.field-item {
  padding-left: clamp(12px, 1.8vw, 18px);
  border-left: 1px solid var(--rule-soft);
}
.field-item.is-deny { border-left-color: var(--accent); }
.field-value {
  margin: 0 0 5px;
  font-family: var(--font-display); font-weight: 500; font-size: 1.02rem;
  letter-spacing: -.018em; color: var(--ink);
}
.field-item.is-deny .field-value { color: var(--accent); }
.field-quote { margin: 0 0 6px; font-size: .93rem; line-height: 1.55; color: var(--dim); max-width: 40em; }
.field-src { margin: 0; font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em; text-transform: uppercase; color: var(--faint); }
.field-item.is-empty { border-left: 0; padding-left: 0; color: var(--faint); font-style: italic; font-size: .93rem; }
.claim-conflict {
  margin: 22px 0 0; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .1em; text-transform: uppercase; color: var(--accent);
}
.claim-conflict.is-quiet { color: var(--faint); font-family: var(--font-body); font-size: .9rem; letter-spacing: 0; text-transform: none; }
.claim-back {
  margin: clamp(32px, 4vw, 52px) 0 0; font-family: var(--font-mono);
  font-size: 9.5px; letter-spacing: .12em; text-transform: uppercase;
}
.claim-back a { color: var(--faint); text-decoration: none; }
.claim-back a:hover { color: var(--accent); }

/* Deepening */
.deepen {
  display: inline-flex; align-items: center; gap: 7px; margin-top: 6px;
  padding: 4px 0; background: none; border: 0; cursor: pointer;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .13em;
  text-transform: uppercase;
  color: var(--faint); transition: color .18s var(--ease);
}
.deepen:hover { color: var(--accent); }
.deepen .chev { width: 9px; height: 9px; fill: none; stroke: currentColor; stroke-width: 2.2; transition: transform .3s var(--ease); }
.deepen[aria-expanded="true"] { color: var(--accent); }
.deepen[aria-expanded="true"] .chev { transform: rotate(180deg); }
.deepen[disabled] { opacity: .5; cursor: progress; }
.deepening:empty { display: none; }
.deepening {
  margin-top: 14px; padding: 14px 0 0 clamp(14px, 2vw, 22px);
  border-left: 1px solid var(--rule);
}
.deepening .meta {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint); margin: 0 0 10px;
}

.banner {
  display: flex; gap: 14px; align-items: flex-start;
  padding: 14px 16px; margin: 0 0 30px;
  background: var(--tint);
  font-size: .97rem; line-height: 1.55; color: var(--dim);
}
.banner strong {
  color: var(--ink); font-weight: 500;
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .11em;
  text-transform: uppercase; padding-top: 2px; white-space: nowrap;
}
.banner.warn { background: var(--accent-soft); }
.banner.warn strong { color: var(--accent); }

.attribution { margin-top: clamp(32px, 4.4vw, 54px); }
.attribution h3 {
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .16em;
  text-transform: uppercase; color: var(--ink); margin-bottom: 12px; font-weight: 400;
}
.attribution ul { list-style: none; margin: 0 0 16px; padding: 0; }
.attribution li {
  display: grid; grid-template-columns: 24px 1fr; gap: 10px;
  padding: 7px 0;
  font-size: .88rem; line-height: 1.5; color: var(--dim);
}
.attribution li strong { color: var(--accent); font-family: var(--font-mono); font-size: 9.5px; font-weight: 400; padding-top: 3px; }
.attribution .credit { display: block; margin-top: 3px; color: var(--faint); font-size: .81rem; }
.attribution > p { font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em; text-transform: uppercase; color: var(--faint); margin: 0; }

/* ── The rail: a second column, ruled off vertically ─────────────────── */
.rail { display: grid; gap: 30px; align-content: start; }
@media (min-width: 1041px) {
  .rail {
    position: sticky; top: calc(60px + 26px);
    max-height: calc(100vh - 100px);
    overflow-y: auto; overscroll-behavior: contain;
    padding-left: 26px; border-left: 1px solid var(--rule-soft);
    scrollbar-width: thin;
  }
}
.rail section { min-width: 0; }
.rail h3 {
  display: flex; align-items: center; gap: 9px;
  font-family: var(--font-mono); font-size: 9.5px; font-weight: 400;
  letter-spacing: .16em; text-transform: uppercase;
  color: var(--ink); margin: 0 0 14px;
}
.rail h3::before { content: ""; width: 6px; height: 6px; background: var(--accent); flex: none; }

.timeline { list-style: none; margin: 0; padding: 0; position: relative; }
.timeline::before {
  content: ""; position: absolute; left: 2px; top: 8px; bottom: 14px; width: 1px;
  background: var(--rule);
}
.timeline li {
  position: relative; padding: 0 0 16px 16px; margin: 0;
  font-size: .9rem; line-height: 1.46; color: var(--dim);
}
.timeline li::before {
  content: ""; position: absolute; left: -2px; top: 6px; width: 7px; height: 7px;
  background: var(--paper); outline: 1px solid var(--ink);
}
.timeline li:last-child { padding-bottom: 0; }
.timeline .when {
  display: block; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .11em; text-transform: uppercase; color: var(--accent);
  margin-bottom: 2px;
}
.timeline .t-title { color: var(--text); }
.timeline li.undated::before { outline-color: var(--faint); }
.timeline li.undated .when { color: var(--faint); }

.gaps-list { list-style: none; margin: 0; padding: 0; }
.gaps-list li {
  position: relative; padding: 0 0 10px 14px; margin: 0;
  font-size: .9rem; line-height: 1.5; color: var(--dim);
}
.gaps-list li::before { content: "—"; position: absolute; left: 0; color: var(--accent); }

.srcs { list-style: none; margin: 0; padding: 0; }
.srcs li {
  display: grid; grid-template-columns: 22px 1fr; gap: 3px 8px;
  padding: 0 0 14px; margin: 0 0 14px;
  scroll-margin-top: 90px;
  transition: background .2s var(--ease);
}
.srcs li:last-child { margin-bottom: 0; }
.srcs .n { font-family: var(--font-mono); font-size: 10px; color: var(--accent); line-height: 1.5; padding-top: 1px; }
.srcs .who { font-size: .9rem; line-height: 1.44; color: var(--text); transition: color .2s var(--ease); }
.srcs .who em { font-style: italic; }
.srcs .when {
  display: block; font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint); margin-top: 3px;
}
.srcs .who a {
  display: inline-block; margin-top: 5px; font-family: var(--font-mono);
  font-size: 9px; letter-spacing: .11em; text-transform: uppercase;
  text-decoration: none; color: var(--accent);
}
.srcs .who a:hover { text-decoration: underline; }
.srcs li.lit .who { color: var(--accent); }
.srcs li:target { background: var(--accent-soft); box-shadow: 0 0 0 10px var(--accent-soft); }

.rail .ask { flex-direction: column; gap: 10px; }
.rail .ask input[type="text"] { font-size: .95rem; padding: 11px 12px; }
.rail .ask button { padding: 11px 16px; justify-content: center; }

/* ── Candidates ───────────────────────────────────────────────────────── */
.page-head { padding-block: clamp(30px, 4.4vw, 56px) 0; }
.page-head h1, .page-head h2 {
  font-size: clamp(1.95rem, 1.2rem + 2.4vw, 2.95rem);
  margin: 4px 0 14px; letter-spacing: -.045em;
}
.page-head p { color: var(--dim); max-width: 58ch; }
.candidates { list-style: none; margin: 30px 0 0; padding: 0; }
.candidates li {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px 22px;
  align-items: center; padding: 16px 0; margin: 0;
  transition: background .18s var(--ease), padding-left .18s var(--ease);
}
.candidates li:hover { background: var(--tint); padding-left: 12px; }
.candidates .c-title { font-family: var(--font-display); font-weight: 500; font-size: 1.14rem; margin: 0 0 5px; letter-spacing: -.024em; }
.candidates .why {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--faint);
}
.candidates form { margin: 0; }
.candidates button {
  padding: 10px 15px; cursor: pointer;
  border: 0; background: var(--tint); color: var(--text);
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .12em;
  text-transform: uppercase;
  transition: background .18s var(--ease), color .18s var(--ease);
}
.candidates button:hover { background: var(--ink); color: var(--paper-hi); }
@media (max-width: 620px) { .candidates li { grid-template-columns: 1fr; } }

/* ── Open questions ───────────────────────────────────────────────────── */
.oq { list-style: none; margin: 0; padding: 0; }
.oq li { margin: 0; }
.oq a {
  display: flex; flex-wrap: wrap; gap: 4px 18px; justify-content: space-between;
  align-items: baseline; padding: 12px 0;
  text-decoration: none; color: var(--text);
  transition: background .18s var(--ease), padding-left .18s var(--ease);
}
.oq a:hover { background: var(--tint); padding-left: 12px; }
.oq-q { font-family: var(--font-display); font-weight: 500; font-size: 1.04rem; letter-spacing: -.022em; }
.oq-m {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--faint);
}

/* ── Profile: a reader's margin ───────────────────────────────────────── */
.profile-tally {
  display: flex; flex-wrap: wrap; gap: 6px 20px;
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--faint);
}
.profile-tally span { white-space: nowrap; }
.profile-tally b { color: var(--ink); font-weight: 400; }
.profile-grid {
  display: grid; grid-template-columns: 17rem minmax(0, 1fr);
  gap: clamp(22px, 3.6vw, 56px); margin: 34px 0 0;
}
.profile-side h3, .profile-notes h3 {
  font-family: var(--font-mono); font-weight: 400;
  font-size: 9.5px; letter-spacing: .15em; text-transform: uppercase;
  color: var(--ink); margin: 0 0 14px;
}
.badges { list-style: none; margin: 0 0 20px; padding: 0; display: flex; flex-wrap: wrap; gap: 7px; }
.badges li {
  margin: 0; padding: 6px 10px; background: var(--accent-soft);
  color: var(--accent);
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .12em;
  text-transform: uppercase;
}
.profile-note {
  margin: 0 0 12px; max-width: 40ch; font-size: .89rem; line-height: 1.55;
  color: var(--dim);
}
.claim { margin: 20px 0 0; }
.claim h3 {
  font-family: var(--font-mono); font-weight: 400;
  font-size: 9.5px; letter-spacing: .14em; text-transform: uppercase;
  color: var(--ink); margin: 0 0 8px;
}
.claim form { margin: 10px 0 0; display: grid; gap: 8px; max-width: 320px; }
.claim label {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--dim);
}
.claim input {
  width: 100%; padding: 11px 12px; border: 0; background: var(--tint);
  color: var(--text); font-family: var(--font-body); font-size: .97rem;
}
.claim input:focus { outline: 2px solid var(--accent); outline-offset: -2px; background: var(--paper-hi); }
.claim input::placeholder { color: var(--faint); }
.claim button {
  justify-self: start; margin-top: 4px; padding: 10px 15px; cursor: pointer;
  border: 0; background: var(--ink); color: var(--paper-hi);
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .12em;
  text-transform: uppercase;
}
.claim button:hover { background: var(--accent); }
.claim-flash {
  margin: 0 0 10px; padding: 10px 12px; background: var(--accent-soft);
  font-size: .89rem; color: var(--dim);
}
.claim-edit summary {
  cursor: pointer; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .12em; text-transform: uppercase; color: var(--dim);
}
.claim-edit summary:hover { color: var(--accent); }
.profile-note b { color: var(--ink); font-family: var(--font-display); font-size: 1.05rem; font-weight: 500; }
.profile-empty { margin: 0; max-width: 56ch; color: var(--dim); font-style: italic; }
.profile-drafts { margin: clamp(26px, 3.6vw, 44px) 0 0; }
.profile-drafts h3 {
  font-family: var(--font-mono); font-weight: 400;
  font-size: 9.5px; letter-spacing: .14em; text-transform: uppercase;
  color: var(--ink); margin: 0 0 8px;
}
.profile-drafts > .profile-note { margin-bottom: 14px; max-width: 60ch; }
.drafts li { opacity: .94; }
.draft-status {
  margin: 0 0 6px; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .11em; text-transform: uppercase; color: var(--accent);
}
@media (max-width: 760px) {
  .profile-grid { grid-template-columns: 1fr; }
}

/* ── Plans: a rate card, set in two columns ────────────────────────────
   Two plans, two columns, one vertical mark between them. No cards, no
   shadow, no dark panel: the recommended plan is recommended by a red
   stamp and by the price it prints, the way a paper marks an offer.        */
.rates-head { padding-block: clamp(34px, 4.6vw, 66px) 0; }
.rates-head h1 {
  font-size: clamp(2.5rem, 1.1rem + 3.6vw, 4.1rem);
  line-height: .96; letter-spacing: -.052em;
  font-variation-settings: "SOFT" 12, "WONK" 1;
  margin: 0 0 20px;
}
.rates-deck {
  font-size: clamp(1.06rem, .99rem + .34vw, 1.2rem); line-height: 1.62;
  color: var(--dim); max-width: 62ch; margin: 0 0 20px;
}
/* The dateline of the page: what the rates are, when they are current. */
.rates-dateline {
  display: flex; flex-wrap: wrap; gap: 6px 26px;
  margin: 0; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .16em; text-transform: uppercase; color: var(--faint);
}
.rates-dateline span:first-child { color: var(--ink); }

.rates {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: 0; row-gap: clamp(30px, 4vw, 48px);
  align-items: start;
  padding-block: clamp(30px, 4vw, 54px) clamp(40px, 5vw, 72px);
}
.rate { position: relative; display: flex; flex-direction: column; min-width: 0; }
.rate:first-child { padding-right: clamp(28px, 4.4vw, 72px); }
.rate-pro {
  padding-left: clamp(28px, 4.4vw, 72px);
  border-left: 1px solid var(--rule-soft);
}
.rate-no {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  margin: 0 0 16px;
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .2em;
  color: var(--accent);
}
/* The stamp, not a ribbon: a red mark laid on the price of an offer. */
.rate-head {
  display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  margin: 0 0 12px;
}
.rate-stamp {
  padding: 4px 9px 3px;
  font-family: var(--font-mono); font-size: 8.5px; letter-spacing: .16em;
  text-transform: uppercase; color: var(--accent);
  background: var(--accent-soft);
  transform: rotate(-2deg);
}
.rate-name {
  font-family: var(--font-mono); font-weight: 400;
  font-size: 10px; letter-spacing: .18em; text-transform: uppercase;
  color: var(--dim); margin: 0;
}
.rate-pro .rate-name { color: var(--ink); }
.rate-price {
  display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap;
  margin: 0 0 16px; color: var(--ink);
  font-family: var(--font-display); font-weight: 500;
  letter-spacing: -.05em; line-height: .9;
  font-variation-settings: "SOFT" 14, "WONK" 1;
}
.rate-price b { font-size: clamp(3.4rem, 2rem + 4.2vw, 5.6rem); font-weight: 500; }
.rate-cadence {
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .12em;
  text-transform: uppercase; color: var(--faint);
  align-self: flex-end; padding-bottom: clamp(6px, 1vw, 14px);
}
.rate-pitch {
  font-size: 1.02rem; line-height: 1.55; color: var(--dim);
  margin: 0 0 24px; max-width: 34ch;
}
.rate-list {
  list-style: none; margin: 0 0 28px; padding: 0; flex: 1;
  counter-reset: rate-item;
}
.rate-list li {
  position: relative; padding: 0 0 11px 26px;
  font-size: .98rem; line-height: 1.5; color: var(--text);
}
.rate-list li::before {
  counter-increment: rate-item;
  content: counter(rate-item, decimal-leading-zero);
  position: absolute; left: 0; top: .22em;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .06em;
  color: var(--faint);
}
.rate-foot {
  display: flex; flex-direction: column; align-items: flex-start; gap: 12px;
  margin-top: auto;
}
.rate-form { display: flex; flex-direction: column; gap: 10px; width: 100%; max-width: 340px; }
.rate-form input[type="email"] { width: 100%; }
.rate-form button {
  padding: 13px 20px; cursor: pointer; border: 0;
  background: var(--btn-bg); color: var(--btn-fg);
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .14em;
  text-transform: uppercase;
  transition: background .18s var(--ease);
}
.rate-form button:hover { background: var(--accent); color: var(--paper-hi); }
.rate-note {
  margin: 0; max-width: 42ch;
  font-family: var(--font-body); font-size: .89rem; line-height: 1.55;
  color: var(--faint);
}
.rate-cta {
  font-family: var(--font-mono); font-size: 10px; letter-spacing: .13em;
  text-transform: uppercase; text-decoration: none; color: var(--ink);
}
.rate-cta:hover { color: var(--accent); }

/* The small print: three columns of it, under the rates. */
.smallprint { padding-block: clamp(34px, 4.4vw, 64px); }
.smallprint-title {
  display: flex; align-items: center; gap: 10px;
  font-family: var(--font-mono); font-weight: 400; font-size: 10px;
  letter-spacing: .2em; text-transform: uppercase; color: var(--ink);
  margin: 0 0 24px;
}
.smallprint-title::before {
  content: ""; width: 7px; height: 7px; background: var(--accent); flex: none;
}
.smallprint-grid {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: clamp(22px, 3.2vw, 58px);
}
.smallprint-item h3 { font-size: 1.06rem; letter-spacing: -.024em; margin: 0 0 8px; }
.smallprint-item p {
  margin: 0; max-width: 42ch;
  font-size: .92rem; line-height: 1.6; color: var(--faint);
}

/* ── Account: the subscriber's slip, as a page of the paper ──────────── */
.account { padding-block: clamp(34px, 4.6vw, 68px) 0; }
.account-foot { padding-block: clamp(36px, 4.6vw, 64px) clamp(48px, 6.6vw, 96px); }
.account-head h1 {
  font-size: clamp(2.2rem, 1.1rem + 2.9vw, 3.6rem);
  line-height: .98; letter-spacing: -.05em;
  font-variation-settings: "SOFT" 12, "WONK" 1;
  margin: 0 0 14px;
}
.account-who {
  margin: 0; font-family: var(--font-mono); font-size: 10px;
  letter-spacing: .12em; text-transform: uppercase; color: var(--faint);
}
.account-who b { color: var(--ink); font-weight: 400; }
.account-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, .6fr);
  gap: clamp(28px, 4.4vw, 80px); align-items: start;
  padding-top: clamp(26px, 3.4vw, 48px);
}
.facts {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: clamp(18px, 2.6vw, 44px); margin: 0 0 32px;
}
.fact dt {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .14em;
  text-transform: uppercase; color: var(--faint); margin-bottom: 10px;
}
.fact dd {
  margin: 0; font-family: var(--font-display); font-weight: 500;
  font-size: clamp(1.5rem, 1.1rem + 1.2vw, 2.05rem);
  line-height: 1.04; letter-spacing: -.04em; color: var(--ink);
}
.fact-unit {
  display: block; margin-top: 7px;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .12em;
  text-transform: uppercase; color: var(--faint);
}
progress.meter {
  appearance: none; -webkit-appearance: none;
  width: 100%; max-width: 420px; height: 8px; border: 0;
  background: var(--tint); overflow: hidden; margin: 0;
}
progress.meter::-webkit-progress-bar { background: var(--tint); }
progress.meter::-webkit-progress-value { background: var(--ink); }
progress.meter::-moz-progress-bar { background: var(--ink); }
.account-note {
  margin: 12px 0 0; max-width: 46ch;
  font-size: .9rem; line-height: 1.6; color: var(--faint);
}
/* The actions are a column of the page, marked off the way the document
   page marks off its rail: a single vertical rule. */
.account-main { min-width: 0; }
.account-side {
  display: grid; gap: 14px; justify-items: start; align-content: start;
  padding-left: clamp(20px, 2.8vw, 38px);
  border-left: 1px solid var(--rule);
}
.account-side h2 {
  font-family: var(--font-mono); font-weight: 400; font-size: 9.5px;
  letter-spacing: .16em; text-transform: uppercase; color: var(--ink);
  margin: 0 0 2px;
}
.account-side form { margin: 0; }

@media (max-width: 900px) {
  .rates { grid-template-columns: 1fr; }
  .rate:first-child { padding-right: 0; }
  .rate-pro {
    padding-left: 0; padding-top: clamp(30px, 4vw, 46px);
    border-left: 0;
  }
  .smallprint-grid { grid-template-columns: 1fr; }
  .account-grid { grid-template-columns: 1fr; }
  .account-side { padding-left: 0; border-left: 0; }
  .facts { grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); }
}

/* ── Message pages ────────────────────────────────────────────────────── */
.message {
  max-width: 560px; margin: clamp(36px, 6.4vw, 90px) 0 clamp(50px, 7vw, 100px);
}
.message h1, .message h2 { font-size: clamp(1.9rem, 3.2vw, 2.6rem); margin-bottom: 14px; line-height: 1.04; }
.message .question { color: var(--dim); font-size: 1.05rem; margin-bottom: 26px; }
.message .ask { margin-top: 22px; }

/* ── Colophon ─────────────────────────────────────────────────────────── */
.colophon {
  position: relative; z-index: 1;
  padding-block: clamp(30px, 4.4vw, 56px) clamp(24px, 2.8vw, 36px);
}
.colophon-top {
  display: flex; flex-wrap: wrap; gap: 10px 40px; align-items: baseline;
  justify-content: space-between;
}
.colophon .brand-text {
  font-family: var(--font-display); font-weight: 600;
  font-size: 1.2rem; color: var(--ink);
  letter-spacing: -.05em; text-transform: uppercase; margin: 0;
}
.colophon .colophon-line {
  margin: 0; font-family: var(--font-body);
  font-size: .95rem; color: var(--dim); max-width: 54ch;
}
.colophon-grid {
  display: grid; grid-template-columns: 1.5fr 1fr 1fr; gap: 22px 44px;
  margin-top: 26px;
}
.colophon-grid h4 {
  font-family: var(--font-mono); font-size: 9px; font-weight: 400;
  letter-spacing: .16em; text-transform: uppercase; color: var(--faint);
  margin: 0 0 8px;
}
.colophon-grid ul { list-style: none; margin: 0; padding: 0; }
.colophon-grid li { margin: 0 0 3px; }
.colophon-grid a {
  font-family: var(--font-body); font-size: .94rem; color: var(--dim);
  text-decoration: none;
}
.colophon-grid a:hover { color: var(--accent); }
.colophon-grid p { margin: 0; font-size: .89rem; line-height: 1.55; color: var(--faint); }
.colophon-fine {
  margin: 26px 0 0;
  display: flex; flex-wrap: wrap; gap: 6px 18px; justify-content: space-between;
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .12em;
  text-transform: uppercase; color: var(--faint);
}

/* ── Forms index ──────────────────────────────────────────────────────── */
.forms {
  list-style: none; margin: 0; padding: 0;
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: clamp(22px, 3vw, 52px);
  align-content: start;
}
.forms li {
  display: flex; align-items: baseline; justify-content: space-between; gap: 16px;
  padding: 13px 0; margin: 0;
}
.forms .form {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .13em;
  text-transform: uppercase; color: var(--faint); white-space: nowrap;
}
.forms form { margin: 0; }
.forms button {
  background: none; border: 0; padding: 0; cursor: pointer;
  font-family: var(--font-display); font-weight: 500; font-size: 1.02rem;
  letter-spacing: -.02em; color: var(--text); text-align: right;
  transition: color .18s var(--ease);
}
.forms button:hover { color: var(--accent); text-decoration: underline; text-underline-offset: 4px; }
@media (max-width: 700px) { .forms { grid-template-columns: 1fr; } }

/* ── Follow-ups, consulted ────────────────────────────────────────────── */
.followups { margin: 34px 0 0; }
.followups h3 {
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .16em;
  text-transform: uppercase; color: var(--ink); margin: 0 0 10px; font-weight: 400;
}
.followups ul { list-style: none; margin: 0; padding: 0; }
.followups li { margin: 0; padding: 9px 0; }
.followups a {
  font-family: var(--font-display); font-weight: 500; font-size: 1.04rem;
  letter-spacing: -.022em; text-decoration: none; color: var(--text);
}
.followups a:hover { color: var(--accent); }

.consulted { margin: clamp(32px, 4vw, 50px) 0 0; }
.consulted h3 {
  font-family: var(--font-mono); font-weight: 400; font-size: 9.5px;
  letter-spacing: .15em; text-transform: uppercase; color: var(--ink);
  margin: 0 0 10px;
}
.consulted > p { margin: 0 0 14px; max-width: 58ch; font-size: .91rem; color: var(--dim); }
.consulted ul { list-style: none; margin: 0; padding: 0; }
.consulted li {
  margin: 0; padding: 10px 0;
  display: flex; flex-wrap: wrap; gap: 2px 14px; justify-content: space-between;
}
.cons-title { font-size: .96rem; }
.cons-title a { color: var(--text); text-decoration: none; }
.cons-title a:hover { color: var(--accent); }
.cons-meta {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .1em;
  text-transform: uppercase; color: var(--faint);
}

/* ── The margin: notes from readers ──────────────────────────────────── */
.margin { margin: clamp(32px, 4vw, 50px) 0 0; }
.margin h3 {
  font-family: var(--font-mono); font-weight: 400; font-size: 9.5px;
  letter-spacing: .15em; text-transform: uppercase; margin: 0 0 12px; color: var(--ink);
}
.margin-invite {
  margin: 0 0 18px; max-width: 58ch; font-size: 1.01rem; line-height: 1.6;
  color: var(--dim);
}
.notes { list-style: none; margin: 0 0 18px; padding: 0; }
.notes li { margin: 0; padding: 0 0 18px; }
.notes li:last-child { padding-bottom: 0; }
.note-body { margin: 0 0 8px; font-family: var(--font-body); font-size: 1.01rem; }
.notes blockquote {
  margin: 0 0 8px; padding-left: 14px; border-left: 3px solid var(--accent);
  font-family: var(--font-display); font-weight: 400; font-size: 1.06rem; line-height: 1.5;
  letter-spacing: -.018em; color: var(--dim);
}
.note-src {
  margin: 0; font-family: var(--font-mono); font-size: 9px;
  letter-spacing: .1em; text-transform: uppercase; color: var(--faint);
}
.note-src a { color: inherit; text-decoration: none; }
.note-src a:hover { color: var(--accent); }
.note-flash {
  margin: 0 0 16px; padding: 10px 12px; background: var(--accent-soft);
  font-size: .93rem; color: var(--dim);
}
.add-note summary {
  cursor: pointer; font-family: var(--font-mono); font-size: 9.5px;
  letter-spacing: .13em; text-transform: uppercase; color: var(--dim);
}
.add-note summary:hover { color: var(--accent); }
.add-note form { margin: 18px 0 0; display: grid; gap: 10px; max-width: 640px; }
.add-note label {
  font-family: var(--font-mono); font-size: 9px; letter-spacing: .11em;
  text-transform: uppercase; color: var(--dim);
}
.add-note textarea, .add-note input, .add-note select {
  width: 100%; padding: 11px 13px; background: var(--tint);
  border: 0;
  color: var(--text); font-family: var(--font-body); font-size: .97rem;
  resize: vertical;
}
.add-note textarea:focus, .add-note input:focus, .add-note select:focus {
  outline: 2px solid var(--accent); outline-offset: -2px; background: var(--paper-hi);
}
.add-note textarea::placeholder, .add-note input::placeholder { color: var(--faint); }
.add-note button {
  justify-self: start; margin-top: 6px; padding: 11px 16px; cursor: pointer;
  border: 0; background: var(--ink); color: var(--paper-hi);
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .12em;
  text-transform: uppercase;
}
.add-note button:hover { background: var(--accent); }
.note-hint { margin: 4px 0 0; max-width: 56ch; font-size: .86rem; color: var(--dim); }

/* ── Share, endorse, feedback ────────────────────────────────────────── */
.share-strip {
  margin: clamp(32px, 4vw, 50px) 0 0;
  display: flex; flex-wrap: wrap; gap: 20px 44px;
  justify-content: space-between; align-items: flex-start;
}
.share-strip h3 {
  font-family: var(--font-mono); font-weight: 400; font-size: 9.5px;
  letter-spacing: .15em; text-transform: uppercase;
  margin: 0 0 10px; color: var(--ink);
}
.share-links { display: flex; flex-wrap: wrap; gap: 6px 18px; align-items: center; margin: 0; }
.share-links a, .share-links button {
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .14em;
  text-transform: uppercase; color: var(--dim); text-decoration: none;
  background: none; border: 0; padding: 0; cursor: pointer;
}
.share-links a:hover, .share-links button:hover { color: var(--accent); }
.share-links .copy-link { margin: 0; }
.endorse { text-align: right; }
.tally { margin: 0 0 10px; font-family: var(--font-body); font-size: .95rem; color: var(--dim); }
.tally b { font-family: var(--font-display); font-weight: 500; font-size: 1.35rem; color: var(--ink); margin-right: 2px; }
.endorse button {
  padding: 10px 16px; cursor: pointer;
  background: var(--tint); border: 0; color: var(--ink);
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .13em;
  text-transform: uppercase;
  transition: background .18s var(--ease), color .18s var(--ease);
}
.endorse button:hover { background: var(--ink); color: var(--paper-hi); }
.endorsed { margin: 0; font-family: var(--font-body); font-style: italic; color: var(--dim); }
@media (max-width: 620px) {
  .share-strip { display: block; }
  .endorse { text-align: left; margin-top: 18px; }
}

.feedback { margin: clamp(32px, 4vw, 50px) 0 0; }
.feedback h3 {
  font-family: var(--font-mono); font-weight: 400; font-size: 9.5px;
  letter-spacing: .15em; text-transform: uppercase;
  color: var(--ink); margin: 0 0 14px;
}
.feedback form { display: flex; flex-wrap: wrap; gap: 12px 10px; align-items: center; }
.verdicts { display: flex; gap: 8px; flex-wrap: wrap; }
.verdicts button {
  padding: 10px 15px; cursor: pointer;
  background: var(--tint); border: 0; color: var(--text);
  font-family: var(--font-mono); font-size: 9.5px; letter-spacing: .12em;
  text-transform: uppercase;
  transition: background .18s var(--ease), color .18s var(--ease);
}
.verdicts button:hover { background: var(--ink); color: var(--paper-hi); }
.feedback input[type="text"] {
  flex: 1 1 240px; min-width: 0; padding: 11px 13px;
  background: var(--tint); border: 0;
  color: var(--text); font-family: var(--font-body); font-size: .96rem;
}
.feedback input[type="text"]::placeholder { color: var(--faint); }
.feedback input[type="text"]:focus { outline: 2px solid var(--accent); outline-offset: -2px; background: var(--paper-hi); }
.feedback .thanks { color: var(--dim); font-style: italic; margin: 0; max-width: 46ch; }

/* A form that is working: the answer takes seconds, so the button says so and
   a second press is ignored rather than sending the question twice. */
form[aria-busy="true"] button.is-pending { opacity: .68; cursor: progress; }
form[aria-busy="true"] button.is-pending:hover { background: var(--btn-bg); }
/* Where the textarea fallback for "copy" lives while it is selected. */
.copy-sink {
  position: fixed; top: -1000px; left: -1000px;
  width: 1px; height: 1px; opacity: 0; pointer-events: none;
}

/* A theme change is a change of light, not a cross-fade. */
::view-transition-old(root), ::view-transition-new(root) {
  animation: none; mix-blend-mode: normal;
}

/* ── Responsive ───────────────────────────────────────────────────────── */
@media (max-width: 1080px) {
  .hero { grid-template-columns: 1fr; gap: 36px; }
  .plate-col { max-width: 560px; width: 100%; }
  .display { font-size: clamp(2.7rem, 9vw, 4.4rem); }
  .band-grid { grid-template-columns: 1fr; gap: 28px; }
  .doc-grid { grid-template-columns: 1fr; max-width: none; }
}
@media (max-width: 620px) {
  .plate { --rx: 1.5deg; --ry: -2deg; }
  .plate-wrap { padding: 0 4px 22px; }
  .plate-seal { width: 62px; height: 62px; right: 6px; bottom: -14px; }
  .plate-seal b { font-size: 15px; }
  .plate-foot { display: block; padding-right: 58px; line-height: 1.7; }
  .plate-foot > span { display: block; }
  .copy-link { margin-left: 0; }
  .colophon-grid { grid-template-columns: 1fr 1fr; }
  .colophon-fine { flex-direction: column; }
  /* Safari zooms the whole page when a focused field is under 16px. These
     fields are set small for the type scale; on a phone they stay at 16px. */
  .rail .ask input[type="text"], .feedback input[type="text"],
  .add-note textarea, .add-note input, .add-note select,
  .claim input, .plan input[type="email"] { font-size: 16px; }
}

/* ── Print: the document, on paper ───────────────────────────────────────
   The page is already a sheet, so printing is mostly subtraction: the chrome
   goes, the measure is released, and a cited link is written out where the
   link cannot be followed. The grid is kept faintly.                        */
@media print {
  @page { margin: 16mm 15mm; }
  html, body { background: #fff !important; }
  body {
    font-size: 10.5pt; line-height: 1.55;
    background-image:
      linear-gradient(to right, rgba(0, 0, 0, .05) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(0, 0, 0, .05) 1px, transparent 1px);
    background-size: 24px 24px;
  }
  body::after { display: none; }

  .masthead, .colophon, .skip, .rail, .share-strip, .feedback, .followups,
  .add-note, .note-flash, .margin-invite, .copy-link, .deepen,
  .plate-col, .plate-note, .flag, .hero .ask { display: none !important; }

  .wrap { max-width: none; padding: 0; }
  .doc-grid { display: block; padding: 0; max-width: none; }
  .doc-title { font-size: 24pt; margin-top: 0; }
  .standfirst { font-size: 13pt; }
  .prose > .block > p, .quote, .gaps li { max-width: none; }
  .prose .dropcap::first-letter { font-size: 2.6em; color: #111; }
  .plate, .conflict, .banner, .account, .plan { box-shadow: none !important; }

  /* A quotation or a conflict split across pages is a misquotation. */
  .block, .quote, .conflict, .positions, .attribution li { break-inside: avoid; }
  h1, h2, h3 { break-after: avoid; }

  a { color: #111; text-decoration: underline; }
  a[href^="http"]::after {
    content: " (" attr(href) ")";
    font-family: var(--font-mono); font-size: 7.5pt; word-break: break-all;
  }
  .pins a::after, .attribution a::after { content: none; }
  .chip, .badges li { background: #e9e5da !important; color: #333 !important; }
}
"""

#: Served at /static/app.js. Kept out of the HTML so the Content-Security-Policy
#: can forbid inline script entirely — a source string that smuggles markup has
#: nowhere to execute.
SCRIPT = """
(function () {
  'use strict';

  var root = document.documentElement;
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var fine = window.matchMedia('(hover: hover) and (pointer: fine)').matches;

  // ── Theme ────────────────────────────────────────────────────────────
  // The OS preference is the default (the CSS media query decides); an
  // explicit choice is remembered and wins. The switch wipes in from the
  // button, because a theme change is a change of light, not of page.
  var toggle = document.getElementById('theme-toggle');
  var themeMeta = document.querySelector('meta[name="theme-color"]');
  // Paper is the product, so it is the default even on a desktop set to dark:
  // the OS preference is not consulted, and the switch is what is remembered.
  function effectiveTheme() {
    return root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  }
  function syncChrome() {
    if (!themeMeta) return;
    themeMeta.setAttribute('content', effectiveTheme() === 'dark' ? '#12100e' : '#f4efe3');
  }
  function syncToggle() {
    syncChrome();
    if (!toggle) return;
    var light = effectiveTheme() === 'light';
    toggle.setAttribute('aria-pressed', light ? 'true' : 'false');
    toggle.setAttribute('aria-label', light ? 'Switch to the night edition' : 'Switch to the paper edition');
  }
  function applyTheme(next) {
    root.setAttribute('data-theme', next);
    try { localStorage.setItem('ace-theme', next); } catch (e) {}
    syncToggle();
  }
  try {
    var stored = localStorage.getItem('ace-theme');
    if (stored === 'light' || stored === 'dark') root.setAttribute('data-theme', stored);
  } catch (e) {}
  syncToggle();
  if (toggle) {
    toggle.addEventListener('click', function () {
      var next = effectiveTheme() === 'light' ? 'dark' : 'light';
      if (reduce || !document.startViewTransition) { applyTheme(next); return; }
      var box = toggle.getBoundingClientRect();
      var x = box.left + box.width / 2;
      var y = box.top + box.height / 2;
      var far = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
      var wipe = document.startViewTransition(function () { applyTheme(next); });
      wipe.ready.then(function () {
        root.animate(
          { clipPath: ['circle(0px at ' + x + 'px ' + y + 'px)',
                       'circle(' + far + 'px at ' + x + 'px ' + y + 'px)'] },
          { duration: 520, easing: 'cubic-bezier(.16,1,.3,1)',
            pseudoElement: '::view-transition-new(root)' }
        );
      }).catch(function () {});
    });
  }

  // ── Masthead: the bar tightens once you are reading ──────────────────
  var masthead = document.querySelector('.masthead');
  var queued = false;

  function paint() {
    queued = false;
    if (masthead) masthead.classList.toggle('scrolled', window.scrollY > 10);
  }
  function onScroll() {
    if (queued) return;
    queued = true;
    window.requestAnimationFrame(paint);
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onScroll);
  paint();

  // ── Pin ↔ source: the product's one idea, made physical ──────────────
  // Hovering a numbered pin in the prose lights its row in the source list,
  // and the reverse. No tooltip, no popover: the link is the interaction.
  var pins = document.querySelectorAll('.pins a[data-src]');
  var rows = document.querySelectorAll('.srcs li[data-src-row]');
  if (pins.length && rows.length) {
    var byKey = {};
    Array.prototype.forEach.call(rows, function (row) {
      byKey[row.getAttribute('data-src-row')] = row;
    });
    Array.prototype.forEach.call(pins, function (pin) {
      var row = byKey[pin.getAttribute('data-src')];
      if (!row) return;
      var on = function () { row.classList.add('lit'); pin.classList.add('lit'); };
      var off = function () { row.classList.remove('lit'); pin.classList.remove('lit'); };
      pin.addEventListener('pointerenter', on);
      pin.addEventListener('pointerleave', off);
      pin.addEventListener('focus', on);
      pin.addEventListener('blur', off);
      row.addEventListener('pointerenter', on);
      row.addEventListener('pointerleave', off);
    });
  }

  // ── The plate: a sheet that catches the light ────────────────────────
  Array.prototype.forEach.call(document.querySelectorAll('[data-tilt]'), function (el) {
    var glass = el.querySelector('.plate-glare');
    var wrap = el.parentElement;
    if (!fine || reduce) return;
    var max = parseFloat(el.getAttribute('data-tilt')) || 6;
    var frame = null;
    function apply(x, y) {
      el.style.setProperty('--ry', (x * max).toFixed(2) + 'deg');
      el.style.setProperty('--rx', (-y * max).toFixed(2) + 'deg');
      if (glass) {
        glass.style.setProperty('--mx', ((x + 0.5) * 100).toFixed(1) + '%');
        glass.style.setProperty('--my', ((y + 0.5) * 100).toFixed(1) + '%');
      }
    }
    (wrap || el).addEventListener('pointerenter', function () {
      if (glass) glass.style.opacity = '1';
    });
    (wrap || el).addEventListener('pointermove', function (e) {
      if (frame) return;
      frame = window.requestAnimationFrame(function () {
        var r = el.getBoundingClientRect();
        apply((e.clientX - r.left) / r.width - 0.5, (e.clientY - r.top) / r.height - 0.5);
        frame = null;
      });
    });
    (wrap || el).addEventListener('pointerleave', function () {
      if (glass) glass.style.opacity = '0';
      el.style.setProperty('--ry', '0deg');
      el.style.setProperty('--rx', '0deg');
    });
  });

  // ── Deepening: expand in place, under the reader's cursor ────────────
  Array.prototype.forEach.call(document.querySelectorAll('button.deepen'), function (b) {
    b.addEventListener('click', function () {
      var target = document.getElementById('deep-' + b.dataset.block);
      if (!target) return;
      if (b.getAttribute('aria-expanded') === 'true') {
        target.innerHTML = '';
        target.hidden = true;
        b.setAttribute('aria-expanded', 'false');
        return;
      }
      b.disabled = true;
      b.setAttribute('aria-busy', 'true');
      fetch(b.dataset.url, { headers: { 'Accept': 'text/html' } })
        .then(function (res) {
          // A 404 or a 500 is JSON, and injecting it as prose would print an
          // error object where a quotation belongs.
          if (!res.ok) throw new Error('deepen ' + res.status);
          return res.text();
        })
        .then(function (text) {
          target.innerHTML = text;
          target.hidden = false;
          b.setAttribute('aria-expanded', 'true');
        })
        .catch(function () {
          target.innerHTML = '<p class="meta">Could not load the evidence. Try again.</p>';
          target.hidden = false;
        })
        .finally(function () {
          b.disabled = false;
          b.removeAttribute('aria-busy');
        });
    });
  });

  // ── A slow answer says it is working ─────────────────────────────────
  // Assembly reads several sources, so a submit can take seconds. The form
  // is marked busy and the pressed button says what is happening; a second
  // press is dropped rather than sending the same question twice. The button
  // is never disabled: a disabled submit button drops its own name and value
  // from the request, and the feedback form sends its verdict that way.
  Array.prototype.forEach.call(
    document.querySelectorAll('form[method="post"]'),
    function (form) {
      form.addEventListener('submit', function (event) {
        if (form.getAttribute('aria-busy') === 'true') {
          event.preventDefault();
          return;
        }
        form.setAttribute('aria-busy', 'true');
        var button = event.submitter || form.querySelector('button[type="submit"]');
        if (!button) return;
        button.classList.add('is-pending');
        var label = button.querySelector('span');
        if (label) {
          label.dataset.rest = label.textContent;
          label.textContent = 'Asking…';
        }
      });
    }
  );
  // Coming back through the back/forward cache restores the page mid-request:
  // a form still marked busy would refuse the reader's next question.
  window.addEventListener('pageshow', function (event) {
    if (!event.persisted) return;
    Array.prototype.forEach.call(
      document.querySelectorAll('form[aria-busy="true"]'),
      function (form) {
        form.removeAttribute('aria-busy');
        Array.prototype.forEach.call(form.querySelectorAll('.is-pending'), function (b) {
          b.classList.remove('is-pending');
          var label = b.querySelector('span[data-rest]');
          if (label) label.textContent = label.dataset.rest;
        });
      }
    );
  });

  // ── Copy permalink ───────────────────────────────────────────────────
  // A document renders two of these (the header and the share strip), so the
  // handler is bound to every one of them; the copied URL is the permalink,
  // without the query string a redirect or a feedback click leaves behind.
  function permalink() {
    return window.location.origin + window.location.pathname;
  }
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      // No Clipboard API (an insecure origin): select a temporary field and
      // let the browser copy it. If that is refused too, say so rather than
      // claiming a copy that did not happen.
      var sink = document.createElement('textarea');
      sink.className = 'copy-sink';
      sink.value = text;
      sink.setAttribute('readonly', '');
      document.body.appendChild(sink);
      sink.select();
      var copied = false;
      try { copied = document.execCommand('copy'); } catch (err) { copied = false; }
      document.body.removeChild(sink);
      if (copied) resolve(); else reject(new Error('copy unavailable'));
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll('[data-copy]'), function (button) {
    var label = button.querySelector('span') || button;
    var rest = label.textContent;
    var aria = button.getAttribute('aria-label');
    var timer = null;
    function say(word) {
      label.textContent = word;
      button.setAttribute('aria-label', word);
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        label.textContent = rest;
        if (aria === null) button.removeAttribute('aria-label');
        else button.setAttribute('aria-label', aria);
      }, 1600);
    }
    button.addEventListener('click', function () {
      copyText(permalink()).then(
        function () { say('Copied'); },
        function () { say('Copy failed'); }
      );
    });
  });
})();
"""

HEAD = (
    '<link rel="preload" href="/static/fonts/fraunces-latin.woff2" as="font"'
    ' type="font/woff2" crossorigin>'
    '<link rel="preload" href="/static/fonts/newsreader-latin.woff2" as="font"'
    ' type="font/woff2" crossorigin>'
    '<link rel="stylesheet" href="/static/app.css">'
    # A publication syndicates. The feed is also how a reader follows a work
    # without an account, which is the whole posture of the product.
    '<link rel="alternate" type="application/rss+xml"'
    ' title="Subtext — documents" href="/feed.xml">'
    '<script src="/static/app.js" defer></script>'
)


def stylesheet() -> str:
    return CSS


def esc(value: str | None) -> str:
    return html.escape(value or "")


def safe_url(url: str | None) -> str:
    """Only http(s) links are rendered.

    Source URLs come from third-party APIs, not from us. `javascript:` in an
    href is stored XSS with a click as the payload, so the scheme is checked
    rather than escaped.
    """
    candidate = (url or "").strip()
    if candidate.startswith(("http://", "https://")):
        return html.escape(candidate, quote=True)
    return ""


# ═══════════════════════════════════════════════════════════════════════════
# SHELL
# ═══════════════════════════════════════════════════════════════════════════

BRAND = "Subtext"
TAGLINE = "What a work means, and who said so."

_SUN = (
    '<svg class="glyph sun" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<circle cx="12" cy="12" r="4"/>'
    '<path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
    'M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/></svg>'
)
_MOON = (
    '<svg class="glyph moon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a7 7 0 1 0 10.5 10.5Z"/></svg>'
)
_ARROW = (
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<path d="M5 12h14M13 6l6 6-6 6"/></svg>'
)
_COPY = (
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<rect x="9" y="9" width="11" height="11" rx="2"/>'
    '<path d="M5 15V5a2 2 0 0 1 2-2h8"/></svg>'
)
_CHEV = (
    '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    '<path d="M6 9l6 6 6-6"/></svg>'
)


def _nav(active: str = "") -> str:
    def link(href: str, label: str, key: str) -> str:
        current = ' aria-current="page"' if active == key else ""
        return f'<a href="{href}"{current}>{label}</a>'

    return (
        '<header class="masthead"><div class="wrap masthead-in">'
        f'<a class="brand" href="/"><span class="brand-rule" aria-hidden="true"></span>'
        f"{BRAND}</a>"
        f'<p class="masthead-note">{TAGLINE}</p>'
        '<nav class="menu" aria-label="Primary">'
        + link("/", "Ask", "ask")
        + link("/pricing", "Plans", "pricing")
        + link("/account", "Account", "account")
        + "</nav>"
        '<button class="theme-toggle" id="theme-toggle" type="button"'
        ' aria-label="Switch to the night edition" aria-pressed="true">'
        + _SUN + _MOON +
        "</button></div></header>"
    )


_FOOTER = f"""<footer class="colophon"><div class="wrap">
  <div class="colophon-top">
    <p class="brand-text">{BRAND}</p>
    <p class="colophon-line">A document of what the dated sources say, where they
      disagree, and what nobody recorded. The margin is part of the reading.</p>
  </div>
  <div class="colophon-grid">
    <div>
      <h4>Read</h4>
      <ul>
        <li><a href="/">Ask about a work</a></li>
        <li><a href="/pricing">Plans &amp; limits</a></li>
        <li><a href="/account">Your account</a></li>
        <li><a href="/feed.xml">RSS feed</a></li>
        <li><a href="/api/docs">API</a></li>
      </ul>
    </div>
    <div>
      <h4>Colophon</h4>
      <p>Set in Fraunces and Newsreader (SIL Open Font License), served from this
        machine. No trackers, no third-party fonts, no analytics script.</p>
    </div>
    <div>
      <h4>Method</h4>
      <p>Every sentence carries the number of a dated source. Quoted text appears
        only where the licence allows it; otherwise you get the link.</p>
    </div>
  </div>
  <p class="colophon-fine">
    <span>{BRAND} — a research instrument, not a search engine.</span>
    <span>Sources dated and cited · disagreements left standing</span>
  </p>
</div></footer>"""


def _canonical(path: str) -> str:
    try:
        from src.config import settings

        base = (settings.base_url or "").rstrip("/")
    except Exception:
        base = ""
    return f"{base}{path}"


#: The card a link turns into before anyone clicks it. One image for the whole
#: paper: a document's headline is already the interesting part of the preview,
#: and 1,200 documents' worth of generated cards would be a pipeline for a
#: decoration.
SOCIAL_IMAGE = "/static/og.png"
IMAGE_ALT = "Subtext — what a work of art means, and who said so"


def _social_image() -> str:
    return _canonical(SOCIAL_IMAGE)


def _meta_head(
    *, title: str, description: str, path: str, og_type: str,
    published: datetime | None, jsonld: dict | None, noindex: bool,
) -> str:
    """Everything a crawler reads, in one place.

    The canonical URL is built from ACE_BASE_URL so a Railway preview and the
    real domain never compete in an index.
    """
    url = _canonical(path)
    robots = "noindex,nofollow" if noindex else "index,follow,max-image-preview:large"
    parts = [
        f'<link rel="canonical" href="{esc(url)}">',
        f'<meta name="robots" content="{robots}">',
        f'<meta property="og:site_name" content="{BRAND}">',
        f'<meta property="og:type" content="{og_type}">',
        f'<meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description)}">',
        f'<meta property="og:url" content="{esc(url)}">',
        '<meta property="og:locale" content="en_GB">',
        f'<meta property="og:image" content="{esc(_social_image())}">',
        '<meta property="og:image:type" content="image/png">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        f'<meta property="og:image:alt" content="{esc(IMAGE_ALT)}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{esc(title)}">',
        f'<meta name="twitter:description" content="{esc(description)}">',
        f'<meta name="twitter:image" content="{esc(_social_image())}">',
        f'<meta name="twitter:image:alt" content="{esc(IMAGE_ALT)}">',
    ]
    if published is not None:
        parts.append(
            f'<meta property="article:published_time" content="{published.isoformat()}">'
        )
    if jsonld is not None:
        payload = json.dumps(jsonld, ensure_ascii=False, separators=(",", ":"))
        # A data block, not a script: no execution, so the CSP is untouched.
        payload = payload.replace("</", "<\\/")
        parts.append(f'<script type="application/ld+json">{payload}</script>')
    return "".join(parts)


def shell(
    title: str,
    body: str,
    *,
    description: str = "",
    active: str = "",
    path: str = "/",
    page: str = "",
    og_type: str = "website",
    published: datetime | None = None,
    jsonld: dict | None = None,
    noindex: bool = False,
) -> str:
    body_class = f' class="page-{page}"' if page else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<meta name="theme-color" content="#f4efe3">
{_meta_head(title=title, description=description, path=path, og_type=og_type,
            published=published, jsonld=jsonld, noindex=noindex)}    {HEAD}
</head>
<body{body_class}>
<a class="skip" href="#main">Skip to content</a>
{_nav(active)}
{body}
{_FOOTER}
</body></html>"""


def _site_jsonld() -> dict:
    base = _canonical("/")
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebSite",
                "@id": f"{base}#website",
                "url": base,
                "name": BRAND,
                "description": (
                    "A sourced explanation of what a work of art means: dated sources, "
                    "disagreements left standing, and the gaps nobody recorded."
                ),
                "inLanguage": "en",
            },
            {
                "@type": "Organization",
                "@id": f"{base}#publisher",
                "name": BRAND,
                "url": base,
            },
        ],
    }


# ═══════════════════════════════════════════════════════════════════════════
# PAGE
# ═══════════════════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════════════════════
# EVIDENCE: the checked stamp, corrections, and the matrix
# ═══════════════════════════════════════════════════════════════════════════

def _checked_when(ledger) -> str:
    if ledger is None or ledger.checked_at is None:
        return ""
    moment = ledger.checked_at
    return f"{moment:%d %B %Y}, {moment:%H:%M} UTC"


def _record_band(answer: Answer, sources: dict[str, Source], ledger, contributions: list) -> str:
    """The provenance strip, kept in `registre` so the register and the
    document describe the record in the same words."""
    from src.api.registre import record_band

    return record_band(answer, sources, ledger=ledger, notes=len(contributions))


def _verified_html(answer: Answer, ledger) -> str:
    """The line under the byline that says whether the evidence still stands.

    A document that never says when it was last checked is asking to be trusted.
    This says it, counts it, and offers the re-check as one click.
    """
    if ledger is None or not ledger.checks:
        return ""
    counts = ledger.counts()
    from src.evidence import CheckStatus

    changed = counts[CheckStatus.CHANGED]
    unreachable = counts[CheckStatus.UNREACHABLE]
    checked = _checked_when(ledger)

    if not checked:
        stamp = "Never checked"
        note = (
            "The quotes are as they stood when the document was written, on "
            f"{answer.generated_at:%d %B %Y}. Nothing has looked since."
        )
    else:
        stamp = f"Evidence checked {checked}"
        note = ""

    tally = esc(ledger.verdict())
    bad: list[str] = []
    if changed:
        bad.append(
            f'<a class="verify-bad" href="#corrections">{changed} source'
            f"{'s' if changed != 1 else ''} no longer says it</a>"
        )
    if unreachable:
        bad.append(
            f'<span class="verify-warn">{unreachable} could not be read</span>'
        )
    cited_only = counts[CheckStatus.CITATION_ONLY]
    if cited_only:
        bad.append(
            f'<span>{cited_only} named, not quoted</span>'
        )

    return f"""<div class="verify" id="ledger">
  <p class="verify-line">
    <span class="verify-mark">{esc(stamp)}</span>
    <span class="verify-tally">{tally}</span>
    {''.join(bad)}
  </p>
  {f'<p class="verify-note">{esc(note)}</p>' if note else ''}
  <form method="post" action="/a/{esc(answer.id)}/verify#ledger" class="verify-form">
    <button type="submit" class="verify-run">Check the sources again</button>
  </form>
</div>"""


def _corrections_html(answer: Answer, ledger) -> str:
    """What the sources say now, where the document said something else."""
    if ledger is None:
        return ""
    from src.evidence import CheckStatus

    changed = [c for c in ledger.checks if c.status is CheckStatus.CHANGED]
    unreachable = [c for c in ledger.checks if c.status is CheckStatus.UNREACHABLE]
    if not changed and not unreachable:
        return ""

    rows: list[str] = []
    for check in changed:
        link = (
            f'<a href="{esc(check.source_url)}" rel="noopener nofollow">read the page now</a>'
            if check.source_url else "no link on record"
        )
        evidence = (
            f' · <a href="/a/{esc(answer.id)}/c/{esc(check.claim_id)}">evidence</a>'
        )
        rows.append(
            '<li class="correction">'
            f'<p class="correction-claim">{esc(check.text)}</p>'
            f'<p class="correction-src">{esc(check.source_title)}'
            f'{f" · {esc(check.source_date)}" if check.source_date else ""}'
            f" · {link}{evidence}</p>"
            '<p class="correction-why">The page is reachable and no longer '
            "contains the sentence this document used. Treat the claim as "
            "unsupported until it is re-sourced.</p></li>"
        )
    for check in unreachable:
        rows.append(
            '<li class="correction is-unreachable">'
            f'<p class="correction-claim">{esc(check.text)}</p>'
            f'<p class="correction-src">{esc(check.source_title)}</p>'
            f'<p class="correction-why">{esc(check.detail or "The page could not be read.")}'
            " — the claim is neither confirmed nor withdrawn.</p></li>"
        )

    return f"""<section class="corrections" id="corrections">
  <h2 class="sec-h">Corrections</h2>
  <p class="corrections-note">A document is a dated state of the evidence, not
    a fact. These are the claims the last check could not stand up: the page was
    edited, or it could not be read at all.</p>
  <ul class="correction-list">{''.join(rows)}</ul>
</section>"""


_CHECK_RANK = {"CHANGED": 4, "UNREACHABLE": 3, "REWORDED": 2, "HOLDS": 1}
_CHECK_LABEL = {
    "CHANGED": "source changed",
    "UNREACHABLE": "not checked",
    "REWORDED": "reworded",
}


def _cell_state(claim_ids: list[str], states: dict[str, str]) -> str:
    """The worst status in a cell: one broken claim is not averaged away."""
    worst = ""
    for claim_id in claim_ids:
        state = states.get(claim_id, "")
        if _CHECK_RANK.get(state, 0) > _CHECK_RANK.get(worst, 0):
            worst = state
    return worst


def _matrix_html(
    answer: Answer, pack: ContextPack, sources: dict[str, Source], ledger=None
) -> str:
    """Rows are claims, columns are sources, silence is visible."""
    from src.evidence import matrix

    columns, rows = matrix(answer, pack, sources)
    if len(columns) < 2 or not rows:
        return ""
    index = citation_index(answer)
    states = (
        {c.claim_id: c.status.value for c in ledger.checks} if ledger is not None else {}
    )
    subjects = {row.subject for row in rows}

    head = "".join(
        f'<th scope="col"><span class="matrix-n">{index.get(sid, "")}</span>'
        f'<span class="matrix-src">{esc(_short_title(sources[sid].title))}</span></th>'
        for sid in columns
    )
    body = ""
    for row in rows:
        cells = ""
        for sid in columns:
            value = row.cells.get(sid)
            if not value:
                cells += '<td class="empty" aria-label="no claim from this source">·</td>'
                continue
            state = _cell_state(row.claim_ids.get(sid, []), states)
            flag = _CHECK_LABEL.get(state, "")
            state_class = f" is-{esc(state.lower())}" if flag else ""
            first_claim = (row.claim_ids.get(sid) or [""])[0]
            text = esc(value)
            if first_claim:
                text = (
                    f'<a class="cell-link" href="/a/{esc(answer.id)}/c/{esc(first_claim)}">'
                    f"{text}</a>"
                )
            cells += (
                f'<td class="has{state_class}">'
                f'<span class="cell-text">{text}</span>'
                + (f'<span class="cell-flag">{esc(flag)}</span>' if flag else "")
                + "</td>"
            )
        subject = (
            f'<span class="matrix-subject">{esc(row.subject)}</span>'
            if len(subjects) > 1 else ""
        )
        body += (
            f'<tr><th scope="row"><span class="matrix-claim">{esc(row.label)}</span>'
            f"{subject}</th>{cells}</tr>"
        )

    return f"""<section class="matrix" id="matrix">
  <h2 class="sec-h">The evidence, side by side</h2>
  <p class="matrix-note">Every row is a claim the document printed; every column
    is a source it cites. An empty cell means that source said nothing about it —
    a gap, not agreement. A marked cell is a claim the last check could not stand
    up.</p>
  <div class="matrix-scroll">
    <table class="matrix-table">
      <caption class="sr-only">Claims by source</caption>
      <thead><tr><th scope="col">Claim</th>{head}</tr></thead>
      <tbody>{body}</tbody>
    </table>
  </div>
</section>"""


def _short_title(title: str, limit: int = 26) -> str:
    if len(title) <= limit:
        return title
    return title[:limit - 1].rstrip() + "…"


DRIFT_LABEL = {
    "LOST": "No longer says it",
    "UNREACHABLE": "Could not be read",
    "REWORDED": "Reworded",
    "RECOVERED": "Says it again",
}


def _drift_html(digest) -> str:
    """The digest: only claims whose standing changed in the last pass."""
    if digest is None:
        return (
            '<section class="drift" id="drift">'
            '<h2 class="sec-h">Since the last pass</h2>'
            '<p class="drift-empty">This work has not been through a verification '
            "pass yet. The nightly job records what the sources stopped saying — "
            "open any document and check it to set the baseline.</p></section>"
        )

    events = sorted(
        digest.events,
        key=lambda e: ({"LOST": 0, "UNREACHABLE": 1, "REWORDED": 2, "RECOVERED": 3}
                       .get(e.kind.value, 4), e.text),
    )
    if not events:
        return (
            '<section class="drift" id="drift">'
            '<h2 class="sec-h">Since the last pass</h2>'
            '<p class="drift-empty">Nothing changed. Every claim the last pass '
            "checked still stands, or was already marked.</p></section>"
        )

    rows = ""
    for event in events:
        kind = event.kind.value.lower()
        source = esc(event.source_title)
        link = (
            f' <a class="drift-doc" href="{esc(event.source_url)}"'
            ' rel="noopener nofollow">open the page</a>'
            if event.source_url else ""
        )
        rows += (
            f'<li class="drift-event is-{kind}">'
            f'<p class="drift-kind">{esc(DRIFT_LABEL.get(event.kind.value, event.kind.value))}'
            f'<span>{event.at:%d %b %Y}</span></p>'
            f'<p class="drift-claim">{esc(event.text)}</p>'
            f'<p class="drift-src">{source}{link}</p>'
            f'<p class="drift-in">in <a href="/a/{esc(event.answer_id)}">'
            f"{esc(_short_title(event.question, 70))}</a></p></li>"
        )
    return (
        '<section class="drift" id="drift">'
        '<h2 class="sec-h">Since the last pass</h2>'
        '<p class="drift-note">Only claims whose standing changed in this pass. '
        "A claim that held yesterday and holds today is not news.</p>"
        f'<ul class="drift-list">{rows}</ul></section>'
    )


def work_page(
    work: Work,
    answers: list[Answer],
    *,
    digest=None,
    ledgers: dict | None = None,
) -> str:
    """One work, its documents, and what the sources changed about it."""
    ledgers = ledgers or {}
    creator = work.primary_creator.name if work.primary_creator else ""
    credit = " · ".join(
        part for part in (
            creator,
            work.date_created.display if work.date_created else "",
            work.type.value.lower(),
        ) if part
    )

    if digest is not None:
        parts = [
            f"Last pass {digest.checked_at:%d %B %Y}, {digest.checked_at:%H:%M} UTC",
            f"{digest.documents} document{'' if digest.documents == 1 else 's'}",
            f"{digest.claims} claim{'' if digest.claims == 1 else 's'}",
            f"{digest.holding} hold",
        ]
        if digest.broken:
            parts.append(f"{digest.broken} changed")
        dateline = "".join(f"<span>{esc(part)}</span>" for part in parts)
    else:
        dateline = "<span>Never checked</span>"

    rows = ""
    for i, answer in enumerate(answers, start=1):
        ledger = ledgers.get(answer.id)
        verdict = (
            f'<span class="s">{esc(ledger.verdict())}</span>' if ledger is not None else ""
        )
        rows += (
            f'<li><a class="doc-row" href="/a/{esc(answer.id)}">'
            f'<span class="i" aria-hidden="true">{i:02d}</span>'
            f'<span class="body"><span class="q">{esc(answer.question)}</span>'
            f'<span class="meta-line"><time datetime="{answer.generated_at:%Y-%m-%d}">'
            f"{answer.generated_at:%d %b %Y}</time>"
            f'<span class="s">{_ledger_sources(answer)}</span>{verdict}'
            f"</span></span></a></li>"
        )
    documents = (
        f'<ul class="ledger">{rows}</ul>' if rows else
        '<p class="drift-empty">No document has been written on this work yet. '
        '<a href="/">Ask the first question.</a></p>'
    )

    body = f"""<main id="main"><div class="wrap">
<header class="page-head work-head">
  <p class="kicker">Work · drift</p>
  <h1>{esc(work.title)}</h1>
  <p class="work-credit">{esc(credit)}</p>
  <p class="work-dateline">{dateline}</p>
  <p class="drift-note"><a class="record-link"
    href="/w/{esc(work.id)}/registre">The record: what holds, what is contested,
    what nobody recorded <span aria-hidden="true">→</span></a></p>
</header>
{_drift_html(digest)}
<section class="work-docs" id="documents">
  <h2 class="sec-h">Documents on this work</h2>
  {documents}
</section>
</div></main>"""

    return shell(
        f"{work.title} · {BRAND}",
        body,
        description=(
            f"Every document on {work.title}, and what the cited sources "
            "stopped saying since the last check."
        ),
        path=f"/w/{work.id}",
    )


_STATE_LINE = {
    "HOLDS": "The page still contains this sentence",
    "REWORDED": "The page still makes this point, in other words",
    "CHANGED": "The page no longer contains this sentence",
    "UNREACHABLE": "The page could not be read",
    "CITATION_ONLY": "The source may be named, not quoted",
    "NO_URL": "The source has no address to re-read",
    "UNCHECKED": "Not checked since the document was written",
}


def _gated(source: Source, span) -> str:
    """The span, if the licence allows it; otherwise nothing."""
    if source is None or span is None:
        return ""
    return rights.gate_span(source, span.start, span.end) or ""


def claim_page(
    answer: Answer,
    pack: ContextPack,
    sources: dict[str, Source],
    claim_id: str,
    *,
    ledger=None,
) -> str | None:
    """One sentence's evidence: exactly what it rests on, and who else spoke.

    A document is a paragraph, and a paragraph hides unanimity. This page shows
    the claim beside every source in the document that addresses the same point:
    what each says, when, and whether it agrees. Silence is shown as silence.
    """
    from src.answer.claims import from_pack

    extracted = next((e for e in pack.claims if f"c-{e.id}" == claim_id), None)
    if extracted is None:
        return None
    built = {
        claim.id: claim
        for group in from_pack(pack, sources, only_verified=False).values()
        for claim in group
    }
    claim = built.get(claim_id)
    text = claim.text if claim is not None else (extracted.value_text or extracted.predicate)

    check = None
    if ledger is not None:
        check = next((c for c in ledger.checks if c.claim_id == claim_id), None)
    if check is None:
        state, state_note = "UNCHECKED", _STATE_LINE["UNCHECKED"]
    else:
        state = check.status.value
        state_note = _STATE_LINE.get(state, state)
        if ledger is not None and ledger.checked_at is not None:
            state_note += (
                f", checked {ledger.checked_at:%d %B %Y}"
                f" at {ledger.checked_at:%H:%M} UTC"
            )

    # What this sentence itself stands on: one quote per cited source.
    rests: list[str] = []
    for span in (claim.spans if claim is not None else []):
        for source_id in claim.source_ids:
            source = sources.get(source_id)
            if source is None:
                continue
            quote = _gated(source, span)
            pin = citation_index(answer).get(source_id, "")
            rests.append(
                '<li class="evidence">'
                + (f'<blockquote class="evidence-quote">{esc(quote)}</blockquote>' if quote else
                   '<p class="evidence-quote is-gated">Quotation is not licensed for this source; '
                   "the citation is checked, the text is not shown.</p>")
                + f'<p class="evidence-src"><span class="pin">{pin}</span>'
                + f"{esc(source.author or source.title)} · {esc(source.date_document.display if source.date_document else 'undated')}"
                + f" · {esc(source.authority.value.lower())}</p>"
                + (_source_link(source))
                + "</li>"
            )
    if not rests:
        rests.append(
            '<li class="evidence"><p class="evidence-quote is-gated">This sentence has no '
            "verifiable span: it was assembled, not quoted. Treat it as an inference.</p></li>"
        )

    # The rest of the field: every other source in the document on this point.
    fields: list[str] = []
    for other in pack.claims:
        if other.id == extracted.id:
            continue
        if (other.subject, other.predicate) != (extracted.subject, extracted.predicate):
            continue
        source = sources.get(other.source_id)
        if source is None:
            continue
        pin = citation_index(answer).get(source.id, "")
        denies = other.polarity.value == "DENY"
        value = other.value_text or other.predicate.replace("_", " ")
        quote = _gated(source, other.span)
        fields.append(
            f'<li class="field-item{" is-deny" if denies else ""}">'
            f'<p class="field-value">{esc("denies: " if denies else "")}{esc(value)}</p>'
            + (f'<p class="field-quote">{esc(quote)}</p>' if quote else "")
            + f'<p class="field-src"><span class="pin">{pin}</span>'
            + f"{esc(source.author or source.title)} · "
            + f"{esc(source.date_document.display if source.date_document else 'undated')}</p></li>"
        )

    conflicts = [
        c for c in pack.conflicts
        if (c.subject, c.predicate) == (extracted.subject, extracted.predicate)
    ]
    conflict_note = ""
    if conflicts:
        conflict_note = (
            '<p class="claim-conflict">The document prints this point as a '
            f'<a href="/a/{esc(answer.id)}">conflict</a>, not as consensus.</p>'
        )
    elif not fields:
        conflict_note = (
            '<p class="claim-conflict is-quiet">No other source in this document '
            "addresses this point. One source is not agreement.</p>"
        )

    work_title = ""
    try:
        from src.works import get_work

        work = get_work(answer.work_id)
        work_title = work.title if work else ""
    except Exception:
        work_title = ""

    body = f"""<main id="main"><div class="wrap claim-wrap">
<header class="page-head claim-head">
  <p class="kicker">Claim · evidence</p>
  <h1 class="claim-title">{esc(text)}</h1>
  <p class="claim-meta">{esc(work_title)} ·
    <a href="/a/{esc(answer.id)}">{esc(_short_title(answer.question, 80))}</a>
    · {answer.generated_at:%d %B %Y}</p>
  <p class="claim-state is-{esc(state.lower())}">{esc(state_note)}</p>
</header>

<section class="claim-rests" id="rests">
  <h2 class="sec-h">What this sentence rests on</h2>
  <ul class="evidence-list">{''.join(rests)}</ul>
</section>

<section class="claim-field" id="field">
  <h2 class="sec-h">The rest of the field</h2>
  <p class="claim-note">Every other source in this document that speaks to
    <strong>{esc(extracted.predicate.replace("_", " "))}</strong>. A source that says
    nothing here is not a supporting vote.</p>
  <ul class="field-list">{''.join(fields) or '<li class="field-item is-empty">No other source in this document addresses this point.</li>'}</ul>
  {conflict_note}
</section>

<p class="claim-back"><a href="/a/{esc(answer.id)}">← Back to the document</a></p>
</div></main>"""

    return shell(
        f"{_short_title(text, 70)} · {BRAND}",
        body,
        description=(
            f"What this sentence rests on: {text}"
        )[:300],
        path=f"/a/{answer.id}/c/{claim_id}",
        noindex=False,
    )


def _source_link(source: Source) -> str:
    url = safe_url(source.url)
    if not url:
        return ""
    return f'<a class="evidence-open" href="{url}" rel="noopener nofollow">read at source →</a>'


def page(
    answer: Answer,
    pack: ContextPack,
    sources: dict[str, Source],
    *,
    children: list[Answer] | None = None,
    ask_action: str = "/ask",
    feedback_sent: bool = False,
    endorsements: int = 0,
    endorsed: bool = False,
    contributions: list | None = None,
    contributed: str = "",
    handles: dict[str, str] | None = None,
    ledger=None,
) -> str:
    index = citation_index(answer)
    narrative = [
        b for b in answer.blocks
        if b.kind in (BlockKind.CLOSE_READING, BlockKind.CONTEXT, BlockKind.CLOSE)
    ]
    thesis_block = next((b for b in answer.blocks if b.kind == BlockKind.THESIS), None)
    thesis_html = (
        esc(thesis_block.text) + _pins(thesis_block, index)
        if thesis_block is not None else esc(answer.thesis)
    )
    minutes = max(1, round((answer.word_count() or 1) / 210))
    blocks = "".join(
        # A drop cap opens a document that has an argument. A thin document is a
        # record, and a record does not get a display cap.
        _block_html(
            b, answer, index, pack, sources,
            first=(b is narrative[0] and answer.sufficiency == Sufficiency.SUFFICIENT)
            if narrative else False,
        )
        for b in answer.blocks
        if b.kind != BlockKind.THESIS
    )
    path = f"/a/{answer.id}"

    # A paper's article head is four things: the desk, the headline, the deck
    # and the credit. The deck is the thesis, moved out of the body so the
    # reader knows what the piece argues before it starts arguing.
    standfirst = (
        f'<p class="standfirst">{thesis_html}</p>'
        if answer.sufficiency is not Sufficiency.INSUFFICIENT else ""
    )

    body = f"""<main id="main"><div class="wrap doc-grid">
<article class="doc">
  <header class="doc-head">
    <p class="kicker">{_suff_chip(answer)} <span>{esc(_work_type(answer))}</span></p>
    <h1 class="doc-title">{esc(answer.question)}</h1>
    {standfirst}
    <p class="doc-work">{_work_line(pack, sources)}
      <a class="doc-work-link" href="/w/{esc(answer.work_id)}">all documents on this work</a></p>
    <div class="byline">
      <span class="who">Compiled by {BRAND}</span>
      <span>{_source_count(answer, pack)}</span>
      <span>{minutes} min read</span>
      <time datetime="{answer.generated_at:%Y-%m-%d}">{answer.generated_at:%d %B %Y}</time>
      <button class="copy-link" type="button" data-copy aria-label="Copy a link to this document">
        {_COPY}<span>Copy link</span>
      </button>
    </div>
  </header>
  {_record_band(answer, sources, ledger, contributions or [])}
  {_verified_html(answer, ledger)}
  {_sufficiency_banner(answer)}
  <div class="prose">
    {blocks}
    {_children_html(children or [])}
  </div>
  {_corrections_html(answer, ledger)}
  {_matrix_html(answer, pack, sources, ledger)}
  {_consulted_html(answer, pack)}
  {_margin_html(answer, contributions or [], contributed, handles or {})}
  {_share_html(answer, endorsements, endorsed)}
  {_feedback_html(answer, feedback_sent)}
  {_attribution_html(answer, index)}
</article>
<aside class="rail" aria-label="Context">
  {_timeline_html(answer.timeline)}
  {"" if any(b.kind == BlockKind.GAP for b in answer.blocks) else _gaps_html(pack.gaps)}
  {_sources_html(sources, index, answer)}
  <section>
    <h3>Ask a follow-up</h3>
    <form class="ask" method="post" action="{ask_action}">
      <input type="hidden" name="parent_id" value="{esc(answer.id)}">
      <input type="hidden" name="work_id" value="{esc(answer.work_id)}">
      <label class="sr-only" for="follow-{esc(answer.id)}">Your follow-up question</label>
      <input id="follow-{esc(answer.id)}" type="text" name="question"
             placeholder="Push further on…" required maxlength="500">
      <button type="submit"><span>Ask</span>{_ARROW}</button>
    </form>
  </section>
</aside>
</div></main>"""

    return shell(
        f"{answer.question} · {BRAND}",
        body,
        description=answer.thesis[:180],
        path=path,
        og_type="article",
        published=answer.generated_at,
        jsonld=_article_jsonld(answer, pack, sources, index),
    )


def _article_jsonld(
    answer: Answer, pack: ContextPack, sources: dict[str, Source],
    index: dict[str, int],
) -> dict:
    work = None
    try:
        from src.works import get_work

        work = get_work(answer.work_id)
    except Exception:
        work = None

    about: dict = {"@type": "CreativeWork", "name": work.title if work else answer.work_id}
    if work is not None:
        if work.primary_creator:
            about["creator"] = {"@type": "Person", "name": work.primary_creator.name}
        if work.date_created and work.date_created.display:
            about["dateCreated"] = work.date_created.display
        about["@type"] = _schema_type(work.type.value)

    citations = []
    for sid, source in sources.items():
        if sid not in index:
            continue
        entry: dict = {"@type": "CreativeWork", "name": source.title}
        if source.author:
            entry["author"] = {"@type": "Person", "name": source.author}
        if source.url:
            entry["url"] = source.url
        citations.append(entry)

    canonical = _canonical(f"/a/{answer.id}")
    article = {
        "@type": "Article",
        "@id": f"{canonical}#article",
        "headline": answer.question,
        "description": answer.thesis[:250],
        "datePublished": answer.generated_at.isoformat(),
        "dateModified": answer.generated_at.isoformat(),
        "inLanguage": "en",
        "isAccessibleForFree": True,
        "articleSection": _work_type(answer),
        "image": [_social_image()],
        "about": about,
        "citation": citations[:12],
        "publisher": {"@type": "Organization", "name": BRAND, "url": _canonical("/")},
        "isPartOf": {"@type": "WebSite", "@id": f"{_canonical('/')}#website"},
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
        "url": canonical,
    }
    # The trail a crawler shows under the result: the paper, then the document.
    # Two levels is all the site has, and a wrong breadcrumb is worse than none.
    trail = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": BRAND, "item": _canonical("/")},
            {"@type": "ListItem", "position": 2, "name": answer.question, "item": canonical},
        ],
    }
    return {"@context": "https://schema.org", "@graph": [article, trail]}


def _schema_type(work_type: str) -> str:
    return {
        "MUSIC": "MusicComposition",
        "POETRY": "CreativeWork",
        "VISUAL_ART": "VisualArtwork",
        "LITERATURE": "Book",
        "FILM": "Movie",
        "THEATER": "TheaterEvent",
    }.get(work_type.upper(), "CreativeWork")


def _type_label(value: str) -> str:
    """VISUAL_ART is a constant, "Visual art" is a word."""
    return value.replace("_", " ").capitalize()


def _work_type(answer: Answer) -> str:
    try:
        from src.works import get_work

        work = get_work(answer.work_id)
        return _type_label(work.type.value) if work else "Document"
    except Exception:  # registry is data, never a reason to fail a page
        return "Document"


def _work_line(pack: ContextPack, sources: dict[str, Source]) -> str:
    """Creator — <em>title</em>, the line that anchors the document to an object."""
    try:
        from src.works import get_work

        work = get_work(pack.work_id)
    except Exception:
        work = None
    if work is None:
        primary = next((s for s in sources.values() if s.type.value == "PRIMARY"), None)
        return esc(primary.title) if primary else f"{len(sources)} sources"
    creator = work.primary_creator.name if work.primary_creator else ""
    date = f" · {esc(describe(work.date_created))}" if work.date_created else ""
    who = f"{esc(creator)} — " if creator else ""
    return f"{who}<em>{esc(work.title)}</em>{date}"


def _suff_chip(answer: Answer) -> str:
    labels = {
        Sufficiency.SUFFICIENT: ("chip-ok", "Sufficient evidence"),
        Sufficiency.THIN: ("chip-thin", "Thin evidence"),
        Sufficiency.DOCUMENTED: ("chip-thin", "Recorded, not settled"),
        Sufficiency.INSUFFICIENT: ("chip-warn", "Insufficient evidence"),
    }
    klass, text = labels.get(answer.sufficiency, ("chip-thin", "Document"))
    return f'<span class="chip {klass}">{text}</span>'


def _sufficiency_banner(answer: Answer) -> str:
    if answer.sufficiency == Sufficiency.SUFFICIENT:
        return ""
    warn = " warn" if answer.sufficiency == Sufficiency.INSUFFICIENT else ""
    return (
        f'<div class="banner{warn}" role="note"><strong>{answer.sufficiency.value.title()}.</strong>'
        f'<span>{esc(answer.sufficiency_note or "")}</span></div>'
    )


def _consulted_html(answer: Answer, pack: ContextPack) -> str:
    """What was read when nothing could be quoted.

    A refusal that names no source is a dead end: the reader cannot check
    whether we looked, or follow the trail themselves. So the refused document
    lists the documents that were fetched — by title, date and link, with no
    text and no claim attached, because none of them earned one.
    """
    if answer.sufficiency is not Sufficiency.INSUFFICIENT:
        return ""
    rows = []
    for source in pack.sources:
        href = safe_url(source.url)
        title = esc(source.title)
        if href:
            title = f'<a href="{href}" target="_blank" rel="noopener noreferrer">{title} ↗</a>'
        rows.append(
            f'<li><span class="cons-title">{title}</span>'
            f'<span class="cons-meta">{esc(source.author)} · {esc(_date_of(source))} · '
            f"{esc(source.authority.value.capitalize())}</span></li>"
        )
    if not rows:
        return ""
    return f"""<section class="consulted">
  <h3>Read, and not enough</h3>
  <p>These documents were retrieved and read. None of them says enough about this
    work to support an interpretation, so they are listed rather than quoted.</p>
  <ul>{"".join(rows)}</ul>
</section>"""


def _margin_html(
    answer: Answer,
    notes: list,
    contributed: str,
    handles: dict[str, str] | None = None,
) -> str:
    """The margin: what readers added, and what the check said about it.

    Accepted notes are shown beside the document, attributed and quoted. They
    are never merged into the thesis — a verified quotation proves the sentence
    exists on that page, not that it supports the reading attached to it.
    """
    flash = {
        "accepted": (
            "Accepted. Your quotation was found on the page you cited, and the "
            "note is now in the margin."
        ),
        "rejected": (
            "Not accepted. The sentence you quoted was not found on that page — "
            "copy it exactly, punctuation included."
        ),
        "pending": (
            "Saved, not yet checked. The page could not be fetched when you sent "
            "it; the note stays pending rather than counting as verified."
        ),
    }.get(contributed, "")

    rows = []
    for note in notes:
        host = ""
        try:
            host = urlparse(note.source_url).netloc
        except ValueError:
            host = ""
        # A handle is the point of the reputation: "the contributor" is not
        # someone a reader can look up or credit.
        name = (handles or {}).get(note.author) or "the contributor"
        rows.append(
            f'<li><p class="note-body">{esc(note.body)}</p>'
            f'<blockquote>“{esc(note.quote)}”</blockquote>'
            f'<p class="note-src">Verified on {esc(host)} · '
            f'<a href="{safe_url(note.source_url)}" target="_blank" rel="noopener noreferrer">'
            f"read it there ↗</a> · "
            f'<a href="/u/{esc(note.author)}">{esc(name)}</a></p></li>'
        )

    # A refused document is not finished, it is unanswered. The margin is then
    # the page's main action, not an afterthought: nobody has published a
    # reading of this work that we could quote, and a reader who has one is the
    # difference between an empty page and a first reading.
    first_reading = answer.sufficiency is Sufficiency.INSUFFICIENT

    notes_html = (
        f'<ul class="notes">{"".join(rows)}</ul>' if rows
        else (
            '<p class="margin-invite">No one has written this reading yet. If you'
            " have read one — an interview, a review, the artist's own account —"
            " quote it and say what it shows.</p>"
            if first_reading else
            '<p class="note-hint">No verified margin notes yet. The first one can be yours.</p>'
        )
    )
    message = f'<p class="note-flash">{esc(flash)}</p>' if flash else ""
    heading = "The first reading" if first_reading else "Margin notes"
    summary = "Add a sourced reading" if first_reading else "Add a margin note"
    placeholder = (
        "What does it show that the record above does not?"
        if first_reading else ""
    )

    return f"""<section class="margin" id="margin">
  <h3>{heading}</h3>
  {message}
  {notes_html}
  <details class="add-note"{' open' if first_reading else ''}>
    <summary>{summary}</summary>
    <form method="post" action="/a/{esc(answer.id)}/contribute">
      <label for="note-kind">What are you adding?</label>
      <select id="note-kind" name="kind">
        <option value="context">A context the document missed</option>
        <option value="correction">A correction</option>
      </select>
      <label for="note-body">Your reading, in your own words</label>
      <textarea id="note-body" name="body" rows="3" maxlength="700" required
                {'placeholder="' + placeholder + '"' if placeholder else ''}></textarea>
      <label for="note-quote">The sentence that supports it, copied exactly</label>
      <textarea id="note-quote" name="quote" rows="3" maxlength="700" required
                placeholder="Paste it from the page; it is checked against the page, not judged."></textarea>
      <label for="note-url">The page it comes from</label>
      <input id="note-url" type="url" name="source_url" required
             placeholder="https://…">
      <button type="submit">Send for checking</button>
      <p class="note-hint">The page is fetched and the sentence is looked for in it.
        Found, and the note appears here; not found, and it does not. Nothing is
        judged, only checked.</p>
    </form>
  </details>
</section>"""


def _share_html(answer: Answer, count: int, endorsed: bool) -> str:
    """Pass it on, or put your name behind it.

    Sharing is plain links: an intent URL needs no script and no third-party
    frame, so the strict CSP holds. Endorsement is one per browser and stored
    with the document — the first step of the reputation the site needs, and
    the only social signal that means anything here.
    """
    from urllib.parse import quote

    url = _canonical(f"/a/{answer.id}")
    text = f"{answer.question} — {BRAND}"
    x = f"https://twitter.com/intent/tweet?text={quote(text)}&url={quote(url)}"
    wa = f"https://wa.me/?text={quote(text + ' ' + url)}"
    mail = f"mailto:?subject={quote(answer.question)}&body={quote(url)}"

    if endorsed:
        action = '<p class="endorsed">You stand behind this document.</p>'
    else:
        action = (
            f'<form method="post" action="/a/{esc(answer.id)}/endorse">'
            '<button type="submit">Stand behind it</button></form>'
        )
    tally = (
        f'<p class="tally"><b>{count}</b> {"reader stands" if count == 1 else "readers stand"} '
        "behind this document</p>" if count else
        '<p class="tally">No one has stood behind this yet</p>'
    )

    return f"""<section class="share-strip" id="share">
  <div>
    <h3>Pass it on</h3>
    <p class="share-links">
      <a href="{esc(x)}" target="_blank" rel="noopener noreferrer">X</a>
      <a href="{esc(wa)}" target="_blank" rel="noopener noreferrer">WhatsApp</a>
      <a href="{esc(mail)}">Email</a>
      <button class="copy-link" type="button" data-copy>{_COPY}<span>Copy link</span></button>
    </p>
  </div>
  <div class="endorse">
    {tally}
    {action}
  </div>
</section>"""


def _feedback_html(answer: Answer, sent: bool) -> str:
    """One question, three buttons, an optional line. No account, no modal."""
    if sent:
        return (
            '<section class="feedback" aria-live="polite"><p class="thanks">'
            "Noted — thank you. Feedback decides which works the curation opens next, "
            "and which conflicts need a second reading.</p></section>"
        )
    return f"""<section class="feedback">
  <h3>Did this document answer the question?</h3>
  <form method="post" action="/a/{esc(answer.id)}/feedback">
    <div class="verdicts">
      <button type="submit" name="verdict" value="useful">It did</button>
      <button type="submit" name="verdict" value="partial">Partly</button>
      <button type="submit" name="verdict" value="missed">It missed</button>
    </div>
    <label class="sr-only" for="fb-note">What was missing?</label>
    <input id="fb-note" type="text" name="note" maxlength="300"
           placeholder="What was missing? (optional)">
  </form>
</section>"""


# ═══════════════════════════════════════════════════════════════════════════
# BLOCKS
# ═══════════════════════════════════════════════════════════════════════════

def _pins(block: Block, index: dict[str, int]) -> str:
    nums = sorted({index[sid] for sid in block.source_ids if sid in index})
    if not nums:
        return ""
    links = "".join(f'<a href="#src-{n}" data-src="{n}">{n}</a>' for n in nums)
    return f'<sup class="pins">{links}</sup>'


def _block_html(
    block: Block, answer: Answer, index: dict[str, int],
    pack: ContextPack, sources: dict[str, Source],
    *, first: bool = False,
) -> str:
    if block.kind == BlockKind.QUOTE:
        return (
            f'<figure class="quote">{esc(block.text)}'
            f'<span class="src">Quoted verbatim {_pins(block, index)}</span></figure>'
        )

    if block.kind == BlockKind.CONFLICT:
        cards = "".join(
            _conflict_html(c, sources)
            for c in pack.conflicts if c.id in block.conflict_ids
        )
        return cards

    if block.kind == BlockKind.GAP:
        items = "".join(
            f"<li>{esc(g.description)}</li>"
            for g in pack.gaps if g.id in block.gap_ids
        )
        return f'<div class="gaps"><h3>What is missing</h3><ul>{items}</ul></div>'

    klass = "dropcap" if first and not block.kind == BlockKind.THESIS else ""
    attrs = f' class="{klass}"' if klass else ""
    deep = _deepen_button(block, answer)
    evidence = _claim_link(block, answer)
    return (
        f'<div class="block"><p{attrs}>{esc(block.text)}{_pins(block, index)}</p>'
        f'<div class="block-tools">{deep}{evidence}</div>'
        f'<div class="deepening" id="deep-{esc(block.id)}"'
        f' aria-live="polite" hidden></div></div>'
    )


def _deepen_button(block: Block, answer: Answer) -> str:
    if not block.claim_ids and block.kind != BlockKind.QUOTE:
        return ""
    return (
        f'<button class="deepen" type="button" data-block="{esc(block.id)}"'
        f' aria-expanded="false" aria-controls="deep-{esc(block.id)}"'
        f' data-url="/a/{esc(answer.id)}/b/{esc(block.id)}/deepen">'
        f'<span>Go deeper</span>{_CHEV}</button>'
    )


def _claim_link(block: Block, answer: Answer) -> str:
    """The permalink for the sentence: its evidence page.

    A block can rest on several claims; the page it opens is the first one, and
    that page lists the whole field, so a reader is never dropped into a
    narrower answer than the sentence had.
    """
    if not block.claim_ids:
        return ""
    return (
        f'<a class="claim-link" href="/a/{esc(answer.id)}/c/{esc(block.claim_ids[0])}">'
        'Evidence<span class="sr-only"> for this sentence</span> →</a>'
    )


def _conflict_html(conflict: Conflict, sources: dict[str, Source]) -> str:
    readings = conflict.kind == ConflictKind.INTERPRETIVE
    klass = "conflict readings" if readings else "conflict"
    chip = "chip-verdigris" if readings else "chip-warn"
    header = (
        "Readings differ" if readings
        else f"Conflict · {conflict.severity.value.lower()} · {conflict.kind.value.lower()}"
    )
    items = []
    for position in conflict.positions:
        source = sources.get(position.source_id)
        shown = (
            rights.gate_span(source, position.span.start, position.span.end)
            if source else None
        )
        quote = f"<blockquote>“{esc(shown)}”</blockquote>" if shown else ""
        items.append(
            '<div class="pos">'
            f'<p class="pos-value">{esc(position.value_text)}</p>'
            f'<p class="pos-src">{esc(position.authority.value)} · '
            f"{esc(position.source_title)} · {esc(_date_of(source))}</p>"
            f"{quote}</div>"
        )
    verdict = (
        "Unresolved. Both positions stand; neither is deleted."
        if conflict.resolution.value == "UNRESOLVED"
        else f"Preferred: {conflict.resolution.value}."
    )
    return (
        f'<figure class="{klass}"><div class="conflict-head">'
        f'<span class="chip {chip}">{header}</span>'
        f'<p class="conflict-q">{esc(conflict.question.capitalize())}</p></div>'
        f'<div class="positions">{"".join(items)}</div>'
        f'<p class="verdict">{esc(verdict)}</p></figure>'
    )


def _date_of(source: Source | None) -> str:
    if source is None or source.date_document is None:
        return "undated"
    return describe(source.date_document)


# ═══════════════════════════════════════════════════════════════════════════
# ASIDE
# ═══════════════════════════════════════════════════════════════════════════

def _timeline_html(events: list[TimelineEvent]) -> str:
    if not events:
        return ""
    rows = []
    for event in events:
        klass = ' class="undated"' if event.is_undated else ""
        when = event.when.display or "undated"
        detail = f"<em>{esc(event.description)}</em>" if event.description else ""
        rows.append(
            f"<li{klass}><span class=\"when\">{esc(when)}</span>"
            f'<span class="t-title">{esc(event.title)}</span> {detail}</li>'
        )
    return f'<section aria-labelledby="rail-timeline"><h3 id="rail-timeline">Timeline</h3><ol class="timeline">{"".join(rows)}</ol></section>'


def _gaps_html(gaps: list[Gap]) -> str:
    if not gaps:
        return ""
    horizon = [g for g in gaps if g.gap_type != "missing_layer"]
    if not horizon:
        return ""
    items = "".join(f"<li>{esc(g.description)}</li>" for g in horizon)
    return (
        '<section aria-labelledby="rail-gaps"><h3 id="rail-gaps">Open questions</h3>'
        f'<ul class="gaps-list">{items}</ul></section>'
    )


def _sources_html(sources: dict[str, Source], index: dict[str, int], answer: Answer) -> str:
    ordered = sorted(
        ((index[sid], s) for sid, s in sources.items() if sid in index),
        key=lambda pair: pair[0],
    )
    if not ordered:
        return ""
    items = []
    for number, source in ordered:
        href = safe_url(source.url)
        link = (
            f'<a href="{href}" target="_blank" rel="noopener noreferrer">Read at source ↗</a>'
            if href else ""
        )
        items.append(
            f'<li id="src-{number}" data-src-row="{number}">'
            f'<span class="n" aria-hidden="true">{number}</span>'
            f'<span class="who">{esc(source.author)} — <em>{esc(source.title)}</em>'
            f'<span class="when">{esc(_date_of(source))} · {esc(source.authority.value)}</span>'
            f"{link}</span></li>"
        )
    return (
        '<section aria-labelledby="rail-sources"><h3 id="rail-sources">Sources</h3>'
        f'<ol class="srcs">{"".join(items)}</ol></section>'
    )


def _attribution_html(answer: Answer, index: dict[str, int]) -> str:
    if not answer.attribution:
        return ""
    items = []
    # The credits are read beside the pins, so they are numbered in the same
    # order as the prose — an unordered list 2, 3, 1, 4 reads as a fault.
    for entry in sorted(answer.attribution, key=lambda e: index.get(e.source_id, 0)):
        number = index.get(entry.source_id, 0)
        credit = f'<span class="credit">{esc(entry.attribution_text)}</span>' if entry.attribution_text else ""
        items.append(
            f"<li><strong>{number}</strong><span>{esc(entry.author)}, <em>{esc(entry.title)}</em>"
            f" ({esc(entry.date_display)})"
            + (f" · {esc(entry.license_id)}" if entry.license_id else "")
            + credit + "</span></li>"
        )
    return (
        '<div class="attribution"><h3>Attribution</h3>'
        f'<ul>{"".join(items)}</ul>'
        f"<p>Assembled by {esc(answer.model)} on {answer.generated_at:%Y-%m-%d}. "
        "Quotation limits were applied per source licence.</p></div>"
    )


def _children_html(children: list[Answer]) -> str:
    if not children:
        return ""
    items = "".join(
        f'<li><a href="/a/{esc(c.id)}">{esc(c.question)}</a></li>' for c in children
    )
    return (
        '<section class="followups"><h3>Follow-ups on this document</h3>'
        f"<ul>{items}</ul></section>"
    )


# ═══════════════════════════════════════════════════════════════════════════
# DEEPENING FRAGMENT
# ═══════════════════════════════════════════════════════════════════════════

def deepening_fragment(
    deepening: Deepening, sources: dict[str, Source]
) -> str:
    parts: list[str] = []
    for quote in deepening.quotes:
        parts.append(
            f'<figure class="quote">{esc(quote.text)}'
            f'<span class="src">{esc(quote.author)} — <em>{esc(quote.source_title)}</em>'
            f" ({esc(quote.date_display)}) · {esc(quote.authority.value)}</span></figure>"
        )
    if not parts:
        parts.append(
            '<p class="meta">No quotable text for this block — the sources behind it are '
            "link-only under their licences.</p>"
        )
    for conflict in deepening.conflicts:
        parts.append(_conflict_html(conflict, sources))
    for gap in deepening.gaps:
        parts.append(f'<p class="meta">Gap — {esc(gap.description)}</p>')
    if deepening.context:
        titles = ", ".join(esc(s.title) for s in deepening.context)
        parts.append(f'<p class="meta">Context sources — {titles}</p>')
    return "".join(parts)


# ═══════════════════════════════════════════════════════════════════════════
# INDEX / CANDIDATES
# ═══════════════════════════════════════════════════════════════════════════

_PLATE_FALLBACK = {
    "question": "Why does the second movement of Op. 111 sound so plain?",
    "thesis": (
        "Late Beethoven strips the variation of its ornaments and leaves the theme "
        "almost bare; the plainness is the argument, not a failure of invention."
    ),
    "sources": ["Adorno, Beethoven · 1998", "Kinderman, Beethoven · 1995",
                "Tovey, Essays in Musical Analysis · 1935"],
    "work": "Beethoven — Piano Sonata No. 32, Op. 111",
}

#: The examples on the landing page are the product's claim about itself: every
#: kind of work is in scope, not just the concert hall.
_FORMS = [
    ("Rap &amp; hip-hop", "Booba, Paname"),
    ("Classical", "Beethoven, Op. 111"),
    ("Song", "Frank Ocean, Pyramids"),
    ("Poetry", "Le Bateau ivre"),
    ("Painting", "Las Meninas"),
    ("Film", "Mulholland Drive"),
]


def _plate(recent: list[Answer]) -> str:
    """The hero artefact: a real document, rendered small.

    Using an actual answer instead of lorem keeps the promise honest — the
    thing on the landing page is the thing the product makes.
    """
    # The newest document may be a thin one; the landing page should show the
    # thing the product is proud of, not the thing it apologises for.
    lead = next(
        (a for a in recent if a.sufficiency == Sufficiency.SUFFICIENT),
        recent[0] if recent else None,
    )
    if lead is not None:
        question = lead.question
        thesis = lead.thesis
        chip = _suff_chip(lead)
        href = f"/a/{esc(lead.id)}"
        n = len(lead.source_ids)
        title = _plate_title(lead)
        rows = "".join(
            f'<li><span class="n">{i}</span><span>{esc(ev.title)}'
            f'<span class="when"> · {esc(ev.when.display or "undated")}</span></span></li>'
            for i, ev in enumerate(lead.timeline[:3], start=1)
        )
        if not rows:
            rows = (
                '<li><span class="n">1</span><span>Dated sources stored with the document</span></li>'
            )
        foot = f"{n} source{'s' if n != 1 else ''} · {lead.generated_at:%b %Y}"
    else:
        question = _PLATE_FALLBACK["question"]
        thesis = _PLATE_FALLBACK["thesis"]
        chip = '<span class="chip chip-ok">Sufficient evidence</span>'
        href = "/"
        title = _PLATE_FALLBACK["work"]
        rows = "".join(
            f'<li><span class="n">{i}</span><span>{esc(t)}</span></li>'
            for i, t in enumerate(_PLATE_FALLBACK["sources"], start=1)
        )
        foot = "A document, not a summary"

    return f"""<div class="plate-wrap">
  <div class="plate" data-tilt="3">
    <div class="plate-glare" aria-hidden="true"></div>
    <div class="plate-head">{chip}<span class="label">Latest document</span></div>
    <a class="plate-link" href="{href}"><p class="plate-q">{esc(question)}</p></a>
    <p class="plate-thesis">{esc(thesis[:260])}{'…' if len(thesis) > 260 else ''}</p>
    <ul class="plate-srcs">{rows}</ul>
    <div class="plate-foot"><span>{esc(title)}</span><span>{esc(foot)}</span></div>
    <div class="plate-seal" aria-hidden="true"><span><b>S</b>sourced<br>not summarised</span></div>
  </div>
  <div class="plate-shadow" aria-hidden="true"></div>
</div>
<p class="plate-note">The sheet above is a real document, not a mock-up —
  <a href="{href}">open it</a>.</p>"""


def _plate_title(answer: Answer) -> str:
    try:
        from src.works import get_work

        work = get_work(answer.work_id)
        if work:
            creator = work.primary_creator.name if work.primary_creator else ""
            return f"{creator} — {work.title}" if creator else work.title
    except Exception:
        pass
    return BRAND


def _forms_html(ask_action: str) -> str:
    items = "".join(
        f'<li><span class="form">{label}</span>'
        f'<form method="post" action="{ask_action}">'
        f'<input type="hidden" name="question" value="{esc(sample)}">'
        f'<button type="submit">{esc(sample)}</button></form></li>'
        for label, sample in _FORMS
    )
    return f'<ul class="forms">{items}</ul>'


def _ledger_sources(answer: Answer) -> str:
    """A refusal has no citations; "0 sources" would read as "nothing exists"."""
    if answer.sufficiency is Sufficiency.INSUFFICIENT:
        return "Unanswered"
    n = len(answer.source_ids)
    return f"{n} source{'' if n == 1 else 's'}"


def _ledger(recent: list[Answer]) -> str:
    rows = []
    seen: set[tuple[str, str]] = set()
    for a in recent:
        key = (a.work_id, a.question.strip().lower())
        if key in seen:
            continue
        seen.add(key)
        if len(rows) == 8:
            break
        i = len(rows) + 1
        rows.append(
            f'<li><a class="doc-row" href="/a/{esc(a.id)}">'
            f'<span class="i" aria-hidden="true">{i:02d}</span>'
            f'<span class="body">'
            f'<span class="q">{esc(a.question)}</span>'
            f'<span class="w">{esc(_plate_title(a))}</span>'
            f'<span class="meta-line">'
            f'<time datetime="{a.generated_at:%Y-%m-%d}">'
            f"{a.generated_at:%d %b %Y}</time>"
            f'<span class="s">{_ledger_sources(a)}</span>'
            f"</span></span></a></li>"
        )
    if not rows:
        return (
            '<ul class="ledger"><li><div class="doc-empty">'
            '<span class="i">—</span><span>No documents yet. Ask the first question '
            "above; the document you get is what this page will list.</span></div></li></ul>"
        )
    return f'<ul class="ledger">{"".join(rows)}</ul>'


def _register_line(register, work_id: str | None) -> str:
    """The two numbers the record actually has, on the front page.

    A site that says it preserves disagreement should be able to say how much
    disagreement it is currently holding, and how much it has not found. The
    scope is printed with the figure so the number is not read as the whole
    world: it is the last N documents written here.
    """
    if not register:
        return ""
    contested, unrecorded, scope = register
    if not scope:
        return ""
    link = (
        f'<a href="/w/{esc(work_id)}/registre">See a work\u2019s register '
        '<span aria-hidden="true">→</span></a>'
        if work_id else ""
    )
    return f"""<p class="register-line">
      <span class="register-scope">In the last {scope} documents</span>
      <span><b>{contested}</b> disagreement{'' if contested == 1 else 's'} left standing</span>
      <span><b>{unrecorded}</b> thing{'' if unrecorded == 1 else 's'} nobody recorded</span>
      {link}
    </p>"""


def index_page(
    recent: list[Answer],
    ask_action: str = "/ask",
    answered: set[str] | None = None,
    register=None,
    register_work: str | None = None,
) -> str:
    body = f"""<main id="main">
<div class="wrap"><header class="flag">
  <p class="flag-meta">
    <span>{datetime.now():%A, %d %B %Y}</span>
    <span>The reading edition</span>
    <span>Sourced, not summarised</span>
  </p>
  <p class="flag-name">Subtext</p>
</header></div>
<div class="wrap"><section class="hero">
  <div class="hero-copy">
    <p class="kicker">Rap, sonata, poem, canvas — one method</p>
    <h1 class="display">
      <span class="line"><span>What a work</span></span>
      <span class="line"><span>means, <em>and who</em></span></span>
      <span class="line"><span><em>said so.</em></span></span>
    </h1>
    <p class="lede">Name a track, a sonata, a poem, a painting. You get a document,
      not a summary: what the dated sources claim, when they claimed it, where
      they disagree, <b>what nobody ever recorded</b> — and whether the sources
      still say it.</p>
    {_register_line(register, register_work)}
    <form class="ask" method="post" action="{ask_action}">
      <label class="sr-only" for="q">The work, and the question you have about it</label>
      <input id="q" type="text" name="question" required maxlength="500"
             autocomplete="off" placeholder="Booba, Paname — what is he saying about Paris?">
      <button type="submit"><span>Ask</span>{_ARROW}</button>
    </form>
  </div>
  <div class="plate-col">{_plate(recent)}</div>
</section></div>

<section class="news"><div class="wrap">
  <div class="sec-head"><h2>Also in this edition</h2><a href="/pricing">Plans &amp; limits →</a></div>
  {_ledger(recent)}
</div></section>

<section class="band"><div class="wrap"><div class="band-grid">
  <div class="band-head">
    <h2>Every kind of work has a context.</h2>
    <p>A rap verse carries a neighbourhood, a sample and a feud. A sonata carries
      a patron and a premiere. The method is the same; only the sources differ.</p>
  </div>
  {_forms_html(ask_action)}
</div></div></section>

<section class="band" id="method"><div class="wrap"><div class="band-grid">
  <div class="band-head">
    <h2>Not a chatbot. A document.</h2>
    <p>Answers are assembled from sources, not generated from memory. Every
      sentence carries the number of the source that supports it.</p>
  </div>
  <ol class="clauses">
    <li><h3>Say the work, not the vibe</h3>
      <p>The engine identifies the work — by name, by identifier, by a pasted
        Wikipedia or Wikidata link — before it says anything about it. If it
        cannot, it asks instead of guessing.</p></li>
    <li><h3>Read what was written, and when</h3>
      <p>Dated, ranked, licensed. Where a licence forbids quotation you get a
        link, never a paraphrase dressed as a quote.</p></li>
    <li><h3>Leave the disagreement standing</h3>
      <p>Two readings that contradict each other are both printed with their
        dates. Nothing is averaged into false consensus, and a gap is reported
        as a gap.</p></li>
    <li><h3>Check it again, later</h3>
      <p>The sources are re-read after publication. When a page is edited and no
        longer says what the document quoted, the claim is struck and listed
        under Corrections — checked, not claimed.</p></li>
  </ol>
</div></div></section>

{_open_questions(recent, answered)}
</main>"""

    return shell(
        f"{BRAND} — what a work of art means, and who said so",
        body,
        description=(
            "Name a track, a sonata, a poem or a painting and get a sourced document: "
            "dated evidence, disagreements left standing, and the gaps nobody recorded."
        ),
        path="/",
        page="home",
        jsonld=_site_jsonld(),
        active="ask",
    )


def _source_count(answer: Answer, pack: ContextPack) -> str:
    """"0 sources" on a refusal is a lie of omission: three were read.

    A document cites what it used. A refusal used nothing and read something,
    and the header should say which of the two it is.
    """
    if answer.sufficiency is Sufficiency.INSUFFICIENT:
        from src.retrieval.gatherer import _documents

        # "none usable" contradicted the refusal beside it: three documents were
        # read, one of them independent. Count *documents*, not sources — a
        # Wikidata row beside its encyclopedia article is one document — and let
        # the refusal say how many of them stand alone.
        n = len(_documents(pack.sources))
        return f"{n} document{'' if n == 1 else 's'} read" if n else "nothing found"
    n = len(answer.source_ids)
    return f"{n} source{'' if n == 1 else 's'}"


def _open_questions(recent: list[Answer], answered: set[str] | None = None) -> str:
    """The works nobody has read yet, shown as an invitation rather than a gap.

    A refusal is the most useful thing the engine produces: it is a precise
    statement that a work exists and nobody has written about it in a form we
    can quote. Hiding those documents would waste the only signal we have about
    where the corpus should grow — and the engine's whole social premise is that
    a reader can supply the reading.
    """
    waiting: list[Answer] = []
    seen: set[tuple[str, str]] = set()
    answered = answered or set()
    for answer in recent:
        if answer.sufficiency is not Sufficiency.INSUFFICIENT or answer.id in answered:
            continue
        key = (answer.work_id, answer.question.strip().lower())
        if key in seen:
            continue
        seen.add(key)
        waiting.append(answer)
        if len(waiting) == 5:
            break
    if not waiting:
        return ""
    rows = "".join(
        f'<li><a href="/a/{esc(a.id)}">'
        f'<span class="oq-q">{esc(a.question)}</span>'
        f'<span class="oq-m">{esc(_work_type(a))} · '
        f'{a.generated_at:%d %b %Y}</span></a></li>'
        for a in waiting
    )
    return f"""<section class="band" id="open-questions"><div class="wrap">
  <div class="band-grid">
    <div class="band-head">
      <h2>Nobody has explained these yet.</h2>
      <p>For each of these the engine found the work and read what exists, and
        nothing said what it means. One sourced reading is enough to start — an
        interview, a review, a line from the artist. It is checked against the
        page it comes from, then it stays.</p>
    </div>
    <ul class="oq">{rows}</ul>
  </div>
</div></section>"""


def _suff_word(answer: Answer) -> str:
    labels = {
        Sufficiency.SUFFICIENT: "Sufficient",
        Sufficiency.THIN: "Thin",
        Sufficiency.DOCUMENTED: "Recorded",
        Sufficiency.INSUFFICIENT: "Insufficient",
    }
    return labels.get(answer.sufficiency, "Document")


def candidates_page(
    question: str,
    candidates,
    ask_action: str = "/ask",
    heading: str = "Which work did you mean?",
) -> str:
    def row(c) -> str:
        # "— unknown" is not information. A candidate with no recorded maker says
        # what it is and when; where it came from is our business, not the
        # reader's — "deezer match" on a card is a debug string in a sentence.
        who = f" — {esc(c.creator)}" if c.creator and c.creator != "unknown" else ""
        when = f" · {esc(c.date_display)}" if c.date_display else ""
        return (
            f'<li><div><p class="c-title">{esc(c.title)}{who}</p>'
            f'<p class="why">{esc(_type_label(c.work_type.value))}{when}</p></div>'
            f'<form method="post" action="{ask_action}">'
            f'<input type="hidden" name="question" value="{esc(question)}">'
            f'<input type="hidden" name="work_id" value="{esc(c.work_id)}">'
            f'<button type="submit">Use this work</button></form></li>'
        )

    items = "".join(row(c) for c in candidates[:6])
    if not items:
        items = (
            '<li><div><p class="c-title">Nothing matches that yet.</p>'
            '<p class="why">Name the work and its author, for example “Booba, Paname” '
            "or “Le Bateau ivre” — or paste a Wikipedia, Wikidata or Genius link.</p></div></li>"
        )

    body = f"""<main id="main"><div class="wrap">
<header class="page-head">
  <p class="kicker">Several works fit</p>
  <h1>{esc(heading)}</h1>
  <p>{esc(question)}</p>
</header>
<ul class="candidates">{items}</ul>
</div></main>"""
    return shell(
        f"{heading} · {BRAND}",
        body,
        description="Pick the work you meant; the engine will not guess.",
        path="/ask",
        noindex=True,
        active="ask",
    )


# ═══════════════════════════════════════════════════════════════════════════
# PROFILE — the margin, per reader
# ═══════════════════════════════════════════════════════════════════════════

def _reader_name(author: str, handle: str | None = None) -> str:
    """A visitor id is not a name, and printing it raw is not a profile.

    An account has an opaque id too, so there is nothing to show until someone
    chooses a handle. Until then: who they are, plus enough of the id that two
    readers can be told apart.
    """
    if handle:
        return handle
    if author.startswith("anon_"):
        return f"Anonymous reader · {author[5:9]}"
    if author.startswith("usr_"):
        return f"Reader · {author[4:8]}"
    return author[:18]


def _drafts_html(
    contributions: list,
    questions: dict[str, str],
    is_owner: bool,
) -> str:
    """The notes that were not published — for their author only.

    A refused note used to disappear: the form cleared, the reason flashed once,
    and the text was gone. That punishes the contributor for a copy-paste
    mistake and teaches nothing. The note stays, with the check's own reason and
    a way back to the document, and nobody else ever sees it.
    """
    if not is_owner:
        return ""
    drafts = [c for c in contributions if c.status.value != "ACCEPTED"]
    if not drafts:
        return ""

    label = {
        "PENDING": "Not checked yet",
        "REJECTED": "Not published",
    }
    rows = []
    for note in drafts:
        question = questions.get(note.answer_id, "")
        when = note.created_at.strftime("%d %b %Y") if note.created_at else ""
        host = ""
        try:
            host = urlparse(note.source_url).netloc
        except ValueError:
            pass
        rows.append(
            '<li>'
            f'<p class="draft-status">{label.get(note.status.value, "Draft")} · {esc(when)}</p>'
            f'<p class="note-body">{esc(note.body)}</p>'
            f'<blockquote>“{esc(note.quote)}”</blockquote>'
            f'<p class="note-src">{esc(note.note) + " " if note.note else ""}'
            f'<a href="/a/{esc(note.answer_id)}#margin">Fix it on '
            f'“{esc(question or "the document")}” →</a> · '
            f'<a href="{safe_url(note.source_url)}" target="_blank" rel="noopener noreferrer">'
            f"{esc(host)}</a></p></li>"
        )
    return f"""<section class="profile-drafts">
  <h3>Only you see this</h3>
  <p class="profile-note">A note is published when the sentence it quotes is
    found on the page it cites. These are not published yet; you can fix and
    send them again.</p>
  <ul class="notes drafts">{"".join(rows)}</ul>
</section>"""


def _claim_form(handle: str | None, is_owner: bool, notice: str) -> str:
    """A handle is chosen, and only by the reader it belongs to.

    Ownership is decided in the route (the visitor id must be the profile's
    author), not here: a view that decides who may write would be one refactor
    away from letting anyone rename anyone.
    """
    if not is_owner:
        return ""
    flash = {
        "taken": "That name is already taken. A handle has to be unique — it is "
                 "how a reader is cited.",
        "invalid": "Use 2–24 letters, digits, spaces, or . ' - _",
        "saved": "Saved. Your notes now carry this name.",
    }.get(notice, "")
    message = f'<p class="claim-flash">{esc(flash)}</p>' if flash else ""

    if handle:
        return f"""<div class="claim">
  {message}
  <p class="profile-note">You write as <b>{esc(handle)}</b>.</p>
  <details class="claim-edit">
    <summary>Change the name</summary>
    <form method="post" action="/u/handle">
      <label for="handle">Your name</label>
      <input id="handle" name="handle" type="text" maxlength="24" required
             autocomplete="nickname" value="{esc(handle)}">
      <button type="submit">Save</button>
    </form>
  </details>
</div>"""

    return f"""<div class="claim">
  {message}
  <h3>Your name in the margin</h3>
  <p class="profile-note">Notes are public and permanent, and right now they are
    signed with a browser id. Pick a name and they will carry it instead.</p>
  <form method="post" action="/u/handle">
    <label for="handle">Your name</label>
    <input id="handle" name="handle" type="text" maxlength="24" required
           autocomplete="nickname" placeholder="How you want to be cited">
    <button type="submit">Claim it</button>
  </form>
</div>"""


def profile_page(
    author: str,
    contributions: list,
    *,
    accepted: int,
    endorsements: int,
    questions: dict[str, str] | None = None,
    handle: str | None = None,
    is_owner: bool = False,
    notice: str = "",
) -> str:
    """A public margin: what this reader added, and what passed the check.

    Only accepted notes are printed. A rejected note is counted so the tally is
    honest, but publishing unverified text under someone's id would punish the
    contributor with the very claim we refused to print, and publishing a
    pending one would show a claim the site cannot stand behind.

    Badges are derived from the same counts on every render. There is no award
    event to go stale or to be gamed: one more accepted note *is* the badge.
    """
    from src.contributions import badges

    questions = questions or {}
    earned = badges(accepted, endorsements)
    pending = sum(1 for c in contributions if c.status.value == "PENDING")
    rejected = sum(1 for c in contributions if c.status.value == "REJECTED")
    passed = [c for c in contributions if c.status.value == "ACCEPTED"]

    def note_row(note) -> str:
        question = questions.get(note.answer_id, "")
        link = (
            f'<a href="/a/{esc(note.answer_id)}">{esc(question)}</a>'
            if question else f'<a href="/a/{esc(note.answer_id)}">the document</a>'
        )
        when = note.created_at.strftime("%d %b %Y") if note.created_at else ""
        return (
            '<li><p class="note-body">' + esc(note.body) + "</p>"
            f'<blockquote>“{esc(note.quote)}”</blockquote>'
            f'<p class="note-src">On {link} · {esc(when)}</p></li>'
        )

    notes_html = (
        f'<ul class="notes">{"".join(note_row(n) for n in passed)}</ul>'
        if passed else
        '<p class="profile-empty">No verified note yet. A note appears here once '
        "the sentence it quotes is found on the page it cites.</p>"
    )

    drafts_html = _drafts_html(contributions, questions, is_owner)

    badge_html = (
        '<ul class="badges">'
        + "".join(f"<li>{esc(b)}</li>" for b in earned)
        + "</ul>"
        if earned else
        '<p class="profile-empty">No badge yet. The first is earned by one '
        "accepted note.</p>"
    )

    tally = "".join(
        f'<span><b>{n}</b> {label}</span>'
        for n, label in (
            (accepted, "accepted"),
            (len(passed), "shown"),
            (pending, "awaiting check"),
            (rejected, "refused"),
        )
    )
    body = f"""<main id="main"><div class="wrap">
<header class="page-head">
  <p class="kicker">The margin</p>
  <h1>{esc(_reader_name(author, handle))}</h1>
  <p class="profile-tally">{tally}</p>
</header>
<div class="profile-grid">
  <section class="profile-side" aria-labelledby="badges-h">
    <h3 id="badges-h">Standing</h3>
    {badge_html}
    <p class="profile-note"><b>{endorsements}</b>
      endorsement{'' if endorsements == 1 else 's'} received on documents this
      reader contributed to.</p>
    <p class="profile-note">A note is accepted when the sentence it quotes is
      found, verbatim, on the page it cites. Nothing is judged; only checked.</p>
    {_claim_form(handle, is_owner, notice)}
  </section>
  <section class="profile-notes" aria-labelledby="notes-h">
    <h3 id="notes-h">Notes in the margin</h3>
    {notes_html}
  </section>
</div>
{drafts_html}
</div></main>"""

    return shell(
        f"{_reader_name(author, handle)} · {BRAND}",
        body,
        description=(
            "A reader's verified margin notes on works of art: what they added, "
            "and the sourced sentence that supports each note."
        ),
        path=f"/u/{author}",
        noindex=True,
        active="",
    )
