"""Manuscript loading.

Canonical input is a light Markdown convention that writers can produce from any
tool. A .docx can be imported and converted to the same convention.

Conventions
-----------
  # Chapter Title        -> starts a new chapter (the title line is optional text)
  # Title | Author        -> chapter with an anthology byline under the title
  #> Tagline             -> an italic line under the chapter title (the line
                            right after "# Title"; anywhere else it is text)
  ##  Subhead            -> a centered subhead inside a chapter
  ### Section            -> a section heading (a room key: "### A3. Guard Room")
  #### Sub-section       -> a heading under a section
  * * *  /  ***  /  ---  -> a scene break (on its own line)
  blank line             -> paragraph separator
  *italic*  **bold**     -> inline emphasis
  ~~~                    -> plain document block (indented / ruled / boxed per preset)
  ~~~ type key="value"   -> typed epistolary block; supported types:
                            letter   from="…" to="…" date="…"
                            journal  date="…" author="…"
                            telegram to="…"
                            newspaper headline="…" date="…" source="…"
                            redacted classification="…"
  ~~~ readaloud title="…"  -> boxed text to read aloud at the table (prose)
  ~~~ sidebar title="…"    -> a titled callout box (prose); style="note" for a
                            labelled line with no box
  ~~~ statblock name="…" meta="…" cr="…" count="…"
                         -> a game stat block, one line per line, in any of the
                            formats statblock.py reads (5e, Homebrewery, the
                            2024 layout, an old-school stat line, plain fields)

Anything before the first "# " is treated as the opening of an untitled first
chapter, so a plain manuscript with no headings still works.
"""

import contextvars
import copy
import os
import re
import html
import unicodedata

import statblock


def _mark_class():
    """Every combining mark (Mn, Mc, Me) as the body of a regex character
    class. Python's `\\w` takes letters and digits but not the marks that go
    with them, so a label written `cafe` + U+0301, or a Hindi word with a
    vowel sign, stopped matching halfway through."""
    cat, out, start = unicodedata.category, [], None
    for c in range(0x300, 0x20000):
        if cat(chr(c))[0] == 'M':
            if start is None:
                start = c
        elif start is not None:
            out.append((start, c - 1))
            start = None
    out.append((0xE0100, 0xE01EF))          # variation selectors supplement
    return ''.join(chr(a) if a == b else f'{chr(a)}-{chr(b)}' for a, b in out)


# What a note label, an anchor's name or a `#target` is spelt with: letters and
# digits of any script with their marks, `_` and `-`. A name opens with a
# letter or digit of any script (`{#étape}` was refused for its first letter
# while `{#etapé}` passed). NAME_CH is a class *body*, for use inside [...].
MARKS = _mark_class()
NAME_CH = r'\w\-' + MARKS
NAME = '[' + NAME_CH + ']'
NAME_START = r'[^\W_]'


def upper_for(text, lang):
    """`text` in capitals as the book's language writes them. `str.upper`
    knows no language: Turkish and Azeri `i` is capital `İ` (`izmir` printed
    `IZMIR`, another word), and Greek capitals are set without the tonos
    (bug hunt 43.3)."""
    p = (lang or '').split('-')[0].lower()
    if p in ('tr', 'az'):
        text = text.replace('i', 'İ')
    if p != 'el':
        return text.upper()
    # The disjunctive `ή` ("or") keeps its accent as `Ή`: without it, it
    # reads as the article `η` (bug hunt 45.7, W3C grek-gap).
    parts = _GREEK_OR.split(unicodedata.normalize('NFC', text))
    return 'Ή'.join(_greek_caps(s) for s in parts)


# A standalone `ή`, precomposed (U+03AE or the oxia U+1F75) after NFC, or
# already a capital `Ή` (U+0389, U+1FCB): it lost its accent too (49.9).
_GREEK_OR = re.compile('(?<![\\ẁ-ͯ])[ήήΉΉ](?![\\ẁ-ͯ])')


def _greek_caps(text):
    out = unicodedata.normalize('NFD', text.upper())
    return unicodedata.normalize('NFC', out.replace('́', ''))


def nfc_name(name):
    """A name as it is compared: NFC, so `é` typed precomposed and `e` +
    U+0301 are one label, one anchor, one slug."""
    return unicodedata.normalize('NFC', name)


# Fenced blocks whose content is line-oriented: every source line is its own item
# (a list), its own line (an alignment block) or its own row (a table), instead of
# being wrapped into a paragraph. Poems are line-oriented too but keep stanzas, so
# they're handled separately. doc_model.py and static/doc_model.js mirror this set.
# A stat block is line-oriented too: its source is kept exactly as written, and
# statblock.py reads the lines into fields, scores and sections.
LINE_BLOCKS = ('list', 'center', 'centre', 'right', 'left', 'table', 'statblock')

# A table row's cells are split on `|` at parse time — *before* inline markup is
# applied — and each cell is inlined on its own, then rejoined with this marker.
# Splitting the finished markup instead would break a link whose URL contains a
# pipe, and would make the renderers re-implement the emphasis rules. The marker
# never reaches ReportLab or the XHTML: both builders split it back out first.
# There is deliberately no escape for a literal `|` inside a cell — see the
# ROADMAP note; a context-free escape can't express it without teaching the
# round-trip model about cells.
CELL_SEP = '<cell/>'

SCENE_BREAK_RE = re.compile(r'^\s*(\*\s*\*\s*\*|\*{3,}|-{3,}|#{3,})\s*$')
CHAPTER_RE     = re.compile(r'^#\s+(.*)$')

# `#* Prologue` — a chapter that takes no number and doesn't advance the count,
# so the chapter after it is still Chapter One. That's what a prologue, epilogue
# or interlude actually is: body text, not a matter page. `#` requires a space
# after it, so `#*` was previously an ordinary paragraph — nothing existing
# changes meaning.
UNNUMBERED_RE  = re.compile(r'^#\*\s+(.*)$')

# Anthology byline: "# Piece Title | Author Name" attaches a per-chapter byline
# (rendered under the title). The " | " separator is the KDP "Title | Subtitle"
# idiom; a title that genuinely contains " | " is vanishingly rare. Only the
# first separator splits, so any remainder stays with the byline (round-trip
# stable). No byline => the chapter behaves exactly as before.
BYLINE_SEP     = ' | '
SUBHEAD_RE     = re.compile(r'^##\s+(.*)$')
# `###` and `####` (#74 Phase 2): the section and sub-section of a reference
# book. Before them these lines printed literally; a bare `###` is still a scene
# break, which is matched first. Inside a fence they are never read (Homebrewery's
# `### Actions` is a stat block's own section line).
SECTION_RE     = re.compile(r'^###\s+(.*)$')
SUBSECTION_RE  = re.compile(r'^####\s+(.*)$')
# The block kinds of the three heading levels inside a chapter, `##` first. A
# heading's level is its position here plus two.
HEADING_KINDS  = ('subhead', 'section', 'subsection')
# `#> The bells still ring below the water.` — the italic tagline under a chapter
# title. Only the line right after `# Title` (blank lines between allowed) is a
# tagline; anywhere else the line is ordinary text.
TAGLINE_RE     = re.compile(r'^#>\s+(.*)$')
DOCBLOCK_RE    = re.compile(r'^\s*~~~(.*)')
PART_RE        = re.compile(r'^\s*===\s*(.*)')
# Straight or curly quotes: a value pasted from a word processor arrives as
# `src=“map.png”`, and reading only straight ones dropped it without a word.
# The round trip writes straight quotes back.
# A value may itself hold quotes — a poem titled `The "Blue" Hour` — so it ends
# at the quote that is followed by the next `key="` or the end of the line. A
# header that doesn't read that way (stray words after a value) falls back to
# ending each value at its first quote, as before.
# A key starts a word (`(?<!\w)`): tried from inside a long bare token, the
# word match ran to its end from every letter, quadratic in its length.
_ATTR_RE       = re.compile(
    r'(?<!\w)(\w+)=["“”]((?:(?!\s\w+=["“”]).)*?)["“”](?=\s+\w+=["“”]|\s*$)'
    r'|(?<!\w)(\w+)=["“”]([^"“”]*)["“”]')


def parse_attrs(text):
    """`key="value" …` -> {key: value}, in the order written. A value's own
    ` word\\="` (see attr_value_md) reads back as ` word="`."""
    return {(m.group(1) or m.group(3)):
            _ATTR_EQ_ESC.sub(r'\1\2=', m.group(2) if m.group(1) else m.group(4))
            for m in _ATTR_RE.finditer(text)}


_ATTR_EQ = re.compile(r'(\s\w+)(\\*)=(?=["“”])')
_ATTR_EQ_ESC = re.compile(r'(\s\w+)\\(\\*)=(?=["“”])')


def attr_value_md(value):
    """A value as written between an attribute's quotes. A ` word="` in it
    would read as the next attribute starting (a poem titled
    `Lines width="wide"` came back `Lines width=`, bug hunt 44.7), so its `=`
    is written `\\=`. Backslashes already before that `=` gain one more, so
    ` word\\="` written literally comes back as itself rather than as
    ` word="` (bug hunt 45.5): reading takes exactly one away."""
    return _ATTR_EQ.sub(r'\1\2\\=', str(value))


# Backslash escapes for literal emphasis / marker characters. A writer (or the
# structured editor via doc_model) can type a literal '*' or '_' as \* or \_, a
# literal backslash as \\, or start a paragraph line with a block marker via
# \# / \~~~ / \=== . Escaped emphasis chars are parked on private-use codepoints
# across the emphasis substitutions, then restored to literals. This is inert on
# existing manuscripts, which contain no backslashes.
_BSL        = chr(92)
_PARK_STAR  = chr(0xE000)
_PARK_UNDER = chr(0xE001)
_PARK_BSL   = chr(0xE002)
_PARK_BRK   = chr(0xE003)
_PARK_BRACE = chr(0xE005)      # 0xE004 is doc_model's stand-in for a note
_PARK_RBRK  = chr(0xE009)      # 0xE006-8 are doc_model's other stand-ins


def _park_escapes(text):
    text = text.replace(_BSL + _BSL, _PARK_BSL)      # \\  -> literal backslash
    text = text.replace(_BSL + '*', _PARK_STAR)      # \*  -> literal *
    text = text.replace(_BSL + '_', _PARK_UNDER)     # \_  -> literal _
    text = text.replace(_BSL + '[', _PARK_BRK)       # \[  -> literal [
    text = text.replace(_BSL + '{', _PARK_BRACE)     # \{  -> literal {
    text = text.replace(_BSL + ']', _PARK_RBRK)      # \]  -> literal ] (in a link's words)
    return text


def _restore_escapes(text):
    return (text.replace(_PARK_STAR, '*')
                .replace(_PARK_UNDER, '_')
                .replace(_PARK_BRK, '[')
                .replace(_PARK_BRACE, '{')
                .replace(_PARK_RBRK, ']')
                .replace(_PARK_BSL, _BSL))


def link_sub(repl, text):
    """`LINK_RE.sub(repl, text)` on raw Markdown, skipping escaped brackets:
    `\\[Draft](#gone)` is text, and a pass that unlinked it left `\\Draft`
    (bug hunt 36.3). The escapes are parked across the match and put back
    as typed, so the text is still Markdown afterwards."""
    if _BSL not in text:
        return LINK_RE.sub(repl, text)
    done = LINK_RE.sub(repl, _park_escapes(text))
    for park, ch in ((_PARK_STAR, '*'), (_PARK_UNDER, '_'), (_PARK_BRK, '['),
                     (_PARK_BRACE, '{'), (_PARK_RBRK, ']'), (_PARK_BSL, _BSL)):
        done = done.replace(park, _BSL + ch)
    return done


# A link is `[text](target)`. The target is deliberately restricted to things that
# are unambiguously links — a web address, an email, or an in-book `#anchor`. That
# keeps ordinary prose like "[sic](ibid)" from silently becoming a link, which a
# permissive rule would do to manuscripts that predate this feature.
LINK_TARGET = r'(?:https?://[^\s)]+|mailto:[^\s)]+|#' + NAME_START + NAME + '*)'
LINK_RE = re.compile(r'\[([^\[\]]+)\]\((' + LINK_TARGET + r')\)')

# Endnotes. A reference `[^label]` sits in the sentence; its text is a paragraph
# `[^label]: …` anywhere in the same chapter. The label is the author's handle for
# the note — the *number* is assigned per chapter at parse time, so the PDF and the
# EPUB can never disagree about it.
NOTE_REF_RE = re.compile(r'\[\^(' + NAME + r'+)\]')
NOTE_DEF_RE = re.compile(r'^\s*\[\^(' + NAME + r'+)\]:\s*(.*)$')
_NOTE_TAG_RE = re.compile(r'<note n="(\d+)" id="(' + NAME + '+)"/>')

# Index markers (#74 Phase 5). `{index: Owlbear}` sits in the sentence and
# prints nothing; `{index: Monsters > Owlbear}` files the entry under a main
# one. Parsed text carries it as the neutral `<index item="…"/>`, which each
# builder turns into its own anchor, exactly as it does a note's marker.
# A term holds no bracket (so never a note or a link) and no brace.
INDEX_RE = re.compile(
    r'\{index:[ \t]*([^{}\[\]\x00-\x08]*[^{}\[\]\s\x00-\x08])[ \t]*\}')
INDEX_TAG_RE = re.compile(r'<index item="([^"]*)"/>')


def index_path(item):
    """An index marker's words as (main, sub, …): split on `>`, each part
    trimmed, empty parts dropped. `item` is the tag's attribute, still escaped."""
    words = html.unescape(item)
    return tuple(' '.join(p.split()) for p in words.split('>') if p.strip())


def strip_index(text):
    """Markup with its index markers, anchors and page references taken out,
    for text set where none of them can point (a front-matter page, a title,
    a note's text)."""
    if '<index ' in text:
        text = INDEX_TAG_RE.sub('', text)
    if '<anchor ' in text:
        text = ANCHOR_TAG_RE.sub('', text)
    if '<pageref ' in text:
        text = PAGEREF_TAG_RE.sub('', text)
    return text


# Page references (#74 Phase 5b). `{#a3}` names the spot it sits in and prints
# nothing; `{page: a3}` prints the page that spot is on. Parsed text carries
# them as the neutral `<anchor name="…"/>` and `<pageref to="…"/>`, which each
# builder turns into its own markup. A name is spelt as a link's `#target` is.
ANCHOR_RE = re.compile(r'\{#(' + NAME_START + NAME + r'*)\}')
PAGE_RE = re.compile(r'\{page:[ \t]*#?(' + NAME_START + NAME + r'*)[ \t]*\}')
ANCHOR_TAG_RE = re.compile(r'<anchor name="(' + NAME + '+)"/>')
PAGEREF_TAG_RE = re.compile(r'<pageref to="(' + NAME + '+)"/>')
# markers a designed page's alt text can't carry: nothing of it is printed
_PAGE_ALT_DROP_RE = re.compile(r'<anchor name="' + NAME + r'+"/>|<index item="[^"]*"/>'
                               r'|<note id="' + NAME + '+"/>')
