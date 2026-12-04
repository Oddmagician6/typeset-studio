/* WYSIWYG view: document model <-> contenteditable DOM.
 *
 * The pure, testable core of the rich editor. `render(blocks)` builds DOM for the
 * editable surface; `read(rootEl)` walks that surface back into the document model.
 * `read(render(model))` is the identity, so editing the DOM and reading it back never
 * corrupts structure -- and the model serializes to Markdown via DocModel
 * (doc_model.js), which the engine consumes. test_rich_editor.py checks both that
 * and real edits (Enter, Backspace, paste, the toolbar) in a headless browser.
 *
 * The editor stores raw Markdown as source of truth; this surface is a *view* the
 * template keeps synced into the textarea. Doc-block headers (type + attrs) are held
 * on data-attributes and not edited in place in this version -- their prose is
 * editable, their metadata is edited in Markdown mode. Everything round-trips losslessly.
 */
(function (global) {
  'use strict';

  // ---- model -> DOM ---------------------------------------------------------

  // An endnote reference is one uneditable superscript, so the writer can see it,
  // delete it whole, and can't type into the middle of its label. The label rides
  // on data-note; the text is only what shows.
  function noteEl(label) {
    var s = document.createElement('sup');
    s.className = 'wb-note';
    s.setAttribute('contenteditable', 'false');
    s.dataset.note = label;
    s.title = 'Endnote: ' + label;
    s.textContent = label;
    return s;
  }

  // An index marker `{index: term}` is one uneditable chip for the same reasons.
  // It prints nothing in the book; here it shows its term, small, so the writer
  // can see what is indexed and delete it whole. The term rides on data-index.
  function indexEl(term) {
    var s = document.createElement('span');
    s.className = 'wb-index';
    s.setAttribute('contenteditable', 'false');
    s.dataset.index = term;
    s.title = 'Index: ' + term;
    s.textContent = term;
    return s;
  }

  // A link target `{#name}` and a page reference `{page: name}` (#74 Phase 5b)
  // are chips likewise; the name rides on data-anchor / data-pageref.
  function anchorEl(name) {
    var s = document.createElement('span');
    s.className = 'wb-anchor';
    s.setAttribute('contenteditable', 'false');
    s.dataset.anchor = name;
    s.title = 'Link target: #' + name;
    s.textContent = name;
    return s;
  }
  function pagerefEl(name) {
    var s = document.createElement('span');
    s.className = 'wb-pageref';
    s.setAttribute('contenteditable', 'false');
    s.dataset.pageref = name;
    s.title = 'The page of #' + name;
    s.textContent = name;
    return s;
  }
  function markEl(r) {
    return r.note ? noteEl(r.text) : r.index ? indexEl(r.text)
         : r.anchor ? anchorEl(r.text) : r.pageref ? pagerefEl(r.text) : null;
  }

  // A non-breaking space the manuscript really has (a Word import's U+00A0 in
  // "Mr. Smith") is wrapped in a marked span. The browser makes its own, for a typed space it
  // would otherwise collapse — after a note or a link, or a second space — and
  // those are read back as plain spaces; only a marked one survives as itself.
  var NBSP = '\u00a0';
  function textNode(text) {
    if (text.indexOf(NBSP) === -1) return document.createTextNode(text);
    var frag = document.createDocumentFragment();
    text.split(NBSP).forEach(function (piece, i) {
      if (i) {
        var s = document.createElement('span');
        s.className = 'wb-nbsp'; s.dataset.nbsp = '1'; s.textContent = NBSP;
        frag.appendChild(s);
      }
      if (piece) frag.appendChild(document.createTextNode(piece));
    });
    return frag;
  }

  function appendInline(el, runs) {
    (runs || []).forEach(function (r) {
      var node = markEl(r) || textNode(r.text);
      if (r.bold && r.italic) {
        var s = document.createElement('strong'), e = document.createElement('em');
        e.appendChild(node); s.appendChild(e); node = s;
      } else if (r.bold) {
        var b = document.createElement('strong'); b.appendChild(node); node = b;
      } else if (r.italic) {
        var i = document.createElement('em'); i.appendChild(node); node = i;
      }
      if (r.link) {                        // the link wraps whatever emphasis it has
        var a = document.createElement('a');
        a.setAttribute('href', r.link);
        a.appendChild(node);
        node = a;
      }
      el.appendChild(node);
    });
    if (!el.childNodes.length) el.appendChild(document.createElement('br'));
  }

  // the game blocks (#74) read better by their names than by their fence words
  var DOC_LABELS = { readaloud: 'read aloud', sidebar: 'sidebar', statblock: 'stat block',
                     page: 'designed page' };

  function docHeadLabel(blockType, attrs) {
    var parts = [DOC_LABELS[blockType] || blockType || 'block'];
    for (var k in attrs) if (Object.prototype.hasOwnProperty.call(attrs, k)) parts.push(k + ': ' + attrs[k]);
    return parts.join('  ·  ');
  }

  // "Across both columns" (#74 Phase 4): the one placement attr this view sets,
  // on a figure and on a table. It writes `span="yes"` into the block's
  // data-attrs (or takes it out) and reports an edit; the values read as "on"
  // are engine._spans's.
  var SPAN_ON = { '1': 1, 'yes': 1, 'true': 1, 'page': 1 };
  function spansOn(attrs) {
    return SPAN_ON.hasOwnProperty(String(attrs.span == null ? '' : attrs.span).trim().toLowerCase());
  }
  function fillDocHead(head, el, blockType) {
    var attrs = {};
    try { attrs = JSON.parse(el.dataset.attrs || '{}'); } catch (e) { attrs = {}; }
    head.textContent = '';
    var label = document.createElement('span');
    label.textContent = docHeadLabel(blockType, attrs);
    head.appendChild(label);
    if (blockType !== 'figure' && blockType !== 'table') return;
    var on = spansOn(attrs);
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'wb-span' + (on ? ' on' : '');
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.title = 'In a two-column style, set this across the whole page. '
              + 'It changes nothing in a one-column book.';
    btn.textContent = on ? '✓ across both columns' : 'across both columns';
    btn.addEventListener('mousedown', function (e) { e.preventDefault(); });
    btn.addEventListener('click', function (e) {
      e.preventDefault();
      if (on) delete attrs.span; else attrs.span = 'yes';
      el.dataset.attrs = JSON.stringify(attrs);
      fillDocHead(head, el, blockType);
      el.dispatchEvent(new Event('input', { bubbles: true }));
    });
    head.appendChild(btn);
  }

  // A list shows the markers it prints: numbered for any `type` the engine
  // reads as numbered (`number`, `numbered`, ...), counting from `start=`
  // (bug hunt 38.13)
  function listLook(el, body, attrs) {
    var numbered = /^num/.test(String(attrs.type || '').trim().toLowerCase());
    el.classList.toggle('wb-list-num', numbered);
    var start = parseInt(String(attrs.start == null ? '1' : attrs.start).trim(), 10);
    if (!/^[+-]?\d+$/.test(String(attrs.start == null ? '1' : attrs.start).trim())) start = 1;
    body.style.counterReset = numbered ? 'li ' + (start - 1) : '';
  }

  function makeVerse(runs) {
    var v = document.createElement('div');
    v.className = 'wb-verse';
    appendInline(v, runs || []);            // appendInline adds a <br> when empty
    return v;
  }

  function renderPoem(b) {
    var el = document.createElement('div');
    el.className = 'wb wb-poem'; el.dataset.block = 'poem';
    // title is edited inline; any other attrs ride along on data-attrs
    var other = {};
    for (var k in (b.attrs || {}))
      if (Object.prototype.hasOwnProperty.call(b.attrs, k) && k !== 'title') other[k] = b.attrs[k];
    el.dataset.attrs = JSON.stringify(other);

    var title = document.createElement('div');
    title.className = 'wb-poem-title'; title.dataset.poem = 'title';
    title.textContent = (b.attrs && b.attrs.title) || '';
    if (!title.textContent) title.appendChild(document.createElement('br'));
    el.appendChild(title);

    var body = document.createElement('div');
    body.className = 'wb-poem-body'; body.dataset.poem = 'body';
    (b.children || []).forEach(function (stanza, si) {
      if (si > 0) body.appendChild(makeVerse(null));   // empty verse = stanza break
      (stanza.lines || []).forEach(function (ln) { body.appendChild(makeVerse(ln.runs)); });
    });
    if (!body.firstChild) body.appendChild(makeVerse(null));
    el.appendChild(body);
    return el;
  }

  // A figure shows its actual image with an editable caption under it. Placement
  // attrs (src / alt / width / align / full) ride on data-attrs and are edited in
  // Markdown mode, like other doc-block metadata; `span` alone has a button.
  function renderFigure(b) {
    var attrs = b.attrs || {};
    var el = document.createElement('div');
    el.className = 'wb wb-figure'; el.dataset.block = 'figure';
    el.dataset.attrs = JSON.stringify(attrs);

    var frame = document.createElement('div');
    frame.className = 'wb-figure-img';
    frame.setAttribute('contenteditable', 'false');
    var src = (attrs.src || '').trim();
    // only library images can be previewed; an absolute path isn't servable
    if (src && !/^([a-zA-Z]:[\\/]|[\\/])/.test(src)) {
      var img = document.createElement('img');
      img.src = '/figures/file/' + encodeURIComponent(src);
      img.alt = attrs.alt || src;
      img.onerror = function () {
        frame.textContent = 'missing image: ' + src;
        frame.className = 'wb-figure-img wb-figure-gone';
      };
      frame.appendChild(img);
    } else {
      frame.textContent = src ? src : 'no image chosen';
      frame.className = 'wb-figure-img wb-figure-gone';
    }
    el.appendChild(frame);

    var note = document.createElement('div');
    note.className = 'wb-figure-note';
    note.setAttribute('contenteditable', 'false');
    fillDocHead(note, el, 'figure');
    el.appendChild(note);

    var cap = document.createElement('div');
    cap.className = 'wb-figure-cap'; cap.dataset.figure = 'caption';
    (b.children || []).forEach(function (kid) {
      var p = document.createElement('p');
      p.className = 'wb-figure-para'; p.dataset.block = 'para';
      appendInline(p, kid.runs);
      cap.appendChild(p);
    });
    if (!cap.firstChild) {
      var empty = document.createElement('p');
      empty.className = 'wb-figure-para'; empty.dataset.block = 'para';
      appendInline(empty, []);
      cap.appendChild(empty);
    }
    el.appendChild(cap);
    return el;
  }

  function readFigure(el) {
    var attrs = {};
    try { attrs = JSON.parse(el.dataset.attrs || '{}'); } catch (e) { attrs = {}; }
    var kids = [];
    var cap = el.querySelector('.wb-figure-cap');
    if (cap) {
      Array.prototype.forEach.call(cap.children, function (p) {
        var runs = readInline(p);
        if (runs.length) kids.push({ type: 'para', runs: runs });
      });
    }
    return { type: 'docblock', block_type: 'figure', attrs: attrs, children: kids };
  }

  function renderBlock(b) {
    var el;
    if (b.type === 'chapter') {
      el = document.createElement('h1');
      el.className = 'wb wb-chapter'; el.dataset.block = 'chapter';
      el.textContent = b.title || '';
      // Byline rides on a data-attr (shown under the title via CSS ::after) and
      // round-trips through read(); its text is edited in Markdown mode, like
      // doc-block metadata. Kept out of textContent so title stays clean.
      if (b.byline) el.dataset.byline = b.byline;
      // `#* Prologue` takes no number; the flag rides along the same way
      if (b.unnumbered) el.dataset.unnumbered = 'yes';
      // `#> …` tagline: the same arrangement as the byline
      if (b.tagline) el.dataset.tagline = b.tagline;
      if (!el.textContent) el.appendChild(document.createElement('br'));
    } else if (b.type === 'part') {
      el = document.createElement('h2');
      el.className = 'wb wb-part'; el.dataset.block = 'part';
      el.textContent = b.title || '';
      if (!el.textContent) el.appendChild(document.createElement('br'));
    } else if (b.type === 'subhead') {
      el = document.createElement('p');
      el.className = 'wb wb-subhead'; el.dataset.block = 'subhead';
      // `###` / `####`: the level rides on a data-attr, styled per level
      if (b.level > 2) { el.dataset.level = String(b.level); el.className += ' wb-level-' + b.level; }
      appendInline(el, b.runs);
    } else if (b.type === 'para') {
      el = document.createElement('p');
      el.className = 'wb wb-para'; el.dataset.block = 'para';
      appendInline(el, b.runs);
    } else if (b.type === 'scene') {
      el = document.createElement('div');
      el.className = 'wb wb-scene'; el.dataset.block = 'scene';
      el.setAttribute('contenteditable', 'false');
      el.textContent = '* * *';
    } else if (b.type === 'docblock' && b.block_type === 'poem') {
      el = renderPoem(b);
    } else if (b.type === 'docblock' && b.block_type === 'figure') {
      el = renderFigure(b);
    } else if (b.type === 'docblock') {
      el = document.createElement('div');
      el.className = 'wb wb-doc'; el.dataset.block = 'docblock';
      el.dataset.btype = b.block_type || '';
      el.dataset.attrs = JSON.stringify(b.attrs || {});
      var head = document.createElement('div');
      head.className = 'wb-doc-head';
      head.setAttribute('contenteditable', 'false');
      fillDocHead(head, el, b.block_type || '');
      el.appendChild(head);
      var body = document.createElement('div');
      body.className = 'wb-doc-body';
      (b.children || []).forEach(function (kid) {
        var p = document.createElement('p');
        p.className = 'wb-doc-para'; p.dataset.block = 'para';
        appendInline(p, kid.runs);
        body.appendChild(p);
      });
      if (b.block_type === 'list') listLook(el, body, b.attrs || {});
      el.appendChild(body);
    } else {
      el = document.createElement('p');
      el.className = 'wb wb-para'; el.dataset.block = 'para';
      appendInline(el, []);
    }
    return el;
  }

  function render(blocks) {
    var frag = document.createDocumentFragment();
    (blocks || []).forEach(function (b) { frag.appendChild(renderBlock(b)); });
    return frag;
  }

  // ---- DOM -> model ---------------------------------------------------------

  // Emphasis an element sets, given what it sits in. An explicit style wins over
  // the tag: Google Docs wraps a whole paste in <b style="font-weight:normal">,
  // and reading the tag alone made every pasted word bold.
  function boldOf(el, inherited) {
    var w = el.style && el.style.fontWeight;
    if (w === 'normal' || w === 'lighter' || (/^\d+$/.test(w) && parseInt(w, 10) < 600))
      return false;
    if (w === 'bold' || w === 'bolder' || /^\d+$/.test(w)) return true;
    return inherited || el.tagName === 'B' || el.tagName === 'STRONG';
  }
  function italicOf(el, inherited) {
    var st = el.style && el.style.fontStyle;
    if (st === 'normal') return false;
    if (st === 'italic' || st === 'oblique') return true;
    return inherited || el.tagName === 'I' || el.tagName === 'EM';
  }

  // Only what the engine reads as a link is kept as one — mirrors
  // manuscript.LINK_TARGET. Anything else (a pasted "/relative" or "javascript:")
  // would be written as [text](target) and printed as those literal brackets.
  var LINK_TARGET_RE = /^(?:https?:\/\/[^\s)]+|mailto:[^\s)]+|#[\p{L}\p{N}][\p{L}\p{M}\p{N}_\-]*)$/u;

  // Anything a writing-aid extension (Grammarly, LanguageTool, ProWritingAid)
  // draws into the editor. They render their underlines and cards by injecting
  // custom elements — always hyphenated, per the custom-element rules — and
  // mark their own UI uneditable. The editor emits neither, so both are foreign
  // by definition: any text inside one is the extension talking, not the book,
  // and reading it back saved the suggestion into the manuscript.
  function isForeignEl(el) {
    return (el.tagName || '').indexOf('-') !== -1
        || el.getAttribute('contenteditable') === 'false';
  }

  function collectRuns(node, bold, italic, runs, link, keepNbsp) {
    node.childNodes.forEach(function (child) {
      if (child.nodeType === 3) {                       // text
        var text = keepNbsp ? child.data : child.data.split(NBSP).join(' ');
        if (text) runs.push({ text: text, bold: bold, italic: italic, link: link || '' });
      } else if (child.nodeType === 1) {                // element
        // A line break inside a paragraph (Shift+Enter, or pasted) is a space:
        // a paragraph is one line in the manuscript, and ignoring it glued the
        // last word of one line to the first of the next.
        if (child.tagName === 'BR') {
          runs.push({ text: ' ', bold: bold, italic: italic, link: link || '' });
          return;
        }
        if (child.dataset && child.dataset.note) {      // an endnote reference
          runs.push({ text: child.dataset.note, bold: bold, italic: italic,
                      link: '', note: true });
          return;
        }
        if (child.dataset && child.dataset.index) {     // an index marker
          runs.push({ text: child.dataset.index, bold: bold, italic: italic,
                      link: link || '', index: true });
          return;
        }
        // a link target or page reference keeps the link it sits in: read
        // back as unlinked, it split `[compare {page: x} here](#map)` into
        // two links around it on save (bug hunt 39.11)
        if (child.dataset && child.dataset.anchor) {    // a link target
          runs.push({ text: child.dataset.anchor, bold: bold, italic: italic,
                      link: link || '', anchor: true });
          return;
        }
        if (child.dataset && child.dataset.pageref) {   // a page reference
          runs.push({ text: child.dataset.pageref, bold: bold, italic: italic,
                      link: link || '', pageref: true });
          return;
        }
        if (isForeignEl(child)) return;                 // an extension's own overlay
        var href = link || '';
        if (child.tagName === 'A') {
          var h = (child.getAttribute('href') || '').trim();
          if (LINK_TARGET_RE.test(h)) href = h;
        }
        collectRuns(child, boldOf(child, bold), italicOf(child, italic), runs, href,
                    keepNbsp || !!(child.dataset && child.dataset.nbsp));
      }
    });
  }

  // a note reference, an index marker, a link target or a page reference: a
  // run that is never merged or trimmed
  function isMark(r) { return !!(r.note || r.index || r.anchor || r.pageref); }

  function coalesce(runs) {
    var out = [];
    runs.forEach(function (r) {
      var last = out[out.length - 1];
      if (last && last.bold === r.bold && last.italic === r.italic
          && (last.link || '') === (r.link || '')
          && !isMark(last) && !isMark(r)) last.text += r.text;
      else {
        var c = { text: r.text, bold: r.bold, italic: r.italic, link: r.link || '' };
        if (r.note) c.note = true;
        if (r.index) c.index = true;
        if (r.anchor) c.anchor = true;
        if (r.pageref) c.pageref = true;
        out.push(c);
      }
    });
    return out.filter(function (r) { return r.text !== ''; });
  }

  // Typing the `]` that closes `[^label]` turns it into a reference, which is how
  // a note is added in rich mode. Only the text just typed is looked at, so a
  // literal "[^label]" already on the page (a `\[^label]` in the Markdown) stays
  // literal. Returns true if it made one.
  var TYPED_NOTE_RE = /\[\^([\p{L}\p{M}\p{N}_\-]+)\]$/u;
  function noteInputRule(root) {
    var sel = root.ownerDocument.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return false;
    var node = sel.anchorNode, off = sel.anchorOffset;
    if (!node || node.nodeType !== 3 || !root.contains(node)) return false;
    var m = TYPED_NOTE_RE.exec(node.data.slice(0, off));
    if (!m) return false;
    var after = node.splitText(off);                  // text after the caret
    node.data = node.data.slice(0, off - m[0].length);
    var sup = noteEl(m[1]);
    node.parentNode.insertBefore(sup, after);
    var r = root.ownerDocument.createRange();
    r.setStart(after, 0); r.collapse(true);
    sel.removeAllRanges(); sel.addRange(r);
    return true;
  }

  // Typing the `}` that closes `{index: term}` turns it into an index marker, the
  // same way; and `{#name}` a link target, `{page: name}` a page reference.
  // Returns true if it made one.
  var TYPED_INDEX_RE = /\{index:[ \t]*([^{}\[\]]*[^{}\[\]\s])[ \t]*\}$/;
  var TYPED_ANCHOR_RE = /\{#([\p{L}\p{N}][\p{L}\p{M}\p{N}_\-]*)\}$/u;
  var TYPED_PAGE_RE = /\{page:[ \t]*#?([\p{L}\p{N}][\p{L}\p{M}\p{N}_\-]*)[ \t]*\}$/u;
  function indexInputRule(root) {
    var sel = root.ownerDocument.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return false;
    var node = sel.anchorNode, off = sel.anchorOffset;
    if (!node || node.nodeType !== 3 || !root.contains(node)) return false;
    var before = node.data.slice(0, off), m, chip;
    if ((m = TYPED_INDEX_RE.exec(before))) chip = indexEl(m[1]);
    else if ((m = TYPED_ANCHOR_RE.exec(before))) chip = anchorEl(m[1]);
    else if ((m = TYPED_PAGE_RE.exec(before))) chip = pagerefEl(m[1]);
    else return false;
    var after = node.splitText(off);
    node.data = node.data.slice(0, off - m[0].length);
    node.parentNode.insertBefore(chip, after);
    var r = root.ownerDocument.createRange();
    r.setStart(after, 0); r.collapse(true);
    sel.removeAllRanges(); sel.addRange(r);
    return true;
  }

  // A line never starts or ends with a space in the manuscript, so the edges are
  // trimmed — which is also what turns an empty line's placeholder <br> back
  // into nothing.
  function trimEdges(runs) {
    while (runs.length && !isMark(runs[0]) && !(runs[0].text = runs[0].text.replace(/^\s+/, '')))
      runs.shift();
    var n = runs.length - 1;
    while (n >= 0 && !isMark(runs[n]) && !(runs[n].text = runs[n].text.replace(/\s+$/, ''))) {
      runs.pop(); n--;
    }
    return runs;
  }

  function readInline(el) {
    var runs = [];
    collectRuns(el, false, false, runs, '', false);
    return trimEdges(coalesce(runs));
  }

  // ---- paste ---------------------------------------------------------------
  // The browser's own paste drops the source's markup in as-is: a Word or web
  // page's <div>s and <li>s read back as one paragraph with the words glued
  // together. So a paste is turned into blocks of runs here, by the same rules as
  // reading the page, and inserted as the editor's own elements.

  var PASTE_BLOCK_RE = /^(P|DIV|LI|UL|OL|H[1-6]|BLOCKQUOTE|PRE|TABLE|TBODY|THEAD|TR|DL|DT|DD|SECTION|ARTICLE|HEADER|FOOTER|FIGURE|FIGCAPTION|ASIDE|NAV|MAIN)$/;

  // [{runs:[...]}, {scene:true}, ...] from clipboard HTML, or from plain text when
  // there is none. Plain text follows the manuscript's own rule: a blank line
  // starts a paragraph, a single line break is a space — except into a poem
  // (`verse`, see caretInVerse), where every line break is kept.
  function pasteBlocks(html, text, verse) {
    var blocks = [];
    // a Homebrewery stat block copied from its editor comes as plain text; it
    // is wrapped in a stat block fence and the text read as the manuscript is
    var plainText = (text || '').replace(/\r\n?/g, '\n');
    var wrapped = plainText && DocModel.wrapUnfenced(plainText);
    // text that already holds a typed block (`~~~ statblock …` to its `~~~`,
    // copied from the Markdown view) is read the same way: flattened, the
    // block became one line of prose
    var fenced = /^\s*~~~[ \t]*[A-Za-z]/m.test(plainText)
      && (plainText.match(/^\s*~~~/gm) || []).length >= 2;
    if (wrapped && (wrapped !== plainText || fenced)) {
      DocModel.fromMarkdown(wrapped).forEach(function (b) {
        if (b.type === 'docblock') blocks.push({ doc: b });
        else if (b.type === 'scene') blocks.push({ scene: true });
        else if (b.runs) blocks.push({ runs: b.runs });
        else if (b.title) blocks.push({ runs: [{ text: b.title, bold: false, italic: false, link: '' }] });
      });
      return blocks;
    }
    if (html) {
      var doc = new DOMParser().parseFromString(html, 'text/html');
      Array.prototype.forEach.call(
        doc.querySelectorAll('style, script, meta, title, link, noscript, template'),
        function (n) { n.remove(); });
      var cur = [];
      var flush = function () {
        var runs = trimEdges(coalesce(cur));
        if (runs.length) blocks.push({ runs: runs });
        cur = [];
      };
      var inCell = 0;               // inside a pasted table cell
      var walk = function (node, bold, italic, link, keepNbsp) {
        node.childNodes.forEach(function (child) {
          if (child.nodeType === 3) {
            // HTML whitespace: source line breaks and indentation are one space
            var t = child.data.replace(keepNbsp ? /[ \t\r\n\f]+/g : /\s+/g, ' ');
            if (t) cur.push({ text: t, bold: bold, italic: italic, link: link });
            return;
          }
          if (child.nodeType !== 1) return;
          if (child.tagName === 'BR') {
            // a line break is a new verse or line, but not inside a pasted
            // table cell: there it ended the row mid-cell (bug hunt 45.3)
            if (verse && !inCell) flush();
            else cur.push({ text: ' ', bold: bold, italic: italic, link: link });
            return;
          }
          if (child.dataset && child.dataset.note) {          // copied from this editor
            cur.push({ text: child.dataset.note, bold: bold, italic: italic, link: '', note: true });
            return;
          }
          if (child.dataset && child.dataset.index) {         // likewise
            cur.push({ text: child.dataset.index, bold: bold, italic: italic, link: link, index: true });
            return;
          }
          if (child.dataset && (child.dataset.anchor || child.dataset.pageref)) {   // likewise
            // it keeps the link it sits in: cleared, a linked phrase holding a
            // page reference pasted as two links (bug hunt 44.12)
            var mk = { text: child.dataset.anchor || child.dataset.pageref, bold: bold,
                       italic: italic, link: link };
            mk[child.dataset.anchor ? 'anchor' : 'pageref'] = true;
            cur.push(mk);
            return;
          }
          if (child.dataset && child.dataset.block === 'scene') { flush(); blocks.push({ scene: true }); return; }
          // a table, list, poem or figure copied from this editor comes back
          // whole, with its attributes: read through its head-less text, a
          // table was a run of paragraphs (bug hunt 44.4)
          if (child.dataset && /^(docblock|poem|figure)$/.test(child.dataset.block || '')
              && child.classList.contains('wb')) {
            flush(); blocks.push({ doc: readBlockEl(child), copied: true }); return;
          }
          if (isForeignEl(child)) return;
          // a table's cells keep their columns: `|` is the row's cell break
          // (bug hunt 38.3; run together, a pasted row was one cell)
          if ((child.tagName === 'TD' || child.tagName === 'TH')
              && child.previousElementSibling
              && /^T[DH]$/.test(child.previousElementSibling.tagName))
            cur.push({ text: ' | ', bold: false, italic: false, link: '' });
          var block = PASTE_BLOCK_RE.test(child.tagName);
          // a cell's own paragraphs stay in the cell: each started a block,
          // so `<td><p>North</p></td>` pasted its row as three (bug hunt 41.7)
          if (block && inCell) {
            block = false;
            if (child.previousElementSibling) cur.push({ text: ' ', bold: false, italic: false, link: '' });
          }
          if (block) flush();
          var cell = /^T[DH]$/.test(child.tagName);
          var href = link;
          if (child.tagName === 'A') {
            var h = (child.getAttribute('href') || '').trim();
            if (LINK_TARGET_RE.test(h)) href = h;
          }
          if (cell) inCell++;
          walk(child, boldOf(child, bold), italicOf(child, italic), href,
               keepNbsp || !!(child.dataset && child.dataset.nbsp));
          if (cell) inCell--;
          if (block) flush();
        });
      };
      walk(doc.body, false, false, '', false);
      flush();
    }
    if (!blocks.length && text && verse) {
      // into a poem, each line of the text is a verse and a blank line a
      // stanza break (an empty verse); run together as prose, the poem lost
      // its lines
      var gap = false;
      text.replace(/\r\n?/g, '\n').trim().split('\n').forEach(function (ln) {
        var t = ln.replace(/\s+/g, ' ').trim();
        if (!t) { gap = true; return; }
        if (gap && blocks.length && verse !== 'lines') blocks.push({ runs: [] });
        gap = false;
        blocks.push({ runs: [{ text: t, bold: false, italic: false, link: '' }] });
      });
    }
    if (!blocks.length && text) {
      text.replace(/\r\n?/g, '\n').split(/\n\s*\n/).forEach(function (para) {
        var t = para.replace(/\s+/g, ' ').trim();
        if (t) blocks.push({ runs: [{ text: t, bold: false, italic: false, link: '' }] });
      });
    }
    // Every line was trimmed, but a copied word often carries a space at its
    // edge (a double-click takes the one after it), and dropping that glues the
    // word to its neighbour. The plain-text copy says whether there was one.
    var firstB = blocks[0], lastB = blocks[blocks.length - 1];
    if (text && firstB && firstB.runs && firstB.runs.length && /^[ \t]/.test(text)
        && !isMark(firstB.runs[0]))
      firstB.runs[0].text = ' ' + firstB.runs[0].text;
    if (text && lastB && lastB.runs && lastB.runs.length && /[ \t]$/.test(text)) {
      var lr = lastB.runs[lastB.runs.length - 1];
      if (!isMark(lr)) lr.text += ' ';
    }
    return blocks;
  }

  // The line a caret is on: a verse, a line of a block, a caption, a poem title,
  // or a top-level block of the page.
  function lineOf(root, node) {
    var n = node && node.nodeType === 3 ? node.parentNode : node;
    while (n && n !== root) {
      var c = n.classList;
      if (c && (c.contains('wb-verse') || c.contains('wb-doc-para') || c.contains('wb-figure-para')
                || c.contains('wb-poem-title'))) return n;
      if (n.parentNode === root) return n;
      n = n.parentNode;
    }
    return null;
  }

  // True when the caret is in a verse of a poem, where a paste keeps its lines.
  function caretInVerse(root) {
    var sel = root.ownerDocument.getSelection();
    if (!sel || !sel.rangeCount) return false;
    var line = lineOf(root, sel.getRangeAt(0).startContainer);
    if (!line || !line.classList) return false;
    if (line.classList.contains('wb-verse')) return true;
    // a table row or a list item: each pasted line is a row or item of its
    // own, where run together two rows became one (bug hunt 44.6)
    var blk = line.classList.contains('wb-doc-para') && line.closest('.wb-doc');
    return blk && LINE_BLOCKS.indexOf(blk.dataset.btype || '') !== -1 ? 'lines' : false;
  }
  var LINE_BLOCKS = ['list', 'center', 'centre', 'right', 'left', 'table', 'statblock'];

  // Insert pasted blocks at the caret. The first block joins the line the caret
  // is on, each further one becomes a new line of the same kind (a paragraph at
  // the top level, a verse in a poem, a line in a list), and whatever followed
  // the caret ends up after the last. Headings take plain text only — a title is
  // one line with no emphasis. Returns true if it inserted anything.
  function insertPaste(root, blocks) {
    var doc = root.ownerDocument, sel = doc.getSelection();
    if (!sel || !sel.rangeCount || !blocks.length) return false;
    var range = sel.getRangeAt(0);
    var line = lineOf(root, range.startContainer);
    if (!line) return false;
    var c = line.classList, top = line.parentNode === root;
    var asText = c.contains('wb-chapter') || c.contains('wb-part') || c.contains('wb-poem-title');
    if (top && !(asText || c.contains('wb-para') || c.contains('wb-subhead'))) return false;
    if (!top) {
      // no block inside a block, but rows copied from a Rich table (or items
      // from a list) still paste as rows of the table the caret is in
      var intoLines = c.contains('wb-doc-para');
      var lines = [];
      blocks.forEach(function (b) {
        if (b.runs) lines.push(b);
        else if (b.copied && intoLines && !/^(poem|figure)$/.test(b.doc.block_type || ''))
          (b.doc.children || []).forEach(function (k) { if (k.runs) lines.push({ runs: k.runs }); });
      });
      blocks = lines;
    }
    if (!blocks.length) return false;
    // a title takes the pasted words only: a paste of nothing but blocks (a
    // stat block over a selected chapter title) has none, and deleted the title
    if (asText && !blocks.some(function (b) {
      return b.runs && b.runs.some(function (r) { return r.text; });
    })) return false;

    // Only now is the selection replaced, once something is sure to take its
    // place: deleted first, a paste with nothing that fits here (a stat block
    // into a poem) left the selected words simply gone.
    if (!sel.isCollapsed) {
      doc.execCommand('delete');                           // merging lines
      range = sel.getRangeAt(0);
      line = lineOf(root, range.startContainer);
      if (!line) return false;
      c = line.classList; top = line.parentNode === root;
    }

    if (asText) {
      var plain = blocks.filter(function (b) { return b.runs; }).map(function (b) {
        return b.runs.map(function (r) { return r.text; }).join('');
      }).join(' ');
      doc.execCommand('insertText', false, plain);
      return true;
    }
    if (!blocks[0].runs) blocks.unshift({ runs: [] });   // a block can't join the caret's line

    var tail = doc.createRange();
    tail.setStart(range.startContainer, range.startOffset);
    tail.setEnd(line, line.childNodes.length);
    var rest = tail.extractContents();
    if (line.childNodes.length === 1 && line.firstChild.nodeName === 'BR') line.innerHTML = '';

    var first = blocks[0].runs ? blocks.shift().runs : [];
    var frag = doc.createDocumentFragment();
    appendInline(frag, first);
    if (frag.lastChild && frag.lastChild.nodeName === 'BR') frag.removeChild(frag.lastChild);
    line.appendChild(frag);

    var last = line;
    blocks.forEach(function (b) {
      var el;
      if (b.scene) el = renderBlock({ type: 'scene' });
      else if (b.doc) el = renderBlock(b.doc);
      else if (top) { el = renderBlock({ type: 'para', runs: b.runs }); }
      else { el = line.cloneNode(false); appendInline(el, b.runs); }
      last.after(el); last = el;
    });
    // the words after the caret go in a paragraph of their own below a block:
    // appended to a poem or figure, which read back only their verses and
    // caption, they were lost (bug hunt 44.2)
    if (last.dataset && /^(scene|docblock|poem|figure)$/.test(last.dataset.block)) {
      var p = renderBlock({ type: 'para', runs: [] }); last.after(p); last = p;
    }
    if (last !== line && last.childNodes.length === 1 && last.firstChild.nodeName === 'BR')
      last.innerHTML = '';
    var mark = doc.createTextNode('');                     // where the caret goes
    last.appendChild(mark);
    last.appendChild(rest);
    if (!last.childNodes.length || !last.textContent && !last.querySelector('sup'))
      last.appendChild(doc.createElement('br'));
    var r = doc.createRange(); r.setStart(mark, 0); r.collapse(true);
    sel.removeAllRanges(); sel.addRange(r);
    return true;
  }

  function titleOrNull(el) {
    var t = (el.textContent || '').trim();
    return t || null;
  }

  function blockTypeOf(el) {
    if (el.dataset && el.dataset.block) return el.dataset.block;
    var t = el.tagName;
    if (t === 'H1') return 'chapter';
    if (t === 'H2' || t === 'H3' || t === 'H4') return 'subhead';
    return 'para';                                       // P, DIV, or anything else
  }

  function readPoem(el) {
    var attrs = {};
    var titleEl = el.querySelector('.wb-poem-title');
    var title = titleEl ? (titleEl.textContent || '').trim() : '';
    if (title) attrs.title = title;                      // title first (attr order)
    var other = {};
    try { other = JSON.parse(el.dataset.attrs || '{}'); } catch (e) { other = {}; }
    for (var k in other) if (Object.prototype.hasOwnProperty.call(other, k) && k !== 'title') attrs[k] = other[k];

    var body = el.querySelector('.wb-poem-body');
    var stanzas = [], cur = [];
    if (body) {
      Array.prototype.forEach.call(body.querySelectorAll('.wb-verse'), function (v) {
        var runs = readInline(v);
        if (!runs.length) {                              // empty verse = stanza break
          if (cur.length) { stanzas.push({ type: 'stanza', lines: cur }); cur = []; }
        } else {
          cur.push({ runs: runs });
        }
      });
    }
    if (cur.length) stanzas.push({ type: 'stanza', lines: cur });
    return { type: 'docblock', block_type: 'poem', attrs: attrs, children: stanzas };
  }

  function readBlockEl(el) {
    var type = blockTypeOf(el);
    if (type === 'chapter') {
      var ch = { type: 'chapter', title: titleOrNull(el),
                 byline: (el.dataset && el.dataset.byline) || null };
      if (el.dataset && el.dataset.unnumbered) ch.unnumbered = true;   // `#*`
      if (el.dataset && el.dataset.tagline) ch.tagline = el.dataset.tagline;   // `#>`
      return ch;
    }
    if (type === 'part')    return { type: 'part', title: titleOrNull(el) };
    if (type === 'subhead') {
      var sh = { type: 'subhead', runs: readInline(el) };
      var lvl = parseInt((el.dataset && el.dataset.level) ||
                         (el.tagName === 'H3' ? '3' : el.tagName === 'H4' ? '4' : ''), 10);
      if (lvl === 3 || lvl === 4) sh.level = lvl;
      return sh;
    }
    if (type === 'scene')   return { type: 'scene' };
    if (type === 'poem')    return readPoem(el);
    if (type === 'figure')  return readFigure(el);
    if (type === 'docblock') {
      var attrs = {};
      try { attrs = JSON.parse(el.dataset.attrs || '{}'); } catch (e) { attrs = {}; }
      var body = el.querySelector('.wb-doc-body');
      var kids = [];
      if (body) {
        Array.prototype.forEach.call(body.children, function (p) {
          kids.push({ type: 'para', runs: readInline(p) });
        });
      }
      return { type: 'docblock', block_type: el.dataset.btype || '', attrs: attrs, children: kids };
    }
    return { type: 'para', runs: readInline(el) };       // default
  }

  function read(root) {
    var blocks = [];
    Array.prototype.forEach.call(root.children, function (el) {
      // An extension's overlay, not a block. Our own blocks are let through first:
      // a scene break is contenteditable="false" too, and skipping it saved the
      // book without a single one of its breaks.
      if (!(el.dataset && el.dataset.block) && isForeignEl(el)) return;
      // skip stray empty text-only wrappers the browser may leave behind
      var b = readBlockEl(el);
      if (b.type === 'para' || b.type === 'subhead') {
        if (!b.runs.length) return;                      // drop truly empty paragraphs
      }
      blocks.push(b);
    });
    return blocks;
  }

  global.WYS = { render: render, read: read, renderBlock: renderBlock, readInline: readInline,
                 noteInputRule: noteInputRule, indexInputRule: indexInputRule, pasteBlocks: pasteBlocks,
                 insertPaste: insertPaste, lineOf: lineOf, caretInVerse: caretInVerse };
})(typeof window !== 'undefined' ? window : this);
