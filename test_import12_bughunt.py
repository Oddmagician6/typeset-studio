"""Word import keeps what Word shows, and says what it can't  (run: python test_import12_bughunt.py).

Joint bug hunt, round 12, section 50 (import):

    50.1  a picture or text box deleted with tracked changes stays deleted
    50.2  replacing the manuscript says which placed designed pages it drops
    50.3  a Word file of one empty Heading 1 doesn't replace a real draft
    50.4  a damaged row skipping millions of columns is bounded to the grid
    50.5  notes are found by relationship, whatever their part is called
    50.6  a hard page break inside a paragraph keeps the words apart
    50.7  a list level that carries on (`lvlRestart="0"`) keeps counting
    50.8  a custom heading style with an outline level is a heading
    50.9  a picture anchored to a chapter heading belongs to that chapter
    50.10 replacing the manuscript says what the import couldn't keep
    50.11 a note on a Read Aloud heading keeps its marker
    50.12 a centred `## Example` prints without a backslash
    50.13 a HYPERLINK field keeps its address
    50.14 bold and italic from character styles are kept
"""

import io, os, re, shutil, sys, tempfile, time, zipfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh50-')

import app as A
shutil.copytree(os.path.join(HERE, 'presets'), os.path.join(TMP, 'presets'))
A.PRESET_DIR = os.path.join(TMP, 'presets')
A.PROJECT_DIR = os.path.join(TMP, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(TMP, 'out')
A.UPLOAD_DIR = os.path.join(TMP, 'uploads')
for d in (A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.OUT_DIR):
    os.makedirs(d, exist_ok=True)
A.app.config['TESTING'] = True
import manuscript as M
import engine, epub
FIG = os.path.join(TMP, 'figures')
os.makedirs(FIG)
A.FIGURE_DIR = M.FIGURE_DIR = engine.FIGURE_DIR = epub.FIGURE_DIR = FIG

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.packuri import PackURI
from docx.oxml import parse_xml, OxmlElement
from docx.oxml.ns import qn, nsdecls

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_n = [0]


def png():
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (12, 12), (200, 10, 10)).save(b, 'PNG')
    b.seek(0)
    return b


def saved(build):
    _n[0] += 1
    path = os.path.join(TMP, f'd{_n[0]}.docx')
    d = Document()
    build(d)
    d.save(path)
    return path


def imported(build):
    path = build if isinstance(build, str) else saved(build)
    rep = {}
    md = M.import_docx(path, report=rep)
    return md, rep, M.parse_markdown(md, smartquotes=False)


def blocks(parsed):
    return [b for c in parsed['chapters'] for b in c['blocks']]


def docblocks(parsed, kind):
    return [b for b in blocks(parsed) if b[0] == 'doc_block' and b[2].get('_type') == kind]


