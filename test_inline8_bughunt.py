"""Inline markup and typography come out as typed  (run: python test_inline8_bughunt.py).

Joint bug hunt, round 8, section 36 (inline markup & typography):

    36.1  nested emphasis inside a link survives a Rich-mode save
    36.2  a `{#name}` before a word wider than the column lets the word wrap
    36.3  an escaped `\\[Draft](#gone)` in a tagline prints as typed
    36.4  a link whose words hold `]` is saved with it escaped
    36.5  underscores inside a word (`first_name`) are no emphasis
    36.6  a raised initial that is a whole word keeps its space, and reads first
    36.7  a heading split at a column's foot goes over to the next one whole
    36.8  a telegram's note reference stays a linked superscript in the EPUB
    36.9  an EPUB table caption and quote source read escapes as the PDF does
    36.10 a `##` subhead is kept with the text after it
    36.11 a word with emphasis inside it is hyphenated as the whole word
    36.12 a small-caps table header keeps its links
    36.13 smart quotes: a single quote inside a double, and `'97`

The rich editor's side of 36.1, 36.4 and 36.5 is in test_rich_editor.js `bh36-*`.
"""

import copy, io, os, re, shutil, sys, tempfile, zipfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh36-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
import engine
import epub
import manuscript
import doc_model
import fitz

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PARA = ('The tide came in over the stones while the bell kept its silence, and the '
        'keeper counted the hours by the gulls that settled on the rail. ') * 3
BSL = chr(92)


def preset(**sections):
    p = copy.deepcopy(A.load_preset('classic-literary'))
    p['body'] = dict(p['body'], hyphenate=False)
    for k, v in sections.items():
        p[k] = {**p.get(k, {}), **v}
    return p


