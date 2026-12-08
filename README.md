# Typeset Studio

[![Licence: MIT](https://img.shields.io/badge/Licence-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](#running-it-windows)
[![Offline](https://img.shields.io/badge/Runs-fully%20offline-2ea44f.svg)](#on-the-network)

A small, private tool for setting print-ready book interiors. It runs on your own
computer, opens in your browser, and turns a manuscript into a typeset 6×9 (or any
trim) PDF with the fonts embedded — ready for KDP or IngramSpark.

It is built around **styles**: a style is the complete typographic recipe for a
book's interior (trim, margins, body type, chapter openings, scene breaks, running
heads, page numbers, fonts). You build a style once, then **duplicate it per customer**
and tweak only what that book needs.

Current version **1.16.7** — see [CHANGELOG.md](CHANGELOG.md) for what's new. The **About**
page (linked in the footer) shows the version you're running.

### On the network

Typeset Studio works entirely offline and sends nothing anywhere. The one exception is
optional and **off by default** — on the About page you can switch on a
once-a-day check for new releases, which reads a version number from the project's releases
feed and tells you if there's a newer one. No account, no identifier, no telemetry; it never
installs anything by itself; and if you're offline it fails quietly. Turning it off again
also forgets what it learned.

---

## What it does

You hand it a manuscript — Markdown, or a Word file — and it hands back a PDF with the
fonts embedded, set at whatever trim you're printing at, ready to upload. The same source
also produces an EPUB, so the ebook and the paperback come out of one file instead of two
that slowly drift apart.

Most of the work lives in a style: the trim, the margins, the body face, how a chapter
opens, what a scene break looks like, what sits in the running heads. Build one for a kind
of book and then reuse it — duplicate it per customer and change only what that book needs.

Around that there's a cover designer (24 templates, and a print wrap that works the spine
width out from your page count and paper stock), an editor for writing in the app without
leaving Markdown behind, and a checker that looks for the things a print shop would send
back.

It runs on your own machine and sends nothing anywhere.

![The Styles home page](docs/images/shot-styles.jpg)

## Contents

- [Running it](#running-it-windows) · [macOS / Linux](#running-it-macos--linux)
- [Using it](#using-it) — [writing in the app](#writing-in-the-app-and-getting-your-words-back),
  [markup](#manuscript-markup), [Word files](#word-files), [notes](#endnotes),
  [links](#links), [lists & quotations](#lists-quotations-and-aligned-passages),
  [tables](#tables), [illustrations](#illustrations)
- [Building a style per customer](#building-a-style-per-customer) —
  [ornaments](#scene-break-ornaments), [chapter art](#chapter-opening-art)
- [Fonts](#fonts) · [Preview](#seeing-the-book-before-you-build-it) ·
  [Checking the ebook](#checking-the-ebook)
- [Handing off to print](#handing-off-to-print) —
  [press-ready interiors](#press-ready-interiors), [the colour screen PDF](#the-colour-screen-pdf),
  [full-bleed pages](#full-bleed-pages), [designed pages](#designed-pages),
  [the wrap](#the-print-wrap--paperback-or-hardcover)
- [Contributing](#contributing) · [Licence](#licence) · [Folder map](#folder-map)

---

## Running it (Windows)

1. Make sure **Python 3.10+** is installed. If not, get it from
   <https://www.python.org/downloads/> and tick **"Add Python to PATH"** during setup.
2. Double-click **`run.bat`**.
   - The first run sets up a private workspace and installs what it needs (about a minute).
   - Every run after that starts immediately.
3. A browser tab opens at <http://127.0.0.1:5050>. Keep the little black window open
   while you work; close it to stop the tool. If 5050 is already in use (the installed
   app is open, say), it picks the next free port — 5051, 5052… — and says so in that
   window.

## Running it (macOS / Linux)

1. Make sure **Python 3.10+** is installed (`brew install python`, or
   `sudo apt install python3 python3-venv`).
2. Run **`./run.sh`** from a terminal in this folder. As on Windows, the first run
   makes a private workspace and installs what it needs; later runs start straight away.
3. A browser tab opens at <http://127.0.0.1:5050> (or the next free port, which the
   terminal names, if 5050 is taken). Ctrl-C in the terminal stops it.

Everything the app does is pure Python — the same PDFs and EPUBs come out on every
platform. The one difference is the packaged build: the Windows installer exists, and
macOS and Linux are run-from-source for now.

Or by hand, on any platform:

```
python -m venv .venv
.venv\Scripts\activate        (Windows)   or   source .venv/bin/activate   (Mac/Linux)
pip install -r requirements.txt
python app.py
```

---

## Using it

**Styles** (the home page) lists every style as a spec card. From a card you can
**Set a book** in that style, **Edit** it, **Duplicate** it, derive a **Large print**
edition of it, or **Delete** it. Use **New style** to start one from scratch.

**Large print** makes a second style from the one you're looking at, following the
RNIB/NAVH guidance: 16pt minimum, generous leading, ragged right (justified text opens
rivers that are much harder to track), no hyphenation, wider margins, and a 7 × 10"
page — 16pt type in a mass-market trim would give about six words a line. It's an
ordinary style afterwards, so tweak it like any other, and your original is untouched.
One book, two editions.

The style editor's **Standard sizes** list covers the trims KDP and IngramSpark accept;
picking one fills in the width and height. A non-standard size is still allowed — just
type it.

**Set a book**:
1. Pick a style.
2. Add the manuscript — upload a `.docx`, `.md`, or `.txt` file, paste the text, or
   tick *Use the bundled sample* to try a style.
3. (Optional) Add **cover art** — see below.
4. Fill in the title page and choose how much **front matter** you want.
5. **Compose the book.** You'll get a page to open the PDF or download it.

Composed files are saved in the `out/` folder as well, named by title and timestamp.

### Writing in the app, and getting your words back

![The manuscript editor](docs/images/shot-editor.jpg)

A project can be written in the app (**Write** on a project card), which means the file
on your machine may be the only copy of the book. Two things guard it.

**Saves are all-or-nothing.** The text is written to a temporary file and swapped into
place, so a crash, a full disk or a closed lid mid-save leaves the previous version
whole. A plain save empties the file first — that's the moment work disappears.

**Earlier versions are kept for you.** Every few minutes of writing, the draft is copied
into the project's history; the **History** panel in the editor lists them with the time
and word count. **Restore** puts one back — the button asks once before it does — and
because restoring first keeps whatever you have now, going back is itself undoable.
Uploading a manuscript over a project's draft keeps the old draft the same way.

History thins as it ages: everything from the last hour, then one an hour for a day,
then one a day. You get the last few minutes in detail and last Tuesday at all, without
a folder that grows forever. It lives in `projects/history/<project>/` — plain Markdown
files you can open, copy or back up like any others.

### Blank pages and front matter

On the *Set a book* page you control the pages before your story:

- **Front matter** — choose *Half-title, title page, copyright* (the traditional set),
  *Title page + copyright*, *Copyright page only*, or *None* to open straight on the story.
- **Add blank pages so each part starts on a right-hand page** — on by default, because
  that's how printed books are laid out (it's why a title page often has a blank facing
  it). **Uncheck it for no blank pages at all** — handy for short works or screen reading.

The story always begins numbering at page 1, however much front matter you include.

### Cover art

![Cover Studio](docs/images/shot-cover-studio.jpg)

Optionally drop in a **cover image** (`.jpg`/`.png`). It becomes a full-bleed first page,
cropped to your trim. Two ways to use it:

- **Art already has the title on it** — leave *Print the title and author over the art*
  unchecked, and the image prints exactly as supplied.
- **Plain art** — check the overlay box and the tool prints the title and author over the
  image, in the book's own type. Pick *light* text for dark art, *dark* for light art.

This cover is meant for proofing or an all-in-one PDF. Print platforms (KDP, IngramSpark)
still want the cover uploaded as its own file with bleed — keep doing that separately.

### Manuscript markup

The tool reads a light, plain-text convention:

| You write          | You get                       |
|--------------------|-------------------------------|
| `=== Part title`   | a part divider page           |
| `# Chapter title`  | starts a new chapter          |
| `#* Prologue`      | a chapter with no number      |
| `#> Tagline`       | an italic line under the chapter title (the line right after `# Title`) |
| `## Subhead`       | a section subhead             |
| `### Section`      | a heading under a subhead (a room key: `### A3. Guard Room`) |
| `#### Sub-section` | a heading under a section     |
| `* * *` (own line) | a scene break                 |
| `~~~` … `~~~`      | an epistolary / document block|
| `~~~ figure src="map.png"` … `~~~` | an illustration; the block's text is its caption |
| `~~~ list` … `~~~` | a bulleted list — one item per line |
| `~~~ quote` … `~~~` | an inset quotation |
| `~~~ center` … `~~~` | a centred block (also `right`, `left`) |
| `~~~ table` … `~~~` | a table — one row per line, cells split on `\|` |
| `[text](https://…)` | a link (also `mailto:` and `#in-book` targets) |
| `[^label]` … `[^label]: text` | an endnote reference and its text |
| `{index: Term}` or `{index: Main > sub}` | an index entry for this place (it prints nothing here) |
| `{#name}` … `{page: name}` | name a place, then print the page it is on |
| `*italic*`         | *italic*                      |
| `**bold**`         | **bold**                      |
| blank line         | new paragraph                 |

### Word files

A `.docx` is converted to the same convention on import:

| In Word | You get |
|---------|---------|
| Heading 1 / Title | a new chapter |
| Heading 2, 3, 4 | `##`, `###`, `####` (deeper levels set as `####`) |
| no Heading 1 at all | the highest heading level used starts the chapters; if that level is used once, first, it is the book's title, imported as an unnumbered opening |
| **bold** / *italic* runs | inline emphasis |
| a centred `* * *` line | a scene break |
| an image | a figure, with a following *Caption* paragraph as its caption |
| a table | a real table, columns intact (a `\|` inside a cell becomes `/`) |
| Quote / Intense Quote | a quotation block |
| a bulleted or numbered list | a list block |
| a centred paragraph | a centred block |
| a hyperlink | a link, address and all |
| a footnote or endnote | an endnote, its text collected in the same chapter |
| a Verse / Poem / Poetry paragraph style | a poem block, verse lines kept |
| manual line breaks (Shift+Enter) | a line-preserving block, so the breaks survive |

After importing, the app tells you exactly what came across and what didn't — nothing
is dropped silently. Images land in your Figures library, named after the Word file, so
re-importing the same document doesn't pile up copies.

A few things are worth knowing:

- **Notes.** Word footnotes and endnotes both become endnotes here — where they *print*
  is the style's choice, under *Notes* in the style editor, so the same import can give
  you a book with notes at the foot of the page or a Notes page at the back.
- **Links.** A web or email address comes across. A link to a bookmark or a file on your
  computer keeps its words and loses the address, and you're told how many.
- **Verse.** Word has no verse element, so a paragraph *style* named Verse, Poem or
  Poetry is the only signal trusted. Consecutive verse paragraphs become one poem, one
  stanza each.
- **Line breaks.** A manual break is you saying "break here", so those lines are kept
  rather than run together — in a block that changes alignment only, not the type.

### Prologues, epilogues and other unnumbered chapters

A prologue isn't a separate kind of page — it's a chapter that takes no number:

```
#* Prologue
```

Write `#*` instead of `#` and the chapter gets no number, **and doesn't use one up**
— the chapter after a prologue is still Chapter One. Same for an epilogue, an
interlude or a coda. Everything else works normally: it appears in the contents,
can take a byline, and can hold notes and figures.

### The pages around your book

Each of these is a box on the *Set a book* page. Fill one in and it becomes its own
page, in the right place, automatically:

- **Front:** Dedication · Epigraph · Foreword · Preface · Introduction
- **Back:** Notes (automatic — see below) · Afterword · Bibliography ·
  Acknowledgments · Contributors · About the Author · Also by … · Praise

### Endnotes

```
The plateau was surveyed twice.[^survey] The second disagreed.[^second]

[^survey]: Ferrun Cartographic Office, *Survey of the Salt Road*, 1891.
[^second]: The disagreement was never formally settled.
```

Put `[^label]` where the reference belongs and `[^label]: …` as its own paragraph
anywhere in the same chapter — usually at the end. The label is just your handle for
the note; **numbers are assigned automatically** in reading order and **restart each
chapter**, and a **Notes** page is added after the last chapter. There is nothing to
switch on: write a note and the page appears.

- Cite the same note twice and it keeps one number.
- A reference with no matching text still gets a number, and the Notes page says
  `[no note text]` rather than quietly dropping it.
- A note you wrote but never referenced is kept too, numbered last.
- In the ebook the number links to the note, and the note links back to the sentence.

### Footnotes or endnotes — same writing, two placements

Under *Notes* in the style editor, choose where they go:

- **Endnotes** — a *Notes* page at the back, grouped by chapter (the default).
- **Footnotes** — at the foot of the page the reference is on, under a short rule.

You write them the same way either way, so you can try both and keep whichever suits
the book. Heading, grouping, sizing and the footnote rule all live in the style.

One limit worth knowing: a footnote has to fit on the page its reference is on. If a
page's notes are longer than the page can hold, the surplus can't be placed — the
build tells you how many, so you can shorten them or switch to endnotes. Nothing is
ever dropped silently. In the **ebook** notes are always endnotes, linked both ways;
an ebook has no pages to put a footnote at the bottom of.

### An index

```
The owlbear{index: Owlbear} nests in the old mill{index: Places > the old mill}.
```

Put `{index: Term}` beside the words an index entry should point at. It prints
nothing where it sits; the book gets an **Index** as its last page, in two columns,
grouped by letter, with each entry's page numbers (pages in a row become a range,
`15–17`). `{index: Main > sub}` files an entry under a main one. In the rich view a
marker shows as a small tag, and typing its closing `}` makes one; a line that
should print the braces is written `\{index: …}`.

A book of monsters need not mark each one: every stat block is listed in the index
by its name, and a list of them by challenge rating follows the index. Both are on
unless you untick **List every stat block in the index** or **Add a list of the stat
blocks by challenge rating** on the book's page. In the PDF each number
links to its page. The **ebook** has no page numbers, so an entry links to each
chapter it is marked in, by the chapter's name. A marker on a front- or back-matter
page, or inside a note, is ignored.

### Links

```
Find the rest at [ashforgestudio.com](https://ashforgestudio.com/books),
or write to [the studio](mailto:hello@example.com).

The route is described again in [the second chapter](#the-plateau).
```

Links work in **both** outputs — clickable in the PDF, real links in the EPUB. This
matters most on the *Also By* and *About the Author* pages, where a reader tapping
your newsletter link is the whole point.

Three kinds of target are recognised, and only these — so ordinary prose like
`[sic](ibid)` is never mistaken for a link:

- `https://…` or `http://…`
- `mailto:…`
- `#in-book` — either `#chapter-2` or the chapter title's slug, e.g. `#the-plateau`;
  a `##`, `###` or `####` heading by its words, e.g. `#the-guard-room` (a second
  heading with the same words is `#the-guard-room-2`); or a place you named
  yourself with `{#name}`

To type a literal bracket that would otherwise start a link, escape it: `\[`.

### Page references

```
The key hangs in the vault.{#vault-key}

Search [the Guard Room](#the-guard-room), or see page {page: vault-key}.
```

In print a link inside the book is followed by the page it goes to: "the Guard
Room (page 42)". Untick **Print the page after a link inside the book** on the
book's page to keep links as they were. `{page: name}` prints just the number,
for sentences you word yourself; it points at anything a link can, and the number
links there too. `{#name}` names the place it sits and prints nothing. The numbers
are the book's own folios, and the book is set again until every one is right.
A `{page: …}` that names nothing prints `??` and the build names it.

The **ebook** has no page numbers: a link stays a link, and `{page: name}` becomes
a link reading the place's name (its heading, or the heading above a `{#name}`).
In the rich view both show as small tags, and typing the closing `}` makes either;
`\{#…}` and `\{page: …}` print their braces.

In print, links are **clickable but unstyled** by default: no colour, no underline,
because a POD interior is usually black and a blue link looks like a mistake on paper.
The style can turn on a print underline, and set the ebook's link colour separately —
see *Lists, quotations, alignment & links* in the style editor.

One limit: a link in a chapter's **first paragraph** is dropped when the style uses a
drop cap, raised initial or small-caps lead-in. Those openings re-set the first words
as plain text, so any markup in them goes; the words survive, the link doesn't. Put
links in a later paragraph, or use an opening style of *None*.

### Lists, quotations and aligned passages

```
~~~ list
Salt, four measures a head
Rope, tarred, two coils
~~~

~~~ list type="number" start="3"
Load the mules before dawn
~~~

~~~ quote source="Berrin of Ferrun"
The plateau does not kill travellers. It simply
declines to help them.
~~~

~~~ center
NO WATER BEYOND THIS POINT
~~~
```

A **list** and an **aligned block** are line-oriented: one item, or one line, per line
of the source. A **quotation** is prose — lines wrap together and a blank line starts a
new paragraph, exactly like body text. `~~~ right` and `~~~ left` work like `~~~ center`.

Alignment blocks change *alignment only*; the style still owns size, face and leading.
Everything else about how these look — bullet character, indents, quote size, the source
line — lives in the style, under *Lists, quotations & alignment* in the style editor.

### Tables

```
~~~ table caption="Recorded yields, 1897" align="left,right,right"
Region     | Wheat | Barley
Northmarch | 1,240 | 880
Salt Coast |   960 | 1,105
~~~
```

One row per line; cells are separated by `|`. Spacing around the pipes is up to you —
line them up in the source if it helps you read it, or don't.

The **first row is the header**: it is set apart and it repeats at the top of every
page a long table runs onto. Write `header="no"` if the table has no header row, or `header="2"` for a two-row header.

Optional attributes:

- `align="left,right,right"` — alignment per column. A short list repeats its last entry.
- `widths="3,1,1"` — relative column widths. Left out, widths are measured from the
  content, and no column is ever squeezed narrower than its longest word.
- `caption="…"` — a caption above the table (book convention; figure captions go below).
- `span="yes"` — in a two-column style, set the table across both columns.

Emphasis and links work inside a cell. A cell cannot contain a literal `|` — that
character always starts a new column.

Everything else — size, rules, cell padding, header style, caption style — lives in the
style, under *Tables* in the style editor.

### Illustrations

Upload images on the **Figures** page (or with the **Figure** button in the manuscript
editor, which uploads and inserts in one step), then place one anywhere in the text:

```
~~~ figure src="map.png" alt="Map of the plateau"
The plateau, as surveyed in the third year.
~~~
```

The block's text is the caption — leave it empty for no caption. Per-figure options on
the opening line:

- `width="0.5"` — fraction of the text width (default comes from the style)
- `align="left"` / `"center"` / `"right"`
- `full="yes"` — give the figure its own page
- `full="bleed"` — give it its own page and fill that page out to the paper's edge, with
  no page number or running head; a caption sits on a band at the foot of the text area.
  This needs a book whose pages print to the edge (see
  [Full-bleed pages](#full-bleed-pages)). In a book without bleed the figure gets a page
  inside the margins, as `full="yes"`, and the result page says so. On the screen PDF it
  always fills the page.
- `span="yes"` — in a two-column style, set the figure across both columns (a width is
  then a fraction of the page's text width, not the column's)

Caption size, style and spacing belong to the **style**, under *Figures* in the style
editor, so every illustration in a book matches. If a `src` can't be found, the page
shows a labelled placeholder box rather than silently dropping the picture.

---

## Building a style per customer

The fastest workflow:

1. Start from the closest existing style and click **Duplicate**.
2. Rename it for the customer (e.g. *"Aldren series — J. Marsh"*) and add a one-line
   description so future-you remembers when to use it.
3. Change only what that book needs and **Save changes**.

Styles are just plain text files in the **`presets/`** folder (one `.json` per style).
You can back them up, copy them between machines, or hand a customer's style to a
colleague by sending the single file. Drop a `.json` into `presets/` and it appears in
the tool automatically.

### Scene-break ornaments

Between two scenes a book prints a small mark. A style can set that mark three ways,
in the editor's **Scene breaks** section:

- **Text glyph** — characters you type, e.g. `* * *`, `—  —  —`, `·  ·  ·`. Make sure
  the style's font actually carries the character you pick.
- **Bundled ornament** — one of **twelve drawn marks** that ship with the tool: swelled
  rule, double rule, dotted rule, diamond rule, lozenge, three lozenges, six-point star,
  asterism, wave, arabesque, ivy leaf and leaf pair. Click one in the picker; the tile
  shows exactly what will print. They are **drawn, not photographed** — so they stay
  sharp at any size, need no font, and come out identical in the PDF and the ebook.
- **Your own image** — a PNG or JPG in the `fonts/` folder, for custom artwork.

Each ornament has a width that suits it (a swelled rule runs nearly half the text
width; a lozenge is a few millimetres). **Ornament width** overrides that as a
fraction of the text width — `0.25` is a quarter of the column. Leave it at `0` to
use the ornament's own. Height always follows the width, so an ornament can never
squash or stretch.

### Chapter-opening art

A style can print one illustration at the top of **every** chapter — a rule, a crest,
a small drawing — from the editor's **Chapter openings** section:

- **Image** — anything in your figure library (upload it on the **Figures** page; a
  transparent PNG sits best on the page). *None* means plain openings, which is what
  every style does until you choose one.
- **Position** — above the chapter number, or below the title.
- **Width** — a fraction of the text width; `0.32` is about a third of the column.
  The height follows the picture's own proportions, so it can never squash or stretch.
- **Space** — inches between the art and the heading.
- **Maximum height** — inches; a tall picture is scaled down to fit rather than
  crowding the page. The art can never take more than half the text height.

The art is a *style* setting, so it repeats on every chapter and no chapter carries
markup for it. Placed above the number, it pushes the heading down by its own height —
if you want the title to stay where it was, take the same amount off the **sink**. Art
does not appear on part-divider pages. If the file goes missing, the PDF prints a
labelled placeholder box (so you see it in the proof) and the ebook simply opens
without it. In the ebook the picture is stored once and marked decorative, so a
screen reader doesn't announce it at the head of every chapter.

Some of the bundled styles:

- **Classic Literary (6×9)** — warm, traditional novel interior; a good default.
- **Gothic / Horror (5.5×8.5)** — tighter trim, denser page, sunken drop-cap openings.
- **Modern Clean (6×9)** — airy and contemporary, centered folios, no running heads.
- **Game Book — Dark Screen (8.5×11)** — a tabletop adventure or sourcebook: Garamond
  text, Cinzel headings, running heads by chapter; its colour screen PDF is set on a
  near-black page with gold headings and teal accents, and its print build is black on white.
- **Game Book — Light Rulebook (8.5×11)** — a rulebook or sourcebook: Crimson Pro text,
  Cinzel headings, deep red titles; on screen it is set on parchment with a tapered bar
  under the running head and a band above the page number.
- **Game Book — Two-Column Rulebook (8.5×11)** — the light rulebook's look set in two
  columns at 10 points: chapter titles run across the page, and so does a figure or table
  marked `span="yes"`.
- **Game Book — Two-Column Dark (8.5×11)** — the dark screen style's look set in two
  columns.
- **Game Zine — A5 (5.83×8.27)** — an old-school adventure zine: compact Spectral text,
  plain bold headings, tight stat blocks, black and white with a red spot colour on screen
  and wedge corners on every page.
- **Early Reader (6×9)** — for children learning to read (about 5-7): 18pt Andika,
  ragged right, block paragraphs with space between them, and no paragraph broken by a
  page turn, so nobody turns over mid-sentence.
- **Chapter Book (5.5×8.5)** — for readers of about 7-10: 14pt Andika with open leading,
  ragged right, short indented paragraphs and roomy chapter openings for chapter art.

Any style can have the two early-reader settings: **Space between paragraphs** and
**Keep each paragraph on one page**, under Body text.

---

## Fonts

The tool ships with **seven book serifs and a face for new readers**, each with a
regular, bold and italic:

| Family | Registered as | Used by |
|--------|---------------|---------|
| Libre Baskerville | `Book` | Modern Clean |
| EB Garamond | `EB Garamond` | Classic Literary |
| Vollkorn | `Vollkorn` | Gothic / Horror |
| Alegreya | `Alegreya` | Fantasy (Epic), Science Fiction & Fantasy |
| Crimson Pro | `Crimson Pro` | Mass Market Paperback |
| Lora | `Lora` | Romance / Women's Fiction |
| Spectral | `Spectral` | Thriller / Crime, Science Fiction (Clean) |
| Andika (SIL) | `Andika` | Early Reader, Chapter Book: single-storey *a* and *g*, and *I*, *l* and *1* easy to tell apart |

It also ships two **display faces** for titles and headings, **Cinzel** and **Cinzel
Decorative** (capitals designs, in regular and bold), used by the Game Book — Dark Screen
style. A style's **Display** font, when it names one, sets the chapter titles and
numbers, part pages, `##` subheads, `###` sections and the running heads.

All of them are under the SIL Open Font Licence — free to use and to embed in a book
you sell. The licence texts are in `fonts/licenses/`.

In a style's **Fonts** section you can point to your own typefaces two ways:

- A **filename** (e.g. `Book-Regular.ttf`) is looked up in the `fonts/` folder — drop
  new `.ttf` files there.
- A **full path** (e.g. `C:\Windows\Fonts\Georgia.ttf`) is used directly.

Use fonts you are licensed to embed. If a file can't be found, the tool falls back to a
standard serif so a build never fails outright — but check the **Fonts** fields if type
looks wrong.

---

## Seeing the book before you build it

The *Set a book* page has two preview buttons, one per output:

- **Preview first pages** shows the printed interior as page images — the type,
  the margins, the chapter opening.
- **Preview the ebook** shows the *same book reflowed*, at phone, e-reader and
  tablet widths. Text has no fixed page in an ebook, so this is the only honest
  way to see it: switch device and watch the lines rewrap.

The ebook preview is built from the real EPUB and its own stylesheet, so what you
see is what a reader gets rather than a re-rendering of it. Both previews show the
first two chapters and persist nothing.

## Checking the ebook

Every EPUB you build is opened again and checked before you see the result page, and
the findings appear as an **EPUB preflight** card next to the print one. It looks for
the things that actually break in readers or get a file rejected by a shop:

- the container is laid out the way the spec requires
- every file is declared, and everything declared is present
- the reading order is intact and a navigation document exists
- every page is well-formed XHTML
- every illustration carries alt text
- every in-book link lands somewhere real
- the cover is declared for both modern and older readers
- accessibility metadata is present — shops increasingly require it

**Optional:** if you want the reference validator too, put `epubcheck.jar` beside the
app (or set `EPUBCHECK_JAR` to its path) and have Java installed. It runs after the
checks above and adds its own line. Without it nothing is lost — the checks above are
ours and always run.

## Handing off to print

![The result page, with print spec and preflight](docs/images/shot-result.jpg)

The interior PDF embeds and subsets its fonts, which is what KDP and IngramSpark
require. Before uploading, still confirm per platform:

- **Trim size** matches the book you set up on the platform.
- **Inside (spine) margin** is generous enough for the page count (longer books need more).
- The cover is a **separate** file — build it in the Cover Studio (below), or bring your own.

### Press-ready interiors

Tick **Press-ready interior** on the compose page and the PDF is built for a printing
press rather than a screen:

- **Black is one ink.** An ordinary PDF sets black as RGB, and a printer turns that into
  all four inks — which is why POD body text can come back muddy and slightly out of
  register. A press build sets every black and grey as **K only**. The conversion is exact,
  not an approximation: book interiors are black and grey throughout.
- **The trim box is declared**, so a prepress check knows where the page ends.
- **Links come out.** The words stay; the clickable annotation goes, because it does
  nothing on paper and the print standards disallow it inside the trim box.
- **The cover page is left out** — KDP and IngramSpark both want the cover as its own file.

If a book genuinely contains colour, the press build can't express it: the file is built
the ordinary way instead and the page tells you why. Nothing is silently converted.

### The colour screen PDF

A book sold as a download (DriveThruRPG, itch.io, a Patreon) is read on a screen, where
colour costs nothing. Tick **Also make a colour screen PDF** on a book's Edit page (or the
compose page) and every build writes a second PDF, `…-screen.pdf`, beside the print one,
with the same layout and page count:

- **The style's screen colours.** A style's **Screen PDF colours** set the page colour,
  the text colour, and colours for titles and headings (**Headings**: chapter and part
  titles, `##` subheads; **Accent**: chapter labels, taglines, `###` sections). Every grey
  the book uses — captions, running heads, rules, table tints — moves onto that palette,
  so a dark page needs no other settings. Blank fields keep the printed look.
- **Game blocks in their screen colours** (the **Screen** fields under Game blocks). Text
  in a box follows the box: a light fill keeps dark text even on a dark page.
- **A page background** (the style's **Page background**): a picture from your figure
  library under every page, at a **Strength** from 0 to 1 over the page colour (or the
  **Under it** colour). The app makes a parchment texture for this, `parchment.jpg`, the
  first time it runs. A faint picture over a dark page works as well as a full one over a
  light page. Print uses it only in a book whose pages print to the edge (see
  [Full-bleed pages](#full-bleed-pages)); without bleed it would print with a white edge.
- **Bookmarks and links** as in every PDF, and the cover page in its own colours.

**Page furniture** (the style editor's section of that name) works in both PDFs: a header
bar under the running head (left off chapter openings, like the running head), a footer
band above the page number, and a piece in each corner of every page of the book proper,
inset from the trim and kept clear of the text. They print in grey; the screen PDF draws
them in the **Screen colour**, or a muted tone of its text colour.

The printed book never uses the screen colours: a dark screen style prints black on white.

### Full-bleed pages

A picture that should reach the edge of the paper has to be printed a little past it, and
the paper is then cut back to the trim. Tick **Pages print to the edge (bleed)** on a
book's Edit page (or the compose page) and the print PDF is built with every page 0.125"
bigger on its outer edge, top and bottom: the right edge of a right-hand page, the left
of a left-hand one. The text, margins and page numbers stay exactly where they were,
measured from the trim, and each page declares its trim box so the printer knows where
to cut. Two things then run out to the edge: `full="bleed"` figures, and the style's
**Page background**, which prints too.

When you upload the interior to KDP or IngramSpark, choose **bleed** (the print package's
spec sheet says which to choose). The switch is off unless you tick it, and the screen PDF
never has bleed: a screen has nothing to cut off.

### Designed pages

A handout, a map, a character sheet or an advert can be laid out by hand as a page of the
book. Open the **Page designer** from a book's Edit page (or the **Designed page** button in
the writing editor): it is the wrap designer on one page at the book's trim, with the cut
(red), the edge of the paper past it, and a dashed safe zone for text. Give the page a name
and **Save to book**: the design is kept inside the book. Then place it in the manuscript:

```
~~~ page src="handout-1" side="right"
~~~
```

It gets a page of its own, drawn out to the paper's edge with no page number or running
head. `side="right"` or `side="left"` puts it on that side, with a blank page before it when
needed; without it, it goes on the next page. In a book with bleed it runs out past the
trim; without, it is cut at the trim and the result page says so. The press-ready PDF prints
its colours as greys, as it prints everything else; the screen PDF keeps them. In the ebook
it is a picture on a screen of its own, read out by the words on the design, or by any
words you write inside the block. A name the book has no design for prints a grey
"missing page design" page, and the result page names it.

A map or a chapter title can run across two facing pages: set **Layout** to **Two-page
spread** in the Page designer. The sheet becomes both pages side by side with the fold
down the middle; pictures and colour may cross it, and the shaded strip each side of the
fold is the gutter, where the binding can swallow words (the checks say when text sits
in it). An existing page becomes the right or the left half of the spread, and a spread
can go back to one page, keeping either side. Placed with the same `~~~ page src="…"`, a
spread always opens on a left-hand page (a blank page before it when needed) and goes on
over the right one. In the ebook it is one wide picture.

A character sheet can be filled in on screen: **+ Fillable box** adds a box a reader can
type into or tick. Its **Kind** is a text line (a name, a score), a text area (notes over
several lines) or a checkbox; its **Look** is an underline, a box, or nothing when the art
already shows where to write. Boxes with the same **Name** are one field, so a name typed
on one page shows on every page that has a box of that name. The screen PDF and the print
PDF make them real form fields; the press-ready PDF prints only the line or box, because
the print standard forbids interactive content and printers reject files that have it.
What a reader types is set in Helvetica, Times or Courier, which every PDF viewer has.
**Fillable sheet** in the Proof card saves the page alone at trim size, fields ready, as a
handout readers can download from a store page (a spread gives two pages). The blue tint
and the name on a box show only in the designer, with the guides on.

After a press build the result page adds a **Press check** card, measured off the finished
file: colour, illustrations, transparency, annotations, trim box.

**On PDF/X-1a.** This is a press-*friendly* PDF, not a certified PDF/X-1a. The standard
also requires an embedded CMYK **output intent** — an ICC profile with its own licensing —
and CMYK illustrations, which would mean converting your images with a colour profile
rather than for you. KDP and IngramSpark both accept the file as it is; if a printer
insists on certified PDF/X-1a, hand them this PDF and let their prepress convert it, which
is a one-click job at their end.

### The print wrap — paperback or hardcover

In the **Cover Studio**, the *Print wrap* section exports one flat cover PDF: back, spine
and front in a single page, sized for the printer. Pick the **binding**:

- **Paperback (perfect bound)** — bleed + back + spine + front + bleed. The spine comes
  from the page count and paper, so build the interior first and pull the page count in
  with **From a book**.
- **Hardcover (case laminate)** — the same three panels plus two allowances the press
  needs: the **wrap** (turn-in), 0.625" glued around the boards, and a **hinge** each side
  of the spine, 0.375", where the case bends open. The spine also carries a **board
  allowance** on top of the paper. So the page is
  `wrap + bleed + back + hinge + spine + hinge + front + bleed + wrap` across and
  `wrap + bleed + trim + bleed + wrap` down — a 200-page 6×9 comes out at 14.76 × 10.5".

- **Dust jacket** — the paper jacket that goes *over* a hardcover, so it is measured off
  the finished case rather than the pages: panels are the **board** (trim plus a board
  extension, 0.125", on the fore-edge and at head and tail), with a folded **flap** at each
  end (3.5" is the usual house figure). Laid flat, printed side up, the order is back flap,
  back, spine, front, front flap — each flap folds in behind the cover it adjoins.

Nothing that must be seen may sit in the turn-in or the hinge: the turn-in disappears
around the board, and printed detail in the hinge cracks as the cover flexes. Tick
**Proof guides** to see them — magenta for panels and folds, blue for the turn-in — and
untick it before you upload.

**Flap copy.** A jacket adds two text boxes. The **front flap** takes the jacket blurb
(the hook), under the book's title; leave it blank and the back-cover blurb moves there
instead, and the back panel drops it so the same paragraph isn't printed twice on one
jacket. The **back flap** takes an *About the author* note — and the back-cover image moves
there too, because on a jacket the author photo belongs on the flap. Set a front-flap blurb
of its own and the back panel keeps its own text, which is where reviews usually go.

Every allowance is editable, because printers differ. The defaults are the numbers KDP and
IngramSpark publish; **always confirm against the retailer's own downloadable cover
template** for your trim. KDP's hardcover programme is narrower than its paperback one —
75–550 pages, white paper, and five trims — and the wrap preview says so if the book you've
set up falls outside it. KDP doesn't print dust jackets at all; the preview says that too.

---

## Contributing

Issues and pull requests are welcome. A few things worth knowing before you start:

- **The tests are plain Python, no pytest.** Run a file directly — `python test_wrap.py` —
  and it prints each check and ends with `ALL PASS`. Before opening a PR, run the lot:
  `for f in test_*.py; do python "$f" || break; done` (PowerShell:
  `Get-ChildItem test_*.py | ForEach-Object { python $_.Name }`).
- **`ROADMAP.md` is the design record.** Numbered entries explain why things are the way
  they are, including the ideas that were tried and rejected. Worth a look before proposing
  a large change.
- **Output must stay byte-stable.** Much of the suite asserts exact PDF/EPUB/Markdown
  round-trips, so a change that shifts layout will show up as a failure — that's the point.
  If the new output is correct, update the expectation in the same commit and say why.
- **No new runtime dependencies** without a good reason. The install is deliberately small,
  and the app has to keep working with no network.

## Licence

Typeset Studio's own code is **MIT**-licensed — see [`LICENSE`](LICENSE). Use it,
change it, ship it, sell what you make with it.

The bundled typefaces are **not** covered by that licence and never were: all seven
are under the SIL Open Font Licence, with the texts kept in `fonts/licenses/`. The OFL
is permissive about embedding fonts in a book you sell, which is the whole point of
shipping them — but it travels with the font files, so keep those licence texts
alongside them in anything you redistribute.

---

## Folder map

```
typeset_studio/
  run.bat / run.sh   double-click (Windows) or ./run.sh (macOS, Linux) to start
  app.py             the web app - routes, project storage, cover templates
  engine.py          the typesetting engine (PDF)
  epub.py            the EPUB writer
  manuscript.py      reads .md / .docx into chapters
  doc_model.py       the document model the WYSIWYG editor round-trips through
  checker.py         the manuscript checker (tier 2 is optional, needs an API key)
  matter.py          front and back matter
  ornaments.py       the twelve drawn scene-break ornaments
  requirements.txt   what to install
  test_*.py          the suite - plain Python, run a file directly
  presets/           one .json per style  <- your per-customer styles live here
  covers/            one .json per cover template (24 across 8 families)
  fonts/             .ttf files used by styles, licences in fonts/licenses/
  templates/         the app's HTML;  static/  its JS and images
  docs/images/       screenshots used by this README
  promo/             the advertising reels and the scripts that build them
  sample/            a sample manuscript for trying styles
  figures/           illustrations placed with ~~~ figure src="…"
  out/               composed PDFs land here
  uploads/           manuscripts you upload (created on first use)
  projects/          saved books - manuscript plus settings (created on first use)
```

The last four are gitignored: they hold your content, not the program.