def with_notes(src, dest, notes, part='footnotes.xml'):
    """A footnotes part under any name, found through its relationship."""
    ct = (f'<Override PartName="/word/{part}" ContentType="application/vnd.'
          'openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>')
    rel = ('<Relationship Id="rIdNotes" Type="http://schemas.openxmlformats.org/'
           f'officeDocument/2006/relationships/footnotes" Target="{part}"/>')
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dest, 'w', zipfile.ZIP_DEFLATED) as zo:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == '[Content_Types].xml':
                data = data.replace(b'</Types>', ct.encode() + b'</Types>')
            elif item.filename == 'word/_rels/document.xml.rels':
                data = data.replace(b'</Relationships>', rel.encode() + b'</Relationships>')
            zo.writestr(item, data)
        body = ['<w:footnote w:type="separator" w:id="0"><w:p/></w:footnote>']
        for nid, text in notes:
            body.append(f'<w:footnote w:id="{nid}"><w:p><w:r><w:footnoteRef/></w:r>'
                        f'<w:r><w:t xml:space="preserve"> {text}</w:t></w:r></w:p></w:footnote>')
        zo.writestr(f'word/{part}',
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<w:footnotes xmlns:w="{W}">' + ''.join(body) + '</w:footnotes>')


def note_ref(par, nid):
    r = OxmlElement('w:r')
    ref = OxmlElement('w:footnoteReference')
    ref.set(qn('w:id'), str(nid))
    r.append(ref)
    par._p.append(r)


def noted(build, notes, part='footnotes.xml'):
    raw = saved(build)
    _n[0] += 1
    path = os.path.join(TMP, f'n{_n[0]}.docx')
    with_notes(raw, path, notes, part)
    return path


# ---------------------------------------------------------------------- 50.1
def test_deleted_picture_and_box():
    print('50.1 tracked deletions stay deleted')
    def b(d):
        d.add_heading('One', level=1)
        p = d.add_paragraph('Visible words. ')
        r = p.add_run()
        r.add_picture(png())
        dl = parse_xml(f'<w:del {nsdecls("w")} w:id="9" w:author="x"/>')
        p._p.remove(r._r)
        dl.append(r._r)
        p._p.append(dl)
        p._p.append(parse_xml(
            f'<w:del {nsdecls("w")} w:id="10" w:author="x"><w:r><w:pict><v:shape '
            'xmlns:v="urn:schemas-microsoft-com:vml"><v:textbox><w:txbxContent><w:p><w:r>'
            '<w:t>Deleted box words.</w:t></w:r></w:p></w:txbxContent></v:textbox></v:shape>'
            '</w:pict></w:r></w:del>'))
    md, rep, parsed = imported(b)
    check('no figure', not docblocks(parsed, 'figure') and rep['figures'] == 0, md)
    check('no box words', 'Deleted box words' not in md, md)
    check('the visible words stay', 'Visible words.' in md, md)


# ---------------------------------------------------------------- 50.2/3/10
def _book(pid, md):
    with open(os.path.join(A.PROJECT_MS_DIR, pid + '.md'), 'w', encoding='utf-8',
              newline='') as f:
        f.write(md)
    A.save_project_file(pid, {'name': pid, 'title': pid, 'preset': 'classic-literary',
                              'manuscript_file': pid + '.md', 'manuscript_type': 'file'})


def _replace(pid, path):
    C = A.app.test_client()
    with open(path, 'rb') as f:
        C.post(f'/project/{pid}/edit', data={
            'title': pid, 'preset': 'classic-literary',
            'manuscript': (io.BytesIO(f.read()), 'revised.docx')},
            content_type='multipart/form-data')
    with C.session_transaction() as s:
        return [m for _c, m in s.get('_flashes', [])]


def test_replace_drops_placements():
    print('50.2 replacing the manuscript names the dropped pages')
    pid = 'bh50plan'
    _book(pid, '# One\n\nText.\n\n~~~ page src="harbour map"\n~~~\n\n# Two\n\nMore.\n')
    def b(d):
        d.add_heading('One', level=1)
        d.add_paragraph('Revised text.')
    msgs = _replace(pid, saved(b))
    proj = A.load_project(pid)
    check('replaced', proj['manuscript_file'].endswith('.docx'), proj)
    check('the dropped page is named', any('harbour map' in m and 'Page Plan' in m
                                           for m in msgs), msgs)


def test_blank_word_file():
    print('50.3 a blank Word file is refused')
    pid = 'bh50blank'
    _book(pid, '# One\n\nA real draft.\n')
    def b(d):
        d.add_paragraph('', style='Heading 1')
    msgs = _replace(pid, saved(b))
    proj = A.load_project(pid)
    check('the draft stays', proj['manuscript_file'] == pid + '.md', proj)
    check('and the user is told', any('not replaced' in m for m in msgs), msgs)


def test_replace_reports_losses():
    print('50.10 replacing the manuscript says what was lost')
    pid = 'bh50emf'
    _book(pid, '# One\n\nOld.\n')
    def b(d):
        d.add_heading('One', level=1)
        d.add_paragraph('Prose.')
        d.add_paragraph().add_run().add_picture(png())
        for rel in d.part.rels.values():
            if rel.reltype.endswith('/image'):
                rel.target_part.partname = PackURI('/word/media/image1.emf')
    msgs = _replace(pid, saved(b))
    check('replaced', A.load_project(pid)['manuscript_file'].endswith('.docx'))
    check('the lost picture is said', any('could not be read' in m for m in msgs), msgs)


# ---------------------------------------------------------------------- 50.4
def test_huge_grid_before():
    print('50.4 a huge gridBefore is bounded')
    def b(d):
        d.add_heading('One', level=1)
        t = d.add_table(rows=1, cols=2)
        t.cell(0, 0).text, t.cell(0, 1).text = 'Ash', 'Oak'
        tr = t.rows[0]._tr
        trpr = tr.get_or_add_trPr()
        trpr.append(parse_xml(f'<w:gridBefore {nsdecls("w")} w:val="20000000"/>'))
    t0 = time.time()
    md, rep, parsed = imported(b)
    row = next((ln for ln in md.split('\n') if 'Ash' in ln), '')
    check('bounded', row.count('|') < 100 and time.time() - t0 < 20,
          (row.count('|'), time.time() - t0))


# ---------------------------------------------------------------------- 50.5
def test_notes_by_relationship():
    print('50.5 a notes part under another name')
    def b(d):
        d.add_heading('One', level=1)
        p = d.add_paragraph('A claim.')
        note_ref(p, 2)
    md, rep, parsed = imported(noted(b, [(2, 'The source.')], part='chapter-notes.xml'))
    check('the note is read', rep['notes'] == 1 and rep['notes_lost'] == 0
          and 'The source.' in md, (rep, md))


# ---------------------------------------------------------------------- 50.6
def test_inline_page_break():
    print('50.6 an inline page break keeps the words apart')
    def b(d):
        d.add_heading('One', level=1)
        p = d.add_paragraph()
        p.add_run('north')
        r = p.add_run()
        r._r.append(parse_xml(f'<w:br {nsdecls("w")} w:type="page"/>'))
        p.add_run('gate')
    md, rep, parsed = imported(b)
    check('two words', 'northgate' not in md and 'north gate' in md, md)


# ---------------------------------------------------------------------- 50.7
def test_list_carries_on():
    print('50.7 lvlRestart="0" keeps counting')
    def b(d):
        numbering = d.part.numbering_part.element
        numbering.append(parse_xml(
            f'<w:abstractNum {nsdecls("w")} w:abstractNumId="77">'
            '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/></w:lvl>'
            '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
            '<w:lvlRestart w:val="0"/></w:lvl></w:abstractNum>'))
        numbering.append(parse_xml(
            f'<w:num {nsdecls("w")} w:numId="77"><w:abstractNumId w:val="77"/></w:num>'))
        d.add_heading('One', level=1)
        for text, lvl in (('Parent A', 0), ('child one', 1), ('child two', 1),
                          ('Parent B', 0), ('child three', 1)):
            p = d.add_paragraph(text)
            p._p.get_or_add_pPr().append(parse_xml(
                f'<w:numPr {nsdecls("w")}><w:ilvl w:val="{lvl}"/><w:numId w:val="77"/></w:numPr>'))
    md, rep, parsed = imported(b)
    lines = md.split('\n')
    i = next(k for k, ln in enumerate(lines) if ln == 'child three')
    head = next(ln for ln in reversed(lines[:i]) if ln.startswith('~~~ list'))
    check('the third child is 3', 'start="3"' in head, head)


# ---------------------------------------------------------------------- 50.8
def test_outline_level_heading():
    print('50.8 a custom heading style with an outline level')
    def b(d):
        st = d.styles.add_style('Kapitel', WD_STYLE_TYPE.PARAGRAPH)
        st.element.get_or_add_pPr().append(
            parse_xml(f'<w:outlineLvl {nsdecls("w")} w:val="0"/>'))
        d.add_paragraph('The Gate', style='Kapitel')
        d.add_paragraph('First chapter text.')
        p = d.add_paragraph('The Tower')
        p._p.get_or_add_pPr().append(parse_xml(f'<w:outlineLvl {nsdecls("w")} w:val="0"/>'))
        d.add_paragraph('Second chapter text.')
    md, rep, parsed = imported(b)
    check('two chapters', [c['title'] for c in parsed['chapters']] == ['The Gate', 'The Tower'],
          md)


# ---------------------------------------------------------------------- 50.9
def test_picture_on_heading():
    print('50.9 a picture anchored to a chapter heading')
    def b(d):
        d.add_heading('One', level=1)
        d.add_paragraph('First chapter text.')
        h = d.add_heading('Two', level=1)
        h.add_run().add_picture(png())
        d.add_paragraph('The valley map.', style='Caption')
        d.add_paragraph('Second chapter text.')
    md, rep, parsed = imported(b)
    two = next((c for c in parsed['chapters'] if c['title'] == 'Two'), {'blocks': []})
    figs = [bl for bl in two['blocks'] if bl[0] == 'doc_block' and bl[2].get('_type') == 'figure']
    check('the map is in chapter two', len(figs) == 1, md)
    check('with its caption', figs and 'The valley map.' in str(figs[0][1]), md)
    check('which is not prose', not any(bl[0] == 'para' and 'valley map' in str(bl[1])
                                        for bl in two['blocks']), md)


# --------------------------------------------------------------------- 50.11
def test_read_aloud_note():
    print('50.11 a note on a Read Aloud heading')
    def b(d):
        d.add_heading('One', level=1)
        h = d.add_heading('Read Aloud: The Gate', level=2)
        note_ref(h, 2)
        d.add_paragraph('The gate stands open.')
    md, rep, parsed = imported(noted(b, [(2, 'From the old map.')]))
    head = next((ln for ln in md.split('\n') if ln.startswith('~~~ readaloud')), '')
    check('the title has no marker', '[^' not in head and 'The Gate' in head, head)
    check('the box carries the marker', 'The gate stands open.[^note1]' in md, md)


# --------------------------------------------------------------------- 50.12
def test_centred_hashes():
    print('50.12 a centred `## Example`')
    def b(d):
        d.add_heading('One', level=1)
        p = d.add_paragraph('## Example')
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    md, rep, parsed = imported(b)
    c = docblocks(parsed, 'center')
    check('no backslash', c and c[0][1] == [('para', '## Example')], (c, md))
    # and a guarded chapter-looking line in a block still reads as itself
    p2 = M.parse_markdown('~~~ center\n\\# Not a chapter\n\\* * *\n~~~\n', smartquotes=False)
    check('guarded lines in a block', docblocks(p2, 'center')[0][1]
          == [('para', '# Not a chapter'), ('para', '* * *')], docblocks(p2, 'center'))


# --------------------------------------------------------------------- 50.13
def test_hyperlink_field():
    print('50.13 a HYPERLINK field')
    def b(d):
        d.add_heading('One', level=1)
        p = d.add_paragraph('See the ')
        for xml in ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>',
                    '<w:r><w:instrText xml:space="preserve"> HYPERLINK "https://example.test/archive" </w:instrText></w:r>',
                    '<w:r><w:fldChar w:fldCharType="separate"/></w:r>',
                    '<w:r><w:t>Survey archive</w:t></w:r>',
                    '<w:r><w:fldChar w:fldCharType="end"/></w:r>',
                    '<w:r><w:t xml:space="preserve"> today.</w:t></w:r>'):
            p._p.append(parse_xml(xml.replace('<w:r>', f'<w:r {nsdecls("w")}>', 1)))
        q = d.add_paragraph('Or ')
        q._p.append(parse_xml(
            f'<w:fldSimple {nsdecls("w")} w:instr=\' HYPERLINK "https://example.test/maps" \'>'
            '<w:r><w:t>the maps</w:t></w:r></w:fldSimple>'))
        q.add_run('.')
        r = d.add_paragraph('Page ')
        r._p.append(parse_xml(
            f'<w:fldSimple {nsdecls("w")} w:instr=" PAGE "><w:r><w:t>4</w:t></w:r></w:fldSimple>'))
    md, rep, parsed = imported(b)
    check('the field link', 'See the [Survey archive](https://example.test/archive) today.' in md,
          md)
    check('the simple field link', 'Or [the maps](https://example.test/maps).' in md, md)
    check('counted', rep['links_kept'] == 2, rep)
    check('other fields keep their result', 'Page 4' in md, md)


