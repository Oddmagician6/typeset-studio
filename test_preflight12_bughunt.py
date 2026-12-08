"""Preflight and the results page tell the truth  (run: python test_preflight12_bughunt.py).

Joint bug hunt, round 12, section 51 (preflight & results re-checked):

    51.1  Send to print from a results page or shelf left open across a delete
          and a new book under the same ID packages nothing
    51.4  a back-cover picture set under Send to print whose file has gone is
          flagged in the package, not silently left off
    51.5  the results page's spine widths are the book's printer and binding's
          (IngramSpark's barcode page, a case's boards) and say so
    51.6  Rebuild all answers with the download links the book now stores, and
          the shelf takes away one for an edition it no longer makes
    51.7  Rebuild all runs the press check Regenerate runs
    51.9  a flowing EPUB's picture-only designed page, read out by its name, is
          flagged as undescribed
    51.10 the EPUB checks name a missing chapter-opening picture and a missing
          scene-break picture
"""

import copy, os, shutil, sys, tempfile, zipfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh51-')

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
A.SETTINGS_PATH = os.path.join(TMP, 'settings.json')
A.COVER_THUMB_DIR = os.path.join(A.OUT_DIR, '_cover_thumbs')
A.PROJECT_THUMB_DIR = os.path.join(A.OUT_DIR, '_project_thumbs')
for d in (A.COVER_DIR, A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.COVER_THUMB_DIR,
          A.PROJECT_THUMB_DIR):
    os.makedirs(d, exist_ok=True)
A.app.config['TESTING'] = True
import engine
import epub
import manuscript
from PIL import Image

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
C = A.app.test_client()

MS = '# The Salt Road\n\nThe opening paragraph, long enough to set a line.\n\n# Two\n\nMore.\n'
CREATED = '2026-01-01T00:00:00'


def make_book(pid, ms=MS, **over):
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8') as f:
        f.write(ms)
    data = dict(name=pid, title='The Salt Road', author='A. Writer', preset='classic-literary',
                format='pdf', manuscript_file=pid + '.md', manuscript_type='file',
                cover_file='', cover_mode='designed', cover_template='ashforge-house',
                created=CREATED, updated=CREATED, front_matter='none',
                print_retailer='kdp', print_binding='paperback', print_paper='white')
    data.update(over)
    A.save_project_file(pid, data)
    return data


def test_51_1():
    print('51.1 a stale page packages nothing for the book that took its ID')
    make_book('reuse')
    r = C.post('/project/reuse/generate')
    page = r.get_data(as_text=True)
    check('the results page names the book it showed',
          f'name="created" value="{CREATED}"' in page, page[:300])
    shelf = C.get('/projects').get_data(as_text=True)
    check('and so does the shelf', f'name="created" value="{CREATED}"' in shelf)
    make_book('reuse', created='2026-09-09T00:00:00')      # deleted, and a new one made
    r = C.post('/project/reuse/print-package', data={'scope': 'print', 'created': CREATED})
    check('the old page is turned away', r.status_code == 302
          and '/projects' in r.headers.get('Location', ''), (r.status_code, r.headers))
    check('and nothing was packaged', not A.load_project('reuse').get('last_print_package'))
    r = C.post('/project/reuse/print-package',
               data={'scope': 'print', 'created': '2026-09-09T00:00:00'})
    check('the page for the book that is there still packages it',
          r.status_code == 200 and A.load_project('reuse').get('last_print_package'),
          r.status_code)


def test_51_4():
    print('51.4 a missing back-cover picture is flagged')
    proj = make_book('photo', print_back_file='author-photo.jpg')
    info = A.build_print_package(A.load_project('photo'))
    rows = [c for c in info['checks'] if c['label'] == 'Back-cover picture']
    check('the package says the picture is missing',
          rows and not rows[0]['ok'] and 'author-photo.jpg' in rows[0]['detail'], rows)


def test_51_5():
    print('51.5 the results spine is the book\'s printer and binding\'s')
    P = A.load_preset('classic-literary')
    ingram = A.print_spec(200, P, 'ingramspark', 'paperback')
    check('IngramSpark binds its barcode page in, as the package does',
          abs(ingram['spines']['white'] - round(202 * A._PAPER['white']['ppi'], 4)) < 1e-9
          and f'{ingram["spines"]["white"]:.4f}' == '0.4549', ingram['spines'])
    hard = A.print_spec(200, P, 'kdp', 'hardcover')
    check('a hardcover\'s spine carries the boards',
          abs(hard['spines']['white'] - round(200 * A._PAPER['white']['ppi']
                                              + A.HARDCOVER['board'], 4)) < 1e-9,
          hard['spines'])
    check('and the table says what it is for',
          'IngramSpark' in ingram['spine_for'] and 'hardcover' in hard['spine_for'],
          (ingram['spine_for'], hard['spine_for']))
    make_book('spine', print_retailer='ingramspark')
    page = C.post('/project/spine/generate').get_data(as_text=True)
    check('the results page heads its table with the printer',
          'Spine width — IngramSpark' in page)


