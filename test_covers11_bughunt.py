"""Covers and wraps hold up  (run: python test_covers11_bughunt.py).

Joint bug hunt, round 11, section 46 (covers & wraps since section 10):

    46.1  Wrap designer: an edit made while a save is on its way stays unsaved
    46.2  Cover Studio "From a book": an unbuilt book doesn't keep the last
          book's page count, nor an untitled one its title
    46.3  a dust jacket ignores the hidden hardcover board allowance
    46.4  front art is centred on the trimmed panel, not the turn-in
    46.5  a long back collection line stays on the back panel (and is flagged)
    46.6  an unbroken front-flap title stays on the flap
    46.7  a tall author photo is fitted to the flap's height
    46.8  an oversized emblem stays on the front panel
    46.9  a long epigraph stops above the footer (and is flagged)
    46.10 Send to print carries the designer's text safe-zone warning
    46.11 a cached wrap front is redrawn when a file it draws goes
    46.12 Customise doesn't keep a blurb's spaces the template closed up
"""

import json, os, shutil, subprocess, sys, tempfile, threading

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


tmp = tempfile.mkdtemp(prefix='ts-bh46-')
import app as A
import engine
import wrap_design as WDm
import wrap_convert as WC
import fitz
from PIL import Image
from test_rich_editor import find_browser

