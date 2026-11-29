"""Figures and images  (run: python test_figures8_bughunt.py).

Joint bug hunt, round 8, section 35:

    35.1  a 16-bit grey scan prints its midtones, not white
    35.2  `src=" map.png "` counts as using map.png when it is deleted
    35.5  a style's page background is upright and keeps its transparency
    35.6  an EXIF-turned palette PNG with alpha prints, not the missing box
    35.8  a JPEG cut short is refused on upload and flagged by both checks
    35.10 the EPUB checks name a placed page design's missing picture
    35.11 Send to print flags an interior picture printing soft
    35.12 a full-page EPUB figure keeps its shape (its width is a limit)
    35.13 Word alt text with a straight quote is kept
    35.14 a Page Plan thumbnail is remade when its picture goes
"""

import io, os, re, shutil, sys, tempfile, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import logging; logging.disable(logging.CRITICAL)

import fitz
from PIL import Image
from reportlab.pdfgen import canvas as rl_canvas

import app as A
import engine
import epub
import manuscript
import wrap_design

fails = []
def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  ' + str(detail)) if not cond else ''))
    if not cond:
        fails.append(name)


TMP = tempfile.mkdtemp(prefix='ts-bh35-')
A.PROJECT_DIR = os.path.join(TMP, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(TMP, 'out')
A.PRESET_DIR = os.path.join(TMP, 'presets')
A.COVER_DIR = os.path.join(TMP, 'covers')
A.SETTINGS_PATH = os.path.join(TMP, 'settings.json')
FIG = os.path.join(TMP, 'figures')
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
ART = os.path.join(TMP, 'art')
wrap_design.ART_DIRS = [ART]
shutil.copytree(os.path.join(HERE, 'presets'), A.PRESET_DIR)
shutil.copytree(os.path.join(HERE, 'covers'), A.COVER_DIR, ignore=shutil.ignore_patterns('assets'))
for d in (A.PROJECT_MS_DIR, A.OUT_DIR, A.HISTORY_DIR, FIG, ART):
    os.makedirs(d)
A.app.config['TESTING'] = True
c = A.app.test_client()

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'year': '2026',
        'front_matter': 'none', 'include_toc': False, 'smartquotes': True,
        'index_statblocks': False, 'index_cr': False}
PARA = 'The tide came in over the stones while the bell kept its silence.'
PRESET = A.load_preset('classic-literary')


def drawn(draw, w=100, h=100):
    """Draw onto a w x h pt page; return its pixmap at 72 dpi."""
    out = os.path.join(TMP, 'draw.pdf')
    cv = rl_canvas.Canvas(out, pagesize=(w, h))
    draw(cv)
    cv.save()
    with fitz.open(out) as doc:
        return doc[0].get_pixmap(dpi=72)


def px(pm, x, y):
    return tuple(pm.pixel(x, y)[:3])


def near(col, want, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(col, want))


def jpeg(size=(400, 300), seed=1):
    import random
    random.seed(seed)
    im = Image.frombytes('RGB', size, bytes(random.getrandbits(8)
                                            for _ in range(size[0] * size[1] * 3)))
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=90)
    return buf.getvalue()


def write(path, data):
    with open(path, 'wb') as f:
        f.write(data)
    return path


# ---- 35.1 -------------------------------------------------------------------
print('35.1 a 16-bit grey scan')
g16 = os.path.join(FIG, 'grey16.png')
im = Image.new('I;16', (60, 60))
im.putdata([32768] * 3600)                 # mid grey, in 16 bits
im.save(g16)
check('the file is 16-bit', Image.open(g16).mode.startswith('I'))
pm = drawn(lambda cv: engine.FigureImage(g16, 100, 100, 100).drawOn(cv, 0, 0))
mid = px(pm, 50, 50)
check('it prints mid grey, not white', near(mid, (128, 128, 128)), mid)

# ---- 35.6 -------------------------------------------------------------------
print('35.6 an EXIF-turned palette PNG with alpha')
pal = os.path.join(FIG, 'pal.png')
p = Image.new('P', (40, 20))
p.putpalette([220, 20, 20, 20, 160, 20, 20, 20, 220] + [0] * 759)
p.putdata([0] * 400 + [1] * 200 + [2] * 200)
ex = Image.Exif()
ex[0x0112] = 6
p.save(pal, transparency=bytes([255, 128, 0]), exif=ex)   # a partial alpha level
pm = drawn(lambda cv: engine.FigureImage(pal, 50, 100, 100).drawOn(cv, 0, 0))
inks = {px(pm, x, y) for x in range(30, 70, 5) for y in range(5, 95, 5)}
check('the picture prints, not the missing-image box',
      any(near(k, (220, 20, 20)) for k in inks) and not any(near(k, (240, 240, 240), 8)
                                                            for k in inks), inks)

