"""Round-9 fixes hold up  (run: python test_regressions10_bughunt.py).

Joint bug hunt, round 10, section 41 (regressions since 1.16.3):

    41.1  a caption anchor on an empty table doesn't stop the PDF build
    41.2  `widths="0,0,1"` on a two-column table builds the EPUB
    41.3  `header="²"` builds both books
    41.4  a note cited only from a plate caption's note prints
    41.5  a note cited in prose and on plates prints once, with the prose
    41.6  a drop cap after an opening quote keeps the link
    41.8  a deferred table caption marks the page it starts on
    41.9  a tall row doesn't stop the header repeating for the rest
    41.10 a full-page EPUB plate ignores the inline default width
    41.11 a page reference inside a Foreword link isn't a nested link
    41.12 the EPUB preflight names a dangling page reference in the Foreword

The rich editor's side (41.7, pasting `<td><p>` cells) is in
test_rich_editor.js `bh41-*`.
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


TMP = tempfile.mkdtemp(prefix='ts-bh41-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
import engine
import epub
import manuscript
import fitz
from PIL import Image

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
Image.new('RGB', (600, 900), (30, 90, 160)).save(os.path.join(FIG, 'map.png'))
Image.new('RGB', (1600, 800), (160, 90, 30)).save(os.path.join(FIG, 'wide.png'))

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PRESET = copy.deepcopy(A.load_preset('classic-literary'))
PARA = 'The tide came in over the stones while the bell kept its silence. ' * 8
_n = [0]


def preset(place='end', **chapter):
    p = copy.deepcopy(PRESET)
    p.setdefault('endnotes', {})['placement'] = place
    p['chapter'].update(chapter)
    return p


def build(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p or preset(), out,
                           dict(META, **meta))
    return fitz.open(out), res


def build_epub(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'e{_n[0]}.epub')
    ms = manuscript.parse_markdown(md)
    res = epub.build_epub(ms, p or PRESET, out, dict(META, **meta))
    z = zipfile.ZipFile(out)
    files = {n: z.read(n).decode('utf-8', 'replace') for n in z.namelist()
             if n.endswith('.xhtml')}
    z.close()
    return res, ms, files


def pages_with(doc, words):
    return [i for i, pg in enumerate(doc) if words.lower() in pg.get_text().lower()]


# ---------------------------------------------------------------- 41.1-41.3
def test_table_guards():
    print('\ntable attributes and empty tables')
    md = '# One\n\nSee {page: survey}.\n\n~~~ table caption="Survey{#survey}"\n~~~\n'
    try:
        d, _ = build(md)
        ok = True
    except Exception as e:
        ok = e
    check('41.1 an empty captioned table builds the PDF', ok is True, ok)
    ms = manuscript.parse_markdown(md)
    check('41.1 the reference to its caption is named as dangling',
          '#survey' in ' '.join(r['detail'] for r in A._ref_issue_checks(ms['ref_issues'])))

    md = '# One\n\n~~~ table widths="0,0,1"\nNorth | 12\nSouth | 9\n~~~\n'
    try:
        build_epub(md)
        ok = True
    except Exception as e:
        ok = e
    check('41.2 widths="0,0,1" on two columns builds the EPUB', ok is True, ok)
    check('41.2 and falls back to automatic widths', epub._table_shares('0,0,1', 2) is None)
    check('an infinite share is refused too', epub._table_shares('inf,1', 2) is None)

    md = '# One\n\n~~~ table header="²"\nPlace | Count\nNorth | 12\nSouth | 9\n~~~\n'
    try:
        build(md)
        build_epub(md)
        ok = True
    except Exception as e:
        ok = e
    check('41.3 header="²" builds both books', ok is True, ok)
    check('41.3 and means one header row', manuscript.table_header_rows({'header': '²'}, 3) == 1)


# ---------------------------------------------------------------- 41.4, 41.5
def test_plate_notes():
    print('\nnotes on full-bleed plates')
    md = ('# One\n\n' + PARA + '\n\n~~~ figure src="map.png" full="bleed"\n'
          'Detail from the survey.[^a]\n~~~\n\n' + '\n\n'.join([PARA] * 4)
          + '\n\n[^a]: See also[^b].\n[^b]: Harbor inventory.\n')
    d, res = build(md, preset('foot'), bleed=True)
    plate = pages_with(d, 'Detail from')
    check('41.4 the chained note prints on the plate', plate and pages_with(d, 'Harbor inventory') == plate,
          (plate, pages_with(d, 'Harbor inventory')))
    check('41.4 nothing unplaced', res['notes_unplaced'] == 0, res['notes_unplaced'])

    md = ('# One\n\nThe survey began[^s] at dawn. ' + PARA + '\n\n'
          + '\n\n'.join([PARA] * 3)
          + '\n\n~~~ figure src="map.png" full="bleed"\nFirst plate.[^s]\n~~~\n\n'
          + '\n\n'.join([PARA] * 3)
          + '\n\n~~~ figure src="map.png" full="bleed"\nSecond plate.[^s]\n~~~\n\n'
          + PARA + '\n\n[^s]: Harbor survey ledger.\n')
    d, res = build(md, preset('foot'), bleed=True)
    cite = pages_with(d, 'survey began')
    note = pages_with(d, 'Harbor survey ledger')
    check('41.5 the note prints once, on its first citation\'s page', note == cite[:1],
          (cite, note, pages_with(d, 'First plate'), pages_with(d, 'Second plate')))


# ---------------------------------------------------------------- 41.6
def test_quoted_link_initial():
    print('\na decorative initial after an opening quote')
    md = ('# One\n\n“[Harbor lights](#appendix) were visible,” she said, and more of the tale.\n\n'
          'More.\n\n# Appendix\n\nEnd.\n')
    for style in ('dropcap', 'raised_initial'):
        d, _ = build(md, preset('end', open_style=style))
        t = d[0].get_text().replace('\n', ' ')
        links = [l.get('page') for l in d[0].get_links() if l.get('kind') == fitz.LINK_GOTO]
        check(f'41.6 {style}: the link still goes to the appendix',
              links and set(links) == set(pages_with(d, 'Chapter 2')[:1]), (links, t[:80]))
        check(f'41.6 {style}: the words are all there', 'arbor lights' in t, t[:80])


# ---------------------------------------------------------------- 41.8
def test_caption_page_mark():
    print('\na table caption moved to the next page marks that page')
    found = None
    for words in range(150, 420, 6):
        prose = ' '.join(f'w{i}' for i in range(words))
        md = (f'# One\n\n{prose}\n\n~~~ table caption="Harbor counts"\n'
              'Place | Count\nNorth | 12\nSouth | 9\n~~~\n')
        out = os.path.join(TMP, 'cap.pdf')
        res = engine.build_pdf(manuscript.parse_markdown(md), preset(), out, dict(META))
        d = fitz.open(out)
        cap = pages_with(d, 'Harbor counts')
        last = pages_with(d, f'w{words - 1}')
        d.close()
        if cap and last and cap[0] == last[0] + 1:
            found = (res, cap[0])
            break
    check('a book whose caption moves on was found', found is not None)
    if found:
        res, cap_pg = found
        folio = cap_pg + 1 - res['chapter_pages'][1] + 1
        entry = [e for e in res['print_pages'] if e[0] == folio]
        check('41.8 the caption\'s page lists the table', entry and entry[0][1:] == (1, 1), entry)


# ---------------------------------------------------------------- 41.9
def test_header_repeats_after_tall_row():
    print('\na table header repeats after a row it couldn\'t sit over')
    from reportlab.platypus import SimpleDocTemplate, Paragraph
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.pagesizes import letter
    out = os.path.join(TMP, 'tall.pdf')
    P = lambda t: Paragraph(t, ParagraphStyle('b', fontSize=10, leading=12))
    data = ([[P('HEADER'), P('H2')], ['first', 'x']]
            + [[P(f'row{i}'), P('x')] for i in range(60)])
    t = engine._TallRowTable(data, colWidths=[100, 60], rowHeights=[610, 40] + [None] * 60,
                             repeatRows=1)
    SimpleDocTemplate(out, pagesize=letter).build([t])
    d = fitz.open(out)
    texts = [p.get_text() for p in d]
    after = [t for t in texts[[i for i, t in enumerate(texts) if 'first' in t][0] + 1:]]
    check('41.9 every later page repeats the header', after and all('HEADER' in t for t in after),
          [t.split()[:3] for t in after][:4])
    check('41.9 no row is lost', all(f'row{i}' in ''.join(texts) for i in range(60)))


# ---------------------------------------------------------------- 41.10-41.12
def test_epub_matter_and_plates():
    print('\nEPUB plates and Foreword page references')
    p = copy.deepcopy(PRESET)
    p.setdefault('figure', {})['width'] = 0.30
    _, _, files = build_epub('# One\n\n~~~ figure src="wide.png" full="yes"\nWide.\n~~~\n\n'
                             '~~~ figure src="map.png"\nSmall.\n~~~\n', p)
    body = ''.join(files.values())
    full = re.search(r'<figure class="figure figure-full"[^>]*>.*?</figure>', body, re.S)
    check('41.10 the full-page plate has no inline default width',
          full and '30%' not in full.group(0), full and full.group(0)[:200])
    check('the inline figure keeps the style width', 'width:30%' in body)

    md = '# One\n\nText.\n\n# Two\n\nMore.\n'
    _, _, files = build_epub(md, foreword='[See {page: two} for details](#one)')
    fw = [v for k, v in files.items() if 'See ' in v and 'for details' in v]
    nested = fw and re.search(r'<a [^>]*>(?:(?!</a>).)*<a ', fw[0], re.S)
    check('41.11 no link inside a link on the Foreword page', fw and not nested,
          fw[0][fw[0].find('See'):][:200] if fw else files.keys())

    out = os.path.join(TMP, 'fw.epub')
    meta = dict(META, foreword='See {page: missing-map} first.')
    ms = manuscript.parse_markdown(md)
    epub.build_epub(ms, PRESET, out, meta)
    rows = A._epub_checks(out, ms, meta, PRESET) or []
    check('41.12 the EPUB preflight names the Foreword\'s dangling reference',
          any('missing-map' in r['detail'] for r in rows),
          [r['label'] for r in rows if not r['ok']])
    meta = dict(META, foreword='See {page: two} first.')
    rows = A._epub_checks(out, ms, meta, PRESET) or []
    check('a good Foreword reference is not named', not any('Page references' == r['label']
                                                            for r in rows))


for t in (test_table_guards, test_plate_notes, test_quoted_link_initial, test_caption_page_mark,
          test_header_repeats_after_tall_row, test_epub_matter_and_plates):
    try:
        t()
    except Exception as e:
        import traceback; traceback.print_exc()
        check(t.__name__ + ' ran', False, f'{type(e).__name__}: {e}')

shutil.rmtree(TMP, ignore_errors=True)
print('\nALL PASS' if not fails else f'\n{len(fails)} FAILED: ' + ', '.join(fails))
sys.exit(1 if fails else 0)
