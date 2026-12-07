"""Picture books and fixed layout hold up  (run: python test_picture11_bughunt.py).

Joint bug hunt, round 11, section 47 (picture books & fixed layout re-checked):

    47.1  renaming a design renames a placement after a block left open
    47.2  a page moved above `=== Part` in Page Plan leaves the part's other
          pages in it; text after a part marker is in the part
    47.3  a design's gradient prints in greys in a black-and-white press
          build, and an RGB one is caught by the press check
    47.4  a new picture book's title page fits a long title, and text run
          off a designed page is named in the checks
    47.5  an untitled chapter's made-up "Chapter 1" stops the plan's numbers
          and is named by the page-by-page ebook's checks
    47.6  a page-by-page ebook with no designed pages is refused, not written
    47.7  a style background is centred on the trim in print as in the ebook
    47.8  Page Plan: a page taken out and put back keeps its side and words
"""

import copy, json, os, shutil, sys, tempfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh47-')
ROOT = os.path.join(TMP, 'data')
os.makedirs(ROOT)

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(ROOT, 'presets'))
A.PRESET_DIR = os.path.join(ROOT, 'presets')
A.COVER_DIR = os.path.join(ROOT, 'covers')
A.PROJECT_DIR = os.path.join(ROOT, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(ROOT, 'out')
A.UPLOAD_DIR = os.path.join(ROOT, 'uploads')
A.COVER_THUMB_DIR = os.path.join(A.OUT_DIR, '_cover_thumbs')
A.PROJECT_THUMB_DIR = os.path.join(A.OUT_DIR, '_project_thumbs')
for d in (A.COVER_DIR, A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.COVER_THUMB_DIR,
          A.PROJECT_THUMB_DIR):
    os.makedirs(d, exist_ok=True)
A.app.config['TESTING'] = True
C = A.app.test_client()

import engine
import epub
import fixed_epub
import manuscript
import page_plan
import wrap_design
import fitz
from PIL import Image

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG

CLASSIC = copy.deepcopy(A.load_preset('classic-literary'))
PICTURE = copy.deepcopy(A.load_preset('picture-book'))
_n = [0]


def out(ext):
    _n[0] += 1
    return os.path.join(TMP, f'b{_n[0]}.{ext}')


def fence(src, side='', alt=''):
    return (f'~~~ page src="{src}"' + (f' side="{side}"' if side else '') + '\n'
            + (alt + '\n' if alt else '') + '~~~')


def words(name, text='Hello'):
    return {'name': name, 'saved': '2026-12-04T10:00:00', 'elements': [
        {'id': 'bg', 'type': 'rect', 'fill': 'front', 'color': '#ffffff'},
        {'id': 't', 'type': 'text', 'anchor': 'front', 'x': 0.75, 'y': 1.0, 'w': 5.0,
         'text': text, 'font': 'Andika-Regular.ttf', 'size': 22, 'leading': 1.3,
         'color': '#000000', 'align': 'left', 'tracking': 0}]}


def project(pid, md, designs, **kw):
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8',
              newline='') as f:
        f.write(md)
    A.save_project_file(pid, {'name': pid, 'title': pid, 'preset': 'picture-book',
                              'manuscript_file': pid + '.md', 'manuscript_type': 'markdown',
                              'format': 'both', 'front_matter': 'none', 'include_toc': False,
                              'right_hand_starts': False, 'picture_book': True,
                              'page_designs': designs, **kw})


def ms_text(pid):
    with open(os.path.join(A.PROJECT_MS_DIR, A.load_project(pid)['manuscript_file']),
              encoding='utf-8') as f:
        return f.read()


def plan_save(pid, order):
    rev = C.get(f'/project/{pid}/plan/data').get_json()['rev']
    r = C.post(f'/project/{pid}/plan/save', data=json.dumps({'rev': rev, 'order': order}),
               content_type='application/json')
    return r.get_json() or {}


