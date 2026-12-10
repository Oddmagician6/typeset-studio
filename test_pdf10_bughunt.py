"""PDF files are what they say  (run: python test_pdf10_bughunt.py).

Joint bug hunt, round 10, section 42 (PDF file correctness):

    42.1  a full-bleed plate opening a chapter is its opener: no blank page
    42.2  a damaged wrap font is a cover check, not an aborted package
    42.3  wrap PDFs carry TrimBox and BleedBox
    42.4  an author's `{#ts-ol-1}` / `{#ts-ix-…}` can't take over bookmarks
    42.5  the package names live transparency in a wrap
    42.6  a fillable field stops at the trim
    42.7  a part title over two pages bookmarks its first
    42.9  press_check looks at every page's boxes and at widgets
    42.10 wrap PDFs carry the book's title, author and language (43.14)
"""

import copy, json, os, re, shutil, sys, tempfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh42-')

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


def preset(**chapter):
    p = copy.deepcopy(PRESET)
    p['chapter'].update(chapter)
    return p


def build(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p or preset(), out,
                           dict(META, **meta))
    return fitz.open(out), res


def pages_with(doc, words):
    return [i for i, pg in enumerate(doc) if words.lower() in pg.get_text().lower()]


def link_pages(doc):
    return [(pg.number, l.get('page')) for pg in doc for l in pg.get_links()
            if l.get('kind') == fitz.LINK_GOTO]


# ---------------------------------------------------------------- 42.1
def test_plate_opener():
    print('\na full-bleed plate opening a chapter')
    md = ('~~~ figure src="map.png" full="bleed"\n~~~\n\n' + PARA
          + '\n\n# Two\n\nBack to [the start](#chapter-1).\n')
    d, _ = build(md, preset(show_number=False, sink=2.0), bleed=True)
    toc = d.get_toc()
    first_text = pages_with(d, 'tide came in')
    check('42.1 no blank page before the plate', len(d[0].get_text().strip()) == 0
          and d[0].get_images() != [], [len(p.get_images()) for p in d])
    check('42.1 the text follows on the next page', first_text[:1] == [1], first_text)
    check('42.1 the chapter link lands on the plate', link_pages(d) and
          all(t == 0 for _, t in link_pages(d)), link_pages(d))
    # an untitled chapter with its number hidden has no bookmark of its own
    # since 52.11 (it used to be "Chapter 1", on the plate): none lands
    # before the chapter that has one
    check('42.1 no bookmark names the hidden number',
          toc and [t for _lv, t, _pg in toc] == ['Two'], toc)


# ---------------------------------------------------------------- 42.4, 42.7
def test_bookmarks():
    print('\nbookmarks')
    md = ('# One\n\n' + PARA + '\n\n# Two\n\nMarker {#ts-ol-1} here. ' + PARA
          + '\n\nSee [the marker](#ts-ol-1).\n')
    d, _ = build(md)
    toc = d.get_toc()
    one, two = pages_with(d, 'one')[0], pages_with(d, 'marker')[0]
    check('42.4 chapter one\'s bookmark stays on chapter one',
          toc and toc[0][2] == one + 1, (toc, one, two))
    check('42.4 the author\'s link still reaches the marker',
          any(t == two for _, t in link_pages(d)), link_pages(d))
    check('42.4 index links are out of a writer\'s reach',
          engine._index_anchor('k')[0] == '_')

    md = '=== ' + 'Northern ' * 160 + '\n\n# One\n\n' + PARA + '\n'
    d, _ = build(md)
    toc = d.get_toc()
    first = pages_with(d, 'northern')
    check('42.7 the title runs over two pages', len(first) >= 2, first)
    check('42.7 its bookmark opens the first', toc and toc[0][2] == first[0] + 1,
          (toc[:2], first))