_TAGS_RE = re.compile(r'<[^>]+>')
_NOTEREF_SUP_RE = re.compile(r'<sup class="noteref"[^>]*>.*?</sup>', re.S)


def _is_block_line(line):
    """True if a line would be parsed as a structural block (not a paragraph)."""
    return bool(
        SCENE_BREAK_RE.match(line) or CHAPTER_RE.match(line)
        or UNNUMBERED_RE.match(line)
        or SUBHEAD_RE.match(line) or SECTION_RE.match(line)
        or SUBSECTION_RE.match(line) or TAGLINE_RE.match(line)
        or DOCBLOCK_RE.match(line)
        or PART_RE.match(line)
    )


def heading_match(line):
    """(kind, text) for a `##`, `###` or `####` heading line, else None."""
    for kind, rx in zip(HEADING_KINDS, (SUBHEAD_RE, SECTION_RE, SUBSECTION_RE)):
        m = rx.match(line)
        if m:
            return kind, m.group(1).strip()
    return None


# an apostrophe that starts a word: the common elisions, a decade and a
# shortened year (`Class of '97`, bug hunt 36.13)
_ELISION_RE = re.compile(
    r"(?<![\w’])'(?=(?:tis|twas|twere|twill|twould|em|cause|cos|til|bout|round|cept"
    r"|n'|n\b|ere|neath|gainst|nother|scuse)\b|\d\ds?\b)",
    re.IGNORECASE)


def _smarten(text):
    """Convert ASCII punctuation to typographic equivalents.

    Applied before html.escape so we work on plain characters only.
    """
    # em dashes — must do --- before -- to avoid double-converting
    text = text.replace('---', '—')
    text = text.replace('--',  '—')
    # ellipsis
    text = re.sub(r'\.{3,}', '…', text)
    # double quotes
    # opening: preceded by start-of-string, whitespace, open bracket, a dash
    # (em or en: `stopped –"Wait."`), or the emphasis marker the quotation
    # opens inside (`*"wait"*`, which this runs before) - a marker that itself
    # opens, after one of those: one closing a word (`*fox*'s`, `*no*"`) is
    # followed by an apostrophe or a closing quote
    # (or a single quote opening round it: `'"Hush," she said'`)
    text = re.sub(r"((?:^|[\s(\[{—–‘]|(?:^|[\s(\[{—–])')[*_]*)\"", r'\1“', text,
                  flags=re.MULTILINE)
    text = text.replace('"', '”')                         # remaining → closing
    # single quotes / apostrophes
    text = re.sub(r"(\w)'(\w)", r'\1’\2', text)          # contractions first
    # a word's lost opening letters are an apostrophe, not a quotation
    # (`'Tis`, `'twas`, `rock 'n' roll`, `the '90s`)
    text = _ELISION_RE.sub('’', text)
    # a single quote opens after the same, or straight after an opening double
    # quote (`"'Wait,' she said."`, bug hunt 36.13)
    text = re.sub(r"((?:^|[\s(\[{—–“])[*_]*)'", r'\1‘', text, flags=re.MULTILINE)
    text = text.replace("'", '’')                         # remaining → closing/apostrophe
    # collapse multiple spaces
    text = re.sub(r'  +', ' ', text)
    return text


# The emphasis tags already emitted; a later pass must stay inside them.
_EMPH_TAG_RE = re.compile(r'</?[bi]>')


# Control characters a text file can carry but no book can print: XML 1.0
# forbids them, so one in a chapter made its EPUB page unreadable, and the
# inline pass below uses some of them as its own markers. A form feed (a text
# export's page break) or vertical tab is read as a line break; the rest are
# dropped. Tabs and newlines stay.
_CONTROL_RE = re.compile('[\x00-\x08\x0e-\x1f\x7f]')

_LINK_MARK_RE = re.compile(r'\x00\d+\x00|\x01')


def _whole_links(span):
    """True if every link a span touches starts and ends inside it."""
    depth = 0
    for m in _LINK_MARK_RE.finditer(span):
        depth += -1 if m.group(0) == '\x01' else 1
        if depth < 0:
            return False
    return depth == 0


def _emph_span(tag):
    """A replacement wrapping a match's span in `tag` - unless the span starts
    or ends partway through a link, as `*[Guide*](url)` would: wrapped, it came
    out `<i><a>Guide</i></a>`, crossed tags no XHTML reader accepts. Left
    alone, the asterisks print as typed. `tag` 'b+i' nests both (bold-italic,
    which crossed a link the same way until bug hunt 37.3)."""
    tags = tag.split('+')
    o = ''.join(f'<{t}>' for t in tags)
    c = ''.join(f'</{t}>' for t in reversed(tags))

    def repl(m):
        if not _whole_links(m.group(1)):
            return m.group(0)
        return f'{o}{m.group(1)}{c}'
    return repl


_GROUP_RE = re.compile('\x14(\\d+)\x15')


# Underscore emphasis opens and closes only at a word's edge, as in CommonMark:
# `first_name and last_name` stays as typed instead of italicising `name and
# last` (bug hunt 36.5). Asterisks still work mid-word (`re*arrange*ment`).
# Shared with doc_model.py and epub.py; doc_model.js spells it with \p{L}\p{N}.
_U_OPEN, _U_CLOSE = r'(?<![^\W_])', r'(?![^\W_])'
ITALIC_UNDER = _U_OPEN + r'_(?!\s)(.+?)(?<!\s)_' + _U_CLOSE
BOLDITAL_UNDER = _U_OPEN + r'___(?!\s)(.+?)(?<!\s)___' + _U_CLOSE
BOLDITAL_EITHER = r'\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*|' + BOLDITAL_UNDER


# An emphasis marker that no closing marker follows made its pattern scan to
# the end of the line from every opener: a paragraph of `*word *word ...` took
# seconds per 10,000 words. A match can only end at a closing marker, so
# nothing after the line's last one can match, and the search stops there
# (`endpos`: a lookahead at the cut sees the end, which passes as the real next
# character does). Keyed by pattern; each entry is (closer, its length).
_CLOSERS = {
    r'\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*': (re.compile(r'(?<=\S)(?=\*\*\*)'), 3),
    # a closer is only one an underscore span can end at (`(?![^\W_])`):
    # the search stops at it, and the lookahead there sees the end of text
    BOLDITAL_UNDER: (re.compile(r'(?<=\S)(?=___' + _U_CLOSE + ')'), 3),
    BOLDITAL_EITHER:
        (re.compile(r'(?<=\S)(?=\*\*\*|___' + _U_CLOSE + ')'), 3),
    r'(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)': (re.compile(r'(?<=\S)\*(?!\*)'), 1),
    ITALIC_UNDER: (re.compile(r'(?<=\S)_' + _U_CLOSE), 1),
}


def emph_finditer(rx, s):
    """`rx.finditer(s)`, the same matches, without the scan past the last
    closing marker of each line (patterns in `_CLOSERS`; others as they are)."""
    closer = _CLOSERS.get(rx.pattern)
    if closer is None:
        yield from rx.finditer(s)
        return
    crx, n = closer
    start = 0
    while True:
        nl = s.find('\n', start)
        end = len(s) if nl < 0 else nl
        last = -1
        for c in crx.finditer(s, start, end):
            last = c.start()
        if last >= 0:
            yield from rx.finditer(s, start, last + n)
        if nl < 0:
            return
        start = nl + 1


def _esub(pattern, repl, s):
    """`re.sub(pattern, repl, s)` by way of `emph_finditer`."""
    out, pos = [], 0
    for m in emph_finditer(re.compile(pattern), s):
        out.append(s[pos:m.start()])
        out.append(repl(m) if callable(repl) else m.expand(repl))
        pos = m.end()
    if not pos:
        return s
    out.append(s[pos:])
    return ''.join(out)


def _sub_level(pattern, repl, pieces):
    """`pieces` (text, and (open, inner, close) tagged spans) with the
    substitution made over them: a tagged span is one opaque stand-in, so a
    match may hold it whole but never start or end inside it."""
    groups = []
    flat = []
    for p in pieces:
        if isinstance(p, tuple):
            groups.append(''.join(p))
            flat.append(f'\x14{len(groups) - 1}\x15')
        else:
            flat.append(p)
    done = _esub(pattern, repl, ''.join(flat))
    return _GROUP_RE.sub(lambda m: groups[int(m.group(1))], done)


def _sub_between_tags(pattern, repl, text):
    """Apply an emphasis substitution at every level of the <b>/<i> tags,
    never across one: inside each tagged span, and around it, where a span
    may hold a whole tagged span. Run only on the stretches between tags,
    `**The ___Moon___ Gate**` printed its asterisks: the bold could not take
    in the bold-italic already made inside it."""
    stack, opens, pos = [[]], [], 0
    for m in _EMPH_TAG_RE.finditer(text):
        stack[-1].append(text[pos:m.start()])
        pos = m.end()
        tag = m.group(0)
        if tag[1] != '/':
            opens.append(tag)
            stack.append([])
        elif opens and opens[-1] == tag.replace('/', ''):
            inner = _sub_level(pattern, repl, stack.pop())
            stack[-1].append((opens.pop(), inner, tag))
        else:
            opens = None            # not nested as passes make them: old way
            break
    if opens is None or opens:
        out, pos = [], 0
        for m in _EMPH_TAG_RE.finditer(text):
            out.append(_esub(pattern, repl, text[pos:m.start()]))
            out.append(m.group(0))
            pos = m.end()
        out.append(_esub(pattern, repl, text[pos:]))
        return ''.join(out)
    stack[-1].append(text[pos:])
    return _sub_level(pattern, repl, stack[0])


def _inline(text, smartquotes=True):
    """Escape XML, then re-introduce ReportLab markup for *italic* / **bold**.

    Backslash-escaped emphasis chars (\\* \\_ \\\\) are parked before the emphasis
    substitutions and restored as literals afterwards, so a deliberately typed
    asterisk or underscore renders literally instead of triggering markup.
    """
    text = _park_escapes(text)
    if smartquotes:
        # a link's address is not prose: smart punctuation turned the `--` in
        # `https://example.test/tide--ash` into a dash and the `...` of a
        # query into an ellipsis, and the link went somewhere else. Only its
        # words are smartened.
        held = []

        def _hold(m):
            held.append((_smarten(m.group(1)), m.group(2)))
            return f'\x12{len(held) - 1}\x13'

        text = _smarten(LINK_RE.sub(_hold, text))
        text = html.escape(text, quote=False)
        if held:
            text = re.sub(r'\x12(\d+)\x13',
                          lambda m: '[{}]({})'.format(
                              *(html.escape(x, quote=False) for x in held[int(m.group(1))])),
                          text)
    else:
        text = html.escape(text, quote=False)

    # Pull link targets out before the emphasis passes: a URL may contain
    # underscores or asterisks, which would otherwise be read as markup.
    targets = []

    def _stash(m):
        t = m.group(2)
        targets.append(nfc_name(t) if t[:1] == "#" else t)
        return f'\x00{len(targets) - 1}\x00{m.group(1)}\x01'

    text = LINK_RE.sub(_stash, text)

    # Endnote references become a neutral marker; the number is filled in by
    # _number_notes once the whole chapter is known, and each builder decides
    # how to draw it. Parked like the link targets until emphasis is done: a
    # label may contain `_`, and `<note id="my_note"/>` left in place would have
    # its underscore paired with the next one in the line by the italic pass.
    labels = []

    def _stash_note(m):
        labels.append(nfc_name(m.group(1)))
        return f'\x02{len(labels) - 1}\x03'

    text = NOTE_REF_RE.sub(_stash_note, text)

    # Index markers are parked the same way: a term may hold `*` or `_`.
    terms = []

    def _stash_index(m):
        terms.append(m.group(1))
        return f'\x04{len(terms) - 1}\x05'

    text = INDEX_RE.sub(_stash_index, text)

    # Anchors and page references likewise: a name may hold `_`.
    names = []

    def _stash_anchor(m):
        names.append(nfc_name(m.group(1)))
        return f'\x06{len(names) - 1}\x07'

    def _stash_page(m):
        names.append(nfc_name(m.group(1)))
        return f'\x10{len(names) - 1}\x11'

    text = ANCHOR_RE.sub(_stash_anchor, text)
    text = PAGE_RE.sub(_stash_page, text)

    # Bold-italic first, and as one span. Left to the ** and * passes below it
    # comes out cross-nested (`<b><i>x</b></i>`), which is not well-formed: it
    # aborts the whole PDF build in ReportLab's parser, and makes the EPUB's
    # XHTML invalid. Matching the triple marker up front keeps the tags nested.
    text = _esub(r'\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*', _emph_span('b+i'), text)
    # the later passes stay between the tags the earlier ones made: a `**`
    # inside a bold-italic span pairing with one after it (`***bold **a*** b**`)
    # crossed the tags again, which no XHTML parser (or ReportLab) accepts
    text = _sub_between_tags(BOLDITAL_UNDER, _emph_span('b+i'), text)
    text = _sub_between_tags(r'\*\*(.+?)\*\*', _emph_span('b'), text)
    # The italic passes run on text that already carries <b>…</b>, and an
    # unpaired asterisk earlier in the line would otherwise pair with one inside
    # a bold span — `a*b **a *b* c**` giving `a<i>b <b>a *b</i> c</b>`. Emphasis
    # is applied between the emphasis tags, never across them, so a span cannot
    # straddle a boundary. Note and link markers are left inside the segments, so
    # italics containing a note still work.
    text = _sub_between_tags(r'(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)', _emph_span('i'), text)
    text = _sub_between_tags(ITALIC_UNDER, _emph_span('i'), text)

    if targets:
        # the link text keeps whatever emphasis it was given
        text = re.sub(
            r'\x00(\d+)\x00(.*?)\x01',
            # (the address was escaped with the line: escaped again, an `&` in
            # a query string came out `&amp;` in the link itself)
            lambda m: f'<a href="{html.escape(html.unescape(targets[int(m.group(1))]), quote=True)}">'
                      f'{m.group(2)}</a>',
            text, flags=re.S)
    if labels:
        text = re.sub(r'\x02(\d+)\x03',
                      lambda m: f'<note id="{labels[int(m.group(1))]}"/>', text)
    if terms:
        # escaped with the rest of the line already; only the quote is left
        text = re.sub(r'\x04(\d+)\x05',
                      lambda m: '<index item="{}"/>'.format(
                          terms[int(m.group(1))].replace('"', '&quot;')), text)
    if names:
        text = re.sub(r'\x06(\d+)\x07',
                      lambda m: f'<anchor name="{names[int(m.group(1))]}"/>', text)
        text = re.sub(r'\x10(\d+)\x11',
                      lambda m: f'<pageref to="{names[int(m.group(1))]}"/>', text)
    return _restore_escapes(text)


