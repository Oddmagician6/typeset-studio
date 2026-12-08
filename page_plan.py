"""The page plan (#75b-2): a book's designed pages in order, as a storyboard.

The manuscript stays the one record of where things go. A plan is read out of
it and written back into it, and only its `~~~ page src="…"` fences move:

    split(text)   -> [item]   each {'kind': 'page', 'src', 'side', 'text'}
                              or {'kind': 'text', 'text'} (everything else,
                              word for word: headings, typed prose, other
                              blocks, kept as one locked piece between pages)
    join(items)   -> text     the pieces again, a blank line between each

`split` reads fences the way `manuscript.parse_markdown` does (any line that
starts with ~~~ opens a block, or closes the one that is open; a backslash
before it makes it text), and `plan_of` checks the result against the parser
itself, so a manuscript the plan can't read the same way is never rewritten.

`layout` works out which printed page each design lands on, as the engine sets
them (`engine.BookDoc.handle_flowable`'s SideBreak): the first page is a right
one, a spread opens on a left page, `side=` asks for one, and a blank page
goes in where that takes one.
"""

import re

FENCE_RE = re.compile(r'^\s*~~~(.*)$')
def _attrs(text):
    """A fence's attributes as the book reads them (`manuscript.parse_attrs`):
    straight or curly quotes, and a value's ` word\\="` read back as ` word="`.
    A copy of the pattern kept here missed that, and Page Plan refused a
    placement the typesetter read (bug hunt 49.13)."""
    import manuscript
    return manuscript.parse_attrs(text)
_SIDES = {'right': 'right', 'recto': 'right', 'left': 'left', 'verso': 'left'}

# Picture-book page counts (#75b-2): KDP prints no fewer than 24 pages; 32 is
# the classic book; a picture book much past 48 is a different kind of book.
# Printers fold sheets in fours (offset printers in eights), so the count
# wants to be a multiple of 4.
PB_MIN, PB_MAX, PB_STEP = 24, 48, 4


def _header(line):
    """(type, attrs) of a fence's opening line."""
    m = FENCE_RE.match(line)
    parts = (m.group(1) if m else '').strip().split(None, 1)
    if not parts:
        return '', {}
    return parts[0].lower(), _attrs(parts[1]) if len(parts) > 1 else {}


def side_of(attrs):
    return _SIDES.get(str((attrs or {}).get('side', '')).strip().lower(), 'any')


def _block_end(lines, i, kind, fence_ahead):
    """(j, closed) for the block opening on line i: j its closing fence's line
    when closed, else the line the parser ends it at.

    A block runs to its closing ~~~, or - its ~~~ missing - to the next
    opening fence, a chapter heading or the end, where the parser closes it.
    Read to the chapter, the heading and the chapter's prose went into the
    page piece, and taking the page off the plan deleted the chapter."""
    import manuscript
    n = len(lines)
    j = i + 1
    while j < n:
        m = FENCE_RE.match(lines[j])
        if m:
            return j, not m.group(1).strip()
        if manuscript.CHAPTER_RE.match(lines[j]) and not fence_ahead[j] and not (
                kind == 'statblock' and not any(s.strip() for s in lines[i + 1:j])):
            return j, False
        j += 1
    return j, False


def _openings(lines):
    """The lines that open a block, read as `split` (and the parser) read them."""
    import manuscript
    fence_ahead = manuscript.closed_ahead(lines)
    out, i, n = [], 0, len(lines)
    while i < n:
        if FENCE_RE.match(lines[i]):
            out.append(i)
            j, closed = _block_end(lines, i, _header(lines[i])[0], fence_ahead)
            i = j + 1 if closed else j
            continue
        i += 1
    return out