# --------------------------------------------------------------------- 50.14
def test_character_styles():
    print('50.14 bold and italic from character styles')
    def b(d):
        em = d.styles.add_style('My Emphasis', WD_STYLE_TYPE.CHARACTER)
        em.font.italic = True
        strong = d.styles.add_style('My Strong', WD_STYLE_TYPE.CHARACTER)
        strong.font.bold = True
        sub = d.styles.add_style('My Sub Emphasis', WD_STYLE_TYPE.CHARACTER)
        sub.base_style = em
        d.add_heading('One', level=1)
        p = d.add_paragraph('A ')
        p.add_run('quiet', style='My Emphasis')
        p.add_run(' and ')
        p.add_run('loud', style='My Strong')
        p.add_run(' and ')
        p.add_run('inherited', style='My Sub Emphasis')
        p.add_run(' and ')
        r = p.add_run('undone', style='My Strong')
        r.bold = False
        p.add_run(' word.')
    md, rep, parsed = imported(b)
    check('kept', 'A *quiet* and **loud** and *inherited* and undone word.' in md, md)


TESTS = [test_deleted_picture_and_box, test_replace_drops_placements, test_blank_word_file,
         test_huge_grid_before, test_notes_by_relationship, test_inline_page_break,
         test_list_carries_on, test_outline_level_heading, test_picture_on_heading,
         test_replace_reports_losses, test_read_aloud_note, test_centred_hashes,
         test_hyperlink_field, test_character_styles]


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
