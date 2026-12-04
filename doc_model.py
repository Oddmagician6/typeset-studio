"""Editor document model  <->  canonical Markdown.

This is the round-trip layer under a structured (WYSIWYG) editor: the editor maps
its contenteditable DOM to/from the *document model* defined here, and the model
serializes to the same light Markdown convention that ``manuscript.parse_markdown``
already consumes -> PDF / EPUB / preview unchanged. The engine stays the single
owner of typography; this module only carries structure + emphasis.

Guarantee (validated by ``test_doc_model.py`` over the sample + every real
manuscript, and proven in the serialization spike before this was built):

    ENGINE FIDELITY   parse_markdown(md) == parse_markdown(to_markdown(from_markdown(md)))
    MODEL STABILITY   from_markdown(md)  == from_markdown(to_markdown(from_markdown(md)))

The first parse normalizes (smart quotes, hard-wrap line-joining), so these are
fixed-point properties, not raw-string equality -- editing then re-rendering never
changes the typeset output, and re-opening a saved manuscript never drifts.

Document model
--------------
A document is a list of blocks. Each block is a plain JSON-able dict:

    {"type": "chapter",  "title": str | None,          # "# ..."   title stored raw
                         "byline": str | None,          # "# Title | Author" anthology byline
                         "unnumbered": True,            # only on "#* ..." — no chapter number
                         "tagline": str}                # only when set: "#> ..." under the title
    {"type": "part",     "title": str | None}          # "=== ..." title stored raw
    {"type": "subhead",  "runs": [run, ...],           # "## ..."
                         "level": 3 | 4}                # only on "### ..." / "#### ..."
    {"type": "para",     "runs": [run, ...]}           # a paragraph
    {"type": "scene"}                                   # scene break
    {"type": "docblock", "block_type": str,            # "" for a plain ~~~ fence
                         "attrs": {key: value, ...},    # ordered as authored
                         "children": [para, ...]}       # each child is a para block

    run = {"text": str, "bold": bool, "italic": bool,  # emphasis is non-nesting
           "link": str}                                 # "" outside a link
    note run = {..., "text": label, "note": True}       # an endnote reference
                                                        # `[^label]`; never merged
    index run = {..., "text": term, "index": True}      # an index marker
                                                        # `{index: term}`; never merged
    anchor run = {..., "text": name, "anchor": True}    # a link target `{#name}`
    pageref run = {..., "text": name, "pageref": True}  # `{page: name}`; both never merged

Chapter and part titles are stored raw (no smartening / emphasis) to mirror the
engine; subheads and paragraphs carry smartened text with emphasis runs.

Literal emphasis / marker characters
------------------------------------
The convention has no escape syntax, so a paragraph a writer *types* literally --
"5 * 3", a ``snake_case`` name, a line starting ``#`` or ``~~~`` -- could re-parse
as emphasis or structure. ``to_markdown`` emits a backslash escape ONLY when the
literal text would otherwise re-parse as something other than itself (see
``_escape_plain``), so real-world prose serializes with zero backslashes. Fully
supporting a *deliberately* typed literal ``*word*`` or line-start marker also
needs the matching (backward-compatible) unescape in ``manuscript`` -- see the
roadmap; it is not required for any existing manuscript.
"""

import re

import manuscript


# Bold-italic, then bold, then italic — mirroring manuscript._inline's
# substitution order. Emphasis does not nest arbitrarily in this convention, so a
# flat run list is faithful; the one combination that exists, ***bold italic***,
# is carried on a single run with both flags set.
_BOLDITAL_RE = re.compile(manuscript.BOLDITAL_EITHER)
_BOLD_RE = re.compile(r'\*\*(.+?)\*\*')
_ITALIC_STAR = re.compile(r'(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)')
_ITALIC_UNDER = re.compile(manuscript.ITALIC_UNDER)   # word-edge only (36.5)


# ---------------------------------------------------------------------------
# Escape layer. A backslash escapes a literal emphasis char; escaped chars are
# parked on private-use codepoints so the emphasis regexes never see them, then
# restored to literals. No manuscript contains a backslash, so this is inert on
# existing content.
# ---------------------------------------------------------------------------

