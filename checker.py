"""Continuity checker — two-tier analysis of a parsed manuscript.

Tier 1: rule-based (stdlib only, no API cost).
Tier 2: LLM via Claude API (requires ANTHROPIC_API_KEY in environment).

Both tiers consume the dict returned by manuscript.parse_markdown() directly.
"""

import os
import re
import json
import html
import difflib
import collections
import threading
import unicodedata

from manuscript import MARKS as _MS_MARKS

# ---------------------------------------------------------------------------
# Shared utilities

_TAG_RE = re.compile(r'<[^>]+>')

# Two markers stand for a gap between words rather than for formatting: the line
# break between verses, and the divider between table cells. Stripping them like
# a <b> tag runs the words either side together — "Ada|Lovelace" becomes
# "AdaLovelace", which then reads as a brand-new capitalised name to the variant
# check and reaches the LLM summary in that state.
_GAP_RE = re.compile(r'<br\s*/?>|' + re.escape('<cell/>'))


def _plain(markup: str) -> str:
    """Strip ReportLab XML tags and unescape HTML entities to get plain text."""
    return html.unescape(_TAG_RE.sub('', _GAP_RE.sub(' ', markup)))


def _chapter_paras(chapter: dict) -> list:
    """Return plain-text strings for every readable block in a chapter."""
    texts = []
    for block in chapter['blocks']:
        if block[0] in ('para', 'subhead', 'section', 'subsection'):
            texts.append(_plain(block[1]))
        elif block[0] == 'doc_block':
            for sub in block[1]:
                texts.append(_plain(sub[1]))
    return texts


_NUMBERS = threading.local()


def _numbers(chapters):
    """`chapter_numbers` for the book being checked, worked out once: every
    location asked for it again, which was quadratic in a book of thousands of
    short chapters. Kept per thread (the server checks two books at once) and
    with the list itself, so its id can't be reused; `run_tier1` starts
    afresh, so a list changed between checks is counted again."""
    from manuscript import chapter_numbers
    held = getattr(_NUMBERS, 'held', None)
    if held is None or held[0] is not chapters or len(held[1]) != len(chapters):
        held = _NUMBERS.held = (chapters, chapter_numbers(chapters))
    return held[1]


def _num_label(parsed: dict, ch_idx: int) -> str:
    """'Chapter N' as the book prints it: an unnumbered chapter (`#*`, a
    prologue) takes no number, so counting by position called the first
    numbered chapter after a prologue Chapter 2."""
    n = _numbers(parsed['chapters'])[ch_idx]
    return f'Chapter {n}' if n is not None else 'Unnumbered chapter'


def _loc(ch_idx: int, chapter: dict, parsed: dict = None) -> str:
    title = chapter.get('title')
    label = _num_label(parsed, ch_idx) if parsed else f'Chapter {ch_idx + 1}'
    if title:
        label += f' · “{title}”'
    return label


# ---------------------------------------------------------------------------
# Tier 1 — rule-based checks

_STOPWORDS = {
    'about', 'after', 'also', 'away', 'back', 'been', 'before', 'both',
    'came', 'chapter', 'come', 'could', 'down', 'each', 'even', 'every',
    'from', 'have', 'here', 'into', 'just', 'know', 'like', 'made',
    'more', 'most', 'once', 'only', 'over', 'part', 'said', 'should',
    'some', 'still', 'such', 'than', 'that', 'them', 'then', 'there',
    'these', 'they', 'this', 'those', 'very', 'well', 'went', 'were',
    'what', 'when', 'where', 'which', 'while', 'will', 'with', 'would',
    'your',
}

# a word: letters of any script with their combining marks. A name opens with
# a capital and has no other: `[A-Z][a-z]` took no accented, Greek or Cyrillic
# letter, so `Éléonore` / `Éléonre` were never compared (bug hunt 43.13)
_WORD_RE = re.compile(r'(?:[^\W\d_]|[' + _MS_MARKS + r'])+')


def _cap_words(text):
    for m in _WORD_RE.finditer(text):
        w = unicodedata.normalize('NFC', m.group())
        letters = [c for c in w if c.isalpha()]
        if (len(letters) >= 3 and letters[0].isupper()
                and all(c.islower() for c in letters[1:])):
            yield w
# a sentence ends at . ! or ? - or just after a closing quote or bracket
# that follows one, so quoted dialogue is a sentence of its own
_SENT_SPLIT   = re.compile(r'(?<=[.!?])\s+|(?<=[.!?][”’"\'\)\]])\s+')


