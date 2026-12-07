"""Two columns, spreads and the page designer hold up  (run: python test_columns11_bughunt.py).

Joint bug hunt, round 11, section 48 (two columns, spreads & page designer
re-checked):

    48.3  a chapter ending in a full-page figure adds no empty page before
          the next chapter
    48.4  a drop-cap opener's footnote follows its paragraph to the next page
    48.5  one element that can't be drawn leaves only itself off a spread (and
          the checks name it); saving it is refused
    48.6  balancing the columns at a chapter's end never parts a figure from
          its caption
    48.7  a heading just before a `span="yes"` figure goes over with it

(48.1 was fixed with 45.2, 48.2 with 47.1 and 48.8 with 47.5.)
"""

import copy, os, shutil, sys, tempfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh48-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
A.COVER_DIR = os.path.join(TMP, 'covers')
A.PROJECT_DIR = os.path.join(TMP, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(TMP, 'out')
A.UPLOAD_DIR = os.path.join(TMP, 'uploads')
A.COVER_THUMB_DIR = os.path.join(A.OUT_DIR, '_cover_thumbs')
A.PROJECT_THUMB_DIR = os.path.join(A.OUT_DIR, '_project_thumbs')
for d in (A.COVER_DIR, A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.COVER_THUMB_DIR,
          A.PROJECT_THUMB_DIR):
    os.makedirs(d, exist_ok=True)
A.app.config['TESTING'] = True
import engine
import epub
import manuscript
import wrap_design
import fitz
from PIL import Image
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import Flowable, KeepTogether, Paragraph
from reportlab.lib.styles import ParagraphStyle

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
Image.new('RGB', (600, 900), (30, 90, 160)).save(os.path.join(FIG, 'tall.png'))
Image.new('RGB', (900, 600), (30, 90, 160)).save(os.path.join(FIG, 'wide.png'))

META = {'title': 'T', 'author': 'A', 'front_matter': 'none', 'include_toc': False}
PARA = 'The tide came in over the stones while the bell kept its silence. ' * 8
_n = [0]


def rulebook(**chapter):
    p = copy.deepcopy(A.load_preset('game-rulebook-two-column'))
    p['chapter'].update(chapter)
    return p


def build(md, p, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p, out, dict(META, **meta))
    return fitz.open(out), res


def pages_with(doc, words):
    return [i + 1 for i, pg in enumerate(doc) if words in pg.get_text()]


def test_full_page_figure():
    print('48.3 full-page figure at a chapter end')
    md = (f'# One\n\n{PARA}\n\n~~~ figure src="tall.png" full="page"\n~~~\n\n'
          f'# Two\n\n{PARA}\n')
    doc, _ = build(md, rulebook())
    fig = [i + 1 for i, pg in enumerate(doc) if pg.get_images()]
    two = pages_with(doc, 'Two')
    check('chapter 2 starts on the page after the figure', fig and two
          and two[0] == fig[0] + 1, (fig, two))
    check('no page between them', len(doc) == 3, len(doc))


def test_dropcap_note():
    print('48.4 a drop-cap opener\'s note goes over with its paragraph')
    short = 'Short opening words cite a note[^a] here and go on a little. ' * 3
    md = f'# One\n\n{short}\n\n[^a]: The note text.\n'
    moved = 0
    for sink in (7.5, 7.6, 7.7, 7.8):
        p = rulebook(sink=sink)
        p.setdefault('endnotes', {})['placement'] = 'foot'
        doc, _ = build(md, p)
        para = pages_with(doc, 'hort opening')
        note = pages_with(doc, 'The note text')
        moved += para == [2]
        check(f'sink {sink}": the note is on its paragraph\'s page', note == para,
              (para, note))
    check('the paragraph did move on (the case is reached)', moved >= 1, moved)


SPREAD = {'name': 'harbor', 'spread': True, 'saved': '2026-12-07T10:00:00', 'elements': [
    {'id': 'bg', 'type': 'rect', 'fill': 'sheet', 'color': '#ddeeff'},
    {'id': 'l', 'type': 'text', 'anchor': 'back', 'x': 0.75, 'y': 1.0, 'w': 5.0,
     'text': 'Leftward', 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
     'color': '#000000', 'align': 'left', 'tracking': 0},
    {'id': 'r', 'type': 'text', 'anchor': 'front', 'x': 0.75, 'y': 1.0, 'w': 5.0,
     'text': 'Rightward', 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
     'color': '#000000', 'align': 'left', 'tracking': 0},
    {'id': 'box', 'label': 'Frame', 'type': 'rect', 'anchor': 'front', 'x': 1, 'y': 3,
     'w': 2, 'h': 1, 'color': '#336699', 'opacity': 'opaque'}]}


def test_bad_element():
    print('48.5 one element that can\'t be drawn')
    bad = getattr(wrap_design, 'bad_numbers', lambda el: None)
    alpha = getattr(wrap_design, 'alpha_of', lambda el: None)
    check('bad_numbers names the opacity', bad(SPREAD['elements'][3])
          == ['opacity'], bad(SPREAD['elements'][3]))
    check('a null opacity is fine', bad({'opacity': None, 'x': 1}) == [])
    check('NaN is not a number', bad({'x': float('nan')}) == ['x'])
    check('alpha_of reads it as opaque', alpha({'opacity': 'opaque'}) == 1.0)
    check('alpha_of clamps', alpha({'opacity': 3}) == 1.0
          and alpha({'opacity': 0.4}) == 0.4)
    why = A._design_too_big(SPREAD['elements'])
    check('saving it is refused, naming the layer', 'Frame' in why and 'opacity' in why, why)
    check('_clean_design refuses it', A._clean_design({'elements': SPREAD['elements']}) is None)
    p = copy.deepcopy(A.load_preset('picture-book'))
    md = '~~~ page src="harbor"\n~~~\n'
    doc, res = build(md, p, page_designs=[SPREAD], right_hand_starts=False)
    text = ' '.join(pg.get_text() for pg in doc)
    check('no "missing page design" stand-in', 'missing page design' not in text, text[:200])
    check('both halves keep their words', 'Leftward' in text and 'Rightward' in text, text[:200])
    rows = res.get('pages_incomplete') or []
    check('the checks name the layer left off',
          any(n == 'harbor' and 'Frame' in names for n, _w, names in rows), rows)
    # the page designer's save route says so too
    pid = 'bh48save'
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8') as f:
        f.write('Text.\n')
    A.save_project_file(pid, {'name': pid, 'title': pid, 'preset': 'picture-book',
                              'manuscript_file': pid + '.md', 'manuscript_type': 'markdown'})
    r = A.app.test_client().post(f'/page-designer/{pid}/save',
                                 json={'name': 'harbor', 'design': SPREAD})
    body = r.get_json() or {}
    check('the save route refuses it', body.get('ok') is False
          and 'Frame' in (body.get('error') or ''), body)


class Box(Flowable):
    def __init__(self, h):
        super().__init__()
        self._h = h

    def wrap(self, aW, aH):
        return aW, self._h

    def split(self, aW, aH):
        return []

    def draw(self):
        pass


def test_balance_keeps_caption():
    print('48.6 balancing never parts a figure from its caption')
    cap = Paragraph('A caption that runs on for a good many lines under its picture. ' * 6,
                    ParagraphStyle('c', fontName='Helvetica', fontSize=9, leading=11))
    pic = Box(180)
    run = engine.ColumnRun([KeepTogether([pic, cap])], 12, balance=True)
    c = rl_canvas.Canvas(os.path.join(TMP, 'bal.pdf'))
    run.canv = c
    for f in run._content:
        f.canv = c
    cols, rest = run._plan(400, 600)
    where = {}
    for i, (placed, _used) in enumerate(cols):
        for f, *_ in placed:
            for g in (f._content if isinstance(f, engine._Kept) else [f]):
                where.setdefault('pic' if g is pic else 'cap', set()).add(i)
    check('nothing left over', not rest, rest)
    check('picture and caption share one column',
          len(where.get('pic', set()) | where.get('cap', set())) == 1, where)


def test_heading_before_span():
    print('48.7 a heading before a spanning figure goes over with it')
    split = 0
    for n in (1225, 1250, 1275):
        body = ('word ' * n).strip()
        md = (f'# One\n\n{body}\n\n## Harbor map\n\n'
              f'~~~ figure src="wide.png" span="yes"\nThe harbor.\n~~~\n\nAfter.\n')
        doc, _ = build(md, rulebook())
        head = pages_with(doc, 'Harbor map')
        img = [i + 1 for i, pg in enumerate(doc) if pg.get_images()]
        split += head != img
        check(f'{n} words: the heading is on the figure\'s page', head == img, (head, img))
    # the heading still reads before the figure
    blocks = [b for b in doc[img[0] - 1].get_text('blocks') if 'Harbor map' in b[4]]
    box = doc[img[0] - 1].get_image_info()[0]['bbox']
    check('above it', blocks and blocks[0][3] <= box[1] + 1, (blocks, box))


if __name__ == '__main__':
    try:
        test_full_page_figure()
        test_dropcap_note()
        test_bad_element()
        test_balance_keeps_caption()
        test_heading_before_span()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print()
    print(f'{len(fails)} failed' if fails else 'all passed')
    sys.exit(1 if fails else 0)
