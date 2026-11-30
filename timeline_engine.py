#!/usr/bin/env python3
"""Timeline engine for map-and-timeline history videos.

Reference implementation for the map-timeline-history-video
skill. Config-driven: every production-specific choice (time
range, events, segments, lanes, colours, titles, ruler lists,
territory builder) lives in the JSON config. Inline comments
cite the original production's cases as concrete examples of
each rule; the executable behaviour contains no
production-specific data. Year labels use the Chinese era format
(see _fmt_year_label) — adapt that one function for other
locales. The map projection bounds (CLON0/CLON1/CLAT_TOP/CLAT_BOT)
and the base-map file are the per-production constants at the top
of this file; change them for another region.

Renders a silent animated video: a Natural Earth 3D base map on top, a
fixed-lane timeline at the bottom, and a playhead triangle that moves
CONTINUOUSLY and never jumps. The map changes only at events (state
birth/death).

v2 sliding rule (user 2026-11-28, replaces v1's '1 frame per year +
3s pause'): the timeline is divided into segments by the key events;
each segment lasts EXACTLY 4 seconds (96 frames) REGARDLESS of its
year span, and the triangle slides at uniform speed within the
segment. During a segment the starting event's info is shown: gold
serif text at top-centre AND that state's ruler list in a panel on
the right. After the last segment the video holds 4s at the end
year. Timeline labels are deduplicated (each state + years labelled
once, in the topmost lane it occupies).

Reusable: all trial/period-specific choices (time range, events,
segments, lanes, control map, colours, title, rulers file) live in
a JSON config file. The engine core only knows how to render a
config.

Usage:
    python3 timeline_engine.py trial_threekingdoms_v2_config.json
    python3 timeline_engine.py trial_threekingdoms_v2_config.json --limit 24
        (smoke test: render only the first 24 frames, no video assembly)

Performance: the map only changes at control-interval boundaries
(the config's control map, which now includes EVERY territorial
change year in the data, not only event years — v17 RULES.md §8),
so the map (base + polygons + borders + labels) is pre-rendered
ONCE per distinct (control interval, highlight set) and cached;
each frame is then just a copy + timeline composite + a few draws.
At a change year the map crossfades ~12 frames (0.5 s) centred on
the crossing instead of jumping (v17).

Design notes (from the v10 style frame, user-approved 2026-11-28):
- Base: Natural Earth 1:50m shaded relief, lon 60-149 / lat 55-5, full
  1920x1080 frame, colour 1.45 / contrast 1.20 boost.
- Timeline: 3 fixed lanes, NO horizontal lines; bands told apart by
  colour alone; darker front face + drop shadow give the 3D read.
- Playhead: triangle BELOW the axis line, pointing UP at it, with a
  white vertical line from the triangle up to the band top.
- Title: bottom-right, above the timeline, NO underline.
- Event text: bright gold #FFB300, Noto Serif CJK Bold 56px, top-centre,
  NO box. During sweeps a smaller white year label sits at top-centre.
- Fonts: Noto CJK TTCs use index 2 on this machine (verified).
- PIL pitfall: paste() with an L mask ignores the source alpha and
  pastes opaquely. Polygons are drawn with ImageDraw on RGBA (alpha
  blends). v19 (RULES.md §7): the map fills ONLY the highlighted
  state(s) fully saturated (opaque) + a bright border; every other
  KEY state gets its own colour DIMMED (dim_fill_alpha); NON-KEY
  states get NO fill and NO border (bare terrain, name only).
  Map labels come in
  three sizes: highlighted largest, key medium, non-key smallest.
"""
import argparse, json, os, subprocess, sys
from collections import OrderedDict

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageEnhance

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from territories import BUILDERS
from shapely.ops import unary_union

BASE = os.path.dirname(os.path.abspath(__file__))
NE_MAP = os.path.join(BASE, "ne_fullframe_base.png")

W, H = 1920, 1080
CLON0, CLON1 = 60.0, 149.0
CLAT_TOP, CLAT_BOT = 55.0, 5.0
CW, CH = 2670, 1500
SCALE = W / CW

# timeline geometry (from v10)
TX0, TX1 = 60, 1860
# 2026-11-30 (user 10:57): timeline moved down 30px (was 830/950)
# after the second (gold) row of boundary years below the axis was
# removed — the freed space goes to the map, and the axis/labels sit
# lower in the frame.
TY0, TY1 = 860, 980
DEPTH = 16
# v22 (RULES.md §3): the axis sits just below the bands (TY1+10), so
# the ticks touch the band bottom exactly. The old TY1+DEPTH+28
# (994) left a 44px gap that was filled by the dark (60,50,20) strip
# the user asked to remove; with the strip gone the axis moves up to
# close the gap instead of leaving a blank band.
AXIS_Y = TY1 + 10
TITLE_Y = 745  # v18: period title top; the current-year label sits
# just above it (see _draw_year_now).

# v17: no DIM_ALPHA any more (RULES.md §7 — the dim layer is
# replaced by "highlighted = saturated fill + bright border,
# everything else = bare terrain + thin border + dimmed small
# label"). v31 (user 2026-11-30): non-key (map-only) states get
# NO border at all now — name only, bare terrain shows through;
# the thin white border is key states only. The constant is
# intentionally gone; see _render_map.


def _font_path(name):
    """Resolve a Noto CJK font file. NOTO_FONT_DIR (e.g. a project-local
    fonts/ dir on macOS, where /usr/share/fonts is SIP-protected) wins
    when set and the file exists there; otherwise the Linux path."""
    d = os.environ.get("NOTO_FONT_DIR", "")
    if d:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return f"/usr/share/fonts/opentype/noto/{name}"


def font(name, size):
    return ImageFont.truetype(
        _font_path(f"NotoSansCJK-{name}.ttc"),
        size, index=2)


def serif_font(size):
    return ImageFont.truetype(
        _font_path("NotoSerifCJK-Bold.ttc"), size, index=2)


F_TITLE = font("Bold", 60)
F_EVENT = serif_font(56)
F_LABEL = font("Bold", 84)
F_BAND = font("Bold", 30)
# v6: 6 lanes share the 120px timeline, so each lane is 20px tall and
# the strip band labels use the 18px font (a 24px label would overflow
# a 20px lane). At 18px the longest label ("后燕 384-407", ~110px)
# still fits the shortest labelled segment (后燕 23yr = 230px).
F_BAND_STRIP = font("Bold", 18)
F_AXIS = font("Bold", 28)
F_YEAR = font("Bold", 44)
F_PANEL_HEAD = font("Bold", 36)
F_PANEL_ROW = font("Bold", 30)
F_PANEL_ROW_SM = font("Bold", 24)
F_YEAR_NOW = font("Bold", 44)  # v18: 34 -> 44, the bottom-right
# current-year label must be conspicuous (RULES.md §1).

# v7 political-map palette: muted, harmonious, distinct hues (world
# atlas style). Adjacent states get different colours via graph
# colouring in _apply_political_palette; the same colours are used
# for the map fills and the timeline bands, so the two stay matched.
# v10: palette redesigned — the v7 palette contained near-duplicate
# hues (ochre vs orange-tan dE00=6.8, blue vs steel-blue 9.6, green
# vs teal 12.6), so different palette indices could still look
# identical on the timeline. This palette was optimised (hill
# climbing on CIEDE2000) so every pair of colours is at least ~19
# dE00 apart, with hues spread around the wheel; the assignment in
# _apply_political_palette is distance-aware on top of that, so
# states that must differ get the farthest-apart colours available.
POLITICAL_PALETTE = [
    (207, 157, 116),   # warm tan
    (140, 188, 121),   # light green
    (129, 127, 65),    # dark olive
    (140, 175, 255),   # light blue
    (71, 187, 192),    # cyan
    (51, 141, 110),    # dark green
    (204, 134, 187),   # pink
    (25, 138, 178),    # dark blue
    (202, 105, 105),   # rose
    (122, 119, 183),   # indigo
    # Full-video additions (2026-11-29): the trial's 10 colours cap
    # the full video's 6-clique (后周/后唐/后晋/后梁/后汉/辽,
    # concurrent + succession) at a 21.2 dE00 minimum, below the
    # 24.9 pass line — the 10-colour palette cannot reach 25 for
    # six mutually-constraining states. These three extend the Lab
    # spread (darker / more saturated variants in existing hue
    # families, still muted: chroma <= 54, L 42-61) and raise the
    # best 6-subset minimum to 27.6. The original 10 keep their
    # indices, so nothing that references them by index changes;
    # the trial is unaffected (its colours are baked in its config,
    # political_map_palette False).
    (181, 74, 74),    # brick red (dark, hue 27)
    (74, 92, 181),    # deep blue (dark, hue 293)
    (199, 117, 199),  # mauve (hue 327)
    # Eastern Zhou vassals (2026-11-30): 13 important states are
    # alive at once (-770..-476), so the timeline needs a 13-clique
    # of colours pairwise >= 25 dE00 — the muted 13 above cannot do
    # that (their min pairwise is 6.6). These 13 vivid colours were
    # hill-climbed (seed: hue wheel, Random(11)) to a 13-set whose
    # MINIMUM pairwise CIEDE2000 is 25.4, so a 13-clique assignment
    # exists; the engine's distance-aware search picks from the full
    # 26-colour palette. Trade-off, recorded: they are brighter than
    # the atlas-muted set (RULES.md §4), and white band labels on
    # the palest one (225,213,70) are low-contrast — accepted because
    # in the 13-band era the bands are ~9px tall and their labels
    # are ~5px either way.
    (183, 58, 41),    # vivid red-orange
    (167, 128, 66),   # ochre gold
    (225, 213, 70),   # pale yellow (lightest; see note above)
    (80, 126, 0),     # dark lime
    (0, 211, 61),     # bright green
    (25, 107, 120),   # dark teal
    (11, 173, 158),   # turquoise
    (0, 191, 255),    # bright sky blue
    (14, 117, 255),   # vivid blue
    (57, 32, 197),    # deep violet (darkest)
    (191, 171, 241),  # light lavender
    (218, 26, 233),   # magenta
    (255, 110, 140),  # pink
    # 14th vivid colour (2026-11-30): the max simultaneously-alive
    # set is FOURTEEN, not thirteen — 西周 (-1046..-771) overlaps
    # all 13 of its vassals, so the clique is 西周 + 13 vassals and
    # needs 14 mutually >= 25 colours. (109,99,116) is a muted
    # mauve-grey, L*=43.4, min dE00 27.9 to the other 13 vivid
    # colours (full 14-set min stays 25.4); chosen over the
    # random-search best (21,2,0) — near-black, min 36.2 — because
    # 西周 is the largest state on the map for 275 years and a
    # near-black fill would read as a hole.
    (109, 99, 116),   # muted mauve-grey (14th vivid)
]

# Palette layout: indices 0..12 are the original muted atlas
# colours; indices 13.. are the hill-climbed vivid set (min
# pairwise CIEDE2000 25.4), used to seed the largest
# simultaneously-alive clique in _apply_political_palette.
VIVID_PALETTE_START = 13


def _rgb_to_lab(rgb):
    """sRGB -> CIELAB (for perceptual colour distance)."""
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = lin(rgb[0]), lin(rgb[1]), lin(rgb[2])
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = r * 0.2126 + g * 0.7152 + b * 0.0722
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def _lab_dist(rgb1, rgb2):
    """Perceptual distance between two sRGB colours (CIE76, Euclidean
    in Lab). Used to rank palette choices so that states which must
    differ get colours that are far apart, not just different."""
    l1 = _rgb_to_lab(rgb1)
    l2 = _rgb_to_lab(rgb2)
    return ((l1[0] - l2[0]) ** 2 + (l1[1] - l2[1]) ** 2
            + (l1[2] - l2[2]) ** 2) ** 0.5


def _de2000(lab1, lab2):
    """CIEDE2000 colour difference between two CIELAB triples. This is
    the metric the timeline-colour audit uses, so the Phase-1 search
    below optimises it directly (CIE76 can rank two assignments
    differently from CIEDE2000)."""
    import math as _m
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    C1 = _m.hypot(a1, b1)
    C2 = _m.hypot(a2, b2)
    Cb = (C1 + C2) / 2.0
    G = 0.5 * (1 - _m.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7))) if Cb > 0 else 0.5
    a1p = (1 + G) * a1
    a2p = (1 + G) * a2
    C1p = _m.hypot(a1p, b1)
    C2p = _m.hypot(a2p, b2)

    def hp(ap, b):
        if ap == 0 and b == 0:
            return 0.0
        h = _m.degrees(_m.atan2(b, ap))
        return h + 360 if h < 0 else h
    h1p = hp(a1p, b1)
    h2p = hp(a2p, b2)
    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    else:
        dhp = h2p - h1p
        if dhp > 180:
            dhp -= 360
        elif dhp < -180:
            dhp += 360
    dHp = 2 * _m.sqrt(C1p * C2p) * _m.sin(_m.radians(dhp / 2))
    Lbp = (L1 + L2) / 2.0
    Cbp = (C1p + C2p) / 2.0
    if C1p * C2p == 0:
        hbp = h1p + h2p
    else:
        if abs(h1p - h2p) <= 180:
            hbp = (h1p + h2p) / 2.0
        elif h1p + h2p < 360:
            hbp = (h1p + h2p + 360) / 2.0
        else:
            hbp = (h1p + h2p - 360) / 2.0
    T = (1 - 0.17 * _m.cos(_m.radians(hbp - 30))
         + 0.24 * _m.cos(_m.radians(2 * hbp))
         + 0.32 * _m.cos(_m.radians(3 * hbp + 6))
         - 0.20 * _m.cos(_m.radians(4 * hbp - 63)))
    dtheta = 30 * _m.exp(-((hbp - 275) / 25) ** 2)
    Rc = 2 * _m.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7)) if Cbp > 0 else 0.0
    Sl = 1 + 0.015 * (Lbp - 50) ** 2 / _m.sqrt(20 + (Lbp - 50) ** 2)
    Sc = 1 + 0.045 * Cbp
    Sh = 1 + 0.015 * Cbp * T
    Rt = -_m.sin(_m.radians(2 * dtheta)) * Rc
    return _m.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2
                   + Rt * (dCp / Sc) * (dHp / Sh))

_LABEL_FONTS = {}


def label_font(size):
    """Cached map-label font (Noto Sans CJK Bold) at an arbitrary size."""
    if size not in _LABEL_FONTS:
        _LABEL_FONTS[size] = font("Bold", size)
    return _LABEL_FONTS[size]


def _fmt_year_label(y):
    """Year label for the axis / current-year display. BCE years use
    公元前N年 (never '公元-N年', which the old f"公元{y}年" produced
    for negative years); CE years use 公元N年. There is no year 0 in
    this video's calendar (the timeline runs -1 -> 1)."""
    y = int(y)
    if y < 0:
        return f"公元前{-y}年"
    return f"公元{y}年"


def _ink_draw_y(d, text, f, cy):
    """v22 (RULES.md §3): the EM-box top y at which to draw `text` in
    font `f` so its VISIBLE ink is vertically centred on `cy`. CJK
    glyph ink sits ~28-30% of the font size BELOW the font EM-box
    centre (28px -> 8px low, 84px -> 24px low), so centring by the
    EM box (cy - size//2) puts every label visibly low. textbbox
    gives the ink box in EM-box coords; the ink's centre offset is
    (top + bottom) / 2."""
    _l, top, _r, bottom = d.textbbox((0, 0), text, font=f)
    return cy - (top + bottom) / 2.0


def _ink_box(d, text, f, cx, cy, tw=None, margin=4):
    """v22 (RULES.md §3): the collision/sample box for `text` in font
    `f` whose VISIBLE ink is centred at (cx, cy). Width from the
    text advance (tw, or textlength), height from the ink box; the
    margin is added on all sides. The old EM-box version was both
    too tall on top and too short below the ink, so labels could be
    placed on top of each other (or off their shape) while their
    visible ink still collided."""
    if tw is None:
        tw = d.textlength(text, font=f)
    _l, top, _r, bottom = d.textbbox((0, 0), text, font=f)
    ih = bottom - top
    return (cx - tw / 2 - margin, cy - ih / 2 - margin,
            cx + tw / 2 + margin, cy + ih / 2 + margin)


def _band_label_font(d, text, w, h):
    """v20 (RULES.md §3): timeline band-label font sized by the band
    piece's AREA — the taller and wider the piece, the bigger the
    font; never so big it overflows the piece, never unreadably
    small. Pure white, NO outline (the problem is size, not weight;
    the white playhead line crosses the text as before). Capped at
    28px: v19's 36-44px was too big, v18's uniform 18px too small.
    Returns (font, text_width), or (None, None) when even the
    smallest readable size (12px) does not fit the piece."""
    fsize = min(h - 4, 28)
    f = label_font(fsize)
    tw = d.textlength(text, font=f)
    while tw > w - 8 and fsize > 12:
        fsize -= 1
        f = label_font(fsize)
        tw = d.textlength(text, font=f)
    if tw > w - 8:
        return None, None
    return f, tw


def _full_label_y(pieces, x0, x1, fh, ly_default):
    """v21 (RULES.md §3): find a y for a full band label spanning
    strip-x [x0, x1] with height fh so the whole label stays inside
    this state's band in every interval it covers. `pieces` are the
    state's band rectangles (x0, x1, y0, y1). The label is centred
    on the whole band, so it can spill past its centre piece into
    neighbouring pieces of the same state — but those pieces sit at
    different heights (the stack re-adjusts at each birth/death),
    so the centre piece's vertical centre is not always on the
    band in the neighbouring interval. Returns the default y when
    it already works, else the nearest valid y, else None when no y
    keeps the label on the band (the caller falls back to the bare
    name). Also None when the span runs past the band's ends."""
    if not pieces:
        return None
    total_x0 = min(p[0] for p in pieces)
    total_x1 = max(p[1] for p in pieces)
    if x0 < total_x0 or x1 > total_x1:
        return None
    lo = None
    hi = None
    for (px0, px1, py0, py1) in pieces:
        if px1 <= x0 or px0 >= x1:
            continue
        lo = py0 if lo is None else max(lo, py0)
        hi = py1 if hi is None else min(hi, py1)
    if lo is None or hi - lo < fh:
        return None
    if ly_default < lo:
        return lo
    if ly_default + fh > hi:
        return hi - fh
    return ly_default