def _check_duplicate_titles(parsed: dict) -> list:
    issues = []
    seen: dict = {}
    for ch_idx, ch in enumerate(parsed['chapters']):
        title = (ch.get('title') or '').strip()
        if not title:
            continue
        key = title.lower()
        if key in seen:
            issues.append({
                'label':    f'Duplicate chapter title: “{title}”',
                'severity': 'warn',
                'detail':   (f'Same title used in both {_num_label(parsed, seen[key])} and '
                             f'{_num_label(parsed, ch_idx)}.'),
                'location': _loc(ch_idx, ch, parsed),
                'tier': 1,
            })
        else:
            seen[key] = ch_idx
    return issues


def _check_thin_chapters(parsed: dict) -> list:
    issues = []
    for ch_idx, ch in enumerate(parsed['chapters']):
        # A chapter's text can live entirely inside a document block — a poem, a
        # letter, a table — and in a collection of verse every chapter does.
        # Counting only loose paragraphs called all of them empty.
        has_text = any(
            b[0] == 'para'
            or (b[0] == 'doc_block' and any((sub[1] or '').strip() for sub in b[1]))
            # a picture or a designed page is content too, with no words of its own
            or (b[0] == 'doc_block' and len(b) > 2 and isinstance(b[2], dict)
                and b[2].get('_type') in ('figure', 'page') and (b[2].get('src') or '').strip())
            for b in ch['blocks'])
        if not has_text:
            issues.append({
                'label':    f'Empty chapter: {_loc(ch_idx, ch, parsed)}',
                'severity': 'warn',
                'detail':   'This chapter contains no paragraph text.',
                'location': _loc(ch_idx, ch, parsed),
                'tier': 1,
            })
    return issues


def _check_name_variants(parsed: dict) -> list:
    """Flag capitalized tokens with suspiciously similar spellings."""
    token_count: collections.Counter = collections.Counter()
    token_first_loc: dict = {}

    for ch_idx, ch in enumerate(parsed['chapters']):
        loc = None                  # worked out when a name needs it
        for para in _chapter_paras(ch):
            for word in _cap_words(para):
                if word.lower() in _STOPWORDS:
                    continue
                token_count[word] += 1
                if word not in token_first_loc:
                    if loc is None:
                        loc = _loc(ch_idx, ch, parsed)
                    token_first_loc[word] = loc

    # Only examine tokens that appear 2+ times to reduce sentence-start noise.
    # Every one of them: this was the first 200 seen, which a novel's sentence
    # openers and early names use up within a few chapters, so a name misspelt
    # later in the book was never looked at.
    candidates = [t for t, c in token_count.items() if c >= 2]
    order = {t: i for i, t in enumerate(candidates)}
    report = {}
    pairs = [tuple(sorted(p, key=order.get))                  # first seen first
             for p in _similar_pairs(candidates, _VARIANT_RATIO, report)]

    issues = []
    for a, b in sorted(pairs, key=lambda p: (order[p[0]], order[p[1]]))[:_MAX_VARIANTS]:
        issues.append({
            'label':    f'Name variant: “{a}” / “{b}”',
            'severity': 'warn',
            'detail':   (
                f'“{a}” appears {token_count[a]}×'
                f' (first at {token_first_loc[a]}); '
                f'“{b}” appears {token_count[b]}×'
                f' (first at {token_first_loc[b]}). '
                f'Possible misspelling of the same name.'
            ),
            'location': token_first_loc[a],
            'tier': 1,
        })
    if len(pairs) > _MAX_VARIANTS:
        issues.append({
            'label':    f'{len(pairs) - _MAX_VARIANTS} more name variants',
            'severity': 'info',
            'detail':   'Only the first are listed, in the order the names appear.',
            'location': '',
            'tier': 1,
        })
    if report.get('incomplete'):
        issues.append({
            'label':    'Name variants: not every name was compared',
            'severity': 'info',
            'detail':   ('The book has more different names than the check compares '
                         'in one go, so some spelling variants may not be listed.'),
            'location': '',
            'tier': 1,
        })
    return issues


_MAX_VARIANTS = 25
_VARIANT_RATIO = 0.85
_MAX_GROUP = 300
_MAX_CANDIDATES = 400_000
_MAX_KEYS = 1_000_000


def _deletions(word, k):
    """Every string `word` becomes with up to `k` letters deleted."""
    out, layer = {word}, {word}
    for _ in range(k):
        layer = {w[:i] + w[i + 1:] for w in layer for i in range(len(w))}
        out |= layer
    return out


