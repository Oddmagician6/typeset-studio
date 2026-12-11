"""Freeform wrap designs (#72) - the design document and its PDF.

Beta, grown from the phase A spike (spikes/wrap_designer/). A design is JSON:
a list of elements placed in inches relative to the panel they are anchored
to, so a wider spine (more pages, thicker paper) moves the front-panel elements
with the front panel. `engine.wrap_geometry` is the single source of every
measurement, as for the template wraps.

    {"elements": [
      {"id": "art", "type": "image", "fill": "front", "src": "dusk.png"},
      {"id": "title", "type": "text", "anchor": "front", "x": 0.5, "y": 0.9, "w": 5,
       "text": "The Salt Road", "font": "EBGaramond-Bold.ttf", "size": 46,
       "leading": 1.05, "color": "#fbf3e2", "align": "center", "tracking": 0.5},
      {"id": "spine", "type": "text", "anchor": "spine", "cx": 0.11, "rotate": 90, ...}
    ]}

`fill` on a rect, image or vector covers that panel out to the bleed (`front`,
`back`, `spine`, `sheet`) and ignores x/y/w/h. `cx` places an element from the
centre of its panel instead of its left edge. `rotate: 90` sets text reading
top to bottom, for a spine; `blank` is how tall an empty line in it is (0.6
keeps a template blurb's paragraph gap).

A `vector` element is drawing kept as paths - a template's frame, ornament or
shading, from "Customise this design" (wrap_convert.py); see `draw_vector`.
Shapes are `rect`, `ellipse` and `rule` (a line `w` long, `weight` points
thick), with an optional `stroke` colour and `stroke_w` in points. A picture
can be turned by quarters (`turn`: 0, 90, 180, 270, clockwise). A `barcode`
is the ISBN box (see `barcode_parts`). A `field` is a fillable box on a page
design (see `draw_field`). Any element with `hidden` is left out of the PDF as
it is left off the screen.

Text is broken into lines by `engine._wrap_tracked`, measured with ReportLab's
TTF advance widths. The editor (static/wrap_text.js) is sent those same tables
by `metrics()` and runs the same algorithm, so a blurb breaks where the PDF
breaks it - measured identical over 17,640 cases in the spike.
"""

import os
import re

import engine
from reportlab.lib.colors import HexColor
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas as rl_canvas

# Set by app.py: where the font library and the art a design may use live.
FONT_DIR = ''
ART_DIRS = []

ANCHORS = ('front', 'back', 'spine', 'sheet')


_FONT_LOADS = {}


def font_file(fname):
    """The path of a font-library file, or None. Only a bare name is accepted: a
    .ttf, or an .otf with TrueType outlines - the kind the cover templates set
    their type in (one with PostScript outlines, ReportLab can't embed). A file
    that is there but won't load (damaged, truncated) is None too: drawn, it
    aborted the whole wrap and Send to print with it (bug hunt 42.2)."""
    path = _font_path(fname)
    if not path:
        return None
    try:
        st = os.stat(path)
        key = (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns)
    except OSError:
        return None
    if key not in _FONT_LOADS:
        try:
            engine.font_for(path)
            _FONT_LOADS[key] = True
        except Exception:
            _FONT_LOADS[key] = False
    return path if _FONT_LOADS[key] else None


def _font_path(fname):
    """`font_file` without loading the font: the file is there, of a kind."""
    base = os.path.basename(fname or '')
    low = base.lower()
    if not low.endswith(('.ttf', '.otf')):
        return None
    path = os.path.join(FONT_DIR, base)
    if not os.path.isfile(path):
        return None
    if low.endswith('.otf'):
        try:
            with open(path, 'rb') as fh:
                if fh.read(4) not in (b'\x00\x01\x00\x00', b'true'):
                    return None
        except OSError:
            return None
    return path


def art_file(fname):
    """The path of an art file a design names, from the first folder that has it."""
    base = os.path.basename(fname or '')
    # a picture Customise copied in (`imported-<hash>`) lives in the designer's
    # own folder, the last: a Cover Studio upload given the same name came
    # first, and a converted wrap drew it in place of its own art
    dirs = ART_DIRS[::-1] if base.startswith('imported-') else ART_DIRS
    for d in dirs:
        path = os.path.join(d, base)
        if base and os.path.isfile(path):
            return path
    return None


def drawable_art(fname):
    """`art_file`, or None when the file is there but can't be drawn (damaged,
    or not a picture): such a file stopped the whole wrap from being made."""
    path = art_file(fname)
    return path if path and not engine.picture_unreadable(path) else None


def font_name(fname):
    """Register a font-library file with ReportLab once; return its face name."""
    path = font_file(fname)
    if not path:
        raise ValueError(f'Font not found: {fname}')
    return engine.font_for(path)


def metrics(fname):
    """The advance widths ReportLab measures with, for the editor to measure with too.

    Widths are in 1/1000 em keyed by code point, `default` covering the rest.
    ReportLab's `stringWidth` for a TTF is 0.001 * size * the sum of these, with
    no kerning and no ligatures, so the editor turns both off. `float` says the
    widths are floats, which Python sums with compensation - the editor has to
    sum them the same way or a line that just fits can break differently.
    """
    face = pdfmetrics.getFont(font_name(fname)).face
    vals = list(face.charWidths.values()) + [face.defaultWidth]
    return {'widths': {str(cp): w for cp, w in face.charWidths.items()},
            'default': face.defaultWidth, 'ascent': face.ascent, 'descent': face.descent,
            'float': any(isinstance(v, float) for v in vals)}


def break_lines(el):
    """The lines a text element is set in: the engine's breaker, or its own lines."""
    text = engine.cover_clean(el.get('text', ''))
    if not el.get('w'):
        return text.splitlines() or ['']
    if el.get('keep_spaces'):
        # a label typed with a gap in it (`NORTH     STAR`, carried over from a
        # template that drew it so): a paragraph that fits keeps its spaces
        out = []
        for para in (text.splitlines() or ['']):
            p = para.strip()
            if p and line_width(p, el) <= el['w'] * 72.0:
                out.append(p)
            else:
                out += engine._wrap_tracked(para, font_name(el['font']), el['size'],
                                            el['w'] * 72.0, el.get('tracking', 0.0))
        return out
    return engine._wrap_tracked(text, font_name(el['font']), el['size'],
                                el['w'] * 72.0, el.get('tracking', 0.0))


def line_width(line, el):
    tr = el.get('tracking', 0.0)
    return (pdfmetrics.stringWidth(line, font_name(el['font']), el['size'])
            + tr * max(len(line) - 1, 0))


def origin(g, anchor):
    """Top-left of an anchor's panel on the sheet, in inches (y down)."""
    top = g['edge']
    return {'back': (g['back_x'], top), 'spine': (g['spine_x'], top),
            'front': (g['front_x'], top)}.get(anchor, (0.0, 0.0))


def panel_width(g, anchor):
    return {'back': g['panel_w'], 'front': g['panel_w'],
            'spine': g['spine_w']}.get(anchor, g['wrap_w'])


def fill_rect(g, which):
    """A panel's rectangle out to the bleed, in inches (x, y, w, h; y down)."""
    H = g['wrap_h']
    if g.get('page') and not g.get('spread'):
        return 0.0, 0.0, g['wrap_w'], H        # a page design: the page is the sheet
    # on a jacket a panel stops at its flap's fold, as a template jacket's art
    # does: past the fold is the flap, which folds in behind the cover
    if which == 'front':
        return g['front_x'], 0.0, (g['panel_w'] if g.get('flap') else g['wrap_w'] - g['front_x']), H
    if which == 'back':
        if g.get('flap'):
            return g['back_x'], 0.0, g['panel_w'], H
        return 0.0, 0.0, g['back_x'] + g['panel_w'], H
    if which == 'spine':
        return g['spine_x'], 0.0, g['spine_w'], H
    return 0.0, 0.0, g['wrap_w'], H


def el_rect(g, el):
    """An element's (x, y, w, h) on the sheet, in inches."""
    if el.get('fill'):
        return fill_rect(g, el['fill'])
    anchor = el.get('anchor', 'sheet')
    ox, oy = origin(g, anchor)
    if anchor == 'front' and el.get('flap') == 'front':
        # on the front flap: measured from its fold, which moves out with the
        # front panel when the trim grows (the back flap's fold is the back
        # panel's own edge already)
        ox += g['panel_w']
    x = panel_width(g, anchor) / 2 + el['cx'] if 'cx' in el else el.get('x', 0)
    return ox + x, oy + el.get('y', 0), el.get('w', 0), el.get('h', 0)


