"""Rich-editor tests in a real browser  (run: python test_rich_editor.py).

The rich editor is a contenteditable surface, and most of what can go wrong in
one is the browser's doing — what Enter clones, what Backspace merges, what a
paste drops in — so it can only be tested by editing in a browser. This serves
the app on a background thread against throwaway folders, opens the real
manuscript editor in headless Chrome or Edge, and runs test_rich_editor.js.

Two things are checked:

    CORPUS     every manuscript survives a plain rich-mode round trip — the
               engine reads the same book before and after (the sample, a
               document with every feature, and any local manuscripts)
    SCENARIOS  each edit leaves the manuscript it should

Needs a Chromium browser; set TS_BROWSER to its path if it isn't found. Without
one the test says so and passes, so the suite still runs anywhere.
"""

import sys, os, json, glob, shutil, tempfile, threading, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
import logging; logging.disable(logging.INFO)

fails = []
def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  ' + str(detail)) if not cond else ''))
    if not cond:
        fails.append(name)


def find_browser():
    cands = [os.environ.get('TS_BROWSER', '')]
    for exe in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser',
                'chrome', 'msedge', 'microsoft-edge'):
        cands.append(shutil.which(exe) or '')
    for base in (os.environ.get('PROGRAMFILES', ''), os.environ.get('PROGRAMFILES(X86)', ''),
                 os.environ.get('LOCALAPPDATA', '')):
        if base:
            cands += [os.path.join(base, 'Google', 'Chrome', 'Application', 'chrome.exe'),
                      os.path.join(base, 'Microsoft', 'Edge', 'Application', 'msedge.exe')]
    cands += ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
              '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
    return next((c for c in cands if c and os.path.isfile(c)), None)


# Every block and inline feature, including the escapes a round trip must keep.
FEATURES = r'''=== Part One

# The Salt Road | Ellinor Vale

The *opening* paragraph with **bold**, ***both***, a [link](https://example.com/a_b?x=1) and a [*styled* link](#the-salt-road), and a note.[^a] Literal \*stars\* and \_unders\_ and \[^lit] and a back\\slash. "Quotes" and it's -- dashes... done. Mr.''' + ' ' + r'''Smith keeps his space.

## A *subhead* with a note[^b]

An indexed word{index: Salt Road > the first_mile}, an **indexed{index: Bold one} bold**, a literal \{index: not one} and a [link {index: In a link} too](#the-salt-road).

A named spot{#the_spot}, its page {page: the_spot}, a *styled{#styled-one} one*, the subhead's page {page: a-subhead-with-a-note} and literal \{#not-one} and \{page: nor-this}.

* * *

~~~ letter from="Ann" to="Bo" date="May 1"
Dear Bo,

It is *raining*.
~~~

~~~ poem title="Night"
First line of verse
second *line*[^b]

New stanza here
~~~

~~~ figure src="map.png" alt="A map" width="0.5"
The *caption*.
~~~

~~~ list type="number"
one item
two **items**
~~~

~~~ quote source="Someone"
A quoted passage.
~~~

~~~ center
Centered line
~~~

~~~ table caption="Sums" align="left,right"
Name | Value
A | **1**
~~~

\# Not a heading

\* * *

\~~~ not a fence

[^a]: The note text, citing[^b].
[^b]: Second.

#* Epilogue

The end.
'''