# ---------------------------------------------------------------- 47.1
def test_rename():
    print('\n47.1 a rename after a block left open')
    text = '~~~ poem\nA line of verse\n~~~ page src="kite"\n~~~\n'
    check('47.1 the book places "kite"',
          engine.page_blocks(manuscript.parse_markdown(text)) == ['kite'])
    new = page_plan.rename(text, 'kite', 'night-kite', key=wrap_design.page_name)
    check('47.1 the placement follows the new name',
          engine.page_blocks(manuscript.parse_markdown(new)) == ['night-kite'], new)
    check('47.1 the poem is untouched', new.startswith('~~~ poem\nA line of verse\n'), new)
    plain = '~~~ poem\nA\n~~~\n\n~~~ page src="kite"\n~~~\n'
    check('47.1 a closed block still reads as before',
          engine.page_blocks(manuscript.parse_markdown(
              page_plan.rename(plain, 'kite', 'k2', key=wrap_design.page_name))) == ['k2'])

    project('ren', text, [words('kite')])
    r = C.post('/page-designer/ren/save', data=json.dumps(
        {'name': 'night-kite', 'was': 'kite', 'design': words('kite')}),
        content_type='application/json').get_json() or {}
    check('47.1 renamed in the app', r.get('ok'), r)
    check('47.1 and the manuscript places the new name',
          engine.page_blocks(manuscript.parse_markdown(ms_text('ren'))) == ['night-kite'],
          ms_text('ren'))


# ---------------------------------------------------------------- 47.2
def test_part():
    print('\n47.2 a page moved above a part marker')
    md = '=== Winter\n\n' + fence('a') + '\n\n' + fence('b') + '\n'
    project('part', md, [words('a', 'Snow'), words('b', 'Ice')])
    data = C.get('/project/part/plan/data').get_json()
    kinds = [it['kind'] for it in data['items']]
    check('47.2 read as the part marker, then two pages', kinds == ['text', 'page', 'page'],
          kinds)
    r = plan_save('part', [{'page': 1}, {'text': 0}, {'page': 2}])
    check('47.2 the move is saved', r.get('ok') and not r.get('error'), r)
    chs = manuscript.parse_markdown(ms_text('part'))['chapters']
    where = [(engine.page_blocks({'chapters': [c]}), (c.get('part') or {}).get('title'))
             for c in chs]
    check('47.2 the first page before the part, the second still in it',
          where == [(['a'], None), (['b'], 'Winter')], where)
    check('47.2 the part\'s pages get no made-up chapter number',
          manuscript.chapter_numbers(chs) == [1, None], manuscript.chapter_numbers(chs))
    pdf = out('pdf')
    engine.build_pdf(manuscript.parse_markdown(ms_text('part')), PICTURE, pdf,
                     {'title': 'P', 'author': 'A', 'front_matter': 'none',
                      'page_designs': [words('a', 'Snow'), words('b', 'Ice')]})
    with fitz.open(pdf) as d:
        text = [pg.get_text() for pg in d]
    at = [i for i, t in enumerate(text) if 'Winter' in t]
    ice = [i for i, t in enumerate(text) if 'Ice' in t]
    check('47.2 the divider prints, before the part\'s page', at and ice and at[0] < ice[0],
          text)

    # the save guard sees part membership: a page that leaves its part
    before = '=== W\n\n' + fence('a') + '\n'
    after = fence('a') + '\n\n=== W\n'
    check('47.2 the guard sees a part lose its pages',
          page_plan.outline(before) != page_plan.outline(after),
          (page_plan.outline(before), page_plan.outline(after)))

    # prose after a part marker, before any heading of its own
    chs = manuscript.parse_markdown('# One\n\nFirst.\n\n=== Two\n\nOpening words.\n\n'
                                    '# Next\n\nMore.\n')['chapters']
    check('47.2 text after a part marker is in the part, unnumbered',
          [(c['title'], (c.get('part') or {}).get('title')) for c in chs]
          == [('One', None), (None, 'Two'), ('Next', 'Two')]
          and manuscript.chapter_numbers(chs) == [1, None, 2],
          [(c['title'], c.get('part'), c.get('unnumbered')) for c in chs])
    pdf = out('pdf')
    engine.build_pdf(manuscript.parse_markdown(
        '# One\n\nFirst.\n\n=== Two\n\nOpening words.\n\n# Next\n\nMore.\n'),
        CLASSIC, pdf, {'title': 'P', 'author': 'A', 'front_matter': 'none',
                       'include_toc': True})
    with fitz.open(pdf) as d:
        whole = '\n'.join(pg.get_text() for pg in d)
    check('47.2 no "Chapter" line is made up for the part\'s own text',
          'Chapter 3' not in whole and whole.count('Chapter 2') >= 1, whole[:600])
    low = whole.lower()           # a chapter's first line is set in small caps
    check('47.2 the opening words follow the part\'s divider',
          low.index('opening words') > low.index('part 1'), whole)
    check('47.2 the contents list the part, not a made-up chapter',
          'Section' not in whole and 'Chapter 3' not in whole)