def _walk_block_texts(blocks):
    """Yield (setter, text) for every markup-bearing string in a chapter's blocks.

    Blocks are tuples, so a rewrite has to rebuild the list — the setter hides
    that from callers.
    """
    for i, block in enumerate(blocks):
        kind = block[0]
        if kind == 'para' or kind in HEADING_KINDS:
            def _set(new, i=i, block=block):
                blocks[i] = (block[0], new)
            yield _set, block[1]
        elif kind == 'doc_block':
            meta = block[2] if len(block) > 2 else {}
            if meta.get('_type') == 'statblock' and meta.get('_statblock'):
                # the builders print the model, not the paragraphs (those are
                # a plain-text copy for the checker), so only the model is
                # rewritten: a note's anchor must land where it is printed
                for path in _statblock_paths(meta['_statblock']):
                    # the attrs dict is shared by every copy of the chapter
                    # (map_block_texts copies only the list), so a change
                    # rebuilds the model rather than editing it in place
                    def _set(new, i=i, path=path):
                        cur = blocks[i]
                        attrs = dict(cur[2])
                        attrs['_statblock'] = _model_set(attrs['_statblock'], path, new)
                        blocks[i] = cur[:2] + (attrs,) + tuple(cur[3:])
                    yield _set, _model_get(blocks[i][2]['_statblock'], path)
                continue
            if meta.get('_caption'):
                # a table's caption, above its rows: read first (39.3). As
                # for a stat block, the shared attrs dict is never edited.
                def _set(new, i=i):
                    cur = blocks[i]
                    blocks[i] = cur[:2] + (dict(cur[2], _caption=new),) + tuple(cur[3:])
                yield _set, meta['_caption']
            for j in range(len(block[1])):
                # Read the block back out of `blocks` rather than closing over the
                # one captured at the start: a doc_block with two lines to rewrite
                # would otherwise have each setter rebuild from the original, so
                # every change but the last was silently dropped.
                def _set(new, i=i, j=j):
                    cur = blocks[i]
                    inner = list(cur[1])
                    inner[j] = (inner[j][0], new)
                    blocks[i] = (cur[0], inner) + tuple(cur[2:])
                yield _set, blocks[i][1][j][1]


def _statblock_paths(model):
    """Where the markup strings sit in a read stat block (notes may be in any)."""
    for i, _ in enumerate(model.get('fields', [])):
        yield ('fields', i, 'label')
        yield ('fields', i, 'value')
    for i, sec in enumerate(model.get('sections', [])):
        yield ('sections', i, 'name')
        for j, _ in enumerate(sec['entries']):
            yield ('sections', i, 'entries', j, 'name')
            yield ('sections', i, 'entries', j, 'text')


def _model_get(model, path):
    node = model
    for key in path:
        node = node[key]
    return node


def _model_set(model, path, value):
    new = copy.deepcopy(model)
    node = new
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return new


def _plain_attr(text, smartquotes=True):
    """A name or a title given as an attribute: escaped, never read as markup
    (`meta="Small *humanoid*"` prints its asterisks)."""
    text = (text or '').strip()
    if smartquotes:
        text = _smarten(text)
    return html.escape(text, quote=False)


def _inline_statblock(model, smartquotes=True):
    """Inline every string of a read stat block, the way a table inlines each
    cell after splitting it. Labels, names and values may carry emphasis and
    links; scores are numbers and are only escaped."""
    def il(t):
        return _inline(t, smartquotes) if t else ''

    def entry_text(t):
        # `\---` came through as a literal line: keep its hyphens hyphens
        if t.startswith('---'):
            lead = len(t) - len(t.lstrip('-'))
            return '-' * lead + il(t[lead:])
        return il(t)

    out = {
        'name': _plain_attr(model['name'], smartquotes),
        'meta': _plain_attr(model['meta'], smartquotes),
        'fields': [{'label': il(f['label']), 'value': il(f['value'])}
                   for f in model['fields']],
        'scores': [{k: html.escape(v, quote=False) for k, v in c.items()}
                   for c in model['scores']],
        'auto': model['auto'],
        'scores_at': model.get('scores_at', 0),
        'sections': [{'name': il(s['name']),
                      'entries': [{'name': il(e['name']), 'text': entry_text(e['text'])}
                                  for e in s['entries']]}
                     for s in model['sections']],
    }
    return out


def _statblock_children(model):
    """The block's paragraphs, for every reader that only knows paragraphs (the
    continuity checker, word counts): each field's value and each entry."""
    out = []
    for f in model['fields']:
        if f['value']:
            out.append(('para', f['value']))
    for s in model['sections']:
        for e in s['entries']:
            text = ' '.join(t for t in (e['name'], e['text']) if t)
            if text:
                out.append(('para', text))
    return out


def page_map_key(chapters):
    """A fingerprint of a manuscript's chapters: what a PDF's page map (its
    `print_pages`) was set from. An ebook lists the print pages only when its
    own chapters give the same key; checked by shape alone, another book's map
    with as many chapters and blocks was taken as this one's (bug hunt 29.8)."""
    import hashlib
    h = hashlib.sha256()
    for ch in chapters or ():
        h.update(repr((ch.get('title'), ch.get('part'),
                       [tuple(b[:2]) for b in ch.get('blocks') or ()])).encode('utf-8', 'replace'))
        h.update(b'\x00')
    return h.hexdigest()[:32]


def map_block_texts(chapters, fn):
    """Return a copy of `chapters` with every markup string passed through `fn`.

    Used by both builders to turn the neutral `<note …/>` marker into their own
    superscript. Returns a copy rather than editing in place: app.py parses once
    and hands the same structure to the PDF *and* the EPUB build.
    """
    out = []
    for ch in chapters:
        new = dict(ch)
        new['blocks'] = list(ch.get('blocks', []))
        for setter, text in _walk_block_texts(new['blocks']):
            new_text = fn(text, ch)
            if new_text != text:
                setter(new_text)
        out.append(new)
    return out


def _number_notes(chapter):
    """Assign endnote numbers in reading order and attach `chapter['notes']`.

    Numbers restart per chapter — the book convention, and what the Endnotes page
    groups by. Both builders read the number straight out of the marker, so they
    cannot drift apart. A reference with no `[^label]: …` still gets a number and
    a visible placeholder: a silently vanishing note is worse than an obvious one.
    """
    defs = chapter.pop('note_defs', {}) or {}
    seen, notes = {}, []
    # what preflight names (39.1, 39.13): a label defined twice, one cited but
    # never defined (a typo prints "[no note text]"), one defined but never
    # cited (it prints as a numbered note nothing points at)
    issues = {'duplicate': list(dict.fromkeys(chapter.pop('note_dups', []))),
              'undefined': [], 'unused': []}

    def renumber(text):
        def sub(m):
            label = m.group(1)
            if label not in seen:
                if label not in defs:
                    issues['undefined'].append(label)
                seen[label] = len(seen) + 1
                notes.append({'n': seen[label], 'label': label,
                              'text': defs.get(label, '')})
            return f'<note n="{seen[label]}" id="{label}"/>'
        return re.sub(r'<note id="(' + NAME + '+)"/>', sub, text)

    for setter, text in _walk_block_texts(chapter.get('blocks', [])):
        if '<note id=' in text:
            setter(renumber(text))

    # A note may cite another ("See also [^b]."), so the notes' own text is
    # renumbered too — in number order, which numbers a note cited only from
    # inside another one straight after the notes the body cites. Skipping this
    # left an un-numbered marker that neither builder draws, so the reference
    # vanished from the printed note without a word.
    # A definition nobody referenced is still the author's writing — keep it,
    # numbered after the referenced ones, rather than dropping it.
    done = 0
    while True:
        while done < len(notes):
            if '<note id=' in notes[done]['text']:
                notes[done]['text'] = renumber(notes[done]['text'])
            done += 1
        orphan = next((label for label in defs if label not in seen), None)
        if orphan is None:
            break
        seen[orphan] = len(seen) + 1
        issues['unused'].append(orphan)
        notes.append({'n': seen[orphan], 'label': orphan, 'text': defs[orphan]})

    if notes:
        chapter['notes'] = notes
    return issues


def _byline_split_at(title_line):
    """Where the byline separator sits in a heading body, or -1.

    The first ` | ` that is not escaped (`\\|`, a title with a literal pipe)
    and not inside a link label's brackets. A body that starts with `| ` is a
    byline with no title (0): the separator's leading space went with the
    heading's own. Mirrored by doc_model.js's bylineSplitAt."""
    if title_line.startswith('| '):
        return 0
    depth = 0
    for i, c in enumerate(title_line):
        if c == '\\':
            continue
        if i and title_line[i - 1] == '\\':
            continue
        if c == '[':
            depth += 1
        elif c == ']':
            depth = max(0, depth - 1)
        elif c == '|' and title_line[i - 1:i] == ' ' \
                and title_line[i + 1:i + 2] == ' ' \
                and (not depth or not re.search(r'(?<!\\)\]', title_line[i + 1:])):
            # an unmatched `[` (no `]` ahead) is no link label; an escaped
            # `\]` ahead closes nothing (bug hunt 37.12)
            return i - 1
    return -1


def escape_title_pipes(title):
    """A title's literal ` | ` (or leading `| `) escaped, so it does not read
    back as the byline separator: `Salt | Ash` -> `Salt \\| Ash`. A pipe at
    the end is escaped too: the separator's space would follow it. A literal
    `\\|` gains a backslash, since reading a heading drops one before every
    pipe (bug hunt 44.11)."""
    title = re.sub(r'\\(?=\|)', lambda m: '\\\\', title)
    return re.sub(r'(^|(?<= ))\|(?= |$)', lambda m: m.group(1) + '\\|', title)


def _split_byline(title_line):
    """Split a chapter heading body into (title|None, byline|None).

    'The Lottery | Shirley Jackson' -> ('The Lottery', 'Shirley Jackson').
    A heading with no ' | ' separator returns (title, None); '| Ana Vale' is a
    byline whose title is still to be written. An escaped `\\|` is a pipe in
    the title.
    """
    if title_line is None:
        return None, None
    i = _byline_split_at(title_line)
    if i == 0 and title_line.startswith('| '):
        title, byline = '', title_line[2:]
    elif i >= 0:
        title, byline = title_line[:i], title_line[i + len(BYLINE_SEP):]
    else:
        title, byline = title_line, None
    title = re.sub(r'\\\|', '|', title).strip()
    return (title or None), ((byline or '').strip() or None)


def _parse_block_header(header):
    """Parse '~~~ type key="value" …' into (type_str, attrs_dict).

    Returns ('', {}) for a plain ~~~ fence with no header text.
    """
    parts = header.strip().split(None, 1)
    if not parts:
        return '', {}
    block_type = parts[0].lower()
    attrs = parse_attrs(parts[1]) if len(parts) > 1 else {}
    return block_type, attrs


def closed_ahead(lines):
    """closed[i]: whether the first fence line at or after line i is a bare
    closing `~~~`. A chapter heading inside a block ends the block only when
    it isn't: a block whose own closing fence still lies ahead holds the line
    as text (`# 7 on the door` in a poem), where reading it as a missing-fence
    chapter split the poem and turned its real closing fence into an opener."""
    out, nxt = [False] * len(lines), False
    for k in range(len(lines) - 1, -1, -1):
        m = DOCBLOCK_RE.match(lines[k])
        if m:
            nxt = not m.group(1).strip()
        out[k] = nxt
    return out


