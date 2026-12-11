"""Typesetting engine: manuscript + preset -> print-ready interior PDF.

Single-pass build. Page furniture (running heads + folios) is drawn at page
*end*, when we already know whether the page is a chapter opener or a
deliberately blank page, so no guessing or pre-pass is needed.

Imposition produced:
  * configurable trim with mirrored (gutter) margins
  * optional front matter (half title / title / copyright), unnumbered
  * arabic body folios beginning at 1 on the first body page
  * running heads: author on verso, title on recto; suppressed on openers/blanks
  * chapter openers, optionally forced to a recto page (blank verso inserted)
  * scene breaks, subheads, four chapter-open initial styles
  * embedded TrueType fonts (KDP / IngramSpark friendly)
"""

import contextvars
import hashlib
import logging
import os
import re
import math
import tempfile
import threading

try:
    import pyphen as _pyphen
    _HAVE_PYPHEN = True
except ImportError:
    _HAVE_PYPHEN = False

import matter as _matter
import bookindex as _bookindex
import ornaments as _orn
from manuscript import page_map_key as _ms_page_map_key
from manuscript import table_header_rows as _ms_table_header_rows
from manuscript import NAME as _MS_NAME
from manuscript import upper_for as _ms_upper_for
from manuscript import (_inline as _ms_inline_raw, book_anchors as _ms_book_anchors,
                        chapter_numbers as _ms_numbers,
                        map_block_texts as _ms_map_texts,
                        strip_index as _ms_strip_index,
                        book_targets as _ms_targets,
                        ANCHOR_TAG_RE as _MS_ANCHOR_TAG_RE,
                        PAGEREF_TAG_RE as _MS_PAGEREF_TAG_RE,
                        CELL_SEP as _MS_CELL, LINK_RE as _MS_LINK_RE,
                        link_sub as _ms_link_sub)


def _ms_inline(text, smartquotes=True):
    """Markup for text the engine inlines itself (a matter page, a byline, a
    tagline): an index marker there has nowhere to point, and the neutral tag
    is not paragraph markup, so it is taken out. A chapter's own blocks come
    already inlined and keep theirs (see `_apply_index_markers`)."""
    return _ms_strip_index(_ms_inline_raw(text, smartquotes))
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle as _RLParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer,
    PageBreak, Flowable, NextPageTemplate, Table, TableStyle, KeepTogether,
)
from reportlab.platypus.paragraph import Paragraph as _P
from reportlab.platypus.doctemplate import LayoutError, ActionFlowable
from reportlab.lib import colors as _colors

try:
    from PIL import Image as PILImage, ImageOps
    _HAVE_PIL = True
except Exception:
    _HAVE_PIL = False

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fonts')
# Cover art assets (background images, emblems/logos). App points this at the
# writable data dir; falls back to the repo folder in dev.
COVER_ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'covers', 'assets')
# Interior figures (~~~ figure src="…"). Same arrangement as the cover assets.
FIGURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'figures')

# The smallest text a style allows (`min_text_size`), for the build running on
# this thread: a large-print style sets 16pt, and every paragraph style made
# while it builds - the title and copyright pages, letters, telegrams, notes,
# whatever has a size of its own - is brought up to it, leading in proportion.
# Running heads and folios are drawn straight on the page and keep their own.
_FLOOR = threading.local()


class ParagraphStyle(_RLParagraphStyle):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        floor = getattr(_FLOOR, 'size', 0)
        if floor and 0 < self.fontSize < floor:
            grow = floor / self.fontSize
            self.fontSize = floor
            self.leading = self.leading * grow


# ---------------------------------------------------------------- cover helpers
def _num(v, default=0.0):
    """Best-effort float, for optional numeric template fields."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# The largest type a cover sets. The shrink-to-fit loops step down a point at
# a time, and a size of 1e18 (accepted as a finite number) never moved: no
# cover is taller than this, so nothing bigger can fit anyway.
_MAX_TYPE = 1000.0


def _type_cap(size):
    """A cover type size the shrink-to-fit loops can walk down from."""
    return min(size, _MAX_TYPE) if size == size else _MAX_TYPE


def _cover_asset_path(name):
    """Resolve a cover-asset filename against the asset dir, font dir, or abs path."""
    if not name:
        return None
    if os.path.isabs(name):
        return name
    for base in (COVER_ASSET_DIR, FONT_DIR):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return os.path.join(COVER_ASSET_DIR, name)   # default (may not exist yet)


def _hex(s):
    """'#rrggbb' / '#rgb' -> reportlab Color. Falls back to black."""
    s = str(s).lstrip('#')
    if len(s) == 3:
        s = ''.join(c * 2 for c in s)
    try:
        return _colors.Color(int(s[0:2], 16) / 255.0,
                             int(s[2:4], 16) / 255.0,
                             int(s[4:6], 16) / 255.0)
    except Exception:
        return _colors.black


# While a front panel is painted, the trim's safe area across it (left, right):
# every line the design families set there - title, byline, kicker - is held
# inside it. A byline was drawn at its template size whatever its length, and
# a long one ran across the spine fold or off the sheet. Thread-local, like
# _FLOOR: builds run on the app's worker threads.
_FRONT = threading.local()


def _front_fit(x_lo, x_hi, text, font, size, tracking):
    """(size, tracking) for a line that may use x_lo..x_hi, inside the front
    panel's safe area when one is being painted."""
    bounds = getattr(_FRONT, 'bounds', None)
    if not bounds or not text:
        return size, tracking
    return _fit_line(text, font, size, x_hi - x_lo, tracking, min_size=min(size, 5.0))


def _source(canv, role=None, text='', **kw):
    """Tell a recording canvas (Customise, wrap_convert.Recorder) what the lines
    drawn next were set from: the writer's own text, before it was broken into
    lines, so the conversion keeps that rather than rebuilding it from the
    drawn pieces. `role=None` ends the piece. A real canvas has no such hook."""
    hook = getattr(canv, 'source_text', None)
    if hook:
        hook(role, text, **kw)


def _tracked_centre(canv, cx, y, text, font, size, tracking=0.0):
    """Draw letterspaced text centred on cx at baseline y."""
    text = cover_clean(text or '')
    if not text:
        return
    bounds = getattr(_FRONT, 'bounds', None)
    if bounds:
        half = min(cx - bounds[0], bounds[1] - cx)
        size, tracking = _front_fit(cx - half, cx + half, text, font, size, tracking)
        if _line_w(text, font, size, tracking) > 2 * half > 0:
            # still too wide at the smallest size: what fits is drawn and the
            # wrap told, or the line ran across the spine (bug hunt 46.5)
            text = _break_overlong([text], font, size, 2 * half, tracking)[0].rstrip()
            _FRONT.over = True
    w = stringWidth(text, font, size) + tracking * max(len(text) - 1, 0)
    to = canv.beginText(cx - w / 2.0, y)
    to.setFont(font, size)
    to.setCharSpace(tracking)
    to.textOut(text)
    canv.drawText(to)


def _fit_line(text, font, size, max_w, tracking=0.0, min_size=5.0):
    """(size, tracking) that set one line of text within max_w: as given when
    it fits, else scaled down together - no smaller than min_size, tracking
    dropped last. A byline, an imprint or a spine line drawn at its template
    size ran off the panel, across a fold or into the barcode reserve."""
    def width(sz, tr):
        return stringWidth(text, font, sz) + tr * max(len(text) - 1, 0)
    if not text or max_w <= 0 or width(size, tracking) <= max_w:
        return size, tracking
    k = max_w / width(size, tracking)
    nsz = max(size * k, min_size)
    ntr = tracking * nsz / size
    if width(nsz, ntr) > max_w:
        ntr = 0.0
    return nsz, ntr


def _line_w(text, font, size, tracking=0.0):
    """A line's set width with its letterspacing."""
    return stringWidth(text, font, size) + tracking * max(len(text) - 1, 0)


def _break_overlong(lines, font, size, max_w, tracking=0.0):
    """Lines with any still wider than max_w cut between letters: the last
    resort for a word too long for its frame at the smallest size allowed,
    which would otherwise print across the border."""
    def wide(s):
        return stringWidth(s, font, size) + tracking * max(len(s) - 1, 0)
    out = []
    for ln in lines:
        while len(ln) > 1 and wide(ln) > max_w:
            n = len(ln) - 1
            while n > 1 and wide(ln[:n]) > max_w:
                n -= 1
            out.append(ln[:n])
            ln = ln[n:].lstrip()
        out.append(ln)
    return out


# Characters a cover line is set without: a soft hyphen, zero-width space or
# joiner and a stray byte-order mark have no width and no business printing,
# and ReportLab drew them as they came (a soft hyphen as a visible `-`)
INVISIBLE_CHARS = '\u00ad\u200b\u2060\ufeff'

# The book's language for capitals (bug hunt 43.3): set by each entry point
# that draws a book's words - the interior build, a wrap and every cover panel
# painter, since a cover preview reaches a painter without either build.
_CAPS_LANG = contextvars.ContextVar('ts_caps_lang', default='')


def _use_lang(meta):
    from epub import book_lang
    _CAPS_LANG.set(book_lang(meta) if meta else '')


def _up(text):
    """`text` in capitals as the book's language writes them."""
    return _ms_upper_for(text, _CAPS_LANG.get())

_INVISIBLE_RE = re.compile('[' + INVISIBLE_CHARS + ']')
# where a cover line may break: white space, but not the no-break spaces
# (`10\u00a0kg` stays together, and keeps its own width)
_BREAK_RE = re.compile(r'[^\S\u00a0\u2007\u202f]+')


def cover_clean(text):
    """Cover text with the invisible characters taken out."""
    return _INVISIBLE_RE.sub('', str(text))


def _wrap_tracked(text, font, size, max_w, tracking=0.0):
    """Word-wrap text to max_w, honouring the tracking already applied."""
    out = []
    for para in (cover_clean(text).splitlines() or ['']):
        words = [w for w in _BREAK_RE.split(para) if w]
        if not words:
            out.append('')
            continue
        cur = ''
        for wd in words:
            trial = (cur + ' ' + wd).strip()
            w = stringWidth(trial, font, size) + tracking * max(len(trial) - 1, 0)
            if w <= max_w or not cur:
                cur = trial
            else:
                out.append(cur)
                cur = wd
        if cur:
            out.append(cur)
    return out


def _diamond(canv, cx, cy, r):
    p = canv.beginPath()
    p.moveTo(cx, cy + r)
    p.lineTo(cx + r, cy)
    p.lineTo(cx, cy - r)
    p.lineTo(cx - r, cy)
    p.close()
    canv.drawPath(p, stroke=0, fill=1)


_FONT_LOCK = threading.Lock()


def font_for(path):
    """Register a .ttf with ReportLab under a name of its own; return that name.

    ReportLab keeps the first font registered under a name for the life of the
    process and ignores any later one, and it hands a second file whose face has
    the same internal name the first file's font. So a name has to stand for one
    file as it is now: its path, size and modification time. A file replaced in
    the library gets a new name, two covers or styles drawn at once on the
    threaded server can't take each other's faces, and a face is registered once
    however many requests want it (the lock: a font object swapped mid-render
    loses the subset that render was building). Raises if the file won't load.
    """
    path = os.path.abspath(path)
    st = os.stat(path)
    key = hashlib.sha1(f'{os.path.normcase(path)}|{st.st_size}|{st.st_mtime_ns}'
                       .encode('utf-8')).hexdigest()[:10]
    name = f'TS-{os.path.splitext(os.path.basename(path))[0]}-{key}'
    with _FONT_LOCK:
        if name not in pdfmetrics.getRegisteredFontNames():
            font = TTFont(name, path)
            held = getattr(pdfmetrics, '_dynFaceNames', {}).get(font.face.name)
            if held is not None:
                # another file - or this path before it was replaced - holds
                # the internal name: ReportLab would hand back its face
                font.face.name += b'-' + key.encode('ascii')
            pdfmetrics.registerFont(font)
    return name


def cover_fonts_missing(tpl):
    """The font files a cover template names that aren't in the library: the
    cover is then set in the book's own faces instead, so the checks say so."""
    out = []
    for role in ('display', 'serif', 'italic'):
        fname = (tpl.get('fonts') or {}).get(role)
        if fname and not os.path.exists(
                fname if os.path.isabs(fname) else os.path.join(FONT_DIR, fname)):
            out.append(fname)
    return sorted(set(out))


_READABLE = {}


def decode_image(src):
    """Decode an image file (a path or a file object) all the way through,
    raising if it can't be, and return its format: Pillow's verify() reads
    only the header, so a JPEG cut off part way passed it. A JPEG is decoded
    at an eighth of its size, which still reads every byte of it.

    load() alone skips what verify() checked (bug hunt 37.8): a PNG's chunk
    checksums, IDAT's among them, are verified as well, and every frame of
    an animated GIF/PNG/WebP is decoded, not just the first."""
    start = src.tell() if hasattr(src, 'tell') else None
    with PILImage.open(src) as im:
        fmt = im.format
        if fmt == 'JPEG':
            im.draft(im.mode, (max(1, im.size[0] // 8), max(1, im.size[1] // 8)))
        im.load()
        for i in range(1, getattr(im, 'n_frames', 1) or 1):
            im.seek(i)
            im.load()
    if fmt == 'PNG':
        if start is not None:
            src.seek(start)
        with PILImage.open(src) as im:
            im.verify()
    return fmt


def picture_unreadable(path):
    """True for a file that is there but isn't a picture anything can draw (cut
    short, damaged, or not an image at all). Such a file was left off a cover, or
    printed as a "missing image" box, while every check called it present."""
    try:
        st = os.stat(path)
    except OSError:
        return False                 # not there: the "missing" checks say so
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _READABLE:
        try:
            from reportlab.lib.utils import ImageReader
            iw, ih = ImageReader(path).getSize()
            # decoded all the way through, a JPEG too: one cut short went
            # into the PDF whole yet was decoded when turned upright or
            # scaled down - a missing-image box - and the ebook shipped the
            # broken bytes (bug hunt 35.8)
            if _HAVE_PIL:
                try:
                    decode_image(path)
                except PILImage.DecompressionBombError:
                    pass             # merely very large: that is not damage
            _READABLE[key] = iw > 0 and ih > 0
        except Exception:
            _READABLE[key] = False
    return not _READABLE[key]


def cover_art_missing(tpl):
    """The pictures a cover template names (its background art and emblems)
    that are gone or can't be read: the cover is drawn without them."""
    tpl = tpl or {}
    names = [((tpl.get('background') or {}).get('image') or '').strip()]
    ems = tpl.get('emblems')
    names += [(em.get('image') or '').strip() for em in ems or []
              if isinstance(em, dict)] if isinstance(ems, list) else []
    out = []
    for name in names:
        if not name:
            continue
        path = _cover_asset_path(name)
        if not path or not os.path.exists(path) or picture_unreadable(path):
            out.append(os.path.basename(name))
    return sorted(set(out))


def figures_missing(ms, preset):
    """The figure files a book names (its `~~~ figure` blocks and its style's
    chapter-opening art) that aren't in the figure library, or can't be read.
    Each prints as a "missing image" box, which is easy to miss in a long proof."""
    want = [chapter_art_src(preset)]
    no_src = False
    for ch in ms.get('chapters', []):
        for block in ch.get('blocks', []):
            if block[0] == 'doc_block' and len(block) >= 3 \
                    and block[2].get('_type') == 'figure':
                src = (block[2].get('src') or '').strip()
                # a figure with no src prints a "missing image" box too
                no_src = no_src or not src
                want.append(src)
    out = sorted({s for s in want if s and (not _figure_asset_path(s)
                                             or picture_unreadable(_figure_asset_path(s)))})
    return out + (['(no src)'] if no_src else [])


def _section(preset, key):
    """A style's settings group as a dict: a damaged style's `null` (or any
    other non-object) reads as empty, so the library-wide checks that ask every
    style what it names (deleting a figure) never fail on one bad style."""
    v = (preset or {}).get(key)
    return v if isinstance(v, dict) else {}


def scene_image_src(preset):
    """The picture a style marks scene breaks with, or '' (another type)."""
    sb = _section(preset, 'scene_break')
    return str(sb.get('image') or '').strip() if sb.get('type') == 'image' else ''


def scene_image_path(preset):
    """Where the scene-break picture is, or None. The figure library first; the
    font folder after it, where styles had to keep one before there was a
    figure library."""
    name = scene_image_src(preset)
    if not name:
        return None
    if os.path.isabs(name):
        return name if os.path.exists(name) else None
    for folder in (FIGURE_DIR, FONT_DIR):
        p = os.path.join(folder, name)
        if os.path.exists(p):
            return p
    return None


def scene_image_missing(preset):
    """The scene-break picture's name if it is gone or can't be read: the
    breaks then print the glyph instead, which a proof reader won't notice."""
    name = scene_image_src(preset)
    path = scene_image_path(preset)
    return os.path.basename(name) if name and (not path or picture_unreadable(path)) else ''


def _register_cover_fonts(tpl, interior):
    """Register the cover template's own faces; fall back to the interior fonts."""
    files = tpl.get('fonts', {})
    out = {}
    for role in ('display', 'serif', 'italic'):
        fname = files.get(role)
        if not fname:
            continue
        path = fname if os.path.isabs(fname) else os.path.join(FONT_DIR, fname)
        if os.path.exists(path):
            try:
                out[role] = font_for(path)
            except Exception:
                pass
    out.setdefault('serif', interior.get('regular', 'Times-Roman'))
    out.setdefault('display', out['serif'])
    out.setdefault('italic', interior.get('italic', 'Times-Italic'))
    return out


def cover_glyphs_missing(meta, cf):
    """Characters of the cover's words that its faces don't have.

    `cover_fonts_missing` only asks whether a font file is there; a title in a
    script the face doesn't cover (`星海` in a Latin display face) printed as
    blank boxes or nothing at all, and every check passed. Only embedded
    TrueType faces are read; the standard PDF fonts are left alone."""
    from reportlab.pdfbase import pdfmetrics as _pm
    words = {
        'display': ' '.join(meta.get(k) or '' for k in ('title', 'subtitle', 'cover_accent',
                                                      'author', 'cover_collection',
                                                      'cover_kicker')),
        'serif': ' '.join(meta.get(k) or '' for k in ('cover_blurb', 'cover_jacket_blurb',
                                                    'cover_author_bio', 'cover_studio',
                                                    'publisher', 'cover_epigraph',
                                                    'cover_collection', 'author')),
        # the kicker, tagline and epigraph are set in the italic face
        'italic': ' '.join(meta.get(k) or '' for k in ('cover_kicker', 'cover_epigraph',
                                                     'epigraph')),
    }
    missing = set()
    for role, text in words.items():
        name = cf.get(role)
        try:
            face = getattr(_pm.getFont(name), 'face', None)
        except Exception:
            continue
        cmap = getattr(face, 'charToGlyph', None)
        if not cmap:
            continue
        for ch in set(text) | set(_up(text)):
            if ch.isspace() or ord(ch) < 32:
                continue
            if ord(ch) not in cmap:
                missing.add(ch)
    return ''.join(sorted(missing))


def _face_cmap(name):
    """The code points an embedded TrueType face has, or None (a standard PDF
    font, or one that can't be read: not checked)."""
    from reportlab.pdfbase import pdfmetrics as _pm
    try:
        return getattr(getattr(_pm.getFont(name), 'face', None), 'charToGlyph', None) or None
    except Exception:
        return None


def text_glyphs_missing(manuscript, fonts, head_font=None, meta=None):
    """Characters of the book's text that its body face has no letter for, and
    of its chapter titles that the heading face lacks: ReportLab draws the
    face's empty glyph (a box, or nothing), and the font checks only asked
    whether the font loaded. Emphasis set in a bold or italic file that does
    have the letter is not told apart: the body face is the one most text is in."""
    import html as _html
    tag = re.compile(r'<[^>]*>')
    body, heads = set(), set()

    def add(into, s):
        into.update(_html.unescape(tag.sub('', s or '')))
    chapters = (manuscript or {}).get('chapters') or []
    for ch in chapters:
        for key in ('title', 'byline', 'tagline'):
            add(heads if key == 'title' else body, ch.get(key) or '')
        part = ch.get('part') or {}
        add(heads, part.get('title') or '')
        for n in ch.get('notes') or []:
            add(body, n.get('text') if isinstance(n, dict) else str(n))
    _ms_map_texts(chapters, lambda t, _ch: (add(body, t), t)[1])
    # the front and back matter pages (a Foreword, say) are set in the body
    # face too, and were never read (bug hunt 51.3)
    for _sec in _matter.present(meta or {}):
        add(body, (meta or {}).get(_sec['key']) or '')
    missing = set()
    for chars, face in ((body, fonts.get('regular')), (heads, head_font or fonts.get('regular'))):
        cmap = _face_cmap(face)
        if not cmap:
            continue
        for ch in chars:
            if ch.isspace() or ord(ch) < 32 or ch in INVISIBLE_CHARS or ord(ch) in cmap:
                continue
            if 0xE000 <= ord(ch) <= 0xF8FF:      # the parser's own private markers
                continue
            missing.add(ch)
    return ''.join(sorted(missing))


# ---------------------------------------------------------------- cover panels
# The designed cover is drawn into an arbitrary rectangle so the same code paints
# a standalone front cover (page 1 of the interior) and the front panel of a full
# print wrap (back + spine + front + bleed).

def _pal_color(tpl, name):
    """Resolve a palette key (e.g. 'gold') or a literal hex to a Color."""
    pal = tpl.get('palette', {})
    v = pal.get(name, name)
    return _hex(v if isinstance(v, str) else '#000000')


def _paint_gradient(canv, pal, x, y, w, h):
    """Fill a rect with the vertical background gradient (solid base as a safety net)."""
    canv.saveState()
    canv.setFillColor(_hex(pal.get('bg_bottom', '#080d15')))
    canv.rect(x, y, w, h, stroke=0, fill=1)
    try:
        p = canv.beginPath()
        p.rect(x, y, w, h)
        canv.clipPath(p, stroke=0, fill=0)
        canv.linearGradient(x, y + h, x, y,
                            [_hex(pal.get('bg_top', '#101a29')),
                             _hex(pal.get('bg_bottom', '#080d15'))],
                            extend=True)
    except Exception:
        pass
    canv.restoreState()


# Layout archetypes: each supplies vertical fractions for the title cluster and
# the epigraph. 'centered' is empty so the template's own y-values (and the six
# shipped covers) are used verbatim — fully backward-compatible.
_COVER_LAYOUTS = {
    'centered': {},
    'top':    {'collection_top': 0.90, 'kicker': 0.865, 'title': 0.805, 'epigraph': 0.30},
    'bottom': {'collection_top': 0.90, 'kicker': 0.475, 'title': 0.415, 'epigraph': 0.82},
    'band':   {'collection_top': 0.90, 'kicker': 0.585, 'title': 0.525, 'epigraph': 0.30},
}


_EXIF_ORIENTATION = 0x0112
_EXIF_TURNED = (5, 6, 7, 8)       # orientations stored a quarter-turn from upright


def _exif_orientation(im):
    try:
        return im.getexif().get(_EXIF_ORIENTATION, 1) or 1
    except Exception:
        return 1


def _upright(path):
    """What to hand ReportLab for an image file: the path, or an upright copy.

    A phone photo is usually stored sideways with an EXIF tag saying which way
    up it goes. The browser obeys the tag, so the writer sees the art upright in
    the app; ReportLab ignores it and prints it on its side. Only a file that
    carries a turn is decoded here — everything else goes through as the path.
    """
    if _HAVE_PIL:
        try:
            with PILImage.open(path) as im:
                deep = im.mode in ('I', 'F') or im.mode.startswith('I;')
                if _exif_orientation(im) == 1 and not deep:
                    return path
                out = ImageOps.exif_transpose(im)
                if deep:
                    # a 16-bit grey scan: ReportLab's RGB conversion clips
                    # every sample past 255, printing the midtones white
                    # (bug hunt 35.1). Scale it down to 8 bits first. The
                    # range comes from the mode, not the samples: judged by
                    # the brightest one, a dark scan that peaked at 255 went
                    # through unscaled and printed near white (bug hunt 37.4).
                    # 'I' and 'F' carry no depth; a PNG or 16-bit TIFF in
                    # 'I' is 16-bit, anything brighter than that is 32-bit.
                    hi = out.getextrema()[1]
                    if out.mode.startswith('I;16') or out.mode == 'I':
                        top = 65535 if hi <= 65535 else hi
                    else:
                        top = 65535 if hi > 255 else 255
                    if out.mode != 'F':
                        out = out.convert('I')
                    if top != 255:
                        out = out.point(lambda v: v * (255.0 / top))
                    out = out.convert('L')
                if out.mode == 'P' and 'transparency' in out.info:
                    # the turned copy is no longer a PNG to ReportLab, which then
                    # misread the alpha table as a palette and printed the
                    # missing-image box (bug hunt 35.6)
                    out = out.convert('RGBA')
                return out
        except Exception:
            pass
    return path


# A figure needs no more pixels than this many per inch of its printed size.
# Past half again that, it is scaled down before ReportLab gets it: a 12,000 px
# photo placed two inches wide made ReportLab hold the whole raster (and copies
# of it) for each one, enough to fail a build of a well-illustrated book.
FIGURE_MAX_DPI = 600


def _sized(path, w, h):
    """`_upright(path)`, scaled down when it has far more pixels than a
    w x h pt placement can use (see FIGURE_MAX_DPI)."""
    src = _upright(path)
    if not _HAVE_PIL or w <= 0 or h <= 0:
        return src
    im = None
    try:
        im = PILImage.open(src) if isinstance(src, str) else src
        need = (int(w / 72.0 * FIGURE_MAX_DPI) + 1, int(h / 72.0 * FIGURE_MAX_DPI) + 1)
        if im.size[0] <= need[0] * 1.5 and im.size[1] <= need[1] * 1.5:
            if im is not src:
                im.close()
            return src
        if im.format == 'JPEG':
            im.draft(im.mode, need)          # decode at a fraction of full size
        im.thumbnail(need, PILImage.LANCZOS)
        return im
    except Exception:
        if im is not None and im is not src:
            im.close()
        return src


def _draw_image_cover(canv, path, x0, y0, w, h, trim=None):
    """Draw an image cover-fit (fill then crop) into (x0,y0,w,h), clipped to the rect.
    Shared by the full-bleed background and the postcard family's inset panel.

    `trim` (x, y, w, h) is the visible panel inside a printed rectangle that
    runs further on one side than the other (a case's turn-in is on the
    fore-edge only): the art is centred on the panel, not the print, and grown
    just enough to still cover the print, so it doesn't drift toward the fold."""
    try:
        from reportlab.lib.utils import ImageReader
        ir = ImageReader(_upright(path))
        iw, ih = ir.getSize()
        if trim:
            cx, cy = trim[0] + trim[2] / 2.0, trim[1] + trim[3] / 2.0
        else:
            cx, cy = x0 + w / 2.0, y0 + h / 2.0
        # the half-extents round the centre the art has to reach
        hw = max(cx - x0, x0 + w - cx, 0.0)
        hh = max(cy - y0, y0 + h - cy, 0.0)
        scale = max(2 * hw / iw, 2 * hh / ih) if iw and ih else 1.0
        dw, dh = iw * scale, ih * scale                  # cover-fit: fill then crop
        canv.saveState()
        p = canv.beginPath()
        p.rect(x0, y0, w, h)
        canv.clipPath(p, stroke=0, fill=0)
        canv.drawImage(ir, cx - dw / 2.0, cy - dh / 2.0,
                       width=dw, height=dh, mask='auto')
        canv.restoreState()
    except Exception:
        pass


def _paint_cover_overlay(canv, title, author, tfont, afont, x0, y0, w, h, light=True):
    """Title + author over cover art, on a soft scrim so they stay readable.

    Shared by page 1 of an interior and the front panel of a wrap (#66), which
    is the point: a writer who turns the overlay on sees the same cover in the
    book and on the printer's proof. `light` describes the **art**, so the type
    goes white on a dark scrim over light art and black over dark art.
    """
    if not title and not author:
        return
    cx = x0 + w / 2.0
    ty = y0 + h * 0.30
    canv.saveState()
    canv.setFillColorRGB(0, 0, 0) if light else canv.setFillColorRGB(1, 1, 1)
    canv.setFillAlpha(0.32)
    band_h = h * 0.26
    canv.rect(x0, ty - band_h * 0.42, w, band_h, stroke=0, fill=1)
    canv.setFillAlpha(1)
    canv.setFillColorRGB(1, 1, 1) if light else canv.setFillColorRGB(0.06, 0.06, 0.06)
    tsize = min(34, w / max(len(title), 8) * 1.6) if title else 28
    # the guess from the letter count is measured in the real font: wide
    # letters (`Worldwide Waterways`) ran past the trim and into the spine.
    # Down to 14 pt it shrinks; past that the title takes more lines, upward.
    max_w = w * 0.86
    tsize, _ = _fit_line(title, tfont, tsize, max_w, 0.0, min_size=14.0)
    lines = (_wrap_tracked(title, tfont, tsize, max_w, 0.0)
             if title and stringWidth(title, tfont, tsize) > max_w else [title])
    canv.setFont(tfont, tsize)
    for i, ln in enumerate(lines):
        canv.drawCentredString(cx, ty + (len(lines) - 1 - i) * tsize * 1.1, ln)
    if author:
        asize, _ = _fit_line(author, afont, tsize * 0.5, max_w, 0.0, min_size=6.0)
        canv.setFont(afont, asize)
        canv.drawCentredString(cx, ty - tsize * 0.95, author)
    canv.restoreState()


def _mix(a, b, t):
    """Blend two '#rrggbb' colours, t of the way from a to b. Returns hex."""
    ca, cb = _hex(a), _hex(b)
    return '#%02x%02x%02x' % tuple(
        int(round(255 * ((1 - t) * x + t * y)))
        for x, y in ((ca.red, cb.red), (ca.green, cb.green), (ca.blue, cb.blue)))


def _lum(c):
    """Perceived lightness of a '#rrggbb' colour, 0..1."""
    col = _hex(c)
    return 0.2126 * col.red + 0.7152 * col.green + 0.0722 * col.blue


# The wrap around uploaded cover art has no template to take its colours from,
# so it takes them from the art: a back panel and spine in the average colour
# of the front, darkened until type sits on it safely. A neutral slate is the
# fallback when Pillow is missing or the file will not open - never a guess at
# a colour that isn't there.
_IMAGE_WRAP_BASE = '#2b3038'


def image_wrap_template(path):
    """A minimal cover template whose palette is sampled from uploaded art (#66).

    Only the wrap's *other* panels use it - the front is the art itself - so it
    carries what `_paint_back_panel`, `_paint_spine` and `_paint_flap` read and
    nothing else: a palette, a quiet border, and the collection/studio sizes.
    The art is averaged down to one colour and darkened, which is dull by
    design: the back of a commissioned cover should recede behind the blurb,
    and a saturated guess at "the cover's colour" is the kind of thing a writer
    would have to fix rather than ship.
    """
    base = _IMAGE_WRAP_BASE
    if path and os.path.exists(path) and _HAVE_PIL:
        try:
            with PILImage.open(path) as im:
                small = im.convert('RGB').resize((32, 48), PILImage.LANCZOS)
            px = list(small.getdata())
            n = len(px)
            base = '#%02x%02x%02x' % tuple(
                int(round(sum(c[i] for c in px) / n)) for i in range(3))
        except Exception:
            base = _IMAGE_WRAP_BASE
    bg_top = _mix(base, '#000000', 0.28)
    bg_bottom = _mix(base, '#000000', 0.52)
    dark = _lum(bg_bottom) < 0.45
    ink = '#f3f0e9' if dark else '#141414'
    return {
        'name': 'Uploaded cover art',
        'palette': {
            'bg_top': bg_top, 'bg_bottom': bg_bottom, 'ink': ink,
            'gold': _mix(ink, bg_bottom, 0.22),
            'teal': _mix(ink, bg_bottom, 0.34),
            'muted': _mix(ink, bg_bottom, 0.45),
        },
        'border': {'color': 'muted', 'inset': 0.42, 'gap': 0.055, 'line': 0.8,
                   'corner': 0.42, 'corner_line': 1.0},
        'collection': {'size': 10.5, 'tracking': 4.0, 'color': 'muted'},
        'title': {'color': 'ink'},
        'accent': {'color': 'muted'},
        'studio': {'size': 8.5, 'tracking': 2.4, 'color': 'muted'},
    }


def image_cover_check(path, w_in, h_in, dpi=300):
    """How uploaded cover art measures up to the panel it has to fill.

    Resolution is the one thing about a commissioned cover that only shows up
    in print: a 6x9" front plus bleed wants ~1875x2775 px at 300 dpi, and the
    same file that looked crisp on screen prints soft. Returns the numbers and
    a verdict, or `None` if the file cannot be read at all. Cover-fit scales by
    the *larger* of the two ratios and crops the rest, so the effective dpi is
    set by the tighter dimension.
    """
    if not (path and os.path.exists(path) and _HAVE_PIL):
        return None
    try:
        with PILImage.open(path) as im:
            iw, ih = im.size
            # decode it all: a truncated file has a readable header, and the
            # wrap painter would leave the picture off without a word
            im.load()
            if _exif_orientation(im) in _EXIF_TURNED:
                iw, ih = ih, iw          # measured the way up it prints
    except Exception:
        return None
    if not (iw and ih and w_in > 0 and h_in > 0):
        return None
    eff = min(iw / float(w_in), ih / float(h_in))
    return {'px': (iw, ih),
            'need': (int(math.ceil(w_in * dpi)), int(math.ceil(h_in * dpi))),
            'dpi': int(round(eff)), 'want_dpi': dpi,
            'panel': (round(w_in, 3), round(h_in, 3)),
            'ok': eff >= dpi - 1, 'soft': eff < dpi * 0.67}


def _front_art(meta):
    """The uploaded cover image a wrap should use as its front panel, or ''."""
    if (meta or {}).get('cover_mode') != 'image':
        return ''
    src = (meta or {}).get('cover_image') or ''
    return src if src and os.path.exists(src) else ''


def _paint_image_front(canv, cf, meta, x0, y0, w, h, trim):
    """Front panel from uploaded art: cover-fit over the whole bleed, then the title.

    `trim` is the trimmed panel - the part that survives the guillotine - and
    the overlay is centred on *that*, not on the printed rectangle, so the
    title sits where it does on the finished book rather than a bleed's width
    off-centre. The art itself runs to the outer edge, because anything short
    of that prints a white sliver when the trim wanders.
    """
    _draw_image_cover(canv, _front_art(meta), x0, y0, w, h, trim=trim)
    if not meta.get('cover_overlay'):
        return
    tx, ty, tw, th = trim
    _paint_cover_overlay(canv, meta.get('title', ''), meta.get('author', ''),
                         cf.get('display') or cf.get('serif'), cf.get('serif'),
                         tx, ty, tw, th,
                         light=meta.get('cover_color', 'light') == 'light')


def image_cover_fonts(preset):
    """The faces a wrap around uploaded art is set in: the book's own.

    Page 1 of the interior sets the overlay title in the preset's bold and the
    author in its regular, so the wrap's front panel has to as well, or the
    cover in the book and the cover on the printer's proof carry the same title
    in two different faces.
    """
    f = register_fonts(preset)
    return {'display': f['bold'], 'serif': f['regular'], 'italic': f['italic']}


def _paint_background(canv, tpl, x0, y0, w, h, bleed=None):
    """Optional full-bleed background inside (x0,y0,w,h): art image (cover-fit),
    edge vignette, then a flat colour overlay. Drawn over the base gradient and
    under the border + text, so the frame and type stay crisp on top of art.

    `bleed` is the printed rectangle round the trimmed panel (x, y, w, h) on a
    wrap: the art and the overlay run out to it, or the gradient underneath
    shows as a sliver when the cut wanders. The vignette stays keyed to the
    trim, so the finished book looks as it did, and carries its edge on out."""
    bg = tpl.get('background', {})
    if not isinstance(bg, dict) or not bg:
        return
    bx, by, bw, bh = bleed or (x0, y0, w, h)
    img = bg.get('image', '')
    if isinstance(img, str) and img.strip():
        path = _cover_asset_path(img.strip())
        if path and os.path.exists(path):
            _draw_image_cover(canv, path, bx, by, bw, bh,
                              trim=(x0, y0, w, h) if bleed else None)
    vig = _num(bg.get('vignette', 0))
    if vig > 0:
        _paint_vignette(canv, x0, y0, w, h, min(vig, 1.0), bleed)
    ov = bg.get('overlay', {})
    op = _num(ov.get('opacity', 0)) if isinstance(ov, dict) else 0.0
    if op > 0:
        canv.saveState()
        canv.setFillColor(_pal_color(tpl, ov.get('color', '#000000')))
        canv.setFillAlpha(min(op, 1.0))
        canv.rect(bx, by, bw, bh, stroke=0, fill=1)
        canv.setFillAlpha(1.0)
        canv.restoreState()


def _paint_vignette(canv, x0, y0, w, h, strength, bleed=None):
    """Soft edge-darkening: concentric translucent frame bands, darker at the edge.
    Each band is four non-overlapping strips, so alpha never double-composites.
    With a `bleed` rectangle round the panel, the outermost band's darkness also
    fills the margin between the two, so the edge of the trim is the edge of the art."""
    rings = 10
    canv.saveState()
    canv.setFillColorRGB(0, 0, 0)
    if bleed:
        bx, by, bw, bh = bleed
        canv.setFillAlpha(strength * 0.13)
        for rx, ry, rw, rh in ((bx, by, x0 - bx, bh),                      # left
                               (x0 + w, by, bx + bw - x0 - w, bh),         # right
                               (x0, y0 + h, w, by + bh - y0 - h),          # top
                               (x0, by, w, y0 - by)):                      # bottom
            if rw > 0 and rh > 0:
                canv.rect(rx, ry, rw, rh, stroke=0, fill=1)
    for i in range(rings):
        ta = i / float(rings)                            # 0 outer .. ->1 centre
        tb = (i + 1) / float(rings)
        alpha = strength * 0.13 * (1.0 - ta)             # outer bands darker
        if alpha <= 0.002:
            continue
        ax, ay = (w * 0.5) * ta, (h * 0.5) * ta
        bx, by = (w * 0.5) * tb, (h * 0.5) * tb
        canv.setFillAlpha(alpha)
        canv.rect(x0 + ax, y0 + ay, bx - ax, h - 2 * ay, stroke=0, fill=1)          # left
        canv.rect(x0 + w - bx, y0 + ay, bx - ax, h - 2 * ay, stroke=0, fill=1)      # right
        canv.rect(x0 + bx, y0 + h - by, w - 2 * bx, by - ay, stroke=0, fill=1)      # top
        canv.rect(x0 + bx, y0 + ay, w - 2 * bx, by - ay, stroke=0, fill=1)          # bottom
    canv.setFillAlpha(1.0)
    canv.restoreState()


def _paint_title_panel(canv, tpl, x0, y0, w, h):
    """Translucent panel behind the title cluster (layout 'band' / explicit 'panel').
    Keeps the title legible over background art regardless of the art's tones."""
    pn = tpl.get('panel', {})
    pn = pn if isinstance(pn, dict) else {}
    top = _num(pn.get('top', 0.66), 0.66)
    bot = _num(pn.get('bottom', 0.34), 0.34)
    opacity = _num(pn.get('opacity', 0.55), 0.55)
    b = tpl.get('border', {})
    inset = b.get('inset', 0.42) * inch
    gap = b.get('gap', 0.055) * inch
    px0 = x0 + inset + gap * 2
    px1 = x0 + w - inset - gap * 2
    py0 = y0 + h * min(top, bot)
    py1 = y0 + h * max(top, bot)
    canv.saveState()
    canv.setFillColor(_pal_color(tpl, pn.get('color', 'bg_bottom')))
    canv.setFillAlpha(min(max(opacity, 0.0), 1.0))
    canv.rect(px0, py0, px1 - px0, py1 - py0, stroke=0, fill=1)
    canv.setFillAlpha(1.0)
    canv.restoreState()


def _slot_xy(slot, x0, y0, w, h, tw, th, margin):
    """Lower-left corner for an emblem of size (tw,th) at a named slot."""
    slot = (slot or 'top-center').lower()
    if 'left' in slot:
        x = x0 + margin
    elif 'right' in slot:
        x = x0 + w - margin - tw
    else:
        x = x0 + (w - tw) / 2.0
    if 'top' in slot:
        y = y0 + h - margin - th
    elif 'bottom' in slot:
        y = y0 + margin
    else:
        y = y0 + (h - th) / 2.0
    return x, y


def _paint_emblems(canv, tpl, x0, y0, w, h):
    """Positioned image slots (logo, series badge, author mark) — fixed slots, not
    freeform placement. Drawn on top of the panel so a small mark reads clearly."""
    ems = tpl.get('emblems', [])
    if not isinstance(ems, list):
        return
    b = tpl.get('border', {})
    margin = (b.get('inset', 0.42) + 0.14) * inch
    from reportlab.lib.utils import ImageReader
    for em in ems:
        if not isinstance(em, dict):
            continue
        name = (em.get('image') or '').strip()
        if not name:
            continue
        path = _cover_asset_path(name)
        if not path or not os.path.exists(path):
            continue
        try:
            ir = ImageReader(_upright(path))
            iw, ih = ir.getSize()
            tw = max(_num(em.get('w', 0.7), 0.7), 0.1) * inch
            th = tw * (ih / iw) if iw else tw
            # no larger than the panel inside its margins: an 8" emblem in a
            # corner slot painted across the spine onto the back (bug hunt 46.8)
            k = min(1.0, max(w - 2 * margin, 1.0) / tw, max(h - 2 * margin, 1.0) / th)
            tw, th = tw * k, th * k
            fx, fy = _slot_xy(em.get('slot'), x0, y0, w, h, tw, th, margin)
            canv.drawImage(ir, fx, fy, width=tw, height=th,
                           preserveAspectRatio=True, mask='auto')
        except Exception:
            pass


def _paint_border(canv, tpl, x0, y0, w, h):
    """Double rule + outward corner brackets inset into (x0,y0,w,h). Returns inner box."""
    b = tpl.get('border', {})
    inset = b.get('inset', 0.42) * inch
    gap = b.get('gap', 0.055) * inch
    gold = _pal_color(tpl, b.get('color', 'gold'))
    bx0, by0, bx1, by1 = x0 + inset, y0 + inset, x0 + w - inset, y0 + h - inset
    canv.saveState()
    canv.setStrokeColor(gold)
    canv.setLineWidth(b.get('line', 1.0))
    canv.rect(bx0, by0, bx1 - bx0, by1 - by0, stroke=1, fill=0)
    canv.rect(bx0 + gap, by0 + gap, (bx1 - bx0) - 2 * gap, (by1 - by0) - 2 * gap,
              stroke=1, fill=0)
    bl = b.get('corner', 0.5) * inch
    bo = gap * 1.6
    canv.setLineWidth(b.get('corner_line', 1.3))
    for (px, py, sx, sy) in ((bx0, by0, 1, 1), (bx1, by0, -1, 1),
                             (bx0, by1, 1, -1), (bx1, by1, -1, -1)):
        ox, oy = px - sx * bo, py - sy * bo
        canv.line(ox, oy, ox + sx * bl, oy)
        canv.line(ox, oy, ox, oy + sy * bl)
    canv.restoreState()
    return bx0, by0, bx1, by1, gap


def _paint_cover_panel(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """The full designed front cover, drawn inside (x0,y0,w,h)."""
    cx = x0 + w / 2.0
    canv.saveState()
    bx0, by0, bx1, by1, gap = _paint_border(canv, tpl, x0, y0, w, h)
    inner_w = (bx1 - bx0) - 2 * gap

    # layout archetype: supplies vertical fractions for the title cluster; an
    # empty dict ('centered') defers to the template's own y-values.
    layname = tpl.get('layout', 'centered')
    lay = _COVER_LAYOUTS.get(layname, {})

    # translucent title panel: implicit for the 'band' archetype, else opt-in
    pn = tpl.get('panel')
    if layname == 'band' or (isinstance(pn, dict) and pn.get('enabled')):
        _paint_title_panel(canv, tpl, x0, y0, w, h)

    def yat(frac):
        return y0 + h * frac

    # collection line (top)
    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, cc.get('color', 'gold')))
        _tracked_centre(canv, cx, yat(lay.get('collection_top', cc.get('top', 0.70))), coll,
                        cf['serif'], cc.get('size', 12.5), cc.get('tracking', 3.4))

    # kicker (italic)
    kk = tpl.get('kicker', {})
    kick = meta.get('cover_kicker', '')
    if kick:
        canv.setFillColor(_pal_color(tpl, kk.get('color', 'muted')))
        _tracked_centre(canv, cx, yat(lay.get('kicker', kk.get('y', 0.665))), kick,
                        cf['italic'], kk.get('size', 11), kk.get('tracking', 0.4))

    # title — wrapped, letterspaced, shrink-to-fit
    tt = tpl.get('title', {})
    title_y = lay.get('title', tt.get('y', 0.585))
    title = _up(meta.get('title') or '')
    last_y = yat(title_y)
    tsize = _num(tt.get('size', 40), 40)
    if not tsize or tsize <= 0:          # a template saved with a size of 0
        tt, tsize = dict(tt, size=40), 40
    tsize = _type_cap(tsize)
    if title:
        maxw = inner_w - 0.4 * inch
        trk = tt.get('tracking', 0.6)
        lines = _wrap_tracked(title, cf['display'], tsize, maxw, trk)
        while tsize > 14 and any(
                stringWidth(ln, cf['display'], tsize) + trk * max(len(ln) - 1, 0) > maxw
                for ln in lines):
            tsize -= 1
            lines = _wrap_tracked(title, cf['display'], tsize, maxw, trk)
        # a single word too long for the frame even at 14 pt keeps shrinking,
        # rather than print across the border; a title that fits is unchanged
        while tsize > 6 and any(
                stringWidth(ln, cf['display'], tsize) + trk * max(len(ln) - 1, 0) > maxw
                for ln in lines):
            tsize -= 1
            lines = _wrap_tracked(title, cf['display'], tsize, maxw, trk)
        # a long title must leave the author and ornament above whatever is set
        # below them - the epigraph, the series line, the imprint - or the safe zone
        ac, orn = tpl.get('accent', {}), tpl.get('ornament', {})
        accent = _up(meta.get('cover_accent') or meta.get('author') or '')
        floor = y0 + WRAP_SAFE * inch
        ep = tpl.get('epigraph', {})
        ep_y = lay.get('epigraph', ep.get('top', 0.375))
        if (meta.get('cover_epigraph') or meta.get('epigraph')) and ep_y < title_y:
            floor = max(floor, _floor_above(yat(ep_y), cf['italic'], ep.get('size', 10.5)))
        if coll:
            floor = max(floor, _floor_above(yat(cc.get('bottom', 0.115)), cf['serif'],
                                            cc.get('size', 12.5) * 0.82))
        if (meta.get('cover_studio') or meta.get('publisher') or '').strip():
            st0 = tpl.get('studio', {})
            floor = max(floor, _floor_above(yat(st0.get('y', 0.088)), cf['serif'],
                                            st0.get('size', 8.5)))

        def bottom(lns, size):
            y = yat(title_y) - tt.get('leading', 46) * (size / tt.get('size', 40)) * (len(lns) - 1)
            if accent:
                y -= size * 0.42 + ac.get('size', 21) * 0.55 + ac.get('gap', 0.008) * h
            return y - orn.get('gap', 0.05) * h - orn.get('size', 2.4) * 1.25

        lines, tsize = _shrink_to_clear(title, cf['display'], tsize, maxw, trk, 14, bottom, floor)
        lines = _break_overlong(lines, cf['display'], tsize, maxw, trk)
        leading = tt.get('leading', 46) * (tsize / tt.get('size', 40))
        canv.setFillColor(_pal_color(tpl, tt.get('color', 'gold')))
        yy = yat(title_y)
        _source(canv, 'title', title, leading=leading)
        for ln in lines:
            _tracked_centre(canv, cx, yy, ln, cf['display'], tsize, trk)
            last_y = yy
            yy -= leading
        _source(canv)

    # accent line (author) — cleared below the title
    ac = tpl.get('accent', {})
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        asize = ac.get('size', 21)
        clearance = tsize * 0.42 + asize * 0.55 + ac.get('gap', 0.008) * h
        last_y = last_y - clearance
        canv.setFillColor(_pal_color(tpl, ac.get('color', 'teal')))
        _tracked_centre(canv, cx, last_y, accent, cf['display'],
                        asize, ac.get('tracking', 1.4))

    # ornament
    orn = tpl.get('ornament', {})
    oy = last_y - orn.get('gap', 0.05) * h
    ocol = _pal_color(tpl, orn.get('color', 'gold'))
    canv.setFillColor(ocol)
    canv.setStrokeColor(ocol)
    r = orn.get('size', 2.4)
    sp = orn.get('spacing', 9)
    for i, dx in enumerate((-sp, 0, sp)):
        _diamond(canv, cx + dx, oy, r * (1.25 if i == 1 else 1.0))
    rl = orn.get('rule_len', 0.8) * inch
    if orn.get('rule', 0.8):
        canv.setLineWidth(orn.get('rule', 0.8))
        inn = sp + r + 7
        canv.line(cx - inn - rl, oy, cx - inn, oy)
        canv.line(cx + inn, oy, cx + inn + rl, oy)

    # epigraph
    ep = tpl.get('epigraph', {})
    epi = meta.get('cover_epigraph') or meta.get('epigraph') or ''
    if epi:
        ew = (bx1 - bx0) * ep.get('width', 0.62)
        lines = _wrap_tracked(epi, cf['italic'], ep.get('size', 10.5),
                              ew, ep.get('tracking', 0.2))
        canv.setFillColor(_pal_color(tpl, ep.get('color', 'muted')))
        yy = yat(lay.get('epigraph', ep.get('top', 0.375)))
        # the lowest baseline the epigraph may take: clear of the series line
        # and the imprint below it and inside the safe zone - every line was
        # drawn, through the footer and off the sheet (bug hunt 46.9)
        esz, elead = ep.get('size', 10.5), ep.get('leading', 15)
        efloor = y0 + WRAP_SAFE * inch
        if coll and yat(cc.get('bottom', 0.115)) < yy:
            efloor = max(efloor, _floor_above(yat(cc.get('bottom', 0.115)), cf['serif'],
                                              cc.get('size', 12.5) * 0.82))
        st0 = tpl.get('studio', {})
        if (meta.get('cover_studio') or meta.get('publisher') or '').strip() \
                and yat(st0.get('y', 0.088)) < yy:
            efloor = max(efloor, _floor_above(yat(st0.get('y', 0.088)), cf['serif'],
                                              st0.get('size', 8.5)))
        efloor += _depth(cf['italic'], esz)[1]
        while esz > 7 and yy - (len(lines) - 1) * elead < efloor:
            esz -= 0.5
            elead = ep.get('leading', 15) * esz / ep.get('size', 10.5)
            lines = _wrap_tracked(epi, cf['italic'], esz, ew, ep.get('tracking', 0.2))
        for ln in lines:
            if yy < efloor - 0.01:
                _FRONT.over = True
                break
            _tracked_centre(canv, cx, yy, ln, cf['italic'], esz, ep.get('tracking', 0.2))
            yy -= elead

    # collection (bottom) + studio footer
    if coll:
        canv.setFillColor(_pal_color(tpl, cc.get('color', 'gold')))
        _tracked_centre(canv, cx, yat(cc.get('bottom', 0.115)), coll,
                        cf['serif'], cc.get('size', 12.5) * 0.82, cc.get('tracking', 3.4))
    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, st.get('color', 'muted')))
        _tracked_centre(canv, cx, yat(st.get('y', 0.088)), studio,
                        cf['serif'], st.get('size', 8.5), st.get('tracking', 2.4))

    # positioned emblem/logo slots (on top of everything)
    _paint_emblems(canv, tpl, x0, y0, w, h)
    canv.restoreState()


# ---------------------------------------------------------------- cover design families
# A cover's optional `design` key selects a complete front-cover renderer. Absent ->
# the classic ornamented frame (`_paint_cover_panel`), so the six shipped covers — which
# set no `design` — render byte-identically. Each family draws into (x0,y0,w,h), the same
# rect contract as the classic panel, so both the standalone page-1 cover and the print
# wrap's front panel dispatch through one entry point (`_paint_cover_front`). This is a
# small, curated set of opinionated layouts — NOT a freeform canvas (ROADMAP strategy note).

def _paint_bottom_scrim(canv, x0, y0, w, h, color, height_frac=0.55, max_alpha=0.82,
                        bleed=None):
    """Foot-anchored darkening gradient so type stays legible over full-bleed art:
    stacked non-overlapping horizontal strips, densest at the foot, fading to clear.
    Non-overlapping so alpha never double-composites (same trick as _paint_vignette).
    Measured from the trim; with a `bleed` it runs out sideways to it and fills the
    bleed under the foot at its densest."""
    bands = 26
    sh = h * min(max(height_frac, 0.0), 1.0)
    bx, by, bw, _ = bleed or (x0, y0, w, h)
    x0, w = bx, bw
    canv.saveState()
    canv.setFillColor(color)
    if y0 > by and max_alpha > 0.003:
        canv.setFillAlpha(min(max_alpha, 1.0))
        canv.rect(x0, by, w, y0 - by, stroke=0, fill=1)
    for i in range(bands):
        t = i / float(bands)                     # 0 at the foot .. ->1 at the band's top
        a = max_alpha * (1.0 - t) ** 1.7
        if a <= 0.003:
            continue
        canv.setFillAlpha(min(a, 1.0))
        canv.rect(x0, y0 + sh * t, w, sh / bands + 0.5, stroke=0, fill=1)
    canv.setFillAlpha(1.0)
    canv.restoreState()


def _design_photographic(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """Full-bleed photographic cover: the background art (set via `background.image` and
    painted before dispatch) fills the panel; a soft foot scrim carries a large lower-
    anchored title, an author line over a short rule, a top series line, and a studio
    footer. A genuinely different family from the ornamented frame — no border, no diamond
    ornament, type driven low over the image. Fine-tuning lives in an optional `photo` dict."""
    ph = tpl.get('photo', {})
    ph = ph if isinstance(ph, dict) else {}
    cx = x0 + w / 2.0
    ink = _pal_color(tpl, ph.get('ink', 'ink'))

    # foot scrim (set photo.scrim_opacity = 0 to skip it for already-dark art)
    sop = _num(ph.get('scrim_opacity', 0.82), 0.82)
    if sop > 0:
        _paint_bottom_scrim(canv, x0, y0, w, h,
                            _pal_color(tpl, ph.get('scrim', 'bg_bottom')),
                            _num(ph.get('scrim_height', 0.55), 0.55), min(sop, 1.0),
                            bleed)

    inner_w = w - 0.9 * inch

    # series / collection line, near the top
    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, ph.get('collection_color', 'ink')))
        _tracked_centre(canv, cx, y0 + h * _num(ph.get('collection_y', 0.90), 0.90), coll,
                        cf['serif'], cc.get('size', 12.5), cc.get('tracking', 3.4))

    # title — large, anchored in the lower third, shrink-to-fit, growing downward
    tt = tpl.get('title', {})
    title = _up(meta.get('title') or '')
    title_y = y0 + h * _num(ph.get('title_y', 0.30), 0.30)
    tsize = _type_cap(_num(ph.get('title_size', 52), 52))
    trk = _num(tt.get('tracking', 1.0), 1.0)
    last_y = title_y
    if title:
        lines = _wrap_tracked(title, cf['display'], tsize, inner_w, trk)
        while tsize > 16 and any(
                stringWidth(ln, cf['display'], tsize) + trk * max(len(ln) - 1, 0) > inner_w
                for ln in lines):
            tsize -= 1
            lines = _wrap_tracked(title, cf['display'], tsize, inner_w, trk)
        # The title grows downward from title_y, so a long one pushes the author
        # line toward the foot. Lift the whole cluster as far as it takes to
        # keep its lowest line clear of the studio footer and inside the safe
        # zone; a title too tall to fit between that and the series line at the
        # top shrinks first.
        accent = _up(meta.get('cover_accent') or meta.get('author') or '')
        asize = _num(ph.get('author_size', 18), 18)

        def drop(lns, size):                     # first baseline to the cluster's foot
            d = size * _num(ph.get('title_leading', 1.08), 1.08) * (len(lns) - 1)
            if accent:
                return d + size * 0.42 + asize * 1.1 + _depth(cf['display'], asize)[1]
            return d + _depth(cf['display'], size)[1]

        floor = y0 + WRAP_SAFE * inch
        st = tpl.get('studio', {})
        if (meta.get('cover_studio') or meta.get('publisher') or '').strip():
            floor = max(floor, _floor_above(y0 + h * _num(st.get('y', 0.06), 0.06),
                                            cf['serif'], st.get('size', 8.5), 0.35 * inch))
        ceiling = y0 + h - WRAP_SAFE * inch
        cc0 = tpl.get('collection', {})
        if meta.get('cover_collection'):
            ceiling = (y0 + h * _num(ph.get('collection_y', 0.90), 0.90)
                       - _depth(cf['serif'], cc0.get('size', 12.5))[1] - 0.3 * inch)
        lines, tsize = _shrink_to_clear(
            title, cf['display'], tsize, inner_w, trk, 16,
            lambda lns, size: ceiling - _depth(cf['display'], size)[0] - drop(lns, size), floor)
        leading = tsize * _num(ph.get('title_leading', 1.08), 1.08)
        if title_y - drop(lines, tsize) < floor:
            title_y = floor + drop(lines, tsize)
        canv.setFillColor(_pal_color(tpl, ph.get('title_color', 'ink')))
        yy = title_y
        for ln in lines:
            _tracked_centre(canv, cx, yy, ln, cf['display'], tsize, trk)
            last_y = yy
            yy -= leading

    # author line over a short centred rule
    ac = tpl.get('accent', {})
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        asize = _num(ph.get('author_size', 18), 18)
        last_y = last_y - (tsize * 0.42 + asize * 1.1)
        if ph.get('rule', True):
            rl = w * _num(ph.get('rule_len', 0.11), 0.11)
            canv.setStrokeColor(ink)
            canv.setLineWidth(_num(ph.get('rule_line', 1.0), 1.0))
            ry = last_y + asize * 1.28
            canv.line(cx - rl, ry, cx + rl, ry)
        canv.setFillColor(_pal_color(tpl, ph.get('author_color', 'ink')))
        _tracked_centre(canv, cx, last_y, accent, cf['display'], asize,
                        _num(ac.get('tracking', 2.0), 2.0))

    # studio footer
    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, ph.get('studio_color', 'muted')))
        _tracked_centre(canv, cx, y0 + h * _num(st.get('y', 0.06), 0.06), studio,
                        cf['serif'], st.get('size', 8.5), st.get('tracking', 2.4))

    # positioned emblem/logo slots (on top of everything)
    _paint_emblems(canv, tpl, x0, y0, w, h)


def _tracked_left(canv, x, y, text, font, size, tracking=0.0):
    """Draw letterspaced text left-aligned from x at baseline y."""
    text = cover_clean(text or '')
    if not text:
        return
    bounds = getattr(_FRONT, 'bounds', None)
    if bounds:
        size, tracking = _front_fit(x, bounds[1], text, font, size, tracking)
        if _line_w(text, font, size, tracking) > bounds[1] - x > 0:
            text = _break_overlong([text], font, size, bounds[1] - x, tracking)[0].rstrip()
            _FRONT.over = True
    to = canv.beginText(x, y)
    to.setFont(font, size)
    to.setCharSpace(tracking)
    to.textOut(text)
    canv.drawText(to)


def _fit_title_lines(text, font, size, max_w, tracking, min_size=16):
    """Word-wrap an uppercase display title and shrink-to-fit within max_w.
    Returns (lines, size). Shared by the type-forward design families."""
    if not text:
        return [], size
    size = _type_cap(size)
    lines = _wrap_tracked(text, font, size, max_w, tracking)
    while size > min_size and any(
            stringWidth(ln, font, size) + tracking * max(len(ln) - 1, 0) > max_w
            for ln in lines):
        size -= 1
        lines = _wrap_tracked(text, font, size, max_w, tracking)
    return lines, size


def _shrink_to_clear(title, font, size, max_w, tracking, min_size, bottom, floor):
    """Shrink a title (already fitted to its width) until the cluster hanging
    from it clears `floor`.

    For the layouts that hang a title from a fixed line and set what follows
    under it: a long title grows down into the lines below, or off the cover.
    `bottom(lines, size)` is where the cluster's lowest ink sits at that size.
    A title that already clears is returned unchanged. Returns (lines, size).
    """
    size = _type_cap(size)
    lines = _wrap_tracked(title, font, size, max_w, tracking)
    while size > min_size and bottom(lines, size) < floor:
        size -= 1
        lines = _wrap_tracked(title, font, size, max_w, tracking)
    # the style's floor is a preference, the trim is not: a title still too
    # long at it keeps shrinking (to 7 pt) rather than set its last lines
    # below the foot of the cover
    while size > 7 and bottom(lines, size) < floor:
        size -= 0.5
        lines = _wrap_tracked(title, font, size, max_w, tracking)
    return lines, size


def _floor_above(y, font, size, gap=0.12 * inch):
    """The lowest a cluster may reach to stay `gap` clear of a line of type
    whose baseline is at `y`."""
    return y + _depth(font, size)[0] + gap


def _design_typographic(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """The title IS the cover: an oversized left-aligned display title filling the upper
    page, a heavy accent rule, a tagline, and author + series in tracked caps. No frame,
    no ornament, no art — pure type. Tuned via an optional `typo` dict."""
    ty = tpl.get('typo', {})
    ty = ty if isinstance(ty, dict) else {}
    margin = _num(ty.get('margin', 0.9), 0.9) * inch
    lx = x0 + margin
    inner_w = w - 2 * margin
    ink = _pal_color(tpl, ty.get('ink', 'ink'))

    # series line, top
    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(ink)
        _tracked_left(canv, lx, y0 + h * _num(ty.get('series_y', 0.90), 0.90), coll,
                      cf['serif'], cc.get('size', 12), cc.get('tracking', 3.2))

    # giant title, left-aligned, grown to fill the width, anchored high
    title = _up(meta.get('title') or '')
    tt = tpl.get('title', {})
    trk = _num(ty.get('title_tracking', tt.get('tracking', 0.5)), 0.5)
    lines, tsize = _fit_title_lines(title, cf['display'], _num(ty.get('title_size', 96), 96),
                                    inner_w, trk, min_size=22)
    # the title, rule and tagline hang from title_top; a long title must leave the
    # tagline clear of the author line at the foot (or the imprint, or the edge)
    kk = tpl.get('kicker', {})
    kick = meta.get('cover_kicker') or ''
    ksz = kk.get('size', 13)
    nk = len(_wrap_tracked(kick, cf['italic'], ksz, inner_w, 0.2)) if kick else 0
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    floor = y0 + WRAP_SAFE * inch
    if accent:
        floor = _floor_above(y0 + h * _num(ty.get('author_y', 0.10), 0.10), cf['display'],
                             _num(ty.get('author_size', 20), 20))
    elif (meta.get('cover_studio') or meta.get('publisher') or '').strip():
        floor = _floor_above(y0 + h * _num(ty.get('studio_y', 0.055), 0.055), cf['serif'],
                             tpl.get('studio', {}).get('size', 8.5))

    def bottom(lns, size):
        y = (y0 + h * _num(ty.get('title_top', 0.74), 0.74)
             - size * _num(ty.get('title_leading', 0.98), 0.98) * (len(lns) - 1) - size * 0.42)
        if nk:
            y -= (_num(ty.get('kicker_gap', 30), 30) + kk.get('leading', 18) * (nk - 1)
                  + _depth(cf['italic'], ksz)[1])
        return y

    if title:
        lines, tsize = _shrink_to_clear(title, cf['display'], tsize, inner_w, trk, 22,
                                        bottom, floor)
    leading = tsize * _num(ty.get('title_leading', 0.98), 0.98)
    canv.setFillColor(_pal_color(tpl, ty.get('title_color', 'gold')))
    yy = y0 + h * _num(ty.get('title_top', 0.74), 0.74)
    last_y = yy
    for ln in lines:
        _tracked_left(canv, lx, yy, ln, cf['display'], tsize, trk)
        last_y = yy
        yy -= leading

    # heavy accent rule under the title
    ruley = last_y - tsize * 0.42
    canv.setStrokeColor(_pal_color(tpl, ty.get('rule_color', 'gold')))
    canv.setLineWidth(_num(ty.get('rule_line', 3.0), 3.0))
    canv.line(lx, ruley, lx + inner_w * _num(ty.get('rule_len', 0.5), 0.5), ruley)

    # tagline (kicker) under the rule
    kk = tpl.get('kicker', {})
    kick = meta.get('cover_kicker') or ''
    if kick:
        canv.setFillColor(_pal_color(tpl, ty.get('kicker_color', 'muted')))
        ksz = kk.get('size', 13)
        ky = ruley - _num(ty.get('kicker_gap', 30), 30)
        for ln in _wrap_tracked(kick, cf['italic'], ksz, inner_w, 0.2):
            _tracked_left(canv, lx, ky, ln, cf['italic'], ksz, 0.2)
            ky -= kk.get('leading', 18)

    # author near the foot, left-aligned
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        ac = tpl.get('accent', {})
        canv.setFillColor(ink)
        _tracked_left(canv, lx, y0 + h * _num(ty.get('author_y', 0.10), 0.10), accent,
                      cf['display'], _num(ty.get('author_size', 20), 20),
                      _num(ac.get('tracking', 2.0), 2.0))

    # studio, very bottom
    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, ty.get('studio_color', 'muted')))
        _tracked_left(canv, lx, y0 + h * _num(ty.get('studio_y', 0.055), 0.055), studio,
                      cf['serif'], st.get('size', 8.5), st.get('tracking', 2.4))

    _paint_emblems(canv, tpl, x0, y0, w, h)


def _design_geometric(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """Flat colour-blocked modern cover: a solid ground with a bold horizontal band
    carrying the title reversed out of it; series above, author below. No gradient, no
    frame — geometric flat colour. Tuned via an optional `blocks` dict."""
    bl = tpl.get('blocks', {})
    bl = bl if isinstance(bl, dict) else {}
    cx = x0 + w / 2.0

    # flat ground (overpaint the gradient so the cover reads as flat colour),
    # out to the bleed, as is the band across it
    gx, gy, gw, gh = bleed or (x0, y0, w, h)
    canv.saveState()
    canv.setFillColor(_pal_color(tpl, bl.get('ground', 'bg_bottom')))
    canv.rect(gx, gy, gw, gh, stroke=0, fill=1)
    canv.restoreState()

    # bold title band
    band_mid = _num(bl.get('band_y', 0.5), 0.5)
    band_h = h * _num(bl.get('band_height', 0.26), 0.26)
    by0 = y0 + h * band_mid - band_h / 2.0
    canv.saveState()
    canv.setFillColor(_pal_color(tpl, bl.get('band', 'gold')))
    canv.rect(gx, by0, gw, band_h, stroke=0, fill=1)
    canv.restoreState()

    inner_w = w - 1.1 * inch
    # title reversed inside the band, vertically centred
    title = _up(meta.get('title') or '')
    tt = tpl.get('title', {})
    trk = _num(tt.get('tracking', 0.8), 0.8)
    lines, tsize = _fit_title_lines(title, cf['display'], _num(bl.get('title_size', 40), 40),
                                    inner_w, trk, min_size=16)

    # a long title must stay inside its band, or it runs into the series line
    # above and the author below
    def first_base(lns, size):
        return y0 + h * band_mid + size * 1.06 * max(len(lns) - 1, 0) / 2.0 - size * 0.34

    def room(lns, size):             # the tighter of the two margins inside the band
        asc, desc = _depth(cf['display'], size)
        top = first_base(lns, size) + asc
        foot = first_base(lns, size) - size * 1.06 * max(len(lns) - 1, 0) - desc
        pad = 0.1 * inch
        return min(foot - (by0 + pad), (by0 + band_h - pad) - top)

    if title:
        lines, tsize = _shrink_to_clear(title, cf['display'], tsize, inner_w, trk, 16, room, 0.0)
    leading = tsize * 1.06
    yy = first_base(lines, tsize)
    canv.setFillColor(_pal_color(tpl, bl.get('title_color', 'ink')))
    for ln in lines:
        _tracked_centre(canv, cx, yy, ln, cf['display'], tsize, trk)
        yy -= leading

    # series above the band
    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, bl.get('series_color', 'ink')))
        _tracked_centre(canv, cx, by0 + band_h + h * _num(bl.get('series_gap', 0.08), 0.08),
                        coll, cf['serif'], cc.get('size', 12.5), cc.get('tracking', 3.4))

    # author below the band
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        ac = tpl.get('accent', {})
        canv.setFillColor(_pal_color(tpl, bl.get('author_color', 'ink')))
        _tracked_centre(canv, cx, by0 - h * _num(bl.get('author_gap', 0.09), 0.09), accent,
                        cf['display'], _num(bl.get('author_size', 18), 18),
                        _num(ac.get('tracking', 2.0), 2.0))

    # studio at the foot
    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, bl.get('studio_color', 'muted')))
        _tracked_centre(canv, cx, y0 + h * _num(st.get('y', 0.06), 0.06), studio,
                        cf['serif'], st.get('size', 8.5), st.get('tracking', 2.4))

    _paint_emblems(canv, tpl, x0, y0, w, h)


def _design_vintage(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """Vintage paperback: a top-anchored title bracketed by double rules, an italic
    tagline, and a filled author band across the foot with the author reversed. A
    heavier, older look. Tuned via an optional `vintage` dict."""
    vg = tpl.get('vintage', {})
    vg = vg if isinstance(vg, dict) else {}
    cx = x0 + w / 2.0
    inner_w = w - 1.2 * inch
    gold = _pal_color(tpl, vg.get('rule_color', 'gold'))

    def drule(yy):
        canv.setStrokeColor(gold)
        rl = inner_w * _num(vg.get('rule_len', 0.86), 0.86)
        canv.setLineWidth(_num(vg.get('rule_line', 2.2), 2.2))
        canv.line(cx - rl / 2, yy, cx + rl / 2, yy)
        canv.setLineWidth(_num(vg.get('rule_line2', 0.9), 0.9))
        canv.line(cx - rl / 2, yy - 4.5, cx + rl / 2, yy - 4.5)

    # series line at the very top
    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, vg.get('series_color', 'gold')))
        _tracked_centre(canv, cx, y0 + h * _num(vg.get('series_y', 0.925), 0.925), coll,
                        cf['serif'], cc.get('size', 12), cc.get('tracking', 3.6))

    drule(y0 + h * _num(vg.get('top_rule_y', 0.855), 0.855))

    # title, top third
    title = _up(meta.get('title') or '')
    tt = tpl.get('title', {})
    trk = _num(tt.get('tracking', 0.6), 0.6)
    lines, tsize = _fit_title_lines(title, cf['display'], _num(vg.get('title_size', 46), 46),
                                    inner_w, trk, min_size=18)
    # the double rule follows the title down; a long title must leave it clear
    # of the tagline in the middle (or of the author band at the foot)
    kk = tpl.get('kicker', {})
    tag = meta.get('cover_kicker') or meta.get('cover_epigraph') or meta.get('epigraph') or ''
    if tag:
        floor = _floor_above(y0 + h * _num(vg.get('tagline_y', 0.46), 0.46), cf['italic'],
                             kk.get('size', 13))
    else:
        floor = (y0 + h * _num(vg.get('band_y', 0.06), 0.06)
                 + h * _num(vg.get('band_height', 0.12), 0.12) + 0.3 * inch)

    def bottom(lns, size):
        return (y0 + h * _num(vg.get('title_y', 0.77), 0.77)
                - size * _num(vg.get('title_leading', 1.05), 1.05) * (len(lns) - 1)
                - size * 0.5 - 4.5 - _num(vg.get('rule_line', 2.2), 2.2))

    if title:
        lines, tsize = _shrink_to_clear(title, cf['display'], tsize, inner_w, trk, 18,
                                        bottom, floor)
    leading = tsize * _num(vg.get('title_leading', 1.05), 1.05)
    yy = y0 + h * _num(vg.get('title_y', 0.77), 0.77)
    canv.setFillColor(_pal_color(tpl, vg.get('title_color', 'ink')))
    last_y = yy
    for ln in lines:
        _tracked_centre(canv, cx, yy, ln, cf['display'], tsize, trk)
        last_y = yy
        yy -= leading

    drule(last_y - tsize * 0.5)

    # italic tagline in the mid
    kk = tpl.get('kicker', {})
    tag = meta.get('cover_kicker') or meta.get('cover_epigraph') or meta.get('epigraph') or ''
    if tag:
        canv.setFillColor(_pal_color(tpl, vg.get('tagline_color', 'muted')))
        tsz = kk.get('size', 13)
        tgy = y0 + h * _num(vg.get('tagline_y', 0.46), 0.46)
        for ln in _wrap_tracked(tag, cf['italic'], tsz, inner_w * 0.8, 0.2):
            _tracked_centre(canv, cx, tgy, ln, cf['italic'], tsz, 0.2)
            tgy -= kk.get('leading', 18)

    # filled author band across the foot, author reversed
    band_h = h * _num(vg.get('band_height', 0.12), 0.12)
    by0 = y0 + h * _num(vg.get('band_y', 0.06), 0.06)
    canv.saveState()
    canv.setFillColor(_pal_color(tpl, vg.get('band', 'gold')))
    canv.rect(x0 + 0.5 * inch, by0, w - 1.0 * inch, band_h, stroke=0, fill=1)
    canv.restoreState()
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        ac = tpl.get('accent', {})
        asz = _num(vg.get('author_size', 17), 17)
        canv.setFillColor(_pal_color(tpl, vg.get('author_color', 'bg_bottom')))
        _tracked_centre(canv, cx, by0 + band_h / 2 - asz * 0.34, accent,
                        cf['display'], asz, _num(ac.get('tracking', 2.2), 2.2))

    _paint_emblems(canv, tpl, x0, y0, w, h)


def _design_minimal(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """Quiet, upscale minimalism: a modest tracked serif title high-centre over lots of
    whitespace, a short hairline rule, small-caps series + author. No frame, no ornament.
    Uses whatever ground the palette gradient supplies. Tuned via an optional `minimal` dict."""
    mn = tpl.get('minimal', {})
    mn = mn if isinstance(mn, dict) else {}
    cx = x0 + w / 2.0
    inner_w = w - 1.6 * inch
    ink = _pal_color(tpl, mn.get('ink', 'ink'))

    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, mn.get('series_color', 'muted')))
        _tracked_centre(canv, cx, y0 + h * _num(mn.get('series_y', 0.82), 0.82), coll,
                        cf['serif'], cc.get('size', 10.5), cc.get('tracking', 4.0))

    title = _up(meta.get('title') or '')
    trk = _num(mn.get('title_tracking', 2.0), 2.0)
    lines, tsize = _fit_title_lines(title, cf['serif'], _num(mn.get('title_size', 30), 30),
                                    inner_w, trk, min_size=14)
    # the rule and author follow the title down; a long title must leave them
    # clear of the imprint at the foot (or the edge)
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    floor = y0 + WRAP_SAFE * inch
    if (meta.get('cover_studio') or meta.get('publisher') or '').strip():
        st0 = tpl.get('studio', {})
        floor = _floor_above(y0 + h * _num(st0.get('y', 0.06), 0.06), cf['serif'],
                             st0.get('size', 8.5))

    def bottom(lns, size):
        y = (y0 + h * _num(mn.get('title_y', 0.60), 0.60)
             - size * _num(mn.get('title_leading', 1.35), 1.35) * (len(lns) - 1) - size * 0.95)
        if accent:
            return y - _num(mn.get('author_gap', 26), 26) - _depth(
                cf['serif'], _num(mn.get('author_size', 12), 12))[1]
        return y

    if title:
        lines, tsize = _shrink_to_clear(title, cf['serif'], tsize, inner_w, trk, 14, bottom, floor)
    leading = tsize * _num(mn.get('title_leading', 1.35), 1.35)
    canv.setFillColor(_pal_color(tpl, mn.get('title_color', 'ink')))
    yy = y0 + h * _num(mn.get('title_y', 0.60), 0.60)
    last_y = yy
    for ln in lines:
        _tracked_centre(canv, cx, yy, ln, cf['serif'], tsize, trk)
        last_y = yy
        yy -= leading

    ry = last_y - tsize * 0.95
    canv.setStrokeColor(ink)
    canv.setLineWidth(_num(mn.get('rule_line', 0.7), 0.7))
    rl = w * _num(mn.get('rule_len', 0.09), 0.09)
    canv.line(cx - rl, ry, cx + rl, ry)

    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        ac = tpl.get('accent', {})
        canv.setFillColor(_pal_color(tpl, mn.get('author_color', 'muted')))
        _tracked_centre(canv, cx, ry - _num(mn.get('author_gap', 26), 26), accent,
                        cf['serif'], _num(mn.get('author_size', 12), 12),
                        _num(ac.get('tracking', 3.0), 3.0))

    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, mn.get('studio_color', 'muted')))
        _tracked_centre(canv, cx, y0 + h * _num(st.get('y', 0.06), 0.06), studio,
                        cf['serif'], st.get('size', 8), st.get('tracking', 2.4))

    _paint_emblems(canv, tpl, x0, y0, w, h)


def _design_stripe(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """Editorial asymmetry: a full-height colour band down one side, with a large
    left-aligned title, series, and author set in the open field beside it. Flat colour
    (overpaints the gradient). Tuned via an optional `stripe` dict."""
    sp = tpl.get('stripe', {})
    sp = sp if isinstance(sp, dict) else {}
    gx, gy, gw, gh = bleed or (x0, y0, w, h)
    canv.saveState()
    canv.setFillColor(_pal_color(tpl, sp.get('ground', 'bg_bottom')))
    canv.rect(gx, gy, gw, gh, stroke=0, fill=1)
    canv.restoreState()

    # the band runs the full height of the bleed, and out to it at its own side
    band_w = w * _num(sp.get('band_width', 0.34), 0.34)
    side = sp.get('side', 'left')
    if side == 'left':
        bx0, bx1 = gx, x0 + band_w
    else:
        bx0, bx1 = x0 + w - band_w, gx + gw
    canv.saveState()
    canv.setFillColor(_pal_color(tpl, sp.get('band', 'gold')))
    canv.rect(bx0, gy, bx1 - bx0, gh, stroke=0, fill=1)
    canv.restoreState()

    tx0 = (x0 + band_w + 0.4 * inch) if side == 'left' else (x0 + 0.4 * inch)
    tw = w - band_w - 0.8 * inch

    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, sp.get('series_color', 'muted')))
        _tracked_left(canv, tx0, y0 + h * _num(sp.get('series_y', 0.88), 0.88), coll,
                      cf['serif'], cc.get('size', 11), cc.get('tracking', 3.0))

    title = _up(meta.get('title') or '')
    tt = tpl.get('title', {})
    trk = _num(sp.get('title_tracking', tt.get('tracking', 0.5)), 0.5)
    lines, tsize = _fit_title_lines(title, cf['display'], _num(sp.get('title_size', 44), 44),
                                    tw, trk, min_size=18)
    # the author follows the title down; a long title must leave it clear of the
    # imprint at the foot (or the edge)
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    floor = y0 + WRAP_SAFE * inch
    if (meta.get('cover_studio') or meta.get('publisher') or '').strip():
        st0 = tpl.get('studio', {})
        floor = _floor_above(y0 + h * _num(st0.get('y', 0.06), 0.06), cf['serif'],
                             st0.get('size', 8.5))

    def bottom(lns, size):
        y = (y0 + h * _num(sp.get('title_y', 0.60), 0.60)
             - size * _num(sp.get('title_leading', 1.04), 1.04) * (len(lns) - 1))
        if accent:
            return y - _num(sp.get('author_gap', 34), 34) - _depth(
                cf['display'], _num(sp.get('author_size', 15), 15))[1]
        return y - _depth(cf['display'], size)[1]

    if title:
        lines, tsize = _shrink_to_clear(title, cf['display'], tsize, tw, trk, 18, bottom, floor)
    leading = tsize * _num(sp.get('title_leading', 1.04), 1.04)
    canv.setFillColor(_pal_color(tpl, sp.get('title_color', 'ink')))
    yy = y0 + h * _num(sp.get('title_y', 0.60), 0.60)
    last_y = yy
    for ln in lines:
        _tracked_left(canv, tx0, yy, ln, cf['display'], tsize, trk)
        last_y = yy
        yy -= leading

    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        ac = tpl.get('accent', {})
        canv.setFillColor(_pal_color(tpl, sp.get('author_color', 'muted')))
        _tracked_left(canv, tx0, last_y - _num(sp.get('author_gap', 34), 34), accent,
                      cf['display'], _num(sp.get('author_size', 15), 15),
                      _num(ac.get('tracking', 2.0), 2.0))

    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, sp.get('studio_color', 'muted')))
        _tracked_left(canv, tx0, y0 + h * _num(st.get('y', 0.06), 0.06), studio,
                      cf['serif'], st.get('size', 8.5), st.get('tracking', 2.4))

    _paint_emblems(canv, tpl, x0, y0, w, h)


def _design_postcard(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """A framed-photo look: cover art (from `background.image`) sits in an inset mat +
    frame in the upper cover, with the title, series, and author on the flat ground below.
    An alternative to full-bleed for uploaded art. Tuned via an optional `postcard` dict."""
    pc = tpl.get('postcard', {})
    pc = pc if isinstance(pc, dict) else {}
    cx = x0 + w / 2.0

    gx, gy, gw, gh = bleed or (x0, y0, w, h)
    canv.saveState()                                     # flat ground over the full-bleed art
    canv.setFillColor(_pal_color(tpl, pc.get('ground', 'bg_bottom')))
    canv.rect(gx, gy, gw, gh, stroke=0, fill=1)
    canv.restoreState()

    margin = _num(pc.get('margin', 0.7), 0.7) * inch
    px0, px1 = x0 + margin, x0 + w - margin
    py0 = y0 + h * _num(pc.get('panel_bottom', 0.42), 0.42)
    py1 = y0 + h * _num(pc.get('panel_top', 0.92), 0.92)
    pw_, ph_ = px1 - px0, py1 - py0
    canv.saveState()                                     # mat
    canv.setFillColor(_pal_color(tpl, pc.get('mat', 'muted')))
    canv.rect(px0, py0, pw_, ph_, stroke=0, fill=1)
    canv.restoreState()

    matb = _num(pc.get('mat_border', 0.12), 0.12) * inch
    ix0, iy0, iw_, ih_ = px0 + matb, py0 + matb, pw_ - 2 * matb, ph_ - 2 * matb
    bg = tpl.get('background', {})
    img = (bg.get('image') or '').strip() if isinstance(bg, dict) else ''
    path = _cover_asset_path(img) if img else None
    if path and os.path.exists(path):
        _draw_image_cover(canv, path, ix0, iy0, iw_, ih_)
    else:                                                # placeholder art field
        canv.saveState()
        canv.setFillColor(_pal_color(tpl, pc.get('placeholder', 'bg_top')))
        canv.rect(ix0, iy0, iw_, ih_, stroke=0, fill=1)
        canv.restoreState()
    canv.saveState()                                     # thin frame around the panel
    canv.setStrokeColor(_pal_color(tpl, pc.get('frame', 'ink')))
    canv.setLineWidth(_num(pc.get('frame_line', 1.0), 1.0))
    canv.rect(px0, py0, pw_, ph_, stroke=1, fill=0)
    canv.restoreState()

    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, pc.get('series_color', 'muted')))
        _tracked_centre(canv, cx, y0 + h * _num(pc.get('series_y', 0.365), 0.365), coll,
                        cf['serif'], cc.get('size', 11), cc.get('tracking', 3.4))

    inner_w = w - 1.4 * inch
    title = _up(meta.get('title') or '')
    tt = tpl.get('title', {})
    trk = _num(pc.get('title_tracking', tt.get('tracking', 0.8)), 0.8)
    lines, tsize = _fit_title_lines(title, cf['display'], _num(pc.get('title_size', 30), 30),
                                    inner_w, trk, min_size=14)
    # the author follows the title down; a long title must leave it clear of
    # the imprint at the foot (or the edge)
    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    floor = y0 + WRAP_SAFE * inch
    if (meta.get('cover_studio') or meta.get('publisher') or '').strip():
        st0 = tpl.get('studio', {})
        floor = _floor_above(y0 + h * _num(st0.get('y', 0.06), 0.06), cf['serif'],
                             st0.get('size', 8.5))

    def bottom(lns, size):
        y = y0 + h * _num(pc.get('title_y', 0.29), 0.29) - size * 1.08 * (len(lns) - 1)
        if accent:
            return y - _num(pc.get('author_gap', 28), 28) - _depth(
                cf['display'], _num(pc.get('author_size', 15), 15))[1]
        return y - _depth(cf['display'], size)[1]

    if title:
        lines, tsize = _shrink_to_clear(title, cf['display'], tsize, inner_w, trk, 14,
                                        bottom, floor)
    leading = tsize * 1.08
    canv.setFillColor(_pal_color(tpl, pc.get('title_color', 'ink')))
    yy = y0 + h * _num(pc.get('title_y', 0.29), 0.29)
    last_y = yy
    for ln in lines:
        _tracked_centre(canv, cx, yy, ln, cf['display'], tsize, trk)
        last_y = yy
        yy -= leading

    accent = _up(meta.get('cover_accent') or meta.get('author') or '')
    if accent:
        ac = tpl.get('accent', {})
        canv.setFillColor(_pal_color(tpl, pc.get('author_color', 'muted')))
        _tracked_centre(canv, cx, last_y - _num(pc.get('author_gap', 28), 28), accent,
                        cf['display'], _num(pc.get('author_size', 15), 15),
                        _num(ac.get('tracking', 2.0), 2.0))

    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, pc.get('studio_color', 'muted')))
        _tracked_centre(canv, cx, y0 + h * _num(st.get('y', 0.06), 0.06), studio,
                        cf['serif'], st.get('size', 8.5), st.get('tracking', 2.4))

    _paint_emblems(canv, tpl, x0, y0, w, h)


# design-family registry + dispatch (all renderers are defined above)
_COVER_DESIGNS = {
    'classic-frame': _paint_cover_panel,
    'photographic':  _design_photographic,
    'typographic':   _design_typographic,
    'geometric':     _design_geometric,
    'vintage':       _design_vintage,
    'minimal':       _design_minimal,
    'stripe':        _design_stripe,
    'postcard':      _design_postcard,
}


def _paint_cover_front(canv, tpl, cf, meta, x0, y0, w, h, bleed=None):
    """Dispatch to the template's cover design family (default 'classic-frame').

    (x0,y0,w,h) is the trimmed panel, which type is laid out in; `bleed` is the
    printed rectangle round it on a wrap, which flat grounds and full-height
    bands fill so the cut can wander without showing what is underneath."""
    _use_lang(meta)
    fn = _COVER_DESIGNS.get(tpl.get('design') or 'classic-frame', _paint_cover_panel)
    safe = 0.125 * inch
    _FRONT.bounds = (x0 + safe, x0 + w - safe)
    _FRONT.over = False
    try:
        fn(canv, tpl, cf, meta, x0, y0, w, h, bleed=bleed)
    finally:
        _FRONT.bounds = None
    # True when a painter had to leave copy off the panel
    return _FRONT.over


# the back-cover photo's printed size, set where it is drawn, for the wrap's
# result (Send to print measures its resolution at that size)
_BACK_IMG = threading.local()


def _paint_back_panel(canv, tpl, cf, meta, x0, y0, w, h):
    """Back cover: border, collection line, blurb, studio footer, and a barcode zone.

    Returns True when the blurb is longer than the panel holds above the
    barcode (what fits is drawn), so the wrap can say so."""
    _use_lang(meta)
    cx = x0 + w / 2.0
    canv.saveState()
    bx0, by0, bx1, by1, gap = _paint_border(canv, tpl, x0, y0, w, h)
    overflow = False
    # barcode reserve zone - white box, lower-right, KDP-style ~2.0" x 1.2"
    bw, bh = 2.0 * inch, 1.2 * inch
    bxr = bx1 - gap - bw
    byr = by0 + gap + 0.15 * inch

    def yat(frac):
        return y0 + h * frac

    cc = tpl.get('collection', {})
    coll = _up(meta.get('cover_collection') or '')
    if coll:
        canv.setFillColor(_pal_color(tpl, cc.get('color', 'gold')))
        _source(canv, 'label', coll)
        # one centred line inside the frame: drawn at its template size it ran
        # across the spine fold (bug hunt 46.5); what still can't fit is flagged
        cw = (bx1 - bx0) - 2 * gap
        csz, ctr = _fit_line(cover_clean(coll), cf['serif'], cc.get('size', 12.5) * 0.85,
                             cw, cc.get('tracking', 3.4))
        if _line_w(cover_clean(coll), cf['serif'], csz, ctr) > cw:
            overflow = True
            coll = _break_overlong([cover_clean(coll)], cf['serif'], csz, cw, ctr)[0]
        _tracked_centre(canv, cx, yat(0.86), coll, cf['serif'], csz, ctr)
        _source(canv)

    # where the photo goes, worked out before the blurb is laid out: it is
    # drawn after the blurb, and placed by itself it was raised above the
    # barcode into the blurb's lower lines (bug hunt 29.5)
    photo = None
    bimg = meta.get('cover_back_image')
    if bimg and os.path.exists(bimg):
        try:
            from reportlab.lib.utils import ImageReader
            ir = ImageReader(_upright(bimg))
            iw, ih = ir.getSize()
            tw = max(meta.get('cover_back_image_w', 1.5), 0.25) * inch
            tw = min(tw, (bx1 - bx0) - 2 * gap)          # keep inside the frame
            thh = tw * (ih / iw) if iw else tw
            # a tall picture is fitted by its height too, and its centre kept
            # far enough in that none of it is cut off at the top or the foot
            room_h = (by1 - by0) - 2 * gap
            if thh > room_h > 0:
                tw, thh = tw * room_h / thh, room_h
            icx = cx
            # The barcode box is painted white over whatever is under it, so a
            # picture that reaches across it sits above it instead - made
            # smaller if the room above the box is too short for it.
            pfloor = by0 + gap
            if icx + tw / 2.0 > bxr:
                pfloor = byr + bh + 0.1 * inch
                above = (by1 - gap) - pfloor
                if thh > above > 0:
                    tw, thh = tw * above / thh, above
            icy = y0 + h * min(max(meta.get('cover_back_image_y', 0.4), 0.0), 1.0)
            icy = min(max(icy, pfloor + thh / 2.0), by1 - gap - thh / 2.0)
            photo = (ir, icx, icy, tw, thh)
        except Exception:
            photo = None

    # blurb — centred serif block in the upper-middle
    blurb = meta.get('cover_blurb') or ''
    if blurb:
        colw = (bx1 - bx0) * 0.82
        canv.setFillColor(_pal_color(tpl, 'ink'))
        top, floor = yat(0.72), byr + bh + 0.2 * inch
        if photo is not None:
            ptop, pbot = photo[2] + photo[4] / 2.0, photo[2] - photo[4] / 2.0
            if ptop < top:
                # a photo below the blurb's start: the blurb stops above it
                floor = max(floor, ptop + 0.2 * inch)
            elif pbot < top + 11.0:
                overflow = True     # placed over the blurb's opening lines

        def layout(size, lead):
            rows = []                     # (line, or None for a gap; step down)
            for para in blurb.split('\n'):
                if not para.strip():
                    rows.append((None, lead * 0.6))
                    continue
                for ln in _wrap_tracked(para, cf['serif'], size, colw, 0.0):
                    rows.append((ln, lead))
            return rows

        # a long blurb steps down in size before it reaches the barcode box,
        # which used to be painted over its lines; at 8 pt what fits is drawn
        size = 11.0
        while True:
            lead = size * 16.0 / 11.0
            rows = layout(size, lead)
            need = sum(step for _, step in rows) - lead
            if top - need >= floor or size <= 8.0:
                break
            size -= 0.5
        yy = top
        _source(canv, 'blurb', blurb, leading=lead, gap=0.6)
        for ln, step in rows:
            if ln is not None:
                if yy < floor:
                    overflow = True
                    break
                _tracked_centre(canv, cx, yy, ln, cf['serif'], size, 0.0)
            yy -= step
        _source(canv)

    # optional author photo / publisher logo — centred, aspect preserved
    if photo is not None:
        ir, icx, icy, tw, thh = photo
        try:
            canv.drawImage(ir, icx - tw / 2.0, icy - thh / 2.0, width=tw, height=thh,
                           preserveAspectRatio=True, mask='auto')
            _BACK_IMG.size = (tw / inch, thh / inch)
        except Exception:
            pass

    canv.setFillColorRGB(1, 1, 1)
    canv.setStrokeGray(0.6)
    canv.setLineWidth(0.6)
    canv.rect(bxr, byr, bw, bh, stroke=1, fill=1)
    canv.setFillGray(0.55)
    # _tracked_centre, not drawCentredString: character spacing is PDF text
    # state, and with no blurb above it the series line's tracking would still
    # be in force and stretch the label past its box
    _tracked_centre(canv, bxr + bw / 2.0, byr + bh / 2.0 - 2, 'ISBN / barcode area',
                    cf['serif'], 7.5, 0.0)

    # studio footer — centred in the space to the LEFT of the barcode so they never collide
    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        foot_cx = (bx0 + gap + (bxr - 0.12 * inch)) / 2.0
        # measured into the room left of the box, not just centred there
        ssize, strack = _fit_line(studio, cf['serif'], st.get('size', 8.5),
                                  (bxr - 0.12 * inch) - (bx0 + gap),
                                  st.get('tracking', 2.4))
        canv.setFillColor(_pal_color(tpl, st.get('color', 'muted')))
        _tracked_centre(canv, foot_cx, byr + bh / 2.0 - ssize * 0.35, studio,
                        cf['serif'], ssize, strack)
    canv.restoreState()
    return overflow


def _paint_flap(canv, tpl, cf, meta, x0, y0, w, h, side):
    """A dust-jacket flap: the front one sells the book, the back one the author.

    A flap is a tall, narrow column — under three inches of measure once it is
    inset — so it takes the back panel's serif at a smaller size and none of
    its furniture: no border (the fold is its edge), no ornament. The book's
    title heads the front flap, the way a jacket does, because the flap is what
    a browser reads with the book open in their hands.
    """
    _use_lang(meta)
    pad = min(0.42 * inch, w * 0.14)
    colw = w - 2 * pad
    if colw <= 24:                       # a flap too narrow to set type in
        return False
    cx = x0 + w / 2.0
    size, lead = 9.5, 13.5
    canv.saveState()

    top = y0 + h - 0.9 * inch
    ink = None                           # the lowest line drawn, for the warning
    if side == 'front':
        title = _up(meta.get('title') or '')
        if title:
            canv.setFillColor(_pal_color(tpl, tpl.get('title', {}).get('color', 'gold')))
            # a word wider than the flap kept its line and spilled over both
            # folds (bug hunt 46.6): it steps down to 9 pt, then breaks
            tsz = 13.0
            lines = _wrap_tracked(title, cf['display'], tsz, colw, 1.2)
            while tsz > 9 and any(_line_w(ln, cf['display'], tsz, 1.2) > colw for ln in lines):
                tsz -= 1
                lines = _wrap_tracked(title, cf['display'], tsz, colw, 1.2)
            for ln in _break_overlong(lines, cf['display'], tsz, colw, 1.2):
                _tracked_centre(canv, cx, top, ln, cf['display'], tsz, 1.2)
                ink = top
                top -= tsz + 4
            top -= 10
        body = ((meta.get('cover_jacket_blurb') or '').strip()
                or (meta.get('cover_blurb') or '').strip())
    else:
        label = 'ABOUT THE AUTHOR' if (meta.get('cover_author_bio') or '').strip() else ''
        if label:
            canv.setFillColor(_pal_color(tpl, tpl.get('collection', {}).get('color', 'gold')))
            _tracked_centre(canv, cx, top, label, cf['serif'], 8.0, 2.6)
            top -= 20
        # the author photo belongs on the back flap of a jacket, not the panel
        bimg = meta.get('cover_back_image')
        if bimg and os.path.exists(bimg):
            try:
                from reportlab.lib.utils import ImageReader
                ir = ImageReader(_upright(bimg))
                iw, ih = ir.getSize()
                tw = min(max(meta.get('cover_back_image_w', 1.5), 0.25) * inch, colw)
                thh = tw * (ih / iw) if iw else tw
                # a tall picture is fitted by its height as well, above the
                # imprint (bug hunt 46.7): fitted by width only it ran off the sheet
                has_studio = bool(_up(meta.get('cover_studio') or meta.get('publisher') or ''))
                room = top - (y0 + (0.55 * inch + 12 if has_studio else 0.4 * inch))
                if thh > room > 0:
                    tw, thh = tw * room / thh, room
                canv.drawImage(ir, cx - tw / 2.0, top - thh, width=tw, height=thh,
                               preserveAspectRatio=True, mask='auto')
                _BACK_IMG.size = (tw / inch, thh / inch)
                top -= thh + 14
            except Exception:
                pass
        body = meta.get('cover_author_bio') or ''

    if body:
        canv.setFillColor(_pal_color(tpl, 'ink'))
        yy = top
        for para in body.split('\n'):
            if not para.strip():
                yy -= lead * 0.6
                continue
            for ln in _wrap_tracked(para, cf['serif'], size, colw, 0.0):
                # _tracked_left, not drawString: character spacing is part of the
                # PDF text state, so the tracking set by the line above would
                # still be in force and the flap copy would run past its fold
                _tracked_left(canv, x0 + pad, yy, ln, cf['serif'], size, 0.0)
                ink = yy
                yy -= lead

    st = tpl.get('studio', {})
    studio = _up(meta.get('cover_studio') or meta.get('publisher') or '')
    if studio:
        canv.setFillColor(_pal_color(tpl, st.get('color', 'muted')))
        _tracked_centre(canv, cx, y0 + 0.55 * inch, studio,
                        cf['serif'], min(st.get('size', 8.5), 8.0),
                        st.get('tracking', 2.4))
    canv.restoreState()
    # Whether the copy ran past its room - into the imprint, or off the flap -
    # for the caller to warn about: the flap has no smaller size to fall back to
    # (the title too: a long one with no copy under it ran off unwarned, 49.6)
    floor = y0 + (0.55 * inch + 12 if studio else 0.4 * inch)
    return ink is not None and ink - size * 0.25 < floor


def _depth(font, size):
    """How far a face reaches above and below its baseline at `size` (points,
    both positive): the ascent and descent the font declares, not the ink of
    any one string, so a line of capitals and a line with descenders get the
    same room."""
    asc, desc = pdfmetrics.getAscentDescent(font, size)
    return asc, abs(desc)


def _spine_layout(title, author, font, w, h):
    """Sizes and baselines for spine text, across a spine `w` points wide.

    The title (and the author under it, at 0.62 of its size) are set as one
    block, centred across the spine and sized so the whole block - ascent of
    the first line to descent of the last - stays inside the spine's safe zone
    (WRAP_SPINE_SAFE each side of the folds). Along the spine the title takes
    no more than 82% of the height. If the two lines would have to drop below
    7 pt to fit across, the author is left off and the title takes the room;
    if the title won't fit even at 4 pt, the spine is too thin for type and
    None is returned. Otherwise (tsize, title baseline, asize, author baseline),
    baselines as offsets from the spine's centre line towards the front, and
    the author parts None when it is left off.
    """
    room = w - 2 * WRAP_SPINE_SAFE * inch
    gap = 0.12                                   # between the lines, in title sizes

    def fit(with_author):
        size = 15.0
        while size > 4:
            ta, td = _depth(font, size)
            block = ta + td
            if with_author:
                aa, ad = _depth(font, size * 0.62)
                block += gap * size + aa + ad
                # the byline runs along the spine as well: a long one at the
                # title's 0.62 ran past both ends of the wrap
                if stringWidth(author, font, size * 0.62) > h * 0.82:
                    size -= 0.25
                    continue
            if block <= room and stringWidth(title, font, size) <= h * 0.82:
                return size
            size -= 0.25
        return None

    tsize = fit(bool(author)) if author else None
    two = tsize is not None and tsize >= 7
    if not two:
        tsize = fit(False)
        if tsize is None:
            return None
    ta, td = _depth(font, tsize)
    if not two or not author:
        return tsize, (ta + td) / 2.0 - ta, None, None
    asize = tsize * 0.62
    aa, ad = _depth(font, asize)
    block = ta + td + gap * tsize + aa + ad
    tbase = block / 2.0 - ta
    return tsize, tbase, asize, tbase - td - gap * tsize - aa


def _paint_spine(canv, tpl, cf, meta, x0, y0, w, h, draw_text=True):
    """Rotated spine text (title + author), if allowed and wide enough to carry it.
    Returns whether any was drawn."""
    _use_lang(meta)
    if not draw_text or w < 0.10 * inch:   # retailer minimum not met, or physically too thin
        return False
    title = _up(meta.get('title') or '')
    author = _up(meta.get('cover_accent') or meta.get('author') or '')
    if not title and not author:
        return False
    if not title:                          # an author alone is set the way a title would be
        title, author = author, ''
    cx = x0 + w / 2.0
    cy = y0 + h / 2.0
    layout = _spine_layout(title, author, cf['display'], w, h)
    if layout is None:                     # no room for type inside the safe margins
        return False
    tsize, tbase, asize, abase = layout
    canv.saveState()
    canv.translate(cx, cy)
    canv.rotate(-90)               # reads top-to-bottom (US/UK convention)
    canv.setFillColor(_pal_color(tpl, tpl.get('title', {}).get('color', 'gold')))
    _tracked_centre(canv, 0, tbase, title, cf['display'], tsize, 0.0)
    if asize:
        acol = _pal_color(tpl, tpl.get('accent', {}).get('color', 'teal'))
        # a template may colour its accent for a band on the front (dark on a
        # gold band); on the spine's own ground that can all but vanish
        pal = tpl.get('palette', {})
        grounds = [_hex(pal[k]) for k in ('bg_top', 'bg_bottom')
                   if isinstance(pal.get(k), str)]
        if grounds and min(contrast(acol, g) for g in grounds) < 2.5:
            acol = _pal_color(tpl, tpl.get('title', {}).get('color', 'gold'))
        canv.setFillColor(acol)
        _tracked_centre(canv, 0, abase, author, cf['display'], asize, 0.0)
    canv.restoreState()
    return True


def _paint_wrap_guides(canv, W, H, folds, y0, panel_h, wrap=0.0):
    """Dashed proof guides for the folds and the zones art must not rely on.

    Magenta marks every vertical the press folds or trims at — two on a
    paperback, four on a case laminate, six on a jacket — plus the top and
    bottom of the panels. A second, blue rectangle marks the **turn-in**:
    everything outside it is glued around the board and will never be seen, so
    it is a different kind of boundary from a trim line and is drawn as one.
    Proof only — never send a guided PDF to print.
    """
    canv.saveState()
    canv.setLineWidth(0.5)
    canv.setDash(4, 3)
    if wrap:
        canv.setStrokeColorRGB(0.25, 0.55, 0.85)
        canv.rect(wrap, wrap, W - 2 * wrap, H - 2 * wrap, stroke=1, fill=0)
    canv.setStrokeColorRGB(0.85, 0.2, 0.5)
    for x in sorted(set(round(v, 4) for v in folds)):
        canv.line(x, 0, x, H)
    canv.line(0, y0, W, y0)
    canv.line(0, y0 + panel_h, W, y0 + panel_h)
    canv.restoreState()


def build_cover_wrap(tpl, cf, meta, dims, out_path, guides=False, canv=None):
    """Render a standalone print-ready wrap PDF: back + spine + front + bleed.

    dims: {'trim_w','trim_h','spine_w','bleed'} in inches, plus optional
    'pages' and 'spine_text_min' (retailer rule for when spine text is allowed).

    A **case laminate** hardcover (`binding: 'hardcover'`) is the same three
    panels with two more allowances, and is laid out by the retailers' own
    formula — `wrap + bleed + back + hinge + spine + hinge + front + bleed +
    wrap` across, `wrap + bleed + trim + bleed + wrap` down:
      * `wrap`  — the turn-in glued around the boards (0.625" at both KDP and
        IngramSpark). Nothing that must be seen may sit in it.
      * `hinge` — the channel each side of the spine where the case bends.
        It is a *gap*, not a panel: the panel painters are handed their own
        rectangles, so type stays out of the crease without knowing about it.
    A paperback passes neither, making both zero and the geometry identical to
    what it was before hardcover existed.

    A **dust jacket** (`binding: 'jacket'`) wraps the finished case rather than
    the block, so its panels are the *board* — trim plus `board_ext` on the
    fore-edge, and on both the head and the tail — and it gains a folded flap
    at each end instead of a turn-in:
    `bleed + flap + panel + hinge + spine + hinge + panel + flap + bleed`
    across, `bleed + trim + 2·board_ext + bleed` down. Laid flat and printed
    side up the order is back flap, back, spine, front, front flap — the flaps
    fold in behind the covers they adjoin.

    `canv` paints into a canvas the caller already has instead of a new file -
    the wrap designer's "Customise this design" hands it a recording canvas.

    Returns the finished wrap dimensions (inches) and whether spine text was drawn.
    """
    _use_lang(meta)
    from reportlab.pdfgen import canvas as _canvas
    g = wrap_geometry(dims)
    jacket = g['binding'] == 'jacket'
    sp, bl = g['spine_w'] * inch, g['bleed'] * inch
    wrap, hinge = g['wrap'] * inch, g['hinge'] * inch
    flap = g['flap'] * inch
    edge = g['edge'] * inch
    pw, ph = g['panel_w'] * inch, g['panel_h'] * inch
    W, H = g['wrap_w'] * inch, g['wrap_h'] * inch
    draw_spine = g['spine_text']
    c = canv if canv is not None else wrap_canvas(out_path, g, meta)
    pal = tpl.get('palette', {})
    _paint_gradient(c, pal, 0, 0, W, H)
    back_x = edge + flap
    spine_x = back_x + pw + hinge
    front_x = spine_x + sp + hinge
    panel_meta = meta
    if jacket:
        # On a jacket the flaps own the author photo and — unless the jacket
        # has copy of its own — the blurb, so the back panel doesn't print the
        # same paragraph twice on one piece of paper. Set a jacket blurb and
        # the back panel keeps its own text.
        panel_meta = dict(meta)
        panel_meta.pop('cover_back_image', None)
        if not (meta.get('cover_jacket_blurb') or '').strip():
            panel_meta.pop('cover_blurb', None)
    _BACK_IMG.size = None
    back_over = _paint_back_panel(c, tpl, cf, panel_meta, back_x, edge, pw, ph)
    drew_spine = _paint_spine(c, tpl, cf, meta, spine_x, edge, sp, ph, draw_text=draw_spine)
    art = _front_art(meta)
    # The front's art runs past the trim to the outer edge of the sheet — bleed,
    # and on a case the turn-in too — so nothing else can appear at the
    # fore-edge; a jacket stops at the fold instead, because past it is the
    # flap, which folds in and is not front. Uploaded art (#66) fills it, and so
    # do a template's background art, flat ground and full-height bands.
    art_w, art_h = front_art_size(g)
    front_bleed = (front_x, 0.0, art_w * inch, art_h * inch)
    if art:
        _paint_image_front(c, cf, meta, *front_bleed, (front_x, edge, pw, ph))
    else:
        _paint_background(c, tpl, front_x, edge, pw, ph, bleed=front_bleed)
        front_over = _paint_cover_front(c, tpl, cf, meta, front_x, edge, pw, ph,
                                        bleed=front_bleed)
    overflow = ['back cover'] if back_over else []
    if not art and front_over:
        overflow.append('front cover')
    if flap:
        if _paint_flap(c, tpl, cf, meta, edge, edge, flap, ph, 'back'):
            overflow.append('back flap')
        if _paint_flap(c, tpl, cf, meta, front_x + pw, edge, flap, ph, 'front'):
            overflow.append('front flap')
    if guides:
        folds = [edge, edge + flap, back_x + pw, spine_x, spine_x + sp,
                 front_x, front_x + pw, front_x + pw + flap]
        _paint_wrap_guides(c, W, H, folds, edge, ph, wrap=wrap)
    if canv is None:
        c.showPage()
        c.save()
    return {'wrap_w': round(g['wrap_w'], 3), 'wrap_h': round(g['wrap_h'], 3),
            'spine_w': round(g['spine_w'], 4), 'spine_text': bool(drew_spine),
            'overflow': overflow,
            'glyphs_missing': cover_glyphs_missing(meta, cf),
            # the author photo as drawn (inches): fitted to its panel or flap,
            # which can be smaller than the width asked for
            'back_image_in': getattr(_BACK_IMG, 'size', None),
            'binding': g['binding'], 'front': 'image' if art else 'designed',
            'wrap': round(g['wrap'], 4), 'hinge': round(g['hinge'], 4),
            'flap': round(g['flap'], 4), 'panel_w': round(g['panel_w'], 4)}


# Advisory zones for anyone designing a wrap by hand. Not retailer minimums —
# a margin comfortably inside what KDP and IngramSpark ask for.
WRAP_SAFE = 0.25          # inches inside every trim and fold for type and faces
WRAP_SPINE_SAFE = 0.0625  # each side of the spine
BARCODE = (2.0, 1.2)      # the back-cover barcode reserve, inches (w, h)


def wrap_geometry(dims):
    """Every measurement of a wrap, in inches — the one place its layout is worked out.

    `build_cover_wrap` paints from it and the cover-specs page and blank guide
    template report it, so a writer designing their own wrap is handed exactly
    the numbers a designed wrap would have been built to. `dims` takes the same
    keys as `build_cover_wrap`. Panels are measured from the left/bottom edge.
    """
    binding = dims.get('binding', 'paperback')
    hard = binding == 'hardcover'
    jacket = binding == 'jacket'
    tw, th = dims['trim_w'], dims['trim_h']
    sp = max(dims.get('spine_w', 0.0), 0.0)
    bl = dims.get('bleed', 0.125)
    wrap = max(dims.get('wrap', 0.625), 0.0) if hard else 0.0
    hinge = max(dims.get('hinge', 0.375), 0.0) if (hard or jacket) else 0.0
    flap = max(dims.get('flap', 3.5), 0.0) if jacket else 0.0
    # the board past the trim: head and tail, and the fore-edge (where a case's
    # board can be narrower than the pages, as IngramSpark's is)
    bext = (max(dims.get('board_ext', 0.125 if jacket else 0.0) or 0.0, 0.0)
            if (hard or jacket) else 0.0)
    bext_w = dims.get('board_ext_w') if (hard or jacket) else 0.0
    bext_w = bext if bext_w is None else max(bext_w, -tw / 2)
    pages = dims.get('pages')
    smin = dims.get('spine_text_min', 0) or 0
    edge = wrap + bl                       # outer allowance before a panel starts
    pw = tw + bext_w                       # panel width: the board on a case or jacket
    ph = th + 2 * bext                     # panel height, likewise
    back_x = edge + flap
    spine_x = back_x + pw + hinge
    return {
        'binding': binding if binding in ('hardcover', 'jacket') else 'paperback',
        'trim_w': tw, 'trim_h': th, 'spine_w': sp, 'bleed': bl, 'wrap': wrap,
        'hinge': hinge, 'flap': flap, 'board_ext': bext, 'board_ext_w': bext_w,
        'edge': edge,
        'panel_w': pw, 'panel_h': ph,
        'wrap_w': 2 * edge + 2 * flap + 2 * pw + 2 * hinge + sp,
        'wrap_h': 2 * edge + ph,
        'back_x': back_x, 'spine_x': spine_x, 'front_x': spine_x + sp + hinge,
        # type needs room inside the spine's own safe margins as well as the
        # retailer's page minimum: a spine just over 0.10" passed here while
        # its two margins left nothing for the painter to set
        'spine_text': ((pages is None or pages >= smin)
                       and sp >= max(0.10, 2 * WRAP_SPINE_SAFE + 0.05)),
    }


def wrap_canvas(out_path, g, meta=None, title=''):
    """A canvas for a wrap sheet of geometry `g`. It says where the finished
    cover is - the TrimBox, the sheet less its bleed (and a case's turn-in);
    the BleedBox is the sheet (bug hunt 42.3) - and whose book it is: the
    title, author and language from `meta`, not ReportLab's 'untitled' and
    'anonymous' (42.10)."""
    from reportlab.pdfgen import canvas as _canvas
    from epub import book_lang
    W, H, e = g['wrap_w'] * inch, g['wrap_h'] * inch, g['edge'] * inch
    meta = meta or {}
    c = _canvas.Canvas(out_path, pagesize=(W, H),
                       lang=book_lang(meta) if meta else None,
                       trimBox=(e, e, W - e, H - e), bleedBox=(0, 0, W, H))
    c.setTitle(str(meta.get('title') or title or ''))
    c.setAuthor(str(meta.get('author') or ''))
    return c


def front_art_size(g):
    """The rectangle, in inches, that uploaded front-cover art has to fill.

    Not the trim and not the whole sheet: the front panel *plus* every
    allowance outside it that still gets printed. One function, so the
    resolution a package checks is the resolution the wrap actually asks for —
    `build_cover_wrap` paints to these same two numbers.
    """
    art_w = g['panel_w'] if g['flap'] else g['wrap_w'] - g['front_x']
    return round(art_w, 4), round(g['wrap_h'], 4)


def wrap_pixels(g, dpi=300):
    """Canvas size in pixels for a wrap at `dpi`, rounded up so no bleed is lost."""
    import math
    return (math.ceil(round(g['wrap_w'] * dpi, 6)), math.ceil(round(g['wrap_h'] * dpi, 6)))


def build_wrap_guide(dims, out_path, caption=''):
    """A blank, labelled wrap at full size — a template to design a custom cover over.

    Shaded bleed (and turn-in on a case), grey hinges, dashed safe areas, the
    barcode reserve, and the same magenta trim/fold lines as a proofed wrap.
    Meant to sit as a locked bottom layer in a design app and be hidden before
    export, which the legend on the back panel says. Returns `wrap_geometry`.
    """
    from reportlab.pdfgen import canvas as _canvas
    g = wrap_geometry(dims)
    I = inch
    W, H = g['wrap_w'] * I, g['wrap_h'] * I
    edge, wrap, hinge, flap = g['edge'] * I, g['wrap'] * I, g['hinge'] * I, g['flap'] * I
    pw, ph, sp = g['panel_w'] * I, g['panel_h'] * I, g['spine_w'] * I
    back_x, spine_x, front_x = g['back_x'] * I, g['spine_x'] * I, g['front_x'] * I
    S, SS = WRAP_SAFE * I, WRAP_SPINE_SAFE * I
    y0 = edge

    c = wrap_canvas(out_path, g, title='Cover wrap template')
    # zones, outermost first: turn-in, bleed, then the trimmed cover
    if wrap:
        c.setFillColorRGB(0.86, 0.92, 0.98)
        c.rect(0, 0, W, H, stroke=0, fill=1)
    c.setFillColorRGB(0.99, 0.88, 0.88)
    c.rect(wrap, wrap, W - 2 * wrap, H - 2 * wrap, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.rect(edge, y0, W - 2 * edge, ph, stroke=0, fill=1)
    if hinge:
        c.setFillGray(0.9)
        c.rect(back_x + pw, y0, hinge, ph, stroke=0, fill=1)
        c.rect(spine_x + sp, y0, hinge, ph, stroke=0, fill=1)

    c.saveState()
    c.setStrokeColorRGB(0.1, 0.55, 0.3)
    c.setLineWidth(0.6)
    c.setDash(3, 2)
    panels = [(back_x, pw), (front_x, pw)]
    if flap:
        panels += [(edge, flap), (front_x + pw, flap)]
    for x, w in panels:
        if w > 2 * S:
            c.rect(x + S, y0 + S, w - 2 * S, ph - 2 * S, stroke=1, fill=0)
    if sp > 2 * SS:
        c.rect(spine_x + SS, y0 + S, sp - 2 * SS, ph - 2 * S, stroke=1, fill=0)
    c.restoreState()

    folds = [edge, edge + flap, back_x + pw, spine_x, spine_x + sp,
             front_x, front_x + pw, front_x + pw + flap]
    _paint_wrap_guides(c, W, H, folds, y0, ph, wrap=wrap)

    bw, bh = BARCODE[0] * I, BARCODE[1] * I
    if pw >= bw + 2 * S and ph >= bh + 2 * S:
        bx, by = back_x + pw - S - bw, y0 + S
        c.setStrokeGray(0.45)
        c.setLineWidth(0.6)
        c.setFillColorRGB(1, 1, 1)
        c.rect(bx, by, bw, bh, stroke=1, fill=1)
        c.setFillGray(0.35)
        c.setFont('Helvetica', 8)
        c.drawCentredString(bx + bw / 2, by + bh / 2 + 2, 'ISBN barcode area')
        c.drawCentredString(bx + bw / 2, by + bh / 2 - 9,
                            f'{BARCODE[0]:g}" x {BARCODE[1]:g}"')

    def label(cx, big, small):
        cy = y0 + ph * 0.5
        c.setFillGray(0.3)
        c.setFont('Helvetica-Bold', 14)
        c.drawCentredString(cx, cy, big)
        c.setFont('Helvetica', 9)
        c.drawCentredString(cx, cy - 14, small)

    size = f'{g["panel_w"]:g}" x {g["panel_h"]:g}"'
    label(back_x + pw / 2, 'BACK COVER', size)
    label(front_x + pw / 2, 'FRONT COVER', size)
    if flap:
        label(edge + flap / 2, 'BACK FLAP', f'{g["flap"]:g}" wide')
        label(front_x + pw + flap / 2, 'FRONT FLAP', f'{g["flap"]:g}" wide')
    if sp >= 0.2 * I:
        c.saveState()
        c.translate(spine_x + sp / 2, y0 + ph / 2)
        c.rotate(90)
        c.setFillGray(0.3)
        c.setFont('Helvetica-Bold', min(10, sp * 0.45))
        c.drawCentredString(0, -3, f'SPINE {g["spine_w"]:.4f}"')
        c.restoreState()

    px = wrap_pixels(g)
    legend = [caption,
              f'Full wrap {g["wrap_w"]:.4f}" x {g["wrap_h"]:.4f}"  ({px[0]} x {px[1]} px at 300 dpi)',
              f'Spine {g["spine_w"]:.4f}"' + ('' if g['spine_text'] else ' - no spine text at this page count'),
              'Pink: bleed - run background art to the edge; it is trimmed off']
    if wrap:
        legend.append('Blue: turn-in - glued around the boards, never seen')
    if hinge:
        legend.append('Grey: hinge - keep type out of the crease')
    legend += [f'Green dashes: safe area - keep type and faces inside ({WRAP_SAFE:g}")',
               'Magenta dashes: trim and fold lines',
               'TEMPLATE ONLY - hide or delete this layer before you export']
    c.setFillGray(0.25)
    ly = y0 + ph - S - 12
    lx = back_x + S + 6
    for i, line in enumerate(l for l in legend if l):
        c.setFont('Helvetica-Bold' if i == 0 else 'Helvetica', 8.5)
        c.drawString(lx, ly, line)
        ly -= 12
    c.showPage()
    c.save()
    return g


# ---------------------------------------------------------------- fonts
def register_fonts(preset):
    fam   = preset.get('font_family', 'Book')
    files = preset.get('font_files', {
        'regular': 'Book-Regular.ttf',
        'bold': 'Book-Bold.ttf',
        'italic': 'Book-Italic.ttf',
    })
    roles   = {}
    details = {}  # role -> {'file': str, 'ok': bool, 'error': str|None}

    for role, fname in files.items():
        path = fname if os.path.isabs(fname) else os.path.join(FONT_DIR, fname)
        if os.path.exists(path):
            try:
                roles[role]   = font_for(path)
                details[role] = {'file': fname, 'ok': True, 'error': None}
            except Exception as e:
                details[role] = {'file': fname, 'ok': False, 'error': str(e)}
        else:
            details[role] = {'file': fname, 'ok': False, 'error': 'file not found'}

    fallback = 'regular' not in roles
    if fallback:
        roles = {'regular': 'Times-Roman', 'bold': 'Times-Bold',
                 'italic': 'Times-Italic'}
        fam = 'Times'
    else:
        # the family that <b> and <i> look up, named for these files, not the
        # style's family name: two styles can share that with different files
        faces = (roles['regular'], roles.get('bold', roles['regular']),
                 roles.get('italic', roles['regular']))
        with _FONT_LOCK:
            fam_name = 'TSF-' + hashlib.sha1('|'.join(faces).encode('utf-8')).hexdigest()[:10]
            # no bold file: bold italic keeps the italic face rather than
            # dropping back to upright
            bold_italic = faces[2] if faces[1] == faces[0] else faces[1]
            pdfmetrics.registerFontFamily(fam_name, normal=faces[0], bold=faces[1],
                                          italic=faces[2], boldItalic=bold_italic)
            # a file standing in for a missing face is mapped back to the last
            # role it was registered for: the regular face read as bold, and
            # an <i> inside it found no flag to change. Regular is regular.
            from reportlab.lib.fonts import addMapping
            addMapping(fam_name, 0, 0, faces[0])

    return {
        'family':   fam,
        'regular':  roles['regular'],
        'bold':     roles.get('bold',   roles['regular']),
        'italic':   roles.get('italic', roles['regular']),
        # titles and headings (#74 Phase 3), only when the style names one and
        # the body faces loaded: a fallback book stays all Times
        'display':  None if fallback else roles.get('display'),
        'fallback': fallback,
        'details':  details,
    }


# ---------------------------------------------------------------- flowables
def _draw_ornament(canv, oid, x0, y0, w, h, color=None, fx=False, fy=False):
    """Paint a bundled vector ornament into the box (x0, y0, w, h).

    Walks the same primitive list `ornaments.svg()` walks, so the mark in the
    PDF and the one in the EPUB come from one definition. The box maps the
    ornament's own coordinates (x 0→aspect, y 0→1) with a single uniform
    scale, which is why line widths and radii can be given in box-height units.
    `fx` / `fy` mirror it across the box (a corner piece in the other three
    corners); `color` is its ink, black when not given.
    """
    d = _orn.get(oid)
    if not d:
        return False
    s = h  # uniform: the ornament box is `aspect` wide by 1 tall
    a = d['aspect']
    def P(x, y):
        return (x0 + ((a - x) if fx else x) * s, y0 + ((1 - y) if fy else y) * s)

    canv.saveState()
    ink = color if color is not None else _colors.black
    canv.setFillColor(ink)
    canv.setStrokeColor(ink)
    canv.setLineCap(1)
    canv.setLineJoin(1)
    for op in d['ops']:
        kind = op[0]
        if kind == 'poly':
            p = canv.beginPath()
            p.moveTo(*P(*op[1][0]))
            for pt in op[1][1:]:
                p.lineTo(*P(*pt))
            p.close()
            canv.drawPath(p, fill=1, stroke=0)
        elif kind == 'dot':
            canv.circle(*P(op[1], op[2]), op[3] * s, fill=1, stroke=0)
        elif kind == 'line':
            canv.setLineWidth(op[5] * s)
            canv.line(*P(op[1], op[2]), *P(op[3], op[4]))
        else:  # fill / stroke path
            p = canv.beginPath()
            for seg in op[1]:
                if seg[0] == 'm':
                    p.moveTo(*P(seg[1], seg[2]))
                elif seg[0] == 'l':
                    p.lineTo(*P(seg[1], seg[2]))
                elif seg[0] == 'c':
                    p.curveTo(*P(seg[1], seg[2]), *P(seg[3], seg[4]), *P(seg[5], seg[6]))
                else:
                    p.close()
            if kind == 'fill':
                canv.drawPath(p, fill=1, stroke=0)
            else:
                canv.setLineWidth(op[2] * s)
                canv.drawPath(p, fill=0, stroke=1)
    canv.restoreState()
    return True


class SceneBreak(Flowable):
    def __init__(self, glyph, font, size, gap, image_path=None,
                 ornament=None, ornament_width=0.0, max_h=0.0):
        super().__init__()
        self.glyph, self.font, self.size, self.gap = glyph, font, size, gap
        self.image_path = image_path
        self.ornament = ornament
        self.ornament_width = ornament_width
        self.orn_size = (0.0, 0.0)
        self.max_h = max_h          # the page's text height: a mark fits a page
        self.glyph_size = size

    def wrap(self, w, h):
        self.width = w
        mark_h = self.size
        if self.ornament:
            ow, oh = _orn.size(self.ornament, w, self.ornament_width)
            # a width that fits the measure can still be taller than the page
            # (a square star across a landscape trim): scaled down, shape kept,
            # rather than a frame that can never hold it and a failed build
            room = (self.max_h - 2 * self.gap) * 0.9 if self.max_h else 0
            if room > 0 and oh > room:
                ow, oh = ow * room / oh, room
            self.orn_size = (ow, oh)
            if self.orn_size[1]:
                mark_h = self.orn_size[1]
        # a text mark wider than the measure is set smaller to fit, not
        # centred off both edges of the trim
        self.glyph_size = self.size
        try:
            gw = stringWidth(self.glyph or '', self.font, self.size)
            if w and gw > w:
                self.glyph_size = self.size * w / gw
        except Exception:
            pass
        self.height = self.gap * 2 + mark_h
        return (w, self.height)

    def draw(self):
        if self.ornament and self.orn_size[1]:
            ow, oh = self.orn_size
            if _draw_ornament(self.canv, self.ornament,
                              (self.width - ow) / 2.0, self.gap, ow, oh):
                return
        if self.image_path and os.path.exists(self.image_path):
            try:
                from reportlab.lib.utils import ImageReader
                ir  = ImageReader(_upright(self.image_path))
                iw, ih = ir.getSize()
                img_h = self.size
                img_w = img_h * (iw / ih)
                y = self.gap
                if self.width and img_w > self.width:
                    # a wide rule-like image: scaled to the measure and centred
                    # in its line, never out into the margins and off the trim
                    img_w = self.width
                    img_h = img_w * (ih / iw)
                    y = self.gap + (self.size - img_h) / 2.0
                x = (self.width - img_w) / 2.0
                self.canv.drawImage(ir, x, y,
                                    width=img_w, height=img_h, mask='auto')
                return
            except Exception:
                pass
        # Fallback: text glyph
        self.canv.setFont(self.font, self.glyph_size)
        self.canv.drawCentredString(self.width / 2.0, self.gap, self.glyph)


class RectoBreak(Flowable):
    width = height = 0
    def wrap(self, w, h): return (0, 0)
    def draw(self): pass


class BlankMarker(Flowable):
    width = height = 0
    def wrap(self, w, h): return (0, 0)
    def draw(self): self.canv._is_blank = True


class _BlankPara(Paragraph):
    """A paragraph whose every page is blank of furniture: a part divider's
    title, which a long one can run over two pages (bug hunt 52.4). ReportLab
    builds the pieces of a split paragraph from its class, so each piece is
    one too."""

    def draw(self):
        self.canv._is_blank = True
        Paragraph.draw(self)


class OpenerMarker(Flowable):
    width = height = 0
    def wrap(self, w, h): return (0, 0)
    def draw(self): self.canv._is_opener = True


class TocMarker(Flowable):
    """Chapter opener marker that also records its page for TOC generation.

    It is also where a chapter enters the PDF bookmarks and the running heads:
    `label` is what both show, the title or, for an untitled chapter, its
    number label.
    """
    width = height = 0

    def __init__(self, idx, title, part=None, label=None):
        super().__init__()
        self.idx, self.title, self.part = idx, title, part
        self.label = label or title or ''

    def wrap(self, w, h): return (0, 0)

    def draw(self):
        self.canv._is_opener = True
        doc = self.canv._doctemplate
        if hasattr(doc, '_toc_entries'):
            doc._toc_entries.append({
                'idx':   self.idx,
                'title': self.title,
                'part':  self.part,
                'label': self.label,
                'page':  self.canv.getPageNumber(),
            })
        if isinstance(doc, BookDoc):
            text = _outline_text(self.label)
            doc._ol_chapter = 1 if self.part else 0
            doc._outline(self.canv, text, doc._ol_chapter)
            doc._rh_chapter, doc._rh_section = text, None


class OutlineMarker(Flowable):
    """A part divider's place in the PDF bookmarks (the top level)."""
    width = height = 0

    def __init__(self, title):
        super().__init__()
        self.title = title

    def wrap(self, w, h): return (0, 0)

    def draw(self):
        doc = self.canv._doctemplate
        if isinstance(doc, BookDoc):
            doc._outline(self.canv, _outline_text(self.title), 0)


class RunningHeadMarker(Flowable):
    """Back matter's own name in a running head set by chapter or section, so
    the Notes pages don't carry the last chapter's title."""
    width = height = 0

    def __init__(self, text):
        super().__init__()
        self.text = text

    def wrap(self, w, h): return (0, 0)

    def draw(self):
        doc = self.canv._doctemplate
        if isinstance(doc, BookDoc):
            doc._rh_chapter, doc._rh_section = _outline_text(self.text), None


def _outline_text(markup):
    """Words for a bookmark or a running head: the markup and note numbers of a
    heading taken out, entities turned back into characters."""
    import html as _html
    text = _NOTE_SUPER_RE.sub('', _NOTE_MARK_RE.sub('', markup or ''))
    return ' '.join(_html.unescape(_plain(text)).split())


def _heading_para(text, style, level):
    """A heading inside a chapter, tagged for the contents, the bookmarks and
    the running heads (`BookDoc.afterFlowable` reads the tag once it is set)."""
    para = HeadingPara(text, style)
    para._ts_heading = (level, _outline_text(text))
    return para


class HeadingPara(Paragraph):
    """A heading that can report itself. In one column `BookDoc.afterFlowable`
    reads its tag; inside a column run the document never sees it (the run
    draws its own content), so there it reports as it is drawn."""
    _ts_in_columns = False

    def split(self, availWidth, availHeight):
        # the pieces ReportLab builds are new paragraphs: the first carries
        # the tag on, or a heading split over a page left the contents, the
        # bookmarks and the running head without it
        parts = Paragraph.split(self, availWidth, availHeight)
        if parts:
            tag = getattr(self, '_ts_heading', None)
            if tag is not None:
                parts[0]._ts_heading = tag
            for p in parts:
                p._ts_in_columns = self._ts_in_columns
        return parts

    def draw(self):
        Paragraph.draw(self)
        if self._ts_in_columns and getattr(self, '_ts_heading', None):
            doc = getattr(self.canv, '_doctemplate', None)
            if isinstance(doc, BookDoc):
                doc._note_heading(self._ts_heading)
                self._ts_heading = None


# Two columns (#74 Phase 4): `count` 1 or 2; the `gap` between the columns in
# inches; a hairline `rule` down the gap; `balance_end` evens the two columns
# where a chapter ends (off, the first column fills before the second starts).
COLUMNS_DEFAULTS = {'count': 1, 'gap': 0.25, 'rule': False, 'balance_end': True}


def columns_of(preset):
    """(count, gap in points) for the style's `columns` section; 1 column when
    the style has none."""
    c = preset.get('columns') or {}
    try:
        n = int(c.get('count', 1) or 1)
    except (TypeError, ValueError):
        n = 1
    return (2 if n == 2 else 1), _num(c.get('gap', 0.25), 0.25) * inch


def _column_run(flowables, preset, last=False):
    """One run of in-column flowables as a single flowable for the page frame.
    `last` is the run that ends its chapter: the only one the style's
    `balance_end` can leave unbalanced (a run that stops for a spanning block
    is always balanced, or the block would sit under one long column)."""
    _, gap = columns_of(preset)
    c = preset.get('columns') or {}
    for f in flowables:
        if isinstance(f, HeadingPara):
            f._ts_in_columns = True
    return ColumnRun(flowables, gap, rule=bool(c.get('rule')),
                     balance=not last or bool(c.get('balance_end', True)))


_COL_EPS = 0.01


def _heads(f):
    """Whether a flowable heads what follows it, and so can't end a column."""
    return (isinstance(f, HeadingPara) or bool(f.getKeepWithNext())
            or bool(getattr(f, '_ts_heads', False)))


def _keep_pos(whole, first):
    """A block's place (`_ts_pos`, 23.11) handed to the first piece ReportLab
    split it into: the pieces are new flowables, and a table or a column run
    split over a page lost its place (bug hunt 29.7)."""
    pos = getattr(whole, '_ts_pos', None)
    if pos is not None and getattr(first, '_ts_pos', None) is None:
        try:
            first._ts_pos = pos
        except (AttributeError, TypeError):
            pass


def _report_pos(canv, f):
    """A flowable drawn inside another (a column run, a kept figure), which
    `BookDoc.afterFlowable` never sees: its block's place, if it has one."""
    pos = getattr(f, '_ts_pos', None)
    doc = getattr(canv, '_doctemplate', None)
    if pos is not None and isinstance(doc, BookDoc):
        doc._pos_hits.setdefault(pos, canv.getPageNumber())


class _Kept(Flowable):
    """Flowables that stay in one column: a picture and its caption."""

    def __init__(self, content):
        super().__init__()
        self._content = list(content)
        self._lay = []

    def wrap(self, aW, aH):
        self._lay, y, prev = [], 0.0, 0.0
        for f in self._content:
            w, h = f.wrapOn(self.canv, aW, 0xfffffff)
            gap = max(f.getSpaceBefore(), prev) if self._lay else 0.0
            self._lay.append((f, y + gap, h, w))
            y += gap + h
            prev = f.getSpaceAfter()
        self.width, self.height = aW, y
        return aW, y

    def split(self, aW, aH):
        return []

    def draw(self):
        for f, top, h, w in self._lay:
            # the unused width lets a narrow table keep its alignment
            f.drawOn(self.canv, 0, self.height - top - h, _sW=self.width - w)
            _report_pos(self.canv, f)


class _HeadCell(_P):
    """A table header cell holding index entries or link targets. A header
    that repeats on the next page draws this very cell again, so after its
    first drawing it draws a copy without them: one marker, one place."""

    def __init__(self, text, style):
        super().__init__(text, style)
        bare = _ANCHOR_DRAW_RE.sub('', _INDEX_DRAW_RE.sub('', text))
        self._again = _P(re.sub(r'<a name="[^"]*"/>', '', bare), style)
        self._done = False

    def wrap(self, aW, aH):
        self._ts_wrap = (aW, aH)
        return super().wrap(aW, aH)

    def drawOn(self, canv, x, y, _sW=0):
        if self._done:
            self._again.wrap(*self._ts_wrap)
            return self._again.drawOn(canv, x, y, _sW)
        self._done = True
        return super().drawOn(canv, x, y, _sW)


class ColumnRun(Flowable):
    """A run of flowables set in two columns inside the page's one frame.

    It lays its content out itself: down the first column, then the second,
    splitting what can split where a column ends. A run that ends on this page
    is balanced (the shortest pair of columns that still holds everything); one
    that doesn't hands the rest back as another run for the next page. The page
    frame is all it needs, so mirrored margins and the room kept for footnotes
    apply to it as to any flowable.
    """

    def __init__(self, content, gap, rule=None, laid=None, balance=True):
        super().__init__()
        self._balance = balance
        self._content = [_Kept(f._content) if isinstance(f, KeepTogether) else f
                         for f in content]
        self._gap, self._rule = gap, rule
        self._laid = laid              # (columns, height, width) once it is set
        self._memo = None

    def identity(self, maxLen=None):
        first = self._content[0] if self._content else self
        name = 'KeepTogether' if isinstance(first, _Kept) else type(first).__name__
        return '<%s at 0x%x in a column>' % (name, id(self))

    # ---- layout
    def _fill(self, canv, queue, cw, H):
        """Set one column from the head of `queue`: (placed, used, rest)."""
        placed, y, prev = [], 0.0, 0.0
        queue = list(queue)
        split = None                 # (first piece, the whole, piece count)
        while queue:
            f = queue[0]
            w, h = f.wrapOn(canv, cw, 0xfffffff)
            gap = max(f.getSpaceBefore(), prev) if placed else 0.0
            if y + gap + h <= H + _COL_EPS:
                placed.append((f, y + gap, h, w))
                y += gap + h
                prev = f.getSpaceAfter()
                queue.pop(0)
                continue
            room = H - y - gap
            if room > 0 and not isinstance(f, _Kept):
                try:
                    parts = f.splitOn(canv, cw, room)
                except Exception:
                    parts = []
                if len(parts) >= 2:
                    _keep_pos(f, parts[0])
                    w0, h0 = parts[0].wrapOn(canv, cw, 0xfffffff)
                    if h0 <= room + _COL_EPS:
                        placed.append((parts[0], y + gap, h0, w0))
                        queue[0:1] = parts[1:]
                        split = (parts[0], f, len(parts))
            break
        if queue:
            # a heading never ends a column: it goes over with what it heads
            # (nor does the space a boxed block opens with, under a heading)
            keep = len(placed)
            while keep and (_heads(placed[keep - 1][0])
                            or placed[keep - 1][2] <= _COL_EPS
                            or isinstance(placed[keep - 1][0], Spacer)):
                keep -= 1
            while keep < len(placed) and not _heads(placed[keep][0]):
                keep += 1
            # A column of nothing but headings waits for the next page too,
            # unless that has been tried: then what it heads is as tall as a
            # column, and the heading may stand alone rather than fail the book.
            if keep < len(placed) and (keep > 0 or not self._lone_heading_ok()):
                back = [it[0] for it in placed[keep:]]
                if split and back[-1] is split[0]:
                    # a heading split at the column's foot goes over whole:
                    # as two pieces the second set the heading's space
                    # before again, a gap halfway through it (bug hunt 36.7)
                    back[-1] = split[1]
                    del queue[:split[2] - 1]
                queue[0:0] = back
                placed = placed[:keep]
        used = (placed[-1][1] + placed[-1][2]) if placed else 0.0
        return placed, used, queue

    def _lone_heading_ok(self):
        return getattr(self, '_postponed', 0)       # set by the document

    def _layout(self, canv, aW, H, full=None):
        """`full`: the real column height, when `H` is a balancing trial."""
        cw = (aW - self._gap) / 2.0
        queue, cols = list(self._content), []
        for i in range(2):
            placed, used, queue = self._fill(canv, queue, cw, H)
            if (not placed and queue and isinstance(queue[0], _Kept) and i == 0
                    and (full is None or queue[0].wrapOn(canv, cw, 0xfffffff)[1]
                         > full + _COL_EPS)):
                # too tall to keep together: let its parts go their own way -
                # too tall for the column, not for a balancing trial's short
                # one, which parted a figure from its caption (bug hunt 48.6)
                queue[0:1] = queue[0]._content
                placed, used, queue = self._fill(canv, queue, cw, H)
            cols.append((placed, used))
        return cols, queue

    def _plan(self, aW, aH):
        # the retry that lets a heading stand alone lays out differently in
        # the same frame, so it is part of what a cached layout was made for
        key = (aW, aH, bool(self._lone_heading_ok()))
        if self._memo and self._memo[0] == key:
            return self._memo[1]
        canv = self.canv
        cols, rest = self._layout(canv, aW, aH)
        if not rest and self._balance and any(c[0] for c in cols):
            # it ends here: balance. The shortest height that still holds it all.
            lo, hi, best = 0.0, max(c[1] for c in cols), None
            for _ in range(14):
                mid = (lo + hi) / 2.0
                c2, r2 = self._layout(canv, aW, mid, full=aH)
                if r2:
                    lo = mid
                else:
                    hi, best = mid, mid
                if hi - lo < 0.5:
                    break
            cols, rest = self._layout(canv, aW, best if best is not None else aH, full=aH)
            if rest:                                   # never trade words for balance
                cols, rest = self._layout(canv, aW, aH)
        self._memo = (key, (cols, rest))
        return cols, rest

    def wrap(self, aW, aH):
        if self._laid:
            return self._laid[2], self._laid[1]
        cols, rest = self._plan(aW, aH)
        if rest or not any(c[0] for c in cols):
            return aW, aH + 0xffff                     # doesn't all fit: split me
        self._laid = (cols, max(c[1] for c in cols), aW)
        return aW, self._laid[1]

    def split(self, aW, aH):
        if self._laid:
            return []
        cols, rest = self._plan(aW, aH)
        if not any(c[0] for c in cols):
            return []
        # A run that goes on takes the rest of the page: anything set under it
        # would be read before its second column.
        height = aH if rest else max(c[1] for c in cols)
        head = ColumnRun([], self._gap, self._rule, laid=(cols, height, aW))
        return ([head, ColumnRun(rest, self._gap, self._rule, balance=self._balance)]
                if rest else [head])

    def draw(self):
        cols, height, aW = self._laid
        cw = (aW - self._gap) / 2.0
        for i, (placed, _used) in enumerate(cols):
            x = i * (cw + self._gap)
            for f, top, h, w in placed:
                # the unused width lets a narrow table keep its alignment
                f.drawOn(self.canv, x, height - top - h, _sW=cw - w)
                _report_pos(self.canv, f)
        if self._rule:
            c = self.canv
            c.saveState()
            c.setStrokeGray(0.55)
            c.setLineWidth(0.5)
            c.line(aW / 2.0, 0, aW / 2.0, height)
            c.restoreState()


class _LeadSpan(Flowable):
    """Headings in two columns (`lead`, a ColumnRun) that head a block set
    across both columns (`flows`). They go over with the block when the
    block can't start under them; otherwise they are set here as they are.

    It measures each part at the page's real height. A KeepTogether did this
    before: it measured the column run at unlimited height (and cached that
    layout, so a run taller than the page could then no longer split: bug
    hunt 49.1), and counted a kept figure's "split me" height as the
    figure's own, sending a heading and figure that fit to the next page
    (49.8)."""

    _MIN_LEAD = 12.0          # what has to fit under the headings: a line or so

    def __init__(self, lead, flows):
        super().__init__()
        self._lead, self._flows = lead, list(flows)

    def wrap(self, aW, aH):
        return aW, 0xffffff                  # it always splits: see split()

    def _block_fits(self, aW, room):
        """Whether the block's first real part starts in `room`."""
        from reportlab.platypus.flowables import _listWrapOn
        canv = self.canv
        for f in self._flows:
            if isinstance(f, KeepTogether):
                h = _listWrapOn(f._content, aW, canv)[1]
                trivial = False
            else:
                h = f.wrapOn(canv, aW, max(room, 0))[1]
                trivial = h <= self._MIN_LEAD or isinstance(f, (Spacer, HRule))
            h += f.getSpaceBefore()
            if h <= room + _COL_EPS:
                if not trivial:
                    return True
                room -= h
                continue
            if not isinstance(f, KeepTogether) and room > self._MIN_LEAD:
                try:
                    if len(f.splitOn(canv, aW, room)) >= 2:
                        return True
                except Exception:
                    pass
            return False
        return True

    def split(self, aW, aH):
        lead = self._lead
        lead.canv = self.canv
        cols, rest = lead._plan(aW, aH)
        frame = getattr(self, '_frame', None)
        at_top = bool(getattr(frame, '_atTop', False))
        if not rest:
            used = max(c[1] for c in cols) if any(c[0] for c in cols) else 0.0
            if self._block_fits(aW, aH - used - lead.getSpaceAfter()):
                return [lead] + self._flows
        if at_top:                    # a fresh page does no better: set it as it comes
            return [lead] + self._flows
        from reportlab.platypus.doctemplate import FrameBreak
        return [FrameBreak(), lead] + self._flows


class HRule(Flowable):
    """Thin horizontal rule for framing document blocks."""
    def __init__(self, color=(0.55, 0.55, 0.55), thickness=0.5):
        super().__init__()
        self.color, self.thickness = color, thickness

    def wrap(self, w, h):
        self.width = w
        self.height = self.thickness + 4
        return (w, self.height)

    def draw(self):
        c = self.canv
        # a Color as well as an RGB tuple: a FixedColor (a writer's own rule
        # colour) must reach the canvas as itself, or the screen palette
        # remaps it (bug hunt 30.10)
        if isinstance(self.color, tuple):
            c.setStrokeColorRGB(*self.color)
        else:
            c.setStrokeColor(self.color)
        c.setLineWidth(self.thickness)
        y = self.thickness / 2 + 1
        c.line(0, y, self.width, y)


_INITIAL_OPENERS = '"\'“‘„‚«‹([¿¡—–'
_ENTITY_RE = re.compile(r'&(#\d+|#x[0-9a-fA-F]+|\w+);')


def _split_initial(markup):
    """(initial, rest) for a decorative opening: the initial is plain text (it
    is drawn with drawString), the rest stays paragraph markup.

    One code point used to be taken from escaped markup, so `<Wait>` gave the
    cap `&` and printed `lt;Wait>`; an opening quote became the whole initial;
    a combining accent was parted from its letter. The initial is now the
    first character, unescaped, with any opening punctuation in front of it
    and any combining marks after it."""
    import html as _html, unicodedata as _ud
    i, cap = 0, ''

    def take():
        nonlocal i
        m = _ENTITY_RE.match(markup, i)
        if m:
            i = m.end()
            return _html.unescape(m.group(0))
        ch = markup[i]
        i += 1
        return ch

    while i < len(markup):
        ch = take()
        cap += ch
        if ch not in _INITIAL_OPENERS and not ch.isspace():
            break
    while i < len(markup):
        m = _ENTITY_RE.match(markup, i)
        nxt = _html.unescape(m.group(0)) if m else markup[i]
        if not nxt or not all(_ud.combining(c) for c in nxt):
            break
        cap += take()
    return _ud.normalize('NFC', cap.strip()), markup[i:]


class DropCap(Flowable):
    """Sunken drop cap: first lines set beside the initial, rest flows below."""
    def __init__(self, text, body_style, cap_font, lines=3, marks=(), page_h=None,
                 split=None):
        super().__init__()
        self._page_h = page_h          # the text area's height: taller splits
        self.text, self.body, self.cap_font, self.lines = text, body_style, cap_font, lines
        self._marks = list(marks)      # its index and anchor markers, set at its top
        # `split`: (initial, rest) when the caller parted them (its links, 39.8)
        self._cap, self._rest = split or _split_initial(text)
        self._rest = self._rest.lstrip()

    def wrap(self, availWidth, availHeight):
        leading = self.body.leading
        # a cap sunk deeper than the text area holds lines can't be set on any
        # page, and the build stopped (a 10-line cap at 45 pt leading in a
        # 419 pt frame): it sinks as deep as the page allows
        if not hasattr(self, '_want'):
            self._want = max(1, int(_num(self.lines, 3)))
        lines = self._want
        if self._page_h and leading > 0:
            lines = max(1, min(lines, int(self._page_h // leading)))
        # nor so wide it takes more than half the column: the lines beside it
        # were a letter wide, and in a narrow column (two-column Large Print)
        # a broad initial reached across the gutter
        while lines > 1 and stringWidth(self._cap, self.cap_font,
                                        leading * lines * 0.92) > availWidth / 2.0:
            lines -= 1
        self.lines = lines
        self.cap_size = leading * self.lines * 0.92
        cw = stringWidth(self._cap, self.cap_font, self.cap_size)
        self.cap_w = cw + self.body.fontSize * 0.16
        # the lines beside the cap are not a page break, so widow and orphan
        # control has no say there: it refused a two-plus-one split and the
        # fallback set three lines in the room for two, over the heading above
        narrow = ParagraphStyle('beside', parent=self.body,
                                leftIndent=self.cap_w, firstLineIndent=0,
                                allowWidows=1, allowOrphans=1)
        self._full = ParagraphStyle('below', parent=self.body, firstLineIndent=0)
        beside_h = leading * self.lines
        para = _P(self._rest, narrow)
        para.wrap(availWidth, availHeight)
        parts = para.split(availWidth, beside_h)
        self._beside_h = beside_h
        if len(parts) == 2:
            self._beside, self._below = parts
            self._beside.wrap(availWidth, beside_h)
            self._below.style = self._full
            _, blh = self._below.wrap(availWidth, availHeight)
            self.height = beside_h + blh
        else:
            self._beside, self._below = para, None
            _, ph = self._beside.wrap(availWidth, availHeight)
            self._beside_h = max(beside_h, ph)
            self.height = max(self.cap_size, self._beside_h)
        if getattr(self, '_head_only', False) and self._below is not None:
            self._below = None
            self.height = max(self.cap_size, beside_h)
        self.width = availWidth
        return (availWidth, self.height)

    def split(self, availWidth, availHeight):
        """The cap and the lines beside it, then the rest as a plain paragraph
        that splits like any other: an opening paragraph taller than a page
        could not be set at all."""
        self.wrap(availWidth, availHeight)
        if self._below is None:
            return []
        head_h = max(self.cap_size, self.body.leading * self.lines)
        # as before, a drop cap that doesn't fit moves on whole (its link
        # targets with it); only one taller than a page's text area is split
        if head_h > availHeight or not self._page_h or self.height <= self._page_h:
            return []
        import copy as _copy
        head = _copy.copy(self)
        head._head_only = True
        return [head, self._below]

    def draw(self):
        c = self.canv
        leading = self.body.leading
        top = self.height
        for m in self._marks:
            m.drawOn(c, 0, top)
        c.setFont(self.cap_font, self.cap_size)
        c.drawString(0, top - self.cap_size * 0.82, self._cap)
        if self._beside:
            self._beside.drawOn(c, 0, top - self._beside_h)
        if self._below:
            c2 = self._below
            c2.drawOn(c, 0, top - leading * self.lines - c2.height)


class FnProbe(Flowable):
    """Zero-size marker recording which page a chapter's opening notes fell on.

    Everywhere else the measuring pass finds a reference by its link annotation,
    but `_opening_para` re-sets the first words as plain text for the drop-cap /
    raised-initial / small-caps treatments, and strips the link with everything
    else. This rides just before that paragraph and reports the page it starts
    on — which is where a chapter's first paragraph is, split or not.
    """
    _ZEROSIZE = True      # so a container (a column run) still draws it
    # a column never ends on it: alone at a column's foot, it reported the
    # page before the paragraph that moved on whole, and the note printed a
    # page early (bug hunt 48.4)
    _ts_heads = True

    def __init__(self, sink, chapter_idx, numbers):
        super().__init__()
        self._sink, self._ch, self._numbers = sink, chapter_idx, numbers

    def wrap(self, availWidth, availHeight):
        return (0, 0)

    def draw(self):
        page = self.canv.getPageNumber()
        for n in self._numbers:
            self._sink.setdefault((self._ch, n), page)


class RaisedInitial(Flowable):
    """Opening paragraph whose first letter is set large on the first baseline.

    Done as a flowable rather than an oversized ``<font size>`` run inside a
    Paragraph because ReportLab drops the first baseline to clear a tall run but
    still reports ``lines x leading`` from ``wrap()`` — so the paragraph draws
    lower than the height it reserved and runs into the next one. (``autoLeading``
    narrows that gap but does not close it: its measure and its draw disagree.)
    Owning the geometry, as DropCap does, makes the two agree exactly.
    """
    SCALE = 1.9          # initial size as a multiple of the body size

    def __init__(self, cap, rest, body_style, cap_font, _part=None, word_gap=False):
        super().__init__()
        self.body, self.cap_font = body_style, cap_font
        self._cap, self._rest = cap, rest
        # the initial is a whole word (`I was late`): its word space stays,
        # where the next word used to start flush against it (bug hunt 36.6)
        self._gap = word_gap
        self._part = _part          # already-split paragraph, set by split()
        self._para = None

    def wrap(self, availWidth, availHeight):
        b = self.body
        self.cap_size = b.fontSize * self.SCALE
        # the first line is indented past the initial; the rest sets normally
        self.cap_w = stringWidth(self._cap, self.cap_font, self.cap_size)
        if self._part is None:
            gap = stringWidth(' ', b.fontName, b.fontSize) if self._gap else 0
            st = ParagraphStyle('raised_body', parent=b,
                                firstLineIndent=self.cap_w + gap,
                                spaceBefore=0, spaceAfter=0)
            self._para = _P(self._rest.lstrip(), st)
        else:
            self._para = self._part
        _, ph = self._para.wrap(availWidth, availHeight)
        # room above the first line for the part of the initial that rises past
        # the body's own ascent
        self._extra = max(0.0, pdfmetrics.getAscent(self.cap_font, self.cap_size)
                             - pdfmetrics.getAscent(b.fontName, b.fontSize))
        self.width, self.height = availWidth, ph + self._extra
        return (availWidth, self.height)

    def split(self, availWidth, availHeight):
        """Split like the plain Paragraph this replaced.

        An opening paragraph can be longer than a page, so refusing to split
        (as DropCap does) would raise LayoutError instead of just flowing on.
        The initial stays with the first part; the remainder is an ordinary
        paragraph.
        """
        if availHeight >= self.height:
            return [self]
        if self._para is None or availHeight <= self._extra + 2 * self.body.leading:
            return []                    # too little room here; move it on whole
        parts = self._para.split(availWidth, availHeight - self._extra)
        if len(parts) != 2:
            return []
        head, tail = parts
        return [RaisedInitial(self._cap, '', self.body, self.cap_font, _part=head),
                tail]

    def draw(self):
        c = self.canv
        # ReportLab puts the first baseline one font-size below the paragraph top
        baseline = self._para.height - self.body.fontSize
        # the initial first, so the page's text reads in order: drawn after
        # the paragraph, copied text and a screen reader put it last (36.6)
        c.setFont(self.cap_font, self.cap_size)
        c.drawString(0, baseline, self._cap)
        self._para.drawOn(c, 0, 0)


# ---------------------------------------------------------------- doc template
class BookDoc(BaseDocTemplate):
    """The book. Everything is laid out and drawn in trim coordinates: (0, 0)
    is the trimmed page's bottom-left corner on every page. With `bleed`
    (points, #74 Phase 6a) each page is that much bigger on its outer edge,
    top and bottom, and `handle_pageBegin` moves the origin onto the trim, so
    no margin, frame, folio or ornament needs to know the bleed is there; only
    what is meant to reach the paper's edge asks `_bleed_rect`."""
    def __init__(self, filename, preset, meta, head_font, cover=None, bleed=0, **kw):
        self.preset, self.meta = preset, meta
        self._bleed = bleed
        self.head_font = head_font
        self._body_start  = None           # page number of the first chapter opener
        self._noteless    = set()          # blank and designed pages: no footnotes
        self._toc_entries = []             # filled by TocMarker during build
        # PDF bookmarks (#74 Phase 2): a running key, the last level used (an
        # outline may only go one level deeper at a time) and the level the
        # current chapter sits at (1 under a part, else 0)
        self._ol_n, self._ol_last, self._ol_chapter = 0, -1, 0
        self._ol_stack = []
        # running heads by chapter or section: what is in force, what was in
        # force when the page began, and the first section started on it
        self._rh_chapter = self._rh_section = None
        self._rh_top = self._rh_first = None
        # footnotes: page -> points to keep free at the foot, and the notes to
        # draw there. Both are worked out by build_pdf's measuring passes.
        self._fn_reserve  = {}
        self._fn_assign   = {}
        self._fn_flow     = {}
        self._fn_drawn    = set()   # notes actually set on a page
        self._plated      = {}      # notes a bleed plate sets in its caption band -> its page
        self._fn_cites    = {}      # note -> the notes its own text cites
        self._index_hits  = []      # (marker key, page) as each index marker is set
        self._anchor_hits = {}      # link target -> the page it was first set on
        self._pos_hits    = {}      # (chapter, block) -> the page it was first set on
        self._body_last   = 0       # the last page chapters are set on
        self._body_done   = False   # the back matter has begun
        self._cover = cover or {}        # {path, overlay, color, title_font}
        trim = preset['trim']
        pw, ph = trim['w'] * inch, trim['h'] * inch
        m = preset['margins']
        top, bottom = m['top'] * inch, m['bottom'] * inch
        inside, outside = m['inside'] * inch, m['outside'] * inch
        tw, th = pw - inside - outside, ph - top - bottom
        self._pw, self._ph = pw, ph
        self._top, self._bottom = top, bottom
        self._inside, self._outside = inside, outside
        recto = Frame(inside, bottom, tw, th, id='recto',
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        verso = Frame(outside, bottom, tw, th, id='verso',
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        full = Frame(0, 0, pw, ph, id='full',
                     leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        # the PDF says its language too (23.5), for a screen reader's voice
        from epub import book_lang
        kw.setdefault('lang', book_lang(meta))
        super().__init__(filename, pagesize=(pw + bleed, ph + 2 * bleed), **kw)
        templates = []
        if self._cover.get('path') or self._cover.get('mode') == 'designed':
            # cover first, so page 1 paints the artwork / designed layout full-bleed
            templates.append(PageTemplate(id='cover', frames=[full],
                                          onPage=self._draw_cover, onPageEnd=self._furniture))
        templates += [
            PageTemplate(id='recto', frames=[recto], onPage=self._paint_page,
                         onPageEnd=self._furniture),
            PageTemplate(id='verso', frames=[verso], onPage=self._paint_page,
                         onPageEnd=self._furniture),
            PageTemplate(id='blank', frames=[recto], onPage=self._paint_page,
                         onPageEnd=self._furniture),
        ]
        self.addPageTemplates(templates)

    def _bleed_rect(self, page):
        """(x, y, w, h) in trim coordinates of everything that prints on
        `page`: the trim, plus the bleed on its outer edge (the right of a
        recto, the left of a verso), top and bottom."""
        b = self._bleed
        x = 0 if page % 2 == 1 else -b
        return (x, -b, self._pw + b, self._ph + 2 * b)

    def _draw_cover(self, canv, doc):
        if canv.getPageNumber() != 1:
            return
        # a cover keeps its own colours on a screen build
        canv._ts_ink_off = True
        try:
            self._draw_cover_page(canv)
        finally:
            canv._ts_ink_off = False

    def _draw_cover_page(self, canv):
        cv = self._cover
        if cv.get('mode') == 'designed':
            self._draw_designed_cover(canv)
            return
        path = cv.get('path')
        if not path or not os.path.exists(path):
            return
        if self._bleed:
            # out to the edge of the paper: scaled to cover the bleed, cropped
            bx, by, bw, bh = self._bleed_rect(1)
            from reportlab.lib.utils import ImageReader
            iw, ih = ImageReader(path).getSize()
            s = max(bw / iw, bh / ih)
            canv.saveState()
            clip = canv.beginPath()
            clip.rect(bx, by, bw, bh)
            canv.clipPath(clip, stroke=0, fill=0)
            canv.drawImage(path, bx + (bw - iw * s) / 2, by + (bh - ih * s) / 2,
                           width=iw * s, height=ih * s, mask=None)
            canv.restoreState()
        else:
            canv.drawImage(path, 0, 0, width=self._pw, height=self._ph,
                           preserveAspectRatio=False, mask=None)
        if not cv.get('overlay'):
            return
        # the same painter the wrap's front panel uses, so the cover in the
        # book and the cover going to the printer carry the same title
        _paint_cover_overlay(canv, self.meta.get('title', ''),
                             self.meta.get('author', ''),
                             cv.get('title_font', self.head_font),
                             cv.get('author_font', self.head_font),
                             0, 0, self._pw, self._ph,
                             light=cv.get('color', 'light') == 'light')

    def _draw_designed_cover(self, canv):
        """Render a text-driven cover from a covers/*.json template on page 1."""
        cv  = self._cover
        tpl = cv.get('template', {})
        cf  = cv.get('fonts', {'display': self.head_font,
                               'serif': self.head_font, 'italic': self.head_font})
        bleed = self._bleed_rect(1) if self._bleed else None
        _paint_gradient(canv, tpl.get('palette', {}), *(bleed or (0, 0, self._pw, self._ph)))
        _paint_background(canv, tpl, 0, 0, self._pw, self._ph, bleed=bleed)
        # copy cut short at the footer is said, as the wrap says it: the cover
        # page, its proof and the ebook's cover dropped the warning (49.10)
        if _paint_cover_front(canv, tpl, cf, self.meta, 0, 0, self._pw, self._ph,
                              bleed=bleed):
            getattr(self, '_cover_flags', {})['over'] = True

    def handle_pageBegin(self):
        """Reset the page's markers, then shrink the frame if notes go at the foot.

        ReportLab frames are fixed at template time, so the frame is mutated in
        place each page and re-`_geom()`'d — the one hook that lets the text
        block end higher on some pages than others. Its full height is stashed
        the first time so the reservation is always measured from the original.
        """
        self.canv._is_opener = False
        self.canv._is_blank = False
        self.canv._is_plate = False
        self._rh_top, self._rh_first = self._rh_section, None
        b = self._bleed
        if b:
            # the page about to begin: its trim sits in from the bleed at the
            # top and bottom and on its outer edge, so the origin moves there
            # (a new page starts with a fresh graphics state, so this is all
            # it takes) and the page says where its trim is
            dx = b if (self.page + 1) % 2 == 0 else 0
            self.canv.translate(dx, b)
            self.canv.setTrimBox((dx, b, dx + self._pw, b + self._ph))
            self.canv.setBleedBox((0, 0, self._pw + b, self._ph + 2 * b))
        self._handle_pageBegin()
        f = self.frame
        if '_fullHeight' not in f.__dict__:
            f.__dict__['_fullHeight'] = f._height
            f.__dict__['_fullY1'] = f._y1
        # mirrored margins: the text block sits where the running head, the
        # folio and the footnotes are already drawn, inside margin at the spine
        if f.id in ('recto', 'verso'):
            f.__dict__['_x1'] = self._inside if self.page % 2 == 1 else self._outside
        keep = self._fn_reserve.get(self.page, 0)
        f.__dict__['_y1'] = f._fullY1 + keep
        f.__dict__['_height'] = f._fullHeight - keep
        f._geom()
        f._reset()

    def beforeDocument(self):
        # a paragraph's `<onDraw name="_ts_index" …/>` calls this on the canvas
        self.canv.setNamedCB('_ts_index', self._on_index)
        self.canv.setNamedCB('_ts_anchor', self._on_anchor)
        self.canv.setNamedCB('_ts_pos', self._on_pos)

    def _on_pos(self, canv, kind, label):
        """A chapter's block has been set (23.11): note its first page, for
        the ebook's list of the print pages (`_print_pages`)."""
        try:
            idx, bi = (int(n) for n in str(label).split('-'))
        except (TypeError, ValueError):
            return
        self._pos_hits.setdefault((idx, bi), canv.getPageNumber())

    def _on_anchor(self, canv, kind, label):
        """A link target has been set (#74 Phase 5b): note its page for the
        page references. Its destination is the `<a name>` beside the tag."""
        if label:
            self._anchor_hits.setdefault(label, canv.getPageNumber())

    def _on_index(self, canv, kind, label):
        """An index marker has been set: note its page, and leave a
        destination there for the index's page number to link to."""
        try:
            key = int(label)
        except (TypeError, ValueError):
            return
        self._index_hits.append((key, canv.getPageNumber()))
        canv.bookmarkPage(_index_anchor(key))

    def _outline(self, canv, title, level):
        """Add a PDF bookmark for the current page at `level` (0 = top)."""
        if not title:
            # no bookmark, but what was open at this level or under it ends
            # here: an untitled, unnumbered chapter left the chapter before
            # open, and its `##` was bookmarked under that one (52.9)
            while self._ol_stack and self._ol_stack[-1][0] >= level:
                self._ol_stack.pop()
            return
        # A skipped level is closed up (a ### with no ## sits right under its
        # chapter), and what follows at the same asked-for level is its
        # sibling, not its child: two ### in a row came out as parent and
        # child (bug hunt 30.5). `_ol_stack` holds (asked, set) per open level.
        asked, stack = level, self._ol_stack
        while stack and stack[-1][0] >= asked:
            stack.pop()
        level = stack[-1][1] + 1 if stack else 0
        stack.append((asked, level))
        self._ol_n += 1
        # `_`: a name no `{#…}` or heading slug can spell, so an author's
        # `{#ts-ol-1}` can't rebind a bookmark (bug hunt 42.4)
        key = f'_ts-ol-{self._ol_n}'
        canv.bookmarkPage(key)
        canv.addOutlineEntry(title, key, level=level, closed=False)
        self._ol_last = level

    def afterFlowable(self, flowable):
        """A heading inside a chapter has been set: record its page for the
        contents, bookmark `##` and `###`, and follow `##` for running heads.
        A block set without paragraph markup (a figure, a table, a scene
        break) carries its place in `_ts_pos` instead of a `_ts_pos` tag."""
        if getattr(flowable, '_ts_body_end', False):
            self._body_done = True
        if not self._body_done and not isinstance(flowable, ActionFlowable) \
                and (getattr(flowable, 'width', 0) or getattr(flowable, 'height', 0)):
            # the last page a chapter reaches: a long block that runs on
            # starts no block there, and the page list stopped short of it.
            # Not a page break, a template switch or a zero-size marker: they
            # are taken on the page after
            self._body_last = self.canv.getPageNumber()
        pos = getattr(flowable, '_ts_pos', None)
        if pos is None:
            pos = getattr(self, '_split_pos', None)
        if pos is not None:
            self._pos_hits.setdefault(pos, self.canv.getPageNumber())
        tag = getattr(flowable, '_ts_heading', None)
        if not tag or getattr(flowable, '_ts_in_columns', False):
            return
        self._note_heading(tag)

    def _note_heading(self, tag):
        level, text = tag
        self._toc_entries.append({'heading': level, 'title': text,
                                  'page': self.canv.getPageNumber()})
        if level <= 3:
            self._outline(self.canv, text, self._ol_chapter + level - 1)
        if level == 2:
            self._rh_section = text
            if self._rh_first is None:
                self._rh_first = text

    def _running_head(self, recto):
        """The running head's words for this page, as the style asks."""
        mode = self.preset['running_head'].get('content', 'book')
        title = self.meta.get('title', '')
        if mode == 'chapter':
            return (self._rh_chapter or title) if recto else title
        if mode == 'section':
            chap = self._rh_chapter or title
            if not recto:
                return chap
            return self._rh_first or self._rh_top or chap
        return title if recto else self.meta.get('author', '')

    def _draw_footnotes(self, canv, page):
        """Set this page's notes into the space handle_pageBegin kept free."""
        keys = self._fn_assign.get(page)
        if not keys:
            return
        em = self.preset.get('endnotes', {})
        recto = (page % 2 == 1)
        x = self._inside if recto else self._outside
        w = self._pw - self._inside - self._outside
        top = self._bottom + self._fn_reserve.get(page, 0) - em.get('foot_gap', 10.0)

        if em.get('foot_rule', True):
            # A page whose notes open with the rest of one from the page before
            # takes a full-measure rule — the typesetter's sign that the note
            # above it is continued, since the carried part has no number.
            cont = len(keys[0]) == 3 and keys[0][2] > 0
            rl = w if cont else w * em.get('foot_rule_width', 0.3)
            canv.setStrokeGray(0.45)
            canv.setLineWidth(0.5)
            canv.line(x, top, x + rl, top)
            top -= 6

        y = top
        floor = self._bottom * 0.35        # never print into the trim edge
        for key in keys:
            fl = self._fn_flow.get(key)
            if fl is None:
                continue
            _, h = fl.wrapOn(canv, w, self._ph)
            if y - h < floor:
                continue        # no room left: never print into the trim edge
            y -= h
            fl.drawOn(canv, x, y)
            self._fn_drawn.add(key)
            y -= fl.style.spaceAfter

    _press_canvas = None          # set by build_pdf for a press-ready build
    _screen = None                # the screen palette, on a screen build
    _background = None            # the style's page background, on a screen build

    def build(self, flowables, **kw):
        """Route a press build through the CMYK canvas, measuring passes included.

        Every pass has to use it: a colour the press canvas would refuse must
        surface on the first build, not after the footnote pass has already
        laid the book out.
        """
        if self._press_canvas is not None:
            kw.setdefault('canvasmaker', self._press_canvas)
        elif self._screen is not None:
            kw.setdefault('canvasmaker', _screen_canvasmaker(self._screen))
        return BaseDocTemplate.build(self, flowables, **kw)

    def _paint_page(self, canv, doc):
        """A screen build's page colour, under everything on the page; then
        black (the palette's text colour) as the ink, for anything drawn
        without setting one."""
        if self._screen is None:
            # a print book with bleed carries the style's page background too,
            # out to the paper's edge (#74 Phase 6a)
            if self._background:
                self._paint_background(canv, self._background)
            return
        canv._ts_ink_off = True
        canv.setFillColor(self._screen['page'])
        canv.rect(0, 0, self._pw, self._ph, stroke=0, fill=1)
        if self._background:
            self._paint_background(canv, self._background)
        canv._ts_ink_off = False
        canv.setFillColor(_colors.black)
        canv.setStrokeColor(_colors.black)

    def _paint_background(self, canv, bg):
        """The style's page background over this page and its bleed."""
        b = self._bleed
        paint_background(canv, bg, *self._bleed_rect(canv.getPageNumber()),
                         cover=(-b, -b, self._pw + 2 * b, self._ph + 2 * b))

    def handle_flowable(self, flowables):
        f = flowables[0]
        if isinstance(f, RectoBreak):
            flowables.pop(0)
            at_top = getattr(self.frame, '_atTop', False)
            cur = self.page                # page currently being composed
            cur_odd = (cur % 2 == 1)
            if at_top:
                if cur_odd:
                    seq = []               # empty recto -> start right here
                else:                      # empty verso -> blank it, move to recto
                    seq = [BlankMarker(), NextPageTemplate('recto'), PageBreak()]
            else:
                if cur_odd:                # content on recto -> blank verso, then recto
                    seq = [NextPageTemplate('blank'), PageBreak(), BlankMarker(),
                           NextPageTemplate('recto'), PageBreak()]
                else:                      # content on verso -> next page is recto
                    seq = [NextPageTemplate('recto'), PageBreak()]
            for item in reversed(seq):
                flowables.insert(0, item)
            return
        if isinstance(f, SideBreak):
            # a designed page (#74 Phase 6b): a page of its own, on the side
            # asked for, with a blank page before it when that takes one
            flowables.pop(0)
            at_top = getattr(self.frame, '_atTop', False)
            odd = self.page % 2 == 1
            want = {'right': True, 'left': False}.get(f.side)
            blank = [NextPageTemplate('blank'), PageBreak(), BlankMarker(),
                     NextPageTemplate('recto'), PageBreak()]
            if at_top:
                seq = ([] if want is None or odd == want
                       else [BlankMarker(), NextPageTemplate('recto'), PageBreak()])
            else:
                seq = ([PageBreak()] if want is None or (not odd) == want else blank)
            for item in reversed(seq):
                flowables.insert(0, item)
            return
        # a split draws its first piece inside this call, a new flowable
        # without the block's place: afterFlowable takes it from here, not
        # the continuation's page (bug hunt 33.8)
        self._split_pos = getattr(f, '_ts_pos', None)
        try:
            BaseDocTemplate.handle_flowable(self, flowables)
        finally:
            self._split_pos = None
        if flowables and flowables[0] is not f:
            _keep_pos(f, flowables[0])          # split: the rest goes on

    # A folio or running-head gap wider than its margin set every page number
    # (or head) beyond the trim, off the page (bug hunt 40.5): the baseline
    # stops 0.25" inside the trim - the printers' live area - or at the
    # margin's own edge when the margin is narrower than that.
    def _folio_y(self, fo):
        y = self._bottom - _num(fo.get('gap'), 0.42) * inch
        return max(y, min(self._bottom, 0.25 * inch))

    def _head_y(self, rh):
        y = self._ph - self._top + _num(rh.get('gap'), 0.28) * inch
        cap = _num(rh.get('size'), 8.5) * 0.75
        return min(y, max(self._ph - self._top, self._ph - 0.25 * inch - cap))

    def _draw_page_ornaments(self, canv, opener, text_left, tw):
        """The style's page furniture (#74 Phase 3b): a header bar under the
        running head (not on chapter openers, like the running head), a footer
        band above the folio, and a corner piece in each corner, inset from the
        trim and kept clear of the text. Grey ink, which the screen canvas moves
        onto its palette; the style's colour on a screen build."""
        fu = {**FURNITURE_DEFAULTS, **(self.preset.get('furniture') or {})}
        ink = _colors.Color(0.3, 0.3, 0.3)
        if self._screen is not None:
            c = (fu.get('color') or '').strip()
            if re.fullmatch(r'#?(?:[0-9a-fA-F]{3}){1,2}', c):
                ink = _fixed(_hex(c))
        head = _orn.furniture(fu.get('header'), 'header')
        if head and not opener:
            h = tw / head['aspect']
            rh_gap = self._head_y(self.preset['running_head']) - (self._ph - self._top)
            y = self._ph - self._top + rh_gap * 0.42 - h / 2
            _draw_ornament(canv, head['id'], text_left, y, tw, h, color=ink)
        foot = _orn.furniture(fu.get('footer'), 'footer')
        if foot:
            h = tw / foot['aspect']
            fo = self.preset['folio']
            if fo.get('show', True):
                top_of_folio = self._folio_y(fo) + fo['size'] * 0.75
                y = (self._bottom + top_of_folio) / 2 - h / 2
            else:
                # no folio to sit above: the middle of the foot margin (the
                # hidden folio's gap put the band below the page edge)
                y = self._bottom / 2 - h / 2
            # and never past the trim, whatever the gap
            y = min(max(y, 0.0), max(self._bottom - h, 0.0))
            _draw_ornament(canv, foot['id'], text_left, y, tw, h, color=ink)
        corner = _orn.furniture(fu.get('corner'), 'corner')
        if corner:
            inset = 0.25 * inch
            room = min(self._top, self._bottom, self._inside, self._outside) - inset - 0.06 * inch
            s = min(0.55 * inch, room)
            if s > 0.12 * inch:
                for fx, fy in ((False, False), (True, False), (False, True), (True, True)):
                    x = self._pw - inset - s if fx else inset
                    y = self._ph - inset - s if fy else inset
                    _draw_ornament(canv, corner['id'], x, y, s, s, color=ink, fx=fx, fy=fy)

    def _fit_head(self, txt, size, tw):
        """A running head cut to the text measure: a long title or chapter
        name is cut at a word, with an ellipsis (it was centred whole and ran
        off the trim), and a word too long alone is cut within it.

        Worked out once per label and measure, and by halving rather than one
        word or letter at a time: a title thousands of characters long was
        measured whole again for every letter on every page. A longer cut is
        never narrower, so the halving finds what the loops found."""
        key = (txt, size, tw)
        memo = self.__dict__.setdefault('_head_fits', {})
        if key in memo:
            return memo[key]
        font = self.head_font

        def fits(t):
            return stringWidth(t, font, size) <= tw

        def longest(lo, hi, ok):
            # the largest n in [lo, hi] with ok(n), or lo if there is none
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if ok(mid):
                    lo = mid
                else:
                    hi = mid - 1
            return lo

        out = txt
        if not fits(txt):
            words = txt.split()
            n = longest(1, len(words), lambda j: fits(' '.join(words[:j]) + '…'))
            base = ' '.join(words[:n]).rstrip(',;:.—–-')
            k = longest(0, len(base), lambda j: fits(base[:j] + '…'))
            out = base[:k] + '…'
        memo[key] = out
        return out

    def _furniture(self, canv, doc):
        p = self.preset
        page = canv.getPageNumber()
        # the first chapter opener defines folio 1; everything before it is
        # front matter. A chapter that opens on a designed page counts it, so
        # this comes before a plate's early return.
        if (getattr(canv, '_is_opener', False) and self._body_start is None
                and not getattr(canv, '_is_blank', False)):
            self._body_start = page
        if getattr(canv, '_is_blank', False) or getattr(canv, '_is_plate', False):
            self._noteless.add(page)
            return
        if self._body_start is None or page < self._body_start:
            return
        folio = page - self._body_start + 1
        recto = (page % 2 == 1)
        opener = getattr(canv, '_is_opener', False)
        tw = self._pw - self._inside - self._outside
        text_left = self._inside if recto else self._outside
        cx = text_left + tw / 2.0

        self._draw_page_ornaments(canv, opener, text_left, tw)

        rh = p['running_head']
        if rh['show'] and not opener:
            y = self._head_y(rh)
            canv.setFont(self.head_font, rh['size'])
            canv.setFillGray(0.2)
            txt = self._running_head(recto)
            if rh.get('caps'):
                txt = _up(txt)
            canv.drawCentredString(cx, y, self._fit_head(txt, rh['size'], tw))

        self._draw_footnotes(canv, page)

        fo = p['folio']
        if fo['show'] and not (opener and fo.get('hide_on_opener')):
            y = self._folio_y(fo)
            canv.setFont(self.head_font, fo['size'])
            canv.setFillGray(0.2)
            if fo['position'] == 'outer':
                if recto:
                    canv.drawRightString(self._pw - self._outside, y, str(folio))
                else:
                    canv.drawString(self._outside, y, str(folio))
            else:
                canv.drawCentredString(cx, y, str(folio))


# ---------------------------------------------------------------- styles
def _styles(preset, fonts):
    b = preset['body']
    # Links are clickable but unstyled in print by default — a coloured or
    # underlined link is a screen idiom, and a POD interior is usually black.
    # The style can turn the underline on; colour is an ebook-only setting.
    body = ParagraphStyle('body', fontName=fonts['regular'], fontSize=b['size'],
                          leading=b['leading'],
                          alignment=TA_JUSTIFY if b['justify'] else TA_LEFT,
                          firstLineIndent=b['indent'] * inch,
                          linkUnderline=1 if preset.get('link', {}).get('underline') else 0,
                          allowWidows=0, allowOrphans=0)
    first = ParagraphStyle('first', parent=body, firstLineIndent=0)
    # The manuscript's own paragraphs (#75a): `para_space` opens a gap between
    # them (an early reader's block paragraphs). A style of its own, so the
    # letters, poems and lists made from `body` don't take the gap too; the
    # first paragraph after a heading or break has its gap already.
    para = ParagraphStyle('para', parent=body,
                          spaceBefore=float(b.get('para_space') or 0))
    c = preset['chapter']
    # a display face, when the style has one, sets titles and headings
    disp = fonts.get('display')
    chap_title = ParagraphStyle('chap', fontName=disp or fonts.get('bold', fonts['regular']),
                                fontSize=c['title_size'], leading=c['title_size'] * 1.15,
                                alignment=TA_CENTER)
    chap_num = ParagraphStyle('cnum', fontName=disp or fonts['regular'],
                              fontSize=c['number_size'], leading=c['number_size'] * 1.2,
                              alignment=TA_CENTER, textColor=(0.3, 0.3, 0.3))
    # Anthology byline: author line under the piece title.
    chap_byline = ParagraphStyle('cbyl', fontName=fonts.get('italic', fonts['regular']),
                                 fontSize=b['size'] + 1, leading=(b['size'] + 1) * 1.3,
                                 alignment=TA_CENTER, textColor=(0.28, 0.28, 0.28))
    subhead = ParagraphStyle('sub', parent=body,
                             fontName=disp or fonts.get('bold', fonts['regular']),
                             firstLineIndent=0, alignment=TA_CENTER,
                             spaceBefore=b['leading'], spaceAfter=b['leading'] * 0.5,
                             # kept with its text, as `###` is: alone at a page's
                             # foot it was left behind (bug hunt 36.10)
                             keepWithNext=1)
    # `#>` tagline under a chapter title: the byline's look
    chap_tagline = ParagraphStyle('ctag', parent=chap_byline)
    # `###` and `####` (#74 Phase 2): left-aligned by default, kept with the
    # text after them so a heading never ends a page
    hd = preset.get('headings', {}) or {}
    _hd_fonts = {'bold': fonts.get('bold', fonts['regular']),
                 'italic': fonts.get('italic', fonts['regular']),
                 'regular': fonts['regular']}
    _hd_align = {'left': TA_LEFT, 'center': TA_CENTER}

    def _heading_style(name, key, dflt_style, gap_before, gap_after):
        size = hd.get(key + '_size') or b['size']
        return ParagraphStyle(
            name, parent=body, fontName=_hd_fonts.get(hd.get(key + '_style'),
                                                       _hd_fonts[dflt_style]),
            fontSize=size, leading=max(b['leading'], size * 1.25),
            firstLineIndent=0, alignment=_hd_align.get(hd.get(key + '_align'), TA_LEFT),
            spaceBefore=b['leading'] * gap_before, spaceAfter=b['leading'] * gap_after,
            keepWithNext=1)
    section = _heading_style('sec', 'section', 'bold', 0.9, 0.3)
    # the display face stands in for bold, the default; an italic or regular
    # `###` the writer picked is set as picked, as the ebook sets it (bug
    # hunt 30.9 - the display face replaced it in the PDF)
    if disp and (hd.get('section_style') or 'bold') == 'bold':
        section.fontName = disp
    subsection = _heading_style('subsec', 'subsection', 'italic', 0.6, 0.2)
    pd = preset.get('part_divider', {})
    part_num_style = ParagraphStyle('partnum', fontName=disp or fonts['regular'],
                                    fontSize=pd.get('number_size', 13.0),
                                    leading=pd.get('number_size', 13.0) * 1.2,
                                    alignment=TA_CENTER, textColor=(0.35, 0.35, 0.35))
    part_title_style = ParagraphStyle('parttitle',
                                      fontName=disp or fonts.get('bold', fonts['regular']),
                                      fontSize=pd.get('title_size', 26.0),
                                      leading=pd.get('title_size', 26.0) * 1.15,
                                      alignment=TA_CENTER)
    # the screen palette's heading and accent colours (a screen build only)
    theme = preset.get('_screen') or {}
    if theme.get('heading'):
        for sty in (chap_title, part_title_style, subhead):
            sty.textColor = theme['heading']
    if theme.get('accent'):
        for sty in (chap_num, part_num_style, chap_tagline, section):
            sty.textColor = theme['accent']
    return dict(body=body, first=first, para=para, chap_title=chap_title, chap_num=chap_num,
                chap_byline=chap_byline, chap_tagline=chap_tagline,
                section=section, subsection=subsection,
                subhead=subhead, part_num=part_num_style, part_title=part_title_style)


_TAG_RE = re.compile(r'<[^>]+>')
_NOTE_MARK_RE = re.compile(r'<note n="(\d+)" id="' + _MS_NAME + r'+"/>')
# the same number once _apply_note_markers has made it a linked <super>
# the rendered marker, with or without its link — a footnote's marker has no
# anchor to point at, and the opening-paragraph fix has to catch both forms
_NOTE_SUPER_RE = re.compile(
    r'(?:<a href="#_ts-note-\d+-\d+">)?<super[^>]*>(\d+)</super>(?:</a>)?')


def _esc_markup(text):
    """Escape a raw string for ReportLab paragraph markup."""
    return (text.replace('&', '&amp;').replace('<', '&lt;')
                .replace('>', '&gt;'))


def _num_label(fmt, n):
    """A style's number format (`Chapter {n}`, `Part {n}`, `{n}.`) with the
    number put in. It is the writer's plain text, not a Python format string:
    a stray `{N}` or `{}` once raised KeyError and cost the build, so anything
    but `{n}` (either case) prints as typed. Returns plain text: escape it."""
    import re as _re
    return _re.sub(r'\{[nN]\}', str(n), fmt or '')


def _plain(text):
    """Strip ReportLab XML tags; leave XML entities (&amp; etc.) intact."""
    return _TAG_RE.sub('', text)


_SHY = '­'  # soft hyphen recognised by ReportLab as a valid line-break point

# tags that part words (a line break, a table cell's edge, a superscript
# number); any other tag - emphasis, a font, a zero-width marker - sits inside
# the word it is typed in
_HYPH_PARTING_TAG = re.compile(r'<(?:br|cell|super|sub)\b|</(?:super|sub)>')
_HYPH_WORD_RE = re.compile(r'(?<!\w)[A-Za-z]{5,}(?!\w)')


def _hyphenate_markup(text, dic):
    """Insert soft hyphens into text nodes of ReportLab XML markup.

    Tags are left untouched; only runs of 5+ letter words are hyphenated
    (short words and numbers aren't worth breaking). A word is read whole
    across the emphasis tags inside it: read a fragment at a time,
    `re*arrangement*` was offered `rear-rangement`, a break the dictionary
    excludes for the visible word (bug hunt 36.11).
    """
    parts = re.split(r'(<[^>]+>)', text)
    vis, where = [], []          # the visible text, and each char's (part, index)
    for pi, part in enumerate(parts):
        if part.startswith('<'):
            if _HYPH_PARTING_TAG.match(part):
                vis.append(' ')
                where.append(None)
            continue
        for ci, ch in enumerate(part):
            vis.append(ch)
            where.append((pi, ci))
    vis = ''.join(vis)
    cuts = {}                    # part -> char indices a soft hyphen goes before
    for m in _HYPH_WORD_RE.finditer(vis):
        k = 0
        for ch in dic.inserted(m.group(), hyphen=_SHY):
            if ch == _SHY:
                pi, ci = where[m.start() + k]
                cuts.setdefault(pi, []).append(ci)
            else:
                k += 1
    for pi, idx in cuts.items():
        part = parts[pi]
        for ci in sorted(idx, reverse=True):
            part = part[:ci] + _SHY + part[ci:]
        parts[pi] = part
    return ''.join(parts)


_SUP_DIGITS = {'0': '⁰', '1': '¹', '2': '²', '3': '³',
               '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷',
               '8': '⁸', '9': '⁹'}


def _unicode_super(n, font_name):
    """'12' -> '¹²' if the face has those glyphs, else None.

    The decorative openings re-set their first words as plain text, so a
    `<super>` tag there is stripped and an endnote number would land mid-sentence
    at full size, reading like a typo. A real superscript *character* survives
    the stripping — where the font has one. Lora, for instance, only carries 1–4.
    """
    try:
        cmap = pdfmetrics.getFont(font_name).face.charToGlyph
    except Exception:
        return None
    out = []
    for d in str(n):
        c = _SUP_DIGITS.get(d)
        if c is None or ord(c) not in cmap:
            return None
        out.append(c)
    return ''.join(out)


# not a measuring pass's note link (`tsfn://`): its note is a superscript
# letter by now, its `</a>` gone with it, and `FnProbe` reports its page
_LINK_OPEN_RE = re.compile(r'<a href="(?!tsfn://)[^"]*">')
_LINK_O, _LINK_C = '', ''      # a link's start and end, as one character


def _restore_links(parts, opens):
    """Pieces of an opening paragraph with their links put back (`opens`, in
    order, for each `_LINK_O`): a link a piece ends inside is closed there
    and opened again at the start of the next, so each is whole markup."""
    it, cur, out = iter(opens), None, []
    for part in parts:
        buf = [cur] if cur else []
        for ch in part:
            if ch == _LINK_O:
                cur = next(it, '')
                buf.append(cur)
            elif ch == _LINK_C:
                if cur:
                    buf.append('</a>')
                cur = None
            else:
                buf.append(ch)
        if cur:
            buf.append('</a>')
        out.append(''.join(buf))
    return out


def _opening_para(text, st, preset, fonts, hyph=None):
    style = preset['chapter']['open_style']
    if style != 'none':
        # swap note markers for superscript characters before the tags are stripped
        text = _NOTE_SUPER_RE.sub(
            lambda m: _unicode_super(m.group(1), fonts['regular']) or m.group(1),
            text)
    # its links are kept through the plain-text step as two marks, put back
    # (and closed and reopened where the initial or a lead-in parts one) by
    # `_restore_links`: dropped with the other tags, a link in an opening
    # paragraph printed its words but went nowhere (bug hunt 39.8)
    opens = _LINK_OPEN_RE.findall(text) if style != 'none' else []
    plain = _plain(_LINK_OPEN_RE.sub(_LINK_O, text).replace('</a>', _LINK_C)
                   if opens else text)
    # the decorative openings set plain words, so the paragraph's index
    # markers are lifted out and report from just before it
    marks = ([IndexMark(_INDEX_DRAW_RE.findall(text))]
             if style != 'none' and '_ts_index' in text else [])
    if style != 'none' and '_ts_anchor' in text:      # link targets likewise
        marks.append(AnchorMark(_ANCHOR_DRAW_RE.findall(text)))
    if style in ('dropcap', 'raised_initial'):
        # the initial is drawn as plain letters: a link it opens starts again
        # with the words after it. A link opening after the opening quote
        # (`“[Harbor](…)`) is lifted out in front too: the initial took its
        # mark for the letter and the link was lost (bug hunt 41.6)
        lead = re.match(r'[\s{}{}]*'.format(re.escape(_INITIAL_OPENERS), _LINK_O), plain).group(0)
        k = lead.count(_LINK_O)
        cap, rest = _split_initial(lead.replace(_LINK_O, '') + plain[len(lead):])
        rest = _restore_links([_LINK_O * k + rest], opens)[0]
        # a link that was the initial alone is empty now; one that starts
        # with a space has it moved out in front, where lstrip finds it
        rest = re.sub(r'^(<a href="[^"]*">)(\s+)', r'\2\1',
                      re.sub(r'<a href="[^"]*"></a>', '', rest))
    if style == 'dropcap':
        rest = _hyphenate_markup(rest, hyph) if hyph else rest
        # a drop cap can't split, so it sets its own markers: when it moves
        # on to the next page or column they go with it, not stay behind
        trim, mar = preset['trim'], preset['margins']
        return [DropCap(cap + rest, st['first'], fonts.get('bold', fonts['regular']),
                        lines=preset['chapter'].get('dropcap_lines', 3), marks=marks,
                        page_h=(trim['h'] - mar['top'] - mar['bottom']) * inch,
                        split=(cap, rest))]
    # The two that set a paragraph carry the markers in its first line: as
    # flowables of their own in front of it they drew on the opener page even
    # when the paragraph moved on to the next one, and the index and any page
    # reference read the old page.
    tags = ''.join(_MARKER_TAGS_RE.findall(text))
    if style == 'raised_initial':
        rest = _hyphenate_markup(rest, hyph) if hyph else rest
        return [RaisedInitial(cap, tags + rest.lstrip(), st['first'], fonts['regular'],
                              word_gap=rest[:1].isspace())]
    if style == 'smallcaps_leadin':
        words = plain.split(' ')
        # a style file may say 4.0: a float can't slice the words (40.3)
        n     = max(0, int(_num(preset['chapter'].get('leadin_words', 4), 4)))
        lead, rest = ' '.join(words[:n]), ' '.join(words[n:])
        lead, rest = _restore_links([lead, rest], opens)
        big   = int(st['first'].fontSize * 1.05)
        rest  = _hyphenate_markup(rest, hyph) if hyph else rest
        # capitals between the tags only: a link's target keeps its case
        lead = re.sub(r'(^|>)([^<]+)',
                      lambda m: m.group(1) + _upper_text(m.group(2), st['first'].fontName),
                      lead)
        return [Paragraph(f'{tags}<font size="{big}">{lead}'
                          f'</font> {rest}', st['first'])]
    text_h = _hyphenate_markup(text, hyph) if hyph else text
    return [Paragraph(text_h, st['first'])]


def _default_copyright(meta):
    lines = [f"Copyright \u00a9 {meta.get('year','')} {meta.get('author','')}".strip(), '',
             'All rights reserved. No part of this book may be reproduced in any form '
             'without written permission from the publisher, except brief quotations '
             'in a review.', '',
             'This is a work of fiction. Names, characters, places, and incidents are '
             'the products of the author\u2019s imagination or used fictitiously.', '']
    if meta.get('publisher'):
        lines.append(meta['publisher'])
    return '\n'.join(lines)


# ---------------------------------------------------------------- epistolary helpers

_EP_TAG_RE = re.compile(r'<[^>]+>')


def _ep_plain(markup):
    """Strip ReportLab XML tags for plain-text extraction (used by telegram)."""
    s = _EP_TAG_RE.sub('', markup)
    return s.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')


def _ep_dfont(fonts, dateline_style):
    return fonts['bold'] if dateline_style in ('bold', 'smallcaps') else fonts['italic']


# what an `{index: …}` and a `{#name}` leave in paragraph markup: the
# destination and the callbacks that report where they were drawn
_MARKER_TAGS_RE = re.compile(
    r'<a name="' + _MS_NAME + r'+"/>|<onDraw name="_ts_(?:index|anchor)" label="' + _MS_NAME + r'+"/>')
_NOTE_REF_RE = re.compile(
    r'<a href="[^"]*"><super[^>]*>\d+</super></a>|<super[^>]*>\d+</super>|'
    + _MARKER_TAGS_RE.pattern)


_LINK_TAG_RE = re.compile(r'<a\s[^>]*>|</a>')


def _caps_keep_notes(markup, keep_links=False):
    """Markup as upper-case plain text, its note references kept as they are.

    A telegram body and a small-caps table header are set in capitals with
    the markup stripped, and that stripped the note's superscript and the
    link the measuring pass finds it by: the marker and the footnote were
    both lost. Index and anchor markers ride through the same way, or the
    entry vanished and a page reference linked to a destination never drawn.
    Entities are read back to characters first, so `&amp;` is not
    upper-cased into `&AMP;`. With `keep_links` a link's tags stay too: a
    small-caps table header lost its links, which the EPUB (small caps by
    CSS) kept (bug hunt 36.12)."""
    import html as _html
    out, pos = [], 0
    def caps(t):
        return _ep_esc(_up(_html.unescape(_EP_TAG_RE.sub('', t))))
    keep = (re.compile(_NOTE_REF_RE.pattern + '|' + _LINK_TAG_RE.pattern)
            if keep_links else _NOTE_REF_RE)
    for m in keep.finditer(markup):
        out.append(caps(markup[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(caps(markup[pos:]))
    return ''.join(out)


def _ep_esc(s):
    """A block header's attribute value as text, not markup: `from="A & B"`
    or `to="<C>"` were handed to ReportLab raw, which read `<C>` as a tag and
    dropped it. Escaped after any upper-casing (`&amp;` would become `&AMP;`)."""
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _ep_dtext(s, dateline_style):
    return _ep_esc(_up(s) if dateline_style == 'smallcaps' else s)


def _render_letter_block(block_paras, attrs, db, fonts, st, avail_w, hyph,
                          header_size, dateline_style):
    """Letter: From/To/Date header between rules, body with no first-line indent."""
    indent  = db.get('indent', 0.25) * inch
    space   = db.get('space_around', 12.0)
    size    = db.get('font_size', 0) or st['body'].fontSize
    lead    = size * 1.45
    dfont   = _ep_dfont(fonts, dateline_style)

    hdr_s = ParagraphStyle('ltr-hdr', parent=st['body'],
                            fontName=dfont, fontSize=header_size,
                            leading=header_size * 1.45,
                            leftIndent=indent, rightIndent=indent,
                            firstLineIndent=0, spaceBefore=0, spaceAfter=1)
    body_s = ParagraphStyle('ltr-body', parent=st['body'],
                             fontName=fonts['regular'],
                             fontSize=size, leading=lead,
                             leftIndent=indent, rightIndent=indent,
                             firstLineIndent=0, spaceBefore=0, spaceAfter=2)

    out = [Spacer(1, space), HRule(), Spacer(1, 6)]

    sender    = attrs.get('from', '').strip()
    recipient = attrs.get('to',   '').strip()
    date      = attrs.get('date', '').strip()
    parts = []
    if sender and recipient:
        parts.append(f'{sender} to {recipient}')
    elif sender:
        parts.append(sender)
    elif recipient:
        parts.append(f'To {recipient}')
    if date:
        parts.append(date)
    if parts:
        hdr_text = '  ·  '.join(_ep_dtext(p, dateline_style) for p in parts)
        out += [Paragraph(hdr_text, hdr_s), Spacer(1, 6)]

    out += [HRule(), Spacer(1, 8)]
    for _, text in block_paras:
        t = _hyphenate_markup(text, hyph) if hyph else text
        out.append(Paragraph(t, body_s))
    out += [Spacer(1, 5), HRule(), Spacer(1, space)]
    return out


def _render_journal_block(block_paras, attrs, db, fonts, st, avail_w, hyph,
                           header_size, dateline_style):
    """Journal entry: date/author header between rules, body in italic."""
    indent  = db.get('indent', 0.25) * inch
    space   = db.get('space_around', 12.0)
    size    = db.get('font_size', 0) or st['body'].fontSize
    lead    = size * 1.45
    dfont   = _ep_dfont(fonts, dateline_style)

    hdr_s = ParagraphStyle('jnl-hdr', parent=st['body'],
                            fontName=dfont, fontSize=header_size,
                            leading=header_size * 1.45,
                            leftIndent=indent, rightIndent=indent,
                            firstLineIndent=0, spaceBefore=0, spaceAfter=0)
    body_s = ParagraphStyle('jnl-body', parent=st['body'],
                             fontName=fonts['italic'],
                             fontSize=size, leading=lead,
                             leftIndent=indent, rightIndent=indent,
                             firstLineIndent=0, spaceBefore=0, spaceAfter=2)

    out = [Spacer(1, space), HRule(), Spacer(1, 6)]

    date   = attrs.get('date',   '').strip()
    author = attrs.get('author', '').strip()
    parts  = []
    if date:
        parts.append(date)
    if author:
        parts.append(author)
    if parts:
        hdr_text = '  ·  '.join(_ep_dtext(p, dateline_style) for p in parts)
        out += [Paragraph(hdr_text, hdr_s), Spacer(1, 6)]

    out += [HRule(), Spacer(1, 8)]
    for _, text in block_paras:
        t = _hyphenate_markup(text, hyph) if hyph else text
        out.append(Paragraph(t, body_s))
    out += [Spacer(1, 5), HRule(), Spacer(1, space)]
    return out


class _CaptionRoom(Flowable):
    """Before a table's caption: a page (frame) break unless the caption, the
    repeating header and the first body row fit in the room left.

    `keepWithNext` on the caption did this job by keeping the caption with the
    *whole* table, so a long table that could start here moved to the next page
    as soon as it had a caption (bug hunt 38.8). Inside a column run it wraps
    with unlimited room and does nothing: the run keeps the caption (which it
    treats as a heading) with what follows itself."""
    locChanger = 1

    def __init__(self, cap, tbl):
        super().__init__()
        self._cap, self._tbl = cap, tbl

    def wrap(self, aw, ah):
        try:
            need = self._cap.wrap(aw, ah)[1] + self._cap.getSpaceAfter()
            self._tbl.wrap(aw, ah)
            first = min(len(self._tbl._rowHeights), (self._tbl.repeatRows or 0) + 1)
            need += sum(self._tbl._rowHeights[:first])
        except Exception:
            need = 0
        if ah < need:
            f = self._doctemplateAttr('frame')
            if f and not getattr(f, '_atTop', 0):
                from reportlab.platypus.doctemplate import FrameBreak
                f.add_generated_content(FrameBreak)
        return 0, 0

    def draw(self):
        pass


class _TallRowTable(Table):
    """A table that splits between rows, as ever, and inside a row only when it
    must: a row refused once and refused again with as much room (a fresh page)
    is taller than any page, and used to abort the build. Rows that merely
    don't fit at a page's foot still go over whole.

    A repeating header so tall that no body row fits beneath it on a fresh page
    can't repeat at all: the table then splits as if the header didn't repeat
    rather than abort the build. Only there: the rows after it repeat the
    header again (`_reheaded`)."""
    _ts_refused = None
    _ts_src = None              # (the whole table, the row this part starts at)

    def split(self, availWidth, availHeight):
        parts = Table.split(self, availWidth, availHeight)
        if parts:
            return self._reheaded(parts, availWidth)
        if self._ts_refused is not None and availHeight >= self._ts_refused - 0.5:
            repeat = self.repeatRows
            tries = [(repeat, 1)] + ([(0, 0), (0, 1)] if repeat else [])
            for rows, in_row in tries:
                self.repeatRows, self.splitInRow = rows, in_row
                try:
                    parts = Table.split(self, availWidth, availHeight)
                finally:
                    self.repeatRows, self.splitInRow = repeat, 0
                for p in parts:
                    p.splitInRow = 0
                if parts:
                    return self._reheaded(parts, availWidth)
        self._ts_refused = availHeight
        return []

    def _reheaded(self, parts, availWidth):
        """A split whose continuation lacks the repeating header, made at a row
        boundary: the continuation is cut again from the whole table at the
        same row with the header on. Made without it, it never repeated again,
        however short the rows after the difficult one (bug hunt 41.9)."""
        src, off = self._ts_src or (self, 0)
        repeat = src.repeatRows
        if not repeat or len(parts) != 2 or parts[1].repeatRows:
            return parts
        nrep = repeat if isinstance(repeat, int) else max(repeat) + 1
        k = len(parts[0]._cellvalues)
        if k + len(parts[1]._cellvalues) != len(self._cellvalues):
            return parts                     # split inside a row: left as it is
        at = off + k
        if at <= nrep:                       # still in the header: later, then
            parts[1]._ts_src = (src, at)
            return parts
        try:
            again = Table.split(src, availWidth, sum(src._rowHeights[:at]) + 0.5)
        except Exception:
            return parts
        if len(again) == 2 and len(again[0]._cellvalues) == at:
            again[1].splitInRow = 0
            return [parts[0], again[1]]
        parts[1]._ts_src = (src, at)
        return parts


def _render_telegram_block(block_paras, attrs, db, fonts, st, avail_w, hyph,
                            header_size, dateline_style):
    """Telegram: boxed with 'TELEGRAM' banner, Courier uppercase body."""
    indent  = db.get('indent', 0.25) * inch
    space   = db.get('space_around', 12.0)
    size    = db.get('font_size', 0) or st['body'].fontSize
    lead    = size * 1.45

    banner_s = ParagraphStyle('tel-banner', parent=st['body'],
                               fontName=fonts['bold'], fontSize=header_size + 1,
                               leading=(header_size + 1) * 1.4,
                               alignment=TA_CENTER,
                               firstLineIndent=0, spaceBefore=0, spaceAfter=0)
    meta_s   = ParagraphStyle('tel-meta', parent=st['body'],
                               fontName=fonts['regular'], fontSize=header_size - 1,
                               leading=header_size * 1.4,
                               firstLineIndent=0, spaceBefore=0, spaceAfter=0)
    body_s   = ParagraphStyle('tel-body', parent=st['body'],
                               fontName='Courier', fontSize=size - 0.5,
                               leading=lead,
                               firstLineIndent=0, spaceBefore=0, spaceAfter=2)

    col_w   = avail_w - 2 * indent
    to_val  = attrs.get('to', '').strip()
    rows    = [[Paragraph('TELEGRAM', banner_s)]]
    n_hdr   = 1
    if to_val:
        rows.append([Paragraph(f'To: {_ep_esc(_up(to_val))}', meta_s)])
        n_hdr = 2
    for _, text in block_paras:
        rows.append([Paragraph(_caps_keep_notes(text), body_s)])

    t = _TallRowTable(rows, colWidths=[col_w])
    t.setStyle(TableStyle([
        ('BOX',          (0, 0),           (-1, -1),         1.0, _colors.Color(.3, .3, .3)),
        ('LINEBELOW',    (0, n_hdr - 1),   (0, n_hdr - 1),   0.5, _colors.Color(.4, .4, .4)),
        ('BACKGROUND',   (0, 0),           (0, 0),                _colors.Color(.93, .93, .93)),
        ('LEFTPADDING',  (0, 0),           (-1, -1),         10),
        ('RIGHTPADDING', (0, 0),           (-1, -1),         10),
        ('TOPPADDING',   (0, 0),           (-1, -1),          4),
        ('BOTTOMPADDING',(0, 0),           (-1, -1),          4),
    ]))
    return [Spacer(1, space), t, Spacer(1, space)]


def _render_newspaper_block(block_paras, attrs, db, fonts, st, avail_w, hyph,
                             header_size, dateline_style):
    """Newspaper clipping: bold headline, source/date, ruled separator, body."""
    indent  = db.get('indent', 0.25) * inch
    space   = db.get('space_around', 12.0)
    size    = db.get('font_size', 0) or st['body'].fontSize
    lead    = size * 1.45
    hl_size = min(st['body'].fontSize * 1.4, 15.0)

    hl_s = ParagraphStyle('np-hl', parent=st['body'],
                           fontName=fonts['bold'], fontSize=hl_size,
                           leading=hl_size * 1.25, alignment=TA_CENTER,
                           firstLineIndent=0, spaceBefore=0, spaceAfter=0)
    byline_s = ParagraphStyle('np-byline', parent=st['body'],
                               fontName=fonts['italic'], fontSize=header_size - 0.5,
                               leading=header_size * 1.4, alignment=TA_CENTER,
                               firstLineIndent=0, spaceBefore=0, spaceAfter=0)
    body_s = ParagraphStyle('np-body', parent=st['body'],
                             fontName=fonts['regular'],
                             fontSize=size - 0.5, leading=lead,
                             leftIndent=indent, rightIndent=indent,
                             firstLineIndent=0, spaceBefore=0, spaceAfter=2)

    out = [Spacer(1, space), HRule(thickness=1.0), Spacer(1, 5)]

    headline = attrs.get('headline', '').strip()
    if headline:
        out += [Paragraph(_ep_esc(_up(headline)), hl_s), Spacer(1, 3)]

    byline_parts = [p for p in (attrs.get('source', '').strip(),
                                 attrs.get('date',   '').strip()) if p]
    if byline_parts:
        out += [Paragraph(_ep_esc('  ·  '.join(byline_parts)), byline_s), Spacer(1, 4)]

    out += [HRule(), Spacer(1, 6)]
    for _, text in block_paras:
        t = _hyphenate_markup(text, hyph) if hyph else text
        out.append(Paragraph(t, body_s))
    out += [Spacer(1, 4), HRule(thickness=1.0), Spacer(1, space)]
    return out


def _render_redacted_block(block_paras, attrs, db, fonts, st, avail_w, hyph,
                            header_size, dateline_style):
    """Redacted document: classification banner + dark-bordered box body."""
    indent  = db.get('indent', 0.25) * inch
    space   = db.get('space_around', 12.0)
    size    = db.get('font_size', 0) or st['body'].fontSize
    lead    = size * 1.45
    col_w   = avail_w - 2 * indent

    class_s = ParagraphStyle('red-class', parent=st['body'],
                              fontName=fonts['bold'], fontSize=header_size,
                              leading=header_size * 1.45, alignment=TA_CENTER,
                              firstLineIndent=0, spaceBefore=0, spaceAfter=0)
    body_s  = ParagraphStyle('red-body', parent=st['body'],
                              fontName=fonts['regular'],
                              fontSize=size, leading=lead,
                              firstLineIndent=0, spaceBefore=0, spaceAfter=2)

    classification = attrs.get('classification', '').strip()
    rows = []
    if classification:
        rows.append([Paragraph(_ep_esc(_up(classification)), class_s)])
    for _, text in block_paras:
        t = _hyphenate_markup(text, hyph) if hyph else text
        rows.append([Paragraph(t, body_s)])
    if not rows:
        # `~~~ redacted` closed at once, no banner: nothing to print (a Table
        # with no rows is a ReportLab error, and it cost the whole build)
        return []

    t_styles = [
        ('BOX',          (0, 0), (-1, -1), 1.0, _colors.Color(.2, .2, .2)),
        ('LEFTPADDING',  (0, 0), (-1, -1), 10),
        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ('TOPPADDING',   (0, 0), (-1, -1),  4),
        ('BOTTOMPADDING',(0, 0), (-1, -1),  4),
    ]
    if classification:
        t_styles += [
            ('BACKGROUND', (0, 0), (0, 0),        _colors.Color(.85, .85, .85)),
            ('LINEBELOW',  (0, 0), (0, 0), 0.75,  _colors.Color(.2, .2, .2)),
        ]

    tbl = _TallRowTable(rows, colWidths=[col_w])
    tbl.setStyle(TableStyle(t_styles))
    return [Spacer(1, space), tbl, Spacer(1, space)]


def _render_poem_block(block_paras, attrs, preset, fonts, st, avail_w):
    """Flowables for a ~~~ poem … ~~~ block: optional title + line-preserved verse.

    Each stanza arrives as one ('para', 'line<br/>line') tuple (see
    manuscript.parse_markdown), so we split on <br/> and render every verse line
    as its own flowable with a hanging *runover* indent (a line too long to fit
    wraps under an indent instead of back to the margin). Verse is never
    hyphenated. All style comes from preset['poem'] with sensible fallbacks, so
    poems render even for presets that predate this block.
    """
    pm         = preset.get('poem', {})
    size       = pm.get('font_size', 0) or st['body'].fontSize
    lead       = size * pm.get('line_leading', 1.32)
    indent     = pm.get('indent', 0.5) * inch
    runover    = pm.get('runover_indent', 0.28) * inch
    stanza_gap = pm.get('stanza_spacing', 9.0)
    space      = pm.get('space_around', 14.0)
    centered   = pm.get('align', 'left') == 'center'
    alignment  = TA_CENTER if centered else TA_LEFT

    verse_style = ParagraphStyle(
        'poemline', parent=st['body'], fontName=fonts['regular'],
        fontSize=size, leading=lead, alignment=alignment,
        leftIndent=indent + (0 if centered else runover),
        firstLineIndent=(0 if centered else -runover),
        rightIndent=indent, spaceBefore=0, spaceAfter=0,
    )

    out = [Spacer(1, space)]

    title = (attrs.get('title', '') or '').strip()
    if title:
        title = title.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        tsize = pm.get('title_size', 0) or (size + 1.5)
        tstyle_name = pm.get('title_style', 'italic')
        if tstyle_name == 'bold':
            tfont = fonts.get('bold', fonts['regular'])
        elif tstyle_name == 'regular':
            tfont = fonts['regular']
        else:
            tfont = fonts.get('italic', fonts['regular'])
        tstyle = ParagraphStyle(
            'poemtitle', parent=st['body'], fontName=tfont,
            fontSize=tsize, leading=tsize * 1.2, alignment=alignment,
            leftIndent=indent, rightIndent=indent,
            spaceBefore=0, spaceAfter=pm.get('title_space', 8.0),
        )
        out.append(Paragraph(title, tstyle))

    for si, (_, stanza) in enumerate(block_paras):
        if si > 0:
            out.append(Spacer(1, stanza_gap))
        for ln in stanza.split('<br/>'):
            out.append(Paragraph(ln or '&#160;', verse_style))

    out.append(Spacer(1, space))
    return out


def _figure_asset_path(name):
    """Resolve a figure filename against the figure dir, or an absolute path.

    Returns None when the file is missing, so the renderer can draw a visible
    placeholder — a silently dropped illustration is worse than an obvious gap.
    """
    if not name:
        return None
    p = name if os.path.isabs(name) else os.path.join(FIGURE_DIR, name)
    return p if os.path.exists(p) else None


def _figure_size(path, box_w, max_h):
    """Fit an image inside (box_w, max_h), preserving its aspect ratio."""
    ratio = 0.75                                  # 4:3 fallback if unreadable
    try:
        from reportlab.lib.utils import ImageReader
        iw, ih = ImageReader(_upright(path)).getSize()   # the way up it prints
        if iw > 0 and ih > 0:
            ratio = float(ih) / float(iw)
    except Exception:
        pass
    w, h = box_w, box_w * ratio
    if max_h and h > max_h:                       # too tall: fit by height instead
        h, w = max_h, max_h / ratio
    return w, h


# Below this many pixels per inch as printed, an interior picture is flagged:
# it prints visibly soft. (Print wants 300; the cover checks flag "well under"
# at two thirds of that.)
FIGURE_SOFT_DPI = 200


def _print_px(path):
    """An image's pixel size the way up it prints, or None (header only)."""
    try:
        with PILImage.open(path) as im:
            iw, ih = im.size
            if _exif_orientation(im) in _EXIF_TURNED:
                iw, ih = ih, iw
            return iw, ih
    except Exception:
        return None


def _note_figure_dpi(canv, path, label, w, h):
    """Record the resolution a picture prints at (w x h pt on the page) on the
    doc being built, the lowest for each picture: interior figures had no
    resolution check, so a 300 px plate across a whole page passed Send to
    print (bug hunt 35.11)."""
    doc = getattr(canv, '_doctemplate', None)
    res = getattr(doc, '_figure_dpi', None)
    if res is None or not path or w <= 0 or h <= 0:
        return
    px = _print_px(path)
    if not px:
        return
    # kept unrounded until the cutoff is applied: rounded first, 199.5 dpi
    # passed as 200 (bug hunt 37.13)
    dpi = min(px[0] / (w / 72.0), px[1] / (h / 72.0))
    if label not in res or dpi < res[label][0]:
        res[label] = (dpi, px)


class FigureImage(Flowable):
    """An illustration scaled into a box, aspect preserved, aligned in the column.

    Draws a labelled placeholder instead when the file is missing, so a broken
    src shows up in the proof rather than vanishing from the page.
    """
    def __init__(self, path, width, height, avail_w, align='center', label=''):
        super().__init__()
        self.path, self.align, self.label = path, align, label
        self._w, self._h, self._avail = width, height, avail_w

    def wrap(self, availWidth, availHeight):
        self._avail = availWidth
        self.width, self.height = availWidth, self._h
        return (availWidth, self._h)

    def _x(self):
        if self.align == 'left':
            return 0
        if self.align == 'right':
            return self._avail - self._w
        return (self._avail - self._w) / 2.0

    def draw(self):
        c, x = self.canv, self._x()
        if self.path:
            try:
                from reportlab.lib.utils import ImageReader
                c.drawImage(ImageReader(_sized(self.path, self._w, self._h)), x, 0,
                            width=self._w, height=self._h, mask='auto')
                _note_figure_dpi(c, self.path, self.label, self._w, self._h)
                return
            except Exception:
                pass                              # fall through to the placeholder
        c.setStrokeColor(_colors.Color(.6, .6, .6))
        c.setFillColor(_colors.Color(.94, .94, .94))
        c.rect(x, 0, self._w, self._h, stroke=1, fill=1)
        c.setFillColor(_colors.Color(.35, .35, .35))
        c.setFont('Helvetica', 8)
        c.drawCentredString(x + self._w / 2.0, self._h / 2.0 - 3,
                            f'missing image: {self.label}'[:90])


# Full-bleed interiors (#74 Phase 6a): how far a book's pages run past the
# trim on the outer edge, the top and the bottom when its `bleed` switch is on
# (KDP and IngramSpark both ask for 0.125").
BLEED_IN = 0.125
_FULL_YES = ('1', 'yes', 'true', 'page')


def figure_full(attrs):
    """A figure's page of its own: '' (none, it sits in the text), 'page'
    (inside the margins) or 'bleed' (the picture out to the paper's edge)."""
    v = str((attrs or {}).get('full', '')).strip().lower()
    return 'bleed' if v == 'bleed' else 'page' if v in _FULL_YES else ''


def bleed_figures(ms):
    """The `full="bleed"` figures in a book, by src, in order."""
    out = []
    for ch in ms.get('chapters', []):
        for block in ch.get('blocks', []):
            if block[0] == 'doc_block' and len(block) >= 3 \
                    and block[2].get('_type') == 'figure' \
                    and figure_full(block[2]) == 'bleed':
                out.append((block[2].get('src') or '').strip() or '(no src)')
    return out


class BleedPlate(Flowable):
    """A figure filling its page to the paper's edge (`full="bleed"`): the
    picture scaled to cover the bleed (the page itself on a screen build, which
    has no bleed), cropped by it, and its caption, if any, on a band of the page
    colour at the foot of the text area. The page gets no running head, folio
    or furniture.

    It takes the whole frame, so it is drawn at the frame's corner, and draws
    from there out to the page's bleed rectangle in trim coordinates."""
    def __init__(self, path, caption, label=''):
        super().__init__()
        self.path, self.caption, self.label = path, caption, label

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, availHeight
        return (availWidth, availHeight)

    def draw(self):
        c = self.canv
        doc = c._doctemplate
        c._is_plate = True
        x1, y1 = doc.frame._x1, doc.frame._y1
        bx, by, bw, bh = doc._bleed_rect(c.getPageNumber())
        c.saveState()
        c.translate(-x1, -y1)
        clip = c.beginPath()
        clip.rect(bx, by, bw, bh)
        c.clipPath(clip, stroke=0, fill=0)
        drawn = False
        if self.path:
            try:
                from reportlab.lib.utils import ImageReader
                ir = ImageReader(_upright(self.path))
                iw, ih = ir.getSize()
                s = max(bw / iw, bh / ih)
                w, h = iw * s, ih * s
                ir = ImageReader(_sized(self.path, w, h))
                c.drawImage(ir, bx + (bw - w) / 2, by + (bh - h) / 2,
                            width=w, height=h, mask='auto')
                _note_figure_dpi(c, self.path, self.label, w, h)
                drawn = True
            except Exception:
                pass
        if not drawn:
            c.setFillColor(_colors.Color(.94, .94, .94))
            c.rect(bx, by, bw, bh, stroke=0, fill=1)
            c.setFillColor(_colors.Color(.35, .35, .35))
            c.setFont('Helvetica', 8)
            c.drawCentredString(bx + bw / 2.0, by + bh / 2.0,
                                f'missing image: {self.label}'[:90])
        c.restoreState()
        notes = self._notes(doc)
        if not self.caption and not notes:
            return
        sizes = [p.wrap(self.width, self.height) for p in self.caption]
        total = sum(h + p.style.spaceBefore for p, (_, h) in zip(self.caption, sizes))
        em = getattr(doc, 'preset', {}).get('endnotes', {}) if notes else {}
        note_gap = em.get('foot_gap', 10.0) if self.caption else 0.0
        note_sizes = [fl.wrap(self.width, self.height) for _, fl in notes]
        if notes:
            total += note_gap + sum(h + fl.style.spaceAfter
                                    for (_, fl), (_, h) in zip(notes, note_sizes))
        if total > self.height:
            # drawn up from the foot, its opening lines would run off the page
            raise DoesNotFit(
                f'The caption of the full-bleed picture on page {c.getPageNumber()} '
                f'is longer than the page can hold, so the book can’t be set. '
                f'Shorten it, or set the rest as text after the picture.')
        pad = 6
        c.saveState()
        c.setFillColor(_colors.white)
        c.rect(-pad, -pad, self.width + 2 * pad, total + 2 * pad, stroke=0, fill=1)
        c.restoreState()
        y = total
        for p, (_, h) in zip(self.caption, sizes):
            y -= p.style.spaceBefore + h
            p.drawOn(c, 0, y)
        if notes:
            y -= note_gap
            if self.caption and em.get('foot_rule', True):
                c.saveState()
                c.setStrokeGray(0.45)
                c.setLineWidth(0.5)
                c.line(0, y + note_gap / 2.0,
                       self.width * em.get('foot_rule_width', 0.3), y + note_gap / 2.0)
                c.restoreState()
            for (key, fl), (_, h) in zip(notes, note_sizes):
                y -= h
                fl.drawOn(c, 0, y)
                y -= fl.style.spaceAfter
                doc._fn_drawn.add(key)

    def _notes(self, doc):
        """The footnotes its caption cites, as [(key, flowable)], set in its
        own caption band: the page is the picture's, so the foot of the page
        has none for them, and they went to the next page of text, away from
        their citation (bug hunt 39.5). A measuring pass learns their keys
        here (`_plated`), so the footnote plan leaves them out."""
        if not isinstance(doc, BookDoc) or not self.caption:
            return []
        keys = []
        for p in self.caption:
            text = getattr(p, 'text', '') or ''
            found = [(int(a), int(b)) for a, b in re.findall(
                r'{}(\d+)-(\d+)'.format(re.escape(_FN_SCHEME)), text)]
            if not found and getattr(self, 'fn_ch', None) is not None:
                found = [(self.fn_ch, int(n)) for n in _NOTE_SUPER_RE.findall(text)]
            keys += [k for k in found if k not in keys]
        # a note already set (at an earlier citation in the prose, or on an
        # earlier plate) stays there: each plate set the whole note again
        # and the planner took it from its first citation (bug hunt 41.5);
        # and a note cited only from a plated note goes with it, or nothing
        # set it (41.4)
        keys = [k for k in keys if k not in doc._fn_drawn]
        for k in keys:
            # one at a time: a note citing [^b] twice added b twice (45.1)
            for c in doc._fn_cites.get(k, ()):
                if c not in keys and c not in doc._fn_drawn:
                    keys.append(c)
        for k in keys:
            doc._plated.setdefault(k, doc.page)
        return [(k, doc._fn_flow[k]) for k in keys if k in doc._fn_flow]


# Designed pages (#74 Phase 6b): `~~~ page src="handout-1" side="right"` puts
# one of the book's page designs (wrap_design.py, made in the designer) on a
# page of its own: on a right-hand page, a left-hand one, or the next page
# ('any', the default). The design is drawn edge to edge like a bleed plate,
# with no running head or folio.
_SIDE_WORDS = {'right': 'right', 'recto': 'right', 'left': 'left', 'verso': 'left'}


def page_side(attrs):
    """Which page a designed page goes on: 'right', 'left' or 'any'."""
    return _SIDE_WORDS.get(str((attrs or {}).get('side', '')).strip().lower(), 'any')


def page_blocks(ms):
    """The page designs a book places, by name as written, in order."""
    out = []
    for ch in ms.get('chapters', []):
        for block in ch.get('blocks', []):
            if block[0] == 'doc_block' and len(block) >= 3 \
                    and block[2].get('_type') == 'page':
                out.append((block[2].get('src') or '').strip())
    return out


class SideBreak(Flowable):
    """Start a new page on the side asked for (see `BookDoc.handle_flowable`)."""
    width = height = 0

    def __init__(self, side='any'):
        super().__init__()
        self.side = side

    def wrap(self, w, h):
        return (0, 0)

    def draw(self):
        pass


def _k_only(color):
    """A colour as K-only grey, for a designed page on the press canvas, which
    refuses colour (`_press_canvasmaker`): black-and-white printing is what that
    interior gets, so the design prints in greys of the same lightness."""
    if isinstance(color, _colors.CMYKColor):
        if not (color.cyan or color.magenta or color.yellow):
            return color
        r, g, b = color.rgb()
    else:
        r, g, b = color.red, color.green, color.blue
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return _colors.CMYKColor(0, 0, 0, round(1 - lum, 4), alpha=getattr(color, 'alpha', 1))


class DesignedPage(Flowable):
    """A page design filling its page out to the paper's edge. It takes the
    whole frame, as `BleedPlate` does, and draws the design's sheet (the trim
    plus 0.125" all round) with its trim on the page's trim; the page's own
    bleed rectangle crops what lies past the paper (the spine side, and the
    bleed itself in a book built without it). A design keeps its colours on a
    screen build; a press build prints them as greys, unless the book is a
    colour interior (#75b). A spread (#74 Phase 6c)
    is two of these, `half` 'left' then 'right', each drawing its own page of
    the one wide sheet."""
    def __init__(self, design, label='', half=None):
        super().__init__()
        self.design, self.label, self.half = design, label, half

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, availHeight
        return (availWidth, availHeight)

    def draw(self):
        c = self.canv
        doc = c._doctemplate
        c._is_plate = True
        x1, y1 = doc.frame._x1, doc.frame._y1
        bx, by, bw, bh = doc._bleed_rect(c.getPageNumber())
        c.saveState()
        c.translate(-x1, -y1)
        clip = c.beginPath()
        clip.rect(bx, by, bw, bh)
        c.clipPath(clip, stroke=0, fill=0)
        drawn = False
        if self.design is not None:
            import wrap_design
            g = wrap_design.page_geometry(doc._pw / inch, doc._ph / inch,
                                          spread=self.half is not None)
            b = g['bleed'] * inch
            dx = b + (doc._pw if self.half == 'right' else 0)
            was_ink = getattr(c, '_ts_ink_off', False)
            was_enforce = c._enforceColorSpace
            c._ts_ink_off = True                       # a screen build: its own colours
            # a black-and-white press build prints the design in greys; a
            # colour interior's canvas (#75b) keeps its colours as they are
            if doc._press_canvas is not None and not getattr(c, '_ts_colour', False):
                c._enforceColorSpace = _k_only
            c.saveState()
            # fillable boxes are live form fields, except in a press-ready
            # build: PDF/X forbids them, so there they only print their look
            live = None if doc._press_canvas is not None else wrap_design.on_half(g, self.half)
            try:
                c.translate(-dx, -b)
                wrap_design.draw_elements(c, self.design, g, g['wrap_h'] * inch, live=live)
                drawn = True
                # its pictures go into the resolution check with the figures:
                # a 300 px picture across the page passed (bug hunt 51.8)
                for path, w_in, h_in in wrap_design.placed_images(self.design, g):
                    _note_figure_dpi(c, path, os.path.basename(path), w_in * inch, h_in * inch)
            except Exception:
                logging.exception('Drawing page design %s failed', self.label)
            finally:
                c.restoreState()
                c._ts_ink_off = was_ink
                c._enforceColorSpace = was_enforce
        if not drawn:
            c.setFillColor(_colors.Color(.94, .94, .94))
            c.rect(bx, by, bw, bh, stroke=0, fill=1)
            c.setFillColor(_colors.Color(.35, .35, .35))
            c.setFont('Helvetica', 8)
            c.drawCentredString(bx + bw / 2.0, by + bh / 2.0,
                                f'missing page design: {self.label}'[:90])
        c.restoreState()


def _render_page_block(attrs, preset):
    """`~~~ page src="name" side="…"`: the side break, then the design. A
    spread always opens on a left page and goes on over the right one."""
    import wrap_design
    name = (attrs.get('src') or '').strip()
    design = wrap_design.find_page(preset.get('_page_designs'), name)
    label = name or '(no src)'
    if wrap_design.is_spread(design):
        # the break: a full frame would otherwise wrap the right half at 0pt high
        return [SideBreak('left'), DesignedPage(design, label, 'left'), PageBreak(),
                DesignedPage(design, label, 'right')]
    return [SideBreak(page_side(attrs)), DesignedPage(design, label)]


def _render_figure_block(block_paras, attrs, preset, fonts, st, avail_w):
    """Flowables for a ~~~ figure src="…" … ~~~ block: the image + its caption.

    The block's paragraphs are the caption (a figure may have none). Placement
    comes from the attrs — ``width`` (fraction of the text width), ``align``,
    and ``full`` (its own page) — falling back to preset['figure'], so a figure
    renders sensibly for presets that predate this block.
    """
    fg      = preset.get('figure', {})
    src     = (attrs.get('src', '') or '').strip()
    path    = _figure_asset_path(src)
    align   = (attrs.get('align', '') or fg.get('align', 'center')).lower()
    mode    = figure_full(attrs)
    # to the edge where the page has one to give: a book built with bleed,
    # or the screen PDF; anywhere else it is a page inside the margins
    edge    = mode == 'bleed' and bool(preset.get('_bleed') or preset.get('_screen'))
    full    = mode != ''
    space   = fg.get('space_around', 12.0)

    # the text area, so a figure can never be taller than the page it sits on
    trim, mar = preset['trim'], preset['margins']
    text_h = (trim['h'] - mar['top'] - mar['bottom']) * inch

    csize   = fg.get('caption_size', 0) or (st['body'].fontSize - 1.0)
    cstyle_name = fg.get('caption_style', 'italic')
    cfont   = (fonts.get('italic', fonts['regular']) if cstyle_name == 'italic'
               else fonts.get('bold', fonts['regular']) if cstyle_name == 'bold'
               else fonts['regular'])
    calign  = {'left': TA_LEFT, 'right': TA_RIGHT}.get(
        fg.get('caption_align', 'center'), TA_CENTER)
    cap_style = ParagraphStyle(
        'figcaption', parent=st['body'], fontName=cfont, fontSize=csize,
        leading=csize * 1.3, alignment=calign, firstLineIndent=0,
        spaceBefore=fg.get('caption_gap', 5.0), spaceAfter=0,
    )
    caption = [Paragraph(text, cap_style) for _, text in block_paras if text]
    # a caption on a full-page plate needs room reserved under the image
    cap_h = sum(p.wrap(avail_w, text_h)[1] + cap_style.spaceBefore
                for p in caption) if caption else 0.0

    if edge:
        # a page to itself, which the plate fills: what follows starts the next.
        # SideBreak('any') breaks only off a fresh page, so a plate straight
        # after another full-page figure doesn't leave an empty page between
        return [SideBreak('any'), BleedPlate(path, caption, src or '(no src)')]
    # a caption too long to share the page with the picture runs on under it
    # (its paragraphs split like any other); the picture keeps at least a
    # third of the page rather than a negative height, which drew the caption
    # from above the top of the page
    room = max(text_h - cap_h, text_h / 3.0)
    if full:
        box_w = avail_w
        max_h = room
    else:
        try:
            frac = float(attrs.get('width', '') or fg.get('width', 0.8))
        except (TypeError, ValueError):
            frac = fg.get('width', 0.8)
        box_w = avail_w * max(0.05, min(1.0, frac))
        max_h = room * fg.get('max_height', 0.8)

    w, h = _figure_size(path, box_w, max_h) if path else (box_w, box_w * 0.62)
    img = FigureImage(path, w, h, avail_w, align=align, label=src or '(no src)')

    if full:
        # its own page: break, plate, caption, break
        return [SideBreak('any'), img] + caption + [PageBreak()]
    # image and caption must not be separated by a page break
    return [Spacer(1, space), KeepTogether([img] + caption), Spacer(1, space)]


def generated_heads(ms, preset):
    """[(chapter position, words)] for what the PDF prints in the body that the
    manuscript doesn't write: an untitled chapter's number on its opener page
    ("Chapter 1"), an untitled part's divider ("Part 2"). A page plan or
    page-by-page ebook that counts only the manuscript's pages is a page out
    from there (bug hunt 47.5)."""
    # a style that doesn't say (a bare stand-in) makes nothing up
    c = (preset or {}).get('chapter') or {'show_number': False}
    pd = (preset or {}).get('part_divider') or {'show_number': False}
    chapters = (ms or {}).get('chapters') or []
    nums = _ms_numbers(chapters)
    out, part = [], None
    for i, ch in enumerate(chapters):
        p = ch.get('part')
        if p and p is not part:
            part = p
            if not p.get('title') and pd.get('show_number', True):
                out.append((i, _num_label(pd.get('number_format', 'Part {n}'), p['number'])))
        if not ch.get('title') and c.get('show_number', True) and nums[i] is not None:
            out.append((i, _num_label(c.get('number_format', 'Chapter {n}'), nums[i])))
    return out


def chapter_art_src(preset):
    """The image a style prints on every chapter opener, or ''.

    Read off the preset in one place because three callers need the same
    answer: the PDF opener, the EPUB (which must also *package* the file), and
    the style card. A style that names a file no longer on disk still returns
    it — the renderer draws its placeholder, so a lost illustration shows up in
    the proof instead of disappearing.
    """
    return str(_section(preset, 'chapter_art').get('image') or '').strip()


def chapter_art_position(preset):
    """'above' (over the chapter number) or 'below' (under the title)."""
    pos = (preset.get('chapter_art', {}).get('position', 'above') or 'above').lower()
    return 'below' if pos == 'below' else 'above'


def _chapter_art(preset, avail_w, text_h):
    """The chapter-opener illustration as flowables, gap included, or [].

    Sized like a figure — a fraction of the text column, the height following
    from the aspect — and then clamped twice: by the style's own `max_height`
    (inches) and by half the text height, so a mis-sized file can crowd the
    opener but can never push the chapter title off its own page. The gap sits
    between the art and the heading, so which side it goes on follows the
    position.
    """
    ca  = preset.get('chapter_art', {})
    src = chapter_art_src(preset)
    if not src:
        return []
    frac  = max(0.05, min(float(ca.get('width', 0.32) or 0.32), 1.0))
    max_h = min(float(ca.get('max_height', 1.6) or 1.6) * inch, text_h * 0.5)
    path  = _figure_asset_path(src)
    box_w = avail_w * frac
    w, h  = _figure_size(path, box_w, max_h) if path else (box_w, box_w * 0.35)
    align = (ca.get('align', 'center') or 'center').lower()
    gap   = float(ca.get('gap', 0.16) or 0.0) * inch
    art   = FigureImage(path, w, h, avail_w, align=align, label=src)
    if not gap:
        return [art]
    return [Spacer(1, gap), art] if chapter_art_position(preset) == 'below' \
        else [art, Spacer(1, gap)]


_ALIGN_MAP = {'left': TA_LEFT, 'center': TA_CENTER, 'centre': TA_CENTER,
              'right': TA_RIGHT}


def _render_list_block(block_paras, attrs, preset, fonts, st, avail_w, hyph=None):
    """Flowables for `~~~ list` — one item per paragraph in the block.

    Items hang: the marker sits in the first line's negative indent, so wrapped
    lines align under the item text rather than back at the margin.
    """
    lm      = preset.get('list', {})
    size    = lm.get('font_size', 0) or st['body'].fontSize
    lead    = size * lm.get('line_leading', 1.35)
    indent  = lm.get('indent', 0.25) * inch
    hang    = lm.get('marker_gap', 0.22) * inch
    gap     = lm.get('item_gap', 3.0)
    space   = lm.get('space_around', 10.0)
    bullet  = lm.get('bullet', '•')

    numbered = (attrs.get('type', '') or '').lower().startswith('num')
    try:
        n = int(attrs.get('start', 1))
    except (TypeError, ValueError):
        n = 1

    labels = [_num_label(lm.get('number_format', '{n}.'), n + i) if numbered else bullet
              for i in range(len(block_paras))]
    # every item's text starts at the same edge as its wrapped lines: the hang
    # widens to the widest marker plus two spaces (so 99 and 100 line up), and
    # each marker is padded out to exactly that
    face = fonts['regular']
    nbsp = stringWidth(' ', face, size) or size * 0.25
    widths = [stringWidth(lb, face, size) for lb in labels]
    hang = max([hang] + [w + 2 * nbsp for w in widths])

    def pad(w):
        whole = int(w // nbsp)
        part = w - whole * nbsp
        out = f'<font size="{size}">' + '&#160;' * whole + '</font>' if whole else ''
        if part > 0.01:
            out += f'<font size="{size * part / nbsp:.3f}">&#160;</font>'
        return out

    item_style = ParagraphStyle(
        'listitem', parent=st['body'], fontName=face,
        fontSize=size, leading=lead, alignment=TA_LEFT,
        leftIndent=indent + hang, firstLineIndent=-hang,
        spaceBefore=0, spaceAfter=gap,
    )
    out = [Spacer(1, space)]
    for i, (_, text) in enumerate(block_paras):
        body = _hyphenate_markup(text, hyph) if hyph else text
        out.append(Paragraph(f'{_esc_markup(labels[i])}{pad(hang - widths[i])}{body}',
                             item_style))
    out.append(Spacer(1, space - gap if space > gap else 0))
    return out


def _render_quote_block(block_paras, attrs, preset, fonts, st, avail_w, hyph=None):
    """Flowables for `~~~ quote` — an inset block quotation, optional source."""
    qm     = preset.get('quote', {})
    size   = qm.get('font_size', 0) or (st['body'].fontSize - 0.5)
    lead   = size * qm.get('line_leading', 1.35)
    indent = qm.get('indent', 0.35) * inch
    right  = qm.get('right_indent', qm.get('indent', 0.35)) * inch
    space  = qm.get('space_around', 11.0)
    style_name = qm.get('style', 'regular')
    font = (fonts.get('italic', fonts['regular']) if style_name == 'italic'
            else fonts['regular'])

    body_style = ParagraphStyle(
        'quotepara', parent=st['body'], fontName=font,
        fontSize=size, leading=lead,
        leftIndent=indent, rightIndent=right,
        firstLineIndent=qm.get('first_indent', 0.0) * inch,
        spaceBefore=0, spaceAfter=qm.get('para_gap', 4.0),
    )
    first_style = ParagraphStyle('quotefirst', parent=body_style,
                                 firstLineIndent=0)

    out = [Spacer(1, space)]
    for i, (_, text) in enumerate(block_paras):
        body = _hyphenate_markup(text, hyph) if hyph else text
        out.append(Paragraph(body, first_style if i == 0 else body_style))

    source = (attrs.get('source', '') or '').strip()
    if source:
        attr_style = ParagraphStyle(
            'quotesource', parent=body_style,
            fontName=(fonts.get('italic', fonts['regular'])
                      if qm.get('source_style', 'italic') == 'italic'
                      else fonts['regular']),
            fontSize=size - 0.5,
            alignment=_ALIGN_MAP.get(qm.get('source_align', 'right'), TA_RIGHT),
            spaceBefore=qm.get('source_gap', 3.0), spaceAfter=0,
        )
        out.append(Paragraph(_ms_inline(source, False), attr_style))
    out.append(Spacer(1, space))
    return out


def _render_align_block(block_paras, how, preset, fonts, st, avail_w, hyph=None):
    """Flowables for `~~~ center` / `~~~ right` / `~~~ left`.

    Deliberately only changes alignment (and drops the paragraph indent) — the
    style still owns size, face and leading, so an alignment block can't be used
    to smuggle in ad-hoc formatting.
    """
    am    = preset.get('align', {})
    space = am.get('space_around', 9.0)
    style = ParagraphStyle(
        'alignpara', parent=st['body'], fontName=fonts['regular'],
        alignment=_ALIGN_MAP.get(how, TA_CENTER),
        firstLineIndent=0, leftIndent=am.get('indent', 0.0) * inch,
        rightIndent=am.get('indent', 0.0) * inch,
        spaceBefore=0, spaceAfter=am.get('para_gap', 3.0),
    )
    out = [Spacer(1, space)]
    for _, text in block_paras:
        body = _hyphenate_markup(text, hyph) if hyph else text
        out.append(Paragraph(body, style))
    out.append(Spacer(1, space))
    return out


def _table_rows(block_paras):
    """The block's paragraphs -> a rectangular grid of cell markup.

    Each paragraph is one row, cells already split at parse time and rejoined
    with `manuscript.CELL_SEP`. Short rows are padded rather than dropped: a
    ragged table is an authoring slip, and losing the words is worse than an
    empty cell.
    """
    rows = [text.split(_MS_CELL) for _, text in block_paras if text is not None]
    # a row of empty cells (` | | `) is a deliberate blank row; only a row
    # with no cells at all is nothing (bug hunt 38.10)
    rows = [r for r in rows if len(r) > 1 or any(c.strip() for c in r)]
    if not any(c.strip() for r in rows for c in r):
        return []
    cols = max(len(r) for r in rows)
    return [r + [''] * (cols - len(r)) for r in rows]


def _markup_runs(markup, fonts, bold=False, italic=False):
    """ReportLab markup as [(plain text, face)]: `<b>` and `<i>` switch to the
    family's bold, italic or bold-italic file, as the paragraph sets them."""
    import html as _html
    from reportlab.lib.fonts import ps2tt, tt2ps
    try:
        family = ps2tt(fonts['regular'])[0]      # the lookup a Paragraph makes
    except Exception:
        family = None

    def face(b, i):
        try:
            return tt2ps(family, int(b), int(i))
        except Exception:
            return ((fonts.get('bold') if b else fonts.get('italic') if i else None)
                    or fonts['regular'])
    runs, b, i, pos = [], int(bold), int(italic), 0
    for m in re.finditer(r'<(/?)(b|i|strong|em)\b[^>]*>|<[^>]*>', markup or ''):
        if m.start() > pos:
            runs.append((_html.unescape(markup[pos:m.start()]), face(b > 0, i > 0)))
        if m.group(2):
            step = -1 if m.group(1) else 1
            if m.group(2) in ('b', 'strong'):
                b = max(0, b + step)
            else:
                i = max(0, i + step)
        pos = m.end()
    if pos < len(markup or ''):
        runs.append((_html.unescape(markup[pos:]), face(b > 0, i > 0)))
    return [r for r in runs if r[0]]


def _as_runs(cell):
    """A measured cell: runs, or the (text, face) pair callers used to pass."""
    if isinstance(cell, tuple) and len(cell) == 2 and isinstance(cell[0], str):
        return [cell]
    return cell


def _word_widths(runs, size):
    """The width of each word across a cell's runs (a word may change face
    partway: `**bold**ly`)."""
    out, cur, any_ = [], 0.0, False
    for text, f in runs:
        for ch in text:
            if ch.isspace():
                if any_:
                    out.append(cur)
                cur, any_ = 0.0, False
            else:
                cur += stringWidth(ch, f, size)
                any_ = True
    if any_:
        out.append(cur)
    return out


def _floor_widths(widths, target_w, floor):
    """Widths raised to at least `floor` each (the padding and one em: a
    column narrower than its own padding aborts the build), the excess taken
    from the wider columns in proportion, still summing to target_w."""
    cols = len(widths)
    if not cols:
        return widths
    if floor * cols >= target_w:
        return [target_w / cols] * cols
    out = list(widths)
    for _ in range(cols):
        low = [c for c in range(cols) if out[c] < floor - 1e-6]
        if not low:
            break
        for c in low:
            out[c] = floor
        rest = [c for c in range(cols) if c not in low and out[c] > floor]
        over = sum(out) - target_w
        room = sum(out[c] - floor for c in rest) or 1.0
        for c in rest:
            out[c] -= over * (out[c] - floor) / room
    return out


def _table_widths(measured, attrs, target_w, size, pad):
    """Column widths in points, summing to target_w.

    `measured` is the grid as it will actually be set — (plain text, font name)
    per cell — because the header is bold (or uppercased small caps) and
    measuring it in the body face underestimates it enough to break a short
    heading like "Sum" in half.

    An explicit `widths="3,1,1"` gives relative shares and is taken literally:
    the author asked for it. Otherwise the rule that matters is **no column is
    narrower than its longest word**. A purely proportional split hands a column
    of prose so much of the measure that a neighbouring "Briars Hollow" gets
    force-broken mid-word, which reads as a bug in the book. So each column
    starts at its longest word and the slack is shared out in proportion to how
    much more each column could use.
    """
    cols = len(measured[0])
    raw = (attrs.get('widths', '') or '').strip()
    if raw:
        try:
            shares = [max(0.0, float(v)) for v in re.split(r'[,\s]+', raw) if v]
        except ValueError:
            shares = []
        if shares and all(math.isfinite(v) for v in shares):
            shares = (shares + [shares[-1]] * cols)[:cols]
            # scaled to the largest first: `1e308,1e308` sums to inf
            # (bug hunt 45.8)
            top = max(shares)
            shares = [v / top for v in shares] if top > 0 else shares
        if shares and sum(shares) > 0 and all(math.isfinite(v) for v in shares):
            return _floor_widths([target_w * s / sum(shares) for s in shares],
                                 target_w, pad + size)

    nat, minw = [], []
    for c in range(cols):
        col = [_as_runs(row[c]) for row in measured]
        nat.append(max((sum(stringWidth(t, f, size) for t, f in runs) for runs in col),
                       default=0.0) + pad)
        # +1pt: ReportLab's own wrap is not bit-identical to stringWidth, and a
        # column exactly as wide as its longest word still breaks it
        minw.append(max((w for runs in col for w in _word_widths(runs, size)), default=0.0)
                    + pad + 1.0)

    total_nat = sum(nat) or 1.0
    # everything fits unwrapped (or nothing can): share the measure out by need
    if total_nat <= target_w or sum(minw) >= target_w:
        return _floor_widths([target_w * n / total_nat for n in nat], target_w, pad + size)

    slack = target_w - sum(minw)
    extra = [max(0.0, nat[c] - minw[c]) for c in range(cols)]
    total_extra = sum(extra) or 1.0
    return [minw[c] + slack * extra[c] / total_extra for c in range(cols)]


def _render_table_block(block_paras, attrs, preset, fonts, st, avail_w, hyph=None):
    """Flowables for `~~~ table` — one row per line, cells split on `|`.

    The first row is a header unless `header="no"`; it repeats at the top of
    every continuation page, which is the whole reason a table gets a real
    `Table` flowable rather than a formatted paragraph. Column alignment comes
    from `align="left,right,…"`; the caption sits *above* the table, which is
    the book convention (figure captions sit below).
    """
    tm     = preset.get('table', {})
    size   = tm.get('font_size', 0) or (st['body'].fontSize - 1.0)
    lead   = size * tm.get('line_leading', 1.3)
    space  = tm.get('space_around', 12.0)
    padx   = tm.get('cell_pad_x', 5.0)
    pady   = tm.get('cell_pad_y', 3.0)
    rules  = tm.get('rules', 'header')
    rule_w = tm.get('rule_width', 0.5)

    rows = _table_rows(block_paras)
    if not rows:
        return []
    cols = len(rows[0])

    nhead = _ms_table_header_rows(attrs, len(rows))
    header = nhead > 0

    # per-column alignment; a short list repeats its last entry
    aligns = [a.strip().lower() for a in (attrs.get('align', '') or '').split(',') if a.strip()]
    if aligns:
        aligns = (aligns + [aligns[-1]] * cols)[:cols]
    else:
        aligns = ['left'] * cols

    hstyle_name = tm.get('header_style', 'bold')
    hfont = (fonts.get('bold', fonts['regular']) if hstyle_name == 'bold'
             else fonts.get('italic', fonts['regular']) if hstyle_name == 'italic'
             else fonts['regular'])

    # the grid exactly as it will be set — text and face per cell — so the width
    # measurement and the render can't disagree
    def cell_text(text, is_head):
        if is_head and hstyle_name == 'smallcaps':
            return _caps_keep_notes(text, keep_links=True)
        return text

    # each cell as runs of (text, face): a **bold** word in a body cell is
    # set in the bold file, and measured in the regular one it split across
    # two lines in a column that had room for it
    measured = [[_markup_runs(cell_text(t, r < nhead), fonts,
                              bold=r < nhead and hstyle_name == 'bold',
                              italic=r < nhead and hstyle_name == 'italic')
                 for t in row]
                for r, row in enumerate(rows)]

    target_w = avail_w * max(0.2, min(1.0, tm.get('width', 1.0)))
    widths = _table_widths(measured, attrs, target_w, size, padx * 2)

    def cell_style(col, is_head):
        return ParagraphStyle(
            f'tcell{col}{int(is_head)}', parent=st['body'],
            fontName=hfont if is_head else fonts['regular'],
            fontSize=size, leading=lead,
            alignment=_ALIGN_MAP.get(aligns[col], TA_LEFT),
            firstLineIndent=0, leftIndent=0, rightIndent=0,
            spaceBefore=0, spaceAfter=0,
        )

    data = []
    for r, row in enumerate(rows):
        is_head = r < nhead
        line = []
        for c, text in enumerate(row):
            body = cell_text(text, is_head)
            if hyph and not is_head:
                body = _hyphenate_markup(body, hyph)
            cls = _HeadCell if is_head and '<onDraw name="_ts_' in body else Paragraph
            line.append(cls(body, cell_style(c, is_head)))
        data.append(line)

    tbl = _TallRowTable(data, colWidths=widths, repeatRows=nhead,
                hAlign=tm.get('align', 'CENTER').upper())
    style = [
        ('VALIGN',        (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING',   (0, 0), (-1, -1), padx),
        ('RIGHTPADDING',  (0, 0), (-1, -1), padx),
        ('TOPPADDING',    (0, 0), (-1, -1), pady),
        ('BOTTOMPADDING', (0, 0), (-1, -1), pady),
    ]
    ink = _colors.black
    if rules == 'all':
        style.append(('GRID', (0, 0), (-1, -1), rule_w, ink))
    elif rules == 'horizontal':
        style.append(('LINEBELOW', (0, 0), (-1, -2), rule_w, ink))
        style.append(('LINEABOVE', (0, 0), (-1, 0), rule_w, ink))
        style.append(('LINEBELOW', (0, -1), (-1, -1), rule_w, ink))
    elif rules != 'none':                       # 'header' — the book default
        style.append(('LINEABOVE', (0, 0), (-1, 0), rule_w * 1.6, ink))
        if header:
            style.append(('LINEBELOW', (0, nhead - 1), (-1, nhead - 1), rule_w, ink))
        style.append(('LINEBELOW', (0, -1), (-1, -1), rule_w * 1.6, ink))
    tbl.setStyle(TableStyle(style))

    out = [Spacer(1, space)]
    caption = (attrs.get('caption', '') or '').strip()
    if caption:
        csize = tm.get('caption_size', 0) or size
        cfont = (fonts.get('italic', fonts['regular'])
                 if tm.get('caption_style', 'italic') == 'italic'
                 else fonts.get('bold', fonts['regular'])
                 if tm.get('caption_style', 'italic') == 'bold' else fonts['regular'])
        cap_style = ParagraphStyle(
            'tabcaption', parent=st['body'], fontName=cfont, fontSize=csize,
            leading=csize * 1.3, firstLineIndent=0,
            alignment=_ALIGN_MAP.get(tm.get('caption_align', 'center'), TA_CENTER),
            spaceBefore=0, spaceAfter=tm.get('caption_gap', 5.0),
        )
        # read at parse time, so its notes, anchors and page references were
        # set with the chapter's (39.3)
        cap = Paragraph(attrs['_caption'] if attrs.get('_caption')
                        else _ms_inline(caption, False), cap_style)
        # keep the caption with the table's first rows; never KeepTogether the
        # whole table (keepWithNext does), which must be free to split
        cap._ts_heads = True
        out += [_CaptionRoom(cap, tbl), cap]
    out += [tbl, Spacer(1, space)]
    return out


# ---------------------------------------------------------------- game blocks
# `~~~ readaloud`, `~~~ sidebar` and `~~~ statblock` (ROADMAP #74). Each is a
# one-column `Table`, one row per paragraph or line, so a long one splits across
# pages like any table; none is ever wrapped in KeepTogether (the doc_block box
# rule). `splitInRow` lets a single row taller than the frame split too, rather
# than abort the build.
#
# Every colour has a print-safe twin (`print_fill` beside `fill`): the screen
# value is for the colour screen PDF still to come (#74 Phase 3), so every build
# today uses the print value, and a black-and-white interior is safe.

# The three sections' defaults, deliberately plain (a light box, black rules)
# so a style written before them gets a sensible look without editing; app.py's
# DEFAULTS uses these. A style's own section is laid over them key by key.
GAME_BLOCK_DEFAULTS = {
    'readaloud': {
        'font_size': 0, 'line_leading': 1.35, 'style': 'italic',
        'title_style': 'smallcaps',
        'fill': '#efe6d2', 'print_fill': '#eeeeee',
        'rule': 'left', 'rule_width': 3.0,
        'rule_color': '#7a5c2e', 'print_rule_color': '#555555',
        'pad_x': 8.0, 'pad_y': 6.0, 'para_gap': 4.0, 'space_around': 12.0,
    },
    'sidebar': {
        'font_size': 0, 'line_leading': 1.3, 'style': 'regular',
        'fill': '#e4ece4', 'print_fill': '#f0f0f0',
        'border_width': 0.75, 'border_color': '#3e5a46', 'print_border_color': '#000000',
        'title_size': 0, 'title_style': 'bold', 'title_caps': True,
        'title_fill': '#3e5a46', 'print_title_fill': '',
        'title_color': '#ffffff', 'print_title_color': '#000000',
        'pad_x': 8.0, 'pad_y': 6.0, 'para_gap': 4.0, 'space_around': 12.0,
    },
    'statblock': {
        'font_size': 0, 'line_leading': 1.25,
        'fill': '#f6efdc', 'print_fill': '',
        'name_size': 0, 'name_style': 'bold', 'name_caps': True,
        'name_color': '#7a1f12', 'print_name_color': '#000000',
        'meta_style': 'italic',
        'rule': 'tapered', 'rule_width': 1.5,
        'rule_color': '#9c2b17', 'print_rule_color': '#000000',
        'field_label_style': 'bold',
        'scores': 'row', 'score_label_style': 'bold',
        'section_style': 'smallcaps', 'section_size': 0, 'section_rule': True,
        'entry_name_style': 'bolditalic', 'entry_indent': 0.0, 'entry_gap': 3.0,
        'pad_x': 6.0, 'pad_y': 5.0, 'space_around': 12.0,
        'border': 'top-bottom', 'border_width': 2.0,
    },
}


def _gb_section(preset, key):
    sec = {**GAME_BLOCK_DEFAULTS[key], **(preset.get(key) or {})}
    if preset.get('_screen'):              # a screen build: the screen colours
        sec = {k: v for k, v in sec.items() if not k.startswith('print_')}
    return sec


def _gb_color(sec, key):
    """The colour a build uses for `key`: the print value, else the plain one.
    '' (none) -> None."""
    v = sec.get('print_' + key, sec.get(key, ''))
    return _fixed(_hex(v)) if v else None


def _gb_font(fonts, style):
    if style in ('bold', 'bolditalic', 'smallcaps'):
        return fonts.get('bold', fonts['regular'])
    if style == 'italic':
        return fonts.get('italic', fonts['regular'])
    return fonts['regular']


def _upper_text(text, font=None):
    """Capitals for small caps, as `str.upper` makes them, but a `ß` becomes the
    capital `ẞ` where the face has one (`Maße` and `Masse` stayed two words),
    and an entity (`&amp;`) is put back as it was."""
    cmap = _face_cmap(font) if font else None
    if cmap and 0x1E9E in cmap:
        text = text.replace('ß', 'ẞ')
    out = _up(text)
    return re.sub(r'&([A-Z]+|#X?[0-9A-F]+);', lambda m: '&' + m.group(1).lower() + ';', out)


def _caps_markup(text):
    """Upper-case the text between tags, leaving the markup itself alone (an
    entity like `&amp;` is upper-cased too, so it is put back)."""
    out = re.sub(r'(^|>)([^<]+)', lambda m: m.group(1) + _up(m.group(2)), text)
    return re.sub(r'&([A-Z]+|#X?[0-9A-F]+);', lambda m: '&' + m.group(1).lower() + ';', out)


def _gb_caps(text, style):
    """Small caps as the engine sets them elsewhere: capitals, a size smaller."""
    return _caps_markup(text) if style == 'smallcaps' else text


def _luminance(c):
    """WCAG relative luminance of a colour."""
    def lin(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c.red) + 0.7152 * lin(c.green) + 0.0722 * lin(c.blue)


def contrast(a, b):
    """WCAG contrast ratio of two colours, 1 to 21."""
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _ink_on(preset, fill):
    """The text colour for a game block with its own `fill`, on a screen build.

    Block text is the palette's text colour, which on a dark page is light: on
    a light fill it would vanish. So when that pair falls under 4.5:1, the text
    takes whichever of the page colour, black and white reads best on the fill.
    None leaves the text as it is (a print build, no fill, or a good pair)."""
    theme = preset.get('_screen')
    if not theme or fill is None or contrast(theme['text'], fill) >= 4.5:
        return None
    return max((theme['page'], _fixed(_colors.black), _fixed(_colors.white)),
               key=lambda c: contrast(c, fill))


def _is_light(color):
    return (0.299 * color.red + 0.587 * color.green + 0.114 * color.blue) > 0.8


class TaperedRule(Flowable):
    """The stat block rule: thick in the middle, tapering to a point at each end.
    A vector, so it is crisp at any size and needs no image."""
    def __init__(self, color, thickness=1.5, shape='tapered'):
        super().__init__()
        self.color, self.thickness, self.shape = color, thickness, shape

    def wrap(self, w, h):
        self.width = w
        self.height = self.thickness + 3
        return (w, self.height)

    def draw(self):
        c = self.canv
        y = self.height / 2.0
        c.saveState()
        if self.shape == 'tapered':
            c.setFillColor(self.color)
            p = c.beginPath()
            p.moveTo(0, y)
            p.lineTo(self.width / 2.0, y + self.thickness / 2.0)
            p.lineTo(self.width, y)
            p.lineTo(self.width / 2.0, y - self.thickness / 2.0)
            p.close()
            c.drawPath(p, stroke=0, fill=1)
        else:
            c.setStrokeColor(self.color)
            c.setLineWidth(max(0.25, self.thickness / 2.0))
            c.line(0, y, self.width, y)
        c.restoreState()


class _GbTable(Table):
    """A boxed block's table whose heading rows stay with what they head: a
    split that would leave one of `_ts_keep`'s rows last on its page or in its
    column is made above that row instead (a sidebar's title bar, a stat
    block's name and its section headings)."""
    _ts_keep = frozenset()

    def split(self, availWidth, availHeight):
        parts = Table.split(self, availWidth, availHeight)
        keep = self._ts_keep
        if len(parts) != 2 or not keep:
            return parts
        n0, total = len(parts[0]._cellvalues), len(self._cellvalues)
        clean = n0 + len(parts[1]._cellvalues) == total     # between two rows
        shift = n0 if clean else n0 - 1
        if clean and (n0 - 1) in keep:
            k = n0 - 1
            while k and (k - 1) in keep:
                k -= 1
            if k == 0:
                # nothing but headings would stay. First, split inside the row
                # after them, so the title keeps the first lines of its text:
                # ReportLab tries the split between rows first, and with room
                # to spare a long first paragraph left the title alone at the
                # foot of a column over a blank space.
                inrow = self._splitRows(availHeight, doInRowSplit=1)
                if len(inrow) == 2 and len(inrow[0]._cellvalues) > n0:
                    parts = inrow
                    n0 = len(parts[0]._cellvalues)
                    clean = n0 + len(parts[1]._cellvalues) == total
                    shift = n0 if clean else n0 - 1
                # Otherwise the block goes over whole. On a fresh page
                # (anything this tall) the split stands, so a block can never
                # be refused for good.
                elif availHeight < 2 * inch:
                    return []
            else:
                again = Table.split(self, availWidth,
                                    sum(self._rowHeights[:k]) + 0.01)
                if len(again) == 2 and len(again[0]._cellvalues) == k:
                    parts, shift = again, k
        parts[1]._ts_keep = frozenset(i - shift for i in keep if i >= shift)
        return parts


def _gb_box(rows, avail_w, pad_x, pad_y, fill, border, border_w, border_c, extra=(),
            keep=()):
    """Rows -> one splittable single-column Table. A row is a flowable, or
    (flowable, space before it): a cell ignores its paragraph's own spacing,
    so the gaps between rows are the cells' padding. `keep`: the rows that
    head the row after them and never end a page or column."""
    rows = [r if isinstance(r, tuple) else (r, 0) for r in rows]
    t = _GbTable([[r] for r, _ in rows], colWidths=[avail_w], splitInRow=1)
    t._ts_keep = frozenset(keep)
    style = [
        ('VALIGN',        (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING',   (0, 0), (-1, -1), pad_x),
        ('RIGHTPADDING',  (0, 0), (-1, -1), pad_x),
        ('TOPPADDING',    (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]
    for i, (_, before) in enumerate(rows):
        if i and before:
            style.append(('TOPPADDING', (0, i), (-1, i), before))
    style += [('TOPPADDING',    (0, 0), (-1, 0), pad_y),
              ('BOTTOMPADDING', (0, -1), (-1, -1), pad_y)]
    if fill is not None:
        style.append(('BACKGROUND', (0, 0), (-1, -1), fill))
    if border_c is not None and border_w > 0:
        if border == 'box':
            style.append(('BOX', (0, 0), (-1, -1), border_w, border_c))
        elif border == 'top-bottom':
            style.append(('LINEABOVE', (0, 0), (-1, 0), border_w, border_c))
            style.append(('LINEBELOW', (0, -1), (-1, -1), border_w, border_c))
        elif border == 'left':
            style.append(('LINEBEFORE', (0, 0), (0, -1), border_w, border_c))
        elif border == 'right':
            style.append(('LINEAFTER', (0, 0), (0, -1), border_w, border_c))
    style.extend(extra)
    t.setStyle(TableStyle(style))
    return t


def _gb_paras(block_paras, style, gap, hyph):
    """A row per block paragraph, `gap` before each."""
    return [(Paragraph(_hyphenate_markup(text, hyph) if hyph else text, style), gap)
            for _, text in block_paras]


def _render_readaloud_block(block_paras, attrs, preset, fonts, st, avail_w, hyph=None):
    """`~~~ readaloud title="…"` — boxed text to read aloud to the players."""
    ra    = _gb_section(preset, 'readaloud')
    size  = ra.get('font_size', 0) or st['body'].fontSize
    lead  = size * ra.get('line_leading', 1.35)
    space = ra.get('space_around', 12.0)
    gap   = ra.get('para_gap', 4.0)
    body_style = ParagraphStyle(
        'readaloud', parent=st['body'], fontName=_gb_font(fonts, ra.get('style', 'italic')),
        fontSize=size, leading=lead, firstLineIndent=0, leftIndent=0, rightIndent=0,
        spaceBefore=0, spaceAfter=0)
    body_style.textColor = _ink_on(preset, _gb_color(ra, 'fill')) or body_style.textColor
    rows = []
    title = (attrs.get('title', '') or '').strip()
    if title:
        tstyle = ra.get('title_style', 'smallcaps')
        tsize = size - (1 if tstyle == 'smallcaps' else 0)
        ts = ParagraphStyle('readaloudtitle', parent=body_style,
                            fontName=_gb_font(fonts, tstyle), fontSize=tsize,
                            leading=tsize * 1.3)
        rows.append(Paragraph(_gb_caps(_ms_inline(title, False), tstyle), ts))
    rows += _gb_paras(block_paras, body_style, gap, hyph)
    if not rows:
        rows.append(Spacer(1, lead))      # an empty box still shows where it goes
    tbl = _gb_box(rows, avail_w, ra.get('pad_x', 8.0), ra.get('pad_y', 6.0),
                  _gb_color(ra, 'fill'), ra.get('rule', 'left'),
                  ra.get('rule_width', 3.0), _gb_color(ra, 'rule_color'),
                  keep=(0,) if title else ())
    return [Spacer(1, space), tbl, Spacer(1, space)]


def _render_sidebar_block(block_paras, attrs, preset, fonts, st, avail_w, hyph=None):
    """`~~~ sidebar title="…"` — a callout box with a title bar.

    `style="note"` is the light form: the title as a label and the text after
    it, beside a thin rule, with no box (an adventure's "Pacing" notes)."""
    sb    = _gb_section(preset, 'sidebar')
    size  = sb.get('font_size', 0) or st['body'].fontSize
    lead  = size * sb.get('line_leading', 1.3)
    space = sb.get('space_around', 12.0)
    gap   = sb.get('para_gap', 4.0)
    pad_x = sb.get('pad_x', 8.0)
    pad_y = sb.get('pad_y', 6.0)
    note  = (attrs.get('style', '') or '').strip().lower() == 'note'
    body_style = ParagraphStyle(
        'sidebar', parent=st['body'], fontName=_gb_font(fonts, sb.get('style', 'regular')),
        fontSize=size, leading=lead, firstLineIndent=0, leftIndent=0, rightIndent=0,
        spaceBefore=0, spaceAfter=0)
    if not note:                          # a note has no box: its text is on the page
        body_style.textColor = (_ink_on(preset, _gb_color(sb, 'fill'))
                                or body_style.textColor)
    border_c = _gb_color(sb, 'border_color')
    title_fill = None if note else _gb_color(sb, 'title_fill')
    title_color = _gb_color(sb, 'title_color')
    if title_fill is None and title_color is not None and _is_light(title_color):
        title_color = None                # white on no bar would vanish

    rows = []
    title = (attrs.get('title', '') or '').strip()
    if title:
        text = _ms_inline(title, False)
        if sb.get('title_caps', True):
            text = _caps_markup(text)
        tsize = sb.get('title_size', 0) or size
        rows.append(Paragraph(text, ParagraphStyle(
            'sidebartitle', parent=body_style,
            fontName=_gb_font(fonts, sb.get('title_style', 'bold')),
            fontSize=tsize, leading=tsize * 1.25,
            textColor=title_color or body_style.textColor)))
    titled = bool(rows)
    rows += _gb_paras(block_paras, body_style, gap, hyph)

    if note:
        if not rows:
            return []
        if titled and len(rows) > 1:
            rows[1] = (rows[1][0], 2)
        tbl = _gb_box(rows, avail_w, pad_x, 2.0, None, 'left',
                      max(0.5, sb.get('border_width', 0.75)), border_c,
                      keep=(0,) if titled else ())
        return [Spacer(1, space), tbl, Spacer(1, space)]

    if not rows:
        rows.append(Spacer(1, lead))
    extra = []
    if titled:
        extra = [('TOPPADDING', (0, 0), (-1, 0), pad_y * 0.6),
                 ('BOTTOMPADDING', (0, 0), (-1, 0), pad_y * 0.6)]
        if len(rows) > 1:
            rows[1] = (rows[1][0], pad_y)
        if title_fill is not None:
            extra.append(('BACKGROUND', (0, 0), (-1, 0), title_fill))
    tbl = _gb_box(rows, avail_w, pad_x, pad_y, _gb_color(sb, 'fill'), 'box',
                  sb.get('border_width', 0.75), border_c, extra,
                  keep=(0,) if titled else ())
    return [Spacer(1, space), tbl, Spacer(1, space)]


def _render_statblock_block(block_paras, attrs, preset, fonts, st, avail_w, hyph=None):
    """`~~~ statblock` — a game stat block, read by statblock.py into one model
    (whatever format it was written in) and printed in the style's one look:
    the name (with its count and challenge), the meta line, a rule, the fields
    with the score row where it was written, then each section."""
    model = attrs.get('_statblock') or {}
    sm    = _gb_section(preset, 'statblock')
    size  = sm.get('font_size', 0) or st['body'].fontSize
    lead  = size * sm.get('line_leading', 1.25)
    # small caps are set a size smaller, but never under a Large Print
    # edition's floor (bug hunt 30.8)
    small = max(size - 1, getattr(_FLOOR, 'size', 0) or 0)
    space = sm.get('space_around', 12.0)
    pad_x = sm.get('pad_x', 6.0)
    pad_y = sm.get('pad_y', 5.0)
    gap   = sm.get('entry_gap', 3.0)
    inner_w = avail_w - 2 * pad_x
    rule_c = _gb_color(sm, 'rule_color') or _colors.black
    rule_shape = sm.get('rule', 'tapered')
    rule_w = sm.get('rule_width', 1.5)
    bold = fonts.get('bold', fonts['regular'])

    base = ParagraphStyle(
        'statblock', parent=st['body'], fontName=fonts['regular'], fontSize=size,
        leading=lead, firstLineIndent=0, leftIndent=0, rightIndent=0,
        alignment=TA_LEFT, spaceBefore=0, spaceAfter=0)
    base.textColor = _ink_on(preset, _gb_color(sm, 'fill')) or base.textColor

    def rule():
        return (TaperedRule(rule_c, rule_w, rule_shape) if rule_shape != 'none'
                else Spacer(1, 3))

    rows = []
    name = model.get('name', '')
    count = (attrs.get('count', '') or '').strip()
    cr = (attrs.get('cr', '') or '').strip()
    nsize = sm.get('name_size', 0) or size + 3
    ncolor = _gb_color(sm, 'name_color') or base.textColor
    if name or count or cr:
        text = _caps_markup(name) if sm.get('name_caps', True) else name
        if isinstance(attrs.get('_ix'), int):  # in the index (not a writer's own `_ix`)
            text = _index_tag(attrs['_ix']) + text
        if count:
            text += (f' <font name="{fonts["regular"]}">&#215;&#160;'
                     f'{_ms_inline(count, False)}</font>')
        head = Paragraph(text, ParagraphStyle(
            'sbname', parent=base, fontName=_gb_font(fonts, sm.get('name_style', 'bold')),
            fontSize=nsize, leading=nsize * 1.2, textColor=ncolor))
        if cr:
            cr_text = 'CR ' + _ms_inline(cr, False)
            cr_w = min(inner_w * 0.45, stringWidth(_plain(cr_text), bold, size) + 4)
            crp = Paragraph(cr_text, ParagraphStyle(
                'sbcr', parent=base, alignment=TA_RIGHT, fontName=bold,
                leading=nsize * 1.2))
            head = Table([[head, crp]], colWidths=[inner_w - cr_w, cr_w])
            head.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
                                      ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                      ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                                      ('TOPPADDING', (0, 0), (-1, -1), 0),
                                      ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
        rows.append(head)
    meta = model.get('meta', '')
    if meta:
        rows.append(Paragraph(meta, ParagraphStyle(
            'sbmeta', parent=base, fontName=_gb_font(fonts, sm.get('meta_style', 'italic')))))

    fields = model.get('fields', [])
    scores = model.get('scores', [])
    at = min(model.get('scores_at', 0), len(fields)) if scores else len(fields)
    flabel = sm.get('field_label_style', 'bold')
    lab_open, lab_close = {'bold': ('<b>', '</b>'), 'bolditalic': ('<b><i>', '</i></b>'),
                           'italic': ('<i>', '</i>'),
                           # small caps as elsewhere: capitals, a size smaller
                           'smallcaps': (f'<b><font size="{small:g}">', '</font></b>'),
                           }.get(flabel, ('', ''))
    field_style = ParagraphStyle('sbfield', parent=base, leftIndent=size,
                                 firstLineIndent=-size)

    def field_rows(fs):
        out = []
        for f in fs:
            body = f['value']
            if hyph and body:
                body = _hyphenate_markup(body, hyph)
            out.append(Paragraph(f"{lab_open}{_gb_caps(f['label'], flabel)}{lab_close}"
                                 + (f' {body}' if body else ''), field_style))
        return out

    keep = set(range(len(rows)))          # the name and its meta line
    if rows and (fields or scores):
        keep.add(len(rows))
        rows.append(rule())
    rows += field_rows(fields[:at])
    if scores:
        if at:
            rows.append(rule())
        rows.append(_statblock_scores(scores, sm, fonts, base, inner_w, size))
        if fields[at:]:
            rows.append(rule())
        rows += field_rows(fields[at:])

    sstyle = sm.get('section_style', 'smallcaps')
    ssize = sm.get('section_size', 0) or size + 1
    sec_style = ParagraphStyle('sbsection', parent=base, fontName=_gb_font(fonts, sstyle),
                               fontSize=ssize, leading=ssize * 1.3, textColor=ncolor)
    estyle = sm.get('entry_name_style', 'bolditalic')
    eo, ec = {'bolditalic': ('<b><i>', '</i></b>'), 'bold': ('<b>', '</b>'),
              'italic': ('<i>', '</i>'),
              'smallcaps': (f'<b><font size="{small:g}">', '</font></b>'),
              }.get(estyle, ('', ''))
    ent_style = ParagraphStyle('sbentry', parent=base,
                               leftIndent=sm.get('entry_indent', 0.0) * inch)
    for k, sec in enumerate(model.get('sections', [])):
        if k == 0 and rows and (fields or scores):
            rows.append(rule())           # the end of the head
        if sec['name']:
            keep.add(len(rows))
            rows.append((Paragraph(_gb_caps(sec['name'], sstyle), sec_style),
                         gap * 2 if k or not (fields or scores) else 0))
            if sm.get('section_rule', True):
                keep.add(len(rows))
                rows.append(HRule(color=rule_c, thickness=0.5))
        elif k and rows:
            rows.append(rule())           # a bare `---`
        for e in sec['entries']:
            body = e['text']
            if hyph and body:
                body = _hyphenate_markup(body, hyph)
            lead_in = f"{eo}{_gb_caps(e['name'], estyle)}{ec}" if e['name'] else ''
            rows.append((Paragraph(lead_in + (' ' if lead_in and body else '') + body,
                                   ent_style), gap))
    if not rows:
        return []
    tbl = _gb_box(rows, avail_w, pad_x, pad_y, _gb_color(sm, 'fill'),
                  sm.get('border', 'top-bottom'), sm.get('border_width', 2.0), rule_c,
                  keep={i for i in keep if i < len(rows) - 1})
    return [Spacer(1, space), tbl, Spacer(1, space)]


def _statblock_scores(scores, sm, fonts, base, inner_w, size):
    """The score row as a small table. 'row': one row of NAME over score (mod);
    'grid': two rows of three (for narrow columns); 'table-2024': the 2024
    books' columns, score, modifier and save, three abilities to a row. Saves
    are facts, so a block that gives them always prints them that way."""
    how = sm.get('scores', 'row')
    if any(c.get('save') for c in scores):
        how = 'table-2024'
    cs = ParagraphStyle('sbscore', parent=base, alignment=TA_CENTER)
    ls = ParagraphStyle('sbscorelabel', parent=cs,
                        fontName=_gb_font(fonts, sm.get('score_label_style', 'bold')))
    data = []
    widths = None
    if how == 'table-2024':
        hsize = max(5.0, size - 2.5)
        hs = ParagraphStyle('sbscorehead', parent=cs, fontSize=hsize, leading=hsize * 1.2)
        # each ability is four columns sized to what they hold, so no heading or
        # name wraps; three abilities to a row, fewer when the measure is narrow
        pad = 4.0
        need = [max(stringWidth(_plain(c['name']), ls.fontName, size) for c in scores) + pad,
                max(stringWidth(_plain(c['score']), cs.fontName, size) for c in scores) + pad,
                max(stringWidth('MOD', cs.fontName, hsize),
                    max(stringWidth(_plain(c.get('mod', '')), cs.fontName, size)
                        for c in scores)) + pad,
                max(stringWidth('SAVE', cs.fontName, hsize),
                    max(stringWidth(_plain(c.get('save', '')), cs.fontName, size)
                        for c in scores)) + pad]
        per = 3
        while per > 1 and sum(need) * per > inner_w:
            per -= 1
        slack = max(0.0, inner_w - sum(need) * per) / (4 * per)
        widths = [w + slack for w in need] * per
        for start in range(0, len(scores), per):
            group = scores[start:start + per]
            data.append(sum(([Paragraph('', hs), Paragraph('', hs),
                              Paragraph('MOD', hs), Paragraph('SAVE', hs)]
                             for _ in group), []))
            data.append(sum(([Paragraph(c['name'], ls), Paragraph(c['score'], cs),
                              Paragraph(c.get('mod', ''), cs),
                              Paragraph(c.get('save', ''), cs)] for c in group), []))
    else:
        per = 3 if how == 'grid' else len(scores)
        for start in range(0, len(scores), per):
            group = scores[start:start + per]
            data.append([Paragraph(c['name'], ls) for c in group])
            data.append([Paragraph(f"{c['score']} ({c['mod']})" if c.get('mod')
                                   else c['score'], cs) for c in group])
    cols = max(len(r) for r in data)
    for r in data:
        r += [Paragraph('', cs)] * (cols - len(r))
    t = Table(data, colWidths=(widths or [inner_w / cols] * cols)[:cols])
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                           ('LEFTPADDING', (0, 0), (-1, -1), 1),
                           ('RIGHTPADDING', (0, 0), (-1, -1), 1),
                           ('TOPPADDING', (0, 0), (-1, -1), 0.5),
                           ('BOTTOMPADDING', (0, 0), (-1, -1), 0.5)]))
    return t


def _render_doc_block(block_paras, preset, fonts, st, avail_w, hyph=None, block_meta=None):
    """Return flowables for one ~~~ … ~~~ document block."""
    meta  = block_meta or {}
    btype = meta.get('_type', '')
    if btype:
        attrs          = {k: v for k, v in meta.items() if k != '_type'}
        if btype == 'poem':
            return _render_poem_block(block_paras, attrs, preset, fonts, st, avail_w)
        if btype == 'figure':
            return _render_figure_block(block_paras, attrs, preset, fonts, st, avail_w)
        if btype == 'page':
            return _render_page_block(attrs, preset)
        if btype == 'list':
            return _render_list_block(block_paras, attrs, preset, fonts, st, avail_w, hyph)
        if btype == 'quote':
            return _render_quote_block(block_paras, attrs, preset, fonts, st, avail_w, hyph)
        if btype == 'table':
            return _render_table_block(block_paras, attrs, preset, fonts, st, avail_w, hyph)
        if btype in ('center', 'centre', 'right', 'left'):
            return _render_align_block(block_paras, btype, preset, fonts, st, avail_w, hyph)
        if btype == 'readaloud':
            return _render_readaloud_block(block_paras, attrs, preset, fonts, st, avail_w, hyph)
        if btype == 'sidebar':
            return _render_sidebar_block(block_paras, attrs, preset, fonts, st, avail_w, hyph)
        if btype == 'statblock':
            return _render_statblock_block(block_paras, attrs, preset, fonts, st, avail_w, hyph)
        db             = preset.get('document_block', {})
        header_size    = db.get('header_size', 9.5)
        dateline_style = db.get('dateline_style', 'italic')
        dispatch = {
            'letter':    _render_letter_block,
            'journal':   _render_journal_block,
            'telegram':  _render_telegram_block,
            'newspaper': _render_newspaper_block,
            'redacted':  _render_redacted_block,
        }
        fn = dispatch.get(btype)
        if fn:
            return fn(block_paras, attrs, db, fonts, st, avail_w, hyph,
                      header_size, dateline_style)

    db     = preset.get('document_block', {})
    frame  = db.get('frame', 'ruled')
    indent = db.get('indent', 0.25) * inch
    size   = db.get('font_size', 0) or st['body'].fontSize
    lead   = size * 1.45
    fi     = db.get('first_indent', 0.0) * inch
    space  = db.get('space_around', 12.0)

    db_style = ParagraphStyle(
        'dbpara', parent=st['body'],
        fontName=fonts['regular'],
        fontSize=size, leading=lead,
        firstLineIndent=fi,
        leftIndent=indent, rightIndent=indent,
        spaceBefore=0, spaceAfter=2,
    )
    # first paragraph of the block never has first-line indent (no indent on opening line of a letter)
    db_first = ParagraphStyle('dbfirst', parent=db_style, firstLineIndent=0)

    out = [Spacer(1, space)]

    if frame in ('ruled', 'box'):
        out += [HRule(), Spacer(1, 5)]

    if frame == 'box':
        col_w = avail_w - 2 * indent
        rows  = [[Paragraph(_hyphenate_markup(text, hyph) if hyph else text,
                             db_first if i == 0 else db_style)]
                 for i, (_, text) in enumerate(block_paras)]
        t = Table(rows, colWidths=[col_w])
        t.setStyle(TableStyle([
            ('BOX',          (0, 0), (-1, -1), 0.5,  _colors.Color(.55, .55, .55)),
            ('BACKGROUND',   (0, 0), (-1, -1),       _colors.Color(.97, .96, .94)),
            ('LEFTPADDING',  (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ('TOPPADDING',   (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING',(0, 0), (-1, -1), 3),
        ]))
        out.append(t)
    else:
        for i, (_, text) in enumerate(block_paras):
            t = _hyphenate_markup(text, hyph) if hyph else text
            out.append(Paragraph(t, db_first if i == 0 else db_style))

    if frame in ('ruled', 'box'):
        out += [Spacer(1, 5), HRule()]

    out.append(Spacer(1, space))
    return out


def _note_anchor(ch_idx, n):
    # a name no `{#name}` can spell (those start with a letter or digit): an
    # author's `{#note-1-1}` was taken over by the Notes page's entry, and a
    # link to it jumped there (bug hunt 39.7)
    return f'_ts-note-{ch_idx}-{n}'


def _note_text_markers(text, ch_idx, size, link):
    """Draw a reference *inside* a note ("See also [^b].") as its superscript.

    `_apply_note_markers` only walks the body, so a note citing a note would
    reach ReportLab as a bare marker, which it drops without a word. On the
    Notes page it links to the cited entry, which sits on that same page; at the
    foot it doesn't, as the cited note may be on another page or none.
    """
    def one(m):
        mark = f'<super size="{size}">{m.group(1)}</super>'
        return f'<a href="#{_note_anchor(ch_idx, m.group(1))}">{mark}</a>' if link else mark
    # an index marker inside a note is dropped: the index points at the text
    return _NOTE_MARK_RE.sub(one, _ms_strip_index(text))


_FN_SCHEME = 'tsfn://'          # measuring-pass marker; never reaches a real build


FOOTNOTE_DEFAULTS = {'line_leading': 1.25, 'indent': 0.22, 'entry_gap': 2.0}


def _footnote_style(preset, fonts, st):
    em   = preset.get('endnotes', {})
    size = em.get('font_size', 0) or (st['body'].fontSize - 2.0)
    return ParagraphStyle(
        'footnote', parent=st['body'], fontName=fonts['regular'],
        # footnotes set tighter than the Notes page when the style doesn't say;
        # the style editor shows these for a style with notes at the foot (40.10)
        fontSize=size, leading=size * em.get('line_leading', FOOTNOTE_DEFAULTS['line_leading']),
        leftIndent=em.get('indent', FOOTNOTE_DEFAULTS['indent']) * inch,
        firstLineIndent=-em.get('indent', FOOTNOTE_DEFAULTS['indent']) * inch,
        alignment=TA_LEFT, spaceBefore=0,
        spaceAfter=em.get('entry_gap', FOOTNOTE_DEFAULTS['entry_gap']))


def _footnote_flowables(chapters, preset, fonts, st):
    """A Paragraph per note, keyed (chapter index, number) — laid out at the foot."""
    style = _footnote_style(preset, fonts, st)
    mark = round(style.fontSize * preset.get('endnotes', {}).get('marker_scale', 0.62), 2)
    out = {}
    for i, ch in enumerate(chapters, start=1):
        for note in ch.get('notes') or []:
            body = (_note_text_markers(note['text'], i, mark, link=False)
                    or '<i>[no note text]</i>')
            out[(i, note['n'])] = Paragraph(
                f'{note["n"]}.&#160;&#160;{body}', style)
    return out


def _footnote_pages(pdf_path):
    """Read a measuring build back: {(chapter, n): page} from the marker links.

    The reference's *page* is simply the page its link annotation sits on, so no
    destination has to exist — which matters, because in footnote mode there is
    no endnotes page for it to point at. Needs PyMuPDF; the caller falls back to
    endnotes if it isn't installed.
    """
    import fitz
    found = {}
    with fitz.open(pdf_path) as doc:
        found['#pages'] = doc.page_count
        for pno, page in enumerate(doc, start=1):
            for link in page.get_links():
                uri = link.get('uri') or ''
                if not uri.startswith(_FN_SCHEME):
                    continue
                try:
                    ch, n = uri[len(_FN_SCHEME):].split('-')
                    found.setdefault((int(ch), int(n)), pno)
                except ValueError:
                    continue
    return found


def _fit_note(fl, room, avail_w, text_h):
    """Split a note to fit `room` points: (head, tail), (fl, None) or (None, fl).

    The footnote style inherits the body's widow and orphan control, so a split
    never leaves a single line on either side; a note that can't give at least
    that much to this page stays whole for the next one.
    """
    _, h = fl.wrap(avail_w, text_h)
    if h + fl.style.spaceAfter <= room:
        return fl, None
    if room - fl.style.spaceAfter <= 0:
        return None, fl
    parts = fl.split(avail_w, room - fl.style.spaceAfter)
    if len(parts) < 2:
        return None, fl
    return parts[0], parts[1]


def _plan_footnotes(pages, flowables, avail_w, text_h, preset, last_page=None,
                    noteless=None):
    """Turn {note: page} into per-page (reserved height, notes) plans.

    Returns (reserve, assign, unplaced, pieces). The notes on a page fill the
    space up to `foot_max_height` of the text block; the note that would cross
    it is split there, its first lines on its reference's page and the rest
    carried to the top of the next page's notes — a continued footnote, as a
    typesetter sets one, rather than a note pushed whole away from its reference
    or one that swallows the page. Notes stay in number order: once one has run
    on, the notes after it follow it to the next page.

    A note that is split is set as pieces keyed (chapter, n, part), returned in
    `pieces` for the drawing pass; a note that fits keeps its plain (chapter, n)
    key, so a book whose notes all fit is planned exactly as before.
    """
    em = preset.get('endnotes', {})
    cap = text_h * em.get('foot_max_height', 0.4)
    gap = em.get('foot_gap', 10.0)
    rule = em.get('foot_rule', True)

    by_page = {}
    for key, page in pages.items():
        by_page.setdefault(page, []).append(key)
    for page in by_page:
        by_page[page].sort()

    reserve, assign, pieces, spill = {}, {}, {}, []
    # Walk contiguous pages from the first with notes, so a continuation lands on
    # the very next page rather than the next page that has notes of its own.
    # The walk runs one page past the end of today's document on purpose:
    # reserving room pushes body text along, so the next pass usually has the
    # page to hold it. Anything still homeless after that is reported, never
    # dropped quietly.
    stop = (last_page or (max(by_page) if by_page else 0)) + 1
    for page in range(min(by_page) if by_page else 0, stop + 1):
        queue = spill + [(key, flowables[key], 0) for key in by_page.get(page, [])
                         if key in flowables]
        spill = []
        if not queue:
            continue
        if noteless and page in noteless:
            # a blank or designed page draws no notes: they wait for the next
            spill = queue
            continue
        # Where there is no later page to run on to, the notes may take more of
        # the page — but never all of it: the text block has to keep room for a
        # chapter opening's sink, or the whole build fails.
        last = page >= stop - 1
        limit = max(cap, text_h * 0.6) if last else cap
        used, keep = 0.0, []
        for item in queue:
            if spill:                      # something ran on: the rest follow it
                spill.append(item)
                continue
            key, fl, part = item
            head, tail = _fit_note(fl, limit - used, avail_w, text_h)
            if head is None:
                spill.append(item)
                continue
            if part or tail is not None:
                pk = key + (part,)
                pieces[pk] = head
            else:
                pk = key
            _, h = head.wrap(avail_w, text_h)
            used += h + head.style.spaceAfter
            keep.append(pk)
            if tail is not None:
                spill.append((key, tail, part + 1))
        if keep:
            assign[page] = keep
            reserve[page] = min(used + gap + (6 if rule else 0), text_h - 24)
    unplaced = sorted({key for key, _, _ in spill})
    return reserve, assign, unplaced, pieces


def _apply_note_markers(chapters, preset, measure=False):
    """Turn `<note n=… id=…/>` into a linked superscript, per chapter.

    Must happen before anything reaches ReportLab: the neutral marker is not
    valid paragraph markup, so leaving one behind is a build error rather than a
    cosmetic slip. The size is set explicitly — ReportLab's default `<super>`
    keeps the full body size, which next to a real superscript character (what
    the decorative chapter openings fall back to) reads as two different things.
    """
    index = {id(ch): i for i, ch in enumerate(chapters, start=1)}
    em = preset.get('endnotes', {})
    size = round(preset['body']['size'] * em.get('marker_scale', 0.62), 2)
    foot = em.get('placement', 'end') == 'foot'

    def render(text, ch):
        i = index[id(ch)]

        def one(m):
            mark = f'<super size="{size}">{m.group(1)}</super>'
            if measure:
                # A throwaway URI, because the *page its link lands on* is
                # exactly what the measuring pass needs to learn.
                return f'<a href="{_FN_SCHEME}{i}-{m.group(1)}">{mark}</a>'
            if foot:
                # No link: the note is on this very page, and there is no
                # endnotes page for a destination to live on — ReportLab refuses
                # to save a link whose target does not exist.
                return mark
            return f'<a href="#{_note_anchor(i, m.group(1))}">{mark}</a>'

        return _NOTE_MARK_RE.sub(one, text)

    return _ms_map_texts(chapters, render)


def _endnotes_page(chapters, fonts, st, preset):
    """Flowables for the Notes back-matter page, grouped by chapter."""
    em      = preset.get('endnotes', {})
    heading = em.get('heading', 'Notes')
    _numbers = _ms_numbers(chapters)
    size    = em.get('font_size', 0) or (st['body'].fontSize - 1.0)
    lead    = size * em.get('line_leading', 1.35)
    indent  = em.get('indent', 0.3) * inch

    head_style = ParagraphStyle(
        'notegroup', parent=st['body'],
        fontName=fonts.get('bold', fonts['regular']),
        fontSize=size + 0.5, leading=(size + 0.5) * 1.3, firstLineIndent=0,
        spaceBefore=em.get('group_gap', 12.0), spaceAfter=4.0)
    entry_style = ParagraphStyle(
        'noteentry', parent=st['body'], fontName=fonts['regular'],
        fontSize=size, leading=lead,
        leftIndent=indent, firstLineIndent=-indent,     # hanging number
        spaceBefore=0, spaceAfter=em.get('entry_gap', 3.0))

    out = [BlankMarker(), Paragraph(_esc_markup(heading), st['chap_title']),
           Spacer(1, 0.3 * inch)]
    for i, ch in enumerate(chapters, start=1):
        notes = ch.get('notes') or []
        if not notes:
            continue
        if em.get('group_by_chapter', True):
            num = _numbers[i - 1]
            label = ch.get('title') or (
                _num_label(preset['chapter'].get('number_format', 'Chapter {n}'), num)
                if num is not None else f'Chapter {i}')
            out.append(Paragraph(_esc_markup(label), head_style))
        for note in notes:
            body = (_note_text_markers(note['text'], i,
                                       round(size * em.get('marker_scale', 0.62), 2),
                                       link=True)
                    or '<i>[no note text]</i>')
            out.append(Paragraph(
                f'<a name="{_note_anchor(i, note["n"])}"/>{note["n"]}.&#160;&#160;{body}',
                entry_style))
    return out


# ------------------------------------------------------------------ index
# The index (#74 Phase 5a). A chapter's text carries `<index item="…"/>` where
# the writer put `{index: …}`. Each becomes an `<onDraw>` tag with a key: when
# its line is set, ReportLab calls `BookDoc._on_index`, which notes the page.
# The Index page is set from what the pass before found; it is the last thing
# in the book, so adding it moves nothing it points at.

def _index_anchor(key):
    # `_`, as for bookmarks: no `{#…}` can take an index link (bug hunt 42.4)
    return f'_ts-ix-{key}'


def _index_tag(key):
    return f'<onDraw name="_ts_index" label="{key}"/>'


_INDEX_DRAW_RE = re.compile(r'<onDraw name="_ts_index" label="(\d+)"/>')


def _apply_index_markers(chapters, meta):
    """Every index marker as its `<onDraw>` tag: (chapters, marks). See
    `bookindex.assign`."""
    return _bookindex.assign(chapters, meta, _index_tag)


class IndexMark(Flowable):
    """Index markers for text that is set without paragraph markup (a drop
    cap's paragraph): they report from here, just before it."""
    width = height = 0

    def __init__(self, keys):
        super().__init__()
        self.keys = list(keys)

    def wrap(self, w, h): return (0, 0)

    def draw(self):
        doc = getattr(self.canv, '_doctemplate', None)
        if isinstance(doc, BookDoc):
            for key in self.keys:
                doc._on_index(self.canv, 'onDraw', key)


# ------------------------------------------------------------------ page references
# Page references (#74 Phase 5b). Every link target (a chapter, a heading, a
# writer's `{#name}`) is set as `<a name>` for the link to land on, beside an
# `<onDraw>` tag that reports its page to `BookDoc._on_anchor`. A pass sets the
# numbers from what the pass before found; since a number can change a line's
# length, `_build_pdf` sets the book again until they agree.

_REF_PLACEHOLDER = '00'      # a page not known yet: about a number's width


def _anchor_tag(name):
    return f'<a name="{name}"/><onDraw name="_ts_anchor" label="{name}"/>'


_ANCHOR_DRAW_RE = re.compile(r'<onDraw name="_ts_anchor" label="(' + _MS_NAME + r'+)"/>')
_ANCHOR_PAIR_RE = re.compile(r'<a name="' + _MS_NAME + r'+"/><onDraw name="_ts_anchor" label="' + _MS_NAME + r'+"/>')


def _anchors_after_word(markup):
    """Each link target moved to the end of the word it stood in front of.
    As that word's first fragment it was a callback, and ReportLab neither
    hyphenates nor splits such a word: `{#sample}` before a word wider than
    the column ran it past the trim (bug hunt 36.2, as 29.4 was for `_ts_pos`).
    The destination still lands on the word's line."""
    pos = 0
    while True:
        m = _ANCHOR_PAIR_RE.search(markup, pos)
        if not m:
            return markup
        rest = markup[:m.start()] + markup[m.end():]
        markup = _after_first_word(m.group(0), rest, m.start())
        pos = markup.index(m.group(0), m.start()) + len(m.group(0))


class AnchorMark(Flowable):
    """Link targets for text that is set without paragraph markup (a drop
    cap's paragraph): the destination and the page report sit just before it."""
    width = height = 0

    def __init__(self, names):
        super().__init__()
        self.names = list(names)

    def wrap(self, w, h): return (0, 0)

    def draw(self):
        doc = getattr(self.canv, '_doctemplate', None)
        for name in self.names:
            self.canv.bookmarkHorizontal(name, 0, 0)
            if isinstance(doc, BookDoc):
                doc._on_anchor(self.canv, 'onDraw', name)


def _link_pages_on(meta):
    """Whether an in-book link prints its page after it: on unless the book
    turns it off."""
    return bool(meta.get('link_pages', True))


def _page_refs_wanted(chapters, meta):
    """(wanted, dead): whether the book prints any page number, and every
    `{page: name}` that names nothing, as `#name`."""
    known = _ms_targets(chapters)['where']
    links = _link_pages_on(meta)
    state = {'any': False, 'dead': []}

    def look(text, _ch):
        for m in _MS_PAGEREF_TAG_RE.finditer(text):
            if m.group(1) in known:
                state['any'] = True
            else:
                state['dead'].append('#' + m.group(1))
        if links and not state['any']:
            state['any'] = any(m.group(1) in known
                               for m in _INBOOK_LINK_RE.finditer(text))
        return text
    _ms_map_texts(chapters, look)
    return state['any'], state['dead']


def _apply_page_refs(chapters, targets, refs, meta):
    """Plant each `{#name}` and print each page number. `refs` is what the
    pass before found (`_refs_found`); a page not known yet prints as
    `_REF_PLACEHOLDER`. A `{page: name}` that names nothing prints "??"."""
    own, planted, known = set(targets['own']), set(), targets['where']
    links = _link_pages_on(meta)

    def number(name):
        page = (refs or {}).get(name)
        return str(page) if page else _REF_PLACEHOLDER

    def plant(m):
        name = m.group(1)
        if name in own and name not in planted:
            planted.add(name)
            return _anchor_tag(name)
        return ''

    def render(text, _ch):
        if '<anchor ' in text:
            text = _anchors_after_word(_MS_ANCHOR_TAG_RE.sub(plant, text))
        if links and '<a href="#' in text:
            text = _INBOOK_LINK_RE.sub(
                lambda m: m.group(0) + (f' (page {number(m.group(1))})'
                                        if m.group(1) in known else ''), text)
        if '<pageref ' in text:
            text = _MS_PAGEREF_TAG_RE.sub(
                lambda m: (f'<a href="#{m.group(1)}">{number(m.group(1))}</a>'
                           if m.group(1) in known else '??'), text)
        return text
    return _ms_map_texts(chapters, render)


# The print pages an ebook can list (bug hunt 23.11). Each block of a chapter
# reports the page it is first set on: a paragraph or heading by an `<onDraw>`
# tag at its start (zero width, so no line moves), anything else by a
# `_ts_pos` on its first flowable, which `BookDoc.afterFlowable` reads.

def _pos_tag(idx, bi):
    return f'<onDraw name="_ts_pos" label="{idx}-{bi}"/>'


_WORD_SPACE = ' \t\r\n'      # where ReportLab breaks words (a no-break space doesn't)


def _after_first_word(tag, markup, start=0):
    """`markup` with `tag` (a zero-width `<onDraw>`) at the end of its first
    word (from `start`). Put before it, the tag was the word's first fragment,
    and ReportLab neither hyphenates nor splits a word that starts with a
    callback: a first word wider than the measure ran past the trim (bug hunt
    29.4)."""
    i, n, seen = start, len(markup), False
    while i < n:
        ch = markup[i]
        if ch == '<':
            j = markup.find('>', i)
            if j < 0:
                break
            if re.match(r'<(?:br|cell)\b', markup[i:j + 1], re.I):
                # a line break ends the word, and the line: an anchor at a
                # verse line's end went on past it, to the next line's first
                # word - and to the next page when that started one (bug hunt
                # 37.5). Before the break it stays on its own line. A table
                # cell's edge likewise: `point{#x} | Harbor` put the anchor
                # after "Harbor", in the next cell (39.12).
                return markup[:i] + tag + markup[i:]
            i = j + 1
            continue
        if ch in _WORD_SPACE:
            if seen:
                return markup[:i] + tag + markup[i:]
        else:
            seen = True
        i += 1
    return markup + tag


def _pos_flows(flows, idx, bi):
    """Mark the first of a block's flowables with its place; returns them."""
    # not on a break, which is taken without being drawn, or on the space
    # before a figure, which can end a page the figure doesn't fit on
    # - nor on a caption's room check, which records the page before the
    # break it may make (bug hunt 41.8)
    real = [g for g in flows if not isinstance(g, (SideBreak, PageBreak, Spacer, _CaptionRoom))]
    f = real[0] if real else None
    # a KeepTogether is taken apart before anything is drawn: the mark goes
    # on what it holds
    while isinstance(getattr(f, '_content', None), list) and f._content:
        f = f._content[0]
    if f is not None:
        f._ts_pos = (idx, bi)
    return flows


def _print_pages(doc):
    """[(folio, chapter, block)] for each numbered page from the first chapter
    opener to the last page a chapter's block starts on: the block that
    starts first on the page, or, on a page none starts on (one long table or
    paragraph, a blank verso), the block still running. Block -1 is the
    chapter's opening, before its first block. An ebook built from the same
    manuscript puts its page break markers there."""
    start = doc._body_start
    if not start:
        return []
    first = {}
    for e in doc._toc_entries:
        if e.get('idx') is not None and 'heading' not in e:
            first[e['page']] = min(first.get(e['page'], (e['idx'], -1)), (e['idx'], -1))
    for pos, page in doc._pos_hits.items():
        first[page] = min(first.get(page, pos), pos)
    out, cur = [], None
    end = max(max(first, default=0), getattr(doc, '_body_last', 0) or 0)
    for page in range(start, end + 1):
        here = first.get(page)
        # never backwards: a figure floated past text keeps the list in
        # reading order
        if here is not None and (cur is None or here > cur):
            cur = here
        if cur is not None:
            out.append((page - start + 1, cur[0], cur[1]))
    return out


def _refs_found(doc):
    """Each link target's folio, counted as the folios are."""
    start = doc._body_start or 1
    return {name: max(page - start + 1, 1) for name, page in doc._anchor_hits.items()}


def _index_found(doc):
    """What a finished pass learned: each marker's folio, counted as the
    folios are, from the first chapter opener."""
    start = doc._body_start or 1
    return sorted({(key, max(page - start + 1, 1)) for key, page in doc._index_hits})


def _index_pages(found):
    """Page numbers for one entry, as linked markup: `12, 15–17`. `found` is
    its [(folio, key)]; a run of pages links to where it starts."""
    first = {}
    for folio, key in sorted(found):
        first.setdefault(folio, key)
    folios = sorted(first)
    out, i = [], 0
    while i < len(folios):
        j = i
        while j + 1 < len(folios) and folios[j + 1] == folios[j] + 1:
            j += 1
        text = str(folios[i]) if j == i else f'{folios[i]}–{folios[j]}'
        out.append(f'<a href="#{_index_anchor(first[folios[i]])}">{text}</a>')
        i = j + 1
    return ', '.join(out)


def _index_page(marks, found, meta, preset, fonts, st):
    """Flowables for the Index: two columns, grouped by letter, runs of pages
    merged, each number a link to its place."""
    entries, challenges = _bookindex.tree(marks, found, meta)
    size = max(st['body'].fontSize - 1.0, 6.0)
    lead = size * 1.25
    em = size
    entry = ParagraphStyle('ixentry', parent=st['body'], fontName=fonts['regular'],
                           fontSize=size, leading=lead, alignment=TA_LEFT,
                           leftIndent=2 * em, firstLineIndent=-2 * em,
                           spaceBefore=0, spaceAfter=0)
    sub = ParagraphStyle('ixsub', parent=entry, leftIndent=3 * em, firstLineIndent=-2 * em)
    letter = ParagraphStyle('ixletter', parent=entry,
                            fontName=fonts.get('bold', fonts['regular']),
                            fontSize=size + 1, leading=(size + 1) * 1.25,
                            leftIndent=0, firstLineIndent=0,
                            spaceBefore=lead * 0.8, spaceAfter=lead * 0.2,
                            keepWithNext=1)

    def line(text, hits, style):
        pages = _index_pages(hits)
        return Paragraph(_esc_markup(text) + (', ' + pages if pages else ''), style)

    out = [BlankMarker(), OutlineMarker(_bookindex.HEADING),
           Paragraph(_bookindex.HEADING, st['chap_title']), Spacer(1, 0.3 * inch)]
    run, at = [], None
    for main, hits, subs in entries:
        head = _bookindex.letter(main)
        if head != at:
            at = head
            if head:
                run.append(Paragraph(head, letter))
        run.append(line(main, hits, entry))
        run.extend(line(text, sub_hits, sub) for text, sub_hits in subs)
    if run:
        out.append(_index_run(run, preset))
    if challenges:
        if run:
            out.append(Spacer(1, lead))
        out.append(Paragraph(_bookindex.CR_HEADING, st['subhead']))
        run = []
        for cr, names in challenges:
            run.append(Paragraph('CR ' + _esc_markup(cr), letter))
            run.extend(line(name, hits, entry) for name, hits in names)
        out.append(_index_run(run, preset))
    return out


def _index_run(flowables, preset):
    """The index's two columns, in a one-column style as well, always evened
    out where they end."""
    gap = columns_of(preset)[1] if columns_of(preset)[0] == 2 else 0.25 * inch
    return ColumnRun(flowables, gap, rule=False, balance=True)


def _matter_page(heading, text, fonts, st, smartquotes, style='body', unlink=None,
                 pageref=None):
    """Flowables for one front/back matter page. Caller handles page breaks.

    `unlink` drops in-book links with no destination, exactly as the chapters get
    (see `_resolve_inbook_links`). Matter carries these links too — an Also By
    page listing `[The Salt Road](#the-salt-road)` is the common case — and an
    anchor left stale by a renamed chapter is fatal to ReportLab, so it has to be
    caught here as well or the whole PDF dies on the front matter.

    `pageref` prints a `{page: name}` (see `_build_story`): a foreword's "See
    page {page: map}" printed "See page ." (bug hunt 39.6).
    """
    # paragraphs as matter.blocks splits them, for the EPUB too
    blocks = _matter.blocks(text, style)
    _attr = _matter.ATTR_MARKS
    # the heading is plain text and may carry the author's name ("Also by …")
    heading = _esc_markup(heading or '')

    def _md(s):
        markup = _ms_inline_raw(s, smartquotes)
        if pageref and '<pageref ' in markup:
            markup = pageref(markup)
        markup = _ms_strip_index(markup)
        return unlink(markup) if unlink else markup

    out = [BlankMarker()]

    if style == 'dedication':
        s = ParagraphStyle('ded', fontName=fonts['italic'],
                           fontSize=st['body'].fontSize, leading=st['body'].leading,
                           alignment=TA_CENTER, firstLineIndent=0)
        out.append(Spacer(1, 2.2 * inch))
        for b in blocks:
            out.append(Paragraph(_md(b), s))

    elif style == 'epigraph':
        s_q = ParagraphStyle('epiq', fontName=fonts['regular'],
                              fontSize=st['body'].fontSize - 0.5, leading=st['body'].leading,
                              leftIndent=1.2*inch, rightIndent=0.5*inch, firstLineIndent=0)
        s_a = ParagraphStyle('epia', parent=s_q, leftIndent=0.5*inch, alignment=TA_RIGHT,
                              fontSize=st['body'].fontSize - 1.5, textColor=(0.4, 0.4, 0.4))
        # A heading turns the same setting into a Praise page: quoted blocks,
        # each with an optional source line. An epigraph passes none.
        if heading:
            out.append(Spacer(1, 0.6 * inch))
            out.append(Paragraph(heading, st['chap_title']))
            out.append(Spacer(1, 0.35 * inch))
        else:
            out.append(Spacer(1, 2.2 * inch))
        for i, b in enumerate(blocks):
            nxt = blocks[i + 1] if i + 1 < len(blocks) else ''
            # last block, or the one before another block's source line
            is_attr = any(b.startswith(m) for m in _attr)
            out.append(Paragraph(_md(b), s_a if is_attr else s_q))
            if heading and is_attr and nxt:
                out.append(Spacer(1, 8))          # breathing room between quotes

    elif style == 'also_by':
        s = ParagraphStyle('aby', fontName=fonts['regular'],
                           fontSize=st['body'].fontSize, leading=st['body'].leading + 4,
                           alignment=TA_CENTER, firstLineIndent=0)
        out.append(Spacer(1, 1.0 * inch))
        if heading:
            out.append(Paragraph(heading, st['chap_title']))
            out.append(Spacer(1, 0.4 * inch))
        for b in blocks:
            out.append(Paragraph(_md(b), s))

    elif style == 'contributors':
        # One contributor per blank-line-separated block. The name (text before an
        # em dash / '--' separator) is set bold; any remainder is the bio.
        out.append(Spacer(1, 1.0 * inch))
        if heading:
            out.append(Paragraph(heading, st['chap_title']))
            out.append(Spacer(1, 0.4 * inch))
        s = ParagraphStyle('contrib', parent=st['body'], firstLineIndent=0,
                           spaceAfter=st['body'].leading * 0.6)
        for b in blocks:
            # the first separator, whichever it is: an em dash later in the
            # bio was taken over an earlier `--` and bolded half of it
            parts = re.split('—|--', b, maxsplit=1)
            name, bio = parts[0], (parts[1] if len(parts) > 1 else '')
            md = '**' + name.strip() + '**'
            if bio.strip():
                md += ' — ' + bio.strip()
            out.append(Paragraph(_md(md), s))

    else:  # body: acknowledgments, about_author
        out.append(Spacer(1, 1.0 * inch))
        if heading:
            out.append(Paragraph(heading, st['chap_title']))
            out.append(Spacer(1, 0.4 * inch))
        s_first = ParagraphStyle('mb1', parent=st['body'], firstLineIndent=0)
        for i, b in enumerate(blocks):
            out.append(Paragraph(_md(b), s_first if i == 0 else st['body']))

    return out


def _spans(block):
    """A block set across both columns: one marked `span="yes"`, or a figure on
    a page of its own."""
    meta = block[2] if len(block) > 2 else {}
    yes = ('1', 'yes', 'true', 'page')
    return (str(meta.get('span', '')).strip().lower() in yes
            or (meta.get('_type') == 'figure' and figure_full(meta) != '')
            or meta.get('_type') == 'page')


def _page_open(story):
    """Whether the story so far leaves a page with something on it, so that
    what comes next needs a break to start on a page of its own."""
    return bool(story) and not isinstance(story[-1], PageBreak)


def _build_story(manuscript, preset, meta, fonts, st, head_font,
                 has_cover=False, avail_w=0, hyph=None, toc_flowables=None,
                 fn_measure=False, fn_probe=None, matter_unlink=None, index=None,
                 refs=None):
    """`index` is what the pass before found (`_index_found`): given, the book
    ends with its Index page; None, the markers still report but no page is
    set (the pass that finds them, and the footnote measuring passes).
    `refs` is likewise each link target's page (`_refs_found`)."""
    glyph = preset['scene_break']['glyph']
    story = []
    # note markers are neutral in the parsed model; make them superscripts before
    # any of this text reaches ReportLab
    manuscript = dict(manuscript)
    targets = _ms_targets(manuscript['chapters'])
    manuscript['chapters'] = _apply_page_refs(manuscript['chapters'], targets, refs, meta)

    def matter_pageref(markup):
        # a matter page's `{page: name}`, printed as a chapter's is (39.6)
        return _MS_PAGEREF_TAG_RE.sub(
            lambda m: (f'<a href="#{m.group(1)}">'
                       f'{(refs or {}).get(m.group(1)) or _REF_PLACEHOLDER}</a>'
                       if m.group(1) in targets['where'] else '??'), markup)
    manuscript['chapters'] = _apply_note_markers(manuscript['chapters'], preset,
                                                 measure=fn_measure)
    manuscript['chapters'], ix_marks = _apply_index_markers(manuscript['chapters'], meta)

    # ---- cover page (full-bleed art drawn by the page template) ----
    # A whole leaf: the cover, then its blank inside, so the book behind it
    # starts on a right-hand page 3 and every recto/verso falls where it does
    # in the coverless interior a printer gets. A cover page alone put the
    # half title on a verso and shifted each right-hand start, so the proof's
    # page count no longer told Send to print's spine (bug hunt 17.4).
    if has_cover:
        story += [Spacer(1, 2), NextPageTemplate('blank'), PageBreak(), BlankMarker(),
                  NextPageTemplate('recto'), PageBreak()]

    # ---- front matter ----
    level = meta.get('front_matter', 'full')
    if level is True:
        level = 'full'
    elif level is False:
        level = 'none'
    rhs = meta.get('right_hand_starts', True)

    if level != 'none':
        big = ParagraphStyle('tb', fontName=fonts.get('bold', fonts['regular']),
                             fontSize=26, leading=30, alignment=TA_CENTER)
        auth = ParagraphStyle('ta', fontName=fonts['regular'], fontSize=13,
                              leading=18, alignment=TA_CENTER)
        half = ParagraphStyle('hf', fontName=fonts['regular'], fontSize=15, leading=20,
                              alignment=TA_CENTER, textColor=(0.3, 0.3, 0.3))
        small = ParagraphStyle('sm', fontName=fonts['regular'], fontSize=8.5, leading=12.5)

        def title_page():
            s = [Spacer(1, 1.8 * inch), Paragraph(_esc_markup(meta.get('title', '')), big),
                 Spacer(1, 0.3 * inch)]
            if meta.get('subtitle'):
                s += [Paragraph(_esc_markup(meta['subtitle']), auth), Spacer(1, 0.2 * inch)]
            s += [Spacer(1, 0.2 * inch), Paragraph(_esc_markup(meta.get('author', '')), auth), PageBreak()]
            return s

        def copyright_page():
            cp = meta.get('copyright') or _default_copyright(meta)
            # Anchor the block near the bottom, but leave enough room that the
            # whole thing (incl. the publisher line) stays on this page — a fixed
            # tall spacer overflows the last line onto the next page on shorter trims.
            text_h = (preset['trim']['h'] - preset['margins']['top']
                      - preset['margins']['bottom']) * inch
            top_gap = max(text_h - 2.4 * inch, 0.5 * inch)
            # plain text, like the EPUB's: an author `Lovelace & <B>` stopped the build
            para = Paragraph(_esc_markup(cp).replace('\n', '<br/>'), small)
            # a block taller than that room (large print sets it at 16pt) is
            # raised just enough to stay on its page; one that fits doesn't move
            text_w = (preset['trim']['w'] - preset['margins']['inside']
                      - preset['margins']['outside']) * inch
            need = para.wrap(text_w, text_h)[1] + 6
            if top_gap + need > text_h:
                top_gap = max(text_h - need, 0)
            return [BlankMarker(), Spacer(1, top_gap), para, PageBreak()]

        if level == 'full':
            story += [Spacer(1, 2.2 * inch), Paragraph(_esc_markup(meta.get('title', '')), half), PageBreak()]
            if rhs:                                    # blank verso so title lands recto
                story += [BlankMarker(), PageBreak()]
            story += title_page()
            story += copyright_page()
        elif level == 'title':
            story += title_page()
            story += copyright_page()
        elif level == 'copyright':
            story += copyright_page()

    # ---- table of contents (inserted after copyright, before front extras) ----
    # The pages before these end in their own `PageBreak`, so a plain break
    # here would leave a blank page: break only a page that has something on
    # it. (`RectoBreak` works that out for itself when the page is laid out.)
    if toc_flowables:
        if rhs:
            story.append(RectoBreak())
        elif _page_open(story):
            story.append(PageBreak())
        story.extend(toc_flowables)

    # ---- front matter extras (order comes from matter.SECTIONS) ----
    sq = meta.get('smartquotes', True)
    _fm_first = True   # only the first extra page gets recto-forced
    for _sec in _matter.present(meta, 'front'):
        if _fm_first and rhs:
            if story:
                story.append(RectoBreak())
        elif _page_open(story):
            story.append(PageBreak())
        _fm_first = False
        story.extend(_matter_page(_matter.heading(_sec, meta.get('author', '')),
                                  meta[_sec['key']].strip(),
                                  fonts, st, sq, _sec['style'],
                                  unlink=matter_unlink, pageref=matter_pageref))

    # ---- body ----
    c  = preset['chapter']
    pd = preset.get('part_divider', {})
    m  = preset['margins']
    text_h = (preset['trim']['h'] - m['top'] - m['bottom']) * inch

    # True once the page has something on it: after the first body element,
    # and from the start when a contents page or a front-matter extra (which
    # end without a break) comes before the body. Without that, a book whose
    # chapters start on any page set its first part divider or chapter on the
    # contents page itself.
    need_break      = _page_open(story)
    current_part_num = None

    _numbers = _ms_numbers(manuscript['chapters'])
    _anchors = _ms_book_anchors(manuscript['chapters'])
    for idx, ch in enumerate(manuscript['chapters'], start=1):
        ch_part     = ch.get('part')
        ch_part_num = ch_part['number'] if ch_part else None

        # --- part divider when a new part starts ---
        if ch_part_num is not None and ch_part_num != current_part_num:
            if c['start'] == 'recto' and rhs:
                story.append(RectoBreak())
            elif need_break and _page_open(story):
                story.append(PageBreak())
            story.append(BlankMarker())   # suppress folio/running-head on divider
            heads = []
            if pd.get('show_number', True):
                label = _num_label(pd.get('number_format', 'Part {n}'), ch_part_num)
                heads.append(_BlankPara(_esc_markup(label), st['part_num']))
                heads.append(Spacer(1, 0.15 * inch))
            if ch_part.get('title'):
                # titles are plain text: `The <Tide>` prints as written
                # every page the divider reaches is the divider's: the marker
                # above blanks only the first, and a title run over to a
                # second printed a folio and the chapter before's running
                # head (bug hunt 52.4)
                heads.append(_BlankPara(_esc_markup(ch_part['title']), st['part_title']))
            # as with a chapter opener, the sink leaves room for the number and
            # title under it: a sink near 1 left the divider page blank and set
            # them on the next one (bug hunt 40.4)
            need = 0.0
            for f in heads:
                try:
                    need += (f.wrap(avail_w, text_h)[1] + f.getSpaceBefore()
                             + f.getSpaceAfter())
                except Exception:
                    pass
            sink_pts = max(0.0, _num(pd.get('sink', 0.38), 0.38)) * text_h
            sink_pts = max(0.0, min(sink_pts, text_h - need - 2.0))
            # the bookmark before the title: after it, a title long enough to
            # run over two pages was bookmarked on its last (bug hunt 42.7)
            mark = OutlineMarker(_esc_markup(
                ch_part.get('title') or _num_label(pd.get('number_format', 'Part {n}'),
                                                   ch_part_num)))
            # the divider's page in the ebook's page list (block -2: the part
            # before chapter idx). Left out, its folio went to the chapter
            # before it (bug hunt 52.7)
            mark._ts_pos = (idx, -2)
            story.append(mark)
            story.append(Spacer(1, sink_pts))
            story.extend(heads)
            current_part_num = ch_part_num
            need_break = True
            if ch.get('part_only'):
                # a part with nothing in it (52.6): its divider is all of it.
                # The marker lists the part in the contents, on its page
                story.append(TocMarker(idx, None, ch_part, label=''))
                continue

        # a chapter with no heading at all that opens on a designed page (a
        # picture book, #75b): no opener space, so the page can start right
        # where the chapter does rather than after a blank one
        art = _chapter_art(preset, avail_w, text_h)
        art_pos = chapter_art_position(preset)
        _blocks = ch.get('blocks') or []
        _first = (_blocks[0][2] if _blocks and _blocks[0][0] == 'doc_block'
                  and len(_blocks[0]) >= 3 else {})
        # ... or on a figure with a page of its own (bug hunt 42.1, 52.1):
        # the opener's sink took it over to the next page, leaving an empty
        # page as folio 1, with the chapter's bookmark and links on it
        _plate = _first.get('_type') == 'figure' and bool(figure_full(_first))
        bare = (not ch['title'] and not ch.get('byline') and not ch.get('tagline')
                and not art
                and not (c.get('show_number', True) and _numbers[idx - 1] is not None)
                and (_first.get('_type') == 'page' or _plate))
        _lead = (SideBreak('any') if _plate else _render_page_block(_first, preset)[0]) \
            if bare else None

        # --- chapter break ---
        # only a page with something on it: a chapter ending in a full-page
        # figure has broken already, and a second break left an empty page
        # with a running head and folio before the next chapter (48.3)
        if (c['start'] == 'recto' and rhs
                and not (bare and getattr(_lead, 'side', 'any') != 'any')):
            # (a designed page that says its own side takes it: a recto break
            # before a spread's left half added a blank page, and the
            # spread's own break a second one - bug hunt 52.3)
            story.append(RectoBreak())
        elif need_break and _page_open(story):
            story.append(PageBreak())
        need_break = True

        # hidden chapter numbers stay hidden in the contents, bookmarks and
        # running head too: an untitled chapter is left out of them, as the
        # ebook does, rather than called "Chapter 1" (bug hunt 52.11)
        _label = ch.get('title') or (
            _num_label(c.get('number_format', 'Chapter {n}'), _numbers[idx - 1])
            if c.get('show_number', True) and _numbers[idx - 1] is not None else '')
        _toc_at = len(story)
        story.append(TocMarker(idx, ch.get('title'), ch.get('part'),
                               label=_esc_markup(_label)))
        if bare:
            # the designed page's side break goes first, so the chapter's
            # marker and link target land on it, not on a blank page before it
            story.insert(_toc_at, _lead)
            if _anchors[idx - 1]:
                story.append(AnchorMark(_anchors[idx - 1]))
        else:
            # never sink the opener so deep that its first line can't follow
            # on the same page: the number moved over alone, and the page left
            # behind - empty - was the one the contents and folios called the
            # opener
            need = 0.0
            if c.get('show_number', True) and _numbers[idx - 1] is not None:
                need += st['chap_num'].leading + 0.12 * inch
            if ch['title']:
                # all of it: a title that wraps doesn't leave one line behind,
                # so room for one took a two-line title over to the next page
                # and the contents and bookmark pointed at the page before
                # (bug hunt 52.2)
                try:
                    _tp = Paragraph(_esc_markup(ch['title']), st['chap_title'])
                    need += max(_tp.wrap(avail_w, text_h)[1], st['chap_title'].leading)
                except Exception:
                    need += st['chap_title'].leading
            if art and art_pos == 'above':
                # the art over the number is on the opener too: room for it
                # alone took the heading over to the next page, and the
                # contents pointed at an ornament
                for f in art:
                    try:
                        need += (f.wrap(avail_w, text_h)[1] + f.getSpaceBefore()
                                 + f.getSpaceAfter())
                    except Exception:
                        pass
            # (a sink deeper than the page itself is still refused outright:
            # that style can't be set, and the preview says so)
            sink = c['sink'] * inch
            if sink < text_h:
                sink = max(0.0, min(sink, text_h - need - 2.0))
            story.append(Spacer(1, sink))
        if art and art_pos == 'above':
            story.extend(art)
        # Destinations for in-book links: `[see](#chapter-2)` or the title's slug.
        anchors = '' if bare else ''.join(_anchor_tag(a) for a in _anchors[idx - 1])
        heading_names = targets['headings'][idx - 1]
        if c.get('show_number', True) and _numbers[idx - 1] is not None:
            label = _num_label(c.get('number_format', 'Chapter {n}'), _numbers[idx - 1])
            story.append(Paragraph(anchors + _esc_markup(label), st['chap_num']))
            anchors = ''
            story.append(Spacer(1, 0.12 * inch))
        if ch['title']:
            story.append(Paragraph(anchors + _esc_markup(ch['title']), st['chap_title']))
            anchors = ''
        if anchors:                       # no number and no title: park them here
            story.append(Paragraph(anchors, st['chap_num']))
        if ch.get('byline'):
            story.append(Spacer(1, 0.12 * inch))
            story.append(Paragraph(_ms_inline(ch['byline'], sq), st['chap_byline']))
        if ch.get('tagline'):
            story.append(Spacer(1, 0.08 * inch))
            story.append(Paragraph(_ms_inline(ch['tagline'], sq), st['chap_tagline']))
        if art and art_pos == 'below':
            story.extend(art)
        if not bare:
            story.append(Spacer(1, c['after_title'] * inch))
        opened = False
        flush_next = False  # paragraph right after scene/subhead: no indent
        # two columns (#74 Phase 4): the chapter's blocks gather into `story`
        # as before, under another name; a spanning block, or the chapter's
        # end, sets what has gathered as one balanced run
        ncols, col_gap = columns_of(preset)
        page_story, page_w = story, avail_w
        if ncols == 2:
            story, avail_w = [], (page_w - col_gap) / 2.0

        def _flush_run(last=False):
            nonlocal story
            if ncols == 2 and story:
                page_story.append(_column_run(story, preset, last=last))
                story = []

        # `keep_whole` (#75a): no page turn inside a paragraph, so a young
        # reader never turns over mid-sentence. KeepTogether moves it whole to
        # the next page, and still splits one taller than a page, so a build
        # can't loop. Single column only: a column's kept block never splits.
        whole = bool(preset['body'].get('keep_whole')) and ncols != 2

        def keep(flows):
            return [KeepTogether(flows)] if whole and flows else flows

        for bi, block in enumerate(ch['blocks']):
            kind = block[0]
            val  = block[1]
            if bi in heading_names:              # a heading a link can land on
                val = _anchors_after_word(_anchor_tag(heading_names[bi]) + val)
            if kind in ('subhead', 'section', 'subsection') or (
                    kind not in ('scene', 'doc_block') and opened):
                # its page, for the ebook's page list (an opening paragraph's
                # drop cap takes no markup: the chapter's own opening stands in)
                val = _after_first_word(_pos_tag(idx, bi), val)
            if ncols == 2 and kind == 'doc_block' and _spans(block):
                blk_meta = block[2] if len(block) > 2 else {}
                # a heading that ends the run heads the spanning block: it
                # goes over with it, in a run of its own. Left as the run's
                # last line, no column saw what followed it, and it could end
                # the page alone (bug hunt 48.7). Not before a block that takes
                # a page of its own, which breaks before it anyway.
                lead = []
                if not (blk_meta.get('_type') == 'page'
                        or (blk_meta.get('_type') == 'figure' and figure_full(blk_meta))):
                    while story and isinstance(story[-1], Flowable) and _heads(story[-1]):
                        lead.insert(0, story.pop())
                _flush_run()
                flows = _render_doc_block(val, preset, fonts, st, page_w,
                                          hyph=hyph, block_meta=blk_meta)
                for fl in flows:
                    if isinstance(fl, BleedPlate):
                        fl.fn_ch = idx      # in two columns too (45.2)
                flows = _pos_flows(flows, idx, bi)
                if lead:
                    flows = [_LeadSpan(_column_run(lead, preset), flows)]
                page_story.extend(flows)
                flush_next = True
                # it opened the chapter as a block in a column does: the
                # paragraph after it, taken for the opening one, had no page
                # list mark, and its folio led back to the figure (52.8)
                opened = True
                continue
            if kind == 'scene':
                sb = preset['scene_break']
                img_path = scene_image_path(preset)
                orn = sb.get('ornament', '') if sb.get('type') == 'ornament' else ''
                orn = orn if _orn.scene(orn) else ''     # furniture is no scene break
                story.extend(_pos_flows([SceneBreak(
                    glyph, head_font, sb['size'], sb['gap'],
                    image_path=img_path, ornament=orn,
                    ornament_width=sb.get('ornament_width', 0.0),
                    max_h=text_h)], idx, bi))
                flush_next = True
            elif kind == 'subhead':
                story.append(_heading_para(val, st['subhead'], 2))
                flush_next = True
            elif kind in ('section', 'subsection'):
                story.append(_heading_para(val, st[kind], 3 if kind == 'section' else 4))
                flush_next = True
            elif kind == 'doc_block':
                if not opened:
                    opened = True
                blk_meta = block[2] if len(block) > 2 else {}
                flows = _render_doc_block(val, preset, fonts, st, avail_w,
                                          hyph=hyph, block_meta=blk_meta)
                for fl in flows:
                    if isinstance(fl, BleedPlate):
                        fl.fn_ch = idx      # whose notes its caption cites (39.5)
                story.extend(_pos_flows(flows, idx, bi))
                flush_next = True
            else:
                if not opened:
                    probe = []
                    if fn_probe is not None:
                        nums = _NOTE_SUPER_RE.findall(val) or                                re.findall(r'{}(\d+)-(\d+)'.format(re.escape(_FN_SCHEME)), val)
                        nums = [n[-1] if isinstance(n, tuple) else n for n in nums]
                        if nums:
                            probe = [FnProbe(fn_probe, idx, [int(n) for n in nums])]
                    # the probe rides inside the keep-whole group, so it moves
                    # to the next page with the paragraph (bug hunt 30.3)
                    story.extend(keep(probe + _opening_para(val, st, preset, fonts,
                                                            hyph=hyph)))
                    opened = True
                elif flush_next:
                    val_h = _hyphenate_markup(val, hyph) if hyph else val
                    story.extend(keep([Paragraph(val_h, st['first'])]))
                else:
                    val_h = _hyphenate_markup(val, hyph) if hyph else val
                    story.extend(keep([Paragraph(val_h, st['para'])]))
                flush_next = False
        _flush_run(last=True)
        story, avail_w = page_story, page_w

    # ---- back matter (order comes from matter.SECTIONS) ----
    _author = meta.get('author', '')
    _bm_first = True   # only the first back-matter page gets recto-forced

    def _bm_head(text):
        m = RunningHeadMarker(text)
        m._ts_body_end = True           # the chapters end here (_print_pages)
        return m

    def _bm_break(first):
        # a page break only where the page has something on it: a chapter
        # ending in a full-page figure has already broken, and a second break
        # left a numbered empty page and put the section on the other side
        if first and rhs:
            return [RectoBreak()]
        return [PageBreak()] if _page_open(story) else []

    # Notes come first in the back matter, right after the last chapter — they
    # belong to the text in a way acknowledgments and author bios don't.
    if (any(ch.get('notes') for ch in manuscript['chapters'])
            and preset.get('endnotes', {}).get('placement', 'end') != 'foot'):
        story.extend(_bm_break(True))
        _bm_first = False
        story.append(_bm_head(_esc_markup(
            preset.get('endnotes', {}).get('heading', 'Notes'))))
        story.extend(_endnotes_page(manuscript['chapters'], fonts, st, preset))

    for _sec in _matter.present(meta, 'back'):
        story.extend(_bm_break(_bm_first))
        _bm_first = False
        # markup, as the marker reads it: plain, `R. Vale <Pen Name>` lost its <…>
        story.append(_bm_head(_esc_markup(_matter.heading(_sec, _author))))
        story.extend(_matter_page(_matter.heading(_sec, _author),
                                  meta[_sec['key']].strip(),
                                  fonts, st, sq, _sec['style'],
                                  unlink=matter_unlink, pageref=matter_pageref))

    # The index closes the book: nothing follows it, so its own length moves
    # no page it lists.
    if index is not None and _bookindex.wanted(ix_marks, meta):
        story.extend(_bm_break(_bm_first))
        story.append(_bm_head(_bookindex.HEADING))
        story.extend(_index_page(ix_marks, index, meta, preset, fonts, st))

    return story


def _toc_folios(entries, body_start):
    """The page number the contents prints for each entry: counted from the
    first chapter opener, which is page 1, exactly as the folios are."""
    return [max(e['page'] - (body_start or 1) + 1, 1) for e in entries]


def _build_toc(entries, body_start, avail_w, preset, fonts, st):
    """Return flowables for the Contents page(s)."""
    c       = preset['chapter']
    num_fmt = c.get('number_format', 'Chapter {n}')
    size    = st['body'].fontSize
    lead    = st['body'].leading
    font    = fonts['regular']

    toc_ch  = ParagraphStyle('toc_ch',  fontName=font, fontSize=size,   leading=lead,    firstLineIndent=0)
    toc_pt  = ParagraphStyle('toc_pt',  fontName=fonts.get('bold', font),
                              fontSize=size, leading=lead + 2, firstLineIndent=0,
                              spaceBefore=4, textColor=(0.2, 0.2, 0.2))

    out = [BlankMarker(), Paragraph('Contents', st['chap_title']), Spacer(1, 0.4 * inch)]

    dot_char = '.'
    last_part = None
    # how deep the contents go: 1 = chapters (as before), 2 adds `##`
    # subheads, 3 `###` sections, 4 `####` (#74 Phase 2)
    try:
        depth = int((preset.get('toc') or {}).get('depth', 1) or 1)
    except (TypeError, ValueError):
        depth = 1
    part = None                       # the part of the chapter last listed
    listed = True                     # whether that chapter has a line

    for e, folio in zip(entries, _toc_folios(entries, body_start)):
        level = e.get('heading')
        if level and level > depth:
            continue

        if level:
            # a heading inside a chapter, indented a step per level under it
            label   = _esc_markup(e['title'])
            folio_s = str(folio)
            # under a chapter with no line of its own (untitled, unnumbered)
            # a step less: indented as a child, it read as the chapter
            # before's (bug hunt 52.9)
            indent  = (0.18 * inch if part else 0) + (level - (1 if listed else 2)) * 0.18 * inch
            lw      = stringWidth(e['title'] + '  ', font, size)
            fw      = stringWidth('  ' + folio_s, font, size)
            n_dots  = max(3, int((avail_w - indent - lw - fw)
                                 / stringWidth(dot_char, font, size)))
            s = ParagraphStyle('toc_sec', parent=toc_ch, leftIndent=indent)
            out.append(Paragraph(f'{label}  {dot_char * n_dots}  {folio_s}', s))
            continue

        # Part heading (no page number)
        part = e.get('part')
        if part and part != last_part:
            # an untitled part: its divider's own label (`Volume {n}`), as the
            # bookmark and the EPUB contents have it (bug hunt 30.12)
            out.append(Paragraph(_esc_markup(part.get('title') or _num_label(
                (preset.get('part_divider') or {}).get('number_format', 'Part {n}'),
                part['number'])), toc_pt))
            last_part = part

        listed = bool(e.get('title') or e.get('label'))
        if not listed:
            # no title and no number: a part's own pages before its first
            # chapter (bug hunt 47.2) - the part line stands for them
            continue

        # Chapter line with dot leaders
        # the opener's own label: an untitled chapter after an unnumbered
        # prologue is Chapter 1 here too, not its position in the book
        label    = (e.get('title') or _outline_text(e.get('label') or '')
                    or _num_label(num_fmt, e['idx']))
        folio_s  = str(folio)
        lw       = stringWidth(label + '  ',  font, size)
        fw       = stringWidth('  ' + folio_s, font, size)
        indent   = 0.18 * inch if part else 0
        n_dots   = max(3, int((avail_w - indent - lw - fw)
                              / stringWidth(dot_char, font, size)))
        line     = f'{_esc_markup(label)}  {dot_char * n_dots}  {folio_s}'
        s = ParagraphStyle('toc_line', parent=toc_ch, leftIndent=indent)
        out.append(Paragraph(line, s))

    return out


def _prepare_cover(meta, preset):
    """Crop/scale the cover art to the trim at 300 dpi. Returns a temp path or None."""
    src = meta.get('cover_image')
    if not src or not os.path.exists(src) or not _HAVE_PIL:
        return None
    try:
        trim = preset['trim']
        dpi = 300
        w_px = int(round(trim['w'] * dpi))
        h_px = int(round(trim['h'] * dpi))
        img = ImageOps.exif_transpose(PILImage.open(src)).convert('RGB')
        img = ImageOps.fit(img, (w_px, h_px), method=PILImage.LANCZOS)
        fd, tmp = tempfile.mkstemp(suffix='.jpg')
        os.close(fd)
        img.save(tmp, 'JPEG', quality=92)
        return tmp
    except Exception:
        return None


def _notes_not_drawn(flow, drawn):
    """The notes (chapter, n) with nothing of them on any page.

    `flow` holds whole notes under (chapter, n) and the parts of a note that ran
    on under (chapter, n, part); a note counts as set if any part of it was, as
    a part that found no page is already in the planner's own unplaced list.
    """
    seen = {key[:2] for key in drawn}
    return [key for key in flow if len(key) == 2 and key not in seen]


def _pages_of_cited_notes(pages, chapters):
    """A note cited only from inside another ("See also [^b].") goes on the
    citing note's page, straight after it. Only the body's references are
    links a measuring pass can find, so it had no page: its number printed
    in the first note, its text nowhere, and preflight blamed a lack of
    pages (bug hunt 39.4). Notes are numbered in that order already (a
    cited one after its citer), so one pass in number order follows chains."""
    for i, ch in enumerate(chapters, start=1):
        for note in ch.get('notes') or []:
            at = pages.get((i, note['n']))
            if at is None:
                continue
            for m in _NOTE_MARK_RE.finditer(note.get('text') or ''):
                pages.setdefault((i, int(m.group(1))), at)


def _note_cites(chapters):
    """{(chapter, n): [(chapter, m), ...]}: the notes each note's own text
    cites ("See also [^b].")."""
    out = {}
    for i, ch in enumerate(chapters, start=1):
        for note in ch.get('notes') or []:
            cited = list(dict.fromkeys(
                (i, int(m.group(1))) for m in _NOTE_MARK_RE.finditer(note.get('text') or '')))
            if cited:
                out[(i, note['n'])] = cited
    return out


def _resolve_footnotes(build, chapters, preset, fonts, st, avail_w, text_h,
                       passes=3, probe=None):
    """Work out what to keep free at the foot of each page, and what goes there.

    Reserving space pushes text down, which can move a reference onto the next
    page, which changes the reservation — so this iterates. Reservations only
    ever grow between passes (`max`), which stops the two states of a reference
    sitting on a page boundary from flipping back and forth forever. Three
    passes settles every book tested; whatever it has after that is used, and a
    stale note simply sits one page from its reference rather than breaking.

    `build(reserve, assign)` must build to a temp path and return it. Returns
    (reserve, assign, unplaced, pieces): `pieces` holds the split parts of the
    notes that run on, keyed as `assign` names them.
    """
    flow = _footnote_flowables(chapters, preset, fonts, st)
    if not flow:
        return {}, {}, [], {}
    reserve, assign, seen, unplaced, pieces = {}, {}, None, [], {}
    last_seen = 0
    for _ in range(passes):
        tmp = build(reserve, assign)
        try:
            pages = _footnote_pages(tmp)
            if probe:
                # opening paragraphs report themselves; links cover the rest
                for key, page in probe.items():
                    if isinstance(key, tuple) and key in pages:
                        # the note goes with its first citation: the same
                        # note cited again pages later had the later link
                        # win over the opener's earlier page (bug hunt 39.2)
                        pages[key] = min(pages[key], page)
                    else:
                        pages.setdefault(key, page)
            for key, at in (pages.pop('#plated', None) or {}).items():
                # set on the plate itself (39.5), unless the prose cites it
                # first: it stays with that citation (41.5)
                if pages.get(key, at) >= at:
                    pages.pop(key, None)
            _pages_of_cited_notes(pages, chapters)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        if not pages:
            break
        # Deliberately re-plan even when every reference sits where it did:
        # the reservation may have grown the book, and the extra pages are
        # exactly where overflowing notes go. `merged == reserve` below is
        # the real stopping condition.
        seen = pages
        doc_pages = pages.pop('#pages', None)
        noteless = pages.pop('#noteless', None)
        last_seen = doc_pages or last_seen
        new_reserve, assign, unplaced, pieces = _plan_footnotes(
            pages, flow, avail_w, text_h, preset, last_page=doc_pages,
            noteless=noteless)
        merged = dict(reserve)
        for page, h in new_reserve.items():        # monotone: damps oscillation
            merged[page] = max(merged.get(page, 0), h)
        if merged == reserve:
            break
        reserve = merged

    # A page the book doesn't have can't show a note. Drop those assignments
    # and count them, so the build reports the shortfall instead of quietly
    # swallowing it — there is no honest way to fit more notes than page.
    if last_seen:
        for page in [pg for pg in assign if pg > last_seen]:
            unplaced.extend(key[:2] for key in assign.pop(page))
            reserve.pop(page, None)
    return reserve, assign, sorted(set(unplaced)), pieces


_RGB_OP_RE = re.compile(r'(?<![A-Za-z/])(rg|RG)(?![A-Za-z])')


_RGB_BLACK_RE = re.compile(r'(?<![\d.])0 0 0 (rg|RG)(?![A-Za-z])')


def unembedded_fonts(path):
    """Names of the fonts a built PDF uses without embedding them, read off
    the file (None if PyMuPDF isn't installed). The body face loading was taken
    to mean every face was embedded, but a telegram is set in the standard
    Courier, which never is."""
    try:
        import fitz
    except ImportError:
        return None
    names = set()
    with fitz.open(path) as doc:
        for page in doc:
            loose = {f[3].split('+')[-1] for f in page.get_fonts()
                     if f[1] in ('n/a', '') and f[3]}
            if not loose:
                continue
            # ReportLab declares Helvetica on every page as its starting font,
            # used or not: only a face some text is actually set in counts
            for b in page.get_text('dict')['blocks']:
                for ln in b.get('lines', []):
                    for sp in ln['spans']:
                        if sp['font'] in loose and sp['text'].strip():
                            names.add(sp['font'])
    return sorted(names)


def rgb_usage(path):
    """(RGB colour operations, RGB images) in a built PDF, read off the file:
    what a printer that wants a CMYK cover (IngramSpark) would object to.
    None if PyMuPDF isn't installed."""
    try:
        import fitz
    except ImportError:
        return None
    ops = imgs = 0
    with fitz.open(path) as doc:
        for page in doc:
            ops += len(_RGB_OP_RE.findall(page.read_contents().decode('latin-1')))
        for xref in range(1, doc.xref_length()):
            try:
                obj = _pdf_obj(doc, xref)
            except Exception:
                continue
            if '/Image' in obj and '/DeviceRGB' in obj:
                imgs += 1
            elif '/ShadingType' in obj and '/DeviceRGB' in obj:
                # a gradient paints in its own colour space, with no rg/RG
                # in the page's contents (bug hunt 47.3)
                ops += 1
    return ops, imgs


_ALPHA_RE = re.compile(r'/(?:ca|CA)\s+([0-9.]+)')


def _strip_pdf_strings(obj):
    """A PDF object's source without its literal `(...)` strings, which may
    nest balanced parentheses and escape any character with a backslash. A title
    such as `PDF Reference /ca 0.5` is text, not an opacity (bug hunt 45.11)."""
    out, depth, i = [], 0, 0
    while i < len(obj):
        c = obj[i]
        if depth:
            if c == '\\':
                i += 1
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
        elif c == '(':
            depth = 1
            out.append('()')
        else:
            out.append(c)
        i += 1
    return ''.join(out)


def _pdf_obj(doc, xref):
    """An object's source with its literal strings emptied: the scanners look
    for names (`/DeviceRGB`, `/SMask`), and a title holding those words
    counted as an RGB gradient or a soft mask (bug hunt 49.14)."""
    obj = doc.xref_object(xref, compressed=True) or ''
    return _strip_pdf_strings(obj) if '(' in obj else obj


def live_transparency(path):
    """How many things in a PDF are see-through: graphics states with an
    opacity under 1 and pictures with a soft mask. ReportLab writes a state
    for every opacity set, 1 included, so a state alone says nothing."""
    try:
        import fitz
    except ImportError:
        return 0
    n = 0
    with fitz.open(path) as doc:
        for xref in range(1, doc.xref_length()):
            try:
                obj = _pdf_obj(doc, xref)
            except Exception:
                continue
            if '/Image' in obj and re.search(r'/SMask\s+\d', obj):
                n += 1
            elif any(float(v) < 0.999 for v in _ALPHA_RE.findall(obj)
                     if v.count('.') <= 1 and v != '.'):
                n += 1
    return n


def _pdf_box(doc, page, key):
    """A page's own `key` box in PDF coordinates, or None."""
    import fitz
    kind, val = doc.xref_get_key(page.xref, key)
    if kind == 'xref':                        # `/TrimBox 12 0 R`
        val = doc.xref_object(int(val.split()[0]), compressed=True).strip()
        kind = 'array' if val.startswith('[') else kind
    if kind != 'array':
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in val.strip('[] ').split())
    except ValueError:
        return None
    return fitz.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _box_in(inner, outer, tol=0.5):
    """Whether PDF box `inner` lies inside `outer` (fitz rects, points)."""
    return (inner.x0 >= outer.x0 - tol and inner.y0 >= outer.y0 - tol
            and inner.x1 <= outer.x1 + tol and inner.y1 <= outer.y1 + tol)


def press_check(path, colour=False):
    """Read a built PDF back and report how close it is to press standard.

    `colour=True` reads a colour interior (#75b): colour and RGB pictures are
    what it is for, so only an RGB *black* counts against it (the four-ink
    black that mis-registers under text).

    Measured off the file, not inferred from the build: the point of a press
    check is to describe the artefact that will actually be uploaded. Returns
    the same {label, ok, detail} rows the other preflight cards use, or None if
    PyMuPDF isn't installed. A row may also carry `note: True`, meaning it is
    descriptive rather than a fault to fix; counts of outstanding issues skip
    those.

    The honest headline is in the last row: this is a **press-friendly** PDF,
    not a certified PDF/X-1a, because the standard also wants an embedded CMYK
    output intent — an ICC profile we don't ship (see the README).
    """
    try:
        import fitz
    except ImportError:
        return None

    rgb_ops = links = rgb_imgs = cmyk_imgs = 0
    transparency = False
    op_re = _RGB_BLACK_RE if colour else _RGB_OP_RE
    # each page's own boxes (one page with a TrimBox passed the whole file),
    # and every annotation, a form field as much as a link (bug hunt 42.9)
    no_trim, bad_box = [], []
    with fitz.open(path) as doc:
        for page in doc:
            rgb_ops += len(op_re.findall(page.read_contents().decode('latin-1')))
            links += len(page.annot_xrefs())
            if doc.xref_get_key(page.xref, 'TrimBox')[0] == 'null':
                no_trim.append(page.number + 1)
                continue
            # all three as written in the file: PyMuPDF gives the media box
            # in PDF space but flips trim and bleed top-down, so a page whose
            # origin isn't 0,0 failed a sound box (bug hunt 45.12)
            media = page.mediabox
            trim = _pdf_box(doc, page, 'TrimBox') or fitz.Rect()
            bleed = _pdf_box(doc, page, 'BleedBox') or media
            if trim.is_empty or not _box_in(trim, bleed) or not _box_in(bleed, media):
                bad_box.append(page.number + 1)
        for xref in range(1, doc.xref_length()):
            try:
                obj = _pdf_obj(doc, xref)
            except Exception:
                continue
            if '/Image' in obj and '/DeviceRGB' in obj:
                rgb_imgs += 1
            elif '/Image' in obj and '/DeviceCMYK' in obj:
                cmyk_imgs += 1
            elif '/ShadingType' in obj and '/DeviceRGB' in obj and not colour:
                # a gradient paints in its own colour space, with no rg/RG in
                # the page's contents: it passed as K-only (bug hunt 47.3)
                rgb_ops += 1
            if '/SMask' in obj or '/ExtGState' in obj:
                transparency = True
    trimbox = not no_trim and not bad_box

    if colour:
        head = [
            {'label': 'Colour', 'ok': rgb_ops == 0,
             'detail': ('A colour interior: black text and rules are K-only (one ink), '
                        'the colour is kept for the printer to convert'
                        if rgb_ops == 0 else
                        f'{rgb_ops} RGB black colour operations — these print as a '
                        'four-ink black that can mis-register under text')},
            {'label': 'Illustrations', 'ok': True, 'note': True,
             'detail': ('No RGB images' if rgb_imgs == 0 else
                        f'{rgb_imgs} RGB image(s) — expected in a colour interior; '
                        'KDP and IngramSpark convert them to the press’s inks')},
        ]
    else:
        head = [
            {'label': 'Colour', 'ok': rgb_ops == 0,
             'detail': ('Text and rules are K-only black — one ink under body type'
                        if rgb_ops == 0 else
                        f'{rgb_ops} RGB colour operations — a printer converts these, and '
                        'RGB black usually becomes a four-ink black that mis-registers')},
            {'label': 'Illustrations', 'ok': rgb_imgs + cmyk_imgs == 0,
             'detail': ('No colour images' if rgb_imgs + cmyk_imgs == 0 else
                        f'{rgb_imgs} image(s) are RGB — POD printers convert them for you, '
                        'but a press wants CMYK done deliberately' if not cmyk_imgs else
                        f'{rgb_imgs + cmyk_imgs} image(s) are in colour (RGB or CMYK) in a '
                        'black-and-white interior — the printer turns them grey; convert '
                        'them to greyscale first to see how they will print')},
        ]
    out = head + [
        {'label': 'Transparency', 'ok': not transparency,
         'detail': ('None — nothing to flatten' if not transparency else
                    'Transparency present — PDF/X-1a requires it flattened')},
        {'label': 'Annotations', 'ok': links == 0,
         'detail': ('No annotations — nothing that only works on a screen'
                    if links == 0 else
                    f'{links} annotation(s) (links or form fields) — harmless in print, '
                    'but PDF/X-1a forbids them inside the trim box')},
        {'label': 'Trim box', 'ok': trimbox,
         'detail': ('Declared on every page, so a prepress check knows where the page ends'
                    if trimbox else
                    f'Not declared on {len(no_trim)} page(s) (first: page {no_trim[0]}) — '
                    'printers fall back to the page box there' if no_trim else
                    f'Out of place on {len(bad_box)} page(s) (first: page {bad_box[0]}) — '
                    'the trim must lie inside the bleed box, and that inside the page')},
        # `note`: true of every press build we make, and nothing the writer can
        # act on - it states what this file is, so it is not counted as an issue
        {'label': 'Output intent', 'ok': False, 'note': True,
         'detail': ('No embedded ICC profile, so this is press-friendly rather than '
                    'certified PDF/X-1a. KDP and IngramSpark both accept it as is.')},
    ]
    return out


# The colour screen PDF (#74 Phase 3). A style's `screen` section holds its
# screen palette: the page and text colours, and the heading and accent colours
# for titles and headings. '' leaves each at the print look (a white page,
# black text). The print and press builds never read it: dark is screen-only.
SCREEN_DEFAULTS = {'page': '', 'text': '', 'heading': '', 'accent': ''}


class FixedColor(_colors.Color):
    """A colour the style chose (a game block's fill, a heading colour): the
    screen canvas sets it as it is. Every other neutral is the engine's own
    black-and-grey print ink, which the screen canvas moves onto the palette."""


def _fixed(color):
    return FixedColor(color.red, color.green, color.blue, color.alpha) if color else None


def screen_theme(preset):
    """The screen palette as colours: page, text, and heading / accent (None
    when unset). Unset page and text are white and black."""
    sc = {**SCREEN_DEFAULTS, **(preset.get('screen') or {})}
    def pick(key):
        v = (sc.get(key) or '').strip()
        return _fixed(_hex(v)) if re.fullmatch(r'#?(?:[0-9a-fA-F]{3}){1,2}', v) else None
    return {'page': pick('page') or _fixed(_colors.white),
            'text': pick('text') or _fixed(_colors.black),
            'heading': pick('heading'), 'accent': pick('accent')}


def _screen_preset(preset):
    """The style as the screen build reads it: the palette resolved under
    `_screen`, which also makes `_gb_section` give the game blocks their screen
    colours in place of their print twins (`fill` rather than `print_fill`)."""
    out = dict(preset)
    out['_screen'] = screen_theme(preset)
    return out


# A page background for the screen PDF (#74 Phase 3b): a picture from the
# figure library laid under every body page, over the page colour (or `color`,
# when set) at `opacity`. A print interior without bleed would show a white
# edge round it, so print and press draw it only in a book with bleed (#74
# Phase 6a), out to the paper's edge.
PAGE_BACKGROUND_DEFAULTS = {'image': '', 'color': '', 'opacity': 1.0}
# Page furniture (#74 Phase 3b): `ornaments.FURNITURE` ids for the header bar,
# footer band and corner pieces of every body page ('' = none), and their
# colour on the screen PDF ('' = the palette's muted ink; print is always grey).
FURNITURE_DEFAULTS = {'header': '', 'footer': '', 'corner': '', 'color': ''}
# the parchment the app makes itself, so a style can ship with one
PARCHMENT = 'parchment.jpg'


def make_parchment(path, w=1275, h=1650, seed=74):
    """Write a parchment texture to `path`: soft blotches at three scales, a
    fine grain and darker edges, toned from a warm brown to cream. Pillow
    noise from a fixed seed, so it is the same file on every machine and there
    is no licence to check."""
    import random
    from PIL import Image, ImageFilter, ImageOps
    rng = random.Random(seed)

    def noise(gw, gh, blur=0):
        im = Image.frombytes('L', (gw, gh), rng.randbytes(gw * gh))
        im = im.resize((w, h), Image.BICUBIC)
        return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im

    tone = noise(5, 7, 40)
    tone = Image.blend(tone, noise(18, 24, 12), 0.4)
    tone = Image.blend(tone, noise(70, 92, 3), 0.25)
    tone = ImageOps.autocontrast(tone)
    grain = Image.frombytes('L', (w, h), rng.randbytes(w * h)).filter(ImageFilter.GaussianBlur(0.7))
    tone = Image.blend(tone, grain, 0.12)
    # darker towards the edges
    edge = Image.radial_gradient('L').resize((w, h), Image.BICUBIC)
    edge = edge.point(lambda v: max(0, v - 120) * 2)
    tone = Image.composite(Image.new('L', (w, h), 0), tone,
                           edge.point(lambda v: v * 0.6))
    tone = tone.point(lambda v: 150 + v * 0.41)
    img = ImageOps.colorize(tone, black='#6e5230', white='#f8f0dc')
    # written beside it and renamed into place: a start cut off mid-write
    # must not leave half a JPEG that every later start takes as made
    tmp = path + '.part'
    try:
        img.save(tmp, 'JPEG', quality=86)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def ensure_parchment():
    """The bundled parchment's path in the figure library, made if it is missing."""
    path = os.path.join(FIGURE_DIR, PARCHMENT)
    # made again when missing or unreadable (left half-written by an older
    # version cut off mid-write): it is the app's own file, never the user's
    if not os.path.exists(path) or picture_unreadable(path):
        os.makedirs(FIGURE_DIR, exist_ok=True)
        make_parchment(path)
    return path


_UPRIGHT_CACHE = {}


def _upright_cached(path):
    """(drawable, width, height) for a page background, kept for the file as
    it is now: it is painted on every page, and a turned photo was decoded
    afresh for each. An upright JPEG goes as its path, which ReportLab keys by
    name (it has no transparency to keep); anything else as one ImageReader,
    so its pixels are decoded once - a fresh reader per page decoded and
    hashed a full-size picture on every page of the book (bug hunt 37.7)."""
    from reportlab.lib.utils import ImageReader
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _UPRIGHT_CACHE:
        if len(_UPRIGHT_CACHE) >= 4:
            _UPRIGHT_CACHE.clear()
        src = _upright(path)
        ir = ImageReader(src)
        iw, ih = ir.getSize()
        jpeg = False
        if isinstance(src, str):
            with open(src, 'rb') as f:
                jpeg = f.read(3) == bytes((0xFF, 0xD8, 0xFF))
        _UPRIGHT_CACHE[key] = (src if jpeg else ir, iw, ih)
    return _UPRIGHT_CACHE[key]


def paint_background(canv, bg, x, y, pw, ph, cover=None):
    """A style's page background (`page_background`) over the rectangle
    (x, y, pw, ph): its colour, then its picture at its opacity, scaled to
    cover it (the page edge crops the overflow). The ebook's page art
    paints it too, so a page reads the same there as in print.

    `cover` (x, y, w, h), when given, is the rectangle the picture is scaled
    to cover and centred on instead: the trim with its bleed all round. A page
    with bleed on its outer edge only centred the picture off the trim, and
    the ebook (bleed both sides) cropped it 1/16" differently (bug hunt 47.7).

    Clipped to the rectangle: a spread's two pages are painted on one sheet,
    and the right page's picture spilled across the fold onto the left."""
    canv.saveState()
    clip = canv.beginPath()
    clip.rect(x, y, pw, ph)
    canv.clipPath(clip, stroke=0, fill=0)
    if bg['color'] is not None:
        canv.setFillColor(bg['color'])
        canv.rect(x, y, pw, ph, stroke=0, fill=1)
    if bg['path']:
        try:
            # upright, and its transparency kept: a phone photo printed
            # on its side and a PNG's clear pixels painted over the page
            # colour (bug hunt 35.5)
            ir, iw, ih = _upright_cached(bg['path'])
            cx, cy, cw, ch = cover or (x, y, pw, ph)
            s = max(cw / iw, ch / ih)
            w, h = iw * s, ih * s
            canv.setFillAlpha(bg['opacity'])
            # drawn once into a form the pages share: ReportLab hashes every
            # pixel of a reader to find its image again, which on a long book
            # was a full-size picture hashed per page (bug hunt 37.7)
            form = 'tsbg%x_%d_%d' % (abs(hash((bg['path'], id(ir)))),
                                     round(w * 100), round(h * 100))
            if not canv.hasForm(form):
                canv.beginForm(form, 0, 0, w, h)
                canv.drawImage(ir, 0, 0, width=w, height=h, mask='auto')
                canv.endForm()
            canv.translate(cx + (cw - w) / 2, cy + (ch - h) / 2)
            canv.doForm(form)
        except Exception:
            pass        # an unreadable picture: the page colour alone
    canv.restoreState()


def page_background_src(preset):
    """The picture a style lays under its screen pages, or ''."""
    return str(_section(preset, 'page_background').get('image') or '').strip()


def page_background_missing(preset):
    """The style's page-background picture when it is gone or unreadable (the
    pages are then set without it), else ''. The parchment is made on use."""
    src = page_background_src(preset)
    if not src or src == PARCHMENT:
        return ''
    path = _figure_asset_path(src)
    return src if not path or picture_unreadable(path) else ''


def page_background(preset):
    """A style's page background as {path, color, opacity}, or None (none set).

    The parchment is made on first use; any other missing or unreadable file
    leaves just the colour, if there is one."""
    pb = {**PAGE_BACKGROUND_DEFAULTS, **(preset.get('page_background') or {})}
    src = page_background_src(preset)
    path = None
    if src:
        if src == PARCHMENT:
            try:
                ensure_parchment()
            except OSError:
                pass
        path = _figure_asset_path(src)
        if path and picture_unreadable(path):
            path = None
    c = (pb.get('color') or '').strip()
    color = _fixed(_hex(c)) if re.fullmatch(r'#?(?:[0-9a-fA-F]{3}){1,2}', c) else None
    if not path and not color:
        return None
    try:
        opacity = max(0.0, min(float(pb.get('opacity', 1.0)), 1.0))
    except (TypeError, ValueError):
        opacity = 1.0
    return {'path': path, 'color': color, 'opacity': opacity}


def _screen_ink(theme):
    """colour -> colour for the screen canvas.

    A neutral (black, a grey, white) is the print ink of a black-on-white page,
    so it is moved to the same place between the palette's text colour (for
    black) and page colour (for white): a 30% grey caption reads as a muted
    tone on a dark page, a pale table tint as a panel a shade off the page. A
    chromatic colour, and any colour the style chose, is kept.
    """
    page, text = theme['page'], theme['text']

    def ink(c):
        if isinstance(c, FixedColor):
            return c
        if isinstance(c, str):
            c = _colors.toColor(c)
        if isinstance(c, (tuple, list)):
            if len(c) != 3:
                return c
            c = _colors.Color(*c)
        if not isinstance(c, _colors.Color) or isinstance(c, _colors.CMYKColor):
            return c
        r, g, b = c.red, c.green, c.blue
        if max(r, g, b) - min(r, g, b) > 0.02:
            return c
        t = (r + g + b) / 3.0               # 0 = black ink, 1 = white
        return _colors.Color(text.red + (page.red - text.red) * t,
                             text.green + (page.green - text.green) * t,
                             text.blue + (page.blue - text.blue) * t, c.alpha)
    return ink


def _screen_canvasmaker(theme):
    """A canvas that sets the book on the screen palette (see `_screen_ink`).

    ReportLab sends every colour a canvas or a text object sets through
    `_enforceColorSpace` (the press canvas uses it to force CMYK), so one hook
    reaches paragraph text, table rules and fills, ornaments and furniture
    alike; only the two grey setters skip it, so they are routed through it.
    `_ts_ink_off` turns the mapping off while a cover is painted: a cover keeps
    its own colours.
    """
    from reportlab.pdfgen import canvas as _canvas
    ink = _screen_ink(theme)

    class ScreenCanvas(_canvas.Canvas):
        def __init__(self, *a, **kw):
            _canvas.Canvas.__init__(self, *a, **kw)
            self._ts_ink_off = False
            me = self
            self._enforceColorSpace = lambda c: c if me._ts_ink_off else ink(c)

        def setFillGray(self, gray, alpha=None):
            self.setFillColor((gray, gray, gray), alpha=alpha)

        def setStrokeGray(self, gray, alpha=None):
            self.setStrokeColor((gray, gray, gray), alpha=alpha)

    return ScreenCanvas


def _neutral_to_k(color):
    """The colour interior's rule (#75b): a neutral colour - black, a grey,
    white - becomes K-only CMYK, so body text and rules lie down in one ink and
    can't mis-register; anything chromatic is left as it was set, for the
    printer's own colour management to convert (a naive RGB-to-CMYK here would
    only shift the art's colours)."""
    if isinstance(color, (tuple, list)):        # the canvas passes these raw
        color = (_colors.CMYKColor(*color) if len(color) == 4
                 else _colors.Color(*color))
    elif not isinstance(color, _colors.Color):
        color = _colors.toColor(color)
    if isinstance(color, _colors.CMYKColor):
        return color                  # set as inks already (a rich black is meant)
    r, g, b = color.red, color.green, color.blue
    if max(r, g, b) - min(r, g, b) > 0.004:
        return color
    lum = (r + g + b) / 3.0
    return _colors.CMYKColor(0, 0, 0, round(1 - lum, 4), alpha=getattr(color, 'alpha', 1))


def _press_canvasmaker(pw, ph, colour=False):
    """A canvas that emits what a printer wants, and refuses what it doesn't.

    `colour=True` is the colour interior's canvas (#75b, a book printed on a
    colour paper): it keeps colour rather than refusing it, and still turns
    every neutral into K-only (`_neutral_to_k`), so black text stays one ink.

    Two things happen here that can't be done after the fact:

    * `enforceColorSpace='cmyk'` — ReportLab converts every grey to **K-only**
      CMYK and raises on anything chromatic. That is the whole point: an RGB
      black (`0 0 0 rg`) is what makes a POD printer lay down four inks under
      body text and produce the muddy, mis-registered page authors complain
      about. Our interiors are black and grey throughout, so the conversion is
      exact — no colour is approximated, and a style that ever introduced a
      chromatic colour raises rather than being silently converted.
    * `TrimBox`/`BleedBox` — declared equal to the page, which is the truth for
      an interior with no bleed, and is what a prepress check looks for first.
      A book with bleed sets both again on every page (`BookDoc.handle_pageBegin`),
      the trim in from the outer edge, top and bottom.

    Links are dropped: PDF/X forbids annotations inside the trim box, and a URL
    you cannot click is nothing on paper. The words survive, the annotation
    doesn't.
    """
    from reportlab.pdfgen import canvas as _canvas

    class PressCanvas(_canvas.Canvas):
        _ts_colour = colour

        def __init__(self, *a, **kw):
            kw['enforceColorSpace'] = None if colour else 'cmyk'
            kw['trimBox'] = (0, 0, pw, ph)
            kw['bleedBox'] = (0, 0, pw, ph)
            _canvas.Canvas.__init__(self, *a, **kw)
            if colour:
                self._enforceColorSpace = _neutral_to_k

        if colour:
            # the grey setters skip `_enforceColorSpace`; route them through it
            def setFillGray(self, gray, alpha=None):
                self.setFillColor((gray, gray, gray), alpha=alpha)

            def setStrokeGray(self, gray, alpha=None):
                self.setStrokeColor((gray, gray, gray), alpha=alpha)

        def linkURL(self, url, *a, **kw):
            # The footnote measuring pass finds each reference by its marker
            # link (`_footnote_pages`); that build is read back and thrown
            # away, never printed (bug hunt 30.1).
            if str(url).startswith(_FN_SCHEME):
                _canvas.Canvas.linkURL(self, url, *a, **kw)

        def linkRect(self, *a, **kw):
            pass

        def linkAbsolute(self, *a, **kw):
            pass

    return PressCanvas


_INBOOK_LINK_RE = re.compile(r'<a href="#([^"]*)">(.*?)</a>', re.S)


def _inbook_anchors(chapters):
    """Every `#anchor` this book plants a destination for: its chapters, its
    headings and the writer's own `{#name}` (`manuscript.book_targets`)."""
    return set(_ms_targets(chapters)['where'])


def _unlink_dead(text, known, dead):
    """Drop the `<a href="#…">` wrapper wherever `#…` is not a known anchor.

    The link text stays put; only the link goes. Every dead target is recorded
    in `dead` so preflight can name it.
    """
    def repl(m):
        if m.group(1) in known:
            return m.group(0)
        dead.append('#' + m.group(1))
        return m.group(2)
    return _INBOOK_LINK_RE.sub(repl, text)


# a block's attributes the PDF sets as inline Markdown (a quote's source, a
# table's caption, a sidebar's or read-aloud box's title, a stat block's count
# and challenge rating)
_MD_ATTRS = frozenset({'source', 'caption', 'title', 'count', 'cr'})


def _resolve_inbook_links(chapters):
    """Unlink `#anchor` links this book has no destination for.

    ReportLab treats an unresolved internal destination as fatal, so one typo'd
    or stale anchor — a `#chapter-12` in a ten-chapter book, a title slug left
    behind when the chapter was renamed — cost the writer the whole PDF, with an
    error naming neither the link nor the chapter. The EPUB has always reported
    these in preflight instead of failing; the PDF now agrees. The link text
    stays put, only the link is dropped, and every dead target is returned so
    preflight can name it.

    Matter pages carry the same links (an Also By page pointing at its chapters
    is the usual case) and are unlinked the same way — see `_matter_page` — so a
    renamed chapter can't kill the build from the front matter either.

    Note references are still `<note …/>` markers at this point and are turned
    into links later, so they are never seen — and never unlinked — here.
    """
    known = _inbook_anchors(chapters)
    dead = []

    def fix(text, _ch):
        return _unlink_dead(text, known, dead)

    out = _ms_map_texts(chapters, fix)
    # The block walk above covers what a chapter prints in its body; the note
    # definitions (already inlined) and a block's own attributes (a quote's
    # source, a table's caption: still raw Markdown, inlined when the block
    # is drawn) print too, and one dead link there failed the whole save.
    def raw_fix(m):
        target = m.group(2)
        if not target.startswith('#') or target[1:] in known:
            return m.group(0)
        dead.append(target)
        return m.group(1)

    for ch in out:
        # a piece's byline and a `#>` tagline are raw Markdown too, inlined
        # under the title (bug hunt 30.2, 31.1)
        for key in ('byline', 'tagline'):
            if isinstance(ch.get(key), str) and '](#' in ch[key]:
                ch[key] = _ms_link_sub(raw_fix, ch[key])
        if ch.get('notes'):
            ch['notes'] = [dict(n, text=_unlink_dead(n.get('text') or '', known, dead))
                           for n in ch['notes']]
        blocks = ch.get('blocks') or []
        for i, b in enumerate(blocks):
            if b[0] != 'doc_block' or len(b) < 3 or not isinstance(b[2], dict):
                continue
            attrs = b[2]
            # only the attributes drawn as Markdown: a poem's title (or a
            # picture's src) prints as typed, and `[Draft](#x)` there is text
            md = _MD_ATTRS - ({'title'} if attrs.get('_type') == 'poem' else set())
            new = {k: (_ms_link_sub(raw_fix, v)
                       if k in md and isinstance(v, str) and '](#' in v else v)
                   for k, v in attrs.items()}
            if new != attrs:
                blocks[i] = b[:2] + (new,) + tuple(b[3:])
    return out, dead


def _coverless(meta):
    """The same book with no cover page, for any build bound for a printer."""
    return dict(meta, cover_mode='none', cover_image='')


class DoesNotFit(ValueError):
    """Something bigger than a page's text area: ReportLab's own message names
    a Python object and a frame, which tells a writer nothing."""


_FLOWABLE_WORDS = {'Spacer': 'A space', 'SceneBreak': 'A scene break',
                   'Paragraph': 'A line of text', 'FigureImage': 'A picture',
                   'Table': 'A table', 'KeepTogether': 'A picture with its caption'}


def _does_not_fit(exc):
    msg = str(exc)
    page = re.search(r'too large on page (\d+)', msg)
    kind = re.search(r'<(\w+) at 0x', msg)
    what = _FLOWABLE_WORDS.get(kind.group(1) if kind else '', 'Something')
    where = f' on page {page.group(1)}' if page else ''
    return DoesNotFit(
        f'{what}{where} doesn’t fit in the room a page has for text, so the book '
        f'can’t be set. Usually the style leaves too little: the page size against '
        f'its margins, the chapter sink, or a space or type size set very large.')


def build_pdf(manuscript, preset, out_path, meta, press=False, screen=False):
    """Build the interior. `press=True` asks for the press-ready variant,
    `screen=True` for the colour screen PDF (the style's screen palette and
    screen colours, no cover-less trimming; see `_screen_canvasmaker`).

    A press build that hits a colour it cannot express falls back to a normal
    one and says so in `press_error`, because a book that builds in RGB beats
    a book that doesn't build. The fallback is still a print edition: no cover
    (the page count it reports is what a spine gets cut from), no links, form
    fields flattened - only the CMYK conversion is let go.
    """
    _use_lang(meta)
    try:
        _FLOOR.size = float(preset.get('min_text_size') or 0)
    except (TypeError, ValueError):
        _FLOOR.size = 0
    # Laid out beside the real name and moved over it once the last pass is
    # done: the passes rewrite the file, and a download (or a reader opening
    # it from the folder) mid-build got an empty or half-made edition.
    part = out_path + '.part'
    _SCRATCH.files = []
    # what the page map was set from, taken before the passes start
    key = _ms_page_map_key(manuscript.get('chapters'))
    try:
        res = _build_pdf_variant(manuscript, preset, part, meta, press, screen)
        _replace_retrying(part, out_path)
        if isinstance(res, dict):
            res['print_pages_key'] = key
        return res
    finally:
        # the passes' scratch PDFs and the cropped cover, which a pass that
        # failed (a layout error in the contents pass) left in the temp folder
        for f in [part] + (getattr(_SCRATCH, 'files', None) or []):
            try:
                if f:
                    os.remove(f)
            except OSError:
                pass
        _SCRATCH.files = []


_SCRATCH = threading.local()


def _scratch_add(path):
    """A temp file this build made, removed when it ends however it ends."""
    if path:
        if getattr(_SCRATCH, 'files', None) is None:
            _SCRATCH.files = []
        _SCRATCH.files.append(path)


def _scratch_mkstemp(suffix):
    fd, tmp = tempfile.mkstemp(suffix=suffix)
    _scratch_add(tmp)
    return fd, tmp


def _replace_retrying(src, dst, tries=20):
    """os.replace, waiting a moment while Windows has `dst` open elsewhere."""
    import time
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)


def _build_pdf_variant(manuscript, preset, out_path, meta, press, screen):
    try:
        if screen:
            return _build_pdf(manuscript, _screen_preset(preset), out_path, meta,
                              screen=True)
        if not press:
            return _build_pdf(manuscript, preset, out_path, meta)
        try:
            return _build_pdf(manuscript, preset, out_path, meta, press=True)
        except ValueError as exc:
            if 'color' not in str(exc).lower():
                raise
            # Still the print edition, only not forced to CMYK: the colour
            # interior's press canvas keeps the colour it met, and still
            # flattens form fields, drops links and declares the trim (bug
            # hunt 30.6 - the plain build put live fields in a print package)
            res = _build_pdf(manuscript, preset, out_path,
                             dict(_coverless(meta), colour_interior=True), press=True)
            res['press'] = res['colour'] = False
            res['press_error'] = str(exc)
            return res
    except LayoutError as exc:
        raise _does_not_fit(exc) from exc
    finally:
        _FLOOR.size = 0


def _build_pdf(manuscript, preset, out_path, meta, press=False, screen=False):
    fonts = register_fonts(preset)
    st = _styles(preset, fonts)
    head_font = fonts.get('display') or fonts['regular']

    # A copy, not an edit in place: app.py parses once and builds both outputs
    # from the same structure, and the EPUB resolves its own links.
    fixed_chapters, dead_links = _resolve_inbook_links(manuscript['chapters'])
    manuscript = dict(manuscript, chapters=fixed_chapters)

    # Matter pages are rebuilt on every layout pass (footnote measuring, TOC),
    # so their dead targets are collected in a set — a broken anchor is one
    # broken anchor however many times the story gets built.
    _known_anchors = _inbook_anchors(fixed_chapters)
    _matter_dead = set()

    def matter_unlink(markup):
        found = []
        out = _unlink_dead(markup, _known_anchors, found)
        _matter_dead.update(found)
        return out

    cover = None
    cover_path = None            # temp image path to clean up (image mode only)
    if press:
        # A press interior carries no cover: KDP and IngramSpark both want the
        # cover as its own file, and a designed cover is chromatic by nature —
        # it would be the one thing in the book the CMYK canvas refused.
        meta = _coverless(meta)
    if meta.get('cover_mode') == 'designed' and meta.get('cover_template_data'):
        ctpl = meta['cover_template_data']
        cover = {'mode': 'designed',
                 'template': ctpl,
                 'fonts': _register_cover_fonts(ctpl, fonts)}
    else:
        cover_path = _prepare_cover(meta, preset)
        _scratch_add(cover_path)
        if cover_path:
            cover = {'mode': 'image',
                     'path': cover_path,
                     'overlay': meta.get('cover_overlay', False),
                     'color': meta.get('cover_color', 'light'),
                     'title_font': fonts.get('bold', fonts['regular']),
                     # the author in the regular face, as the wrap sets it
                     # (image_cover_fonts): the display face lost letters the
                     # wrap printed
                     'author_font': fonts['regular']}

    # full-bleed pages (#74 Phase 6a): print only; a screen PDF is read on a
    # screen, where the page edge is the edge and nothing is trimmed off
    bleed_on = bool(meta.get('bleed')) and not screen
    # a colour interior (#75b): the press PDF keeps colour, black stays K-only
    colour = bool(press and meta.get('colour_interior'))
    if bleed_on:
        preset = dict(preset, _bleed=True)
    # the book's page designs (#74 Phase 6b), for `~~~ page src=` to find
    if meta.get('page_designs'):
        preset = dict(preset, _page_designs=meta['page_designs'])

    m       = preset['margins']
    avail_w = (preset['trim']['w'] - m['inside'] - m['outside']) * inch
    hyph    = _pyphen.Pyphen(lang='en_US') if (preset['body'].get('hyphenate') and _HAVE_PYPHEN) else None

    text_h = (preset['trim']['h'] - m['top'] - m['bottom']) * inch
    foot_notes = (preset.get('endnotes', {}).get('placement', 'end') == 'foot'
                  and any(ch.get('notes') for ch in manuscript['chapters']))
    fn_reserve, fn_assign, unplaced_notes = {}, {}, []
    fn_cites = _note_cites(manuscript['chapters']) if foot_notes else {}
    fn_flow = _footnote_flowables(manuscript['chapters'], preset, fonts, st)         if foot_notes else {}

    cover_flags = {}

    def _make_doc(path):
        doc = BookDoc(path, preset, meta, head_font, cover=cover,
                      bleed=BLEED_IN * inch if bleed_on else 0,
                      title=meta.get('title', ''), author=meta.get('author', ''))
        doc._cover_flags = cover_flags
        doc._fn_reserve, doc._fn_assign, doc._fn_flow = fn_reserve, fn_assign, fn_flow
        doc._fn_cites = fn_cites
        if press:
            doc._press_canvas = _press_canvasmaker(*doc.pagesize, colour=colour)
        elif screen:
            doc._screen = preset['_screen']
        if screen or bleed_on:
            doc._background = page_background(preset)
        if not screen:
            doc._figure_dpi = {}            # filled as the figures are drawn (35.11)
        return doc

    # page references (#74 Phase 5b): what the last pass found, for the next
    has_refs, dead_refs = _page_refs_wanted(manuscript['chapters'], meta)
    # the Book settings' matter pages print page references too (39.6)
    _m_known = _ms_targets(manuscript['chapters'])['where']
    for _sec in _matter.present(meta):
        for _m in _MS_PAGEREF_TAG_RE.finditer(_ms_inline_raw(meta[_sec['key']], False)):
            if _m.group(1) in _m_known:
                has_refs = True
            else:
                dead_refs.append('#' + _m.group(1))
    found_refs = {'refs': None}

    def _refs_of(doc):
        return _refs_found(doc) if has_refs else None

    def _resolve_foot(make_toc=None):
        """Measure and plan the footnotes, with the TOC already in place.

        The contents pages shift every page number after them, so measuring
        without them would put every note one spread out.
        """
        probe = {}

        def _measure(reserve, assign):
            fd, tmp = _scratch_mkstemp('.pdf')
            os.close(fd)
            probe.clear()
            story = _build_story(manuscript, preset, meta, fonts, st, head_font,
                                 has_cover=bool(cover), avail_w=avail_w, hyph=hyph,
                                 fn_measure=True, fn_probe=probe,
                                 toc_flowables=make_toc() if make_toc else None,
                                 matter_unlink=matter_unlink,
                                 refs=found_refs['refs'])
            d = _make_doc(tmp)
            d._fn_reserve, d._fn_assign = reserve, assign
            d.build(story)
            probe['#noteless'] = d._noteless
            probe['#plated'] = dict(d._plated)
            return tmp
        found_reserve, found_assign, homeless, pieces = _resolve_footnotes(
            _measure, manuscript['chapters'], preset, fonts, st, avail_w, text_h,
            probe=probe)
        fn_reserve.clear(); fn_reserve.update(found_reserve)
        fn_assign.clear(); fn_assign.update(found_assign)
        fn_flow.update(pieces)                  # the parts of notes that run on
        unplaced_notes.clear(); unplaced_notes.extend(homeless)

    has_index = _bookindex.wanted(
        _apply_index_markers(manuscript['chapters'], meta)[1], meta)
    unsettled = False

    if foot_notes and not meta.get('include_toc'):
        try:
            _resolve_foot()
        except ImportError:
            # no PyMuPDF: keep the notes, at the back, rather than lose them
            preset = dict(preset)
            preset['endnotes'] = dict(preset.get('endnotes', {}), placement='end')
            foot_notes = False

    if meta.get('include_toc'):
        # Pass 1 — no TOC, just capture chapter positions
        fd, tmp = _scratch_mkstemp('.pdf')
        os.close(fd)
        story1 = _build_story(manuscript, preset, meta, fonts, st, head_font,
                              has_cover=bool(cover), avail_w=avail_w, hyph=hyph,
                              matter_unlink=matter_unlink)
        doc1 = _make_doc(tmp)
        doc1.build(story1)
        body_start = doc1._body_start or 1
        entries    = doc1._toc_entries
        index      = _index_found(doc1) if has_index else None
        refs       = found_refs['refs'] = _refs_of(doc1)
        try:
            os.remove(tmp)
        except OSError:
            pass

        # The contents count pages as the folios do, from the first chapter
        # opener: the contents pages themselves come before it and shift
        # nothing that is counted.
        if foot_notes:
            try:
                # a fresh TOC per pass: platypus flowables carry layout state, and
                # a list already drawn once comes out blank the second time
                _resolve_foot(lambda: _build_toc(entries, body_start, avail_w,
                                                 preset, fonts, st))
            except ImportError:
                preset = dict(preset)
                preset['endnotes'] = dict(preset.get('endnotes', {}), placement='end')
                foot_notes = False

        # Pass 2 — with TOC injected. Pass 1 was set without the contents and
        # without the room footnotes take, so a chapter can land on another
        # page here than it did there: set the contents again from where this
        # pass put things, until what they say is where things are.
        for _settle in range(4 if has_refs else 3):
            story2 = _build_story(manuscript, preset, meta, fonts, st, head_font,
                                   has_cover=bool(cover), avail_w=avail_w, hyph=hyph,
                                   toc_flowables=_build_toc(entries, body_start, avail_w,
                                                            preset, fonts, st),
                                   matter_unlink=matter_unlink, index=index, refs=refs)
            doc2 = _make_doc(out_path)
            doc2.build(story2)
            said = _toc_folios(entries, body_start)
            entries, body_start = doc2._toc_entries, doc2._body_start or 1
            listed, index = index, (_index_found(doc2) if has_index else None)
            printed, refs = refs, _refs_of(doc2)
            if (_toc_folios(entries, body_start) == said and index == listed
                    and refs == printed):
                break
        else:
            # out of passes: what this one printed may not be where things are
            unsettled = (has_refs or has_index) and (index != listed or refs != printed)
        page_count = doc2.page
        unplaced_notes.extend(_notes_not_drawn(fn_flow, doc2._fn_drawn))
        final_doc = doc2
    else:
        index = refs = None
        if has_index or has_refs:
            # a pass to learn each marker's page; the index is the last thing
            # in the book, so the pass that sets it puts them where this did
            fd, tmp = _scratch_mkstemp('.pdf')
            os.close(fd)
            probe_doc = _make_doc(tmp)
            probe_doc.build(_build_story(manuscript, preset, meta, fonts, st, head_font,
                                         has_cover=bool(cover), avail_w=avail_w,
                                         hyph=hyph, matter_unlink=matter_unlink,
                                         refs=found_refs['refs']))
            index = _index_found(probe_doc) if has_index else None
            refs = _refs_of(probe_doc)
            try:
                os.remove(tmp)
            except OSError:
                pass
        # a page number printed can move what it counts (a line runs longer):
        # set the book again until what it prints is where things are
        for _settle in range(4 if has_refs else 1):
            story = _build_story(manuscript, preset, meta, fonts, st, head_font,
                                 has_cover=bool(cover), avail_w=avail_w, hyph=hyph,
                                 matter_unlink=matter_unlink, index=index, refs=refs)
            doc = _make_doc(out_path)
            doc.build(story)
            printed, refs = refs, _refs_of(doc)
            listed, index = index, (_index_found(doc) if has_index else None)
            if refs == printed and index == listed:
                break
        else:
            unsettled = (has_refs or has_index) and (index != listed or refs != printed)
        page_count = doc.page
        unplaced_notes.extend(_notes_not_drawn(fn_flow, doc._fn_drawn))
        final_doc = doc
    if cover_path:
        try:
            os.remove(cover_path)
        except OSError:
            pass
    try:
        unembedded = unembedded_fonts(out_path) or []
    except Exception:                       # a check, never a reason to fail
        unembedded = []
    return {
        'page_count':     page_count,
        # the pages a printer binds: the cover page a proof opens with is the
        # cover's own file at the printer, not a leaf of the book
        'interior_pages': max(page_count - (2 if cover else 0), 0),
        'notes_unplaced': len(set(unplaced_notes)),
        # where each chapter opens (its 1-based place: page), for the preview
        # to stop before chapters it lays out only for the contents' sake
        'chapter_pages':  {e['idx']: e['page'] for e in final_doc._toc_entries
                           if e.get('idx') is not None and 'heading' not in e},
        # each folio and the chapter block it shows (23.11): an ebook built
        # from the same manuscript lists these pages (epub `print_pages`)
        'print_pages':    _print_pages(final_doc),
        # the page references or the index still moved on the last pass
        'refs_unsettled': unsettled,
        'dead_links':     dead_links + dead_refs + sorted(_matter_dead),
        'font_family':    fonts['family'],
        'font_fallback':  fonts['fallback'],
        'font_details':   fonts['details'],
        'fonts_embedded': not fonts['fallback'] and not unembedded,
        'fonts_unembedded': unembedded or [],
        'figures_missing': figures_missing(manuscript, preset),
        # blocks whose closing ~~~ is missing: [(line, type)] (closed at the
        # next opening fence or chapter heading, or the end of the book)
        'blocks_unclosed': list(manuscript.get('blocks_unclosed') or []),
        # notes defined twice / never defined / never cited, and anchors
        # written twice (39.1, 39.9, 39.13); the page references' own row is
        # `dead_links`
        'ref_issues':     dict(manuscript.get('ref_issues') or {}, pagerefs=[]),
        'scene_image_missing': scene_image_missing(preset),
        # a page background printed only with bleed (or on screen): its
        # picture gone or unreadable leaves the colour, or white, unannounced
        'page_background_missing': (
            page_background_missing(preset) if (bleed_on or screen) else ''),
        'cover_template_gone': (meta.get('cover_template') or '?')
                               if meta.get('cover_mode') == 'designed'
                               and not meta.get('cover_template_data') else '',
        'cover_glyphs_missing': (cover_glyphs_missing(meta, cover['fonts'])
                                 if cover and cover.get('mode') == 'designed' else ''),
        'text_glyphs_missing': text_glyphs_missing(manuscript, fonts, head_font, meta),
        'cover_fonts_missing': cover_fonts_missing(cover['template'])
                               if cover and cover.get('mode') == 'designed' else [],
        'cover_art_missing': cover_art_missing(cover['template'])
                             if cover and cover.get('mode') == 'designed' else [],
        'press':          bool(press),
        'colour':         colour,              # a colour interior's press PDF (#75b)
        'screen':         bool(screen),
        'has_cover':      cover is not None,
        'cover_overflow': bool(cover_flags.get('over')),
        'bleed':          bleed_on,
        # figures asking for the paper's edge in a print book without bleed,
        # set inside the margins instead
        'bleed_wanted':   [] if (bleed_on or screen) else bleed_figures(manuscript),
        # interior pictures printing soft: [(src, dpi, (w, h) px)], lowest first
        # (whole dpi, rounded down: 199.5 shows as 199, under the 200 cutoff)
        'figures_soft':   sorted(((k, int(v[0]), v[1]) for k, v in
                                  (getattr(final_doc, '_figure_dpi', None) or {}).items()
                                  if v[0] < FIGURE_SOFT_DPI), key=lambda r: r[1]),
        # designed pages (#74 Phase 6b): ones placed that the book has no
        # design for, and, in a print book without bleed, the ones placed
        # (each printed to the trim, so a cut that wanders shows white)
        'pages_missing':  pages_missing(manuscript, meta),
        'pages_incomplete': pages_incomplete(manuscript, meta, preset.get('trim')),
        'pages_bleed_wanted': [] if (bleed_on or screen) else
                              pages_to_edge(manuscript, meta, preset),
        'pages_bleed_short': pages_short_of_bleed(manuscript, meta, preset)
                             if (bleed_on and not screen) else [],
        # a picture book (#75b-2): its own page-count check, and the spreads
        # whose pictures cross the fold (what a paperback's binding swallows)
        'picture_book':   bool(meta.get('picture_book')),
        'binding':        meta.get('print_binding') or '',
        'fold_art':       spreads_across_fold(manuscript, meta, preset)
                          if meta.get('picture_book') else [],
    }


def spreads_across_fold(ms, meta, preset):
    """The spreads a book places with a picture or drawing across the fold."""
    import wrap_design, page_plan
    tw, th = preset['trim']['w'], preset['trim']['h']
    out = []
    for name in page_blocks(ms):
        d = wrap_design.find_page(meta.get('page_designs') or [], name)
        if d is not None and name not in out and page_plan.art_across_fold(d, tw, th):
            out.append(name)
    return out


def pages_to_edge(ms, meta, preset):
    """The page designs a book places whose colour or pictures reach the trim."""
    import wrap_design
    tw, th = preset['trim']['w'], preset['trim']['h']
    out = []
    for name in page_blocks(ms):
        d = wrap_design.find_page(meta.get('page_designs') or [], name)
        if d is not None and name not in out and wrap_design.reaches_edge(
                d, wrap_design.design_geometry(d, tw, th)):
            out.append(name)
    return out


def pages_incomplete(ms, meta, trim=None):
    """[(design name, what, [names])] for each page design the book places that
    prints without part of itself: a text box whose font has left the library
    is skipped, a picture whose file has gone likewise. The design was there,
    so the page passed - and printed without its text. With the book's `trim`
    ({'w', 'h'}), text that runs off the page is named too (bug hunt 47.4)."""
    import wrap_design
    out, seen = [], set()
    for name in page_blocks(ms):
        d = wrap_design.find_page(meta.get('page_designs') or [], name)
        if d is None or name in seen:
            continue
        seen.add(name)
        for what, names in wrap_design.missing(d):
            out.append((name, what, names))
        if trim:
            try:
                g = wrap_design.design_geometry(d, float(trim['w']), float(trim['h']))
                off = wrap_design.text_off_page(d, g)
            except Exception:
                off = []
            if off:
                out.append((name, 'Text runs off the page, where it is cut - make it '
                                  'smaller or shorter in the page designer', off))
        # letters a text box's font has no glyph for print blank, and the
        # book's own glyph scan never reads a design (bug hunt 51.3)
        try:
            chars = wrap_design.glyphs_missing(d)
        except Exception:
            chars = ''
        if chars:
            out.append((name, 'Letters its fonts lack, which print blank - pick a font '
                              'that has them in the page designer', list(chars)))
    return out


def pages_short_of_bleed(ms, meta, preset):
    """[(design name, [element names])] for the designed pages of a book built
    with bleed whose pictures or shapes reach the trim but stop there: the
    page has its bleed, the art doesn't, and a cut that wanders shows a white
    sliver (bug hunt 51.2). Only the sides a page bleeds on count: its outer
    one (either, for a page that can fall on both), the top and the bottom."""
    import wrap_design
    tw, th = preset['trim']['w'], preset['trim']['h']
    out, seen = [], set()
    for ch in ms.get('chapters', []):
        for block in ch.get('blocks', []):
            if not (block[0] == 'doc_block' and len(block) >= 3
                    and block[2].get('_type') == 'page'):
                continue
            name = (block[2].get('src') or '').strip()
            d = wrap_design.find_page(meta.get('page_designs') or [], name)
            if d is None:
                continue
            side = page_side(block[2])
            sides = ('lrtb' if wrap_design.is_spread(d) or side == 'any'
                     else 'rtb' if side == 'right' else 'ltb')
            if (name, sides) in seen:
                continue
            seen.add((name, sides))
            try:
                short = wrap_design.short_of_bleed(
                    d, wrap_design.design_geometry(d, tw, th), sides)
            except Exception:
                short = []
            if short:
                out.append((name, short))
    return out


def pages_missing(ms, meta):
    """The names `~~~ page src=` uses that the book has no page design for."""
    import wrap_design
    designs = meta.get('page_designs') or []
    out = []
    for name in page_blocks(ms):
        label = name or '(no src)'
        if wrap_design.find_page(designs, name) is None and label not in out:
            out.append(label)
    return out