# ---------------------------------------------------------------- 42.2, 42.3, 42.5, 42.10
def _book_setup():
    import wrap_design
    shutil.copytree(os.path.join(HERE, 'fonts'), os.path.join(TMP, 'fonts'))
    shutil.copytree(os.path.join(HERE, 'covers'), os.path.join(TMP, 'covers'),
                    ignore=shutil.ignore_patterns('assets'))
    A.FONT_DIR = engine.FONT_DIR = wrap_design.FONT_DIR = os.path.join(TMP, 'fonts')
    A.COVER_DIR = os.path.join(TMP, 'covers')
    A.PROJECT_DIR = os.path.join(TMP, 'projects')
    A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
    A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
    A.OUT_DIR = os.path.join(TMP, 'out')
    A.UPLOAD_DIR = os.path.join(TMP, 'uploads')
    A.SETTINGS_PATH = os.path.join(TMP, 'settings.json')
    for d in (A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.OUT_DIR):
        os.makedirs(d, exist_ok=True)


def make_book(pid, **over):
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8') as f:
        f.write('# One\n\n' + PARA + '\n\n# Two\n\n' + PARA + '\n')
    data = dict(name=pid, title='Marées du Nord', author='Jo Vale', language='fr',
                preset='classic-literary', format='pdf', manuscript_file=pid + '.md',
                manuscript_type='file', cover_file='', cover_mode='designed',
                cover_template='ashforge-house', created='2026-01-01T00:00:00',
                updated='2026-01-01T00:00:00', front_matter='none',
                print_retailer='ingramspark', print_binding='paperback', print_paper='white')
    data.update(over)
    A.save_project_file(pid, data)
    return data