# ---------------------------------------------------------------- 47.3
GRAD = {'name': 'g', 'saved': '2026-12-04T10:00:00', 'elements': [
    {'id': 'v', 'type': 'vector', 'anchor': 'front', 'x': 0.5, 'y': 0.5, 'w': 4, 'h': 4,
     'vw': 4, 'vh': 4,
     'ops': [['grad', 0, 0, 4, 4, '#ff0000', '#0000ff', 0, 4, {}]]}]}


def shadings(path):
    rgb = cmyk = 0
    with fitz.open(path) as d:
        for x in range(1, d.xref_length()):
            obj = d.xref_object(x, compressed=True) or ''
            if '/ShadingType' in obj:
                rgb += '/DeviceRGB' in obj
                cmyk += '/DeviceCMYK' in obj
    return rgb, cmyk


def test_gradient():
    print('\n47.3 a design\'s gradient in a black-and-white press build')
    meta = {'title': 'G', 'author': 'A', 'front_matter': 'none', 'page_designs': [GRAD]}
    md = fence('g') + '\n'
    press = out('pdf')
    engine.build_pdf(manuscript.parse_markdown(md), CLASSIC, press, meta, press=True)
    rgb, cmyk = shadings(press)
    check('47.3 the press build has no RGB gradient', rgb == 0 and cmyk >= 1, (rgb, cmyk))
    rows = {r['label']: r for r in engine.press_check(press)}
    check('47.3 its colour check passes', rows['Colour']['ok'], rows['Colour'])

    # a file whose only RGB is a gradient (no rg/RG anywhere in its pages)
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.colors import HexColor, CMYKColor
    plain = out('pdf')
    c = rl_canvas.Canvas(plain, pagesize=(432, 648), trimBox=(0, 0, 432, 648),
                         bleedBox=(0, 0, 432, 648))
    c.setFillColor(CMYKColor(0, 0, 0, 1))
    c.rect(10, 10, 20, 20, stroke=0, fill=1)
    c.linearGradient(0, 0, 0, 300, [HexColor('#ff0000'), HexColor('#0000ff')])
    c.showPage()
    c.save()
    rgb, _ = shadings(plain)
    rows = {r['label']: r for r in engine.press_check(plain)}
    check('47.3 an RGB gradient is caught by the press check',
          rgb >= 1 and not rows['Colour']['ok'], (rgb, rows['Colour']))
    check('47.3 and counted as RGB colour', (engine.rgb_usage(plain) or (0, 0))[0] >= 1,
          engine.rgb_usage(plain))


