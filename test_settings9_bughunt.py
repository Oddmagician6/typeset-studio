"""Settings are honoured everywhere  (run: python test_settings9_bughunt.py).

Joint bug hunt, round 9, section 40 (settings honoured everywhere):

    40.1  a cover title size of 1e18 doesn't hang the shrink-to-fit
    40.2  a drop cap deeper than the text area sinks as deep as it can
    40.3  `leadin_words: 4.0` sets four words, not a TypeError
    40.4  a part-divider sink near 1 keeps the number and title on the divider
    40.5  a folio gap wider than the bottom margin keeps the folios on the page
    40.6  the page-by-page EPUB checks name a missing style background
    40.7  Book settings says when the style starts chapters on any page
    40.10 a partial note style sets footnotes as the editor shows its defaults
    40.11 the reflowable EPUB takes the style's figure width and alignment
    40.12 the EPUB Notes page names an untitled chapter by the number format
    40.13 a Generic printer's package isn't failed on KDP's page limits
    40.14 Emblem 2 reopens in the Emblem 2 field
"""

import copy, os, re, shutil, sys, tempfile, threading, zipfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh40-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
shutil.copytree(os.path.join(HERE, 'covers'), os.path.join(TMP, 'covers'),
                ignore=shutil.ignore_patterns('assets'))