A.OUT_DIR = os.path.join(tmp, 'out')
A.WRAP_DESIGN_DIR = os.path.join(A.OUT_DIR, '_wrap_designer')
A.COVER_ASSET_DIR = os.path.join(tmp, 'assets')
A.PROJECT_DIR = os.path.join(tmp, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
WDm.ART_DIRS = [A.COVER_ASSET_DIR, A.WRAP_DESIGN_DIR]
WC.IMPORT_DIR = A.WRAP_DESIGN_DIR
for d in (A.OUT_DIR, A.COVER_ASSET_DIR, A.PROJECT_MS_DIR, A.HISTORY_DIR):
    os.makedirs(d, exist_ok=True)

for pid, title, count in (('built-book', 'The Built Book', '400'), ('fresh-book', '', '')):
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8') as f:
        f.write('# One\n\nA paragraph.\n')
    A.save_project_file(pid, {'name': pid, 'preset': 'classic-literary', 'title': title,
                              'author': 'Ellinor Vale', 'manuscript_file': pid + '.md',
                              'manuscript_type': 'file', 'front_matter': 'none',
                              'cover_mode': 'none', 'format': 'pdf', 'last_page_count': count,
                              'print_retailer': 'kdp', 'print_binding': 'paperback',
                              'print_paper': 'cream'})

# ---- the browser half: routes go in before the first request
from werkzeug.serving import make_server
from flask import request
result = {}
SCRIPT = r'''
var out = {};
function send() { var x = new XMLHttpRequest(); x.open('POST', '/_bh46_result', false); x.send(JSON.stringify(out)); }
var f = document.getElementById('f');
f.onload = function () {
  var w = f.contentWindow, d = f.contentDocument;
  var wait = setInterval(function () {
    if (!w.WD_READY) return;
    clearInterval(wait);
    var E = w.WD_EDITOR;
    // the save goes out, then the writer edits before the answer comes back
    var real = w.fetch;
    w.fetch = function (url, opts) {
      var p = real.apply(this, arguments);
      if (String(url).indexOf('/save') < 0) return p;
      return p.then(function (r) {
        var t = E.design().elements.find(function (e) { return e.type === 'text'; });
        t.text = t.text + ' (edited)';
        return r;
      });
    };
    d.getElementById('wd-save').click();
    var w2 = setInterval(function () {
      var st = d.getElementById('wd-save-status').textContent;
      if (st.indexOf('Saving') === 0) return;
      clearInterval(w2);
      out.save_status = st;
      // Cover Studio: a built book, then one with no build and no title
      var c = document.getElementById('c');
      c.onload = function () {
        var cd = c.contentDocument, cw = c.contentWindow, sel = cd.getElementById('wrap-from');
        var val = function (n) { return cd.querySelector('[name=' + n + ']').value; };
        sel.value = 'built-book'; sel.dispatchEvent(new cw.Event('change'));
        out.pages1 = val('wrap_pages'); out.title1 = val('prev_title');
        sel.value = 'fresh-book'; sel.dispatchEvent(new cw.Event('change'));
        out.pages2 = val('wrap_pages'); out.title2 = val('prev_title');
        out.default_pages = cd.querySelector('[name=wrap_pages]').defaultValue;
        send();
      };
      c.src = '/cover/new';
    }, 100);
  }, 100);
};'''

@A.app.route('/_bh46_harness')
def _bh46_harness():
    return ('<!doctype html><meta charset="utf-8"><iframe id="f" src="/wrap-designer?project=built-book" '
            'style="width:1300px;height:900px"></iframe><iframe id="c" style="width:1300px;height:900px">'
            '</iframe><script>' + SCRIPT + '</script>')

@A.app.route('/_bh46_result', methods=['POST'])
def _bh46_result():
    result.update(json.loads(request.get_data(as_text=True)))
    return 'ok'


def chars(path, pred=lambda ch: True):
    """Every drawn character (c, x0, y0, x1, y1) in points, y down."""
    out = []
    with fitz.open(path) as doc:
        for b in doc[0].get_text('rawdict')['blocks']:
            for ln in b.get('lines', []):
                for sp in ln['spans']:
                    for ch in sp['chars']:
                        if pred(ch['c']):
                            out.append((ch['c'],) + tuple(ch['bbox']))
    return out


interior = engine.register_fonts(A.DEFAULTS)
house = A.load_cover_template('ashforge-house')
cf = engine._register_cover_fonts(house, interior)
paper = A._wrap_dims({'wrap_retailer': 'kdp', 'wrap_binding': 'paperback'}, 300)
jacket = A._wrap_dims({'wrap_retailer': 'ingramspark', 'wrap_binding': 'jacket'}, 300)
case = A._wrap_dims({'wrap_retailer': 'kdp', 'wrap_binding': 'hardcover'}, 300)
strip = lambda dims: {k: v for k, v in dims.items() if k != 'warnings'}
out_pdf = os.path.join(tmp, 'wrap.pdf')

try:
    print('[46.3 a jacket and the hidden board allowance]')
    j2 = A._wrap_dims({'wrap_retailer': 'ingramspark', 'wrap_binding': 'jacket',
                       'wrap_board': '0.20'}, 300)
    check('the jacket\'s spine is as Cover specs give it',
          abs(j2['spine_w'] - jacket['spine_w']) < 1e-9, (j2['spine_w'], jacket['spine_w']))
    h2 = A._wrap_dims({'wrap_retailer': 'kdp', 'wrap_binding': 'hardcover',
                       'wrap_board': '0.20'}, 300)
    check('a hardcover still takes its board field',
          abs(h2['spine_w'] - case['spine_w'] - (0.20 - A.HARDCOVER['board'])) < 1e-9,
          (h2['spine_w'], case['spine_w']))

    print('\n[46.4 front art and the turn-in]')
    art = os.path.join(tmp, 'halves.png')
    im = Image.new('RGB', (600, 900), (220, 0, 0))
    im.paste((0, 0, 220), (300, 0, 600, 900))
    im.save(art)
    g = engine.wrap_geometry(strip(case))
    engine.build_cover_wrap(house, cf, {'cover_mode': 'image', 'cover_image': art},
                            strip(case), out_pdf)
    with fitz.open(out_pdf) as doc:
        pix = doc[0].get_pixmap(dpi=72)
    yy = int((g['edge'] + g['panel_h'] * 0.8) * 72)
    x0, x1 = int(g['front_x'] * 72), int((g['front_x'] + g['panel_w']) * 72)
    red = sum(1 for x in range(x0, x1) if pix.pixel(x, yy)[0] > 150 and pix.pixel(x, yy)[2] < 100)
    check('the art\'s middle is the front panel\'s middle',
          abs(red - (x1 - x0) / 2.0) <= 3, (red, (x1 - x0) / 2.0))
    tpl_bg = dict(house, background={'image': art})
    engine.build_cover_wrap(tpl_bg, cf, {}, strip(case), out_pdf)
    with fitz.open(out_pdf) as doc:
        pix = doc[0].get_pixmap(dpi=72)
    yy = int((g['edge'] + g['panel_h'] * 0.03) * 72)       # below the frame's foot
    red = sum(1 for x in range(x0, x1) if pix.pixel(x, yy)[0] > 150 and pix.pixel(x, yy)[2] < 100)
    check('and a template\'s background art too',
          abs(red - (x1 - x0) / 2.0) <= 3, (red, (x1 - x0) / 2.0))

    print('\n[46.5 a long collection line on the back]')
    g = engine.wrap_geometry(strip(paper))
    res = engine.build_cover_wrap(house, cf, {'cover_collection': 'Qqqq ' * 28},
                                  strip(paper), out_pdf)
    qs = chars(out_pdf, lambda c: c == 'Q')
    bx0, bx1 = g['back_x'] * 72, (g['back_x'] + g['panel_w']) * 72
    back = [q for q in qs if q[1] < g['spine_x'] * 72]
    check('it stays on the back panel', back and all(bx0 < q[1] and q[3] < bx1 for q in back),
          [(round(q[1]), round(q[3])) for q in back][:3] + [(round(bx0), round(bx1))])
    fx0, fx1 = g['front_x'] * 72, (g['front_x'] + g['panel_w']) * 72
    front = [q for q in qs if q[1] >= g['spine_x'] * 72 - 30]
    check('and the front\'s stay on the front panel',
          front and all(fx0 < q[1] and q[3] < fx1 for q in front),
          (round(min(q[1] for q in front)) if front else None, round(fx0)))
    check('and what can\'t fit is flagged', 'back cover' in res['overflow']
          and 'front cover' in res['overflow'], res['overflow'])
    res = engine.build_cover_wrap(house, cf, {'cover_collection': 'The Tidewater Cycle'},
                                  strip(paper), out_pdf)
    check('a short one is not', 'back cover' not in res['overflow'], res['overflow'])

    print('\n[46.6 an unbroken front-flap title]')
    g = engine.wrap_geometry(strip(jacket))
    engine.build_cover_wrap(house, cf, {'title': 'W' * 40}, strip(jacket), out_pdf)
    H = g['wrap_h'] * 72
    flap_top = H - (g['edge'] + g['panel_h'] - 0.9) * 72        # its first baseline, y down
    fx0 = (g['front_x'] + g['panel_w']) * 72
    fx1 = fx0 + g['flap'] * 72
    ws = [c for c in chars(out_pdf, lambda c: c == 'W')
          if flap_top - 20 < c[4] < flap_top + 200 and c[1] > g['spine_x'] * 72 + g['spine_w'] * 72 + 36
          and c[3] - c[1] < 40]
    flapws = [c for c in ws if c[1] > fx0 - 200]
    check('the title stays between the flap\'s fold and its edge',
          flapws and all(fx0 < c[1] and c[3] < fx1 for c in flapws),
          (len(flapws), round(fx0), round(fx1),
           round(min(c[1] for c in flapws)) if flapws else None))

    print('\n[46.7 a tall author photo on the back flap]')
    tall = os.path.join(tmp, 'tall.png')
    Image.new('RGB', (300, 2400), (10, 120, 10)).save(tall)
    res = engine.build_cover_wrap(house, cf, {'cover_back_image': tall, 'cover_back_image_w': 1.5},
                                  strip(jacket), out_pdf)
    size = res['back_image_in']
    check('it is fitted to the flap\'s height', size and 0 < size[1] < g['panel_h'] - 0.8, size)

    print('\n[46.8 an 8" emblem in a corner slot]')
    sq = os.path.join(tmp, 'emblem.png')
    Image.new('RGB', (200, 200), (0, 200, 0)).save(sq)
    g = engine.wrap_geometry(strip(paper))
    tpl_em = dict(house, emblems=[{'image': sq, 'slot': 'top-right', 'w': 8}])
    engine.build_cover_wrap(tpl_em, cf, {}, strip(paper), out_pdf)
    with fitz.open(out_pdf) as doc:
        pix = doc[0].get_pixmap(dpi=40)
    green = lambda xi, yi: (lambda p: p[1] > 150 and p[0] < 80 and p[2] < 80)(
        pix.pixel(int(xi * 40), int(yi * 40)))
    mid_y = g['edge'] + g['panel_h'] / 2
    check('it is drawn on the front', green(g['front_x'] + g['panel_w'] / 2, mid_y))
    check('and not on the spine or the back',
          not green(g['spine_x'] + g['spine_w'] / 2, mid_y)
          and not green(g['back_x'] + g['panel_w'] - 0.3, mid_y))

    print('\n[46.9 a twenty-line epigraph over a footer]')
    epi = '\n'.join('Zz line %d' % i for i in range(20))
    res = engine.build_cover_wrap(house, cf, {'cover_epigraph': epi, 'cover_studio': 'Ashforge Studio'},
                                  strip(paper), out_pdf)
    H = g['wrap_h'] * 72
    foot = H - (g['edge'] + g['panel_h'] * house.get('studio', {}).get('y', 0.088)) * 72
    zs = [c for c in chars(out_pdf, lambda c: c == 'Z') if c[1] > g['front_x'] * 72]
    check('it stops above the footer', zs and max(c[4] for c in zs) < foot - 4,
          (round(max(c[4] for c in zs)) if zs else None, round(foot)))
    check('and the wrap says copy was left off', 'front cover' in res['overflow'], res['overflow'])
    check('Cover Studio words it', any('front cover' in w for w in A._wrap_warnings(res)),
          A._wrap_warnings(res))
    res = engine.build_cover_wrap(house, cf, {'cover_epigraph': 'What the sea keeps.',
                                              'cover_studio': 'Ashforge Studio'},
                                  strip(paper), out_pdf)
    check('a short epigraph is not flagged', 'front cover' not in res['overflow'], res['overflow'])

    print('\n[46.10 the package and the text safe zone]')
    gw = engine.wrap_geometry(strip(paper))
    el = {'type': 'text', 'id': 't', 'anchor': 'front', 'x': -0.4, 'y': 1.0, 'w': 3.0,
          'text': 'The Salt Road', 'font': 'Alegreya-Regular.ttf', 'size': 30, 'align': 'left'}
    warn = WDm.print_warnings({'elements': [el]}, gw)
    check('text across the fold is warned of', any('safe zone' in w for w in warn), warn)
    warn = WDm.print_warnings({'elements': [dict(el, x=0.5)]}, gw)
    check('text inside it is not', not any('safe zone' in w for w in warn), warn)

    print('\n[46.11 the cached front and its files]')
    pic = os.path.join(A.COVER_ASSET_DIR, 'pic.png')
    Image.new('RGB', (40, 40), (1, 2, 3)).save(pic)
    design = {'elements': [{'type': 'image', 'src': 'pic.png', 'anchor': 'front',
                            'x': 1, 'y': 1, 'w': 1, 'h': 1}]}
    k1 = A._wrap_front_cache_key(design, {'trim_w': 6})
    os.remove(pic)
    k2 = A._wrap_front_cache_key(design, {'trim_w': 6})
    check('the key changes when a picture it draws is deleted', k1 != k2)

    print('\n[46.12 Customise and a blurb\'s spaces]')
    meta = {'title': 'The Salt Road', 'cover_blurb': 'All     aboard'}
    design, _ = WC.from_template(house, cf, meta, strip(paper))
    blurb = [e for e in design['elements'] if e.get('type') == 'text' and 'aboard' in e.get('text', '')]
    check('the blurb is not kept with its spaces',
          blurb and not any(e.get('keep_spaces') for e in blurb), blurb)
    meta = {'title': 'The Salt Road', 'cover_collection': 'North     Star'}
    design, _ = WC.from_template(house, cf, meta, strip(paper))
    lab = [e for e in design['elements'] if e.get('type') == 'text' and 'NORTH' in e.get('text', '')]
    check('a label typed with a gap still keeps it',
          any(e.get('keep_spaces') for e in lab if e.get('anchor') == 'back'), lab)

    browser = find_browser()
    print('\n[46.1 / 46.2 in a browser]')
    if not browser:
        print('  SKIP no Chrome/Edge found (set TS_BROWSER)')
    else:
        server = make_server('127.0.0.1', 0, A.app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([browser, '--headless=new', '--disable-gpu', '--no-first-run',
                            '--user-data-dir=' + os.path.join(tmp, 'browser'),
                            '--window-size=1400,1000', '--virtual-time-budget=60000', '--dump-dom',
                            f'http://127.0.0.1:{server.server_port}/_bh46_harness'],
                           capture_output=True, timeout=300)
        finally:
            server.shutdown()
        check('the pages loaded and ran', bool(result), browser)
        check('46.1 an edit made during the save is still unsaved',
              result.get('save_status') == 'Unsaved changes', result.get('save_status'))
        check('46.2 a built book fills its page count', result.get('pages1') == '400', result)
        check('46.2 an unbuilt one goes back to the default count',
              result.get('pages2') == result.get('default_pages'), result)
        check('46.2 an untitled one clears the title',
              result.get('title1') == 'The Built Book' and result.get('title2') == '', result)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('\n' + ('ALL PASSED' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)))
sys.exit(1 if fails else 0)