def build(md, p, name, **meta):
    out = os.path.join(TMP, name + '.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p, out, dict(META, **meta))
    return out, res


def epub_text(md, name, p=None):
    out = os.path.join(TMP, name + '.epub')
    epub.build_epub(manuscript.parse_markdown(md), p or preset(), out, dict(META))
    with zipfile.ZipFile(out) as z:
        return '\n'.join(z.read(n).decode('utf-8') for n in z.namelist()
                         if n.endswith('.xhtml') and 'chapter' in n)


def roundtrip(md):
    return doc_model.to_markdown(doc_model.from_markdown(md))


# ---- 36.1 -------------------------------------------------------------------
print('36.1 nested emphasis inside a link')
for md in ('[*before **bold** after*](https://example.test) and more.\n',
           '*a* [*b **c** d*](#x) and **e *f* g**.\n'):
    check(f'{md.strip()[:28]}... saves as written', roundtrip(md) == md, repr(roundtrip(md)))

# ---- 36.2 -------------------------------------------------------------------
print('36.2 a link target before a very long word')
md = ('# One\n\nOpening words here.\n\n{#sample}' + 'W' * 60 + ' and on.\n\n'
      'See [there](#sample).\n')
pdf, res = build(md, preset(), 'longword')
with fitz.open(pdf) as doc:
    width = doc[0].rect.width
    right = max(w[2] for pg in doc for w in pg.get_text('words'))
check('the word stays on the page', right <= width, (right, width))
check('and the link still lands', not res.get('dead_links'), res.get('dead_links'))
tag = engine._anchor_tag('a')
check('the target moves to the end of its word',
      hasattr(engine, '_anchors_after_word')
      and engine._anchors_after_word(tag + 'Word more') == 'Word' + tag + ' more')

# ---- 36.3 -------------------------------------------------------------------
print('36.3 an escaped link in a tagline')
md = '# One\n#> ' + BSL + '[Draft](#gone)\n\n' + PARA + '\n'
pdf, res = build(md, preset(), 'tagline')
with fitz.open(pdf) as doc:
    text = ''.join(p.get_text() for p in doc)
check('it prints as typed', '[Draft](#gone)' in text, text[:120])
check('no stray backslash', BSL + 'Draft' not in text)
check('and no dead link is reported', '#gone' not in (res.get('dead_links') or []),
      res.get('dead_links'))
check('a real dead link is still unlinked',
      hasattr(manuscript, 'link_sub') and manuscript.link_sub(lambda m: m.group(1), BSL + '[A](#x) [B](#y) ' + BSL * 2 + '[C](#z)')
      == BSL + '[A](#x) B ' + BSL * 2 + 'C')

# ---- 36.4 -------------------------------------------------------------------
print('36.4 brackets in a link\'s words')
runs = [dict(text='Map [draft]', bold=False, italic=False, link='https://example.test/map')]
md = doc_model._runs_to_md(runs)
check('the closing bracket is escaped', md == '[Map ' + BSL + '[draft' + BSL + ']](https://example.test/map)', md)
check('and reads back as one link', doc_model._parse_inline(md, smartquotes=False) == runs,
      doc_model._parse_inline(md, smartquotes=False))
check('the PDF reads it as a link too',
      manuscript._inline(md) == '<a href="https://example.test/map">Map [draft]</a>',
      manuscript._inline(md))

# ---- 36.5 -------------------------------------------------------------------
print('36.5 underscores inside words')
check('first_name and last_name stay as typed',
      manuscript._inline('Use first_name and last_name.') == 'Use first_name and last_name.',
      manuscript._inline('Use first_name and last_name.'))
check('a word in underscores is still italic',
      manuscript._inline('an _italic_ word, (_x_), ___both___') ==
      'an <i>italic</i> word, (<i>x</i>), <b><i>both</i></b>')
md = 'Use first_name and last_name, _this_ one.\n'
check('the doc model agrees', roundtrip(md) == 'Use first_name and last_name, *this* one.\n',
      repr(roundtrip(md)))
check('the EPUB matter text agrees', '<em>' not in epub._md_emph_to_html('first_name and last_name'))

# ---- 36.6 -------------------------------------------------------------------
print('36.6 a raised initial that is a whole word')
pdf, _ = build('# One\n\nI was late. The tide came in over the stones.\n',
               preset(chapter={'open_style': 'raised_initial'}), 'raised')
with fitz.open(pdf) as doc:
    page = next(p for p in doc if 'late' in p.get_text())
    text = page.get_text()
    words = {w[4]: w for w in page.get_text('words')}
check('the text reads in order', 'I was late.' in text, repr(text))
gap = words['was'][0] - words['I'][2] if 'I' in words and 'was' in words else -1
check('with a word space after the initial', gap > 1.5, gap)
pdf, _ = build('# One\n\nOnce upon a time.\n', preset(chapter={'open_style': 'raised_initial'}),
               'raised2')
with fitz.open(pdf) as doc:
    text = ''.join(p.get_text() for p in doc)
check('a letter of a longer word still sits against it', 'Once upon' in text, repr(text))

# ---- 36.7 -------------------------------------------------------------------
print('36.7 a heading split at a column\'s foot')
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph
canv = Canvas(io.BytesIO())
body = ParagraphStyle('b', fontName='Times-Roman', fontSize=10, leading=12)
head = ParagraphStyle('h', parent=body, fontName='Times-Bold', spaceBefore=18, keepWithNext=1)
filler = Paragraph('word ' * 200, body)
_, fh = filler.wrap(150, 1e6)
heading = engine._heading_para('A very long heading that runs to three lines in this '
                               'narrow column here', head, 2)
after = Paragraph('Short.', body)
run = engine.ColumnRun([filler, heading, after], 12, balance=False)
H = fh + 18 + 2 * 12 + 1                     # two of its lines would fit
placed, _, rest = run._fill(canv, [filler, heading, after], 150, H)
check('the heading goes over whole', rest[:1] == [heading] and len(rest) == 2,
      [type(f).__name__ for f in rest])
placed, _, _ = run._fill(canv, rest, 150, H)
tops = [round(t, 1) for _, t, h, w in placed]
check('with no gap inside it', tops == [0.0, 36.0], tops)

# ---- 36.8 -------------------------------------------------------------------
print('36.8 a telegram\'s note reference in the EPUB')
md = '# One\n\n~~~ telegram\nSafe arrival.[^n]\n~~~\n\n[^n]: At dawn.\n\n' + PARA + '\n'
xhtml = epub_text(md, 'telegram')
check('the text is in capitals', 'SAFE ARRIVAL.' in xhtml)
check('the reference is a linked superscript',
      re.search(r'SAFE ARRIVAL\.<sup class="noteref" id="noteref-1-1"><a href="endnotes\.xhtml#note-1-1">1</a></sup>',
                xhtml) is not None, re.findall(r'SAFE ARRIVAL[^\n]*', xhtml))

# ---- 36.9 -------------------------------------------------------------------
print('36.9 escapes in an EPUB caption and quote source')
lit = BSL + '*Draft' + BSL + '*'
md = ('# One\n\n~~~ table caption="' + lit + '"\nA | B\n1 | 2\n~~~\n\n'
      '~~~ quote source="' + lit + '"\nWords.\n~~~\n\n' + PARA + '\n')
xhtml = epub_text(md, 'escapes')
check('the caption is literal', '<caption>*Draft*</caption>' in xhtml,
      re.findall(r'<caption>.*?</caption>', xhtml))
check('so is the source', '<p class="quote-source">*Draft*</p>' in xhtml,
      re.findall(r'<p class="quote-source">.*?</p>', xhtml))
check('emphasis there still works', epub._md_emph_to_html('*Draft*') == '<em>Draft</em>')

# ---- 36.10 ------------------------------------------------------------------
print('36.10 a subhead at a page\'s foot')
# one chapter per filler length, so one of them puts the heading at a page's foot
chapters = []
for n in range(10, 50):
    chapters.append(f'# Part {n}\n\n' + '\n\n'.join(f'Line {i}.' for i in range(n))
                    + '\n\n## The watchtower\n\n' + PARA + '\n')
pdf, _ = build('\n'.join(chapters), preset(), 'subhead')
alone = 0
with fitz.open(pdf) as doc:
    for p in doc:
        lines = [l.strip() for l in p.get_text().splitlines() if l.strip()]
        lines = [l for l in lines if not l.isdigit()]
        if lines and lines[-1] == 'The watchtower':
            alone += 1
check('it never ends a page', alone == 0, f'{alone} pages end with it')

# ---- 36.11 ------------------------------------------------------------------
print('36.11 hyphenating a word with emphasis inside it')
try:
    import pyphen
    dic = pyphen.Pyphen(lang='en_US')
except ImportError:
    dic = None
if dic:
    S = engine._SHY
    whole = engine._hyphenate_markup('rearrangement', dic).replace(S, '-')
    split = engine._hyphenate_markup('re<i>arrangement</i>', dic).replace(S, '-')
    check('the same breaks as the plain word', re.sub('<[^>]+>', '', split) == whole,
          (split, whole))
    check('a line break still parts words',
          engine._hyphenate_markup('one<br/>arrangement', dic).startswith('one<br/>'))
else:
    print('  skip (no pyphen)')

# ---- 36.12 ------------------------------------------------------------------
print('36.12 a small-caps table header keeps its links')
md = ('# One\n\n~~~ table\n[Map](https://example.test/map) | Depth\nNorth | 4\nSouth | 6\n~~~\n\n'
      + PARA + '\n')
pdf, _ = build(md, preset(table={'header_style': 'smallcaps'}), 'sctable', )
with fitz.open(pdf) as doc:
    uris = [l.get('uri') for p in doc for l in p.get_links()]
    text = ''.join(p.get_text() for p in doc)
check('the link is there', 'https://example.test/map' in uris, uris)
check('in capitals', 'MAP' in text)

# ---- 36.13 ------------------------------------------------------------------
print('36.13 smart quotes')
for raw, want in (('"\'Wait,\' she said."', '“‘Wait,’ she said.”'),
                  ("Class of '97", 'Class of ’97'),
                  ("the '90s", 'the ’90s'),
                  ('\'"Hush," she said,\' he wrote.', '‘“Hush,” she said,’ he wrote.'),
                  ("He said 'ok' and 'twas so", 'He said ‘ok’ and ’twas so')):
    got = manuscript._smarten(raw)
    check(f'{raw} -> {want}', got == want, got)

shutil.rmtree(TMP, ignore_errors=True)
print('\n' + ('ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)))
sys.exit(1 if fails else 0)