_BSL = chr(92)                 # a single backslash
_PARK_STAR = chr(0xE000)
_PARK_UNDER = chr(0xE001)
_PARK_BSL = chr(0xE002)
_PARK_BRK = chr(0xE003)
_PARK_NOTE = chr(0xE004)       # stands in for one `[^label]` during emphasis
_PARK_BRACE = chr(0xE005)
_PARK_INDEX = chr(0xE006)      # stands in for one `{index: term}` likewise
_PARK_ANCHOR = chr(0xE007)     # ... one `{#name}`
_PARK_PAGE = chr(0xE008)       # ... one `{page: name}`
_PARK_RBRK = chr(0xE009)       # a literal `]`, escaped in a link's words (36.4)
_MARK_SPLIT = re.compile('([' + _PARK_NOTE + _PARK_INDEX + _PARK_ANCHOR + _PARK_PAGE + '])')


def _escape_marks(text):
    """A literal `{index:`, `{#` or `{page:` escaped, so it reads back as text."""
    return (text.replace('{index:', _BSL + '{index:')
                .replace('{#', _BSL + '{#')
                .replace('{page:', _BSL + '{page:'))


# A literal private-use character the parser itself uses (a glyph a font maps
# there) is carried as _PARK_LIT plus the character moved up 0x100, so it is
# never read as a stand-in: a literal U+E004 took a note's place (44.10).
_PARK_LIT = chr(0xE01C)
_RESERVED_RE = re.compile('[' + chr(0xE000) + '-' + chr(0xE009)
                          + chr(0xE01C) + '-' + chr(0xE01F) + ']')
_LIT_RE = re.compile(_PARK_LIT + '([' + chr(0xE100) + '-' + chr(0xE109)
                     + chr(0xE11C) + '-' + chr(0xE11F) + '])')


def _park_escapes(text):
    text = _RESERVED_RE.sub(lambda m: _PARK_LIT + chr(ord(m.group()) + 0x100), text)
    text = text.replace(_BSL + _BSL, _PARK_BSL)      # \\  -> literal backslash
    text = text.replace(_BSL + '*', _PARK_STAR)      # \*  -> literal *
    text = text.replace(_BSL + '_', _PARK_UNDER)     # \_  -> literal _
    text = text.replace(_BSL + '[', _PARK_BRK)       # \[  -> literal [
    text = text.replace(_BSL + '{', _PARK_BRACE)     # \{  -> literal {
    text = text.replace(_BSL + ']', _PARK_RBRK)      # \]  -> literal ]
    return text


def _restore_escapes(text):
    text = (text.replace(_PARK_STAR, '*')
                .replace(_PARK_UNDER, '_')
                .replace(_PARK_BRK, '[')
                .replace(_PARK_BRACE, '{')
                .replace(_PARK_RBRK, ']')
                .replace(_PARK_BSL, _BSL))
    return text      # (a literal _PARK_LIT pair is undone by _parse_inline)


def _unlit(m):
    return chr(ord(m.group(1)) - 0x100)


def _escape_all(text):
    """Escape every literal emphasis char (used inside emphasis spans)."""
    return _escape_marks(text.replace(_BSL, _BSL + _BSL)
                             .replace('*', _BSL + '*')
                             .replace('_', _BSL + '_')
                             .replace('[', _BSL + '['))


def _escape_plain(text):
    """Escape a plain run only if leaving it bare would re-parse as emphasis.

    The empirically-correct minimal rule: don't reason char-by-char about the
    engine's guards (fragile, and coupled to exact regex behaviour) -- just ask
    whether the literal text survives a parse unchanged. If it does, emit it bare.
    Quote-independent, so we probe with smartquotes off.
    """
    escaped_bsl = text.replace(_BSL, _BSL + _BSL)
    if _parse_inline(escaped_bsl, smartquotes=False) == [_run(text)]:
        return escaped_bsl
    return _escape_marks(escaped_bsl.replace('*', _BSL + '*')
                                    .replace('_', _BSL + '_')
                                    .replace('[', _BSL + '['))


# ---------------------------------------------------------------------------
# Inline: Markdown emphasis  <->  runs
# ---------------------------------------------------------------------------

def _run(text, bold=False, italic=False, link=""):
    return {"text": text, "bold": bold, "italic": italic, "link": link}