def test_wraps():
    print('\nwrap PDFs')
    import wrap_design
    _book_setup()
    fonts = os.path.join(TMP, 'fonts')
    good = sorted(f for f in os.listdir(fonts) if f.endswith('.ttf'))[0]
    with open(os.path.join(fonts, good), 'rb') as fh:
        data = fh.read()
    with open(os.path.join(fonts, 'Broken.ttf'), 'wb') as fh:
        fh.write(data[:len(data) // 3])
    check('42.2 a truncated font is not a usable font', wrap_design.font_file('Broken.ttf') is None
          and wrap_design.font_file(good))
    design = {'elements': [
        {'id': 'bg', 'type': 'rect', 'fill': 'sheet', 'color': '#1a6b2a', 'opacity': 0.5},
        {'id': 't', 'type': 'text', 'anchor': 'front', 'x': 0.5, 'y': 1, 'w': 4,
         'text': 'Marées du Nord', 'font': 'Broken.ttf', 'size': 30, 'color': '#ffffff'}]}
    make_book('wrapd', cover_mode='wrap', wrap_design=design,
              wrap_front_file='wrapd-wrap-front.jpg', last_page_count=120)
    try:
        info = A.build_print_package(A.load_project('wrapd'), 'print')
        ok = True
    except Exception as e:
        info, ok = {}, e
    check('42.2 a damaged wrap font doesn\'t stop Send to print', ok is True, ok)
    rows = [ch['detail'] for ch in info.get('checks', []) if ch['label'] == 'Cover wrap']
    check('42.2 the package names it', any('Broken.ttf' in r and 'damaged' in r for r in rows),
          rows)
    tr = [ch for ch in info.get('checks', []) if ch['label'] == 'Cover transparency']
    check('42.5 the wrap\'s transparency is named for IngramSpark', len(tr) == 1, tr)

    # the wrap itself: boxes and metadata
    dims = A._wrap_dims({'wrap_retailer': 'kdp', 'wrap_binding': 'paperback',
                         'wrap_paper': 'white', 'wrap_trim_w': 6, 'wrap_trim_h': 9}, 200)
    g = engine.wrap_geometry(dims)
    meta = {'title': 'Marées du Nord', 'author': 'Jo Vale', 'language': 'fr'}
    out = os.path.join(TMP, 'designed.pdf')
    solid = {'elements': [{'id': 'bg', 'type': 'rect', 'fill': 'sheet', 'color': '#1a6b2a'}]}
    wrap_design.build_pdf(solid, dims, out, meta)
    check('42.5 an opaque wrap has no live transparency', engine.live_transparency(out) == 0)
    tpl = A.load_cover_template('ashforge-house')
    out2 = os.path.join(TMP, 'templated.pdf')
    engine.build_cover_wrap(tpl, engine._register_cover_fonts(tpl, engine.register_fonts(PRESET)),
                            meta, dims, out2)
    for label, path in (('designed', out), ('template', out2)):
        with fitz.open(path) as d:
            pg = d[0]
            e = g['edge'] * 72
            want = fitz.Rect(e, e, pg.mediabox.width - e, pg.mediabox.height - e)
            check(f'42.3 the {label} wrap\'s TrimBox is the finished cover',
                  d.xref_get_key(pg.xref, 'TrimBox')[0] != 'null'
                  and abs(pg.trimbox.width - want.width) < 0.5
                  and abs(pg.trimbox.height - want.height) < 0.5, pg.trimbox)
            check(f'42.3 its BleedBox is the sheet',
                  d.xref_get_key(pg.xref, 'BleedBox')[0] != 'null'
                  and abs(pg.bleedbox.width - pg.mediabox.width) < 0.5)
            md = d.metadata
            lang = d.xref_get_key(d.pdf_catalog(), 'Lang')
            check(f'42.10 the {label} wrap names the book',
                  md.get('title') == 'Marées du Nord' and md.get('author') == 'Jo Vale'
                  and 'fr' in lang[1], (md, lang))
        rows = {r['label']: r for r in engine.press_check(path, colour=True)}
        check(f'42.9 press_check passes the {label} wrap\'s boxes', rows['Trim box']['ok'],
              rows['Trim box'])


# ---------------------------------------------------------------- 42.6, 42.9
def test_fields_and_press_check():
    print('\nfillable fields and press_check')
    import wrap_design
    design = {'name': 'sheet', 'elements': [
        {'id': 'f', 'type': 'field', 'kind': 'line', 'name': 'Low', 'anchor': 'front',
         'x': 1, 'y': 8.75, 'w': 2, 'h': 0.5}]}
    out = os.path.join(TMP, 'sheet.pdf')
    wrap_design.build_sheet_pdf(design, 6, 9, out)
    with fitz.open(out) as d:
        ws = list(d[0].widgets())
        inside = ws and fitz.Rect(ws[0].rect) in d[0].rect + (-0.5, -0.5, 0.5, 0.5)
        check('42.6 the field stops at the trim', bool(inside),
              [w.rect for w in ws] + [d[0].rect])
        check('42.6 it is still there', ws and ws[0].rect.height > 10, ws)

    # a two-page file with a TrimBox on page one only and a widget on page two
    out = os.path.join(TMP, 'two.pdf')
    from reportlab.pdfgen import canvas as C
    c = C.Canvas(out, pagesize=(432, 648))
    c.setTrimBox((0, 0, 432, 648))
    c.drawString(72, 72, 'one')
    c.showPage()
    c.setTrimBox(None)
    c.acroForm.textfield(name='x', x=72, y=72, width=100, height=20)
    c.showPage()
    c.save()
    rows = {r['label']: r for r in engine.press_check(out)}
    check('42.9 a page without a TrimBox is named', not rows['Trim box']['ok']
          and 'page 2' in rows['Trim box']['detail'], rows['Trim box'])
    check('42.9 a form field counts as an annotation', not rows['Annotations']['ok'],
          rows['Annotations'])


TESTS = [test_plate_opener, test_bookmarks, test_wraps, test_fields_and_press_check]
if __name__ == '__main__':
    for t in TESTS:
        try:
            t()
        except Exception as e:
            import traceback; traceback.print_exc()
            check(t.__name__ + ' ran', False, f'{type(e).__name__}: {e}')
    shutil.rmtree(TMP, ignore_errors=True)
    print('\nALL PASS' if not fails else f'\n{len(fails)} FAILED: ' + ', '.join(fails))
    sys.exit(1 if fails else 0)