# ---------- v14 map-label geometry helpers ----------
def _px_to_lonlat(x, y):
    """Frame pixels -> lon/lat (the projection is linear, so an
    axis-aligned pixel rectangle maps to an axis-aligned lon/lat
    rectangle)."""
    lon = CLON0 + (x / SCALE) / CW * (CLON1 - CLON0)
    lat = CLAT_TOP - (y / SCALE) / CH * (CLAT_TOP - CLAT_BOT)
    return lon, lat


def _rects_overlap(a, b, m=0):
    return (a[0] - m < b[2] + m and b[0] - m < a[2] + m
            and a[1] - m < b[3] + m and b[1] - m < a[3] + m)


def _seg_intersects_rect(p1, p2, r):
    """True if segment p1-p2 touches rectangle r (x0, y0, x1, y1)."""
    def inside(p):
        return r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3]
    if inside(p1) or inside(p2):
        return True

    def ccw(a, b, c):
        return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0])

    def seg_seg(a, b, c, e):
        d1, d2 = ccw(c, e, a), ccw(c, e, b)
        d3, d4 = ccw(a, b, c), ccw(a, b, e)
        return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))
    corners = [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
    for i in range(4):
        if seg_seg(p1, p2, corners[i], corners[(i + 1) % 4]):
            return True
    return False


def _draw_label_text(d, cx, cy, state, f, tw, dim=False):
    """A map-label string centred at (cx, cy): white with a dark
    outline, the same style as the v7 in-state labels. v17: dim=True
    draws a GREY label (non-highlighted state, RULES.md §7 — it must
    not pull the eye) instead of bright white."""
    if dim:
        fill = (175, 175, 175, 190)
        oc_alpha = 110
    else:
        fill = (255, 255, 255, 255)
        oc_alpha = 170
    ow = max(1, f.size // 28)
    # v22 (RULES.md §3): centre the VISIBLE ink on (cx, cy), not the
    # font EM box (the ink sits ~28-30% of the size below the EM
    # centre, so the old cy - size//2 put every map name low).
    y = _ink_draw_y(d, state, f, cy)
    for dx, dy in [(-ow, 0), (ow, 0), (0, -ow), (0, ow),
                   (-ow, -ow), (ow, ow)]:
        d.text((cx - tw / 2 + dx, y + dy), state,
               font=f, fill=(0, 0, 0, oc_alpha))
    d.text((cx - tw / 2, y), state, font=f, fill=fill)


def proj(lon, lat):
    cx = (lon - CLON0) / (CLON1 - CLON0) * CW
    cy = (CLAT_TOP - lat) / (CLAT_TOP - CLAT_BOT) * CH
    return (cx * SCALE, cy * SCALE)


def _event_text_zone(d, lines):
    """v25: bounding box of the gold event text actually drawn this
    frame (centred, F_EVENT, lines at y=58 and y=128), plus a 12px
    margin. The old fixed zone (600,40,1320,200) had to fit the
    LONGEST event text in the film, so for a short text (e.g. 1206
    "成吉思汗建立大蒙古国", ~560px wide, ink ends near x=1240)
    it blocked label spots the real text never covers — 大蒙古国's
    polylabel label sat 57px inside the fixed zone although the ink
    ends ~80px further left, and the state got no map label for its
    whole segment. A dynamic zone frees those spots while still
    protecting the real text (and it grows for genuinely long texts
    such as 907, whose two foundings need ~950px)."""
    x0, x1 = W, 0
    for line in lines:
        tw = d.textlength(line, font=F_EVENT)
        x0 = min(x0, (W - tw) / 2)
        x1 = max(x1, (W + tw) / 2)
    # v25: the margin is 30px. A map label placed just clear of the
    # text ink still reads as a continuation of the sentence when
    # it sits on the same line and the event text ends with that
    # state's name (1912 "…中华民国建立" + "中华民国" read as one
    # phrase), so the zone needs a real visual gap — but a wider
    # zone pushes the 1206 label off its territory entirely (the
    # 60px experiment left 大蒙古国 with no label at all), so the
    # margin stays at 30px. The zone is then INTERSECTED with the
    # old fixed box (600,40,1320,200): the dynamic zone may only
    # NARROW the fixed zone (freeing spots for short texts), never
    # widen it — for a very long text such as 907 the dynamic box
    # would otherwise reach x=1478 and block labels (渤海国) that
    # the fixed zone, validated by v24, leaves alone.
    m = 30
    return (max(x0 - m, 600), 40, min(x1 + m, 1320), 200)


def text_with_outline(d, x, y, s, f, fill=(255, 255, 255, 255),
                      oc=(0, 0, 0, 170)):
    for dx, dy in [(-2, 0), (2, 0), (0, -2), (0, 2), (-1, -1), (1, 1)]:
        d.text((x + dx, y + dy), s, font=f, fill=oc)
    d.text((x, y), s, font=f, fill=fill)


class Engine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.year0 = cfg["year_start"]
        self.year1 = cfg["year_end"]
        self.fps = cfg.get("fps", 24)
        self.colors = {k: tuple(v) for k, v in cfg["colors"].items()}
        self.alpha = cfg.get("polygon_alpha", 150)
        # v3: sliding timeline (fixed triangle, strip slides). Disabled
        # by default; v2 configs without these keys are unaffected.
        # Scale: 1 year = year_px pixels, fixed and linear across the
        # whole 5000-year video (10 px/year) — unless dynamic scale
        # is on (v26, user 2026-11-30): each segment (between two
        # consecutive key years) gets its own px/year, so long sparse
        # stretches (e.g. 商 554y) are compressed and short dense
        # ones expanded, keeping >= 4 key events per 1920px screen.
        # The mapping is piecewise linear, cumulative over segments;
        # each segment still takes exactly 4 s (96 frames) to cross.
        self.sliding = cfg.get("sliding_timeline", False)
        self.year_px = cfg.get("year_px", 10)
        self.tri_x = cfg.get("triangle_x", 960)
        self.strip_pad = cfg.get("strip_pad", 100)
        self.dynamic_scale = cfg.get("dynamic_timeline_scale", False)
        self._seg_keys = None
        self._seg_px = None
        self._seg_x0 = None
        self._strip_total_px = None
        if self.dynamic_scale and cfg.get("segments"):
            self._build_dynamic_scale(cfg)
        self._load_base()
        self._load_territories()
        self._precompute_masks()
        self._precompute_borders()
        # v7: bounds must exist before the timeline strip (the dynamic
        # stack uses them as its intervals) and before the political
        # palette (which needs per-interval adjacency).
        self._compute_intervals()
        if cfg.get("political_map_palette"):
            self._apply_political_palette()
        # Map cache, LRU-bounded: each cached map is a full-frame
        # RGBA image (~8 MB); the full video has ~400 control
        # intervals x 59 highlight sets, so an unbounded cache
        # would be gigabytes. Sequential rendering only ever needs
        # the current interval (plus the previous one across a
        # transition window), so 8 entries suffice.
        self._map_cache = OrderedDict()
        self._map_cache_max = 8
        # v23 (ghost-label fix): visible-territory data shared by the
        # map render and the label placement for one (interval,
        # highlight) — see _get_vis_data. Each entry holds one bool
        # mask per key/clipped state (~2 MB each), so the cache is
        # small (3 entries: previous interval, old interval, new
        # interval across a transition window).
        self._vis_cache = OrderedDict()
        self._vis_cache_max = 3
        # v23: label PLACEMENTS (draw commands) per (interval,
        # highlight) — placement is the expensive part (polylabel +
        # shapely fit checks); replaying the recorded draws per
        # frame is cheap. The map itself no longer bakes labels in,
        # so a transition blend can never show one state's label
        # twice (see _render_map_blended).
        self._label_place_cache = OrderedDict()
        self._label_place_cache_max = 8
        self._area_cache = {}
        self._label_reports = {}  # v14: per control interval, which
        # states got an in-state label / a leader-line label / none
        self._label_placements = []  # v21: timeline band labels
        # (state, kind, text, lx, ly, tw, fsize, band_x0, band_x1,
        # cy_x) in strip coords; kind is full / bare /
        # bare-suppressed / nofull. For verification.
        # v19 (RULES.md §5/§7): the KEY states — those in cfg['lanes',
        # i.e. on the timeline. Only key states get a map colour;
        # non-key states are name-only on the map.
        self.key_states = {s for lane in cfg.get("lanes", [])
                           for _, _, s, _ in lane}
        self._precompute_timeline()
        # ruler lists (v2): {state_key: {"state_name", "rulers": [...]}}.
        # Missing/empty data for a state renders as cfg
        # "no_references_text".
        self.rulers = {}
        if cfg.get("rulers_file"):
            with open(os.path.join(BASE, cfg["rulers_file"]),
                      encoding="utf-8") as f:
                self.rulers = json.load(f).get("rulers", {})

    # ---------- one-time precomputation ----------
    def _load_base(self):
        ne = Image.open(NE_MAP).convert("RGB")
        ne = ImageEnhance.Color(ne).enhance(1.45)
        ne = ImageEnhance.Contrast(ne).enhance(1.20)
        # v18 (RULES.md §7): darken the terrain base slightly so
        # map labels read clearly against it. Config-driven;
        # 1.0 = no change. The v18 config uses 0.85.
        b = self.cfg.get("base_brightness", 1.0)
        if b != 1.0:
            ne = ImageEnhance.Brightness(ne).enhance(b)
        self.base = ne.resize((W, H), Image.LANCZOS).convert("RGBA")

    def _load_territories(self):
        builder = BUILDERS[self.cfg["territory_builder"]]
        self.territories = builder()
        # v25 performance fix: simplify every territory ONCE at
        # load time (0.02 deg ~ 0.4 px at 1920 px wide, visually
        # negligible). County-level polygons carry thousands of
        # vertices; the difference/union in _visible_state_data and
        # the mask rasterisation are pathologically slow on full
        # resolution for dense intervals (137 states at -770: the
        # single visible-data call never finished in 15+ min and
        # OOMed the box). Simplifying at load means there is only
        # ONE copy of each geometry (no duplicate simplified cache)
        # and every downstream operation works on the light copy.
        # A region that simplifies to nothing keeps its original.
        for k in list(self.territories.keys()):
            g = self.territories[k]
            if g is None or g.is_empty:
                continue
            try:
                gs = g.simplify(0.02, preserve_topology=True)
            except Exception:
                continue
            if gs is not None and not gs.is_empty:
                self.territories[k] = gs
        for k, g in self.territories.items():
            print(f"  territory {k}: area {g.area:.1f} deg^2")

    def _geom_to_pixel_polys(self, geom):
        """v22: pixel polygons WITH holes. Returns a list of
        (exterior_px, [interior_px, ...]) per polygon part. The old
        version returned exteriors only, so a territory with a hole
        (a tile version with a state carved out of its middle, e.g.
        蜀_334 with 成汉 inside) rasterised as solid — the carved
        state's area was painted over. Callers must draw the
        exterior filled, then erase each interior ring."""
        out = []
        if geom is None or geom.is_empty:
            return out
        if geom.geom_type == "GeometryCollection":
            for part in geom.geoms:
                out.extend(self._geom_to_pixel_polys(part))
            return out
        polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for p in polys:
            if p.geom_type != "Polygon" or p.is_empty:
                continue
            ext = [proj(lon, lat) for lon, lat in p.exterior.coords]
            ints = [[proj(lon, lat) for lon, lat in ring.coords]
                    for ring in p.interiors]
            out.append((ext, ints))
        return out

    def _precompute_masks(self):
        # Pixel polygons are built eagerly (coordinate lists, small).
        # The raster masks are built LAZILY via _get_mask (below):
        # ~800 regions x 1920x1080 'L' masks would be ~1.6 GB
        # up front; most regions are never needed as masks (only
        # clipped regions, key states, and border unions touch them).
        self.masks = OrderedDict()
        self._masks_max = 256  # LRU cap (~512 MB of 'L' masks)
        self.pixel_polys = {}
        for region, geom in self.territories.items():
            self.pixel_polys[region] = self._geom_to_pixel_polys(geom)

    def _get_mask(self, region):
        """Lazily built + LRU-bounded raster mask for `region`."""
        m = self.masks.get(region)
        if m is not None:
            self.masks.move_to_end(region)
            return m
        mask = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(mask)
        for ext, ints in self.pixel_polys[region]:
            md.polygon(ext, fill=255)
            for ring in ints:
                md.polygon(ring, fill=0)
        self.masks[region] = mask
        while len(self.masks) > self._masks_max:
            self.masks.popitem(last=False)
        return mask

    def _precompute_borders(self):
        # Border layers are computed per STATE (union of the regions it
        # controls), not per region: a unified state must not show the
        # internal borders between its regions. Cached by region set,
        # LRU-bounded: each layer is a full-frame RGBA image (~8 MB),
        # and the full video has ~1000 distinct state/region sets.
        self._border_cache = OrderedDict()
        self._border_cache_max = 64

    def _border_layer(self, regions, bright=False):
        """White outline of the UNION of `regions` (frozenset-cached).
        Dilated mask minus mask (v10 method). v17: bright=True draws
        the highlighted state's border — thicker (~4px, MaxFilter 9)
        and fully opaque — so it locks the eye (RULES.md §7); the
        default thin border (~2px, MaxFilter 5) is for the
        non-highlighted states' bare-terrain outlines."""
        key = (frozenset(regions), bright)
        if key in self._border_cache:
            self._border_cache.move_to_end(key)
            return self._border_cache[key]
        union = np.zeros((H, W), dtype=np.uint8)
        for region in regions:
            union = np.maximum(union, np.asarray(self._get_mask(region)))
        layer = self._border_layer_from_mask(Image.fromarray(union, "L"),
                                             bright)
        self._border_cache[key] = layer
        while len(self._border_cache) > self._border_cache_max:
            self._border_cache.popitem(last=False)
        return layer

    def _border_layer_from_mask(self, mask, bright=False):
        """White outline of one PIL 'L' mask (dilated minus mask).
        v22: used for a state's VISIBLE mask (after topmost-wins
        clipping), where the cached _border_layer (full union) would
        draw a border on a neighbour's fill.
        v33 (2026-11-30): sliver gate. The -300 central plain is a
        white block, not a fill problem (the fill layer alone has
        ZERO pure-white pixels there): the -300 state geometries
        are shattered into hundreds of slivers a few px wide
        (e.g. Wei 1353 parts, Zhao 744, Qin 824, Chu 746, with
        pairwise overlaps up to 12.7 deg^2), so the visible mask of
        each state is thin ribbons, and the ~2px thin / ~4px bright
        white border around every ribbon swallows the fills and
        spills onto bare terrain (highlighted Zhao/Wei/Han bright
        borders alone are ~19.5k px in the x950-1350/y250-550 box).
        A border is only drawn where the mask is thicker than the
        border itself: erode the mask by the border radius r, then
        dilate the surviving core back out by 2r; band pixels
        outside that zone belong to fragments with no core (thinner
        than the border) and are dropped. Compact territories keep
        their full outline (a big disk's band lies inside its
        core zone); thin slivers keep their fill and lose only the
        white halo. PIL filters only, no new dependency; this is
        the single choke point for both the union path
        (_border_layer) and the visible-mask path (_state_border)."""
        # v7: thin crisp borders (MaxFilter(5) ~ 2px) for the
        # political-map restyle; default 9 (~4px) for older configs.
        if bright:
            size = 9
            white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
        else:
            size = self.cfg.get("border_maxfilter", 9)
            white = Image.new("RGBA", (W, H), (255, 255, 255, 235))
        dil = mask.filter(ImageFilter.MaxFilter(size))
        bp = (np.asarray(dil, dtype=np.int16)
              - np.asarray(mask, dtype=np.int16))
        band = Image.fromarray(np.clip(bp, 0, 255).astype(np.uint8))
        # v33 sliver gate (see docstring): keep a band pixel only
        # if it lies within 2r of an eroded core pixel, i.e. its
        # fragment survives erosion by the border radius r.
        r = (size - 1) // 2
        if r > 0:
            core = mask.filter(ImageFilter.MinFilter(size))
            zone = core.filter(ImageFilter.MaxFilter(2 * size - 1))
            band = Image.fromarray(np.minimum(
                np.asarray(band), np.asarray(zone)).astype(np.uint8))
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        layer.paste(white, (0, 0), band)
        return layer

    def _mask_np(self, region):
        """Boolean numpy mask for a region (mask > 0), LRU-bounded:
        ~800 regions x 2 MB bool arrays would be ~1.6 GB unbounded."""
        if not hasattr(self, "_masks_np"):
            self._masks_np = OrderedDict()
            self._masks_np_max = 256
        m = self._masks_np.get(region)
        if m is not None:
            self._masks_np.move_to_end(region)
            return m
        m = np.asarray(self._get_mask(region)) > 0
        self._masks_np[region] = m
        while len(self._masks_np) > self._masks_np_max:
            self._masks_np.popitem(last=False)
        return m

    def _visible_state_data(self, year, by_state):
        """v22 (RULES.md §8): each state's VISIBLE territory at
        `year` — its regions minus the parts covered by a state drawn
        AFTER it (config region order = draw order, later wins). The
        tile versions and the data carves already remove most
        overlaps; the remaining state-vs-state overlaps (which need a
        split at the winner's start year or have ambiguous ownership)
        are clipped here at render time, so no border is ever drawn
        on another state's fill and no label anchor lands on a
        neighbour's fill. Returns (vis_geoms, vis_masks, key_fill,
        clipped): vis_geoms[state] is the shapely visible geometry
        (label anchors), vis_masks[state] the boolean pixel mask
        (borders and the leader-line fill check), key_fill the union
        of the visible masks of the KEY states, clipped the set of
        states whose visible territory differs from their full
        territory.

        Full-video performance: the covering candidates come from
        the precomputed overlap pairs (see _precompute_region_pairs),
        not from a fresh O(regions^2) scan per map interval — the
        old scan was ~100x too slow at ~800 regions. Pixel masks
        are built only where they are actually read: clipped states
        (borders) and key states (key_fill + the leader-line check).
        A non-key, unclipped state's mask is never needed — its fill
        is not in key_fill (it has no fill), so the leader-line
        check against key_fill is already correct without it."""
        _near, over = self._precompute_region_pairs()
        vis_geoms = {}
        vis_masks = {}
        clipped = set()
        for state, regions in by_state.items():
            g_parts = []
            subs_by_region = {}
            for r in regions:
                g = self.territories.get(r)
                if g is None or g.is_empty:
                    continue
                # Later regions (different state) intersecting this
                # one — from the precomputed pairs, not a rescan.
                subs = []
                for r2 in over.get(r, ()):
                    st2 = self.controller(r2, year)
                    if st2 is None or st2 == state:
                        continue
                    subs.append(r2)
                if subs:
                    clipped.add(state)
                    subs_by_region[r] = subs
                    # Territories are already simplified at load
                    # (_load_territories, v25), so this difference
                    # runs on the light copy.
                    vg = g.difference(unary_union(
                        [self.territories[r2] for r2 in subs]))
                else:
                    vg = g
                if vg is not None and not vg.is_empty:
                    g_parts.append(vg)
            if g_parts:
                vis_geoms[state] = unary_union(g_parts)
            if state in self.key_states or state in clipped:
                m = None
                for r in regions:
                    g = self.territories.get(r)
                    if g is None or g.is_empty:
                        continue
                    vm = self._mask_np(r)
                    for r2 in subs_by_region.get(r, ()):
                        m2 = self._mask_np(r2)
                        if np.any(vm & m2):
                            vm = vm & ~m2
                    m = vm if m is None else (m | vm)
                if m is not None:
                    vis_masks[state] = m
        key_fill = None
        for state, m in vis_masks.items():
            if state in self.key_states:
                key_fill = m.copy() if key_fill is None else (key_fill | m)
        if key_fill is None:
            key_fill = np.zeros((H, W), dtype=bool)
        return vis_geoms, vis_masks, key_fill, clipped

    def _precompute_region_pairs(self):
        """Full-video performance: the region pairs that can interact,
        computed ONCE (regions are static geometries). Returns two
        dicts keyed by region, listing only LATER regions (higher
        draw-order index — the clip only ever subtracts later-drawn
        regions, and adjacency is symmetric):
        - _near_pairs[r]: later regions within 0.05 deg (map adjacency)
        - _overlap_pairs[r]: later regions that intersect it (clip)
        The old per-interval O(regions^2) scan is infeasible at ~800
        regions x ~400 intervals; this one-time pass is ~300k cheap
        bounds checks plus shapely calls only for bbox candidates.
        Two prefilters keep it fast at full scale (the naive version
        spent 10+ minutes in distance() on co-era empire versions):
        (1) TIME: a pair is only listed when the two regions'
        control spans overlap — regions that never coexist can
        neither be clipped by each other nor be map-adjacent while
        co-drawn, so the pair is dead for both consumers (the clip
        in _visible_state_data and the adjacency in
        _apply_political_palette both only ever compare co-visible
        regions). (2) The near (distance) test runs on geometries
        simplified to 0.01 deg — well inside the 0.05 deg threshold,
        so a borderline pair can flip only within +-0.02 deg of the
        threshold, which is immaterial for a colouring constraint;
        the CLIP's overlap test below still uses the exact
        geometries via prepared-geometry intersects (fast and exact),
        so no real overlap is ever missed."""
        if hasattr(self, "_near_pairs"):
            return self._near_pairs, self._overlap_pairs
        from shapely.prepared import prep
        regions = self.cfg["regions"]
        ctrl = self.cfg["control"]
        spans = {r: [(s, e) for s, e, _c in ctrl.get(r, [])]
                 for r in regions}
        near = {r: [] for r in regions}
        over = {r: [] for r in regions}
        geoms = {}
        for r in regions:
            g = self.territories.get(r)
            geoms[r] = g if (g is not None and not g.is_empty) else None
        simple = {}
        prep_g = {}
        for r, g in geoms.items():
            if g is None:
                simple[r] = None
                prep_g[r] = None
            else:
                simple[r] = g.simplify(0.01)
                prep_g[r] = prep(g)
        for i, r1 in enumerate(regions):
            g1 = geoms[r1]
            if g1 is None:
                continue
            b1 = g1.bounds
            s1 = spans[r1]
            for r2 in regions[i + 1:]:
                g2 = geoms[r2]
                if g2 is None:
                    continue
                # (1) time prefilter: no overlapping control span
                # means never co-visible — skip before any geometry.
                s2 = spans[r2]
                if not any(a < e2 and s2a < e1
                           for (a, e1) in s1 for (s2a, e2) in s2):
                    continue
                b2 = g2.bounds
                if (b2[2] < b1[0] - 0.05 or b2[0] > b1[2] + 0.05
                        or b2[3] < b1[1] - 0.05 or b2[1] > b1[3] + 0.05):
                    continue
                # (2) near test on simplified geometries.
                if simple[r1].distance(simple[r2]) < 0.05:
                    near[r1].append(r2)
                    if prep_g[r1].intersects(g2):
                        over[r1].append(r2)
        self._near_pairs = near
        self._overlap_pairs = over
        print(f"  region pairs (precomputed once): "
              f"{sum(len(v) for v in near.values())} near, "
              f"{sum(len(v) for v in over.values())} overlapping")
        return near, over

    def _apply_political_palette(self):
        """v7: recolour every IMPORTANT state by graph colouring on
        adjacency, so that any two states sharing a border at any
        time get different (muted) colours. Adjacency is computed
        ONCE from the precomputed near-pairs plus control-segment
        overlap (two regions are adjacent when their control
        segments overlap in time and their geometries are within
        0.05 deg) — the old per-interval O(intervals x regions^2)
        scan is infeasible at full scale, and non-key states never
        get a fill (RULES.md §7), so colouring them and computing
        their adjacency is pure waste: only important states are
        coloured here, and map-only states keep their config colours
        (never read by the renderer). Overrides self.colors for the
        important states (map fills and timeline bands share it, so
        they stay matched)."""
        # state adjacency among IMPORTANT states only
        state_adj = {}

        def addedge(a, b):
            if a == b or a is None or b is None:
                return
            state_adj.setdefault(a, set()).add(b)
            state_adj.setdefault(b, set()).add(a)

        imp_span = {}
        for lane in self.cfg.get("lanes", []):
            for s, e, st, _lbl in lane:
                if st in imp_span:
                    imp_span[st] = (min(imp_span[st][0], s),
                                    max(imp_span[st][1], e))
                else:
                    imp_span[st] = (s, e)
        imp_states = list(imp_span)
        imp_set = set(imp_states)
        # Map adjacency (important states only): a near-pair of
        # regions contributes an edge between their controllers
        # whenever the two regions' control segments overlap in
        # time. This is exactly the union over control intervals
        # of the old per-interval test (any co-drawn range starts
        # at a control bound, i.e. an interval start), without
        # re-deriving it per interval.
        near, _over = self._precompute_region_pairs()
        ctrl = self.cfg["control"]
        for r1, partners in near.items():
            segs1 = ctrl.get(r1, [])
            for r2 in partners:
                segs2 = ctrl.get(r2, [])
                for (s1, e1, c1) in segs1:
                    if c1 not in imp_set:
                        continue
                    for (s2, e2, c2) in segs2:
                        if c2 not in imp_set or c2 == c1:
                            continue
                        if s1 < e2 and s2 < e1:
                            addedge(c1, c2)
        # v7 (fix): two IMPORTANT states whose lifespans overlap must
        # also differ, even if they never share a map border — because
        # in the timeline they stack vertically, and two adjacent
        # bands in the same colour merge into one block (e.g. 前凉/
        # 代国 shared blue for 29 years, 后秦/北魏 for 31). The
        # timeline only shows the important states, so this edge
        # is added for them only; the max simultaneously-alive
        # important set is 13 (Eastern Zhou vassals), so it costs
        # at most 13 colours.
        conc_pairs = set()
        for i in range(len(imp_states)):
            for j in range(i + 1, len(imp_states)):
                a, b = imp_states[i], imp_states[j]
                if (imp_span[a][0] < imp_span[b][1]
                        and imp_span[b][0] < imp_span[a][1]):
                    addedge(a, b)
                    conc_pairs.add((a, b))
        # Full-video SUCCESSION rule (generalises the trial's 5-year
        # window plus its hard-coded 前秦/刘宋 pair, 26y gap): any
        # two IMPORTANT states where one ends and the other starts
        # within 30 years must differ, or they read as one
        # continuous state (v11: 后赵 and 前秦 were both warm tan —
        # 后赵 ends 351, 前秦 starts 351). Same-lane consecutive
        # pairs with a gap over 30y are lane reuse, not succession
        # (e.g. 蜀 -> 后燕, 121y), so they get no edge; same-lane
        # pairs within 30y are already covered by this rule. These
        # edges are HARD constraints in the graph (neighbours never
        # share a colour) AND part of the Phase-1 objective below.
        succ_pairs = set()
        _GAP = 30
        for a in imp_states:
            for b in imp_states:
                if a == b:
                    continue
                gap = imp_span[b][0] - imp_span[a][1]
                if 0 <= gap <= _GAP:
                    addedge(a, b)
                    succ_pairs.add((a, b) if a < b else (b, a))
        self._succ_pairs = sorted(succ_pairs)
        self._conc_pairs = sorted(conc_pairs)
        # v10: distance-aware colouring (single phase, important
        # states only). A plain lowest-index greedy can hand two
        # overlapping states palette colours that are technically
        # different indices but perceptually near-identical (the v9
        # failure: 东晋 green vs 前秦 teal, dE00=12.6). So the
        # choice is distance-aware: among palette colours not used
        # by an already-coloured neighbour, pick the one whose
        # MINIMUM perceptual distance to the coloured neighbours is
        # largest. (The old Phase 2 — colouring map-only states on
        # the full graph — is dropped: non-key states never get a
        # fill, so their colours are never read.)
        pal_lab = [_rgb_to_lab(c) for c in POLITICAL_PALETTE]

        def lab_d(ci, cj):
            a, b = pal_lab[ci], pal_lab[cj]
            return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
                    + (a[2] - b[2]) ** 2) ** 0.5

        def pick_colour(s, col, adj):
            """Distance-aware choice for state s given coloured dict
            col and adjacency dict adj. Returns None if no colour is
            free (caller falls back)."""
            used = {col[n] for n in adj.get(s, ()) if n in col}
            neigh = [col[n] for n in adj.get(s, ()) if n in col]
            best_c, best_d = None, -1.0
            for c in range(len(POLITICAL_PALETTE)):
                if c in used:
                    continue
                d = (min(lab_d(c, n) for n in neigh) if neigh else 1e9)
                if d > best_d:
                    best_c, best_d = c, d
            return best_c

        imp_adj = {s: {n for n in state_adj.get(s, ()) if n in imp_set}
                   for s in imp_states}
        # Timeline pairs for the Phase-1 objective: concurrent pairs
        # plus succession pairs (gap <= 30y) — the search maximises
        # the minimum CIEDE2000 over both, so both end up visually
        # distinct, not merely different.
        tl_pairs = sorted(conc_pairs | succ_pairs)

        # v26c clique seed: the largest simultaneously-alive set must
        # get mutually >= 25 colours, and the greedy + local search
        # below cannot discover that coordination from scratch — it
        # strands at 16.8 because fixing one worst pair needs several
        # states to move together. So seed the largest clique with
        # the vivid tail of the palette (a hill-climbed set whose
        # minimum pairwise CIEDE2000 is 25.4, so ANY bijection works)
        # and keep those colours fixed through the search and the
        # annealing phase; the remaining states are coloured around
        # them. The largest clique is found by sweeping the span
        # boundaries (the alive set only changes at boundaries).
        _bounds = sorted({y for s, e in imp_span.values()
                          for y in (s, e)})
        _clique, _clique_year = [], None
        for _y in _bounds:
            _alive = [st for st, (s, e) in imp_span.items()
                      if s <= _y < e]
            if len(_alive) > len(_clique):
                _clique, _clique_year = _alive, _y
        _vivid = list(range(VIVID_PALETTE_START, len(POLITICAL_PALETTE)))
        fixed = {}
        if len(_clique) > len(_vivid):
            print(f"  WARNING: largest concurrent clique has "
                  f"{len(_clique)} states but the vivid set has only "
                  f"{len(_vivid)} colours — seeding the first "
                  f"{len(_vivid)}")
        for _st, _c in zip(sorted(_clique), _vivid):
            fixed[_st] = _c
        print(f"  clique seed: {len(fixed)} states alive at "
              f"{_clique_year} get vivid colours")
        _free_states = [s for s in imp_states if s not in fixed]

        # Precomputed CIEDE2000 table over the palette colours:
        # the search's inner loop evaluates the timeline minimum
        # hundreds of thousands of times, and _de2000 is pure-Python
        # math — a table lookup keeps the full-video search fast
        # with identical values.
        _DE00 = [[_de2000(pal_lab[i], pal_lab[j])
                  for j in range(len(POLITICAL_PALETTE))]
                 for i in range(len(POLITICAL_PALETTE))]

        def tl_min_de2000(col):
            return min((_DE00[col[a]][col[b]]
                        for a, b in tl_pairs
                        if a in col and b in col), default=1e9)

        def imp_can_use(s, c, col):
            return all(col.get(n) != c for n in imp_adj.get(s, ()))

        def phase1_search(order):
            """One greedy + local-search pass over the important states
            in the given order. Returns (colour dict, timeline min).
            Clique-seeded states (fixed) are never moved."""
            col = dict(fixed)
            for s in order:
                if s in col:
                    continue
                c = pick_colour(s, col, imp_adj)
                col[s] = c if c is not None else 0
            cur = tl_min_de2000(col)
            for _pass in range(30):
                improved = False
                for s in sorted(imp_states):
                    if s in fixed:
                        continue
                    for c in range(len(POLITICAL_PALETTE)):
                        if c == col[s] or not imp_can_use(s, c, col):
                            continue
                        old = col[s]
                        col[s] = c
                        d = tl_min_de2000(col)
                        if d > cur + 1e-9:
                            cur = d
                            improved = True
                        else:
                            col[s] = old
                for i in range(len(imp_states)):
                    for j in range(i + 1, len(imp_states)):
                        a, b = imp_states[i], imp_states[j]
                        if a in fixed or b in fixed:
                            continue
                        if col[a] == col[b]:
                            continue
                        ca, cb = col[a], col[b]
                        col[a], col[b] = cb, ca
                        if (imp_can_use(a, cb, col)
                                and imp_can_use(b, ca, col)
                                and tl_min_de2000(col) > cur + 1e-9):
                            cur = tl_min_de2000(col)
                            improved = True
                        else:
                            col[a], col[b] = ca, cb
                if not improved:
                    break
            return col, cur

        # The search: important states, highest degree in the induced
        # subgraph first. A single greedy + local search can strand at
        # a local optimum, so repeat with shuffled orders and keep the
        # best timeline minimum.
        import random as _random
        _rng = _random.Random(20261129)
        _base_order = sorted(imp_states,
                             key=lambda x: -len(imp_adj.get(x, ())))
        color, cur = phase1_search(_base_order)
        for _r in range(24):
            _ord = _base_order[:]
            _rng.shuffle(_ord)
            _col, _d = phase1_search(_ord)
            if _d > cur + 1e-9:
                color, cur = _col, _d
        # v26c annealing phase (2026-11-30): with 13 simultaneously
        # alive important states (Eastern Zhou vassals) the maximin
        # objective above strands — single recolour/swap moves only
        # accept strict improvements in the global minimum, so a
        # worst pair that needs two states to move together never
        # improves (full video: all 25 restarts strand at 16.8).
        # This phase optimises a smooth penalty instead — the sum
        # over timeline pairs of max(0, 25 - dE00)^2 — by simulated
        # annealing, which gives gradient signal from every
        # below-target pair and can cross plateaus. Deterministic
        # seed; the best (lowest penalty, then highest min) snapshot
        # is kept, then polished by greedy penalty descent.
        import math as _math
        _TARGET = 25.0
        _pairs_by_state = {s: [] for s in imp_states}
        for _a, _b in tl_pairs:
            _pairs_by_state[_a].append(_b)
            _pairs_by_state[_b].append(_a)

        def _state_penalty(s, col):
            return sum(max(0.0, _TARGET - _DE00[col[s]][col[o]]) ** 2
                       for o in _pairs_by_state[s])

        def _total_penalty(col):
            return sum(max(0.0, _TARGET - _DE00[col[a]][col[b]]) ** 2
                       for a, b in tl_pairs)

        _best = dict(color)
        _best_pen = _total_penalty(color)
        _best_min = tl_min_de2000(color)
        _cur_pen = _best_pen
        _n_iter = 300000
        _T0, _T1 = 3.0, 0.02
        for _it in range(_n_iter):
            _T = _T0 * (_T1 / _T0) ** (_it / _n_iter)
            s = _free_states[_rng.randrange(len(_free_states))]
            c = _rng.randrange(len(POLITICAL_PALETTE))
            if c == color[s] or not imp_can_use(s, c, color):
                continue
            _old_c = color[s]
            _old_p = _state_penalty(s, color)
            color[s] = c
            _new_p = _state_penalty(s, color)
            _delta = _new_p - _old_p
            if _delta <= 0 or _rng.random() < _math.exp(-_delta / _T):
                _cur_pen += _delta
                if _cur_pen < _best_pen - 1e-9:
                    _best_pen = _cur_pen
                    _best = dict(color)
                    _best_min = tl_min_de2000(color)
                elif abs(_cur_pen - _best_pen) < 1e-9:
                    _m = tl_min_de2000(color)
                    if _m > _best_min + 1e-9:
                        _best = dict(color)
                        _best_min = _m
            else:
                color[s] = _old_c
        color = _best
        _cur_pen = _best_pen
        for _pass in range(50):
            _improved = False
            for s in sorted(imp_states):
                if s in fixed:
                    continue
                for c in range(len(POLITICAL_PALETTE)):
                    if c == color[s] or not imp_can_use(s, c, color):
                        continue
                    _old_c = color[s]
                    _old_p = _state_penalty(s, color)
                    color[s] = c
                    _new_p = _state_penalty(s, color)
                    if _new_p < _old_p - 1e-9:
                        _cur_pen += _new_p - _old_p
                        _improved = True
                    else:
                        color[s] = _old_c
            if not _improved:
                break
        cur = tl_min_de2000(color)
        print(f"  timeline colour annealing: penalty "
              f"{_total_penalty(color):.2f} (target 25.0), "
              f"min CIEDE2000 = {cur:.1f}")
        _cd = min((_DE00[color[a]][color[b]]
                   for a, b in self._conc_pairs
                   if a in color and b in color), default=1e9)
        _sd = min((_DE00[color[a]][color[b]]
                   for a, b in self._succ_pairs
                   if a in color and b in color), default=1e9)
        print(f"  timeline colour refinement: min CIEDE2000 over "
              f"{len(tl_pairs)} timeline pairs (concurrent "
              f"{len(self._conc_pairs)} + succession "
              f"{len(self._succ_pairs)}) = {cur:.1f} "
              f"(concurrent min {_cd:.1f}, succession min {_sd:.1f})")
        # Phase 2 dropped (full video): non-key states never get a
        # fill, so colouring them is pure waste — their config
        # colours are kept as-is (the renderer never reads them).
        n_colors = (max(color.values()) + 1) if color else 0
        print(f"  political palette: {len(imp_states)} important "
              f"states, {n_colors} colours (palette has "
              f"{len(POLITICAL_PALETTE)})")
        if n_colors > len(POLITICAL_PALETTE):
            raise RuntimeError(
                f"graph colouring needs {n_colors} colours but the "
                f"palette has only {len(POLITICAL_PALETTE)}")
        new_colors = {}
        for state in self.colors:
            if state in color:
                new_colors[state] = POLITICAL_PALETTE[color[state]]
            else:
                # isolated state (never adjacent to anything drawn):
                # give it the first palette colour
                new_colors[state] = POLITICAL_PALETTE[0]
        self.colors = new_colors
        self._political_n_colors = n_colors

    def _precompute_timeline(self):
        cfg = self.cfg
        if self.sliding:
            self._precompute_timeline_strip()
            return
        lane_h = (TY1 - TY0) // len(cfg["lanes"])
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rectangle([TX0 + 8, TY0 + DEPTH + 10, TX1 + 8, TY1 + DEPTH + 10],
                     fill=(0, 0, 0, 140))
        shadow = shadow.filter(ImageFilter.GaussianBlur(8))
        layer = Image.alpha_composite(layer, shadow)
        d = ImageDraw.Draw(layer, "RGBA")
        # Correction 1 (v2): each unique (state, start, end, label) is
        # labelled ONCE, in the TOPMOST lane it occupies. The colour still
        # fills every lane; only the TEXT is deduplicated. Lanes render
        # top to bottom, so the first occurrence wins. Bands first,
        # labels second (same two-pass reason as the strip: overlapping
        # segments must not bury labels).
        seen_labels = set()
        pending_labels = []
        for lane, segs in enumerate(cfg["lanes"]):
            y0 = TY0 + lane * lane_h
            y1 = y0 + lane_h
            for s, e, state, label in segs:
                x0 = self.year_to_x(s)
                x1 = self.year_to_x(e)
                d.rectangle([x0, y0, x1, y1], fill=self.colors[state] + (255,))
                if label:
                    key = (state, s, e, label)
                    if key in seen_labels:
                        continue
                    seen_labels.add(key)
                    # v19 (RULES.md §3): label size is set at draw
                    # time from the piece's area (see below); only
                    # pieces wide enough for the name at 12px are
                    # queued (the helper re-checks at the real size).
                    tw = d.textlength(label, font=label_font(12))
                    if x1 - x0 >= tw + 8:
                        pending_labels.append((x0, x1, y0, lane_h, label))
        # v19 (RULES.md §3): band labels are plain PURE WHITE text,
        # sized by the piece's area via _band_label_font — no outline,
        # no playhead-line breaks (the white line crosses the text as
        # before; the v18 outline + break logic is REVERTED).
        for x0, x1, y0, lane_h, label in pending_labels:
            f, tw = _band_label_font(d, label, x1 - x0, lane_h)
            if f is None:
                continue
            lx = (x0 + x1 - tw) / 2
            # v22 (RULES.md §3): centre the VISIBLE ink on the
            # piece's vertical centre, not the EM box.
            ly = _ink_draw_y(d, label, f, y0 + lane_h / 2)
            d.text((lx, ly), label, font=f, fill=(255, 255, 255, 255))
        # v22 (RULES.md §3): the dark (60,50,20) strip below the bands
        # is REMOVED (the user asked for it to go); the axis (now
        # TY1+10) sits just below the bands instead.
        d.line([(TX0, AXIS_Y), (TX1, AXIS_Y)], fill=(255, 255, 255, 220), width=4)
        step = cfg.get("axis_tick_step", 10)
        y = self.year0
        while y <= self.year1:
            if y == 0:
                # No year 0: the calendar runs -1 -> 1.
                y += step
                continue
            x = self.year_to_x(y)
            d.line([(x, AXIS_Y - 10), (x, AXIS_Y + 10)],
                   fill=(255, 255, 255, 220), width=4)
            label = _fmt_year_label(y)
            tw = d.textlength(label, font=F_AXIS)
            lx = min(max(x - tw / 2, 0), W - tw)
            text_with_outline(d, lx, AXIS_Y + 42, label, F_AXIS)
            y += step
        # v15: the title is NOT baked into this layer any more — it is
        # drawn per frame in render_frame() via title_for_year(year),
        # so it follows the current period like the sliding path.
        self.timeline_layer = layer

    # ---------- v3 sliding timeline ----------
    def _build_dynamic_scale(self, cfg):
        """v26: per-segment pixel lengths for the dynamic timeline
        scale. Each segment (consecutive key years) gets
        clamp(span * base, min_px, max_px); the final zero-span hold
        segment gets 0. max_px <= 480 guarantees >= 4 key events in
        any 1920px window (1920/4); min_px keeps 1-year segments
        readable. Cumulative offsets give the piecewise-linear
        year -> strip-pixel mapping.
        2026-11-30 (user 10:35, corrected): every scale segment is
        at least 20px long (hard floor below), so no two adjacent
        ticks can ever straddle different scales — otherwise the
        scale between two ticks would be ambiguous."""
        import bisect
        base = cfg.get("timeline_base_px_per_year", 10)
        min_px = cfg.get("timeline_min_px", 150)
        max_px = cfg.get("timeline_max_px", 480)
        segs = cfg["segments"]
        keys = [s["start"] for s in segs] + [segs[-1]["end"]]
        px = []
        for s in segs:
            span = s["end"] - s["start"]
            if span <= 0:
                px.append(0)
            else:
                px.append(max(20, min_px, min(max_px, span * base)))
        x0 = [0]
        for p in px:
            x0.append(x0[-1] + p)
        self._seg_keys = keys
        self._seg_px = px
        self._seg_x0 = x0
        self._strip_total_px = x0[-1]
        self._bisect = bisect
        print(f"  dynamic timeline scale: {len(segs)} segments, "
              f"total {x0[-1]}px "
              f"({x0[-1]/1920:.1f} screens), "
              f"min_px={min_px} max_px={max_px} base={base}")

    def _year_offset(self, year):
        """Strip-pixel offset (px) of `year` from year0 under the
        dynamic scale: piecewise linear, cumulative over segments.
        Fractional years interpolate inside their segment."""
        keys = self._seg_keys
        px = self._seg_px
        x0 = self._seg_x0
        if year <= keys[0]:
            span0 = keys[1] - keys[0] if len(keys) > 1 else 0
            if span0 <= 0:
                return 0.0
            return (year - keys[0]) * (px[0] / span0)
        if year >= keys[-1]:
            return float(x0[-1])
        i = self._bisect.bisect_right(keys, year) - 1
        if i >= len(px):
            i = len(px) - 1
        if i < 0:
            i = 0
        span = keys[i + 1] - keys[i]
        if span <= 0:
            return float(x0[i])
        return x0[i] + (year - keys[i]) * (px[i] / span)

    def strip_x(self, year):
        """Strip-local x of a year (strip image coordinates)."""
        if getattr(self, "dynamic_scale", False) \
                and self._seg_keys is not None:
            return self.strip_pad + self._year_offset(year)
        return self.strip_pad + (year - self.year0) * self.year_px

    def strip_paste_x(self, year):
        """Frame x where the strip image's left edge goes, so that
        `year` sits exactly under the fixed triangle at tri_x."""
        if getattr(self, "dynamic_scale", False) \
                and self._seg_keys is not None:
            return int(self.tri_x - self._year_offset(year)
                       - self.strip_pad)
        return int(self.tri_x - (year - self.year0) * self.year_px
                   - self.strip_pad)

    def _strip_width(self):
        """Full strip image width (px), including both pads."""
        if getattr(self, "dynamic_scale", False) \
                and self._strip_total_px is not None:
            return self.strip_pad * 2 + self._strip_total_px
        return (self.strip_pad * 2
                + (self.year1 + 1 - self.year0) * self.year_px)

    def _draw_axis_ticks_and_labels(self, d, cfg):
        """Axis line, ticks and year labels on the timeline strip.

        2026-11-30 (user 10:35, corrected — supersedes the earlier
        'division points at single-country moments' idea): scale-change
        division points are anchored on ticks. Every segment boundary
        year gets a tick (it is the last tick of the previous scale)
        and a year label; ticks after it use the new scale. Ticks are
        >= 20px apart and every scale segment is >= 20px long (see
        _build_dynamic_scale), so no two adjacent ticks ever straddle
        different scales — the viewer can tell the scale differs
        before/after a division point.
        2026-11-30 (user 13:04): axis style follows the reference
        screenshot (white short ticks, white sans year labels with
        dark outline). ONLY division-point ticks are drawn — every
        regular tick without a year is removed — and only
        division-point years are labelled, in white F_AXIS (28px),
        on the main row at AXIS_Y + 42. Regular 20-year labels are
        gone too: a tick always carries its year now.
        """
        d.line([(self.strip_x(self.year0), AXIS_Y),
                (self.strip_x(self.year1 + 1), AXIS_Y)],
               fill=(255, 255, 255, 220), width=4)
        # Container sovereigns (no band, no map territory) are
        # marked by a prominent vertical line on the timeline strip
        # at their founding and fall years (config
        # "timeline_vertical_markers"). The line spans the whole band
        # area (TY0..AXIS_Y+10) so it is unmistakable; it is drawn on
        # the strip, so it slides with the timeline and sits under
        # the triangle during those segments. White, 5px — same
        # family as the axis/ticks; prominence comes from the height
        # and width, not a different colour.
        for _my in cfg.get("timeline_vertical_markers", []):
            _mx = self.strip_x(_my)
            d.line([(_mx, TY0), (_mx, AXIS_Y + 10)],
                   fill=(255, 255, 255, 255), width=5)
        # --- division points (segment boundaries) ONLY: every one
        # gets a tick + a white year label. Boundaries are >= 200px
        # apart in practice (segment floor in _build_dynamic_scale),
        # so labels (max ~178px at F_AXIS) never overlap; the
        # occupied-guard below is a safety net only.
        bkeys = []
        if cfg.get("segments"):
            bkeys = [s["start"] for s in cfg["segments"]] \
                + [cfg["segments"][-1]["end"]]
        bset = {b for b in bkeys if b != 0}
        for by in sorted(bset):
            bx = self.strip_x(by)
            d.line([(bx, AXIS_Y - 10), (bx, AXIS_Y + 10)],
                   fill=(255, 255, 255, 220), width=4)
        # --- labels, all on the main row at AXIS_Y + 42, white
        # F_AXIS (28px) with dark outline — reference-screenshot
        # style. Boundary years only; no regular 20-year labels.
        occupied = []  # (left, right) intervals on the strip
        for by in sorted(bset):
            bx = self.strip_x(by)
            blabel = _fmt_year_label(by)
            btw = d.textlength(blabel, font=F_AXIS)
            left, right = bx - btw / 2, bx + btw / 2
            if any(left < r + 8 and right > l - 8 for l, r in occupied):
                continue
            text_with_outline(d, left, AXIS_Y + 42, blabel, F_AXIS)
            occupied.append((left, right))

    def _precompute_timeline_strip_dynamic(self):
        """v7 dynamic proportional stack, v8 ordering + labelling,
        v11 EQUAL heights. The alive IMPORTANT states' bands stack
        vertically to fill the ENTIRE timeline height (TY0-TY1,
        120px) at every moment — zero empty space. v11: each band's
        height is EQUAL (120px / n, n = number alive) — area is
        still shown on the MAP (actual territory sizes); the
        timeline shows which states exist and when. This replaces
        the v6/v7 sqrt(map area) rule, which made a newly-founded
        small state (e.g. 北魏 at 386) a thin sliver for its whole
        lifetime (user 2026-11-29). The stack re-adjusts (step
        change) at each important state's birth/death year: bands
        resize, but the stacking order NEVER changes: v8 orders by
        centroid latitude (north on top, south on bottom), each
        state's latitude computed ONCE from its founding-year
        territory's area-weighted centroid, so no band ever jumps
        over another (吴 stays below 西晋; a successor like 西晋
        lands in the same geographic slot 魏 occupied). A state's
        band still spans exactly [birth, death] and never changes
        colour. Only the important states (those in cfg['lanes'])
        get bands; small states are map-only. Stack intervals are
        the important states' birth/death years (not every control
        change), so intervals stay long enough for labels. v8:
        EVERY piece of a split band is labelled with the state's
        name (full label with years in the widest piece), so two
        same-coloured pieces are never mistaken for two different
        states."""
        import math
        cfg = self.cfg
        # important states from lanes: {state: (start, end, label)}
        imp = {}
        for lane in cfg["lanes"]:
            for s, e, state, label in lane:
                if state not in imp:
                    imp[state] = (s, e, label)
                else:
                    os_, oe, ol = imp[state]
                    imp[state] = (min(os_, s), max(oe, e), ol or label)
        # v8: stable geographic ordering — north on top, south on
        # bottom. Each important state's latitude is its
        # founding-year territory's area-weighted centroid latitude,
        # computed ONCE, so the relative order of any two states
        # never changes and no band ever jumps over another.
        lat = {}
        for st, (s, e, _lab) in imp.items():
            regs = [r for r in cfg["regions"]
                    if self.controller(r, s) == st]
            if regs:
                lat[st] = unary_union(
                    [self.territories[r] for r in regs]).centroid.y
            else:
                lat[st] = 0.0
        print("  v8 stack latitudes (north on top):",
              {st: round(v, 1) for st, v in
               sorted(lat.items(), key=lambda kv: -kv[1])})
        # stack intervals: important birth/death years, clipped
        crit = {self.year0, self.year1 + 1}
        for s, e, _ in imp.values():
            crit.add(max(s, self.year0))
            crit.add(min(e, self.year1 + 1))
        bounds = sorted(c for c in crit if self.year0 <= c <= self.year1 + 1)
        strip_w = self._strip_width()
        layer = Image.new("RGBA", (strip_w, H), (0, 0, 0, 0))
        shadow = Image.new("RGBA", (strip_w, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rectangle([self.strip_x(self.year0) + 8, TY0 + DEPTH + 10,
                      self.strip_x(self.year1 + 1) + 8,
                      TY1 + DEPTH + 10],
                     fill=(0, 0, 0, 140))
        shadow = shadow.filter(ImageFilter.GaussianBlur(8))
        layer = Image.alpha_composite(layer, shadow)
        d = ImageDraw.Draw(layer, "RGBA")
        MIN_H = 14
        TOTAL_H = TY1 - TY0
        rects = []          # (state, x0, x1, y0, y1)
        for i in range(len(bounds) - 1):
            y0y, y1y = bounds[i], bounds[i + 1]
            alive = [(st, imp[st]) for st in imp
                     if imp[st][0] <= y0y < imp[st][1]]
            if not alive:
                continue
            # v8: geographic order (north on top) — fixed per state,
            # so a band never jumps over another at an event.
            alive.sort(key=lambda kv: (-lat[kv[0]], kv[0]))
            # v11: EQUAL heights (120/n). The old sqrt(area) weights
            # are gone: area lives on the map, the timeline only
            # shows which states exist and when.
            weights = {st: 1.0 for st, _ in alive}
            wsum = float(len(alive))
            n = len(alive)
            min_h = MIN_H
            if n * min_h > TOTAL_H:
                min_h = TOTAL_H // n
            remaining = TOTAL_H - n * min_h
            raw = [min_h + remaining * (weights[st] / wsum)
                   for st, _ in alive]
            base = [int(math.floor(h)) for h in raw]
            leftover = TOTAL_H - sum(base)
            order = sorted(range(n), key=lambda k: -(raw[k] - base[k]))
            for k in order[:leftover]:
                base[k] += 1
            y = TY0
            x0 = self.strip_x(y0y)
            x1 = self.strip_x(y1y)
            for idx, (st, _) in enumerate(alive):
                h = base[idx]
                y1b = y + h
                rects.append((st, x0, x1, y, y1b))
                y = y1b
        for st, x0, x1, y0b, y1b in rects:
            d.rectangle([x0, y0b, x1, y1b], fill=self.colors[st] + (255,))
        # v21 (RULES.md §3): the full label ("name + years") is
        # centred on the state's WHOLE band — centre year
        # cy = (s + e) / 2 — NOT on the widest piece (the v20 bug:
        # 魏's label sat at year 246, its widest piece's centre,
        # instead of 242.5, the whole band's centre; 前秦 was off
        # by 12 years). It is drawn in the piece containing cy, at
        # that piece's vertical centre, sized by that piece. The
        # other pieces get just the bare name, centred on
        # themselves; a bare name whose box would intersect the
        # full label is skipped. A state whose full label does not
        # fit its centre piece even at 12px, or cannot be kept on
        # the band at any y, gets the bare name there instead (no
        # full label) — the shrink-and-retry loop below drops the
        # font 1px at a time before giving up.
        by_state = {}
        for st, x0, x1, y0b, y1b in rects:
            by_state.setdefault(st, []).append((x0, x1, y0b, y1b))
        for st, (s, e, lab) in imp.items():
            if not lab or st not in by_state:
                continue
            pieces = by_state[st]
            cy = (s + e) / 2.0
            cx = self.strip_x(cy)
            centre = None
            for p in pieces:
                if p[0] <= cx < p[1]:
                    centre = p
                    break
            if centre is None:
                # cy on the band's very end (degenerate); use the
                # last piece and centre on it.
                centre = pieces[-1]
                cx = (centre[0] + centre[1]) / 2.0
            cx0, cx1, cy0, cy1 = centre
            ch = cy1 - cy0
            cw = cx1 - cx0
            # Full label, sized by the centre piece (pure white, no
            # outline). Shrink 1px at a time if no y keeps it on
            # the band across its whole span; below 12px, bare name.
            f, tw = _band_label_font(d, lab, cw, ch)
            full_box = None
            while f is not None:
                lx = cx - tw / 2.0
                # v22 (RULES.md §3): centre the VISIBLE ink on the
                # centre piece's vertical centre, not the EM box.
                ly = _ink_draw_y(d, lab, f, cy0 + ch / 2)
                ly = _full_label_y(pieces, lx, lx + tw, f.size, ly)
                if ly is not None:
                    d.text((lx, ly), lab, font=f,
                           fill=(255, 255, 255, 255))
                    full_box = (lx, ly, lx + tw, ly + f.size)
                    self._label_placements.append(
                        (st, "full", lab, lx, ly, tw, f.size,
                         self.strip_x(s), self.strip_x(e), cx))
                    break
                if f.size <= 12:
                    break
                f = label_font(f.size - 1)
                tw = d.textlength(lab, font=f)
            if full_box is None:
                # The full label could not be centred on the whole
                # band (too narrow a centre piece, or no y keeps it
                # on the band): this state has no full label.
                self._label_placements.append(
                    (st, "nofull", lab, None, None, None, None,
                     self.strip_x(s), self.strip_x(e), cx))
            # Bare names on every piece that does not carry the full
            # label; the centre piece gets one only when the full
            # label did not fit there.
            for (x0, x1, y0b, y1b) in pieces:
                if (x0, x1, y0b, y1b) == centre and full_box is not None:
                    continue
                h = y1b - y0b
                w = x1 - x0
                f2, tw2 = _band_label_font(d, st, w, h)
                if f2 is None:
                    continue
                lx2 = (x0 + x1 - tw2) / 2
                # v22 (RULES.md §3): centre the VISIBLE ink on the
                # piece's vertical centre, not the EM box.
                ly2 = _ink_draw_y(d, st, f2, y0b + h / 2)
                # Skip a bare name that would collide with the full
                # label (they can overlap when the full label spills
                # past its centre piece).
                if full_box is not None:
                    bx0, by0, bx1, by1 = full_box
                    if (lx2 < bx1 + 2 and bx0 - 2 < lx2 + tw2
                            and ly2 < by1 + 2 and by0 - 2 < ly2 + f2.size):
                        self._label_placements.append(
                            (st, "bare-suppressed", st, lx2, ly2, tw2,
                             f2.size, self.strip_x(s), self.strip_x(e),
                             cx))
                        continue
                d.text((lx2, ly2), st, font=f2,
                       fill=(255, 255, 255, 255))
                self._label_placements.append(
                    (st, "bare", st, lx2, ly2, tw2, f2.size,
                     self.strip_x(s), self.strip_x(e), cx))
        # Axis, ticks and labels: see _draw_axis_ticks_and_labels
        # (2026-11-30: division points anchored on ticks, boundary
        # years on the main label row; bottom gold row removed).
        self._draw_axis_ticks_and_labels(d, cfg)
        self.timeline_strip = layer
        self.strip_w = strip_w

    def _precompute_timeline_strip(self):
        """v3: the whole timeline (bands + front face + axis + ticks +
        axis year labels) rendered ONCE into a strip image, in strip
        coordinates. The strip is (year_end+1 - year_start) * year_px
        wide plus padding on both sides (so the end year labels are
        not clipped). The title is NOT in the strip — it stays fixed
        and is drawn per frame. Lane labels are deduplicated exactly
        as in v2 (each state + years once, topmost lane)."""
        if self.cfg.get("dynamic_timeline_stack"):
            self._precompute_timeline_strip_dynamic()
            return
        cfg = self.cfg
        lane_h = (TY1 - TY0) // len(cfg["lanes"])
        strip_w = self._strip_width()
        layer = Image.new("RGBA", (strip_w, H), (0, 0, 0, 0))
        shadow = Image.new("RGBA", (strip_w, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rectangle([self.strip_x(self.year0) + 8, TY0 + DEPTH + 10,
                      self.strip_x(self.year1 + 1) + 8,
                      TY1 + DEPTH + 10],
                     fill=(0, 0, 0, 140))
        shadow = shadow.filter(ImageFilter.GaussianBlur(8))
        layer = Image.alpha_composite(layer, shadow)
        d = ImageDraw.Draw(layer, "RGBA")
        # Bands are drawn first, labels second (two passes): when
        # several states share a lane and overlap in time, a later
        # segment's band would otherwise paint over an earlier
        # segment's label. Drawing all labels on top keeps them
        # readable. (For non-overlapping lanes this is identical to
        # the old inline drawing.)
        seen_labels = set()
        pending_labels = []
        for lane, segs in enumerate(cfg["lanes"]):
            y0 = TY0 + lane * lane_h
            y1 = y0 + lane_h
            for s, e, state, label in segs:
                x0 = self.strip_x(s)
                x1 = self.strip_x(e)
                d.rectangle([x0, y0, x1, y1], fill=self.colors[state] + (255,))
                if label:
                    key = (state, s, e, label)
                    if key in seen_labels:
                        continue
                    seen_labels.add(key)
                    # v19 (RULES.md §3): label size is set at draw
                    # time from the piece's area (see below); only
                    # pieces wide enough for the name at 12px are
                    # queued (the helper re-checks at the real size).
                    tw = d.textlength(label, font=label_font(12))
                    if x1 - x0 >= tw + 8:
                        pending_labels.append((x0, x1, y0, lane_h, label))
        # v19 (RULES.md §3): band labels are plain PURE WHITE text,
        # sized by the piece's area via _band_label_font — no outline,
        # no playhead-line breaks (the white line crosses the text as
        # before; the v18 outline + break logic is REVERTED).
        for x0, x1, y0, lane_h, label in pending_labels:
            f, tw = _band_label_font(d, label, x1 - x0, lane_h)
            if f is None:
                continue
            lx = (x0 + x1 - tw) / 2
            # v22 (RULES.md §3): centre the VISIBLE ink on the
            # piece's vertical centre, not the EM box.
            ly = _ink_draw_y(d, label, f, y0 + lane_h / 2)
            d.text((lx, ly), label, font=f, fill=(255, 255, 255, 255))
        # Axis, ticks and labels: see _draw_axis_ticks_and_labels
        # (2026-11-30: division points anchored on ticks, boundary
        # years on the main label row; bottom gold row removed).
        self._draw_axis_ticks_and_labels(d, cfg)
        self.timeline_strip = layer
        self.strip_w = strip_w

    def _compute_intervals(self):
        """Boundary years from the control map; the map only changes at
        these years, so one cached map per interval [b_i, b_{i+1})."""
        bounds = {self.year0, self.year1 + 1}
        for region, segs in self.cfg["control"].items():
            for s, e, _ in segs:
                bounds.add(s)
                bounds.add(e)
        self.bounds = sorted(b for b in bounds if self.year0 <= b <= self.year1 + 1)
        print(f"  map intervals: {len(self.bounds) - 1} "
              f"({self.bounds})")

    def _interval_start(self, year):
        start = self.year0
        for b in self.bounds:
            if b <= year:
                start = b
            else:
                break
        return start

    # ---------- per-year state ----------
    def year_to_x(self, year):
        return TX0 + (year - self.year0) / (self.year1 - self.year0) * (TX1 - TX0)

    def controller(self, region, year):
        """Which state controls `region` in `year` (half-open [start, end))."""
        for s, e, state in self.cfg["control"][region]:
            if s <= year < e:
                return state
        return None

    def _state_area_at(self, state, year):
        """Map area (deg^2) of `state` in `year`: union of the regions
        it controls then. Cached. This is the area the map actually
        draws, so the timeline proportions match the map."""
        key = (state, year)
        if key in self._area_cache:
            return self._area_cache[key]
        regions = [r for r in self.cfg["regions"]
                   if self.controller(r, year) == state]
        if not regions:
            area = 0.0
        else:
            area = unary_union(
                [self.territories[r] for r in regions]).area
        self._area_cache[key] = area
        return area

    def _get_vis_data(self, year, hl):
        """v23: (by_state, vis_geoms, vis_masks, key_fill, clipped)
        for the control interval containing `year` and highlight set
        `hl` (None or frozenset — callers normalise). Shared by the
        map render (borders) and the label placement, so a transition
        frame does not compute the visible territories three times
        (old map, new map, current labels). LRU-bounded to 3
        entries: rendering only ever needs the previous, old and new
        intervals. `_visible_state_data` depends on `year` only
        through `controller` (interval-scoped), so computing it at
        the interval start is equivalent to any year in it."""
        istart = self._interval_start(year)
        key = (istart, hl)
        if key in self._vis_cache:
            self._vis_cache.move_to_end(key)
            return self._vis_cache[key]
        by_state = {}
        for region in self.cfg["regions"]:
            state = self.controller(region, istart)
            if state is None:
                continue
            by_state.setdefault(state, []).append(region)
        # Container sovereigns (a dynasty that sits above several
        # parallel states as their common sovereign, rather than
        # competing as one state among others) are not drawn on the
        # map at all: no fill, no border, no label. Their founding
        # and fall are marked only by vertical lines on the timeline
        # strip, with the introduction and ruler table. List them in
        # config "map_excluded_states". Dropping them here removes
        # them from borders, labels and the visibility computation in
        # one place; the territory they controlled shows bare terrain
        # for their span.
        for _excluded in self.cfg.get("map_excluded_states", []):
            by_state.pop(_excluded, None)
        vis = self._visible_state_data(istart, by_state)
        out = (by_state,) + vis
        self._vis_cache[key] = out
        while len(self._vis_cache) > self._vis_cache_max:
            self._vis_cache.popitem(last=False)
        return out

    def _get_placed_labels(self, year, hl, event_lines=None):
        """v23: cached label draw commands for the control interval
        containing `year` and highlight set `hl` (see
        _draw_map_labels_v14, which now only PLACES labels and
        returns commands instead of drawing). Placement is expensive
        (polylabel + shapely fit checks per state); replaying the
        commands per frame is cheap, and — the point of the split —
        the commands always describe the CURRENT interval, so a
        transition blend never shows a state's label twice.
        v25: event_lines (the gold event text) is part of the cache
        key, because the event-text exclusion zone is computed from
        it — the same interval + highlight set with a different
        event text must not reuse placements made under another
        text's zone."""
        istart = self._interval_start(year)
        key = (istart, hl,
               tuple(event_lines) if event_lines else None)
        if key in self._label_place_cache:
            self._label_place_cache.move_to_end(key)
            return self._label_place_cache[key]
        by_state, vis_geoms, vis_masks, key_fill, _clipped = \
            self._get_vis_data(year, hl)
        # `d` is used only for measuring (textlength); nothing is
        # drawn onto this scratch image.
        d = ImageDraw.Draw(Image.new("RGBA", (W, H), (0, 0, 0, 0)))
        cmds = self._draw_map_labels_v14(
            d, by_state, key, hl, (vis_geoms, vis_masks, key_fill),
            event_lines=event_lines)
        self._label_place_cache[key] = cmds
        while len(self._label_place_cache) > self._label_place_cache_max:
            self._label_place_cache.popitem(last=False)
        return cmds

    def _draw_placed_labels(self, d, cmds):
        """v23: replay label draw commands (from _get_placed_labels)
        onto `d`, in recorded order. The draws are exactly the ones
        _draw_map_labels_v14 used to make directly, so a frame whose
        labels come from here is pixel-identical to one whose labels
        were baked into the map — only the WHEN changes (current
        interval's labels, drawn once, on top of the blended fills)."""
        for cmd in cmds:
            if cmd[0] == "text":
                _, x, y, state, size, dim = cmd
                ff = label_font(size)
                tw = d.textlength(state, font=ff)
                _draw_label_text(d, x, y, state, ff, tw, dim=dim)
            elif cmd[0] == "line":
                _, ex, ey, ax, ay, is_hl = cmd
                if is_hl:
                    line_fill = (255, 255, 255, 220)
                else:
                    line_fill = (175, 175, 175, 150)
                d.line([(ex, ey), (ax, ay)], fill=line_fill, width=2)
            elif cmd[0] == "dot":
                _, ax, ay, is_hl = cmd
                dot_fill = (255, 255, 255, 230) if is_hl \
                    else (175, 175, 175, 160)
                d.ellipse([ax - 3, ay - 3, ax + 3, ay + 3],
                          fill=dot_fill)

    def _render_map(self, year, highlight_states=None, labels=True):
        """Base + polygons + borders for one year (+ state labels
        when labels=True). Cached per (control interval, highlight
        set, labels) — the map only changes at control-interval
        boundaries and at highlight changes (one per segment).
        v23: the engine's own caller (_render_map_blended) passes
        labels=False and draws the CURRENT interval's labels once,
        on top of the blended fills — baking them into the two
        blended maps showed a state's label twice across a boundary
        (e.g. 三皇五帝 ghosting over 夏朝 at -2070). labels=True
        keeps the old behaviour for direct callers (legacy audit
        scripts), drawing the same labels from the cached
        placements. v19 (RULES.md §7): the highlighted
        state(s) get an opaque fill (fully saturated, so the map
        colour matches the timeline band exactly) plus a bright
        border. Every OTHER KEY state is filled with its OWN colour
        at a DIMMED alpha (cfg dim_fill_alpha, 150 in v18/v19) — the
        whole key-state landscape stays visible, just clearly dimmer
        than the highlighted state(s). NON-KEY states get NO fill and
        NO border at all (v31, user 2026-11-30: map-only states are
        name only — no white blocks; the dense white borders of
        dozens of tiny states read as solid white patches, so their
        outlines are dropped and the bare terrain shows through);
        they are labelled, not coloured.
        Labels stay dimmed for non-highlighted states, in three
        sizes (highlighted largest, key medium, non-key smallest).
        highlight_states=None (legacy v1 sweep frames, no event)
        means "no highlight info": every KEY state is filled opaque,
        as in v16. Returns the CACHED image — callers must copy
        before drawing on it (render_frame does)."""
        if highlight_states is None:
            hl = None
        else:
            hl = frozenset(highlight_states)
        key = (self._interval_start(year), hl, labels)
        if key in self._map_cache:
            self._map_cache.move_to_end(key)
            return self._map_cache[key]
        img = self.base.copy()
        dim_alpha = self.cfg.get("dim_fill_alpha", 210)
        # v19: fills are drawn on a SEPARATE layer and composited with
        # alpha_composite — ImageDraw on RGBA REPLACES pixels instead
        # of blending, so a semi-transparent fill drawn directly on
        # the base comes out fully opaque (verified by pixel probe:
        # v18's dim_fill_alpha had NO visible effect — the map showed
        # the exact config colours). The layer makes the dimming real:
        # highlighted states opaque, other KEY states muted by the
        # terrain showing through.
        fill_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        fd = ImageDraw.Draw(fill_layer, "RGBA")
        for region in self.cfg["regions"]:
            state = self.controller(region, year)
            if state is None or state not in self.key_states:
                # v19: non-key states get NO fill — name only on the
                # map (RULES.md §7); their territory stays bare
                # terrain (borders + labels are drawn below).
                continue
            # v19: highlighted = opaque; every other KEY state = its
            # own colour at dim_fill_alpha (semi-transparent over
            # the terrain, so it reads as muted but still coloured).
            a = 255 if (hl is None or state in hl) else dim_alpha
            fill = self.colors[state] + (a,)
            for ext, ints in self.pixel_polys[region]:
                fd.polygon(ext, fill=fill)
                # v22: erase the holes (a carved-out state inside
                # this territory) back to transparent, so the bare
                # terrain shows through instead of this fill.
                for ring in ints:
                    fd.polygon(ring, fill=(0, 0, 0, 0))
        img = Image.alpha_composite(img, fill_layer)
        # borders per STATE (union of its regions): no internal borders
        # inside a unified state
        # v23 (RULES.md §8): visible territories (topmost wins) — a
        # state's border follows its VISIBLE fill, never a neighbour's.
        # Shared with the label placement (see _get_vis_data).
        by_state, vis_geoms, vis_masks, key_fill, clipped = \
            self._get_vis_data(year, hl)

        def _state_border(state, regions, bright=False):
            if state not in clipped or state not in vis_masks:
                return self._border_layer(regions, bright)
            pil = Image.fromarray(
                (vis_masks[state].astype(np.uint8)) * 255)
            return self._border_layer_from_mask(pil, bright)

        # v31 (user 2026-11-30): borders are KEY states only.
        # Map-only states get no white outline — in dense areas
        # (e.g. the Spring and Autumn central plain) dozens of
        # tiny states' white outlines merge into solid white
        # blocks; dropping them leaves bare terrain + name only.
        if hl is None:
            for state, regions in by_state.items():
                if state not in self.key_states:
                    continue
                img = Image.alpha_composite(
                    img, _state_border(state, regions))
        else:
            # thin borders first, bright highlighted borders last so
            # the bright border is never covered by a thin one
            for state, regions in by_state.items():
                if state not in hl:
                    if state not in self.key_states:
                        continue
                    img = Image.alpha_composite(
                        img, _state_border(state, regions))
            for state, regions in by_state.items():
                if state in hl:
                    if state not in self.key_states:
                        continue
                    img = Image.alpha_composite(
                        img, _state_border(state, regions, bright=True))
        if labels:
            # v23: labels come from the cached placements for this
            # interval (see _get_placed_labels) — the same draws the
            # old code made directly, so a labels=True map is
            # pixel-identical to the old baked-in map.
            d = ImageDraw.Draw(img, "RGBA")
            if self.cfg.get("map_labels_v14"):
                self._draw_placed_labels(
                    d, self._get_placed_labels(year, hl))
            else:
                self._draw_map_labels_v7(d, by_state)
        self._map_cache[key] = img
        while len(self._map_cache) > self._map_cache_max:
            self._map_cache.popitem(last=False)
        return img

    def _draw_map_labels_v7(self, d, by_state):
        """v7 no-overlap labels: place largest states first; a label is
        drawn only if its box (with a 4px margin) does not overlap
        any label already placed. In a crowded area (e.g. the
        northwest at 420) this keeps only the largest 2-3 labels
        and drops the rest instead of overlapping them. Font size
        still scales with the state's on-screen width (largest size
        whose text fits); if even 24px does not fit, or every size
        overlaps, the state gets no map label (colour only)."""
        cands = []
        for state, regions in by_state.items():
            union = unary_union([self.territories[r] for r in regions])
            cands.append((union.area, state, union))
        cands.sort(key=lambda t: -t[0])
        placed = []     # (x0, y0, x1, y1) label boxes already drawn
        for _, state, union in cands:
            pt = union.representative_point()
            x, y = proj(pt.x, pt.y)
            minx, miny, maxx, maxy = union.bounds
            w_px = (maxx - minx) / (CLON1 - CLON0) * CW * SCALE
            f = None
            tw = None
            for size in (84, 60, 42, 30, 24):
                ff = label_font(size)
                t = d.textlength(state, font=ff)
                if t <= w_px * 0.92:
                    box = (x - t / 2 - 4, y - size / 2 - 4,
                           x + t / 2 + 4, y + size / 2 + 4)
                    if not any(bx0 < box[2] and box[0] < bx1
                               and by0 < box[3] and box[1] < by1
                               for bx0, by0, bx1, by1 in placed):
                        f, tw = ff, t
                        placed.append(box)
                        break
            if f is None:
                continue
            _draw_label_text(d, x, y, state, f, tw)

    def _label_centre(self, union):
        """v14: visual centre of a state's territory = centre of the
        largest inscribed circle of its LARGEST component polygon
        (polylabel). representative_point() can sit on an edge or in
        the gap between disconnected pieces (e.g. 魏 + 辽东）; this
        is guaranteed inside the main body and maximally clear of
        the borders. Returns (lon, lat, radius_deg)."""
        from shapely.geometry import Point as _Pt
        # v25 fix: a None/empty/invalid union (a state with no drawable
        # territory this year) must not crash the render. Fall back to
        # the centroid so the caller still gets a point; _fits() will
        # reject it if it is off-frame, and the state simply goes
        # unlabelled for that year instead of killing the whole film.
        if union is None or getattr(union, "is_empty", True):
            return 0.0, 0.0, 0.0
        try:
            geoms = (list(union.geoms)
                     if union.geom_type == "MultiPolygon" else [union])
        except Exception:
            return 0.0, 0.0, 0.0
        geoms = [g for g in geoms
                 if g is not None and not g.is_empty
                 and getattr(g, "area", 0) > 0
                 and getattr(g, "boundary", None) is not None]
        if not geoms:
            try:
                c = union.centroid
                return float(c.x), float(c.y), 0.0
            except Exception:
                return 0.0, 0.0, 0.0
        poly = max(geoms, key=lambda p: p.area)
        minx, miny, maxx, maxy = poly.bounds
        pt = poly.representative_point()
        cx, cy, best_r = pt.x, pt.y, 0.0
        cell = max(maxx - minx, maxy - miny) / 10.0 or 0.1
        for _ in range(2):
            for i in range(-5, 6):
                for j in range(-5, 6):
                    p = _Pt(cx + i * cell, cy + j * cell)
                    if not poly.covers(p):
                        continue
                    r = poly.boundary.distance(p)
                    if r > best_r:
                        best_r, cx, cy = r, p.x, p.y
            cell /= 4.0
        return cx, cy, best_r

    def _alt_centres(self, union, px, py, n=10):
        """v14: alternative in-state label centres for a state whose
        polylabel centre is unusable — e.g. its label would cover a
        neighbouring small state's anchor (label centre), burying
        that state so no leader line can reach it (后秦@390 covers
        宕昌/后仇池）. Grid-sample points inside the LARGEST
        component, scored by inscribed radius (distance to the
        boundary) then by closeness to the polylabel centre; return
        up to n pixel coords, best first, excluding the polylabel
        centre itself. Small bboxes return [] (no room to move).
        v25: n raised 6 -> 10 — a wide diagonal state (大蒙古国
        @1206) can need a centre well south of the polylabel, past
        the first six radius-ranked candidates, to clear the
        event-text zone and still sit inside its own shape."""
        from shapely.geometry import Point as _Pt
        # v25 fix (same as _label_centre): a None/empty/invalid union
        # must not crash the render; return no alternatives instead.
        if union is None or getattr(union, "is_empty", True):
            return []
        try:
            geoms = (list(union.geoms)
                     if union.geom_type == "MultiPolygon" else [union])
        except Exception:
            return []
        geoms = [g for g in geoms
                 if g is not None and not g.is_empty
                 and getattr(g, "area", 0) > 0
                 and getattr(g, "boundary", None) is not None]
        if not geoms:
            return []
        poly = max(geoms, key=lambda p: p.area)
        minx, miny, maxx, maxy = poly.bounds
        bx0, by0 = proj(minx, maxy)
        bx1, by1 = proj(maxx, miny)
        if bx1 - bx0 < 150 or by1 - by0 < 100:
            return []
        step = 50
        out = []
        yy = by0 + step / 2
        while yy < by1:
            xx = bx0 + step / 2
            while xx < bx1:
                if (xx - px) ** 2 + (yy - py) ** 2 >= 100:
                    lo, la = _px_to_lonlat(xx, yy)
                    p = _Pt(lo, la)
                    if poly.covers(p):
                        r = poly.boundary.distance(p)
                        out.append((r, -((xx - px) ** 2
                                         + (yy - py) ** 2), xx, yy))
                xx += step
            yy += step
        out.sort(reverse=True)
        return [(xx, yy) for _, _, xx, yy in out[:n]]

    def _draw_map_labels_v14(self, d, by_state, key, highlight_states=None,
                             vis_data=None, event_lines=None):
        """v14 map labels (user 2026-11-29): every state's name sits
        at the CENTRE of its territory (polylabel), at a size that
        fits INSIDE the shape (not just inside its bounding box,
        and at most ~75% of the bbox width / ~55% of the bbox
        height, so a label never dominates its state). A state too
        small to fit even the 24px label inside gets its name
        OUTSIDE, joined to the state by a thin leader line to the
        nearest free spot. Labels never overlap (largest states
        first); leader lines never cross another label or the fixed
        overlays (ruler panel / event text / title / current-year
        label). Records a per-interval report in
        self._label_reports[key]: {"in": [(state, size)],
        "leader": [(state, size)], "none": [state]}.
        v23: this function only PLACES labels — it returns the draw
        commands (("text", x, y, state, size, dim), ("line", ...),
        ("dot", ...)) instead of drawing them, and `d` is used only
        for measuring (textlength). _draw_placed_labels executes
        them. The split is the ghost-label fix: the map no longer
        bakes labels in, so _render_map_blended can draw the
        CURRENT interval's labels once, on top of the blended fills
        (see _render_map_blended).
        v19 (RULES.md §7): three label tiers. highlight_states is
        None (legacy: no state is highlighted) or a frozenset of the
        highlighted state(s). Highlighted states claim label spots
        FIRST and get the LARGEST labels — in-state 84/60/42 (a
        highlighted state too small for 42 in-state gets a
        leader-line label instead, so its name is never smaller than
        a key state's), leader-line 42/30/24/18, bright white. KEY
        states that are not highlighted get MEDIUM labels (in-state
        42/30, leader-line 24/18, dimmed grey). NON-KEY states get
        the SMALLEST labels (in-state 24, leader-line 18, dimmed
        grey) — name only on the map, no fill colour. Within each
        tier, largest states first. Non-highlighted labels are dimmed
        grey so a name cannot pull the eye away from the highlighted
        state(s)."""
        from shapely.geometry import Point as _Pt
        # Fixed per-frame overlays the map is cached WITHOUT: a
        # leader-line label must not sit under one (it would be
        # covered when the frame is composited).
        # v25: the gold event-text zone is dynamic when the caller
        # passes the event lines (see _event_text_zone) — the old
        # fixed (600,40,1320,200) blocked labels for short texts.
        # Without event_lines (legacy callers) keep the fixed zone.
        _ev_zone = (_event_text_zone(d, event_lines)
                    if event_lines else (600, 40, 1320, 200))
        zones = [(1360, 190, 1890, 690),    # ruler panel (full-video:
                 # tall panels reach y~666; the old 490 cap already
                 # let the trial's 北魏 panel spill past it; the
                 # 3-column panels can start as far left as x~1381
                 # when their rows are wide — 明's are all ~166px —
                 # and a 4-column >30-row panel (20px, never
                 # smaller) would start ~1360, so the zone starts
                 # there; any wider future panel needs it re-derived)
                 _ev_zone,                   # gold event text
                 (1240, 730, 1912, 800),    # title
                 (1490, 680, 1912, 740)]    # current-year label
                 # (v18: bottom-right above the title)
        vis_geoms, vis_masks, key_fill = (
            vis_data if vis_data is not None else (None, None, None))
        cands = []
        has_vis = {}    # v23: does the state have any VISIBLE
        # territory (after topmost-wins clipping)? A state with none
        # is fully covered by a state drawn after it — it may still
        # get a leader label, but never an in-state label, which
        # would sit on the covering state's fill (e.g. 后金@1636,
        # fully covered by 清）. vis_geoms None = legacy path with
        # no visibility info: treat as visible.
        for state, regions in by_state.items():
            # v22 (RULES.md §8): label anchors sit on the state's
            # VISIBLE territory (after topmost-wins clipping), never
            # on a neighbour's fill.
            if vis_geoms is not None and state in vis_geoms:
                union = vis_geoms[state]
                has_vis[state] = True
            else:
                union = unary_union([self.territories[r] for r in regions])
                has_vis[state] = vis_geoms is None
            cands.append((union.area, state, union))
        # v19 (RULES.md §7): three label tiers — highlighted states
        # claim label spots FIRST (they are the focus), then KEY
        # states, then non-key states; within each tier, largest
        # first.
        hl = highlight_states

        def _tier(state):
            if hl is not None and state in hl:
                return 0
            if state in self.key_states:
                return 1
            return 2

        cands.sort(key=lambda t: (_tier(t[1]), -t[0]))
        placed = []     # (x0, y0, x1, y1) label boxes already drawn
        report = {"in": [], "leader": [], "none": []}
        cmds = []       # v23: draw commands, executed later by
        # _draw_placed_labels (see the docstring above)
        # pass 1: in-state labels, largest first. The SIZE is set by
        # the polylabel centre (the visual centre) — alternative
        # centres are used ONLY to relocate a label that would
        # otherwise cover a neighbouring small state's anchor, never
        # to inflate the size (a fat lobe elsewhere must not make a
        # state claim a bigger label than its centre justifies —
        # 吐谷浑@84 in the first alt-centre build was far too big).
        anchors = {}
        for _, s2, u2 in cands:
            lo2, la2, _r2 = self._label_centre(u2)
            anchors[s2] = proj(lo2, la2)

        def _fits(state, union, cx, cy, size, ff, tw, w_px, h_px,
                  check_anchor):
            """True when a label of `size` centred at (cx, cy) may be
            placed: caps, in-frame, no overlap with placed labels,
            inside the shape (>= 7 of 8 sample points), and (when
            check_anchor) not covering another drawn state's anchor."""
            if tw > 0.75 * w_px or size > 0.55 * h_px:
                return False
            # v22 (RULES.md §3): the collision box is the VISIBLE
            # ink box (centred on cy, which is now the ink centre),
            # not the EM box.
            box = _ink_box(d, state, ff, cx, cy, tw)
            if box[0] < 0 or box[1] < 0 or box[2] > W or box[3] > 826:
                return False
            if any(_rects_overlap(box, p, 4) for p in placed):
                return False
            # v24: an in-state label must not sit under a fixed
            # overlay either (ruler panel / gold event text / title /
            # current-year label) — the zones were previously only
            # checked for leader-line labels, so a big state's
            # polylabel could land on the event text or the panel
            # (1912 中华民国 sat on the event text + panel header
            # and read as "中华民国建立中华民国"). A rejected centre
            # falls through to _alt_centres, then to a leader line.
            if any(_rects_overlap(box, z, 0) for z in zones):
                return False
            if check_anchor and any(
                    s2 != state and box[0] <= a2[0] <= box[2]
                    and box[1] <= a2[1] <= box[3]
                    for s2, a2 in anchors.items()):
                return False
            # the text must sit inside the SHAPE, not just inside its
            # bounding box: sample the box (4 corners + 4 edge
            # midpoints); >= 7 of 8 must be inside the polygon, so an
            # irregular/diagonal state cannot get a label that spills
            # over its border.
            pts = [(box[0] + 4, box[1] + 4),
                   (box[2] - 4, box[1] + 4),
                   (box[0] + 4, box[3] - 4),
                   (box[2] - 4, box[3] - 4),
                   ((box[0] + box[2]) / 2, box[1] + 4),
                   ((box[0] + box[2]) / 2, box[3] - 4),
                   (box[0] + 4, (box[1] + box[3]) / 2),
                   (box[2] - 4, (box[1] + box[3]) / 2)]
            inside = 0
            for px, py in pts:
                lo, la = _px_to_lonlat(px, py)
                if union.covers(_Pt(lo, la)):
                    inside += 1
            return inside >= 7

        leftovers = []
        for _, state, union in cands:
            lon, lat, _r = self._label_centre(union)
            x, y = proj(lon, lat)
            minx, miny, maxx, maxy = union.bounds
            bx0, by0 = proj(minx, maxy)
            bx1, by1 = proj(maxx, miny)
            w_px, h_px = bx1 - bx0, by1 - by0
            done = False
            # v19 (RULES.md §7): three label tiers — highlighted
            # LARGEST, key states MEDIUM, non-key states SMALLEST.
            # A highlighted state tries 84/60/42 in-state, then 30
            # as a last resort before the leader line: if it is too
            # small for 42 inside, it gets a leader-line label at
            # 42 instead (pass 2), so the highlighted name is
            # never smaller than a key state's 42 — EXCEPT when
            # 42 fits nowhere in-state AND no leader-line spot
            # exists either (v25: 大蒙古国@1206, boxed in by the
            # event-text zone, 金 to the south, another key fill
            # to the east and the frame edge to the north, got NO
            # label at all for the whole segment). A 30px in-state
            # label is better than no label: the state is still
            # the focus of its segment and the viewer must be able
            # to read its name on the map. (hl is None, legacy
            # sweep frames: no state is highlighted, so key states
            # take the medium tier and non-key states the
            # smallest.)
            is_hl = (hl is not None and state in hl)
            if is_hl:
                sizes = (84, 60, 42, 30)
            elif state in self.key_states:
                sizes = (42, 30)
            else:
                sizes = (24,)
            # v23: a state with no visible territory gets no
            # in-state label (see has_vis above) — and no leader
            # label either: nothing of it is visible on the map
            # (a renamed/restored state at a handover year, fully
            # covered by its successor — 大蒙古国@1271, 后金@1636,
            # 清@1912, 北宋@1127), so a leader label would only
            # point at the successor's fill and mislead (the 1912
            # frame showed a stray "清" leader label in the west
            # while the event text says 清朝灭亡）. It is recorded
            # in report["none"] so the smoke log still lists it.
            for size in (sizes if has_vis.get(state, True) else ()):
                ff = label_font(size)
                tw = d.textlength(state, font=ff)
                if _fits(state, union, x, y, size, ff, tw, w_px, h_px,
                         check_anchor=True):
                    cmds.append(("text", x, y, state, size, not is_hl))
                    placed.append(_ink_box(d, state, ff, x, y, tw))
                    report["in"].append((state, size))
                    done = True
                    break
                # The polylabel centre does not work: try
                # alternative centres inside this state's own
                # territory (same size). v23: previously this ran
                # only when the centre failed SOLELY on anchor
                # coverage — but a big irregular state can fail the
                # shape check at its centre while another lobe fits
                # fine (大蒙古国@1206: 42px fails 4/8 at the centre,
                # passes at an alt centre), so alt centres are now
                # tried for any centre failure except the size caps
                # (no centre can fix those — they depend only on
                # the bbox). _alt_centres returns [] for small
                # bboxes, so small states pay nothing.
                if tw <= 0.75 * w_px and size <= 0.55 * h_px:
                    for cx, cy in self._alt_centres(union, x, y):
                        if _fits(state, union, cx, cy, size, ff, tw,
                                 w_px, h_px, check_anchor=True):
                            cmds.append(("text", cx, cy, state, size,
                                         not is_hl))
                            placed.append(_ink_box(d, state, ff, cx, cy,
                                                   tw))
                            report["in"].append((state, size))
                            done = True
                            break
                    if done:
                        break
            if not done:
                if not has_vis.get(state, True):
                    # v23: fully covered — no label at all (see the
                    # comment on the size loop above).
                    report["none"].append(state)
                else:
                    leftovers.append(
                        (state, union, x, y, bx0, by0, bx1, by1))
        # pass 2: leader lines for the leftovers, SMALLEST first
        # (the tiniest states have the fewest free spots, so they
        # claim theirs first; the bigger leftovers have more room).
        # Candidate spots around the state's bbox in 8 directions x
        # 5 rings (gap 14, 30, 50, 80 and 110); the nearest free one
        # wins (shortest leader line). v23: rings 80/110 are a last
        # resort for states ringed in by neighbours' fills — e.g.
        # 冉魏@351, a 33x35px sliver between 前秦 and 后赵, finds
        # no free spot at 14/30/50 but a 42px spot at gap 80.
        # Adding rings cannot move any label placed at 14/30/50
        # (the nearest free spot still wins), it can only rescue a
        # state that would otherwise get no label at all. A spot is
        # free when its box is in-frame, clear of the fixed overlays
        # and of every placed label, and its leader line crosses
        # neither. Sizes tried largest first (30, 24, 18 — 18px only
        # as a last resort for the most crowded spots, e.g. 西秦 at
        # 420). The line test uses the placed boxes shrunk by 6px
        # (the text itself minus 2px): labels need a 4px gap from
        # each other, but a leader line may pass within 4px of a
        # label's edge — it just must not cross the text.
        # v19: leader-line leftovers are claimed TIER-FIRST
        # (highlighted states first, so a small highlighted state
        # still gets the biggest leader label) and smallest-first
        # within each tier (the tiniest states have the fewest free
        # spots, as in v14).
        leftovers.sort(key=lambda t: (_tier(t[0]), t[1].area))
        for state, union, ax, ay, bx0, by0, bx1, by1 in leftovers:
            bcx, bcy = (bx0 + bx1) / 2, (by0 + by1) / 2
            best = None
            # v19 (RULES.md §7): three leader-line tiers, same as
            # the in-state tiers — highlighted (42, 30, 24, 18), KEY
            # states (24, 18), non-key states (18,).
            is_hl = (hl is not None and state in hl)
            if is_hl:
                leader_sizes = (42, 30, 24, 18)
            elif state in self.key_states:
                leader_sizes = (24, 18)
            else:
                leader_sizes = (18,)
            for size in leader_sizes:
                ff = label_font(size)
                tw = d.textlength(state, font=ff)
                bw, bh = tw + 8, size + 8
                for gap in (14, 30, 50, 80, 110):
                    centres = [
                        (bcx, by0 - gap - bh / 2),
                        (bcx, by1 + gap + bh / 2),
                        (bx0 - gap - bw / 2, bcy),
                        (bx1 + gap + bw / 2, bcy),
                        (bx0 - gap - bw / 2, by0 - gap - bh / 2),
                        (bx1 + gap + bw / 2, by0 - gap - bh / 2),
                        (bx0 - gap - bw / 2, by1 + gap + bh / 2),
                        (bx1 + gap + bw / 2, by1 + gap + bh / 2),
                    ]
                    for cx, cy in centres:
                        # v22 (RULES.md §3): the box is the VISIBLE
                        # ink box centred on (cx, cy), not the EM box.
                        box = _ink_box(d, state, ff, cx, cy, tw)
                        if box[0] < 6 or box[1] < 6 or box[2] > 1914 \
                                or box[3] > 818:
                            continue
                        if any(_rects_overlap(box, z, 2) for z in zones):
                            continue
                        if any(_rects_overlap(box, p, 4) for p in placed):
                            continue
                        # v22 (RULES.md §8): a leader-line label must
                        # not sit on a neighbouring state's fill — it
                        # goes on its own fill or on bare terrain.
                        # (In-state labels are already inside their
                        # own visible geometry by the _fits check.)
                        if key_fill is not None and vis_masks is not None:
                            x0i = max(0, int(box[0]))
                            y0i = max(0, int(box[1]))
                            x1i = min(W, int(box[2]) + 1)
                            y1i = min(H, int(box[3]) + 1)
                            if x1i > x0i and y1i > y0i:
                                forb = key_fill[y0i:y1i, x0i:x1i]
                                # v23: only a KEY state has a fill of
                                # its own to sit on — a non-key
                                # state's "own" mask is bare terrain
                                # that happens to coincide with a key
                                # state's fill (e.g. 后金@1636, fully
                                # covered by 清）; subtracting it let
                                # the label sit on the neighbour's
                                # fill. Non-key leader labels must be
                                # on bare terrain.
                                if state in self.key_states:
                                    own = vis_masks.get(state)
                                    if own is not None:
                                        forb = forb & ~own[y0i:y1i,
                                                           x0i:x1i]
                                if np.any(forb):
                                    continue
                        # v22 (RULES.md §8): a leader-line label must
                        # not cover another state's anchor (the
                        # polylabel centre its own leader line ends
                        # at) — the same rule _fits applies to
                        # in-state labels. Covering the anchor leaves
                        # that state with no way to draw its own
                        # leader line: every line to the anchor ends
                        # inside the covering label's box, so the line
                        # test rejects all candidates (this is what
                        # left 西秦 unlabelled at 420 — its anchor sat
                        # inside another state's leader label).
                        if any(s2 != state and box[0] <= a2[0] <= box[2]
                               and box[1] <= a2[1] <= box[3]
                               for s2, a2 in anchors.items()):
                            continue
                        ex = min(max(ax, box[0]), box[2])
                        ey = min(max(ay, box[1]), box[3])
                        # line test against the TEXT boxes (placed
                        # boxes shrunk by 6px), not the 4px-margined
                        # boxes: a line may pass within 4px of a
                        # label's edge, it just must not cross text.
                        shrunk = [(p[0] + 6, p[1] + 6, p[2] - 6, p[3] - 6)
                                  for p in placed]
                        if any(_seg_intersects_rect((ex, ey), (ax, ay), p)
                               for p in shrunk):
                            continue
                        if any(_seg_intersects_rect((ex, ey), (ax, ay), z)
                               for z in zones):
                            continue
                        dist = ((ex - ax) ** 2 + (ey - ay) ** 2) ** 0.5
                        if best is None or dist < best[0]:
                            best = (dist, cx, cy, box, (ex, ey), ff, tw,
                                    size)
                if best is not None:
                    break
            if best is None:
                report["none"].append(state)
                continue
            _, cx, cy, box, (ex, ey), ff, tw, size = best
            # v17: a non-highlighted state's leader line and dot are
            # dimmed too, so they do not pull the eye. (v23: the
            # colours are re-derived in _draw_placed_labels.)
            cmds.append(("line", ex, ey, ax, ay, is_hl))
            cmds.append(("dot", ax, ay, is_hl))
            cmds.append(("text", cx, cy, state, size, not is_hl))
            placed.append(box)
            report["leader"].append((state, size))
        self._label_reports[key] = report
        return cmds

    # v17: _dim_layer_for_states (v12 DIM_ALPHA dimming) is REMOVED.
    # RULES.md §7 replaces it: the map itself is rendered with only
    # the highlighted state(s) filled (see _render_map); there is no
    # separate dim layer any more.

    def _transition_weight(self, year):
        """v17 (FIX 1c, RULES.md §8): crossfade window around a
        territorial-change year. Returns (boundary_year, weight) when
        `year` is within ~12 frames (0.5 s) of a control boundary,
        else (None, None). Weight is 0 just before the boundary and
        1 just after it, linear in the current segment's frame time.
        The window is measured in FRAMES (12 = 0.5 s at 24 fps), so
        its width in years scales with the segment's year span (a
        1-year segment's window is 0.125 yr; a 34-year segment's is
        4.25 yr). Only the data's change years move the map — the
        blend is between the two real maps either side of the
        boundary, so no intermediate borders are fabricated. The
        final hold (year == year_end, no segment) never transitions."""
        segs = self.cfg.get("segments")
        if not segs:
            return None, None
        seg = None
        for s in segs:
            if s["start"] <= year < s["end"]:
                seg = s
                break
        if seg is None:
            return None, None
        y0, y1 = seg["start"], seg["end"]
        seg_frames = self.cfg.get("segment_frames", 96)
        if y1 <= y0:
            return None, None
        half = (y1 - y0) * 6.0 / seg_frames  # 6 frames each side
        best_b, best_d = None, None
        for b in self.bounds:
            if b <= self.year0 or b > self.year1:
                continue
            d = abs(year - b)
            if best_d is None or d < best_d:
                best_b, best_d = b, d
        if best_b is None or best_d >= half:
            return None, None
        w = (year - (best_b - half)) / (2.0 * half)
        return best_b, max(0.0, min(1.0, w))

    def _render_map_blended(self, year, highlight_states=None,
                            event_lines=None):
        """v17 (FIX 1c): the map for one frame, crossfading across a
        territorial-change year instead of jumping. Outside a
        transition window this is just _render_map (a copy of the
        cached map). Inside a window it blends the cached map of the
        interval BEFORE the boundary with the cached map of the
        interval starting AT the boundary, both rendered with the
        CURRENT frame's highlight set (so the highlight never
        flickers mid-transition). Returns a fresh RGBA image.
        v23 (ghost-label fix): the cached maps carry NO labels
        (_render_map is called with labels=False); the CURRENT
        year's labels are drawn ONCE, on top of the blended fills,
        from the cached placements for the current control interval
        (see _get_placed_labels). Before v23 the labels were baked
        into the two blended maps, so a state whose label spot
        changed across a boundary appeared TWICE at partial opacity
        for the whole 12-frame window — at -2070, 三皇五帝's
        old-interval leader label ghosted over the new 夏朝 label.
        Fills still crossfade; labels switch crisply at the boundary
        year (a 1-frame switch, not a 0.5 s ghost). Outside a window
        the result is pixel-identical to the old baked-in map.
        v25: event_lines is forwarded to _get_placed_labels so the
        event-text exclusion zone is computed from the text actually
        drawn this frame (see _event_text_zone)."""
        if highlight_states is None:
            hl = None
        else:
            hl = frozenset(highlight_states)
        b, w = self._transition_weight(year)
        if b is None:
            img = self._render_map(year, hl, labels=False).copy()
        else:
            old_map = self._render_map(b - 0.5, hl, labels=False)
            new_map = self._render_map(b, hl, labels=False)
            img = Image.blend(old_map, new_map, w)
        d = ImageDraw.Draw(img, "RGBA")
        if self.cfg.get("map_labels_v14"):
            self._draw_placed_labels(
                d, self._get_placed_labels(year, hl, event_lines))
        else:
            by_state, _, _, _, _ = self._get_vis_data(year, hl)
            self._draw_map_labels_v7(d, by_state)
        return img

    def draw_ruler_panel(self, d, rulers_state):
        """Ruler list panel (v4: TEXT ONLY, no background, no border).
        Position fixed at x 1450-1880, y 200-480 over the Pacific so the
        text never jumps between segments. All text is drawn with a
        dark outline (text_with_outline) so it stays readable over the
        map with a fully transparent background. Header = state name +
        cfg "ruler_panel_title_suffix" (gold); one row per ruler
        (name + reign years); columns tiered by row count;
        cfg "no_references_text" when there is no data.

        Full-video tiers (user 2026-11-29: never shrink the font to
        18px for readability — use 3 columns instead of 2 when the
        list is long, so the size stays readable): the old fixed
        geometry (52px rows, 2 columns, 24px font) fits at most 15
        rows before the panel spills into the title / current-year
        label (商 30 rulers -> 830px). Split reigns are split into
        two rows each (李显/李旦/朱祁镇/黎元洪/蒋介石 — the unsplit
        rows are ~300px, wider than a column). 5-15 rows keep the
        trial geometry exactly (24px, 52px rows, 2 columns); 16-30
        rows use 3 columns, 20px, 36px rows (商 30 rows -> 10 per
        column, ~410px tall, y=200..610, clear of the timeline);
        over 30 rows use 4 columns, 20px, 36px rows as a safety net
        (no state in this film has >30 rows) — user 2026-11-29
        supplement: 3 columns is preferred, a 4th column is allowed
        when 3 are not enough, but the font NEVER shrinks below
        20px to fit it; widen the panel leftward instead. Tall
        content is
        top-anchored at PY0 instead of centred, so it never climbs
        into the event text. Column x comes from the measured widest
        row (the 16px gap is unchanged): two columns keep the
        trial's 174px minimum column width (min pitch 190px, so
        trial panels are pixel-identical); three/four columns use
        each column's own measured widest row + 16px, and the block
        shifts left just enough to end 8px inside the frame (明's
        rows are all ~166px, so three columns need ~531px and start
        ~1381)."""
        PX0, PX1, PY0, PY1 = 1450, 1880, 200, 480
        entry = self.rulers.get(rulers_state) if rulers_state else None
        rulers = entry.get("rulers", []) if entry else []
        if not rulers:
            msg = self.cfg.get("no_references_text", "No references")
            tw = d.textlength(msg, font=F_PANEL_ROW)
            # v22 (RULES.md §3): centre the VISIBLE ink in the panel,
            # not the EM box (the old (PY0+PY1-30)/2 put it ~9px low).
            y = _ink_draw_y(d, msg, F_PANEL_ROW, (PY0 + PY1) / 2)
            text_with_outline(d, (PX0 + PX1 - tw) / 2, y,
                              msg, F_PANEL_ROW)
            return
        header = (entry.get("state_name", rulers_state)
                  + self.cfg.get("ruler_panel_title_suffix", ""))
        # Split reigns ("683-684, 705-710") into two rows each: the
        # unsplit row is ~300px at 24px, wider than a column.
        rows = []
        for r in rulers:
            parts = [p.strip() for p in str(r["reign"]).split(",")]
            for p in parts:
                rows.append(f"{r['name']} {p}")
        n = len(rows)
        head_h, gap = 36, 14
        if n <= 4:
            row_f, row_h = F_PANEL_ROW, 52
            ncols = 1
        elif n <= 15:
            row_f, row_h = F_PANEL_ROW_SM, 52
            ncols = 2
        elif n <= 30:
            # User 2026-11-29: 3 columns at 20px, never 18px — the
            # font stays readable. 商 30 rows -> 10 per column.
            row_f, row_h = label_font(20), 36
            ncols = 3
        else:
            # Safety net only (no state in this film has >30 rows).
            # User 2026-11-29 (supplement): 3 columns is preferred;
            # a 4th column is allowed when 3 are not enough, but the
            # font NEVER shrinks below 20px to fit it — widen the
            # panel leftward instead (the shift-left-to-fit below
            # handles it; the leader-line exclusion zone is widened
            # to x=1360 to match a typical 4-column block, and any
            # wider future panel needs the zone re-derived).
            row_f, row_h = label_font(20), 36
            ncols = 4
        nrows = (n + ncols - 1) // ncols
        content_h = head_h + gap + nrows * row_h
        if n <= 15:
            # Trial geometry, unchanged: centre in the nominal zone
            # (tall trial panels legitimately start above PY0 — the
            # event text never reaches x=1450, so there is no
            # collision; keep the approved trial pixels identical).
            y = PY0 + (PY1 - PY0 - content_h) // 2
        else:
            # New tiers (full video only): top-anchor at PY0, so the
            # header never climbs into the event-text lines.
            y = PY0
        # Two-column fit (v23): the trial's 24px geometry has no fit
        # check — three full-video states overflow it (元 end 2033,
        # 金 1961, 辽 1937 at 24px; measured 2026-11-29). If the
        # 24px block would run past the frame edge, step down to
        # 20px (never below — the user's readability floor), then
        # shift the block left so it ends 8px inside the frame
        # (never left of the leader-line exclusion zone x=1360).
        # Trial panels all fit at 24px unshifted, so they stay
        # pixel-identical. The header recentres on the block only
        # when the block was adjusted (see below).
        col1_x = col2_x = col2_w = shift2 = 0
        if ncols == 2:
            half = (n + 1) // 2
            col1, col2 = rows[:half], rows[half:]
            for fnt in (F_PANEL_ROW_SM, label_font(20)):
                row_f = fnt
                w1 = max(d.textlength(r, font=fnt) for r in col1)
                w2 = max(d.textlength(r, font=fnt) for r in col2)
                c2 = PX0 + 24 + max(max(w1, w2), 174) + 16
                if c2 + w2 <= 1912:
                    break
            # (If even 20px overflows — does not happen for this
            # film; worst is 元 at 20px, end 1943 — the shift below
            # still fits it, starting ~1443.)
            shift2 = max(0, c2 + w2 - 1912)
            col1_x = max(PX0 + 24 - shift2, 1360)
            col2_x = col1_x + (c2 - (PX0 + 24))
            col2_w = w2
        # Column geometry for the 3/4-column tiers, computed BEFORE
        # the header so the header can centre on the block's actual
        # span. Each column's x comes from the PREVIOUS column's own
        # measured widest row + 16px gap (the trial's gap,
        # unchanged) — not one global pitch: the widest rows are not
        # evenly spread, so a global pitch wastes space. The block
        # starts as far right as possible (PX0) but shifts left just
        # enough to end 8px inside the frame: 明's rows are ALL
        # ~166px at 20px, so three columns need ~531px — more than
        # the 1450-1920 zone — and must start ~1381, or the third
        # column is truncated by the frame edge. (The leader-line
        # exclusion zone in _draw_map_labels_v14 is widened to
        # x=1360 to match a typical 4-column block.)
        header_cx = (PX0 + PX1) / 2
        cols_n = col_xn = None
        if ncols >= 3:
            cols_n = [rows[i * nrows:(i + 1) * nrows]
                      for i in range(ncols)]
            widths_n = [max(d.textlength(r, font=row_f) for r in c)
                        for c in cols_n]
            total_wn = sum(widths_n) + (ncols - 1) * 16
            x0n = min(PX0, 1920 - 8 - total_wn)
            col_xn = [x0n]
            for k in range(1, ncols):
                col_xn.append(col_xn[-1] + widths_n[k - 1] + 16)
            header_cx = x0n + total_wn / 2
        if ncols == 2 and (row_f is not F_PANEL_ROW_SM or shift2):
            # v23: the 2-column block was adjusted (20px fallback
            # and/or shifted left) — centre the header on the
            # block's actual span, not the nominal zone.
            header_cx = (col1_x + col2_x + col2_w) / 2
        tw = d.textlength(header, font=F_PANEL_HEAD)
        # v22: each line's VISIBLE ink is centred in its slot.
        yh = _ink_draw_y(d, header, F_PANEL_HEAD, y + head_h / 2)
        text_with_outline(d, header_cx - tw / 2, yh, header, F_PANEL_HEAD,
                          fill=(255, 179, 0, 255))
        y += head_h + gap
        if ncols == 1:
            for i, row in enumerate(rows):
                tw = d.textlength(row, font=row_f)
                yr = _ink_draw_y(d, row, row_f,
                                 y + i * row_h + row_h / 2)
                text_with_outline(d, (PX0 + PX1 - tw) / 2, yr, row,
                                  row_f)
            return
        # Two columns (trial geometry when it fits: 24px, second
        # column after the widest row plus a gap, min pitch 190px =
        # the trial value, so trial panels are pixel-identical; this
        # keeps a 195-200px row from touching the other column).
        # v23: overflowing full-video panels use the precomputed
        # fit above (20px fallback and/or shifted left).
        if ncols == 2:
            half = (n + 1) // 2
            col1, col2 = rows[:half], rows[half:]
            for i in range(max(len(col1), len(col2))):
                yr = _ink_draw_y(d, col1[i] if i < len(col1) else col2[i],
                                 row_f, y + i * row_h + row_h / 2)
                if i < len(col1):
                    text_with_outline(d, col1_x, yr, col1[i], row_f)
                if i < len(col2):
                    text_with_outline(d, col2_x, yr, col2[i], row_f)
            return
        # Three/four columns (16-30 rows: 3 at 20px; >30 rows: 4 at
        # 20px): use the geometry precomputed before the header
        # (per-column widest row + 16px gap; block shifted left when
        # needed so it ends 8px inside the frame). Rows are split
        # into sequential chunks (商 30 -> 10/10/10).
        for k in range(ncols):
            for i, row in enumerate(cols_n[k]):
                yr = _ink_draw_y(d, row, row_f,
                                 y + i * row_h + row_h / 2)
                text_with_outline(d, col_xn[k], yr, row, row_f)

    def title_for_year(self, year):
        """v15: dynamic map title (RULES.md §1 标题随时期变化). The
        title follows the current period: it is the LAST entry in
        cfg['period_titles'] whose start year is <= `year` (the year
        under the triangle). If period_titles is absent, falls back
        to cfg['title'] (the static title, v14 and earlier). Titles
        are config data, never hardcoded in the engine. `year` may
        be a float (v2 segments interpolate)."""
        pts = self.cfg.get("period_titles")
        if not pts:
            return self.cfg["title"]
        title = None
        for p in sorted(pts, key=lambda e: e["start"]):
            if year >= p["start"]:
                title = p["title"]
            else:
                break
        return title if title is not None else self.cfg["title"]

    def _draw_year_now(self, d, year):
        """v18 (RULES.md §1): the fixed current-year label lives at
        the BOTTOM-RIGHT, just above the period title — bright gold
        with a dark outline — never at the centre under the
        triangle. Right-aligned to TX1 (the title's right edge) so
        its right edge never moves as the year changes."""
        ylabel = _fmt_year_label(year)
        tw = d.textlength(ylabel, font=F_YEAR_NOW)
        y = TITLE_Y - 12 - F_YEAR_NOW.size
        text_with_outline(d, TX1 - tw, y, ylabel, F_YEAR_NOW,
                          fill=(255, 179, 0, 255), oc=(0, 0, 0, 200))

    def _render_frame_sliding(self, img, year, event=None,
                              rulers_state=None, top_label=True):
        """v3 frame: the timeline strip is composited so that `year`
        sits exactly under the FIXED triangle at tri_x; the triangle
        never moves, only the strip translates. The title, the
        triangle, the white vertical line, the event text and the
        ruler panel are all fixed in frame coordinates. The
        current-year label is at the bottom-right above the period
        title (v18, RULES.md §1). The strip is cropped
        to the visible window first, so this also works when the
        strip is far wider than the frame (the full 5000-year strip
        will be ~45500px wide). top_label=False skips the
        top-centre year label (used by render_frame_plain for the
        closing base frame, where the event text has faded out)."""
        paste_x = self.strip_paste_x(year)
        sx0 = max(0, -paste_x)
        sx1 = min(self.strip_w, W - paste_x)
        if sx0 < sx1:
            vis = self.timeline_strip.crop((sx0, 0, sx1, H))
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            layer.paste(vis, (paste_x + sx0, 0))
            img = Image.alpha_composite(img, layer)
        d = ImageDraw.Draw(img, "RGBA")
        title = self.title_for_year(year)
        tw = d.textlength(title, font=F_TITLE)
        text_with_outline(d, TX1 - tw, TITLE_Y, title, F_TITLE)
        px = self.tri_x
        # v19 (RULES.md §3): the white vertical playhead line crosses
        # the band labels as before — the v18 break logic is REVERTED.
        d.line([(px, TY0), (px, AXIS_Y)], fill=(255, 255, 255, 235),
               width=4)
        d.polygon([(px, AXIS_Y), (px - 26, AXIS_Y + 34), (px + 26, AXIS_Y + 34)],
                  fill=(255, 255, 255, 255))
        d.polygon([(px, AXIS_Y), (px, AXIS_Y + 34), (px + 26, AXIS_Y + 34)],
                  fill=(200, 200, 200, 255))
        if event is not None:
            gold = (255, 179, 0, 255)
            for line, yy in zip(event["lines"], [58, 128]):
                tw = d.textlength(line, font=F_EVENT)
                text_with_outline(d, (W - tw) / 2, yy, line, F_EVENT,
                                  fill=gold, oc=(0, 0, 0, 200))
            # v18 (RULES.md §1): current-year label is bottom-right
            # above the period title, not at the centre.
            self._draw_year_now(d, year)
            if rulers_state is not None:
                self.draw_ruler_panel(d, rulers_state)
        elif top_label:
            label = _fmt_year_label(year)
            tw = d.textlength(label, font=F_YEAR)
            text_with_outline(d, (W - tw) / 2, 58, label, F_YEAR)
        return img.convert("RGB")

    def render_frame_plain(self, year):
        """Map + sliding timeline + triangle + period title +
        bottom-right current-year label, with NO event text, NO ruler
        panel and NO top-centre year label. Used as the closing base
        frame (frozen 1912 state, event/panel faded out at 241 s)."""
        img = self._render_map_blended(float(year), None)
        if self.sliding:
            return self._render_frame_sliding(img, float(year), None,
                                              None, top_label=False)
        return self.render_frame(float(year), None, None)

    def render_frame(self, year, event=None, rulers_state=None):
        """event: dict with 'lines' (gold text) and 'highlight_states'
        (state names to keep bright; the rest dims) or None for a sweep.
        rulers_state: key into the rulers file; its panel is drawn on
        the right. `year` may be a float (v2 segments interpolate
        between event years); the map/dim caches key on the integer
        control-interval start, so float years reuse them. v19: the
        map fills the event's highlight_states opaque, other KEY
        states dimmed in their own colours, NON-KEY states not at
        all (name only); it crossfades ~12 frames around each
        territorial-change year (RULES.md §8)."""
        hl = event.get("highlight_states") if event else None
        # v25: pass the event lines so the map-label placement uses
        # the event-text zone of the text actually drawn this frame
        # (see _event_text_zone) instead of the fixed worst-case box.
        img = self._render_map_blended(
            year, hl, event.get("lines") if event else None)
        if self.sliding:
            return self._render_frame_sliding(img, year, event, rulers_state)
        img = Image.alpha_composite(img, self.timeline_layer)
        d = ImageDraw.Draw(img, "RGBA")
        # v15: dynamic title, same position/style as the sliding path.
        title = self.title_for_year(year)
        tw = d.textlength(title, font=F_TITLE)
        text_with_outline(d, TX1 - tw, TITLE_Y, title, F_TITLE)
        px = self.year_to_x(year)
        # v19 (RULES.md §3): the white vertical playhead line crosses
        # the band labels as before — the v18 break logic is REVERTED.
        d.line([(px, TY0), (px, AXIS_Y)], fill=(255, 255, 255, 235),
               width=4)
        d.polygon([(px, AXIS_Y), (px - 26, AXIS_Y + 34), (px + 26, AXIS_Y + 34)],
                  fill=(255, 255, 255, 255))
        d.polygon([(px, AXIS_Y), (px, AXIS_Y + 34), (px + 26, AXIS_Y + 34)],
                  fill=(200, 200, 200, 255))
        if event is not None:
            gold = (255, 179, 0, 255)
            for line, yy in zip(event["lines"], [58, 128]):
                tw = d.textlength(line, font=F_EVENT)
                text_with_outline(d, (W - tw) / 2, yy, line, F_EVENT,
                                  fill=gold, oc=(0, 0, 0, 200))
            # v18 (RULES.md §1): current-year label is bottom-right
            # above the period title, not tracking the triangle.
            self._draw_year_now(d, year)
            if rulers_state is not None:
                self.draw_ruler_panel(d, rulers_state)
        else:
            label = _fmt_year_label(year)
            tw = d.textlength(label, font=F_YEAR)
            text_with_outline(d, (W - tw) / 2, 58, label, F_YEAR)
        return img.convert("RGB")

    # ---------- sequence ----------
    def build_sequence(self):
        """Returns a list of (year, event_or_None, rulers_state).

        v2 (segment rule, replaces v1's '1 frame per year + pause'):
        the timeline is divided into segments by the key events; each
        segment lasts EXACTLY `segment_frames` (4s = 96 frames at 24fps)
        REGARDLESS of its year span — a 1-year segment gets the full
        4s, a 34-year segment also gets 4s. Within a segment the
        triangle slides at UNIFORM speed (linear interpolation from the
        segment's start year to its end year); it NEVER stops and never
        jumps. During a segment the starting event's info is shown
        (gold text + that state's ruler list). After the last segment,
        `final_hold` frames at the end year. Years are floats.

        v1 fallback (configs without 'segments'): one frame per year
        in sweeps; each event year gets `pause_frames` identical
        frames.

        Standing rules for events (user 2026-11-29, v11/v12):
        - Every state on the timeline must have an intro event.
        - A FALL event names the conqueror ("X灭Y") and the segment's
          rulers key is the CONQUEROR (e.g. 316 前赵灭西晋 + 前赵
          panel), never the victim.
        - A BATTLE event's rulers key is the WINNER (e.g. 383 淝水之
          战 -> 东晋 panel).
        - v12 HIGHLIGHT = the parties named in the intro ONLY:
          founding -> 1 state; conquest/fall/battle -> 2 states
          (who fights whom). v19 (RULES.md §7): the map fills ONLY
          those parties fully saturated + bright border; every other
          KEY state is dimmed in its own colour; NON-KEY states get
          no fill at all (name only). Map labels in three sizes
          (highlighted largest, key medium, non-key smallest).
        - v12 FALL cases: (A) conqueror already existed -> "X灭Y"
          + conqueror panel (e.g. 329 后赵灭前赵， 370 前秦灭前燕）;
          (B) the fall coincides with a NEW state's founding the
          same year -> "X建立Z，Y灭亡" + new-state panel (e.g. 351
          苻健建立前秦，后赵灭亡；265 司马炎建立西晋，魏亡）.
          Every fall of a timeline state gets an event.
        - v12 SUCCESSION COLOURS: states adjacent in time (one
          ends, the next starts within 30y, either direction) must
          differ, as must same-lane successors — otherwise they read
          as one continuous state (e.g. 后赵/前秦）. The trial's
          hard-coded 前秦/刘宋 pair (26y gap) is inside this general
          30y rule; same-lane pairs with a gap over 30y are lane
          reuse, not succession (e.g. 蜀 -> 后燕, 121y)."""
        cfg = self.cfg
        if "segments" not in cfg:
            events = sorted(cfg["events"], key=lambda e: e["year"])
            pause = cfg.get("pause_frames", 72)
            seq = []
            prev = None
            for ev in events:
                y = ev["year"]
                if prev is None:
                    seq.extend([(y, ev, None)] * pause)
                else:
                    for yy in range(prev + 1, y):
                        seq.append((yy, None, None))
                    seq.extend([(y, ev, None)] * pause)
                prev = y
            return seq
        seg_frames = cfg.get("segment_frames", 96)
        events_by_year = {e["year"]: e for e in cfg["events"]}
        seq = []
        for seg in cfg["segments"]:
            y0, y1 = seg["start"], seg["end"]
            ev = events_by_year[seg["event_year"]]
            rulers = seg.get("rulers")
            for j in range(seg_frames):
                year = y0 + (y1 - y0) * j / seg_frames
                seq.append((year, ev, rulers))
        hold = cfg.get("final_hold", {})
        if hold:
            ev = events_by_year[hold["event_year"]]
            rulers = hold.get("rulers")
            for _ in range(hold.get("frames", 96)):
                seq.append((float(cfg["year_end"]), ev, rulers))
        return seq


# ---------- opening / closing title cards (full video) ----------
# VERIFICATION_FULL_VIDEO.md §6: opening 5 s, closing 6 s. The render
# phase assembles the video as opening frames (these helpers) +
# engine sequence (build_sequence, 59 segments + hold = 5760 frames)
# + closing frames (frozen 1912 frame + these helpers) = 5928 frames
# (247 s at 24 fps). The helpers below are the reference
# implementation the render phase calls per frame; the smoke script
# renders them at full title visibility to check the design.
_OPENING_BASE = None


def _opening_base():
    """The Natural Earth terrain base, dimmed to ~30% brightness
    (same colour/contrast boost as the engine base)."""
    global _OPENING_BASE
    if _OPENING_BASE is None:
        ne = Image.open(NE_MAP).convert("RGB")
        ne = ImageEnhance.Color(ne).enhance(1.45)
        ne = ImageEnhance.Contrast(ne).enhance(1.20)
        ne = ImageEnhance.Brightness(ne).enhance(0.30)
        _OPENING_BASE = ne.resize((W, H), Image.LANCZOS).convert("RGBA")
    return _OPENING_BASE


def _centred_title_layer(text, f, cy, fill=(255, 179, 0, 255)):
    """One gold title line, ink-centred at (W/2, cy) with a black
    outline, on its own transparent layer (so the caller can fade
    it independently of the background)."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer, "RGBA")
    tw = d.textlength(text, font=f)
    y = _ink_draw_y(d, text, f, cy)
    text_with_outline(d, (W - tw) / 2, y, text, f, fill=fill)
    return layer


def _fade_layer(layer, alpha):
    """Scale a title layer's opacity (0..1) for fade in/out."""
    if alpha >= 1.0:
        return layer
    if alpha <= 0.0:
        return Image.new("RGBA", (W, H), (0, 0, 0, 0))
    a = layer.split()[3].point(lambda v: int(v * alpha))
    out = layer.copy()
    out.putalpha(a)
    return out


def render_opening_card(main_alpha=1.0, sub_alpha=1.0,
                        main_title="", sub_title=""):
    """Opening title card (5 s): dimmed terrain, main title (gold
    serif bold ~150px, ink-centred at ~42% height), subtitle
    (~44px, ~90px below the main title). Titles come from the
    production's config; an empty title is skipped. Alphas animate
    the fades (main 0-1.5 s in, sub 1.5-2.5 s in, both out 4-5 s).
    Returns an RGB image."""
    img = _opening_base().copy()
    if main_title:
        main = _centred_title_layer(main_title, serif_font(150),
                                    int(H * 0.42))
        img = Image.alpha_composite(img, _fade_layer(main, main_alpha))
    if sub_title:
        sub = _centred_title_layer(
            sub_title, serif_font(44),
            int(H * 0.42) + 75 + 90 + 22)
        img = Image.alpha_composite(img, _fade_layer(sub, sub_alpha))
    return img.convert("RGB")


def render_closing_card(base_frame, main_alpha=1.0, sub_alpha=1.0,
                        dim=0.35, main_title="", sub_title=""):
    """Closing title card (6 s): `base_frame` is the frozen final-year
    map+timeline frame (Engine.render_frame_plain(year_end), event
    and panel already faded out), dimmed to ~35% brightness; main
    title (~120px gold serif, ink-centred at ~42% height, same
    position as the opening title), subtitle (~40px, ~90px below).
    Titles come from the production's config; an empty title is
    skipped. Alphas animate the fades (main 1-2 s in, sub 2-3 s in).
    The final fade to black (5-6 s) is a whole-frame brightness fade
    the render phase applies after this. Returns an RGB image."""
    img = ImageEnhance.Brightness(
        base_frame.convert("RGBA")).enhance(dim)
    if main_title:
        main = _centred_title_layer(main_title, serif_font(120),
                                    int(H * 0.42))
        img = Image.alpha_composite(img, _fade_layer(main, main_alpha))
    if sub_title:
        sub = _centred_title_layer(
            sub_title, serif_font(40),
            int(H * 0.42) + 60 + 90 + 20)
        img = Image.alpha_composite(img, _fade_layer(sub, sub_alpha))
    return img.convert("RGB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--limit", type=int, default=0,
                    help="render only the first N frames (smoke test)")
    ap.add_argument("--frames-dir", default=None)
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)
    print(f"config: {cfg['name']}  {cfg['year_start']}-{cfg['year_end']}  "
          f"{len(cfg['events'])} events")
    eng = Engine(cfg)
    seq = eng.build_sequence()
    print(f"sequence: {len(seq)} frames "
          f"({len(seq) / eng.fps:.1f}s at {eng.fps}fps)")

    frames_dir = args.frames_dir or os.path.join(BASE, cfg["name"] + "_frames")
    os.makedirs(frames_dir, exist_ok=True)
    n = len(seq) if not args.limit else min(args.limit, len(seq))
    samples = cfg.get("sample_frames", {})
    sample_years = set(samples.values())
    saved_samples = set()

    def save_sample(img, year):
        # Years are floats in v2; save the first frame that reaches
        # each requested integer year.
        iy = int(year)
        if iy in sample_years and iy not in saved_samples:
            tag = [k for k, v in samples.items() if v == iy][0]
            img.save(os.path.join(BASE, f"{cfg['name']}_sample_{tag}.png"))
            saved_samples.add(iy)

    if args.limit:
        # smoke test: save PNGs, no video assembly
        for i in range(n):
            year, event, rulers = seq[i]
            img = eng.render_frame(year, event, rulers)
            img.save(os.path.join(frames_dir, f"frame_{i:05d}.png"))
            save_sample(img, year)
            if (i + 1) % 50 == 0 or i + 1 == n:
                print(f"  rendered {i + 1}/{n}")
        print(f"smoke test done: {n} frames in {frames_dir}")
        return

    # full render: pipe raw RGB frames straight to ffmpeg. Saving every
    # frame as PNG would dominate the runtime (PNG-encoding a photographic
    # 1920x1080 frame costs ~0.5-1s); the pipe is lossless and fast.
    out = os.path.join(BASE, cfg["output"])
    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(eng.fps), "-i", "-",
           "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", out]
    print("rendering + encoding:", " ".join(cmd))
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(n):
            year, event, rulers = seq[i]
            img = eng.render_frame(year, event, rulers)
            proc.stdin.write(img.tobytes())
            save_sample(img, year)
            if (i + 1) % 100 == 0 or i + 1 == n:
                print(f"  rendered {i + 1}/{n}")
    finally:
        proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed with code {proc.returncode}")
    preview = os.path.join(BASE, cfg["preview"])
    cmd = ["ffmpeg", "-y", "-i", out,
           "-vf", "scale=1280:720", "-c:v", "libx264", "-crf", "28",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", preview]
    print("preview:", " ".join(cmd))
    subprocess.run(cmd, check=True)
    print(f"done: {out}  preview: {preview}")


if __name__ == "__main__":
    main()