def _note_run(label, bold=False, italic=False):
    r"""An endnote reference. A run of its own, so a literal `\[^label]` (a plain
    run whose text happens to read "[^label]") can never be mistaken for one —
    run text alone cannot tell the two apart. The key is only present on note
    runs, so a note-free model is exactly what it was before references existed."""
    return {"text": label, "bold": bold, "italic": italic, "link": "", "note": True}


def _index_run(term, bold=False, italic=False):
    """An index marker `{index: term}` (#74 Phase 5a). A run of its own for the
    reason a note is: a literal `\\{index: x}` is a plain run that reads the
    same, and only the key tells them apart. It prints nothing; `text` is the
    term as written."""
    return {"text": term, "bold": bold, "italic": italic, "link": "", "index": True}


def _anchor_run(name, bold=False, italic=False):
    """A link target `{#name}` (#74 Phase 5b): prints nothing, names its spot."""
    return {"text": name, "bold": bold, "italic": italic, "link": "", "anchor": True}


def _pageref_run(name, bold=False, italic=False):
    """A page reference `{page: name}` (#74 Phase 5b): prints that spot's page."""
    return {"text": name, "bold": bold, "italic": italic, "link": "", "pageref": True}


def _is_mark(run):
    """A note reference, an index marker, a link target or a page reference:
    a run that is never merged."""
    return bool(run.get("note") or run.get("index") or run.get("anchor")
                or run.get("pageref"))


def _parse_inline(text, smartquotes=True):
    """Smarten (optional), then split into emphasis runs.

    Links are carved out first: a target may contain ``_`` or ``*``, which the
    emphasis passes would otherwise eat. Each run carries the link it sits in
    (``""`` for ordinary text), so emphasis inside a link survives.

    Note references are then swapped for a placeholder — what the engine does
    with its own marker — so a reference inside ``**bold**`` comes out as a
    bold note run, and the emphasis passes see exactly what the engine's do.
    """
    text = _park_escapes(text)
    if smartquotes:
        text = manuscript._smarten(text)

    out = []
    pos = 0
    for m in manuscript.LINK_RE.finditer(text):
        if m.start() > pos:
            out.extend(_note_runs(text[pos:m.start()]))
        for r in _note_runs(m.group(1)):       # a link's words can be indexed
            r["link"] = _restore_escapes(m.group(2))
            out.append(r)
        pos = m.end()
    if pos < len(text):
        out.extend(_note_runs(text[pos:]))
    for r in out:                    # literal private-use chars back, last of all
        r["text"] = _LIT_RE.sub(_unlit, r["text"])
        if r.get("link"):
            r["link"] = _LIT_RE.sub(_unlit, r["link"])
    return _coalesce(out)


def _note_runs(text):
    """Emphasis runs for a link-free stretch, with its note references and
    index markers split out."""
    labels, terms, anchor_names, page_names = [], [], [], []

    def park(m):
        labels.append(m.group(1))
        return _PARK_NOTE

    def park_index(m):
        terms.append(m.group(1))
        return _PARK_INDEX

    def park_into(names, mark):
        def one(m):
            names.append(m.group(1))
            return mark
        return one

    text = manuscript.NOTE_REF_RE.sub(park, text)
    text = manuscript.INDEX_RE.sub(park_index, text)
    text = manuscript.ANCHOR_RE.sub(park_into(anchor_names, _PARK_ANCHOR), text)
    text = manuscript.PAGE_RE.sub(park_into(page_names, _PARK_PAGE), text)
    if not labels and not terms and not anchor_names and not page_names:
        return _emphasis_runs(text)
    out = []
    queue, index_queue = iter(labels), iter(terms)
    anchors, pages = iter(anchor_names), iter(page_names)
    for r in _emphasis_runs(text):
        for piece in _MARK_SPLIT.split(r["text"]):
            if piece == _PARK_NOTE:
                out.append(_note_run(next(queue), r["bold"], r["italic"]))
            elif piece == _PARK_INDEX:
                out.append(_index_run(_restore_escapes(next(index_queue)),
                                      r["bold"], r["italic"]))
            elif piece == _PARK_ANCHOR:
                out.append(_anchor_run(next(anchors), r["bold"], r["italic"]))
            elif piece == _PARK_PAGE:
                out.append(_pageref_run(next(pages), r["bold"], r["italic"]))
            elif piece:
                out.append(dict(r, text=piece))
    return out