# ---------------------------------------------------------------- 47.4
def test_title_page():
    print('\n47.4 a new picture book\'s long title')
    long = ' '.join(['Moon'] * 80)
    starters = A.picture_book_starters(long, '', 'Ann Author', '2026', '', 8.5)
    tp = starters[0]
    texts = {e['id']: e for e in tp['elements'] if e.get('type') == 'text'}
    t, a = texts['title'], texts['author']
    tall = len(wrap_design.break_lines(t)) * t['size'] * t['leading'] / 72.0
    check('47.4 the title is set smaller', t['size'] < 40, t['size'])
    check('47.4 the byline is below the title', a['y'] >= t['y'] + tall - 0.001,
          (t['y'], tall, a['y']))
    g = wrap_design.design_geometry(tp, 8.5, 8.5)
    check('47.4 nothing runs off the page', wrap_design.text_off_page(tp, g) == [],
          wrap_design.text_off_page(tp, g))
    short = A.picture_book_starters('Moon', '', 'Ann', '2026', '', 8.5)[0]
    st = {e['id']: e for e in short['elements'] if e.get('type') == 'text'}
    check('47.4 a short title is as it was', st['title']['size'] == 40
          and st['author']['y'] == 4.4, (st['title']['size'], st['author']['y']))

    huge = A.picture_book_starters(' '.join(['Moon'] * 600), '', 'Ann', '2026', '', 8.5)
    ms = manuscript.parse_markdown(fence(huge[0]['name']) + '\n')
    rows = engine.pages_incomplete(ms, {'page_designs': huge}, {'w': 8.5, 'h': 8.5})
    check('47.4 a title too long to fit is named in the checks',
          any('runs off the page' in what for _, what, _ in rows), rows)
    pdf = out('pdf')
    res = engine.build_pdf(ms, PICTURE, pdf, {'title': 'M', 'author': 'A',
                                              'front_matter': 'none', 'page_designs': huge})
    check('47.4 the build result carries it',
          any('runs off the page' in what for _, what, _ in res.get('pages_incomplete', [])),
          res.get('pages_incomplete'))


# ---------------------------------------------------------------- 47.5
def test_generated_opener():
    print('\n47.5 a made-up "Chapter 1"')
    spread = {'name': 's', 'spread': True, 'saved': '2026-12-04T10:00:00', 'elements': []}
    md = fence('one') + '\n\n' + fence('s') + '\n'
    ms = manuscript.parse_markdown(md)
    check('47.5 Classic Literary makes up "Chapter 1"',
          engine.generated_heads(ms, CLASSIC) == [(0, 'Chapter 1')],
          engine.generated_heads(ms, CLASSIC))
    check('47.5 Picture Book doesn\'t', engine.generated_heads(ms, PICTURE) == [])
    rows = fixed_epub.notes(ms, {'page_designs': [words('one'), spread]}, CLASSIC)
    left = ' '.join(r['detail'] for r in rows if r['label'] == 'Text between pages')
    check('47.5 the page-by-page ebook names it', 'Chapter 1' in left, rows)

    proj = {'front_matter': 'none', 'preset': 'classic-literary'}
    check('47.5 the plan doesn\'t number past it', not A._plan_numbered(proj, md))
    check('47.5 a picture book\'s plan still numbers',
          A._plan_numbered(dict(proj, preset='picture-book'), md))
    check('47.5 a titled first chapter is text, numbered as before',
          A._plan_numbered(proj, '# One\n\n' + md))


# ---------------------------------------------------------------- 47.6
def test_empty_spine():
    print('\n47.6 a page-by-page ebook with no designed pages')
    path = out('epub')
    ms = manuscript.parse_markdown('# One\n\nJust prose.\n')
    try:
        epub.build_epub(ms, CLASSIC, path, {'title': 'E', 'author': 'A',
                                            'ebook_layout': 'fixed'})
        raised = ''
    except Exception as exc:
        raised = str(exc)
    check('47.6 refused, with a reason', 'places none' in raised, raised)
    check('47.6 and no file is left', not os.path.exists(path))
    path = out('epub')
    epub.build_epub(manuscript.parse_markdown(fence('a') + '\n'), CLASSIC, path,
                    {'title': 'E', 'author': 'A', 'ebook_layout': 'fixed',
                     'page_designs': [words('a')]})
    check('47.6 one designed page still builds', os.path.getsize(path) > 0)


