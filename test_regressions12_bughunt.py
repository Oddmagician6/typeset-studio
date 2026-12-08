"""Round-11 fixes hold up, and their regressions stay fixed  (run: python test_regressions12_bughunt.py).

Joint bug hunt, round 12, section 49 (regressions since 1.16.5):

    49.1  headings taller than the page before a `span="yes"` block don't
          fail the build
    49.8  a heading and a small spanning figure that fit stay on the page
    49.2  a layer left off for a value that isn't a number doesn't fail the
          checks after it (the bleed check threw)
    49.3  a design saved with numbers as text ("0.5") draws and saves
    49.4  a part's untitled text after a chapter takes no `#chapter-N`, so a
          link to the chapter after it lands where it did in 1.16.5
    49.7  untitled text under a part marker on the first line is unnumbered,
          blank line above it or not (= 52.5)
    49.5  a word too long to break, drawn past its text box and off the page,
          is named by the designed-pages check
    49.6  a front-flap title that runs off the flap, with no copy under it,
          is warned about
    49.9  Greek: an already-capital disjunctive `Ή` keeps its accent
    49.10 a designed cover's copy cut at the footer is warned about on the
          book's cover page, its EPUB cover and the front-only preview
    49.11 a page taken out of the Page Plan and then renamed keeps its side
          and description; a new page under the old name doesn't take them
    49.12 the flowing EPUB's contents leave out a part's untitled text, as
          the PDF's do (= 52.10)
    49.13 Page Plan reads a placement's escaped `\\="` as the typesetter does
    49.14 a title with `/ShadingType /DeviceRGB` or `/Image /SMask 1` in it
          is not an RGB gradient or a soft mask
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


TMP = tempfile.mkdtemp(prefix='ts-bh49-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
shutil.copytree(os.path.join(HERE, 'covers'), os.path.join(TMP, 'covers'))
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

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
Image.new('RGB', (900, 300), (30, 90, 160)).save(os.path.join(FIG, 'strip.png'))

META = {'title': 'T', 'author': 'A', 'front_matter': 'none', 'include_toc': False}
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


def test_tall_heads_before_span():
    print('49.1 headings taller than the page before a spanning table')
    heads = ''.join(f'## Heading number {i} that runs long enough to wrap over '
                    f'several lines in its narrow column\n\n' for i in range(40))
    md = (f'# One\n\nA first paragraph.\n\n{heads}'
          '~~~ table span="yes"\nStep | What\n1 | Stone\n2 | Water\n~~~\n\nAfter.\n')
    try:
        doc, _ = build(md, rulebook())
        ok, err = True, ''
    except Exception as e:                       # LayoutError before the fix
        ok, err = False, repr(e)[:200]
    check('the book builds', ok, err)
    if ok:
        check('every heading prints', all(pages_with(doc, f'Heading number {i} ')
                                          for i in range(40)))
        last = pages_with(doc, 'Heading number 39 ')
        check('the last heading is on the table\'s page',
              last and last == pages_with(doc, 'Stone'), (last, pages_with(doc, 'Stone')))


def test_small_span_fits():
    print('49.8 a heading and a small spanning figure that fit stay on the page')
    md = ('# One\n\nA short paragraph.\n\n## Map\n\n'
          '~~~ figure src="strip.png" span="yes"\nThe harbor.\n~~~\n\nAfter.\n')
    doc, _ = build(md, rulebook())
    img = [i + 1 for i, pg in enumerate(doc) if pg.get_images()]
    check('the figure is on page 1', img == [1], img)
    check('the heading is with it', pages_with(doc, 'Map') == img, (pages_with(doc, 'Map'), img))


PAGE = {'name': 'harbor', 'saved': '2026-12-07T10:00:00', 'elements': [
    {'id': 't', 'type': 'text', 'anchor': 'front', 'x': 0.75, 'y': 1.0, 'w': 4.0,
     'text': 'Harborward', 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
     'color': '#000000', 'align': 'left', 'tracking': 0},
    {'id': 'bad', 'label': 'Frame', 'type': 'rect', 'anchor': 'front', 'x': 'left', 'y': 3,
     'w': 2, 'h': 1, 'color': '#336699'}]}


def test_bad_layer_checks():
    print('49.2 a layer left off for a bad number, and the checks after it')
    p = copy.deepcopy(A.load_preset('classic-literary'))
    try:
        doc, res = build('# One\n\nText.\n\n~~~ page src="harbor"\n~~~\n', p,
                         page_designs=[PAGE])
        ok, err = True, ''
    except Exception as e:
        ok, err = False, repr(e)[:200]
    check('the book builds', ok, err)
    if ok:
        check('the bleed check ran', 'pages_bleed_wanted' in res, sorted(res)[:20])
        check('the words print', pages_with(doc, 'Harborward'))
        rows = res.get('pages_incomplete') or []
        check('the checks name the layer', any('Frame' in names for _n, _w, names in rows), rows)
    g = wrap_design.design_geometry(PAGE, 6, 9)
    for fn in ('reaches_edge', 'text_off_page', 'placed_images'):
        try:
            getattr(wrap_design, fn)(PAGE, g)
            ok = True
        except Exception as e:
            ok = repr(e)
        check(f'{fn} skips it', ok is True, ok)


def test_numbers_as_text():
    print('49.3 numbers saved as text')
    el = {'id': 'box', 'label': 'Veil', 'type': 'rect', 'anchor': 'front', 'x': '1',
          'y': 3, 'w': 2, 'h': '1.5', 'color': '#336699', 'opacity': '0.5'}
    fixed = wrap_design.coerce_numbers(el) if hasattr(wrap_design, 'coerce_numbers') else el
    check('made numbers', fixed.get('opacity') == 0.5 and fixed.get('h') == 1.5
          and fixed.get('x') == 1, fixed)
    check('a word stays a word', wrap_design.bad_numbers(
        getattr(wrap_design, 'coerce_numbers', lambda e: e)({'x': 'left'})) == ['x'])
    check('the save route accepts it', A._clean_design({'elements': [el]}) is not None)
    design = dict(PAGE, elements=[PAGE['elements'][0], el])
    check('no layer reported missing', not wrap_design.missing(design), wrap_design.missing(design))
    p = copy.deepcopy(A.load_preset('classic-literary'))
    doc, res = build('# One\n\nText.\n\n~~~ page src="harbor"\n~~~\n', p,
                     page_designs=[design])
    pg = doc[pages_with(doc, 'Harborward')[0] - 1]
    px = pg.get_pixmap(dpi=36)
    # the half-opaque box, at 1.5in in from the left, 3.75in down: blended
    c = px.pixel(int(2.0 * 36), int(3.75 * 36))
    check('the box prints, half opaque', c != (255, 255, 255) and c != (0x33, 0x66, 0x99), c)


def test_part_text_anchors():
    print('49.4 a part interlude keeps chapter links in place')
    md = ('# Harbor\n\nSee [the summit](#chapter-2).\n\n=== Inland\n\n'
          'An interlude with no heading.\n\n# Summit\n\nThe top, windward and bare.\n')
    ms = manuscript.parse_markdown(md)
    names = manuscript.book_anchors(ms['chapters'])
    check('three chapters', len(ms['chapters']) == 3, len(ms['chapters']))
    summit = names[[c['title'] for c in ms['chapters']].index('Summit')]
    check('Summit is #chapter-2', 'chapter-2' in summit, names)
    check('the interlude has no #chapter-N',
          not any(n.startswith('chapter-') for n in names[1]), names)
    doc, _ = build(md, copy.deepcopy(A.load_preset('classic-literary')))
    links = [l for pg in doc for l in pg.get_links() if l.get('kind') == fitz.LINK_GOTO]
    top = pages_with(doc, 'bare.')
    check('the link lands on Summit', links and links[0]['page'] + 1 == top[0],
          ([l['page'] + 1 for l in links], top))
    # EPUB: the same name goes to Summit's file
    out = os.path.join(TMP, 'part.epub')
    epub.build_epub(manuscript.parse_markdown(md), copy.deepcopy(A.load_preset('classic-literary')),
                    out, dict(META))
    import zipfile
    with zipfile.ZipFile(out) as z:
        first = next(z.read(n).decode('utf-8') for n in z.namelist()
                     if 'Harbor' in z.read(n).decode('utf-8', 'ignore')
                     and n.endswith('.xhtml') and 'chapter' in n)
    import re
    href = re.search(r'href="([^"#]*)#?[^"]*">the summit', first)
    target = href and href.group(1)
    with zipfile.ZipFile(out) as z:
        body = next((z.read(n).decode('utf-8') for n in z.namelist()
                     if target and n.endswith(target)), '')
    check('the EPUB link goes to Summit', 'windward' in body, target)


def test_leading_part():
    print('49.7 untitled text under a leading part marker')
    for lead in ('', '\n'):
        ms = manuscript.parse_markdown(f'{lead}=== Inland\n\nOpening words.\n\n# Summit\n\nTop.\n')
        nums = manuscript.chapter_numbers(ms['chapters'])
        check(f'{"blank line above" if lead else "first line"}: unnumbered, Summit is 1',
              nums == [None, 1], nums)
        names = manuscript.book_anchors(ms['chapters'])
        check('  Summit is still #chapter-2, as in 1.16.5', 'chapter-2' in names[1], names)


def test_long_word_off_page():
    print('49.5 an unbreakable word past its box and off the page')
    word = 'W' * 40
    el = {'id': 'w', 'label': 'Banner', 'type': 'text', 'anchor': 'front', 'x': 0.5, 'y': 1.0,
          'w': 5.0, 'text': word, 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
          'color': '#000000', 'align': 'left', 'tracking': 0}
    design = {'name': 'banner', 'elements': [el]}
    wide = wrap_design.line_width(word, el) / 72.0
    check('the word is wider than the page', wide > 5.5, wide)
    g = wrap_design.design_geometry(design, 6, 9)
    check('text_off_page names it', wrap_design.text_off_page(design, g) == ['Banner'],
          wrap_design.text_off_page(design, g))
    # a word that fits its box: not named
    fine = dict(el, text='Harbor lights')
    check('a short word is fine', not wrap_design.text_off_page({'elements': [fine]}, g))
    p = copy.deepcopy(A.load_preset('classic-literary'))
    p['trim'] = {'w': 6.0, 'h': 9.0}
    _doc, res = build('# One\n\nText.\n\n~~~ page src="banner"\n~~~\n', p,
                      page_designs=[design])
    rows = res.get('pages_incomplete') or []
    check('the build check names it', any(n == 'banner' and 'Banner' in names
                                          for n, _w, names in rows), rows)


def test_flap_title_overflow():
    print('49.6 a long title on the front flap, no copy under it')
    interior = engine.register_fonts(A.DEFAULTS)
    house = A.load_cover_template('ashforge-house')
    cf = engine._register_cover_fonts(house, interior)
    jacket = {k: v for k, v in A._wrap_dims({'wrap_retailer': 'ingramspark',
                                             'wrap_binding': 'jacket'}, 300).items()
              if k != 'warnings'}
    out = os.path.join(TMP, 'wrap.pdf')
    res = engine.build_cover_wrap(house, cf, {'title': 'W' * 1500}, jacket, out)
    check('the front flap is warned about', 'front flap' in res['overflow'], res['overflow'])
    res = engine.build_cover_wrap(house, cf, {'title': 'Harbor Lights'}, jacket, out)
    check('a short title is not', 'front flap' not in res['overflow'], res['overflow'])


def test_greek_capital_or():
    print('49.9 Greek capital disjunctive eta')
    up = manuscript.upper_for
    check('ΝΑΙ Ή ΟΧΙ keeps it', up('ΝΑΙ Ή ΟΧΙ', 'el') == 'ΝΑΙ Ή ΟΧΙ', up('ΝΑΙ Ή ΟΧΙ', 'el'))
    check('the oxia form too', up('ΝΑΙ \u1fcb ΟΧΙ', 'el') == 'ΝΑΙ Ή ΟΧΙ',
          up('ΝΑΙ \u1fcb ΟΧΙ', 'el'))
    check('lowercase still', up('ναι ή όχι', 'el') == 'ΝΑΙ Ή ΟΧΙ')
    check('inside a word it goes', up('Ήλιος', 'el') == 'ΗΛΙΟΣ', up('Ήλιος', 'el'))


def test_front_cover_overflow():
    print('49.10 a front cover whose copy runs past the footer')
    epi = '\n'.join('Zz line %d' % i for i in range(20))
    meta = dict(META, cover_mode='designed', cover_template='ashforge-house',
                cover_template_data=A.load_cover_template('ashforge-house'),
                cover_epigraph=epi, cover_studio='Ashforge Studio', cover_image='')
    p = copy.deepcopy(A.load_preset('classic-literary'))
    _doc, res = build('# One\n\nText.\n', p, **meta)
    check('the build says so', res.get('cover_overflow') is True, res.get('cover_overflow'))
    rows = A._preflight(res, p, 10) or []
    check('a preflight row', any(r['label'] == 'Cover copy' and not r['ok'] for r in rows),
          [r['label'] for r in rows])
    _doc, res = build('# One\n\nText.\n', p, **dict(meta, cover_epigraph='What the sea keeps.'))
    check('a short one is not', not res.get('cover_overflow'))
    jpg = os.path.join(TMP, 'c.jpg')
    with A.app.test_request_context():
        with A._epub_cover(p, dict(meta)) as emeta:
            over = emeta.get('cover_overflow')
    check('the EPUB cover says so', over is True, over)
    r = A.app.test_client().post('/cover/preview', data={
        'prev_title': 'T', 'prev_author': 'A', 'prev_epigraph': epi,
        'prev_studio': 'Ashforge Studio', 'base': 'ashforge-house'})
    body = r.get_json() or {}
    check('the preview says so', body.get('ok') and any('front cover' in w for w in
                                                       body.get('warnings') or []),
          (body.get('ok'), body.get('warnings'), body.get('error')))


def _words(name, text='Hello'):
    return {'name': name, 'saved': '2026-12-04T10:00:00', 'elements': [
        {'id': 't', 'type': 'text', 'anchor': 'front', 'x': 0.75, 'y': 1.0, 'w': 4.0,
         'text': text, 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
         'color': '#000000', 'align': 'left', 'tracking': 0}]}


def test_taken_rename():
    print('49.11 a taken-out page, renamed')
    import json
    C = A.app.test_client()
    pid = 'bh49taken'
    md = 'Text.\n\n~~~ page src="map" side="left"\nRiver crossing.\n~~~\n'
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8',
              newline='') as f:
        f.write(md)
    A.save_project_file(pid, {'name': pid, 'title': pid, 'preset': 'classic-literary',
                              'manuscript_file': pid + '.md', 'manuscript_type': 'markdown',
                              'page_designs': [_words('map')]})

    def plan_save(order):
        rev = C.get(f'/project/{pid}/plan/data').get_json()['rev']
        return C.post(f'/project/{pid}/plan/save',
                      data=json.dumps({'rev': rev, 'order': order}),
                      content_type='application/json').get_json() or {}

    def ms_text():
        with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), encoding='utf-8') as f:
            return f.read()

    r = plan_save([{'text': 0}])
    check('taken out', r.get('ok') and 'map' not in ms_text(), (r, ms_text()))
    d = _words('chart')
    r = C.post(f'/page-designer/{pid}/save',
               json={'name': 'chart', 'was': 'map', 'design': d}).get_json() or {}
    check('renamed', r.get('ok'), r)
    r = C.post(f'/page-designer/{pid}/save',
               json={'name': 'map', 'was': '', 'design': _words('map', 'Other')}).get_json() or {}
    check('a new page called map', r.get('ok'), r)
    plan_save([{'text': 0}, {'src': 'map'}])
    text = ms_text()
    check('the new map is a plain placement', 'side="left"' not in text
          and 'River crossing.' not in text, text)
    plan_save([{'text': 0}, {'page': 1}, {'src': 'chart'}])
    text = ms_text()
    check('chart comes back with its side and words', 'src="chart" side="left"' in text
          and 'River crossing.' in text, text)


def test_epub_part_text_contents():
    print('49.12 the EPUB contents and a part interlude')
    import zipfile
    md = ('# Harbor\n\nWords.\n\n=== Inland\n\nAn interlude.\n\n## Fog\n\nMore.\n\n'
          '# Summit\n\nTop.\n')
    out = os.path.join(TMP, 'parttoc.epub')
    epub.build_epub(manuscript.parse_markdown(md), copy.deepcopy(A.load_preset('classic-literary')),
                    out, dict(META, include_toc=True))
    with zipfile.ZipFile(out) as z:
        texts = {n: z.read(n).decode('utf-8') for n in z.namelist() if n.endswith('.xhtml')}
    nav = next(t for n, t in texts.items() if 'epub:type="toc"' in t)
    page = next((t for n, t in texts.items() if 'toc-part' in t), '')
    check('the nav has no "Section"', 'Section' not in nav, nav[-900:])
    check('the contents page has no "Section"', page and 'Section' not in page, page[-900:])
    check('the part, Harbor and Summit are listed',
          all(w in nav for w in ('Inland', 'Harbor', 'Summit')), nav[-900:])


def test_plan_escaped_src():
    print('49.13 Page Plan and an escaped src')
    import page_plan
    md = 'Text.\n\n~~~ page src="Atlas width\\\\="wide""\n~~~\n'
    theirs = engine.page_blocks(manuscript.parse_markdown(md, smartquotes=False))
    mine = [it['src'] for it in page_plan.split(md) if it['kind'] == 'page']
    check('both read the same name', mine == theirs, (mine, theirs))
    check('the plan is safe to rearrange', page_plan.readable(md))
    f = page_plan.fence('Lines width="wide"')
    check('a new fence for such a name reads back as it',
          engine.page_blocks(manuscript.parse_markdown(f, smartquotes=False))
          == ['Lines width="wide"'], f)
    r = page_plan.rename('~~~ page src="map"\n~~~\n', 'map', 'Lines width="wide"')
    check('so does a renamed one',
          engine.page_blocks(manuscript.parse_markdown(r, smartquotes=False))
          == ['Lines width="wide"'], r)


def test_title_words_not_graphics():
    print('49.14 PDF names in the title')
    p = copy.deepcopy(A.load_preset('classic-literary'))
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    engine.build_pdf(manuscript.parse_markdown('# One\n\nText.\n'), p, out,
                     dict(META, title='Notes on /ShadingType /DeviceRGB and /Image /SMask 1'),
                     press=True)
    with fitz.open(out) as doc:
        check('the title is in the file', '/ShadingType' in (doc.metadata or {}).get('title', ''),
              doc.metadata)
    check('no RGB counted', engine.rgb_usage(out) == (0, 0), engine.rgb_usage(out))
    check('no soft mask counted', engine.live_transparency(out) == 0,
          engine.live_transparency(out))
    rows = {r['label']: r for r in engine.press_check(out) or []}
    check('the press check passes colour and transparency',
          rows.get('Colour', {}).get('ok') and rows.get('Transparency', {}).get('ok'),
          {k: (v['ok'], v['detail'][:60]) for k, v in rows.items()})


TESTS = [test_tall_heads_before_span, test_small_span_fits, test_bad_layer_checks, test_numbers_as_text, test_part_text_anchors, test_leading_part, test_long_word_off_page, test_flap_title_overflow, test_greek_capital_or, test_front_cover_overflow, test_taken_rename, test_epub_part_text_contents, test_plan_escaped_src, test_title_words_not_graphics]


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