def parse_markdown(raw, smartquotes=True):
    """Return {'chapters': [{'title': str|None, 'byline': str|None, 'part': dict|None, 'blocks': [...] }]}.

    Each block is:
      ('para', text) | ('subhead', text) | ('section', text)
      | ('subsection', text) | ('scene', None)
      | ('doc_block', [('para', text), ...])
      | ('doc_block', [('para', text), ...], {'_type': str, attr: str, ...})

    'part' on each chapter is {'title': str|None, 'number': int} or None.
    'tagline' (raw, like the byline) is present only on a chapter that has one.
    """
    lines = _CONTROL_RE.sub('', raw.replace('\r\n', '\n').replace('\r', '\n')
                            .replace('\f', '\n').replace('\v', '\n')).split('\n')
    fence_ahead = closed_ahead(lines)
    chapters  = []
    cur       = None
    para_buf  = []

    # part tracking
    current_part = None
    part_number  = 0
    part_tail    = False      # a part marker ended a chapter (47.2)

    # endnote-definition state (`[^label]: …`, continued on following lines)
    note_label     = None
    note_buf       = []

    # doc-block state
    in_block       = False
    block_buf      = []
    block_para_buf = []
    block_type     = ''
    block_attrs    = {}
    sb_lines       = []                    # a stat block's raw lines, read at its end
    unclosed       = []                    # [(line no., type)] of blocks a missing ~~~ ran on
    block_line     = 0                     # where the open block opened

    def flush_note():
        nonlocal note_label, note_buf
        if note_label is not None:
            body = ' '.join(s.strip() for s in note_buf).strip()
            if note_label in cur['note_defs']:
                # the later one still wins, as it always has, but preflight
                # names the label: silently printing one of two texts left the
                # author no way to tell which (bug hunt 39.1)
                cur.setdefault('note_dups', []).append(note_label)
            cur['note_defs'][note_label] = _inline(body, smartquotes)
            note_label, note_buf = None, []

    def flush_para():
        nonlocal para_buf
        flush_note()                            # a note ends where a paragraph does
        if para_buf:
            joined = ' '.join(s.strip() for s in para_buf).strip()
            if joined:
                cur['blocks'].append(('para', _inline(joined, smartquotes)))
            para_buf = []

    def flush_block_para():
        nonlocal block_para_buf
        if block_para_buf:
            if block_type == 'poem':
                # Verse: preserve line breaks. Each source line is a line of
                # verse; the blank-line-delimited group is one stanza, emitted as
                # a single 'para' with <br/> between lines. Keeps the doc_block
                # tuple contract intact for the engine / epub / round-trip layers.
                verse = [_inline(s.strip(), smartquotes) for s in block_para_buf
                         if s.strip()]
                if verse:
                    block_buf.append(('para', '<br/>'.join(verse)))
            elif block_type == 'table':
                # One source line = one row; cells split on `|`. Each cell is
                # inlined separately so emphasis and links work inside a cell.
                for s in block_para_buf:
                    if not s.strip():
                        continue
                    cells = [_inline(c.strip(), smartquotes) for c in s.split('|')]
                    block_buf.append(('para', CELL_SEP.join(cells)))
            elif block_type in LINE_BLOCKS:
                # One line = one item / one line of the block. Wrapping prose into
                # a paragraph is wrong here: a list's items and a sign's lines are
                # authored one per line, exactly as they read.
                for s in block_para_buf:
                    if s.strip():
                        block_buf.append(('para', _inline(s.strip(), smartquotes)))
            else:
                joined = ' '.join(s.strip() for s in block_para_buf).strip()
                if joined:
                    block_buf.append(('para', _inline(joined, smartquotes)))
            block_para_buf = []

    def close_block():
        nonlocal block_type, block_attrs, in_block
        flush_block_para()
        # A *typed* block is kept even when it has no content: a figure
        # usually has no caption, and dropping it would lose the
        # illustration. A plain empty ~~~ fence is still discarded.
        if block_type == 'statblock':
            model = _inline_statblock(statblock.read(
                sb_lines, block_attrs.get('name', ''), block_attrs.get('meta', '')),
                smartquotes)
            block_buf[:] = _statblock_children(model)
            block_attrs = dict(block_attrs, _statblock=model)
        if block_type == 'page' and not str(block_attrs.get('src') or '').strip():
            # A page fence that names no design is a plain block, as `~~~ page`
            # was before designed pages (1.8): its words are the book's text,
            # and reading them as alt text printed a placeholder instead.
            block_type, block_attrs = '', {}
        if block_type == 'page':
            # a designed page's own words are only its alt text: never
            # printed, so an anchor, index entry or note in them would point
            # at nothing (an unresolved PDF destination stops the build)
            block_buf[:] = [(k, _PAGE_ALT_DROP_RE.sub('', t)) for k, t in block_buf]
        if block_type == 'table' and str(block_attrs.get('caption') or '').strip() \
                and any(c.strip() for _, t in block_buf if t for c in t.split(CELL_SEP)):
            # (a table with no cells is never drawn, caption and all, so its
            # caption's anchor must not be planted either: a page reference
            # to it stopped the PDF build - bug hunt 41.1)
            # the caption read as the chapter's own text, so a note cited in
            # it is numbered with the rest and an anchor or page reference in
            # it is planted: inlined only when drawn, `[^x]` there printed
            # nothing in either book (bug hunt 39.3). Read with smart
            # punctuation off, as the builders always read a caption.
            block_attrs = dict(block_attrs,
                               _caption=_inline(block_attrs['caption'].strip(), False))
        if block_buf or block_type:
            blk = ('doc_block', list(block_buf))
            if block_type:
                blk = blk + ({'_type': block_type, **block_attrs},)
            cur['blocks'].append(blk)
        block_buf[:] = []
        sb_lines[:] = []
        block_type = ''
        block_attrs = {}
        in_block = False

    def new_chapter(title, byline=None, unnumbered=False):
        nonlocal cur, part_tail
        flush_para() if cur else None
        cur = {'title': title, 'byline': byline, 'part': current_part, 'blocks': [],
               'note_defs': {}}
        if part_tail and title is None and not byline:
            unnumbered = True           # a part's text before its first heading
            if part_tail == 'ended':
                # it was the end of the chapter before until 1.16.6: it takes
                # no `#chapter-N` of its own, so links keep their place (49.4)
                cur['part_text'] = True
        part_tail = False
        if unnumbered:
            cur['unnumbered'] = True
        chapters.append(cur)

    def own_part():
        # a part marker nothing followed before the next marker (or the end):
        # stored only when a chapter took it, `=== North` then `=== South`
        # lost North's divider, and a last marker was dropped (bug hunt
        # 52.6). It gets a chapter of its own with nothing in it - its
        # divider, and no opener page, number or link name of its own
        nonlocal cur, part_tail
        if part_tail and cur is None and current_part is not None:
            tail = part_tail
            new_chapter(None)
            cur['part_only'] = True
            cur = None
            part_tail = tail

    tag_ok = False                         # the line after `# Title` may be `#> …`

    for i, line in enumerate(lines):
        # `#> …` right after a chapter heading is its tagline. Any other line
        # that isn't blank ends the chance, so a later `#>` line is just text.
        if tag_ok and not in_block and line.strip():
            tag_ok = False
            m_tag = TAGLINE_RE.match(line)
            if m_tag:
                if m_tag.group(1).strip():
                    cur['tagline'] = m_tag.group(1).strip()
                continue

        # A leading backslash guarding a block marker => literal paragraph text.
        if not in_block and line[:1] == _BSL and _is_block_line(line[1:]):
            if cur is None:
                new_chapter(None)
            flush_note()     # ends a note as the bare marker does (44.3)
            para_buf.append(line[1:])
            continue

        # `[^label]: …` — an endnote's text. Matched per line, not per paragraph:
        # notes are usually written as a consecutive run, and joining them first
        # would swallow every definition after the first into the one above it.
        if not in_block:
            m_ndef = NOTE_DEF_RE.match(line)
            if m_ndef:
                flush_para()
                if cur is None:
                    new_chapter(None)
                note_label, note_buf = nfc_name(m_ndef.group(1)), [m_ndef.group(2)]
                continue
            if note_label is not None:
                # a wrapped continuation line - but a heading, fence or part
                # marker ends the note and is read as itself: written straight
                # after a note, `# Inland` used to vanish into it with its text
                if line.strip() and not _is_block_line(line):
                    note_buf.append(line)
                    continue
                flush_note()
                if not line.strip():
                    continue

        # === Part marker (only outside doc blocks)
        if not in_block:
            m_part = PART_RE.match(line)
            if m_part:
                flush_para()
                own_part()
                part_number += 1
                part_title = m_part.group(1).strip() or None
                current_part = {'title': part_title, 'number': part_number}
                # the chapter before the marker ends here: what follows is in
                # the part. Carried on in that chapter, a part with no heading
                # after it (a picture book's pages, a page moved above the
                # marker in Page Plan) lost its divider (bug hunt 47.2). Text
                # with no heading of its own opens an untitled, unnumbered
                # chapter: the part's own pages, with no "Chapter N" made up
                # A marker on the first line counts too: its text took "Chapter
                # 1", and a blank line above the marker changed that (49.7)
                part_tail = 'ended' if chapters else 'lead'
                if cur is not None:
                    flush_note()
                    cur = None
                continue

        # ~~~ fence — toggle doc-block mode; optional type + attrs on opening line
        m_doc = DOCBLOCK_RE.match(line)
        if m_doc and in_block and m_doc.group(1).strip():
            # an opening fence (it names a type) inside a block: blocks don't
            # nest, so the block before it lost its closing ~~~. It is closed
            # here, and this one opens - read as a close, it lost its type and
            # attributes and its own closing fence opened a block that ran on
            unclosed.append((block_line, block_type or 'block'))
            close_block()
        if m_doc:
            if in_block:
                close_block()
            else:
                flush_para()
                if cur is None:
                    new_chapter(None)
                block_type, block_attrs = _parse_block_header(m_doc.group(1))
                in_block = True
                block_line = i + 1
            continue

        # a chapter heading inside a block: the block's closing ~~~ is missing
        # (no block holds a chapter). Closed here, the chapter is kept - the
        # one exception a stat block's `# Name` before any of its lines.
        if in_block and CHAPTER_RE.match(line) and not fence_ahead[i] and not (
                block_type == 'statblock' and not any(s.strip() for s in sb_lines)):
            unclosed.append((block_line, block_type or 'block'))
            close_block()

        # Inside a doc block: only paragraph text
        if in_block:
            # `\~~~` is a line that reads `~~~` (a verse of tildes): unguarded,
            # it closed the block, and the block's own closing fence then
            # opened a new one that swallowed the next chapter. `\# …` is a
            # line that starts `# ` in the same way.
            # Any other guarded marker (`\## Example`, `\* * *`) reads as itself
            # too: a centred Word line typed `## Example` printed its guard
            # (bug hunt 50.12).
            if line[:1] == _BSL and _is_block_line(line[1:]):
                line = line[1:]
            if block_type == 'statblock':
                sb_lines.append(line)
            elif line.strip() == '':
                flush_block_para()
            else:
                block_para_buf.append(line)
            continue

        m_un  = UNNUMBERED_RE.match(line)
        m_ch  = m_un or CHAPTER_RE.match(line)
        m_sub = heading_match(line)
        if m_ch:
            _t, _by = _split_byline(m_ch.group(1))
            new_chapter(_t, _by, unnumbered=bool(m_un))
            tag_ok = True
            continue
        if cur is None:
            new_chapter(None)
        if SCENE_BREAK_RE.match(line):
            flush_para()
            cur['blocks'].append(('scene', None))
            continue
        if m_sub:
            flush_para()
            cur['blocks'].append((m_sub[0], _inline(m_sub[1], smartquotes)))
            continue
        if line.strip() == '':
            flush_para()
        else:
            para_buf.append(line)

    # close any unclosed block
    if in_block:
        unclosed.append((block_line, block_type or 'block'))
        close_block()
    flush_para()
    own_part()

    # an empty chapter goes - unless it is all its part has (a blank line
    # after a last `=== Coda` opens one): then it stands for the part (52.6)
    full = {id(c.get('part')) for c in chapters if c['blocks'] or c['title']}
    kept, shown = [], set()
    for c in chapters:
        if not (c['blocks'] or c['title'] or c.get('part_only')):
            if not c.get('part') or id(c['part']) in full or id(c['part']) in shown:
                continue
            c['part_only'] = c['unnumbered'] = True
        if c.get('part'):
            shown.add(id(c['part']))
        kept.append(c)
    chapters = kept
    note_issues = []
    for n, c in enumerate(chapters, 1):
        for kind, labels in _number_notes(c).items():
            note_issues += [(n, kind, label) for label in labels]
    out = {'chapters': chapters}
    if unclosed:
        out['blocks_unclosed'] = unclosed
    # Read here, before a builder turns the neutral tags into its own: app.py
    # hands one parse to both, and the PDF build rewrites the page references
    # in place (39.9, 39.10, 39.13)
    out['ref_issues'] = _ref_issues(chapters, note_issues)
    return out


def _ref_issues(chapters, note_issues):
    """What preflight says about notes and link targets: `{'notes': [(chapter
    no., 'duplicate'|'undefined'|'unused', label)], 'anchors': [(name,
    [chapter no., …])], 'pagerefs': [name, …]}` - every `{#name}` written more
    than once (or clashing with a chapter or heading's own name: only the
    first lands, the rest print nothing), and every `{page: name}` that names
    nothing (it prints "??")."""
    out = {'notes': note_issues, 'anchors': [], 'pagerefs': []}
    if not any(('<anchor ' in t or '<pageref ' in t)
               for c in chapters for _s, t in _walk_block_texts(list(c.get('blocks', [])))):
        return out
    targets = book_targets(chapters)
    written, missing = {}, []

    def look(text, ch):
        for m in ANCHOR_TAG_RE.finditer(text):
            written.setdefault(m.group(1), []).append(ch_no[id(ch)])
        for m in PAGEREF_TAG_RE.finditer(text):
            if m.group(1) not in targets['where'] and m.group(1) not in missing:
                missing.append(m.group(1))
        return text
    ch_no = {id(ch): n for n, ch in enumerate(chapters, 1)}
    map_block_texts(chapters, look)
    own = set(targets['own'])
    for name, where in written.items():
        if len(where) > 1 or name not in own:
            # not in `own`: a chapter or a heading took the name first
            out['anchors'].append((name, where))
    out['pagerefs'] = missing
    return out


# ---------------------------------------------------------------- .docx import

# Images pulled out of a Word file are stored here as figures. app.py points this
# at the writable data dir (same arrangement as engine.FIGURE_DIR); manuscript.py
# never imports app or engine.
FIGURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'figures')

_SLUG_RE = re.compile(r'[^a-z0-9]+')


def slugify(name):
    """'The Salt Road' -> 'the-salt-road'. Also the id used by `#anchor` links."""
    return _SLUG_RE.sub('-', nfc_name(name or '').lower()).strip('-')


def chapter_numbers(chapters):
    """Displayed chapter numbers, `None` for an unnumbered one.

    Position (`idx`) and number are different things once `#*` exists: position
    still identifies the chapter — its file, its anchors, its notes — while the
    number is what the reader sees, and a prologue doesn't consume one. Both
    builders read from here so they can't drift.
    """
    out, n = [], 0
    for ch in chapters:
        if ch.get('unnumbered'):
            out.append(None)
        else:
            n += 1
            out.append(n)
    return out


def chapter_anchors(chapter, idx):
    """Link destinations for a chapter: `#chapter-N`, plus `#<title-slug>`.

    Lives here rather than in the engine because both outputs need the same
    answer — the PDF plants these as named destinations, the EPUB maps them to
    the chapter's file — and neither builder should have to import the other.
    The positional form is always present, so a chapter with no title (or a
    title that slugs to nothing) can still be linked to.
    """
    names = [f'chapter-{idx}'] if idx is not None else []
    slug = slugify(chapter.get('title') or '')
    if slug and slug not in names:
        names.append(slug)
    return names


def book_anchors(chapters):
    """`chapter_anchors` for every chapter of a book, each name used once.

    Two chapters with one title ("1984" twice, "Interlude" in each part) gave
    both the same `#slug`: the PDF sent a link to the last of them, the EPUB to
    the first, and the other could not be linked at all. The first keeps the
    plain slug; a later one is `slug-2`, `slug-3`.
    """
    # `nxt` remembers where a name's suffixes got to: starting again at -2 for
    # every repeat made a thousand chapters called "Interlude" quadratic.
    # Everything below it is taken, so the names come out as they always did.
    # Every positional `chapter-N` is reserved up front: a first chapter
    # titled "Chapter 2" took `chapter-2` as its slug and the real second
    # chapter's positional name became `chapter-2-2`.
    # A part's untitled text after a chapter (`part_text`) has no position:
    # until 1.16.6 it ended the chapter before, and numbering it moved every
    # later chapter's `#chapter-N` on by one (bug hunt 49.4).
    pos, p = [], 0
    for i, ch in enumerate(chapters):
        # nor a part with nothing in it (52.6): it has no page of its own
        if (ch.get('part_text') and i) or ch.get('part_only'):
            pos.append(None)
        else:
            p += 1
            pos.append(p)
    taken, out, nxt = {f'chapter-{i}' for i in range(1, p + 1)}, [], {}
    for idx, ch in zip(pos, chapters):
        names = []
        for k, name in enumerate(chapter_anchors(ch, idx)):
            if (k or idx is None) and name in taken:
                n = nxt.get(name, 2)
                while f'{name}-{n}' in taken:
                    n += 1
                nxt[name] = n + 1
                name = f'{name}-{n}'
            taken.add(name)
            names.append(name)
        out.append(names)
    return out


def book_targets(chapters):
    """Everything in a book a link or a page reference can point at (#74
    Phase 5b), named once for both builders: `{'chapters', 'headings', 'own',
    'where'}`.

    `chapters` is `book_anchors`, unchanged, so an old link still lands where
    it did. `headings[i]` maps a block's position in chapter i (from 0) to the
    name of a `##`, `###` or `####` heading: its words as a slug, with `-2`,
    `-3` once a name is taken. `own` is every `{#name}` as written, in reading
    order; a name already taken is left out and its anchor prints nothing.
    `where[name]` is the chapter it lives in, counting from 1.
    """
    out = {'chapters': book_anchors(chapters), 'headings': [], 'own': [],
           'where': {}}
    for n, names in enumerate(out['chapters'], 1):
        for name in names:
            out['where'][name] = n
    found = []

    def collect(text, ch):
        found.extend((ch_no[id(ch)], m.group(1)) for m in ANCHOR_TAG_RE.finditer(text))
        return text
    ch_no = {id(ch): n for n, ch in enumerate(chapters, 1)}
    map_block_texts(chapters, collect)
    for n, name in found:
        if name not in out['where']:
            out['where'][name] = n
            out['own'].append(name)
    nxt = {}                        # as in book_anchors
    for n, ch in enumerate(chapters, 1):
        names = {}
        for i, block in enumerate(ch.get('blocks', [])):
            if block[0] not in HEADING_KINDS:
                continue
            # a note's number is not one of the heading's words: the ebook,
            # which has set it as a superscript by now, named `## Guard
            # Room[^1]` "guard-room1" and every reference to it dangled
            words = ' '.join(html.unescape(_TAGS_RE.sub('', _NOTEREF_SUP_RE.sub(
                '', block[1]))).split())
            base = slugify(words) or 'section'
            name, k = base, nxt.get(base, 2)
            if name in out['where']:
                name = f'{base}-{k}'
                while name in out['where']:
                    k += 1
                    name = f'{base}-{k}'
                nxt[base] = k + 1
            out['where'][name] = n
            names[i] = name
        out['headings'].append(names)
    return out


