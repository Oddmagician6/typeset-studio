"""Round 12's open items  (run: python test_open12_bughunt.py).

Joint bug hunt, round 12, the items held over for a decision:

    50.6  a Word hard page break or new-page section break between passages
          becomes a scene break (and the import report says so); one between
          two words of a paragraph stays a space
    51.2  with bleed on, designed-page art that reaches the trim but stops
          there is flagged (outer side, top and bottom - not the spine side)
    51.3  letters a designed page's font lacks, and letters of the Foreword
          the body face lacks, are flagged
    51.8  a low-resolution picture placed on a designed page is flagged
    52.11 hidden chapter numbers stay hidden: an untitled chapter gets no
          "Chapter 1" in the PDF contents, bookmarks or running head, and no
          "Section 1" in the EPUB contents
"""

import copy, os, re, shutil, sys, tempfile, zipfile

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


TMP = tempfile.mkdtemp(prefix='ts-bhopen12-')

import app as A
import engine
import epub
import manuscript
import wrap_design
import fitz
from PIL import Image

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
wrap_design.ART_DIRS.append(FIG)
Image.new('RGB', (300, 450), (30, 90, 160)).save(os.path.join(FIG, 'small-plate.png'))

META = {'title': 'T', 'author': 'A', 'front_matter': 'none', 'include_toc': False,
        'right_hand_starts': False}
_n = [0]


def literary(**chapter):
    p = copy.deepcopy(A.load_preset('classic-literary'))
    p['chapter'].update(chapter)
    return p


def build(md, p, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p, out, dict(META, **meta))
    return out, res


def preflight(res, p):
    return A._preflight(res, p, 40)


def test_50_6():
    print('50.6 Word page and section breaks')
    from docx import Document
    from docx.enum.text import WD_BREAK
    from docx.enum.section import WD_SECTION
    d = Document()
    d.add_heading('One', 1)
    d.add_paragraph('Alpha passage.')
    p = d.add_paragraph('Beta ends here.')
    p.add_run().add_break(WD_BREAK.PAGE)
    d.add_paragraph('Gamma follows.')
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    d.add_paragraph('Delta follows.')
    p = d.add_paragraph('north')
    p.add_run().add_break(WD_BREAK.PAGE)
    p.add_run('gate')
    d.add_section(WD_SECTION.NEW_PAGE)
    d.add_paragraph('Epsilon follows.')
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    d.add_heading('Two', 1)
    d.add_paragraph('Eta.')
    path = os.path.join(TMP, 'breaks.docx')
    d.save(path)
    rep = {}
    md = manuscript.import_docx(path, rep, save_images=False)
    chapters = manuscript.parse_markdown(md)['chapters']
    one = [b[0] for b in chapters[0]['blocks']]
    check('three scene breaks in chapter one', one.count('scene') == 3, one)
    check('none before chapter two', 'scene' not in [b[0] for b in chapters[1]['blocks']],
          chapters[1]['blocks'])
    check('a break inside a paragraph is a space', 'north gate' in md, md)
    check('the report counts them', rep.get('page_breaks') == 3, rep)
    check('and the summary says so',
          '3 Word page breaks (as scene breaks)' in manuscript.import_summary(rep)[0],
          manuscript.import_summary(rep))


def _page(name, els):
    return {'name': name, 'elements': els, 'saved': '2026-12-10T10:00:00'}


def test_51_2():
    print('51.2 designed-page art that stops at the trim, in a book with bleed')
    b = wrap_design.PAGE_BLEED
    # a band along the top, from the trim (not the sheet's edge) down an inch
    top = _page('top-band', [{'id': 'r', 'type': 'rect', 'x': 0, 'y': b, 'w': 6.5,
                              'h': 1.0, 'color': '#202020'}])
    full = _page('full-band', [{'id': 'r', 'type': 'rect', 'x': 0, 'y': 0, 'w': 6.5,
                                'h': 1.0, 'color': '#202020'}])
    # a band on the left page edge of a right-hand page: the spine side, no bleed
    spine = _page('spine-band', [{'id': 'r', 'type': 'rect', 'x': b, 'y': 2.0, 'w': 1.0,
                                  'h': 2.0, 'color': '#202020'}])
    md = ('# One\n\nWords.\n\n~~~ page src="top-band"\n~~~\n\n~~~ page src="full-band"\n~~~\n\n'
          '~~~ page src="spine-band" side="right"\n~~~\n')
    p = literary()
    _, res = build(md, p, bleed=True, page_designs=[top, full, spine])
    names = [n for n, _ in res.get('pages_bleed_short') or []]
    check('the short top band is named', names == ['top-band'], res.get('pages_bleed_short'))
    rows = [c for c in preflight(res, p) if c['label'] == 'Bleed' and not c['ok']]
    check('preflight flags it', rows and 'top-band' in rows[0]['detail'], rows)
    _, res2 = build(md, p, bleed=False, page_designs=[top, full, spine])
    check('not without bleed (that has its own check)', not res2.get('pages_bleed_short'),
          res2.get('pages_bleed_short'))