def test_51_6():
    print('51.6 Rebuild all takes away a link the book no longer has')
    make_book('shelf', last_screen_pdf='old-screen.pdf')
    j = C.post('/project/shelf/rebuild').get_json()
    check('the rebuild answers with the links the book stores',
          j.get('ok') and j.get('shelf', {}).get('screen') == ''
          and j['shelf'].get('pdf'), j)
    js = open(os.path.join(HERE, 'templates', 'projects.html'), encoding='utf-8').read()
    check('and the shelf removes a link that came back empty', 'a.remove()' in js)


def test_51_7():
    print('51.7 Rebuild all runs the press check')
    make_book('press', press=True)
    real = engine.press_check
    engine.press_check = lambda path, colour=False: [
        {'label': 'Transparency', 'ok': False, 'detail': 'live transparency on page 3'}]
    try:
        j = C.post('/project/press/rebuild').get_json()
    finally:
        engine.press_check = real
    check('its rows reach the rebuild\'s issues',
          any('live transparency' in i for i in j.get('issues', [])), j)


def _design(name, words=''):
    els = [{'id': 'bg', 'type': 'rect', 'fill': 'front', 'color': '#aa2222'}]
    if words:
        els.append({'id': 't', 'type': 'text', 'anchor': 'front', 'x': 0.5, 'y': 1, 'w': 4,
                    'text': words, 'font': 'EBGaramond-Regular.ttf', 'size': 24,
                    'color': '#ffffff'})
    return {'name': name, 'elements': els, 'saved': '2026-11-12T10:00:00'}


META = {'title': 'T', 'author': 'A', 'front_matter': 'none', 'include_toc': False}


def test_51_9():
    print('51.9 a picture-only designed page needs a description')
    P = copy.deepcopy(A.DEFAULTS)
    md = '# One\n\nWords.\n\n~~~ page src="page-07"\n~~~\n'
    out = os.path.join(TMP, 'pic.epub')
    epub.build_epub(manuscript.parse_markdown(md), P, out,
                    dict(META, page_designs=[_design('page-07')]))
    rows = [c for c in epub.check(out) if c['label'] == 'Page design descriptions']
    check('the page read out by its name is flagged', rows and not rows[0]['ok'], rows)
    md2 = '# One\n\nWords.\n\n~~~ page src="page-07"\nA map of the coast\n~~~\n'
    out2 = os.path.join(TMP, 'pic2.epub')
    epub.build_epub(manuscript.parse_markdown(md2), P, out2,
                    dict(META, page_designs=[_design('page-07')]))
    check('a described one is not',
          not [c for c in epub.check(out2) if c['label'] == 'Page design descriptions'])
    out3 = os.path.join(TMP, 'pic3.epub')
    epub.build_epub(manuscript.parse_markdown(md), P, out3,
                    dict(META, page_designs=[_design('page-07', 'A Letter Found')]))
    check('nor one whose design has words on it',
          not [c for c in epub.check(out3) if c['label'] == 'Page design descriptions'])


def test_51_10():
    print('51.10 the EPUB checks name missing style pictures')
    P = copy.deepcopy(A.DEFAULTS)
    P['chapter_art'] = dict(P['chapter_art'], image='gone-art.png')
    P['scene_break'] = dict(P.get('scene_break') or {}, type='image', image='gone-scene.png')
    md = '# One\n\nWords.\n\n* * *\n\nMore words.\n'
    ms = manuscript.parse_markdown(md)
    out = os.path.join(TMP, 'art.epub')
    epub.build_epub(ms, P, out, dict(META))
    rows = A._epub_checks(out, ms, dict(META), P)
    art = [c for c in rows if c['label'] == 'Chapter art']
    scene = [c for c in rows if c['label'] == 'Scene breaks']
    check('the missing chapter art is named', art and 'gone-art.png' in art[0]['detail'], rows)
    check('and the missing scene-break picture',
          scene and 'gone-scene.png' in scene[0]['detail'], rows)
    Image.new('RGB', (200, 60), (10, 10, 10)).save(os.path.join(FIG, 'gone-art.png'))
    Image.new('RGB', (200, 60), (10, 10, 10)).save(os.path.join(FIG, 'gone-scene.png'))
    epub.build_epub(ms, P, out, dict(META))
    rows = A._epub_checks(out, ms, dict(META), P)
    check('and neither once they are there',
          not [c for c in rows if c['label'] in ('Chapter art', 'Scene breaks')], rows)


TESTS = [test_51_1, test_51_4, test_51_5, test_51_6, test_51_7, test_51_9, test_51_10]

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