# ---- 35.5 -------------------------------------------------------------------
print('35.5 page backgrounds: orientation and transparency')
turned = os.path.join(FIG, 'turned.jpg')
im = Image.new('RGB', (80, 40), (255, 255, 255))
im.paste((0, 0, 0), (0, 0, 40, 40))        # stored: black left, white right
ex = Image.Exif()
ex[0x0112] = 6                             # shown turned a quarter clockwise
im.save(turned, 'JPEG', exif=ex, quality=95)
bg = {'path': turned, 'color': None, 'opacity': 1.0}
pm = drawn(lambda cv: engine.paint_background(cv, bg, 0, 0, 50, 100), 50, 100)
top, foot = px(pm, 25, 10), px(pm, 25, 90)
check('a turned JPEG paints upright (black above, white below)',
      near(top, (0, 0, 0)) and near(foot, (255, 255, 255)), (top, foot))
clear = os.path.join(FIG, 'clear.png')
im = Image.new('RGBA', (40, 40), (0, 0, 255, 255))
im.paste((0, 0, 0, 0), (0, 0, 40, 20))     # the top half see-through
im.save(clear)
from reportlab.lib import colors as rl_colors
bg = {'path': clear, 'color': rl_colors.Color(1, 0, 0), 'opacity': 1.0}
pm = drawn(lambda cv: engine.paint_background(cv, bg, 0, 0, 100, 100))
top, foot = px(pm, 50, 10), px(pm, 50, 90)
check('the page colour shows through a PNG\'s clear pixels',
      near(top, (255, 0, 0)) and near(foot, (0, 0, 255)), (top, foot))

# ---- 35.2 -------------------------------------------------------------------
print('35.2 a spaced figure src counts as in use')
check('the trimmed name is the one placed',
      A._places_figure('~~~ figure src=" map.png "\n~~~\n', 'map.png'))
check('another name still is not', not A._places_figure('~~~ figure src=" maps.png "\n~~~\n',
                                                         'map.png'))