def text_layout(el):
    """[(line, x offset, baseline offset, words)] in points from the element's
    top-left. `words` is None, or for a justified line [(word, x offset)]: the
    line's words spread to fill the box."""
    face = pdfmetrics.getFont(font_name(el['font'])).face
    size, lead = el['size'], el.get('leading') or 1.2   # a cleared box: as the canvas draws it
    asc = face.ascent / 1000.0 * size
    box = el.get('w', 0) * 72.0
    blank = blank_of(el)
    align = el.get('align', 'left')
    lines = break_lines(el)
    ends = para_ends(el, lines) if align == 'justify' and box else None
    out, down = [], 0.0
    for i, line in enumerate(lines):
        lw = line_width(line, el)
        words = None
        if align == 'center':
            dx = (box - lw) / 2.0 if box else -lw / 2.0
        elif align == 'right':
            dx = (box - lw) if box else -lw
        else:
            dx = 0.0
            if ends and not ends[i]:
                words = justify(line, el, box)
        out.append((line, dx, asc + down, words))
        down += size * lead * (blank if not line.strip() else 1.0)
    return out


def para_ends(el, lines):
    """Whether each of a text box's lines ends its paragraph - the lines a
    justified box leaves ragged. Broken a paragraph at a time with the engine's
    own breaker, which is how `break_lines` broke them."""
    ends = []
    for para in (engine.cover_clean(el.get('text', '')).splitlines() or ['']):
        n = len(engine._wrap_tracked(para, font_name(el['font']), el['size'],
                                     el['w'] * 72.0, el.get('tracking', 0.0)))
        ends += [False] * (n - 1) + [True]
    return ends if len(ends) == len(lines) else [True] * len(lines)


def justify(line, el, box):
    """[(word, x offset)] spreading a line's words across `box` points: the
    room left over shared equally between the spaces. None when there is
    nothing to spread (one word, or a line already as wide as the box)."""
    words = line.split(' ')
    lw = line_width(line, el)
    if len(words) < 2 or lw >= box:
        return None
    extra = (box - lw) / (len(words) - 1)
    tr, font, size = el.get('tracking', 0.0), font_name(el['font']), el['size']
    out, k = [], 0
    for i, wd in enumerate(words):
        prefix = line[:k]                  # where the word starts in the set line
        out.append((wd, pdfmetrics.stringWidth(prefix, font, size) + tr * len(prefix)
                    + extra * i))
        k += len(wd) + 1
    return out


def blank_of(el):
    """How tall an empty line is, in lines: 1 by default; a template's blurb
    leaves 0.6 of a line between paragraphs, and a design made from it keeps that."""
    try:
        return min(max(float(el.get('blank', 1.0)), 0.0), 2.0)
    except (TypeError, ValueError):
        return 1.0


def zoom_of(el):
    try:
        return min(max(float(el.get('zoom', 1.0)), 1.0), 8.0)
    except (TypeError, ValueError):
        return 1.0


def focus_of(el, key):
    try:
        return min(max(float(el.get(key, 0.5)), 0.0), 1.0)
    except (TypeError, ValueError):
        return 0.5


def turn_of(el):
    """A picture's quarter turn, clockwise: 0, 90, 180 or 270."""
    try:
        t = int(el.get('turn', 0)) % 360
    except (TypeError, ValueError):
        return 0
    return t if t in (0, 90, 180, 270) else 0


def image_fit(iw, ih, bw, bh, el):
    """How a picture fills its box: (width, height, x, y), x and y from the box's
    top-left, in the box's units.

    Cover-fit, then `zoom` (1 = just covering, up to 8), then placed so the
    focal point `fx`/`fy` (0..1 across the overflow, 0.5 = centred) is what the
    box shows - CSS `object-position` in fractions. The editor's wrap_designer.js
    does the same arithmetic, so the crop on screen is the crop in print.
    """
    s = max(bw / iw, bh / ih) * zoom_of(el)
    dw, dh = iw * s, ih * s
    return dw, dh, (bw - dw) * focus_of(el, 'fx'), (bh - dh) * focus_of(el, 'fy')


def build_pdf(design, dims, out_path, meta=None):
    """Render a design to a print-size wrap PDF. Returns {element id: lines}.

    An element that names a font or image that isn't there is skipped rather
    than failing the whole wrap; the editor flags it before it gets here.
    `meta`, the book's, names the file's title, author and language.
    """
    g = engine.wrap_geometry(dims)
    H = g['wrap_h'] * inch
    c = engine.wrap_canvas(out_path, g, meta)
    lines = draw_elements(c, design, g, H)
    c.showPage()
    c.save()
    return lines


def draw_elements(c, design, g, H, live=None):
    """Draw a design's elements onto canvas `c`, whose origin is the sheet's
    bottom-left and `H` the sheet's height in points. Returns {element id:
    lines}. The wrap's PDF and a book page drawing a page design (#74 Phase
    6b, `engine.DesignedPage`) both come here, so the two can't differ.

    `live`, when given, is asked of each fillable box (`field`) with its
    sheet rectangle in inches (x, y, w, h; y down) whether to make it a real
    form field on this page; without it a box only prints its look."""
    lines = {}
    for el in design.get('elements', []):
        if not isinstance(el, dict) or el.get('hidden'):
            continue
        el = coerce_numbers(el)
        # one element that can't be drawn (`opacity: "opaque"`) is left off on
        # its own: it took the whole page - both halves of a spread - down to
        # a "missing page design" stand-in (bug hunt 48.5). `missing` names it
        if bad_numbers(el):
            continue
        c.saveState()
        try:
            _draw_element(c, el, g, H, live, lines)
        except Exception:
            import logging
            logging.exception('Drawing design element %s failed', el.get('id', '?'))
        finally:
            c.restoreState()
    return lines


# the numbers an element is drawn with: a value that is neither a number nor
# null (as the designer leaves an unset one) can't be drawn
_NUMBERS = ('x', 'y', 'w', 'h', 'cx', 'size', 'leading', 'tracking', 'opacity',
            'stroke_w', 'weight', 'vw', 'vh', 'zoom', 'turn', 'blank')


def bad_numbers(el):
    """The keys of element `el` holding something other than a finite number
    (or null)."""
    out = []
    for k in _NUMBERS:
        v = el.get(k)
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v \
                or v in (float('inf'), float('-inf')):
            out.append(k)
    return out


def coerce_numbers(el):
    """Element `el` with its numbers that were saved as text ("0.5") made
    numbers. Before 1.16.6 drawing read them with float(), so a design saved
    that way printed; refusing it lost the layer and its save (bug hunt 49.3).
    Anything else is returned as it is."""
    if not isinstance(el, dict):
        return el
    fix = {}
    for k in _NUMBERS:
        v = el.get(k)
        if isinstance(v, str):
            try:
                n = float(v.strip())
            except ValueError:
                continue
            if n == n and n not in (float('inf'), float('-inf')):
                fix[k] = int(n) if n.is_integer() and k not in ('opacity',) else n
    return dict(el, **fix) if fix else el


def coerce_design(design):
    """A design with each element's numbers-as-text made numbers."""
    if not isinstance(design, dict) or not isinstance(design.get('elements'), list):
        return design
    els = [coerce_numbers(e) for e in design['elements']]
    if all(a is b for a, b in zip(els, design['elements'])):
        return design
    return dict(design, elements=els)


def _drawn(design):
    """The elements drawing doesn't leave off for a value that isn't a
    number: the checks measure what is drawn, and an unreadable place made
    them throw and fail the build (bug hunt 49.2)."""
    els = (coerce_numbers(el) for el in (design or {}).get('elements', []) or [])
    return [el for el in els if isinstance(el, dict) and not bad_numbers(el)]


def alpha_of(el):
    """An element's opacity, 0-1 (unset is opaque)."""
    try:
        a = float(1.0 if el.get('opacity') is None else el['opacity'])
    except (TypeError, ValueError):
        return 1.0
    return min(max(a, 0.0), 1.0) if a == a else 1.0


