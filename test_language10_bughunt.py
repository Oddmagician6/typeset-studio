"""Books in other languages  (run: python test_language10_bughunt.py).

Joint bug hunt, round 10, section 43 (language & non-English books):

    43.1  a note label with a decomposed accent (or a Hindi vowel sign) is a note
    43.3  capitals follow the book language: Turkish `i` -> `İ`, Greek without tonos
    43.8  an NFC and an NFD spelling of a title give the same chapter slug
    43.9  `{#étape}`, `[x](#étape)` and `{page: étape}` take an accented first letter
    43.10 the EPUB's part page title and Notes landmark follow the style's words
    43.11 the language check refuses `fr-İT` and a repeated extension, takes `i-klingon`
    43.12 Generate refuses a language typo instead of exporting English
    43.13 the continuity check compares accented and Cyrillic names

43.14 (wrap PDFs carry the language) was fixed with 42.10 and is tested in
test_pdf10_bughunt.py.
"""

import copy, os, re, shutil, sys, tempfile, zipfile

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


TMP = tempfile.mkdtemp(prefix='ts-bh43-')

import app as A
for d in ('presets', 'covers'):
    shutil.copytree(os.path.join(HERE, d), os.path.join(TMP, d),
                    ignore=shutil.ignore_patterns('assets'))
A.PRESET_DIR, A.COVER_DIR = os.path.join(TMP, 'presets'), os.path.join(TMP, 'covers')
A.PROJECT_DIR = os.path.join(TMP, 'projects')
A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
A.OUT_DIR = os.path.join(TMP, 'out')
A.UPLOAD_DIR = os.path.join(TMP, 'uploads')
A.FIGURE_DIR = os.path.join(TMP, 'figures')
A.PROJECT_THUMB_DIR = os.path.join(A.OUT_DIR, '_project_thumbs')
for d in (A.PROJECT_MS_DIR, A.HISTORY_DIR, A.UPLOAD_DIR, A.OUT_DIR, A.FIGURE_DIR):
    os.makedirs(d, exist_ok=True)
import checker
import engine
import epub
import manuscript
import fitz

META = {'title': 'Le Sel', 'author': 'Test Fixture', 'front_matter': 'none',
        'include_toc': False}
PRESET = copy.deepcopy(A.load_preset('classic-literary'))
PARA = 'La marée montait sur les pierres pendant que la cloche gardait le silence. ' * 8
_n = [0]
NFD_CAFE = 'café'


def build(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'b{_n[0]}.pdf')
    res = engine.build_pdf(manuscript.parse_markdown(md), p or copy.deepcopy(PRESET), out,
                           dict(META, **meta))
    return fitz.open(out), res


def build_epub(md, p=None, **meta):
    _n[0] += 1
    out = os.path.join(TMP, f'e{_n[0]}.epub')
    ms = manuscript.parse_markdown(md)
    res = epub.build_epub(ms, p or PRESET, out, dict(META, **meta))
    z = zipfile.ZipFile(out)
    files = {n: z.read(n).decode('utf-8', 'replace') for n in z.namelist()
             if n.endswith('.xhtml')}
    z.close()
    return res, ms, files


def text_of(doc):
    return '\n'.join(pg.get_text() for pg in doc)


# ---------------------------------------------------------------- 43.1
def test_note_labels():
    print('\nnote labels with combining marks')
    md = (f'# Un\n\nUne phrase[^{NFD_CAFE}] et une autre[^किरण].\n\n'
          f'[^{NFD_CAFE}]: Texte de la note.\n\n'
          f'[^किरण]: Hindi note.\n')
    ms = manuscript.parse_markdown(md)
    ch = ms['chapters'][0]
    check('43.1 both labels are notes', len(ch.get('notes') or []) == 2, ch.get('notes'))
    body = ' '.join(b[1] for b in ch['blocks'] if b[0] == 'para')
    check('43.1 neither citation is left as text', '[^' not in body, body)
    check('43.1 no reference issue is reported', not ms['ref_issues']['notes'], ms['ref_issues'])
    # the precomposed spelling of the same label is the same note
    md2 = f'# Un\n\nUne phrase[^café].\n\n[^{NFD_CAFE}]: Texte de la note.\n'
    ch2 = manuscript.parse_markdown(md2)['chapters'][0]
    check('43.1 NFC citation finds an NFD definition',
          [n['text'] for n in ch2.get('notes') or []] == ['Texte de la note.'], ch2.get('notes'))
    d, _ = build(md)
    t = text_of(d)
    check('43.1 the PDF prints the note text, not the definition line',
          'Texte de la note.' in t and '[^' not in t, t[:300])
    _, _, files = build_epub(md)
    allx = ''.join(files.values())
    check('43.1 the EPUB has the notes', 'Hindi note.' in allx and '[^' not in allx)