def _similar_pairs(words, ratio, report=None):
    """The pairs whose lower-cased difflib ratio is at least `ratio` (0.85).

    Comparing every pair was millions of SequenceMatcher calls in a long book.
    But a ratio of 2M/(la+lb) >= 0.85 means the two words share M letters in
    order, and getting there deletes at most 0.26 of either word's letters
    (the lengths can't differ by more than ~26%). So each word is indexed by
    every string it becomes with up to 0.27 x its length deleted, and only
    words sharing such a key are measured. Words over 16 letters (rare, and a
    blow-up in keys) are measured against all.

    Past the key budget a word is still indexed by its one-letter deletions,
    which are few and find a one-letter variant; measured against all instead,
    1,500 unrelated names used up the candidate cap and a misspelling late in
    the book was never looked at (bug hunt 29.13). When the cap still cuts the
    check short, `report['incomplete']` says so.
    """
    index = collections.defaultdict(set)
    long_words = []
    keys = 0
    for w in words:
        low = w.lower()
        if len(low) > 16:
            long_words.append(w)
            continue
        # past the budget, one letter deleted at most: 10,000 different
        # 16-letter names made 25 million keys, gigabytes, at the full depth
        dels = _deletions(low, 1 if keys > _MAX_KEYS else int(0.27 * len(low)))
        keys += len(dels)
        for key in dels:
            index[key].add(w)
    # A key shared by hundreds of words says nothing about any two of them,
    # and expanding every such group to its pairs (10,000 look-alike tokens
    # made 50 million) could take all the memory there was: those groups are
    # passed over, and the candidates are capped, so the check always ends.
    maybe = set()
    for group in index.values():
        if 1 < len(group) <= _MAX_GROUP:
            g = sorted(group)
            maybe.update((a, b) for i, a in enumerate(g) for b in g[i + 1:])
            if len(maybe) > _MAX_CANDIDATES:
                if report is not None:
                    report['incomplete'] = True
                break
    for w in long_words:
        if len(maybe) > _MAX_CANDIDATES:
            if report is not None:
                report['incomplete'] = True
            break
        maybe.update(tuple(sorted((w, o))) for o in words if o != w)
    out, sm = [], difflib.SequenceMatcher(None)
    for a, b in maybe:
        al, bl = a.lower(), b.lower()
        if al == bl:
            continue
        sm.set_seqs(al, bl)
        # the quick ratios are upper bounds of the real one, and cheap
        if (sm.real_quick_ratio() >= ratio and sm.quick_ratio() >= ratio
                and sm.ratio() >= ratio):
            out.append((a, b))
    return out


def _check_pov_drift(parsed: dict) -> list:
    """Flag chapters whose pronoun distribution diverges from the book-wide dominant POV."""
    _HE_RE   = re.compile(r'\b(he|him|his)\b',             re.I)
    _SHE_RE  = re.compile(r'\b(she|her|hers)\b',           re.I)
    _THEY_RE = re.compile(r'\b(they|them|their|theirs)\b', re.I)

    def _counts(text):
        return (len(_HE_RE.findall(text)),
                len(_SHE_RE.findall(text)),
                len(_THEY_RE.findall(text)))

    chapter_data = []
    totals = [0, 0, 0]
    for ch_idx, ch in enumerate(parsed['chapters']):
        text = ' '.join(_chapter_paras(ch))
        c = _counts(text)
        chapter_data.append((ch_idx, ch, c))
        for i in range(3):
            totals[i] += c[i]

    book_total = sum(totals)
    if book_total < 20:
        return []

    labels = ['he/him/his', 'she/her/hers', 'they/them/their']
    book_dom = totals.index(max(totals))
    if totals[book_dom] / book_total < 0.55:
        return []  # no single dominant POV — might be omniscient/multi-POV by design

    issues = []
    for ch_idx, ch, c in chapter_data:
        ch_total = sum(c)
        if ch_total < 10:
            continue
        ch_dom = c.index(max(c))
        if ch_dom != book_dom and c[ch_dom] / ch_total > 0.60:
            issues.append({
                'label':    f'POV pronoun shift in {_loc(ch_idx, ch, parsed)}',
                'severity': 'warn',
                'detail':   (
                    f'Book-wide dominant: {labels[book_dom]}'
                    f' ({totals[book_dom]} uses,'
                    f' {round(100 * totals[book_dom] / book_total)} %). '
                    f'This chapter: {labels[ch_dom]}'
                    f' ({c[ch_dom]} uses,'
                    f' {round(100 * c[ch_dom] / ch_total)} %). '
                    f'Possible POV inconsistency.'
                ),
                'location': _loc(ch_idx, ch, parsed),
                'tier': 1,
            })
    return issues