def _draw_element(c, el, g, H, live, lines):
    kind = el.get('type')
    x, y, w, h = el_rect(g, el)
    X, Ytop = x * inch, H - y * inch
    alpha = alpha_of(el)
    c.setFillAlpha(alpha)
    if kind in ('rect', 'ellipse') and w > 0 and h > 0:
        # no colour at all is black, as shapes always were; '' or 'none' is no fill
        fill = el['color'] if 'color' in el else (None if el.get('stroke') else '#000000')
        fill = None if fill in ('', 'none') else fill
        stroke = _stroke(c, el, alpha)
        if fill:
            c.setFillColor(HexColor(fill), alpha=alpha)
        if fill or stroke:
            if kind == 'rect':
                c.rect(X, Ytop - h * inch, w * inch, h * inch,
                       stroke=1 if stroke else 0, fill=1 if fill else 0)
            else:
                c.ellipse(X, Ytop - h * inch, X + w * inch, Ytop,
                          stroke=1 if stroke else 0, fill=1 if fill else 0)
    elif kind == 'rule' and w > 0:
        c.setStrokeColor(HexColor(el.get('color') or '#000000'), alpha=alpha)
        c.setLineWidth(rule_weight(el))
        mid = Ytop - rule_weight(el) / 2.0
        c.line(X, mid, X + w * inch, mid)
    elif kind == 'barcode' and w > 0 and h > 0:
        draw_barcode(c, el, X, Ytop, w * inch, h * inch)
    elif kind == 'image' and drawable_art(el.get('src')) and w > 0 and h > 0:
        img = ImageReader(engine._upright(art_file(el['src'])))  # as the browser shows it
        iw, ih = img.getSize()
        turn = turn_of(el)
        if turn in (90, 270):
            iw, ih = ih, iw                  # fitted as it will stand once turned
        dw, dh, ox, oy = image_fit(iw, ih, w * inch, h * inch, el)
        p = c.beginPath()
        p.rect(X, Ytop - h * inch, w * inch, h * inch)
        c.clipPath(p, stroke=0, fill=0)
        if turn:
            # about the centre of where the turned picture sits; clockwise
            # on the page is a negative turn in PDF space
            c.translate(X + ox + dw / 2.0, Ytop - oy - dh / 2.0)
            c.rotate(-turn)
            uw, uh = (dh, dw) if turn in (90, 270) else (dw, dh)
            c.drawImage(img, -uw / 2.0, -uh / 2.0, uw, uh, mask='auto')
        else:
            c.drawImage(img, X + ox, Ytop - oy - dh, dw, dh, mask='auto')
    elif kind == 'vector' and w > 0 and h > 0:
        draw_vector(c, el, X, Ytop, w * inch, h * inch)
    elif kind == 'field' and w > 0 and h > 0:
        draw_field(c, el, X, Ytop, w * inch, h * inch,
                   (live(x, y, w, h) or False) if live else False, alpha, sheet_h=H)
    elif kind == 'text' and font_file(el.get('font')):
        layout = text_layout(el)
        lines[el.get('id', '')] = [ln for ln, _, _, _ in layout]
        c.translate(X, Ytop)
        if el.get('rotate') == 90:                        # reads top to bottom
            c.rotate(-90)
        c.setFillColor(HexColor(el.get('color') or '#000000'), alpha=alpha)
        for line, dx, base, words in layout:
            for run, x in (words or [(line, dx)]):
                t = c.beginText(x, -base)
                t.setFont(font_name(el['font']), el['size'])
                t.setCharSpace(el.get('tracking', 0.0))
                t.textOut(run)
                c.drawText(t)


def _stroke(c, el, alpha):
    """Set a shape's outline, if it has one; return whether it does."""
    col = el.get('stroke')
    try:
        sw = float(el.get('stroke_w', 1.0))
    except (TypeError, ValueError):
        sw = 1.0
    if not col or sw <= 0:
        return False
    c.setStrokeColor(HexColor(col), alpha=alpha)
    c.setLineWidth(sw)
    return True


def rule_weight(el):
    """A rule's thickness in points."""
    try:
        return min(max(float(el.get('weight', 1.0)), 0.1), 36.0)
    except (TypeError, ValueError):
        return 1.0


# ---- fillable boxes ---------------------------------------------------------------
# A `field` on a page design is a box a reader can type into or tick in the PDF
# (a character sheet): `kind` 'line' (one line of text), 'area' (several lines)
# or 'check' (a checkbox, a square of the smaller side). Every output prints its
# `look` ('underline', 'box' or 'none', in `color` at `stroke_w` points); the
# screen PDF, the plain print PDF and the designer's fillable sheet also make it
# a live form field (`live` in `draw_elements`), the press-ready PDF never does
# (PDF/X forbids them). Boxes with the same `name` are one field shown in
# several places, so a value typed into one shows in all. What a reader types is
# set in `face` ('sans', 'serif', 'mono': the fonts every PDF viewer has, as a
# form's own fonts can't be relied on) at `size` points in `ink`.

FIELD_KINDS = ('line', 'area', 'check')
FIELD_LOOKS = ('underline', 'box', 'none')
FIELD_FACES = {'sans': 'Helvetica', 'serif': 'Times-Roman', 'mono': 'Courier'}
FIELD_NAME_MAX = 60


def field_kind(el):
    k = el.get('kind')
    return k if k in FIELD_KINDS else 'line'


def field_look(el):
    look = el.get('look')
    if look in FIELD_LOOKS:
        return 'box' if look == 'underline' and field_kind(el) == 'check' else look
    return 'underline' if field_kind(el) == 'line' else 'box'


def field_size(el):
    """The typed text's size in points."""
    try:
        return min(max(float(el.get('size', 10)), 4.0), 48.0)
    except (TypeError, ValueError):
        return 10.0


def field_name(el):
    """A box's form-field name: its `name`, tidied (a dot would make it a
    child of another field in the PDF), or its id when it has none."""
    raw = ' '.join(str(el.get('name') or '').replace('.', ' ').split())[:FIELD_NAME_MAX].strip()
    return raw or str(el.get('id') or 'field')


def _hex(col, dflt):
    try:
        return HexColor(col or dflt)
    except (TypeError, ValueError):
        return HexColor(dflt)


def draw_field(c, el, X, Ytop, bw, bh, live, alpha=1.0, sheet_h=None):
    """A fillable box at (X, Ytop) in points, `bw` by `bh`: its printed look,
    then, when `live`, the form field over it (cut to the page `live` gives,
    when it is a (left, top, right, bottom) box in sheet inches, y down from
    the top of a sheet `sheet_h` points high)."""
    kind = field_kind(el)
    if kind == 'check':
        bw = bh = min(bw, bh)
    look = field_look(el)
    try:
        sw = min(max(float(el.get('stroke_w', 0.75)), 0.0), 12.0)
    except (TypeError, ValueError):
        sw = 0.75
    if look != 'none' and sw > 0:
        c.setStrokeColor(_hex(el.get('color'), '#000000'), alpha=alpha)
        c.setLineWidth(sw)
        if look == 'underline':
            c.line(X, Ytop - bh + sw / 2.0, X + bw, Ytop - bh + sw / 2.0)
        else:
            c.rect(X + sw / 2.0, Ytop - bh + sw / 2.0, bw - sw, bh - sw, stroke=1, fill=0)
    if live:
        x0, x1, y0, y1 = X, X + bw, Ytop - bh, Ytop
        if isinstance(live, tuple):            # the page's trim: (l, t, r, b), inches, y down
            x0, x1 = max(x0, live[0] * inch), min(x1, live[2] * inch)
            if sheet_h is not None:
                y0 = max(y0, sheet_h - live[3] * inch)
                y1 = min(y1, sheet_h - live[1] * inch)
        if x1 - x0 > 0.5 and y1 - y0 > 0.5:
            add_live_field(c, el, x0, y0, x1 - x0, y1 - y0)