# What each scenario in test_rich_editor.js must leave in the manuscript.
EXPECT = {
    'enter-after-subhead': '# One\n\n## Sub\n\nNew text\n\nPara.\n',
    'type-in-empty': 'Hello\n',
    'shift-enter': '# One\n\nFirst half second half\n',
    'convert-bold-to-subhead': ('# One\n\n## Some **bold** and *it* and [a link](https://x.example) '
                                'and a note.[^a]\n\n[^a]: N.\n'),
    'convert-in-letter': '# One\n\n~~~ letter from="A"\nDear B,\n\nBody.\n~~~\n\nAfter.\n',
    'convert-in-poem': '# One\n\n~~~ poem title="T"\nverse one\nverse two\n~~~\n',
    'paste-divs': '# One\n\nBefore.\n\nPasted one.\n\nPasted two.\n',
    'paste-list': '# One\n\nBefore.\n\nalpha\n\nbeta\n',
    'paste-links': '# One\n\nBefore.rel and js and [ok](https://ok.example/)\n',
    'paste-styled-spans': '# One\n\nBefore.**heavy** *slanted*\n',
    'paste-heading': '# One\n\nBefore.\n\nPasted heading\n\nafter it\n',
    'paste-plain-lines': '# One\n\nBefore.\n\nline one wrapped here\n\nline two\n',
    'trailing-space': '# One\n\nWord\n',
    'space-after-note': '# One\n\nA note[^a] then more\n\n[^a]: N.\n',
    'space-after-link': '# One\n\nSee [this](https://x.example) then more\n',
    'double-space': '# One\n\nWord  two\n',
    'backspace-after-scene': '# One\n\nA.\n\nB.\n',
    'delete-before-scene': '# One\n\nA.\n\nB.\n',
    'backspace-mid-para-next-to-scene': '# One\n\nA.\n\n* * *\n\nBe.\n',
    'enter-end-of-list': '# One\n\n~~~ list\none\ntwo\nthree\n~~~\n',
    'enter-twice-end-of-letter': '# One\n\n~~~ letter from="A"\nDear B,\n~~~\n\noutside?\n',
    'exit-list': '# One\n\n~~~ list\none\ntwo\n~~~\n\noutside\n',
    'exit-caption': '# One\n\n~~~ figure src="m.png"\nCap.\n~~~\n\nafter\n',
    'poem-enter': '# One\n\n~~~ poem title="T"\nverse one\ninserted\nverse two\n~~~\n',
    'poem-stanza-then-exit': ('# One\n\n~~~ poem title="T"\nverse one\n\nstanza two\n~~~\n\n'
                              'after the poem\n'),
    'bold-button': '# One\n\nmake **this** bold please\n',
    'bold-across-note': '# One\n\n**make**[^a]** this** bold\n\n[^a]: N.\n',
    'figure-caption-enter': '# One\n\n~~~ figure src="m.png"\nCap one.\n\nCap two.\n~~~\n',
    'span-figure-on': '# One\n\n~~~ figure src="m.png" width="0.5" span="yes"\nCap.\n~~~\n',
    'span-table-on-then-type': '# One\n\n~~~ table span="yes"\nA | B\n1 | 20\n~~~\n',
    'span-table-off': '# One\n\n~~~ table caption="C"\nA | B\n1 | 2\n~~~\n',
    'span-no-button-elsewhere': '0',
    # #74 Phase 5a: an index marker is a chip that survives an edit beside it,
    # is made by typing its closing brace, and goes when it is deleted
    'index-survives-edit': '# One\n\nThe owlbear{index: Owlbear} attacks here\n',
    'index-typed': '# One\n\nThe owlbear{index: Monsters > Owlbear} attacks\n',
    'index-deleted-whole': '# One\n\nThe owlbear attacks\n',
    'index-literal-stays': '# One\n\nA \\{index: literal} here now\n',
    # #74 Phase 5b: link targets and page references likewise
    'ref-survives-edit': '# One\n\nThe vault{#a3} is on page {page: a3} here\n',
    'ref-typed': '# One\n\nThe vault{#a3} see page {page: a3} now\n',
    'ref-literal-stays': '# One\n\nA \\{#a3} and \\{page: a3} here now\n',
    'scene-button': '# One\n\nText.\n\n* * *\n\nAfter\n',
    'statblock-button': ('# One\n\nText.\n\n~~~ statblock\nCreature Name\n*Medium humanoid, neutral*\n'
                         'Armor Class: 12\nHit Points: 11 (2d8 + 2)\nSpeed: 30 ft.\n'
                         'STR 10 | DEX 14 | CON 12 | INT 10 | WIS 10 | CHA 10\n'
                         'Senses: passive Perception 10\nLanguages: Common\nChallenge: 1/4 (50 XP)\n'
                         '--- Actions\n***Strike.*** *Melee Weapon Attack:* +4 to hit, reach 5 ft., '
                         'one target. *Hit:* 5 (1d6 + 2) damage.\n~~~\n'),
    'readaloud-button': '# One\n\nText.\n\n~~~ readaloud\nBoxed.\n~~~\n',
    # #74 Phase 2: a paragraph made a section, a section made a sub-section, and
    # a tagline and heading levels that survive an edit nearby
    'section-button': '# One\n\n### Text.\n\nMore.\n',
    'subsection-from-section': '# One\n\n#### A1. Hall\n',
    'levels-survive-an-edit': ('# One\n#> Tag *line*.\n\n## Sub\n\n### Sec\n\n'
                               '#### Detail\n\nText added\n'),
    'statblock-line-edit': '# One\n\n~~~ statblock\n___\n**AC** 9\n**HP** 4 (1d8)\n--- Actions\n~~~\n',
    'paste-homebrewery': ('# One\n\nBefore.\n\nIntro line.\n\n~~~ statblock\n{{monster,frame\n'
                          '## Bog-Thrall\n**AC** :: 9\n}}\n~~~\n\nAfter line.\n'),
    'list-button-in-letter': '# One\n\n~~~ letter from="A"\nDear B,\n~~~\n\n~~~ list\nitem\n~~~\n',
    'paste-gdocs': '# One\n\nBefore.\n\n*It* was late.\n\n**Next** para.\n',
    'paste-word': '# One\n\nBefore.\n\nThe *first* paragraph.\n\n**Second** one.\n',
    'paste-mid-para': '# One\n\nStart middle one\n\nmiddle two end.\n',
    'paste-into-list': '# One\n\n~~~ list\none and more\nsecond item\nthird item\n~~~\n',
    'paste-into-title': '# OneTwo Three\n\nText.\n',
    'paste-over-selection': '# One\n\nKeep this *swapped* keep.\n',
    'paste-scene-from-editor': '# One\n\nBefore.Copied.\n\n* * *\n\nAfter [^a].\n',
    'paste-word-with-space': '# One\n\nSay hello and go.\n',
    'nbsp-survives': '# One\n\nMr. Smith came. Then left.\n',
    'nbsp-in-paste': '# One\n\nX.A B\n',
    # bug hunt 6
    'verse-of-tildes': '# One\n\n~~~ poem\nFirst line\n\\~~~\nLast line\n~~~\n\n# Two\n\nText\n',
    'table-cells-kept': '# One\n\n~~~ table\na_b | c_d\n~~~\n\nPara.!\n',
    'italic-then-bold': '# One\n\n_red_**blue**\n\nPara.!\n',
    'accented-note-labels': '# One\n\nSee both.[^é][^ñ]!\n\n[^é]: First.\n\n[^ñ]: Second.\n',
    'poem-title-quotes': '# One\n\n~~~ poem title="The "Blue" Hour"\nverse\n~~~\n',
    'rejected-paste-keeps-selection': '# One\n\n~~~ poem\na red kite\n~~~\n',
    'paste-lines-into-verse': '# One\n\n~~~ poem\nXFirst line\nSecond line\n\nThird line\n~~~\n',
    'note-in-statblock': '# One\n\n~~~ statblock\nHit Points: 12[^roll]\n~~~\n\n[^roll]: Roll again.\n',
    'attr-named-like-a-method': '# One\n\n~~~ quote hasOwnProperty="yes"\nWords.\n~~~\n',
    'replace-all-after-dotted-i': 'İYa',
    'enter-over-selected-verse-words': '# One\n\n~~~ poem\na\nkite\n~~~\n',
    'outline-jumps-in-rich': 'Two',
    # bug hunt round 5, section 22 (the Python side is test_gameblocks_bughunt.py)
    'bh22-unclosed-block': ('# One\n\n~~~ statblock\n## Ash Drake\nAC: 15\n~~~\n\n# Next Room\n\n'
                            'Prose here.\n\n~~~ sidebar title="Pacing" style="note"\nKeep it moving.\n'
                            '~~~\n\nAfter.\n'),
    'bh22-paste-fenced-statblock': ('# One\n\nBefore.\n\n~~~ statblock name="Ash Drake" cr="2"\n'
                                    'AC: 15\nHP: 30\n~~~\n'),
    'bh22-statblock-blank-line': ('# One\n\n~~~ statblock\n## Ash Drake\nSTR DEX CON INT WIS CHA\n\n'
                                  '14 8 15 3 8 5\n~~~\n'),
    'bh22-statblock-link': ('# One\n\n~~~ statblock\n## Ash Drake\n'
                            'Languages: Common, [Aquan](https://example.com/aquan)\n~~~\n'),
    'bh22-markdown-paste-midline': ('# One\n\nThe door opens.\n\n~~~ statblock\n{{monster,frame\n'
                                    '## Bog-Thrall\n**AC** :: 9\n}}\n~~~\n\n It is dark.\n\n# Two\n\n'
                                    'Text.\n'),
    'bh22-wrap-unterminated': ('{{monster,frame\n## Ash Drake\n**AC** :: 15\n\nSome prose between.\n\n'
                               '~~~ statblock\n{{monster,frame\n## Bog-Thrall\n**AC** :: 9\n}}\n~~~\n'),
    'bh22-wrap-legacy-blank': ('~~~ statblock\n___\n> ## Ash Drake\n> *Large dragon*\n> - **AC** 15\n'
                               '~~~\n\nAfter.\n'),
    'bh26-poem-hash-line': '# One\n\n~~~ poem\nA line\n\\# 7 on the door\nB line\n~~~\n\nAfter.\n',
    'bh26-blank-run': 'fast 50001',
    'bh29-nested-emphasis': 'before bold after | 3 em | 1 strong | # One\n\n*before **bold** after*\n',
    'bh31-byline-cleared-title': '# | Ana Vale\n\nText.\n',
    'bh31-title-pipe': 'Salt | Ash / Ana Vale / # Salt \\| Ash | Ana Vale\n\nText.\n',
    'bh33-title-end-pipe': 'Salt | / Ada Vale / # Salt \\| | Ada Vale\n\nText.\n',
    'bh33-unmatched-bracket': 'Salt [Draft / Ada Vale',
    'bh37-escaped-bracket': 'Draft [working / Ada \\]',
    'bh36-nested-in-link': '[*before **bold** after*](https://example.test) and *a* [*b **c** d*](#x)\n',
    'bh36-label-bracket': '[Map \\[draft\\]](https://example.test/map)\n / 1 Map [draft] https://example.test/map',
    'bh36-intraword-underscore': 'Use first_name and last_name, |i:this| one.',
    'bh38-paste-row': '# One\n\n~~~ table\nRegion | Count\nSouth | 4\nNorth | 12\n~~~\n',
    'bh38-list-markers': 'num li 4 / num li 4 / bullet -',
    'bh39-pageref-in-link': '# One\n\n[compare {page: appendix} here](#map) and [the {#vault} door](#map) now\n',
    'bh41-paste-cell-paras': '# One\n\n~~~ table\nRegion | Count\nSouth | 4\nNorth | 12 est.\n~~~\n',
    'bh43-accented-names': 'note=café anchor=étape link:#étape=c page=étape',
    # bug hunt round 10, section 44
    'bh44-pagehide-unedited': 0,
    'bh44-model': ['# One\n\nCite[^n].\n\n[^n]: Note body.\n\n\\# Body line.\n',
                   '# One\n\nTerm{index: Draft \\] copy} and [the {index: a \\] b} map](#m).\n',
                   '# One\n\nA \ue004 glyph[^n].\n\n[^n]: x\n',
                   '# Tools: A\\\\|B | Ada Vale\n\nText.\n',
                   '# One\n\n*first\u2028second*\n',
                   '~~~ poem title="Lines width\\="wide"" width="narrow"\nA\n~~~\n',
                   '{"title":"Lines width=\\"wide\\"","width":"narrow"}'],
    'bh44-statblock-link': '# One\n\n~~~ statblock\n# Imp\nLanguages: [Aquan \\]](https://example.test/aquan)\n~~~\n',
    # bug hunt round 11, section 45
    'bh45-paste-cell-br': '# One\n\n~~~ table\nRegion | Count\nSouth | 4\nNorth Harbor | East\n~~~\n',
    'bh45-model': ['~~~ poem title="Example width\\\\="wide""\nA\n~~~\n', 'true',
                   '# One\n\n~~~ statblock\n# Imp\nLanguages: [A\\\\\\]](https://example.test/a)\n~~~\n'],
    'bh44-paste-poem-mid': '# One\n\nBefore\n\n~~~ poem\nA verse\n~~~\n\nafter.\n',
    'bh44-copy-table': '# One\n\n~~~ table header="2" caption="Tide schedule"\nA | B\nC | D\nE | F\n~~~\n\nProse.x\n\n'
                       '~~~ table header="2" caption="Tide schedule"\nA | B\nC | D\nE | F\n~~~\n',
    'bh44-chapter-keeps-byline': '# Salt Road | Ada Vale\n#> A winter crossing.\n\nText.\n',
    'bh44-paste-rows': '# One\n\n~~~ table\nRegion | Count\nSouth | 4\nNorth | 12\nWest | 15\n~~~\n',
    'bh44-copy-pageref-link': '# One\n\n[compare {page: vault} here](#map)\n\nOther.[compare {page: vault} here](#map)\n',
    'bh44-outline-statblock-rule': 'Two',
    'bh33-span-sentinel': json.dumps('# One\n\na 0 b *c 0* **d**\n', ensure_ascii=False),
}