# ---------------------------------------------------------------- 43.3
def test_capitals():
    print('\ncapitals in the book language')
    check('43.3 Turkish i -> İ', manuscript.upper_for('izmir ılık', 'tr') == 'İZMİR ILIK',
          manuscript.upper_for('izmir ılık', 'tr'))
    check('43.3 a tr-TR tag is Turkish too', manuscript.upper_for('i', 'tr-TR') == 'İ')
    check('43.3 English is unchanged', manuscript.upper_for('izmir', 'en') == 'IZMIR')
    check('43.3 Greek capitals drop the tonos',
          manuscript.upper_for('Ελένη', 'el') == 'ΕΛΕΝΗ', manuscript.upper_for('Ελένη', 'el'))
    p = copy.deepcopy(PRESET)
    p['running_head'].update(show=True, caps=True, content='book')
    md = '# Bir\n\n' + '\n\n'.join([PARA] * 12) + '\n'
    d, _ = build(md, p, title='izmir', author='ilhan', language='tr')
    t = text_of(d)
    check('43.3 a Turkish running head reads İZMİR', 'İZMİR' in t and 'IZMIR' not in t,
          re.findall(r'I.MI?R', t)[:4])
    d, _ = build(md, p, title='izmir', author='ilhan', language='en')
    check('43.3 an English book keeps IZMIR', 'IZMIR' in text_of(d))
    # the EPUB's own capitals (a telegram's To: line) follow the language too
    md = '# Bir\n\n~~~ telegram to="izmir"\nGeliyorum.\n~~~\n'
    _, _, files = build_epub(md, language='tr')
    check('43.3 the EPUB telegram line reads İZMİR', 'İZMİR' in ''.join(files.values()))


# ---------------------------------------------------------------- 43.8 / 43.9
def test_names():
    print('\nslugs and anchor names')
    check('43.8 NFC and NFD titles give one slug',
          manuscript.slugify('Café noir') == manuscript.slugify('Café noir'),
          (manuscript.slugify('Café noir'), manuscript.slugify('Café noir')))
    md = ('# Café\n\n' + PARA + '\n\n# Deux\n\nRetour [au café](#caf).\n')
    d, _ = build(md)
    links = [l for pg in d for l in pg.get_links() if l.get('kind') == 1]
    check('43.8 a link to the slug of an NFD title resolves in the PDF', len(links) == 1, links)
    _, _, files = build_epub(md)
    check('43.8 and in the EPUB', 'href="chapter001.xhtml#caf"' in files['OEBPS/chapter002.xhtml']
          or 'href="chapter001.xhtml"' in files['OEBPS/chapter002.xhtml'],
          re.findall(r'href="[^"]*"', files['OEBPS/chapter002.xhtml']))

    md = ('# Un\n\nVoir [l’étape](#étape) et la page {page: étape}.\n\n'
          + PARA + '\n\nIci{#étape} commence.\n')
    ms = manuscript.parse_markdown(md)
    body = ' '.join(b[1] for b in ms['chapters'][0]['blocks'] if b[0] == 'para')
    check('43.9 the marker, link and page reference are parsed',
          '<anchor name="étape"/>' in body and '<pageref to="étape"/>' in body
          and 'href="#étape"' in body, body[:200])
    check('43.9 no syntax is left as text', '{#' not in body and '{page' not in body)
    check('43.9 nothing dangles', not any(ms['ref_issues'].values()), ms['ref_issues'])
    # an NFD spelling of the anchor finds an NFC marker
    md2 = md.replace('{page: étape}', '{page: étape}')
    ms2 = manuscript.parse_markdown(md2)
    check('43.9 an NFD page reference finds the NFC anchor', not any(ms2['ref_issues'].values()),
          ms2['ref_issues'])
    d, _ = build(md)
    t = text_of(d)
    check('43.9 the PDF prints a page number, not ??', '??' not in t and '{page' not in t, t[:300])