def add_live_field(c, el, x, y, w, h):
    """Make a form field at (x, y) (its lower left in the canvas's current
    coordinates) `w` by `h` points. Every box of one name becomes a widget of
    one field (a parent with kids), so they share a value; a name used for a
    checkbox and for text keeps the two apart."""
    from reportlab.pdfbase.pdfdoc import PDFArray, PDFDictionary, PDFName, PDFString
    kind = field_kind(el)
    name = field_name(el)
    reg = c.__dict__.setdefault('_ts_fields', {})
    want = kind == 'check'
    if name in reg and reg[name]['check'] != want:
        # the other kind has this name: take "Name (tick)", or "(tick 2)" if
        # that too is a field of the other kind (a writer may have used it)
        tag, n = 'tick' if want else 'text', 1
        while True:
            alt = f'{name} ({tag}{"" if n == 1 else f" {n}"})'
            if alt not in reg or reg[alt]['check'] == want:
                break
            n += 1
        name = alt
    form = c.acroForm
    got = []
    add_annot = c._addAnnotation
    c._addAnnotation = lambda a, *k, **kw: (got.append(a), add_annot(a, *k, **kw))[1]
    try:
        ink = _hex(el.get('ink'), '#000000')
        if kind == 'check':
            form.checkbox(name=name, x=x, y=y, size=min(w, h), relative=True, borderWidth=0,
                          fillColor=None, borderColor=None, textColor=ink,
                          buttonStyle='check', fieldFlags='', tooltip=name)
        else:
            form.textfield(name=name, x=x, y=y, width=w, height=h, relative=True,
                           borderWidth=0, fillColor=None, borderColor=None, textColor=ink,
                           fontName=FIELD_FACES.get(el.get('face'), 'Helvetica'),
                           fontSize=field_size(el), maxlen=0, tooltip=name,
                           fieldFlags='multiline' if kind == 'area' else '')
    finally:
        del c._addAnnotation                    # back to the class's own
    ref = form.fields.pop()
    widget = got[-1].dict
    entry = reg.get(name)
    if entry is None:
        kids = PDFArray([])
        pd = {'T': PDFString(name), 'Kids': kids}
        for k in ('FT', 'V', 'DV', 'Ff', 'TU', 'DA'):
            if k in widget:
                pd[k] = widget[k]
        if kind == 'check':
            pd['V'] = PDFName('Off')
        pref = c._doc.Reference(PDFDictionary(pd))
        form.fields.append(pref)
        entry = reg[name] = {'kids': kids, 'ref': pref, 'check': kind == 'check'}
    for k in ('T', 'FT', 'V', 'DV', 'Ff', 'TU', 'MaxLen'):
        widget.pop(k, None)
    widget['Parent'] = entry['ref']
    entry['kids'].sequence.append(ref)


def has_fields(design):
    """Whether a design has a fillable box that prints."""
    return any(isinstance(el, dict) and el.get('type') == 'field' and not el.get('hidden')
               for el in (design or {}).get('elements', []))


def field_names(design):
    """The names of a design's fillable boxes, in the order they appear."""
    return [field_name(el) for el in (design or {}).get('elements', [])
            if isinstance(el, dict) and el.get('type') == 'field' and not el.get('hidden')]


def field_count(design):
    """How many form fields a design makes: boxes sharing a name are one (a
    checkbox and a text box of one name are two)."""
    return len({(field_name(el), field_kind(el) == 'check')
                for el in (design or {}).get('elements', [])
                if isinstance(el, dict) and el.get('type') == 'field' and not el.get('hidden')})


# ---- the ISBN barcode -----------------------------------------------------------
# EAN-13, the barcode on a book's back cover: the ISBN-13 itself, with an
# optional five-digit add-on (EAN-5) to its right - the price code, which
# IngramSpark expects (90000 means "no price printed"). Encoded here rather
# than with ReportLab's widget so the editor can draw exactly the same bars:
# `barcode_parts` is served to it as JSON.

_L = ('0001101', '0011001', '0010011', '0111101', '0100011',
      '0110001', '0101111', '0111011', '0110111', '0001011')
_R = tuple(''.join('1' if b == '0' else '0' for b in code) for code in _L)
_G = tuple(code[::-1] for code in _R)
_PARITY13 = ('LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG',
             'LGGLLG', 'LGGGLL', 'LGLGLG', 'LGLGGL', 'LGGLGL')
_PARITY5 = ('GGLLL', 'GLGLL', 'GLLGL', 'GLLLG', 'LGGLL',
            'LLGGL', 'LLLGG', 'LGLGL', 'LGLLG', 'LLGLG')
_MM = 72.0 / 25.4                       # points per millimetre
BARCODE_MIN_MODULE = 0.8 * 0.33 / 25.4  # inches: EAN-13 at 80%, the smallest it allows
BARCODE_MIN_BARS = 0.5                  # inches of bar: shorter is a gamble at the till

# The most elements a design may have, and its size as JSON: far past any
# template (the busiest converts to 18), short of a design no one could edit.
MAX_ELEMENTS = 400
MAX_JSON = 1_000_000


def isbn13(raw):
    """(the ISBN-13 as 13 digits, None) or (None, why not). Takes an ISBN-13
    or an ISBN-10 (turned into its 978 form), with or without hyphens."""
    digits = ''.join(ch for ch in str(raw or '') if ch.isdigit() or ch in 'xX')
    if len(digits) == 10:
        body = digits[:9]
        if not body.isdigit():
            return None, 'An ISBN-10 has nine digits and a check character.'
        tens = sum((10 - i) * int(d) for i, d in enumerate(body))
        check = (11 - tens % 11) % 11
        if digits[9].upper() != ('X' if check == 10 else str(check)):
            return None, 'That ISBN-10 has the wrong check digit.'
        digits = '978' + body
        return digits + str(_ean_check(digits)), None
    if len(digits) != 13 or not digits.isdigit():
        return None, 'An ISBN has 13 digits (or 10, for an old one).'
    if not digits.startswith(('978', '979')):
        return None, 'A book ISBN starts 978 or 979.'
    if int(digits[12]) != _ean_check(digits[:12]):
        return None, 'That ISBN has the wrong check digit - one of the numbers is mistyped.'
    return digits, None


def _ean_check(twelve):
    return (10 - sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(twelve)) % 10) % 10


def _ean13_modules(code):
    left = ''.join({'L': _L, 'G': _G}[par][int(d)]
                   for par, d in zip(_PARITY13[int(code[0])], code[1:7]))
    right = ''.join(_R[int(d)] for d in code[7:])
    return '101' + left + '01010' + right + '101'


def _ean5_modules(five):
    d = [int(ch) for ch in five]
    par = _PARITY5[(3 * (d[0] + d[2] + d[4]) + 9 * (d[1] + d[3])) % 10]
    return '1011' + '01'.join({'L': _L, 'G': _G}[p][x] for p, x in zip(par, d))


def barcode_parts(el, w_in, h_in):
    """What a barcode box draws, in inches from its top-left (y down):
    {'bars': [[x, y, w, h]], 'texts': [[text, x, baseline, size, anchor]],
     'error': None or why the ISBN can't be used}, and 'warning' when the box is
    small enough that the code may not scan. With no usable ISBN it is the plain
    reserve: an empty box, captioned unless `caption` is false."""
    out = {'bars': [], 'texts': [], 'error': None}
    raw = str(el.get('isbn') or '').strip()
    if not raw:
        if el.get('caption', True):
            out['texts'].append(['ISBN / barcode area', w_in / 2.0, h_in / 2.0 + 2 / 72.0,
                                 7.5, 'middle'])
        return out
    code, err = isbn13(raw)
    addon = ''.join(ch for ch in str(el.get('addon') or '') if ch.isdigit())
    if not err and addon and len(addon) != 5:
        err = 'The price code is five digits (90000 for none).'
    if err:
        out['error'] = err
        return out
    main = _ean13_modules(code)
    extra = _ean5_modules(addon) if addon else ''
    # quiet zones (11 and 7 modules), a 9-module gap before the add-on
    span = 11 + len(main) + (9 + len(extra) if extra else 0) + 7
    pad = 0.08
    m = min(0.33 * _MM / 72.0, (w_in - 2 * pad) / span)   # module width, inches; 100% at most
    digits = m * 9 * 72.0 / 1.0                             # digit size in points, ~9 modules
    size = min(max(digits * 0.95, 6.0), 10.0)
    top = pad + size / 72.0 * 1.25                          # room for "ISBN ..." above
    bar_h = h_in - top - pad - size / 72.0 * 1.15           # room for the digits below
    # a box resized too small: below 80% of the standard module (the least
    # EAN-13 allows) or with stubby bars it may not scan; with no room for bars
    # at all it can't be drawn
    need_w = span * BARCODE_MIN_MODULE + 2 * pad
    need_h = h_in - bar_h + BARCODE_MIN_BARS
    if bar_h <= 0:
        out['error'] = ('The box is too small for a barcode: make it at least '
                        f'{need_w:.2f}" wide and {need_h:.2f}" tall.')
        return out
    if m < BARCODE_MIN_MODULE - 1e-9:
        out['warning'] = ('The box is too narrow for a barcode that scans reliably: make it at '
                          f'least {need_w:.2f}" wide.')
    elif bar_h < BARCODE_MIN_BARS - 1e-9:
        out['warning'] = ('The bars are too short to scan reliably: make the box at least '
                          f'{need_h:.2f}" tall.')
    x0 = (w_in - span * m) / 2.0 + 11 * m
    out['texts'].append(['ISBN ' + code, x0 + len(main) * m / 2.0, pad + size / 72.0 * 0.95,
                         size, 'middle'])
    guards = set(range(0, 3)) | set(range(45, 50)) | set(range(92, 95))
    for i, j in _runs(main):                                # guard bars run 5 modules longer
        out['bars'].append([x0 + i * m, top, (j - i) * m, bar_h + (m * 5 if i in guards else 0)])
    base = top + bar_h + size / 72.0 * 0.95
    out['texts'].append([code[0], x0 - m * 4, base, size, 'middle'])
    out['texts'].append([code[1:7], x0 + m * (3 + 21), base, size, 'middle'])
    out['texts'].append([code[7:], x0 + m * (50 + 21), base, size, 'middle'])
    if extra:
        ax = x0 + (len(main) + 9) * m
        lift = size / 72.0 * 1.15                           # its digits sit above its bars
        for i, j in _runs(extra):
            out['bars'].append([ax + i * m, top + lift, (j - i) * m, bar_h + m * 5 - lift])
        out['texts'].append([addon, ax + len(extra) * m / 2.0, top + lift - size / 72.0 * 0.25,
                             size, 'middle'])
    return out