def split(text):
    """The manuscript as pieces: each page fence, and the text between them."""
    lines = (text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    items, buf = [], []

    def flush():
        # a text piece without the blank lines around it; nothing but blank
        # lines is no piece at all
        while buf and not buf[0].strip():
            buf.pop(0)
        while buf and not buf[-1].strip():
            buf.pop()
        if buf:
            items.append({'kind': 'text', 'text': '\n'.join(buf)})
        buf.clear()

    import manuscript
    fence_ahead = manuscript.closed_ahead(lines)
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if FENCE_RE.match(line):
            kind, attrs = _header(line)
            j, closed = _block_end(lines, i, kind, fence_ahead)
            if closed:
                block, nxt = lines[i:j + 1], j + 1
            else:
                # one left open gets its closing line: moved ahead of another
                # fence, it would take that one's opening line as its own
                # close and swallow the page
                block, nxt = lines[i:j], j
                while len(block) > 1 and not block[-1].strip():
                    block.pop()
                block.append('~~~')
            # a page fence that names no design is the book's own text, as the
            # typesetter reads it (manuscript: a plain block); counted as an
            # empty placement, it made every page plan edit look unsafe
            if kind == 'page' and (attrs.get('src') or '').strip():
                flush()
                items.append({'kind': 'page', 'src': (attrs.get('src') or '').strip(),
                              'side': side_of(attrs), 'text': '\n'.join(block)})
            else:
                buf.extend(block)
            i = nxt
            continue
        buf.append(line)
        i += 1
    flush()
    return items


def rename(text, old, new, key=lambda s: s):
    """The manuscript with every page fence that places `old` placing `new`
    instead, nothing else touched. `key` compares names (wrap_design.page_name)."""
    lines = (text or '').split('\n')
    changed = False
    # the opening fences as the parser reads them: toggled open/shut, a page
    # fence after a block left open read as that block's close, and the
    # rename missed a placement the book still printed (bug hunt 47.1)
    plain = [ln.rstrip('\r') for ln in lines]
    for i in _openings(plain):
        line = lines[i]
        kind, attrs = _header(line)
        if kind == 'page' and key(attrs.get('src', '')) == key(old):
            # the src the reader found, by the same pattern (a value may hold
            # quotes of the other kind: `src="The “Map” Page"`); written back
            # straight
            # (the last, as the reader takes the last of a repeated attribute)
            import manuscript
            ms = [m for m in manuscript._ATTR_RE.finditer(line)
                  if (m.group(1) or m.group(3)) == 'src']
            m = ms[-1] if ms else None
            if m:
                lines[i] = (line[:m.start()] + f'src="{manuscript.attr_value_md(new)}"'
                            + line[m.end():])
                changed = True
    return '\n'.join(lines) if changed else text


def join(items):
    """The pieces back into one manuscript."""
    text = '\n\n'.join(it['text'] for it in items if it.get('text', '').strip())
    return text + '\n' if text else ''


def fence(src, side='any'):
    """A new page fence."""
    import manuscript
    s = f' side="{side}"' if side in ('left', 'right') else ''
    return f'~~~ page src="{manuscript.attr_value_md(src)}"{s}\n~~~'


def readable(text, items=None):
    """Whether `split` reads the manuscript's page fences as the parser does:
    the same pages, in the same order (a page fence swallowed by a note, say,
    would otherwise be moved by the plan while the book ignores it)."""
    import manuscript, engine
    items = split(text) if items is None else items
    mine = [it['src'] for it in items if it['kind'] == 'page']
    try:
        theirs = engine.page_blocks(manuscript.parse_markdown(text, smartquotes=False))
    except Exception:
        return False
    return mine == theirs


def outline(text):
    """The book apart from its page placements: each chapter's title and how
    many other blocks it holds. A plan edit only moves page fences, so this
    must come out the same - checked before a rewrite, so a piece read wrong
    (a chapter carried inside a page piece) can never take text with it."""
    import manuscript
    out, part = [], None
    for ch in manuscript.parse_markdown(text, smartquotes=False)['chapters']:
        others = [b for b in ch['blocks'] if not (
            b[0] == 'doc_block' and len(b) >= 3 and b[2].get('_type') == 'page'
            and (b[2].get('src') or '').strip())]
        if ch.get('part') and ch['part'] is not part:
            # which part each piece is in: a page moved above a part marker
            # could take the part's other pages out of it (bug hunt 47.2)
            part = ch['part']
            # and whether it has anything in it: a part left empty is kept
            # now (bug hunt 52.6), so the marker alone no longer tells
            out.append(('=== part', part.get('number'), part.get('title'),
                        bool(ch.get('part_only'))))
        out.append((ch.get('title'), len(others)))
    return [o for o in out if o != (None, 0)]


def layout(items, designs, find, is_spread):
    """Where each piece lands: [{'item': i, 'pages': [n, …]}] plus the blank
    pages a design's side puts in ({'blank': n, 'why': …}), in page order, and
    the page count. `find(designs, name)` and `is_spread(design)` are
    wrap_design's. Text has no known length, so numbering stops at the first
    piece of it (`known` False from there)."""
    slots, p, known = [], 1, True
    for i, it in enumerate(items):
        if it['kind'] != 'page':
            known = False
            slots.append({'item': i, 'pages': []})
            continue
        if not known:
            slots.append({'item': i, 'pages': []})
            continue
        d = find(designs, it['src'])
        if d is not None and is_spread(d):
            if p % 2 == 1:
                slots.append({'blank': p, 'why': 'a spread opens on a left page'})
                p += 1
            slots.append({'item': i, 'pages': [p, p + 1]})
            p += 2
            continue
        want = it.get('side', 'any')
        if (want == 'right' and p % 2 == 0) or (want == 'left' and p % 2 == 1):
            slots.append({'blank': p, 'why': f'this page asks for a {want}-hand page'})
            p += 1
        slots.append({'item': i, 'pages': [p]})
        p += 1
    return slots, (p - 1 if known else None)


def count_problem(pages):
    """What is wrong with a picture book's page count, or ''."""
    if pages is None:
        return ''
    if pages < PB_MIN:
        return (f'{pages} pages: a picture book needs at least {PB_MIN} '
                f'(KDP\'s minimum); {PB_MIN - pages} more to go')
    if pages > PB_MAX:
        return (f'{pages} pages: longer than a picture book usually runs '
                f'({PB_MIN}-{PB_MAX}); fine for a longer illustrated book')
    if pages % PB_STEP:
        more = PB_STEP - pages % PB_STEP
        return (f'{pages} pages: printers fold picture books in fours, so add {more} '
                f'page{"s" if more > 1 else ""} (or take {pages % PB_STEP} away) to make '
                f'{pages + more}')
    return ''


# ---- art across the fold ------------------------------------------------------------
# On a perfect-bound paperback the middle of a spread disappears into the
# binding: glue takes the spine edge and the page curves into it. A picture or
# drawing that crosses the fold loses its middle; a flat colour doesn't matter.
FOLD_ZONE = 0.375          # inches each side of the fold that the binding eats


def art_across_fold(design, trim_w, trim_h):
    """Whether a spread has a picture or drawing reaching into the binding
    zone from both sides of the fold (a flat colour field is left alone)."""
    import wrap_design
    if not wrap_design.is_spread(design):
        return False
    g = wrap_design.design_geometry(design, trim_w, trim_h)
    fold = g['spine_x']
    for el in (design or {}).get('elements', []):
        if not isinstance(el, dict) or el.get('hidden') \
                or el.get('type') not in ('image', 'vector'):
            continue
        try:
            x, y, w, h = wrap_design.el_rect(g, el)
        except Exception:
            continue
        if w > 0 and x < fold - 0.01 and x + w > fold + 0.01:
            return True
    return False