_SPAN_OPEN, _SPAN_CLOSE = '', ''
_SPAN_LIT = chr(0xE01D)   # follows a literal _SPAN_OPEN in the text (33.7)
_SPAN_RE = re.compile(_SPAN_OPEN + r'(\d+)' + _SPAN_CLOSE)


def _emphasis_pass(pieces, rx, bold, italic):
    """One emphasis pass as the engine makes it (manuscript `_inline`): at
    every level of the spans earlier passes made, a match holding a whole span
    but never starting or ending inside one. Pieces are text and
    (bold, italic, pieces) spans. Split at the spans instead,
    `*before **bold** after*` read back with its outer asterisks (29.12)."""
    spans, flat = [], []
    for p in pieces:
        if isinstance(p, str):
            # the text's own sentinel, marked so it never reads as a span
            flat.append(p.replace(_SPAN_OPEN, _SPAN_OPEN + _SPAN_LIT))
            continue
        spans.append((p[0], p[1], _emphasis_pass(p[2], rx, bold, italic)))
        flat.append(f'{_SPAN_OPEN}{len(spans) - 1}{_SPAN_CLOSE}')
    flat = ''.join(flat)

    def text(t):
        return t.replace(_SPAN_OPEN + _SPAN_LIT, _SPAN_OPEN)

    def unflat(chunk):
        out, pos = [], 0
        for m in _SPAN_RE.finditer(chunk):
            if m.start() > pos:
                out.append(text(chunk[pos:m.start()]))
            out.append(spans[int(m.group(1))])
            pos = m.end()
        if pos < len(chunk):
            out.append(text(chunk[pos:]))
        return out

    out, pos = [], 0
    for m in manuscript.emph_finditer(rx, flat):
        if m.start() > pos:
            out.extend(unflat(flat[pos:m.start()]))
        inner = m.group(1) if m.group(1) is not None else m.group(2)
        out.append((bold, italic, unflat(inner)))
        pos = m.end()
    if pos < len(flat):
        out.extend(unflat(flat[pos:]))
    return out


def _flatten_spans(pieces, bold, italic, runs):
    for p in pieces:
        if isinstance(p, str):
            if p:
                runs.append(_run(p, bold=bold, italic=italic))
        else:
            _flatten_spans(p[2], bold or p[0], italic or p[1], runs)
    return runs


def _emphasis_runs(text):
    """Split one link-free stretch into bold/italic runs."""
    # ***both*** first, so the ** pass cannot claim the first two stars of a
    # *** marker and strand the third as literal text; then **, *, _
    pieces = _emphasis_pass([text], _BOLDITAL_RE, True, True)
    pieces = _emphasis_pass(pieces, _BOLD_RE, True, False)
    pieces = _emphasis_pass(pieces, _ITALIC_STAR, False, True)
    pieces = _emphasis_pass(pieces, _ITALIC_UNDER, False, True)
    runs = _coalesce(_flatten_spans(pieces, False, False, []))
    for r in runs:                                       # parked -> literal chars
        r["text"] = _restore_escapes(r["text"])
    return runs


def _coalesce(runs):
    """Merge adjacent runs with identical emphasis (keeps the model canonical)."""
    out = []
    for r in runs:
        if (out and out[-1]["bold"] == r["bold"]
                and out[-1]["italic"] == r["italic"]
                and out[-1].get("link", "") == r.get("link", "")
                and not _is_mark(out[-1]) and not _is_mark(r)):
            out[-1]["text"] += r["text"]
        else:
            out.append(dict(r))
    return [r for r in out if r["text"]]


_EMPH_MARK = {(True, True): "***", (True, False): "**", (False, True): "*"}
# Other spellings of italic and bold-italic, for when the usual ones collide with
# a neighbour: italic `*red*` straight before `**blue**` writes `*red***blue**`,
# which reads back as `*red` and a bold `*blue`; `_red_**blue**` does not.
_ALT_MARKS = ({}, {(True, True): "___", (False, True): "_"},
              {(True, True): "___"}, {(False, True): "_"})