def test_51_3():
    print('51.3 letters a designed page or the Foreword lacks')
    star = _page('star', [{'id': 't', 'type': 'text', 'anchor': 'front', 'x': 0.5, 'y': 1,
                           'w': 4, 'text': 'Night 星', 'font': 'EBGaramond-Regular.ttf',
                           'size': 24, 'color': '#000000'}])
    md = '# One\n\nWords.\n\n~~~ page src="star"\n~~~\n'
    p = literary()
    _, res = build(md, p, page_designs=[star])
    rows = [c for c in preflight(res, p) if c['label'] == 'Designed pages' and not c['ok']]
    check('the design’s missing letter is named',
          any('星' in c['detail'] for c in rows), rows)
    _, res2 = build('# One\n\nWords.\n', p, foreword='A word: 星.')
    check('a Foreword letter the body face lacks is named',
          '星' in (res2.get('text_glyphs_missing') or ''), res2.get('text_glyphs_missing'))


def test_51_8():
    print('51.8 a low-resolution picture on a designed page')
    pic = _page('plate', [{'id': 'i', 'type': 'image', 'src': 'small-plate.png',
                           'x': 0, 'y': 0, 'w': 6.25, 'h': 9.25}])
    md = '# One\n\nWords.\n\n~~~ page src="plate"\n~~~\n'
    p = literary()
    _, res = build(md, p, page_designs=[pic])
    soft = res.get('figures_soft') or []
    check('the picture is listed as soft', any('small-plate' in s for s, _d, _px in soft), soft)
    rows = [c for c in preflight(res, p) if c['label'] == 'Figure resolution']
    check('preflight flags it', rows and not rows[0]['ok'], rows)


def test_52_11():
    print('52.11 hidden chapter numbers stay hidden')
    md = ('Untitled opening prose.\n\n' + 'The road went on and on. ' * 400 + '\n\n'
          '# Harbor\n\nWords.\n')
    p = literary(show_number=False)
    out, _ = build(md, p, include_toc=True)
    doc = fitz.open(out)
    text = ''.join(pg.get_text() for pg in doc)
    marks = [t for _lv, t, _pg in doc.get_toc()]
    check('no "Chapter 1" in the PDF', 'Chapter 1' not in text, re.findall(r'Chapter \d', text))
    check('no "Chapter 1" bookmark', 'Chapter 1' not in marks, marks)
    check('Harbor still listed', 'Harbor' in marks, marks)
    ep = os.path.join(TMP, 'hidden.epub')
    epub.build_epub(manuscript.parse_markdown(md), p, ep, dict(META, include_toc=True))
    with zipfile.ZipFile(ep) as z:
        nav = ''.join(z.read(n).decode('utf-8') for n in z.namelist()
                      if n.endswith(('nav.xhtml', 'toc.xhtml')))
    check('no "Section 1" in the EPUB contents', 'Section 1' not in nav,
          re.findall(r'Section \d', nav))
    check('Harbor listed there', 'Harbor' in nav)
    # shown numbers are as they were
    out2, _ = build(md, literary(show_number=True), include_toc=True)
    marks2 = [t for _lv, t, _pg in fitz.open(out2).get_toc()]
    check('a shown number still labels the untitled chapter', 'Chapter 1' in marks2, marks2)


TESTS = [test_50_6, test_51_2, test_51_3, test_51_8, test_52_11]


if __name__ == '__main__':
    try:
        for t in TESTS:
            try:
                t()
            except Exception:
                import traceback
                traceback.print_exc(limit=3)
                fails.append(t.__name__ + ' raised')
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print()
    print(f'{len(fails)} failed' if fails else 'all passed')
    sys.exit(1 if fails else 0)
