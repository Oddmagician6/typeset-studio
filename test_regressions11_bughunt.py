"""Round-10 fixes hold up  (run: python test_regressions11_bughunt.py).

Joint bug hunt, round 11, section 45 (regressions since 1.16.4):

    45.1  a plate caption's note citing another note twice prints it once
    45.2  a caption-only note on a two-column bleed plate prints on the plate
    45.5  a literal ` word\\="` in an attribute value survives, and differs
          from ` word="`
    45.6  a stat block link label `A\\]` keeps its backslash
    45.7  Greek capitals keep the accent of the disjunctive `ή`
    45.8  `widths="1e308,1e308"` gives equal shares, not 0% or NaN
    45.9  the EPUB Foreword page-reference check reads paragraphs as set,
          and says nothing for a page-by-page ebook (no Foreword there)
    45.10 a private-use language tag may repeat a one-letter subtag
    45.11 a book title holding `/ca 0.5` is no transparency
    45.12 press check reads page boxes in one coordinate space

The rich editor's side (45.3 a `<br>` in a pasted cell, and the JS mirrors of
45.5/45.6) is in test_rich_editor.js `bh45-*`.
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


TMP = tempfile.mkdtemp(prefix='ts-bh45-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
import engine
import epub
import doc_model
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


def preset(place='foot', cols=1):
    p = copy.deepcopy(PRESET)
    p.setdefault('endnotes', {})['placement'] = place
    if cols == 2:
        p['columns'] = {'count': 2, 'gap': 0.25}
    return p


def build(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p or preset(), out,
                           dict(META, **meta))
    return fitz.open(out), res


def count_on(doc, words):
    return sum(pg.get_text().lower().count(words.lower()) for pg in doc)


def pages_with(doc, words):
    return [i for i, pg in enumerate(doc) if words.lower() in pg.get_text().lower()]


# ---------------------------------------------------------------- 45.1, 45.2
def test_plate_notes():
    print('\nnotes on full-bleed plates')
    md = ('# One\n\n' + PARA + '\n\n~~~ figure src="map.png" full="bleed"\n'
          'Detail from the survey.[^a]\n~~~\n\n' + '\n\n'.join([PARA] * 4)
          + '\n\n[^a]: See[^b] and again[^b].\n[^b]: Harbor inventory.\n')
    d, res = build(md, bleed=True)
    check('45.1 the twice-cited note prints once', count_on(d, 'Harbor inventory') == 1,
          count_on(d, 'Harbor inventory'))

    md = ('# One\n\n' + '\n\n'.join([PARA] * 2) + '\n\n~~~ figure src="map.png" full="bleed"\n'
          'Detail from the survey.[^a]\n~~~\n\n' + '\n\n'.join([PARA] * 4)
          + '\n\n[^a]: Harbor ledger entry.\n')
    d, res = build(md, preset('foot', cols=2), bleed=True)
    plate = pages_with(d, 'Detail from')
    check('45.2 a two-column plate prints its caption note', plate
          and pages_with(d, 'Harbor ledger entry') == plate,
          (plate, pages_with(d, 'Harbor ledger entry')))
    check('45.2 nothing unplaced', res['notes_unplaced'] == 0, res['notes_unplaced'])


# ---------------------------------------------------------------- 45.5, 45.6
def test_escapes():
    print('\nattribute values and stat block link labels')
    lit = 'Example width\\="wide"'
    plain = 'Example width="wide"'
    a, b = manuscript.attr_value_md(lit), manuscript.attr_value_md(plain)
    check('45.5 the two values are written differently', a != b, (a, b))
    for v in (lit, plain, 'a b\\\\="c"', 'plain'):
        back = manuscript.parse_attrs('title="' + manuscript.attr_value_md(v) + '"')['title']
        check(f'45.5 {v!r} round-trips', back == v, back)
    md = doc_model.to_markdown([{'type': 'docblock', 'block_type': 'poem', 'attrs': {'title': lit},
                                 'children': [{'type': 'stanza', 'lines': [
                                     {'runs': [doc_model._run('A')]}]}]}])
    check('45.5 and through the doc model', doc_model.from_markdown(md)[0]['attrs']['title'] == lit, md)

    blocks = doc_model.from_markdown('# One\n\n~~~ statblock\n# Imp\nLanguages: Aquan\n~~~\n')
    sb = [x for x in blocks if x['type'] == 'docblock'][0]
    sb['children'][1]['runs'] = [doc_model._run('Languages: '),
                                 doc_model._run('A\\]', link='https://example.test/a')]
    line = [l for l in doc_model.to_markdown(blocks).split('\n') if l.startswith('Languages')][0]
    m = manuscript.LINK_RE.search(manuscript._park_escapes(line))
    check('45.6 the label keeps its backslash', m is not None
          and manuscript._restore_escapes(m.group(1)) == 'A\\]', line)


# ---------------------------------------------------------------- 45.7, 45.10
def test_language():
    print('\nGreek capitals and private-use tags')
    up = manuscript.upper_for('ναι ή όχι, ήλιος', 'el')
    check('45.7 the disjunctive ή keeps its accent', up == 'ΝΑΙ Ή ΟΧΙ, ΗΛΙΟΣ', up)
    check('45.7 decomposed too', manuscript.upper_for('ή όχι', 'el') == 'Ή ΟΧΙ',
          manuscript.upper_for('ή όχι', 'el'))
    check('Turkish still dotted', manuscript.upper_for('izmir', 'tr') == 'İZMİR')
    check('45.10 x-a-a is a valid tag', epub.lang_tag_ok('x-a-a'))
    check('45.10 en-x-a-a too', epub.lang_tag_ok('en-x-a-a'))
    check('a repeated extension is still refused', not epub.lang_tag_ok('en-u-ca-u-nu'))


# ---------------------------------------------------------------- 45.8
def test_huge_shares():
    print('\nhuge table shares')
    check('45.8 EPUB shares are equal', epub._table_shares('1e308,1e308', 2) == [0.5, 0.5],
          epub._table_shares('1e308,1e308', 2))
    md = '# One\n\n~~~ table widths="1e308,1e308"\nNorth | 12\nSouth | 9\n~~~\n'
    try:
        d, _ = build(md)
        ok = pages_with(d, 'North') != []
    except Exception as e:
        ok = e
    check('45.8 the PDF builds', ok is True, ok)


# ---------------------------------------------------------------- 45.9
def test_matter_pagerefs():
    print('\nForeword page references in the EPUB checks')
    ms = manuscript.parse_markdown('# One\n\nText.\n')
    meta = dict(META, foreword='See {page:\nannex} first.')
    check('45.9 a reference split over two lines is named',
          epub.matter_pageref_misses(ms, meta, PRESET) == ['annex'],
          epub.matter_pageref_misses(ms, meta, PRESET))
    out = os.path.join(TMP, 'fw.epub')
    epub.build_epub(ms, PRESET, out, dict(META))
    meta = dict(META, foreword='See {page: annex} first.', ebook_layout='fixed')
    rows = A._epub_checks(out, ms, meta, PRESET) or []
    check('45.9 a page-by-page ebook names no Foreword reference',
          not any('annex' in r['detail'] for r in rows), [r['detail'] for r in rows if 'annex' in r['detail']])


# ---------------------------------------------------------------- 45.11, 45.12
def test_pdf_checks():
    print('\nPDF transparency and page boxes')
    path = os.path.join(TMP, 'opaque.pdf')
    d = fitz.open()
    d.new_page(width=300, height=400).insert_text((40, 60), 'Opaque cover')
    d.set_metadata({'title': 'PDF Reference /ca 0.5', 'author': 'x'})
    d.save(path)
    check('45.11 the title is no transparency', engine.live_transparency(path) == 0,
          engine.live_transparency(path))

    path = os.path.join(TMP, 'shift.pdf')
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    d.xref_set_key(p.xref, 'MediaBox', '[0 100 600 900]')
    d.xref_set_key(p.xref, 'BleedBox', '[0 100 600 900]')
    d.xref_set_key(p.xref, 'TrimBox', '[10 110 590 890]')
    d.save(path)
    row = [r for r in engine.press_check(path) if r['label'] == 'Trim box'][0]
    check('45.12 nested boxes on a shifted page pass', row['ok'], row['detail'])
    path = os.path.join(TMP, 'bad.pdf')
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    d.xref_set_key(p.xref, 'TrimBox', '[10 10 700 790]')
    d.save(path)
    row = [r for r in engine.press_check(path) if r['label'] == 'Trim box'][0]
    check('a trim past the page still fails', not row['ok'], row['detail'])


for t in (test_plate_notes, test_escapes, test_language, test_huge_shares,
          test_matter_pagerefs, test_pdf_checks):
    try:
        t()
    except Exception as e:
        import traceback; traceback.print_exc()
        check(t.__name__ + ' ran', False, f'{type(e).__name__}: {e}')

shutil.rmtree(TMP, ignore_errors=True)
print('\nALL PASS' if not fails else f'\n{len(fails)} FAILED: ' + ', '.join(fails))
sys.exit(1 if fails else 0)