def _emph_md(group, force_escape=False, marks=None):
    r"""Serialize runs sharing one emphasis as a single span.

    Runs only sit side by side with the same emphasis when a note reference
    splits them, and they have to share one marker pair: `**a**` + `**[^n]**`
    would join into `**a****[^n]**`, which does not read back. A reference is
    written bare — its label is `[\w-]`, with nothing in it to escape.
    """
    key = (group[0]["bold"], group[0]["italic"])
    mark = (marks or {}).get(key) or _EMPH_MARK.get(key, "")
    parts = []
    for r in group:
        if r.get("note"):
            parts.append(f"[^{r['text']}]")
        elif r.get("index"):
            # the term is written bare (a marker is set aside before emphasis
            # is read), but for the characters that would end it early (a
            # bare `]` too: the term then failed to read as one, 44.8)
            parts.append("{index: " + (r["text"].replace(_BSL, _BSL + _BSL)
                                                .replace('{', _BSL + '{')
                                                .replace('[', _BSL + '[')
                                                .replace(']', _BSL + ']')) + "}")
        elif r.get("anchor"):                  # a name is `[\w-]`: nothing to escape
            parts.append("{#" + r["text"] + "}")
        elif r.get("pageref"):
            parts.append("{page: " + r["text"] + "}")
        elif mark or force_escape:
            parts.append(_escape_all(r["text"]))
        else:
            parts.append(_escape_plain(r["text"]))
    return mark + "".join(parts) + mark


def _label_md(md):
    """A link's words with each `]` escaped: bare, it ended the label early and
    the whole link printed as text (`[Map [draft]](url)`, bug hunt 36.4). Only
    words can hold one here - a note or anchor has none, and an index term's
    is escaped already (an odd run of backslashes before it, bug hunt 44.8)."""
    return re.sub(r'(?<!\\)((?:\\\\)*)\]', lambda m: m.group(1) + _BSL + ']', md)


def _emit_runs(runs, force_escape=False, marks=None):
    parts = []
    i = 0
    while i < len(runs):
        link = runs[i].get("link", "")
        j = i
        while j < len(runs) and runs[j].get("link", "") == link:
            j += 1
        inner = []
        k = i
        while k < j:                                 # one span per emphasis
            m = k
            while (m < j and runs[m]["bold"] == runs[k]["bold"]
                   and runs[m]["italic"] == runs[k]["italic"]):
                m += 1
            inner.append(_emph_md(runs[k:m], force_escape, marks))
            k = m
        parts.append(f"[{_label_md(''.join(inner))}]({link})" if link else "".join(inner))
        i = j
    return "".join(parts)


def _runs_to_md(runs):
    """Serialize runs back to Markdown. _italic_ normalizes to *italic*.

    Consecutive runs sharing a link are wrapped in one `[…](target)`, so a link
    whose text is partly bold round-trips as a single link rather than two.

    `_escape_plain` asks whether a run survives a parse *on its own*, which is
    not enough: two runs can each be safe alone and still collide once joined —
    a plain "*" followed by an italic "*y*" concatenates to "**y*", which
    re-reads as bold. So the assembled line is checked as a whole, and if it no
    longer parses back to the runs we started with, it is re-emitted with every
    plain run fully escaped. Escaping can't help two emphasis spans whose markers
    run together, so each other spelling of the markers is tried in turn too.
    """
    want = _coalesce([dict(r) for r in runs])
    for marks in _ALT_MARKS:
        for force in (False, True):
            md = _emit_runs(runs, force, marks)
            if _parse_inline(md, smartquotes=False) == want:
                return md
    # one emphasis round another (`*before **bold** after*`), which side by
    # side spans can't spell: `*before *` doesn't close (bug hunt 29.12)
    for force in (False, True):
        md = _emit_nested(runs, force)
        if md is not None and _parse_inline(md, smartquotes=False) == want:
            return md
    return _emit_runs(runs, force_escape=True)


def _emit_nested(runs, force_escape):
    """A stretch of runs sharing italics (or bold) with others inside it that
    add the other emphasis, written as the outer mark round the inner spans.
    A link is nested on its own inside its brackets, so the marks never cross
    them (`[*a **b** c*](url)`, bug hunt 36.1). Mirrors doc_model.js emitNested."""
    out, i = [], 0
    while i < len(runs):
        link = runs[i].get("link", "")
        j = i
        while j < len(runs) and runs[j].get("link", "") == link:
            j += 1
        if link:
            body = _nest_spans([dict(r, link="") for r in runs[i:j]], force_escape)
            out.append(f"[{_label_md(body)}]({link})")
        else:
            out.append(_nest_spans(runs[i:j], force_escape))
        i = j
    return "".join(out)


