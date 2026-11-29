"""1.16.1 and 1.16.2's changes don't bring bugs of their own  (run: python test_regressions8_bughunt.py).

Joint bug hunt, round 8, section 33 (regressions shipped in 1.16.1-1.16.2):

    33.6  a title ending in a literal pipe keeps it on save; an unmatched `[`
          doesn't swallow the byline (doc model; the rich editor in
          test_rich_editor.js `bh33-*`)
    33.7  the emphasis parser's own sentinel characters, typed as text, stay
          text instead of crashing the doc model
    33.8  a split table is listed on the page its first rows print on
    33.12 a failed rename names the file it couldn't replace, not the temp file

33.2 (a failed project write after + Page / rename) is fixed with 34.3.
"""

import sys, os, shutil, tempfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh33-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
import engine
import manuscript
import doc_model
import fitz

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PAR = ('The tide came in over the stones while the bell kept its silence, and the '
       'keeper counted the hours by the gulls that settled on the rail. ') * 4

# ---- 33.6 -------------------------------------------------------------------
print('33.6 a pipe at the end of a title, and an unmatched bracket')
md = '# Salt \\| | Ada Vale\n\nText.\n'
ch = manuscript.parse_markdown(md)['chapters'][0]
check('the title keeps its pipe', ch['title'] == 'Salt |', ch['title'])
check('the byline is the byline', ch.get('byline') == 'Ada Vale', ch.get('byline'))
out = doc_model.to_markdown(doc_model.from_markdown(md))
check('saved with the pipe still escaped', out == md, repr(out))
ch = manuscript.parse_markdown(out)['chapters'][0]
check('and read back the same', (ch['title'], ch.get('byline')) == ('Salt |', 'Ada Vale'),
      (ch['title'], ch.get('byline')))
check('a title typed with an end pipe is escaped',
      manuscript.escape_title_pipes('Salt |') == 'Salt \\|')
ch = manuscript.parse_markdown('# Salt [Draft | Ada Vale\n\nText.\n')['chapters'][0]
check('an unmatched [ keeps the byline', (ch['title'], ch.get('byline'))
      == ('Salt [Draft', 'Ada Vale'), (ch['title'], ch.get('byline')))
ch = manuscript.parse_markdown('# [Salt | Ash](https://x.org) | Ada Vale\n\nText.\n')['chapters'][0]
check('a pipe inside a link label is still the title\'s', ch.get('byline') == 'Ada Vale',
      (ch['title'], ch.get('byline')))

# ---- 33.7 -------------------------------------------------------------------
print('33.7 sentinel characters typed as text')
SENT = '0'
for label, line in (('plain', f'a {SENT} b'), ('with emphasis', f'a {SENT} b *c {SENT}* **d**'),
                    ('inside bold', f'**x {SENT} y** and *z*')):
    md = '# One\n\n' + line + '\n'
    try:
        out = doc_model.to_markdown(doc_model.from_markdown(md))
    except Exception as e:
        out = repr(e)
    check(f'{label}: the text survives the round trip', out == md, repr(out))

# ---- 33.8 -------------------------------------------------------------------
print('33.8 a split table is listed where its first rows print')
preset = A.load_preset('classic-literary')
rows = '\n'.join(f'| r{i} | v{i} |' for i in range(90))
md = ('# One\n\n' + '\n\n'.join(['Before ' + PAR] * 3)
      + '\n\n~~~ table\n| A | B |\n|---|---|\n' + rows + '\n~~~\n\n' + 'After ' + PAR + '\n')
ms = manuscript.parse_markdown(md)
bi = next(i for i, b in enumerate(ms['chapters'][0]['blocks']) if b[0] == 'doc_block')
hits = {}
real_pp = engine._print_pages
def spy(doc):
    hits.clear()
    hits.update(doc._pos_hits)
    return real_pp(doc)
engine._print_pages = spy
pdf = os.path.join(TMP, 'tab.pdf')
try:
    res = engine.build_pdf(ms, preset, pdf, dict(META))
finally:
    engine._print_pages = real_pp
with fitz.open(pdf) as doc:
    pages = [doc[i].get_text().split() for i in range(len(doc))]
first = next(i for i, t in enumerate(pages) if 'r0' in t)
last = next(i for i, t in enumerate(pages) if 'r89' in t)
check('the table does split', last > first, (first, last))
check('it reports the page of its first rows', hits.get((1, bi)) == first + 1,
      (hits.get((1, bi)), first + 1))

# ---- 33.12 ------------------------------------------------------------------
print('33.12 a failed rename names its destination')
src = os.path.join(A.DATA_DIR if hasattr(A, 'DATA_DIR') else TMP, 'pkg.zip.tmp')
dst = os.path.join(os.path.dirname(src), 'The Drowned Bell.zip')
words = A.exc_words(PermissionError(13, 'Access is denied', src, None, dst))
check('the destination is named', 'The Drowned Bell.zip' in words, words)
check('not the temporary file', 'pkg.zip.tmp' not in words, words)
words = A.exc_words(FileNotFoundError(2, 'No such file', os.path.join(TMP, 'gone.png')))
check('a one-file error still names its file', 'gone.png' in words, words)

shutil.rmtree(TMP, ignore_errors=True)
print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