A.PRESET_DIR, A.COVER_DIR = os.path.join(TMP, 'presets'), os.path.join(TMP, 'covers')
A.PROJECT_DIR = os.path.join(TMP, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(TMP, 'out')
A.UPLOAD_DIR = os.path.join(TMP, 'uploads')
A.SETTINGS_PATH = os.path.join(TMP, 'settings.json')
for d in (A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.OUT_DIR):
    os.makedirs(d, exist_ok=True)
A.app.config['TESTING'] = True
c = A.app.test_client()

import engine
import epub
import manuscript
import fitz
from PIL import Image

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG
Image.new('RGB', (600, 400), (30, 90, 160)).save(os.path.join(FIG, 'map.png'))

META = {'title': 'The Salt Road', 'author': 'Ann Vale', 'front_matter': 'none',
        'include_toc': False}
PARA = 'The tide came in over the stones while the bell kept its silence. ' * 8
_n = [0]


def style(name='classic-literary'):
    return copy.deepcopy(A.load_preset(name))


def build(md, p, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p, out, dict(META, **meta))
    return fitz.open(out), res


def build_epub(md, p, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'e{_n[0]}.epub')
    ms = manuscript.parse_markdown(md)
    epub.build_epub(ms, p, out, dict(META, **meta))
    with zipfile.ZipFile(out) as z:
        files = {n: z.read(n).decode('utf-8', 'replace') for n in z.namelist()
                 if n.endswith('.xhtml')}
    return out, ms, files


def in_time(fn, secs=60):
    box = {}
    def run():
        try:
            box['v'] = fn()
        except Exception as e:          # noqa: BLE001 - reported below
            box['e'] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(secs)
    return (not t.is_alive()), box


# ---------------------------------------------------------------- 40.1
def test_cover_size():
    interior = engine.register_fonts(A.DEFAULTS)
    dims = {'trim_w': 6.0, 'trim_h': 9.0, 'spine_w': 0.9, 'bleed': 0.125}
    for name, put in (('ashforge-house', lambda t: t['title'].update(size=1e18)),
                      ('photo-dusk', lambda t: t.setdefault('photo', {}).update(
                          title_size=1e18))):
        tpl = A.load_cover_template(name)
        put(tpl)
        cf = engine._register_cover_fonts(tpl, interior)
        out = os.path.join(TMP, f'wrap-{name}.pdf')
        done, box = in_time(lambda: engine.build_cover_wrap(
            tpl, cf, {'title': 'The Salt Road', 'author': 'Ann Vale'}, dims, out))
        check(f'40.1 a 1e18 title on {name} renders', done and 'e' not in box,
              box.get('e', 'still running'))
    check('40.1 the cover editor keeps a size it can set',
          A._fsize({'title_size': '1e18'}, 'title_size', 40) == engine._MAX_TYPE)


# ---------------------------------------------------------------- 40.2
def test_deep_dropcap():
    p = style('mass-market')
    p['body']['leading'] = 45.0
    p['chapter'].update(open_style='dropcap', dropcap_lines=10)
    try:
        d, _ = build('# One\n\nA map lay on the table. ' + PARA + '\n', p)
        ok = any('tide came' in pg.get_text() for pg in d)
        check('40.2 a 10-line cap at 45 pt leading builds', ok)
        col = (p['trim']['w'] - p['margins']['inside'] - p['margins']['outside']) * 72
        caps = [s for pg in d for b in pg.get_text('dict')['blocks'] for ln in b.get('lines', [])
                for s in ln['spans'] if s['text'].strip() == 'A' and s['size'] > 40]
        check('40.2 and the cap keeps to half the column',
              caps and all(s['bbox'][2] - s['bbox'][0] <= col / 2 + 1 for s in caps),
              [(s['size'], s['bbox']) for s in caps])
    except Exception as e:
        check('40.2 a 10-line cap at 45 pt leading builds', False, f'{type(e).__name__}: {e}')


# ---------------------------------------------------------------- 40.3
def test_leadin_float():
    p = style()
    p['chapter'].update(open_style='smallcaps_leadin', leadin_words=4.0)
    try:
        d, _ = build('# One\n\nA map lay on the table by the door.\n', p)
        text = ' '.join(pg.get_text() for pg in d)
        check('40.3 a 4.0 lead-in sets four words', 'A MAP LAY ON' in text
              and 'THE TABLE' not in text, text[-200:])
    except Exception as e:
        check('40.3 a 4.0 lead-in sets four words', False, f'{type(e).__name__}: {e}')


# ---------------------------------------------------------------- 40.4
def test_part_sink():
    p = style()
    p['part_divider']['sink'] = 0.98
    d, _ = build(f'=== North\n\n# One\n\n{PARA}\n', p)
    pages = [i for i, pg in enumerate(d) if 'North' in pg.get_text()]
    numbered = [i for i, pg in enumerate(d) if re.search(r'Part\s+(1|One|I)\b', pg.get_text(),
                                                         re.I)]
    check('40.4 the part number and title share the divider page',
          pages and numbered and pages[0] == numbered[0], (pages, numbered))
    blank_before = pages and pages[0] > 0 and not d[pages[0] - 1].get_text().strip() \
        and not d[pages[0] - 1].get_images()
    check('40.4 and no blank divider page is left before them', not blank_before, pages)


# ---------------------------------------------------------------- 40.5
def test_folio_gap():
    p = style()
    p['margins']['bottom'] = 0.8
    p['folio'].update(show=True, gap=1.0, hide_on_opener=False, position='center')
    d, _ = build('# One\n\n' + '\n\n'.join([PARA] * 12) + '\n', p)
    H = d[1].rect.height
    nums = [w for w in d[1].get_text('words') if w[4].strip() == '2']
    check('40.5 the folio is printed', nums, d[1].get_text()[-80:])
    check('40.5 and on the page, inside the trim',
          nums and all(0 < w[1] and w[3] <= H - 0.2 * 72 for w in nums),
          [(w[1], w[3], H) for w in nums])
    p['running_head'].update(show=True, gap=2.0)
    d, _ = build('# One\n\n' + '\n\n'.join([PARA] * 12) + '\n', p)
    words = d[1].get_text('words')
    check('40.5 a running head with too wide a gap stays on the page',
          words and min(w[1] for w in words) >= 0.2 * 72, min((w[1] for w in words), default=None))


# ---------------------------------------------------------------- 40.6
def test_fixed_background():
    p = style()
    p['page_background'] = {'image': 'gone.png', 'color': '', 'opacity': 1.0}
    out, ms, _ = build_epub(f'# One\n\n{PARA}\n', style())
    rows = A._epub_checks(out, ms, dict(META, ebook_layout='fixed'), p) or []
    row = [r for r in rows if r['label'] == 'Page background']
    check('40.6 the page-by-page EPUB checks name the missing background',
          row and not row[0]['ok'] and 'gone.png' in row[0]['detail'], rows)
    rows = A._epub_checks(out, ms, dict(META), p) or []
    check('40.6 a reflowable one, which draws no background, does not',
          not any(r['label'] == 'Page background' for r in rows))
    d, res = build(f'# One\n\n{PARA}\n', p, screen_pdf=True)
    check('40.6 the PDF row still comes from the build',
          engine.page_background_missing(p) == 'gone.png')


# ---------------------------------------------------------------- 40.7
def test_recto_note():
    with open(os.path.join(A.PROJECT_MS_DIR, 'rh.md'), 'w', encoding='utf-8') as f:
        f.write('# One\n\nText.\n')
    A.save_project_file('rh', dict(name='rh', title='T', author='A', preset='chapter-book',
                                   format='pdf', manuscript_file='rh.md',
                                   manuscript_type='markdown', cover_file='',
                                   cover_mode='none', front_matter='none',
                                   right_hand_starts=True))
    html_ = c.get('/project/rh/edit').get_data(as_text=True)
    check('40.7 the style options say how each starts chapters',
          'data-start="any"' in html_ and 'data-start="recto"' in html_)
    check('40.7 the note explains the style has the last word on chapters',
          'id="rhs-any"' in html_ and 'Start each chapter on' in html_)


# ---------------------------------------------------------------- 40.10
def test_note_defaults():
    import json
    p = style()
    p['endnotes'] = {'placement': 'foot'}
    p['name'] = 'Foot partial'
    with open(os.path.join(A.PRESET_DIR, 'foot-partial.json'), 'w', encoding='utf-8') as f:
        json.dump(p, f)
    fonts = engine.register_fonts(p)
    st = engine._styles(p, fonts)
    fs = engine._footnote_style(p, fonts, st)
    size = fs.fontSize
    html_ = c.get('/editor/foot-partial').get_data(as_text=True)

    def shown(name):
        m = re.search(r'name="%s" value="([^"]*)"' % name, html_)
        return float(m.group(1)) if m else None
    lead, ind, gap = shown('en_line_leading'), shown('en_indent'), shown('en_entry_gap')
    check('40.10 the editor shows what the footnotes are set with',
          lead is not None and abs(fs.leading - size * lead) < 1e-6
          and abs(fs.leftIndent - ind * 72) < 1e-6 and abs(fs.spaceAfter - gap) < 1e-6,
          (lead, ind, gap, fs.leading / size, fs.leftIndent / 72, fs.spaceAfter))
    p['endnotes'] = {'placement': 'end'}
    with open(os.path.join(A.PRESET_DIR, 'foot-partial.json'), 'w', encoding='utf-8') as f:
        json.dump(p, f)
    html_ = c.get('/editor/foot-partial').get_data(as_text=True)
    check('40.10 and a Notes page style still shows the Notes page values',
          shown('en_line_leading') == 1.35 and shown('en_indent') == 0.3)


# ---------------------------------------------------------------- 40.11
def test_epub_figure():
    p = style()
    p.setdefault('figure', {}).update(width=0.30, align='right')
    _, _, files = build_epub(f'# One\n\n~~~ figure src="map.png" alt="A map"\n~~~\n\n{PARA}\n', p)
    body = ' '.join(files.values())
    fig = re.search(r'<figure class="figure"[^>]*>\s*<img [^>]*>', body)
    check('40.11 the figure takes the style\'s width',
          fig and 'width:30%' in fig.group(0), fig and fig.group(0))
    check('40.11 and its alignment', fig and 'text-align:right' in fig.group(0),
          fig and fig.group(0))
    _, _, files = build_epub('# One\n\n~~~ figure src="map.png" alt="A map" width="0.5" '
                             f'align="left"\n~~~\n\n{PARA}\n', p)
    fig = re.search(r'<figure class="figure"[^>]*>\s*<img [^>]*>', ' '.join(files.values()))
    check('40.11 the block\'s own still wins',
          fig and 'width:50%' in fig.group(0) and 'text-align:left' in fig.group(0),
          fig and fig.group(0))


# ---------------------------------------------------------------- 40.12
def test_notes_label():
    p = style()
    p['chapter']['number_format'] = 'Book {n}'
    p['endnotes'] = dict(p.get('endnotes') or {}, placement='end', group_by_chapter=True)
    md = f'#* Prologue\n\n{PARA}\n\n# | Jo Vale\n\nA line.[^1]\n\n[^1]: The note.\n'
    _, _, files = build_epub(md, p)
    notes = next((v for k, v in files.items() if 'endnotes' in k), '')
    group = re.findall(r'<h2 class="note-group">(.*?)</h2>', notes)
    check('40.12 the Notes group is named as the opener is', group == ['Book 1'], group)


# ---------------------------------------------------------------- 40.13
def test_generic_pages():
    p = style()

    def row(retailer):
        rows = A._preflight({'font_family': 'Book'}, p, 20, 'white', 'paperback', retailer)
        return next(r for r in rows if r['label'] == 'Page count')
    g = row('generic')
    check('40.13 a Generic package is not failed on KDP\'s range', g['ok'], g)
    check('40.13 but is told KDP\'s range as a guide', 'KDP' in g['detail'] and '24' in g['detail'],
          g)
    i = row('ingramspark')
    check('40.13 nor an IngramSpark one', i['ok'] and 'IngramSpark' in i['detail'], i)
    check('40.13 KDP still fails it', not row('kdp')['ok'])
    check('40.13 and so does no printer chosen', not row(None)['ok'])


# ---------------------------------------------------------------- 40.14
def test_emblem_field():
    form = {'emblem1_image': '', 'emblem2_image': 'badge.png', 'emblem2_slot': 'bottom-left',
            'emblem2_w': '0.5'}
    ems = A._parse_emblems(form)
    check('40.14 the emblem remembers its field', ems and ems[0].get('field') == 2, ems)
    tpl = A.load_cover_template('ashforge-house')
    tpl['emblems'] = ems
    A.save_cover_template('ashforge-house', tpl) if hasattr(A, 'save_cover_template') else None
    with open(os.path.join(A.COVER_DIR, 'ashforge-house.json'), 'w', encoding='utf-8') as f:
        import json
        json.dump(tpl, f)
    html_ = c.get('/cover/ashforge-house').get_data(as_text=True)
    m1 = re.search(r'name="emblem1_image"[^>]*value="([^"]*)"|value="([^"]*)"[^>]*name="emblem1_image"',
                   html_)
    m2 = re.search(r'name="emblem2_image"[^>]*value="([^"]*)"|value="([^"]*)"[^>]*name="emblem2_image"',
                   html_)
    v1 = m1 and (m1.group(1) or m1.group(2) or '')
    v2 = m2 and (m2.group(1) or m2.group(2) or '')
    check('40.14 it reopens in Emblem 2', v2 == 'badge.png' and not v1, (v1, v2))


for t in (test_cover_size, test_deep_dropcap, test_leadin_float, test_part_sink,
          test_folio_gap, test_fixed_background, test_recto_note, test_note_defaults,
          test_epub_figure, test_notes_label, test_generic_pages, test_emblem_field):
    try:
        t()
    except Exception as e:
        import traceback; traceback.print_exc()
        check(t.__name__ + ' ran', False, f'{type(e).__name__}: {e}')

shutil.rmtree(TMP, ignore_errors=True)
print('\nALL PASS' if not fails else f'\n{len(fails)} FAILED: ' + ', '.join(fails))
sys.exit(1 if fails else 0)
