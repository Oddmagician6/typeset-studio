"""Persistence and locking  (run: python test_persistence8_bughunt.py).

Joint bug hunt, round 8, section 34:

    34.2  a same-format cover replacement whose save fails keeps the old cover
    34.3  a failed + Page leaves the manuscript placing no unsaved design
    34.4  an old Book settings tab keeps a cover chosen in another tab
    34.8  Word import doesn't take a different picture already under its name
    34.10 two new styles / cover templates of one name both survive
    34.12 a Page Plan change keeps the plan from before it in History
    34.13 Restore defaults keeps a deletion made while it ran
    34.14 Figures uploads aren't listed while staged, nor left empty on failure
"""

import html, io, json, os, re, shutil, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import logging; logging.disable(logging.CRITICAL)

import app as A
import manuscript
import page_plan

fails = []
def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  ' + str(detail)) if not cond else ''))
    if not cond:
        fails.append(name)


TMP = tempfile.mkdtemp(prefix='ts-bh34-')
A.PROJECT_DIR = os.path.join(TMP, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(TMP, 'out')
A.PRESET_DIR = os.path.join(TMP, 'presets')
A.COVER_DIR = os.path.join(TMP, 'covers')
A.SETTINGS_PATH = os.path.join(TMP, 'settings.json')
FIG = os.path.join(TMP, 'figures')
A.FIGURE_DIR = manuscript.FIGURE_DIR = FIG
shutil.copytree(os.path.join(HERE, 'presets'), A.PRESET_DIR)
shutil.copytree(os.path.join(HERE, 'covers'), A.COVER_DIR, ignore=shutil.ignore_patterns('assets'))
for d in (A.PROJECT_MS_DIR, A.OUT_DIR, A.HISTORY_DIR, FIG):
    os.makedirs(d)
A.app.config['TESTING'] = True
c = A.app.test_client()

PARA = 'The tide came in over the stones while the bell kept its silence.'


def book(pid, md, **extra):
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8') as f:
        f.write(md)
    data = {'name': pid, 'title': pid, 'preset': 'classic-literary', 'manuscript_file': pid + '.md',
            'manuscript_type': 'markdown', 'format': 'pdf', 'front_matter': 'none'}
    data.update(extra)
    A.save_project_file(pid, data)


def picture(fmt, colour=(200, 30, 30)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (40, 60), colour).save(buf, fmt)
    return buf.getvalue()


def read(path, mode='rb'):
    with open(path, mode) as f:
        return f.read()


class failing_book_save:
    """save_project_file refuses `pid` while in effect (the record in use)."""
    def __init__(self, pid):
        self.pid = pid

    def __enter__(self):
        self.real = A.save_project_file

        def save(pid, data):
            if pid == self.pid:
                raise PermissionError(13, 'in use', pid + '.json')
            return self.real(pid, data)
        A.save_project_file = save

    def __exit__(self, *exc):
        A.save_project_file = self.real


# ---- 34.2 -------------------------------------------------------------------
print('34.2 a failed save keeps the old cover')
book('cov', f'# One\n\n{PARA}\n', cover_file='cov-cover.png', cover_mode='image')
old_png = picture('PNG', (10, 120, 10))
with open(os.path.join(A.PROJECT_MS_DIR, 'cov-cover.png'), 'wb') as f:
    f.write(old_png)
with failing_book_save('cov'):
    r = c.post('/project/cov/edit', data={'title': 'cov', 'cover_mode': 'image',
                                          'cover': (io.BytesIO(picture('PNG')), 'new.png')},
               content_type='multipart/form-data')
proj = A.load_project('cov')
check('the save failed', r.status_code >= 400 or r.status_code == 302, r.status_code)
check('the book still names its cover', proj.get('cover_file') == 'cov-cover.png', proj.get('cover_file'))
check('and that file is the old picture', read(os.path.join(A.PROJECT_MS_DIR, 'cov-cover.png')) == old_png)
left = sorted(f for f in os.listdir(A.PROJECT_MS_DIR) if f.startswith('cov-cover'))
check('the upload of the failed save is not left behind', left == ['cov-cover.png'], left)
new_png = picture('PNG', (0, 0, 200))
r = c.post('/project/cov/edit', data={'title': 'cov', 'cover_mode': 'image',
                                      'cover': (io.BytesIO(new_png), 'new.png')},
           content_type='multipart/form-data')
proj = A.load_project('cov')
cover = proj.get('cover_file') or '-'
check('a save that works takes the new picture',
      read(os.path.join(A.PROJECT_MS_DIR, cover)) == new_png, cover)
left = sorted(f for f in os.listdir(A.PROJECT_MS_DIR) if f.startswith('cov-cover'))
check('and drops the old one', left == [cover], left)
r = c.post('/project/cov/edit', data={'title': 'cov', 'cover_mode': 'image',
                                      'cover': (io.BytesIO(old_png), 'again.png')},
           content_type='multipart/form-data')
proj = A.load_project('cov')
left = sorted(f for f in os.listdir(A.PROJECT_MS_DIR) if f.startswith('cov-cover'))
check('a third replacement goes back to the first name', left == [proj.get('cover_file')]
      and read(os.path.join(A.PROJECT_MS_DIR, proj['cover_file'])) == old_png, left)

# ---- 34.3 -------------------------------------------------------------------
print('34.3 a failed + Page')
start = f'# One\n\n{PARA}\n'
book('pb', start, picture_book=True)
rev = c.get('/project/pb/plan/data').get_json()['rev']
with failing_book_save('pb'):
    r = c.post('/project/pb/plan/add', json={'rev': rev, 'kind': 'page'})
check('the add failed', r.status_code >= 400 or not (r.get_json() or {}).get('ok'), r.status_code)
text = read(os.path.join(A.PROJECT_MS_DIR, 'pb.md'), 'r')
check('the manuscript places no new page', text == start, text)
kept = [read(os.path.join(A._history_folder('pb'), f), 'r')
        for f in os.listdir(A._history_folder('pb'))] if os.path.isdir(A._history_folder('pb')) else []
check('nor does History offer a version placing it', not any('page-1' in k for k in kept), kept)
r = c.post('/project/pb/plan/add', json={'rev': rev, 'kind': 'page'}).get_json()
check('it works once the book can be saved', r.get('ok') and r.get('name') == 'page-1'
      and 'page-1' in read(os.path.join(A.PROJECT_MS_DIR, 'pb.md'), 'r'), r)

# ---- 34.12 ------------------------------------------------------------------
print('34.12 History keeps the plan from before a change')
placed = f'# One\n\n{PARA}\n\n{page_plan.fence("moon")}\n'
book('plan', placed, picture_book=True,
     page_designs=[{'name': 'moon', 'saved': '2026-11-20T10:00:00',
                    'elements': [{'id': 'bg', 'type': 'rect', 'fill': 'front', 'color': '#fff'}]}])
data = c.get('/project/plan/plan/data').get_json()
order = [{'text': it['i']} for it in data['items'] if it['kind'] == 'text']
r = c.post('/project/plan/plan/save', json={'rev': data['rev'], 'order': order}).get_json()
check('the page came off the plan', r.get('ok') and 'moon' not in
      read(os.path.join(A.PROJECT_MS_DIR, 'plan.md'), 'r'), r)
kept = {s['reason']: read(os.path.join(A._history_folder('plan'), f'{s["stamp"]}-{s["reason"]}.md'), 'r')
        for s in A.list_snapshots('plan')}
check('History has the plan as it was', kept.get('plan') == placed, kept)

# ---- 34.4 -------------------------------------------------------------------
print('34.4 an old Book settings tab')
book('tabs', f'# One\n\n{PARA}\n', cover_mode='none', subtitle='Old')
page = c.get('/project/tabs/edit').get_data(as_text=True)
m = re.search(r'name="opened" value="([^"]*)"', page)
check('the page carries the settings it opened with', m is not None)
opened = html.unescape(m.group(1)) if m else ''
proj = A.load_project('tabs')
proj['cover_mode'] = 'wrap'                 # chosen in another tab meanwhile
A.save_project_file('tabs', proj)
c.post('/project/tabs/edit', data={'title': 'tabs', 'cover_mode': 'none', 'subtitle': 'New',
                                   'opened': opened})
proj = A.load_project('tabs')
check('the other tab\'s cover stays', proj.get('cover_mode') == 'wrap', proj.get('cover_mode'))
check('and this tab\'s change is saved', proj.get('subtitle') == 'New', proj.get('subtitle'))
c.post('/project/tabs/edit', data={'title': 'tabs', 'cover_mode': 'none', 'subtitle': 'New',
                                   'opened': json.dumps(dict(json.loads(opened or '{}'), cover_mode='wrap'))})
check('switching it off on purpose still works',
      A.load_project('tabs').get('cover_mode') == 'none', A.load_project('tabs').get('cover_mode'))

# ---- 34.8 -------------------------------------------------------------------
print('34.8 Word import and a different picture under its name')
from docx import Document
src_png = picture('PNG', (250, 200, 0))
png = os.path.join(TMP, 'pic.png')
with open(png, 'wb') as f:
    f.write(src_png)
doc = Document()
doc.add_heading('One', 1)
doc.add_paragraph(PARA)
doc.add_picture(png)
docx = os.path.join(TMP, 'atlas.docx')
doc.save(docx)
first = manuscript.import_docx(docx, stem='atlas')
name = re.search(r'src="([^"]+)"', first).group(1)
blob = read(os.path.join(FIG, name))
other = picture('PNG', (0, 0, 0))
with open(os.path.join(FIG, name), 'wb') as f:
    f.write(other)                          # deleted, and something else uploaded as it
again = manuscript.import_docx(docx, stem='atlas')
name2 = re.search(r'src="([^"]+)"', again).group(1)
check('the import names another file', name2 != name, name2)
check('holding the Word file\'s picture', os.path.isfile(os.path.join(FIG, name2))
      and read(os.path.join(FIG, name2)) == blob)
check('the other picture is left alone', read(os.path.join(FIG, name)) == other)
check('a third import finds the same one', re.search(
    r'src="([^"]+)"', manuscript.import_docx(docx, stem='atlas')).group(1) == name2)

# ---- 34.10 ------------------------------------------------------------------
print('34.10 two new styles / templates of one name')


def overlap(attr, url):
    real = getattr(A, attr)
    state = {}

    def save(ident, data):
        if 'thread' not in state:           # the first, about to save: the second starts
            state['thread'] = threading.Thread(
                target=lambda: state.setdefault('b', A.app.test_client().post(url).status_code))
            state['thread'].start()
            state['thread'].join(1.0)
        return real(ident, data)
    setattr(A, attr, save)
    try:
        a = c.post(url).status_code
    finally:
        setattr(A, attr, real)
    state['thread'].join(10)
    return a, state.get('b')


before = set(os.listdir(A.PRESET_DIR))
codes = overlap('save_preset', '/clone/classic-literary')
made = set(os.listdir(A.PRESET_DIR)) - before
check('both style copies were saved', codes == (302, 302) and len(made) == 2, (codes, made))
before = set(os.listdir(A.COVER_DIR))
cid = sorted(f[:-5] for f in before if f.endswith('.json'))[0]
codes = overlap('save_cover_template', f'/cover/clone/{cid}')
made = set(os.listdir(A.COVER_DIR)) - before
check('both template copies were saved', codes == (302, 302) and len(made) == 2, (codes, made))

# ---- 34.13 ------------------------------------------------------------------
print('34.13 Restore defaults and a deletion made meanwhile')
bundled = sorted(A._bundled_ids('presets'))
check('the test sees bundled styles', len(bundled) >= 2, bundled)
gone, other = bundled[0], bundled[1]
c.post(f'/delete/{gone}', data={'confirm': '1'})
check('the first one is remembered as deleted', gone in A._deleted_defaults('presets'))
real_write = A._atomic_write_bytes
state = {}


def write_and_delete(path, data):
    out = real_write(path, data)
    if path.endswith(gone + '.json') and 'done' not in state:
        state['done'] = c.post(f'/delete/{other}', data={'confirm': '1'}).status_code
    return out


A._atomic_write_bytes = write_and_delete
try:
    c.post('/defaults/presets/restore')
finally:
    A._atomic_write_bytes = real_write
deleted = A._deleted_defaults('presets')
check('the restored one is forgotten', gone not in deleted, deleted)
check('the one deleted meanwhile is remembered', state.get('done') == 302 and other in deleted,
      (state, deleted))

# ---- 34.14 ------------------------------------------------------------------
print('34.14 Figures uploads while staged')
real_check = A._figure_problem
seen = {}
had = A.list_figures()


def peeking(path):
    seen['list'] = A.list_figures()
    return real_check(path)


A._figure_problem = peeking
try:
    c.post('/figures/upload', data={'figures': (io.BytesIO(picture('PNG')), 'map.png')},
           content_type='multipart/form-data')
finally:
    A._figure_problem = real_check
check('the staged upload isn\'t listed', seen.get('list') == had, (seen, had))
check('it is in once checked', 'map.png' in A.list_figures(), A.list_figures())
real_replace = os.replace


def no_move(src, dst):
    if os.path.dirname(os.path.abspath(dst)) == os.path.abspath(FIG):
        raise PermissionError(13, 'in use', dst)
    return real_replace(src, dst)


A.os.replace = no_move
try:
    r = c.post('/figures/upload', data={'figures': (io.BytesIO(picture('PNG', (1, 2, 3))), 'chart.png')},
               content_type='multipart/form-data')
finally:
    A.os.replace = real_replace
check('a failed move leaves no empty file', 'chart.png' not in os.listdir(FIG), os.listdir(FIG))
staging = os.path.join(FIG, '.upload')
staged = os.listdir(staging) if os.path.isdir(staging) else []
check('nor a staged one', staged == [], staged)

shutil.rmtree(TMP, ignore_errors=True)
print()
print(f'{len(fails)} failure(s)' if fails else 'all passed')
sys.exit(1 if fails else 0)