# ---------------------------------------------------------------- 47.7
def dark_x(img, row):
    """The x of the darkest column across a row (the background's centre line)."""
    px = [img.getpixel((x, row)) for x in range(img.width)]
    vals = [sum(p[:3]) if isinstance(p, tuple) else p for p in px]
    return min(range(len(vals)), key=lambda i: vals[i])


def test_background_centre():
    print('\n47.7 a style background centred on the trim')
    bg = Image.new('RGB', (2000, 1000), (255, 255, 255))
    for x in range(996, 1004):
        for y in range(1000):
            bg.putpixel((x, y), (0, 0, 0))
    bg.save(os.path.join(FIG, 'line.png'))
    p = copy.deepcopy(PICTURE)
    p['trim'] = {'w': 8.25, 'h': 6.0}
    p['page_background'] = {'image': 'line.png', 'opacity': 1.0}
    design = {'name': 'clear', 'saved': '2026-12-04T10:00:00', 'elements': []}
    meta = {'title': 'B', 'author': 'A', 'front_matter': 'none', 'page_designs': [design]}
    pdf = out('pdf')
    engine.build_pdf(manuscript.parse_markdown(fence('clear') + '\n'), p, pdf,
                     dict(meta, bleed=True))
    dpi = 72
    with fitz.open(pdf) as d:
        pg = d[0]
        trim = engine._pdf_box(d, pg, 'TrimBox') or pg.mediabox
        pix = pg.get_pixmap(dpi=dpi, alpha=False)
        im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
        x0 = (trim.x0 - pg.mediabox.x0) * dpi / 72.0
    print_at = (dark_x(im, im.height // 2) - x0) / (8.25 * dpi)

    tmp = tempfile.mkdtemp(dir=TMP)
    art = fixed_epub._render_art(design, 8.25, 6.0, tmp, 'x', engine.page_background(p))[0]
    with Image.open(art) as a:
        a = a.convert('RGB')
        adpi = a.width / (8.25 + 2 * wrap_design.PAGE_BLEED)
        ebook_at = (dark_x(a, a.height // 2) - wrap_design.PAGE_BLEED * adpi) / (8.25 * adpi)
    check('47.7 the centre line is at the same place on the trim in print and ebook',
          abs(print_at - ebook_at) < 0.004, (print_at, ebook_at))
    check('47.7 at the trim\'s centre', abs(print_at - 0.5) < 0.004, print_at)


# ---------------------------------------------------------------- 47.8
def test_put_back():
    print('\n47.8 a page taken out and put back')
    md = (fence('a') + '\n\n' + fence('b', side='right', alt='A fox under the moon.')
          + '\n')
    project('tray', md, [words('a'), words('b')])
    r = plan_save('tray', [{'page': 0}])
    check('47.8 taken out', r.get('ok') and 'src="b"' not in ms_text('tray'), r)
    r = plan_save('tray', [{'page': 0}, {'src': 'b'}])
    text = ms_text('tray')
    check('47.8 put back with its side and its words',
          'side="right"' in text and 'A fox under the moon.' in text, text)
    slots = [s for s in (r.get('slots') or []) if 'item' in s]
    check('47.8 on page 3 again, as before', slots and slots[-1]['pages'] == [3], r.get('slots'))
    check('47.8 nothing is left remembered', 'plan_taken' not in A.load_project('tray'))
    # a page newly placed from the tray is a plain fence, as before
    project('tray2', fence('a') + '\n', [words('a'), words('c')])
    plan_save('tray2', [{'page': 0}, {'src': 'c'}])
    check('47.8 a design never placed gets a plain fence',
          fence('c') in ms_text('tray2'), ms_text('tray2'))


TESTS = [test_rename, test_part, test_gradient, test_title_page, test_generated_opener,
         test_empty_spine, test_background_centre, test_put_back]


def main():
    try:
        for t in TESTS:
            try:
                t()
            except Exception:
                import traceback
                traceback.print_exc()
                fails.append(t.__name__ + ' raised')
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print('\n' + ('ALL PASSED' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