def main():
    browser = find_browser()
    if not browser:
        print('SKIP  no Chrome/Edge found (set TS_BROWSER to a Chromium browser)')
        print('\nALL PASS')
        return 0

    import app as A
    import manuscript
    from werkzeug.serving import make_server
    from flask import request

    tmp = tempfile.mkdtemp(prefix='ts-rich-')
    A.PROJECT_DIR = os.path.join(tmp, 'projects')
    A.PROJECT_MS_DIR = os.path.join(A.PROJECT_DIR, 'manuscripts')
    A.HISTORY_DIR = os.path.join(A.PROJECT_DIR, 'history')
    A.OUT_DIR = os.path.join(tmp, 'out')
    A.PROJECT_THUMB_DIR = os.path.join(A.OUT_DIR, '_project_thumbs')
    for d in (A.PROJECT_MS_DIR, A.HISTORY_DIR, A.PROJECT_THUMB_DIR):
        os.makedirs(d)
    with open(os.path.join(A.PROJECT_MS_DIR, 'w.md'), 'w', encoding='utf-8') as f:
        f.write('# One\n\nStart.\n')
    with open(os.path.join(A.PROJECT_DIR, 'w.json'), 'w', encoding='utf-8') as f:
        json.dump({'name': 'W', 'title': 'W', 'preset': 'classic-literary',
                   'manuscript_file': 'w.md', 'manuscript_type': 'markdown',
                   'format': 'pdf'}, f)

    corpus = {'features': FEATURES}
    # the game blocks' fixtures (#74): every stat block format and edge case
    ttrpg = [os.path.join(HERE, 'test_fixtures', 'ttrpg', n) for n in
             ('adventure.md', 'statblocks.md', 'statblock_formats.md', 'edge_cases.md',
              'reference.md')]
    for p in [os.path.join(HERE, 'sample', 'sample.md')] + ttrpg + sorted(
            glob.glob(os.path.join(HERE, 'projects', 'manuscripts', '*.md'))):
        with open(p, encoding='utf-8') as f:
            corpus[os.path.relpath(p, HERE).replace(os.sep, '/')] = f.read()
    with open(os.path.join(HERE, 'test_rich_editor.js'), encoding='utf-8') as f:
        script = f.read()
    harness = ('<!doctype html><meta charset="utf-8">'
               '<iframe id="f" src="/project/w/write" style="width:1100px;height:900px"></iframe>'
               '<script>var CORPUS = ' + json.dumps(corpus) + ';\n' + script + '</script>')
    result = {}

    @A.app.route('/_rich_harness')
    def _rich_harness():
        return harness

    @A.app.route('/_rich_result', methods=['POST'])
    def _rich_result():
        result.update(json.loads(request.get_data(as_text=True)))
        return 'ok'

    server = make_server('127.0.0.1', 0, A.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        subprocess.run([browser, '--headless=new', '--disable-gpu', '--no-first-run',
                        '--user-data-dir=' + os.path.join(tmp, 'browser'),
                        '--virtual-time-budget=60000', '--dump-dom',
                        f'http://127.0.0.1:{server.server_port}/_rich_harness'],
                       capture_output=True, timeout=300)
    finally:
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    if not result:
        check('the browser ran the harness', False, browser)
        return 1

    print('[corpus: a rich-mode round trip reads as the same book]')
    for name, md in corpus.items():
        after = result['roundtrip'].get(name)
        # the book itself: a block left open in the source comes back closed,
        # so only the source's `blocks_unclosed` note may differ
        same = after is not None and all(
            manuscript.parse_markdown(md, smartquotes=s)['chapters']
            == manuscript.parse_markdown(after, smartquotes=s)['chapters'] for s in (True, False))
        check(name, same)
    import statblock
    formats = corpus['test_fixtures/ttrpg/statblock_formats.md']
    check('the paste wraps unfenced Homebrewery blocks as statblock.py does',
          result.get('wrapped') == statblock.wrap_unfenced(formats)
          and result.get('wrapped') != formats)
    check('the marked non-breaking space survives',
          'Mr. Smith' in result['roundtrip'].get('features', ''))

    print('\n[scenarios]')
    got = result['scenarios']
    for name, want in EXPECT.items():
        have = got.get(name)
        check(name, have == want, f'\n         want {want!r}\n         got  {have!r}')
    extra = set(got) - set(EXPECT)
    check('every scenario has an expectation', not extra, sorted(extra))
    return 0 if not fails else 1


if __name__ == '__main__':
    code = main()
    print('\n' + ('ALL PASS' if not fails else 'FAILED: ' + ', '.join(fails)))
    sys.exit(code)
