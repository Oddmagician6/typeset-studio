"""Regressions since 1.16.2 stay fixed  (run: python test_regressions9_bughunt.py).

Joint bug hunt, round 9, section 37 (regressions since 1.16.2):

    37.3  bold-italic around part of a link leaves well-formed markup
    37.4  a dark 16-bit grey scan prints dark whatever its brightest sample
    37.5  a `{#name}` at a verse line's end stays on that line
    37.7  a page background is decoded once per build, not once per page
    37.8  a PNG with a bad IDAT checksum, or a GIF with a damaged later
          frame, is no picture
    37.10 multiline Word alt text stays alt text, not a printed caption
    37.12 an escaped `\\]` after an unmatched `[` leaves the byline alone
    37.13 a figure at 199.5 dpi is flagged under the 200 dpi cutoff

The rich editor's side of 37.12 is in test_rich_editor.js `bh37-*`.
"""

import copy, io, os, shutil, sys, tempfile, zipfile
import xml.dom.minidom

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import logging; logging.disable(logging.CRITICAL)

fails = []
def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  ' + str(detail)) if not cond else ''))
    if not cond:
        fails.append(name)


TMP = tempfile.mkdtemp(prefix='ts-bh37-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
import engine
import epub
import manuscript
import fitz
from PIL import Image
from reportlab.pdfgen import canvas as rl_canvas

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PARA = ('The tide came in over the stones while the bell kept its silence, and the '
        'keeper counted the hours by the gulls that settled on the rail. ') * 3
BSL = chr(92)
PRESET = copy.deepcopy(A.load_preset('classic-literary'))


def build(md, name, preset=None, **meta):
    out = os.path.join(TMP, name + '.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), preset or PRESET, out,
                           dict(META, **meta))
    return out, res


def png_bytes(im):
    b = io.BytesIO()
    im.save(b, 'PNG')
    return b.getvalue()


def well_formed(frag):
    try:
        xml.dom.minidom.parseString('<r>' + frag + '</r>')
        return True
    except Exception:
        return False


# ---- 37.3 -------------------------------------------------------------------
print('37.3 bold-italic around part of a link')
for md in ('***[Map***](https://example.test)', '___[Map___](https://example.test)',
           '**[Map**](https://example.test)'):
    pdf_m = manuscript._inline(md, False)
    ep_m = epub._md_emph_to_html(md)
    check(f'{md}: PDF markup is well formed', well_formed(pdf_m), pdf_m)
    check(f'{md}: EPUB caption is well formed', well_formed(ep_m), ep_m)
check('a whole link in bold-italic still is',
      manuscript._inline('***[Map](https://x.test)***', False)
      == '<b><i><a href="https://x.test">Map</a></i></b>',
      manuscript._inline('***[Map](https://x.test)***', False))
md = ('# One\n\n' + PARA + '\n\n~~~ table caption="***[Map***](https://example.test)"\n'
      'A | B\n1 | 2\n~~~\n')
ep = os.path.join(TMP, 'cap.epub')
epub.build_epub(manuscript.parse_markdown(md), PRESET, ep, dict(META))
bad = []
with zipfile.ZipFile(ep) as z:
    for n in z.namelist():
        if n.endswith('.xhtml'):
            try:
                xml.dom.minidom.parseString(z.read(n))
            except Exception as e:
                bad.append((n, str(e)))
check('every EPUB page with that caption parses', not bad, bad)

# ---- 37.4 -------------------------------------------------------------------
print('37.4 a dark 16-bit grey scan')
shades = []
for top in (255, 256):
    im = Image.new('I;16', (40, 40), 40)
    im.putpixel((0, 0), top)
    p = os.path.join(FIG, f'dark{top}.png')
    im.save(p)
    out = engine._upright(p)
    shades.append((out.getpixel((10, 10)), out.getpixel((0, 0))))
check('peaking at 255 it stays near black', shades[0][0] <= 2 and shades[0][1] <= 2, shades)
check('and prints as peaking at 256 does', shades[0] == shades[1], shades)
im = Image.new('I;16', (10, 10), 32768)
p = os.path.join(FIG, 'mid.png')
im.save(p)
check('a mid grey is still mid grey', abs(engine._upright(p).getpixel((5, 5)) - 128) <= 2)

# ---- 37.5 -------------------------------------------------------------------
print('37.5 an anchor at a verse line\'s end')
tag = engine._anchor_tag('spot')
check('it goes before the line break, not after the next word',
      engine._anchors_after_word('last word' + tag + '<br/>Another line')
      == 'last word' + tag + '<br/>Another line',
      engine._anchors_after_word('last word' + tag + '<br/>Another line'))
check('mid-line it still moves to the end of its word',
      engine._anchors_after_word(tag + 'Word more<br/>x') == 'Word' + tag + ' more<br/>x')
# in a built poem, a link to it lands on the first line, above the second
# (the next line's first word is where it went, and onto the next page when
# that line started one)
md = ('# One\n\nIntro.\n\n~~~ poem\nfirst last word{#spot}\nAnother line\nthird\n~~~\n\n'
      'See [there](#spot).\n')
pdf, res = build(md, 'poem')
with fitz.open(pdf) as doc:
    ys = {w[4]: (w[1], w[3]) for pg in doc for w in pg.get_text('words')}
    to = [l['to'].y for pg in doc for l in pg.get_links() if l.get('kind') == fitz.LINK_GOTO]
check('the link lands on the first line',
      to and abs(to[0] - ys['word'][0]) < abs(to[0] - ys['Another'][0]),
      (to, ys.get('word'), ys.get('Another')))

# ---- 37.7 -------------------------------------------------------------------
print('37.7 a page background decoded once')
bgp = os.path.join(FIG, 'bg.png')
with open(bgp, 'wb') as f:
    f.write(png_bytes(Image.new('RGBA', (300, 400), (200, 180, 120, 160))))
engine._UPRIGHT_CACHE.clear()
a = engine._upright_cached(bgp)
b = engine._upright_cached(bgp)
check('the same reader comes back for every page', a[0] is b[0] and a[1:] == (300, 400), a)
from reportlab.lib.utils import ImageReader
check('a PNG goes as a reader (its alpha kept)', isinstance(a[0], ImageReader))
jp = os.path.join(FIG, 'bg.jpg')
Image.new('RGB', (300, 400), (90, 120, 160)).save(jp, 'JPEG')
check('an upright JPEG goes as its path', engine._upright_cached(jp)[0] == jp)
calls = []
real = ImageReader.getRGBData
def counted(self):
    calls.append(1)
    return real(self)
ImageReader.getRGBData = counted
try:
    bg = {'path': bgp, 'color': None, 'opacity': 1.0}
    cv = rl_canvas.Canvas(os.path.join(TMP, 'bg.pdf'), pagesize=(100, 100))
    for page in range(5):
        engine.paint_background(cv, bg, 0, 0, 100, 100)
        cv.showPage()
        if not page:
            after_first = len(calls)
    cv.save()
finally:
    ImageReader.getRGBData = real
check('its pixels are read for the first page only', after_first and len(calls) == after_first,
      (after_first, len(calls)))
with fitz.open(os.path.join(TMP, 'bg.pdf')) as doc:
    shade = [tuple(pg.get_pixmap(dpi=72).pixel(50, 50)[:3]) for pg in doc]
check('and every page shows it', len(set(shade)) == 1 and shade[0] != (255, 255, 255), shade)

# ---- 37.8 -------------------------------------------------------------------
print('37.8 damaged PNG checksums and GIF frames')
d = bytearray(png_bytes(Image.new('RGB', (8, 8), (200, 10, 10))))
i = d.index(b'IDAT')
n = int.from_bytes(d[i - 4:i], 'big')
d[i + 4 + n] ^= 0xFF                              # the IDAT checksum
check('a bad IDAT checksum is no picture', not A._is_image(bytes(d), 'png'))
check('a good PNG still is', A._is_image(png_bytes(Image.new('RGB', (8, 8))), 'png'))
frames = [Image.new('P', (32, 32), c) for c in (1, 2, 3)]
for f in frames:
    f.putpalette([0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255] + [0] * 756)
buf = io.BytesIO()
frames[0].save(buf, 'GIF', save_all=True, append_images=frames[1:])
gif = buf.getvalue()
check('an animated GIF is a picture', A._is_image(gif, 'gif'))
check('one cut short in a later frame is not', not A._is_image(gif[:-12], 'gif'))
gp = os.path.join(FIG, 'cut.gif')
with open(gp, 'wb') as f:
    f.write(gif[:-12])
check('and reads as unreadable to the build', engine.picture_unreadable(gp))

# ---- 37.10 ------------------------------------------------------------------
print('37.10 multiline Word alt text')
from docx import Document
Image.new('RGB', (60, 40), (20, 90, 160)).save(os.path.join(FIG, 'ok.jpg'), 'JPEG')
doc = Document()
doc.add_heading('One', 1)
doc.add_paragraph(PARA)
shape = doc.add_picture(os.path.join(FIG, 'ok.jpg'))
shape._inline.docPr.set('descr', 'First "quoted" line\nSecond line')
dp = os.path.join(TMP, 'alt.docx')
doc.save(dp)
md = manuscript.import_docx(dp, stem='alt', save_images=False)
blk = [b for ch in manuscript.parse_markdown(md)['chapters'] for b in ch['blocks']
       if b[0] == 'doc_block' and b[2].get('_type') == 'figure']
check('the alt text is one line, all of it',
      blk and blk[0][2].get('alt') == 'First "quoted" line Second line',
      blk and blk[0][2])
cap = blk[0][1] if blk else ''
cap = ' '.join(map(str, cap)) if isinstance(cap, (list, tuple)) else (cap or '')
check('and no caption appears', blk and not cap.strip(), cap)

# ---- 37.12 ------------------------------------------------------------------
print('37.12 an escaped bracket in a byline heading')
got = manuscript._split_byline('Draft [working | Ada ' + BSL + ']')
check('the byline splits', got == ('Draft [working', 'Ada ' + BSL + ']'), got)
check('a real link label still holds its pipe',
      manuscript._split_byline('[A | B](#x)') == ('[A | B](#x)', None))

# ---- 37.13 ------------------------------------------------------------------
print('37.13 a figure just under 200 dpi')
Image.new('RGB', (399, 266), (20, 90, 160)).save(os.path.join(FIG, 'edge.png'))
# placed 2 inches wide through the doc's recorder (a figure's width is a
# fraction of the column, which lands on no exact inch)
class _Doc:
    _figure_dpi = {}
class _Canv:
    _doctemplate = _Doc()
engine._note_figure_dpi(_Canv(), os.path.join(FIG, 'edge.png'), 'edge.png', 144, 144 * 266 / 399)
dpi = _Doc._figure_dpi['edge.png'][0]
check('it is kept as 199.5', abs(dpi - 199.5) < 0.01, dpi)
check('which is under the cutoff', dpi < engine.FIGURE_SOFT_DPI)

shutil.rmtree(TMP, ignore_errors=True)
print('\n' + ('ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)))
sys.exit(1 if fails else 0)