# ---- 35.8 -------------------------------------------------------------------
print('35.8 a JPEG cut short')
whole = jpeg()
cut = write(os.path.join(FIG, 'cut.jpg'), whole[:len(whole) // 2])
check('Pillow reads its header', Image.open(cut).size == (400, 300))
check('the Figures upload refuses it', A._figure_problem(cut) == 'not a readable image',
      A._figure_problem(cut))
check('a whole one is still fine', A._figure_problem(write(os.path.join(FIG, 'ok.jpg'), whole))
      is None)
check('the PDF checks call it unreadable', engine.picture_unreadable(cut))
check('a whole JPEG is readable', not engine.picture_unreadable(os.path.join(FIG, 'ok.jpg')))
r = c.post('/cover/asset/upload', data={'asset': (io.BytesIO(whole[:len(whole) // 2]), 'c.jpg')},
           content_type='multipart/form-data')
check('the cover-art upload refuses it', r.get_json()['ok'] is False, r.get_json())
# an EPUB whose picture is cut short after packaging
md = f'# One\n\n{PARA}\n\n~~~ figure src="ok.jpg" alt="Noise"\n~~~\n\n{PARA}\n'
ep = os.path.join(TMP, 'cut.epub')
epub.build_epub(manuscript.parse_markdown(md), PRESET, ep, dict(META))
bad = os.path.join(TMP, 'cut2.epub')
with zipfile.ZipFile(ep) as zin, zipfile.ZipFile(bad, 'w') as zout:
    for info in zin.infolist():
        data = zin.read(info.filename)
        if info.filename.lower().endswith('.jpg') and data == whole:
            data = data[:len(data) // 2]
        zout.writestr(info, data)
rows = epub.check(bad)
check('the EPUB check flags it', any(not r_['ok'] and 'Damaged' in r_['label'] for r_ in rows),
      [r_ for r_ in rows if not r_['ok']])
check('the whole EPUB passes that check',
      not any('Damaged' in r_['label'] for r_ in epub.check(ep)))

# ---- 35.11 ------------------------------------------------------------------
print('35.11 interior figure resolution')
write(os.path.join(FIG, 'small.png'), (lambda b: (Image.new('RGB', (60, 90), (20, 90, 160))
                                                 .save(b, 'PNG'), b.getvalue())[1])(io.BytesIO()))
md = f'# One\n\n{PARA}\n\n~~~ figure src="small.png" full="yes"\n~~~\n\n{PARA}\n'
out = os.path.join(TMP, 'soft.pdf')
res = engine.build_pdf(manuscript.parse_markdown(md), PRESET, out, dict(META))
soft = res.get('figures_soft') or []
check('the build reports the soft figure', soft and soft[0][0] == 'small.png' and soft[0][1] < 30,
      soft)
rows = A._preflight(res, PRESET, res['page_count'], 'white', 'paperback', '')
row = [r_ for r_ in rows if r_['label'] == 'Figure resolution']
check('the checks carry a row naming it', row and not row[0]['ok'] and 'small.png' in row[0]['detail'],
      row)
md = f'# One\n\n{PARA}\n\n~~~ figure src="ok.jpg" width="0.2"\n~~~\n\n{PARA}\n'
res = engine.build_pdf(manuscript.parse_markdown(md), PRESET, out, dict(META))
check('a sharp figure is not reported', not res.get('figures_soft'), res.get('figures_soft'))

# ---- 35.12 ------------------------------------------------------------------
print('35.12 a full-page EPUB figure keeps its shape')
md = f'# One\n\n{PARA}\n\n~~~ figure src="small.png" full="yes" width="1" alt="Tall"\n~~~\n'
ep = os.path.join(TMP, 'full.epub')
epub.build_epub(manuscript.parse_markdown(md), PRESET, ep, dict(META))
with zipfile.ZipFile(ep) as z:
    text = ''.join(z.read(n).decode('utf-8', 'replace') for n in z.namelist()
                   if n.endswith(('.xhtml', '.css')))
check('its width is a limit', 'style="max-width:100%"' in text, re.findall(r'<img[^>]*>', text))
check('its height cap scales the width too',
      re.search(r'figure\.figure-full img \{[^}]*width: auto', text))
md = f'# One\n\n{PARA}\n\n~~~ figure src="small.png" width="0.5" alt="Small"\n~~~\n'
epub.build_epub(manuscript.parse_markdown(md), PRESET, ep, dict(META))
with zipfile.ZipFile(ep) as z:
    text = ''.join(z.read(n).decode('utf-8', 'replace') for n in z.namelist()
                   if n.endswith('.xhtml'))
check('an ordinary figure keeps its width', 'style="width:50%"' in text)

# ---- 35.13 ------------------------------------------------------------------
print('35.13 Word alt text with a straight quote')
from docx import Document
doc = Document()
doc.add_heading('One', 1)
doc.add_paragraph(PARA)
shape = doc.add_picture(os.path.join(FIG, 'ok.jpg'))
shape._inline.docPr.set('descr', 'A sign reading "North Gate"')
dp = os.path.join(TMP, 'alt.docx')
doc.save(dp)
md = manuscript.import_docx(dp, stem='alt')
blk = [b for ch in manuscript.parse_markdown(md)['chapters'] for b in ch['blocks']
       if b[0] == 'doc_block' and b[2].get('_type') == 'figure']
check('the alt text survives the import',
      blk and blk[0][2].get('alt') == 'A sign reading "North Gate"', md)

# ---- 35.10 / 35.14 ----------------------------------------------------------
print('35.10 the EPUB checks and a page design\'s missing picture')
art = write(os.path.join(ART, 'scene.png'), (lambda b: (Image.new('RGB', (200, 300), (200, 40, 40))
                                                       .save(b, 'PNG'), b.getvalue())[1])(io.BytesIO()))
design = {'name': 'Plate', 'elements': [
    {'id': 'i1', 'type': 'image', 'anchor': 'front', 'src': 'scene.png',
     'x': 0.5, 'y': 0.5, 'w': 4, 'h': 6}]}
meta = dict(META, page_designs=[design])
md = f'# One\n\n{PARA}\n\n~~~ page src="Plate"\n~~~\n\n{PARA}\n'
ms = manuscript.parse_markdown(md)
ep = os.path.join(TMP, 'plate.epub')
epub.build_epub(ms, PRESET, ep, meta)
rows = A._epub_checks(ep, ms, meta, PRESET) or []
check('all clear while the picture is there',
      not any(r_['label'] == 'Designed pages' for r_ in rows), rows)

print('35.14 a Page Plan thumbnail and a picture gone')
with open(os.path.join(A.PROJECT_MS_DIR, 'plan.md'), 'w', encoding='utf-8') as f:
    f.write(md)
A.save_project_file('plan', {'name': 'plan', 'title': 'plan', 'preset': 'classic-literary',
                             'manuscript_file': 'plan.md', 'manuscript_type': 'markdown',
                             'format': 'pdf', 'front_matter': 'none', 'page_designs': [design]})
r1 = c.get('/project/plan/plan/thumb/Plate')
thumbs = os.path.join(A.OUT_DIR, A.PLAN_THUMBS)
before = set(os.listdir(thumbs)) if os.path.isdir(thumbs) else set()
check('the thumbnail is made', r1.status_code == 200 and len(before) == 1, (r1.status_code, before))

os.remove(art)
os.remove(ep)
epub.build_epub(ms, PRESET, ep, meta)
rows = A._epub_checks(ep, ms, meta, PRESET) or []
row = [r_ for r_ in rows if r_['label'] == 'Designed pages']
check('35.10: the EPUB checks name the missing picture',
      row and not row[0]['ok'] and 'scene.png' in row[0]['detail'], rows)

r2 = c.get('/project/plan/plan/thumb/Plate')
after = set(os.listdir(thumbs))
check('35.14: a new thumbnail is made without the picture',
      r2.status_code == 200 and len(after - before) == 1, (r2.status_code, after))
check('35.14: and it differs from the cached one', r1.data != r2.data)

shutil.rmtree(TMP, ignore_errors=True)
print()
print(f'{len(fails)} failure(s)' if fails else 'All passed.')
sys.exit(1 if fails else 0)