# ---------------------------------------------------------------- 43.10
def test_epub_words():
    print('\nEPUB titles and landmarks')
    p = copy.deepcopy(PRESET)
    p.setdefault('part_divider', {})['number_format'] = 'Teil {n}'
    p.setdefault('endnotes', {}).update(placement='end', heading='Anmerkungen')
    md = '===\n\n# Eins\n\nEin Satz[^a].\n\n[^a]: Die Anmerkung.\n'
    _, _, files = build_epub(md, p)
    part = files.get('OEBPS/part001.xhtml', '')
    check('43.10 the untitled part page is titled Teil 1', '<title>Teil 1</title>' in part,
          re.findall(r'<title>.*?</title>', part))
    nav = next((v for k, v in files.items() if k.endswith('nav.xhtml')), '')
    lm = nav[nav.find('landmarks'):]
    check('43.10 the notes landmark says Anmerkungen',
          'epub:type="endnotes" href="endnotes.xhtml">Anmerkungen<' in lm, lm[:400])


# ---------------------------------------------------------------- 43.11 / 43.12
def test_language_tags():
    print('\nlanguage tags')
    for tag, ok in (('fr-İT', False), ('de-u-ca-gregory-u-nu-latn', False),
                    ('en-K', False), ('i-klingon', True), ('fr-CA', True),
                    ('de-u-ca-gregory-x-u-a', True), ('x-internal', True), ('fr-u', False)):
        check(f'43.11 {tag!r} is {"taken" if ok else "refused"}', epub.lang_tag_ok(tag) == ok)
    check('43.11 a refused tag is not passed to the files',
          epub.book_lang({'language': 'fr-İT'}) == 'en')

    c = A.app.test_client()
    for f in os.listdir(A.OUT_DIR):
        p = os.path.join(A.OUT_DIR, f)
        if os.path.isfile(p):
            os.remove(p)
    r = c.post('/generate', data={'preset': 'classic-literary', 'format': 'epub',
                                  'pasted': '# Un\n\nTexte.\n', 'title': 'T',
                                  'language': 'fr--CA'})
    page = r.data.decode('utf-8', 'replace')
    check('43.12 Generate names the bad language', 'fr--CA' in page and 'language tag' in page,
          r.status_code)
    check('43.12 and makes no book',
          not [f for f in os.listdir(A.OUT_DIR) if f.endswith(('.epub', '.pdf'))],
          os.listdir(A.OUT_DIR))
    check('43.12 nothing is left staged', os.listdir(A.UPLOAD_DIR) == [], os.listdir(A.UPLOAD_DIR))
    r = c.post('/generate', data={'preset': 'classic-literary', 'format': 'epub',
                                  'pasted': '# Un\n\nTexte.\n', 'title': 'T',
                                  'language': 'fr_CA'})
    check('43.12 a good tag (with an underscore) still builds',
          [f for f in os.listdir(A.OUT_DIR) if f.endswith('.epub')], r.status_code)


# ---------------------------------------------------------------- 43.13
def test_names_check():
    print('\ncontinuity names')
    md = ('# Un\n\n'
          + 'Éléonore parla. Puis Éléonore rit.\n\nÉléonre arriva. Éléonre partit.\n\n'
          + 'Алексей пришёл. Алексей ушёл. Алексеи вернулся. Алексеи сел.\n')
    issues = checker._check_name_variants(manuscript.parse_markdown(md))
    labels = ' '.join(i['label'] for i in issues)
    check('43.13 the accented spellings are compared', 'Éléonore' in labels and 'Éléonre' in labels,
          labels)
    check('43.13 so are the Cyrillic ones', 'Алексей' in labels and 'Алексеи' in labels, labels)
    nfd = 'Éléonore'
    issues = checker._check_name_variants(manuscript.parse_markdown(
        f'# Un\n\n{nfd} parla. Éléonore rit. {nfd} vint. Éléonore alla.\n'))
    check('43.13 an NFD spelling is the same name, not a variant', not issues,
          [i['label'] for i in issues])


try:
    test_note_labels()
    test_capitals()
    test_names()
    test_epub_words()
    test_language_tags()
    test_names_check()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