def _nest_spans(runs, force_escape):
    out, i = [], 0
    while i < len(runs):
        r = runs[i]
        key = ("italic" if r["italic"] and not r["bold"]
               else "bold" if r["bold"] and not r["italic"] else "")
        j = i
        if key:
            while j < len(runs) and runs[j][key]:
                j += 1
        stretch = runs[i:max(j, i + 1)]
        if key and len(stretch) > 1:
            inner = [dict(x, **{key: False}) for x in stretch]
            mark = "*" if key == "italic" else "**"
            out.append(mark + _emit_runs(inner, force_escape) + mark)
        else:
            out.append(_emit_runs(stretch, force_escape))
        i += len(stretch)
    return "".join(out)


def _table_row(text, smartquotes):
    """A table row's runs. The typesetter splits a row into cells on `|` before
    it reads any emphasis, so each cell is read on its own here too: read whole,
    `a_b | c_d` turned into an italic `b | c` and came back as `a*b | c*d`."""
    runs = []
    for i, cell in enumerate(text.split('|')):
        if i:
            runs.append(_run('|'))
        runs.extend(_parse_inline(cell, smartquotes))
    return _coalesce(runs)


def _table_row_md(runs):
    """A table row back to Markdown, a cell at a time (see _table_row)."""
    cells = [[]]
    for r in runs:
        if _is_mark(r):
            cells[-1].append(r)
            continue
        for j, piece in enumerate(r["text"].split('|')):
            if j:
                cells.append([])
            if piece:
                cells[-1].append(dict(r, text=piece))
    return '|'.join(_runs_to_md(c) for c in cells)


def _in_block(line, name_ok=False):
    r"""A line inside a fenced block, guarded if it would end the block:
    `\~~~` is text, where a bare `~~~` closed the block early, and `\# …`
    where a chapter heading now closes a block whose fence is missing.
    `name_ok`: a stat block's first line, where `# Name` is its name."""
    if manuscript.DOCBLOCK_RE.match(line) or (
            not name_ok and manuscript.CHAPTER_RE.match(line)):
        return _BSL + line
    return line


def _statblock_line(runs):
    """A stat block line back to its source: plain runs are the source text
    itself, so they are written as they are, with no escaping. Emphasis put on
    by the editor is written as markers."""
    if all(not r["bold"] and not r["italic"] and not r.get("link")
           and not _is_mark(r) for r in runs):
        return "".join(r["text"] for r in runs)
    # a note, index marker, anchor or page reference is written as its marker:
    # its text alone is only the label, and the reference was lost. A link is
    # written `[label](address)`: its label alone lost the address.
    def one(r):
        text = _emph_md([r]) if (r["bold"] or r["italic"] or _is_mark(r)) else r["text"]
        if not r.get("link"):
            return text
        if not (r["bold"] or r["italic"] or _is_mark(r)):
            # plain words are literal: a backslash before a bracket is the
            # writer's, so it is doubled, or `A\]` came back `A]` (45.6)
            text = re.sub(r'(\\+)(?=[\[\]])', lambda m: m.group(1) * 2, text)
            text = text.replace('[', _BSL + '[')     # (_emph_md escapes its own)
        return f'[{_label_md(text)}]({r["link"]})'  # a bare `]` ended it (44.9)
    return "".join(one(r) for r in runs)


def _block_collision(line):
    """True if a paragraph line would be mistaken for a structural block.

    The predicate is a fact about the grammar, so it lives with the grammar; the
    Word importer asks the same question before emitting a line of body text.
    """
    return manuscript.block_collision(line)


# ---------------------------------------------------------------------------
# Markdown  ->  document model
# ---------------------------------------------------------------------------