def _runs(pattern):
    """(start, end) of each run of dark modules in a bar pattern."""
    i = 0
    while i < len(pattern):
        if pattern[i] == '1':
            j = i
            while j < len(pattern) and pattern[j] == '1':
                j += 1
            yield i, j
            i = j
        else:
            i += 1


def barcode_font(el):
    """The face a barcode's digits and label are set in: its own, or the first
    regular face in the library."""
    if font_file(el.get('font')):
        return el['font']
    lib = sorted(f for f in os.listdir(FONT_DIR)
                 if f.lower().endswith('.ttf') and font_file(f)) if FONT_DIR else []
    return next((f for f in lib if 'Regular' in f), lib[0] if lib else None)


def draw_barcode(c, el, X, Ytop, bw, bh):
    """The barcode box: white, outlined in grey while it is only a reserve (as
    the template wraps draw it), with the EAN-13 in black once it has an ISBN."""
    parts = barcode_parts(el, bw / inch, bh / inch)
    plain = not parts['bars']
    c.setFillColorRGB(1, 1, 1)
    if plain and el.get('outline', True):
        c.setStrokeGray(0.6)
        c.setLineWidth(0.6)
        c.rect(X, Ytop - bh, bw, bh, stroke=1, fill=1)
    else:
        c.rect(X, Ytop - bh, bw, bh, stroke=0, fill=1)
    c.setFillGray(0.55 if plain else 0.0)
    for bx, by, bw_, bh_ in parts['bars']:
        c.rect(X + bx * inch, Ytop - (by + bh_) * inch, bw_ * inch, bh_ * inch, stroke=0, fill=1)
    face = barcode_font(el)
    if not face:
        return
    for text, tx, base, size, _ in parts['texts']:
        t = c.beginText(X + tx * inch - pdfmetrics.stringWidth(text, font_name(face), size) / 2.0,
                        Ytop - base * inch)
        t.setFont(font_name(face), size)
        t.setCharSpace(0)
        t.textOut(text)
        c.drawText(t)


def reserve_box(el):
    """(x, y, w, h) relative to its panel if `el` is the engine's barcode reserve
    kept as drawing: one white rectangle with a thin grey outline, of the BARCODE
    size - what "Customise this design" makes of a template's reserve."""
    if el.get('type') != 'vector' or el.get('fill') or len(el.get('ops') or []) != 1:
        return None
    # a design from the data folder can hold anything: an op that isn't the
    # shape this looks for is "not a reserve", never an error (one damaged
    # design took the whole Projects page down)
    try:
        return _reserve_box(el)
    except (IndexError, KeyError, TypeError, AttributeError, ValueError):
        return None


def _reserve_box(el):
    op = el['ops'][0]
    st = op[-1]
    if op[0] != 'path' or st.get('fill') != '#ffffff' or st.get('stroke') != '#999999':
        return None
    pts = [(sg[1], sg[2]) for sg in op[1] if sg[0] in ('M', 'L')]
    if not pts:
        return None
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    if abs(x1 - x0 - engine.BARCODE[0]) > 0.01 or abs(y1 - y0 - engine.BARCODE[1]) > 0.01:
        return None
    base_x = el.get('x', 0) if 'cx' not in el else None
    if base_x is None:
        return None
    return base_x + x0, el.get('y', 0) + y0, x1 - x0, y1 - y0


# ---- designs saved by older versions ------------------------------------------------

def upgrade(design):
    """A design saved before 1.3.0, brought up to date; anything else unchanged.

    Before 1.3.0 there was no `barcode` element. The designer's own box was a
    white `rect` labelled "Barcode area" (1.2.5-1.2.9), and "Customise this
    design" kept a template's reserve as a grey-outlined `vector` with its
    "ISBN / barcode area" caption as a separate text (1.2.7-1.2.9). Either
    becomes a `barcode` element, so it can take an ISBN and the designer's
    checks find it. Each prints as it did: the plain rect without an outline
    or caption, the template's reserve with both. A design that already has a
    barcode (one added in 1.3.0 beside the old box) is left alone, so the two
    aren't stacked."""
    if not isinstance(design, dict) or not isinstance(design.get('elements'), list):
        return design
    design = coerce_design(design)
    els = design['elements']
    if any(isinstance(e, dict) and e.get('type') == 'barcode' for e in els):
        return design
    out = [dict(e) if isinstance(e, dict) else e for e in els]
    for i, el in enumerate(out):
        if (isinstance(el, dict) and el.get('type') == 'rect' and el.get('label') == 'Barcode area'
                and not el.get('fill') and not el.get('stroke')
                and str(el.get('color', '')).lower() in ('#ffffff', '#fff')):
            bc = {k: v for k, v in el.items() if k not in ('type', 'color', 'stroke', 'stroke_w')}
            bc.update(type='barcode', caption=False, outline=False, isbn='', addon='', locked=True)
            out[i] = bc
            return dict(design, elements=out)
    for i, el in enumerate(out):
        box = reserve_box(el) if isinstance(el, dict) else None
        if not box:
            continue
        bx, by, bw, bh = box
        cap = next((t for t in out if isinstance(t, dict) and t.get('type') == 'text'
                    and t.get('text') == 'ISBN / barcode area' and t.get('anchor') == el.get('anchor')
                    and 'cx' not in t
                    and bx <= t.get('x', 0) + t.get('w', 0) / 2.0 <= bx + bw
                    and by <= t.get('y', 0) <= by + bh), None)
        if cap is None:
            continue
        ids = {e.get('id') for e in out if isinstance(e, dict)}
        out[i] = {'id': 'barcode' if 'barcode' not in ids else el.get('id', 'barcode'),
                  'type': 'barcode', 'anchor': el.get('anchor', 'back'),
                  'x': round(bx, 6), 'y': round(by, 6), 'w': round(bw, 6), 'h': round(bh, 6),
                  'font': cap.get('font'), 'locked': True, 'label': 'Barcode area',
                  'caption': not cap.get('hidden'), 'isbn': '', 'addon': ''}
        if el.get('hidden'):
            out[i]['hidden'] = True
        out.remove(cap)
        return dict(design, elements=out)
    return design


def _vscale(el, bw, bh):
    """Scale from a vector element's own drawing (`vw` x `vh` inches) to its box."""
    try:
        vw, vh = float(el.get('vw') or 0), float(el.get('vh') or 0)
    except (TypeError, ValueError):
        vw = vh = 0.0
    return (bw / (vw * inch) if vw > 0 else 1.0), (bh / (vh * inch) if vh > 0 else 1.0)


def _canvas_colours(c, colours):
    """A gradient's colours as the canvas would set them: a shading bypasses
    the canvas's colour hook, so a red-to-blue gradient stayed DeviceRGB in a
    black-and-white press build and passed its checks (bug hunt 47.3). Two
    that come out in different colour spaces (a colour interior turns only the
    neutral one into K) are kept as they were set."""
    enforce = getattr(c, '_enforceColorSpace', None)
    if enforce is None:
        return colours
    from reportlab.lib.colors import CMYKColor
    out = [enforce(x) for x in colours]
    if len({isinstance(x, CMYKColor) for x in out}) > 1:
        return colours
    return out


