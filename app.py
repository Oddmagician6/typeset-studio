"""Typeset Studio - local web app.

Run:  python app.py   (a browser tab opens at http://127.0.0.1:5050, or the next
      free port if 5050 is taken)

This is a single-user tool meant to run on your own machine. Presets live as
plain JSON files in ./presets so you can clone one per customer and tweak it.
"""

import io
import os
import re
import sys
import json
import math
import base64
import hashlib
import shutil
import logging
import time
import tempfile
import threading
import uuid
import traceback
import webbrowser
import contextlib
import copy
from datetime import datetime, timedelta

# Verbose in development; quiet in a frozen/installed build (the packaged app
# shows a console window, so keep it to warnings/errors there).
logging.basicConfig(
    level=logging.WARNING if getattr(sys, 'frozen', False) else logging.DEBUG,
    format='%(asctime)s %(levelname)s %(message)s')

from flask import (Flask, request, redirect, url_for, render_template,
                   send_from_directory, abort, flash, jsonify, Response)
from werkzeug.utils import secure_filename

import engine
import epub
import fixed_epub
import manuscript
import checker
import matter
import ornaments
import page_plan
import statblock
import wrap_convert
import wrap_design

HERE = os.path.dirname(os.path.abspath(__file__))
IS_FROZEN = getattr(sys, 'frozen', False)


def resource_path(*parts):
    """Path to a read-only bundled asset (works under PyInstaller and in dev)."""
    base = getattr(sys, '_MEIPASS', HERE)
    return os.path.join(base, *parts)


def _user_data_root():
    """Writable per-user data directory.

    In dev (running from source) this is the repo folder, so behaviour and any
    existing data are unchanged. When frozen into an installed app it is a
    per-user app-data folder, because the install location is read-only.
    """
    if not IS_FROZEN:
        return HERE
    if os.name == 'nt':
        base = os.environ.get('APPDATA') or os.path.expanduser('~')
    elif sys.platform == 'darwin':
        base = os.path.join(os.path.expanduser('~'), 'Library', 'Application Support')
    else:
        base = os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'Typeset Studio')


DATA_DIR = _user_data_root()

# read-only bundled assets
TEMPLATE_DIR = resource_path('templates')
STATIC_DIR   = resource_path('static')
SAMPLE       = resource_path('sample', 'sample.md')

# writable, user-editable data — presets/covers/fonts are edited in-app, so they
# live under DATA_DIR (seeded from the bundled defaults on first run), not in the
# read-only install location.
PRESET_DIR    = os.path.join(DATA_DIR, 'presets')
COVER_DIR     = os.path.join(DATA_DIR, 'covers')
COVER_ASSET_DIR = os.path.join(COVER_DIR, 'assets')   # background art + emblems/logos
FONT_DIR      = os.path.join(DATA_DIR, 'fonts')
FIGURE_DIR    = os.path.join(DATA_DIR, 'figures')     # interior illustrations
OUT_DIR       = os.path.join(DATA_DIR, 'out')
UPLOAD_DIR    = os.path.join(DATA_DIR, 'uploads')
PROJECT_DIR   = os.path.join(DATA_DIR, 'projects')
PROJECT_MS_DIR = os.path.join(PROJECT_DIR, 'manuscripts')
HISTORY_DIR   = os.path.join(PROJECT_DIR, 'history')   # one folder per project
COVER_THUMB_DIR = os.path.join(OUT_DIR, '_cover_thumbs')   # cached gallery-picker tiles
PROJECT_THUMB_DIR = os.path.join(OUT_DIR, '_project_thumbs')  # cached project cards (page 1 of last PDF)
for d in (PRESET_DIR, COVER_DIR, COVER_ASSET_DIR, FONT_DIR, FIGURE_DIR, OUT_DIR, UPLOAD_DIR,
          PROJECT_DIR, PROJECT_MS_DIR, HISTORY_DIR, COVER_THUMB_DIR, PROJECT_THUMB_DIR):
    os.makedirs(d, exist_ok=True)


# ------------------------------------------------------------ damaged files
class DamagedFile(Exception):
    """A file in the data folder the app can't use, said in plain words.

    Raised by `read_json` (and by anything else that finds a file it can't
    read); the error page names the file and what is wrong with it, rather
    than a bare "Internal Server Error".
    """
    def __init__(self, path, problem):
        self.path, self.problem = path, problem
        super().__init__(f'{data_path(path)} {problem}')


def data_path(path):
    """`path` as the writer would find it: inside the data folder when it is."""
    for root in (DATA_DIR, os.path.dirname(PROJECT_DIR)):
        try:
            rel = os.path.relpath(path, root)
        except ValueError:          # another drive
            continue
        if not rel.startswith('..'):
            return rel.replace(os.sep, '/')
    return path


def exc_words(exc):
    """An exception for a flash or a check: a file error in a writer's words,
    with its file inside the data folder - its str() carried the absolute path
    (bug hunt 32.11). The log keeps the full traceback."""
    if isinstance(exc, OSError):
        # a rename's blocked file is its destination (filename2), not the
        # temporary source (bug hunt 33.12)
        name = getattr(exc, 'filename2', None) or getattr(exc, 'filename', None)
        where = f' ({data_path(name)})' if name else ''
        return os_problem(exc) + where
    return str(exc)


_JSON_KINDS = {list: 'a list', str: 'a piece of text', int: 'a number',
               float: 'a number', bool: 'a yes/no value', type(None): 'nothing ("null")'}


_BOMS = ((b'\xef\xbb\xbf', 'utf-8'), (b'\xff\xfe\x00\x00', 'utf-32-le'),
         (b'\x00\x00\xfe\xff', 'utf-32-be'), (b'\xff\xfe', 'utf-16-le'),
         (b'\xfe\xff', 'utf-16-be'))


def _decode_text(raw):
    """A text file's words, whatever it was saved as.

    Read as UTF-8 with bad bytes replaced, a Windows-1252 file (Notepad's
    "ANSI", older Word "Save as text") lost every accent and curly quote, a
    UTF-16 one ("Unicode" in Notepad) came out as noise, and a UTF-8 file with
    a byte-order mark started with an invisible character that stopped its
    first `# Chapter` line being a chapter. A mark names the encoding; then
    UTF-8 if it is valid, else Windows-1252.
    """
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            return raw[len(bom):].decode(enc, errors='replace')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('cp1252', errors='replace')


def read_json(path):
    """The JSON object (a dict) in `path`, or `DamagedFile` saying what is wrong.

    A missing file is the caller's to handle (FileNotFoundError). Forgiving where
    the meaning is clear: a byte-order mark, or Windows-1252 text from a file
    hand-edited in Notepad, read as the writer meant them.
    """
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise DamagedFile(path, f"can't be opened: {os_problem(exc)}.")
    if not raw.strip(b' \t\r\n\0'):
        raise DamagedFile(path, 'is empty - it was cut off while being saved '
                                '(a crash, a power cut or a full disk).')
    text = _decode_text(raw)
    try:
        data = json.loads(text)
    except ValueError as exc:
        where = f'line {exc.lineno}, column {exc.colno}' if hasattr(exc, 'lineno') else ''
        cut = not text.rstrip().endswith('}')     # every settings file ends with one
        raise DamagedFile(path, (
            f'stops part-way through ({where}) - it was cut off while being saved.'
            if cut else f'is not valid JSON at {where} ({exc.msg}) - '
                        'perhaps it was edited by hand.'))
    if not isinstance(data, dict):
        raise DamagedFile(path, f'holds {_JSON_KINDS.get(type(data), "something else")} '
                                'where a set of settings should be.')
    return data


def os_problem(exc):
    """What an OSError means, in a writer's words."""
    import errno
    n = getattr(exc, 'errno', None)
    if n == errno.ENOSPC or getattr(exc, 'winerror', None) in (39, 112):
        return 'the disk is full'
    if n == errno.EROFS:
        return 'the disk is read-only'
    if isinstance(exc, PermissionError) or n == errno.EACCES:
        if exc.filename and os.path.isdir(exc.filename):
            return 'there is a folder where a file should be'
        return (('Windows' if os.name == 'nt' else 'the system') + ' refused access - the '
                'file may be read-only, or open in another program (OneDrive or a backup '
                'tool syncing it)')
    if isinstance(exc, FileNotFoundError):
        return 'it is not there'
    return exc.strerror or str(exc)


# what each kind of settings file is, where it lives, and how to talk about it
DAMAGE_KINDS = {'book': ('a book', 'PROJECT_DIR'),
                'style': ('a style', 'PRESET_DIR'),
                'cover': ('a cover template', 'COVER_DIR')}


def _damage_dir(kind):
    return globals()[DAMAGE_KINDS[kind][1]]


def _damaged_as(kind, ident, read, *args):
    """`read(*args)`, a DamagedFile from it told which book, style or cover it
    is - so the error page can offer to repair or delete that one."""
    try:
        return read(*args)
    except DamagedFile as exc:
        exc.kind, exc.ident = kind, secure_filename(ident)
        raise


def damaged_files(*kinds):
    """Every settings file of these kinds that can't be read: [{kind, id, file,
    problem}]. The lists skip them; the list pages name them with this, so a
    broken book doesn't simply vanish."""
    out = []
    for kind in kinds or DAMAGE_KINDS:
        folder = _damage_dir(kind)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for fn in names:
            if not fn.endswith('.json'):
                continue
            try:
                _READERS[kind](os.path.join(folder, fn))
            except DamagedFile as exc:
                out.append({'kind': kind, 'id': fn[:-5], 'file': data_path(exc.path),
                            'problem': exc.problem})
            except OSError:
                pass
    return out


_TYPE_WORDS = {dict: 'a group of settings', list: 'a list', str: 'a piece of text',
               float: 'a number', bool: 'a yes/no value', type(None): 'nothing ("null")'}


def _type_of(v):
    if isinstance(v, bool):
        return bool
    if isinstance(v, (int, float)):
        return float
    return type(v)


def _misfits(data, ref, pre=''):
    """The settings in `data` of a different kind from the same ones in `ref`
    (a number where a group of settings belongs...): [(dotted key, value, ref value)]."""
    out = []
    for k, rv in ref.items():
        if k not in data:
            continue
        v = data[k]
        if _type_of(v) is not _type_of(rv):
            out.append((pre + k, v, rv))
        elif isinstance(rv, dict) and rv:
            out += _misfits(v, rv, pre + k + '.')
    return out


def _fit(ref, data):
    """`data` over `ref`, keeping `ref`'s value wherever `data` has one of the
    wrong kind - how a damaged style or cover is repaired."""
    out = json.loads(json.dumps(ref))
    for k, v in data.items():
        if k not in ref:
            out[k] = v
        elif _type_of(v) is not _type_of(ref[k]):
            continue
        elif isinstance(v, dict) and ref[k]:
            out[k] = _fit(ref[k], v)
        else:
            out[k] = v
    return out


# What kind of value each of a book's settings is, where the pages show it as
# it is (a name that was a number took the whole Projects page down). Drawn
# from every book written by 1.0.0-1.3.0; a setting missing here isn't checked.
BOOK_TEXT = ('name', 'title', 'subtitle', 'author', 'publisher', 'year', 'language',
             'preset',
             'manuscript_file', 'manuscript_type', 'cover_file', 'cover_mode',
             'cover_template', 'cover_color', 'cover_collection', 'cover_kicker',
             'cover_accent', 'cover_epigraph', 'cover_studio', 'format', 'front_matter',
             'created', 'updated', 'last_pdf', 'last_epub', 'last_print_package',
             'last_package_scope', 'last_screen_pdf', 'built', 'build_started',
             'package_started')
BOOK_FLAGS = ('include_toc', 'smartquotes', 'right_hand_starts', 'cover_overlay', 'press',
              'screen_pdf', 'index_statblocks', 'index_cr', 'link_pages', 'bleed',
              'picture_book')
# the book flags that are on when a book doesn't say: the index options (#74
# Phase 5a) and the page after an in-book link (Phase 5b)
ON_FLAGS = ('index_statblocks', 'index_cr', 'link_pages')


def _shape_ref(kind):
    if kind == 'book':
        return {**{k: '' for k in BOOK_TEXT}, **{k: False for k in BOOK_FLAGS},
                **{k: '' for k in matter.KEYS}, **PRINT_DEFAULTS}
    if kind == 'style':
        return DEFAULTS
    # a design family's own block is a group, whatever is in it
    return {**COVER_DEFAULTS, **{b: {} for b in FAMILY_BLOCKS.values()}}


# The settings every style and cover template written by 1.0.0-1.3.0 has (and
# the ones the bundled files and the fixtures all have): without them the pages
# that show a style or cover fail, so a file lacking one was edited by hand.
REQUIRED = {
    'style': ('trim trim.w trim.h margins margins.top margins.bottom margins.inside '
              'margins.outside font_family font_files font_files.regular font_files.bold '
              'font_files.italic body body.size body.leading body.indent body.justify '
              'body.hyphenate chapter chapter.start chapter.sink chapter.show_number '
              'chapter.number_format chapter.number_size chapter.title_size '
              'chapter.after_title chapter.open_style chapter.leadin_words '
              'chapter.dropcap_lines part_divider part_divider.show_number '
              'part_divider.number_format part_divider.number_size part_divider.title_size '
              'part_divider.sink document_block document_block.frame document_block.indent '
              'document_block.font_size document_block.first_indent '
              'document_block.space_around document_block.header_size '
              'document_block.dateline_style scene_break scene_break.type scene_break.glyph '
              'scene_break.size scene_break.gap scene_break.image running_head '
              'running_head.show running_head.caps running_head.size running_head.gap folio '
              'folio.show folio.position folio.size folio.gap folio.hide_on_opener').split(),
    'cover': ('fonts fonts.display fonts.serif fonts.italic palette palette.bg_top '
              'palette.bg_bottom palette.gold palette.teal palette.ink palette.muted border '
              'border.color border.inset border.gap border.line border.corner '
              'border.corner_line collection collection.size collection.tracking '
              'collection.color collection.top collection.bottom kicker kicker.size '
              'kicker.tracking kicker.color kicker.y title title.size title.leading '
              'title.tracking title.color title.y accent accent.size accent.tracking '
              'accent.color accent.gap ornament ornament.color ornament.size '
              'ornament.spacing ornament.rule ornament.rule_len ornament.gap epigraph '
              'epigraph.size epigraph.leading epigraph.tracking epigraph.color '
              'epigraph.width epigraph.top studio studio.size studio.tracking studio.color '
              'studio.y').split(),
    'book': [],
}


def _lacks(data, kind):
    """The required settings (REQUIRED) that `data` doesn't have."""
    out = []
    for dotted in REQUIRED[kind]:
        node = data
        for part in dotted.split('.'):
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            node = node[part]
        if node is None and not any(dotted.startswith(m + '.') for m in out):
            out.append(dotted)
    return out


def _read_shaped(kind, path):
    data = read_json(path)
    bad = _misfits(data, _shape_ref(kind))
    gone = [] if bad else _lacks(data, kind)
    if gone:
        more = f' (and {len(gone) - 6} more)' if len(gone) > 6 else ''
        raise DamagedFile(path, 'is missing settings every ' + DAMAGE_KINDS[kind][0][2:] +
                          ' has: ' + ', '.join(f'“{k}”' for k in gone[:6]) + more +
                          ' - perhaps it was edited by hand.')
    if bad:
        said = '; '.join(f'“{k}” is {_TYPE_WORDS.get(_type_of(v), "something else")} where '
                         f'{_TYPE_WORDS.get(_type_of(rv), "something else")} should be'
                         for k, v, rv in bad[:4])
        more = f' (and {len(bad) - 4} more)' if len(bad) > 4 else ''
        raise DamagedFile(path, f'has settings of the wrong kind: {said}{more} - '
                                'perhaps it was edited by hand.')
    return data


def read_style(path):
    """A style's settings (`read_json`), refused if any is of the wrong kind:
    every page that shows a style reads them without checking."""
    return _read_shaped('style', path)


def read_book(path):
    """A book's settings, checked as `read_style` checks a style's."""
    return _read_shaped('book', path)


def read_cover(path):
    """A cover template's settings, checked as `read_style` checks a style's."""
    return _read_shaped('cover', path)


_READERS = {'book': lambda p: read_book(p), 'style': lambda p: read_style(p),
            'cover': lambda p: read_cover(p)}


def salvage_json(path):
    """Whatever settings can still be read out of a damaged file: a dict, maybe
    empty. Every settings file is written by `json.dumps(indent=2)`, one top-level
    key per line, so a file cut short keeps every setting before the cut."""
    try:
        with open(path, 'rb') as f:
            text = _decode_text(f.read()).replace('\0', '')
    except OSError:
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        pass
    try:
        # a whole object with junk after it: everything before the junk is good
        data, _end = json.JSONDecoder().raw_decode(text.lstrip())
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    lines = text.splitlines()
    starts =[i for i, ln in enumerate(lines) if ln.startswith('  "')]
    for i in [len(lines)] + starts[::-1]:    # the longest run of whole settings first
        head = '\n'.join(lines[:i]).rstrip().rstrip(',')
        try:
            data = json.loads(head + '\n}')
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return {}


def _read_version():
    """This build's version, from the VERSION file the installer also reads.

    One file, three readers — app, `.iss`, `make-installer.bat` — so a release
    cannot ship calling itself something the installer disagrees with.
    """
    for base in (HERE, DATA_DIR):
        try:
            v = open(os.path.join(base, 'VERSION'), encoding='utf-8').read().strip()
            if v:
                return v
        except OSError:
            continue
    try:
        return open(resource_path('VERSION'), encoding='utf-8').read().strip()
    except OSError:
        return '0.0.0'


APP_VERSION = _read_version()

# Where a new release announces itself. Releases are published on the studio's
# public site repo, which carries *several* products — so this reads the whole
# release list and keeps only the ones tagged for this app, rather than asking
# for "latest" and being told about somebody else's release. GitHub's API needs
# no key for a public repo. Point this at a JSON file of your own
# ({"version": "1.3.0", "url": "…"}) if you'd rather not use GitHub at all.
UPDATE_FEED = ('https://api.github.com/repos/Oddmagician6/Ashforge-Studio-LLC'
               '/releases?per_page=100')   # GitHub's largest page: other products share it
UPDATE_PAGE = 'https://github.com/Oddmagician6/Ashforge-Studio-LLC/releases'
# Tags look like `typeset-studio-v1.2.0`; a bare `v1.2.0` is accepted too, so a
# repo dedicated to this app alone would work without changing anything.
UPDATE_TAG_RE = re.compile(r'^(?:typeset[-_ ]?studio[-_ ]?)?v?(\d+(?:\.\d+)*)$', re.I)
# Off unless asked for. This app's promise is that it runs on your machine and
# talks to nobody; a version check is still a network call, so it is the user's
# to switch on. Flip this to True to make new installs check by default.
UPDATE_CHECK_DEFAULT = False
UPDATE_INTERVAL = 86400          # at most one check a day
UPDATE_RETRY = 3600              # after a failed one (offline), try again in an hour
SETTINGS_PATH = os.path.join(DATA_DIR, 'settings.json')


def load_settings():
    """The settings, for reading. Anything wrong with the file reads as no
    settings; a change goes through settings_change(), which never writes over
    a file it could not read."""
    try:
        return _read_settings()
    except (OSError, ValueError):
        return {}


def _read_settings():
    """The settings file as a dict ({} when there is none). Raises OSError
    when it can't be read and ValueError when it isn't a settings object. A
    byte-order mark (a file saved by Notepad) is fine."""
    try:
        with open(SETTINGS_PATH, encoding='utf-8-sig') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError('settings.json does not hold a settings object')
    return data


def _atomic_write_text(path, text):
    """Write a file so that an interrupted write cannot destroy the old one.

    A plain `open(path, 'w')` truncates first: a crash, a full disk or a killed
    process between that and the write leaves an empty manuscript. Writing a
    temporary file in the same folder and then `os.replace`-ing it is atomic on
    both Windows and POSIX — after it, the file is either wholly the old text or
    wholly the new one.
    """
    _atomic_write_bytes(path, text.encode('utf-8'))


def _atomic_write_bytes(path, data):
    """`_atomic_write_text` for bytes: an uploaded file, a book's settings."""
    folder = os.path.dirname(os.path.abspath(path)) or '.'
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())      # the bytes, not just the buffer
        os.replace(tmp, path)
    except BaseException as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        if isinstance(exc, OSError):
            exc.filename = path     # the file being saved, not the temporary one
        raise


def save_settings(data):
    _atomic_write_text(SETTINGS_PATH, json.dumps(data, indent=2))


# Held around every read-change-write of settings.json: the update check now
# runs in its own thread, and its write must not undo a toggle or a deletion
# written meanwhile.
_SETTINGS_LOCK = threading.RLock()
_SETTINGS_LOCK_STALE = 30           # seconds: a lock older than this was left by a crash


@contextlib.contextmanager
def _settings_file_lock(timeout=10):
    """Held across processes (a second copy of the app shares the data
    folder): a lock file made with O_EXCL. One left by a crash is taken over
    once it is older than _SETTINGS_LOCK_STALE."""
    with _file_lock(SETTINGS_PATH + '.lock', 'settings.json', timeout) as still_mine:
        yield still_mine


@contextlib.contextmanager
def _file_lock(path, what, timeout=10):
    """A lock file made with O_EXCL at `path`, held across copies of the app;
    yields `still_mine()`. One older than _SETTINGS_LOCK_STALE was left by a
    crash and is taken over."""
    token = f'{os.getpid()} {uuid.uuid4().hex}'.encode()
    deadline = time.time() + timeout
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, token)
            finally:
                os.close(fd)
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(path) > _SETTINGS_LOCK_STALE:
                    os.remove(path)
                    continue
            if time.time() > deadline:
                raise OSError(f'{what} is locked by another copy of the app')
            time.sleep(0.02)
    def still_mine():
        try:
            with open(path, 'rb') as f:
                return f.read() == token
        except OSError:
            return False

    try:
        # the holder checks it still holds the lock before it writes: one
        # paused past _SETTINGS_LOCK_STALE has had it taken over, and writing
        # then would put back its stale copy over the other copy's change
        yield still_mine
    finally:
        # and only its own lock is removed: removed by name, a lock taken
        # over meanwhile was deleted from under its new holder
        if still_mine():
            with contextlib.suppress(OSError):
                os.remove(path)


@contextlib.contextmanager
def settings_change():
    """Read, change and write settings.json as one step, in this process
    (threads) and across copies of the app. Yields the settings dict to change
    in place; it is written only when it changed. A file that can't be read is
    never written over (OSError reaches the caller); one that isn't valid JSON
    is kept beside it as settings.json.damaged before a fresh one is written."""
    with _SETTINGS_LOCK, _settings_file_lock() as still_mine:
        try:
            settings = _read_settings()
        except ValueError:
            # a second recovery keeps the first one's copy: settings.json.damaged,
            # then .damaged-2, -3, …
            keep, n = SETTINGS_PATH + '.damaged', 1
            while os.path.exists(keep):
                n += 1
                keep = f'{SETTINGS_PATH}.damaged-{n}'
            logging.warning('settings.json is damaged; keeping it as %s', os.path.basename(keep))
            shutil.copy2(SETTINGS_PATH, keep)
            settings = {}
        before = json.dumps(settings, sort_keys=True)
        yield settings
        if json.dumps(settings, sort_keys=True) != before:
            if not still_mine():
                raise OSError('settings.json was changed by another copy of the app '
                              'meanwhile; this change was not saved')
            save_settings(settings)


def update_checks_on():
    return bool(load_settings().get('update_check', UPDATE_CHECK_DEFAULT))


def _version_tuple(v):
    """'v1.10.2' -> (1, 10, 2, 0, 1, 0), so 1.10 sorts above 1.9. A
    pre-release ('1.14.10rc1', '1.14.10-beta.2') sorts below its final
    release: its suffix becomes (0, n) where a final release has (1, 0)."""
    v = (v or '').strip().lstrip('vV')
    m = re.match(r'(\d+(?:\.\d+){0,3})(.*)$', v)
    if not m:
        return (0,)
    nums = [int(p) for p in m.group(1).split('.')]
    nums += [0] * (4 - len(nums))
    rest = m.group(2)
    if re.search(r'[A-Za-z]', rest):
        n = re.search(r'\d+', rest)
        return tuple(nums) + (0, int(n.group()) if n else 0)
    return tuple(nums) + (1, 0)


def is_newer(candidate, current=None):
    return _version_tuple(candidate) > _version_tuple(current or APP_VERSION)


def _fetch_json(url, timeout=6):
    """Read a small JSON document. Any failure is a None, never an exception."""
    import urllib.request
    req = urllib.request.Request(url, headers={
        'User-Agent': f'TypesetStudio/{APP_VERSION}',   # GitHub requires one
        'Accept': 'application/vnd.github+json',
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if getattr(resp, 'status', 200) != 200:
            return None
        # a whole release list, notes and all: 200 KB cut a valid feed short
        return json.loads(resp.read(5_000_000).decode('utf-8', 'replace'))


def _pick_release(data):
    """(version, url) for the newest release *of this app*, or None.

    Accepts what GitHub returns for a release list, a single release, or a
    hand-written `{"version": …, "url": …}`. The filtering matters because the
    releases live alongside other Ashforge products: asking for "latest" would
    happily report a Beholders Gazette release as a new Typeset Studio. A tag
    that doesn't parse is skipped rather than guessed at, drafts and
    pre-releases are ignored, and a link that isn't https is replaced with the
    releases page rather than handed to the UI.
    """
    entries = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    # A feed that names this app's releases by prefix is a shared one: there a
    # bare `v9.0.0` belongs to some other product. Only a feed with no prefixed
    # tag at all (a repo of this app alone) is read by bare tags.
    def _tag(item):
        return str(item.get('tag_name') or item.get('version') or '').strip()
    prefixed = any(isinstance(i, dict) and re.match(r'typeset[-_ ]?studio', _tag(i), re.I)
                   for i in entries)
    best = None
    for item in entries:
        if not isinstance(item, dict) or item.get('draft') or item.get('prerelease'):
            continue
        tag = _tag(item)
        m = UPDATE_TAG_RE.match(tag)
        if not m or (prefixed and not re.match(r'typeset', tag, re.I)):
            continue
        version = m.group(1)
        url = str(item.get('html_url') or item.get('url') or UPDATE_PAGE)
        if not url.startswith('https://'):
            url = UPDATE_PAGE
        if best is None or _version_tuple(version) > _version_tuple(best[0]):
            best = (version, url)
    return best


def check_for_update(force=False, fetch=None):
    """Ask whether a newer release exists. Returns the cached answer, or None.

    Nothing is sent but the request itself — no identifiers, no usage, no
    telemetry. Refuses to run unless the user turned checking on (a `force`
    from the Check-now button counts as asking), and at most once a day
    otherwise. Every failure — offline, rate-limited, garbage JSON, a private
    repo — is silence: an update check must never be something that breaks
    the app you are trying to use.
    """
    if not (force or update_checks_on()):
        return None
    if not force and not _update_due():
        return cached_update()
    try:
        data = (fetch or _fetch_json)(UPDATE_FEED)
    except Exception:
        data = None
    found = _pick_release(data)
    try:
        with settings_change() as settings:
            if not force and not settings.get('update_check', UPDATE_CHECK_DEFAULT):
                # turned off while the request was out: off forgets, so this
                # answer must not be written back after the toggle cleared it
                return None
            if not found:
                # remembered, or every page asked again (and waited) while offline
                settings['update_failed_at'] = time.time()
            else:
                settings.update({'update_checked_at': time.time(), 'update_latest': found[0],
                                 'update_url': found[1]})
                settings.pop('update_failed_at', None)
    except OSError:
        # a full, locked or unreadable settings folder: the answer still stands
        logging.warning('Could not save the update check result', exc_info=True)
    if not found:
        return None
    latest, url = found
    return {'version': latest, 'url': url, 'newer': is_newer(latest)}


def _update_due():
    settings, now = load_settings(), time.time()
    try:
        checked = float(settings.get('update_checked_at') or 0)
        failed = float(settings.get('update_failed_at') or 0)
    except (TypeError, ValueError):
        checked = failed = 0
    if failed > checked:
        # the last attempt failed: retry an hour after it, whenever the last
        # success was (a failed Check now must not wait out the day)
        return now - failed >= UPDATE_RETRY
    return now - checked >= UPDATE_INTERVAL


def cached_update():
    """What the last check found, without asking again."""
    settings = load_settings()
    cached = settings.get('update_latest')
    if not cached or not isinstance(cached, str):
        return None
    return {'version': cached, 'url': settings.get('update_url') or UPDATE_PAGE,
            'newer': is_newer(cached)}


_UPDATE_RUNNING = threading.Lock()


def update_for_page():
    """The update answer a page shows. A page never waits on the network: a
    check that is due runs in its own thread (one at a time) and the page shows
    what is known. It used to run inside the render - up to six seconds on every
    page, every time, while offline."""
    if not update_checks_on():
        return None
    if _update_due() and _UPDATE_RUNNING.acquire(blocking=False):
        def run():
            try:
                check_for_update()
            finally:
                _UPDATE_RUNNING.release()
        threading.Thread(target=run, daemon=True).start()
    return cached_update()


def _data_folder(name):
    return {'presets': PRESET_DIR, 'covers': COVER_DIR, 'fonts': FONT_DIR}[name]


def _deleted_defaults(name):
    """The bundled styles or cover templates (by id) the user has deleted."""
    got = load_settings().get('deleted_defaults')
    ids = got.get(name) if isinstance(got, dict) else None
    return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()


def _forget_restored_defaults(name):
    """After "Restore defaults": forget the deletions of the ones that are
    back, read inside the lock. The whole list was cleared, and a bundled
    one deleted in another tab while the restore ran came back at the next
    start (bug hunt 34.13)."""
    folder = _data_folder(name)
    with settings_change() as settings:
        got = settings.get('deleted_defaults')
        got = got if isinstance(got, dict) else {}
        ids = got.get(name) if isinstance(got.get(name), list) else []
        got[name] = sorted(i for i in ids if isinstance(i, str)
                           and not os.path.exists(os.path.join(folder, i + '.json')))
        settings['deleted_defaults'] = got


def _bundled_ids(name):
    """The ids of the styles or cover templates that ship with the app, in a
    separate bundle (the installed app); none in dev, where they are the data."""
    src = resource_path(name)
    if os.path.abspath(src) == os.path.abspath(_data_folder(name)) or not os.path.isdir(src):
        return set()
    return {f[:-5] for f in os.listdir(src) if f.endswith('.json')}


def note_default_deleted(name, ident):
    """Remember that a bundled style or cover template was deleted, so the next
    start doesn't copy it back. The user decided (2026-10-06): a delete sticks,
    and "Restore defaults" brings them back."""
    if ident in _bundled_ids(name):
        # read inside the lock, so a deletion made by another copy of the app
        # since this one last looked isn't written away
        with settings_change() as settings:
            got = settings.get('deleted_defaults')
            got = got if isinstance(got, dict) else {}
            ids = got.get(name) if isinstance(got.get(name), list) else []
            got[name] = sorted({i for i in ids if isinstance(i, str)} | {ident})
            settings['deleted_defaults'] = got


def restorable_defaults(name):
    """[(id, name)] of the bundled ones not in the data folder - deleted, or
    lost - which "Restore defaults" would copy back."""
    out = []
    for ident in sorted(_bundled_ids(name)):
        if not os.path.exists(os.path.join(_data_folder(name), ident + '.json')):
            try:
                label = read_json(resource_path(name, ident + '.json')).get('name') or ident
            except Exception:
                label = ident
            out.append((ident, label))
    return out


def _seed_defaults():
    """First-run seeding: copy bundled default presets/covers/fonts into the
    user data dir when a file is missing there - except a bundled style or
    cover the user deleted. No-op in dev, where the bundled and data locations
    are the same folder."""
    for name in ('presets', 'covers', 'fonts'):
        src = resource_path(name)
        dst = _data_folder(name)
        if os.path.abspath(src) == os.path.abspath(dst) or not os.path.isdir(src):
            continue
        skip = {i + '.json' for i in _deleted_defaults(name)} if name != 'fonts' else set()
        checked = _seeded_fonts() if name == 'fonts' else set()
        for fn in os.listdir(src):
            s, d = os.path.join(src, fn), os.path.join(dst, fn)
            if not os.path.isfile(s) or fn in skip:
                continue
            if name == 'fonts' and fn not in checked and os.path.isfile(d) \
                    and not _same_file_bytes(s, d):
                # a font of the user's own under a name a later release ships
                # (their Andika-Regular.ttf before Early Reader came with one):
                # theirs is kept under a new name, and the bundled face, which
                # the bundled styles are drawn in, takes the name
                _set_aside(d)
            if not os.path.exists(d):
                _seed_copy(s, d)
        if name == 'fonts':
            _note_seeded_fonts({fn for fn in os.listdir(src)
                                if os.path.isfile(os.path.join(src, fn))})


def _same_file_bytes(a, b):
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, 'rb') as fa, open(b, 'rb') as fb:
            return fa.read() == fb.read()
    except OSError:
        return True             # can't tell: leave the file alone


def _set_aside(path):
    """Rename a user's file out of the way as `<stem>-own<ext>` (numbered if
    taken). Never fails the start: on an error the file just stays."""
    stem, ext = os.path.splitext(path)
    for n in range(1, 100):
        new = f'{stem}-own{ext}' if n == 1 else f'{stem}-own{n}{ext}'
        if os.path.exists(new):
            continue
        try:
            os.rename(path, new)
            logging.warning('Kept your font %s as %s: a bundled font now has its name',
                            os.path.basename(path), os.path.basename(new))
        except OSError:
            return
        _repoint_font(os.path.basename(path), os.path.basename(new))
        return


def _repoint_font(old, new):
    """After a user's font is set aside, what of theirs names it names the new
    file: their styles, cover templates, and books' wrap designs and designed
    pages. Left naming the old file, they were drawn in the bundled face that
    took the name, and a book could repaginate. The bundled styles and covers
    keep the name: they are drawn in the bundled face. Runs at start-up, so
    plain file reads and writes; a file that can't be read is left alone."""
    def same(v):
        return isinstance(v, str) and os.path.basename(v).lower() == old.lower()

    def fix_dict(d):
        hit = False
        for k, v in list(d.items()) if isinstance(d, dict) else []:
            if same(v):
                d[k] = new
                hit = True
        return hit

    def fix_elements(design):
        hit = False
        els = design.get('elements') if isinstance(design, dict) else None
        for e in els if isinstance(els, list) else []:
            if isinstance(e, dict) and same(e.get('font')):
                e['font'] = new
                hit = True
        return hit

    for folder, kind in ((PRESET_DIR, 'presets'), (COVER_DIR, 'covers'), (PROJECT_DIR, None)):
        bundled = _bundled_ids(kind) if kind else set()
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for fn in names:
            ident, ext = os.path.splitext(fn)
            if ext.lower() != '.json' or ident in bundled:
                continue
            path = os.path.join(folder, fn)
            try:
                data = read_json(path)
            except (OSError, DamagedFile):
                continue
            if kind == 'presets':
                hit = fix_dict(data.get('font_files'))
            elif kind == 'covers':
                hit = fix_dict(data.get('fonts'))
            else:
                hit = fix_elements(data.get('wrap_design'))
                pages = data.get('page_designs')
                for page in pages if isinstance(pages, list) else []:
                    hit = fix_elements(page) or hit
            if hit:
                with contextlib.suppress(OSError):
                    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


def _seed_copy(s, d):
    """Copy a bundled file to `d` unless something is there by then. Copied
    under a temporary name and renamed into place, so a start cut off mid-copy
    leaves no half a font or style that every later start takes as already
    there; the rename never replaces a file, so a second copy of the app
    starting at the same moment can't put the bundled one back over a style
    the user has edited in the first."""
    tmp = f'{d}.seeding-{os.getpid()}'
    try:
        shutil.copy2(s, tmp)
        try:
            os.link(tmp, d)             # fails when d exists, on every system
        except FileExistsError:
            pass
        except OSError:
            # no hard links here (FAT, some network drives): Windows' rename
            # refuses an existing target too; elsewhere look first
            if os.name == 'nt' or not os.path.exists(d):
                with contextlib.suppress(FileExistsError):
                    os.rename(tmp, d)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def _seeded_fonts():
    """The bundled font file names a start has already put (or found) in the
    font library: a later difference there is the user's change, not theirs
    being in the way."""
    got = load_settings().get('seeded_fonts')
    return {f for f in got if isinstance(f, str)} if isinstance(got, list) else set()


def _note_seeded_fonts(names):
    if names <= _seeded_fonts():
        return
    with contextlib.suppress(OSError):
        with settings_change() as settings:
            got = settings.get('seeded_fonts')
            got = {f for f in got if isinstance(f, str)} if isinstance(got, list) else set()
            settings['seeded_fonts'] = sorted(got | names)


_seed_defaults()


PACKAGE_WORK_PREFIX = 'typeset-package-'
UPLOAD_KEEP_DAYS = 14       # a staged upload outlives any Compose retry or save
PACKAGE_KEEP_HOURS = 6      # a package build that old was cut off
PACKAGE_PART = '.part'      # a package ZIP while it is written, beside its name


def _sweep_stale(now=None):
    """Remove what a session left behind: staged uploads (Compose copies a
    book's files into the project when it is saved; the staged ones were never
    reclaimed) older than UPLOAD_KEEP_DAYS, and package work folders a forced
    close left in the temp folder, holding a whole interior PDF."""
    now = now or time.time()
    try:
        for fn in os.listdir(UPLOAD_DIR):
            path = os.path.join(UPLOAD_DIR, fn)
            with contextlib.suppress(OSError):
                if os.path.isfile(path) and now - os.path.getmtime(path) > UPLOAD_KEEP_DAYS * 86400:
                    os.remove(path)
    except OSError:
        pass
    tmp = tempfile.gettempdir()
    try:
        for fn in os.listdir(tmp):
            path = os.path.join(tmp, fn)
            with contextlib.suppress(OSError):
                if (fn.startswith(PACKAGE_WORK_PREFIX) and os.path.isdir(path)
                        and now - os.path.getmtime(path) > PACKAGE_KEEP_HOURS * 3600):
                    shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass
    # a package ZIP or an EPUB cut off while it was written, and the empty
    # file that held its name
    try:
        for fn in os.listdir(OUT_DIR):
            if not fn.endswith(('.zip' + PACKAGE_PART, '.epub' + epub.EPUB_PART)):
                continue
            path = os.path.join(OUT_DIR, fn)
            with contextlib.suppress(OSError):
                if now - os.path.getmtime(path) > PACKAGE_KEEP_HOURS * 3600:
                    os.remove(path)
                    final = path[:-len(PACKAGE_PART)]
                    if os.path.isfile(final) and os.path.getsize(final) == 0:
                        os.remove(final)
    except OSError:
        pass
    # a font or figure upload cut off while it was checked (_library_store)
    for folder in (FONT_DIR, FIGURE_DIR):
        staging = os.path.join(folder, '.upload')
        try:
            for fn in os.listdir(staging):
                path = os.path.join(staging, fn)
                with contextlib.suppress(OSError):
                    if now - os.path.getmtime(path) > PACKAGE_KEEP_HOURS * 3600:
                        os.remove(path)
        except OSError:
            pass


_sweep_stale()

# the engine resolves font (and scene-break ornament) filenames against the same
# writable font library, and cover-art assets against the cover asset dir
engine.FONT_DIR = FONT_DIR
engine.COVER_ASSET_DIR = COVER_ASSET_DIR
engine.FIGURE_DIR = FIGURE_DIR
epub.FIGURE_DIR = FIGURE_DIR
epub.FONT_DIR = FONT_DIR            # a scene-break picture kept with the fonts
manuscript.FIGURE_DIR = FIGURE_DIR    # where .docx images are extracted to
try:
    engine.ensure_parchment()         # the page background the app ships (#74)
except OSError:
    pass

app = Flask(__name__, template_folder=TEMPLATE_DIR, static_folder=STATIC_DIR)
app.secret_key = 'typeset-studio-local'
# The manuscript editor posts the whole book as one form field, and Flask's
# default cap on a field is 500 KB - about 100,000 words, fewer in curly
# quotes - past which every save was refused. One writer on their own
# machine; the cap only has to stop a runaway request.
app.config['MAX_FORM_MEMORY_SIZE'] = 64 * 1024 * 1024


@app.url_value_preprocessor
def _canonical_pid(endpoint, values):
    """Every route sees a book or preset id in the one form its files use.

    Lookups always went through `secure_filename`, but some writes built a
    path from the id as it arrived - so on Windows `..\\x` found the book `x`
    and then wrote outside its folder. Canonicalising here means no route can
    find a book under one name and write under another.
    """
    if values and isinstance(values.get('pid'), str):
        values['pid'] = secure_filename(values['pid'])


_LOCAL_HOSTS = ('127.0.0.1', 'localhost', '[::1]')


@app.before_request
def _local_requests_only():
    """Only this machine's own pages may talk to the app.

    The server listens on loopback, but any web page the writer has open can
    still aim a form at it - a cross-site POST to /delete/<pid> would remove a
    book - and a rebound hostname can reach it as a "same-origin" site. So
    every request must name a loopback host, and anything that changes state
    must not come from another origin. A browser always sends `Origin` on a
    cross-site POST; the app's own pages send their own; tools and tests that
    send none are not browsers and are let through.
    """
    host = (request.host or '').lower()
    if not host.endswith(']'):        # "[::1]" has no port to strip
        host = host.rsplit(':', 1)[0]
    if host not in _LOCAL_HOSTS:
        abort(403)
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return None
    if request.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
        abort(403)
    origin = request.headers.get('Origin')
    if origin is not None:
        from urllib.parse import urlsplit
        if origin == 'null' or urlsplit(origin).netloc.lower() != (request.host or '').lower():
            abort(403)
    return None


@app.after_request
def _no_sniffing(resp):
    # a file served as an image is only ever read as one
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    return resp


def issue_rows(rows):
    """The check rows a writer still has something to do about.

    A row that failed but carries `note` is describing the file, not faulting
    it — the press check's output intent is false on every build we make. The
    browser and the spec sheet in the package both count through here, so they
    can never disagree about how many things are outstanding.
    """
    return [c for c in (rows or []) if not c['ok'] and not c.get('note')]


app.jinja_env.filters['issues'] = issue_rows

PREVIEW_SAMPLE = """\
# The First Chapter

The opening paragraph of the first chapter, with enough words to fill more than
one line of body text at normal settings and demonstrate the chapter-open style.

A second paragraph shows line spacing and justification. The quick brown fox
jumps over the lazy dog. Pack my box with five dozen liquor jugs.

A third paragraph adds volume so the body pages look realistic and the reader
can appreciate how leading and margins interact across a full column of prose.

* * *

After the scene break the story continues, showing the post-break paragraph
set flush-left just as it would appear in a finished book.

One more paragraph of body text, long enough to reach the second line so that
justification and hyphenation behaviour are visible in the preview.

# The Second Chapter

The second chapter opener demonstrates the sink, number label, chapter title
typography, and the opening-paragraph treatment all in one place.
"""


# ----------------------------------------------------------------- print spec
# Pages-per-inch factors for spine width calculation (source: KDP / IngramSpark docs)
#
# The two colour papers make a colour interior (#75b): the press-ready PDF keeps
# its colour (`engine._press_canvasmaker(colour=True)`) instead of refusing it.
# `color` is the premium one, the only colour paper before 1.12, so a book that
# chose it keeps its spine width; standard colour is KDP's thinner stock.
_PAPER = {
    'white': {'label': 'White (60 lb)',  'ppi': 0.002252},
    'cream': {'label': 'Cream (60 lb)',  'ppi': 0.0025},
    'color_standard': {'label': 'Standard colour', 'ppi': 0.002252, 'colour': True},
    'color': {'label': 'Premium colour', 'ppi': 0.002347, 'colour': True},
}


def _colour_paper(paper):
    """Whether a book's print paper makes it a colour interior."""
    return bool(_PAPER.get(paper or '', {}).get('colour'))

# (min_pages, max_pages, min_inside_inches)
_KDP_MARGINS    = [(24,150,.375),(151,300,.5),(301,500,.625),(501,700,.75),(701,828,.875)]
_INGRAM_MARGINS = [(1,100,.375),(101,200,.5),(201,300,.625),(301,400,.75),(401,600,.875),(601,9999,1.0)]

# Per-retailer print-wrap presets. Bleed and the spine-text minimum are the
# differences that actually change the exported wrap; paper calipers (spine
# thickness) are standard by weight and stay in _PAPER. Always verify against
# the retailer's own downloadable cover template for a given trim.
WRAP_RETAILERS = {
    'kdp': {
        # KDP: "We only print spine text on books with more than 79 pages"
        'label': 'Amazon KDP', 'bleed': 0.125, 'spine_text_min': 80,
        'note': 'KDP allows spine text at 80+ pages · 0.125" bleed. '
                'Confirm spine width with KDP’s cover template for your trim.',
        'hardcover_note': 'KDP case laminate: the art runs 0.51" past each edge (the wrap, '
                          'with no bleed on top), a 0.4" hinge each side of the spine, white '
                          'paper only, 75–550 pages, and five trims '
                          '(5.5×8.5, 6×9, 6.14×9.21, 7×10, 8.25×11). Confirm the spine '
                          'with KDP’s cover calculator.',
        # KDP's "Create a Hardcover Cover": images extend 0.51" (15 mm) past
        # the edge of the front cover, wrapped round the board and glued
        # inside; a 0.4" (10 mm) hinge between the spine and each cover. Until
        # 1.16 a KDP case took the shared 0.625" wrap, 0.125" bleed past it and
        # 0.375" hinges, a quarter inch too wide all round.
        'allowances': {
            'hardcover': {'wrap': 0.51, 'hinge': 0.4, 'bleed': 0.0},
        },
    },
    'ingramspark': {
        'label': 'IngramSpark', 'bleed': 0.125, 'spine_text_min': 48, 'cover_cmyk': True,
        'note': 'IngramSpark perfect-bound spine text from ~48 pages · 0.125" bleed. '
                'Download IngramSpark’s cover template to confirm the spine.',
        'hardcover_note': 'IngramSpark case laminate: boards 0.185" narrower and 0.25" taller '
                          'than the trim, a 0.625" (16 mm) wrap round them (part of it under '
                          'the end sheets) and a 0.5" (13 mm) hinge each side of the spine. '
                          'A jacket: covers 0.4375" wider and 0.25" taller than the trim, '
                          '3.25" flaps plus a 0.25" fold onto each, 0.125" bleed.',
        # IngramSpark's File Creation Guide, custom case laminate and dust jacket:
        # case width  .625 + board + .5 + spine + .5 + board + .625,
        #      height .625 + board + .625, board = trim w - .185 by trim h + .25;
        # jacket width .125 + 3.25 + .25 + cover + spine + cover + .25 + 3.25 + .125,
        #      height .125 + (trim h + .25) + .125, cover = trim w + .4375.
        # The jacket's .25" fold onto the flap is counted in the 3.5" flap, which
        # is where it folds; there is no hinge between a jacket's covers and spine.
        'allowances': {
            'hardcover': {'wrap': 0.625, 'hinge': 0.5, 'bleed': 0.0,
                          'board_ext': 0.125, 'board_ext_w': -0.185},
            'jacket': {'flap': 3.5, 'hinge': 0.0, 'board_ext': 0.125, 'board_ext_w': 0.4375},
        },
    },
    'generic': {
        'label': 'Generic / other POD', 'bleed': 0.125, 'spine_text_min': 80,
        'note': 'General POD defaults · 0.125" bleed. Verify bleed, spine, and safe '
                'margins against your printer’s template.',
        'hardcover_note': 'Case-laminate defaults (0.625" wrap, 0.375" hinge). Hardcover '
                          'allowances vary more between printers than paperback ones — '
                          'check yours before ordering a proof.',
    },
}

# Case-laminate defaults (each retailer's own numbers in `allowances` above):
# the turn-in glued around the boards, the crease each side of the spine, and
# the board thickness a hardcover spine carries on top of the paper.
# Every one of them is editable on the form — this is the starting point, not a
# promise about a particular printer.
HARDCOVER = {'wrap': 0.625, 'hinge': 0.375, 'board': 0.06}

# A dust jacket wraps the finished case, so it is measured off the boards, not
# the block: `board_ext` is how far the board stands proud of the pages (an
# eighth of an inch is the trade norm), and `flap` is the folded-in end. Flaps
# run 3–4"; 3.5" is the common house figure. Jackets are printer-specific —
# among the retailers we preset, only IngramSpark prints them.
JACKET = {'flap': 3.5, 'board_ext': 0.125, 'hinge': 0.375}


def _allowances(retailer, binding):
    """The case or jacket allowances a retailer's wrap is built to: the shared
    defaults, then whatever the retailer documents differently. `board_ext` is
    how far the board stands past the trim at the head and tail, `board_ext_w`
    at the fore-edge (negative where the board is narrower than the pages)."""
    rc = WRAP_RETAILERS.get(retailer, WRAP_RETAILERS['kdp'])
    if binding == 'hardcover':
        a = {'wrap': HARDCOVER['wrap'], 'hinge': HARDCOVER['hinge'], 'bleed': rc['bleed'],
             'board_ext': 0.0, 'board_ext_w': 0.0}
    elif binding == 'jacket':
        a = {'flap': JACKET['flap'], 'hinge': JACKET['hinge'], 'bleed': rc['bleed'],
             'board_ext': JACKET['board_ext'], 'board_ext_w': None}
    else:
        return {'bleed': rc['bleed']}
    a.update((rc.get('allowances') or {}).get(binding, {}))
    return a


for _rid, _rc in WRAP_RETAILERS.items():
    # what the cover editor fills its fields from when a printer is picked
    _rc['binding_allowances'] = {b: _allowances(_rid, b)
                                 for b in ('paperback', 'hardcover', 'jacket')}
    # bindings whose bleed the printer fixes (a KDP case: the turn-in is the
    # outer allowance) - _wrap_dims ignores the form there, so the form locks it
    _rc['fixed_bleed'] = [b for b in ('hardcover',)
                          if 'bleed' in (_rc.get('allowances') or {}).get(b, {})]

# KDP's hardcover programme is narrower than its paperback one; the wrap builds
# either way, but a book outside these is one KDP will refuse.
_KDP_HARDCOVER_TRIMS = [(5.5, 8.5), (6.0, 9.0), (6.14, 9.21), (7.0, 10.0), (8.25, 11.0)]
_KDP_HARDCOVER_PAGES = (75, 550)

# KDP paperback page ranges by paper, from KDP's trim-size table, which has four
# groups of maxima: every trim up to 8x10 (7x10 and 8x10 included) takes 828 on
# white; the 8.25"-wide squares and landscapes 800; A4 (8.27x11.69) 780; and the
# 8.5"-wide trims 590. Standard colour is 72-600 at every trim. Until 1.15 the
# 590 row was applied to every trim past 6.12x9, failing a 700-page 7x10 book.
_KDP_PAPERBACK_PAGES = {
    #                 up to 8x10   8.25 squares  A4           8.5 wide
    'white':          ((24, 828), (24, 800), (24, 780), (24, 590)),
    'cream':          ((24, 776), (24, 750), (24, 730), (24, 550)),
    'color':          ((24, 828), (24, 800), (24, 590), (24, 590)),
    'color_standard': ((72, 600), (72, 600), (72, 600), (72, 600)),
}


def kdp_page_range(paper, trim_w, trim_h):
    """(min, max) pages KDP prints a paperback in, on this paper at this trim."""
    rows = _KDP_PAPERBACK_PAGES.get(paper or 'white', _KDP_PAPERBACK_PAGES['white'])
    e = 1e-6
    if trim_w <= 8.0 + e and trim_h <= 10.0 + e:
        return rows[0]
    if trim_w <= 8.25 + e and trim_h <= 8.25 + e:
        return rows[1]
    if trim_w <= 8.27 + e and trim_h > 11.0 + e:
        return rows[2]
    return rows[3]


def bound_pages(retailer, pages):
    """The pages a printer binds for an interior of `pages` - what sizes the spine.

    Every page is one side of a leaf, so an odd count gets a blank on the back
    of the last page. IngramSpark also adds its own barcode page at the end of
    every interior: an odd one gets that page as the blank, an even one a blank
    and then the barcode page (their print file guidelines) - two more pages.
    """
    pages = max(int(pages or 0), 0)
    if retailer == 'ingramspark':
        return pages + (1 if pages % 2 else 2)
    return pages + pages % 2


def _min_inside(pages, table):
    for lo, hi, m in table:
        if lo <= pages <= hi:
            return m
    return None


def _missing_checks(figures=(), cover_fonts=(), design_missing=(), template_gone='',
                    cover_art=(), scene_image=''):
    """Check rows for what a book names but the libraries no longer have."""
    def listed(names):
        names = sorted(set(names))
        return ', '.join(names[:5]) + (f' (+{len(names) - 5} more)' if len(names) > 5 else '')
    out = []
    if figures:
        out.append({'label': 'Figures', 'ok': False, 'detail': (
            f'Not in the figure library, or not a picture that can be read, so printed '
            f'as a "missing image" box: {listed(figures)} - upload them on the Figures page')})
    if scene_image:
        out.append({'label': 'Scene breaks', 'ok': False, 'detail': (
            f'The style’s scene-break picture {scene_image} isn’t in the figure library, or '
            f'can’t be read, so scene breaks print its glyph instead - upload it on the '
            f'Figures page, or pick another in the style')})
    if cover_fonts:
        out.append({'label': 'Cover fonts', 'ok': False, 'detail': (
            f'Not in the font library, so the cover is set in the book’s own faces '
            f'instead: {listed(cover_fonts)}')})
    if cover_art:
        out.append({'label': 'Cover art', 'ok': False, 'detail': (
            f'Gone, or not a picture that can be read, so the cover is drawn without it: '
            f'{listed(cover_art)} - choose it again in the cover editor')})
    if template_gone:
        out.append({'label': 'Cover', 'ok': False, 'detail': (
            f'The cover template “{template_gone}” has been deleted, so this book has no '
            f'cover - pick another, or upload art, on its Edit page')})
    for what, names in design_missing or ():
        out.append({'label': 'Cover wrap', 'ok': False, 'detail': f'{what}: {listed(names)}'})
    return out


def _ref_issue_checks(issues):
    """Preflight rows for `manuscript._ref_issues`: notes defined twice, cited
    but never defined, or defined but never cited; anchors written twice; and
    page references to nothing (bug hunt 39.1, 39.9, 39.10, 39.13)."""
    issues = issues or {}
    rows = []

    def listed(items, limit=4):
        items = list(items)
        more = len(items) - limit
        return ', '.join(items[:limit]) + (f' (+{more} more)' if more > 0 else '')

    by_kind = {}
    for n, kind, label in issues.get('notes') or []:
        by_kind.setdefault(kind, []).append(f'[^{label}] in chapter {n}')
    if by_kind.get('duplicate'):
        rows.append({'label': 'Notes', 'ok': False, 'detail': (
            f'{len(by_kind["duplicate"])} note(s) are defined twice, and only the last '
            f'definition prints: {listed(by_kind["duplicate"])} - delete one, or give '
            'it a label of its own')})
    if by_kind.get('undefined'):
        rows.append({'label': 'Notes', 'ok': False, 'detail': (
            f'{len(by_kind["undefined"])} note(s) are cited but never defined, so they '
            f'print "[no note text]": {listed(by_kind["undefined"])} - check the label\'s '
            'spelling, or add its [^label]: line')})
    if by_kind.get('unused'):
        rows.append({'label': 'Notes', 'ok': False, 'detail': (
            f'{len(by_kind["unused"])} note(s) are defined but never cited, so they print '
            f'with a number nothing points at: {listed(by_kind["unused"])} - cite it, or '
            'delete it')})
    anchors = issues.get('anchors') or []
    if anchors:
        shown = [f'{{#{name}}} (chapter{"s" if len(set(where)) > 1 else ""} '
                 f'{", ".join(str(w) for w in dict.fromkeys(where))})'
                 for name, where in anchors]
        rows.append({'label': 'Anchors', 'ok': False, 'detail': (
            f'{len(anchors)} anchor name(s) are used more than once, or are already a '
            f'chapter\'s or heading\'s name, so links land on the first only: '
            f'{listed(shown)} - give each a name of its own')})
    refs = issues.get('pagerefs') or []
    if refs:
        rows.append({'label': 'Page references', 'ok': False, 'detail': (
            f'{len(refs)} {{page: …}} reference(s) name nothing in the book and print '
            f'"??": {listed("#" + r for r in refs)} - check the anchor spelling, or the '
            'chapter title it was made from')})
    return rows


def _preflight(build_result, preset, page_count, paper=None, binding=None, retailer=None):
    """Return a list of preflight check dicts: {label, ok, detail}.

    `paper` is the print paper picked under Send to print; KDP's page range
    depends on it (Standard colour starts at 72 pages)."""
    checks = []
    requested = preset.get('font_family', 'Book')

    if build_result.get('font_fallback'):
        checks.append({'label': f'Fonts ({requested})', 'ok': False,
                       'detail': 'Font files not found — fell back to Times Roman (not embedded)'})
    else:
        checks.append({'label': f'Fonts ({build_result["font_family"]})', 'ok': True,
                       'detail': 'Custom fonts loaded'})
        for role, info in build_result.get('font_details', {}).items():
            if not info['ok']:
                checks.append({'label': f'  {role.capitalize()} weight', 'ok': False,
                               'detail': f'{info["file"]} — {info["error"]}'})

    checks.append({'label': 'Fonts embedded', 'ok': build_result.get('fonts_embedded', True),
                   'detail': ('Embedded & subsetted — upload-ready'
                              if build_result.get('fonts_embedded')
                              else 'Not embedded: ' + ', '.join(build_result['fonts_unembedded'][:4])
                              + ' — platforms may reject (a telegram block is set in the '
                              'standard Courier)'
                              if build_result.get('fonts_unembedded')
                              else 'Standard PDF fonts not embedded — platforms may reject')})
    checks += _missing_checks(build_result.get('figures_missing'),
                              build_result.get('cover_fonts_missing'),
                              template_gone=build_result.get('cover_template_gone', ''),
                              cover_art=build_result.get('cover_art_missing'),
                              scene_image=build_result.get('scene_image_missing', ''))

    if build_result.get('page_background_missing'):
        checks.append(_background_check(build_result['page_background_missing']))

    if build_result.get('text_glyphs_missing'):
        checks.append({'label': 'Letters the font lacks', 'ok': False, 'detail': (
            'The book\u2019s font has no letters for '
            + ' '.join(build_result['text_glyphs_missing'][:20])
            + ' - those print as blank boxes or not at all. Pick a style whose font '
              'has them, or upload one that does')})

    if build_result.get('cover_overflow'):          # bug hunt 49.10
        checks.append({'label': 'Cover copy', 'ok': False, 'detail': (
            'The front cover\u2019s copy is too long to fit: it runs past the footer, '
            'so its last lines are left off. Shorten it in the cover editor')})

    if build_result.get('cover_glyphs_missing'):
        checks.append({'label': 'Cover lettering', 'ok': False, 'detail': (
            'The cover\u2019s fonts have no letters for '
            + ' '.join(build_result['cover_glyphs_missing'][:20])
            + ' - those print blank. Pick a cover font that has them')})

    if build_result.get('has_cover'):
        checks.append({
            'label': 'Cover on page 1', 'ok': False,
            'detail': ('This PDF opens with the cover — fine for reading on screen, '
                       'but KDP and IngramSpark would print it as the first inside '
                       'page. For a print upload, build press-ready (no cover) and '
                       'send the cover as a separate wrap')})

    unclosed = build_result.get('blocks_unclosed') or []
    if unclosed:
        where = ', '.join(f'a {kind} block at line {line}' for line, kind in unclosed[:4])
        more = len(unclosed) - 4
        checks.append({
            'label': 'Blocks', 'ok': False,
            'detail': (f'{len(unclosed)} block(s) have no closing ~~~: {where}'
                       + (f' (+{more} more)' if more > 0 else '') +
                       '. Each was ended at the next block, chapter heading or the end of '
                       'the book - add its closing ~~~ where it should end.')})

    checks += _ref_issue_checks(build_result.get('ref_issues'))

    dead = build_result.get('dead_links') or []
    if dead:
        shown = ', '.join(sorted(set(dead))[:4])
        more = len(set(dead)) - 4
        checks.append({
            'label': 'In-book links', 'ok': False,
            'detail': (f'{len(dead)} link(s) point nowhere and were left as plain '
                       f'text: {shown}' + (f' (+{more} more)' if more > 0 else '') +
                       ' — check the anchor spelling, or the chapter title it was '
                       'made from')})

    if build_result.get('bleed'):
        checks.append({
            'label': 'Bleed', 'ok': True,
            'detail': ('Built with bleed: each page runs 0.125" past the trim on its '
                       'outer edge, top and bottom. Choose "bleed" when you upload the '
                       'interior')})
    # designed-page art that stops at the trim: the page bleeds, the art
    # doesn't (bug hunt 51.2)
    for name, short in build_result.get('pages_bleed_short') or []:
        checks.append({
            'label': 'Bleed', 'ok': False,
            'detail': (f'“{name}”: {", ".join(short[:4])}'
                       + (f' (+{len(short) - 4} more)' if len(short) > 4 else '')
                       + ' reach the trim but stop short of the bleed, so a white sliver '
                         'may show where the cut wanders. Stretch them out to the edge of '
                         'the sheet in the page designer')})
    wanted = build_result.get('bleed_wanted') or []
    if wanted:
        checks.append({
            'label': 'Bleed', 'ok': False,
            'detail': (f'{len(wanted)} figure(s) marked full="bleed" ({", ".join(wanted[:3])}) '
                       'were set inside the margins, because this book has no bleed. '
                       'To print them to the edge of the paper, tick "Pages print to the '
                       'edge (bleed)" on the book\'s page')})
    soft = build_result.get('figures_soft') or []
    if soft:
        shown = ', '.join(f'{src} ({px[0]}×{px[1]} px, {dpi} dpi)'
                          for src, dpi, px in soft[:3])
        more = len(soft) - 3
        checks.append({
            'label': 'Figure resolution', 'ok': False,
            'detail': (f'{len(soft)} picture(s) print well under the 300 dpi print wants, '
                       f'so they will print soft: {shown}'
                       + (f' (+{more} more)' if more > 0 else '') +
                       ' — use a larger file, or place it smaller')})
    # designed pages (#74 Phase 6b)
    for name, what, names in build_result.get('pages_incomplete') or []:
        what = what.replace('off the cover', 'off the page')
        checks.append({'label': 'Designed pages', 'ok': False,
                       'detail': f'“{name}”: {what}: {", ".join(names[:5])}'})
    gone = build_result.get('pages_missing') or []
    if gone:
        checks.append({
            'label': 'Designed pages', 'ok': False,
            'detail': (f'The manuscript places {len(gone)} page design(s) this book doesn\'t '
                       f'have ({", ".join(gone[:3])}), so a grey "missing page design" page '
                       'stands in. Check the name in ~~~ page src="…", or save the page '
                       'under that name in the page designer')})
    unbled = sorted(set(build_result.get('pages_bleed_wanted') or []))
    if unbled:
        checks.append({
            'label': 'Designed pages', 'ok': False,
            'detail': (f'{len(unbled)} designed page(s) ({", ".join(unbled[:3])}) are cut at the '
                       'trim, because this book has no bleed: colour that reaches the edge may '
                       'show a white sliver where the cut wanders. Tick "Pages print to the '
                       'edge (bleed)" on the book\'s page')})
    # a picture book (#75b-2)
    if build_result.get('picture_book') and page_count:
        problem = page_plan.count_problem(page_count)
        checks.append({'label': 'Picture book pages', 'ok': not problem,
                       'detail': problem or (f'{page_count} pages — a picture book\'s length, '
                                             'in fours as printers fold them')})
    folded = build_result.get('fold_art') or []
    if folded:
        hard = build_result.get('binding') in ('hardcover', 'jacket')
        checks.append({
            'label': 'Art across the fold', 'ok': hard,
            'detail': (f'{len(folded)} spread(s) ({", ".join(folded[:3])}) run a picture across '
                       'the fold. ' + (
                           'A hardcover opens flatter, so little is lost — still keep faces '
                           'and words a little way from the middle' if hard else
                           'A paperback\'s binding swallows about 3/8" each side of the '
                           'middle: keep faces, eyes and anything important out of it, or '
                           'choose a hardcover under Send to print'))})

    missing = build_result.get('notes_unplaced', 0)
    if missing:
        checks.append({
            'label': 'Footnotes', 'ok': False,
            'detail': (f'{missing} note(s) ran out of pages — a long note near the end '
                       'of the book has no later page to continue on. Shorten it, or '
                       'set the style to put notes at the back')})

    if build_result.get('refs_unsettled'):
        checks.append({
            'label': 'Page references', 'ok': False,
            'detail': ('The page numbers in the text or the index were still moving when the '
                       'build stopped re-setting the book, so one may be a page out. Rewording '
                       'a line near a page break usually settles it — build again to check')})

    if page_count:
        trim = preset.get('trim') or {}
        lo, hi = kdp_page_range(paper, trim.get('w', 6.0), trim.get('h', 9.0))
        on = (f' on {_PAPER[paper]["label"]} paper' if paper in _PAPER else '')
        if binding in ('hardcover', 'jacket') and (retailer or 'kdp') == 'kdp':
            # KDP binds a hardcover in a narrower range than a paperback; the
            # paperback's 24-828 passed a 48-page case it would refuse
            lo, hi = _KDP_HARDCOVER_PAGES
            on = " for a hardcover"
        kdp_ok = lo <= page_count <= hi
        if (retailer or 'kdp') != 'kdp':
            # KDP's limits are KDP's: a package for another printer failed on
            # them (bug hunt 40.13). They stay as a guide, not a failed check.
            label = ('your printer' if retailer not in WRAP_RETAILERS or retailer == 'generic'
                     else WRAP_RETAILERS[retailer]['label'])
            checks.append({'label': 'Page count', 'ok': True, 'detail': (
                f'{page_count} pages — ' + (f'within KDP\'s range{on} ({lo}–{hi}). '
                                            if kdp_ok else
                                            f'outside KDP\'s range{on} ({lo}–{hi}). ')
                + f'Check the page limits {label} sets')})
            return checks
        checks.append({'label': 'Page count', 'ok': kdp_ok,
                       'detail': (f'{page_count} pages — within KDP range{on} ({lo}–{hi})'
                                  if kdp_ok else
                                  f'{page_count} pages — outside KDP range{on} ({lo}–{hi})')})

    return checks


def _epubcheck_jar():
    """Path to epubcheck.jar if the user has installed one, else None.

    Optional by design: the structural checks in `epub.check` are ours and always
    run. This is the belt-and-braces pass with the reference implementation, for
    anyone who wants it before a shop upload.
    """
    env = os.environ.get('EPUBCHECK_JAR', '').strip()
    if env and os.path.exists(env):
        return env
    # beside the program is where the README says to put it; in an installed
    # build that is the .exe's folder, not the bundle's _internal one
    exe_dir = os.path.dirname(os.path.abspath(sys.executable)) if IS_FROZEN else HERE
    for base in (DATA_DIR, exe_dir, HERE):
        p = os.path.join(base, 'epubcheck.jar')
        if os.path.exists(p):
            return p
    return None


def _run_epubcheck(epub_path):
    """One check dict from the real epubcheck, or None if it isn't available."""
    jar = _epubcheck_jar()
    if not jar or not shutil.which('java'):
        return None
    try:
        import subprocess
        proc = subprocess.run(['java', '-jar', jar, '--quiet', '--failonwarnings',
                               epub_path],
                              capture_output=True, text=True, timeout=120)
    except Exception as exc:
        # not a pass: the reference validator never gave its verdict
        return {'label': 'epubcheck', 'ok': False,
                'detail': f'epubcheck did not finish ({exc}) — the EPUB is unverified by it; '
                          'our own checks above still ran'}
    if proc.returncode == 0:
        return {'label': 'epubcheck', 'ok': True, 'detail': 'Valid EPUB 3 (reference validator)'}
    msg = (proc.stdout or proc.stderr or '').strip().splitlines()
    first = next((l for l in msg if l.strip()), 'see console for detail')
    return {'label': 'epubcheck', 'ok': False, 'detail': first[:160]}


def _press_report(pdf_name, build_result):
    """Press-check rows for a just-built interior, or None if it wasn't asked for.

    Only shown when the book was built press-ready: on an ordinary RGB build
    every row would read as a failure, when in fact the file is exactly what
    KDP and IngramSpark want.
    """
    if not pdf_name or not build_result or not build_result.get('press'):
        return None
    path = os.path.join(OUT_DIR, pdf_name)
    if not os.path.exists(path):
        return None
    try:
        return engine.press_check(path, colour=bool(build_result.get('colour')))
    except Exception:
        logging.exception('press check failed')
        return None


def _background_check(src, made='print'):
    return {'label': 'Page background', 'ok': False, 'detail': (
        f'The style’s page background {src} isn’t in the figure library, or can’t be '
        f'read, so the pages {made} without it - upload it on the Figures page, or pick '
        'another in the style')}


def _epub_checks(path, ms=None, meta=None, preset=None):
    """Our EPUB checks for a file anywhere on disk, plus epubcheck if installed.

    Takes a path rather than a name in `OUT_DIR` because the publish package
    (#67) builds its ebook in a temp folder and zips it — the same rows have to
    reach the package page and `PUBLISH-SPEC.txt`.

    A page-by-page ebook (#75c) adds what it left out of the book, which the
    file alone can't show: given the parsed manuscript and the build's meta.
    """
    try:
        checks = epub.check(path)
    except Exception:
        logging.exception('EPUB preflight failed')
        return None
    if ms is not None:
        # the file alone can't show these: a `{page: x}` to nothing went in
        # as plain "??", not a link the check below could find (39.10)
        issues = dict(ms.get('ref_issues') or {})
        try:                                 # and the Book settings pages' (41.12)
            # a page-by-page ebook leaves the Book settings pages out, and
            # says so in its own rows (45.9)
            gone = ([] if fixed_epub.wanted(meta)
                    else epub.matter_pageref_misses(ms, meta, preset))
        except Exception:
            logging.exception('matter page reference check failed')
            gone = []
        if gone:
            issues['pagerefs'] = list(issues.get('pagerefs') or []) + [
                n for n in gone if n not in (issues.get('pagerefs') or [])]
        checks += _ref_issue_checks(issues)
    if ms is not None and fixed_epub.wanted(meta):
        try:
            checks += fixed_epub.notes(ms, meta, preset)
        except Exception:
            logging.exception('page-by-page ebook notes failed')
        # its pages are drawn over the style's background, as the screen PDF's
        # are, and one gone left white text on white unannounced (40.6)
        gone = engine.page_background_missing(preset or {})
        if gone:
            checks.append(_background_check(gone, 'are drawn'))
    if ms is not None and preset and not fixed_epub.wanted(meta):
        # the style's own pictures: the builder leaves the chapter art out and
        # sets the scene glyph in place of its picture, so the file holds no
        # "missing image" note for the check above to find
        art = engine.chapter_art_src(preset)
        path = engine._figure_asset_path(art) if art else None
        if art and ms.get('chapters') and (not path or engine.picture_unreadable(path)):
            checks.append({'label': 'Chapter art', 'ok': False, 'detail': (
                f'The style\u2019s chapter-opening picture {os.path.basename(art)} isn\u2019t '
                'in the figure library, or can\u2019t be read, so the chapters open without '
                'it - upload it on the Figures page, or pick another in the style')})
        scene = engine.scene_image_missing(preset)
        if scene and any(b[0] == 'scene' for ch in ms.get('chapters', [])
                         for b in ch.get('blocks', [])):
            checks += _missing_checks(scene_image=scene)
    if ms is not None and meta is not None:
        # a placed design whose picture or font has gone renders without it,
        # yet as a whole picture - the file alone reads as complete (35.10)
        for name, what, names in engine.pages_incomplete(ms, meta, (preset or {}).get('trim')):
            checks.append({'label': 'Designed pages', 'ok': False,
                           'detail': f'“{name}”: {what.replace("off the cover", "off the page")}: '
                                     f'{", ".join(names[:5])}'})
    if meta is not None and meta.get('cover_mode') == 'designed'             and not meta.get('cover_template_data'):
        # the EPUB's own checks only see a cover it declares: one left off
        # because its template was deleted read as all clear
        checks += _missing_checks(template_gone=meta.get('cover_template') or '?')
    if meta is not None and meta.get('cover_overflow'):
        # its cover is page 1 of the book, rasterised: copy cut short there
        # is cut short here too (49.10)
        checks.append({'label': 'Cover copy', 'ok': False, 'detail': (
            'The front cover\u2019s copy is too long to fit: it runs past the footer, '
            'so its last lines are left off. Shorten it in the cover editor')})
    extra = _run_epubcheck(path)
    if extra:
        checks.append(extra)
    return checks


def _epub_preflight(epub_name, ms=None, meta=None, preset=None):
    """Checks for a just-built EPUB, or None if this book didn't make one."""
    if not epub_name:
        return None
    path = os.path.join(OUT_DIR, epub_name)
    if not os.path.exists(path):
        return None
    return _epub_checks(path, ms, meta, preset)


def _cover_jpeg_size(path):
    """(width, height) in pixels of a rendered cover JPEG, or None.

    Only for the spec sheet: a store listing asks for pixels, and the number
    depends on the style's trim, so it can't be stated once and reused.
    """
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def print_spec(page_count, preset, retailer=None, binding=None):
    """Return a dict of spine widths and minimum inside-margin info for the result page.

    With a book's printer and binding (a project's results), the spines are
    worked out as Send to print and the wrap work them out - IngramSpark's
    barcode page bound in, a case's boards added - and the table says for what.
    Without them (a one-off build) they are a paperback's, and say so.
    """
    inside    = preset['margins']['inside']
    kdp_min   = _min_inside(page_count, _KDP_MARGINS)
    ingram_min = _min_inside(page_count, _INGRAM_MARGINS)
    retailer = retailer if retailer in WRAP_RETAILERS else None
    binding = binding if binding in ('paperback', 'hardcover', 'jacket') else 'paperback'
    bound = bound_pages(retailer or 'kdp', page_count)
    board = HARDCOVER['board'] if binding in ('hardcover', 'jacket') else 0.0
    what = {'paperback': 'paperback', 'hardcover': 'hardcover (boards included)',
            'jacket': 'dust jacket (boards included)'}[binding]
    return {
        'page_count': page_count,
        'inside':     round(inside, 3),
        # an odd count is bound with a blank on the back of its last leaf, so
        # the spine is that leaf thicker - as the wrap and Send to print have it
        'spines':     {k: round(bound * v['ppi'] + board, 4)
                       for k, v in _PAPER.items()},
        'spine_for':  (f'{WRAP_RETAILERS[retailer]["label"]} {what}' if retailer
                       else what),
        'paper':      {k: v['label'] for k, v in _PAPER.items()},
        'kdp_min':    kdp_min,
        'ingram_min': ingram_min,
        'kdp_ok':     (inside >= kdp_min)    if kdp_min    else None,
        'ingram_ok':  (inside >= ingram_min) if ingram_min else None,
    }


# ----------------------------------------------------------------- presets
DEFAULTS = {
    'name': 'Untitled style', 'description': '',
    'trim': {'w': 6.0, 'h': 9.0},
    'margins': {'top': 0.75, 'bottom': 0.8, 'inside': 0.85, 'outside': 0.6},
    'font_family': 'Book',
    'font_files': {'regular': 'Book-Regular.ttf', 'bold': 'Book-Bold.ttf',
                   'italic': 'Book-Italic.ttf'},
    'body': {'size': 11.0, 'leading': 15.5, 'indent': 0.3, 'justify': True,
             'hyphenate': False},
    'chapter': {'start': 'recto', 'sink': 1.1, 'show_number': True,
                'number_format': 'Chapter {n}', 'number_size': 12.0,
                'title_size': 18.0, 'after_title': 0.45,
                'open_style': 'smallcaps_leadin', 'leadin_words': 4,
                'dropcap_lines': 3},
    # An illustration printed on every chapter opener: a filename in figures/
    # (or an absolute path). '' — the default — means no art, so every style
    # written before this feature opens exactly as it did.
    'chapter_art': {'image': '', 'position': 'above', 'width': 0.32,
                    'align': 'center', 'gap': 0.16, 'max_height': 1.6},
    'part_divider': {'show_number': True, 'number_format': 'Part {n}',
                     'number_size': 13.0, 'title_size': 26.0, 'sink': 0.38},
    'document_block': {'frame': 'ruled', 'indent': 0.25, 'font_size': 0,
                       'first_indent': 0.0, 'space_around': 12.0,
                       'header_size': 9.5, 'dateline_style': 'italic'},
    'poem': {'font_size': 0, 'line_leading': 1.32, 'indent': 0.5,
             'runover_indent': 0.28, 'stanza_spacing': 9.0, 'space_around': 14.0,
             'align': 'left', 'title_size': 0, 'title_style': 'italic',
             'title_space': 8.0},
    'figure': {'width': 0.8, 'align': 'center', 'max_height': 0.8,
               'space_around': 12.0, 'caption_size': 0, 'caption_style': 'italic',
               'caption_align': 'center', 'caption_gap': 5.0},
    'list': {'bullet': '•', 'number_format': '{n}.', 'indent': 0.25,
             'marker_gap': 0.22, 'item_gap': 3.0, 'space_around': 10.0,
             'font_size': 0, 'line_leading': 1.35},
    'quote': {'indent': 0.35, 'right_indent': 0.35, 'first_indent': 0.0,
              'font_size': 0, 'line_leading': 1.35, 'style': 'regular',
              'space_around': 11.0, 'para_gap': 4.0,
              'source_style': 'italic', 'source_align': 'right', 'source_gap': 3.0},
    'align': {'space_around': 9.0, 'indent': 0.0, 'para_gap': 3.0},
    # the game blocks (#74): read-aloud boxes, sidebars and stat blocks. Every
    # colour has a print_ twin, the value every build uses until the colour
    # screen PDF arrives; see engine.GAME_BLOCK_DEFAULTS
    **copy.deepcopy(engine.GAME_BLOCK_DEFAULTS),
    # rules: "all" (a full grid) | "horizontal" | "header" (the book default —
    # a rule above, under the header and at the foot) | "none"
    'table': {'font_size': 0, 'line_leading': 1.3, 'header_style': 'bold',
              'rules': 'header', 'rule_width': 0.5, 'cell_pad_x': 5.0,
              'cell_pad_y': 3.0, 'space_around': 12.0, 'width': 1.0,
              'align': 'center', 'caption_size': 0, 'caption_style': 'italic',
              'caption_align': 'center', 'caption_gap': 5.0},
    # Links are clickable in both outputs. `underline` is the print setting;
    # `color`/`epub_underline` style them in the ebook only.
    'link': {'underline': False, 'color': '', 'epub_underline': True},
    'endnotes': {'placement': 'end',
                 'heading': 'Notes', 'group_by_chapter': True, 'font_size': 0,
                 'line_leading': 1.35, 'indent': 0.3, 'entry_gap': 3.0,
                 'group_gap': 12.0, 'marker_scale': 0.62,
                 'foot_gap': 10.0, 'foot_rule': True, 'foot_rule_width': 0.3,
                 'foot_max_height': 0.4},
    # type: glyph (typed characters) | ornament (a bundled vector mark) | image
    # (your own artwork). `ornament_width` is a fraction of the text column;
    # 0 means "use the ornament's own recommended width" — see ornaments.py.
    'scene_break': {'type': 'glyph', 'glyph': '* * *', 'size': 11.0, 'gap': 9.0,
                    'image': '', 'ornament': '', 'ornament_width': 0.0},
    # content: "book" (author on the verso, title on the recto, as always) |
    # "chapter" (title / chapter) | "section" (chapter / the current `##`)
    'running_head': {'show': True, 'caps': True, 'size': 8.5, 'gap': 0.28,
                     'content': 'book'},
    'folio': {'show': True, 'position': 'outer', 'size': 9.5, 'gap': 0.42,
              'hide_on_opener': True},
    # `###` section and `####` sub-section headings (#74 Phase 2). A size of 0
    # is the body size; style is bold | italic | regular; align left | center
    'headings': {'section_style': 'bold', 'section_align': 'left', 'section_size': 0,
                 'subsection_style': 'italic', 'subsection_align': 'left',
                 'subsection_size': 0},
    # how deep the contents page goes: 1 = chapters, 2 adds `##` subheads,
    # 3 `###` sections, 4 `####` sub-sections
    'toc': {'depth': 1},
    # the colour screen PDF's palette (#74 Phase 3): page, text, and the heading
    # and accent colours; '' keeps the print look. Print builds never read it
    'screen': dict(engine.SCREEN_DEFAULTS),
    # a picture under every screen page (figure library; the app makes the
    # parchment), over the page colour or `color`, at `opacity`. Screen-only
    'page_background': dict(engine.PAGE_BACKGROUND_DEFAULTS),
    # page furniture: a header bar, footer band and corner pieces on every body
    # page (ornaments.FURNITURE ids, '' = none) and their screen colour
    'furniture': dict(engine.FURNITURE_DEFAULTS),
    # one column or two (#74 Phase 4): the gap between them in inches, a
    # hairline rule down it, and whether a chapter's last page evens them out.
    # Print and screen PDFs only: an ebook is always one column
    'columns': dict(engine.COLUMNS_DEFAULTS),
}


COVER_DEFAULTS = {
    'name': 'Untitled cover', 'description': '',
    'fonts': {'display': 'Book-Bold.ttf', 'serif': 'Book-Regular.ttf',
              'italic': 'Book-Italic.ttf'},
    'palette': {'bg_top': '#101a29', 'bg_bottom': '#080d15', 'gold': '#c6a866',
                'teal': '#5fb2b2', 'ink': '#ece3d0', 'muted': '#8b93a3'},
    'border': {'color': 'gold', 'inset': 0.42, 'gap': 0.055, 'line': 1.0,
               'corner': 0.5, 'corner_line': 1.3},
    'collection': {'size': 12.5, 'tracking': 3.4, 'color': 'gold',
                   'top': 0.70, 'bottom': 0.115},
    'kicker': {'size': 11, 'tracking': 0.4, 'color': 'muted', 'y': 0.665},
    'title': {'size': 40, 'leading': 46, 'tracking': 0.6, 'color': 'gold', 'y': 0.585},
    'accent': {'size': 21, 'tracking': 1.4, 'color': 'teal', 'gap': 0.008},
    'ornament': {'color': 'gold', 'size': 2.4, 'spacing': 9, 'rule': 0.8,
                 'rule_len': 0.8, 'gap': 0.05},
    'epigraph': {'size': 10.5, 'leading': 15, 'tracking': 0.2, 'color': 'muted',
                 'width': 0.62, 'top': 0.375},
    'studio': {'size': 8.5, 'tracking': 2.4, 'color': 'muted', 'y': 0.088},
    # --- enrichment (all optional, backward-compatible) ---
    'design': 'classic-frame',                   # classic-frame | photographic (design family)
    'layout': 'centered',                        # centered | top | bottom | band
    'background': {'image': '', 'vignette': 0.0,
                   'overlay': {'color': 'bg_bottom', 'opacity': 0.0}},
    'panel': {'enabled': False, 'color': 'bg_bottom', 'opacity': 0.55,
              'top': 0.66, 'bottom': 0.34},      # translucent title panel
    'emblems': [],                               # positioned logo/badge slots
}

# cover design families (front-cover renderer selected by the template's `design` key)
COVER_DESIGNS = ['classic-frame', 'photographic', 'typographic', 'geometric', 'vintage',
                 'minimal', 'stripe', 'postcard']

# gallery categories: templates are grouped by their design family, in this order, each
# with a display label + one-line blurb. Any template whose `design` isn't a known family
# falls under Classic Frame. (key, label, blurb)
COVER_CATEGORIES = [
    ('classic-frame', 'Classic Frame', 'Ornamented border, centred title'),
    ('photographic',  'Photographic',  'Full-bleed cover art'),
    ('typographic',   'Typographic',   'Type-forward, no frame'),
    ('geometric',     'Geometric',     'Flat colour blocks'),
    ('vintage',       'Vintage',       'Retro paperback'),
    ('minimal',       'Minimal',       'Quiet, lots of whitespace'),
    ('stripe',        'Stripe',        'Side colour band, editorial'),
    ('postcard',      'Postcard',      'Framed inset art'),
]
COVER_LAYOUTS = ['centered', 'top', 'bottom', 'band']
# palette keys an image overlay / panel may tint with (in addition to the 4 accents)
COVER_FILL_KEYS = ['bg_bottom', 'bg_top', 'ink', 'gold', 'teal', 'muted']
EMBLEM_SLOTS = ['top-center', 'top-left', 'top-right',
                'center', 'bottom-center', 'bottom-left', 'bottom-right']

# palette keys an element's colour may reference (the editor offers these as a dropdown)
COVER_PALETTE_KEYS = ['gold', 'teal', 'ink', 'muted']


def _slug_or_blank(name):
    """`slugify` without a default, for callers that supply their own.

    Accents are folded first ("Été" -> "ete"; they used to vanish with the
    letter, "t"). A name in another script has nothing left, so the caller's
    default applies - which must fit the thing named: `slugify`'s own "style"
    named a book titled in Cyrillic "style" and its PDF "style-....pdf".

    At most SLUG_MAX characters, cut at a word: a whole long title made file
    paths Windows refuses (260 characters, History's included), so a book with
    a long name could not be made at all.
    """
    import unicodedata
    folded = ''.join(c for c in unicodedata.normalize('NFKD', name or '')
                     if not unicodedata.combining(c))
    slug = re.sub(r'[^a-z0-9]+', '-', folded.lower()).strip('-')
    if len(slug) > SLUG_MAX:
        cut = slug[:SLUG_MAX + 1]
        slug = (cut.rsplit('-', 1)[0] if '-' in cut[SLUG_MAX // 2:] else cut[:SLUG_MAX])
    slug = slug.strip('-')
    # Windows will not open a file named for a device, extension or not: a book
    # titled "Con" lost its EPUB (con.epub) from a publish package
    if slug in _WIN_RESERVED:
        slug += '-book'
    return slug


SLUG_MAX = 60
_WIN_RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(10)),
                 *(f'lpt{i}' for i in range(10))}


def slugify(name):
    return _slug_or_blank(name) or 'style'


def list_presets():
    items = []
    for fn in sorted(os.listdir(PRESET_DIR)):
        if fn.endswith('.json'):
            try:
                data = read_style(os.path.join(PRESET_DIR, fn))
            except (OSError, DamagedFile):
                continue        # named by `damaged_files`, not dropped silently
            items.append({'id': fn[:-5], 'data': data})
    return items


def load_preset(pid):
    path = os.path.join(PRESET_DIR, secure_filename(pid) + '.json')
    if not os.path.exists(path):
        abort(404)
    return _damaged_as('style', pid, read_style, path)


def list_cover_templates():
    """Text-driven cover templates from ./covers, one JSON per house style."""
    items = []
    for fn in sorted(os.listdir(COVER_DIR)):
        if fn.endswith('.json'):
            try:
                data = repair_cover_template(fn[:-5], read_cover(os.path.join(COVER_DIR, fn)))
            except (OSError, DamagedFile):
                continue
            items.append({'id': fn[:-5], 'data': data})
    return items


def group_cover_templates(items):
    """Group listed cover templates by design family for the gallery picker, in
    COVER_CATEGORIES order. Returns [{key, label, blurb, tiles:[...]}]; empty groups
    drop out; an unknown `design` lands under Classic Frame. `tiles` (not `items`) so
    Jinja `g.tiles` never collides with dict.items()."""
    known = {k for k, _, _ in COVER_CATEGORIES}
    buckets = {k: [] for k, _, _ in COVER_CATEGORIES}
    for item in items:
        d = item.get('data', {}).get('design') or 'classic-frame'
        buckets[d if d in known else 'classic-frame'].append(item)
    groups = []
    for key, label, blurb in COVER_CATEGORIES:
        tiles = sorted(buckets[key],
                       key=lambda it: (it['data'].get('name') or it['id']).lower())
        if tiles:
            groups.append({'key': key, 'label': label, 'blurb': blurb, 'tiles': tiles})
    return groups


def load_cover_template(cid):
    if not cid:
        return None
    path = os.path.join(COVER_DIR, secure_filename(cid) + '.json')
    if not os.path.exists(path):
        return None
    return repair_cover_template(cid, _damaged_as('cover', cid, read_cover, path))


# Each design family's own settings, which the cover editor before 1.3.0
# dropped on every save (with kicker.leading): the cover then fell back to the
# family's defaults - a different-looking cover.
FAMILY_BLOCKS = {'geometric': 'blocks', 'typographic': 'typo', 'vintage': 'vintage',
                 'minimal': 'minimal', 'stripe': 'stripe', 'postcard': 'postcard'}


def repair_cover_template(cid, tpl):
    """A template that lost its family's settings to the old editor, given back
    what it lost from the bundled template it is: the same id (a bundled one
    edited in place), or a copy of it by name ("X (copy)", as Clone names it).
    Only missing settings are filled in, never ones the writer set, and the
    repaired file is saved, so it happens once. A template that can't be traced
    to a bundled one (renamed, or made from New) is left as it is."""
    block = FAMILY_BLOCKS.get(tpl.get('design')) if isinstance(tpl, dict) else None
    if not block or block in tpl:
        return tpl
    name = str(tpl.get('name', ''))
    while name.endswith(' (copy)'):
        name = name[:-len(' (copy)')]
    src_dir = resource_path('covers')
    source = None
    for fn in sorted(os.listdir(src_dir)) if os.path.isdir(src_dir) else []:
        if not fn.endswith('.json'):
            continue
        try:
            with open(os.path.join(src_dir, fn), encoding='utf-8') as f:
                cand = json.load(f)
        except (OSError, ValueError):
            continue
        if block in cand and cand.get('design') == tpl.get('design') and \
                (fn[:-5] == secure_filename(cid) or cand.get('name') == name):
            source = cand
            break
    if source is None:
        return tpl

    def fill(dst, src):
        for k, v in src.items():
            if k not in dst:
                dst[k] = json.loads(json.dumps(v))
            elif isinstance(v, dict) and isinstance(dst[k], dict):
                fill(dst[k], v)
    fill(tpl, source)
    try:
        save_cover_template(cid, tpl)
    except OSError:
        pass
    return tpl


def save_cover_template(cid, data):
    path = os.path.join(COVER_DIR, secure_filename(cid) + '.json')
    # all at once, as books are: an interrupted plain write left an empty file
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


# Picking a free id and saving under it are one step: two new styles (or
# templates) of one name saved at once both picked the same free id and the
# second save replaced the first (bug hunt 34.10)
_NEW_ID_LOCK = threading.RLock()


def save_new_cover_template(base, data):
    """Save a new cover template under a free id made from `base`; return it."""
    with _NEW_ID_LOCK:
        cid = unique_cover_id(base)
        save_cover_template(cid, data)
    return cid


def unique_cover_id(base):
    cid, n = base, 2
    # a deleted bundled template's id stays reserved: a new one under it would
    # take over the books still naming it, and Restore defaults would skip it
    existing = ({i['id'] for i in list_cover_templates()} | _ids_in(COVER_DIR)
                | _bundled_ids('covers'))
    while cid in existing:
        cid = f'{base}-{n}'
        n += 1
    return cid


# Book faces that ship with the app, each with a Regular/Bold/Italic. The shipped
# presets point at these; every one is OFL (licence texts in fonts/licenses/), so
# they may be embedded in a book. Protected from deletion/overwrite in the Fonts
# manager — deleting one would silently drop a preset back to Times.
BUILTIN_FAMILIES = ('Book',          # Libre Baskerville
                    'EBGaramond', 'Vollkorn', 'Alegreya',
                    'CrimsonPro', 'Lora', 'Spectral',
                    'Andika')        # SIL's face for new readers (#75a)
# Display faces for titles and headings (a style's `display` font, #74 Phase
# 3): capitals-only designs with no italic, so they ship as Regular and Bold.
BUILTIN_DISPLAY = ('Cinzel', 'CinzelDecorative')
BUILTIN_FONTS = ({f'{fam}-{role}.ttf'
                  for fam in BUILTIN_FAMILIES
                  for role in ('Regular', 'Bold', 'Italic')}
                 | {f'{fam}-{role}.ttf' for fam in BUILTIN_DISPLAY
                    for role in ('Regular', 'Bold')})
FONT_EXTS = ('.ttf', '.otf')


def _projects_for_wrap():
    """Summaries used by the cover editor's 'From a book' wrap picker."""
    out = []
    for item in list_projects():
        p = item['data']
        trim = _load_preset_or_default(p.get('preset', '')).get('trim', {})
        # the book's Send to print settings too: the spine's width depends on the
        # paper and binding, so a wrap filled from a book without them was cut
        # for a different book (found by test_cover_editor.py)
        pr = {**PRINT_DEFAULTS, **{k: p[k] for k in PRINT_DEFAULTS if k in p}}
        out.append({
            'id': item['id'],
            'name': p.get('name') or p.get('title') or item['id'],
            'page_count': p.get('last_page_count', ''),
            'trim_w': trim.get('w', 6.0),
            'trim_h': trim.get('h', 9.0),
            'title': p.get('title', ''),
            'author': p.get('author', ''),
            'publisher': p.get('publisher', ''),
            'retailer': pr['print_retailer'] if pr['print_retailer'] in WRAP_RETAILERS else '',
            'paper': pr['print_paper'] if pr['print_paper'] in _PAPER else '',
            'binding': pr['print_binding'] if pr['print_binding'] in _WRAP_SUFFIX else '',
            'blurb': pr['print_blurb'],
            'flap_blurb': pr['print_flap_blurb'],
            'flap_bio': pr['print_flap_bio'],
        })
    return out


def list_fonts():
    """Embeddable faces available in fonts/, for the editors' font pickers."""
    try:
        return sorted(f for f in os.listdir(FONT_DIR)
                      if f.lower().endswith(FONT_EXTS))
    except OSError:
        return []


def _is_embeddable_font(path):
    """True if ReportLab can load the file (i.e. it will embed in a PDF).

    Loaded, not registered: a registered name keeps its first file, so a probe
    by name passed a broken file uploaded under a name a good one had used.
    """
    try:
        from reportlab.pdfbase.ttfonts import TTFont
        TTFont('_probe', path)
        return True
    except Exception:
        return False


def save_preset(pid, data):
    path = os.path.join(PRESET_DIR, secure_filename(pid) + '.json')
    # all at once, as books are: an interrupted plain write left an empty file
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


def save_new_preset(base, data):
    """Save a new style under a free id made from `base`; return it."""
    with _NEW_ID_LOCK:
        pid = unique_id(base)
        save_preset(pid, data)
    return pid


def unique_id(base):
    pid, n = base, 2
    # `new` is the editor's own address (/editor/new opens a blank style), so a
    # style called "New" saved there could never be opened again
    # a deleted bundled style's id stays reserved (as for covers)
    existing = ({i['id'] for i in list_presets()} | _ids_in(PRESET_DIR) | {'new'}
                | _bundled_ids('presets'))
    while pid in existing:
        pid = f'{base}-{n}'
        n += 1
    return pid


# ----------------------------------------------------------------- projects
def list_projects():
    items = []
    for fn in sorted(os.listdir(PROJECT_DIR)):
        if fn.endswith('.json'):
            try:
                data = read_book(os.path.join(PROJECT_DIR, fn))
            except (OSError, DamagedFile):
                continue
            try:
                data = upgrade_project(data)
            except Exception:
                # one book's odd design must not take the whole shelf down
                logging.error('Upgrading %s failed: %s', fn, traceback.format_exc())
            items.append({'id': fn[:-5], 'data': data})
    return sorted(items, key=lambda x: str(x['data'].get('updated') or ''), reverse=True)


def load_project(pid):
    path = os.path.join(PROJECT_DIR, secure_filename(pid) + '.json')
    if not os.path.exists(path):
        abort(404)
    return upgrade_project(_damaged_as('book', pid, read_book, path))


def upgrade_project(proj):
    """A book saved by an older version, read as this one would have saved it.

    - No `cover_mode` (books from before designed covers): the uploaded cover,
      if there is one, was page 1 - every version used `cover_file` whatever the
      mode until 1.2.3 made "none" mean none. Without this such a book lost its
      cover, and an unchanged save on the Edit page made that permanent.
    - A wrap design from before 1.3.0: see `wrap_design.upgrade`.
    """
    if 'cover_mode' not in proj:
        proj['cover_mode'] = 'image' if proj.get('cover_file') else 'none'
    if proj.get('wrap_design'):
        proj['wrap_design'] = wrap_design.upgrade(proj['wrap_design'])
    return proj


_PROJECT_LOCK = threading.RLock()


def save_project_file(pid, data):
    path = os.path.join(PROJECT_DIR, secure_filename(pid) + '.json')
    # all at once: a plain write that was interrupted left a half-written book
    # that no page could open
    with _PROJECT_LOCK:
        _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))
        _RESERVED_IDS.discard(secure_filename(pid))   # its file holds the id now


def update_project(pid, changes):
    """Write `changes` into the book as it is on disk now; the book, or None if gone.

    For work that takes seconds between reading a book and recording what it
    made (a build, a package). Saving the copy it read wrote back whatever that
    copy held, so a settings save or a manuscript editor save made meanwhile in
    another tab was quietly undone - the editor's first save of a .docx book
    points the book at its new .md, and losing that hid the writer's text.
    """
    path = os.path.join(PROJECT_DIR, secure_filename(pid) + '.json')
    with _PROJECT_LOCK:
        if not os.path.exists(path):
            return None
        proj = upgrade_project(_damaged_as('book', pid, read_book, path))
        proj.update(changes)
        save_project_file(pid, proj)
    return proj


def _record_build(pid, done, started, created):
    """Write a finished build's downloads into the book, as `update_project`
    does, unless they no longer belong there; the book, or None.

    Two things can make them not belong. A newer build of the same book (begun
    later, finished sooner) has recorded its edition already: the older one
    finishing last put its stale PDF on the shelf. Or the book was deleted while
    this built and a new one took its id: the old book's files and page count
    landed on it. `started` is when this build read the book (microseconds, so
    two in one second still order); `created` the book's own birth stamp then.
    """
    path = os.path.join(PROJECT_DIR, secure_filename(pid) + '.json')
    with _PROJECT_LOCK:
        if not os.path.exists(path):
            return None
        proj = upgrade_project(_damaged_as('book', pid, read_book, path))
        if created and proj.get('created') and proj.get('created') != created:
            return None                             # another book has this id now
        if str(proj.get('build_started') or '') > started:
            return proj                             # a newer edition is on the shelf
        done = dict(done, build_started=started)
        # the edition is the book as it was read: a save made while it built
        # is newer than it, and the shelf says "changed since"
        done['built'] = started[:19]
        done['updated'] = max(str(proj.get('updated') or ''), started[:19])
        proj.update(done)
        save_project_file(pid, proj)
    return proj


def _record_package(pid, done, started, created):
    """`_record_build` for a print/publish package; the book, or None.

    The same two guards: a package for a book deleted and recreated under its
    id lands nowhere, and one begun before the package already on the shelf
    leaves it there. Its page count also yields to a regular build begun
    later, whose interior is the newer book.
    """
    path = os.path.join(PROJECT_DIR, secure_filename(pid) + '.json')
    with _PROJECT_LOCK:
        if not os.path.exists(path):
            return None
        proj = upgrade_project(_damaged_as('book', pid, read_book, path))
        if created and proj.get('created') and proj.get('created') != created:
            return None                             # another book has this id now
        if str(proj.get('package_started') or '') > started:
            return proj                             # a newer package is on the shelf
        done = dict(done, package_started=started)
        if str(proj.get('build_started') or '') > started:
            done.pop('last_page_count', None)       # a newer build counted the pages
        proj.update(done)
        save_project_file(pid, proj)
    return proj


def _claim_out(name, folder=None):
    """`name` in the folder (OUT_DIR), or name-2, name-3...: created empty there,
    so a second build in the same second can't be handed the same file to write."""
    folder = folder or OUT_DIR
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(name)
    n = 1
    while True:
        cand = name if n == 1 else f'{stem}-{n}{ext}'
        try:
            os.close(os.open(os.path.join(folder, cand),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return cand
        except FileExistsError:
            n += 1


def _drop_out(name, folder=None):
    """Remove a claimed output that never got written."""
    if name:
        try:
            os.remove(os.path.join(folder or OUT_DIR, name))
        except OSError:
            pass


def _ids_in(folder, ext='.json'):
    """The ids a folder's files take, readable or not: a listing skips a file
    it can't parse, and an id picked from that would be saved over it."""
    try:
        return {f[:-len(ext)] for f in os.listdir(folder) if f.endswith(ext)}
    except OSError:
        return set()


# ids handed out but not saved yet: two books made at once under one name
# both picked the free id, copied into one manuscript path and saved one record
_RESERVED_IDS = set()


def unique_project_id(base):
    pid, n = base, 2
    with _PROJECT_LOCK:
        # a history folder left by a book deleted before 1.3.1 would otherwise be
        # handed to the next book of that name, and its Restore offer the old text
        try:
            leftovers = set(os.listdir(HISTORY_DIR))
        except OSError:
            leftovers = set()
        existing = ({i['id'] for i in list_projects()} | _ids_in(PROJECT_DIR) | leftovers
                    | _RESERVED_IDS)
        while pid in existing:
            pid = f'{base}-{n}'
            n += 1
        _RESERVED_IDS.add(pid)       # held until the book is saved
    return pid


def _f(form, key, default):
    try:
        v = float(form.get(key, default))
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default      # NaN would be written as JSON


def _fsize(form, key, default):
    """A type size from the cover editor: a size of 0 or less draws nothing and
    broke the classic frame's shrink-to-fit (it scales by the size), so it falls
    back to the template's own. No cover is taller than 1000 pt, and a size
    like 1e18 kept its shrink-to-fit stepping down a point at a time forever."""
    v = _f(form, key, default)
    return min(v, engine._MAX_TYPE) if v > 0 else default


# What each style number may be. The editor's page can't hold these back (its
# `step`s made the browser refuse a saved 0.35 sink and half the standard trims,
# so the form is `novalidate`); out of range is clamped here. Wide enough for
# every style any release shipped or a user has saved; they stop a typed 0 body
# size (a book of invisible text) or a sink taller than the page.
_PT, _IN = (0.0, 144.0), (0.0, 4.0)          # a space in points / in inches
STYLE_RANGES = {
    'trim_w': (2.0, 20.0), 'trim_h': (2.0, 20.0),
    'm_top': _IN, 'm_bottom': _IN, 'm_inside': _IN, 'm_outside': _IN,
    'b_size': (4.0, 72.0), 'b_leading': (2.0, 144.0), 'b_indent': (0.0, 3.0),
    'b_para_space': (0.0, 72.0),
    'c_sink': (0.0, 10.0), 'c_number_size': (1.0, 144.0), 'c_title_size': (1.0, 144.0),
    'c_after_title': _IN, 'c_leadin_words': (0.0, 40.0), 'c_dropcap_lines': (1.0, 10.0),
    'ca_width': (0.05, 1.0), 'ca_gap': _IN, 'ca_max_height': (0.1, 20.0),
    'pd_number_size': (1.0, 144.0), 'pd_title_size': (1.0, 144.0), 'pd_sink': (0.0, 1.0),
    'db_indent': _IN, 'db_font_size': (0.0, 72.0), 'db_first_indent': _IN,
    'db_space_around': _PT, 'db_header_size': (1.0, 72.0),
    'fig_width': (0.05, 1.0), 'fig_max_height': (0.1, 1.0), 'fig_space_around': _PT,
    'fig_caption_size': (0.0, 72.0), 'fig_caption_gap': _PT,
    'li_indent': _IN, 'li_marker_gap': _IN, 'li_item_gap': _PT, 'li_space_around': _PT,
    'li_font_size': (0.0, 72.0), 'li_line_leading': (0.5, 5.0),
    'q_indent': _IN, 'q_right_indent': _IN, 'q_first_indent': _IN,
    'q_font_size': (0.0, 72.0), 'q_line_leading': (0.5, 5.0), 'q_space_around': _PT,
    'q_para_gap': _PT, 'q_source_gap': _PT,
    'al_space_around': _PT, 'al_indent': _IN, 'al_para_gap': _PT,
    'tb_font_size': (0.0, 72.0), 'tb_line_leading': (0.5, 5.0), 'tb_rule_width': (0.0, 10.0),
    'tb_cell_pad_x': _PT, 'tb_cell_pad_y': _PT, 'tb_space_around': _PT,
    'tb_width': (0.2, 1.0), 'tb_caption_size': (0.0, 72.0), 'tb_caption_gap': _PT,
    'en_foot_gap': _PT, 'en_foot_rule_width': (0.0, 1.0), 'en_foot_max_height': (0.1, 0.8),
    'en_font_size': (0.0, 72.0), 'en_line_leading': (0.5, 5.0), 'en_indent': _IN,
    'en_entry_gap': _PT, 'en_group_gap': _PT, 'en_marker_scale': (0.2, 2.0),
    's_size': (1.0, 144.0), 's_gap': _PT, 'sb_ornament_width': (0.0, 1.0),
    'rh_size': (1.0, 72.0), 'rh_gap': _IN, 'fo_size': (1.0, 72.0), 'fo_gap': _IN,
    'hd_section_size': (0.0, 72.0), 'hd_subsection_size': (0.0, 72.0),
    'pb_opacity': (0.0, 1.0),
    'col_gap': (0.1, 1.0),
}


# The game blocks' fields (#74), one list driving the style editor's form, the
# parser and the ranges: (key, kind, label, hint, range or choices, step).
# `color` fields are the print colours, the ones every build uses today; the
# screen colours ride along unseen (`hidden`) until the colour screen PDF
# exists, so saving a style never loses them.
_STYLES = (('regular', 'Regular'), ('italic', 'Italic'))
_FACES = (('bold', 'Bold'), ('regular', 'Regular'), ('italic', 'Italic'),
          ('bolditalic', 'Bold italic'), ('smallcaps', 'Small caps'))
_SIZE0 = (0.0, 72.0)
GAME_BLOCK_FIELDS = (
    ('readaloud', 'ra', 'Read-aloud boxes', '~~~ readaloud title="…"', (
        ('font_size', 'num', 'Size', 'points · 0 = body size', _SIZE0, 0.25),
        ('line_leading', 'num', 'Leading', '× size', (0.5, 5.0), 0.05),
        ('style', 'choice', 'Text', '', _STYLES, None),
        ('title_style', 'choice', 'Title', 'from title="…"', _FACES, None),
        ('rule', 'choice', 'Rule', '', (('left', 'At the left'), ('box', 'A box'),
                                       ('top-bottom', 'Above and below'), ('none', 'None')), None),
        ('rule_width', 'num', 'Rule width', 'points', (0.0, 12.0), 0.25),
        ('print_rule_color', 'color', 'Rule colour', '#rrggbb', None, None),
        ('print_fill', 'color', 'Fill', '#rrggbb · blank = none', None, None),
        ('pad_x', 'num', 'Padding across', 'points', _PT, 0.5),
        ('pad_y', 'num', 'Padding down', 'points', _PT, 0.5),
        ('para_gap', 'num', 'Between paragraphs', 'points', _PT, 0.5),
        ('space_around', 'num', 'Space around', 'points', _PT, 0.5),
        ('fill', 'color', 'Screen fill', '#rrggbb · the screen PDF', None, None),
        ('rule_color', 'color', 'Screen rule', '#rrggbb · the screen PDF', None, None),
    )),
    ('sidebar', 'sd', 'Sidebars', '~~~ sidebar title="…"', (
        ('font_size', 'num', 'Size', 'points · 0 = body size', _SIZE0, 0.25),
        ('line_leading', 'num', 'Leading', '× size', (0.5, 5.0), 0.05),
        ('style', 'choice', 'Text', '', _STYLES, None),
        ('title_style', 'choice', 'Title', '', _FACES, None),
        ('title_size', 'num', 'Title size', 'points · 0 = text size', _SIZE0, 0.25),
        ('title_caps', 'check', 'Title in capitals', '', None, None),
        ('print_title_color', 'color', 'Title colour', '#rrggbb', None, None),
        ('print_title_fill', 'color', 'Title bar', '#rrggbb · blank = none', None, None),
        ('border_width', 'num', 'Border width', 'points', (0.0, 12.0), 0.25),
        ('print_border_color', 'color', 'Border colour', '#rrggbb', None, None),
        ('print_fill', 'color', 'Fill', '#rrggbb · blank = none', None, None),
        ('pad_x', 'num', 'Padding across', 'points', _PT, 0.5),
        ('pad_y', 'num', 'Padding down', 'points', _PT, 0.5),
        ('para_gap', 'num', 'Between paragraphs', 'points', _PT, 0.5),
        ('space_around', 'num', 'Space around', 'points', _PT, 0.5),
        ('fill', 'color', 'Screen fill', '#rrggbb · the screen PDF', None, None),
        ('border_color', 'color', 'Screen border', '#rrggbb · the screen PDF', None, None),
        ('title_fill', 'color', 'Screen title bar', '#rrggbb · the screen PDF', None, None),
        ('title_color', 'color', 'Screen title', '#rrggbb · the screen PDF', None, None),
    )),
    ('statblock', 'sk', 'Stat blocks', '~~~ statblock name="…" meta="…"', (
        ('font_size', 'num', 'Size', 'points · 0 = body size', _SIZE0, 0.25),
        ('line_leading', 'num', 'Leading', '× size', (0.5, 5.0), 0.05),
        ('name_size', 'num', 'Name size', 'points · 0 = size + 3', _SIZE0, 0.25),
        ('name_style', 'choice', 'Name', '', _FACES, None),
        ('name_caps', 'check', 'Name in capitals', '', None, None),
        ('print_name_color', 'color', 'Name colour', '#rrggbb · also the section heads', None, None),
        ('meta_style', 'choice', 'Type line', 'the line under the name', _FACES, None),
        ('rule', 'choice', 'Rules', 'under the name and the fields',
         (('tapered', 'Tapered'), ('plain', 'Plain'), ('none', 'None')), None),
        ('rule_width', 'num', 'Rule width', 'points', (0.0, 12.0), 0.25),
        ('print_rule_color', 'color', 'Rule colour', '#rrggbb · also the border', None, None),
        ('field_label_style', 'choice', 'Field labels', 'Armor Class, Hit Points…', _FACES, None),
        ('scores', 'choice', 'Ability scores', '', (
            ('row', 'One row'), ('grid', 'Two rows of three'),
            ('table-2024', 'With modifier and save columns')), None),
        ('score_label_style', 'choice', 'Score names', '', _FACES, None),
        ('section_style', 'choice', 'Section heads', 'Actions, Reactions…', _FACES, None),
        ('section_size', 'num', 'Section size', 'points · 0 = size + 1', _SIZE0, 0.25),
        ('section_rule', 'check', 'A rule under each section head', '', None, None),
        ('entry_name_style', 'choice', 'Entry names', 'Multiattack.', _FACES, None),
        ('entry_indent', 'num', 'Entry indent', 'inches', _IN, 0.05),
        ('entry_gap', 'num', 'Between entries', 'points', _PT, 0.5),
        ('border', 'choice', 'Border', '', (('top-bottom', 'Above and below'),
                                           ('box', 'A box'), ('none', 'None')), None),
        ('border_width', 'num', 'Border width', 'points', (0.0, 12.0), 0.25),
        ('print_fill', 'color', 'Fill', '#rrggbb · blank = none', None, None),
        ('pad_x', 'num', 'Padding across', 'points', _PT, 0.5),
        ('pad_y', 'num', 'Padding down', 'points', _PT, 0.5),
        ('space_around', 'num', 'Space around', 'points', _PT, 0.5),
        ('fill', 'color', 'Screen fill', '#rrggbb · the screen PDF', None, None),
        ('name_color', 'color', 'Screen name', '#rrggbb · the screen PDF', None, None),
        ('rule_color', 'color', 'Screen rule', '#rrggbb · the screen PDF', None, None),
    )),
)
for _sec, _pre, _l, _s, _fields in GAME_BLOCK_FIELDS:
    for _fd in _fields:
        if _fd[1] == 'num':
            STYLE_RANGES[f'{_pre}_{_fd[0]}'] = _fd[4]
_COLOR_RE = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')


def _game_block_fields(form):
    """The game blocks' sections from the style form. A field the form doesn't
    carry keeps its default, so a form from before #74 still saves."""
    out = {}
    for sec, pre, _label, _syntax, fields in GAME_BLOCK_FIELDS:
        dflt = engine.GAME_BLOCK_DEFAULTS[sec]
        vals = {}
        for fd in fields:
            key, kind, name = fd[0], fd[1], f'{pre}_{fd[0]}'
            if kind == 'num':
                vals[key] = _fs(form, name, dflt[key])
            elif kind == 'choice':
                v = form.get(name, dflt[key])
                vals[key] = v if v in dict(fd[4]) else dflt[key]
            elif kind == 'check':
                # an unticked box sends nothing, so the form marks that it
                # carries the section; with no marker, keep the default
                vals[key] = (name in form) if f'{pre}__form' in form else dflt[key]
            else:                                   # 'color' and 'hidden'
                v = (form.get(name, dflt[key]) or '').strip()
                vals[key] = v if (v == '' or _COLOR_RE.match(v)) else dflt[key]
        out[sec] = vals
    return out


def _fs(form, key, default):
    """A style's number field, held to STYLE_RANGES."""
    lo, hi = STYLE_RANGES[key]
    return min(max(_f(form, key, default), lo), hi)


# top-level style keys the form writes only when set: absent from a save means
# cleared, so an edit doesn't carry the old value forward
_FORM_OPTIONAL_KEYS = frozenset({'min_text_size'})


def parse_preset_form(form):
    out = _preset_fields(form)
    out.update(_game_block_fields(form))
    floor = _f(form, 'min_text_size', 0.0)
    if floor > 0:                 # written only when set: other styles are as they were
        out['min_text_size'] = min(floor, 72.0)
    return out


def _preset_fields(form):
    return {
        'name': form.get('name', '').strip() or 'Untitled style',
        'description': form.get('description', '').strip(),
        'trim': {'w': _fs(form, 'trim_w', 6.0), 'h': _fs(form, 'trim_h', 9.0)},
        'margins': {'top': _fs(form, 'm_top', 0.75), 'bottom': _fs(form, 'm_bottom', 0.8),
                    'inside': _fs(form, 'm_inside', 0.85), 'outside': _fs(form, 'm_outside', 0.6)},
        'font_family': form.get('font_family', 'Book').strip() or 'Book',
        'font_files': {
            'regular': form.get('font_regular', 'Book-Regular.ttf').strip() or 'Book-Regular.ttf',
            'bold': form.get('font_bold', 'Book-Bold.ttf').strip() or 'Book-Bold.ttf',
            'italic': form.get('font_italic', 'Book-Italic.ttf').strip() or 'Book-Italic.ttf',
            # a display face for titles and headings: only kept when chosen
            **({'display': form['font_display'].strip()}
               if (form.get('font_display') or '').strip() else {}),
        },
        'screen': {k: (form.get('sc_' + k, '') or '').strip()
                   if _COLOR_RE.match((form.get('sc_' + k, '') or '').strip()) else ''
                   for k in engine.SCREEN_DEFAULTS},
        'page_background': {
            'image':   form.get('pb_image', '').strip(),
            'color':   (form.get('pb_color', '') or '').strip()
                       if _COLOR_RE.match((form.get('pb_color', '') or '').strip()) else '',
            'opacity': _fs(form, 'pb_opacity', 1.0),
        },
        'furniture': {
            **{slot: (form.get('fu_' + slot, '') or '').strip()
               if ornaments.furniture(form.get('fu_' + slot, ''), slot) else ''
               for slot in ornaments.FURNITURE_SLOTS},
            'color': (form.get('fu_color', '') or '').strip()
                     if _COLOR_RE.match((form.get('fu_color', '') or '').strip()) else '',
        },
        'body': {'size': _fs(form, 'b_size', 11.0), 'leading': _fs(form, 'b_leading', 15.5),
                 'indent': _fs(form, 'b_indent', 0.3),
                 'justify': 'b_justify' in form, 'hyphenate': 'b_hyphenate' in form,
                 # early readers (#75a): kept only when set, so a style that
                 # never had them is saved as it was
                 **({'para_space': _fs(form, 'b_para_space', 0.0)}
                    if _fs(form, 'b_para_space', 0.0) > 0 else {}),
                 **({'keep_whole': True} if 'b_keep_whole' in form else {})},
        'chapter': {
            'start': form.get('c_start', 'recto'),
            'sink': _fs(form, 'c_sink', 1.1),
            'show_number': 'c_show_number' in form,
            'number_format': form.get('c_number_format', 'Chapter {n}') or 'Chapter {n}',
            'number_size': _fs(form, 'c_number_size', 12.0),
            'title_size': _fs(form, 'c_title_size', 18.0),
            'after_title': _fs(form, 'c_after_title', 0.45),
            'open_style': form.get('c_open_style', 'smallcaps_leadin'),
            'leadin_words': int(_fs(form, 'c_leadin_words', 4)),
            'dropcap_lines': int(_fs(form, 'c_dropcap_lines', 3)),
        },
        'chapter_art': {
            'image':      form.get('ca_image', '').strip(),
            'position':   form.get('ca_position', 'above'),
            'width':      _fs(form, 'ca_width', 0.32),
            'align':      form.get('ca_align', 'center'),
            'gap':        _fs(form, 'ca_gap', 0.16),
            'max_height': _fs(form, 'ca_max_height', 1.6),
        },
        'part_divider': {
            'show_number':   'pd_show_number' in form,
            'number_format':  form.get('pd_number_format', 'Part {n}') or 'Part {n}',
            'number_size':   _fs(form, 'pd_number_size', 13.0),
            'title_size':    _fs(form, 'pd_title_size', 26.0),
            'sink':          _fs(form, 'pd_sink', 0.38),
        },
        'document_block': {
            'frame':          form.get('db_frame', 'ruled'),
            'indent':         _fs(form, 'db_indent', 0.25),
            'font_size':      _fs(form, 'db_font_size', 0),
            'first_indent':   _fs(form, 'db_first_indent', 0.0),
            'space_around':   _fs(form, 'db_space_around', 12.0),
            'header_size':    _fs(form, 'db_header_size', 9.5),
            'dateline_style': form.get('db_dateline_style', 'italic'),
        },
        'figure': {
            'width':          _fs(form, 'fig_width', 0.8),
            'align':          form.get('fig_align', 'center'),
            'max_height':     _fs(form, 'fig_max_height', 0.8),
            'space_around':   _fs(form, 'fig_space_around', 12.0),
            'caption_size':   _fs(form, 'fig_caption_size', 0),
            'caption_style':  form.get('fig_caption_style', 'italic'),
            'caption_align':  form.get('fig_caption_align', 'center'),
            'caption_gap':    _fs(form, 'fig_caption_gap', 5.0),
        },
        'list': {
            'bullet':        form.get('li_bullet', '•') or '•',
            'number_format': form.get('li_number_format', '{n}.') or '{n}.',
            'indent':        _fs(form, 'li_indent', 0.25),
            'marker_gap':    _fs(form, 'li_marker_gap', 0.22),
            'item_gap':      _fs(form, 'li_item_gap', 3.0),
            'space_around':  _fs(form, 'li_space_around', 10.0),
            'font_size':     _fs(form, 'li_font_size', 0),
            'line_leading':  _fs(form, 'li_line_leading', 1.35),
        },
        'quote': {
            'indent':        _fs(form, 'q_indent', 0.35),
            'right_indent':  _fs(form, 'q_right_indent', 0.35),
            'first_indent':  _fs(form, 'q_first_indent', 0.0),
            'font_size':     _fs(form, 'q_font_size', 0),
            'line_leading':  _fs(form, 'q_line_leading', 1.35),
            'style':         form.get('q_style', 'regular'),
            'space_around':  _fs(form, 'q_space_around', 11.0),
            'para_gap':      _fs(form, 'q_para_gap', 4.0),
            'source_style':  form.get('q_source_style', 'italic'),
            'source_align':  form.get('q_source_align', 'right'),
            'source_gap':    _fs(form, 'q_source_gap', 3.0),
        },
        'align': {
            'space_around':  _fs(form, 'al_space_around', 9.0),
            'indent':        _fs(form, 'al_indent', 0.0),
            'para_gap':      _fs(form, 'al_para_gap', 3.0),
        },
        'table': {
            'font_size':     _fs(form, 'tb_font_size', 0),
            'line_leading':  _fs(form, 'tb_line_leading', 1.3),
            'header_style':  form.get('tb_header_style', 'bold'),
            'rules':         form.get('tb_rules', 'header'),
            'rule_width':    _fs(form, 'tb_rule_width', 0.5),
            'cell_pad_x':    _fs(form, 'tb_cell_pad_x', 5.0),
            'cell_pad_y':    _fs(form, 'tb_cell_pad_y', 3.0),
            'space_around':  _fs(form, 'tb_space_around', 12.0),
            'width':         _fs(form, 'tb_width', 1.0),
            'align':         form.get('tb_align', 'center'),
            'caption_size':  _fs(form, 'tb_caption_size', 0),
            'caption_style': form.get('tb_caption_style', 'italic'),
            'caption_align': form.get('tb_caption_align', 'center'),
            'caption_gap':   _fs(form, 'tb_caption_gap', 5.0),
        },
        'link': {
            'underline':      'lk_underline' in form,
            'color':          (form.get('lk_color', '') or '').strip(),
            'epub_underline': 'lk_epub_underline' in form,
        },
        'endnotes': {
            'placement':        form.get('en_placement', 'end'),
            'foot_gap':         _fs(form, 'en_foot_gap', 10.0),
            'foot_rule':        'en_foot_rule' in form,
            'foot_rule_width':  _fs(form, 'en_foot_rule_width', 0.3),
            'foot_max_height':  _fs(form, 'en_foot_max_height', 0.4),
            'heading':          form.get('en_heading', 'Notes') or 'Notes',
            'group_by_chapter': 'en_group_by_chapter' in form,
            'font_size':        _fs(form, 'en_font_size', 0),
            'line_leading':     _fs(form, 'en_line_leading', 1.35),
            'indent':           _fs(form, 'en_indent', 0.3),
            'entry_gap':        _fs(form, 'en_entry_gap', 3.0),
            'group_gap':        _fs(form, 'en_group_gap', 12.0),
            'marker_scale':     _fs(form, 'en_marker_scale', 0.62),
        },
        'scene_break': {
            'type':  form.get('sb_type', 'glyph'),
            'glyph': form.get('s_glyph', '* * *') or '* * *',
            'size':  _fs(form, 's_size', 11.0),
            'gap':   _fs(form, 's_gap', 9.0),
            'image': form.get('sb_image', '').strip(),
            'ornament': (form.get('sb_ornament', '') or '').strip(),
            'ornament_width': _fs(form, 'sb_ornament_width', 0.0),
        },
        'running_head': {'show': 'rh_show' in form, 'caps': 'rh_caps' in form,
                         'size': _fs(form, 'rh_size', 8.5), 'gap': _fs(form, 'rh_gap', 0.28),
                         'content': _pick(form, 'rh_content', ('book', 'chapter', 'section'))},
        'headings': {
            'section_style':    _pick(form, 'hd_section_style', ('bold', 'italic', 'regular')),
            'section_align':    _pick(form, 'hd_section_align', ('left', 'center')),
            'section_size':     _fs(form, 'hd_section_size', 0),
            'subsection_style': _pick(form, 'hd_subsection_style',
                                      ('italic', 'bold', 'regular')),
            'subsection_align': _pick(form, 'hd_subsection_align', ('left', 'center')),
            'subsection_size':  _fs(form, 'hd_subsection_size', 0),
        },
        'toc': {'depth': int(_pick(form, 'toc_depth', ('1', '2', '3', '4')))},
        'columns': {
            'count': int(_pick(form, 'col_count', ('1', '2'))),
            'gap': _fs(form, 'col_gap', 0.25),
            'rule': 'col_rule' in form,
            # an unticked box sends nothing: a form from before the section
            # (no marker) keeps the default, balanced
            'balance_end': ('col_balance_end' in form) if 'col__form' in form else True,
        },
        'folio': {'show': 'fo_show' in form, 'position': form.get('fo_position', 'outer'),
                  'size': _fs(form, 'fo_size', 9.5), 'gap': _fs(form, 'fo_gap', 0.42),
                  'hide_on_opener': 'fo_hide_on_opener' in form},
    }


def _pick(form, key, choices):
    """A choice field's value if it is one of `choices`, else the first."""
    v = (form.get(key, '') or '').strip()
    return v if v in choices else choices[0]


def _hexf(form, key, default):
    """Read a colour field; keep a valid #rrggbb, else fall back."""
    v = (form.get(key, '') or '').strip()
    return v if re.fullmatch(r'#[0-9a-fA-F]{6}', v) else default


def _json_field(form, name):
    """A dict from a hidden JSON form field, or None if absent or not a dict."""
    raw = (form.get(name) or '').strip()
    if not raw:
        return None
    try:
        val = json.loads(raw)
    except Exception:
        return None
    return val if isinstance(val, dict) else None


def _overlay(base, top):
    """`base` with `top` laid over it, dict by dict; anything else in `top` wins."""
    out = dict(base)
    for k, v in top.items():
        out[k] = _overlay(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def parse_cover_form(form):
    """Cover-editor form -> the nested covers/*.json schema.

    The fields are laid over the template as it was saved (the form's hidden
    `base_json`), so everything the editor has no field for survives a save:
    each design family's own block (`photo`, `typo`, `blocks`, `vintage`,
    `minimal`, `stripe`, `postcard`) and any key a hand-edited template adds.
    Rebuilding from the fields alone dropped all of that (found by
    test_cover_editor.py). A form without one (an older page, a script) starts
    from the defaults, keeping a `photo_json` block as the editor once sent.
    """
    base = _json_field(form, 'base_json')
    if base is None:
        base = {'photo': _json_field(form, 'photo_json') or {}}
    out = _overlay(base, _cover_fields(form))
    _title_to_family(base, out)
    return out


def _title_to_family(base, out):
    """Carry a change to the editor's Title size, leading and position into a
    design family's own title settings (`typo.title_size` and the like), which
    that family draws from instead: the Title fields did nothing on those
    templates. Leading is points in the editor and a ratio of the size in a
    family, so each change goes over as the ratio (or, for the position, the
    shift) that it made."""
    old, new = base.get('title') or {}, out.get('title') or {}
    if not isinstance(old, dict):
        return
    for key in ('typo', 'photo', 'vintage'):
        fam = out.get(key)
        if not isinstance(fam, dict):
            continue
        fam = out[key] = dict(fam)
        o_size, n_size = old.get('size'), new.get('size')
        if 'title_size' in fam and o_size and n_size and o_size != n_size:
            fam['title_size'] = round(_num_or(fam['title_size'], o_size) * n_size / o_size, 2)
        o_lead, n_lead = old.get('leading'), new.get('leading')
        if 'title_leading' in fam and o_lead and n_lead and o_lead != n_lead:
            fam['title_leading'] = round(_num_or(fam['title_leading'], 1.0) * n_lead / o_lead, 3)
        o_y, n_y = old.get('y'), new.get('y')
        if 'title_top' in fam and o_y is not None and n_y is not None and o_y != n_y:
            fam['title_top'] = round(min(max(_num_or(fam['title_top'], o_y) + n_y - o_y, 0.0), 1.0), 4)


def _num_or(v, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _cover_fields(form):
    """What the cover editor's fields say, in the covers/*.json shape."""
    d = COVER_DEFAULTS
    return {
        'name': form.get('name', '').strip() or 'Untitled cover',
        'description': form.get('description', '').strip(),
        'fonts': {
            'display': form.get('font_display', d['fonts']['display']) or d['fonts']['display'],
            'serif':   form.get('font_serif',   d['fonts']['serif'])   or d['fonts']['serif'],
            'italic':  form.get('font_italic',  d['fonts']['italic'])  or d['fonts']['italic'],
        },
        'palette': {
            'bg_top':    _hexf(form, 'pal_bg_top',    d['palette']['bg_top']),
            'bg_bottom': _hexf(form, 'pal_bg_bottom', d['palette']['bg_bottom']),
            'gold':      _hexf(form, 'pal_gold',      d['palette']['gold']),
            'teal':      _hexf(form, 'pal_teal',      d['palette']['teal']),
            'ink':       _hexf(form, 'pal_ink',       d['palette']['ink']),
            'muted':     _hexf(form, 'pal_muted',     d['palette']['muted']),
        },
        'border': {
            'color':       form.get('bd_color', 'gold'),
            'inset':       _f(form, 'bd_inset', d['border']['inset']),
            'gap':         _f(form, 'bd_gap', d['border']['gap']),
            'line':        _f(form, 'bd_line', d['border']['line']),
            'corner':      _f(form, 'bd_corner', d['border']['corner']),
            'corner_line': _f(form, 'bd_corner_line', d['border']['corner_line']),
        },
        'collection': {
            'size':     _fsize(form, 'col_size', d['collection']['size']),
            'tracking': _f(form, 'col_tracking', d['collection']['tracking']),
            'color':    form.get('col_color', 'gold'),
            'top':      _f(form, 'col_top', d['collection']['top']),
            'bottom':   _f(form, 'col_bottom', d['collection']['bottom']),
        },
        'kicker': {
            'size':     _fsize(form, 'kick_size', d['kicker']['size']),
            'tracking': _f(form, 'kick_tracking', d['kicker']['tracking']),
            'color':    form.get('kick_color', 'muted'),
            'y':        _f(form, 'kick_y', d['kicker']['y']),
        },
        'title': {
            'size':     _fsize(form, 'title_size', d['title']['size']),
            'leading':  _f(form, 'title_leading', d['title']['leading']),
            'tracking': _f(form, 'title_tracking', d['title']['tracking']),
            'color':    form.get('title_color', 'gold'),
            'y':        _f(form, 'title_y', d['title']['y']),
        },
        'accent': {
            'size':     _fsize(form, 'acc_size', d['accent']['size']),
            'tracking': _f(form, 'acc_tracking', d['accent']['tracking']),
            'color':    form.get('acc_color', 'teal'),
            'gap':      _f(form, 'acc_gap', d['accent']['gap']),
        },
        'ornament': {
            'color':    form.get('orn_color', 'gold'),
            'size':     _fsize(form, 'orn_size', d['ornament']['size']),
            'spacing':  _f(form, 'orn_spacing', d['ornament']['spacing']),
            'rule':     _f(form, 'orn_rule', d['ornament']['rule']),
            'rule_len': _f(form, 'orn_rule_len', d['ornament']['rule_len']),
            'gap':      _f(form, 'orn_gap', d['ornament']['gap']),
        },
        'epigraph': {
            'size':     _fsize(form, 'epi_size', d['epigraph']['size']),
            'leading':  _f(form, 'epi_leading', d['epigraph']['leading']),
            'tracking': _f(form, 'epi_tracking', d['epigraph']['tracking']),
            'color':    form.get('epi_color', 'muted'),
            'width':    _f(form, 'epi_width', d['epigraph']['width']),
            'top':      _f(form, 'epi_top', d['epigraph']['top']),
        },
        'studio': {
            'size':     _fsize(form, 'std_size', d['studio']['size']),
            'tracking': _f(form, 'std_tracking', d['studio']['tracking']),
            'color':    form.get('std_color', 'muted'),
            'y':        _f(form, 'std_y', d['studio']['y']),
        },
        'design': (form.get('design', 'classic-frame')
                   if form.get('design', 'classic-frame') in COVER_DESIGNS else 'classic-frame'),
        'layout': (form.get('layout', 'centered')
                   if form.get('layout', 'centered') in COVER_LAYOUTS else 'centered'),
        'background': {
            'image':    form.get('bg_image', '').strip(),
            'vignette': _f(form, 'bg_vignette', 0.0),
            'overlay': {
                'color':   form.get('bg_overlay_color', 'bg_bottom'),
                'opacity': _f(form, 'bg_overlay_opacity', 0.0),
            },
        },
        'panel': {
            'enabled': 'panel_enabled' in form,
            'color':   form.get('panel_color', 'bg_bottom'),
            'opacity': _f(form, 'panel_opacity', 0.55),
            'top':     _f(form, 'panel_top', 0.66),
            'bottom':  _f(form, 'panel_bottom', 0.34),
        },
        'emblems': _parse_emblems(form),
    }


def _parse_emblems(form):
    """Up to two positioned emblem slots from the flat cover form."""
    out = []
    for i in (1, 2):
        img = form.get(f'emblem{i}_image', '').strip()
        if not img:
            continue
        slot = form.get(f'emblem{i}_slot', 'top-center')
        out.append({
            'image': img,
            'slot':  slot if slot in EMBLEM_SLOTS else 'top-center',
            'w':     _f(form, f'emblem{i}_w', 0.7),
            # which editor field it came from: with Emblem 1 empty, the one
            # item saved was read back into Emblem 1 (bug hunt 40.14)
            'field': i,
        })
    return out


# ----------------------------------------------------------------- routes
@app.context_processor
def _inject_cover_templates():
    items = list_cover_templates()
    return {'cover_templates': items,
            'cover_groups': group_cover_templates(items),
            # the front/back matter vocabulary, so the forms build themselves
            'matter_front': matter.FRONT,
            'matter_back': matter.BACK,
            'matter_keys': matter.KEYS,
            'app_version': APP_VERSION,
            # a cached answer only — no page render ever waits on the network
            'update_info': update_for_page(),
            'game_block_fields': GAME_BLOCK_FIELDS,
            'game_block_default': lambda sec, key: engine.GAME_BLOCK_DEFAULTS[sec][key],
            'scene_break_label': scene_break_label}


def scene_break_label(preset):
    """How a style's scene break reads on a spec card: the ornament's name, the
    image filename, or the glyph itself."""
    sb = preset.get('scene_break', {}) or {}
    kind = sb.get('type', 'glyph')
    if kind == 'ornament':
        d = ornaments.get(sb.get('ornament', ''))
        if d:
            return d['name']
    elif kind == 'image' and sb.get('image', '').strip():
        return os.path.basename(sb['image'].strip())
    return sb.get('glyph', '* * *')


@app.route('/about')
def about():
    settings = load_settings()
    return render_template('about.html', version=APP_VERSION,
                           checks_on=update_checks_on(),
                           update=update_for_page(),
                           checked_at=settings.get('update_checked_at'),
                           feed=UPDATE_FEED, page=UPDATE_PAGE)


@app.route('/about/updates', methods=['POST'])
def about_updates():
    """Turn the version check on or off. Off also forgets what it learned."""
    on = request.form.get('update_check') == '1'
    try:
        with settings_change() as settings:
            settings['update_check'] = on
            if not on:
                for k in ('update_checked_at', 'update_latest', 'update_url', 'update_failed_at'):
                    settings.pop(k, None)
    except OSError:
        logging.warning('Could not save the update setting', exc_info=True)
        flash('Could not save that setting: settings.json could not be read or written. '
              'Nothing was changed.')
        return redirect(url_for('about'))
    flash('Update checks are on. Typeset Studio will look once a day.' if on else
          'Update checks are off. Nothing leaves this machine.')
    return redirect(url_for('about'))


@app.route('/about/check', methods=['POST'])
def about_check():
    """Check now — an explicit ask, so it runs even when daily checks are off."""
    info = check_for_update(force=True)
    if not info:
        flash('Could not reach the update feed just now. Nothing else changed.')
    elif info.get('newer'):
        flash(f'Version {info["version"]} is available — you have {APP_VERSION}.')
    else:
        flash(f'You are up to date ({APP_VERSION}).')
    return redirect(url_for('about'))


@app.route('/favicon.ico')
def favicon():
    return send_from_directory(resource_path(), 'app.ico',
                               mimetype='image/vnd.microsoft.icon')


# ---------------------------------------------------- when something breaks
def _wants_json():
    """A page's own fetch() (answered in JSON), not the writer opening a page.
    Browsers mark a navigation `Sec-Fetch-Mode: navigate`; fetch() says cors."""
    mode = request.headers.get('Sec-Fetch-Mode')
    if mode:
        return mode != 'navigate'
    return request.accept_mimetypes.best == 'application/json'


def _problem_page(title, message, status=500, damaged=None):
    if _wants_json():
        return jsonify({'ok': False, 'error': f'{title}: {message}'}), status
    try:
        return render_template('problem.html', title=title, message=message, damaged=damaged,
                               back=request.referrer or url_for('projects')), status
    except Exception:           # the page frame itself failed: say it plainly
        logging.error('problem page failed: %s', traceback.format_exc())
        from markupsafe import escape
        return (f'<!doctype html><meta charset="utf-8"><title>{escape(title)}</title>'
                f'<h1>{escape(title)}</h1><p>{escape(message)}</p>'
                f'<p><a href="/projects">Back to Projects</a></p>'), status


@app.errorhandler(DamagedFile)
def _damaged_file(exc):
    kind = getattr(exc, 'kind', None)
    damaged = None
    if kind in DAMAGE_KINDS:
        damaged = {'kind': kind, 'id': exc.ident, 'what': DAMAGE_KINDS[kind][0],
                   'kept': len(salvage_json(exc.path))}
        if kind == 'book':
            damaged['manuscript'] = _guess_manuscript(exc.ident, salvage_json(exc.path))
    return _problem_page('A file is damaged',
                         f'{data_path(exc.path)} {exc.problem}', damaged=damaged)


@app.errorhandler(OSError)
def _disk_problem(exc):
    """Reading or writing a file failed: say which file and why (a full disk, a
    read-only folder, a file locked by another program) rather than a bare 500."""
    logging.error('file error: %s', traceback.format_exc())
    where = f' ({data_path(exc.filename)})' if getattr(exc, 'filename', None) else ''
    return _problem_page('A file could not be read or written',
                         f'{os_problem(exc)}{where}. That file was left as it was.')


@app.errorhandler(Exception)
def _unexpected(exc):
    from werkzeug.exceptions import HTTPException
    if isinstance(exc, HTTPException):
        return exc
    logging.error('unexpected error: %s', traceback.format_exc())
    return _problem_page('Something went wrong',
                         f'{type(exc).__name__}: {exc}. Nothing was saved by this step.')


def _guess_manuscript(pid, salvaged):
    """The manuscript a damaged book was using, if it can be told: the one its
    readable part names, else one named after the book."""
    named = salvaged.get('manuscript_file')
    cands = [named] if isinstance(named, str) and named else []
    cands += [secure_filename(pid) + ext for ext in ('.md', '.txt', '.docx')]
    for fn in cands:
        if os.path.isfile(os.path.join(PROJECT_MS_DIR, os.path.basename(fn))):
            return os.path.basename(fn)
    return ''


@app.route('/damaged/<kind>/<ident>/repair', methods=['POST'])
def damaged_repair(kind, ident):
    """Rewrite a damaged book, style or cover from what can still be read of it,
    the rest from defaults. The damaged file is kept beside it (`.damaged`), so
    nothing is lost that a person could still pick out by hand."""
    if kind not in DAMAGE_KINDS:
        abort(404)
    ident = secure_filename(ident)
    path = os.path.join(_damage_dir(kind), ident + '.json')
    if not ident or not os.path.exists(path):
        abort(404)
    try:
        _READERS[kind](path)
        flash('That file reads correctly now; nothing was changed.')
        return redirect(_damaged_home(kind, ident))
    except DamagedFile:
        pass
    try:
        read_json(path)
        whole = True            # it reads; only some settings are of the wrong kind
    except DamagedFile:
        whole = False
    salvaged = salvage_json(path)
    wrong = [k for k, _, _ in _misfits(salvaged, _shape_ref(kind))]
    if kind == 'book':
        data = {'name': ident, 'preset': '', 'manuscript_type': 'markdown',
                **{k: v for k, v in salvaged.items() if k not in wrong}}
        ms = _guess_manuscript(ident, salvaged)
        if ms and not data.get('manuscript_file'):
            data['manuscript_file'] = ms
            if 'manuscript_type' not in salvaged:
                data['manuscript_type'] = 'file' if ms.lower().endswith('.docx') else 'markdown'
    else:
        data = _fit(_shape_ref(kind), salvaged)
    keep = path + '.damaged'
    n = 2
    while os.path.exists(keep):
        keep, n = f'{path}.damaged-{n}', n + 1
    shutil.copy2(path, keep)
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))
    if whole:
        said = ', '.join(f'“{k}”' for k in wrong[:6]) + (' and more' if len(wrong) > 6 else '')
        flash(f'Repaired: {said} set back to '
              f'{"its default" if len(wrong) == 1 else "their defaults"}. '
              f'The old file is kept as {data_path(keep)}.')
    else:
        flash(f'Repaired: {len(salvaged)} settings were read back, the rest set to their '
              f'defaults - check them. The damaged file is kept as {data_path(keep)}.')
    return redirect(_damaged_home(kind, ident))


def _damaged_home(kind, ident):
    return {'book': lambda: url_for('project_edit', pid=ident),
            'style': lambda: url_for('editor', pid=ident),
            'cover': lambda: url_for('cover_editor', cid=ident)}[kind]()



@app.route('/')
def index(confirm=None):
    return render_template('index.html', presets=list_presets(), confirm=confirm,
                           damaged=damaged_files('style'),
                           restorable=restorable_defaults('presets'))


def ornament_tiles():
    """The bundled ornaments with a ready-to-drop-in SVG preview each, for the
    style editor's picker. Drawn from the same definitions the PDF uses, so a
    tile cannot promise a mark the book won't print."""
    return [{'id': d['id'], 'name': d['name'], 'note': d['note'],
             'width': d['width'],
             'svg': ornaments.svg(d['id'], color='currentColor')}
            for d in ornaments.DEFS]


def furniture_options():
    """The page-furniture pieces by slot, for the style editor's pickers."""
    return {slot: [{'id': d['id'], 'name': d['name'], 'note': d['note'],
                    'svg': ornaments.svg(d['id'], color='currentColor')}
                   for d in ornaments.FURNITURE if d['slot'] == slot]
            for slot in ornaments.FURNITURE_SLOTS}


@app.route('/editor/new')
def editor_new():
    return render_template('editor.html', pid=None, p=DEFAULTS, is_new=True, foot_defaults=engine.FOOTNOTE_DEFAULTS,
                           fonts=list_fonts(), trim_presets=TRIM_PRESETS,
                           ornaments=ornament_tiles(), figures=list_figures(),
                           furniture=furniture_options())


def _style_version(pid):
    """A fingerprint of a style file as it is on disk now, or '' (no file):
    the editor sends back the one it opened, so a save from a tab opened
    before a newer save can't quietly put the older settings back."""
    path = os.path.join(PRESET_DIR, secure_filename(pid) + '.json')
    try:
        with open(path, 'rb') as f:
            return hashlib.sha1(f.read()).hexdigest()[:16]
    except OSError:
        return ''


@app.route('/editor/<pid>')
def editor(pid):
    return render_template('editor.html', pid=pid, p=load_preset(pid), is_new=False, foot_defaults=engine.FOOTNOTE_DEFAULTS,
                           version=_style_version(pid),
                           fonts=list_fonts(), trim_presets=TRIM_PRESETS,
                           ornaments=ornament_tiles(), figures=list_figures(),
                           furniture=furniture_options())


@app.route('/save', methods=['POST'])
@app.route('/save/<pid>', methods=['POST'])
def save(pid=None):
    data = parse_preset_form(request.form)
    if pid is not None:
        # sections the editor has no fields for (a hand-set `poem`, say) are
        # the style's own: a save that rebuilt it from the form dropped them
        try:
            old = load_preset(pid)
        except Exception:
            old = {}
        for key, val in (old or {}).items():
            if key not in data and key not in _FORM_OPTIONAL_KEYS:
                data[key] = val
    opened = request.form.get('version', '')
    if pid is not None and opened and _style_version(pid) not in ('', opened):
        # saved since this tab opened it (another tab, another window): both
        # are kept - the newer save stays, these settings become a copy
        name = data['name']
        data['name'] = f'{name} (edited elsewhere)'
        save_new_preset(slugify(data['name']), data)
        flash(f'\u201c{name}\u201d was saved from somewhere else after this page opened, '
              f'so that newer version is kept and these settings were saved as '
              f'\u201c{data["name"]}\u201d.')
        return redirect(url_for('index'))
    if pid is None:
        save_new_preset(slugify(data['name']), data)
    else:
        save_preset(pid, data)
    flash(f'Saved \u201c{data["name"]}\u201d.')
    return redirect(url_for('index'))


@app.route('/clone/<pid>', methods=['POST'])
def clone(pid):
    data = load_preset(pid)
    data['name'] = data.get('name', 'Style') + ' (copy)'
    new_id = save_new_preset(slugify(data['name']), data)
    flash('Created a copy you can rename and tweak.')
    return redirect(url_for('editor', pid=new_id))


# Standard interior trims KDP and IngramSpark accept (A5 is IngramSpark's
# alone, and its label says so), so a style can be set
# to a real size instead of a typo that fails at upload.
TRIM_PRESETS = [
    (4.25, 6.87, 'Mass market'),
    (5.0,  8.0,  'Digest'),
    (5.06, 7.81, 'A-format'),
    (5.25, 8.0,  'Small trade'),
    (5.5,  8.5,  'Trade — the common one'),
    (5.83, 8.27, 'A5 — zines; IngramSpark (KDP doesn’t print it)'),
    (6.0,  9.0,  'Trade — the other common one'),
    (6.14, 9.21, 'Royal / B-format'),
    (6.69, 9.61, 'Crown quarto'),
    (7.0,  10.0, 'Large print / workbook'),
    (7.44, 9.69, 'Textbook'),
    (7.5,  9.25, 'Textbook (wide)'),
    (8.0,  10.0, 'Illustrated'),
    (8.0,  8.0,  'Square (small) — picture books; IngramSpark'),
    (8.25, 8.25, 'Square — children’s books'),
    (8.5,  8.5,  'Square (large) — picture books'),
    (8.25, 6.0,  'Landscape — picture books (KDP)'),
    (10.0, 8.0,  'Landscape — picture books; IngramSpark'),
    (11.0, 8.5,  'Landscape (large) — picture books; IngramSpark'),
    (8.25, 11.0, 'Large workbook'),
    (8.27, 11.69, 'A4 — rulebooks outside the US'),
    (8.5,  11.0, 'US Letter — rulebooks, manuals'),
]

# Large print, following the RNIB / NAVH guidance: 16pt minimum, generous
# leading, ragged right (a justified large-print page opens rivers that are much
# harder to track), no hyphenation, and room in the margins for a thumb.
LARGE_PRINT_MIN_SIZE = 16.0
LARGE_PRINT_TRIM = (7.0, 10.0)


def _scale_sizes(section, factor, keys, cap=72.0):
    """Scale the sizes, held to the editor's own limit for them: a value past
    it would be clamped - and the page changed - by the next unedited save."""
    for k in keys:
        v = section.get(k)
        if isinstance(v, (int, float)) and v > 0:
            section[k] = min(round(v * factor, 1), max(cap, v))


def make_large_print(preset):
    """Derive a large-print edition from an ordinary style.

    Everything typographic scales by one factor so the page keeps its
    proportions, then the accessibility rules are applied on top: a 16pt floor,
    ragged right, no hyphenation, wider margins, and a trim big enough to still
    hold a sensible line at that size — 16pt type in a mass-market trim would
    give about six words a line.
    """
    import copy
    lp = copy.deepcopy(preset)
    body = lp.setdefault('body', {})
    base = body.get('size', 11.0) or 11.0
    factor = max(1.0, LARGE_PRINT_MIN_SIZE / base)

    body['size'] = round(base * factor, 1)
    body['leading'] = round(body['size'] * 1.45, 1)
    body['justify'] = False          # ragged right is the recommendation
    body['hyphenate'] = False        # broken words are the hardest to track
    body['indent'] = round(body.get('indent', 0.3) * 1.2, 2)
    # and nothing to read smaller than that: the title and copyright pages,
    # letters, telegrams and notes have sizes of their own (8.5pt copyright)
    lp['min_text_size'] = LARGE_PRINT_MIN_SIZE

    if lp.get('trim', {}).get('w', 6.0) < LARGE_PRINT_TRIM[0]:
        # wider, never shorter: a tall page cut down could no longer hold its
        # chapter sink
        lp['trim'] = {'w': LARGE_PRINT_TRIM[0],
                      'h': max(LARGE_PRINT_TRIM[1], lp.get('trim', {}).get('h', 0) or 0)}
    m = lp.setdefault('margins', {})
    m['top'] = max(m.get('top', 0.75), 0.85)
    m['bottom'] = max(m.get('bottom', 0.8), 0.9)
    m['inside'] = max(m.get('inside', 0.85), 1.0)
    m['outside'] = max(m.get('outside', 0.6), 0.7)

    # the wider margins take height too: the chapter sink must still leave
    # the opener room on the page, or the build refuses it
    ch = lp.get('chapter', {})
    text_h = lp['trim'].get('h', 10.0) - m['top'] - m['bottom']
    if isinstance(ch.get('sink'), (int, float)) and ch['sink'] > text_h - 1.5:
        ch['sink'] = round(max(0.0, text_h - 1.5), 2)

    _scale_sizes(lp.get('chapter', {}), factor, ('number_size', 'title_size'), 144.0)
    _scale_sizes(lp.get('part_divider', {}), factor, ('number_size', 'title_size'), 144.0)
    _scale_sizes(lp.get('scene_break', {}), factor, ('size',), 144.0)
    _scale_sizes(lp.get('running_head', {}), factor, ('size',))
    _scale_sizes(lp.get('folio', {}), factor, ('size',))
    # explicit sizes everywhere else scale with the body, so they keep their
    # proportion to it (the table and heading sizes were left behind)
    _scale_sizes(lp.get('headings', {}), factor, ('section_size', 'subsection_size'))
    for key in ('document_block', 'poem', 'list', 'quote', 'figure', 'endnotes',
                'table', 'readaloud', 'sidebar', 'statblock'):
        _scale_sizes(lp.get(key, {}), factor,
                     ('font_size', 'header_size', 'title_size', 'caption_size',
                      'name_size', 'section_size'))

    name = preset.get('name', 'Style')
    # a trailing "(6×9)" in the name would now be a lie about the page
    name = re.sub(r'\s*\([\d.]+\s*[×x]\s*[\d.]+\)\s*$', '', name).strip()
    tw, th = lp['trim']['w'], lp['trim']['h']
    lp['name'] = (name if 'large print' in name.lower()
                  else f'{name} — Large Print ({tw:g}×{th:g})')
    lp['description'] = (f'Large-print edition: {body["size"]:g}pt, ragged right, '
                         f'wide margins. Derived from "{name}".')
    return lp


@app.route('/large-print/<pid>', methods=['POST'])
def large_print(pid):
    data = load_preset(pid)
    lp = make_large_print(data)
    new_id = save_new_preset(slugify(lp['name']), lp)
    flash(f'Created “{lp["name"]}” — {lp["body"]["size"]:g}pt on a '
          f'{lp["trim"]["w"]:g}×{lp["trim"]["h"]:g}" page. Tweak it like any style.')
    return redirect(url_for('editor', pid=new_id))


def _books_using(key, value):
    """The names of the books whose `key` is `value` (their style, their cover template)."""
    return [f'the book “{it["data"].get("name") or it["data"].get("title") or it["id"]}”'
            for it in list_projects() if value and it['data'].get(key) == value]


@app.route('/delete/<pid>', methods=['POST'])
def delete(pid):
    pid = secure_filename(pid)
    path = os.path.join(PRESET_DIR, pid + '.json')
    if not pid or not os.path.exists(path):
        flash('That style is already gone.')
        return redirect(url_for('index'))
    uses = _books_using('preset', pid)
    if uses and request.form.get('confirm') != '1':
        name = salvage_json(path).get('name') or pid
        return index(confirm={
            'label': f'The style “{name}”', 'uses': uses,
            'action': url_for('delete', pid=pid), 'back': url_for('index'),
            'after': 'Deleted, these books can’t be typeset until you pick another style '
                     'on their Edit page (which will say so).'})
    os.remove(path)
    note_default_deleted('presets', pid)
    flash('Style deleted.' + (' The books that used it need another style.' if uses else ''))
    return redirect(url_for('index'))


@app.route('/defaults/<name>/restore', methods=['POST'])
def restore_defaults(name):
    """Copy back the bundled styles or cover templates that were deleted. Ones
    still there - edited or not - are left as they are."""
    if name not in ('presets', 'covers'):
        abort(404)
    back = []
    for ident, label in restorable_defaults(name):
        _atomic_write_bytes(os.path.join(_data_folder(name), ident + '.json'),
                            open(resource_path(name, ident + '.json'), 'rb').read())
        back.append(label)
    _forget_restored_defaults(name)
    what = 'style' if name == 'presets' else 'cover template'
    flash(f'Restored {len(back)} {what}{"s" if len(back) != 1 else ""}: '
          + ', '.join(f'“{b}”' for b in back) + '.' if back else f'No {what}s were missing.')
    return redirect(url_for('index' if name == 'presets' else 'covers'))


# ------------------------------------------------------- cover template routes
@app.route('/covers')
def covers(confirm=None):
    return render_template('covers.html', covers=list_cover_templates(), confirm=confirm,
                           damaged=damaged_files('cover'),
                           restorable=restorable_defaults('covers'))


@app.route('/cover/new')
def cover_new():
    return render_template('cover_editor.html', cid=None, c=COVER_DEFAULTS,
                           is_new=True, fonts=list_fonts(),
                           palette_keys=COVER_PALETTE_KEYS, fill_keys=COVER_FILL_KEYS,
                           layouts=COVER_LAYOUTS, designs=COVER_DESIGNS,
                           emblem_slots=EMBLEM_SLOTS,
                           wrap_projects=_projects_for_wrap(),
                           wrap_retailers=WRAP_RETAILERS)


@app.route('/cover/<cid>')
def cover_editor(cid):
    data = load_cover_template(cid)
    if data is None:
        abort(404)
    return render_template('cover_editor.html', cid=cid, c=data, is_new=False,
                           fonts=list_fonts(), palette_keys=COVER_PALETTE_KEYS,
                           fill_keys=COVER_FILL_KEYS, layouts=COVER_LAYOUTS,
                           designs=COVER_DESIGNS, emblem_slots=EMBLEM_SLOTS,
                           wrap_projects=_projects_for_wrap(),
                           wrap_retailers=WRAP_RETAILERS)


@app.route('/cover/save', methods=['POST'])
@app.route('/cover/save/<cid>', methods=['POST'])
def cover_save(cid=None):
    data = parse_cover_form(request.form)
    if cid is None:
        save_new_cover_template(slugify(data['name']), data)
    else:
        save_cover_template(cid, data)
    flash(f'Saved “{data["name"]}”.')
    return redirect(url_for('covers'))


@app.route('/cover/clone/<cid>', methods=['POST'])
def cover_clone(cid):
    data = load_cover_template(cid)
    if data is None:
        abort(404)
    data['name'] = data.get('name', 'Cover') + ' (copy)'
    new_id = save_new_cover_template(slugify(data['name']), data)
    flash('Created a copy you can rename and tweak.')
    return redirect(url_for('cover_editor', cid=new_id))


@app.route('/cover/delete/<cid>', methods=['POST'])
def cover_delete(cid):
    cid = secure_filename(cid)
    path = os.path.join(COVER_DIR, cid + '.json')
    if not cid or not os.path.exists(path):
        flash('That cover template is already gone.')
        return redirect(url_for('covers'))
    uses = _books_using('cover_template', cid)
    if uses and request.form.get('confirm') != '1':
        name = salvage_json(path).get('name') or cid
        return covers(confirm={
            'label': f'The cover template “{name}”', 'uses': uses,
            'action': url_for('cover_delete', cid=cid), 'back': url_for('covers'),
            'after': 'Deleted, these books have no cover until you pick another template '
                     'or upload art on their Edit page; their checks will say so.'})
    os.remove(path)
    note_default_deleted('covers', cid)
    _drop_cover_thumbs(cid)
    flash('Cover template deleted.' + (' The books that used it need another cover.'
                                       if uses else ''))
    return redirect(url_for('covers'))


def _cover_thumb_key(src, tpl):
    """What a gallery tile is drawn from: the template, the font and art files
    it names (a font deleted from the library changes the cover), and the app's
    version (an update that draws covers differently). Keyed by the template's
    time alone, a tile kept showing what it was the day it was cached."""
    parts = [APP_VERSION, str(os.path.getmtime(src))]
    names = list((tpl.get('fonts') or {}).values()) if isinstance(tpl.get('fonts'), dict) else []
    for fn in names:
        p = fn if os.path.isabs(str(fn)) else os.path.join(FONT_DIR, str(fn))
        parts.append(f'{fn}:{os.path.getmtime(p) if os.path.exists(p) else "-"}')
    ems = tpl.get('emblems') if isinstance(tpl.get('emblems'), list) else []
    for v in [tpl.get('background')] + ems:
        img = v.get('image') if isinstance(v, dict) else None
        if isinstance(img, str) and img.strip():
            p = engine._cover_asset_path(img.strip()) or ''
            parts.append(f'{img}:{os.path.getmtime(p) if p and os.path.exists(p) else "-"}')
    return hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()[:12]


def _drop_cover_thumbs(cid):
    """Remove every cached tile of a template."""
    try:
        for f in os.listdir(COVER_THUMB_DIR):
            if f == cid + '.png' or f.startswith(cid + '~'):
                try:
                    os.remove(os.path.join(COVER_THUMB_DIR, f))
                except OSError:
                    pass
    except OSError:
        pass


def _cover_thumb_bytes(cid):
    """Front-cover PNG for a template, cached to disk and keyed by the JSON's mtime
    (an edit/save bumps mtime → the tile regenerates). Returns None if the template
    is missing or the rasterizer isn't available. Powers the gallery picker."""
    cid = secure_filename(cid)
    src = os.path.join(COVER_DIR, cid + '.json')
    if not cid or not os.path.exists(src):
        return None
    tpl = load_cover_template(cid)
    if tpl is None:
        return None
    cache = os.path.join(COVER_THUMB_DIR, f'{cid}~{_cover_thumb_key(src, tpl)}.png')
    if os.path.exists(cache):
        try:
            with open(cache, 'rb') as f:
                return f.read()
        except OSError:
            pass
    try:
        import fitz
    except ImportError:
        return None
    preset = dict(DEFAULTS)
    preset['trim'] = {'w': 6.0, 'h': 9.0}
    meta = {
        'title': 'The Salt Road', 'author': 'Ellinor Vale',
        'year': '2026', 'publisher': 'Studio',
        'front_matter': 'none', 'right_hand_starts': False, 'smartquotes': True,
        'cover_mode': 'designed', 'cover_template': cid, 'cover_template_data': tpl,
        'cover_collection': 'Sample Series', 'cover_kicker': '',
        'cover_accent': '', 'cover_epigraph': '', 'cover_studio': 'Studio',
        'cover_image': '', 'cover_overlay': False, 'cover_color': 'light',
        **matter.blank(),
    }
    ms = manuscript.parse_markdown(PREVIEW_SAMPLE, smartquotes=True)
    fd, tmp_path = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        engine.build_pdf(ms, preset, tmp_path, meta)
        doc = fitz.open(tmp_path)
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(0.9, 0.9), alpha=False)
        png = pix.tobytes('png')
        doc.close()
        _drop_cover_thumbs(cid)               # the tiles it supersedes
        try:
            _atomic_write_bytes(cache, png)   # a tile asked for twice at once
        except OSError:
            pass
        return png
    except Exception:
        logging.exception('cover thumbnail build failed for %s', cid)
        return None
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@app.route('/cover/thumb/<cid>.png')
def cover_thumb(cid):
    """Cached front-cover thumbnail for the gallery picker."""
    png = _cover_thumb_bytes(cid)
    if png is None:
        abort(404)
    # revalidate each load (cheap on localhost) so an edited template shows fresh art
    return Response(png, mimetype='image/png',
                    headers={'Cache-Control': 'no-cache'})


EPUB_COVER_H = 2560   # px; the long edge KDP asks for on an ebook cover
# Apple Books refuses a cover over 5.6 megapixels: a square or landscape trim at
# 2560 px tall is over it, so those come out a little smaller (a margin kept)
EPUB_COVER_MAX_PX = 5_500_000


def _cover_page_jpeg(preset, meta, jpg_path):
    """Rasterise page 1 of a book's cover to a JPEG `EPUB_COVER_H` px tall.

    Whichever kind of cover the book has: a designed template, or uploaded art
    with the title overlay the writer set. The rasterised page is the cover as
    the book itself carries it, which is the only version worth sending to a
    shop. Typesets one cover page over a stub manuscript rather than the whole book.
    Raises on any failure (no PyMuPDF/Pillow, a render error) — callers decide
    whether a missing cover is fatal. Returns whether the cover's copy ran
    past its room (49.10).
    """
    import fitz
    from PIL import Image
    # No cover at all (a wrap design whose front would not render switches the
    # book to 'none'): page 1 of the stub would be its "# Cover" chapter, and
    # that went out as the store listing and the EPUB's cover.
    if not ((meta.get('cover_mode') == 'designed' and meta.get('cover_template_data'))
            or engine._front_art(meta)):
        raise ValueError('the book has no cover to render')
    pdf_fd, pdf_path = tempfile.mkstemp(suffix='.pdf')
    os.close(pdf_fd)
    try:
        art = meta.get('cover_image') if meta.get('cover_mode') == 'image' else ''
        if art and os.path.exists(art):
            # the engine leaves art it can't decode off page 1, and the blank
            # page would then go out as the store listing and the ebook cover
            engine.decode_image(art)
        cover_meta = dict(meta)
        # the cover is the trimmed page: an interior with bleed would widen it
        cover_meta.update(front_matter='none', include_toc=False,
                          right_hand_starts=False, bleed=False)
        stub = manuscript.parse_markdown('# Cover\n\nCover.', smartquotes=False)
        over = bool(engine.build_pdf(stub, preset, pdf_path, cover_meta).get('cover_overflow'))

        with fitz.open(pdf_path) as doc:
            page = doc[0]
            pw, ph = page.rect.width, page.rect.height
            scale = EPUB_COVER_H / ph if ph else 1.0
            if pw * ph * scale * scale > EPUB_COVER_MAX_PX:
                scale = (EPUB_COVER_MAX_PX / (pw * ph)) ** 0.5
            png = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                                  alpha=False).tobytes('png')
        # JPEG, else a photographic-family cover makes a multi-megabyte ebook.
        Image.open(io.BytesIO(png)).convert('RGB').save(
            jpg_path, 'JPEG', quality=88, optimize=True)
        return over
    finally:
        try:
            os.remove(pdf_path)
        except OSError:
            pass


def _with_print_pages(emeta, pdf_result):
    """The ebook's metadata with the print PDF's pages (23.11): an EPUB built
    beside a PDF of the same manuscript lists the PDF's page numbers and
    marks where each starts. Built alone it has none to give."""
    pages = (pdf_result or {}).get('print_pages')
    return (dict(emeta, print_pages=pages,
                 print_pages_key=(pdf_result or {}).get('print_pages_key'))
            if pages else emeta)


@contextlib.contextmanager
def _epub_cover(preset, meta):
    """Yield a meta whose ``cover_image`` is page 1 of the book's cover, rasterised.

    ``epub.py`` is deliberately stdlib-only and image-only, so a book set with a
    designed cover (``cover_mode == 'designed'``) used to lose its cover in the
    ebook entirely. Here page 1 of that cover is rasterised to a temp JPEG and the
    yielded meta points at it; the temp files are removed on exit. Same PyMuPDF
    path as ``_cover_thumb_bytes`` (#34), run over a **stub** manuscript so we
    typeset one cover page instead of rebuilding the whole book (which a TOC would
    make a two-pass build on top).

    Uploaded art goes the same way (#66): the raw file has no title overlay and
    is not cropped to the trim, so an ebook that took it would show a different
    cover from the book's page 1 — and from the one a publish package ships.

    Any failure — no PyMuPDF/Pillow, no template, a render error — yields the meta
    unchanged, so the EPUB still builds exactly as it did before: coverless for a
    designed cover, with the raw upload for uploaded art.
    """
    designed = meta.get('cover_mode') == 'designed' and meta.get('cover_template_data')
    if not (designed or engine._front_art(meta)):
        yield meta
        return
    try:
        import fitz
        from PIL import Image
    except ImportError:
        yield meta
        return

    jpg_fd, jpg_path = tempfile.mkstemp(suffix='.jpg')
    os.close(jpg_fd)
    try:
        try:
            over = _cover_page_jpeg(preset, meta, jpg_path)
            img_path = jpg_path
        except Exception:
            logging.exception('cover page for EPUB failed; building without it')
            img_path = ''

        if img_path:
            out = dict(meta)
            out['cover_image'] = img_path
            if over:
                out['cover_overflow'] = True
            yield out
        elif engine._front_art(meta) and not _image_file_ok(engine._front_art(meta)):
            # damaged art: no cover beats a cover image no reader can open
            yield dict(meta, cover_image='')
        else:
            yield meta
    finally:
        for p in (jpg_path,):
            try:
                os.remove(p)
            except OSError:
                pass


def project_last_pdf_path(data):
    """Absolute path to a project's most recent built PDF, or None if it has none."""
    last_pdf = (data or {}).get('last_pdf', '')
    if not last_pdf:
        return None
    path = os.path.join(OUT_DIR, os.path.basename(last_pdf))
    return path if os.path.exists(path) else None


def _thumb_cache(pid, pdf_path):
    return os.path.join(PROJECT_THUMB_DIR,
                        f'{pid}@{secure_filename(os.path.basename(pdf_path))}.png')


def _drop_thumbs(pid, keep=''):
    """A book's cached thumbnails (all but `keep`), and one from before they were
    named for their PDF."""
    try:
        names = os.listdir(PROJECT_THUMB_DIR)
    except OSError:
        return
    for f in names:
        path = os.path.join(PROJECT_THUMB_DIR, f)
        if (f == pid + '.png' or f.startswith(pid + '@')) and path != keep:
            try:
                os.remove(path)
            except OSError:
                pass


def _project_thumb_bytes(pid):
    """Page-1 thumbnail of a project's last built PDF (its cover, or the first
    front-matter page), cached to disk and keyed by the PDF's mtime. Returns None
    when the project has never been built or the rasteriser is unavailable."""
    pid = secure_filename(pid)
    src = os.path.join(PROJECT_DIR, pid + '.json')
    if not pid or not os.path.exists(src):
        return None
    try:
        data = read_json(src)
    except (OSError, DamagedFile):
        return None
    pdf_path = project_last_pdf_path(data)
    if not pdf_path:
        return None
    # named for the PDF it was made from, not just the book: a thumbnail of the
    # old edition written after a rebuild had finished was newer than the new
    # PDF, and the time check alone kept it for good
    cache = _thumb_cache(pid, pdf_path)
    if os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(pdf_path):
        try:
            with open(cache, 'rb') as f:
                return f.read()
        except OSError:
            pass
    try:
        import fitz
    except ImportError:
        return None
    try:
        doc = fitz.open(pdf_path)
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(0.7, 0.7), alpha=False)
        png = pix.tobytes('png')
        doc.close()
        try:
            _atomic_write_bytes(cache, png)   # a tile asked for twice at once
        except OSError:
            pass
        _drop_thumbs(pid, keep=cache)
        return png
    except Exception:
        logging.exception('project thumbnail build failed for %s', pid)
        return None


@app.route('/project/<pid>/thumb.png')
def project_thumb(pid):
    """Cached page-1 thumbnail for a project card."""
    png = _project_thumb_bytes(pid)
    if png is None:
        abort(404)
    return Response(png, mimetype='image/png',
                    headers={'Cache-Control': 'no-cache'})


@app.route('/cover/preview', methods=['POST'])
def cover_preview():
    try:
        import fitz
    except ImportError:
        return jsonify({'ok': False,
                        'error': 'pymupdf not installed - run: pip install pymupdf'})
    try:
        form = request.form
        preset = dict(DEFAULTS)
        preset['trim'] = {'w': _f(form, 'prev_w', 6.0), 'h': _f(form, 'prev_h', 9.0)}
        meta = {
            'title':  form.get('prev_title', 'What the Monk Saw'),
            'author': form.get('prev_author', 'Author Name'),
            'year': '2026', 'publisher': form.get('prev_studio', 'Edenfall Fiction'),
            'front_matter': 'none', 'right_hand_starts': False,
            'smartquotes': True,
            'cover_mode': 'designed',
            'cover_template': 'preview',
            'cover_template_data': parse_cover_form(form),
            'cover_collection': form.get('prev_collection', 'Edenfall Fiction'),
            'cover_kicker': form.get('prev_kicker', ''),
            'cover_accent': form.get('prev_accent', ''),
            'cover_epigraph': form.get('prev_epigraph', ''),
            'cover_studio': form.get('prev_studio', 'Ashforge Studio'),
            'cover_image': '', 'cover_overlay': False, 'cover_color': 'light',
            **matter.blank(),
        }
        ms = manuscript.parse_markdown(PREVIEW_SAMPLE, smartquotes=True)
        fd, tmp_path = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)
        try:
            res = engine.build_pdf(ms, preset, tmp_path, meta)
            doc = fitz.open(tmp_path)
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
            b64 = base64.b64encode(pix.tobytes('png')).decode()
            doc.close()
            # copy cut at the footer, as the wrap preview says it (49.10)
            warns = _wrap_warnings({'overflow': ['front cover']
                                    if res.get('cover_overflow') else []})
            return jsonify({'ok': True, 'image': f'data:image/png;base64,{b64}',
                            'warnings': warns})
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    except Exception as exc:
        logging.error('cover preview failed: %s', traceback.format_exc())
        return jsonify({'ok': False, 'error': str(exc)})


IMAGE_EXTS = ('.jpg', '.jpeg', '.png')
# The most an uploaded cover or back-cover image may be. A full wrap at
# 600 dpi saved as an uncompressed 16-bit PNG is about 400 MB, far past what
# a printer asks for; read no further than this (bug hunt 32.8)
IMAGE_MAX_BYTES = 256 * 1024 * 1024


def _read_image_upload(f):
    """An uploaded image's bytes, or None when it is over IMAGE_MAX_BYTES."""
    data = f.read(IMAGE_MAX_BYTES + 1)
    return None if len(data) > IMAGE_MAX_BYTES else data


_IMAGE_TOO_BIG = f'is larger than {IMAGE_MAX_BYTES // (1024 * 1024)} MB'


@app.route('/cover/asset/upload', methods=['POST'])
def cover_asset_upload():
    """Store a cover-art asset (background image or emblem/logo) in the asset
    library and return its filename for the template to reference."""
    f = request.files.get('asset')
    if not f or not f.filename:
        return jsonify({'ok': False, 'error': 'No file provided.'})
    ext = _upload_ext(f)
    if ext not in IMAGE_EXTS:
        return jsonify({'ok': False, 'error': 'Use a .jpg or .png image.'})
    base = os.path.splitext(_safe_upload_name(f.filename, 'asset'))[0]
    fn, i = base + ext, 1
    # the name is claimed as the file is created: checked first and written
    # after, two uploads of "emblem.png" at once could both be handed one name
    while True:
        dest = os.path.join(COVER_ASSET_DIR, fn)
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
            break
        except FileExistsError:
            fn = f'{base}-{i}{ext}'
            i += 1
    with os.fdopen(fd, 'wb') as out:
        f.save(out)
    try:                                             # reject anything Pillow can't read
        fmt = engine.decode_image(dest)              # all of it, not just the header (35.8)
        if fmt != _EXT_FORMAT.get(ext):              # a BMP named .png (bug hunt 32.10)
            raise ValueError(fmt)
    except Exception:
        try:
            os.remove(dest)
        except OSError:
            pass
        return jsonify({'ok': False, 'error': 'That file is not a readable .jpg or .png image.'})
    return jsonify({'ok': True, 'filename': fn})


class _BadBackImage(ValueError):
    pass


def _save_back_image(f):
    """Save an uploaded back-cover image (photo/logo) to a temp file. Returns
    the path, or None when none was chosen. One that isn't a readable .jpg or
    .png raises `_BadBackImage`: the cover drew without it and said nothing."""
    if not f or not f.filename:
        return None
    ext, data = _upload_ext(f), _read_image_upload(f)
    if data is None:
        raise _BadBackImage(f'The back-cover image “{f.filename}” {_IMAGE_TOO_BIG}. '
                            'Choose a smaller one, or clear it.')
    if ext not in IMAGE_EXTS or not _is_image(data, ext):
        raise _BadBackImage(f'The back-cover image “{f.filename}” is not a readable '
                            '.jpg or .png picture. Choose another, or clear it.')
    fd, tmp = tempfile.mkstemp(suffix=ext)
    with os.fdopen(fd, 'wb') as out:
        out.write(data)
    return tmp


def hardcover_warnings(retailer, trim_w, trim_h, pages, paper):
    """What a retailer will refuse about this hardcover, in plain sentences.

    Advisory only — the wrap still builds, because a printer other than the one
    picked may well accept it. Only KDP publishes limits narrow enough to be
    worth checking; the others get their note and no false precision.
    """
    if retailer != 'kdp':
        return []
    out = []
    lo, hi = _KDP_HARDCOVER_PAGES
    if pages and not (lo <= pages <= hi):
        out.append(f'KDP hardcovers run {lo}–{hi} pages; this book is {pages}.')
    if not any(abs(trim_w - w) < 0.01 and abs(trim_h - h) < 0.01
               for w, h in _KDP_HARDCOVER_TRIMS):
        sizes = ', '.join(f'{w:g}×{h:g}' for w, h in _KDP_HARDCOVER_TRIMS)
        out.append(f'KDP hardcovers come in {sizes}" only; this is '
                   f'{trim_w:g}×{trim_h:g}".')
    if paper != 'white':
        out.append('KDP prints hardcovers on white paper only — the spine here '
                   'was worked out from a different stock.')
    return out


def _wrap_from_form(form, out_path, back_image=None):
    """Build a full print wrap (back + spine + front + bleed) from the cover editor form."""
    tpl = parse_cover_form(form)
    interior = engine.register_fonts(DEFAULTS)
    cf = engine._register_cover_fonts(tpl, interior)
    try:
        pages = max(int(_f(form, 'wrap_pages', 200)), 0)
    except (TypeError, ValueError):
        pages = 200
    dims = _wrap_dims(form, pages)
    meta = {
        'title':  form.get('prev_title', ''),
        'author': form.get('prev_author', ''),
        'publisher': form.get('prev_studio', ''),
        'cover_collection': form.get('prev_collection', ''),
        'cover_kicker':     form.get('prev_kicker', ''),
        'cover_accent':     form.get('prev_accent', ''),
        'cover_epigraph':   form.get('prev_epigraph', ''),
        'cover_studio':     form.get('prev_studio', ''),
        'cover_blurb':      form.get('wrap_blurb', ''),
        'cover_jacket_blurb': form.get('wrap_flap_blurb', ''),
        'cover_author_bio':   form.get('wrap_flap_bio', ''),
        'cover_back_image':   back_image or '',
        'cover_back_image_w': _f(form, 'wrap_back_w', 1.5),
        'cover_back_image_y': _f(form, 'wrap_back_y', 0.4),
    }
    guides = form.get('wrap_guides') == '1'
    res = engine.build_cover_wrap(tpl, cf, meta, dims, out_path, guides=guides)
    return res, dims


def _wrap_dims(form, pages):
    """Wrap geometry (and the retailer's objections to it) from `wrap_*` fields.

    Shared by the cover editor's wrap export and the print package, which feeds
    it a plain dict built from the project — so a spine is worked out one way.
    """
    paper = form.get('wrap_paper', 'white')
    ppi = _PAPER.get(paper, _PAPER['white'])['ppi']
    retailer = form.get('wrap_retailer', 'kdp')
    rc = WRAP_RETAILERS.get(retailer, WRAP_RETAILERS['kdp'])
    binding = form.get('wrap_binding', 'paperback')
    if binding not in ('paperback', 'hardcover', 'jacket'):
        binding = 'paperback'
    hard = binding == 'hardcover'
    jacket = binding == 'jacket'
    # a negative or zero trim (or bleed, below) made a sheet smaller than the
    # book, its trim lines off the PDF: clamped to what a printer can make
    trim_w = min(max(_f(form, 'wrap_trim_w', 6.0), 1.0), 30.0)
    trim_h = min(max(_f(form, 'wrap_trim_h', 9.0), 1.0), 30.0)
    # the spine is as thick as what is bound: an odd count's blank leaf, and
    # IngramSpark's own barcode page (bound_pages)
    pages = bound_pages(retailer, pages)
    # a case spine carries the boards as well as the paper — and a jacket wraps
    # that same case, so it takes the same spine
    # (the board field sits in the hardcover row, hidden for a jacket: a
    # jacket takes the shared allowance, as Cover specs and the designer do)
    spine_w = pages * ppi + (_f(form, 'wrap_board', HARDCOVER['board']) if hard
                             else HARDCOVER['board'] if jacket else 0.0)
    a = _allowances(retailer, binding)
    dims = {
        'trim_w': trim_w,
        'trim_h': trim_h,
        'spine_w': spine_w,
        # a case's wrap takes the place of bleed where the printer says so
        'bleed':  (a['bleed'] if hard and 'bleed' in (rc.get('allowances') or {}).get(
                       'hardcover', {}) else min(max(_f(form, 'wrap_bleed', a['bleed']), 0.0), 1.0)),
        'pages':  pages,
        'spine_text_min': rc['spine_text_min'],
        'binding': binding,
    }
    if hard:
        dims.update(wrap=_f(form, 'wrap_turnin', a['wrap']),
                    hinge=_f(form, 'wrap_hinge', a['hinge']),
                    board_ext=a['board_ext'], board_ext_w=a['board_ext_w'])
    elif jacket:
        ext = _f(form, 'wrap_board_ext', a['board_ext'])
        dims.update(flap=_f(form, 'wrap_flap', a['flap']), hinge=a['hinge'], board_ext=ext,
                    board_ext_w=ext if a['board_ext_w'] is None else a['board_ext_w'])
    dims['warnings'] = (hardcover_warnings(retailer, trim_w, trim_h, pages, paper)
                        if (hard or jacket) else [])
    if jacket and retailer == 'kdp':
        dims['warnings'].append('KDP does not print dust jackets — this file is for '
                                'IngramSpark or another printer.')
    return dims


# ------------------------------------------------------------ wrap designer (#72)
# Beta: a freeform editor over the whole wrap, from the phase A spike. The
# design lives in the browser for now (saved there as you work); the server
# measures, works out the geometry, and builds the real PDF.

WRAP_DESIGN_DIR = os.path.join(OUT_DIR, '_wrap_designer')   # stand-in art, proofs
wrap_design.FONT_DIR = FONT_DIR
wrap_design.ART_DIRS = [COVER_ASSET_DIR, WRAP_DESIGN_DIR]
WRAP_STAND_IN = 'stand-in-dusk.png'


def _wrap_design_dims(body):
    """Geometry for the designer from its settings, through the same `_wrap_dims`
    the cover editor and the print package use, so a spine is worked out one way."""
    try:
        pages = max(int(body.get('pages', 320)), 1)
    except (TypeError, ValueError):
        pages = 320
    form = {k: body.get(k) for k in ('wrap_paper', 'wrap_retailer', 'wrap_binding',
                                     'wrap_trim_w', 'wrap_trim_h') if body.get(k) is not None}
    dims = _wrap_dims(form, pages)
    warnings = dims.pop('warnings', [])
    return dims, warnings


@app.route('/wrap-designer')
def wrap_designer():
    wrap_design.stand_in_art(os.path.join(WRAP_DESIGN_DIR, WRAP_STAND_IN))
    try:
        assets = sorted(f for f in os.listdir(COVER_ASSET_DIR)
                        if f.lower().endswith(IMAGE_EXTS))
    except OSError:
        assets = []
    projects = [{'id': it['id'], 'name': it['data'].get('name') or it['data'].get('title')
                 or it['id']} for it in list_projects()]
    return render_template('wrap_designer.html', active='wrap', projects=projects,
                           start_project=request.args.get('project', ''),
                           start_from=request.args.get('from', ''),
                           # page mode (#74 Phase 6b): one interior page of a book
                           page_project=request.args.get('page', ''),
                           page_design=wrap_design.page_name(request.args.get('design', '')),
                           templates=[{'id': c['id'], 'name': c['data'].get('name') or c['id']}
                                      for c in list_cover_templates()],
                           fonts=[f for f in list_fonts() if wrap_design.font_file(f)],
                           assets=assets, stand_in=WRAP_STAND_IN,
                           retailers=WRAP_RETAILERS, papers=_PAPER, trims=TRIM_PRESETS,
                           barcode=engine.BARCODE, safe=engine.WRAP_SAFE,
                           max_elements=wrap_design.MAX_ELEMENTS)


@app.route('/wrap-designer/geometry', methods=['POST'])
def wrap_designer_geometry():
    dims, warnings = _wrap_design_dims(request.get_json(silent=True) or {})
    g = engine.wrap_geometry(dims)
    return jsonify(geometry=g, dims=dims, warnings=warnings, safe=engine.WRAP_SAFE,
                   spine_safe=engine.WRAP_SPINE_SAFE)


@app.route('/wrap-designer/metrics/<path:fname>')
def wrap_designer_metrics(fname):
    if not wrap_design.font_file(fname):
        abort(404)
    return jsonify(wrap_design.metrics(fname))


@app.route('/wrap-designer/font/<path:fname>')
def wrap_designer_font(fname):
    path = wrap_design.font_file(fname)
    if not path:
        abort(404)
    return send_from_directory(FONT_DIR, os.path.basename(path))


@app.route('/wrap-designer/barcode', methods=['POST'])
def wrap_designer_barcode():
    """The bars and digits of a barcode box, worked out by the same code that
    prints it (wrap_design.barcode_parts), so the editor draws what prints."""
    el = request.get_json(silent=True) or {}
    try:
        w, h = float(el.get('w', 2.0)), float(el.get('h', 1.2))
    except (TypeError, ValueError):
        w, h = 2.0, 1.2
    parts = wrap_design.barcode_parts(el, min(max(w, 0.2), 10.0), min(max(h, 0.2), 10.0))
    return jsonify(dict(parts, font=wrap_design.barcode_font(el)))


@app.route('/wrap-designer/upgrade', methods=['POST'])
def wrap_designer_upgrade():
    """A design the browser kept from an older version, brought up to date by
    the same code that upgrades a book's (wrap_design.upgrade)."""
    design = _clean_design((request.get_json(silent=True) or {}).get('design'))
    return jsonify(ok=design is not None, design=design)


@app.route('/wrap-designer/art/<path:fname>')
def wrap_designer_art(fname):
    path = wrap_design.art_file(fname)
    # only pictures: anything else in an art folder (an .html dropped there by
    # hand) would otherwise run as a page under the app's own origin
    if not path or not path.lower().endswith(IMAGE_EXTS):
        abort(404)
    return send_from_directory(os.path.dirname(path), os.path.basename(path))


# A design saved with a project (phase B). The designer's printer, paper and
# binding *are* the project's Send to print settings, saved back to it, so the
# wrap a writer designs and the wrap the package builds can't disagree; the trim
# is the style's and the page count the last build's.

def _project_wrap_settings(proj):
    p = {**PRINT_DEFAULTS, **{k: proj[k] for k in PRINT_DEFAULTS if k in proj}}
    try:
        trim = load_preset(proj['preset'])['trim']
    except Exception:
        trim = {'w': 6.0, 'h': 9.0}
    return {'pages': int(proj.get('last_page_count') or 200),
            'wrap_retailer': p['print_retailer'], 'wrap_paper': p['print_paper'],
            'wrap_binding': p['print_binding'],
            'wrap_trim_w': trim['w'], 'wrap_trim_h': trim['h']}


def _wrap_front_path(proj):
    """The project's design rendered as its front cover, rendering it if the file
    has gone; '' when there is no design or it won't render."""
    fn = secure_filename(proj.get('wrap_front_file', ''))
    design = proj.get('wrap_design')
    if not fn or not design:
        return ''
    path = os.path.join(PROJECT_MS_DIR, fn)
    try:
        dims, _ = _wrap_design_dims(_project_wrap_settings(proj))
    except Exception:
        logging.exception('Working out the wrap design geometry failed')
        return path if os.path.exists(path) else ''
    # The front is cut from a wrap of the book's current trim and spine: a file
    # rendered at another size (the style's trim changed since the design was
    # saved) would put a different cover in the ebook than on the print wrap.
    # And from this design: a save interrupted between writing the book and
    # replacing the file left the old front qualifying (bug hunt 32.5)
    if not os.path.exists(path) or _wrap_front_key(path) != _wrap_front_cache_key(design, dims):
        try:
            _render_wrap_front(design, dims, path)
        except Exception:
            logging.exception('Rendering the wrap design front cover failed')
            return ''
    return path


def _wrap_front_cache_key(design, dims):
    """What a rendered front was cut from: the geometry, the design, and the
    pictures and fonts it draws - a font deleted from the library left the old
    front, title and all, in every rebuild (bug hunt 46.11)."""
    return json.dumps({'dims': dims,
                       'design': hashlib.sha1(json.dumps(design, sort_keys=True, default=str)
                                              .encode('utf-8')).hexdigest(),
                       'assets': wrap_design.asset_stamp(design)},
                      sort_keys=True, default=str)


def _wrap_front_key(path):
    try:
        with open(path + '.dims', encoding='utf-8') as f:
            return f.read()
    except OSError:
        return None


def _render_wrap_front(design, dims, path):
    """Render a design's front cover, recording what it was cut from."""
    wrap_design.render_front(design, dims, path)
    with open(path + '.dims', 'w', encoding='utf-8') as f:
        f.write(_wrap_front_cache_key(design, dims))


def _design_too_big(els):
    """Why a design is past what may be saved, or ''. (Also one whose element
    holds a size, place or opacity that isn't a number: saved, it printed the
    whole page as a "missing page design" stand-in - bug hunt 48.5.)"""
    for el in els:
        bad = wrap_design.bad_numbers(el)
        if bad:
            what = el.get('label') or el.get('id') or el.get('type') or 'an element'
            return (f'The design was not saved: its layer "{what}" has a {bad[0]} that '
                    'isn’t a number.')
    if len(els) > wrap_design.MAX_ELEMENTS:
        return (f'The design was not saved: it has {len(els)} elements, and a design can '
                f'have at most {wrap_design.MAX_ELEMENTS}. Delete some and save again.')
    if len(json.dumps(els)) > wrap_design.MAX_JSON:
        return ('The design was not saved: it is too large (its text and shapes come to over '
                f'{wrap_design.MAX_JSON // 1_000_000} MB). Delete some elements and save again.')
    return ''


def _clean_design(design):
    """A design from the browser, kept to what the model knows: a list of plain
    elements, sized within reason. Anything else is refused, not repaired."""
    if not isinstance(design, dict) or not isinstance(design.get('elements'), list):
        return None
    els = [wrap_design.coerce_numbers(e) for e in design['elements'] if isinstance(e, dict)]
    if _design_too_big(els):
        return None
    return wrap_design.upgrade({'elements': els})


@app.route('/wrap-designer/project/<pid>')
def wrap_designer_project(pid):
    proj = load_project(pid)
    p = {**PRINT_DEFAULTS, **{k: proj[k] for k in PRINT_DEFAULTS if k in proj}}
    # what a jacket's flaps carry, for the designer's flap presets: the copy and
    # the author photo from Send to print, the photo where the designer can serve it
    wrap_convert.IMPORT_DIR = WRAP_DESIGN_DIR
    photo = wrap_convert.import_picture(_wrap_meta({}, p)['cover_back_image']) or ''
    return jsonify(design=proj.get('wrap_design'), settings=_project_wrap_settings(proj),
                   title=proj.get('title') or proj.get('name', ''), author=proj.get('author', ''),
                   blurb=p['print_blurb'], flap_blurb=p['print_flap_blurb'],
                   flap_bio=p['print_flap_bio'], photo=photo,
                   pages_known=bool(proj.get('last_page_count')),
                   is_cover=proj.get('cover_mode') == 'wrap',
                   saved=proj.get('wrap_design_saved', ''))


@app.route('/wrap-designer/project/<pid>/save', methods=['POST'])
def wrap_designer_save(pid):
    load_project(pid)                     # 404s for an unknown project
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    design = _clean_design(body.get('design'))
    if design is None:
        els = (body.get('design') or {}).get('elements') if isinstance(body.get('design'), dict) else None
        big = _design_too_big([e for e in els if isinstance(e, dict)]) if isinstance(els, list) else ''
        return jsonify(ok=False, error=big or 'That design could not be read.')
    s = body.get('settings')
    s = s if isinstance(s, dict) else {}

    def apply_settings(proj):
        if s.get('wrap_retailer') in WRAP_RETAILERS:
            proj['print_retailer'] = s['wrap_retailer']
        if s.get('wrap_paper') in _PAPER:
            proj['print_paper'] = s['wrap_paper']
        if s.get('wrap_binding') in _WRAP_SUFFIX:
            proj['print_binding'] = s['wrap_binding']

    proj = load_project(pid)
    apply_settings(proj)
    front_file = secure_filename(f'{pid}-wrap-front.jpg')
    front = os.path.join(PROJECT_MS_DIR, front_file)
    # rendered beside the real one and swapped in only once the book is saved:
    # the builds reuse that file while it fits, so writing it first let a
    # failed save put the unsaved front on the next book built. Named for this
    # request: two saves rendering at once each have their own
    pending = f'{front}.{os.getpid()}-{threading.get_ident()}.saving.jpg'
    try:
        dims, _ = _wrap_design_dims(_project_wrap_settings(proj))
        wrap_design.render_front(design, dims, pending)
    except Exception as exc:
        logging.error('Wrap design front render failed: %s', traceback.format_exc())
        _drop_files([os.path.basename(pending)])
        return jsonify(ok=False, error=f'The design was not saved: {exc}')
    # The render takes seconds: what it changes is written onto the book as
    # it is now. Saving the copy read before it put back an older title or
    # blurb saved meanwhile in another tab (bug hunt 32.2)
    with _PROJECT_LOCK:
        proj = load_project(pid)
        apply_settings(proj)
        proj['wrap_design'] = design
        proj['wrap_design_saved'] = datetime.now().isoformat(timespec='seconds')
        proj['wrap_front_file'] = front_file
        _wrap_cover_choice(proj, bool(body.get('use_as_cover')))
        proj['updated'] = datetime.now().isoformat(timespec='seconds')
        try:
            fits = _wrap_design_dims(_project_wrap_settings(proj))[0] == dims
        except Exception:
            fits = False
        try:
            save_project_file(pid, proj)
        except Exception:
            _drop_files([os.path.basename(pending)])
            raise
        try:
            if not fits:
                # the printer or page count changed while it rendered: the
                # next build draws the front at the size the book has now
                raise OSError('rendered at another size')
            os.replace(pending, front)
            with open(front + '.dims', 'w', encoding='utf-8') as f:
                f.write(_wrap_front_cache_key(proj['wrap_design'], dims))
        except OSError:
            # the old front no longer matches the saved design: the next build draws it
            _drop_files([os.path.basename(pending), front_file, front_file + '.dims'])
    return jsonify(ok=True, saved=proj['wrap_design_saved'],
                   is_cover=proj.get('cover_mode') == 'wrap')


def _wrap_cover_choice(proj, use_as_cover):
    """The wrap design made the book's cover, or (unticked) the cover it had before."""
    if use_as_cover:
        if proj.get('cover_mode') != 'wrap':
            # kept, so unticking brings back exactly this cover
            proj['cover_mode_before_wrap'] = proj.get('cover_mode', 'none')
        proj['cover_mode'] = 'wrap'
    elif proj.get('cover_mode') == 'wrap':
        # unticked: back to the cover the book had before, as Send to print reads it
        # (the saved book names its template by id; the template's data is
        # only put together for a build). Compose saves a template id beside
        # an uploaded image, so with no record of the mode before, an uploaded
        # image wins: preferring the template put a cover the book never used
        # on it
        before = proj.pop('cover_mode_before_wrap', '')
        has_template = bool(load_cover_template(proj.get('cover_template', '')))
        has_image = bool(proj.get('cover_file'))
        if before == 'designed' and has_template or before == 'image' and has_image \
                or before == 'none':
            proj['cover_mode'] = before
        else:
            proj['cover_mode'] = ('image' if has_image
                                  else 'designed' if has_template else 'none')


# "Customise this design" (phase C): a template's wrap - or the wrap a book's
# own cover would get - turned into designer elements, so a writer starts from a
# finished layout. The conversion records what the engine draws (wrap_convert).

_SAMPLE_BOOK = {'title': 'Your Book Title', 'author': 'Author Name',
                'cover_collection': 'Series Name', 'cover_studio': 'Imprint',
                'cover_blurb': ('The back-cover copy goes here: a paragraph or two that '
                                'makes a browser want to open the book.')}


@app.route('/wrap-designer/customise', methods=['POST'])
def wrap_designer_customise():
    body = request.get_json(silent=True) or {}
    dims, _ = _wrap_design_dims(body.get('settings') or {})
    cid, pid = body.get('template') or '', body.get('project') or ''
    preset, meta, own = DEFAULTS, dict(_SAMPLE_BOOK), ''
    if pid:
        if not os.path.exists(os.path.join(PROJECT_DIR, secure_filename(pid) + '.json')):
            return jsonify(ok=False, error='That book could not be found.')
        proj = load_project(pid)
        try:
            preset = load_preset(proj['preset'])
        except Exception:
            preset = DEFAULTS
        p = {**PRINT_DEFAULTS, **{k: proj[k] for k in PRINT_DEFAULTS if k in proj}}
        # with a template picked, the book's own one is never read: a damaged
        # old template stopped the conversion from a healthy new one
        meta = _wrap_meta(_project_meta(dict(proj, cover_mode='none') if cid else proj)[0], p)
        # the cover the book has of its own; a saved wrap design's front is
        # handed on as uploaded art, which is not a cover to start from
        own = proj.get('cover_mode', 'none')
    if cid:
        tpl = load_cover_template(cid)
        if not tpl:
            return jsonify(ok=False, error='That cover template could not be found.')
        # the template, not the book's own art: a book with an uploaded cover
        # (or a saved design, whose front is handed on as one) starts afresh
        meta = dict(meta, cover_mode='designed')
        cf = engine._register_cover_fonts(tpl, engine.register_fonts(preset))
        name = tpl.get('name') or cid
    elif own == 'image' and engine._front_art(meta):
        tpl = engine.image_wrap_template(engine._front_art(meta))
        cf = engine.image_cover_fonts(preset)
        name = 'this book’s cover art'
    elif own == 'designed' and meta.get('cover_template_data'):
        tpl = meta['cover_template_data']
        cf = engine._register_cover_fonts(tpl, engine.register_fonts(preset))
        name = tpl.get('name') or 'this book’s cover'
    else:
        return jsonify(ok=False, error='There is no cover to start from: pick a template.')
    wrap_convert.IMPORT_DIR = WRAP_DESIGN_DIR
    try:
        design, notes = wrap_convert.from_template(tpl, cf, meta, dims)
    except Exception as exc:
        logging.error('Customise this design failed: %s', traceback.format_exc())
        return jsonify(ok=False, error=f'That cover could not be converted: {exc}')
    return jsonify(ok=True, design=design, notes=notes, name=name)


@app.route('/wrap-designer/build', methods=['POST'])
def wrap_designer_build():
    """Build the real wrap PDF from a design; return a picture of it, its line
    breaks (for the editor to check against its own), and a download link."""
    body = request.get_json(silent=True) or {}
    dims, warnings = _wrap_design_dims(body.get('settings') or {})
    slug = _slug_or_blank(body.get('name')) or 'wrap-design'
    fn = _claim_out(f'{slug}-wrap-{datetime.now().strftime("%Y%m%d-%H%M%S")}.pdf')
    path = os.path.join(OUT_DIR, fn)
    try:
        lines = wrap_design.build_pdf(body.get('design') or {}, dims, path)
    except Exception as exc:
        logging.error('Wrap design build failed: %s', traceback.format_exc())
        _drop_out(fn)
        return jsonify(ok=False, error=f'The PDF could not be built: {exc}')
    png = ''
    try:
        import fitz
        with fitz.open(path) as doc:
            png = ('data:image/png;base64,'
                   + base64.b64encode(doc[0].get_pixmap(dpi=40).tobytes('png')).decode())
    except Exception:
        logging.exception('Wrap design preview failed')
    return jsonify(ok=True, lines=lines, png=png, warnings=warnings,
                   pdf=url_for('download', fn=fn))


# ------------------------------------------------------------ page designs (#74 6b)
# The wrap designer opened on one interior page of a book. A book keeps its
# designs as `page_designs` ([{name, elements, saved}, plus `spread: true` for
# a two-page spread], see wrap_design.py) and places them with
# `~~~ page src="name" side="right|left|any"` (a spread always opens on a left page).

def _page_designs(proj):
    """A book's page designs, each a dict with a usable name; [] when none."""
    out = []
    for d in proj.get('page_designs') or []:
        if isinstance(d, dict) and wrap_design.page_name(d.get('name')) \
                and isinstance(d.get('elements'), list):
            # an element that isn't an object (a hand-edited `null`) is left
            # out: the designer threw reading it and the page would not open
            if not all(isinstance(e, dict) for e in d['elements']):
                d = dict(d, elements=[e for e in d['elements'] if isinstance(e, dict)])
            out.append(wrap_design.coerce_design(d))     # "0.5" saved as text (49.3)
    return out


def _page_trim(proj):
    try:
        return load_preset(proj['preset'])['trim']
    except Exception:
        return {'w': 6.0, 'h': 9.0}


def _page_info(proj):
    trim = _page_trim(proj)
    return {'title': proj.get('title') or proj.get('name', ''),
            'trim': trim,
            'geometry': wrap_design.page_geometry(trim['w'], trim['h']),
            'spread_geometry': wrap_design.page_geometry(trim['w'], trim['h'], spread=True),
            'safe': wrap_design.PAGE_SAFE,
            'designs': [{'name': d['name'], 'elements': d['elements'],
                         'spread': wrap_design.is_spread(d),
                         'saved': d.get('saved', '')} for d in _page_designs(proj)]}


@app.route('/page-designer/<pid>')
def page_designer_project(pid):
    """What the designer's page mode needs: the book's trim, the page geometry
    and the book's designs."""
    return jsonify(_page_info(load_project(pid)))


@app.route('/page-designer/<pid>/save', methods=['POST'])
def page_designer_save(pid):
    """Keep a page design with the book, under its name (renamed from `was`
    when it had another). Returns the book's designs."""
    proj = load_project(pid)
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}   # `["draft"]` was a 500 (32.12)
    name = wrap_design.page_name(body.get('name'))
    if not name:
        return jsonify(ok=False, error='Give the page a name (letters, numbers and hyphens): '
                                       'the manuscript places it by that name.')
    design = _clean_design(body.get('design'))
    if design is None:
        els = (body.get('design') or {}).get('elements') if isinstance(body.get('design'), dict) else None
        big = _design_too_big([e for e in els if isinstance(e, dict)]) if isinstance(els, list) else ''
        return jsonify(ok=False, error=big or 'That design could not be read.')
    # read again under the lock, changed and written before it is let go: two
    # saves at once (two tabs, two designs) each wrote back the book as they
    # had read it, and the second undid the first. The manuscript lock (which
    # holds _PROJECT_LOCK too): a rename rewrites the placements as well
    with _manuscript_lock(pid):
        return _page_designer_save(pid, body, name, design)


_RENAME_LOG_MAX = 200


def _rename_log(proj):
    """A book's page renames, oldest first: [{'was', 'now', 'at'}]. A History
    version older than a rename placed the page by its old name, whatever has
    taken that name since (bug hunt 32.6)."""
    return [e for e in (proj.get('page_rename_log') or [])
            if isinstance(e, dict) and all(isinstance(e.get(k), str)
                                           for k in ('was', 'now', 'at'))]


def _page_designer_save(pid, body, name, design):
    proj = load_project(pid)
    # `was` is the page the designer had open; '' for a new page, which must
    # not take an existing page's name (its placements would all print the new
    # art). A caller that sends no `was` at all saves by name, as before.
    was = wrap_design.page_name(body.get('was')) if 'was' in body else name
    designs = _page_designs(proj)
    if name != was and wrap_design.find_page(designs, name):
        return jsonify(ok=False, error=f'This book already has a page called "{name}". '
                                       'Pick another name.')
    was = was or name
    saved = datetime.now().isoformat(timespec='seconds')
    entry = {'name': name, 'elements': design['elements'], 'saved': saved}
    if wrap_design.is_spread(body.get('design')):
        entry['spread'] = True
    old = wrap_design.find_page(designs, was)
    if old is not None:
        designs[designs.index(old)] = entry
    else:
        designs.append(entry)
    proj['page_designs'] = designs
    renames = {k: v for k, v in (proj.get('page_renames') or {}).items()
               if isinstance(k, str) and isinstance(v, str)}
    renames.pop(name, None)             # that name is a page again
    if old is not None and name != was:
        # remembered, so a History version from before the rename still finds
        # the page when it is restored
        renames = {k: (name if v == was else v) for k, v in renames.items()}
        renames[was] = name
        proj['page_rename_log'] = (_rename_log(proj)
                                   + [{'was': was, 'now': name, 'at': saved}])[-_RENAME_LOG_MAX:]
    if renames:
        proj['page_renames'] = renames
    else:
        proj.pop('page_renames', None)
    _move_taken(proj, was if old is not None and name != was else None, name)
    proj['updated'] = saved
    # renamed: the manuscript places it by its new name too (#75b-2), so the
    # page plan and the build keep it where it was
    # (a Word file or the sample is left as it is: rewriting would replace it)
    moved = None
    if old is not None and name != was and proj.get('manuscript_type') != 'sample' \
            and not proj.get('manuscript_file', '').lower().endswith('.docx'):
        text = _project_manuscript_text(proj, report_import=False)
        if page_plan.readable(text):
            moved = page_plan.rename(text, was, name, key=wrap_design.page_name)
            moved = None if moved == text else moved
    if moved is not None:
        # the manuscript is written first and the book with it: the design
        # committed first and a failed manuscript write left every placement
        # naming a page that was gone (bug hunt 32.4)
        _store_manuscript(pid, proj, moved)
    else:
        save_project_file(pid, proj)
    return jsonify(ok=True, name=name, saved=saved, designs=_page_info(proj)['designs'])


def _move_taken(proj, was, name):
    """A page taken out of the Page Plan is remembered by name (`plan_taken`,
    47.8). Renamed `was` -> `name`, the memory goes with it; `name` new (or
    deleted, `was` None), whatever was remembered under it is another page's,
    and goes: a new page of an old name took its side and description, and
    the renamed one lost them (bug hunt 49.11)."""
    taken = {k: v for k, v in (proj.get('plan_taken') or {}).items()
             if isinstance(k, str) and isinstance(v, str)}
    taken.pop(wrap_design.page_name(name), None)
    if was:
        text = taken.pop(wrap_design.page_name(was), None)
        if text:
            taken[wrap_design.page_name(name)] = page_plan.rename(
                text, was, name, key=wrap_design.page_name)
    if taken:
        proj['plan_taken'] = taken
    else:
        proj.pop('plan_taken', None)


@app.route('/page-designer/<pid>/delete', methods=['POST'])
def page_designer_delete(pid):
    name = wrap_design.page_name((request.get_json(silent=True) or {}).get('name'))
    with _PROJECT_LOCK:                 # read, changed and written as one (see save)
        proj = load_project(pid)
        designs = _page_designs(proj)
        gone = wrap_design.find_page(designs, name)
        if gone is not None:
            designs.remove(gone)
            _move_taken(proj, None, name)       # nothing of it for a page made later
            if designs:
                proj['page_designs'] = designs
            else:
                proj.pop('page_designs', None)
            proj['updated'] = datetime.now().isoformat(timespec='seconds')
            save_project_file(pid, proj)
    return jsonify(ok=True, designs=_page_info(proj)['designs'])


@app.route('/page-designer/<pid>/proof', methods=['POST'])
def page_designer_proof(pid):
    """Build a page design as its own one-page PDF, with bleed; return a picture
    of it, its line breaks and a download link, as the wrap's proof does."""
    proj = load_project(pid)
    body = request.get_json(silent=True) or {}
    trim = _page_trim(proj)
    slug = wrap_design.page_name(body.get('name')) or 'page-design'
    fn = _claim_out(f'{slug}-page-{datetime.now().strftime("%Y%m%d-%H%M%S")}.pdf')
    path = os.path.join(OUT_DIR, fn)
    try:
        lines = wrap_design.build_page_pdf(body.get('design') or {}, trim['w'], trim['h'], path)
    except Exception as exc:
        logging.error('Page design build failed: %s', traceback.format_exc())
        _drop_out(fn)
        return jsonify(ok=False, error=f'The PDF could not be built: {exc}')
    png = ''
    try:
        import fitz
        with fitz.open(path) as doc:
            png = ('data:image/png;base64,'
                   + base64.b64encode(doc[0].get_pixmap(dpi=50).tobytes('png')).decode())
    except Exception:
        logging.exception('Page design preview failed')
    return jsonify(ok=True, lines=lines, png=png, warnings=[], pdf=url_for('download', fn=fn))


@app.route('/page-designer/<pid>/sheet', methods=['POST'])
def page_designer_sheet(pid):
    """A page design as a fillable sheet: the page alone at trim size, no
    bleed, its fillable boxes live form fields (a spread is two pages)."""
    proj = load_project(pid)
    body = request.get_json(silent=True) or {}
    design = _clean_design(body.get('design'))
    if design is None:
        return jsonify(ok=False, error='That design could not be read.')
    if wrap_design.is_spread(body.get('design')):
        design['spread'] = True
    trim = _page_trim(proj)
    slug = wrap_design.page_name(body.get('name')) or 'page-design'
    fn = _claim_out(f'{slug}-sheet-{datetime.now().strftime("%Y%m%d-%H%M%S")}.pdf')
    try:
        wrap_design.build_sheet_pdf(design, trim['w'], trim['h'], os.path.join(OUT_DIR, fn),
                                    title=slug)
    except Exception as exc:
        logging.error('Fillable sheet build failed: %s', traceback.format_exc())
        _drop_out(fn)
        return jsonify(ok=False, error=f'The sheet could not be built: {exc}')
    return jsonify(ok=True, fields=wrap_design.field_count(design),
                   pdf=url_for('download', fn=fn))


# ------------------------------------------------------------ page plan (#75b-2)
# A storyboard of a book's designed pages, in page order. It reads the order
# from the manuscript's `~~~ page` fences and writes it back there (page_plan.py),
# so a build, the EPUB and the editor's page picker see exactly what they saw.
PLAN_THUMBS = '_plan_thumbs'       # under OUT_DIR
PLAN_THUMB_DPI = 36


def _plan_numbered(proj, text=None):
    """Whether the plan can number pages: nothing generated comes before the
    first design (front matter, contents, a dedication or other extra), and
    the style puts no chapter-opening art in (it takes the first page, and
    every design after it moved one on while the plan still said page 1)."""
    try:
        preset = load_preset(proj.get('preset', ''))
        art = engine.chapter_art_src(preset)
    except Exception:
        preset, art = None, ''
    if not (proj.get('front_matter', 'full') == 'none' and not proj.get('include_toc')
            and not matter.present(proj, 'front') and not art):
        return False
    # nor an untitled first chapter's made-up number ("Chapter 1"): it takes
    # the first page, as the art does (bug hunt 47.5)
    if text is not None and preset is not None:
        try:
            ms = manuscript.parse_markdown(text, smartquotes=False)
            return not any(i == 0 for i, _ in engine.generated_heads(ms, preset))
        except Exception:
            return False
    return True


def _plan_total_known(proj):
    """Whether the plan's page total is the book's: back matter (an
    Acknowledgments page, About the Author) is added after the last design."""
    return not matter.present(proj, 'back')


def _plan_data(pid, proj, text=None):
    if text is None:            # only reading: no figures written (bug hunt 32.9)
        text = _project_manuscript_text(proj, report_import=False, save_images=False)
    items = page_plan.split(text)
    designs = _page_designs(proj)
    numbered = _plan_numbered(proj, text)
    slots, pages = page_plan.layout(items, designs, wrap_design.find_page, wrap_design.is_spread)
    if not numbered:
        slots = [{'item': i, 'pages': []} for i in range(len(items))]
        pages = None
    elif not _plan_total_known(proj):
        pages = None                    # the designs' numbers stand; the total doesn't
    placed = set()
    out = []
    for i, it in enumerate(items):
        if it['kind'] == 'page':
            d = wrap_design.find_page(designs, it['src'])
            placed.add(wrap_design.page_name(it['src']))
            out.append({'kind': 'page', 'i': i, 'src': it['src'], 'side': it['side'],
                        'exists': d is not None, 'spread': wrap_design.is_spread(d),
                        'saved': (d or {}).get('saved', ''),
                        'words': wrap_design.page_words(d)[:160] if d else ''})
        else:
            lines = [ln for ln in it['text'].split('\n') if ln.strip()]
            out.append({'kind': 'text', 'i': i, 'lines': len(lines),
                        'preview': ' '.join(' '.join(lines[:3]).split())[:140]})
    unplaced = [{'name': d['name'], 'spread': wrap_design.is_spread(d), 'saved': d.get('saved', '')}
                for d in designs if wrap_design.page_name(d['name']) not in placed]
    problem = page_plan.count_problem(pages) if proj.get('picture_book') else ''
    return {'ok': True, 'rev': _ms_rev(text), 'readable': page_plan.readable(text, items),
            'picture_book': bool(proj.get('picture_book')), 'numbered': numbered,
            'pages': pages, 'problem': problem, 'trim': _page_trim(proj),
            'items': out, 'slots': slots, 'unplaced': unplaced,
            'bleed': bool(proj.get('bleed'))}


@app.route('/project/<pid>/plan', endpoint='page_plan')
def page_plan_view(pid):
    proj = load_project(pid)
    return render_template('page_plan.html', pid=pid, proj=proj,
                           data=_plan_data(pid, proj))


@app.route('/project/<pid>/plan/data')
def page_plan_data(pid):
    return jsonify(_plan_data(pid, load_project(pid)))


def _plan_write(pid, proj, rev, build):
    """Rewrite the manuscript from the plan: `build(items)` returns the new
    pieces, or a refusal string. Refused when the manuscript changed since
    the plan was read, or when the plan can't read it as the book does.

    Checked and written under the manuscript lock, on the book as it is then:
    an editor autosave landing between the revision check and the write was
    otherwise written over (bug hunt 32.1)."""
    with _manuscript_lock(pid) as still_mine:
        return _plan_write_locked(pid, load_project(pid), rev, build, still_mine)


def _plan_write_locked(pid, proj, rev, build, still_mine):
    try:
        current = _project_manuscript_text(proj, report_import=False, strict=True)
    except DamagedFile:
        return jsonify(ok=False, error=_UNREADABLE_DOCX), 409
    if rev != _ms_rev(current):
        return jsonify(ok=False, conflict=True,
                       error='The manuscript changed since this plan was opened '
                             '(in the editor, or another tab). The plan has been '
                             'brought up to date: try that again.',
                       data=_plan_data(pid, proj, current)), 409
    items = page_plan.split(current)
    if not page_plan.readable(current, items):
        return jsonify(ok=False, error='The plan can\'t safely rearrange this manuscript: its '
                                       'page blocks are written in a way it doesn\'t read as the '
                                       'book does. Move them in the manuscript editor instead.')
    new = build(items, proj)
    if isinstance(new, str):
        return jsonify(ok=False, error=new)
    text = page_plan.join(new)
    if text != _norm_newlines(current):
        if not text.strip():
            return jsonify(ok=False, error='That would leave the manuscript empty.')
        if page_plan.outline(text) != page_plan.outline(current):
            return jsonify(ok=False, error='That change would have moved or removed some of the '
                                           'manuscript\'s text, so nothing was changed. Move the '
                                           'page blocks in the manuscript editor instead.')
        if not still_mine():
            # paused past the lock's life: another copy of the app saved meanwhile
            return jsonify(ok=False, conflict=True,
                           error='The manuscript was saved by another copy of the app while '
                                 'the plan was being saved. The plan has been brought up to '
                                 'date: try that again.',
                           data=_plan_data(pid, load_project(pid))), 409
        # the plan as it was is kept: a new book has no History yet, and the
        # first entry already had the change in it (bug hunt 34.12)
        snapshot_manuscript(pid, current, reason='plan', force=True)
        _store_manuscript(pid, proj, text)
    return jsonify(_plan_data(pid, proj, text))


_PLAN_TAKEN_MAX = 50


def _taken_piece(text, design, designs):
    """A page piece taken out of the plan earlier, as it was written, if it
    still reads as one fence placing `design`; else None."""
    if not text:
        return None
    pieces = page_plan.split(text)
    if (len(pieces) != 1 or pieces[0]['kind'] != 'page'
            or wrap_design.find_page(designs, pieces[0]['src']) is not design):
        return None
    return pieces[0]


@app.route('/project/<pid>/plan/save', methods=['POST'])
def page_plan_save(pid):
    """The plan in its new order: [{"text": i} | {"page": i} | {"src": name}],
    `i` the piece's place in the plan as read. Every piece of text has to come
    back once; a page left out is taken off the plan (its design is kept)."""
    proj = load_project(pid)
    body = request.get_json(silent=True) or {}
    order = body.get('order')

    def build(items, proj):
        designs = _page_designs(proj)
        if not isinstance(order, list):
            return 'That plan could not be read.'
        taken = {k: v for k, v in (proj.get('plan_taken') or {}).items()
                 if isinstance(k, str) and isinstance(v, str)}
        new, used, back = [], set(), set()
        for o in order:
            if not isinstance(o, dict):
                return 'That plan could not be read.'
            if 'src' in o:
                d = wrap_design.find_page(designs, o.get('src'))
                if d is None:
                    return f'This book has no page called "{o.get("src")}".'
                key = wrap_design.page_name(d['name'])
                new.append(_taken_piece(taken.get(key), d, designs)
                           or {'kind': 'page', 'src': d['name'],
                               'text': page_plan.fence(d['name'])})
                back.add(key)
                continue
            key = 'text' if 'text' in o else 'page'
            i = o.get(key)
            if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(items) \
                    or items[i]['kind'] != key or i in used:
                return 'That plan could not be read.'
            used.add(i)
            new.append(items[i])
        if any(it['kind'] == 'text' and i not in used for i, it in enumerate(items)):
            return 'The plan left out some of the manuscript\'s text, so nothing was changed.'
        # a page taken out is remembered as it was written (its side, its
        # picture description), so putting it back restores it: the new fence
        # named only the design (bug hunt 47.8)
        for i, it in enumerate(items):
            if it['kind'] == 'page' and i not in used:
                key = wrap_design.page_name(it['src'])
                taken.pop(key, None)
                taken[key] = it['text']
        for key in back:
            taken.pop(key, None)
        taken = dict(list(taken.items())[-_PLAN_TAKEN_MAX:])
        if taken:
            proj['plan_taken'] = taken
        else:
            proj.pop('plan_taken', None)
        return new

    return _plan_write(pid, proj, body.get('rev'), build)


def _next_page_name(designs, stem, taken=()):
    """`stem-n` for the first n no design has and no placement names
    (`taken`): reusing the name of a deleted design whose fence is still in
    the manuscript made that old spot print the new page."""
    taken = {wrap_design.page_name(t) for t in taken}
    n = 1
    while wrap_design.find_page(designs, f'{stem}-{n}') is not None or f'{stem}-{n}' in taken:
        n += 1
    return f'{stem}-{n}'


def _blank_page_design(spread):
    """A new page: a plain white page (or spread) ready for its art."""
    return [{'id': 'page-bg', 'type': 'rect', 'fill': 'sheet' if spread else 'front',
             'color': '#ffffff'}]


@app.route('/project/<pid>/plan/add', methods=['POST'])
def page_plan_add(pid):
    """A new blank page or spread, saved with the book and placed in the plan
    before piece `at` (at the end without one). Returns the plan and its name."""
    proj = load_project(pid)
    body = request.get_json(silent=True) or {}
    spread = body.get('kind') == 'spread'
    at = body.get('at')
    made = {}

    def build(items, proj):
        # the book as it is under the manuscript lock: the design and its
        # placement are saved together, by the one write (bug hunt 32.1)
        designs = _page_designs(proj)
        placed = [it['src'] for it in items if it['kind'] == 'page']
        placed += list((proj.get('page_renames') or {}).keys())
        placed += [e.get('was') for e in _rename_log(proj)]
        name = _next_page_name(designs, 'spread' if spread else 'page', placed)
        pos = at if isinstance(at, int) and not isinstance(at, bool) and 0 <= at <= len(items) \
            else len(items)
        entry = {'name': name, 'elements': _blank_page_design(spread),
                 'saved': datetime.now().isoformat(timespec='seconds')}
        if spread:
            entry['spread'] = True
        proj['page_designs'] = designs + [entry]
        made['name'] = name
        return items[:pos] + [{'kind': 'page', 'src': name, 'text': page_plan.fence(name)}] \
            + items[pos:]

    res = _plan_write(pid, proj, body.get('rev'), build)
    resp = res[0] if isinstance(res, tuple) else res
    data = resp.get_json()
    if made and data.get('ok'):
        name = made['name']
        data['name'] = name
        data['designer'] = url_for('wrap_designer', page=pid, design=name)
        return jsonify(data)
    return res


@app.route('/project/<pid>/plan/thumb/<name>')
def page_plan_thumb(pid, name):
    """A page design's picture for the plan (a spread both pages wide), kept
    until the design or the trim changes."""
    proj = load_project(pid)
    d = wrap_design.find_page(_page_designs(proj), name)
    if d is None:
        abort(404)
    trim = _page_trim(proj)
    key = hashlib.sha1(json.dumps([d.get('elements'), wrap_design.is_spread(d), trim,
                                   wrap_design.asset_stamp(d)],
                                  sort_keys=True, default=str).encode('utf-8')).hexdigest()[:12]
    folder = os.path.join(OUT_DIR, PLAN_THUMBS)
    os.makedirs(folder, exist_ok=True)
    fn = f'{secure_filename(pid) or "book"}-{wrap_design.page_name(name)}-{key}.jpg'
    path = os.path.join(folder, fn)
    if not os.path.exists(path):
        try:
            wrap_design.render_page(d, trim['w'], trim['h'], path, dpi=PLAN_THUMB_DPI)
        except Exception:
            logging.exception('Page plan picture failed')
            abort(404)
    resp = send_from_directory(folder, fn, mimetype='image/jpeg')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


# ---- a new picture book (#75b-2) ----------------------------------------------------
PICTURE_BOOK_STYLE = 'picture-book'


def _pb_font(name):
    """A font for a starter page: Andika as the Picture Book style sets it,
    or the library's first face if it is gone."""
    if wrap_design.font_file(name):
        return name
    ttf = [f for f in list_fonts() if f.lower().endswith('.ttf')]
    return ttf[0] if ttf else name


def _fit_starter(els, gap=0.3, smallest=18):
    """A starter title page's text stacked to fit: the title smaller until it
    clears what is under it, then whatever is under it moved down past it. At
    a fixed 40 pt a long title ran through the byline and off the page
    (bug hunt 47.4); one still too long is left for the build to warn of."""
    def tall(el):
        try:
            lines = wrap_design.break_lines(el)
        except Exception:
            return 0.0
        return len(lines) * el['size'] * el['leading'] / 72.0

    texts = [e for e in els if e.get('type') == 'text']
    if len(texts) < 2:
        return els
    title, below = texts[0], texts[1]
    room = below['y'] - gap - title['y']
    while tall(title) > room and title['size'] > smallest:
        title['size'] = max(smallest, title['size'] - 2)
    bottom = title['y'] + tall(title)
    for el in texts[1:]:
        if el['y'] < bottom + gap:
            el['y'] = round(bottom + gap, 3)
        bottom = el['y'] + tall(el)
    return els


def picture_book_starters(title, subtitle, author, year, publisher, trim_w):
    """The title, copyright and dedication pages of a new picture book, as
    page designs, with the book's details in them."""
    s = wrap_design.PAGE_SAFE + 0.25
    w = round(trim_w - 2 * s, 3)
    reg, bold, ital = (_pb_font('Andika-Regular.ttf'), _pb_font('Andika-Bold.ttf'),
                       _pb_font('Andika-Italic.ttf'))
    ink = '#2a2622'

    def text(id_, y, words, font, size, leading=1.25, align='center', color=ink):
        return {'id': id_, 'type': 'text', 'anchor': 'front', 'x': s, 'y': y, 'w': w,
                'text': words, 'font': font, 'size': size, 'leading': leading,
                'color': color, 'align': align, 'tracking': 0}

    bg = {'id': 'page-bg', 'type': 'rect', 'fill': 'front', 'color': '#ffffff'}
    title_els = [bg, text('title', 1.6, title or 'Title', bold, 40, 1.1)]
    if subtitle:
        title_els.append(text('subtitle', 3.1, subtitle, reg, 20))
    title_els.append(text('author', 4.4, f'by {author}' if author else 'by Author', reg, 20))
    if publisher:
        title_els.append(text('publisher', 6.6, publisher, reg, 12))
    _fit_starter(title_els)
    who = author or 'Author'
    lines = [f'Text copyright © {year} {who}',
             f'Illustrations copyright © {year} {who}',
             '',
             'All rights reserved. No part of this book may be reproduced in any form '
             'without written permission from the publisher, except for brief quotations '
             'in a review.',
             '',
             'ISBN: (add yours)']
    if publisher:
        lines += ['', publisher]
    copyright_els = [bg, text('copyright', 4.4, '\n'.join(lines), reg, 10, 1.35, 'left')]
    dedication_els = [bg, text('dedication', 2.6, 'For …', ital, 20, 1.4)]
    return [{'name': 'title-page', 'elements': title_els},
            {'name': 'copyright', 'elements': copyright_els},
            {'name': 'dedication', 'elements': dedication_els}]


@app.route('/project/new-picture-book', methods=['POST'])
def project_new_picture_book():
    """A new book set up as a picture book: the Picture Book style, bleed, no
    generated front matter, a colour paper, and starter title, copyright and
    dedication pages in its plan."""
    title = request.form.get('title', '').strip() or request.form.get('name', '').strip() \
        or 'Untitled picture book'
    author = request.form.get('author', '').strip()
    pid = unique_project_id(_slug_or_blank(title) or 'picture-book')
    presets = list_presets()
    ids = [p['id'] for p in presets]
    style = PICTURE_BOOK_STYLE if PICTURE_BOOK_STYLE in ids else (ids[0] if ids else '')
    try:
        trim_w = load_preset(style)['trim']['w']
    except Exception:
        trim_w = 8.5
    now = datetime.now().isoformat(timespec='seconds')
    year = str(datetime.now().year)
    starters = picture_book_starters(title, '', author, year, '', trim_w)
    for d in starters:
        d['saved'] = now
    ms_file = pid + '.md'
    text = page_plan.join([{'text': page_plan.fence(d['name'])} for d in starters])
    with open(os.path.join(PROJECT_MS_DIR, ms_file), 'w', encoding='utf-8', newline='') as f:
        f.write(text)
    data = {
        'name': title, 'preset': style,
        'title': title, 'subtitle': '', 'author': author, 'year': year, 'publisher': '',
        'front_matter': 'none', 'right_hand_starts': False,
        'cover_overlay': False, 'cover_color': 'light',
        'format': 'pdf', 'include_toc': False, 'smartquotes': True,
        'bleed': True, 'press': True, 'picture_book': True,
        'print_paper': 'color',
        'page_designs': starters,
        **matter.blank(),
        'manuscript_file': ms_file, 'manuscript_type': 'markdown',
        'cover_file': '', 'last_pdf': '', 'last_epub': '',
        'created': now, 'updated': now,
    }
    save_project_file(pid, data)
    return redirect(url_for('page_plan', pid=pid))


@app.route('/cover/wrap', methods=['POST'])
def cover_wrap():
    try:
        back = _save_back_image(request.files.get('wrap_back_image'))
    except _BadBackImage as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 400
    fd, tmp = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        _wrap_from_form(request.form, tmp, back_image=back)
        with open(tmp, 'rb') as f:
            data = f.read()
    finally:
        for p in (tmp, back):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    kind = {'hardcover': '-case-wrap', 'jacket': '-jacket'}.get(
        request.form.get('wrap_binding'), '-wrap')
    name = (_slug_or_blank(request.form.get('name')) or 'cover') + kind + '.pdf'
    return Response(data, mimetype='application/pdf',
                    headers={'Content-Disposition': f'attachment; filename="{name}"'})


@app.route('/cover/wrap/preview', methods=['POST'])
def cover_wrap_preview():
    try:
        import fitz
    except ImportError:
        return jsonify({'ok': False,
                        'error': 'pymupdf not installed - run: pip install pymupdf'})
    try:
        back = _save_back_image(request.files.get('wrap_back_image'))
    except _BadBackImage as exc:
        return jsonify({'ok': False, 'error': str(exc)})
    fd, tmp = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        res, dims = _wrap_from_form(request.form, tmp, back_image=back)
        doc = fitz.open(tmp)
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.1, 1.1), alpha=False)
        b64 = base64.b64encode(pix.tobytes('png')).decode()
        doc.close()
        spine_txt = 'spine text on' if res.get('spine_text') else 'spine text off (spine too narrow for type)'
        if res['binding'] == 'hardcover':
            kind = 'case laminate · %g" wrap · %g" hinge' % (res['wrap'], res['hinge'])
        elif res['binding'] == 'jacket':
            kind = ('dust jacket · %g" flaps · %g" panels'
                    % (res['flap'], res['panel_w']))
        else:
            kind = 'paperback'
        info = (f"{dims['trim_w']:g}×{dims['trim_h']:g}\" {kind} · spine {res['spine_w']:g}\" · "
                f"full {res['wrap_w']:g}×{res['wrap_h']:g}\" · {spine_txt}")
        warnings = list(dims.get('warnings', [])) + _wrap_warnings(res)
        return jsonify({'ok': True, 'image': f'data:image/png;base64,{b64}', 'info': info,
                        'warnings': warnings})
    except Exception as exc:
        logging.error('wrap preview failed: %s', traceback.format_exc())
        return jsonify({'ok': False, 'error': str(exc)})
    finally:
        for p in (tmp, back):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


# ------------------------------------------------------------- font manager
# ------------------------------------------------------------ cover specs
# For writers designing their own wrap elsewhere: the dimensions for a style's
# trim, computed by the same `wrap_geometry` a designed wrap is built from.
COVER_SPEC_PAGES = (100, 200, 300, 400, 500)
COVER_DPI = 300
_BINDINGS = ('paperback', 'hardcover', 'jacket')


def _cover_spec(preset, args):
    """Wrap geometry for a style's trim, from query args that may be missing or junk."""
    try:
        pages = min(max(int(args.get('pages', 200)), 1), 2000)
    except (TypeError, ValueError):
        pages = 200
    retailer = args.get('retailer', 'kdp')
    retailer = retailer if retailer in WRAP_RETAILERS else 'kdp'
    binding = args.get('binding', 'paperback')
    binding = binding if binding in _BINDINGS else 'paperback'
    paper = args.get('paper', 'white')
    paper = paper if paper in _PAPER else 'white'
    dims = _wrap_dims({'wrap_retailer': retailer, 'wrap_binding': binding,
                       'wrap_paper': paper, 'wrap_trim_w': preset['trim']['w'],
                       'wrap_trim_h': preset['trim']['h']}, pages)
    return {'pages': pages, 'retailer': retailer, 'binding': binding, 'paper': paper,
            'dims': dims, 'geo': engine.wrap_geometry(dims)}


def _wrap_guide_lines(g):
    """Where to put guides in a design app: (label, inches from the left or bottom)."""
    xs = []
    if g['wrap']:
        xs.append(('Turn-in ends', g['wrap']))
    xs.append(('Left trim', g['edge']))
    if g['flap']:
        xs.append(('Fold: back flap | back cover', g['back_x']))
    if g['hinge']:
        xs += [('Back cover edge (hinge starts)', g['back_x'] + g['panel_w']),
               ('Spine starts', g['spine_x']),
               ('Spine ends', g['spine_x'] + g['spine_w']),
               ('Front cover edge (hinge ends)', g['front_x'])]
    else:
        xs += [('Fold: back cover | spine', g['spine_x']),
               ('Fold: spine | front cover', g['front_x'])]
    if g['flap']:
        xs.append(('Fold: front cover | front flap', g['front_x'] + g['panel_w']))
    xs.append(('Right trim', g['wrap_w'] - g['edge']))
    if g['wrap']:
        xs.append(('Turn-in ends', g['wrap_w'] - g['wrap']))
    ys = [('Bottom trim', g['edge']), ('Top trim', g['edge'] + g['panel_h'])]
    if g['wrap']:
        ys = [('Turn-in ends', g['wrap'])] + ys + [('Turn-in ends', g['wrap_h'] - g['wrap'])]
    return {'x': xs, 'y': ys}


@app.route('/style/<pid>/cover-specs')
def style_cover_specs(pid):
    preset = load_preset(pid)
    spec = _cover_spec(preset, request.args)
    rows = []
    for n in COVER_SPEC_PAGES:
        rg = _cover_spec(preset, {**request.args.to_dict(), 'pages': n})['geo']
        rows.append({'pages': n, 'spine_w': rg['spine_w'], 'wrap_w': rg['wrap_w'],
                     'wrap_h': rg['wrap_h'], 'spine_text': rg['spine_text']})
    g = spec['geo']
    return render_template('cover_specs.html', pid=pid, preset=preset, spec=spec, g=g,
                           px=engine.wrap_pixels(g, COVER_DPI), dpi=COVER_DPI, rows=rows,
                           guides=_wrap_guide_lines(g),
                           rc=WRAP_RETAILERS[spec['retailer']], retailers=WRAP_RETAILERS,
                           papers=_PAPER, safe=engine.WRAP_SAFE,
                           spine_safe=engine.WRAP_SPINE_SAFE, barcode=engine.BARCODE)


@app.route('/style/<pid>/cover-specs/template.pdf')
def style_cover_specs_template(pid):
    preset = load_preset(pid)
    spec = _cover_spec(preset, request.args)
    name = preset.get('name') or pid
    caption = (f'{name} - {preset["trim"]["w"]:g}" x {preset["trim"]["h"]:g}" - '
               f'{spec["pages"]} pages, {_PAPER[spec["paper"]]["label"]} - '
               f'{WRAP_RETAILERS[spec["retailer"]]["label"]}')
    fd, tmp = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        engine.build_wrap_guide(spec['dims'], tmp, caption=caption)
        with open(tmp, 'rb') as f:
            data = f.read()
    finally:
        os.remove(tmp)
    # every setting that changes the sheet's size is in the name, so templates
    # for white and cream paper (or two printers) don't share a file name
    fn = (f'{_slug_or_blank(name) or "cover"}-{spec["retailer"]}-{spec["binding"]}-'
          f'{spec["pages"]}pp-{spec["paper"].replace("_", "-")}-cover-template.pdf')
    return Response(data, mimetype='application/pdf',
                    headers={'Content-Disposition': f'attachment; filename="{fn}"'})


def _library_store(up, fn, folder, check):
    """Put an upload into a library folder; (stored name, note) or (None, reason).

    Checked before it goes in: an upload used to be saved over the file of the
    same name first and checked after, so a broken one deleted the good one.
    And never over a different file: books, styles and covers name library
    files, so a second "map.png" that isn't the first is stored as "map-2.png"
    (and said so). The same file again is the one already there.
    """
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(fn)
    # staged in a folder of its own (same drive, so the move is one step): a
    # staging file in the library ended in .ttf/.png, and a picker opened
    # meanwhile listed it, gone again once the upload was in (bug hunt 34.14)
    staging = os.path.join(folder, '.upload')
    for attempt in range(3):
        os.makedirs(staging, exist_ok=True)
        try:
            fd, tmp = tempfile.mkstemp(dir=staging, suffix=ext)
            break
        except FileNotFoundError:   # emptied and removed by another upload just then
            if attempt == 2:
                raise
    os.close(fd)
    try:
        up.save(tmp)
        problem = check(tmp)
        if problem:
            return None, f'{up.filename} ({problem})'
        with open(tmp, 'rb') as f:
            data = f.read()
        n = 1
        while True:
            cand = fn if n == 1 else f'{stem}-{n}{ext}'
            path = os.path.join(folder, cand)
            if os.path.exists(path):
                try:
                    with open(path, 'rb') as f:
                        same = f.read() == data
                except OSError:
                    same = False
                if same:
                    return cand, 'already in the library'
            else:
                try:
                    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                except FileExistsError:
                    continue
                try:
                    os.replace(tmp, path)
                except BaseException:
                    # the empty file holding the name is no picture or font
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                    raise
                return cand, ('' if n == 1 else
                              f'a different {fn} is already in the library, so this one is {cand}')
            n += 1
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
        try:
            os.rmdir(staging)       # only when empty: another upload may be in it
        except OSError:
            pass


def _flash_stored(saved, skipped, what):
    if saved:
        flash('Added ' + ', '.join(f'{n} ({note})' if note else n for n, note in saved) + '.')
    if skipped:
        flash('Skipped ' + '; '.join(skipped) + '.')
    if not saved and not skipped:
        flash(f'Choose one or more {what} to upload.')


def _in_library(name, names):
    """`name` if it is one of the library's own files, else None. Matched as
    listed, not through secure_filename, so a file put in the folder by hand as
    "My Map.png" can still be shown and removed."""
    return name if name in names else None


def _named(path_or_name, fn):
    # trimmed as the renderer trims it: `src=" map.png "` prints map.png
    # and must count as using it (bug hunt 35.2)
    return os.path.basename(str(path_or_name or '').strip()).lower() == fn.lower()


def _with_damaged(items, kind):
    """The readable records plus what can be salvaged of the damaged ones of
    that kind: Repair keeps their settings, so a library file one of them names
    is still in use."""
    out = list(items)
    for d in damaged_files(kind):
        try:
            data = salvage_json(os.path.join(_damage_dir(kind), d['id'] + '.json'))
        except Exception:
            data = {}
        if isinstance(data, dict) and data:
            out.append({'id': d['id'], 'data': data})
    return out


def _font_uses(fn):
    """Where a library font is named: styles, cover templates, books' wrap
    designs and their designed interior pages and spreads (damaged ones too)."""
    uses = []
    for it in _with_damaged(list_presets(), 'style'):
        files = it['data'].get('font_files')
        if isinstance(files, dict) and any(_named(v, fn) for v in files.values()):
            uses.append(f'the style “{it["data"].get("name") or it["id"]}”')
    for it in _with_damaged(list_cover_templates(), 'cover'):
        fonts = it['data'].get('fonts')
        if isinstance(fonts, dict) and any(_named(v, fn) for v in fonts.values()):
            uses.append(f'the cover template “{it["data"].get("name") or it["id"]}”')
    for it in _with_damaged(list_projects(), 'book'):
        design = it['data'].get('wrap_design') or {}
        els = design.get('elements') if isinstance(design, dict) else None
        if isinstance(els, list) and any(isinstance(e, dict) and _named(e.get('font'), fn)
                                         for e in els):
            name = it['data'].get('name') or it['data'].get('title') or it['id']
            uses.append(f'the wrap design of “{name}”')
        pages = it['data'].get('page_designs')
        for page in pages if isinstance(pages, list) else []:
            els = page.get('elements') if isinstance(page, dict) else None
            if isinstance(els, list) and any(isinstance(e, dict) and _named(e.get('font'), fn)
                                             for e in els):
                name = it['data'].get('name') or it['data'].get('title') or it['id']
                uses.append(f'the page “{page.get("name") or "page"}” of “{name}”')
    return uses


def _places_figure(text, fn):
    for line in (text or '').splitlines():
        m = manuscript.DOCBLOCK_RE.match(line)
        if m:
            kind, attrs = manuscript._parse_block_header(m.group(1))
            if kind == 'figure' and _named(attrs.get('src'), fn):
                return True
    return False


def _figure_uses(fn):
    """Where a figure is named: books' `~~~ figure` blocks - the History
    versions a restore would bring back too - and styles' chapter art
    (damaged books and styles included: Repair keeps what they name)."""
    uses = []
    for it in _with_damaged(list_presets(), 'style'):
        if _named(engine.chapter_art_src(it['data']), fn):
            uses.append(f'the style “{it["data"].get("name") or it["id"]}” (chapter art)')
        if _named(engine.scene_image_src(it['data']), fn):
            uses.append(f'the style “{it["data"].get("name") or it["id"]}” (scene breaks)')
        if _named(engine.page_background_src(it['data']), fn):
            uses.append(f'the style “{it["data"].get("name") or it["id"]}” (page background)')
    for it in _with_damaged(list_projects(), 'book'):
        name = it['data'].get('name') or it['data'].get('title') or it['id']
        try:
            text = _project_manuscript_text(it['data'], report_import=False)
        except Exception:
            text = ''
        if _places_figure(text, fn):
            uses.append(f'the book “{name}”')
            continue
        for snap in list_snapshots(it['id']):
            if _places_figure(read_snapshot(it['id'], snap['stamp']), fn):
                uses.append(f'an older version of “{name}” kept in its History')
                break
    return uses


@app.route('/fonts')
def fonts_page(confirm=None):
    items = [{'name': f, 'builtin': f in BUILTIN_FONTS} for f in list_fonts()]
    return render_template('fonts.html', fonts=items, confirm=confirm)


def _font_problem(path):
    if _is_embeddable_font(path):
        return None
    return 'not an embeddable font — OTF/CFF outlines aren’t supported'


@app.route('/fonts/upload', methods=['POST'])
def fonts_upload():
    saved, skipped = [], []
    for up in request.files.getlist('fonts'):
        if not up or not up.filename:
            continue
        fn = _safe_upload_name(up.filename, 'font')
        if not fn.lower().endswith(FONT_EXTS):
            skipped.append(f'{up.filename} (not a .ttf/.otf)')
            continue
        name, note = _library_store(up, fn, FONT_DIR, _font_problem)
        if name:
            saved.append((name, note))
        else:
            skipped.append(note)
    _flash_stored(saved, skipped, '.ttf or .otf files')
    return redirect(url_for('fonts_page'))


@app.route('/fonts/delete/<path:name>', methods=['POST'])
def fonts_delete(name):
    fn = _in_library(name, list_fonts())
    if not fn:
        flash('That font isn’t in the library.')
        return redirect(url_for('fonts_page'))
    if fn in BUILTIN_FONTS:
        flash('That font ships with the app and can’t be deleted.')
        return redirect(url_for('fonts_page'))
    uses = _font_uses(fn)
    if uses and request.form.get('confirm') != '1':
        return fonts_page(confirm={'name': fn, 'uses': uses})
    try:
        os.remove(os.path.join(FONT_DIR, fn))
    except OSError as exc:
        flash(f'{fn} could not be removed: {exc}')
        return redirect(url_for('fonts_page'))
    flash(f'Removed {fn}.' + (' ' + 'What used it now falls back: styles to Times, covers '
                              'to the book’s own faces, and wrap-design text set in it is '
                              'left off the cover until you pick another font.'
                              if uses else ''))
    return redirect(url_for('fonts_page'))


def _flash_import(rep):
    """Tell the user what came out of a Word file — and what didn't.

    Silently dropping half a manuscript is the worst failure mode an importer
    has, so both halves of the summary are surfaced.
    """
    got, lost = manuscript.import_summary(rep)
    if got:
        flash(f'Imported from Word: {got}.')
    if lost:
        flash(f'Note: {lost}.')


FIGURE_EXTS = ('.jpg', '.jpeg', '.png', '.gif')


def list_figures():
    """Illustrations available to `~~~ figure src="…"`, newest first."""
    try:
        names = [f for f in os.listdir(FIGURE_DIR)
                 if f.lower().endswith(FIGURE_EXTS)]
    except OSError:
        return []
    names.sort(key=lambda f: os.path.getmtime(os.path.join(FIGURE_DIR, f)),
               reverse=True)
    return names


def _figure_problem(path):
    """Why a file can't be a figure, or None. It must actually be an image."""
    try:
        fmt = engine.decode_image(path)      # not verify(): a cut-short JPEG passed it (35.8)
    except Exception as exc:
        if type(exc).__name__ == 'DecompressionBombError':
            return 'too many pixels to print - save it smaller, at 300 dpi for its printed size'
        return 'not a readable image'
    # the name must tell the truth: an ebook declares a picture's type from
    # its extension, and a BMP renamed .png went into the EPUB as a PNG
    want = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.gif': 'GIF'}.get(
        os.path.splitext(path)[1].lower())
    if want and fmt and fmt != want:
        return (f'a {fmt} picture named {os.path.splitext(path)[1].lower()} - '
                'save it as PNG or JPEG and upload it again')
    return None


def _save_figure(up):
    """Validate and store one uploaded illustration. Returns (filename, note)
    or (None, error)."""
    fn = _safe_upload_name(up.filename, 'figure')
    if not fn.lower().endswith(FIGURE_EXTS):
        return None, f'{up.filename} (not a .jpg/.png/.gif)'
    return _library_store(up, fn, FIGURE_DIR, _figure_problem)


@app.route('/figures')
def figures(confirm=None):
    items = []
    for f in list_figures():
        path = os.path.join(FIGURE_DIR, f)
        w = h = 0
        try:
            from PIL import Image
            with Image.open(path) as im:
                w, h = im.size
        except Exception:
            pass
        items.append({'name': f, 'w': w, 'h': h,
                      'kb': os.path.getsize(path) / 1024.0})
    return render_template('figures.html', figures=items, confirm=confirm)


@app.route('/figures/upload', methods=['POST'])
def figures_upload():
    saved, skipped = [], []
    for up in request.files.getlist('figures'):
        if not up or not up.filename:
            continue
        fn, note = _save_figure(up)
        if fn:
            saved.append((fn, note))
        else:
            skipped.append(note)
    # XHR (the manuscript editor's Figure button) wants the filename back -
    # the name it was stored under, which is what the book has to name
    if request.headers.get('X-Requested-With') == 'fetch':
        return jsonify({'ok': bool(saved), 'saved': [n for n, _ in saved],
                        'notes': [n for _, n in saved], 'skipped': skipped})
    _flash_stored(saved, skipped, 'images')
    return redirect(url_for('figures'))


@app.route('/figures/delete/<path:name>', methods=['POST'])
def figures_delete(name):
    fn = _in_library(name, list_figures())
    if not fn:
        flash('That image isn’t in the library.')
        return redirect(url_for('figures'))
    uses = _figure_uses(fn)
    if uses and request.form.get('confirm') != '1':
        return figures(confirm={'name': fn, 'uses': uses})
    try:
        os.remove(os.path.join(FIGURE_DIR, fn))
    except OSError as exc:
        flash(f'{fn} could not be removed: {exc}')
        return redirect(url_for('figures'))
    flash(f'Removed {fn}.' + (' Where it was used, the book now prints a "missing image" '
                              'box, and its checks say so.' if uses else ''))
    return redirect(url_for('figures'))


@app.route('/figures/file/<path:name>')
def figure_file(name):
    """Serve an illustration, for the manager page and the editor's rich view."""
    fn = _in_library(name, list_figures()) or secure_filename(name)
    return send_from_directory(FIGURE_DIR, fn)


class _PreviewError(Exception):
    """A message meant for the user, not a stack trace."""


def _form_lang(form):
    """The compose form's language tag. A typo is a _PreviewError naming it:
    taken quietly as `en`, a French book went out with English metadata and
    nothing said so (bug hunt 43.12)."""
    lang = epub.book_lang(form)
    typed = (form.get('language') or '').strip()
    if typed and lang != typed.replace('_', '-'):
        raise _PreviewError(f'“{typed}” isn\'t a language tag (like en, fr or pt-BR): '
                            f'correct it, or leave it empty for English.')
    return lang


# The most an uploaded manuscript may be. A million-word novel is about 6 MB
# of text; a Word file carries its pictures too. Read whole, anything larger
# could take the app's memory with it (Flask's form cap leaves files alone).
MANUSCRIPT_MAX_BYTES = {'.docx': 512 * 1024 * 1024}
MANUSCRIPT_TEXT_MAX_BYTES = 64 * 1024 * 1024


def _read_manuscript_upload(up, ext):
    """An uploaded manuscript's bytes, or None when it is over the limit -
    read no further than the limit, so a huge file is never held whole."""
    cap = MANUSCRIPT_MAX_BYTES.get(ext, MANUSCRIPT_TEXT_MAX_BYTES)
    data = up.read(cap + 1)
    return None if len(data) > cap else data


def _too_big_words(ext):
    cap = MANUSCRIPT_MAX_BYTES.get(ext, MANUSCRIPT_TEXT_MAX_BYTES)
    return f'is larger than {cap // (1024 * 1024)} MB'


def _manuscript_upload(up, folder):
    """Store an uploaded manuscript in `folder` under a name of its own and read
    it. Returns (path, text); raises _PreviewError with what to do instead.

    The name is unique: Set a book stored uploads under their own names, so a
    second "book.docx" replaced the first while its result page was still open,
    and saving that result as a project took the wrong manuscript. A text file
    is stored as UTF-8 (see `_decode_text`), so the project gets clean text.
    """
    ext = _upload_ext(up)
    if ext not in MANUSCRIPT_EXTS:
        raise _PreviewError(f'“{up.filename}” isn\'t a manuscript - use a .docx, '
                            '.md or .txt file.')
    data = _read_manuscript_upload(up, ext)
    if data is None:
        raise _PreviewError(f'“{up.filename}” {_too_big_words(ext)} - too big to read as a manuscript.')
    if ext != '.docx':
        text = _norm_newlines(_decode_text(data))
        if not text.strip():
            raise _PreviewError(f'“{up.filename}” is empty.')
        data = text.encode('utf-8')
    os.makedirs(folder, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=folder, prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'),
                                suffix='-' + _safe_upload_name(up.filename, 'manuscript'))
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    if ext != '.docx':
        return path, text
    rep, why = {}, ''
    try:
        # pictures named for the file as uploaded, not this temporary copy: a
        # second preview of the same file reuses them instead of adding more
        text = manuscript.import_docx(path, report=rep, stem=os.path.splitext(
            _safe_upload_name(up.filename, 'manuscript'))[0])
        if not _wordcount(text):           # an empty heading imports as a bare "#"
            why = f'“{up.filename}” has no text in it.'
    except ModuleNotFoundError:
        why = 'python-docx is not installed. Run: pip install python-docx'
    except Exception as exc:
        logging.error('docx import failed: %s', traceback.format_exc())
        why = f'“{up.filename}” couldn\'t be read as a Word document ({exc}).'
    if why:
        os.remove(path)
        raise _PreviewError(why)
    if folder == UPLOAD_DIR:          # Set a book reports the import; previews don't
        _flash_import(rep)
    return path, text


def _cover_upload(cov, folder):
    """Store uploaded cover art in `folder`; raises _PreviewError unless it is a
    real .jpg or .png (anything else failed later, as a build error)."""
    data = _read_image_upload(cov)
    if data is None:
        raise _PreviewError(f'The cover “{cov.filename}” {_IMAGE_TOO_BIG}.')
    if _upload_ext(cov) not in IMAGE_EXTS or not _is_image(data, _upload_ext(cov)):
        raise _PreviewError(f'The cover “{cov.filename}” isn\'t a .jpg or .png picture.')
    os.makedirs(folder, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=folder, prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'),
                                suffix='-' + _safe_upload_name(cov.filename, 'cover'))
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    return path


def _under_folder(path, folder):
    """Does `path` name a place inside `folder` (whether or not a file is there)?"""
    try:
        real, top = os.path.realpath(path), os.path.realpath(folder)
        return os.path.commonpath([real, top]) == top and real != top
    except (ValueError, OSError):
        return False


def _in_folder(path, folder):
    """Is `path` a file inside `folder`? (Save as project is handed paths by the
    page, and copied whatever file it was given.)"""
    try:
        real, top = os.path.realpath(path), os.path.realpath(folder)
        return os.path.commonpath([real, top]) == top and os.path.isfile(real)
    except (ValueError, OSError):
        return False


@app.route('/generate', methods=['GET', 'POST'])
def generate():
    presets = list_presets()
    if request.method == 'GET':
        return render_template('generate.html', presets=presets, form={})

    form = request.form
    pid = form.get('preset')
    if not pid:
        flash('Pick a style first.')
        return render_template('generate.html', presets=presets, form=form)
    preset = load_preset(pid)
    fmt = form.get('format', 'pdf')

    # manuscript source: uploaded file, pasted text, or the bundled sample
    raw = None
    ms_path = ''   # stable file path — stored with project on save
    ms_type = 'file'

    up = request.files.get('manuscript')
    cov = request.files.get('cover')
    cover_mode = form.get('cover_mode', 'none')
    cover_path = ''

    def rejected():
        # the form again, without the copies this attempt staged in uploads/:
        # each corrected retry left another manuscript (and cover) behind
        for staged in (ms_path, cover_path):
            if staged and os.path.dirname(os.path.abspath(staged)) == os.path.abspath(UPLOAD_DIR):
                try:
                    os.remove(staged)
                except OSError:
                    pass
        return render_template('generate.html', presets=presets, form=form)
    try:
        _form_lang(form)
        if up and up.filename:
            ms_path, raw = _manuscript_upload(up, UPLOAD_DIR)
            ms_type = 'file'
        # only the art this book uses: a file left in the picker after
        # switching to a designed cover is not a reason to refuse the book
        if cover_mode == 'image' and cov and cov.filename:
            cover_path = _cover_upload(cov, UPLOAD_DIR)
    except _PreviewError as exc:
        flash(str(exc))
        return rejected()
    if raw is not None:
        pass
    elif form.get('pasted', '').strip():
        # a paste, as in the manuscript editor: Homebrewery stat blocks pasted
        # with no fence get one
        raw = statblock.wrap_unfenced(_norm_newlines(form['pasted']))
        stamp_p = datetime.now().strftime('%Y%m%d-%H%M%S')
        ms_path = os.path.join(UPLOAD_DIR, _claim_out(f'pasted-{stamp_p}.txt', UPLOAD_DIR))
        with open(ms_path, 'w', encoding='utf-8', newline='') as pf:
            pf.write(raw)
        ms_type = 'pasted'
    elif form.get('use_sample'):
        raw = open(SAMPLE, encoding='utf-8').read()
        ms_type = 'sample'

    if not raw:
        flash('Add a manuscript: upload a file, paste text, or use the sample.')
        return rejected()

    cover_template = form.get('cover_template', '') or 'ashforge-house'
    cover_template_data = load_cover_template(cover_template) if cover_mode == 'designed' else None

    meta = {
        'title': form.get('title', '').strip(),
        'subtitle': form.get('subtitle', '').strip(),
        'author': form.get('author', '').strip(),
        'year': form.get('year', '').strip() or str(datetime.now().year),
        'publisher': form.get('publisher', '').strip(),
        'language': epub.book_lang(form),
        'front_matter': form.get('front_matter', 'full'),
        'right_hand_starts': 'right_hand_starts' in form,
        'cover_image': cover_path,
        'cover_mode': cover_mode,
        'cover_template': cover_template,
        'cover_template_data': cover_template_data,
        'cover_collection': form.get('cover_collection', '').strip(),
        'cover_kicker': form.get('cover_kicker', '').strip(),
        'cover_accent': form.get('cover_accent', '').strip(),
        'cover_epigraph': form.get('cover_epigraph', '').strip(),
        'cover_studio': form.get('cover_studio', '').strip(),
        'cover_overlay': 'cover_overlay' in form,
        'cover_color': form.get('cover_color', 'light'),
        'include_toc':    'include_toc' in form,
        'smartquotes':    'smartquotes' in form,
        'press':          'press' in form,
        'screen_pdf':     'screen_pdf' in form,
        'bleed':          'bleed' in form,
        **{k: k in form for k in ON_FLAGS},
        **{k: form.get(k, '').strip() for k in matter.KEYS},
    }
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    base  = _slug_or_blank(meta['title']) or 'book'

    ms = manuscript.parse_markdown(raw, smartquotes=meta['smartquotes'])

    out_name  = ''
    epub_name = ''
    epub_cover_over = False
    screen_name = ''

    build_result = None
    page_count   = 0
    if fmt in ('pdf', 'both'):
        out_name = _claim_out(f'{base}-{stamp}.pdf')
        try:
            build_result = engine.build_pdf(ms, preset, os.path.join(OUT_DIR, out_name),
                                            meta, press=meta['press'])
            page_count   = build_result['page_count']
            if meta['press'] and build_result.get('press_error'):
                flash('This book has colour in it, so it was built the normal way: '
                      + build_result['press_error'])
        except Exception as exc:
            logging.error('PDF build failed: %s', traceback.format_exc())
            _drop_out(out_name)
            flash(f'PDF build failed: {exc}')
            return rejected()
        screen_name, warns = _screen_build(ms, preset, meta, base, stamp, build_result)
        for warn in warns:
            flash(warn)
    elif meta.get('screen_pdf'):
        # an ebook-only book that also asks for the colour screen PDF gets it:
        # it was only ever built beside a print PDF, so the box did nothing
        screen_name, warns = _screen_build(ms, preset, meta, base, stamp)
        for warn in warns:
            flash(warn)

    if fmt in ('epub', 'both'):
        try:
            epub_name = _claim_out(f'{base}-{stamp}.epub')
            with _epub_cover(preset, meta) as emeta:
                epub.build_epub(ms, preset, os.path.join(OUT_DIR, epub_name),
                                _with_print_pages(emeta, build_result))
                epub_cover_over = bool(emeta.get('cover_overflow'))
        except Exception as exc:
            logging.error('EPUB build failed: %s', traceback.format_exc())
            flash(f'EPUB build failed: {exc}')
            _drop_out(epub_name)
            epub_name = ''
    if not (out_name or epub_name or screen_name):
        # nothing came out: the form again, with the failure above it, rather
        # than "Off the press" with no download
        return rejected()

    # the pages a printer binds: a proof's cover page is not one of them
    bound     = (build_result or {}).get('interior_pages') or page_count
    spec      = print_spec(bound, preset) if page_count else None
    preflight = _preflight(build_result, preset, bound) if build_result else None
    press     = _press_report(out_name, build_result)
    chapters  = len(ms['chapters'])
    return render_template('result.html', out_name=out_name, epub_name=epub_name,
                           screen_name=screen_name,
                           meta=meta, preset=preset, preset_id=pid,
                           chapters=chapters, ms_path=ms_path, ms_type=ms_type,
                           cover_path=cover_path, from_project=None, fmt=fmt,
                           spec=spec, preflight=preflight, press=press,
                           epub_preflight=_epub_preflight(
                               epub_name, ms, dict(meta, cover_overflow=epub_cover_over),
                               preset))


# ----------------------------------------------------------------- preview
@app.route('/preview', methods=['POST'])
def preview():
    try:
        import fitz
    except ImportError:
        return jsonify({'ok': False,
                        'error': 'pymupdf not installed — run: pip install pymupdf'})
    try:
        preset = parse_preset_form(request.form)
        ms     = manuscript.parse_markdown(PREVIEW_SAMPLE, smartquotes=True)
        meta   = {
            'title': 'Preview', 'subtitle': '', 'author': 'Author Name',
            'year': '2026', 'publisher': '',
            'front_matter': 'none', 'right_hand_starts': False,
            'cover_image': '', 'cover_overlay': False, 'cover_color': 'light',
            'smartquotes': True,
            **matter.blank(),
        }
        fd, tmp_path = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)
        try:
            built  = engine.build_pdf(ms, preset, tmp_path, meta)
            doc    = fitz.open(tmp_path)
            images = []
            for page in doc:
                mat = fitz.Matrix(1.5, 1.5)   # ~108 dpi
                pix = page.get_pixmap(matrix=mat, alpha=False)
                b64 = base64.b64encode(pix.tobytes('png')).decode()
                images.append(f'data:image/png;base64,{b64}')
            doc.close()
            return jsonify({'ok': True, 'images': images, 'warnings': _style_warnings(built)})
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    except Exception as exc:
        logging.error('preview failed: %s', traceback.format_exc())
        return jsonify({'ok': False, 'error': str(exc)})


def _style_warnings(built):
    """What the style editor's preview drew without: a font file, the chapter
    art, the scene-break picture. It used to fall back in silence, so a style
    naming a font the library lost looked fine in Times."""
    out = []
    if built.get('font_fallback'):
        out.append('Its regular font isn’t in your font library, so this is set in Times')
    else:
        out += [f'{role.capitalize()}: {d["file"]} - {d["error"]}'
                for role, d in built.get('font_details', {}).items() if not d['ok']]
    if built.get('figures_missing'):
        out.append('Chapter art not in your figure library: '
                   + ', '.join(built['figures_missing']))
    if built.get('scene_image_missing'):
        out.append(f'Scene-break picture not in your figure library: '
                   f'{built["scene_image_missing"]} - the glyph is used')
    return out


# How much of the real book the "Set a book" preview renders. Only the first few
# chapters are built (so a 400-page manuscript still previews in a second or two),
# and only the first handful of rendered pages are rasterised and returned.
PREVIEW_MAX_CHAPTERS = 2
PREVIEW_MAX_PAGES    = 8


def _book_from_compose_form(tmp_files, toc_stubs=False):
    """Read the compose form into (preset, manuscript, meta, total, truncated).

    Shared by the page-image preview and the ebook preview: both need exactly the
    same reading of the form as /generate does, and neither persists anything —
    uploads land in `tmp_files` for the caller to delete.
    """
    form = request.form
    pid  = form.get('preset')
    if not pid:
        raise _PreviewError('Pick a style first.')
    preset = load_preset(pid)

    # ---- manuscript source (upload / paste / sample), nothing persisted ----
    raw = None
    up = request.files.get('manuscript')
    if up and up.filename:
        tmp_ms, raw = _manuscript_upload(up, tempfile.gettempdir())
        tmp_files.append(tmp_ms)
    elif form.get('pasted', '').strip():
        raw = statblock.wrap_unfenced(_norm_newlines(form['pasted']))
    elif form.get('use_sample'):
        raw = open(SAMPLE, encoding='utf-8').read()

    if not raw:
        raise _PreviewError('Add a manuscript first — upload a file, paste text, or tick the sample.')

    # ---- cover (designed template or uploaded art), same as /generate ----
    cover_mode = form.get('cover_mode', 'none')
    cover_path = ''
    cov = request.files.get('cover')
    if cover_mode == 'image' and cov and cov.filename:
        cover_path = _cover_upload(cov, tempfile.gettempdir())
        tmp_files.append(cover_path)
    cover_template = form.get('cover_template', '') or 'ashforge-house'
    cover_template_data = load_cover_template(cover_template) if cover_mode == 'designed' else None

    meta = {
        'title': form.get('title', '').strip(),
        'subtitle': form.get('subtitle', '').strip(),
        'author': form.get('author', '').strip(),
        'year': form.get('year', '').strip() or str(datetime.now().year),
        'publisher': form.get('publisher', '').strip(),
        'language': _form_lang(form),
        'front_matter': form.get('front_matter', 'full'),
        'right_hand_starts': 'right_hand_starts' in form,
        'cover_image': cover_path,
        'cover_mode': cover_mode,
        'cover_template': cover_template,
        'cover_template_data': cover_template_data,
        'cover_collection': form.get('cover_collection', '').strip(),
        'cover_kicker': form.get('cover_kicker', '').strip(),
        'cover_accent': form.get('cover_accent', '').strip(),
        'cover_epigraph': form.get('cover_epigraph', '').strip(),
        'cover_studio': form.get('cover_studio', '').strip(),
        'cover_overlay': 'cover_overlay' in form,
        'cover_color': form.get('cover_color', 'light'),
        'include_toc':    'include_toc' in form,
        'smartquotes':    'smartquotes' in form,
        # the print variant the export makes, so the preview shows it too
        # (press-ready drops the cover; bleed runs pages to the edge)
        'press':          'press' in form,
        'bleed':          'bleed' in form,
        # an ebook-only book with the colour screen PDF asked for exports
        # only that PDF, so that is the one the preview shows
        'screen_pdf':     'screen_pdf' in form,
        'format':         form.get('format', 'pdf'),
        **{k: k in form for k in ON_FLAGS},
        **{k: form.get(k, '').strip() for k in matter.KEYS},
    }

    ms = manuscript.parse_markdown(raw, smartquotes=meta['smartquotes'])
    chapters_total = len(ms['chapters'])
    truncated = chapters_total > PREVIEW_MAX_CHAPTERS
    if truncated:
        kept = ms['chapters'][:PREVIEW_MAX_CHAPTERS]
        if toc_stubs and meta['include_toc']:
            # the chapters past the preview's are still listed in the contents,
            # with no text of their own: cut, the contents had two entries and
            # the first chapter came pages earlier than in the book
            kept += [dict(ch, blocks=[], notes=[]) for ch in ms['chapters'][PREVIEW_MAX_CHAPTERS:]]
        ms = dict(ms, chapters=kept)
    return preset, ms, meta, chapters_total, truncated


@app.route('/generate/preview', methods=['POST'])
def generate_preview():
    """Render the user's *actual* manuscript + settings to page images.

    Mirrors /generate's reading of the compose form, but persists nothing:
    uploads and the built PDF go to temp files that are deleted before returning.
    """
    try:
        import fitz
    except ImportError:
        return jsonify({'ok': False,
                        'error': 'PDF preview needs pymupdf — run: pip install pymupdf'})

    tmp_files = []
    try:
        preset, ms, meta, chapters_total, truncated = \
            _book_from_compose_form(tmp_files, toc_stubs=True)

        fd, tmp_pdf = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)
        tmp_files.append(tmp_pdf)
        if meta.get('format') == 'epub' and meta.get('screen_pdf'):
            res = engine.build_pdf(ms, preset, tmp_pdf, meta, screen=True)
        else:
            res = engine.build_pdf(ms, preset, tmp_pdf, meta, press=meta.get('press', False))
        # the chapters past the preview's are laid out empty, only so the
        # contents list them: their openers are not the book's pages, so the
        # preview stops where the first of them starts
        stop = PREVIEW_MAX_PAGES
        if truncated:
            first_stub = ((res or {}).get('chapter_pages') or {}).get(PREVIEW_MAX_CHAPTERS + 1)
            if first_stub:
                stop = min(stop, first_stub - 1)

        doc = fitz.open(tmp_pdf)
        try:
            built_pages = doc.page_count
            images = []
            for i, page in enumerate(doc):
                if i >= stop:
                    break
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)  # ~144 dpi
                b64 = base64.b64encode(pix.tobytes('png')).decode()
                images.append(f'data:image/png;base64,{b64}')
        finally:
            doc.close()     # before the temp file is removed (Windows keeps it open)

        return jsonify({
            'ok': True,
            'images': images,
            'shown': len(images),
            'built_pages': built_pages,
            'chapters_total': chapters_total,
            'chapters_shown': min(len(ms['chapters']), PREVIEW_MAX_CHAPTERS),
            'truncated': truncated,
        })
    except _PreviewError as exc:
        return jsonify({'ok': False, 'error': str(exc)})
    except Exception as exc:
        logging.error('generate preview failed: %s', traceback.format_exc())
        return jsonify({'ok': False, 'error': str(exc)})
    finally:
        for f in tmp_files:
            try:
                os.remove(f)
            except OSError:
                pass


# Reading-device viewports, in CSS pixels — the shapes a reflowable book has to
# survive. A phone is the cramped case, a tablet the roomy one, and the e-reader
# the one authors actually worry about.
PREVIEW_DEVICES = [
    {'id': 'phone',  'label': 'Phone',    'w': 375, 'h': 667, 'note': '6" phone'},
    {'id': 'reader', 'label': 'E-reader', 'w': 500, 'h': 690, 'note': '6" e-ink'},
    {'id': 'tablet', 'label': 'Tablet',   'w': 768, 'h': 1024, 'note': '10" tablet'},
]

_IMG_SRC_RE = re.compile(r'src="((?:images/|cover)[^"]+)"')


def _preview_links(html_text, href, hrefs):
    """One ebook document's links made to work in the preview, where every
    document is joined into one page: `endnotes.xhtml#note-1-1` pointed at a
    file the preview doesn't have. Ids are prefixed with the document's own
    name (each chapter has its own `h1`), and links to a document or a place
    in one point at the prefixed id instead."""
    def key(h):
        return re.sub(r'[^A-Za-z0-9_-]', '-', os.path.splitext(h)[0])
    me = key(href)

    def ids(m):
        return f'{m.group(1)}id="{me}--{m.group(2)}"'

    def links(m):
        target = m.group(1)
        doc, _, frag = target.partition('#')
        if doc and doc not in hrefs:
            return m.group(0)                      # outside the book: as it was
        k = key(doc) if doc else me
        return f'href="#{k}--{frag}"' if frag else f'href="#{k}"'
    out = re.sub(r'(\s)id="([^"]+)"', ids, html_text)
    out = re.sub(r'href="((?![a-z][a-z0-9+.-]*:)[^"]*)"', links, out)
    return f'<span id="{me}"></span>' + out


@app.route('/generate/epub-preview', methods=['POST'])
def generate_epub_preview():
    """Show the *ebook*, not the page images — the other half of a book build.

    Builds the real EPUB to a temp file and reads the documents back out of it,
    rather than re-rendering the chapters here. The zip is the artefact readers
    get, so previewing anything else would be previewing a guess: this way note
    markers, figures, links and matter pages are exactly what shipped.
    """
    tmp_files = []
    try:
        preset, ms, meta, chapters_total, truncated = \
            _book_from_compose_form(tmp_files)

        fd, tmp_epub = tempfile.mkstemp(suffix='.epub')
        os.close(fd)
        tmp_files.append(tmp_epub)
        # the cover the export gives the ebook (a designed one is rendered to
        # a picture first), not none
        with _epub_cover(preset, meta) as emeta:
            epub.build_epub(ms, preset, tmp_epub, emeta)

        import zipfile as _zip
        from xml.dom import minidom
        import posixpath

        docs = []
        with _zip.ZipFile(tmp_epub) as zf:
            opf_path = (minidom.parseString(zf.read('META-INF/container.xml'))
                        .getElementsByTagName('rootfile')[0].getAttribute('full-path'))
            base = posixpath.dirname(opf_path)
            opf = minidom.parseString(zf.read(opf_path))
            items = {el.getAttribute('id'): el.getAttribute('href')
                     for el in opf.getElementsByTagName('item')}
            order = [el.getAttribute('idref')
                     for el in opf.getElementsByTagName('itemref')]

            def full(href):
                return posixpath.normpath(posixpath.join(base, href)) if base else href

            css = zf.read(full('style.css')).decode('utf-8', 'replace') \
                if full('style.css') in zf.namelist() else ''

            # inline the art: an iframe built from a string can't fetch from a zip
            def inline_images(html, doc_href):
                def sub(m):
                    target = posixpath.normpath(
                        posixpath.join(posixpath.dirname(doc_href), m.group(1)))
                    name = full(target)
                    if name not in zf.namelist():
                        return m.group(0)
                    ext = os.path.splitext(name)[1].lower().lstrip('.')
                    mime = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
                            'svg': 'image/svg+xml'}.get(ext, f'image/{ext}')
                    b64 = base64.b64encode(zf.read(name)).decode()
                    return f'src="data:{mime};base64,{b64}"'
                return _IMG_SRC_RE.sub(sub, html)

            for idref in order:
                href = items.get(idref)
                if not href or full(href) not in zf.namelist():
                    continue
                raw = zf.read(full(href)).decode('utf-8', 'replace')
                body = raw.split('<body>', 1)[-1].rsplit('</body>', 1)[0]
                docs.append({'href': href, 'html': _preview_links(
                    inline_images(body, href), href, set(items.values()))})

        return jsonify({
            'ok': True,
            'css': css,
            'docs': docs,
            'devices': PREVIEW_DEVICES,
            'chapters_total': chapters_total,
            'chapters_shown': len(ms['chapters']),
            'truncated': truncated,
        })
    except _PreviewError as exc:
        return jsonify({'ok': False, 'error': str(exc)})
    except Exception as exc:
        logging.error('epub preview failed: %s', traceback.format_exc())
        return jsonify({'ok': False, 'error': str(exc)})
    finally:
        for f in tmp_files:
            try:
                os.remove(f)
            except OSError:
                pass


# ----------------------------------------------------------------- project routes
@app.route('/projects')
def projects():
    preset_map = {p['id']: p['data'] for p in list_presets()}
    items = list_projects()
    for it in items:
        it['has_thumb'] = project_last_pdf_path(it['data']) is not None
    return render_template('projects.html', projects=items,
                           preset_map=preset_map, damaged=damaged_files('book'))


@app.route('/project/create', methods=['POST'])
def project_create():
    form = request.form
    name = form.get('project_name', '').strip() or form.get('title', '').strip() or 'Untitled'
    proj_id = unique_project_id(_slug_or_blank(name) or 'book')

    ms_src  = form.get('ms_path', '')
    ms_type = form.get('ms_type', 'file')
    if ms_type not in ('file', 'pasted', 'sample'):
        ms_type = 'file'
    ms_file = ''
    cover_src = form.get('cover_path', '')
    # a result tab left open past UPLOAD_KEEP_DAYS names staged files the
    # start-up sweep has removed: saved anyway, the project had no manuscript
    # (or cover) and the save still said it worked
    gone = [what for what, src, ok in (
                ('manuscript', ms_src, ms_type != 'sample'), ('cover image', cover_src, True))
            if ok and src and _under_folder(src, UPLOAD_DIR) and not os.path.isfile(src)]
    if gone:
        flash(f'This book could not be saved as a project: its {" and ".join(gone)} '
              f'from Compose {"were" if len(gone) > 1 else "was"} cleared away '
              f'(staged files are kept for {UPLOAD_KEEP_DAYS} days). '
              f'Compose the book again, then save it.')
        return redirect(url_for('projects'))
    if ms_type != 'sample' and ms_src and _in_folder(ms_src, UPLOAD_DIR):
        ext = os.path.splitext(ms_src)[1].lower()
        ms_file = proj_id + ext
        shutil.copy2(ms_src, os.path.join(PROJECT_MS_DIR, ms_file))

    cover_file = ''
    if cover_src and _in_folder(cover_src, UPLOAD_DIR):
        ext = os.path.splitext(cover_src)[1]
        cover_file = proj_id + '-cover' + ext
        shutil.copy2(cover_src, os.path.join(PROJECT_MS_DIR, cover_file))

    now = datetime.now().isoformat(timespec='seconds')
    data = {
        'name': name,
        'preset': form.get('preset_id', ''),
        'title': form.get('title', '').strip(),
        'subtitle': form.get('subtitle', '').strip(),
        'author': form.get('author', '').strip(),
        'year': form.get('year', '').strip(),
        'publisher': form.get('publisher', '').strip(),
        'language': epub.book_lang(form),
        'front_matter': form.get('front_matter', 'full'),
        'right_hand_starts': form.get('right_hand_starts') == '1',
        'cover_overlay': form.get('cover_overlay') == '1',
        'cover_color': form.get('cover_color', 'light'),
        'cover_mode':     form.get('cover_mode', 'none'),
        'cover_template': form.get('cover_template', ''),
        'cover_collection': form.get('cover_collection', '').strip(),
        'cover_kicker':     form.get('cover_kicker', '').strip(),
        'cover_accent':     form.get('cover_accent', '').strip(),
        'cover_epigraph':   form.get('cover_epigraph', '').strip(),
        'cover_studio':     form.get('cover_studio', '').strip(),
        'format':      form.get('fmt', 'pdf'),
        'include_toc': form.get('include_toc') == '1',
        'smartquotes': form.get('smartquotes') == '1',
        'press': form.get('press') == '1',
        'screen_pdf': form.get('screen_pdf') == '1',
        'bleed': form.get('bleed') == '1',
        # the index options and in-book link pages (#74 Phase 5), on unless turned off
        **{k: form.get(k) == '1' for k in ON_FLAGS if k in form},
        **{k: form.get(k, '').strip() for k in matter.KEYS},
        'manuscript_file': ms_file,
        'manuscript_type': ms_type,
        'cover_file': cover_file,
        'last_pdf': form.get('last_pdf', ''),
        'last_epub': form.get('last_epub', ''),
        'last_screen_pdf': form.get('last_screen_pdf', ''),
        'last_page_count': form.get('page_count', ''),
        'created': now,
        'updated': now,
    }
    save_project_file(proj_id, data)
    flash(f'“{name}” saved as a project.')
    return redirect(url_for('projects'))


MANUSCRIPT_EXTS = ('.docx', '.md', '.markdown', '.txt')


def _upload_ext(f):
    """An upload's extension, lower case, from the name as sent.

    Not from `secure_filename`: it drops every non-ASCII letter, so "Роман.docx"
    came out as "docx", with no extension at all - stored as such, a Word file
    was then read as text.
    """
    ext = os.path.splitext(f.filename or '')[1].lower()
    return ext if re.fullmatch(r'\.[a-z0-9]{1,8}', ext) else ''


def _safe_upload_name(filename, fallback):
    """A safe file name for an upload that keeps its extension. A name with no
    ASCII letters ("Глава.docx") has no stem left after `secure_filename`, so it
    becomes `fallback` plus a few characters from a hash of the real name - two
    such uploads still get two files."""
    ext = os.path.splitext(filename or '')[1]    # its case kept, as before
    if not re.fullmatch(r'[.][A-Za-z0-9]{1,8}', ext):
        ext = ''
    stem = secure_filename(os.path.splitext(filename or '')[0])
    tag = hashlib.sha1((filename or '').encode('utf-8')).hexdigest()[:6]
    if not stem:
        stem = fallback + '-' + tag
    elif len(stem) > 80:        # a path Windows would refuse (see SLUG_MAX)
        stem = stem[:72] + '-' + tag
    return stem + ext


def _image_file_ok(path):
    """Whether a picture on disk decodes all the way through."""
    try:
        with open(path, 'rb') as f:
            return _is_image(f.read())
    except OSError:
        return False


# what each picture extension promises the bytes are
_EXT_FORMAT = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.gif': 'GIF'}


def _is_image(data, ext=None):
    """Whether `data` decodes all the way through - and, given its `ext`, is
    the format that extension names: a BMP renamed .png read fine here, then
    went into the EPUB declared as a PNG (bug hunt 32.10; Figures already
    checked this)."""
    try:
        # verify() only reads the header: a JPEG cut off part way through
        # passes it, then prints as nothing. Decoding it all catches that,
        # with PNG checksums and every GIF frame checked too (bug hunt 37.8).
        fmt = engine.decode_image(io.BytesIO(data))
    except Exception:
        return False
    want = _EXT_FORMAT.get((ext or '').lower())
    return not (want and fmt != want)


def _choice(form, key, allowed, current, default):
    """A select's value, if it is one of its options - or the value the book
    already has, which the page keeps as an option of its own even when this
    version doesn't know it (a style since deleted, a printer from a newer
    version). Anything else keeps what the book had."""
    v = form.get(key, current)
    if v in allowed or (v and v == current):
        return v
    return current if current in allowed else default


def _num(form, key, current, lo, hi):
    """A number field: not a number, or not finite, keeps the old value (NaN and
    Infinity used to be written into the book's JSON); out of range is clamped."""
    try:
        v = float(form.get(key, ''))
    except (TypeError, ValueError):
        return current
    if not math.isfinite(v):
        return current
    return min(max(v, lo), hi)


def _replace_file(pid, data, name, old, stale, fresh, avoid=()):
    """Write an upload into the book's folder and return the name it took; the
    file it replaces goes on `stale`, to be dropped by `_drop_files` once the
    book is saved pointing at the new one (dropped first, a failed save left
    the book naming a file that was gone), and the new one on `fresh`, dropped
    if the save fails.

    A name the book points at now (`old`, or `avoid`: the record as it is
    under the lock) is never written over: a PNG replacing a PNG overwrote the
    saved cover before the book was saved, and a failed save left the old art
    gone and the new one in its place (bug hunt 34.2). Such an upload takes
    the other of two spellings, `<name>` and `<stem>.1<ext>` - no slug has a
    dot, so it is no other book's file."""
    taken = {os.path.normcase(n) for n in (old, *avoid) if n}
    if os.path.normcase(name) in taken:
        stem, ext = os.path.splitext(name)
        name = stem + '.1' + ext
    _atomic_write_bytes(os.path.join(PROJECT_MS_DIR, name), data)
    fresh.append(name)
    # `B.DOCX` and `b.docx` are one file on Windows: dropping the old spelling
    # deleted the upload that had just replaced it
    if old and os.path.normcase(old) != os.path.normcase(name):
        stale.append(old)
    return name


def _drop_files(names):
    """Remove files from the book's folder that nothing points at any more."""
    for old in names:
        old_path = os.path.join(PROJECT_MS_DIR, old)
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except OSError:
                pass


def _plain_setting(v):
    return v is None or isinstance(v, (str, int, float, bool))


def _opened_values(raw):
    """The book's plain settings as the Book settings page was opened with
    them (its hidden `opened` field); {} when missing or unreadable."""
    try:
        got = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    if not isinstance(got, dict):
        return {}
    return {k: v for k, v in got.items() if isinstance(k, str) and _plain_setting(v)}


def _drop_unclaimed(pid, names):
    """Drop files a failed save wrote, unless the book now points at one."""
    with _PROJECT_LOCK:
        try:
            now = load_project(pid)
        except Exception:
            return
        keep = {os.path.normcase(n) for n in _book_files(now)}
        _drop_files([n for n in names if os.path.normcase(n) not in keep])


def _has_content(text):
    """Whether a manuscript holds anything the book would print."""
    try:
        return bool(manuscript.parse_markdown(text, smartquotes=False)['chapters'])
    except Exception:
        return bool((text or '').strip())


def _unplaced_pages(old_text, new_text):
    """The designs `old_text` places on pages and `new_text` doesn't (each as
    often as it was placed), in the old order."""
    def pages(text):
        try:
            return [it['src'] for it in page_plan.split(text) if it['kind'] == 'page']
        except Exception:
            return []
    left = pages(new_text)
    gone = []
    for src in pages(old_text):
        if src in left:
            left.remove(src)
        else:
            gone.append(src)
    return gone


EDIT_CHOICES = {
    'format':        (('pdf', 'epub', 'both'), 'pdf'),
    'front_matter':  (('full', 'title', 'copyright', 'none'), 'full'),
    'cover_color':   (('light', 'dark'), 'light'),
    'cover_mode':    (('none', 'designed', 'image', 'wrap'), 'none'),
    'print_binding': (('paperback', 'hardcover', 'jacket'), 'paperback'),
}


@app.route('/project/<pid>/edit', methods=['GET', 'POST'])
def project_edit(pid):
    proj = load_project(pid)
    presets = list_presets()
    before = copy.deepcopy(proj)       # what this request read (see the save below)

    if request.method == 'POST':
        form = request.form
        # The settings as the page showed them, not as the book is now: a field
        # left alone in a tab opened earlier is no change, and saving it as one
        # put back the old value - the cover switched to None again after
        # another tab had chosen a wrap (bug hunt 34.4)
        before.update(_opened_values(form.get('opened', '')))
        problems = []          # uploads refused; the rest of the form still saves
        stale = []             # replaced files, dropped once the book is saved
        took = set()           # file keys this request replaced (maybe under the same name)
        fresh = []             # files this request wrote, dropped if the book isn't saved
        saved = False
        notices = []           # said once the book is saved (bug hunt 50.2, 50.10)

        # A manuscript upload is snapshotted, written and committed under the
        # manuscript lock: an editor save landing meanwhile (a Word book's
        # first one makes a .md and drops the .docx) was neither kept in
        # History - the snapshot read the stale record's file, gone by then -
        # nor kept on disk, dropped as the stale file
        with contextlib.ExitStack() as held:
            # the uploads of a save that failed are nobody's (registered first,
            # so it runs last, after the locks are let go - _drop_files keeps
            # whatever a book saved meanwhile points at)
            held.callback(lambda: saved or _drop_unclaimed(pid, fresh))
            # Optional manuscript replacement
            up = request.files.get('manuscript')
            if up and up.filename:
                ext = _upload_ext(up)
                data = _read_manuscript_upload(up, ext) if ext in MANUSCRIPT_EXTS else b''
                why = ''
                new_text = None        # the new manuscript as the book will read it
                if ext not in MANUSCRIPT_EXTS:
                    why = "isn't a manuscript - use a .docx, .md or .txt file"
                elif data is None:
                    why = _too_big_words(ext)
                elif ext == '.docx':
                    fd, tmp = tempfile.mkstemp(suffix='.docx', dir=PROJECT_MS_DIR)
                    with os.fdopen(fd, 'wb') as f:
                        f.write(data)
                    try:
                        # named as the book's own import will name them
                        rep = {}
                        new_text = manuscript.import_docx(tmp, report=rep, stem=pid)
                        # what the import couldn't keep is said, not hidden
                        # behind "Project updated" (bug hunt 50.10)
                        lost = manuscript.import_summary(rep)[1]
                        if lost:
                            notices.append(f'From the new Word manuscript: {lost}.')
                    except Exception:
                        why = "couldn't be read as a Word document"
                    finally:
                        os.remove(tmp)
                else:
                    # stored as UTF-8, whatever it came in as (see _decode_text)
                    text = _norm_newlines(_decode_text(data))
                    if not text.strip():
                        why = 'is empty'
                    data = text.encode('utf-8')
                    new_text = text
                # nothing the book would print: a Word file of one empty
                # Heading 1 imports as a bare `#`, and replaced a real draft
                # (bug hunt 50.3)
                if not why and new_text is not None and not _has_content(new_text):
                    why = ('has no text in it' if ext == '.docx' else 'is empty')
                if why:
                    problems.append(f'The manuscript was not replaced: “{up.filename}” {why}.')
                else:
                    held.enter_context(_manuscript_lock(pid))
                    # the draft about to be replaced is the one most worth keeping —
                    # an upload here overwrites work that may exist nowhere else.
                    # The book as it is now: a save may have moved it to a new file
                    old_text = _project_manuscript_text(load_project(pid),
                                                        report_import=False)
                    snapshot_manuscript(pid, old_text, reason='replaced', force=True)
                    # designed pages placed in the old draft and not in the new
                    # one leave the book, unsaid (bug hunt 50.2)
                    gone = _unplaced_pages(old_text, new_text or '')
                    if gone:
                        notices.append(
                            'The new manuscript doesn’t place '
                            + ('this designed page' if len(gone) == 1 else
                               f'these {len(gone)} designed pages')
                            + ' the old one did: ' + ', '.join(f'“{g}”' for g in gone)
                            + '. Place them again in Page Plan; the old draft is in History.')
                    proj['manuscript_file'] = _replace_file(
                        pid, data, pid + ext, proj.get('manuscript_file', ''), stale, fresh,
                        avoid=(load_project(pid).get('manuscript_file'),))
                    proj['manuscript_type'] = 'file'
                    took |= {'manuscript_file', 'manuscript_type'}

            # Optional cover replacement, and the back-cover image for the print wrap
            for field, suffix, key, what in (('cover', '-cover', 'cover_file', 'cover'),
                                             ('print_back_image', '-back', 'print_back_file',
                                              'back-cover image')):
                f = request.files.get(field)
                if not (f and f.filename):
                    continue
                if field == 'cover' and request.form.get('cover_mode', 'image') != 'image':
                    # a file still sitting in the hidden upload box once the cover
                    # was switched to None or a template is not a new cover: it
                    # replaced (and deleted) the saved art kept for later
                    continue
                ext, data = _upload_ext(f), _read_image_upload(f)
                if data is None:
                    problems.append(f'The {what} was not replaced: “{f.filename}” '
                                    f'{_IMAGE_TOO_BIG}.')
                    continue
                if ext not in IMAGE_EXTS or not _is_image(data, ext):
                    problems.append(f'The {what} was not replaced: “{f.filename}” '
                                    "isn't a .jpg or .png picture.")
                    continue
                # written, committed and the replaced file dropped as one: two
                # replacements at once each dropped the file the other had
                # just made current, and the book was left with no cover
                # (bug hunt 32.3)
                held.enter_context(_PROJECT_LOCK)
                proj[key] = _replace_file(pid, data, pid + suffix + ext, proj.get(key, ''),
                                          stale, fresh, avoid=(load_project(pid).get(key),))
                took.add(key)
            back = request.files.get('print_back_image')
            if 'print_back_clear' in form and not (back and back.filename) \
                    and proj.get('print_back_file'):
                stale.append(proj['print_back_file'])
                proj['print_back_file'] = ''
                took.add('print_back_file')

            def choice(key, allowed, default):
                return _choice(form, key, allowed, proj.get(key, default), default)

            # a tag that isn't one (`fr-u`, `en--us`) is refused, not quietly
            # made English (bug hunt 29.11)
            lang = epub.book_lang(form)
            typed = form.get('language', '').strip()
            if typed and lang != typed.replace('_', '-'):
                lang = epub.book_lang(proj)
                problems.append(f'The language was not changed: “{typed}” isn\'t a language '
                                f'tag (like en, fr or pt-BR), so the book stays in “{lang}”.')

            proj.update({
                'print_retailer':   choice('print_retailer', tuple(WRAP_RETAILERS), 'kdp'),
                'print_paper':      choice('print_paper', tuple(_PAPER), 'white'),
                'print_blurb':      form.get('print_blurb', '').strip(),
                'print_flap_blurb': form.get('print_flap_blurb', '').strip(),
                'print_flap_bio':   form.get('print_flap_bio', '').strip(),
                'print_back_w':     _num(form, 'print_back_w', proj.get('print_back_w', 1.5), 0, 12),
                'print_back_y':     _num(form, 'print_back_y', proj.get('print_back_y', 0.4), 0, 1),
                **{k: choice(k, allowed, default) for k, (allowed, default) in EDIT_CHOICES.items()},
            })
            proj.update({
                'name':             form.get('name', '').strip() or proj.get('name', '') or pid,
                'preset':           choice('preset', tuple(p['id'] for p in presets), ''),
                'include_toc': 'include_toc' in form,
                'smartquotes': 'smartquotes' in form,
                'press': 'press' in form,
                # written only once it is used, so a save of a book from before the
                # option changes nothing in it
                **({'screen_pdf': 'screen_pdf' in form}
                   if 'screen_pdf' in form or 'screen_pdf' in proj else {}),
                **({'bleed': 'bleed' in form}
                   if 'bleed' in form or 'bleed' in proj else {}),
                **({'picture_book': 'picture_book' in form}
                   if 'picture_book' in form or 'picture_book' in proj else {}),
                **({'ebook_layout': choice('ebook_layout', EBOOK_LAYOUTS, '')}
                   if form.get('ebook_layout') or 'ebook_layout' in proj else {}),
                # on when a book doesn't say: written once it differs from that
                **{k: k in form for k in ON_FLAGS
                   if (k in form) != proj.get(k, True) or k in proj},
                **{k: form.get(k, '').strip() for k in matter.KEYS},
                'title':            form.get('title', '').strip(),
                'subtitle':         form.get('subtitle', '').strip(),
                'author':           form.get('author', '').strip(),
                'year':             form.get('year', '').strip(),
                'publisher':        form.get('publisher', '').strip(),
                # written once it is set or changed: an unchanged save of a book
                # from before the setting is the same book
                **({'language': lang}
                   if 'language' in proj or lang != 'en' else {}),
                'right_hand_starts': 'right_hand_starts' in form,
                'cover_overlay':    'cover_overlay' in form,
                'cover_template':   choice('cover_template',
                                           ('',) + tuple(c['id'] for c in list_cover_templates()), ''),
                'cover_collection': form.get('cover_collection', '').strip(),
                'cover_kicker':     form.get('cover_kicker', '').strip(),
                'cover_accent':     form.get('cover_accent', '').strip(),
                'cover_epigraph':   form.get('cover_epigraph', '').strip(),
                'cover_studio':     form.get('cover_studio', '').strip(),
                'updated':          datetime.now().isoformat(timespec='seconds'),
            })
            # Only what this form changed is written, onto the book as it is now. A
            # cover upload can keep this request going for seconds, and saving the
            # copy read at its start wrote back whatever that copy held: a
            # manuscript save made meanwhile (a Word book's first one points the
            # book at its new .md and deletes the .docx) was undone, and the book
            # pointed at a file that was gone.
            mine = {k: v for k, v in proj.items()
                    if k in took or k not in before or before[k] != v}
            with _PROJECT_LOCK:
                now = load_project(pid)
                for key in ('manuscript_file', 'cover_file', 'print_back_file'):
                    theirs = now.get(key) or ''
                    # replaced here and meanwhile there: theirs is the stale one
                    if (key in mine and theirs and theirs != before.get(key)
                            and os.path.normcase(theirs) != os.path.normcase(mine[key] or '')):
                        stale.append(theirs)
                now.update(mine)
                save_project_file(pid, now)
                # never a file the book as saved points at
                keep = {os.path.normcase(now.get(k) or '')
                        for k in ('manuscript_file', 'cover_file', 'print_back_file')}
                _drop_files([f for f in stale if os.path.normcase(f) not in keep])
                saved = True
        if problems:
            for msg in problems:
                flash(msg)
            for msg in notices:
                flash(msg)
            flash('Everything else was saved.')
            return redirect(url_for('project_edit', pid=pid))
        flash('Project updated.')
        for msg in notices:
            flash(msg)
        # saved on the way to the writing page or the Wrap designer: go on there
        # (only to a page of this app)
        nxt = form.get('next', '')
        if nxt.startswith('/') and not nxt.startswith('//') and '\\' not in nxt:
            return redirect(nxt)
        return redirect(url_for('projects'))

    return render_template('project_edit.html', pid=pid, proj=proj, presets=presets,
                           wrap_retailers=WRAP_RETAILERS, papers=_PAPER,
                           opened=json.dumps({k: v for k, v in proj.items()
                                              if _plain_setting(v)}, ensure_ascii=False))


# ---------------------------------------------------------- manuscript editor
STARTER_DRAFT = ("# Chapter One\n\n"
                 "Your story starts here. Delete this line and begin writing.\n\n"
                 "Use a blank line between paragraphs. Mark emphasis with *italics* or "
                 "**bold**, start a new chapter with a line like `# Chapter Two`, and drop a "
                 "scene break with `* * *` on its own line.\n")


def _project_manuscript_text(proj, report_import=True, strict=False, save_images=True):
    """Return a project's manuscript as editable Markdown text ('' if none).

    `report_import=False` for the internal readers (snapshotting before a
    destructive change): they want the text, not a flashed import summary the
    user never asked for.

    `strict=True` for the callers that write the manuscript back: a Word file
    that can't be read raises `DamagedFile` instead of reading as empty, since
    writing over "empty" replaced the book with whatever was being added and
    deleted the Word file it came from.

    `save_images=False` for a page that only reads the book (the Page Plan):
    a Word file's pictures are not written to the Figures library.
    """
    ms_type = proj.get('manuscript_type', 'file')
    ms_file = proj.get('manuscript_file', '')
    if ms_type == 'sample':
        try:
            return open(SAMPLE, encoding='utf-8').read()
        except OSError:
            return ''
    if ms_file:
        path = os.path.join(PROJECT_MS_DIR, ms_file)
        if os.path.exists(path):
            if ms_file.lower().endswith('.docx'):
                try:
                    rep = {}
                    text = manuscript.import_docx(path, report=rep, save_images=save_images)
                    if report_import:
                        _flash_import(rep)   # the page-rendering callers only
                    return text
                except Exception:
                    if strict:
                        raise DamagedFile(path, 'could not be read as a Word file.')
                    return ''
            return _read_text_file(path)
    return ''


_UNREADABLE_DOCX = ("This book's Word manuscript can't be read, so it was left as it is "
                    'rather than replaced. Replace it on the Edit page with a working copy.')


def _load_preset_or_default(pid):
    """Load a preset by id, falling back to DEFAULTS (never 404s — for previews)."""
    if pid:
        path = os.path.join(PRESET_DIR, secure_filename(pid) + '.json')
        if os.path.exists(path):
            try:
                return read_style(path)
            except (OSError, DamagedFile):
                pass
    return DEFAULTS


def _wordcount(text):
    return len(re.findall(r"\b[\w'’-]+\b", text or ''))


def _norm_newlines(text):
    """LF only. Manuscripts are stored as the writer's own source, so a stray
    CR is corruption, not formatting — and it compounds on every save."""
    return (text or '').replace('\r\r\n', '\n').replace('\r\n', '\n').replace('\r', '\n')


def _read_text_file(path):
    with open(path, 'rb') as f:
        return _norm_newlines(_decode_text(f.read()))


# ------------------------------------------------------- manuscript safety
# Once a book can be written *in* the app, the file on disk is the only copy of
# someone's work, and this is the code standing between them and losing it.
SNAPSHOT_GAP   = 180     # seconds between autosave snapshots of the same project
HISTORY_KEEP   = 40      # hard cap on snapshots per project
_SNAP_RE = re.compile(r'^(\d{8}-\d{6})-(\w+)\.md$')


def _history_folder(pid):
    return os.path.join(HISTORY_DIR, secure_filename(pid))


def _snapshot_stamps(folder):
    """Every snapshot stamp with a file in the folder, read or not: pruning and
    picking a free stamp go by the files, so one that can't be read just now
    is neither deleted as unknown nor written over."""
    stamps = set()
    for fn in os.listdir(folder) if os.path.isdir(folder) else []:
        m = _SNAP_RE.match(fn)
        if m:
            stamps.add(m.group(1))
    return stamps


def list_snapshots(pid):
    """Every kept snapshot of a project's manuscript, newest first."""
    folder = _history_folder(pid)
    out = []
    for fn in os.listdir(folder) if os.path.isdir(folder) else []:
        m = _SNAP_RE.match(fn)
        if not m:
            continue
        stamp, reason = m.group(1), m.group(2)
        path = os.path.join(folder, fn)
        try:
            text = open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        when = datetime.strptime(stamp, '%Y%m%d-%H%M%S')
        out.append({'stamp': stamp, 'reason': reason,
                    'when': when.strftime('%d %b %Y, %H:%M'),
                    'iso': when.isoformat(timespec='seconds'),
                    'words': _wordcount(text), 'chars': len(text)})
    out.sort(key=lambda s: s['stamp'], reverse=True)
    return out


def _thin_snapshots(pid, protect=''):
    """Keep recent history dense and old history sparse.

    Everything from the last hour, then one an hour for a day, then one a day —
    and never more than HISTORY_KEEP files. A writer wants the last few minutes
    in detail and last Tuesday at all; keeping every autosave forever would do
    neither well.

    `protect` is the snapshot just written, which is always kept. Snapshots
    stamped in the future (the clock was put back since) count after the
    present ones: newest-first by stamp, the copy kept just before a restore
    sorted below 40 "future" ones and was pruned before the restore ran.
    """
    folder = _history_folder(pid)
    now = datetime.now()
    soon = (now + timedelta(minutes=1)).strftime('%Y%m%d-%H%M%S')
    snaps = sorted(_snapshot_stamps(folder), reverse=True)
    snaps = [st for st in snaps if st <= soon] + [st for st in snaps if st > soon]
    keep, seen = [], set()
    for stamp in snaps:
        when = datetime.strptime(stamp, '%Y%m%d-%H%M%S')
        age = (now - when).total_seconds()
        if age <= 3600:                 # (negative after the clock went back)
            bucket = ('minute', stamp)                    # keep them all
        elif age <= 86400:
            bucket = ('hour', when.strftime('%Y%m%d-%H'))
        else:
            bucket = ('day', when.strftime('%Y%m%d'))
        if bucket in seen:
            continue
        seen.add(bucket)
        keep.append(stamp)
    keep = keep[:HISTORY_KEEP]
    if protect and protect in snaps and protect not in keep:
        keep = keep[:HISTORY_KEEP - 1] + [protect]
    keep = set(keep)
    for fn in os.listdir(folder) if os.path.isdir(folder) else []:
        m = _SNAP_RE.match(fn)
        if m and m.group(1) not in keep:
            try:
                os.remove(os.path.join(folder, fn))
            except OSError:
                pass


_HISTORY_LOCK = threading.Lock()


def snapshot_manuscript(pid, text, reason='edit', force=False):
    """Keep a copy of this text in the project's history. Returns its stamp or ''.

    Skipped when the text is identical to the newest snapshot (nothing happened)
    or when that snapshot is younger than SNAPSHOT_GAP — autosave fires every few
    seconds of typing, and a snapshot per keystroke-pause is noise, not history.
    `force` overrides the interval for the moments that matter: just before a
    restore, or before a manuscript is replaced wholesale.
    """
    text = _norm_newlines(text)
    if not text.strip():
        return ''                       # never snapshot an empty editor
    # one at a time: two saves at once (two tabs, which is when a conflict copy
    # is kept) would otherwise both see a stamp as free and both take it
    with _HISTORY_LOCK:
        folder = _history_folder(pid)
        os.makedirs(folder, exist_ok=True)
        existing = list_snapshots(pid)
        if existing:
            newest = existing[0]
            prev_path = os.path.join(folder, f'{newest["stamp"]}-{newest["reason"]}.md')
            try:
                if open(prev_path, encoding='utf-8', errors='replace').read() == text:
                    return ''
            except OSError:
                pass
            if not force:
                age = (datetime.now()
                       - datetime.strptime(newest['stamp'], '%Y%m%d-%H%M%S')).total_seconds()
                # a newest snapshot "in the future" (the clock went back an
                # hour) doesn't hold every later one off until it is reached
                if 0 <= age < SNAPSHOT_GAP:
                    return ''
        # The stamp is the identity a restore is asked for by, so it has to be
        # unique: two snapshots in the same second (an autosave and a forced copy
        # before a restore) would otherwise both answer to it, and a restore could
        # hand back the wrong one. Step forward a second until it is free.
        # A second copy of the app has its own _HISTORY_LOCK, so a stamp is
        # also claimed on disk (O_EXCL) and the folder looked at again once
        # it is held: its file is there before its claim is let go.
        reason = re.sub(r'\W+', '', reason) or 'edit'
        when = datetime.now()
        while True:
            stamp = when.strftime('%Y%m%d-%H%M%S')
            when += timedelta(seconds=1)
            if stamp in _snapshot_stamps(folder):
                continue
            claim = os.path.join(folder, f'.{stamp}.claim')
            try:
                os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except FileExistsError:
                continue
            try:
                if stamp in _snapshot_stamps(folder):
                    continue
                _atomic_write_text(os.path.join(folder, f'{stamp}-{reason}.md'), text)
                break
            finally:
                with contextlib.suppress(OSError):
                    os.remove(claim)
        _thin_snapshots(pid, protect=stamp)
        return stamp


def read_snapshot(pid, stamp):
    """The text of one snapshot, or None if there is no such snapshot."""
    if not re.fullmatch(r'\d{8}-\d{6}', stamp or ''):
        return None
    folder = _history_folder(pid)
    for fn in os.listdir(folder) if os.path.isdir(folder) else []:
        m = _SNAP_RE.match(fn)
        if m and m.group(1) == stamp:
            try:
                return open(os.path.join(folder, fn), encoding='utf-8',
                            errors='replace').read()
            except OSError:
                return None
    return None


@app.route('/project/new-draft', methods=['POST'])
def project_new_draft():
    name = request.form.get('name', '').strip() or 'Untitled draft'
    pid = unique_project_id(_slug_or_blank(name) or 'draft')
    presets = list_presets()
    ms_file = pid + '.md'
    with open(os.path.join(PROJECT_MS_DIR, ms_file), 'w',
              encoding='utf-8', newline='') as f:
        f.write(_norm_newlines(STARTER_DRAFT))
    now = datetime.now().isoformat(timespec='seconds')
    data = {
        'name': name, 'preset': presets[0]['id'] if presets else '',
        'title': name, 'subtitle': '', 'author': '', 'year': '', 'publisher': '',
        'front_matter': 'full', 'right_hand_starts': True,
        'cover_overlay': False, 'cover_color': 'light',
        'format': 'pdf', 'include_toc': False, 'smartquotes': True,
        **matter.blank(),
        'manuscript_file': ms_file, 'manuscript_type': 'markdown',
        'cover_file': '', 'last_pdf': '', 'last_epub': '',
        'created': now, 'updated': now,
    }
    save_project_file(pid, data)
    return redirect(url_for('project_write', pid=pid))


@app.route('/project/<pid>/write')
def project_write(pid):
    proj = load_project(pid)
    text = _project_manuscript_text(proj)
    parsed = manuscript.parse_markdown(text, smartquotes=False)
    return render_template('manuscript_editor.html', pid=pid, proj=proj, text=text,
                           rev=_ms_rev(text), words=_wordcount(text),
                           chapters=len(parsed['chapters']))


def _ms_rev(text):
    """Which version of a manuscript an editor page is working from.

    The page sends it back with every save, so a save made from an older copy -
    the same book open in a second tab, or left open while the Edit page
    replaced the manuscript - is noticed instead of silently writing over the
    newer text.
    """
    return hashlib.sha1(_norm_newlines(text).encode('utf-8')).hexdigest()[:16]


def _store_manuscript(pid, proj, text):
    """Write a book's manuscript as its own Markdown file (an imported Word
    file or the sample becomes one), keep a History snapshot, save the book."""
    new_file = secure_filename(pid) + '.md'
    path = os.path.join(PROJECT_MS_DIR, new_file)
    # History first, then the text, then the book: written first, a failed
    # History or book write left the manuscript placing a page (+ Page, a
    # rename) whose design was never saved (bug hunt 34.3). A failed book
    # write puts the manuscript back as it was.
    stamp = snapshot_manuscript(pid, text)
    try:
        with open(path, 'rb') as f:
            was = f.read()
    except FileNotFoundError:
        was = None
    _atomic_write_text(path, text)
    old = proj.get('manuscript_file', '')
    proj['manuscript_file'] = new_file
    proj['manuscript_type'] = 'markdown'
    proj['updated'] = datetime.now().isoformat(timespec='seconds')
    try:
        save_project_file(pid, proj)
    except BaseException:
        proj['manuscript_file'] = old
        try:
            if was is None:
                os.remove(path)
            else:
                _atomic_write_bytes(path, was)
            if stamp:           # a version that was never the book's
                for s in list_snapshots(pid):
                    if s['stamp'] == stamp:
                        os.remove(os.path.join(_history_folder(pid),
                                               f'{stamp}-{s["reason"]}.md'))
        except OSError:
            pass
        raise
    if old and old != new_file:          # only once the book points at the new one
        _drop_files([old])


@contextlib.contextmanager
def _manuscript_lock(pid):
    """Held from reading a book's manuscript to writing it back (a save, a
    restore), in this copy of the app and across copies. Checked and written
    separately, two saves from two tabs both passed the revision check against
    the same text and the second quietly wrote over the first."""
    lock = os.path.join(PROJECT_MS_DIR, f'.{secure_filename(pid)}.mslock')
    with _PROJECT_LOCK, _file_lock(lock, "This book's manuscript") as still_mine:
        yield still_mine


_LOCK_LOST = ("This book's manuscript was saved by another copy of the app while "
              'this save waited; this text was kept in History instead.')


@app.route('/project/<pid>/write/save', methods=['POST'])
def project_write_save(pid):
    load_project(pid)                     # 404s for an unknown project
    if 'text' not in request.form:
        # never write an empty manuscript because a request came without one
        return jsonify({'ok': False, 'error': 'Nothing to save.'}), 400
    # Normalise the line endings, and write them through untranslated.
    # A browser encodes a textarea's newlines as CRLF on submit, and a Windows
    # text-mode write then turns each of those into CR CR LF — so every autosave
    # grew the file another carriage return. Both halves are fixed here.
    text = _norm_newlines(request.form['text'])
    with _manuscript_lock(pid) as still_mine:   # a failed write: the OSError handler answers
        answer = _write_save(pid, text, still_mine)
    if answer is not None:
        return answer
    parsed = manuscript.parse_markdown(text, smartquotes=False)
    return jsonify({'ok': True, 'saved_at': datetime.now().strftime('%H:%M:%S'),
                    'rev': _ms_rev(text),
                    'words': _wordcount(text), 'chapters': len(parsed['chapters'])})


def _write_save(pid, text, still_mine=lambda: True):
    """The editor's save, under `_manuscript_lock`: None once written, else
    the refusal to send back."""
    proj = load_project(pid)              # as it is now, not as the request began
    # Saved from an older copy of the manuscript than the one on disk? Then
    # something else changed it since this page loaded (another tab, the Edit
    # page), and writing would throw that away. Refuse, but keep what this page
    # sent in History, so neither version is lost; the page lets the writer pick.
    # `overwrite` is that choice made: the newer text goes to History instead.
    # A page from before revisions sends no `base` and saves as it always did.
    base = request.form.get('base')
    try:
        current = _project_manuscript_text(proj, report_import=False, strict=True)
    except DamagedFile:
        # keep what the page sent, but never write over the Word file
        snapshot_manuscript(pid, text, reason='conflict', force=True)
        return jsonify({'ok': False, 'error': _UNREADABLE_DOCX}), 409
    if base is not None and base != _ms_rev(current) and text != _norm_newlines(current):
        if request.form.get('overwrite') != '1':
            snapshot_manuscript(pid, text, reason='conflict', force=True)
            return jsonify({'ok': False, 'conflict': True,
                            'snapshots': list_snapshots(pid)}), 409
        snapshot_manuscript(pid, current, reason='overwritten', force=True)
    if not still_mine():
        # paused past the lock's life, another copy of the app took the lock
        # and saved: written now, this older text would win over that one
        snapshot_manuscript(pid, text, reason='conflict', force=True)
        return jsonify({'ok': False, 'conflict': True, 'error': _LOCK_LOST,
                        'snapshots': list_snapshots(pid)}), 409
    _store_manuscript(pid, proj, text)
    return None


@app.route('/project/<pid>/history')
def project_history(pid):
    """The kept versions of this project's manuscript, newest first."""
    load_project(pid)                     # 404s for an unknown project
    return jsonify({'ok': True, 'snapshots': list_snapshots(pid)})


@app.route('/project/<pid>/history/<stamp>')
def project_history_read(pid, stamp):
    """One version's text, for reading before deciding to go back to it."""
    load_project(pid)
    text = read_snapshot(pid, stamp)
    if text is None:
        return jsonify({'ok': False, 'error': 'That version is no longer kept.'}), 404
    return jsonify({'ok': True, 'text': text, 'words': _wordcount(text)})


@app.route('/project/<pid>/history/<stamp>/restore', methods=['POST'])
def project_history_restore(pid, stamp):
    """Put an older version back — after keeping the current one.

    Restoring is itself a change that could be the mistake, so the text being
    replaced is snapshotted first (forced past the interval). Going back is
    always undoable by restoring the snapshot this just made.
    """
    load_project(pid)
    # the draft is snapshotted and replaced as one step: a save landing in
    # between was replaced without being kept
    with _manuscript_lock(pid) as still_mine:
        text = _write_restore(pid, stamp, still_mine)
    if text is _LOCK_LOST:
        return jsonify({'ok': False, 'error': _LOCK_LOST.replace(
            'this save waited; this text was kept in History instead',
            'the version was being put back; try again')}), 409
    if text is None:
        return jsonify({'ok': False, 'error': 'That version is no longer kept.'}), 404
    parsed = manuscript.parse_markdown(text, smartquotes=False)
    return jsonify({'ok': True, 'text': text, 'rev': _ms_rev(text),
                    'words': _wordcount(text),
                    'chapters': len(parsed['chapters']),
                    'snapshots': list_snapshots(pid)})


def _write_restore(pid, stamp, still_mine=lambda: True):
    """Put a version back, under `_manuscript_lock`; its text, None, or
    _LOCK_LOST when the lock was taken over before it wrote."""
    proj = load_project(pid)
    text = read_snapshot(pid, stamp)
    if text is None:
        return None
    current = _project_manuscript_text(proj, report_import=False)
    snapshot_manuscript(pid, current, reason='restore', force=True)
    # pages renamed since that version: place them by the name they have now.
    # The log replays every rename made after the version was kept, in order,
    # even when a new page has taken an old name since (bug hunt 32.6)
    designs = _page_designs(proj)
    kept = datetime.strptime(stamp, '%Y%m%d-%H%M%S')
    logged = set()
    for e in _rename_log(proj):
        logged.add(e['was'])
        try:
            at = datetime.fromisoformat(e['at'])
        except ValueError:
            continue
        if at >= kept and page_plan.readable(text):
            text = page_plan.rename(text, e['was'], e['now'], key=wrap_design.page_name)
    # renames from before the log: only where the old name is free
    for was, now in (proj.get('page_renames') or {}).items():
        if was in logged:
            continue
        if (isinstance(was, str) and isinstance(now, str) and page_plan.readable(text)
                and wrap_design.find_page(designs, now) is not None
                and wrap_design.find_page(designs, was) is None):
            text = page_plan.rename(text, was, now, key=wrap_design.page_name)
    if not still_mine():
        return _LOCK_LOST
    new_file = secure_filename(pid) + '.md'
    _atomic_write_text(os.path.join(PROJECT_MS_DIR, new_file), text)
    proj['manuscript_file'] = new_file
    proj['manuscript_type'] = 'markdown'
    proj['updated'] = datetime.now().isoformat(timespec='seconds')
    save_project_file(pid, proj)
    return text


@app.route('/project/<pid>/write/preview', methods=['POST'])
def project_write_preview(pid):
    try:
        import fitz
    except ImportError:
        return jsonify({'ok': False,
                        'error': 'pymupdf not installed - run: pip install pymupdf'})
    proj = load_project(pid)
    preset = _load_preset_or_default(proj.get('preset', ''))
    text = request.form.get('text', '')
    meta = {
        'title': proj.get('title', ''), 'subtitle': proj.get('subtitle', ''),
        'author': proj.get('author', ''),
        'year': proj.get('year', '') or str(datetime.now().year),
        'publisher': proj.get('publisher', ''),
        'language': epub.book_lang(proj),
        'front_matter': proj.get('front_matter', 'full'),
        'right_hand_starts': proj.get('right_hand_starts', True),
        'cover_image': '', 'cover_overlay': False, 'cover_color': 'light',
        'include_toc': False, 'smartquotes': proj.get('smartquotes', True),
        **{k: proj.get(k, True) for k in ON_FLAGS},
        **{k: proj.get(k, '') for k in matter.KEYS},
    }
    ms = manuscript.parse_markdown(text, smartquotes=meta['smartquotes'])
    fd, tmp = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    try:
        engine.build_pdf(ms, preset, tmp, meta)
        doc = fitz.open(tmp)
        images = []
        for page in doc:
            if len(images) >= 6:
                break
            pix = page.get_pixmap(matrix=fitz.Matrix(1.4, 1.4), alpha=False)
            images.append('data:image/png;base64,' +
                          base64.b64encode(pix.tobytes('png')).decode())
        total = doc.page_count
        doc.close()
        return jsonify({'ok': True, 'images': images, 'pages': total,
                        'chapters': len(ms['chapters']), 'words': _wordcount(text)})
    except Exception as exc:
        logging.error('manuscript preview failed: %s', traceback.format_exc())
        return jsonify({'ok': False, 'error': str(exc)})
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _style_problem(proj):
    """Why a book can't be built with its style, or ''. A missing style was a
    bare 404 page: a draft made before any style existed, or a book whose
    style has since been deleted."""
    style = proj.get('preset') or ''
    if not style:
        return 'This book has no style yet - pick one in its settings (Edit).'
    path = os.path.join(PRESET_DIR, secure_filename(style) + '.json')
    if not os.path.exists(path):
        return (f'This book’s style “{style}” is missing (deleted?) - pick another '
                'in its settings (Edit).')
    try:
        read_style(path)
    except DamagedFile as exc:
        return (f'This book’s style can’t be read: {exc} Repair it on the Styles page, '
                'or pick another style in its settings (Edit).')
    except OSError as exc:
        return f'This book’s style can’t be read: {os_problem(exc)}.'
    return ''


def _build_project(pid, proj):
    """Build a saved project in its own format(s) and record the result on it.

    Shared by Regenerate and Rebuild all, so the two can never build a book
    differently. Returns a dict: `error` is set when nothing usable came out
    (no manuscript, or the PDF failed) and the project is left untouched;
    `warnings` are things the writer should hear about on a build that did
    succeed — an EPUB that failed beside a good PDF, a press build that fell back.
    """
    err = _style_problem(proj)
    if err:
        return {'error': err}
    preset = load_preset(proj['preset'])
    raw, err = _project_source(proj)
    if err:
        return {'error': err}
    started = datetime.now().isoformat(timespec='microseconds')
    created = proj.get('created') or ''
    meta, cover_path = _project_meta(proj)
    # the cover as it is now, for every edition this build makes: Edit can
    # replace the file while the PDF is laying out, and the EPUB, which reads
    # it later, came out with the other cover
    snap = _snapshot_file(cover_path)
    try:
        if snap:
            meta = dict(meta, cover_image=snap)
        return _build_project_with(pid, proj, preset, raw, meta, cover_path, started, created)
    finally:
        if snap:
            try:
                os.remove(snap)
            except OSError:
                pass


def _snapshot_file(path):
    """A private copy of `path` (same extension) in the temp folder, or ''."""
    if not path or not os.path.isfile(path):
        return ''
    fd, snap = tempfile.mkstemp(suffix=os.path.splitext(path)[1] or '.img')
    os.close(fd)
    try:
        shutil.copyfile(path, snap)
        return snap
    except OSError:
        try:
            os.remove(snap)
        except OSError:
            pass
        return ''


def _build_project_with(pid, proj, preset, raw, meta, cover_path, started, created):
    """`_build_project`'s work, on the book as read at `started`."""
    ms_parsed = manuscript.parse_markdown(raw, smartquotes=meta.get('smartquotes', True))
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    base  = _slug_or_blank(meta['title']) or _slug_or_blank(proj.get('name')) or 'book'
    fmt   = proj.get('format', 'pdf')
    res = {'error': '', 'warnings': [], 'preset': preset, 'meta': meta,
           'cover_path': cover_path, 'ms_parsed': ms_parsed, 'fmt': fmt,
           'out_name': '', 'epub_name': '', 'screen_name': '', 'build_result': None,
           'page_count': 0}
    # an uploaded cover that has gone, or isn't a picture, was quietly left off
    cover_file = proj.get('cover_file') or ''
    if proj.get('cover_mode') == 'image' and cover_file:
        if not cover_path:
            res['warnings'].append(f'The cover picture “{cover_file}” is missing, so this book '
                                   'was built without a cover - upload it again on its Edit page.')
        elif not _cover_jpeg_size(cover_path):
            res['warnings'].append(f'The cover picture “{cover_file}” can’t be read as an image '
                                   '(damaged, or not a picture), so this book was built without '
                                   'a cover - upload it again on its Edit page.')

    if fmt in ('pdf', 'both'):
        res['out_name'] = _claim_out(f'{base}-{stamp}.pdf')
        try:
            res['build_result'] = engine.build_pdf(
                ms_parsed, preset, os.path.join(OUT_DIR, res['out_name']), meta,
                press=meta['press'])
            res['page_count'] = res['build_result']['page_count']
            if meta['press'] and res['build_result'].get('press_error'):
                res['warnings'].append(
                    'This book has colour in it, so it was built the normal way: '
                    + res['build_result']['press_error'])
        except Exception as exc:
            logging.error('PDF build failed: %s', traceback.format_exc())
            _drop_out(res['out_name'])
            return {'error': f'PDF build failed: {exc}'}
        res['screen_name'], warns = _screen_build(ms_parsed, preset, meta, base, stamp,
                                                  res['build_result'])
        res['warnings'].extend(warns)
    elif meta.get('screen_pdf'):
        # ebook only, with the screen PDF asked for: build it as well
        res['screen_name'], warns = _screen_build(ms_parsed, preset, meta, base, stamp)
        res['warnings'].extend(warns)

    if fmt in ('epub', 'both'):
        try:
            # claimed inside the try: a folder that refuses the file costs the
            # EPUB, not the PDF already built
            res['epub_name'] = _claim_out(f'{base}-{stamp}.epub')
            with _epub_cover(preset, meta) as emeta:
                epub.build_epub(ms_parsed, preset,
                                os.path.join(OUT_DIR, res['epub_name']),
                                _with_print_pages(emeta, res.get('build_result')))
                res['epub_cover_over'] = bool(emeta.get('cover_overflow'))
        except Exception as exc:
            logging.error('EPUB build failed: %s', traceback.format_exc())
            res['warnings'].append(f'EPUB build failed: {exc}')
            _drop_out(res['epub_name'])
            res['epub_name'] = ''
            res['epub_failed'] = True

    if not (res['out_name'] or res['epub_name'] or res['screen_name']):
        # nothing came out (an EPUB-only book whose EPUB failed): a failure,
        # and the book keeps the build date and downloads it had
        return dict(res, error='; '.join(res['warnings']) or 'The build made no files.')
    done = {'last_pdf': res['out_name'], 'last_epub': res['epub_name'],
            'last_screen_pdf': res['screen_name']}
    if res.get('epub_failed'):
        del done['last_epub']           # the last one that worked stays downloadable
    if res['page_count']:
        # the interior a printer binds, so a wrap sized from it gets the same
        # spine as Send to print (a proof's cover page is not a leaf)
        done['last_page_count'] = (res['build_result'].get('interior_pages')
                                   or res['page_count'])
    # into the book as it is now: it may have been saved while this built
    # (and only if this is still that book's newest edition)
    proj.update(_record_build(pid, done, started, created) or {})
    return res


# preflight rows about paper, trim and the printer: nothing to a screen PDF
_SCREEN_SKIP_CHECKS = {'Cover on page 1', 'Bleed', 'Art across the fold',
                       'Picture book pages', 'Page count'}


def _screen_build(ms, preset, meta, base, stamp, print_result=None):
    """The colour screen PDF beside a print one, when the book asks for it
    (#74 Phase 3): (file name, [warnings]) or ('', [a warning]). A failure
    here never costs the print PDF, which is already built.

    The screen edition's own preflight problems come back as warnings, less
    any the print PDF's preflight already shows: the results page only checks
    the print PDF, and the screen edition can differ from it - a page
    background drawn only on screen, say (bug hunt 30.4)."""
    if not meta.get('screen_pdf'):
        return '', []
    name = ''
    try:
        name = _claim_out(f'{base}-{stamp}-screen.pdf')
        result = engine.build_pdf(ms, preset, os.path.join(OUT_DIR, name), meta,
                                  screen=True)
    except Exception as exc:
        logging.error('Screen PDF build failed: %s', traceback.format_exc())
        _drop_out(name)
        return '', [f'The screen PDF could not be built: {exc}']
    shown = {(c['label'], c['detail'])
             for c in (_preflight(print_result, preset, 0) if print_result else [])
             if not c['ok']}
    warnings = [f'Screen PDF - {c["label"].strip()}: {c["detail"]}'
                for c in _preflight(result or {}, preset, 0)
                if not c['ok'] and c['label'].strip() not in _SCREEN_SKIP_CHECKS
                and (c['label'], c['detail']) not in shown]
    return name, warnings


@app.route('/project/<pid>/generate', methods=['POST'])
def project_generate(pid):
    proj = load_project(pid)
    res  = _build_project(pid, proj)
    if res['error']:
        flash(res['error'])
        return redirect(url_for('projects'))
    for w in res['warnings']:
        flash(w)

    page_count, build_result = res['page_count'], res['build_result']
    out_name, epub_name, preset = res['out_name'], res['epub_name'], res['preset']
    bound     = (build_result or {}).get('interior_pages') or page_count
    spec      = (print_spec(bound, preset, proj.get('print_retailer') or 'kdp',
                            proj.get('print_binding')) if page_count else None)
    preflight = (_preflight(build_result, preset, bound, proj.get('print_paper'),
                            proj.get('print_binding'), proj.get('print_retailer'))
                 if build_result else None)
    press     = _press_report(out_name, build_result)
    chapters  = len(res['ms_parsed']['chapters'])
    return render_template('result.html', out_name=out_name, epub_name=epub_name,
                           screen_name=res['screen_name'],
                           meta=res['meta'], preset=preset, preset_id=proj['preset'],
                           chapters=chapters, ms_path='',
                           ms_type=proj.get('manuscript_type', 'file'),
                           cover_path=res['cover_path'], from_project=pid, fmt=res['fmt'],
                           from_created=proj.get('created') or '',
                           spec=spec, preflight=preflight, press=press,
                           epub_preflight=_epub_preflight(
                               epub_name, res['ms_parsed'],
                               dict(res['meta'], cover_overflow=res.get('epub_cover_over')),
                               preset))


@app.route('/project/<pid>/rebuild', methods=['POST'])
def project_rebuild(pid):
    """One step of Rebuild all on /projects: build a project, answer in JSON.

    The page walks the projects one request at a time rather than building the
    whole shelf in one: a book with footnotes takes several passes, and a single
    request for ten of them would sit silent long enough to look hung.
    """
    try:
        proj = load_project(pid)
    except Exception:
        return jsonify(ok=False, error='This project could not be opened.')
    try:
        res = _build_project(pid, proj)
    except Exception as exc:                       # the batch must outlive one bad book
        logging.error('Rebuild failed: %s', traceback.format_exc())
        return jsonify(ok=False, error=f'Build failed: {exc}')
    if res['error']:
        return jsonify(ok=False, error=res['error'])
    # (an EPUB-only book that built nothing came back as an error above; one
    # whose screen PDF was made has built that, with the EPUB as a warning)
    issues = []
    if res['build_result']:
        issues += issue_rows(_preflight(res['build_result'], res['preset'],
                                        res['build_result'].get('interior_pages')
                                        or res['page_count'], proj.get('print_paper'),
                                        proj.get('print_binding'), proj.get('print_retailer')))
    if res['epub_name']:
        issues += issue_rows(_epub_checks(os.path.join(OUT_DIR, res['epub_name']),
                                          res['ms_parsed'], res['meta'], res['preset']))
    # the same press check Regenerate shows: a press-ready PDF with live
    # transparency went green here and red there
    issues += issue_rows(_press_report(res['out_name'], res['build_result']) or [])
    # The card's download links as the book now stores them: an edition the
    # build no longer makes (Screen PDF switched off in another tab) has had
    # its file name cleared, and its link has to go with it.
    stored = {k: proj.get(f) or '' for k, f in (('pdf', 'last_pdf'),
                                                 ('screen', 'last_screen_pdf'))}
    return jsonify(
        ok=True, pages=res['page_count'], warnings=res['warnings'],
        issues=[f"{c['label'].strip()}: {c['detail']}" for c in issues],
        pdf=url_for('download', fn=res['out_name']) if res['out_name'] else '',
        epub=url_for('download', fn=res['epub_name']) if res['epub_name'] else '',
        screen=url_for('download', fn=res['screen_name']) if res.get('screen_name') else '',
        shelf={k: url_for('download', fn=v) if v else '' for k, v in stored.items()},
        thumb=url_for('project_thumb', pid=pid) if res['out_name'] else '')


def _project_source(proj):
    """A project's manuscript as Markdown: `(raw, '')`, or `('', reason)` if unreadable."""
    ms_type = proj.get('manuscript_type', 'file')
    ms_file = proj.get('manuscript_file', '')
    raw = None

    if ms_type == 'sample':
        raw = open(SAMPLE, encoding='utf-8').read()
    elif ms_file:
        ms_path = os.path.join(PROJECT_MS_DIR, ms_file)
        if not os.path.exists(ms_path):
            return '', 'Manuscript file not found — please replace it via Edit.'
        if ms_file.lower().endswith('.docx'):
            try:
                raw = manuscript.import_docx(ms_path)
            except Exception as exc:
                logging.error('docx import failed: %s', traceback.format_exc())
                return '', f'Could not read the Word file: {exc}'
        else:
            raw = _read_text_file(ms_path)

    if not raw:
        return '', 'No manuscript found for this project.'
    return raw, ''


def _project_meta(proj):
    """The build meta for a saved project, and the cover image path it points at."""
    cover_mode = proj.get('cover_mode', 'none')
    cover_path = ''
    cover_file = proj.get('cover_file', '')
    # "No cover" keeps the uploaded file (so switching back needs no re-upload)
    # but must not use it — the engine sets any cover_image it is handed as page 1.
    if cover_file and cover_mode not in ('none', 'wrap'):
        cp = os.path.join(PROJECT_MS_DIR, cover_file)
        if os.path.exists(cp):
            cover_path = cp
    # A wrap design (#72) is the cover: its front panel, rendered, stands in for
    # uploaded art everywhere one page of cover is wanted - page 1, the ebook,
    # the store listing - with no title overlay, as the design carries its own.
    wrap_cover = cover_mode == 'wrap'
    if wrap_cover:
        cover_path = _wrap_front_path(proj)
        cover_mode = 'image' if cover_path else 'none'

    meta = {
        'title':            proj.get('title', ''),
        'subtitle':         proj.get('subtitle', ''),
        'author':           proj.get('author', ''),
        'year':             proj.get('year', '') or str(datetime.now().year),
        'publisher':        proj.get('publisher', ''),
        'language':         epub.book_lang(proj),
        'front_matter':     proj.get('front_matter', 'full'),
        'right_hand_starts': proj.get('right_hand_starts', True),
        'cover_image':   cover_path,
        'cover_overlay': proj.get('cover_overlay', False) and not wrap_cover,
        'cover_color':   proj.get('cover_color', 'light'),
        'cover_mode':       cover_mode,
        'cover_template':   proj.get('cover_template', ''),
        'cover_template_data': (load_cover_template(proj.get('cover_template', ''))
                                if cover_mode == 'designed' else None),
        'cover_collection': proj.get('cover_collection', ''),
        'cover_kicker':     proj.get('cover_kicker', ''),
        'cover_accent':     proj.get('cover_accent', ''),
        'cover_epigraph':   proj.get('cover_epigraph', ''),
        'cover_studio':     proj.get('cover_studio', ''),
        'include_toc':   proj.get('include_toc', False),
        'smartquotes':   proj.get('smartquotes', True),
        'screen_pdf':    proj.get('screen_pdf', False),
        'bleed':         proj.get('bleed', False),
        'page_designs':  _page_designs(proj),
        **{k: proj.get(k, True) for k in ON_FLAGS},
        'press':         proj.get('press', False),
        # a colour paper under Send to print makes the press PDF a colour one
        'colour_interior': _colour_paper(proj.get('print_paper')),
        # a picture book's own checks (#75b-2): its page count, and pictures
        # across the fold of a paperback's spreads
        'picture_book':  bool(proj.get('picture_book')),
        'print_binding': proj.get('print_binding') or PRINT_DEFAULTS['print_binding'],
        'ebook_layout':  ebook_layout(proj),
        **{k: proj.get(k, '') for k in matter.KEYS},
    }
    return meta, cover_path


# How a book's ebook is laid out (#75c): 'fixed' is page by page (a picture
# book's), 'flow' the reflowable text every other book has. A book that never
# chose ('' or no key) is page by page when it is a picture book made of page
# designs. The flag alone isn't enough: in 1.13 it was only a print check, so a
# picture book written as text and figures, with no designs, would otherwise
# get an ebook holding nothing but its cover.
EBOOK_LAYOUTS = ('', 'fixed', 'flow')


def ebook_layout(proj):
    chosen = proj.get('ebook_layout', '')
    if chosen in ('fixed', 'flow'):
        return chosen
    designs = _page_designs(proj)
    if not (proj.get('picture_book') and designs):
        return 'flow'
    # and only when the manuscript places one: a draft design saved but not
    # placed turned a book of text and figures into an ebook of nothing but
    # its cover (bug hunt 32.7)
    try:
        text = _project_manuscript_text(proj, report_import=False, save_images=False)
        placed = any(it['kind'] == 'page' and wrap_design.find_page(designs, it['src'])
                     for it in page_plan.split(text))
    except Exception:
        placed = False
    return 'fixed' if placed else 'flow'


# ------------------------------------------------------------ send to print
# What a project remembers for its print package. The wrap's own allowances
# (turn-in, hinge, board, flap) stay at the house defaults; the cover editor's
# wrap export is still the place to hand-tune them.
PRINT_DEFAULTS = {
    'print_retailer': 'kdp', 'print_binding': 'paperback', 'print_paper': 'white',
    'print_blurb': '', 'print_flap_blurb': '', 'print_flap_bio': '',
    'print_back_file': '', 'print_back_w': 1.5, 'print_back_y': 0.4,
}
_WRAP_SUFFIX = {'paperback': '-cover-wrap', 'hardcover': '-case-wrap', 'jacket': '-jacket'}

# The two shapes a handoff package comes in. 'print' is #65 — the two PDFs a
# printer takes, flat in the folder. 'publish' (#67) adds the ebook edition and
# sorts everything into print/ and ebook/, so the two uploads can't get mixed up.
PACKAGE_SCOPES = ('print', 'publish')


def _art_resolution_check(res, w_in, h_in):
    """The check row for uploaded cover art at the size the wrap needs it.

    Flagged, never enforced, like every other row here — a writer may know the
    art is a placeholder, and a printer may take 250 dpi without complaint. But
    it says the number, because "looks fine on screen" is exactly how soft
    covers get printed.
    """
    size = f'{w_in:g}×{h_in:g}" front panel with bleed'
    if not res:
        return {'label': 'Cover art', 'ok': False,
                'detail': ('This picture can’t be read (damaged, or not an image), so it is '
                           'left off the cover — upload it again. It needs to be at least '
                           f'{int(round(w_in * 300))}×{int(round(h_in * 300))} px for the '
                           f'{size}')}
    px, need = res['px'], res['need']
    if res['ok']:
        return {'label': 'Cover art', 'ok': True,
                'detail': (f'{px[0]}×{px[1]} px — {res["dpi"]} dpi across the {size} '
                           f'(needs {need[0]}×{need[1]})')}
    return {'label': 'Cover art', 'ok': False,
            'detail': (f'{px[0]}×{px[1]} px is {res["dpi"]} dpi across the {size} — '
                       f'{"well under" if res["soft"] else "under"} the {res["want_dpi"]} dpi '
                       f'print wants, so it will print soft. '
                       f'Ask for {need[0]}×{need[1]} px or larger.')}


def _wrap_warnings(res, glyphs=None):
    """What a built wrap's result says went wrong in it - copy cut short, letters
    its fonts don't have - for Cover Studio and Send to print alike."""
    out = []
    for where in res.get('overflow', []):
        foot = {'back cover': 'the barcode area or the edge of the panel',
                'front cover': 'the footer, so its last lines are left off'}.get(
                    where, 'the bottom of the flap')
        out.append(f'The {where} copy is too long to fit: it runs past {foot}. '
                   'Shorten it.')
    glyphs = res.get('glyphs_missing') if glyphs is None else glyphs
    if glyphs:
        out.append('The cover\u2019s fonts have no letters for '
                   + ' '.join(glyphs[:20])
                   + ' - those print blank. Pick a cover font that has them.')
    return out


def _back_image_check(res, w_in):
    """The check row for the back-cover photo or logo, placed `w_in` wide."""
    if not res:
        return {'label': 'Back-cover picture', 'ok': False,
                'detail': ('The back-cover picture can’t be read (damaged, or not an '
                           'image), so it is left off the wrap — upload it again')}
    px, need = res['px'], res['need']
    if res['ok']:
        return {'label': 'Back-cover picture', 'ok': True,
                'detail': f'{px[0]}×{px[1]} px — {res["dpi"]} dpi at {w_in:g}" wide'}
    return {'label': 'Back-cover picture', 'ok': False,
            'detail': (f'{px[0]}×{px[1]} px prints at {res["dpi"]} dpi at {w_in:g}" wide, '
                       f'under the {res["want_dpi"]} dpi print wants, so it will print soft. '
                       f'Use one of {need[0]}×{need[1]} px or larger, or place it smaller')}


def _wrap_meta(meta, p):
    """A book's meta plus what only its wrap prints - the back-cover copy, the
    flaps, the author photo - from its Send to print settings `p`."""
    back = ''
    if p['print_back_file']:
        # a project file is editable by hand; this is the one print setting
        # that becomes a path, so it is read as a bare filename
        bp = os.path.join(PROJECT_MS_DIR,
                          secure_filename(os.path.basename(p['print_back_file'])))
        back = bp if os.path.exists(bp) else ''
    return dict(meta,
                cover_blurb=p['print_blurb'],
                cover_jacket_blurb=p['print_flap_blurb'],
                cover_author_bio=p['print_flap_bio'],
                cover_back_image=back,
                cover_back_image_w=_f(p, 'print_back_w', 1.5),
                cover_back_image_y=_f(p, 'print_back_y', 0.4))


class PrintPackageError(ValueError):
    """A reason the package can't be built that the writer can fix in Edit."""


def build_print_package(proj, scope='print'):
    """Build everything a printer wants for a project and zip it into OUT_DIR.

    The order is the point: the interior is set first, press-ready and without
    its cover, and *its* page count sizes the spine — so the wrap can never be
    cut for a different book than the one inside it. Checks are collected, not
    enforced: a printer other than the one picked may accept what we flag.

    With ``scope='publish'`` the same build also emits the ebook edition (#67):
    the EPUB and the store-listing cover JPG, in an ``ebook/`` folder beside
    ``print/``. Both editions come out of the one parse and the one cover
    rasterisation, so the paperback and the Kindle file cannot drift apart.
    """
    publish = scope == 'publish'
    p = {**PRINT_DEFAULTS, **{k: proj[k] for k in PRINT_DEFAULTS if k in proj}}
    err = _style_problem(proj)
    if err:
        raise PrintPackageError(err)
    preset = load_preset(proj['preset'])
    raw, err = _project_source(proj)
    if err:
        raise PrintPackageError(err)
    meta, _ = _project_meta(proj)
    tpl = meta.get('cover_template_data')
    # A wrap design (#72) is the whole wrap, laid out by the writer; it is built
    # as designed, at this interior's page count, rather than around a front.
    design = proj.get('wrap_design') if proj.get('cover_mode') == 'wrap' else None
    # Two kinds of cover reach a printer. A designed one paints the front panel
    # from its template; uploaded art *is* the front panel and the rest of the
    # wrap is built around it (#66). A book with no cover at all has nothing to
    # wrap the block in, and that is the only refusal left.
    art = '' if design else engine._front_art(meta)
    if not design and not art and (meta.get('cover_mode') != 'designed' or not tpl):
        raise PrintPackageError(
            f'{"Send to publish" if publish else "Send to print"} needs a cover — '
            'pick a cover template under Cover, or upload your own cover art.')
    if art:
        tpl = engine.image_wrap_template(art)

    ms = manuscript.parse_markdown(raw, smartquotes=meta.get('smartquotes', True))
    # slugify falls back to 'style', which is right for a preset and wrong on
    # every file in a print package — a title with no ASCII in it (Тайга) would
    # ship as style-interior.pdf. Fall through the project name to 'book'.
    base = (_slug_or_blank(meta['title']) or _slug_or_blank(proj.get('name', ''))
            or 'book')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    retailer = p['print_retailer'] if p['print_retailer'] in WRAP_RETAILERS else 'kdp'
    binding = p['print_binding'] if p['print_binding'] in _WRAP_SUFFIX else 'paperback'
    paper = p['print_paper'] if p['print_paper'] in _PAPER else 'white'

    # A publish package keeps the two editions in their own folders; a print
    # package stays flat, which is what a printer's upload form expects.
    pdir = 'print/' if publish else ''
    edir = 'ebook/'

    # named, so a start after a forced close can find and remove one this
    # process never got to (_sweep_stale)
    work = tempfile.mkdtemp(prefix=PACKAGE_WORK_PREFIX)
    try:
        files = {}
        if art:
            # The uploaded art as it is now, for every file in the package: Edit
            # can replace it at the same path while the interior lays out, and
            # the wrap and the listing JPG came out with two different covers.
            snap = os.path.join(work, 'cover-art' + (os.path.splitext(art)[1] or '.img'))
            shutil.copyfile(art, snap)
            art = snap
            meta = dict(meta, cover_image=snap)
            tpl = engine.image_wrap_template(art)
        interior = os.path.join(work, f'{base}-interior.pdf')
        built = engine.build_pdf(ms, preset, interior, dict(meta), press=True)
        pages = built['page_count']
        files[pdir + os.path.basename(interior)] = interior

        checks = _preflight(built, preset, pages, paper, binding, retailer)
        # the inside margin the printer wants at this length: the regular build's
        # print spec showed it, and the package that is actually uploaded didn't
        # (a book under the table's shortest length - which the page-count
        # check fails - is held to its first row rather than to nothing)
        table = _INGRAM_MARGINS if retailer == 'ingramspark' else _KDP_MARGINS
        need = (_min_inside(max(pages, table[0][0]), table)
                if retailer != 'generic' else None)
        if need:
            inside = float(preset['margins']['inside'])
            checks.append({'label': 'Inside margin', 'ok': inside >= need - 1e-6, 'detail': (
                f'{inside:g}" — {WRAP_RETAILERS[retailer]["label"]} asks for at least '
                f'{need:g}" at {pages} pages' + ('' if inside >= need - 1e-6 else
                ': widen it in the style, or text may run into the binding'))})
        if built.get('press_error'):
            checks.insert(0, {
                'label': 'Press-ready', 'ok': False,
                'detail': ('This book has colour in it, so the interior was built as an '
                           'RGB PDF (still without links or live form fields): '
                           + built['press_error'])})
        press = (engine.press_check(interior, colour=bool(built.get('colour')))
                 if built.get('press') else None)

        dims = _wrap_dims({'wrap_retailer': retailer, 'wrap_binding': binding,
                           'wrap_paper': paper,
                           'wrap_trim_w': preset['trim']['w'],
                           'wrap_trim_h': preset['trim']['h']}, pages)
        wmeta = _wrap_meta(meta, p)
        # The faces page 1 of the book is set in, so the wrap's front matches it:
        # the preset's for uploaded art, the template's own (falling back to the
        # preset's, as page 1 does) for a designed cover.
        wrap = os.path.join(work, base + _WRAP_SUFFIX[binding] + '.pdf')
        if design:
            # The front for the listing JPG and the EPUB, cut from this wrap: the
            # book's cached front was sized from the last build's page count
            # (the spine moves a sheet-anchored picture against the panel), and
            # a cache that failed to refresh left the book with no cover at all.
            fresh = os.path.join(work, 'wrap-front.jpg')
            try:
                wrap_design.render_front(
                    design, {k: v for k, v in dims.items() if k != 'warnings'}, fresh)
                meta = dict(meta, cover_image=fresh, cover_mode='image')
            except Exception:
                logging.exception('Rendering the wrap design front for the package failed')
                meta = dict(meta, cover_image='', cover_mode='none')
            g = engine.wrap_geometry(dims)
            wrap_design.build_pdf(design, dims, wrap, meta)
            wres = wrap_design.summary(g, design)
            checks += _missing_checks(design_missing=wrap_design.missing(design))
            # what the designer warned of when it was saved: a bad ISBN prints
            # no bars, and a short bleed a white sliver
            for w in wrap_design.print_warnings(design, g):
                checks.append({'label': 'Cover design', 'ok': False, 'detail': w})
            for w in _wrap_warnings({}, wrap_design.glyphs_missing(design)):
                checks.append({'label': 'Cover lettering', 'ok': False, 'detail': w})
            # every picture measured at the size it is placed at, bleed included
            for path, w_in, h_in in wrap_design.placed_images(design, g):
                row = _art_resolution_check(engine.image_cover_check(path, w_in, h_in),
                                            w_in, h_in)
                row['label'] = f'Picture: {os.path.basename(path)}'
                checks.append(row)
            if wres['spine_text'] and not g['spine_text']:
                checks.append({'label': 'Spine text', 'ok': False, 'detail': (
                    f'Your design has spine text, but {pages} pages is under '
                    f'{WRAP_RETAILERS[retailer]["label"]}’s minimum of '
                    f'{WRAP_RETAILERS[retailer]["spine_text_min"]} — take it off in the '
                    'Wrap designer, or the printer may refuse the cover')})
        else:
            cf = (engine.image_cover_fonts(preset) if art else
                  engine._register_cover_fonts(tpl, engine.register_fonts(preset)))
            wres = engine.build_cover_wrap(tpl, cf, wmeta, dims, wrap)
            # copy cut short and letters the fonts lack: Cover Studio shows
            # them, and the package is where they cost a print run
            for w in _wrap_warnings(wres):
                checks.append({'label': 'Cover lettering' if 'letters' in w else 'Cover copy',
                               'ok': False, 'detail': w})
            if not art:
                checks += _missing_checks(cover_fonts=engine.cover_fonts_missing(tpl),
                                          cover_art=engine.cover_art_missing(tpl))
        files[pdir + os.path.basename(wrap)] = wrap
        if WRAP_RETAILERS[retailer].get('cover_cmyk'):
            # The wrap is drawn in RGB (uploaded art as it came, the template's
            # colours as set) and there is no ICC profile here to convert it
            # honestly, so the press check on the interior says nothing about it.
            rgb = engine.rgb_usage(wrap)
            if rgb and any(rgb):
                checks.append({'label': 'Cover colour', 'ok': False, 'detail': (
                    f'The cover wrap is in RGB ({rgb[1]} RGB picture(s), {rgb[0]} RGB '
                    f'colour settings), and {WRAP_RETAILERS[retailer]["label"]} asks for '
                    'CMYK covers. Convert the wrap to CMYK (US Web Coated SWOP v2 or '
                    'their recommended profile) in a tool like Acrobat or Affinity '
                    'Publisher before uploading, or the printer’s own conversion may '
                    'shift its colours')})
            # the interior's press check never sees the wrap (bug hunt 42.5)
            see_through = engine.live_transparency(wrap)
            if see_through:
                checks.append({'label': 'Cover transparency', 'ok': False, 'detail': (
                    f'The cover wrap has live transparency ({see_through} see-through '
                    f'layer(s) or picture(s) - an opacity under 100%, or a picture with '
                    f'a transparent background), and {WRAP_RETAILERS[retailer]["label"]} '
                    'asks for a flattened PDF/X-1a cover. Flatten it in Acrobat or '
                    'Affinity Publisher when you convert it to CMYK')})
        for w in dims['warnings']:
            checks.append({'label': 'Cover wrap', 'ok': False, 'detail': w})

        # Uploaded art is the one thing in the package whose quality we cannot
        # set: a file that looked crisp on screen can print soft, and the only
        # place that shows is the printed copy. Measured against the rectangle
        # the wrap actually asks it to fill, bleed included.
        art_res = None
        if art:
            aw, ah = engine.front_art_size(engine.wrap_geometry(dims))
            art_res = engine.image_cover_check(art, aw, ah)
            checks.append(_art_resolution_check(art_res, aw, ah))
        # the author photo or logo on the back is printed art too, placed at the
        # width set under Send to print (a design measures its own pictures)
        back = '' if design else wmeta.get('cover_back_image')
        if not design and not back and p.get('print_back_file'):
            # set under Send to print, but the file has gone: the wrap prints
            # without it, which nobody would notice until the proof came back
            checks.append({'label': 'Back-cover picture', 'ok': False,
                           'detail': ('The back-cover picture set under Send to print ('
                                      + os.path.basename(str(p['print_back_file']))
                                      + ') is missing, so it is left off the wrap - '
                                      'upload it again or clear it')})
        if back:
            placed = wres.get('back_image_in')
            if placed:
                # at the size the wrap drew it: a width wider than the panel
                # is fitted inside it, and prints sharper than asked
                bw, bh = placed
                res = engine.image_cover_check(back, bw, bh)
            else:
                bw = max(float(wmeta.get('cover_back_image_w') or 1.5), 0.25)
                res = engine.image_cover_check(back, bw, bw)
                if res:
                    bh = bw * res['px'][1] / float(res['px'][0])
                    res = engine.image_cover_check(back, bw, bh)
            checks.append(_back_image_check(res, bw))
        if not wres['spine_text'] and not design:
            thin = engine.wrap_geometry(dims)['spine_text']    # allowed, but no room
            checks.append({'label': 'Spine text', 'ok': True,
                           'detail': ('Left off — at ' + f'{dims["spine_w"]:.3f}' + '" the spine '
                                      'is too thin for type to fit inside its safe margins'
                                      if thin else
                                      f'Left off — {pages} pages is under '
                                      f'{WRAP_RETAILERS[retailer]["label"]}’s minimum of '
                                      f'{WRAP_RETAILERS[retailer]["spine_text_min"]}')})

        # One rasterisation serves both editions: the file the writer uploads to
        # a store listing is byte-for-byte the cover inside the EPUB.
        front = os.path.join(work, f'{base}-cover.jpg' if publish
                             else f'{base}-front-cover.jpg')
        cover_jpg = ''
        try:
            _cover_page_jpeg(preset, meta, front)
            cover_jpg = front
            files[(edir if publish else '') + os.path.basename(front)] = front
        except Exception as exc:
            logging.exception('front cover JPG for the print package failed')
            checks.append({'label': 'Front cover image', 'ok': False,
                           'detail': (f'Could not render the store-listing JPG ({exc_words(exc)}) — '
                                      'the interior and wrap are unaffected')})

        epub_checks = None
        ebook_built = False
        cover_px = _cover_jpeg_size(cover_jpg) if cover_jpg else None
        if publish:
            ebook = os.path.join(work, f'{base}.epub')
            # Always the rendered JPG, and '' when it would not render — never the
            # project's own cover art. On a designed cover that art is the
            # *background plate* the template is drawn over: no title, no author.
            # Letting it through here would put a coverless-looking image on a shop
            # listing under a row that says the ebook has no cover at all. On an
            # uploaded cover (#66) the raw file is closer to a cover, but it is
            # still the one without the title overlay and uncropped to the trim —
            # the rasterised page is the cover this book has, so it is the only
            # thing that ships.
            emeta = _with_print_pages(dict(meta, cover_image=cover_jpg), built)
            try:
                epub.build_epub(ms, preset, ebook, emeta)
                files[edir + os.path.basename(ebook)] = ebook
                ebook_built = True
                epub_checks = _epub_checks(ebook, ms, emeta, preset)
                if epub_checks is None:
                    # The ebook ships either way; what it must not do is ship with
                    # the checks card simply missing, as if nothing were outstanding.
                    epub_checks = [{
                        'label': 'Ebook checks', 'ok': False,
                        'detail': ('The ebook could not be checked — it is in this '
                                   'package, but nothing here vouches for it')}]
                if not cover_jpg:
                    epub_checks.append({
                        'label': 'Ebook cover', 'ok': False,
                        'detail': ('The cover image could not be rendered, so the EPUB '
                                   'was built without one — shops want a cover')})
            except Exception as exc:
                logging.exception('EPUB for the publish package failed')
                checks.insert(0, {
                    'label': 'Ebook', 'ok': False,
                    'detail': (f'The EPUB could not be built ({exc_words(exc)}) — the print files '
                               'in this package are unaffected')})

        info = {
            # `publish` is what was asked for; `ebook` is what came out. Only the
            # second may promise an ebook edition on the page or the sheet.
            'scope': scope, 'publish': publish, 'ebook': ebook_built,
            'cover_kind': 'wrap' if design else ('image' if art else 'designed'),
            'cover_label': ('Wrap design' if design else 'Uploaded art' if art
                            else (tpl.get('name') or meta.get('cover_template') or 'Designed')),
            'cover_art': art_res,
            'epub': (sorted(epub_checks, key=lambda c: c['ok']) if epub_checks
                     else epub_checks),
            'cover_px': cover_px, 'cover_jpg': bool(cover_jpg),
            'ebook_fixed': fixed_epub.wanted(meta),
            'title': meta['title'] or proj.get('name', ''), 'author': meta['author'],
            'retailer': retailer, 'retailer_label': WRAP_RETAILERS[retailer]['label'],
            'binding': binding, 'paper_label': _PAPER[paper]['label'],
            'trim_w': preset['trim']['w'], 'trim_h': preset['trim']['h'],
            'pages': pages, 'wrap': wres, 'bleed': dims['bleed'],
            'press_ready': bool(built.get('press')),
            'colour': bool(built.get('colour')),
            'interior_bleed': bool(built.get('bleed')),
            'checks': sorted(checks, key=lambda c: c['ok']), 'press': press,
        }
        spec_name = 'PUBLISH-SPEC.txt' if publish else 'PRINT-SPEC.txt'
        spec = os.path.join(work, spec_name)
        with open(spec, 'w', encoding='utf-8') as f:
            f.write(_print_spec_text(info, sorted(files) + [spec_name]))
        files[spec_name] = spec

        import zipfile
        folder = f'{base}-{scope}'
        zip_name = _claim_out(f'{folder}-{stamp}.zip')
        # written beside its name and moved onto it whole: a forced close
        # mid-compression left a broken ZIP under the final name
        final = os.path.join(OUT_DIR, zip_name)
        part = final + PACKAGE_PART
        try:
            with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED) as z:
                for name, path in files.items():
                    z.write(path, f'{folder}/{name}')
            # retried while OneDrive or a scanner holds the name a moment, as
            # the PDF and EPUB are: one failure threw the finished ZIP away
            engine._replace_retrying(part, final)
        except BaseException:
            for leftover in (part, final):
                with contextlib.suppress(OSError):
                    os.remove(leftover)
            raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

    info['zip_name'] = zip_name
    info['files'] = sorted(files)
    return info


_BINDING_LABEL = {'paperback': 'Paperback (perfect bound)',
                  'hardcover': 'Hardcover (case laminate)',
                  'jacket': 'Dust jacket'}

_UPLOAD_STEPS = {
    'kdp': [
        'In KDP, open the book’s Paperback (or Hardcover) Content page.',
        'Manuscript: upload the interior PDF.',
        'Book Cover: choose “Upload a cover you already have” and upload the wrap PDF.',
        'Make sure the trim size and paper type in KDP match this sheet — the spine was '
        'worked out from them.',
        'Launch the Previewer, fix anything it flags, and order a proof copy before '
        'you publish.',
    ],
    'ingramspark': [
        'In IngramSpark, set up the print title with the trim, binding and paper on '
        'this sheet.',
        'Upload the interior PDF as the interior file and the wrap PDF as the cover file.',
        'Generate IngramSpark’s cover template for this page count and check the spine '
        'width against it.',
        'Approve the eProof, then order a printed proof before release.',
    ],
    'generic': [
        'Send the interior PDF and the wrap PDF as separate files.',
        'Check the spine width and bleed against your printer’s own cover template for '
        'this page count.',
        'Order a printed proof before a full run.',
    ],
}


# Where the ebook half of a publish package goes. Keyed by the same retailer
# setting as the print half: both shops sell print and ebooks, and a writer who
# picked one for the paperback means the same one for the Kindle edition.
_EBOOK_STEPS = {
    'kdp': [
        'In KDP, open the book’s Kindle eBook Content page (a separate listing '
        'from the paperback, linked to it afterwards).',
        'Manuscript: upload the EPUB. KDP converts it; do not upload the print PDF.',
        'Kindle eBook Cover: choose “Upload a cover you already have” and upload '
        'the cover JPG.',
        'Use the Previewer to read a few chapters, the contents and the notes on a '
        'phone-sized screen before you publish.',
    ],
    'ingramspark': [
        'In IngramSpark, add an eBook format to the title (or set one up alongside '
        'the print title so the two share metadata).',
        'Upload the EPUB as the eBook file and the cover JPG as the eBook cover.',
        'IngramSpark validates the EPUB on upload — the checks on this sheet are the '
        'same ones, run before you got there.',
        'Approve the eProof before release.',
    ],
    'generic': [
        'The EPUB is a standard EPUB 3 file: Apple Books, Kobo, Google Play Books, '
        'Draft2Digital and Smashwords all take it as it is.',
        'Upload the cover JPG wherever the shop asks for a cover image.',
        'Read a few chapters in a real reader app before release.',
    ],
}


def _print_spec_text(info, names):
    """The plain-text sheet that travels in the package, for whoever uploads it."""
    w = info['wrap']
    lines = [
        f'{info["title"]}' + (f' — {info["author"]}' if info['author'] else ''),
        ('Publish package from Typeset Studio' if info.get('publish')
         else 'Print package from Typeset Studio'),
        '',
        'SPEC',
        f'  Printer      {info["retailer_label"]}',
        f'  Binding      {_BINDING_LABEL[info["binding"]]}',
        f'  Trim         {info["trim_w"]:g} x {info["trim_h"]:g} in',
        f'  Pages        {info["pages"]}' + (
            f' (bound as {bound_pages(info["retailer"], info["pages"])}: '
            + ('IngramSpark adds its barcode page' + (', after a blank,'
               if info['pages'] % 2 == 0 else '') + ' at the end; the spine is sized for it)'
               if info['retailer'] == 'ingramspark' else 'a blank backs the last page)')
            if bound_pages(info['retailer'], info['pages']) != info['pages'] else ''),
        f'  Paper        {info["paper_label"]}',
        f'  Spine        {w["spine_w"]:.4f} in',
        f'  Cover wrap   {w["wrap_w"]:g} x {w["wrap_h"]:g} in (bleed {info["bleed"]:g} in)',
        f'  Spine text   {"yes" if w["spine_text"] else "no (too few pages)"}',
        f'  Cover        {info.get("cover_label", "Designed")}'
        + (f' ({info["cover_art"]["px"][0]}x{info["cover_art"]["px"][1]} px, '
           f'{info["cover_art"]["dpi"]} dpi on the front panel)'
           if info.get('cover_art') else ''),
        f'  Interior     ' + ('ordinary RGB — see checks' if not info['press_ready'] else
                              'press-ready colour (black text single-ink, no cover; choose '
                              'the colour ink when you upload)' if info.get('colour') else
                              'press-ready (single-ink black, no cover)'),
        f'  Bleed        ' + ('yes, 0.125 in on the outer edge, top and bottom (choose '
                              '"bleed" when you upload the interior)'
                              if info.get('interior_bleed') else 'no (choose "no bleed" when '
                              'you upload the interior)'),
    ]
    if info.get('ebook'):
        px = info.get('cover_px')
        lines.append('  Ebook        EPUB 3, fixed layout (page by page, words as live '
                     'text) — one file for every shop' if info.get('ebook_fixed') else
                     '  Ebook        EPUB 3, reflowable — one file for every shop')
        lines.append(f'  Ebook cover  {px[0]}x{px[1]} px JPEG' if px else
                     '  Ebook cover  not rendered — see checks')
    lines += ['', 'FILES']
    lines += [f'  {n}' for n in names]
    if any(n.endswith('.jpg') for n in names):
        lines += ['', 'The cover JPG is the store-listing and marketing image, and it is '
                      'the cover inside the EPUB as well; printers only need the two PDFs.'
                  if info.get('ebook') else
                  'The front-cover JPG is for store listings and marketing; printers '
                  'only need the two PDFs.']
    rows = info['checks'] + (info['press'] or [])
    issues = issue_rows(rows)
    lines += ['', f'CHECKS ({len(issues)} to look at)' if issues else 'CHECKS (all clear)']
    for c in rows:
        mark = 'ok' if c['ok'] else ('--' if c.get('note') else '!!')
        lines.append(f'  [{mark}] {c["label"].strip()}: {c["detail"]}')
    if info.get('epub'):
        eissues = issue_rows(info['epub'])
        lines += ['', f'EBOOK CHECKS ({len(eissues)} to look at)' if eissues
                  else 'EBOOK CHECKS (all clear)']
        for c in info['epub']:
            mark = 'ok' if c['ok'] else ('--' if c.get('note') else '!!')
            lines.append(f'  [{mark}] {c["label"].strip()}: {c["detail"]}')
    lines += ['', 'UPLOADING THE PRINT EDITION' if info.get('ebook') else 'UPLOADING']
    lines += [f'  {i}. {s}' for i, s in enumerate(_UPLOAD_STEPS[info['retailer']], 1)]
    if info.get('ebook'):
        steps = _EBOOK_STEPS[info['retailer']]
        if not info.get('cover_jpg'):
            # no JPG in the package: don't send the writer looking for one
            steps = [s for s in steps if 'cover JPG' not in s] + [
                'The cover image could not be rendered (see the checks), so there is no '
                'cover JPG here and the EPUB has none: add a cover in the shop before you '
                'publish.']
        lines += ['', 'UPLOADING THE EBOOK EDITION']
        lines += [f'  {i}. {s}' for i, s in enumerate(steps, 1)]
    return '\n'.join(lines) + '\n'


@app.route('/project/<pid>/print-package', methods=['POST'])
def project_print_package(pid):
    proj = load_project(pid)
    scope = request.form.get('scope', 'print')
    if scope not in PACKAGE_SCOPES:
        scope = 'print'
    started = datetime.now().isoformat(timespec='microseconds')
    created = proj.get('created') or ''
    # The page this came from names the book it showed: a results tab or shelf
    # left open across a delete + a new book that took the same ID would
    # otherwise package the new book under the old one's title.
    sent = request.form.get('created')
    if sent is not None and sent != created:
        flash('That page was for a book that has since been deleted or replaced, '
              'so nothing was packaged. Here is the shelf as it is now.')
        return redirect(url_for('projects'))
    try:
        info = build_print_package(proj, scope)
    except PrintPackageError as exc:
        flash(str(exc))
        return redirect(url_for('project_edit', pid=pid))
    except Exception as exc:
        logging.error('print package failed: %s', traceback.format_exc())
        flash(f'{"Publish" if scope == "publish" else "Print"} package failed: '
              f'{exc_words(exc)}')
        return redirect(url_for('projects'))
    # One slot for "the last handoff package", whichever kind it was — the
    # projects page offers it back as a download, and either kind supersedes.
    # Into the book as it is now: it may have been saved while this built -
    # and only if it is still that book and this is still its newest package.
    done = {'last_page_count': info['pages'], 'last_print_package': info['zip_name'],
            'last_package_scope': scope}
    proj.update(done)
    proj.update(_record_package(pid, done, started, created) or {})
    return render_template('print_package.html', pid=pid, proj=proj, info=info)


@app.route('/project/<pid>/continuity', methods=['POST'])
def project_continuity(pid):
    proj = load_project(pid)
    ms_file = proj.get('manuscript_file', '')
    if proj.get('manuscript_type', 'file') != 'sample' and ms_file and             not os.path.exists(os.path.join(PROJECT_MS_DIR, ms_file)):
        flash('Manuscript file not found — please replace it via Edit.')
        return redirect(url_for('projects'))
    # the same reader as the editor and the builds, so the report is of the
    # text they use (this route used to keep its own copy of it)
    raw = _project_manuscript_text(proj, report_import=False)
    if not raw.strip():
        flash('This book has no text yet, so there is nothing to check.')
        return redirect(url_for('projects'))

    parsed = manuscript.parse_markdown(raw, smartquotes=proj.get('smartquotes', True))
    issues_t1 = checker.run_tier1(parsed)

    # Claude's half sends an excerpt of every chapter to Anthropic, so it runs
    # only when asked on this page - never because a key happens to be set in
    # the environment. This app talks to nobody unless you ask it to.
    api_key = os.environ.get('ANTHROPIC_API_KEY', '')
    asked = bool(api_key) and request.form.get('ask_claude') == '1'
    issues_t2 = checker.run_tier2(parsed, api_key) if asked else []

    return render_template('continuity_result.html',
                           proj=proj, pid=pid,
                           issues_t1=issues_t1,
                           issues_t2=issues_t2,
                           api_enabled=bool(api_key), asked=asked,
                           excerpt_words=checker.EXCERPT_WORDS,
                           chapters=len(parsed['chapters']))


_BOOK_FILES = ('manuscript_file', 'cover_file', 'print_back_file', 'wrap_front_file')


def _book_files(proj):
    """The files in the manuscripts folder a book names."""
    names = {os.path.basename(str(proj.get(k) or '')) for k in _BOOK_FILES} - {''}
    front = os.path.basename(str(proj.get('wrap_front_file') or ''))
    if front:
        names.add(front + '.dims')      # the geometry the front was rendered at
    return names


@app.route('/project/<pid>/delete', methods=['POST'])
def project_delete(pid):
    """Delete a book and everything that is only its own.

    It used to take the manuscript and cover and leave the back-cover image,
    the wrap's front, the page thumbnail and the whole History folder behind;
    and the next book given the same name inherited that History, whose
    Restore then offered the deleted book's text. Files another book also
    names are kept. What the book built (in the output folder) stays - those
    are downloads the writer may still want.
    """
    pid = secure_filename(pid)
    path = os.path.join(PROJECT_DIR, pid + '.json')
    with _PROJECT_LOCK:
        proj = None
        if pid and os.path.exists(path):
            try:
                proj = read_json(path)
            except (OSError, DamagedFile):
                proj = None
        # the record goes first: if it can't (another program holding it open),
        # the book is left whole instead of a card naming files that are gone
        if pid and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                flash('The project could not be deleted: its file is in use by another '
                      'program. Close that program and try again.')
                return redirect(url_for('projects'))
        if isinstance(proj, dict):
            others = set()
            for it in list_projects():
                if it['id'] != pid:
                    others |= _book_files(it['data'])
            _drop_files(_book_files(proj) - others)
        if pid:
            shutil.rmtree(_history_folder(pid), ignore_errors=True)
            _drop_thumbs(pid)
    flash('Project deleted.')
    return redirect(url_for('projects'))


@app.route('/out/<path:fn>')
def out_file(fn):
    return send_from_directory(OUT_DIR, fn)


@app.route('/download/<path:fn>')
def download(fn):
    return send_from_directory(OUT_DIR, fn, as_attachment=True)


def _open_browser(port=5050):
    webbrowser.open(f'http://127.0.0.1:{port}/')


def _free_port(preferred=5050):
    """Return the preferred port if free, else one of the next nine, else any.

    The near ones first, so a second copy lands somewhere memorable (5051)
    rather than on a random high port.
    """
    import socket
    # the next nine stop at 65535: TS_PORT=65535 busy tried 65536, which
    # raises OverflowError (not OSError) and ended startup
    for p in [preferred] + [preferred + i for i in range(1, 10)
                            if preferred + i < 65536] + [0]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(('127.0.0.1', p))
            port = s.getsockname()[1]
            s.close()
            return port
        except OSError:
            continue
    return preferred


def _bind_port(preferred=5050):
    """A listening socket on the preferred port, else one of the next nine,
    else any: bound here and kept, so two copies started together can't both
    find 5050 free and the slower one open the faster one's pages (probing a
    port and letting it go left that gap). Exclusive on Windows, where
    SO_REUSEADDR would let a second copy bind the same port."""
    import socket
    # the next nine stop at 65535: TS_PORT=65535 busy tried 65536, which
    # raises OverflowError (not OSError) and ended startup
    for p in [preferred] + [preferred + i for i in range(1, 10)
                            if preferred + i < 65536] + [0]:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind(('127.0.0.1', p))
            s.listen(128)
            return s
        except OSError:
            s.close()
    raise OSError('no free port for Typeset Studio')


def _env_port():
    """The port to try first: TS_PORT when it names one, else 5050."""
    try:
        port = int(os.environ.get('TS_PORT') or 5050)
    except ValueError:
        return 5050
    return port if 0 < port < 65536 else 5050


def _server_on(sock):
    """The app's server on a socket _bind_port() holds."""
    from werkzeug.serving import make_server
    return make_server('127.0.0.1', sock.getsockname()[1], app, threaded=True,
                       fd=sock.fileno())


def _serve(sock):
    """Run the server (no reloader) — used as the background thread for the window."""
    _server_on(sock).serve_forever()


def _want_window():
    """Show a native desktop window (pywebview) instead of a browser tab?

    On by default in a frozen/installed build; off when running from source
    (set TS_WINDOW=1 to try it in dev). TS_NO_WINDOW=1 forces the browser.
    """
    if os.environ.get('TS_NO_WINDOW') == '1':
        return False
    if not IS_FROZEN and os.environ.get('TS_WINDOW') != '1':
        return False
    try:
        import webview  # noqa: F401
        if sys.platform == 'win32':
            # Without the WebView2 runtime pywebview quietly falls back to
            # Internet Explorer's engine, which can't run the editors' script
            # (saving among it). The browser does better than that.
            from webview.platforms import winforms
            if winforms.renderer != 'edgechromium':
                logging.warning('WebView2 not found (pywebview would use %s); '
                                'opening in the browser instead.', winforms.renderer)
                return False
        return True
    except Exception:
        return False


def _enable_context_menu(window=None):
    """Give the desktop window its right-click menu back.

    pywebview ties WebView2's default context menu to its own debug flag, so an
    installed build shipped with no context menu at all: right-clicking a word
    the spell checker had underlined offered nothing, and neither did
    right-clicking anything else. The menu is the whole of what is turned back
    on — devtools, the browser accelerator keys and the status bar stay off,
    which is why this reaches for the one setting rather than passing
    `debug=True` to `webview.start()`.

    Windows only, and it reads pywebview's internals to get there, so every step
    is guarded: if the shape of it changes the window still opens, just without
    a context menu again.

    `loaded` fires on a worker thread and CoreWebView2 may only be touched on the
    UI thread, so the change is marshalled across with `Invoke` — reaching for it
    directly raises, and the exception would be swallowed into a silent no-op.
    """
    try:
        from webview.platforms.winforms import BrowserView
        from System import Func, Object
    except Exception:
        return                                  # not the Windows/WebView2 backend

    def _turn_on(view):
        view.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True
        return True

    for inst in list(getattr(BrowserView, 'instances', {}).values()):
        try:
            view = inst.browser.webview
            view.Invoke(Func[Object](lambda v=view: _turn_on(v)))
        except Exception:
            logging.debug('could not enable the webview context menu', exc_info=True)


if __name__ == '__main__':
    if _want_window():
        # native window: serve in a background thread, show the app in an OS
        # webview on the main thread. Closing the window quits (server is a
        # daemon thread). Falls back to the browser if the window can't start.
        sock = _bind_port(_env_port())
        port = sock.getsockname()[1]
        url = f'http://127.0.0.1:{port}/'
        threading.Thread(target=_serve, args=(sock,), daemon=True).start()
        try:
            import webview
            win = webview.create_window('Typeset Studio', url,
                                        width=1180, height=820, min_size=(900, 640))
            # the WebView2 control only exists once the first page has loaded
            win.events.loaded += _enable_context_menu
            webview.start()
        except Exception:
            logging.exception('Native window failed; opening in the browser instead.')
            webbrowser.open(url)
            threading.Event().wait()
    else:
        # browser tab. In dev, keep Flask's debug + auto-reloader; a frozen build
        # runs them off (the reloader re-execs the interpreter, which breaks in a
        # bundle).
        #
        # The port is chosen once, by the first process: 5050 unless something
        # already has it - the installed app, say - in which case the next free
        # one. Run from source, the fixed 5050 used to fail to bind beside the
        # installed app while the browser opened 5050 anyway, showing the
        # installed app's pages instead. The reloader's child process - the one
        # that actually serves, restarted on every code change - inherits the
        # choice through TS_PORT rather than choosing again, so a restart can't
        # wander to a different port from the one the browser was opened on.
        dev = not IS_FROZEN
        if not dev:
            # no reloader: the port is held from the moment it is chosen.
            # TS_PORT still names the one to try first (the release smoke test
            # runs the build on 5099 beside a copy on 5050).
            want = _env_port()
            sock = _bind_port(want)
            port = sock.getsockname()[1]
            if port != want:
                print(f'Port 5050 is in use (another copy of Typeset Studio?), '
                      f'so this one is at http://127.0.0.1:{port}/')
            threading.Timer(1.0, _open_browser, args=(port,)).start()
            _server_on(sock).serve_forever()
            sys.exit(0)
        if os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
            port = int(os.environ.get('TS_PORT') or _free_port(5050))
            os.environ['TS_PORT'] = str(port)
            if port != 5050:
                print(f'Port 5050 is in use (another copy of Typeset Studio?), '
                      f'so this one is at http://127.0.0.1:{port}/')
            threading.Timer(1.0, _open_browser, args=(port,)).start()
        port = int(os.environ.get('TS_PORT', 5050))
        app.run(host='127.0.0.1', port=port, debug=dev, use_reloader=dev, threaded=True)