def _check_repeated_sentences(parsed: dict) -> list:
    """Flag sentences (≥10 words) that appear verbatim in 2+ different chapters."""
    sentence_chapters: dict = collections.defaultdict(list)

    for ch_idx, ch in enumerate(parsed['chapters']):
        for para in _chapter_paras(ch):
            for sent in _SENT_SPLIT.split(para):
                words = sent.split()
                if len(words) < 10:
                    continue
                key = ' '.join(w.lower().strip('.,!?;:"\'') for w in words)
                if ch_idx not in sentence_chapters[key]:
                    sentence_chapters[key].append(ch_idx)

    issues = []
    for sent_key, ch_list in sentence_chapters.items():
        if len(ch_list) >= 2:
            titles = [_loc(idx, parsed['chapters'][idx], parsed) for idx in ch_list[:3]]
            display = sent_key[:72] + '…' if len(sent_key) > 72 else sent_key
            issues.append({
                'label':    f'Repeated sentence: “{display}”',
                'severity': 'warn',
                'detail':   (
                    f'Identical text in: {", ".join(titles)}'
                    f'{"…" if len(ch_list) > 3 else ""}. Possible copy-paste.'
                ),
                'location': titles[0],
                'tier': 1,
            })
    return issues[:10]


def run_tier1(parsed: dict) -> list:
    """Run all rule-based checks. Returns a list of issue dicts."""
    _NUMBERS.held = None
    issues = []
    issues += _check_thin_chapters(parsed)
    issues += _check_duplicate_titles(parsed)
    issues += _check_name_variants(parsed)
    issues += _check_pov_drift(parsed)
    issues += _check_repeated_sentences(parsed)
    return issues


# ---------------------------------------------------------------------------
# Tier 2 — LLM analysis via Claude

_DEFAULT_MODEL = 'claude-haiku-4-5-20251001'

_SYSTEM_PROMPT = """\
You are a professional continuity editor reviewing a book manuscript.
Analyze the chapter summaries and identify continuity issues such as:
- Character physical description contradictions across chapters
- Timeline or chronology contradictions
- Location or setting description conflicts
- Character name, role, or relationship inconsistencies
- Any other notable continuity problems a copyeditor would flag

Respond ONLY with a valid JSON array. Each element must be an object with:
  "label": short title (max 80 chars)
  "detail": clear explanation citing which chapters conflict
  "location": e.g. "Chapter 2 vs. Chapter 5"

If you find no issues, return an empty array: []
Do not include markdown fencing, explanation, or anything outside the JSON array.\
"""


EXCERPT_WORDS = 150        # of each chapter, sent to Claude (the report page says so)


def _build_summary(parsed: dict, words_per_chapter: int = EXCERPT_WORDS) -> str:
    lines = [f'{len(parsed["chapters"])} chapters total\n']
    for ch_idx, ch in enumerate(parsed['chapters']):
        part = ch.get('part')
        if part:
            part_label = f'Part {part["number"]}'
            if part.get('title'):
                part_label += f': {part["title"]}'
            lines.append(f'[{part_label}]')
        title = ch.get('title') or '(untitled)'
        lines.append(f'{_num_label(parsed, ch_idx)}: {title}')
        paras = _chapter_paras(ch)
        if paras:
            excerpt = ' '.join(' '.join(paras).split()[:words_per_chapter])
            lines.append(excerpt)
        else:
            lines.append('(no content)')
        lines.append('')
    return '\n'.join(lines)


def run_tier2(parsed: dict, api_key: str) -> list:
    """Run LLM-based continuity analysis. Returns a list of issue dicts."""
    model = os.environ.get('CONTINUITY_MODEL', _DEFAULT_MODEL)

    try:
        import anthropic
    except ImportError:
        return [{
            'label':    'anthropic package not installed',
            'severity': 'info',
            'detail':   'Run: pip install anthropic  (then restart the app)',
            'location': '',
            'tier': 2,
        }]

    summary = _build_summary(parsed)
    user_msg = f'Manuscript summary:\n\n{summary}\n\nIdentify all continuity issues.'

    try:
        # the page waits for this: a minute, one retry, then say so
        client = anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=1)
        response = client.messages.create(
            model=model,
            max_tokens=2048,
            system=_SYSTEM_PROMPT,
            messages=[{'role': 'user', 'content': user_msg}],
        )
        raw = ''.join(b.text for b in response.content if b.type == 'text').strip()
        # Tolerate accidental markdown fencing
        raw = re.sub(r'^```(?:json)?\s*', '', raw, flags=re.MULTILINE)
        raw = re.sub(r'\s*```$',          '', raw, flags=re.MULTILINE)
        findings = json.loads(raw)
        issues = []
        for f in findings:
            if isinstance(f, dict) and 'label' in f:
                issues.append({
                    'label':    str(f.get('label', ''))[:120],
                    'severity': 'warn',
                    'detail':   str(f.get('detail', '')),
                    'location': str(f.get('location', '')),
                    'tier': 2,
                })
        return issues
    except Exception as exc:
        return [{
            'label':    'Claude analysis failed',
            'severity': 'info',
            'detail':   f'{type(exc).__name__}: {exc}',
            'location': '',
            'tier': 2,
        }]