def draw_vector(c, el, X, Ytop, bw, bh):
    """A `vector` element: shapes a template drew, kept as its own paths.

    `ops` are in inches from the box's top-left (y down) at the size `vw` x `vh`
    they were drawn at; a resized box stretches the paths but not the line
    widths, as the editor does. Each op carries its own fill / stroke style:
        ['path', [['M', x, y], ['L', x, y], ['C', x1, y1, x2, y2, x, y], ['Z']], style]
        ['ellipse', cx, cy, rx, ry, style]
        ['grad', x, y, w, h, top colour, bottom colour, y of top, y of bottom, style]
    """
    sx, sy = _vscale(el, bw, bh)

    def P(x, y):
        return X + float(x) * inch * sx, Ytop - float(y) * inch * sy

    for op in el.get('ops') or []:
        if not isinstance(op, list) or not op or not isinstance(op[-1], dict):
            continue
        st = op[-1]
        try:
            c.saveState()
            fill, stroke = st.get('fill'), st.get('stroke')
            op_a = alpha_of(el)
            # a ReportLab colour sets its own alpha, so the alpha goes in with it
            if fill:
                c.setFillColor(HexColor(fill), alpha=op_a * float(st.get('fa', 1.0)))
            if stroke:
                c.setStrokeColor(HexColor(stroke), alpha=op_a * float(st.get('sa', 1.0)))
                c.setLineWidth(float(st.get('lw', 1.0)))
                c.setLineCap(int(st.get('cap', 0)))
                c.setLineJoin(int(st.get('join', 0)))
                if st.get('dash'):
                    c.setDash([float(v) for v in st['dash']])
            if op[0] == 'path':
                p = c.beginPath()
                for seg in op[1]:
                    if seg[0] == 'M':
                        p.moveTo(*P(seg[1], seg[2]))
                    elif seg[0] == 'L':
                        p.lineTo(*P(seg[1], seg[2]))
                    elif seg[0] == 'C':
                        p.curveTo(*P(seg[1], seg[2]), *P(seg[3], seg[4]), *P(seg[5], seg[6]))
                    elif seg[0] == 'Z':
                        p.close()
                c.drawPath(p, stroke=1 if stroke else 0, fill=1 if fill else 0)
            elif op[0] == 'ellipse':
                cx, cy = P(op[1], op[2])
                rx, ry = float(op[3]) * inch * sx, float(op[4]) * inch * sy
                c.ellipse(cx - rx, cy - ry, cx + rx, cy + ry,
                          stroke=1 if stroke else 0, fill=1 if fill else 0)
            elif op[0] == 'grad':
                x0, y0 = P(op[1], op[2])
                x1, y1 = P(float(op[1]) + float(op[3]), float(op[2]) + float(op[4]))
                p = c.beginPath()
                p.rect(x0, y1, x1 - x0, y0 - y1)
                c.clipPath(p, stroke=0, fill=0)
                c.setFillAlpha(op_a * float(st.get('fa', 1.0)))
                c.linearGradient(x0, P(0, op[7])[1], x0, P(0, op[8])[1],
                                 _canvas_colours(c, [HexColor(op[5]), HexColor(op[6])]),
                                 extend=True)
        except (TypeError, ValueError, IndexError, KeyError):
            pass                         # a malformed op is skipped, not the wrap
        finally:
            c.restoreState()


def stand_in_art(path):
    """A generated placeholder for cover art (a dusk sky, a sun, hills), so the
    designer has something to place before the writer uploads their own."""
    if os.path.exists(path):
        return path
    from PIL import Image, ImageDraw
    w, h = 1200, 1800
    im = Image.new('RGB', (1, h))
    for yy in range(h):
        t = yy / h
        im.putpixel((0, yy), (int(40 + 180 * t), int(50 + 90 * t), int(110 - 40 * t)))
    im = im.resize((w, h))
    d = ImageDraw.Draw(im)
    d.ellipse((w * 0.3, h * 0.45, w * 0.7, h * 0.45 + w * 0.4), fill=(250, 214, 140))
    d.polygon([(0, h), (0, h * 0.72), (w * 0.35, h * 0.62), (w * 0.7, h * 0.74),
               (w, h * 0.66), (w, h)], fill=(30, 26, 40))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    im.save(path)
    return path


# ---- a design as a book's cover (phase B) -----------------------------------------

def has_spine_text(design):
    return any(el.get('type') == 'text' and el.get('anchor') == 'spine' and not el.get('hidden') and
               str(el.get('text', '')).strip() for el in design.get('elements', []))


def summary(g, design):
    """What `engine.build_cover_wrap` reports about a wrap, for a designed one, so
    the print package's page and spec sheet read it the same way."""
    return {'wrap_w': round(g['wrap_w'], 3), 'wrap_h': round(g['wrap_h'], 3),
            'spine_w': round(g['spine_w'], 4), 'spine_text': has_spine_text(design),
            'binding': g['binding'], 'front': 'design',
            'wrap': round(g['wrap'], 4), 'hinge': round(g['hinge'], 4),
            'flap': round(g['flap'], 4), 'panel_w': round(g['panel_w'], 4)}


def front_trim(g):
    """The finished front cover on the sheet, in inches (x, y, w, h; y down): the
    trim, not the panel - on a jacket the panel is the board, a little larger;
    on a case whose board is narrower than the pages, the board is all there is."""
    return (g['front_x'], g['edge'] + g.get('board_ext', 0.0),
            min(g['trim_w'], g['panel_w']), g['trim_h'])


def missing(design):
    """[(what, [names])] for what a design names that isn't there any more: a
    text box whose font has left the library isn't printed at all, nor is a
    picture whose file has gone - so the checks have to say so."""
    fonts, damaged, pictures, unreadable = set(), set(), set(), set()
    for el in design.get('elements', []):
        if not isinstance(el, dict) or el.get('hidden'):
            continue
        if bad_numbers(coerce_numbers(el)):          # draw_elements leaves it off (48.5)
            unreadable.add(str(el.get('label') or el.get('id') or el.get('type') or '?'))
        elif el.get('type') == 'text' and not font_file(el.get('font')) \
                and (el.get('text') or '').strip():
            name = os.path.basename(str(el.get('font') or '')) or '(no font)'
            (damaged if _font_path(el.get('font')) else fonts).add(name)
        elif el.get('type') == 'image' and el.get('src') and not drawable_art(el.get('src')):
            pictures.add(os.path.basename(str(el['src'])))
    out = []
    if fonts:
        out.append(('Text left off the cover - its font is not in the font library',
                    sorted(fonts)))
    if damaged:
        out.append(('Text left off the cover - its font file is damaged and can’t be '
                    'loaded (add it to the font library again)', sorted(damaged)))
    if pictures:
        out.append(('Pictures left off the cover - the file is gone or can’t be read',
                    sorted(pictures)))
    if unreadable:
        out.append(('Layers left off the cover - a size, place or opacity isn’t a number '
                    '(open the design and save it again)', sorted(unreadable)))
    return out


def text_off_page(design, g):
    """The text boxes of a page design that run past its trim: a long title
    in a fixed-size box wraps on down through what is under it and off the
    page, where print and the ebook cut it (bug hunt 47.4)."""
    out = []
    x0, y0 = g['edge'], g['edge']
    x1 = g['wrap_w'] - g['edge']
    y1 = g['wrap_h'] - g['edge']
    eps = 0.01
    for el in _drawn(design):
        if (not isinstance(el, dict) or el.get('hidden') or el.get('type') != 'text'
                or not (el.get('text') or '').strip()):
            continue
        try:
            bx, by, bw, bh = text_bbox(g, el)
        except Exception:
            continue
        if bx < x0 - eps or by < y0 - eps or bx + bw > x1 + eps or by + bh > y1 + eps:
            out.append(label_text(el))
    return out


def asset_stamp(design):
    """The state of the files a design draws (its pictures and fonts): what a
    cached render of it must also be keyed on, or it kept showing a picture
    after the file had gone (bug hunt 35.14)."""
    out = []
    for el in _drawn(design):
        if not isinstance(el, dict):
            continue
        for key, find in (('src', art_file), ('font', font_file)):
            name = el.get(key)
            if not name:
                continue
            path = find(name)
            try:
                st = os.stat(path) if path else None
            except OSError:
                st = None
            out.append([str(name), path, st and st.st_mtime_ns, st and st.st_size])
    return out