def _slug(name):
    return slugify(name) or 'image'


def _escape_literal(text):
    r"""Escape the characters this convention reads as markup.

    Word text is prose, not Markdown: a writer who typed ``*hello*`` or
    ``file_name`` meant the characters, and without this they come back as
    emphasis in the typeset book. Mirrors ``doc_model``'s escape layer, which
    does the same job for text arriving from the editor.
    """
    return (text.replace('\\', '\\\\')
                .replace('*', r'\*')
                .replace('_', r'\_')
                .replace('[', r'\[')
                .replace('{index:', r'\{index:')
                .replace('{#', r'\{#')
                .replace('{page:', r'\{page:'))


def block_collision(line):
    """True if a paragraph line would be misread as a structural block.

    Lives here because it is a fact about this module's own grammar; both the
    Word importer and the editor's round-trip layer ask it before emitting a
    line of body text.
    """
    return bool(
        CHAPTER_RE.match(line)
        or UNNUMBERED_RE.match(line)
        or SUBHEAD_RE.match(line)
        or SECTION_RE.match(line)
        or SUBSECTION_RE.match(line)
        or TAGLINE_RE.match(line)
        or PART_RE.match(line)
        or DOCBLOCK_RE.match(line)
        or SCENE_BREAK_RE.match(line)
    )


def _guard(line):
    r"""Backslash a body line that would otherwise be read as a block marker."""
    return '\\' + line if block_collision(line) else line


def _emph(runs, plain=False):
    """Word runs -> Markdown emphasis, mirroring the old importer's rules.

    `plain` returns the words with no markers and no escapes — what a heading
    wants, since the engine stores chapter and part titles raw and would print
    any marker as the character it is.
    """
    if plain:
        return ''.join(r.text for r in runs if r.text)
    md = _emph_spans(runs)
    # Two spans side by side can run their markers together: italic "un" then
    # bold "broken" made `*un***broken**`, read back as `*un` and a bold
    # `*broken`. The rich editor's serializer tries the other spellings of the
    # markers until the line reads back as written, so a line that doesn't is
    # handed to it.
    if '\n' not in md and ('**' in md or '__' in md):
        try:
            import doc_model
            want = doc_model._coalesce([{'text': r.text, 'bold': _run_flag(r, 'bold'),
                                         'italic': _run_flag(r, 'italic'), 'link': ''}
                                        for r in runs if r.text])
            def marks(rs):
                # the styling of each visible character: a space moved outside
                # the markers (see `_marked`) is not a difference
                return [(ch, bool(r['bold']), bool(r['italic']))
                        for r in rs for ch in r['text'] if not ch.isspace()]
            if marks(doc_model._parse_inline(md, smartquotes=False)) != marks(want):
                alt = doc_model._runs_to_md(want)
                if marks(doc_model._parse_inline(alt, smartquotes=False)) == marks(want):
                    return alt
        except Exception:
            pass
    return md


def _run_flag(r, attr):
    """Whether a run is bold (or italic) as Word shows it: set on the run, or
    else by its character style (Strong, Emphasis) and the styles that one is
    based on. Read off the run alone, a phrase styled Emphasis came in plain
    (bug hunt 50.14)."""
    val = getattr(r, attr, None)
    if val is not None:
        return bool(val)
    try:
        rpr = r._r.rPr
        if rpr is None or rpr.rStyle is None:
            return False
        st, seen = r.style, 0
        while st is not None and seen < 20:
            v = getattr(st.font, attr, None)
            if v is not None:
                return bool(v)
            st, seen = st.base_style, seen + 1
    except Exception:
        pass
    return False


def _emph_spans(runs):
    # Word splits one styled phrase into several runs at will (an edit, a
    # spell-check), and `*a**b*` reads back with a stray asterisk, so runs
    # with the same emphasis are joined into one span first.
    spans = []
    for r in runs:
        if not r.text:
            continue
        key = (_run_flag(r, 'bold'), _run_flag(r, 'italic'))
        if spans and spans[-1][0] == key:
            spans[-1][1] += r.text
        else:
            spans.append([key, r.text])
    out = []
    for (bold, italic), t in spans:
        t = _escape_literal(t)
        # bold *and* italic is one span: emitting `**t**` here dropped the
        # italic on the way in, before anything downstream could keep it
        mark = '***' if bold and italic else '**' if bold else '*' if italic else ''
        if not mark:
            out.append(t)
            continue
        # Each line marked on its own: a span across a manual line break
        # (Shift+Enter, a `\n` in the run) is read line by line in verse, and
        # `**Dawn` / `Dusk**` left both lines plain with the asterisks printed.
        out.append('\n'.join(_marked(piece, mark) for piece in t.split('\n')))
    return ''.join(out)


def _marked(t, mark):
    """`t` inside emphasis markers, its surrounding spaces kept outside them."""
    core = t.strip()
    if not core:
        return t
    # A run usually ends in the space before the next word ("Keen
    # Smell. " then "The wolf…"). Inside the markers that space
    # makes `***Keen Smell. ***`, which doesn't close, and printed
    # two asterisks per trait in a 5e bestiary. Keep it outside.
    lead = t[:len(t) - len(t.lstrip())]
    trail = t[len(t.rstrip()):]
    return f'{lead}{mark}{core}{mark}{trail}'


def _one_line(text):
    """Collapse a Word paragraph's manual line breaks. Right for a heading, a
    list item or a table cell; wrong for body text, where the break is the
    author saying "break here" — see the poem/aligned handling in import_docx."""
    return ' '.join((text or '').split())


def _link_md(text, address):
    """`[text](url)` if the address is one this convention accepts, else None.

    ``LINK_TARGET`` is deliberately narrow (see the note beside it), so a Word
    link to a bookmark or a local file keeps its words and loses its address
    rather than producing a link the parser would not read back. Brackets in
    the text would break ``LINK_RE``'s own bracket matching, so those fall back
    too — rarer than a link, and a wrong link is worse than a plain phrase.
    """
    address = (address or '').strip()
    if not text or not address or '[' in text or ']' in text:
        return None
    if not re.fullmatch(LINK_TARGET, address):
        return None
    return f'[{text}]({address})'


def _notes_map(doc):
    """{(kind, word_id): note_text} from word/footnotes.xml and endnotes.xml.

    python-docx has no footnote API, so the parts are read straight off the
    package. Separator pseudo-notes (the little rule Word draws above the note
    area) carry a ``w:type`` and are skipped — they are furniture, not notes.
    """
    from docx.oxml.ns import qn
    from docx.oxml import parse_xml
    from docx.text.paragraph import Paragraph

    # The parts the document's relationships name as its notes, whatever they
    # are called: found by filename alone, a generator's `chapter-notes.xml`
    # was missed and every citation dropped (bug hunt 50.5). The usual names
    # still count, for a file whose relationships are damaged.
    found = []
    try:
        for rel in doc.part.rels.values():
            kind = rel.reltype.rsplit('/', 1)[-1]
            if kind in ('footnotes', 'endnotes') and not rel.is_external:
                found.append((rel.target_part, kind[:-1]))
    except Exception:
        pass
    try:
        for part in doc.part.package.iter_parts():
            name = str(getattr(part, 'partname', ''))
            kind = ('footnote' if name.endswith('/footnotes.xml')
                    else 'endnote' if name.endswith('/endnotes.xml') else '')
            if kind and not any(p is part for p, _k in found):
                found.append((part, kind))
    except Exception:
        pass

    out = {}
    for part, kind in found:
        try:
            root = parse_xml(part.blob)
        except Exception:
            continue
        for el in root.findall(qn('w:' + kind)):
            if el.get(qn('w:type')):          # separator / continuationSeparator
                continue
            # through links too: `Paragraph.runs` skips a hyperlink's runs,
            # and a note that was all link read as empty and was dropped
            scratch = _new_report()
            holder = type('_NotePart', (), {'part': part})()   # links resolve in its part
            paras = [_one_line(_para_md(Paragraph(pe, holder), scratch))
                     for pe in el.findall(qn('w:p'))]
            text = ' '.join(t for t in paras if t).strip()
            if text:
                out[(kind, el.get(qn('w:id')))] = text
    return out


def _run_note_refs(run):
    """(kind, word_id) for every footnote/endnote reference inside one run."""
    from docx.oxml.ns import qn
    found = []
    for kind in ('footnote', 'endnote'):
        for el in run._r.findall('.//' + qn(f'w:{kind}Reference')):
            found.append((kind, el.get(qn('w:id'))))
    return found


def _para_md(p, report, notes=None, plain=False):
    """Paragraph text with emphasis, links and note references.

    ``Paragraph.runs`` skips runs nested in a ``w:hyperlink``, so the old
    importer silently dropped every linked phrase. ``iter_inner_content`` walks
    runs and hyperlinks in document order, which is also what lets a note
    reference land at the right point in the sentence rather than at the end.

    `notes` is the note context from ``import_docx``; pass None to skip note
    handling entirely (the table-cell path does).
    """
    def _fallback(text):
        return text if plain else _escape_literal(text)

    try:
        from docx.text.hyperlink import Hyperlink as _Hyperlink
        parts = list(_inner_items(p))
    except Exception:                            # older python-docx
        return _emph(p.runs, plain) or _fallback(p.text)

    chunks = []
    pending = []                 # plain runs, joined by _emph across run splits

    def flush_runs():
        if pending:
            chunks.append(_emph(pending, plain))
            pending.clear()

    # Word's HYPERLINK field (a link made by a macro, a converter or an older
    # Word) holds its address in the field's code, not in a w:hyperlink: its
    # words came in as plain text, the address lost and not counted (bug hunt
    # 50.13). Open fields, innermost last.
    fields = []

    def field_mark(mark):
        if mark.kind == 'begin':
            fields.append({'instr': mark.instr, 'result': False, 'url': None, 'runs': []})
        elif mark.kind == 'instr':
            if fields and not fields[-1]['result']:
                fields[-1]['instr'] += mark.instr
        elif mark.kind == 'separate':
            if fields:
                f = fields[-1]
                f['result'] = True
                f['url'] = _field_link(f['instr'])
                if f['url'] is not None:
                    flush_runs()
        elif mark.kind == 'end' and fields:
            f = fields.pop()
            if f['url'] is None or not f['result']:
                return
            text = _emph(f['runs'], plain)
            if not text:
                return
            md = None if plain else _link_md(text, f['url'])
            flush_runs()
            if md:
                report['links_kept'] += 1
                chunks.append(md)
            else:
                if not plain:
                    report['links'] += 1
                chunks.append(text)

    def link_field():
        for f in reversed(fields):
            if f['result'] and f['url'] is not None:
                return f
        return None

    for item in parts:
        if isinstance(item, _FieldMark):
            field_mark(item)
            continue
        marks = _run_fields(item) if not isinstance(item, _Hyperlink) else []
        for mark in marks:
            field_mark(mark)
        if marks and not item.text:
            continue
        if fields and not fields[-1]['result']:
            continue                             # a field's code, not on the page
        target = link_field()
        if target is not None and not isinstance(item, _Hyperlink):
            target['runs'].append(item)
            continue
        if isinstance(item, _Hyperlink):
            flush_runs()
            text = _emph(item.runs, plain)
            # `url` is the address with its #fragment; `address` alone dropped
            # the part of the page the link was to
            try:
                address = item.url or item.address
            except Exception:
                address = ''
            md = None if plain else _link_md(text, address)
            if md:
                report['links_kept'] += 1
                chunks.append(md)
            else:
                if not plain:
                    report['links'] += 1
                chunks.append(text)
            continue
        pending.append(item)
        refs = _run_note_refs(item) if notes is not None else []
        if refs:                                 # the reference follows its run
            flush_runs()
            for ref in refs:
                chunks.append(_note_ref(ref, notes, report))
    while link_field() is not None:              # a link field the paragraph ends in
        field_mark(_FieldMark('end'))
    flush_runs()
    return ''.join(chunks) or _fallback(p.text)


# Word wraps runs in elements python-docx's own walk doesn't enter: a tracked
# insertion, a content control, a smart tag, a simple field's result, custom
# XML. Their words are on the page in Word, so they are read; a tracked
# deletion (and the old place of a moved passage) is not on the page.
_RUN_WRAPPERS = ('ins', 'moveTo', 'smartTag', 'sdt', 'sdtContent', 'fldSimple',
                 'customXml', 'dir', 'bdo')
_RUN_SKIPPED = ('del', 'moveFrom', 'sdtPr', 'sdtEndPr', 'customXmlPr', 'smartTagPr')


def _local(el):
    tag = el.tag if isinstance(el.tag, str) else ''
    return tag.rsplit('}', 1)[-1]


def _inner_items(p):
    """A paragraph's runs and hyperlinks in document order, through the wrappers
    above (`Paragraph.iter_inner_content` sees only its direct children)."""
    from docx.text.run import Run
    from docx.text.hyperlink import Hyperlink

    from docx.oxml.ns import qn

    def walk(el, parent):
        for child in el:
            name = _local(child)
            if name == 'r':
                yield Run(child, parent)
            elif name == 'hyperlink':
                yield Hyperlink(child, parent)
            elif name == 'fldSimple':
                # its result, bracketed as a complex field's is (see _para_md)
                yield _FieldMark('begin', child.get(qn('w:instr')) or '')
                yield _FieldMark('separate')
                yield from walk(child, parent)
                yield _FieldMark('end')
            elif name in _RUN_WRAPPERS:
                yield from walk(child, parent)
    return walk(p._p, p)


class _FieldMark:
    """Where a Word field starts, turns from its code to its result, or ends,
    among a paragraph's runs. No words of its own."""
    text = ''

    def __init__(self, kind, instr=''):
        self.kind, self.instr = kind, instr


_HYPERLINK_FIELD_RE = re.compile(
    r'^\s*HYPERLINK\s+(?:"([^"]*)"|(\S+))?((?:\s+\\[a-z](?:\s+"[^"]*"|\s+\S+)?)*)\s*$', re.I)


