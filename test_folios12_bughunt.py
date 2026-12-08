"""Contents, running heads and page numbers  (run: python test_folios12_bughunt.py).

Joint bug hunt, round 12, section 52 (52.5 and 52.10 were fixed in 49):

    52.1  a chapter opening on a figure with a page of its own, inside the
          margins, is folio 1 itself: no blank page before it with the
          chapter's link on it
    52.2  a deep sink and a two-line chapter title: the title stays on the
          page the contents and the bookmark name
    52.3  right-hand starts and a chapter opening on a spread after the
          copyright page: no blank pages before it
    52.4  a part title run over two pages: neither page has a folio or a
          running head
    52.6  two part markers in a row, or one at the end: every divider prints
          and is listed
    52.7  the ebook's page list sends a part divider's folio to the divider
    52.8  two columns, a chapter opening on a full-page figure: the
          paragraph after it has its own page list entry
    52.9  an untitled, unnumbered chapter's `##` is not bookmarked under the
          chapter before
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


TMP = tempfile.mkdtemp(prefix='ts-bh52-')

import app as A
import engine
import epub
import manuscript
import fitz
from PIL import Image

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
Image.new('RGB', (600, 800), (30, 90, 160)).save(os.path.join(FIG, 'map.png'))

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
    return fitz.open(out), res


def pages_with(doc, words):
    return [i + 1 for i, pg in enumerate(doc) if words in pg.get_text()]


def links_to(doc):
    return [l['page'] + 1 for pg in doc for l in pg.get_links()
            if l.get('kind') == fitz.LINK_GOTO]


def test_figure_opener():
    print('52.1 a chapter opening on an in-margin full-page figure')
    md = ('~~~ figure src="map.png" full="page"\n~~~\n\nThe road went north.\n\n'
          '# Later\n\nSee [the map](#chapter-1).\n')
    for bleed in (False, True):
        fig = md.replace('full="page"', 'full="bleed"') if bleed else md
        doc, _ = build(fig, literary(show_number=False, sink=2.0))
        img = [i + 1 for i, pg in enumerate(doc) if pg.get_images()]
        what = '"bleed" without bleed' if bleed else '"page"'
        check(f'{what}: the figure is page 1', img == [1], img)
        check(f'{what}: the link lands on it', links_to(doc) == [1], links_to(doc))


def test_two_line_title():
    print('52.2 a deep sink and a two-line chapter title')
    p = literary(show_number=False, sink=7.4, title_size=18.0)
    p['trim'] = {'w': 6.0, 'h': 9.0}
    p['margins'].update(top=0.75, bottom=0.75)
    title = 'The Long Road North Through the Winter Valleys'
    md = f'# {title}\n\nThe road went north and the snow came on.\n\n# Next\n\nMore.\n'
    doc, _ = build(md, p, include_toc=True)
    on = pages_with(doc, 'The Long Road')
    marks = {t: pg for _lv, t, pg in doc.get_toc()}
    check('the title is on the bookmarked page',
          on and marks.get(title) == on[-1], (on, marks))
    toc = next((pg.get_text() for pg in doc if 'Contents' in pg.get_text()), '')
    folio = re.search(r'Winter Valleys[ .]*(\d+)', toc.replace('\n', ' '))
    body1 = pages_with(doc, 'snow came on')
    check('the title is on the page the contents call page 1',
          folio and folio.group(1) == '1' and on and body1 and on[-1] <= body1[0],
          (folio and folio.group(1), on, body1))


SPREAD = {'name': 'harbor', 'spread': True, 'saved': '2026-12-07T10:00:00', 'elements': [
    {'id': 'l', 'type': 'text', 'anchor': 'back', 'x': 0.75, 'y': 1.0, 'w': 4.0,
     'text': 'Leftward', 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
     'color': '#000000', 'align': 'left', 'tracking': 0},
    {'id': 'r', 'type': 'text', 'anchor': 'front', 'x': 0.75, 'y': 1.0, 'w': 4.0,
     'text': 'Rightward', 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
     'color': '#000000', 'align': 'left', 'tracking': 0}]}


def test_spread_opener():
    print('52.3 right-hand starts and a spread opener after the copyright page')
    md = '~~~ page src="harbor"\n~~~\n\nAfter the spread.\n'
    doc, _ = build(md, literary(show_number=False), front_matter='copyright',
                   right_hand_starts=True, page_designs=[SPREAD])
    left, right = pages_with(doc, 'Leftward'), pages_with(doc, 'Rightward')
    check('the spread is pages 2-3', left == [2] and right == [3], (left, right, len(doc)))


def test_long_part_title():
    print('52.4 a part title over two pages')
    p = literary()
    p['running_head'].update(show=True, content='chapter', caps=False)
    md = ('# Harbor\n\nWords in the harbor.\n\n=== ' + ' '.join(['Glacier'] * 160)
          + '\n\n# Ice\n\nCold words.\n')
    doc, _ = build(md, p)
    div = pages_with(doc, 'Glacier')
    check('the title runs over two pages', len(div) >= 2, div)
    for n in div:
        text = doc[n - 1].get_text()
        check(f'page {n}: no running head from Harbor', 'Harbor' not in text)
        check(f'page {n}: no folio', not re.search(r'(?m)^\s*\d+\s*$', text),
              re.findall(r'(?m)^\s*\d+\s*$', text))


def test_parts_in_a_row():
    print('52.6 part markers in a row, and one at the end')
    md = '=== North\n=== South\n\n# Crossing\n\nThe crossing.\n\n=== Coda\n'
    ms = manuscript.parse_markdown(md)
    parts = [c['part']['title'] for c in ms['chapters'] if c.get('part')]
    check('North, South and Coda each have a chapter',
          parts == ['North', 'South', 'Coda'], parts)
    check('Crossing is Chapter 1', manuscript.chapter_numbers(ms['chapters'])
          == [None, 1, None], manuscript.chapter_numbers(ms['chapters']))
    names = manuscript.book_anchors(ms['chapters'])
    check('Crossing is #chapter-1', 'chapter-1' in names[1], names)
    doc, _ = build(md, literary(), include_toc=True)
    for w in ('North', 'South', 'Coda'):
        body = [n for n in pages_with(doc, w) if 'Contents' not in doc[n - 1].get_text()]
        check(f'{w} has a divider page', body, pages_with(doc, w))
    marks = [t for _lv, t, _pg in doc.get_toc()]
    check('all three are bookmarked', all(w in marks for w in ('North', 'South', 'Coda')),
          marks)
    toc = next((pg.get_text() for pg in doc if 'Contents' in pg.get_text()), '')
    check('all three are in the contents', all(w in toc for w in ('North', 'South', 'Coda')),
          toc)
    out = os.path.join(TMP, 'parts.epub')
    epub.build_epub(manuscript.parse_markdown(md), literary(), out, dict(META, include_toc=True))
    with zipfile.ZipFile(out) as z:
        texts = {n: z.read(n).decode('utf-8') for n in z.namelist() if n.endswith('.xhtml')}
    nav = next(t for t in texts.values() if 'epub:type="toc"' in t)
    check('the EPUB lists all three', all(w in nav for w in ('North', 'South', 'Coda')), nav[-800:])
    check('no empty chapter documents',
          all('Crossing' in t for n, t in texts.items() if '/chapter' in n),
          [n for n, t in texts.items() if '/chapter' in n and 'Crossing' not in t])


def test_part_page_list():
    print('52.7 the page list and a part divider')
    md = '# Harbor\n\nShort.\n\n=== Winter\n\n# Ice\n\nCold.\n'
    out = os.path.join(TMP, 'pl.pdf')
    p = literary()
    ms = manuscript.parse_markdown(md)
    res = engine.build_pdf(ms, p, out, dict(META))
    pages = res.get('print_pages') or []
    marks, plist = epub.print_page_marks(manuscript.parse_markdown(md)['chapters'],
                                         pages, True)
    href = dict(plist)
    doc = fitz.open(out)
    div = pages_with(doc, 'Winter')
    check('the divider is page 2', div == [2], div)
    check('folio 2 goes to the divider', href.get(2, '').startswith('part001.xhtml'), plist)
    epath = os.path.join(TMP, 'pl.epub')
    epub.build_epub(manuscript.parse_markdown(md), p, epath,
                    dict(META, print_pages=pages, print_pages_key=res.get('print_pages_key')))
    with zipfile.ZipFile(epath) as z:
        part = z.read('OEBPS/part001.xhtml').decode('utf-8')
    check('the divider document has page 2\'s marker', 'id="page2"' in part, part[:400])


def test_columns_figure_opener():
    print('52.8 two columns, a chapter opening on a full-page figure')
    p = copy.deepcopy(A.load_preset('game-rulebook-two-column'))
    md = ('# Maps\n\n~~~ figure src="map.png" full="page"\n~~~\n\n'
          'The first paragraph after the map.\n\nMore words.\n')
    out = os.path.join(TMP, 'cf.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p, out, dict(META))
    pages = res.get('print_pages') or []
    doc = fitz.open(out)
    # the entry for the paragraph's page points at the paragraph (block 1),
    # not back at the figure (block 0)
    on = [e for e in pages if e[2] == 1]
    check('the paragraph has a page list entry', on, pages)


def test_untitled_chapter_heading():
    print('52.9 a heading in an untitled, unnumbered chapter')
    md = ('# Harbor\n\nWords.\n\n#* | Jo Vale\n\n## Across the Ice\n\nMore words.\n')
    p = literary()
    p['toc'] = {'depth': 2}
    doc, _ = build(md, p, include_toc=True)
    toc = {t: lv for lv, t, _pg in doc.get_toc()}
    check('Across the Ice is not under Harbor',
          toc.get('Across the Ice') == toc.get('Harbor'), toc)


TESTS = [test_figure_opener, test_two_line_title, test_spread_opener, test_long_part_title,
         test_parts_in_a_row, test_part_page_list, test_columns_figure_opener,
         test_untitled_chapter_heading]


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
