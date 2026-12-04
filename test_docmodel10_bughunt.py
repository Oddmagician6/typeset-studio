"""The doc model and Rich editor  (run: python test_docmodel10_bughunt.py).

Joint bug hunt, round 10, section 44 (doc model & WYSIWYG since section 6).
The Python model's half is checked here, against what the typesetter reads:

    44.3  a `\\#` line straight after a note definition stays in the body
    44.7  a poem title holding `width="wide"` survives being written
    44.8  an escaped `]` in an index term keeps the term a marker
    44.9  a stat block link whose label holds `]` is written escaped
    44.10 a literal U+E004 beside a note is text, not a second reference
    44.11 a literal `\\|` in an anthology title keeps its backslash
    44.14 emphasis across U+2028 is read alike by the Python and JS models

The editor's half (44.1 save on close, 44.2 paste mid-paragraph, 44.4 copying
a table, 44.5 Chapter button, 44.6 pasting rows, 44.12 copied page reference
link, 44.13 outline jumps) and the JS model's mirror of the above are the
bh44 scenarios in test_rich_editor.js.
"""

import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import doc_model
import manuscript

fails = []
def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  ' + repr(detail)) if not cond else ''))
    if not cond:
        fails.append(name)


def rt(md):
    return doc_model.to_markdown(doc_model.from_markdown(md))


def book(md):
    return manuscript.parse_markdown(md)['chapters']


def stable(md):
    """Round-tripped twice, the second pass changes nothing, and the
    typesetter reads the round trip as it reads the source."""
    once = rt(md)
    return once == rt(once) and book(once) == book(md), once


def test_note_then_body():
    print('[44.3 a body line after a note definition]')
    md = '# One\n\nCite[^n].\n\n[^n]: Note body.\n\\# Body line.\n'
    ok, once = stable(md)
    check('the round trip reads as the source does', ok, once)
    ch = book(once)[0]
    check('the note keeps only its own words',
          [n['text'] for n in ch['notes']] == ['Note body.'], ch.get('notes'))
    check('the body line stays in the body', '# Body line.' in str(ch['blocks']), ch['blocks'])


def test_poem_title_attr():
    print('[44.7 an attribute-like poem title]')
    blocks = [{'type': 'chapter', 'title': 'One', 'byline': None},
              {'type': 'docblock', 'block_type': 'poem',
               'attrs': {'title': 'Lines width="wide"', 'width': 'narrow'},
               'children': [{'type': 'stanza', 'lines': [{'runs': [doc_model._run('A')]}]}]}]
    md = doc_model.to_markdown(blocks)
    header = [ln for ln in md.splitlines() if ln.startswith('~~~ poem')][0]
    _, attrs = manuscript._parse_block_header(header[3:])
    check('the typesetter reads the whole title',
          attrs == {'title': 'Lines width="wide"', 'width': 'narrow'}, (header, attrs))
    back = [b for b in doc_model.from_markdown(md) if b['type'] == 'docblock'][0]
    check('and so does the model', back['attrs'] == attrs, back['attrs'])
    check('a plain title is written as before',
          manuscript.attr_value_md('The "Blue" Hour') == 'The "Blue" Hour')


def test_index_bracket():
    print('[44.8 `\\]` in an index term]')
    md = '# One\n\nTerm{index: Draft \\] copy} and [the {index: a \\] b} map](#m).\n'
    ok, once = stable(md)
    check('the round trip keeps the escapes', once == md, once)
    text = str(book(once)[0]['blocks'])
    check('both terms are index entries',
          'item="Draft ] copy"' in text and 'item="a ] b"' in text, text)
    check('no marker prints in the body', '{index' not in text, text)


def test_statblock_link():
    print('[44.9 a stat block link label holding `]`]')
    blocks = doc_model.from_markdown('# One\n\n~~~ statblock\n# Imp\nLanguages: Aquan\n~~~\n')
    sb = [b for b in blocks if b['type'] == 'docblock'][0]
    sb['children'][1]['runs'] = [doc_model._run('Languages: '),
                                 doc_model._run('Aquan ]', link='https://example.test/aquan')]
    md = doc_model.to_markdown(blocks)
    check('the label is escaped', 'Languages: [Aquan \\]](https://example.test/aquan)' in md, md)
    line = 'Languages: [Aquan \\]](https://example.test/aquan)'
    m = manuscript.LINK_RE.search(manuscript._park_escapes(line))
    check('and reads as one link', m is not None
          and manuscript._restore_escapes(m.group(1)) == 'Aquan ]', line)


def test_private_use_glyph():
    print('[44.10 a literal U+E004 beside a note]')
    md = '# One\n\nA \ue004 glyph[^n].\n\n[^n]: x\n'
    try:
        runs = doc_model.from_markdown(md)[1]['runs']
    except StopIteration as e:
        check('the paragraph reads', False, e)
        return
    check('the glyph is text and there is one reference',
          [(r['text'], bool(r.get('note'))) for r in runs]
          == [('A \ue004 glyph', False), ('n', True), ('.', False)], runs)
    ok, once = stable(md)
    check('the round trip is unchanged', ok and once == md, once)
    for c in (0xE000, 0xE003, 0xE006, 0xE009, 0xE01C, 0xE01E):
        s = '# One\n\nx ' + chr(c) + ' *y* [z](#q) {index: w}\n'
        if rt(s) != s:
            check('U+%04X stays itself' % c, False, rt(s))
            break
    else:
        check('the parser\'s other private-use characters stay themselves', True)


def test_title_backslash_pipe():
    print('[44.11 a literal `\\|` in an anthology title]')
    md = '# Tools: A\\\\|B | Ada Vale\n\nText.\n'
    ok, once = stable(md)
    check('the round trip reads as the source does', ok and once == md, once)
    ch = book(once)[0]
    check('title and byline', (ch['title'], ch['byline']) == ('Tools: A\\|B', 'Ada Vale'),
          (ch['title'], ch['byline']))
    check('a spaced pipe is still escaped',
          manuscript.escape_title_pipes('Salt | Ash') == 'Salt \\| Ash')


def test_line_separator():
    print('[44.14 emphasis across U+2028]')
    md = '# One\n\n_first\u2028second_\n'
    once = rt(md)
    # test_rich_editor.js's bh44-model scenario expects the JS model to write the same
    check('read as italic', once == '# One\n\n*first\u2028second*\n', once)


test_note_then_body()
test_poem_title_attr()
test_index_bracket()
test_statblock_link()
test_private_use_glyph()
test_title_backslash_pipe()
test_line_separator()
print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