def glyphs_missing(design):
    """Characters of the design's text boxes that their own fonts don't have:
    they print blank, so the package checks say so (a missing font file is
    `missing`'s business)."""
    out = set()
    for el in _drawn(design):
        if not isinstance(el, dict) or el.get('hidden') or el.get('type') != 'text':
            continue
        text = el.get('text') or ''
        if not text.strip() or not font_file(el.get('font')):
            continue
        try:
            cmap = getattr(pdfmetrics.getFont(font_name(el['font'])).face, 'charToGlyph', None)
        except Exception:
            continue
        if not cmap:
            continue
        for ch in set(text):
            if ch.isspace() or ord(ch) < 32 or ch in engine.INVISIBLE_CHARS:
                continue
            if ord(ch) not in cmap:
                out.add(ch)
    return ''.join(sorted(out))


def placed_images(design, g):
    """[(path, w, h)] in inches for every picture in a design that can be drawn - what
    a resolution check measures each one against."""
    out = []
    for el in _drawn(design):
        if el.get('type') != 'image' or el.get('hidden'):
            continue
        path = drawable_art(el.get('src'))
        _, _, w, h = el_rect(g, el)
        if path and w > 0 and h > 0:
            z = zoom_of(el)
            # a quarter-turned picture spends its width on the box's height
            out.append((path, h * z, w * z) if turn_of(el) in (90, 270) else (path, w * z, h * z))
    return out


def short_of_bleed(design, g, sides='lrtb'):
    """The names of the pictures and shapes that reach the trim but stop short
    of the sheet's edge on one of `sides` (l, r, t, b): where the cut wanders,
    a sliver of what is under them shows. A book page bleeds on its outer
    side, top and bottom only (bug hunt 51.2), a cover all round."""
    e, W, H = g['edge'], g['wrap_w'], g['wrap_h']
    near, sheet = 0.02, 0.005
    out = []
    for el in _drawn(design):
        if el.get('hidden') or el.get('type') not in ('image', 'rect', 'ellipse'):
            continue
        x0, y0, w, h = el_rect(g, el)
        x1, y1 = x0 + w, y0 + h
        if (('l' in sides and e + near > x0 > sheet and x1 > e)
                or ('r' in sides and W - e - near < x1 < W - sheet and x0 < W - e)
                or ('t' in sides and e + near > y0 > sheet and y1 > e)
                or ('b' in sides and H - e - near < y1 < H - sheet and y0 < H - e)):
            if el.get('label'):
                out.append(str(el['label']))
            elif el.get('type') == 'image':
                out.append(f'Picture: {el.get("src")}')
            else:
                out.append('Ellipse' if el.get('type') == 'ellipse' else 'Shape')
    return out


def print_warnings(design, g):
    """The designer's print warnings a package must carry too (its checks list,
    static/wrap_designer.js pictureChecks and the barcode error): a barcode
    whose ISBN can't be used prints no bars, and a picture or shape that reaches
    the trim but stops short of the bleed shows a sliver where the cut wanders."""
    out = []
    for el in _drawn(design):
        if el.get('hidden'):
            continue
        if el.get('type') == 'barcode':
            _, _, w, h = el_rect(g, el)
            err = barcode_parts(el, max(w, 0.2), max(h, 0.2)).get('error')
            if err:
                out.append(f'Barcode: {err} The box prints with no bars - fix the ISBN '
                           'in the Wrap designer.')
    short = short_of_bleed(design, g)
    if short:
        out.append('Reaches the edge but stops short of the bleed, so a sliver of what is '
                   'underneath may show where it is cut: ' + ', '.join(short))
    # text across a fold or the trim: the designer's "Outside the safe zone"
    # (bug hunt 46.10), which the package used to leave out
    if not g.get('page'):
        outside = [label_text(el) for el in _drawn(design)
                   if el.get('type') == 'text' and not el.get('hidden')
                   and el.get('anchor', 'sheet') != 'sheet' and _outside_safe(g, el)]
        if outside:
            out.append('Outside the safe zone, so it may be trimmed or fall on a fold: '
                       + ', '.join(outside) + '. Move it in the Wrap designer.')
    return out


def label_text(el):
    """A text element's name in a warning, as the designer gives it."""
    if el.get('label'):
        return str(el['label'])
    return '"' + str(el.get('text', ''))[:28] + '"'


def text_bbox(g, el):
    """A text element's box on the sheet (x, y, w, h; inches, y down), measured
    the way static/wrap_designer.js bbox measures it."""
    x, y, _, _ = el_rect(g, el)
    lines = break_lines(el)
    step = el['size'] * (el.get('leading') or 1.2)
    blank = blank_of(el)
    h = sum(step * (1.0 if ln.strip() else blank) for ln in lines) / 72.0
    if el.get('w'):
        # the box, and past it any word too long to break: it is drawn whole,
        # out past the box's side, where the checks have to see it (49.5)
        w = el['w']
        lo, hi = 0.0, w * 72.0
        for ln, dx, _b, _words in text_layout(el):
            if ln.strip():
                lw = line_width(ln, el)
                lo, hi = min(lo, dx), max(hi, dx + lw)
        x, w = x + lo / 72.0, (hi - lo) / 72.0
    else:
        w = max([line_width(ln, el) for ln in lines] + [0.0]) / 72.0
        if el.get('align') == 'center':
            x -= w / 2.0
        elif el.get('align') == 'right':
            x -= w
    if el.get('rotate') == 90:
        rx, ry, _, _ = el_rect(g, el)
        return rx - h, ry, h, w
    return x, y, w, h


def _outside_safe(g, el):
    """Whether a panel-anchored text element leaves its safe zone (the
    designer's safeBox: WRAP_SAFE in from trim and folds, the spine's own)."""
    try:
        bx, by, bw, bh = text_bbox(g, el)
    except Exception:
        return False
    s = engine.WRAP_SAFE
    a = el.get('anchor')
    ox, _ = origin(g, a)
    pw = panel_width(g, a)
    inset = min(engine.WRAP_SPINE_SAFE, pw / 2.0) if a == 'spine' else s
    x0, x1 = ox + inset, ox + pw - inset
    mid = bx + bw / 2.0
    if g.get('flap') and mid < g['back_x']:
        x0, x1 = g['edge'] + s, g['back_x'] - s
    elif g.get('flap') and mid > g['front_x'] + g['panel_w']:
        x0 = g['front_x'] + g['panel_w'] + s
        x1 = g['front_x'] + g['panel_w'] + g['flap'] - s
    y0, y1 = g['edge'] + s, g['edge'] + g['panel_h'] - s
    eps = 0.005
    return bx < x0 - eps or bx + bw > x1 + eps or by < y0 - eps or by + bh > y1 + eps


def render_front(design, dims, out_path, dpi=300):
    """The front cover of a design as a JPG: page 1 of the book, the ebook's cover
    and the store listing all use it, the way they use uploaded cover art."""
    import tempfile
    import fitz
    from PIL import Image
    g = engine.wrap_geometry(dims)
    fd, tmp = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        build_pdf(design, dims, tmp)
        x, y, w, h = front_trim(g)
        with fitz.open(tmp) as doc:
            pix = doc[0].get_pixmap(dpi=dpi, alpha=False,
                                    clip=fitz.Rect(x * 72, y * 72, (x + w) * 72, (y + h) * 72))
            im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            # The panel rarely starts on a whole pixel, and the clip rounds out to
            # take the partial one: trim back to exactly the trim at this dpi.
            im.crop((0, 0, min(im.width, round(w * dpi)),
                     min(im.height, round(h * dpi)))).save(out_path, 'JPEG', quality=92)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return out_path


# ---- a design as a page inside the book (#74 Phase 6b) ----------------------------
# A page design is the same document laid out on one interior page: a sheet the
# book's trim plus 0.125" all round. Its elements anchor to `front`, which on a
# page geometry is the trimmed page (so the designer's own tools, which place
# things on the front panel, work unchanged), and a `fill` covers the whole
# sheet. All four edges carry bleed because a design can land on either side:
# on a right-hand page its left bleed falls into the spine and isn't printed, on
# a left-hand page its right. The book stores its designs as `page_designs`:
# [{"name": "handout-1", "elements": [...], "saved": "..."}].