def from_markdown(raw, smartquotes=True):
    """Parse canonical Markdown into the editor document model (list of blocks)."""
    lines = raw.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    blocks = []
    para_buf = []

    in_block = False
    block_children = []
    block_para_buf = []
    block_type = ''
    block_attrs = {}
    tag_ok = False                     # the line after `# Title` may be `#> …`

    def flush_para():
        nonlocal para_buf
        if para_buf:
            joined = ' '.join(s.strip() for s in para_buf).strip()
            if joined:
                blocks.append({"type": "para",
                               "runs": _parse_inline(joined, smartquotes)})
            para_buf = []

    def flush_block_para():
        nonlocal block_para_buf
        if block_para_buf:
            if block_type == 'poem':
                # Verse: each source line is a line; the group is one stanza.
                lines = [{"runs": _parse_inline(s.strip(), smartquotes)}
                         for s in block_para_buf if s.strip()]
                if lines:
                    block_children.append({"type": "stanza", "lines": lines})
            elif block_type == 'statblock':
                # A stat block's source is kept exactly as written, one plain
                # run per line: its formats use `___` rules, `::` and `|` that
                # the emphasis layer would rewrite, and `--- Actions` must still
                # be a section after an edit. statblock.py reads the lines.
                # Its blank lines are kept too (one for a run of them): they
                # are what keeps a names line apart from a values line that
                # would otherwise be read as one ability table.
                prev_blank = True
                for s in block_para_buf:
                    if s.strip():
                        block_children.append({"type": "para",
                                               "runs": [_run(s.strip())]})
                        prev_blank = False
                    elif not prev_blank:
                        block_children.append({"type": "para", "runs": []})
                        prev_blank = True
                while block_children and block_children[-1]["runs"] == [] \
                        and block_type == 'statblock':
                    block_children.pop()
            elif block_type == 'table':
                for s in block_para_buf:                 # one row per line
                    if s.strip():
                        block_children.append(
                            {"type": "para", "runs": _table_row(s.strip(), smartquotes)})
            elif block_type in manuscript.LINE_BLOCKS:
                # One line = one child (a list item, or a line of an aligned block)
                for s in block_para_buf:
                    if s.strip():
                        block_children.append(
                            {"type": "para",
                             "runs": _parse_inline(s.strip(), smartquotes)})
            else:
                joined = ' '.join(s.strip() for s in block_para_buf).strip()
                if joined:
                    block_children.append({"type": "para",
                                           "runs": _parse_inline(joined, smartquotes)})
            block_para_buf = []

    def close_block():
        nonlocal in_block, block_children, block_type, block_attrs
        flush_block_para()
        blocks.append({"type": "docblock", "block_type": block_type,
                       "attrs": dict(block_attrs), "children": list(block_children)})
        block_children = []
        block_type = ''
        block_attrs = {}
        in_block = False

    fence_ahead = manuscript.closed_ahead(lines)
    for li, line in enumerate(lines):
        # `#> …` right after a chapter heading is its tagline (mirrors manuscript)
        if tag_ok and not in_block and line.strip():
            tag_ok = False
            m_tag = manuscript.TAGLINE_RE.match(line)
            if m_tag:
                if m_tag.group(1).strip():
                    blocks[-1]["tagline"] = m_tag.group(1).strip()
                continue

        # A leading backslash guarding a block marker => literal paragraph text.
        if not in_block and line[:1] == _BSL and _block_collision(line[1:]):
            if para_buf and manuscript.NOTE_DEF_RE.match(para_buf[0]):
                flush_para()         # it ends a note, as in manuscript (44.3)
            para_buf.append(line[1:])
            continue

        if not in_block:
            m_part = manuscript.PART_RE.match(line)
            if m_part:
                flush_para()
                blocks.append({"type": "part",
                               "title": m_part.group(1).strip() or None})
                continue

        m_doc = manuscript.DOCBLOCK_RE.match(line)
        if m_doc and in_block and m_doc.group(1).strip():
            close_block()                        # its ~~~ is missing (as manuscript)
        if m_doc:
            if in_block:
                close_block()
            else:
                flush_para()
                block_type, block_attrs = manuscript._parse_block_header(m_doc.group(1))
                in_block = True
            continue

        if in_block and manuscript.CHAPTER_RE.match(line) and not fence_ahead[li] and not (
                block_type == 'statblock' and not any(s.strip() for s in block_para_buf)):
            close_block()                        # a chapter: the ~~~ is missing

        if in_block:
            if line[:1] == _BSL and (manuscript.DOCBLOCK_RE.match(line[1:])
                                     or manuscript.CHAPTER_RE.match(line[1:])):
                line = line[1:]                  # `\~~~`, `\# `: text (see _in_block)
            if line.strip() == '' and block_type != 'statblock':
                flush_block_para()
            else:
                block_para_buf.append(line)
            continue

        m_un = manuscript.UNNUMBERED_RE.match(line)
        m_ch = m_un or manuscript.CHAPTER_RE.match(line)
        m_sub = manuscript.heading_match(line)
        if m_ch:
            flush_para()
            title, byline = manuscript._split_byline(m_ch.group(1))
            block = {"type": "chapter", "title": title, "byline": byline}
            if m_un:                       # only carried when set, so a plain
                block["unnumbered"] = True  # chapter model stays as it was
            blocks.append(block)
            tag_ok = True
            continue
        if manuscript.SCENE_BREAK_RE.match(line):
            flush_para()
            blocks.append({"type": "scene"})
            continue
        if m_sub:
            flush_para()
            block = {"type": "subhead", "runs": _parse_inline(m_sub[1], smartquotes)}
            level = manuscript.HEADING_KINDS.index(m_sub[0]) + 2
            if level > 2:                  # only carried when not `##`
                block["level"] = level
            blocks.append(block)
            continue
        if line.strip() == '':
            flush_para()
        else:
            # `[^label]: …` starts an endnote's text. The model keeps it as an
            # ordinary paragraph (it needs no special meaning here) but must not
            # let it merge with the line above: a run of definitions would come
            # back as one paragraph, and re-parsing would swallow all but the
            # first into it.
            if manuscript.NOTE_DEF_RE.match(line):
                flush_para()
            para_buf.append(line)

    if in_block:
        close_block()
    flush_para()
    return blocks