def _field_link(instr):
    """The address of a HYPERLINK field's code (`HYPERLINK "url" \\l "spot"`),
    or None if the field is another kind."""
    m = _HYPERLINK_FIELD_RE.match(instr or '')
    if not m:
        return None
    url = m.group(1) if m.group(1) is not None else (m.group(2) or '')
    spot = re.search(r'\\l\s+(?:"([^"]*)"|(\S+))', m.group(3) or '')
    if spot:
        url += '#' + (spot.group(1) if spot.group(1) is not None else spot.group(2))
    return url


def _run_fields(run):
    """The field marks inside one run, in order: a complex field is spelled
    out across runs as fldChar begin, instrText..., separate, result, end."""
    out = []
    for el in run._r:
        name = _local(el)
        if name == 'fldChar':
            from docx.oxml.ns import qn
            kind = el.get(qn('w:fldCharType'))
            if kind in ('begin', 'separate', 'end'):
                out.append(_FieldMark(kind))
        elif name == 'instrText':
            out.append(_FieldMark('instr', el.text or ''))
    return out


def _para_plain(p):
    """The paragraph's words as Word shows them (see `_inner_items`)."""
    try:
        out = []
        for item in _inner_items(p):
            out.append(item.text or '')
        return ''.join(out)
    except Exception:
        return p.text


def _body_items(doc):
    """The document body's paragraphs and tables in order, through content
    controls and custom XML, with each text box's paragraphs after the
    paragraph that anchors it (the box's words were lost whole)."""
    from docx.text.paragraph import Paragraph
    from docx.table import Table
    from docx.oxml.ns import qn
    body = doc.element.body

    def boxes(p_el, parent):
        # a box drawn twice (DrawingML and its VML fallback) is read once
        for tx in p_el.iter(qn('w:txbxContent')):
            # (and one deleted with tracked changes on is not there: 50.1)
            if any(_local(a) in ('Fallback',) + _RUN_SKIPPED
                   for a in tx.iterancestors()):
                continue
            for el in tx:
                if _local(el) == 'p':
                    yield Paragraph(el, parent)

    def walk(el):
        for child in el:
            name = _local(child)
            if name == 'p':
                yield Paragraph(child, doc._body)
                yield from boxes(child, doc._body)
            elif name == 'tbl':
                yield Table(child, doc._body)
            elif name in ('sdt', 'sdtContent', 'customXml', 'ins', 'moveTo'):
                yield from walk(child)
    return list(walk(body))


def _num_ref(p):
    """(numId, level) of a numbered/bulleted Word paragraph, or (None, 0)."""
    try:
        num_pr = p._p.pPr.numPr if p._p.pPr is not None else None
        if num_pr is None:
            return None, 0
        num_id = num_pr.numId.val if num_pr.numId is not None else None
        ilvl = num_pr.ilvl.val if num_pr.ilvl is not None else 0
        return (str(num_id) if num_id not in (None, 0) else None), int(ilvl or 0)
    except Exception:
        return None, 0


def _numbering_formats(doc):
    """{(numId, level): 'bullet' or a number format} from the numbering part."""
    from docx.oxml.ns import qn
    try:
        root = doc.part.numbering_part.element
    except Exception:
        return {}
    abstract = {}
    for an in root.findall(qn('w:abstractNum')):
        lv = {}
        for lvl in an.findall(qn('w:lvl')):
            fmt = lvl.find(qn('w:numFmt'))
            lv[int(lvl.get(qn('w:ilvl')) or 0)] = (fmt.get(qn('w:val')) if fmt is not None
                                                  else 'decimal')
        abstract[an.get(qn('w:abstractNumId'))] = lv
    out = {}
    for num in root.findall(qn('w:num')):
        ref = num.find(qn('w:abstractNumId'))
        lv = abstract.get(ref.get(qn('w:val')) if ref is not None else None, {})
        for level, fmt in lv.items():
            out[(num.get(qn('w:numId')), level)] = fmt
    return out


def table_header_rows(attrs, nrows):
    """How many of a table's first rows are its header: `header="no"` none,
    `header="2"` two (Word marks several as repeating), anything else one. Never
    every row: a table that is all header has nothing to head."""
    raw = str((attrs or {}).get('header', 'yes')).strip().lower()
    if raw in ('no', 'false', '0', 'none'):
        return 0
    n = int(raw) if raw.isascii() and raw.isdigit() else 1
    return max(0, min(n, nrows - 1))


def _numbering_starts(doc):
    """{(numId, level): first number} where a list doesn't start at 1: the
    level's `w:start`, or the list's own `w:startOverride` (Word's Set
    Numbering Value) over it."""
    from docx.oxml.ns import qn
    try:
        root = doc.part.numbering_part.element
    except Exception:
        return {}

    def val(el):
        try:
            return int(el.get(qn('w:val')))
        except (TypeError, ValueError, AttributeError):
            return None
    abstract = {}
    for an in root.findall(qn('w:abstractNum')):
        lv = {}
        for lvl in an.findall(qn('w:lvl')):
            start = val(lvl.find(qn('w:start')))
            if start is not None:
                lv[int(lvl.get(qn('w:ilvl')) or 0)] = start
        abstract[an.get(qn('w:abstractNumId'))] = lv
    out = {}
    for num in root.findall(qn('w:num')):
        ref = num.find(qn('w:abstractNumId'))
        lv = dict(abstract.get(ref.get(qn('w:val')) if ref is not None else None, {}))
        for ov in num.findall(qn('w:lvlOverride')):
            start = val(ov.find(qn('w:startOverride')))
            if start is not None:
                lv[int(ov.get(qn('w:ilvl')) or 0)] = start
        for level, start in lv.items():
            if start != 1:
                out[(num.get(qn('w:numId')), level)] = start
    return out


def _numbering_restarts(doc):
    """{(numId, level): n} where a level says when it starts again
    (`w:lvlRestart`): after an item at a level above n (1-based), 0 never.
    A level that doesn't say starts again under every new parent."""
    from docx.oxml.ns import qn
    try:
        root = doc.part.numbering_part.element
    except Exception:
        return {}
    abstract = {}
    for an in root.findall(qn('w:abstractNum')):
        lv = {}
        for lvl in an.findall(qn('w:lvl')):
            el = lvl.find(qn('w:lvlRestart'))
            try:
                lv[int(lvl.get(qn('w:ilvl')) or 0)] = int(el.get(qn('w:val')))
            except (TypeError, ValueError, AttributeError):
                pass
        abstract[an.get(qn('w:abstractNumId'))] = lv
    out = {}
    for num in root.findall(qn('w:num')):
        ref = num.find(qn('w:abstractNumId'))
        for level, n in abstract.get(ref.get(qn('w:val')) if ref is not None else None,
                                     {}).items():
            out[(num.get(qn('w:numId')), level)] = n
    return out


def _restarted(counts, restarts, num_id, ilvl):
    """Forget the deeper levels an item at `ilvl` starts again: all of them,
    unless a level's `w:lvlRestart` says otherwise (0: it carries on counting
    across parents, and clearing it printed 1 where Word prints 3 - bug hunt
    50.7)."""
    for k in [k for k in counts if k[0] == num_id and k[1] > ilvl]:
        if ilvl < restarts.get(k, k[1]):
            del counts[k]


def _note_ref(ref, notes, report):
    """A `[^label]` marker for one Word note, registering its text for output.

    Labels are allocated here rather than reused from Word's ids, which are
    sparse and start at 2. The same note cited twice keeps one label, exactly
    as the endnote convention already handles.
    """
    if ref in notes['seen']:
        return f'[^{notes["seen"][ref]}]'
    text = notes['texts'].get(ref)
    if not text:
        report['notes_lost'] += 1
        return ''
    notes['n'] += 1
    label = f'note{notes["n"]}'
    notes['seen'][ref] = label
    notes['defs'].append((label, text))
    report['notes'] += 1
    return f'[^{label}]'


# Off while a book is only being read (opening its Page Plan): the figures'
# names are worked out, but nothing is written to the Figures library
# (bug hunt 32.9).
_SAVE_IMAGES = contextvars.ContextVar('save_images', default=True)


def _same_bytes(path, blob):
    try:
        if os.path.getsize(path) != len(blob):
            return False
        with open(path, 'rb') as f:
            return f.read() == blob
    except OSError:
        return False


def _figure_name(base, ext, blob):
    """The Figures name for an embedded picture: `<base><ext>`, unless a
    different picture is already there under it (uploaded or renamed into
    Figures) - that one was used for the Word file's, unchecked, and the book
    printed it (bug hunt 34.8) - then `<base>-2<ext>`, `-3`... The first name
    that is free or holds these very bytes; reading and saving agree on it."""
    n = 1
    while True:
        fn = f'{base}{ext}' if n == 1 else f'{base}-{n}{ext}'
        dest = os.path.join(FIGURE_DIR, fn)
        if not os.path.exists(dest) or _same_bytes(dest, blob):
            return fn
        n += 1


def _para_images(p, stem, report):
    """Save every image embedded in a paragraph; yield (filename, alt) pairs.

    Names are content-addressed (``<docx>-<hash>.png``) so re-importing the same
    Word file overwrites the same figure instead of piling up duplicates — the
    project build path re-imports on every rebuild.
    """
    from docx.oxml.ns import qn
    import hashlib
    found = []
    def own(el):
        # not a compatibility copy (the same picture again, for older Word),
        # and not inside a text box, whose paragraphs are read on their own
        for a in el.iterancestors():
            if a is p._p:
                return True
            # nor a picture deleted with tracked changes on (bug hunt 50.1)
            if _local(a) in ('Fallback', 'txbxContent') + _RUN_SKIPPED:
                return False
        return True
    blips = [b for b in p._p.iter(qn('a:blip')) if own(b)]
    if not blips:
        return found
    # Real alt text lives in docPr/@descr, one per image, in document order.
    # @name is ignored on purpose — Word fills it with "Picture 1", which is
    # noise, not a description.
    descrs = [(el.get('descr') or '') for el in p._p.iter(qn('wp:docPr')) if own(el)]
    for i, blip in enumerate(blips):
        rid = blip.get(qn('r:embed')) or blip.get(qn('r:link'))
        if not rid:
            continue
        try:
            part = p.part.related_parts[rid]
            blob = part.blob
        except Exception:
            report['images_failed'] += 1
            continue
        ext = os.path.splitext(str(part.partname))[1].lower() or '.png'
        if ext not in ('.png', '.jpg', '.jpeg', '.gif'):
            report['images_failed'] += 1
            continue
        fn = _figure_name(f'{stem}-{hashlib.sha1(blob).hexdigest()[:8]}', ext, blob)
        dest = os.path.join(FIGURE_DIR, fn)
        if not _SAVE_IMAGES.get():
            found.append((fn, descrs[i] if i < len(descrs) else ''))
            continue
        try:
            os.makedirs(FIGURE_DIR, exist_ok=True)
            if not os.path.exists(dest):
                # whole or not at all: a build reading this book at the same
                # moment must not find half a picture under its name
                tmp = f'{dest}.{os.getpid()}-{id(blob)}.tmp'
                with open(tmp, 'wb') as f:
                    f.write(blob)
                os.replace(tmp, dest)
        except OSError:
            report['images_failed'] += 1
            continue
        found.append((fn, descrs[i] if i < len(descrs) else ''))
    return found


def _cell_md(cell, report, notes=None, stem='', figs=None):
    """Every word in a cell as manuscript text - emphasis, links and note
    references kept - including any table nested inside it.

    Nesting has no equivalent in a `~~~ table`, so the inner rows are
    flattened into the cell rather than lost. A picture can't sit in a cell
    either: it goes on `figs`, to be placed after the table, instead of
    vanishing without a word in the import summary.
    """
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    parts = []
    for item in cell.iter_inner_content():
        if isinstance(item, Table):
            for row in item.rows:
                parts.extend(_row_cells(row, report, notes, stem, figs))
            continue
        if figs is not None and stem:
            figs.extend(_para_images(item, stem, report))
        parts.append(_para_md(item, report, notes) if _para_plain(item).strip() else '')
    return ' '.join(' '.join(parts).split())


# Word allows a table 63 columns wide; nothing real spans more.
DOCX_MAX_COLS = 63

# An imported Word file, unpacked: its pictures may be large, but its text
# parts are read whole into memory, so both are bounded (a small file can
# declare gigabytes once decompressed).
DOCX_MAX_UNPACKED = 2 * 1024 ** 3
DOCX_MAX_XML = 256 * 1024 ** 2


