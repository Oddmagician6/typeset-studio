"""Tables and lists stay fixed  (run: python test_tables9_bughunt.py).

Joint bug hunt, round 9, section 38 (tables & lists):

    38.1  `widths="100,1"` gives every column room for its padding
    38.2  a repeating header too tall to sit over a body row prints once
          instead of ending the build
    38.4  a Word list's own start number (w:start / startOverride) is kept
    38.5  an empty numbered Word item still takes its number
    38.7  Word's repeating header rows (w:tblHeader) are the table's header
    38.8  a caption doesn't push a long table to the next page
    38.10 a row of empty cells is a deliberate blank row (Markdown and Word)
    38.11 the reflowable EPUB honours `widths=`
    38.12 a list's wrapped lines share one text edge as markers widen

The rich editor's side (38.3 pasted rows, 38.13 list markers) is in
test_rich_editor.js `bh38-*`.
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


TMP = tempfile.mkdtemp(prefix='ts-bh38-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
import engine
import epub
import manuscript
import fitz
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = manuscript.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG

META = {'title': 'The Drowned Bell', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PRESET = copy.deepcopy(A.load_preset('classic-literary'))
PARA = 'The tide came in over the stones while the bell kept its silence. ' * 6
_n = [0]


def build(md, preset=None):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    try:
        engine.build_pdf(manuscript.parse_markdown(md), preset or PRESET, out, dict(META))
    except Exception as e:
        return None, f'{type(e).__name__}: {e}'
    d = fitz.open(out)
    pages = [p for p in d]
    return d, pages


def table_blocks(md):
    return [b for ch in manuscript.parse_markdown(md)['chapters'] for b in ch['blocks']
            if b[0] == 'doc_block' and b[2].get('_type') == 'table']


def imported(builder):
    _n[0] += 1
    d = Document()
    d.add_heading('One', level=1)
    builder(d)
    path = os.path.join(TMP, f'w{_n[0]}.docx')
    d.save(path)
    return manuscript.import_docx(path, save_images=False)


# ---- 38.1 ------------------------------------------------------------------
print('38.1 a sliver of a column share')
doc, pages = build('# One\n\n~~~ table widths="100,1"\nName | X\nA long cell of words | Y\n~~~\n')
check('the book builds', doc is not None, pages)
w = engine._table_widths([[[('a', 'Times-Roman')], [('b', 'Times-Roman')]]],
                         {'widths': '100,1'}, 180.0, 10.0, 10.0)
check('the narrow column keeps its padding and an em', min(w) >= 20.0 - 1e-6, w)
check('and the widths still fill the measure', abs(sum(w) - 180.0) < 1e-6, w)

# ---- 38.2 ------------------------------------------------------------------
print('38.2 a header too tall to repeat')
head = ' '.join(['Heading'] * 260)
doc, pages = build('# One\n\n~~~ table\n' + head + ' | H\nbody row | b\n~~~\n')
check('the book builds', doc is not None, pages)
if doc:
    check('and the body row prints', any('body row' in p.get_text() for p in pages))

# ---- 38.4 / 38.5 -----------------------------------------------------------
NUMBERING = ('<w:numbering %s><w:abstractNum w:abstractNumId="7">'
             '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/></w:lvl>'
             '</w:abstractNum>'
             '<w:abstractNum w:abstractNumId="8">'
             '<w:lvl w:ilvl="0"><w:start w:val="4"/><w:numFmt w:val="decimal"/></w:lvl>'
             '</w:abstractNum>'
             '<w:num w:numId="9"><w:abstractNumId w:val="7"/></w:num>'
             '<w:num w:numId="10"><w:abstractNumId w:val="7"/>'
             '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="5"/></w:lvlOverride></w:num>'
             '<w:num w:numId="11"><w:abstractNumId w:val="8"/></w:num>'
             '</w:numbering>' % nsdecls('w'))


def numbered(d, num_id, items):
    d.part.numbering_part._element = parse_xml(NUMBERING)
    for text in items:
        p = d.add_paragraph(text)
        p._p.get_or_add_pPr().append(parse_xml(
            f'<w:numPr {nsdecls("w")}><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr>'))


print('38.4 a Word list that starts at 5')
md = imported(lambda d: numbered(d, 10, ['Open the valve', 'Check the gauge']))
check('Set Numbering Value is kept', '~~~ list type="number" start="5"' in md, md)
md = imported(lambda d: numbered(d, 11, ['Open the valve', 'Check the gauge']))
check("and the level's own start", '~~~ list type="number" start="4"' in md, md)
md = imported(lambda d: numbered(d, 9, ['Open the valve', 'Check the gauge']))
check('a list from 1 has no start', 'start=' not in md and '~~~ list type="number"' in md, md)

print('38.5 an empty numbered item')
md = imported(lambda d: numbered(d, 9, ['Open the valve', '', 'Check the gauge']))
check('the item after it is still 3', '~~~ list type="number" start="3"\nCheck the gauge' in md, md)
check('and the first is still 1', '~~~ list type="number"\nOpen the valve' in md, md)

# ---- 38.7 ------------------------------------------------------------------
print('38.7 Word header rows')


def word_table(d, rows, marked):
    t = d.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            t.cell(r, c).text = text
        if r < marked:
            t.rows[r]._tr.get_or_add_trPr().append(parse_xml(f'<w:tblHeader {nsdecls("w")}/>'))
    return t


md = imported(lambda d: word_table(d, [['Region', ''], ['', 'Count'], ['North', '12']], 2))
check('two marked rows are a two-row header', '~~~ table header="2"' in md, md)
md = imported(lambda d: word_table(d, [['Region', ''], ['North', '12']], 1))
check('one marked row is the header, empty cell or not',
      '~~~ table\n' in md and 'header="no"' not in md, md)
doc, pages = build('# One\n\n~~~ table header="2"\nRegion | Unit\nArea | Count\n'
                   + '\n'.join(f'Row {i} | {i}' for i in range(120)) + '\n~~~\n')
check('a two-row header builds', doc is not None, pages)
if doc:
    later = [p.get_text() for p in pages if 'Row 119' in p.get_text()]
    check('and both rows repeat on a later page',
          later and 'Region' in later[0] and 'Area' in later[0], later[:1])
html = '\n'.join(epub._table_html(table_blocks(
    '# One\n\n~~~ table header="2"\nRegion | Unit\nArea | Count\nNorth | 12\n~~~\n')[0][1],
    {'header': '2'}))
thead = html.split('<thead>')[1].split('</thead>')[0] if '<thead>' in html else ''
check('the EPUB heads the table with both rows', thead.count('<tr>') == 2, html)

# ---- 38.8 ------------------------------------------------------------------
print('38.8 a captioned long table')
rows = '\n'.join(f'Row {i} | {i * 3}' for i in range(80))
md = '# One\n\n' + '\n\n'.join([PARA] * 3) + '\n\n~~~ table caption="Tides"\nName | N\n' + rows + '\n~~~\n'
doc, pages = build(md)
check('the book builds', doc is not None, pages)
if doc:
    first = [i for i, p in enumerate(pages) if 'Row 0' in p.get_text()]
    cap = [i for i, p in enumerate(pages) if 'Tides' in p.get_text()]
    check('the table starts on the first page, under its caption',
          first == [0] and cap == [0], (first, cap))

# ---- 38.10 -----------------------------------------------------------------
print('38.10 a blank row')
md = '# One\n\n~~~ table\nName | N\nNorth | 1\n | \nSouth | 2\n~~~\n'
grid = engine._table_rows(table_blocks(md)[0][1])
check('the PDF keeps the blank row', len(grid) == 4 and grid[2] == ['', ''], grid)
html = '\n'.join(epub._table_html(table_blocks(md)[0][1], {}))
check('and so does the EPUB', html.count('<tr>') == 4, html)
md = imported(lambda d: word_table(d, [['Name', 'N'], ['North', '1'], ['', ''], ['South', '2']], 0))
check('a Word blank row is kept', 'North | 1\n | \nSouth | 2' in md, md)

# ---- 38.11 -----------------------------------------------------------------
print('38.11 EPUB column widths')
md = '# One\n\n~~~ table widths="3,1,1"\nA | B | C\n1 | 2 | 3\n~~~\n'
html = '\n'.join(epub._table_html(table_blocks(md)[0][1], {'widths': '3,1,1'}))
check('the columns get their shares', '<col style="width:60.0%"/>' in html
      and html.count('<col style="width:20.0%"/>') == 2, html)

# ---- 38.12 -----------------------------------------------------------------
print('38.12 list text edges')
items = '\n'.join('Words that wrap around the line ' * 4 for _ in range(3))
for kind in ('type="number" start="98"', ''):
    doc, pages = build('# One\n\n~~~ list ' + kind + '\n' + items + '\n~~~\n')
    check(f'the list builds ({kind or "bullets"})', doc is not None, pages)
    if doc:
        # each line's first word that isn't its marker
        starts = {}
        for p in pages:
            for w in p.get_text('words'):
                if w[4] in ('Words', 'line', 'the', 'around', 'wrap', 'that'):
                    k = (p.number, w[5], w[6])
                    starts[k] = min(starts.get(k, 1e9), round(w[0], 1))
        xs = sorted(set(starts.values()))
        check(f'every line of every item starts at one edge ({kind or "bullets"})',
              len(xs) == 1, xs)

shutil.rmtree(TMP, ignore_errors=True)
print('\nALL PASS' if not fails else f'\n{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