#
# A two-page spread (#74 Phase 6c) is one design `"spread": true` over a left
# and a right page: the sheet is two trims wide plus the bleed all round, the
# fold down its middle. It is a wrap with no spine: `back` is the left page,
# `front` the right one, so a page design turned into a spread keeps its
# elements on the right page; a `fill` covers its own page out to the bleed
# (and to the fold), `sheet` the whole spread.

PAGE_BLEED = 0.125
PAGE_SAFE = 0.375          # in from the trim: clear of the cut and of the gutter
PAGE_NAME_MAX = 40


def page_geometry(trim_w, trim_h, bleed=PAGE_BLEED, spread=False):
    """A page design's sheet in the keys the designer and `el_rect` read: one
    panel (the page) with nothing beside it; with `spread`, two panels meeting
    at the fold (`spine_x`, no spine width)."""
    b = float(bleed)
    if spread:
        return {'page': True, 'spread': True, 'bleed': b, 'edge': b,
                'trim_w': trim_w, 'trim_h': trim_h, 'panel_w': trim_w, 'panel_h': trim_h,
                'back_x': b, 'front_x': b + trim_w, 'spine_x': b + trim_w, 'spine_w': 0.0,
                'wrap_w': 2 * trim_w + 2 * b, 'wrap_h': trim_h + 2 * b,
                'hinge': 0.0, 'flap': 0.0, 'board_ext': 0.0, 'wrap': 0.0,
                'spine_text': False, 'binding': 'page'}
    return {'page': True, 'bleed': b, 'edge': b, 'trim_w': trim_w, 'trim_h': trim_h,
            'panel_w': trim_w, 'panel_h': trim_h, 'front_x': b, 'back_x': b,
            'spine_x': b, 'spine_w': 0.0, 'wrap_w': trim_w + 2 * b, 'wrap_h': trim_h + 2 * b,
            'hinge': 0.0, 'flap': 0.0, 'board_ext': 0.0, 'wrap': 0.0,
            'spine_text': False, 'binding': 'page'}


def is_spread(design):
    """Whether a page design is a two-page spread."""
    return bool(isinstance(design, dict) and design.get('spread'))


def design_geometry(design, trim_w, trim_h):
    """The sheet a page design is drawn on: one page, or a spread."""
    return page_geometry(trim_w, trim_h, spread=is_spread(design))


def page_name(raw):
    """A page design's name as the manuscript writes it (`~~~ page src="…"`):
    lower case letters, digits and hyphens; '' when nothing usable is left."""
    s = re.sub(r'[^a-z0-9]+', '-', str(raw or '').strip().lower()).strip('-')
    return s[:PAGE_NAME_MAX].strip('-')


def find_page(designs, name):
    """The design called `name` in a book's `page_designs`, or None."""
    key = page_name(name)
    for d in designs or []:
        if isinstance(d, dict) and key and page_name(d.get('name')) == key:
            return d
    return None


def build_page_pdf(design, trim_w, trim_h, out_path, under=None):
    """A page design alone, as a one-page PDF with its bleed: the designer's
    proof (a spread on one sheet, both pages side by side). Returns
    {element id: lines}, as `build_pdf` does. `under(canvas, g)`, when given,
    draws first, beneath every element."""
    g = design_geometry(design, trim_w, trim_h)
    W, H = g['wrap_w'] * inch, g['wrap_h'] * inch
    b = g['bleed'] * inch
    c = rl_canvas.Canvas(out_path, pagesize=(W, H))
    c.setTrimBox((b, b, W - b, H - b))
    c.setBleedBox((0, 0, W, H))
    if under:
        under(c, g)
    lines = draw_elements(c, design, g, H)
    c.showPage()
    c.save()
    return lines


def on_half(g, half):
    """`draw_elements`' `live` for one page of a sheet: a fillable box belongs
    to the page its middle is on (a spread's `half` 'left' or 'right'; any box
    on a single page)."""
    # the answer is the page's trim on the sheet (inches, y down), which the
    # field is cut to: a box over the fold gets a field cut at the fold, and
    # one past the trim stops at the paper's edge, not outside the page, as
    # it did (bug hunt 42.6)
    b = g['bleed']
    top, bottom = b, g['wrap_h'] - b
    if not half:
        return lambda x, y, w, h: (b, top, g['wrap_w'] - b, bottom)
    fold = g['spine_x']
    if half == 'left':
        return lambda x, y, w, h: (b, top, fold, bottom) if x + w / 2.0 < fold else False
    return lambda x, y, w, h: ((fold, top, g['wrap_w'] - b, bottom)
                               if x + w / 2.0 >= fold else False)


def build_sheet_pdf(design, trim_w, trim_h, out_path, title=''):
    """A page design as a fillable sheet: trim size, no bleed, its boxes live
    form fields; a spread as its left page then its right."""
    g = design_geometry(design, trim_w, trim_h)
    W, H = trim_w * inch, trim_h * inch
    b = g['bleed'] * inch
    c = rl_canvas.Canvas(out_path, pagesize=(W, H))
    if title:
        c.setTitle(title)
    for half in (('left', 'right') if is_spread(design) else (None,)):
        c.saveState()
        clip = c.beginPath()
        clip.rect(0, 0, W, H)
        c.clipPath(clip, stroke=0, fill=0)
        c.translate(-b - (W if half == 'right' else 0), -b)
        draw_elements(c, design, g, g['wrap_h'] * inch, live=on_half(g, half))
        c.restoreState()
        c.showPage()
    c.save()
    return out_path


def render_page(design, trim_w, trim_h, out_path, dpi=200, under=None):
    """A page design's trimmed page as a JPG: the ebook's image page and the
    designer's proof picture. A spread is one picture of both pages."""
    import tempfile
    import fitz
    from PIL import Image
    g = design_geometry(design, trim_w, trim_h)
    tw = g['wrap_w'] - 2 * g['bleed']
    fd, tmp = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        build_page_pdf(design, trim_w, trim_h, tmp, under=under)
        b = g['bleed']
        with fitz.open(tmp) as doc:
            pix = doc[0].get_pixmap(dpi=dpi, alpha=False, clip=fitz.Rect(
                b * 72, b * 72, (b + tw) * 72, (b + trim_h) * 72))
            im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            im.crop((0, 0, min(im.width, round(tw * dpi)),
                     min(im.height, round(trim_h * dpi)))).save(out_path, 'JPEG', quality=90)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return out_path


def reaches_edge(design, g):
    """Whether anything drawn on a page design (a colour, a picture, a shape)
    reaches the trim: what a book printed without bleed may show a white
    sliver beside."""
    e, near = g['edge'], 0.02
    W, H = g['wrap_w'], g['wrap_h']
    for el in _drawn(design):
        if not isinstance(el, dict) or el.get('hidden') \
                or el.get('type') not in ('rect', 'ellipse', 'image', 'vector'):
            continue
        if el.get('fill'):
            return True
        x, y, w, h = el_rect(g, el)
        if w > 0 and h > 0 and (x < e + near or y < e + near
                                or x + w > W - e - near or y + h > H - e - near):
            return True
    return False


def page_words(design, trim_w=None, trim_h=None):
    """The words on a page design, top to bottom, for the ebook's alt text (a
    spread's left page before its right). Given the trim, a spread's box is
    placed by where it sits on the sheet: one dragged across the fold keeps
    its old anchor, so the anchor alone can put it on the wrong page."""
    texts = [el for el in _drawn(design)
             if isinstance(el, dict) and el.get('type') == 'text' and not el.get('hidden')
             and str(el.get('text', '')).strip()]
    if trim_w and trim_h:
        g = design_geometry(design, float(trim_w), float(trim_h))

        def key(el):
            try:
                x, y, w, _ = el_rect(g, el)
            except (TypeError, ValueError, KeyError):
                return (1, 0, 0)
            side = (0 if x + w / 2 < g['spine_x'] else 1) if is_spread(design) else 0
            return (side, y, x)
    else:
        def num(v):
            # a hand-edited "2" beside a 1 made the sort compare str and float
            try:
                return float(v)
            except (TypeError, ValueError):
                return 0.0

        def key(el):
            side = (0 if el.get('anchor') == 'back' else 1) if is_spread(design) else 0
            return (side, num(el.get('y', 0)), num(el.get('x', el.get('cx', 0))))
    texts.sort(key=key)
    return ' '.join(' '.join(str(el['text']).split()) for el in texts)