# ---------------------------------------------------------------------------
# Document model  ->  Markdown
# ---------------------------------------------------------------------------

def to_markdown(blocks):
    """Serialize the editor document model back to canonical Markdown."""
    out = []
    for b in blocks:
        t = b["type"]
        if t == "chapter":
            title = b["title"] or ""
            byline = b.get("byline")
            mark = "#* " if b.get("unnumbered") else "# "
            title = manuscript.escape_title_pipes(title)
            if byline:                    # `# | Author` while the title is empty
                out.append(mark + (title + manuscript.BYLINE_SEP if title else '| ')
                           + byline)
            else:
                out.append(mark + title)
            if b.get("tagline"):
                out.append("#> " + b["tagline"])
        elif t == "part":
            out.append("=== " + (b["title"] or ""))
        elif t == "subhead":
            out.append("#" * b.get("level", 2) + " " + _runs_to_md(b["runs"]))
        elif t == "para":
            line = _runs_to_md(b["runs"])
            if _block_collision(line):                   # guard a would-be marker
                line = _BSL + line
            out.append(line)
        elif t == "scene":
            out.append("* * *")
        elif t == "docblock":
            header = "~~~"
            if b["block_type"]:
                header += " " + b["block_type"]
                for k, v in b["attrs"].items():
                    header += f' {k}="{manuscript.attr_value_md(v)}"'
            out.append(header)
            kids = b["children"]
            if b["block_type"] == "poem":
                for i, stanza in enumerate(kids):        # stanzas of verse lines
                    if i > 0:
                        out.append("")                   # blank line between stanzas
                    for ln in stanza["lines"]:
                        out.append(_in_block(_runs_to_md(ln["runs"])))
            elif b["block_type"] == "statblock":
                for i, kid in enumerate(kids):           # source lines, as written
                    out.append(_in_block(_statblock_line(kid["runs"]), name_ok=i == 0))
            elif b["block_type"] == "table":
                for kid in kids:                         # one row per line
                    out.append(_in_block(_table_row_md(kid["runs"])))
            elif b["block_type"] in manuscript.LINE_BLOCKS:
                for kid in kids:                         # one item/line per line
                    out.append(_in_block(_runs_to_md(kid["runs"])))
            else:
                for i, kid in enumerate(kids):
                    out.append(_in_block(_runs_to_md(kid["runs"])))
                    if i < len(kids) - 1:
                        out.append("")                   # blank line between paras
            out.append("~~~")
        else:
            raise ValueError(f"unknown block type: {t!r}")
        out.append("")                                   # blank line between blocks
    return "\n".join(out)