def _check_docx_size(path):
    """Refuse a Word file that would unpack past the limits above. A file that
    isn't a ZIP is left for python-docx to refuse in its own words."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, OSError):
        return
    total = sum(i.file_size for i in infos)
    xml = sum(i.file_size for i in infos
              if i.filename.lower().endswith(('.xml', '.rels')))
    if total > DOCX_MAX_UNPACKED or xml > DOCX_MAX_XML:
        raise ValueError('it unpacks to more than this app will read '
                         f'({total // 1024 ** 2} MB)')


def _row_cells(row, report, notes=None, stem='', figs=None):
    """A row's cells, one per column of the table's grid: a cell merged across
    columns is its text then blanks (collapsing it moved the next value into
    the wrong column), a cell merged down from the row above is blank (its
    text was repeated on every row it spans), and the grid positions a row
    skips at its start are blank too."""
    # as wide as the grid at most, like a span below: a damaged row skipping
    # millions of columns filled memory (bug hunt 50.4)
    try:
        before = int(getattr(row, 'grid_cols_before', 0) or 0)
    except (TypeError, ValueError):
        before = 0
    out = [''] * min(max(0, before), DOCX_MAX_COLS)
    for tc in row._tr.tc_lst:
        if tc.vMerge == 'continue':
            text = ''
        else:
            from docx.table import _Cell
            text = _cell_md(_Cell(tc, row.table), report, notes, stem, figs)
        out.append(text.replace('|', '/'))
        # a span is only ever as wide as the table's grid: a declared span of
        # millions (a broken or hostile file) filled memory with blank cells
        try:
            span = int(tc.grid_span)
        except (TypeError, ValueError):
            span = 1
        out.extend([''] * (min(max(1, span), DOCX_MAX_COLS) - 1))
    return out


def _table_md(tbl, report, notes=None, stem=''):
    """A Word table -> a `~~~ table` block, one line per row, then any
    pictures its cells held.

    Cells keep their columns now that there is a table block to import into.
    A pipe inside a cell would read as a column break, so it becomes a slash —
    the one substitution made here, and vanishingly rare in a Word table.
    """
    from docx.oxml.ns import qn
    rows, figs, marked, cell_rows = [], [], 0, []
    for row in tbl.rows:
        cells = _row_cells(row, report, notes, stem, figs)
        # an empty row between groups is kept when it has columns to hold it
        # open; a one-column blank row is only a gap (bug hunt 38.10)
        if any(cells) or len(cells) > 1:
            # Word's "Repeat as header row" marks the leading header rows
            try:
                tr_pr = row._tr.trPr
                head = (tr_pr is not None and tr_pr.find(qn('w:tblHeader')) is not None
                        and tr_pr.find(qn('w:tblHeader')).get(qn('w:val'), 'true')
                        not in ('0', 'false', 'off'))
            except Exception:
                head = False
            if head and marked == len(rows):
                marked += 1
            # a row starting `~~~` would close the table and open a block
            # that swallowed what followed
            rows.append(_guard(' | '.join(cells)))
            cell_rows.append(cells)
    while rows and not any(cell_rows[-1]):
        rows.pop(); cell_rows.pop()           # trailing blank rows are nothing
    while rows and not any(cell_rows[0]):
        rows.pop(0); cell_rows.pop(0); marked = max(0, marked - 1)
    after = []
    for fn, alt in figs:
        report['figures'] += 1
        alt_attr = f' alt={_attr_quoted(alt)}' if alt else ''   # 35.13
        after.extend(['', f'~~~ figure src="{fn}"{alt_attr}', '', '~~~', ''])
    if not rows:
        return after
    report['tables'] += 1
    # Word marks header rows in tblHeader (bug hunt 38.7); absent that, assume
    # the first row is one only when every cell in it is non-empty and the
    # table has body rows
    marked = min(marked, len(rows) - 1)
    if marked:
        fence = '~~~ table' + (f' header="{marked}"' if marked > 1 else '')
    else:
        header = len(rows) > 1 and all(c.strip() for c in cell_rows[0])
        fence = '~~~ table' + ('' if header else ' header="no"')
    return ['', fence] + rows + ['~~~', ''] + after


_WORD_HEADING_RE = re.compile(r'heading\s*(\d+)')


def _word_heading(style):
    """A Word paragraph style's heading level: 'title' is 1, 'heading 3' is 3,
    anything else 0."""
    if style == 'title':
        return 1
    m = _WORD_HEADING_RE.match(style)
    return int(m.group(1)) if m else 0


def _outline_level(pr):
    """A paragraph properties element's `w:outlineLvl`, 1-based, or None
    (Word's 9 is body text: 0)."""
    from docx.oxml.ns import qn
    if pr is None:
        return None
    el = pr.find(qn('w:outlineLvl'))
    if el is None:
        return None
    try:
        n = int(el.get(qn('w:val')))
    except (TypeError, ValueError):
        return None
    return n + 1 if 0 <= n < 9 else 0


def _para_level(p):
    """A Word paragraph's heading level, 1-based, or 0 for body text: from its
    style's name (Heading 2, Title), else from the outline level the paragraph
    or its style (or a style it is based on) sets. A custom or localised
    chapter style (`Kapitel`, outline level 1) came in as body text (bug hunt
    50.8)."""
    st = getattr(p, 'style', None)
    lvl = _word_heading(((st.name if st is not None else '') or '').lower())
    if lvl:
        return lvl
    try:
        own = _outline_level(p._p.pPr)
        if own is not None:
            return own
        seen = 0
        while st is not None and seen < 20:
            got = _outline_level(st.element.pPr)
            if got is not None:
                return got
            st, seen = st.base_style, seen + 1
    except Exception:
        pass
    return 0


def _top_heading_level(body):
    """(level, title) — the Word heading level that starts a chapter, and the
    paragraph that is the book's own title, or None.

    Heading 1 (or Title) when the document uses it. Otherwise its highest level
    in use, so a document set in Heading 2 to 4 (an adventure written as
    sections) still gets chapters rather than one untitled chapter of subheads.
    When that level is used once, by the document's first heading, and deeper
    levels follow, that heading is the book's title over the whole document:
    chapters start a level below it, and it imports as an unnumbered chapter
    so its words are kept.
    """
    heads = []
    for p in body:
        lvl = _para_level(p) if hasattr(p, '_p') else 0
        if lvl and (getattr(p, 'text', '') or '').strip():
            heads.append((lvl, p))
    if not heads:
        return 1, None
    used = sorted({lvl for lvl, _ in heads})
    top = used[0]
    if top == 1:
        return 1, None
    tops = [p for lvl, p in heads if lvl == top]
    if len(tops) == 1 and heads[0][1] is tops[0] and len(used) > 1:
        return used[1], tops[0]
    return top, None


def _heading_level(p, top):
    """The Markdown heading level (1 = `#`, up to 4 = `####`) of a Word
    paragraph, counting from the document's top level, or 0 for body
    text. Levels below `####` are set as `####`: the convention stops there."""
    lvl = _para_level(p)
    if not lvl:
        return 0
    return max(1, min(4, lvl - top + 1))


def _new_report():
    return {'chapters': 0, 'subheads': 0, 'figures': 0, 'tables': 0,
            'quotes': 0, 'lists': 0, 'aligned': 0, 'poems': 0,
            'links': 0,        # kept their words, lost the address
            'links_kept': 0,   # kept the address too
            'notes': 0,        # Word footnotes/endnotes imported as endnotes
            'notes_lost': 0,   # a reference whose note text could not be read
            'breaks': 0,       # paragraphs whose manual line breaks were kept
            'page_breaks': 0,  # Word page/section breaks set as scene breaks
            'images_failed': 0}


def import_docx(path, report=None, stem=None, save_images=True):
    """Best-effort .docx -> canonical Markdown string.

    Heading 1/Title become chapters, other headings subheads; centered short
    asterisk paragraphs become scene breaks; bold/italic survive. Beyond that:

    * **images** are extracted to the figure library and placed as ``~~~ figure``
      blocks, with a following Caption-styled paragraph used as the caption;
    * **tables** become ``~~~ table`` blocks, columns intact, instead of being
      dropped — ``doc.paragraphs`` skips them entirely;
    * **hyperlinks** keep their address when it is one this convention accepts
      (see ``_link_md``), otherwise just their words;
    * **footnotes and endnotes** become ``[^label]`` references with their text
      collected at the end of the chapter that cites them;
    * **verse** (a Verse/Poem/Poetry paragraph style) becomes a ``~~~ poem``;
    * **manual line breaks** elsewhere are kept with a ``~~~ left`` block rather
      than being joined into a paragraph;
    * **Quote** styles become ``~~~ quote`` blocks;
    * **list items** become ``~~~ list`` blocks.

    Pass a dict as ``report`` to receive counts of what was imported and what
    could not be — ``import_summary`` turns it into a sentence for the UI.
    ``save_images=False`` reads the file without writing its pictures.
    """
    token = _SAVE_IMAGES.set(bool(save_images))
    try:
        return _import_docx(path, report, stem)
    finally:
        _SAVE_IMAGES.reset(token)


def _space_page_breaks(doc):
    """A hard page or column break inside a paragraph read as nothing, and
    `north`/break/`gate` came in as `northgate` (bug hunt 50.6). It is a space
    here: the break itself isn't kept, the words stay apart. (Only this
    import's copy of the document is changed.)"""
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    try:
        brs = [br for br in doc.element.body.iter(qn('w:br'))
               if br.get(qn('w:type')) in ('page', 'column')]
    except Exception:
        return
    for br in brs:
        t = OxmlElement('w:t')
        t.text = ' '
        t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
        br.addprevious(t)
        br.getparent().remove(br)


def _page_starts(items):
    """The body items a hard page break or a new-page section break puts on a
    new page: `pageBreakBefore`, a page break before a paragraph's words or
    after them (or alone in an empty paragraph), and a section break that
    starts the next section on a new, odd or even page. The manuscript has no
    page break inside a chapter, so these became nothing and two passages ran
    together (bug hunt 50.6); the import sets a scene break there. A break
    between words in one paragraph is a space (`_space_page_breaks`)."""
    from docx.oxml.ns import qn
    marks, pending = set(), False
    for item in items:
        el = getattr(item, '_p', None)
        if el is None:
            el = getattr(item, '_tbl', None)
            if el is not None and pending:
                marks.add(el)
                pending = False
            continue
        if any(_local(a) == 'txbxContent' for a in el.iterancestors()):
            continue                     # a text box's words, not the page's
        ppr = el.find(qn('w:pPr'))
        if ppr is not None:
            pbb = ppr.find(qn('w:pageBreakBefore'))
            if pbb is not None and pbb.get(qn('w:val'), 'true') not in ('0', 'false', 'off'):
                pending = True
        seen_text = False               # words before the latest page break
        after = False                   # words after it
        for node in el.iter():
            name = _local(node)
            if name in ('txbxContent', 'pPr') or any(
                    _local(a) in _RUN_SKIPPED + ('Fallback', 'txbxContent')
                    for a in node.iterancestors() if a is not el):
                continue
            if name == 'br' and node.get(qn('w:type')) == 'page':
                if not seen_text:
                    pending = True       # before the words: this one moves
                after = False
            elif ((name == 't' and (node.text or '').strip())
                  or name in ('drawing', 'pict', 'object', 'sym')):
                if pending:
                    marks.add(el)
                    pending = False
                seen_text = after = True
        if seen_text and not after:
            pending = True               # after the words: the next one moves
        sect = ppr.find(qn('w:sectPr')) if ppr is not None else None
        if sect is not None:
            kind = sect.find(qn('w:type'))
            kind = kind.get(qn('w:val')) if kind is not None else 'nextPage'
            if kind in ('nextPage', 'oddPage', 'evenPage'):
                pending = True
    return marks


def _import_docx(path, report, stem):
    from docx import Document
    from docx.table import Table

    rep = report if report is not None else {}
    rep.update({k: v for k, v in _new_report().items() if k not in rep})

    _check_docx_size(path)
    doc = Document(path)
    try:
        page_starts = _page_starts(_body_items(doc))
    except Exception:
        page_starts = set()
    _space_page_breaks(doc)
    # pictures are named for the file: a caller importing a temporary copy
    # names the real one, so the same pictures aren't saved again
    stem = _slug(stem or os.path.splitext(os.path.basename(path))[0])
    # note text is read once up front; `defs` collects what the current chapter
    # cites, so the definitions land in the chapter that owns them
    notes = {'texts': _notes_map(doc), 'seen': {}, 'defs': [], 'n': 0}

    out = []
    quote_buf = []          # consecutive Quote-styled paragraphs -> one block
    list_buf = []           # consecutive list paragraphs -> one ~~~ list block
    poem_buf = []           # consecutive verse paragraphs -> one ~~~ poem
    list_numbered = False
    list_key = None
    list_start = 1
    fig_caption_at = None   # index in `out` where a Caption paragraph can land

    def flush_quotes():
        nonlocal quote_buf
        if quote_buf:
            rep['quotes'] += 1
            out.extend(['', '~~~ quote'])
            for i, q in enumerate(quote_buf):
                if i:
                    out.append('')
                out.append(q)
            out.extend(['~~~', ''])
            quote_buf = []

    def flush_list():
        nonlocal list_buf, list_start
        if list_buf:
            header = '~~~ list type="number"' if list_numbered else '~~~ list'
            if list_numbered and list_start != 1:
                header += f' start="{list_start}"'
            out.extend(['', header])
            for i, item in enumerate(list_buf):
                if i:
                    out.append('')
                out.append(item)
            out.extend(['~~~', ''])
            list_buf = []
            list_start = 1

    def flush_poem():
        nonlocal poem_buf
        if poem_buf:
            rep['poems'] += 1
            out.extend(['', '~~~ poem'])
            for i, stanza in enumerate(poem_buf):
                if i:
                    out.append('')            # a blank line starts a new stanza
                out.extend(stanza)
            out.extend(['~~~', ''])
            poem_buf = []

    def flush_notes():
        """Emit this chapter's note texts. They must sit in the chapter that
        cites them — numbering restarts per chapter — so this runs at every
        chapter boundary, not at the end of the document."""
        if notes['defs']:
            out.append('')
            for label, text in notes['defs']:
                out.append(f'[^{label}]: {text}')
            out.append('')
            notes['defs'] = []

    def flush_all():
        flush_quotes()
        flush_list()
        flush_poem()

    try:
        body = _body_items(doc)
    except Exception:                             # older python-docx: no tables
        body = list(doc.paragraphs)
    numbering = _numbering_formats(doc)
    starts = _numbering_starts(doc)
    restarts = _numbering_restarts(doc)
    list_counts = {}        # numId -> items so far at the top level of that list

    top_level, title_para = _top_heading_level(body)

    def page_break(item):
        """A scene break where Word starts a new page inside a chapter: not
        before a heading (it starts its own page or section), not at the
        top of a chapter, not next to a scene break already there."""
        el = getattr(item, '_p', None)
        if el is None:
            el = getattr(item, '_tbl', None)
        if el is None or el not in page_starts:
            return
        if not isinstance(item, Table) and (item is title_para
                                            or _heading_level(item, top_level)):
            return
        if not isinstance(item, Table) and SCENE_BREAK_RE.match(
                _one_line(_para_plain(item))):
            return
        flush_all()
        last = next((ln for ln in reversed(out) if ln.strip()), '')
        if not last or last.startswith('#') or last == '* * *':
            return
        rep['page_breaks'] = rep.get('page_breaks', 0) + 1
        out.extend(['', '* * *', ''])

    for item in body:
        page_break(item)
        if isinstance(item, Table):
            # every buffer, not just quotes: whatever is still buffered came
            # *before* this table in the document and must be emitted first
            flush_all()
            fig_caption_at = None
            out.extend(_table_md(item, rep, notes, stem))
            continue

        p = item
        # A document with no Normal style (made by a tool, not by Word) gives
        # an unstyled paragraph no style at all; it is body text.
        style = ((p.style.name if p.style is not None else '') or '').lower()
        level = _heading_level(p, top_level)
        if item is title_para or level == 1:
            # a chapter starts here: the outgoing chapter's notes go out first,
            # so a note on this heading belongs to the chapter it heads (it was
            # flushed into the one before, and its marker dropped)
            flush_all()
            flush_notes()
        # keep the manual line breaks for now; each branch below decides whether
        # they mean anything (verse, an address block) or should be collapsed
        raw = _para_md(p, rep, notes).strip()
        # `_escape_literal` has already neutralised * _ [ ; a line that *starts*
        # with #, ##, ===, ~~~ or a scene break is still structure, and a Word
        # paragraph beginning "#1 bestseller" would open a new chapter. Guard the
        # line, and take structural decisions from the untouched Word text.
        plain_text = _one_line(_para_plain(p))
        lines = [_guard(ln.strip()) for ln in raw.split('\n') if ln.strip()]
        text = _guard(_one_line(raw))

        images = _para_images(p, stem, rep)
        # (an empty one is no heading: its picture stands alone, as before)
        heading = (item is title_para or bool(level)) and bool(text)

        def put_images():
            nonlocal fig_caption_at
            fig_caption_at = None
            for fn, alt in images:
                rep['figures'] += 1
                alt_attr = f' alt={_attr_quoted(alt)}' if alt else ''   # 35.13
                out.extend(['', f'~~~ figure src="{fn}"{alt_attr}', ''])
                fig_caption_at = len(out) - 1     # the blank line is the caption slot
                out.extend(['~~~', ''])

        # A picture anchored to a heading goes after it, in the chapter or
        # section it heads, where the caption under the heading finds it: put
        # first, it ended the chapter before and its caption became prose
        # (bug hunt 50.9).
        if images and not heading:
            flush_all()
            put_images()
            if not text:
                continue                          # image-only paragraph

        if style.startswith('caption') and fig_caption_at is not None and text:
            out[fig_caption_at] = text            # caption belongs to the figure
            fig_caption_at = None
            continue
        if text and not heading:
            fig_caption_at = None

        if item is title_para:
            flush_all()
            rep['chapters'] += 1
            out.extend(['', '#* ' + escape_title_pipes(
                _one_line(_para_md(p, rep, None, plain=True))), ''])
            put_images()
            continue
        if level == 1:
            flush_all()                       # (its notes went out above)
            rep['chapters'] += 1
            # titles are stored raw by the engine, so a bolded Word heading must
            # arrive as words: `# **Title**` printed the asterisks
            # and a pipe in it is the title's, not a byline separator
            out.extend(['', '# ' + escape_title_pipes(
                _one_line(_para_md(p, rep, None, plain=True))), ''])
            put_images()
            continue
        if level:
            flush_all()
            rep['subheads'] += 1
            out.extend(['', '#' * level + ' ' + text, ''])
            put_images()
            continue
        if not text:
            # an empty numbered item still takes its number: Word prints the
            # next item as 3, not 2 (bug hunt 38.5). The list breaks there and
            # picks up again with the right start.
            num_id, ilvl = _num_ref(p)
            fmt = numbering.get((num_id, ilvl)) if num_id else None
            if num_id and fmt and fmt not in ('bullet', 'none'):
                key = (num_id, ilvl)
                if list_buf and list_key == key:
                    flush_list()
                list_counts[key] = list_counts.get(key, 0) + 1
                _restarted(list_counts, restarts, num_id, ilvl)
            continue
        try:
            centred = p.alignment is not None and 'CENTER' in str(p.alignment)
        except Exception:
            centred = False
        # asterisks are a scene break wherever they sit; `###` or `---` only
        # centred, as manuscripts set them - on the left they are just what
        # was typed (a tutorial's Markdown, say)
        if SCENE_BREAK_RE.match(plain_text) and (centred or '*' in plain_text):
            flush_all()
            out.extend(['', '* * *', ''])
            continue
        # Word has no verse element; a style named for it is the only explicit
        # signal an author can give, so it is the only one trusted here
        if any(w in style for w in ('verse', 'poem', 'poetry')):
            flush_quotes()
            flush_list()
            # a blank manual line inside the paragraph is a stanza break
            # (`lines` has the empty ones filtered out, which merged them)
            cur = []
            for ln in raw.split('\n'):
                if ln.strip():
                    cur.append(_guard(ln.strip()))
                elif cur:
                    poem_buf.append(cur)
                    cur = []
            if cur:
                poem_buf.append(cur)
            continue
        if 'quote' in style:
            flush_list()
            flush_poem()
            quote_buf.append(text)
            continue

        # a run of list paragraphs becomes one ~~~ list block
        is_list = ('list' in style
                   or (p._p.pPr is not None and p._p.pPr.numPr is not None))
        if is_list:
            num_id, ilvl = _num_ref(p)
            fmt = numbering.get((num_id, ilvl)) if num_id else None
            # the list's own number format says numbered or bulleted; the
            # style name only when there is none (it named every `numPr` list
            # styled Normal or List Paragraph a bullet list)
            numbered = (fmt not in ('bullet', 'none')) if fmt else 'number' in style
            key = (num_id, ilvl)
            if list_buf and (numbered != list_numbered or key != list_key):
                flush_list()                  # another list, or a level in or out
            flush_quotes()
            flush_poem()
            if not list_buf:
                list_numbered, list_key = numbered, key
                # a list picked up again after its nested items carries on
                # counting where it was
                list_start = starts.get(key, 1) + list_counts.get(key, 0)
            if num_id:
                list_counts[key] = list_counts.get(key, 0) + 1
                # a deeper level restarts under a new parent, as a rule
                _restarted(list_counts, restarts, num_id, ilvl)
            rep['lists'] += 1
            list_buf.append(text)
            continue

        flush_all()

        # a centred paragraph that isn't a scene break becomes an alignment block
        if centred:
            rep['aligned'] += 1
            out.extend(['', '~~~ center'] + lines + ['~~~', ''])
            continue

        # A manual line break is the author saying "break here" — Word's only
        # way to say it. Joining those lines into a paragraph loses the one
        # thing they were for, so they go in the line-preserving block that
        # claims the least: alignment only, no change of size or face.
        if len(lines) > 1:
            rep['breaks'] += 1
            out.extend(['', '~~~ left'] + lines + ['~~~', ''])
            continue

        out.extend([text, ''])

    flush_all()
    flush_notes()
    return '\n'.join(game_blocks_from_import(out, rep))


# ------------------------------------------------- game blocks in a Word file
# A game book written in Word has no stat block element, so its stat blocks
# arrive as ordinary paragraphs around a one-row score table, and its boxed
# text as a "Read Aloud" heading over the paragraphs to box. They are found in
# the imported Markdown, which is regular enough to read, rather than in Word's
# own structures: the shape is the same whichever way the author built it.

_IMP_HEADING_RE = re.compile(r'^#{1,6}\s')
_IMP_READALOUD_RE = re.compile(
    r'^#{2,4}\s+(?:\*\*)?\s*read[\s-]aloud\b.*$', re.I)
_IMP_PACING_RE = re.compile(r'^#{2,4}\s+(?:\*\*)?\s*(pacing(?:\s+notes?)?)\s*(?:\*\*)?\s*$', re.I)
# the chapter's note texts, written after its last paragraph: never a box's
# or a stat block's own lines
_IMP_NOTEDEF_RE = re.compile(r'^\[\^[^\]]+\]:')
_IMP_LORE_RE = re.compile(r'^\*{2,3}lore\.?\*{2,3}$', re.I)


def _attr_quoted(value):
    """A block attribute value, quoted. parse_attrs reads straight quotes
    inside a value (`title="The "Silent" Door"`), so it is written as it is -
    a quoted title used to be dropped altogether - unless it holds what would
    read as the start of another attribute (` key="`), whose quotes are made
    curly. A fence header is one line: Word alt text over several lines put
    the rest under the header, where it read as a printed caption (bug hunt
    37.10), so line breaks become spaces."""
    value = ' '.join(value.split())
    if re.search(r'\s\w+=["\u201c\u201d]', value):
        out, open_ = [], True
        for ch in value:
            if ch == '"':
                out.append('\u201c' if open_ else '\u201d')
                open_ = not open_
            else:
                out.append(ch)
        value = ''.join(out)
        value = re.sub(r'(\s\w+)=', lambda m: m.group(1) + '\u2009=', value)
    return f'"{value}"'


def _imp_score_row(lines, i):
    """`~~~ table` at lines[i] holding only ability scores -> (row, end) or None.
    One row of `STR 11 (+0) | …`, or a row of names over a row of values."""
    if not lines[i].startswith('~~~ table'):
        return None
    j = i + 1
    rows = []
    while j < len(lines) and lines[j].strip() != '~~~':
        if lines[j].strip():
            rows.append(lines[j].strip())
        j += 1
    if j >= len(lines) or not rows or len(rows) > 2:
        return None
    # cells keep their emphasis now (a bold STR header): scores are read plain
    rows = [re.sub(r'(?<!\\)[*_]+', '', r) for r in rows]
    if len(rows) == 2:
        names = [c.strip() for c in rows[0].split('|')]
        vals = [c.strip() for c in rows[1].split('|')]
        if len(names) != len(vals):
            return None
        rows = [' | '.join(f'{n} {v}' for n, v in zip(names, vals))]
    cells = statblock._score_cells(rows[0])
    if not cells or sorted(c['name'].upper() for c in cells) != sorted(statblock.FIVE_E):
        return None
    return rows[0], j + 1


def _imp_name(line):
    m = statblock._BOLD_ONLY_RE.match(line)
    if not m:
        return False
    inner = m.group(1).strip().rstrip(':')
    return (inner not in statblock.KNOWN_SECTIONS and inner not in statblock.KNOWN_LABELS
            and not inner.endswith('.'))


def _imp_statblocks(lines, rep):
    out, i = [], 0
    while i < len(lines):
        found = _imp_score_row(lines, i)
        if not found:
            out.append(lines[i])
            i += 1
            continue
        row, after = found
        # back to the name: over the fields, the meta line and blank lines
        k = len(out)
        start = None
        while k > 0:
            ln = out[k - 1].strip()
            if not ln:
                k -= 1
                continue
            if _imp_name(ln):
                start = k - 1
                break
            if (statblock.classify(ln, 'head')['kind'] == 'fields'
                    or statblock._ITALIC_ONLY_RE.match(ln)):
                k -= 1
                continue
            break
        named = start is not None
        if start is None:
            start = k
        head = [ln.strip() for ln in out[start:] if ln.strip()]
        # a creature around it - its name, or its fields (AC, HP) over the
        # scores - or it is an ordinary table: a character-creation chapter's
        # STR..CHA table took the paragraphs after it into a stat block
        if not named and not any(statblock.classify(ln, 'head')['kind'] == 'fields'
                                 for ln in head):
            out.append(lines[i])
            i += 1
            continue
        del out[start:]
        # on to the end: the next name, a heading, a fence, a scene break or
        # the Lore paragraph that follows a creature
        j = after
        while j < len(lines):
            ln = lines[j].strip()
            if (_IMP_HEADING_RE.match(ln) or ln.startswith('~~~') or _IMP_LORE_RE.match(ln)
                    or SCENE_BREAK_RE.match(ln) or PART_RE.match(ln) or _imp_name(ln)
                    or _IMP_NOTEDEF_RE.match(ln)):
                break
            j += 1
        tail = [ln.strip() for ln in lines[after:j] if ln.strip()]
        out += ['', '~~~ statblock'] + head + [row] + tail + ['~~~', '']
        rep['statblocks'] = rep.get('statblocks', 0) + 1
        rep['tables'] = max(0, rep.get('tables', 0) - 1)
        i = j
    return out


def _imp_boxes(lines, rep):
    """A "Read Aloud" heading over its paragraphs -> `~~~ readaloud`; a
    "Pacing" one -> a note sidebar. Each runs to the next heading or block."""
    out, i = [], 0
    while i < len(lines):
        ra = _IMP_READALOUD_RE.match(lines[i].strip())
        pa = None if ra else _IMP_PACING_RE.match(lines[i].strip())
        if not (ra or pa):
            out.append(lines[i])
            i += 1
            continue
        j = i + 1
        while j < len(lines):
            ln = lines[j].strip()
            if (_IMP_HEADING_RE.match(ln) or ln.startswith('~~~')
                    or SCENE_BREAK_RE.match(ln) or PART_RE.match(ln)
                    or _IMP_NOTEDEF_RE.match(ln)):
                break
            j += 1
        paras = [ln.strip() for ln in lines[i + 1:j] if ln.strip()]
        if ra:
            # the heading is the box's label ("Read Aloud", "Read Aloud: The
            # Inn"), so it stays as written, as the title
            title = lines[i].strip().lstrip('#').strip().strip('*').strip()
            # a note cited in the heading: in the title attribute its marker
            # was never numbered and the note was lost (bug hunt 50.11), so it
            # goes to the end of the box's first paragraph
            refs = re.findall(r'\[\^[^\]\s]+\]', title)
            if refs:
                title = re.sub(r'\s*\[\^[^\]\s]+\]', '', title).strip().strip('*').strip()
                if paras:
                    paras[0] = paras[0] + ''.join(refs)
                else:
                    paras = [''.join(refs)]
            header = '~~~ readaloud' + (f' title={_attr_quoted(title)}' if title else '')
            rep['readalouds'] = rep.get('readalouds', 0) + 1
        else:
            header = f'~~~ sidebar title="{pa.group(1).title()}" style="note"'
            rep['notes_boxed'] = rep.get('notes_boxed', 0) + 1
        rep['subheads'] = max(0, rep.get('subheads', 0) - 1)
        body = []
        for k, p in enumerate(paras):
            body += ([''] if k else []) + [p]
        out += ['', header] + body + ['~~~', '']
        i = j
    return out


def game_blocks_from_import(lines, rep):
    """Find the game blocks in a Word import's Markdown lines (see above)."""
    return _imp_boxes(_imp_statblocks(lines, rep), rep)


def import_summary(rep):
    """Human-readable '…imported, …not imported' lines for a report dict."""
    if not rep:
        return '', ''
    got = []
    if rep.get('chapters'):
        got.append(f"{rep['chapters']} chapter" + ('s' if rep['chapters'] != 1 else ''))
    if rep.get('subheads'):
        got.append(f"{rep['subheads']} subhead" + ('s' if rep['subheads'] != 1 else ''))
    if rep.get('figures'):
        got.append(f"{rep['figures']} image" + ('s' if rep['figures'] != 1 else ''))
    if rep.get('tables'):
        got.append(f"{rep['tables']} table" + ('s' if rep['tables'] != 1 else ''))
    if rep.get('quotes'):
        got.append(f"{rep['quotes']} quotation" + ('s' if rep['quotes'] != 1 else ''))
    if rep.get('lists'):
        got.append(f"{rep['lists']} list item" + ('s' if rep['lists'] != 1 else ''))
    if rep.get('aligned'):
        got.append(f"{rep['aligned']} centred passage"
                   + ('s' if rep['aligned'] != 1 else ''))
    if rep.get('poems'):
        got.append(f"{rep['poems']} poem" + ('s' if rep['poems'] != 1 else ''))
    if rep.get('links_kept'):
        got.append(f"{rep['links_kept']} link" + ('s' if rep['links_kept'] != 1 else ''))
    if rep.get('notes'):
        got.append(f"{rep['notes']} note" + ('s' if rep['notes'] != 1 else '')
                   + ' (as endnotes)')
    if rep.get('breaks'):
        got.append(f"{rep['breaks']} passage" + ('s' if rep['breaks'] != 1 else '')
                   + ' with kept line breaks')
    if rep.get('page_breaks'):
        n = rep['page_breaks']
        got.append(f"{n} Word page break" + ('s' if n != 1 else '')
                   + ' (as scene breaks)')
    if rep.get('statblocks'):
        got.append(f"{rep['statblocks']} stat block" + ('s' if rep['statblocks'] != 1 else ''))
    if rep.get('readalouds'):
        got.append(f"{rep['readalouds']} read-aloud box"
                   + ('es' if rep['readalouds'] != 1 else ''))
    if rep.get('notes_boxed'):
        got.append(f"{rep['notes_boxed']} pacing note" + ('s' if rep['notes_boxed'] != 1 else ''))

    lost = []
    if rep.get('links'):
        n = rep['links']
        lost.append(f"{n} link kept its text but not the address" if n == 1
                    else f"{n} links kept their text but not the addresses")
    if rep.get('notes_lost'):
        n = rep['notes_lost']
        lost.append(f"{n} note reference had no readable text" if n == 1
                    else f"{n} note references had no readable text")
    if rep.get('images_failed'):
        lost.append(f"{rep['images_failed']} image"
                    + ('s' if rep['images_failed'] != 1 else '') + ' could not be read')
    return ', '.join(got), '; '.join(lost)
