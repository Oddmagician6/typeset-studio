"""Notes and cross-references stay fixed  (run: python test_notes9_bughunt.py).

Joint bug hunt, round 9, section 39 (notes & cross-references):

    39.1  a note defined twice is named in preflight
    39.2  a note cited in a decorative opener and again later sits with the first
    39.3  a note cited in a table caption is numbered and printed, both books
    39.4  a note cited only from another note prints, on the citer's page
    39.5  a full-bleed picture's caption note prints on the picture's page
    39.6  `{page: x}` in a Book settings page prints the page (PDF) or links (EPUB)
    39.7  an author's `{#note-1-1}` keeps its own destination in the PDF
    39.8  a drop cap, raised initial or small-caps lead-in keeps its links
    39.9  an anchor written twice is named in preflight
    39.10 an EPUB-only build names a `{page: x}` that points nowhere
    39.12 a table cell's anchor lands in its own cell
    39.13 undefined citations and unused definitions are named in preflight

The rich editor's side (39.11, a page reference inside a link) is in
test_rich_editor.js `bh39-*`.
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


TMP = tempfile.mkdtemp(prefix='ts-bh39-')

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

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PRESET = copy.deepcopy(A.load_preset('classic-literary'))
PARA = 'The tide came in over the stones while the bell kept its silence. ' * 8
_n = [0]


def preset(place='end', opener=None):
    p = copy.deepcopy(PRESET)
    p.setdefault('endnotes', {})['placement'] = place
    if opener:
        p['chapter']['open_style'] = opener
    return p


def build(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p or preset(), out,
                           dict(META, **meta))
    return fitz.open(out), res


def build_epub(md, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'e{_n[0]}.epub')
    ms = manuscript.parse_markdown(md)
    epub.build_epub(ms, PRESET, out, dict(META, **meta))
    z = zipfile.ZipFile(out)
    files = {n: z.read(n).decode('utf-8', 'replace') for n in z.namelist()
             if n.endswith('.xhtml')}
    z.close()
    return out, ms, files


def pages_with(doc, words):
    # case aside: the classic style sets an opening's first words in capitals
    return [i for i, pg in enumerate(doc) if words.lower() in pg.get_text().lower()]


def details(rows, label):
    return ' / '.join(r['detail'] for r in rows if r['label'] == label)


# ---------------------------------------------------------------- 39.1, 39.9, 39.10, 39.13
def test_preflight():
    print('\npreflight names notes and anchors that go wrong')
    md = ('# One\n\nText[^source] and[^survery] by the vault{#vault}, see {page: old-map}.\n\n'
          '[^source]: Survey ledger.\n[^source]: Harbor register.\n'
          '[^survey]: Harbor survey, 1904.\n\n'
          '# Two\n\nThe other vault{#vault} and [the vault](#vault).\n')
    ms = manuscript.parse_markdown(md)
    rows = A._ref_issue_checks(ms['ref_issues'])
    notes = details(rows, 'Notes')
    check('39.1 a note defined twice is named', 'defined twice' in notes and '[^source]' in notes,
          notes)
    check('39.1 the later definition still prints, as before',
          ms['chapters'][0]['notes'][0]['text'] == 'Harbor register.')
    check('39.13 an undefined citation is named', 'never defined' in notes and '[^survery]' in notes,
          notes)
    check('39.13 an unused definition is named', 'never cited' in notes and '[^survey]' in notes,
          notes)
    anchors = details(rows, 'Anchors')
    check('39.9 an anchor written in two chapters is named', '{#vault}' in anchors
          and 'chapters 1, 2' in anchors, anchors)
    check('39.10 a dangling page reference is named', '#old-map' in details(rows, 'Page references'))

    clean = manuscript.parse_markdown('# One\n\nText[^a] and {#here}, {page: here}.\n\n[^a]: Fine.\n')
    check('a clean book has none of these rows', A._ref_issue_checks(clean['ref_issues']) == [],
          A._ref_issue_checks(clean['ref_issues']))
    cited = manuscript.parse_markdown('# One\n\nText[^a].\n\n[^a]: See also [^b].\n[^b]: Inner.\n')
    check('a note cited only from another note is not "unused"',
          A._ref_issue_checks(cited['ref_issues']) == [])
    titled = manuscript.parse_markdown('# One\n\nA {#one} spot.\n')
    check('39.9 an anchor a chapter already named is named',
          '{#one}' in details(A._ref_issue_checks(titled['ref_issues']), 'Anchors'))

    # the PDF preflight carries the note and anchor rows (its page-reference
    # row is "In-book links", as before)
    _, res = build(md)
    pdf_rows = A._preflight(res, PRESET, 0)
    check('the PDF preflight names the duplicate note', '[^source]' in details(pdf_rows, 'Notes'))
    check('the PDF preflight names the duplicate anchor', '{#vault}' in details(pdf_rows, 'Anchors'))
    check('the PDF preflight still names the dead page reference once, as an in-book link',
          '#old-map' in details(pdf_rows, 'In-book links')
          and not details(pdf_rows, 'Page references'))

    # 39.10: an EPUB-only build
    path, ms2, files = build_epub('# One\n\nSee {page: old-map}.\n')
    check('39.10 the ebook prints ?? for it', any('See ??.' in t for t in files.values()))
    erows = A._epub_checks(path, ms2, dict(META), PRESET) or []
    check('39.10 the EPUB preflight names it', '#old-map' in details(erows, 'Page references'),
          [r['label'] for r in erows])


# ---------------------------------------------------------------- 39.2
def test_opener_repeat():
    print('\na note cited in a drop-cap opener and again later')
    md = ('# One\n\nShort opening line here.[^map]\n\n' + '\n\n'.join([PARA] * 14)
          + '\n\nAgain the map.[^map]\n\n[^map]: Harbor map, 1904.\n')
    d, res = build(md, preset('foot', 'dropcap'))
    again = pages_with(d, 'Again the map')
    check('the repeat citation is pages later', again and again[0] > 1, again)
    check('39.2 the note sits on the opener\'s page', pages_with(d, 'Harbor map') == [0],
          pages_with(d, 'Harbor map'))
    check('nothing unplaced', res['notes_unplaced'] == 0)


# ---------------------------------------------------------------- 39.3
def test_table_caption():
    print('\na note cited in a table caption')
    md = ('# One\n\nBody text here.\n\n~~~ table caption="Recorded yields[^survey]"\n'
          'A | B\n1 | 2\n~~~\n\n[^survey]: Harbor survey, 1904.\n')
    ms = manuscript.parse_markdown(md)
    check('the caption\'s citation is numbered', ms['chapters'][0]['notes'][0]['label'] == 'survey'
          and 'never cited' not in details(A._ref_issue_checks(ms['ref_issues']), 'Notes'))
    for place in ('end', 'foot'):
        d, res = build(md, preset(place))
        text = ' '.join(pg.get_text() for pg in d).replace('\n', ' ')
        check(f'39.3 {place}: the caption prints its number', 'Recorded yields1' in text, text[:120])
        check(f'39.3 {place}: the note prints', '1.  Harbor survey' in text
              or '1.  Harbor survey' in text, text[-80:])
    _, _, files = build_epub(md)
    cap = re.findall(r'<caption>.*?</caption>', ''.join(files.values()), re.S)
    check('39.3 the ebook\'s caption links its note', cap and 'noteref-1-1' in cap[0]
          and 'endnotes.xhtml#note-1-1' in cap[0], cap)
    check('39.3 the ebook\'s note links back to it',
          'chapter001.xhtml#noteref-1-1' in files.get('OEBPS/endnotes.xhtml', ''))
    # a caption with no note prints as it always did
    d, _ = build('# One\n\n~~~ table caption="Plain *yields*"\nA | B\n~~~\n')
    check('a plain caption still prints', 'Plain yields' in d[0].get_text().replace('\n', ' '))


# ---------------------------------------------------------------- 39.4
def test_note_in_note():
    print('\na note cited only from inside another, at the foot')
    md = ('# One\n\nBody cites a.[^a]\n\n' + PARA
          + '\n\n[^a]: See also [^b].\n[^b]: Harbor inventory, 1904.\n')
    d, res = build(md, preset('foot'))
    check('39.4 the cited note prints, on its citer\'s page', pages_with(d, 'Harbor inventory') == [0],
          pages_with(d, 'Harbor inventory'))
    check('39.4 nothing is reported unplaced', res['notes_unplaced'] == 0, res['notes_unplaced'])


# ---------------------------------------------------------------- 39.5
def test_bleed_caption():
    print('\na full-bleed picture\'s caption cites a footnote')
    md = ('# One\n\n' + PARA + '\n\n~~~ figure src="map.png" full="bleed"\n'
          'Detail from the survey.[^map]\n~~~\n\n' + '\n\n'.join([PARA] * 6)
          + '\n\n[^map]: Harbor map, 1904.\n')
    d, res = build(md, preset('foot'), bleed=True)
    plate = pages_with(d, 'Detail from')
    check('39.5 the note prints on the picture\'s page', plate and pages_with(d, 'Harbor map') == plate,
          (plate, pages_with(d, 'Harbor map')))
    check('39.5 nothing unplaced', res['notes_unplaced'] == 0)
    # under the caption, on the band: below the caption's words
    if plate:
        pg = d[plate[0]]
        cap_y = pg.search_for('Detail from')[0].y0
        note_y = pg.search_for('Harbor map')[0].y0
        check('the note sits under the caption', note_y > cap_y, (cap_y, note_y))
    # endnotes: the plate's caption cites the Notes page as before
    d, res = build(md, preset('end'), bleed=True)
    check('endnotes still list it at the back', pages_with(d, 'Harbor map')
          and pages_with(d, 'Harbor map')[0] > plate[0])


# ---------------------------------------------------------------- 39.6
def test_matter_pageref():
    print('\na page reference in a Book settings foreword')
    md = '# One\n\n' + '\n\n'.join([PARA] * 8) + '\n\n# Two\n\nSecond.\n'
    d, res = build(md, foreword='See page {page: chapter-2}.')
    fw = d[pages_with(d, 'Foreword')[0]].get_text()
    two = pages_with(d, 'Second.')
    first = pages_with(d, 'Chapter 1')[0]
    want = two[0] - first + 1 if two else None
    check('39.6 the PDF prints chapter two\'s folio', f'See page {want}.' in fw, (fw, want))
    check('the page is a link to it',
          any(l.get('kind') == fitz.LINK_GOTO for l in d[pages_with(d, 'Foreword')[0]].get_links()))
    d, res = build(md, foreword='See page {page: nowhere}.')
    check('a dead one prints ?? and is named',
          'See page ??.' in d[0].get_text() and '#nowhere' in res['dead_links'], res['dead_links'])
    _, _, files = build_epub(md, foreword='See page {page: chapter-2}.')
    fw = files.get('OEBPS/foreword.xhtml', '')
    check('39.6 the ebook links it with the chapter\'s name',
          'See page <a href="chapter002.xhtml">Two</a>.' in fw, re.findall(r'See page.*?</p>', fw))


# ---------------------------------------------------------------- 39.7
def test_note_anchor_name():
    print('\nan author anchor named like a note')
    md = ('# One\n\nOpening words.\n\nThe survey marker{#note-1-1} stands here.[^a]\n\n'
          '[^a]: A note.\n\n'
          '# Two\n\nSee [survey marker](#note-1-1).\n')
    d, res = build(md, preset('end'))
    marker = pages_with(d, 'survey marker stands')[0]
    notes = pages_with(d, 'A note.')[-1]
    link_pg = pages_with(d, 'See survey marker')[0]
    to = [l.get('page') for l in d[link_pg].get_links() if l.get('kind') == fitz.LINK_GOTO]
    check('39.7 the link lands on the marker, not the Notes page', to == [marker], (to, marker, notes))
    cite = [l.get('page') for l in d[marker].get_links() if l.get('kind') == fitz.LINK_GOTO]
    check('the citation still lands on the Notes page', notes in cite, (cite, notes))


# ---------------------------------------------------------------- 39.8
def test_opener_links():
    print('\na decorative opener keeps its links')
    md = ('# One\n\nSee [the appendix](#appendix) for more of the tale told here, and more.\n\n'
          'More.\n\n# Appendix\n\nEnd.\n')
    for style in ('dropcap', 'raised_initial', 'smallcaps_leadin'):
        d, _ = build(md, preset('end', style))
        links = [l.get('page') for l in d[0].get_links() if l.get('kind') == fitz.LINK_GOTO]
        app_pg = pages_with(d, 'Chapter 2')
        check(f'39.8 {style}: the link still goes to the appendix', links == app_pg[:1],
              (links, app_pg))
    # a link that the lead-in's capitals part in two keeps its target's case
    md2 = ('# One\n\n[See the Long Appendix now](#Far-Away) for more of the tale.\n\n'
           '# Appendix\n\nEnd{#Far-Away}.\n')
    d, _ = build(md2, preset('end', 'smallcaps_leadin'))
    links = [l.get('page') for l in d[0].get_links() if l.get('kind') == fitz.LINK_GOTO]
    check('39.8 a link the lead-in parts stays one target',
          links and set(links) == set(pages_with(d, 'Chapter 2')[:1]), links)
    # a link that opens the paragraph: the initial is plain, the rest links
    md3 = '# One\n\n[Seeing the appendix](#appendix) helps.\n\n# Appendix\n\nEnd.\n'
    for style in ('dropcap', 'raised_initial'):
        d, _ = build(md3, preset('end', style))
        t = d[0].get_text().replace('\n', ' ')
        links = [l.get('page') for l in d[0].get_links() if l.get('kind') == fitz.LINK_GOTO]
        check(f'{style}: a link opening the paragraph keeps its words and target',
              'eeing the appendix' in t and links, (t[:80], links))


# ---------------------------------------------------------------- 39.12
def test_table_anchor():
    print('\nan anchor in a table cell')
    md = ('# One\n\n~~~ table\nSurvey point{#survey} | Harbor entrance\nOther | Row\n~~~\n\n'
          '# Two\n\nSee [the point](#survey).\n')
    d, _ = build(md)
    link_pg = pages_with(d, 'See the point')[0]
    to = [l for l in d[link_pg].get_links() if l.get('kind') == fitz.LINK_GOTO]
    harbor = d[0].search_for('Harbor')[0]
    point = d[0].search_for('point')[0]
    x = to[0]['to'].x if to else None
    check('39.12 the destination is in the first cell', to and x < harbor.x0 - 2,
          (x, point, harbor))


for t in (test_preflight, test_opener_repeat, test_table_caption, test_note_in_note,
          test_bleed_caption, test_matter_pageref, test_note_anchor_name, test_opener_links,
          test_table_anchor):
    try:
        t()
    except Exception as e:
        import traceback; traceback.print_exc()
        check(t.__name__ + ' ran', False, f'{type(e).__name__}: {e}')

shutil.rmtree(TMP, ignore_errors=True)
print('\nALL PASS' if not fails else f'\n{len(fails)} FAILED: ' + ', '.join(fails))
sys.exit(1 if fails else 0)
