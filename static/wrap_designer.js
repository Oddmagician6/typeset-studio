/* Wrap designer (#72, beta): an SVG editor over the whole cover wrap.
 *
 * The SVG's user units are inches, so the editor's coordinates are the design
 * document's (see wrap_design.py). Text is laid out by WD (wrap_text.js) with
 * ReportLab's own width tables, so it breaks where the PDF breaks it; Proof
 * builds the real PDF and checks that, box by box. The design is kept in this
 * browser (localStorage) as you work.
 */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var CFG = JSON.parse(document.getElementById('wd-config').textContent);
  var svg = document.getElementById('wd-svg');
  // Page mode (#74 Phase 6b): the same editor over one interior page of a book,
  // whose geometry is a wrap with nothing but a front panel (wrap_design.page_geometry).
  var PAGE = CFG.pageProject ? {pid: CFG.pageProject, name: CFG.pageDesign || '', info: null} : null;
  var WHAT = PAGE ? 'page' : 'cover';
  var STORE = PAGE ? 'ts-page-design-v1' : 'ts-wrap-design-v1';
  var $ = function (id) { return document.getElementById(id); };

  var BLURB = 'Write the back-cover copy here. This box wraps its lines exactly where the ' +
    'printed cover will: drag the orange corner to make it wider or narrower and watch the ' +
    'lines move. Keep it inside the dashed safe zone so nothing is trimmed off.';

  // The example design, laid out for the panel it's going on: a fixed 6x9 layout
  // ran off a smaller trim, and a new design shouldn't open covered in warnings.
  // Spine text is only added where the printer allows it (geo.spine_text).
  function starter(book, geom) {
    if (PAGE) return pageStarter(geom);
    book = book || {};
    var title = book.title || 'My Book', author = book.author || 'Author Name';
    var pw = geom ? geom.panel_w : 6, ph = geom ? geom.panel_h : 9, k = pw / 6;
    var els = [
      {id:'bg-back', type:'rect', fill:'back', color:'#20283b'},
      {id:'bg-spine', type:'rect', fill:'spine', color:'#7d2a26'},
      {id:'front-art', type:'image', fill:'front', src:CFG.standIn},
      {id:'title', type:'text', anchor:'front', x:0.5, y:0.9, w:round(pw - 1), text:title,
       font:pick('EBGaramond-Bold.ttf'), size:Math.round(46 * k), leading:1.05, color:'#fbf3e2',
       align:'center', tracking:0.5},
      {id:'author', type:'text', anchor:'front', x:0.5, y:round(ph - 1.1), w:round(pw - 1),
       text:author.toUpperCase(), font:pick('Spectral-Regular.ttf'), size:Math.round(16 * k),
       leading:1.2, color:'#fbf3e2', align:'center', tracking:3},
      {id:'blurb', type:'text', anchor:'back', x:0.6, y:1.0, w:round(pw - 1.2), text:book.blurb || BLURB,
       font:pick('EBGaramond-Regular.ttf'), size:12.5, leading:1.4, color:'#efe7d6', align:'left', tracking:0},
      barcodeBox(pw, ph)
    ];
    if (!geom || geom.spine_text)
      els.splice(5, 0, {id:'spine-text', type:'text', anchor:'spine', cx:0.11, y:0.6, w:round(ph - 1.2),
        rotate:90, text:(title + '   ' + author).toUpperCase(), font:pick('Spectral-Regular.ttf'),
        size:12, leading:1.2, color:'#fbf3e2', align:'center', tracking:1.5});
    return {elements: els};
  }
  // A page's example: a paper-coloured page out to the bleed, a heading and a
  // block of text inside the safe zone, laid out for the book's trim.
  var PAGE_TEXT = 'Write the page\'s words here: a letter the players find, a list of rumours, ' +
    'the rules for a minigame. This box breaks its lines exactly where the printed page will.';
  function pageStarter(geom) {
    var pw = geom ? geom.panel_w : 6, s = PAGE && PAGE.info ? PAGE.info.safe : 0.375;
    return {elements: [
      {id:'page-bg', type:'rect', fill:'front', color:'#f3ead7'},
      {id:'heading', type:'text', anchor:'front', x:round(s), y:round(s + 0.4), w:round(pw - 2 * s),
       text:'Handout', font:pick('EBGaramond-Bold.ttf'), size:28, leading:1.1, color:'#2b2118',
       align:'center', tracking:1},
      {id:'body', type:'text', anchor:'front', x:round(s + 0.25), y:round(s + 1.3), w:round(pw - 2 * s - 0.5),
       text:PAGE_TEXT, font:pick('EBGaramond-Regular.ttf'), size:12, leading:1.4, color:'#2b2118',
       align:'left', tracking:0}
    ]};
  }
  function pick(f) { return CFG.fonts.indexOf(f) !== -1 ? f : CFG.fonts[0]; }
  // The ISBN barcode box, where every printer expects it: the lower right of
  // the back cover, inside the safe margin. Locked so it isn't nudged by accident.
  function barcodeBox(pw, ph) {
    var bw = CFG.barcode[0], bh = CFG.barcode[1], s = CFG.safe;
    return {id:'barcode', type:'barcode', anchor:'back', x:round(pw - s - bw), y:round(ph - s - bh),
            w:bw, h:bh, label:'Barcode area', caption:true, isbn:'', addon:'', locked:true,
            font:pick('Spectral-Regular.ttf')};
  }

  // ---- state ----------------------------------------------------------------
  var saved = null;
  try { saved = JSON.parse(localStorage.getItem(STORE) || 'null'); } catch (e) { saved = null; }
  // a page's working copy is only picked up again for the same page of the same book
  if (PAGE && saved && !(saved.page && saved.page.pid === PAGE.pid && saved.page.name === PAGE.name)) saved = null;
  var design = (saved && saved.design && saved.design.elements) ? saved.design : starter();
  var g = null, geo = null, sel = null, metrics = {}, drag = null, seq = Date.now() % 100000;
  var also = [];                        // further selected ids, shift-clicked alongside `sel`
  var SETTINGS = ['wd-project', 'wd-name', 'wd-retailer', 'wd-paper', 'wd-binding', 'wd-trim', 'wd-pages'];
  if (saved && saved.settings && !PAGE) SETTINGS.forEach(function (id) {
    if (saved.settings[id] != null && $(id)) $(id).value = saved.settings[id];
  });
  function persist() {
    var s = {};
    SETTINGS.forEach(function (id) { s[id] = $(id).value; });
    var keep = {design: design, settings: s};
    if (PAGE) keep.page = {pid: PAGE.pid, name: PAGE.name, base: PAGE.base || '',
                           dirty: typeof pageDirty === 'function' && PAGE.info ? pageDirty() : !!(saved && saved.page && saved.page.dirty)};
    try { localStorage.setItem(STORE, JSON.stringify(keep)); } catch (e) {}
  }
  function settings() {
    var t = ($('wd-trim').value || '6x9').split('x');
    return { pages: +$('wd-pages').value || 320, wrap_retailer: $('wd-retailer').value,
             wrap_paper: $('wd-paper').value, wrap_binding: $('wd-binding').value,
             wrap_trim_w: +t[0], wrap_trim_h: +t[1] };
  }
  function find(id) { return design.elements.find(function (e) { return e.id === id; }); }
  // Selection: `sel` is the one the properties panel shows; Shift+click adds
  // others to `also`, for moving, aligning and deleting together.
  function choose(id) { sel = id; also = []; }
  function chosen() {
    return (sel ? [sel] : []).concat(also).map(find).filter(function (e) { return e; });
  }
  function toggle(id) {
    if (id === sel) { sel = also.shift() || null; return; }
    var i = also.indexOf(id);
    if (i !== -1) also.splice(i, 1);
    else if (sel) also.push(id);
    else sel = id;
  }
  function round(v) { return Math.round(v * 1000) / 1000; }

  // ---- geometry (mirrors wrap_design.py) ---------------------------------------
  function origin(a) {
    return a === 'back' ? [g.back_x, g.edge] : a === 'spine' ? [g.spine_x, g.edge]
         : a === 'front' ? [g.front_x, g.edge] : [0, 0];
  }
  function panelW(a) { return a === 'spine' ? g.spine_w : (a === 'front' || a === 'back') ? g.panel_w : g.wrap_w; }
  function fillRect(w) {
    if (g.page && !g.spread) return [0, 0, g.wrap_w, g.wrap_h];   // a page design: the page is the sheet
    // on a jacket a panel stops at its flap's fold (mirrors wrap_design.fill_rect)
    if (w === 'front') return [g.front_x, 0, g.flap ? g.panel_w : g.wrap_w - g.front_x, g.wrap_h];
    if (w === 'back') return g.flap ? [g.back_x, 0, g.panel_w, g.wrap_h] : [0, 0, g.back_x + g.panel_w, g.wrap_h];
    if (w === 'spine') return [g.spine_x, 0, g.spine_w, g.wrap_h];
    return [0, 0, g.wrap_w, g.wrap_h];
  }
  function elRect(el) {
    if (el.fill) return fillRect(el.fill);
    var o = origin(el.anchor || 'sheet');
    // on the front flap: measured from its fold (mirrors wrap_design.el_rect)
    if (el.anchor === 'front' && el.flap === 'front') o = [o[0] + g.panel_w, o[1]];
    var x = ('cx' in el) ? panelW(el.anchor) / 2 + el.cx : (el.x || 0);
    return [o[0] + x, o[1] + (el.y || 0), el.w || 0, el.h || 0];
  }
  function layout(el) {                 // [(line, dx, base)] in points, as text_layout
    var m = metrics[el.font];
    if (!m) return [];
    // set as wrap_design.break_lines sets it: invisible characters out, and a
    // box with no width keeps its own lines (Python's splitlines)
    el = Object.assign({}, el, {text: WD.clean(el.text)});
    var lines = el.w ? (el.keep_spaces ? keptLines(el, m)
                                       : WD.breakLines(el.text, m, el.size, el.w * 72, el.tracking || 0))
                     : (WD.splitlines(el.text).length ? WD.splitlines(el.text) : ['']);
    var asc = m.ascent / 1000 * el.size, box = (el.w || 0) * 72, down = 0;
    var step = el.size * (el.leading || 1.2), blank = blankOf(el);
    var ends = el.align === 'justify' && box ? paraEnds(el, m, lines) : null;
    return lines.map(function (ln, i) {
      var lw = WD.width(ln, m, el.size, el.tracking || 0), dx = 0, words = null;
      if (el.align === 'center') dx = box ? (box - lw) / 2 : -lw / 2;
      else if (el.align === 'right') dx = box ? box - lw : -lw;
      else if (ends && !ends[i]) words = justify(ln, el, m, box);
      var out = [ln, dx, asc + down, words];
      down += step * (ln.trim() ? 1 : blank);
      return out;
    });
  }
  // A label typed with a gap in it keeps its spaces where a paragraph fits
  // (mirrors wrap_design.break_lines with `keep_spaces`).
  function keptLines(el, m) {
    var out = [], tr = el.tracking || 0, paras = WD.splitlines(String(el.text));
    if (!paras.length) paras = [''];
    paras.forEach(function (p) {
      var t = p.replace(/^[\s\x1c-\x1f\x85]+|[\s\x1c-\x1f\x85]+$/g, '');
      if (t && WD.width(t, m, el.size, tr) <= el.w * 72) out.push(t);
      else Array.prototype.push.apply(out, WD.breakLines(p, m, el.size, el.w * 72, tr));
    });
    return out;
  }
  // Whether each line ends its paragraph: a justified box leaves those ragged.
  // Mirrors wrap_design.para_ends.
  function paraEnds(el, m, lines) {
    var ends = [], paras = WD.splitlines(String(el.text));
    if (!paras.length) paras = [''];
    paras.forEach(function (p) {
      var n = WD.breakLines(p, m, el.size, el.w * 72, el.tracking || 0).length;
      for (var k = 1; k < n; k++) ends.push(false);
      ends.push(true);
    });
    return ends.length === lines.length ? ends : lines.map(function () { return true; });
  }
  // [(word, x)] spreading a line across the box, as wrap_design.justify.
  function justify(ln, el, m, box) {
    var words = ln.split(' '), tr = el.tracking || 0, lw = WD.width(ln, m, el.size, tr);
    if (words.length < 2 || lw >= box) return null;
    var extra = (box - lw) / (words.length - 1), k = 0;
    return words.map(function (wd, i) {
      var prefix = ln.slice(0, k);
      k += wd.length + 1;
      return [wd, WD.width(prefix, m, el.size, 0) + tr * WD.chars(prefix).length + extra * i];
    });
  }
  // an empty line's height in lines (a template's blurb leaves 0.6 between paragraphs)
  function blankOf(el) { return clamp(el.blank == null ? 1 : el.blank, 0, 2, 1); }
  function textHeight(el, lay) {        // inches
    var step = el.size * (el.leading || 1.2), blank = blankOf(el);
    return lay.reduce(function (h, l) { return h + step * (l[0].trim() ? 1 : blank); }, 0) / 72;
  }
  function bbox(el) {                   // on the sheet, inches: [x, y, w, h]
    var r = elRect(el);
    if (el.type === 'rule') return [r[0], r[1], r[2], ruleWeight(el) / 72];
    if (el.type === 'field' && el.kind === 'check') {      // a checkbox is a square of the smaller side
      var s = Math.min(r[2], r[3]);
      return [r[0], r[1], s, s];
    }
    if (el.type !== 'text') return r;
    var lay = layout(el), m = metrics[el.font];
    var h = textHeight(el, lay);
    var w = el.w || (m ? Math.max.apply(null, lay.map(function (l) { return WD.width(l[0], m, el.size, el.tracking || 0); }).concat([0])) / 72 : 0);
    var x = r[0];
    if (!el.w && el.align === 'center') x -= w / 2; else if (!el.w && el.align === 'right') x -= w;
    return el.rotate === 90 ? [r[0] - h, r[1], h, w] : [x, r[1], w, h];
  }

  function ruleWeight(el) { return clamp(el.weight == null ? 1 : el.weight, 0.1, 36, 1); }
  function turnOf(el) { var t = (+el.turn || 0) % 360; return [0, 90, 180, 270].indexOf(t) !== -1 ? t : 0; }

  // ---- pictures -------------------------------------------------------------------
  // Cover-fit, then zoom (1 to 8), then the focal point fx/fy (0..1 across the
  // overflow, like CSS object-position). Mirrors wrap_design.image_fit.
  function clamp(v, lo, hi, dflt) { v = +v; return isFinite(v) ? Math.min(Math.max(v, lo), hi) : dflt; }
  function imageFit(iw, ih, bw, bh, el) {
    var s = Math.max(bw / iw, bh / ih) * clamp(el.zoom == null ? 1 : el.zoom, 1, 8, 1);
    var dw = iw * s, dh = ih * s;
    return [dw, dh, (bw - dw) * clamp(el.fx == null ? 0.5 : el.fx, 0, 1, 0.5),
                    (bh - dh) * clamp(el.fy == null ? 0.5 : el.fy, 0, 1, 0.5)];
  }
  var sizes = {};                     // natural pixel size of each picture, once loaded
  function imgSize(src) {
    if (sizes[src] !== undefined) return sizes[src];
    sizes[src] = null;
    var im = new Image();
    im.onload = function () { sizes[src] = [im.naturalWidth, im.naturalHeight]; render(); };
    im.src = '/wrap-designer/art/' + encodeURIComponent(src);
    return null;
  }

  // ---- undo -------------------------------------------------------------------------
  // Snapshots of the design, taken once an edit settles: a drag when it ends,
  // typing or a slider once it pauses. Opening a book starts a fresh history.
  var past = [], future = [], lastSnap = null, commitTimer = null;
  function snapshot() { return JSON.stringify(design); }
  function undoButtons() {
    $('wd-undo').disabled = !past.length && snapshot() === lastSnap;
    $('wd-redo').disabled = !future.length;
  }
  function resetHistory() { past = []; future = []; lastSnap = snapshot(); undoButtons(); }
  // Each action is its own undo step: one starting closes the step before it
  // (typing, a slider) rather than waiting for that to settle. Arrow-key nudges
  // in a row make one step.
  var nudging = false;
  function commit() {
    clearTimeout(commitTimer);
    nudging = false;
    var now = snapshot();
    if (lastSnap === null) { lastSnap = now; return; }
    if (now === lastSnap) return;
    past.push(lastSnap);
    if (past.length > 200) past.shift();
    future = []; lastSnap = now; undoButtons();
  }
  function scheduleCommit() {
    clearTimeout(commitTimer);
    commitTimer = setTimeout(commit, 400);
    undoButtons();
  }
  function restore(snap) {
    lastSnap = snap; design = JSON.parse(snap);
    if (PAGE && PAGE.info) { pageGeometry(); kindUi(); }   // undo may cross a page/spread switch
    also = also.filter(find);
    if (sel && !find(sel)) sel = also.shift() || null;
    showProps(); loadFonts().then(render); undoButtons();
  }
  function undo() {
    commit();
    if (!past.length) return;
    future.push(lastSnap); restore(past.pop());
  }
  function redo() {
    commit();
    if (!future.length) return;
    past.push(lastSnap); restore(future.pop());
  }

  // ---- render -----------------------------------------------------------------
  function node(tag, attrs, parent) {
    var n = document.createElementNS(NS, tag);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }
  function render() {
    if (PAGE && PAGE.info) pageGeometry();
    if (!g) return;
    svg.setAttribute('viewBox', '0 0 ' + g.wrap_w + ' ' + g.wrap_h);
    svg.innerHTML = '';
    design.elements.forEach(function (el) {
      if (el.hidden) return;                // hidden: off the screen and out of the PDF
      var r = elRect(el), grp = node('g', {'class': 'el', 'data-id': el.id}, svg);
      if (el.locked) grp.setAttribute('pointer-events', 'none');   // clicks reach what is under it
      if (el.type === 'rect' || el.type === 'ellipse') drawShape(el, r, grp);
      else if (el.type === 'rule') drawRule(el, r, grp);
      else if (el.type === 'barcode') drawBarcode(el, r, grp);
      else if (el.type === 'field') drawField(el, grp);
      else if (el.type === 'image') {
        var href = '/wrap-designer/art/' + encodeURIComponent(el.src), sz = imgSize(el.src);
        var op = el.opacity == null ? 1 : el.opacity;
        if (sz && r[2] > 0 && r[3] > 0) {
          // a nested <svg> is a clipping viewport: the picture sized and placed
          // by imageFit, exactly as wrap_design.image_fit places it in the PDF -
          // fitted as it stands once turned, then drawn turned about its centre
          var turn = turnOf(el), side = turn === 90 || turn === 270;
          var f = imageFit(side ? sz[1] : sz[0], side ? sz[0] : sz[1], r[2], r[3], el);
          var vp = node('svg', {x:r[0], y:r[1], width:r[2], height:r[3], overflow:'hidden'}, grp);
          var cx = f[2] + f[0] / 2, cy = f[3] + f[1] / 2, uw = side ? f[1] : f[0], uh = side ? f[0] : f[1];
          node('image', {x:cx - uw / 2, y:cy - uh / 2, width:uw, height:uh, href:href,
                         preserveAspectRatio:'none', opacity:op,
                         transform:turn ? 'rotate(' + turn + ' ' + cx + ' ' + cy + ')' : ''}, vp);
        } else {
          node('image', {x:r[0], y:r[1], width:Math.max(r[2], 0), height:Math.max(r[3], 0), href:href,
                         preserveAspectRatio:'xMidYMid slice', opacity:op}, grp);
        }
      }
      else if (el.type === 'vector') drawVector(el, r, grp);
      else if (el.type === 'text') {
        var t = node('g', {transform:'translate(' + r[0] + ' ' + r[1] + ')' + (el.rotate === 90 ? ' rotate(90)' : '')}, grp);
        var lay = layout(el);
        // an invisible box under the text, so the gaps between letters can be grabbed
        var bb = bbox(el);
        node('rect', {x:bb[0], y:bb[1], width:bb[2], height:bb[3], fill:'transparent'}, grp);
        lay.forEach(function (l) {
          (l[3] || [[l[0], l[1]]]).forEach(function (run) {      // a justified line, word by word
            node('text', {x:run[1] / 72, y:l[2] / 72, 'font-family':WD.family(el.font),
                          'font-size':el.size / 72, 'letter-spacing':(el.tracking || 0) / 72,
                          fill:el.color, 'fill-opacity':el.opacity == null ? 1 : el.opacity,
                          'xml:space':'preserve', 'pointer-events':'none'}, t).textContent = run[0];
          });
        });
      }
    });
    if ($('wd-guides').checked) drawGuides();
    if (snapLines) drawSnapLines();
    if (chosen().length) drawSelection();
    renderLayers();
    renderChecks();
    persist();
    markDirty();
    if (!drag && lastSnap !== null) scheduleCommit();
  }

  // A box or an ellipse: a fill (none for '' or 'none'; black if it has no
  // colour at all, as shapes always were) and an optional outline - as
  // wrap_design.build_pdf draws them.
  function shapeFill(el) {
    var f = ('color' in el) ? el.color : (el.stroke ? '' : '#000000');
    return f && f !== 'none' ? f : 'none';
  }
  function drawShape(el, r, grp) {
    var a = {fill:shapeFill(el), opacity:el.opacity == null ? 1 : el.opacity};
    if (el.stroke && (el.stroke_w == null || +el.stroke_w > 0)) {
      a.stroke = el.stroke; a['stroke-width'] = (el.stroke_w == null ? 1 : +el.stroke_w) / 72;
    }
    // a shape with no fill still has to be grabbable inside
    if (a.fill === 'none') node('rect', {x:r[0], y:r[1], width:Math.max(r[2], 0), height:Math.max(r[3], 0),
                                         fill:'transparent'}, grp);
    if (el.type === 'ellipse')
      node('ellipse', Object.assign(a, {cx:r[0] + r[2] / 2, cy:r[1] + r[3] / 2, rx:Math.max(r[2], 0) / 2,
                                        ry:Math.max(r[3], 0) / 2}), grp);
    else node('rect', Object.assign(a, {x:r[0], y:r[1], width:Math.max(r[2], 0), height:Math.max(r[3], 0)}), grp);
  }
  function drawRule(el, r, grp) {
    var wt = ruleWeight(el) / 72, mid = r[1] + wt / 2;
    node('rect', {x:r[0], y:mid - Math.max(wt, 0.1) / 2, width:Math.max(r[2], 0), height:Math.max(wt, 0.1),
                  fill:'transparent'}, grp);
    node('line', {x1:r[0], y1:mid, x2:r[0] + r[2], y2:mid, stroke:el.color || '#000000', 'stroke-width':wt,
                  opacity:el.opacity == null ? 1 : el.opacity, 'pointer-events':'none'}, grp);
  }

  // A fillable box: its printed look (an underline, a box or nothing), as
  // wrap_design.draw_field draws it, and - with the guides on, never printed -
  // a blue tint and its name, so a box with no look can still be found.
  function fieldLook(el) {
    var look = el.look;
    if (['underline', 'box', 'none'].indexOf(look) !== -1)
      return look === 'underline' && el.kind === 'check' ? 'box' : look;
    return (el.kind || 'line') === 'line' ? 'underline' : 'box';
  }
  function drawField(el, grp) {
    var b = bbox(el), sw = clamp(el.stroke_w == null ? 0.75 : el.stroke_w, 0, 12, 0.75) / 72;
    var look = fieldLook(el), col = el.color || '#000000', op = el.opacity == null ? 1 : el.opacity;
    node('rect', {x:b[0], y:b[1], width:Math.max(b[2], 0), height:Math.max(b[3], 0),
                  fill:$('wd-guides').checked ? 'rgba(30,136,229,0.14)' : 'transparent'}, grp);
    if (look !== 'none' && sw > 0) {
      if (look === 'underline')
        node('line', {x1:b[0], y1:b[1] + b[3] - sw / 2, x2:b[0] + b[2], y2:b[1] + b[3] - sw / 2, stroke:col,
                      'stroke-width':sw, opacity:op, 'pointer-events':'none'}, grp);
      else node('rect', {x:b[0] + sw / 2, y:b[1] + sw / 2, width:Math.max(b[2] - sw, 0), height:Math.max(b[3] - sw, 0),
                         fill:'none', stroke:col, 'stroke-width':sw, opacity:op, 'pointer-events':'none'}, grp);
    }
    if ($('wd-guides').checked && el.kind !== 'check' && b[3] > 0.08)
      node('text', {x:b[0] + 0.03, y:b[1] + Math.min(b[3] - 0.03, 0.13), 'font-family':'sans-serif',
                    'font-size':Math.min(0.1, b[3] * 0.6), fill:'#1565c0', 'pointer-events':'none'},
           grp).textContent = fieldName(el);
  }
  // what wrap_design.field_name makes of it: the form field's name in the PDF
  function fieldName(el) {
    var n = String(el.name || '').replace(/\./g, ' ').split(/\s+/).filter(Boolean).join(' ').slice(0, 60).trim();
    return n || String(el.id || 'field');
  }

  // The barcode box: its bars and digits worked out on the server by the code
  // that prints them (wrap_design.barcode_parts), cached by what they depend on.
  var codes = {};
  function barcodeParts(el) {
    var key = JSON.stringify([el.isbn || '', el.addon || '', el.w, el.h, el.caption !== false, el.font || '']);
    if (codes[key] !== undefined) return codes[key];
    codes[key] = null;
    post('/wrap-designer/barcode', {isbn:el.isbn || '', addon:el.addon || '', w:el.w, h:el.h,
                                    caption:el.caption !== false, font:el.font || ''})
      .then(function (res) { codes[key] = res; return ensureFont(res.font); })
      .then(render).catch(function () {});
    return null;
  }
  function drawBarcode(el, r, grp) {
    var parts = barcodeParts(el), plain = !parts || !parts.bars.length;
    node('rect', {x:r[0], y:r[1], width:Math.max(r[2], 0), height:Math.max(r[3], 0), fill:'#ffffff',
                  stroke:plain && el.outline !== false ? '#999999' : 'none', 'stroke-width':0.6 / 72}, grp);
    if (!parts) return;
    parts.bars.forEach(function (b) {
      node('rect', {x:r[0] + b[0], y:r[1] + b[1], width:b[2], height:b[3], fill:'#000000',
                    'pointer-events':'none'}, grp);
    });
    parts.texts.forEach(function (t) {
      node('text', {x:r[0] + t[1], y:r[1] + t[2], 'font-size':t[3] / 72, 'text-anchor':'middle',
                    'font-family':WD.family(parts.font || ''), fill:plain ? '#8c8c8c' : '#000000',
                    'pointer-events':'none'}, grp).textContent = t[0];
    });
  }

  // Snapping, while dragging: the dragged things' edges and middles catch on
  // the trim, the folds, the safe lines, the panels' middles and the edges and
  // middles of everything else, within a few screen pixels. Alt drags free.
  var snapLines = null;
  function snapTargets(moving) {
    var xs = [], ys = [], s = geo.safe, e = g.edge;
    xs.push(e, g.wrap_w - e, g.spine_x, g.spine_x + g.spine_w, g.spine_x + g.spine_w / 2);
    ['back', 'front'].forEach(function (a) {
      var o = origin(a)[0];
      xs.push(o, o + g.panel_w, o + s, o + g.panel_w - s, o + g.panel_w / 2);
    });
    if (g.flap) xs.push(g.edge + s, g.back_x - s, g.front_x + g.panel_w + s, g.front_x + g.panel_w + g.flap - s,
                        g.edge + g.flap / 2, g.front_x + g.panel_w + g.flap / 2);
    ys.push(e, e + g.panel_h, e + s, e + g.panel_h - s, e + g.panel_h / 2);
    design.elements.forEach(function (o) {
      if (o.hidden || o.fill || moving.indexOf(o) !== -1) return;
      var b = bbox(o);
      xs.push(b[0], b[0] + b[2] / 2, b[0] + b[2]);
      ys.push(b[1], b[1] + b[3] / 2, b[1] + b[3]);
    });
    return [xs, ys];
  }
  function snapMove(moving) {
    var boxes = moving.map(bbox);
    var u = [Math.min.apply(null, boxes.map(function (b) { return b[0]; })),
             Math.min.apply(null, boxes.map(function (b) { return b[1]; })),
             Math.max.apply(null, boxes.map(function (b) { return b[0] + b[2]; })),
             Math.max.apply(null, boxes.map(function (b) { return b[1] + b[3]; }))];
    var t = snapTargets(moving), tol = 6 * g.wrap_w / (svg.clientWidth || 1000);
    var best = function (mine, targets) {
      var hit = null;
      mine.forEach(function (v) {
        targets.forEach(function (tv) {
          var d = tv - v;
          if (Math.abs(d) <= tol && (!hit || Math.abs(d) < Math.abs(hit[0]))) hit = [d, tv];
        });
      });
      return hit;
    };
    var bx = best([u[0], (u[0] + u[2]) / 2, u[2]], t[0]), by = best([u[1], (u[1] + u[3]) / 2, u[3]], t[1]);
    moving.forEach(function (m) { moveBy(m, bx ? bx[0] : 0, by ? by[0] : 0, true); });
    snapLines = (bx || by) ? {x:bx && bx[1], y:by && by[1]} : null;
  }
  function drawSnapLines() {
    var gl = node('g', {'pointer-events':'none'}, svg);
    if (snapLines.x != null) node('line', {x1:snapLines.x, y1:0, x2:snapLines.x, y2:g.wrap_h, stroke:'#d81b60',
                                           'stroke-width':0.012}, gl);
    if (snapLines.y != null) node('line', {x1:0, y1:snapLines.y, x2:g.wrap_w, y2:snapLines.y, stroke:'#d81b60',
                                           'stroke-width':0.012}, gl);
  }

  // A `vector` element: a template's own shapes (frame, ornament, shading),
  // drawn as wrap_design.draw_vector draws them - paths stretched to the box,
  // line widths not.
  var CAPS = ['butt', 'round', 'square'], JOINS = ['miter', 'round', 'bevel'];
  function drawVector(el, r, grp) {
    var sx = el.vw ? r[2] / el.vw : 1, sy = el.vh ? r[3] / el.vh : 1, a = el.opacity == null ? 1 : el.opacity;
    var X = function (x) { return r[0] + x * sx; }, Y = function (y) { return r[1] + y * sy; };
    // an invisible box under the drawing, so a thin frame can be grabbed anywhere inside it
    node('rect', {x:r[0], y:r[1], width:Math.max(r[2], 0), height:Math.max(r[3], 0), fill:'transparent'}, grp);
    (el.ops || []).forEach(function (op, i) {
      var st = op[op.length - 1] || {}, attrs = {'pointer-events':'none'};
      attrs.fill = st.fill || 'none';
      if (st.fill) { attrs['fill-opacity'] = a * (st.fa == null ? 1 : st.fa); attrs['fill-rule'] = 'evenodd'; }
      if (st.stroke) {
        attrs.stroke = st.stroke; attrs['stroke-width'] = (st.lw == null ? 1 : st.lw) / 72;
        attrs['stroke-opacity'] = a * (st.sa == null ? 1 : st.sa);
        attrs['stroke-linecap'] = CAPS[st.cap || 0]; attrs['stroke-linejoin'] = JOINS[st.join || 0];
        if (st.dash) attrs['stroke-dasharray'] = st.dash.map(function (v) { return v / 72; }).join(' ');
      }
      if (op[0] === 'path') {
        attrs.d = op[1].map(function (sg) {
          if (sg[0] === 'Z') return 'Z';
          var pts = [];
          for (var k = 1; k < sg.length; k += 2) pts.push(X(sg[k]) + ' ' + Y(sg[k + 1]));
          return sg[0] + pts.join(' ');
        }).join(' ');
        node('path', attrs, grp);
      } else if (op[0] === 'ellipse') {
        attrs.cx = X(op[1]); attrs.cy = Y(op[2]); attrs.rx = op[3] * sx; attrs.ry = op[4] * sy;
        node('ellipse', attrs, grp);
      } else if (op[0] === 'grad') {
        var id = 'wdg-' + el.id + '-' + i;
        var lg = node('linearGradient', {id:id, gradientUnits:'userSpaceOnUse', x1:0, x2:0, y1:Y(op[7]), y2:Y(op[8])},
                      node('defs', {}, grp));
        node('stop', {offset:0, 'stop-color':op[5]}, lg);
        node('stop', {offset:1, 'stop-color':op[6]}, lg);
        node('rect', {x:X(op[1]), y:Y(op[2]), width:op[3] * sx, height:op[4] * sy, fill:'url(#' + id + ')',
                      'fill-opacity':a * (st.fa == null ? 1 : st.fa), 'pointer-events':'none'}, grp);
      }
    });
  }
  // The colours a vector element is drawn in, each once, for recolouring.
  function vectorColours(el) {
    var seen = [];
    (el.ops || []).forEach(function (op) {
      var st = op[op.length - 1] || {};
      (op[0] === 'grad' ? [op[5], op[6]] : [st.fill, st.stroke]).forEach(function (c) {
        if (c && seen.indexOf(c) === -1) seen.push(c);
      });
    });
    return seen;
  }
  function recolour(el, from, to) {
    (el.ops || []).forEach(function (op) {
      var st = op[op.length - 1] || {};
      if (op[0] === 'grad') { if (op[5] === from) op[5] = to; if (op[6] === from) op[6] = to; }
      if (st.fill === from) st.fill = to;
      if (st.stroke === from) st.stroke = to;
    });
  }

  function drawGuides() {
    var gl = node('g', {'pointer-events':'none'}, svg), b = g.bleed, s = geo.safe;
    var line = function (x1, y1, x2, y2, c, dash) {
      node('line', {x1:x1, y1:y1, x2:x2, y2:y2, stroke:c, 'stroke-width':0.014, 'stroke-dasharray':dash || ''}, gl);
    };
    var box = function (x, y, w, h, c, dash) {
      node('rect', {x:x, y:y, width:w, height:h, fill:'none', stroke:c, 'stroke-width':0.014, 'stroke-dasharray':dash || ''}, gl);
    };
    var e = g.edge;
    box(e, e, g.wrap_w - 2 * e, g.wrap_h - 2 * e, '#e53935');                       // trim
    if (g.spread) {                       // two pages: the fold, the gutter, each page's safe zone
      node('rect', {x:g.spine_x - s, y:e, width:2 * s, height:g.panel_h, fill:'#1e88e5', 'fill-opacity':0.1}, gl);
      line(g.spine_x, 0, g.spine_x, g.wrap_h, '#1e88e5');
      ['back', 'front'].forEach(function (a) {
        var o = origin(a); box(o[0] + s, o[1] + s, g.panel_w - 2 * s, g.panel_h - 2 * s, '#00897b', '0.06 0.04');
      });
      return;
    }
    if (g.page) {                         // one page: its trim, its safe zone, nothing else
      box(e + s, e + s, g.panel_w - 2 * s, g.panel_h - 2 * s, '#00897b', '0.06 0.04');
      return;
    }
    [g.spine_x, g.spine_x + g.spine_w].forEach(function (x) { line(x, 0, x, g.wrap_h, '#1e88e5'); });
    if (g.hinge) [g.spine_x - g.hinge, g.spine_x + g.spine_w + g.hinge].forEach(function (x) { line(x, 0, x, g.wrap_h, '#1e88e5', '0.05 0.05'); });
    if (g.flap) [g.back_x, g.front_x + g.panel_w].forEach(function (x) { line(x, 0, x, g.wrap_h, '#8e24aa', '0.08 0.04'); });
    ['back', 'front'].forEach(function (a) {
      var o = origin(a); box(o[0] + s, o[1] + s, g.panel_w - 2 * s, g.panel_h - 2 * s, '#00897b', '0.06 0.04');
    });
  }

  function drawSelection() {
    var els = chosen(), gs = node('g', {'pointer-events':'none'}, svg);
    els.forEach(function (e) {
      var b = bbox(e);
      node('rect', {x:b[0], y:b[1], width:b[2], height:b[3], fill:'none', stroke:'#ff6f00', 'stroke-width':0.022,
                    'stroke-dasharray':e.id === sel ? '' : '0.06 0.04'}, gs);
    });
    var el = find(sel), bb = el && bbox(el);
    if (el && els.length === 1 && !el.fill && !el.locked) {    // locked: not resized by accident either
      var hs = 0.14;
      node('rect', {x:bb[0] + bb[2] - hs / 2, y:bb[1] + bb[3] - hs / 2, width:hs, height:hs, fill:'#ff6f00',
                    'data-handle':'1', style:'cursor:nwse-resize'}, svg);
    }
  }

  // ---- layers and checks --------------------------------------------------------
  function label(el) {
    if (el.label) return el.label;
    // by characters, not UTF-16 units: an emoji's two halves were cut apart
    if (el.type === 'text') return '"' + WD.chars(String(el.text)).slice(0, 28).join('') + '"';
    var where = PAGE ? pageWhere(el.fill) : el.fill + ' cover';
    if (el.type === 'image') return (el.fill ? 'Picture (' + where + ')' : 'Picture') + ': ' + el.src;
    if (el.type === 'vector') return 'Shapes';
    if (el.type === 'barcode') return 'Barcode area';
    if (el.type === 'field') return ({check:'Checkbox', area:'Text area'}[el.kind] || 'Text line') + ': ' + fieldName(el);
    if (el.type === 'rule') return 'Rule';
    if (el.type === 'ellipse') return 'Ellipse';
    return el.fill ? 'Colour (' + (PAGE ? pageWhere(el.fill) : el.fill) + ')' : 'Shape';
  }
  function renderLayers() {
    var ul = $('wd-layers');
    ul.innerHTML = '';
    design.elements.slice().reverse().forEach(function (el) {        // top layer first
      var li = document.createElement('li');
      if (el.id === sel || also.indexOf(el.id) !== -1) li.className = 'on';
      if (el.hidden) li.className += ' off';
      var span = document.createElement('span');
      span.textContent = (el.group ? '◇ ' : '') + label(el); li.appendChild(span);
      [['hide', el.hidden ? '◌' : '●', el.hidden ? 'Show (and print) it' : 'Hide it: off the screen and out of the PDF'],
       ['lock', el.locked ? '■' : '□', el.locked ? 'Unlock' : 'Lock, so it can\'t be moved by accident'],
       ['up', '↑', 'Bring forward'], ['down', '↓', 'Send backward'], ['del', '×', 'Delete']].forEach(function (b) {
        var btn = document.createElement('button'); btn.type = 'button';
        btn.textContent = b[1]; btn.title = b[2]; btn.setAttribute('data-act', b[0]);
        btn.addEventListener('click', function (e) { e.stopPropagation(); layerAct(el, b[0]); });
        li.appendChild(btn);
      });
      li.addEventListener('click', function (e) {
        if (e.shiftKey) toggle(el.id); else choose(el.id);
        showProps(); render();
      });
      ul.appendChild(li);
    });
  }
  function layerAct(el, act, more) {    // more: one of several deleted together, one undo step
    if (!more) commit();
    var i = design.elements.indexOf(el), a = design.elements;
    if (act === 'del') {
      a.splice(i, 1);
      if (sel === el.id) sel = also.shift() || null;
      also = also.filter(function (id) { return id !== el.id; });
      showProps();
    }
    else if (act === 'hide') { if (el.hidden) delete el.hidden; else el.hidden = true; }
    else if (act === 'lock') { if (el.locked) delete el.locked; else el.locked = true; }
    else if (act === 'up' && i < a.length - 1) { a[i] = a[i + 1]; a[i + 1] = el; }
    else if (act === 'down' && i > 0) { a[i] = a[i - 1]; a[i - 1] = el; }
    render();
  }

  // The safe area an element is held to, on the sheet: [x0, y0, x1, y1]. Its
  // panel's, inset by the safe margin (the spine's own, smaller one on the
  // spine); on a jacket, the flap's when the element sits out on a flap.
  function safeBox(el) {
    var s = geo.safe, a = el.anchor && el.anchor !== 'sheet' ? el.anchor : 'front';
    var bb = bbox(el), o = origin(a), pw = panelW(a);
    var inset = a === 'spine' ? Math.min(geo.spine_safe, pw / 2) : s;
    var x0 = o[0] + inset, x1 = o[0] + pw - inset;
    var mid = bb[0] + bb[2] / 2;
    if (g.flap && mid < g.back_x) { x0 = g.edge + s; x1 = g.back_x - s; }
    else if (g.flap && mid > g.front_x + g.panel_w) {
      x0 = g.front_x + g.panel_w + s; x1 = g.front_x + g.panel_w + g.flap - s;
    }
    return [x0, g.edge + s, x1, g.edge + g.panel_h - s];
  }

  // What a printer would object to, worked out as you go.
  function renderChecks() {
    var out = [];
    (geo.warnings || []).forEach(function (w) { out.push(['bad', w]); });
    var spineText = design.elements.some(function (e) { return e.type === 'text' && e.anchor === 'spine'; });
    if (spineText && !g.spine_text) {
      var min = (CFG.retailers[$('wd-retailer').value] || {}).spine_text_min;
      out.push(['bad', 'This printer doesn\'t allow spine text on a book this thin' +
                       (min ? ' (from ' + min + ' pages).' : '.')]);
    }
    var outside = [], missing = [], gutter = [], wide = [];
    design.elements.forEach(function (el) {
      if (el.hidden) return;
      if (g.spread && ((el.type === 'text' && String(el.text || '').trim()) || el.type === 'field')) {
        var gb = bbox(el);
        if (gb[0] < g.spine_x + geo.safe - 0.005 && gb[0] + gb[2] > g.spine_x - geo.safe + 0.005) {
          gutter.push(label(el)); return;
        }
      }
      if (el.type === 'barcode' || el.type === 'field') {
        var zb = safeBox(el), bb0 = bbox(el);
        if (bb0[0] < zb[0] - 0.005 || bb0[0] + bb0[2] > zb[2] + 0.005 || bb0[1] < zb[1] - 0.005 ||
            bb0[1] + bb0[3] > zb[3] + 0.005) outside.push(label(el));
      }
      if (el.type !== 'text') return;
      var m = metrics[el.font];
      if (m) {
        var gone = WD.chars(WD.clean(el.text)).filter(function (ch) {
          return !/\s/.test(ch) && m.widths[ch.codePointAt(0)] === undefined;
        });
        if (gone.length) missing.push(label(el) + ' (' + Array.from(new Set(gone)).join(' ') + ')');
        // a word longer than its box gets a line of its own and runs past the box's
        // edge, where the safe-zone check (which measures the box) can't see it
        if (el.w && layout(el).some(function (l) {
              return WD.width(l[0], m, el.size, el.tracking || 0) > el.w * 72 + 0.5; }))
          wide.push(label(el));
      }
      if (!el.anchor || el.anchor === 'sheet') return;
      var bb = bbox(el), z = safeBox(el), eps = 0.005;
      if (bb[0] < z[0] - eps || bb[0] + bb[2] > z[2] + eps || bb[1] < z[1] - eps || bb[1] + bb[3] > z[3] + eps)
        outside.push(label(el));
    });
    if (outside.length) out.push(['bad', 'Outside the safe zone, may be trimmed: ' + outside.join(', ')]);
    else out.push(['ok', 'All text is inside the safe zones.']);
    if (wide.length) out.push(['bad', 'A word too long for its box runs past the box’s edge: ' + wide.join(', ') +
                                      '. Widen the box or make the text smaller.']);
    if (gutter.length) out.push(['bad', 'In the gutter, where the binding may swallow it: ' + gutter.join(', ')]);
    if (missing.length) out.push(['bad', 'Characters the font doesn\'t have, which would print blank: ' + missing.join('; ')]);
    if (spineText && g.spine_text) out.push(['ok', 'The spine is wide enough for text.']);
    if (design.elements.length > CFG.maxElements)
      out.push(['bad', 'This design has ' + design.elements.length + ' elements and a design can have at most ' +
                       CFG.maxElements + ', so it cannot be saved to a book: delete some.']);
    fontChecks(out);
    pictureChecks(out);
    if (!PAGE) barcodeChecks(out);
    else fieldChecks(out);
    var ul = $('wd-checks');
    ul.innerHTML = '';
    out.forEach(function (c) { var li = document.createElement('li'); li.className = c[0]; li.textContent = c[1]; ul.appendChild(li); });
  }

  // Text whose font has left the font library: it would not print at all.
  function fontChecks(out) {
    var gone = design.elements.filter(function (el) {
      return el.type === 'text' && !el.hidden && String(el.text || '').trim() &&
             CFG.fonts.indexOf(el.font) === -1;
    });
    if (gone.length) out.push(['bad', 'Its font is not in the font library, so this text would be ' +
                                      'left off the ' + WHAT + ' - pick another: ' + gone.map(function (el) {
                                        return label(el) + ' (' + (el.font || 'no font') + ')'; }).join(', ')]);
  }
  // Pictures and shapes you place that reach the trim but stop short of the
  // bleed (a white sliver if the cut wanders), and pictures too small for the
  // size they are placed at - measured as engine.image_cover_check measures them.
  function pictureChecks(out) {
    var short = [], soft = [], e = g.edge, W = g.wrap_w, H = g.wrap_h, near = 0.02, sheet = 0.005;
    design.elements.forEach(function (el) {
      if (el.hidden || ['image', 'rect', 'ellipse'].indexOf(el.type) === -1) return;
      var b = bbox(el), x0 = b[0], y0 = b[1], x1 = b[0] + b[2], y1 = b[1] + b[3];
      if ((x0 < e + near && x0 > sheet && x1 > e) || (x1 > W - e - near && x1 < W - sheet && x0 < W - e) ||
          (y0 < e + near && y0 > sheet && y1 > e) || (y1 > H - e - near && y1 < H - sheet && y0 < H - e))
        short.push(label(el));
      if (el.type !== 'image' || !sizes[el.src] || el.src === CFG.standIn) return;   // the placeholder is a placeholder
      var z = clamp(el.zoom == null ? 1 : el.zoom, 1, 8, 1), side = turnOf(el) === 90 || turnOf(el) === 270;
      var nw = sizes[el.src][side ? 1 : 0], nh = sizes[el.src][side ? 0 : 1];
      var dpi = Math.round(Math.min(nw / (b[2] * z), nh / (b[3] * z)));
      if (dpi < 299) soft.push(label(el) + ' at ' + dpi + ' dpi' + (dpi < 201 ? ' (will print soft)' : ''));
    });
    if (short.length) out.push(['bad', 'Reaches the edge but stops short of the bleed, so a sliver of ' +
                                       'what is underneath may show where it is cut: ' + short.join(', ')]);
    if (soft.length) out.push(['bad', 'Pictures under the 300 dpi print wants at the size they are placed: ' +
                                      soft.join('; ')]);
  }
  // Fillable boxes: where they are live, and the names shared by more than
  // one (one field in the PDF, so what is typed in one shows in all of them).
  function fieldChecks(out) {
    var fields = design.elements.filter(function (e) { return e.type === 'field' && !e.hidden; });
    if (!fields.length) return;
    var seen = {}, shared = [];
    fields.forEach(function (f) {
      var n = fieldName(f);
      if (seen[n] === 1) shared.push('"' + n + '"');
      seen[n] = (seen[n] || 0) + 1;
    });
    out.push(['ok', fields.length + ' fillable box' + (fields.length > 1 ? 'es' : '') + ': readers can fill ' +
                    (fields.length > 1 ? 'them' : 'it') + ' in the screen PDF, the print PDF and the fillable ' +
                    'sheet. The press-ready PDF prints only the line or box.']);
    if (shared.length) out.push(['ok', 'Shared names, so what is typed in one shows in all of them: ' +
                                       shared.join(', ') + '.']);
  }
  // The barcode box: nothing printed over it, a usable ISBN, and what this
  // printer expects to find there.
  function barcodeChecks(out) {
    var codesIn = design.elements.filter(function (e) { return e.type === 'barcode' && !e.hidden; });
    var printer = $('wd-retailer').value;
    if (!codesIn.length) {
      out.push(['bad', printer === 'kdp'
        ? 'No barcode area: KDP prints its barcode in the lower right of the back cover, over whatever is there.'
        : 'No barcode area: add one (+ Barcode) and give it the book\'s ISBN.']);
      return;
    }
    // anything drawn on top of it; and text anywhere in it, which the white box
    // would otherwise quietly cover
    var bc = codesIn[0], bb = bbox(bc), at = design.elements.indexOf(bc);
    var over = design.elements.filter(function (o, i) {
      if (o === bc || o.hidden || o.fill || (i < at && o.type !== 'text')) return false;
      var b = bbox(o);
      return b[0] < bb[0] + bb[2] && bb[0] < b[0] + b[2] && b[1] < bb[1] + bb[3] && bb[1] < b[1] + b[3];
    });
    if (over.length) out.push(['bad', 'In the way of the barcode area: ' + over.map(label).join(', ')]);
    var parts = barcodeParts(bc);
    if (parts && parts.error) out.push(['bad', 'Barcode: ' + parts.error]);
    else if (parts && parts.warning) out.push(['bad', 'Barcode: ' + parts.warning]);
    else if (!(bc.isbn || '').trim() && printer === 'ingramspark')
      out.push(['bad', 'IngramSpark expects the ISBN barcode printed on your cover: type the ISBN into the barcode box.']);
    else if ((bc.isbn || '').trim()) out.push(['ok', 'The barcode carries the ISBN.']);
    else out.push(['ok', printer === 'kdp' ? 'Barcode area kept clear: KDP prints its barcode there.'
                                           : 'Barcode area kept clear for your printer\'s barcode.']);
  }

  // ---- interaction ----------------------------------------------------------------
  function toInches(evt) {
    var pt = svg.createSVGPoint(); pt.x = evt.clientX; pt.y = evt.clientY;
    return pt.matrixTransform(svg.getScreenCTM().inverse());
  }
  svg.addEventListener('pointerdown', function (e) {
    commit();                               // what came before is its own undo step
    var p = toInches(e);
    if (e.target.getAttribute('data-handle')) {
      var el = find(sel);
      drag = el && !el.locked ? {mode:'resize', el:el, p:p, w:el.w || 0, h:el.h || 0} : null;
    } else {
      var grp = e.target.closest('.el'), hit = grp ? grp.getAttribute('data-id') : null;
      var mates = hit ? groupOf(find(hit)) : [];
      if (e.shiftKey) {
        if (hit) mates.forEach(function (m) { toggle(m.id); });
        drag = null; showProps(); render(); return;
      }
      if (!hit || (hit !== sel && also.indexOf(hit) === -1)) {
        choose(hit);                        // a grouped thing brings its group
        also = mates.map(function (m) { return m.id; }).filter(function (id) { return id !== hit; });
      }
      else if (hit !== sel) { also.splice(also.indexOf(hit), 1); also.unshift(sel); sel = hit; }
      var movers = chosen().filter(function (m) { return !m.fill && !m.locked; });
      drag = movers.length ? {mode:'move', p:p, start:movers.map(function (m) {
        return {el:m, x:m.x || 0, y:m.y || 0, cx:m.cx};
      })} : null;
      showProps();
    }
    try { svg.setPointerCapture(e.pointerId); } catch (err) {}
    render();
  });
  svg.addEventListener('pointermove', function (e) {
    if (!drag) return;
    var p = toInches(e), dx = p.x - drag.p.x, dy = p.y - drag.p.y, el = drag.el;    // el: a resize
    if (drag.mode === 'resize') {
      el.w = Math.max(0.2, round(drag.w + (el.rotate === 90 ? dy : dx)));
      if (el.type === 'field' && el.kind === 'check') {
        el.w = Math.max(0.1, round(Math.min(drag.w, drag.h) + Math.max(dx, dy)));   // stays square
        el.h = el.w;
      }
      else if (el.type !== 'text' && el.type !== 'rule') el.h = Math.max(0.2, round(drag.h + dy));   // a rule's is its weight
    } else {
      // the distance rounded once, so everything dragged moves by the same amount
      var rdx = round(dx), rdy = round(dy);
      drag.start.forEach(function (st) {
        var m = st.el;
        if ('cx' in m) m.cx = st.cx + rdx; else m.x = st.x + rdx;
        m.y = st.y + rdy;
      });
      snapLines = null;
      if (!e.altKey) snapMove(drag.start.map(function (st) { return st.el; }));
    }
    render();
  });
  svg.addEventListener('pointerup', function () {
    if (drag) { drag = null; snapLines = null; showProps(); render(); commit(); }
  });
  // everything sharing an element's group (just the element, if it has none)
  function groupOf(el) {
    if (!el) return [];
    if (!el.group) return [el];
    return design.elements.filter(function (o) { return o.group === el.group; });
  }
  // `exact` for align and distribute, whose positions are worked out to line up
  // exactly; a nudge rounds, as typing a position does.
  function moveBy(el, dx, dy, exact) {
    if (el.fill) return;
    var r = exact ? function (v) { return v; } : round;
    if ('cx' in el) el.cx = r(el.cx + dx); else el.x = r((el.x || 0) + dx);
    el.y = r((el.y || 0) + dy);
  }

  // Align and distribute. Several selected line up with each other (their
  // outer edges, or the middle of the span); one alone lines up with its
  // panel's safe area. Distribute spaces three or more evenly between the
  // outermost two. All by what you see: the boxes drawn round them.
  function align(how) {
    commit();
    var els = chosen().filter(function (e) { return !e.fill && !e.locked; });
    if (!els.length) return;
    var boxes = els.map(bbox), ref;
    if (els.length === 1) ref = safeBox(els[0]);
    else ref = [Math.min.apply(null, boxes.map(function (b) { return b[0]; })),
                Math.min.apply(null, boxes.map(function (b) { return b[1]; })),
                Math.max.apply(null, boxes.map(function (b) { return b[0] + b[2]; })),
                Math.max.apply(null, boxes.map(function (b) { return b[1] + b[3]; }))];
    els.forEach(function (el, i) {
      var b = boxes[i], dx = 0, dy = 0;
      if (how === 'left') dx = ref[0] - b[0];
      else if (how === 'center') dx = (ref[0] + ref[2]) / 2 - (b[0] + b[2] / 2);
      else if (how === 'right') dx = ref[2] - (b[0] + b[2]);
      else if (how === 'top') dy = ref[1] - b[1];
      else if (how === 'middle') dy = (ref[1] + ref[3]) / 2 - (b[1] + b[3] / 2);
      else if (how === 'bottom') dy = ref[3] - (b[1] + b[3]);
      moveBy(el, dx, dy, true);
    });
    render(); commit();
  }
  function distribute(axis) {
    commit();
    var k = axis === 'x' ? 0 : 1;
    var items = chosen().filter(function (e) { return !e.fill && !e.locked; })
      .map(function (el) { return {el:el, b:bbox(el)}; })
      .sort(function (p, q) { return p.b[k] - q.b[k]; });
    if (items.length < 3) return;
    var first = items[0].b, last = items[items.length - 1].b;
    var used = items.reduce(function (t, it) { return t + it.b[k + 2]; }, 0);
    var gap = (last[k] + last[k + 2] - first[k] - used) / (items.length - 1), at = first[k];
    items.forEach(function (it) {
      moveBy(it.el, k === 0 ? at - it.b[0] : 0, k === 1 ? at - it.b[1] : 0, true);
      at += it.b[k + 2] + gap;
    });
    render(); commit();
  }
  function alignTools(box, n) {
    var h = document.createElement('label');
    h.textContent = n > 1 ? 'Line them up' : 'Line up with the panel';
    box.appendChild(h);
    var row = document.createElement('div'); row.className = 'tools'; box.appendChild(row);
    var tools = [['left', 'Left'], ['center', 'Centre'], ['right', 'Right'],
                 ['top', 'Top'], ['middle', 'Middle'], ['bottom', 'Bottom']];
    if (n > 2) tools.push(['x', 'Space across'], ['y', 'Space down']);
    tools.forEach(function (t) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'btn btn-sm';
      b.textContent = t[1]; b.setAttribute('data-align', t[0]);
      b.addEventListener('click', function () {
        if (t[0] === 'x' || t[0] === 'y') distribute(t[0]); else align(t[0]);
      });
      row.appendChild(b);
    });
  }

  document.addEventListener('keydown', function (e) {
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;   // their own undo
    if ((e.ctrlKey || e.metaKey) && !e.altKey) {
      var k0 = e.key.toLowerCase();
      if (k0 === 'z' && !e.shiftKey) { e.preventDefault(); undo(); return; }
      if (k0 === 'y' || (k0 === 'z' && e.shiftKey)) { e.preventDefault(); redo(); return; }
    }
    var els = chosen().filter(function (el) { return !el.locked; });   // locked: only from the layers list
    if (!els.length) return;
    var step = e.shiftKey ? 0.1 : 0.01;
    if (e.key === 'Delete' || e.key === 'Backspace') {
      commit();
      els.forEach(function (el) { layerAct(el, 'del', true); }); e.preventDefault(); return;
    }
    var d = {ArrowLeft:[-step, 0], ArrowRight:[step, 0], ArrowUp:[0, -step], ArrowDown:[0, step]}[e.key];
    if (!d) return;
    if (!nudging) commit();
    els.forEach(function (el) { moveBy(el, d[0], d[1]); });
    nudging = true;
    e.preventDefault(); render();
  });

  function showProps() {
    var box = $('wd-props'), el = sel && find(sel), n = chosen().length;
    box.innerHTML = '<h3>Selected</h3>';
    if (!el) {
      box.insertAdjacentHTML('beforeend', '<p>Click something on the ' + WHAT + '. Shift+click to pick more than one.</p>');
      return;
    }
    if (n > 1) {
      var many = document.createElement('div'); many.className = 'id';
      many.textContent = n + ' selected. Drag or use the arrow keys to move them together.';
      box.appendChild(many);
      alignTools(box, n);
      groupTools(box);
      return;
    }
    var id = document.createElement('div'); id.className = 'id';
    id.textContent = label(el) + (el.anchor ? ' · on the ' + (PAGE ? pageWhere(el.anchor, true) : el.anchor) : '');
    box.appendChild(id);
    var row = null;
    var add = function (text, key, kind, opts, half) {
      var wrap = document.createElement('div');
      var l = document.createElement('label'); l.textContent = text; wrap.appendChild(l);
      var inp = document.createElement(kind === 'textarea' ? 'textarea' : kind === 'select' ? 'select' : 'input');
      if (kind === 'select') opts.forEach(function (o) {
        var op = document.createElement('option'); op.value = o[0]; op.textContent = o[1]; inp.appendChild(op);
      });
      else if (kind !== 'textarea') inp.type = kind;
      if (kind === 'number') inp.step = 'any';
      if (kind === 'range') { inp.min = opts.min; inp.max = opts.max; inp.step = opts.step; }
      inp.value = el[key] == null ? (kind === 'range' ? opts.dflt : kind === 'select' ? opts[0][0] : '') : el[key];
      inp.addEventListener('input', function () {
        el[key] = (kind === 'number' || kind === 'range' || key === 'turn') ? (+inp.value || 0) : inp.value;
        (key === 'font' ? ensureFont(el.font) : Promise.resolve()).then(render);
      });
      wrap.appendChild(inp);
      if (half) {
        if (!row) { row = document.createElement('div'); row.className = 'row'; box.appendChild(row); }
        row.appendChild(wrap);
        if (row.children.length === 2) row = null;
      } else { row = null; box.appendChild(wrap); }
      return inp;
    };
    var check = function (text, get, set) {
      var wrap = document.createElement('label'); wrap.className = 'tick';
      var inp = document.createElement('input'); inp.type = 'checkbox'; inp.checked = !!get();
      inp.addEventListener('change', function () { commit(); set(inp.checked); showProps(); render(); commit(); });
      wrap.appendChild(inp); wrap.appendChild(document.createTextNode(' ' + text)); box.appendChild(wrap);
    };
    if (el.type === 'text') {
      add('Text', 'text', 'textarea');
      // a font gone from the library stays listed (and flagged), or the select
      // would show the first font while the box prints nothing
      add('Font', 'font', 'select', CFG.fonts.map(function (f) { return [f, f.replace(/\.ttf$/i, '')]; })
        .concat(el.font && CFG.fonts.indexOf(el.font) === -1
                ? [[el.font, el.font.replace(/\.ttf$/i, '') + ' (not in the font library)']] : []));
      add('Size (pt)', 'size', 'number', null, true); add('Line spacing', 'leading', 'number', null, true);
      add('Letter spacing (pt)', 'tracking', 'number', null, true);
      add('Align', 'align', 'select', [['left', 'Left'], ['center', 'Centre'], ['right', 'Right'],
                                       ['justify', 'Justified']], true);
      add('Box width (in)', 'w', 'number', null, true); add('Colour', 'color', 'color', null, true);
    } else if (el.type === 'rect' || el.type === 'ellipse') {
      var filled = shapeFill(el) !== 'none';
      check('Filled', function () { return filled; }, function (on) {
        el.color = on ? (el._fill || '#000000') : '';
        if (!on && filled) el._fill = shapeFill(el);
        if (!on && !el.stroke) el.stroke = '#000000';
      });
      if (filled) add('Fill', 'color', 'color', null, true);
      add('Opacity', 'opacity', 'number', null, true);
      add('Outline', 'stroke', 'color', null, true); add('Outline (pt, 0 for none)', 'stroke_w', 'number', null, true);
      if (!el.fill) { add('Width (in)', 'w', 'number', null, true); add('Height (in)', 'h', 'number', null, true); }
    } else if (el.type === 'rule') {
      add('Colour', 'color', 'color', null, true); add('Weight (pt)', 'weight', 'number', null, true);
      add('Length (in)', 'w', 'number', null, true); add('Opacity', 'opacity', 'number', null, true);
    } else if (el.type === 'barcode') {
      add('ISBN', 'isbn', 'text', null, true); add('Price code (5 digits, optional)', 'addon', 'text', null, true);
      var note = document.createElement('p'); note.className = 'note';
      note.textContent = {
        kdp: 'KDP prints a barcode here for you if this is left empty. Type the ISBN to print your own.',
        ingramspark: 'IngramSpark wants the barcode on your cover: type the ISBN. A price code of 90000 means no price.'
      }[$('wd-retailer').value] || 'Type the ISBN to print its barcode, or leave the box clear for your printer.';
      box.appendChild(note);
      if (!(el.isbn || '').trim()) check('Say "ISBN / barcode area" in the box', function () { return el.caption !== false; },
                                         function (on) { el.caption = on; });
    } else if (el.type === 'field') {
      add('Name (boxes with one name share what is typed)', 'name', 'text');
      var kindSel = add('Kind', 'kind', 'select', [['line', 'Text line'], ['area', 'Text area (several lines)'],
                                                   ['check', 'Checkbox']], true);
      var kindBefore = el.kind;
      kindSel.addEventListener('change', function () {
        // the input handler has set the new kind already: the step undo goes
        // back to is the field before it, kind and size together
        var to = el.kind; el.kind = kindBefore; commit(); el.kind = to; kindBefore = to;
        if (el.kind === 'check') { el.w = el.h = round(Math.min(el.w || 0.2, el.h || 0.2)); }
        else if ((el.w || 0) < 0.6) el.w = 2;
        showProps(); render(); commit();
      });
      add('Look', 'look', 'select', (el.kind === 'check' ? [] : [['underline', 'Underline']])
        .concat([['box', 'Box'], ['none', 'Nothing (the art shows where)']]), true).value = fieldLook(el);
      add('Line colour', 'color', 'color', null, true); add('Line (pt)', 'stroke_w', 'number', null, true);
      if (el.kind !== 'check') {
        add('Typed in', 'face', 'select', [['sans', 'Helvetica'], ['serif', 'Times'], ['mono', 'Courier']], true);
        add('Typed size (pt)', 'size', 'number', null, true);
      }
      add(el.kind === 'check' ? 'Tick colour' : 'Typed colour', 'ink', 'color', null, true);
      if (el.kind === 'check')
        add('Size (in)', 'w', 'number', null, true).addEventListener('input', function () { el.h = el.w; render(); });
      else { add('Width (in)', 'w', 'number', null, true); add('Height (in)', 'h', 'number', null, true); }
      var fnote = document.createElement('p'); fnote.className = 'note';
      fnote.textContent = 'What a reader types shows in a font every PDF viewer has. The blue tint and the ' +
                          'name show only here, with the guides on.';
      box.appendChild(fnote);
    } else if (el.type === 'image') {
      add('Zoom', 'zoom', 'range', {min:1, max:4, step:0.01, dflt:1});
      add('Show more of the left ' + String.fromCharCode(8596) + ' right', 'fx', 'range',
          {min:0, max:1, step:0.01, dflt:0.5});
      add('Show more of the top ' + String.fromCharCode(8597) + ' bottom', 'fy', 'range',
          {min:0, max:1, step:0.01, dflt:0.5});
      add('Opacity', 'opacity', 'number', null, true);
      add('Turn', 'turn', 'select', [['0', 'Upright'], ['90', 'A quarter, clockwise'], ['180', 'Upside down'],
                                     ['270', 'A quarter, anticlockwise']], true);
      if (!el.fill) { add('Width (in)', 'w', 'number', null, true); add('Height (in)', 'h', 'number', null, true); }
    } else if (el.type === 'vector') {
      var cols = vectorColours(el);
      if (cols.length) {
        var lab = document.createElement('label');
        lab.textContent = cols.length > 1 ? 'Colours' : 'Colour';
        box.appendChild(lab);
        var sw = document.createElement('div'); sw.className = 'swatches'; box.appendChild(sw);
        cols.forEach(function (c) {
          var inp = document.createElement('input'); inp.type = 'color'; inp.value = c; inp.title = c;
          var cur = c;                          // follows the colour as it is changed
          inp.addEventListener('input', function () { recolour(el, cur, inp.value); cur = inp.value; render(); });
          sw.appendChild(inp);
        });
      }
      add('Opacity', 'opacity', 'number', null, true);
      if (!el.fill) { add('Width (in)', 'w', 'number', null, true); add('Height (in)', 'h', 'number', null, true); }
    }
    if (!el.fill && !el.locked) alignTools(box, 1);
    if (el.locked) box.insertAdjacentHTML('beforeend', '<p class="note">Locked: unlock it in the layers ' +
                                          'list (□) to move it on the ' + WHAT + '.</p>');
    if (el.group) groupTools(box);
  }
  // Group the selected things, so a click on any picks up all of them; or
  // break a group up again.
  function groupTools(box) {
    var els = chosen(), row = document.createElement('div'); row.className = 'tools';
    var grouped = els.some(function (e) { return e.group; });
    var one = els.length > 1 && els.every(function (e) { return e.group && e.group === els[0].group; });
    var mk = function (text, act) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'btn btn-sm';
      b.textContent = text; b.setAttribute('data-group', act);
      b.addEventListener('click', function () {
        commit();
        var ids = act === 'ungroup' ? groupOf(find(sel)) : chosen();
        if (act === 'group') { var gid = 'grp-' + (++seq); ids.forEach(function (e) { e.group = gid; }); }
        else ids.forEach(function (e) { delete e.group; });
        showProps(); render(); commit();
      });
      row.appendChild(b);
    };
    if (els.length > 1 && !one) mk('Group', 'group');
    if (grouped) mk('Ungroup', 'ungroup');
    if (row.children.length) box.appendChild(row);
  }

  // ---- adding things ------------------------------------------------------------
  function addEl(el) { commit(); el.id = el.type + '-' + (++seq); design.elements.push(el); choose(el.id); showProps(); }
  $('wd-add-text').addEventListener('click', function () {
    addEl({type:'text', anchor:'front', x:1, y:4, w:4, text:'New text', font:pick('EBGaramond-Regular.ttf'),
           size:20, leading:1.2, color:'#ffffff', align:'center', tracking:0});
    ensureFont(find(sel).font).then(render);
  });
  $('wd-add-rect').addEventListener('click', function () {
    addEl({type:'rect', anchor:'front', x:0.5, y:6.5, w:5, h:0.6, color:'#000000', opacity:0.4});
    render();
  });
  $('wd-add-ellipse').addEventListener('click', function () {
    addEl({type:'ellipse', anchor:'front', x:2, y:3, w:2, h:2, color:'', stroke:'#ffffff', stroke_w:1.5});
    render();
  });
  $('wd-add-rule').addEventListener('click', function () {
    addEl({type:'rule', anchor:'front', x:2, y:5, w:2, weight:1, color:'#ffffff'});
    render();
  });
  $('wd-add-field').addEventListener('click', function () {
    var fields = design.elements.filter(function (e) { return e.type === 'field'; });
    var n = fields.length + 1;
    // a name no box has yet: after a delete, "Field <count + 1>" may be taken,
    // and two boxes of one name share one value in the PDF
    var taken = {};
    fields.forEach(function (e) {
      taken[String(e.name || '').replace(/\./g, ' ').split(/\s+/).join(' ').trim()] = true;
    });
    var k = n;
    while (taken['Field ' + k]) k++;
    addEl({type:'field', kind:'line', name:'Field ' + k, anchor:'front', x:1, y:1 + 0.5 * ((n - 1) % 12),
           w:2.5, h:0.3, look:'underline', color:'#000000', stroke_w:0.75, face:'sans', size:10, ink:'#000000'});
    render();
  });
  $('wd-add-barcode').addEventListener('click', function () {
    commit();
    var have = design.elements.find(function (e) { return e.type === 'barcode'; });
    if (have) { choose(have.id); showProps(); render(); return; }
    var bc = barcodeBox(g.panel_w, g.panel_h);
    bc.id = 'barcode-' + (++seq); design.elements.push(bc); choose(bc.id); showProps(); render();
  });

  // ---- review quotes ----------------------------------------------------------------
  // A quote and its source, or a "Praise for" block of three, on the back cover:
  // set in the design's own faces (the italic of its text face for the quotes,
  // where the library has one) and grouped, so each moves as one.
  var QUOTES = [['A gripping, beautifully written story that stays with you long after the last page.',
                 'Name, Publication'],
                ['Utterly absorbing. I could not put it down.', 'Name, Author of Another Book'],
                ['Clever, moving and wonderfully strange.', 'Name, Publication']];
  function italicOf(f) {
    var it = f.replace(/-(Regular|Bold|Medium|Book)\.ttf$/i, '-Italic.ttf');
    return CFG.fonts.indexOf(it) !== -1 ? it : f;
  }
  function quotePreset(kind) {
    commit();
    var f = designFaces(), s = geo.safe, col = round(g.panel_w - 2 * s - 0.5), x = round(s + 0.25);
    var quotes = kind === 'praise' ? QUOTES : QUOTES.slice(0, 1), gid = 'grp-' + (++seq), els = [];
    if (kind === 'praise') {
      var book = $('wd-project').value ? currentBook : null;
      els.push({type:'text', text:'PRAISE FOR ' + ((book && book.title) || 'MY BOOK').toUpperCase(), font:f.head,
                size:11, tracking:2.4, leading:1.3, color:f.headColor, align:'center', gap:0.25});
    }
    quotes.forEach(function (q) {
      els.push({type:'text', text:'\u201c' + q[0] + '\u201d', font:italicOf(f.body), size:12, tracking:0,
                leading:1.35, color:f.bodyColor, align:'center', gap:0.06});
      els.push({type:'text', text:'\u2014 ' + q[1], font:f.body, size:9, tracking:1, leading:1.3,
                color:f.bodyColor, align:'center', gap:0.22});
    });
    return Promise.all(els.map(function (e) { return ensureFont(e.font); })).then(function () {
      var y = 0.75;
      els.forEach(function (e) {
        var gap = e.gap; delete e.gap;
        Object.assign(e, {anchor:'back', x:x, w:col, y:round(y), group:gid, id:'text-' + (++seq)});
        y += bbox(e)[3] + gap;
        design.elements.push(e);
      });
      choose(els[0].id); also = els.slice(1).map(function (e) { return e.id; });
      showProps(); render(); commit();
    });
  }
  $('wd-quote-one').addEventListener('click', function () { quotePreset('one'); });
  $('wd-quote-praise').addEventListener('click', function () { quotePreset('praise'); });

  // ---- zoom -----------------------------------------------------------------------------
  var zoom = 1;
  function setZoom(z) {
    zoom = Math.min(Math.max(z, 0.5), 4);
    svg.style.width = (zoom * 100) + '%';
    $('wd-zoom-level').textContent = Math.round(zoom * 100) + '%';
  }
  $('wd-zoom-in').addEventListener('click', function () { setZoom(zoom * 1.25); });
  $('wd-zoom-out').addEventListener('click', function () { setZoom(zoom / 1.25); });
  $('wd-zoom-level').addEventListener('click', function () { setZoom(1); });
  function useArt(where) {
    commit();
    var src = $('wd-art-pick').value;
    if (where === 'place') { addEl({type:'image', anchor:'front', x:1.5, y:2, w:3, h:3, src:src}); render(); return; }
    var el = design.elements.find(function (e) { return e.type === 'image' && e.fill === where; });
    if (el) { el.src = src; choose(el.id); showProps(); }
    else {                                          // just above that panel's colour
      // its ground: a colour, or (after Customise) a drawn vector filling the
      // panel - the art goes above the last of them, or it would sit underneath
      var bg = -1;
      // (on a spread a ground filling the whole sheet is under both pages)
      design.elements.forEach(function (e, i) {
        if (e.type !== 'image' && (e.fill === where || (e.fill === 'sheet' && where !== 'sheet'))) bg = i;
      });
      var img = {id:'image-' + (++seq), type:'image', fill:where, src:src};
      design.elements.splice(bg + 1, 0, img); choose(img.id); showProps();
    }
    render();
  }
  $('wd-art-front').addEventListener('click', function () { useArt('front'); });
  $('wd-art-back').addEventListener('click', function () { useArt('back'); });
  $('wd-art-place').addEventListener('click', function () { useArt('place'); });
  $('wd-art-upload').addEventListener('click', function () { $('wd-art-file').click(); });
  $('wd-art-file').addEventListener('change', function () {
    var f = this.files && this.files[0];
    if (!f) return;
    var fd = new FormData(); fd.append('asset', f);
    fetch('/cover/asset/upload', {method:'POST', body:fd}).then(function (r) { return r.json(); }).then(function (j) {
      if (!j.ok) { alert(j.error || 'That image could not be added.'); return; }
      var op = document.createElement('option'); op.value = op.textContent = j.filename;
      $('wd-art-pick').appendChild(op); $('wd-art-pick').value = j.filename;
    });
    this.value = '';
  });
  $('wd-reset').addEventListener('click', function () {
    if (!confirm('Start over with the example design? Your current design will be replaced.')) return;
    commit();
    design = starter($('wd-project').value ? currentBook : null, PAGE ? PAGE.info.geometry : g);
    choose(null); showProps();
    loadFonts().then(render);
    if (PAGE) kindUi();
  });
  $('wd-guides').addEventListener('change', render);

  // ---- jacket flaps ---------------------------------------------------------------
  // What a dust jacket carries on its flaps, laid out the way the template wraps
  // lay them out (engine._paint_flap): the title over the jacket copy in front,
  // "About the author" over the photo and bio at the back. Set in the design's
  // own faces and colours - its largest type for headings, its longest for text.
  var FLAP_COPY = 'The jacket copy goes here: what the book is about, in a paragraph or two ' +
    'that a reader takes in with the book open in their hands.';
  var FLAP_BIO = 'A few lines about the author: where they live, what else they have written, ' +
    'and why they wrote this one.';
  function designFaces() {
    var texts = design.elements.filter(function (e) { return e.type === 'text' && e.font; });
    var head = texts.slice().sort(function (a, b) { return b.size - a.size; })[0];
    var body = texts.slice().sort(function (a, b) { return String(b.text).length - String(a.text).length; })[0];
    return {head: head ? head.font : pick('EBGaramond-Bold.ttf'), headColor: head ? head.color : '#fbf3e2',
            body: body ? body.font : pick('EBGaramond-Regular.ttf'), bodyColor: body ? body.color : '#efe7d6'};
  }
  function flapPreset(side) {
    if (!g.flap) return Promise.resolve();
    commit();
    var f = designFaces(), book = $('wd-project').value ? currentBook : null;
    var pad = Math.max(geo.safe, Math.min(0.42, g.flap * 0.14)), col = round(g.flap - 2 * pad);
    var anchor = side === 'front' ? 'front' : 'back';
    // the front flap's copy is kept to its fold, which moves when the trim does
    var x = round(side === 'front' ? pad : -g.flap + pad);
    var head = {type:'text', anchor:anchor, x:x, y:0.75, w:col, leading:1.3, align:'center'};
    if (side === 'front') head.flap = 'front';
    if (side === 'front')
      Object.assign(head, {text:((book && book.title) || 'My Book').toUpperCase(), font:f.head, size:13,
                           tracking:1.2, color:f.headColor});
    else
      Object.assign(head, {text:'ABOUT THE AUTHOR', font:f.body, size:8, tracking:2.6, color:f.headColor});
    var body = {type:'text', anchor:anchor, x:x, w:col, font:f.body, size:9.5, leading:1.42, flap:head.flap,
                color:f.bodyColor, align:'justify', tracking:0,
                text:side === 'front' ? (book && (book.flap_blurb || book.blurb)) || FLAP_COPY
                                      : (book && book.flap_bio) || FLAP_BIO};
    var photo = side === 'back' && book && book.photo ? {type:'image', anchor:anchor, src:book.photo} : null;
    return Promise.all([ensureFont(head.font), ensureFont(body.font)]).then(function () {
      // the preset fills the flap: what was on it goes (one undo brings it back)
      var onFlap = function (e) {
        if (e.fill) return false;
        var b = bbox(e), mid = b[0] + b[2] / 2;
        return side === 'front' ? mid > g.front_x + g.panel_w : mid < g.back_x;
      };
      design.elements = design.elements.filter(function (e) { return !onFlap(e); });
      [head, photo, body].forEach(function (el) { if (el) el.id = el.type + '-' + (++seq); });
      var y = head.y + bbox(head)[3] + 0.2;
      if (photo) {
        photo.w = round(Math.min(1.5, col)); photo.h = round(photo.w * 1.25);
        photo.x = round(x + (col - photo.w) / 2); photo.y = round(y); y += photo.h + 0.2;
      }
      body.y = round(y);
      [head, photo, body].forEach(function (el) { if (el) design.elements.push(el); });
      choose(head.id); also = [photo, body].filter(Boolean).map(function (el) { return el.id; });
      showProps(); render(); commit();
    });
  }
  $('wd-flap-front').addEventListener('click', function () { flapPreset('front'); });
  $('wd-flap-back').addEventListener('click', function () { flapPreset('back'); });

  // ---- start from a template ("Customise this design") ------------------------------
  // The template's wrap - or the book's own cover - converted by the server into
  // elements, laid out for this book and printer. One undo goes back.
  function customise(from) {
    var msg = $('wd-from-msg'), pid = $('wd-project').value;
    if (!from) return Promise.resolve();
    msg.textContent = 'Converting…';
    return post('/wrap-designer/customise', {template: from === '@book' ? '' : from, project: pid,
                                             settings: settings()})
      .then(function (res) {
        // another book opened while this converted: the result is that
        // book's cover, not this one's - put on the page, Save wrote it here
        if ($('wd-project').value !== pid) {
          msg.textContent = 'Another book was opened before the conversion came back: nothing changed. Start again for this book.';
          return;
        }
        if (!res.ok) { msg.textContent = res.error; return; }
        commit();
        design = res.design; choose(null); showProps();
        return loadFonts().then(function () {
          render(); commit();
          msg.textContent = 'Started from ' + res.name + (pid ? ', not saved to the book yet.' : '.') +
            (res.notes.length ? ' ' + res.notes.join(' ') : '');
        });
      }).catch(function () { msg.textContent = 'No answer from the app.'; });
  }
  $('wd-from-btn').addEventListener('click', function () { customise($('wd-from').value); });

  // ---- a book's cover ---------------------------------------------------------------
  // With a book picked, its trim is its style's and its printer, paper and
  // binding are its Send to print settings; Save keeps the design with the book.
  var savedJSON = null;                 // the design as last saved to (or loaded from) the book
  var currentBook = null;
  function markDirty() {
    if (PAGE) {
      if (savedJSON !== null && JSON.stringify(pageDoc(design)) !== savedJSON) $('wd-page-status').textContent = 'Unsaved changes';
      return;
    }
    var pid = $('wd-project').value, st = $('wd-save-status');
    if (!pid || savedJSON === null) return;
    if (JSON.stringify(design) !== savedJSON) st.textContent = 'Unsaved changes';
  }
  function lockTrim(w, h) {
    var sel = $('wd-trim'), v = w + 'x' + h;
    if (!Array.prototype.some.call(sel.options, function (o) { return o.value === v; })) {
      var op = document.createElement('option'); op.value = v;
      op.textContent = w + ' × ' + h + ' in (this book’s style)'; sel.appendChild(op);
    }
    sel.value = v; sel.disabled = true;
  }
  function bookUi(on) {
    $('wd-save-group').style.display = on ? 'inline-flex' : 'none';
    if (!on) { $('wd-trim').disabled = false; $('wd-book-note').hidden = true; $('wd-save-status').textContent = ''; }
  }
  var shownPid = '';                    // the book whose design and settings are on the page
  var openSeq = 0;                      // only the latest openBook may fill the page
  function openBook(pid, keepLocal) {
    var seq = ++openSeq;
    function stale() { return seq !== openSeq; }
    bookUi(!!pid);
    shownPid = null;                      // nothing may be saved until this book has loaded
    if (!pid) { savedJSON = null; currentBook = null; shownPid = ''; persist(); return regeometry(); }
    return fetch('/wrap-designer/project/' + encodeURIComponent(pid)).then(function (r) { return r.json(); })
      .then(function (b) {
        // a slower answer for a book the picker has since left must not
        // replace the design on the page (Save would write it to the other book)
        if (stale()) return;
        var s = b.settings;
        $('wd-retailer').value = s.wrap_retailer; $('wd-paper').value = s.wrap_paper;
        $('wd-binding').value = s.wrap_binding; $('wd-pages').value = s.pages;
        lockTrim(s.wrap_trim_w, s.wrap_trim_h);
        $('wd-name').value = b.title || $('wd-name').value;
        $('wd-use-cover').checked = b.is_cover || !b.design;
        var note = $('wd-book-note');
        note.hidden = false;
        note.textContent = (b.pages_known
          ? 'Pages are from this book’s last build; Send to print sizes the spine from the real count.'
          : 'This book hasn’t been built yet, so the page count is a guess. Send to print sizes the spine from the real count.')
          + (b.is_cover ? ' This design is the book’s cover.' : '');
        savedJSON = b.design ? JSON.stringify(b.design) : null;
        currentBook = b;
        choose(null); showProps();
        $('wd-save-status').textContent = b.saved ? 'Saved ' + b.saved.replace('T', ' ') : 'Not saved to this book yet';
        // the geometry first, so an example design can be laid out for this book
        return fetchGeometry().then(function () {
          if (stale()) return;
          if (!keepLocal) design = b.design || starter(b, g);
          return loadFonts();
        }).then(function () {
          if (stale()) return;
          render(); resetHistory();
          if ($('wd-project').value === pid) shownPid = pid;
        });
      });
  }
  // the design on the page is the only working copy: switching books replaces it
  function bookDirty() {
    return savedJSON === null ? past.length > 0 || snapshot() !== lastSnap
                              : JSON.stringify(design) !== savedJSON;
  }
  $('wd-project').addEventListener('change', function () {
    if (shownPid !== null && this.value !== shownPid && bookDirty() &&
        !confirm('Open another book? The design you have here has unsaved changes, and they will be lost.')) {
      this.value = shownPid; return;
    }
    openBook(this.value, false);
  });
  $('wd-save').addEventListener('click', function () {
    var pid = $('wd-project').value, st = $('wd-save-status');
    if (!pid) return;
    // the design on the page belongs to the book that last finished loading
    if (pid !== shownPid) { st.textContent = 'Still opening this book. Save again in a moment.'; return; }
    st.textContent = 'Saving…';
    // what was sent: an edit made while the save is on its way stays unsaved,
    // and an answer that comes back after another book was opened is ignored
    var sent = JSON.stringify(design), book = currentBook;
    post('/wrap-designer/project/' + encodeURIComponent(pid) + '/save',
         {design: design, settings: settings(), use_as_cover: $('wd-use-cover').checked})
      .then(function (res) {
        if (book !== currentBook) return;
        if (!res.ok) { st.textContent = res.error; return; }
        savedJSON = sent;
        st.textContent = JSON.stringify(design) !== sent ? 'Unsaved changes'
          : 'Saved ' + res.saved.replace('T', ' ') + (res.is_cover ? ' · the book’s cover' : '');
      }).catch(function () { if (book === currentBook) st.textContent = 'Not saved: no answer from the app.'; });
  });

  // ---- server: geometry and the real PDF ------------------------------------------
  function post(url, body) {
    return fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)})
      .then(function (r) { return r.json(); });
  }
  function fetchGeometry() {
    if (PAGE) {                           // the book's trim, from the page's own info
      geo = {geometry: null, safe: PAGE.info.safe, spine_safe: 0, warnings: []};
      pageGeometry();
      return Promise.resolve();
    }
    return post('/wrap-designer/geometry', settings()).then(function (res) {
      geo = res; g = res.geometry;
      $('wd-flaps').hidden = !g.flap;      // flap presets only where there are flaps
    });
  }
  function regeometry() { return fetchGeometry().then(render); }
  SETTINGS.forEach(function (id) { $(id).addEventListener('change', function () { persist(); regeometry(); }); });
  $('wd-pages').addEventListener('input', regeometry);

  $('wd-proof-btn').addEventListener('click', function () {
    var msg = $('wd-proof-msg');
    msg.className = ''; msg.textContent = 'Building the PDF…';
    var proof = PAGE ? post('/page-designer/' + encodeURIComponent(PAGE.pid) + '/proof',
                            {design:design, name:$('wd-page-name').value || 'page'})
                     : post('/wrap-designer/build', {design:design, settings:settings(), name:$('wd-name').value});
    proof.then(function (res) {
      if (!res.ok) { msg.className = 'bad'; msg.textContent = res.error; return; }
      var bad = [], count = 0;
      design.elements.forEach(function (el) {
        if (el.type !== 'text' || el.hidden || !metrics[el.font]) return;   // hidden isn't printed
        count++;
        var mine = layout(el).map(function (l) { return l[0]; });
        if (JSON.stringify(mine) !== JSON.stringify(res.lines[el.id])) bad.push(label(el));
      });
      msg.className = bad.length ? 'bad' : 'ok';
      msg.textContent = bad.length
        ? 'These break into lines differently in the PDF than on screen: ' + bad.join(', ')
        : 'Built. All ' + count + ' text boxes break into lines exactly as they do here.';
      $('wd-proof').innerHTML = '';
      if (res.png) { var img = new Image(); img.alt = 'The ' + (PAGE ? 'page' : 'wrap') + ' as printed'; img.src = res.png; $('wd-proof').appendChild(img); }
      var a = document.createElement('a'); a.className = 'btn btn-sm'; a.href = res.pdf;
      a.textContent = 'Download the PDF'; a.style.marginTop = '8px';
      $('wd-proof').appendChild(a);
    }).catch(function () { msg.className = 'bad'; msg.textContent = 'No answer from the app. Is it still running?'; });
  });

  function ensureFont(f) {
    if (!f) return Promise.resolve();
    return Promise.all([WD.loadFont(f), WD.metrics(f).then(function (m) { metrics[f] = m; })])
      .catch(function () {});
  }
  function loadFonts() {
    var used = design.elements.filter(function (e) { return e.font; }).map(function (e) { return e.font; });
    return Promise.all(used.filter(function (f, i) { return used.indexOf(f) === i; }).map(ensureFont));
  }
  // ---- two-page spreads (#74 Phase 6c) ----------------------------------------------
  // A spread is a page design with `spread: true`, on a sheet two pages wide
  // (wrap_design.page_geometry spread=True): `back` is the left page, `front`
  // the right. Turning a page into a spread keeps its elements on the side
  // chosen; turning a spread back into a page keeps one side and says what
  // falls off.
  function pageDoc(d) {
    return d.spread ? {elements: d.elements, spread: true} : {elements: d.elements};
  }
  function pageGeometry() {
    g = design.spread ? PAGE.info.spread_geometry : PAGE.info.geometry;
    if (geo) geo.geometry = g;
  }
  function pageWhere(a, isAnchor) {
    if (!g || !g.spread) return isAnchor ? 'page' : 'whole page';
    return a === 'back' ? 'left page' : a === 'front' ? 'right page' : (isAnchor ? 'spread' : 'whole spread');
  }
  function toSpread(side) {
    var a = side === 'left' ? 'back' : 'front', pg = PAGE.info.geometry;
    design.elements.forEach(function (el) {
      if (el.fill) { el.fill = a; return; }   // on one page every fill covered the page
      if (!el.anchor || el.anchor === 'sheet') {
        if ('x' in el) el.x = round(el.x - pg.edge);
        el.y = round((el.y || 0) - pg.edge);
      }
      el.anchor = a;
    });
    design.spread = true;
  }
  function toPage(side) {
    var a = side === 'left' ? 'back' : 'front', sg = PAGE.info.spread_geometry, keep = [], gone = [];
    design.elements.forEach(function (el) {
      var on = el.fill || el.anchor || 'sheet';
      if (el.fill) {
        if (on !== 'sheet' && on !== a) { gone.push(label(el)); return; }
        el = Object.assign({}, el, {fill: 'front'});
      } else if (on === 'sheet') {
        var bb = bbox(el), mid = bb[0] + bb[2] / 2;
        if ((mid < sg.spine_x) !== (a === 'back')) { gone.push(label(el)); return; }
        el = Object.assign({}, el, {anchor: 'front', y: round((el.y || 0) - sg.edge)});
        if ('x' in el) el.x = round(el.x - origin(a)[0]);
      } else {
        // a page's element goes by where it is drawn too, not the page it was
        // put on: one dragged across the fold was offered to the wrong side
        var eb = bbox(el), side = (eb[0] + eb[2] / 2) < sg.spine_x ? 'back' : 'front';
        if (side !== a) { gone.push(label(el)); return; }
        var moved = {anchor: 'front'};
        if ('x' in el && on !== a) moved.x = round(el.x + origin(on)[0] - origin(a)[0]);
        el = Object.assign({}, el, moved);
      }
      keep.push(el);
    });
    return {elements: keep, gone: gone};
  }
  function kindUi() {
    var k = $('wd-page-kind');
    if (!k) return;
    k.innerHTML = '';
    (design.spread
      ? [['spread', 'Two-page spread'], ['page-left', 'One page: keep the left page'],
         ['page-right', 'One page: keep the right page']]
      : [['page', 'One page'], ['spread-right', 'Two-page spread: this page on the right'],
         ['spread-left', 'Two-page spread: this page on the left']]).forEach(function (o) {
      var op = document.createElement('option'); op.value = o[0]; op.textContent = o[1]; k.appendChild(op);
    });
    k.value = design.spread ? 'spread' : 'page';
    $('wd-art-front').textContent = design.spread ? 'Right page' : 'Whole page';
    $('wd-art-left').style.display = $('wd-art-sheet').style.display = design.spread ? '' : 'none';
  }
  function setKind(v) {
    if (v === 'spread-right' || v === 'spread-left') {
      commit(); toSpread(v === 'spread-left' ? 'left' : 'right');
    } else if (v === 'page-right' || v === 'page-left') {
      var side = v === 'page-left' ? 'left' : 'right', res = toPage(side);
      if (res.gone.length && !confirm('A single page keeps only the ' + side + ' page. These would be left off: ' +
                                      res.gone.join(', ') + '. Go on?')) { kindUi(); return false; }
      commit(); design.elements = res.elements; delete design.spread;
    } else return false;
    also = also.filter(find);
    if (sel && !find(sel)) sel = null;
    showProps(); render(); commit(); kindUi(); markDirty(); persist();
    return true;
  }

  // ---- a page of a book (page mode) ----------------------------------------------
  // The book's designs are listed in the picker; Save keeps the one open with
  // the book under its name, which is how the manuscript places it.
  var pageBase = PAGE ? '/page-designer/' + encodeURIComponent(PAGE.pid) : '';
  function fillPicker() {
    var pickEl = $('wd-page-pick');
    pickEl.innerHTML = '';
    var op = document.createElement('option'); op.value = ''; op.textContent = 'New page…'; pickEl.appendChild(op);
    PAGE.info.designs.forEach(function (d) {
      var o = document.createElement('option'); o.value = d.name;
      o.textContent = d.name + (d.spread ? ' (spread)' : ''); pickEl.appendChild(o);
    });
    pickEl.value = PAGE.name;
    $('wd-page-delete').disabled = !PAGE.name;
  }
  var draftRecovered = false, openGen = 0;
  function openPage(name, keepLocal) {
    var d = PAGE.info.designs.find(function (x) { return x.name === name; });
    PAGE.name = d ? name : '';
    PAGE.base = d ? (d.saved || '') : '';
    openGen++;
    $('wd-page-name').value = PAGE.name;
    savedJSON = d ? JSON.stringify(pageDoc(d)) : null;
    // a new page's draft brought back from this browser is unsaved work,
    // though it has no history yet: switching away asked nothing and lost it
    draftRecovered = !!(keepLocal && !d);
    if (!keepLocal) design = d ? JSON.parse(JSON.stringify(pageDoc(d))) : pageStarter(PAGE.info.geometry);
    // the address names the page that is open, so a reload opens it again
    // (the picker left the first one in it, and its draft was thrown away)
    try {
      var u = new URL(location.href);
      if (PAGE.name) u.searchParams.set('design', PAGE.name); else u.searchParams.delete('design');
      history.replaceState(history.state, '', u.toString());
    } catch (e) {}
    $('wd-page-status').textContent = d ? (d.saved ? 'Saved ' + d.saved.replace('T', ' ') : '')
                                        : 'Not saved to this book yet';
    fillPicker(); choose(null); showProps();
    return loadFonts().then(function () { render(); resetHistory(); kindUi(); });
  }
  function pageDirty() {
    return savedJSON === null ? (past.length > 0 || draftRecovered)
                              : JSON.stringify(pageDoc(design)) !== savedJSON;
  }
  if (PAGE) {
    $('wd-page-kind').addEventListener('change', function () { setKind(this.value); });
    $('wd-art-left').addEventListener('click', function () { useArt('back'); });
    $('wd-art-sheet').addEventListener('click', function () { useArt('sheet'); });
    $('wd-page-pick').addEventListener('change', function () {
      var to = this.value;
      if (pageDirty() && !confirm('Leave this page? Its unsaved changes will be lost.')) { this.value = PAGE.name; return; }
      openPage(to, false);
    });
    $('wd-page-save').addEventListener('click', function () {
      var st = $('wd-page-status');
      st.textContent = 'Saving…';
      // what was sent, and which opening of a page it was sent from: an answer
      // that comes back after another page was opened (or more was drawn)
      // must not mark that as saved, nor put this page's name on it
      var sentDoc = JSON.stringify(pageDoc(design)), gen = openGen;
      post(pageBase + '/save', {name: $('wd-page-name').value, was: PAGE.name, design: design}).then(function (res) {
        if (!res.ok) { if (gen === openGen) st.textContent = res.error; return; }
        PAGE.info.designs = res.designs;
        if (gen !== openGen) { fillPicker(); return; }
        PAGE.name = res.name; PAGE.base = res.saved; draftRecovered = false;
        $('wd-page-name').value = res.name;
        savedJSON = sentDoc;
        fillPicker(); persist();
        try {
          var u = new URL(location.href); u.searchParams.set('design', res.name);
          history.replaceState(history.state, '', u.toString());
        } catch (e) {}
        st.textContent = 'Saved ' + res.saved.replace('T', ' ') + ' · place it with ~~~ page src="' + res.name + '"';
      }).catch(function () { if (gen === openGen) st.textContent = 'Not saved: no answer from the app.'; });
    });
    // the page alone at trim size, its boxes live: a handout to download
    $('wd-sheet-btn').addEventListener('click', function () {
      var m = $('wd-sheet-msg');
      m.textContent = 'Building the sheet…';
      post(pageBase + '/sheet', {design: design, name: $('wd-page-name').value || 'page'}).then(function (res) {
        if (!res.ok) { m.textContent = res.error; return; }
        m.textContent = res.fields ? res.fields + ' fillable field' + (res.fields > 1 ? 's' : '') + '. '
                                   : 'No fillable boxes on this page: it prints as it is. ';
        var a = document.createElement('a'); a.href = res.pdf; a.textContent = 'Download the sheet';
        a.id = 'wd-sheet-link'; m.appendChild(a);
      }).catch(function () { m.textContent = 'No answer from the app. Is it still running?'; });
    });
    $('wd-page-delete').addEventListener('click', function () {
      if (!PAGE.name || !confirm('Delete the page "' + PAGE.name + '" from this book? A manuscript that places it ' +
                                 'will show a "missing page design" box until you place another.')) return;
      post(pageBase + '/delete', {name: PAGE.name}).then(function (res) {
        PAGE.info.designs = res.designs;
        openPage('', false);
      });
    });
  }

  var start = CFG.startProject || '';
  // a working copy kept by an older version (its barcode box was a plain rect)
  // is brought up to date by the server first, as a book's design is
  var upgraded = (saved && saved.design && saved.design.elements)
    ? post('/wrap-designer/upgrade', {design: design})
        // only the elements come back: the rest (a spread's `spread`) is kept
        .then(function (res) { if (res.ok) design.elements = res.design.elements; }).catch(function () {})
    : Promise.resolve();
  var startPromise = upgraded.then(function () {
    if (PAGE) {
      return fetch(pageBase).then(function (r) { return r.json(); }).then(function (info) {
        PAGE.info = info;
        $('wd-page-book').value = info.title || '';
        return fetchGeometry().then(function () {
          var d = info.designs.find(function (x) { return x.name === PAGE.name; });
          if (!d) PAGE.name = '';
          var keep = !!saved;
          // the working copy began from an older save than the book now holds
          // (saved again in another browser): without changes of its own it
          // simply gives way; with them, the writer chooses
          // (a copy kept before this was recorded has no `base`: kept, as it was)
          if (keep && d && saved.page.base !== undefined && (saved.page.base || '') !== (d.saved || '')) {
            keep = saved.page.dirty
              ? confirm('The page "' + d.name + '" was saved again elsewhere after your unsaved changes here ' +
                        'were made.\n\nOK keeps your changes (saving them replaces the newer version). ' +
                        'Cancel opens the newer saved version.')
              : false;
          }
          return openPage(PAGE.name, keep);
        });
      });
    }
    if (start && Array.prototype.some.call($('wd-project').options, function (o) { return o.value === start; })) {
      $('wd-project').value = start;
      return openBook(start, saved && saved.settings && saved.settings['wd-project'] === start);
    }
    if ($('wd-project').value)
      return openBook($('wd-project').value, true);   // carry on with the local working copy
    return loadFonts().then(regeometry);
  });
  startPromise.then(function () {
    resetHistory();
    var from = CFG.startFrom;             // arrived from a template's "Customise"
    if (from && !PAGE &&Array.prototype.some.call($('wd-from').options, function (o) { return o.value === from; })) {
      $('wd-from').value = from;
      return customise(from);
    }
  }).then(function () { window.WD_READY = true; });
  $('wd-undo').addEventListener('click', undo);
  $('wd-redo').addEventListener('click', redo);

  // for the browser test: the live design and the geometry it is drawn against
  window.WD_EDITOR = { design: function () { return design; }, geometry: function () { return g; },
                       layout: layout, regeometry: regeometry, commit: commit, imageFit: imageFit,
                       undo: undo, redo: redo, customise: customise, bbox: bbox, safeBox: safeBox,
                       align: align, distribute: distribute, flapPreset: flapPreset,
                       quotePreset: quotePreset, setZoom: setZoom, snapMove: snapMove, setKind: setKind,
                       select: function (ids) { choose(ids[0] || null); also = ids.slice(1); showProps(); render(); } };
})();
