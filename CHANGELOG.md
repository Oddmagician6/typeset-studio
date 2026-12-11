# Changelog

What changed in each release, in the words of someone using the app rather than
building it. The version lives in the `VERSION` file — the app, the `.iss` and the
build script all read it, so the installer and its filename can never disagree with
what the About page reports; `ROADMAP.md` has the engineering record behind every
line here.

---

## 1.16.8 — 11 December 2026

A bug-fix release: the items left open after round twelve of the bug hunt.

### Fixed

- With chapter numbers hidden, the contents, bookmarks and running heads
  show only the chapter's title, in the PDF and the ebook alike (they used
  to say "Chapter 1" in one and "Section 1" in the other). A chapter with
  no title and a hidden number is left out of the contents.
- A page or section break in a Word file, between two passages, imports as
  a scene break instead of being dropped, and the import report counts them.
- Preflight warns when a designed page's art stops short of the bleed.
- Preflight names letters that a page design's fonts, or the front and back
  matter's fonts, can't draw.
- Preflight flags low-resolution pictures placed on designed pages.

## 1.16.7 — 8 December 2026

A bug-fix release: round twelve of the bug hunt, covering what changed in
1.16.6, Word import, preflight and the results page, and contents, running
heads and page numbers.

### Fixed

**Since 1.16.6**

- In a two-column book, headings before a full-width block stay with it
  again without breaking the build, and a heading and a small full-width
  figure that fit on the page are no longer pushed to the next one.
- A page design saved with numbers as text (`"0.5"`) draws and saves, and a
  layer that can't be drawn no longer stops the other checks.
- A part's untitled opening text no longer moves every later chapter's
  `#chapter-N` link on by one, and text under a part marker on the first
  line is never numbered as Chapter 1.
- The ebook's contents leave out a part's untitled text, as the PDF's do.
- Greek: an already-capital `Ή` keeps its accent.
- The press check no longer mistakes words in a title for colour or
  transparency settings.

**Covers and designed pages**

- A word too long to break that runs off a designed page is named by the
  Designed pages check.
- A front-flap title that runs off the flap is warned about.
- A designed cover's copy cut short at the footer is reported for the PDF,
  the EPUB and the front-cover preview.
- A page taken out in the Page Plan and then renamed keeps its side and
  description.
- The Page Plan reads an escaped `\="` in a placement as the typesetter does.

**Word import**

- Pictures and text boxes deleted with tracked changes stay deleted.
- Replacing the manuscript in Book settings names the placed designed pages
  the new draft drops and what the import couldn't keep, and refuses a file
  with nothing the book would print.
- A hard page or column break inside a paragraph no longer joins two words.
- Headings set by an outline level (on the paragraph or its style) are
  read as headings.
- Numbered lists that keep counting across levels keep their numbers.
- Bold and italic set by a character style are kept.
- Links keep their address, a picture anchored to a heading is placed after
  it, notes are found however Word stored them, and a note on a Read Aloud heading
  stays in the box.
- A table row that starts with skipped columns stays inside the table.

**Preflight and results**

- Send to print from the results page or the shelf can no longer package a
  different book that was given the same ID.
- A back-cover picture whose file has gone gets a failing check.
- The print specifications take the book's printer and binding into account.
- Rebuild all shows the new download links and the press check.
- The ebook checks name a missing chapter-opening picture, a missing
  scene-break picture, and designed pages that are described only by
  their names.

**Contents, running heads and page numbers**

- A chapter that opens on a full-page figure counts the figure as its first
  page, with no blank page before it.
- A two-line chapter title with a deep sink stays on the page the contents
  name.
- With right-hand starts on, a chapter opening on a spread no longer adds
  two blank pages.
- A part title that runs over two pages has no page number or running head
  on either page.
- Two part markers in a row, or one at the very end, each print their
  divider page and appear in the contents and the ebook.
- The ebook's page list sends a part divider's page to the divider.
- In two columns, the paragraph after a chapter's opening figure gets its own
  entry in the ebook's page list.
- A heading in an untitled, unnumbered chapter is no longer bookmarked under
  the chapter before it.

## 1.16.6 — 7 December 2026

A bug-fix release: round eleven of the bug hunt, covering covers and wraps,
picture books and page-by-page ebooks, and two-column books with designed
pages.

### Fixed

**Since 1.16.5**

- A full-bleed picture's caption note that cites another note twice prints
  that note once, and in a two-column book a note cited only in a full-bleed
  picture's caption prints on the picture's page.
- A line break in a table cell pasted into Rich mode stays in the cell.
- A literal `word\="` in a block's attribute value, and a backslash before
  a bracket in a stat block link, survive saving.
- Greek capitals keep the accent of the word `ή`.
- Huge column widths (`widths="1e308,1e308"`) share the table evenly.
- The ebook's check on the Foreword's page references reads the paragraphs
  as they are set, and is skipped for a page-by-page ebook.
- A private-use language tag may repeat a one-letter part.
- A book title that happens to contain `/ca 0.5` is no longer reported as
  transparency, and the press check reads page boxes correctly.

**Covers and wraps**

- An edit made in the Wrap designer while it is saving stays marked unsaved.
- Cover Studio's "From a book" resets an unbuilt book's page count and
  clears an empty title.
- A jacket's spine takes the board allowance, not a hidden hardcover field.
- Front art is centred on the trimmed front and grows to cover the turn-in.
- Long collection lines, flap titles, epigraphs and emblems stay inside their
  panels; anything cut is flagged as front-cover overflow.
- The flap photo fits the flap, Send to print repeats the designer's
  safe-zone warning, and changing a picture refreshes the cached front.

**Picture books and page-by-page ebooks**

- Renaming a page design updates a placement that follows a block left open.
- Moving a page above a `=== Part` marker in Page Plan keeps the part's
  other pages in it.
- Design gradients print in greys in a black-and-white press build, and the
  press check catches colour gradients.
- A long title on a new picture book steps down to fit, and designed-page
  text that runs off the page is flagged.
- Page Plan and the page-by-page ebook allow for a generated "Chapter 1"
  page, so their pages and spreads match the PDF.
- A page-by-page ebook with no designed pages is refused instead of coming
  out empty.
- A style's background is cropped the same in print and the ebook.
- A page taken out in Page Plan and put back keeps its side and picture
  description.

**Two columns and designed pages**

- A chapter that ends on a full-page picture no longer leaves an empty page
  before the next chapter.
- A footnote cited in a drop-cap opening paragraph moves to the next page
  with the paragraph.
- One broken layer in a page design is refused on save, and if one is
  already saved only that layer is left off (and named in the checks);
  before, the whole page or spread printed as "missing page design".
- Evening out the columns at a chapter's end never splits a picture from
  its caption.
- A heading just before a `span="yes"` picture stays on the picture's page.

## 1.16.5 — 4 December 2026

A bug-fix release: round ten of the bug hunt, covering the PDF files
themselves, books in languages other than English, and Rich mode.

### Fixed

**Since 1.16.4**

- A table with an anchor in its caption but no rows builds the PDF.
- Unusual column widths (`widths="0,0,1"`) or header counts (`header="²"`)
  no longer stop a build.
- A note cited only from another note in a full-bleed picture's caption
  prints, and a note cited both in the text and on pictures prints once, at
  its first citation in the text.
- A drop cap after an opening quote keeps its link.
- A tall row no longer stops a table's header repeating on later pages, and
  a table caption carried to the next page marks that page in the ebook's
  page list.
- Full-page pictures in the ebook fill the page again instead of taking the
  default figure width.
- A page reference inside a link in the Foreword no longer breaks the
  ebook, and the ebook checks name page references there that point
  nowhere.
- Pasting table cells copied from a web page into Rich mode keeps each row
  together.

**PDF files**

- A full-bleed picture opening a chapter no longer leaves a blank page
  before it, and the chapter's bookmark lands on the picture.
- A part title running over two pages bookmarks its first page.
- Your own anchors (`{#ts-ol-1}`) can no longer take over the PDF's
  bookmarks or index links.
- Cover wraps carry trim and bleed boxes, and the book's title, author and
  language.
- A damaged font on a cover wrap shows up in the cover checks instead of
  stopping Send to print, and the package checks name live transparency on
  a wrap.
- Fillable fields stop at the trim, and the print checks look at every
  page and at fillable fields.

**Other languages**

- A footnote label with an accent typed as a separate mark (or a Hindi
  vowel sign) is read as a note instead of printed as text.
- Small capitals and running heads follow the book's language: Turkish `i`
  becomes `İ`, and Greek drops its accents.
- Titles spelled with the same accents typed two different ways link to
  the same chapter.
- Anchors and page references can start with an accented letter
  (`{#étape}`).
- The ebook's part pages and Notes landmark use the style's own words.
- The language field refuses malformed codes, and Generate names a language
  typo instead of quietly making an English book.
- The continuity check compares accented and Cyrillic names.

**Rich mode**

- Opening a book in Rich mode and closing the tab without editing no longer
  saves it, so a book made from a Word file keeps its link to that file.
- Pasting a poem or picture mid-paragraph keeps the text after the cursor.
- Copying a table within Rich mode keeps the table and its settings, and a
  copied page reference keeps its link.
- The Chapter button on a chapter heading keeps its byline and tagline.
- Pasting several table rows or list lines as plain text keeps them on
  separate lines.
- Rich mode keeps a poem title containing `width="…"`, an escaped `]` in an
  index term or a stat-block link, a `\#` line just after a footnote, and a
  `\\|` in an anthology title.
- Outline jumps land on the right place in a book with `---` inside a stat
  block.

## 1.16.4 — 30 November 2026

A bug-fix release: round nine of the bug hunt, covering tables and lists,
notes and cross-references, and style settings that one output ignored or
that could stop a build.

### Fixed

**Since 1.16.3**

- Bold italic around part of a link (`***[Map***](url)`) builds correctly in
  the PDF and the ebook.
- 16-bit pictures keep their full tonal range instead of being stretched to
  their brightest pixel.
- An anchor just before a line break stays on its own line.
- Books with a page background build faster: the picture is read once and
  shared by every page.
- A damaged PNG or animated picture is caught on upload, including cover art.
- Alt text imported from Word on several lines no longer breaks the figure.
- An escaped `\]` in a byline no longer ends it early.
- A figure just under 200 dpi is flagged as soft rather than rounded up.

**Tables and lists**

- A table with a very narrow column builds instead of failing.
- A header too tall to repeat with a row under it prints once, on the
  first page, instead of on every page.
- A table caption no longer pushes a table that could split onto the next
  page.
- `header="N"` gives a table N header rows, and Word's repeating header rows
  are kept on import.
- Empty table rows are kept, and the ebook keeps the table's column widths.
- Word list numbering that starts part-way is kept, and an empty numbered
  item keeps its number.
- Numbered list markers line up on one indent in the PDF.
- Pasting a table into Rich mode keeps its cells, and Rich mode shows a
  list's real numbering.

**Notes and cross-references**

- The checks name notes defined twice, cited but never defined, or defined
  but never cited, anchors used twice, and page references that point
  nowhere (in an ebook-only build too).
- Notes in table captions are numbered and printed in both books.
- A note cited in a chapter's decorative opening and again later prints
  with the opening; a note cited from another note, or in a full-bleed
  picture's caption, prints on the right page.
- Page references in the pages set in Book settings print the page.
- Note links no longer clash with your own `{#note-…}` anchors.
- Drop caps, raised initials and small-caps openings keep their links.
- An anchor in a table cell lands in that cell.
- Rich mode keeps a link around a page-reference chip.

**Settings**

- A very large cover title size no longer hangs the cover preview or build.
- A drop cap deeper than the page can hold, or too wide for the column, is
  made smaller to fit instead of stopping the build.
- A lead-in word count saved as `4.0` works.
- A part divider sunk almost to the bottom of the page keeps its number and
  title on the divider page.
- A folio or running-head gap wider than its margin no longer puts the page
  numbers or heads off the page.
- The checks for a page-by-page ebook name a missing page background.
- Book settings explains when the chosen style starts chapters on any page,
  rather than promising right-hand starts.
- The style editor shows the footnote spacing the book actually uses, so
  saving a style without changes no longer moves its footnotes.
- The ebook uses the style's default figure width and alignment.
- The ebook's Notes page names an untitled chapter as its opener does
  (`Book 1`, not `Chapter 2`).
- A package for IngramSpark or another printer is no longer failed on KDP's
  page-count limits; KDP's range is shown as a guide.
- A cover emblem saved in the second slot reopens there.

## 1.16.3 — 29 November 2026

A bug-fix release: round eight of the bug hunt, covering saving, pictures,
and how inline formatting and typography come out in print and ebook.

### Fixed

**Saving and History**

- Uploading a picture, font or cover with the same name as one the book
  already uses no longer writes over it, and if the book can't be saved the
  upload is dropped rather than left behind.
- When a page is added or renamed and the book then fails to save, the
  manuscript is put back instead of pointing at a design that isn't there.
- An old Book settings tab no longer switches off a cover chosen in another
  tab: only fields you actually changed are saved.
- The Page Plan keeps a History version from before its first change.
- Two new styles or cover templates given the same name at once no longer
  overwrite each other.
- Restore defaults no longer undoes a deletion made while it ran, and
  half-finished Fonts and Figures uploads no longer show up in the pickers.
- A failed rename names the file it couldn't replace.

**Pictures**

- 16-bit greyscale scans no longer print with their midtones washed out to
  white, and a rotated PNG with transparency no longer prints the
  missing-picture box.
- Page backgrounds respect a photo's rotation and keep their transparency.
- A cut-short JPEG is refused when you upload it, and the PDF and EPUB checks
  flag a damaged picture.
- The print checks warn when an interior figure will print below 200 dpi,
  and the EPUB checks name a designed page whose picture is missing.
- Tall full-page figures keep their shape in the ebook.
- Word import keeps alt text that contains quotation marks, and no longer
  reuses a Figures picture of the same name with different contents.
- Deleting a figure that the manuscript names with stray spaces
  (`src=" map.png "`) is caught as in use.
- Page Plan thumbnails update when their art changes or goes missing.

**Text and formatting**

- Underscores inside words (`first_name and last_name`) stay as typed
  instead of turning the text between them italic.
- Rich mode keeps nested emphasis inside a link (`[*a **b** c*](…)`), and a
  pasted link whose words contain brackets stays a link.
- A title ending in a literal `|` keeps it, and a stray `[` in a title no
  longer swallows the byline.
- Smart quotes: a single quote inside a double opens the right way
  (`“‘Wait,’`), and an abbreviated year reads `’97`.
- An escaped link (`\[Draft](#gone)`) in a tagline, byline or quote source
  prints as typed.
- In the ebook, table captions and quote sources read escapes as the PDF
  does, and a telegram keeps its clickable note number.
- Small-caps table headers keep their links in the PDF.
- A raised initial that is a whole word (`I was late`) keeps its space, and
  copied text reads in the right order.
- A link target in front of a very long word no longer pushes the word past
  the edge of the page.
- A `##` subhead no longer sits alone at the bottom of a page.
- Hyphenation treats a word with emphasis partway through it as one word.
- In two columns, a heading that moves to the next column no longer leaves a
  gap halfway through it.
- The ebook's page list points a table split over two pages at the page
  where its first rows print.

## 1.16.2 — 27 November 2026

A bug-fix release: the rest of round seven of the bug hunt, covering the
pages and saves added since 1.14 and a handful of smaller problems.

### Fixed

**Saving and History**

- Moving or adding a page in the Page Plan, saving a print wrap, and replacing
  a cover image while another save is under way no longer lose either change:
  a title or blurb saved meanwhile stays, and the book always keeps a cover.
- Renaming a designed page is all-or-nothing, and restoring an older version
  from History prints the right design even after a renamed page's old name
  has been reused.
- Opening the Page Plan of a Word book no longer copies its pictures into
  Figures.
- A wrap design that was saved but not rendered is no longer drawn from the
  previous version's front cover.

**Covers and uploads**

- Cover, back-cover and cover-art uploads are refused when the file isn't
  really the picture type its name says (a BMP renamed `.png`), as Figures
  uploads already were, and very large uploads are refused instead of read in
  full.
- On a KDP or IngramSpark hardcover, the Bleed field is locked and says the
  printer sets it — the value typed there was ignored.

**Books and editions**

- Automatic EPUB layout stays reflowable unless the manuscript actually places
  a designed page, so an unplaced draft design no longer gives an empty ebook.
- An untitled part shows your own number format (`Volume 1`) in the PDF
  contents, as it does on the divider and in the EPUB.
- A white stat-block section rule stays white on a dark screen PDF page.

**Send to print**

- When a package can't be written, the message names the file inside your
  data folder instead of its full path, and a ZIP held open for a moment by
  OneDrive or a scanner is retried instead of thrown away.

## 1.16.1 — 27 November 2026

A bug-fix release: round seven of the bug hunt, covering regressions in 1.16.0,
the press, screen and large-print editions, and anthologies, poems and the
index. The top bar also carries the Ashforge Studio logo now.

### Changed

- The top bar shows the Ashforge Studio logo beside the app's name, in a
  version for the light theme and one for the dark.

### Fixed

**Writing and saving**

- A manuscript save or restore that has lost its lock is refused and kept in
  History, so it can't write over newer work, and saving Book settings works
  from the book as it is now.
- A heading titled `Salt | Ash` (from Word, or written `# Salt \| Ash`) keeps
  its pipe instead of becoming a title and an author credit, and clearing a
  piece's title in rich mode no longer drops its byline.
- Italics round a bold word read back in the writing page as the book sets
  them.

**Printed interior**

- Press-ready PDFs keep their foot-of-page notes, and the RGB fallback of a
  press build still has no links or live form fields.
- A broken link in a byline or a `#>` tagline is left as text and reported,
  instead of stopping the PDF.
- An index entry or link target inside a telegram or a small-caps table
  header is no longer lost (a page reference to one stopped the PDF).
- With a raised initial or small-caps opening, index entries and page
  references follow the first paragraph when it moves to the next page; with
  keep-whole and a drop cap, so does its footnote.
- A chapter titled "Chapter 2" no longer takes the link meant for the second
  chapter.
- Two `###` headings with no `##` above them sit side by side in the PDF
  bookmarks and the ebook's contents.
- Large Print stat-block small caps keep the minimum size, and an italic or
  regular `###` stays as picked under a display face.
- The back cover photo keeps clear of the blurb.
- An overlong first word in a paragraph is split at the margin again.
- In Contributors, only the name before the first `--` or em dash is bold.
- `Café` typed two different ways is one index entry, not two.

**Ebooks**

- The byline and `#>` tagline show their emphasis and links, as the PDF does.
- Print page numbers are only listed when they belong to the PDF built from
  the same manuscript, run to the last page, and land on figures, designed
  pages and split tables.
- No Contents landmark without a Contents page; language codes are checked,
  and Book settings refuses one that isn't valid.
- A page reference to a heading with a footnote reads as the heading, without
  the note number.
- The page-by-page ebook's check of what it leaves out names the notes.

**Importing and checking**

- A blank line inside a Word verse paragraph starts a new stanza.
- The screen PDF reports its own preflight problems.
- Your own fonts set aside on an installed start are kept in your styles
  again.
- The name-variant check keeps finding variants late in a long book and says
  when it stopped early.

## 1.16.0 — 27 November 2026

Ebooks that are easier to find your way around: a language setting, print page
numbers in the ebook, and landmarks for the cover, contents and story. KDP
hardcover wraps now follow KDP's own measurements, and some very long books
build faster.

### New

- A **Language** setting (a code such as `fr` or `pt-BR`) on Set a Book and in
  Book settings. The ebook and the
  PDF say which language the book is in, so a screen reader reads a French
  book with French rules rather than English ones.
- An ebook built together with its PDF (Build with both, Regenerate, or a
  publish package) carries the print edition's page numbers. Reading apps
  that support it can go to "page 47" and land where page 47 starts in print,
  so readers of the two editions can point each other to the same place.
- Ebooks list landmarks (cover, contents, start of the story, notes and
  index), which some reading apps use for their "go to" menus.

### Changed

- **KDP hardcover wraps** use KDP's own 0.51" wrap and 0.4" hinges, with no
  separate bleed; the art used to run about a quarter inch too far all
  round. Rebuild the wrap of a KDP hardcover before you upload it again.

### Fixed

- An ebook with an animated picture no longer says it has no flashing or
  motion hazards; it says they haven't been checked.
- Very large or unusual books (thousands of repeated headings, very long
  name lists in Continuity, many page references in the ebook) build and
  check much faster.
- Text dropped into the writing page from another app is cleaned up the way
  pasted text is.

## 1.15.1 — 26 November 2026

A bug-fix release: round six of the bug hunt, covering regressions from the
last two rounds, the writing page's autosave, Send to print, and very large or
unusual input. Nothing new to learn.

### Fixed

**Writing and saving**

- Two saves at once, a Book settings save during a manuscript save, or a
  restore while you type no longer lose an edit; leaving the page waits for
  typing that arrived mid-save, and "Open the saved version" reloads only once
  your latest edits are kept.
- Typing something and undoing it no longer counts as unsaved, and Find,
  Replace and the page picker act on the editor you can see.
- Pasting blocks over a chapter title keeps the title, and a paste inside a
  block's own fences adds no extra fences.

**Printed interior and covers**

- A heading-like line inside a closed poem no longer starts a chapter, and
  removing an unclosed designed page in Page Plan can't delete the chapter
  after it.
- `**The ___Moon___ Gate**` keeps its emphasis, and a quote or apostrophe
  after closing emphasis (`The *fox*'s paw`) is no longer an opening quote.
- A font of yours set aside as `<name>-own` is renamed in your styles and
  designs too, so they keep using it.
- Unticking the wrap brings back an uploaded cover rather than a template.
- Very large illustrations are scaled to their printed size before they are
  drawn, so a well-illustrated book no longer runs out of memory.

**Send to print**

- A package is recorded only onto the book that started it, and the wrap,
  listing image and ebook always share one version of uploaded cover art.
- IngramSpark spines count the barcode page it adds; KDP page maxima follow
  its four trim groups (7 x 10 takes 828 pages), and KDP spine text starts at
  80 pages.
- A back-cover photo sits above the barcode box, and designer warnings (a bad
  ISBN, short bleed) and the inside-margin check reach the package.
- Cover template downloads name their printer and paper.

**Ebooks and files**

- An ebook is written beside its name and moved in only when finished, as
  print packages now are; the start-up sweep clears one a forced close left.
- Checking an ebook with many large pictures no longer stalls.

**Imports and limits**

- Manuscript uploads are refused above 64 MB of text or 512 MB of Word file,
  and a Word file that would unpack to gigabytes is refused before it is read.
- Absurd stat-block numbers and Word tables print or import instead of
  stopping the build.
- Saving a result whose uploads were cleared says so instead of saving a book
  with no manuscript, and a damaged settings file is never written over a
  copy kept earlier.

## 1.15.0 — 25 November 2026

A bug-fix release: rounds four and five of the bug hunt, covering the build
pipeline, ornaments and matter, unusual characters, the page designer and Page
Plan, stat blocks, ebook validity and accessibility, and how the app starts up
and keeps its settings. The installer is also cleaner: it now carries only the
app's own files.

### Fixed

**Printed interior and covers**

- Letters the body or heading face lacks now fail preflight, and cover text
  drops invisible characters, keeps no-break spaces and checks italic lines in
  their italic face.
- Smart quotes handle elisions ('Tis, '90s) and quotes after emphasis or a
  dash; `***bold **a*** b**` no longer tangles its emphasis.
- Chapter art over the number leaves room for the heading, a closing
  full-page figure leaves no empty page before the back matter, and tall
  scene ornaments are scaled to fit.
- A proof copy's cover is a whole leaf, so its page count sizes the spine
  correctly.
- Spread backgrounds stop at the fold, and unticking the wrap cover brings the
  template cover back.

**Builds**

- A PDF is written beside its name and moved in only when finished, scratch
  files are cleaned up however a build ends, and a build that made nothing
  fails instead of reporting success.
- A save made while a build runs shows the edition as "changed since".

**Page designer and Page Plan**

- Saving under a name already taken is refused, a reload reopens the page you
  were on, and a recovered new-page draft counts as unsaved.
- Renames, spreads and chapter-opening art number and place pages as the
  typesetter does.

**Stat blocks and game blocks**

- A block missing its closing `~~~` ends at the next block or chapter and
  preflight names it, instead of swallowing the rest of the book.
- Homebrewery and Word pastes, dash scores, long names, links and blank lines
  inside stat blocks all come through intact.

**Ebooks**

- Headings never skip a level, every picture carries a description (its own or
  its caption, never a file name), and the title and author are never left
  empty.
- WebP pictures are converted, characters ebooks can't hold are removed, and a
  page-by-page ebook stops with a clear message rather than shipping a blank
  page.
- Matter pages, links and the scene-break picture match the printed book.

**Startup and settings**

- Two copies of the app no longer overwrite each other's settings or history,
  and a damaged settings file is kept aside instead of written over.
- A font of yours that shares a name with a newly bundled one is kept as
  `<name>-own`.
- Stale uploads and package folders are swept, and an interrupted first-run
  install is retried.
- The installer no longer includes cover art uploaded while the app was being
  developed.

## 1.14.2 — 25 November 2026

A bug-fix release: two more rounds of the bug hunt, covering the interior
typesetting, template covers, preflight, the book page, Word import, ebook
extras, Customise in the cover designer, and styles and libraries. Nothing new
to learn.

### Fixed

**Printed interior**

- Page-tall table rows, telegrams and drop-cap paragraphs split across pages
  instead of stopping the build, and a figure caption longer than a page no
  longer does either.
- A note reference inside capitals, a very deep chapter sink, a long running
  head and a wide scene-break picture all print where they should; drop caps
  no longer overprint the text beside them.
- Contents and Notes show chapter numbers as printed, and Also By and
  epigraph lines break where you broke them.

**Covers**

- The blurb and imprint stay out of the barcode area, and copy too long to fit
  is reported. Front-panel lines keep to the safe area, and spine type is set
  only where the spine has room.
- Characters a cover face lacks are reported, and very tall back-cover pictures
  fit the panel.

**Cover designer (Customise)**

- A converted design keeps your own text: a long blurb keeps all its copy (and
  says it overflows), paragraphs keep their spacing, a title and byline styled
  alike stay separate boxes, and a series line keeps the spaces you typed.
- Front-flap copy stays on the flap when you change the trim.
- Switching books while a conversion runs no longer puts one book's cover on
  another, and a damaged old template no longer blocks converting from a
  different one.
- Missing template art is named; .otf fonts with TrueType outlines can be used.

**Ebooks**

- A custom block label such as `~~~ Q&A`, or a table caption with a link in
  it, no longer makes a chapter unreadable.
- A footnote on a heading, a page reference inside a link, and anchors inside
  telegrams all link correctly; an empty heading stays out of the contents.
- A placed page design that's missing now fails the ebook's own checks.
- Links in the device preview work, shop links keep their query strings, and
  chapter art keeps its height limit.

**Word import**

- Text inside tracked insertions, content controls and fields is imported;
  merged table cells, pictures and notes in tables, numbered lists and links
  with #fragments come through as in Word.
- Replacing a .DOCX manuscript with a .docx keeps the new file.

**Styles, libraries and preflight**

- Saving a style keeps settings the editor has no fields for; Large Print
  keeps page height and scales table and heading sizes.
- Re-uploaded fonts are read afresh, and library usage counts include History.
- Preflight reports missing figures, page backgrounds and incomplete page
  designs, checks which fonts are really embedded, and matches the export.

**Safety**

- The app refuses requests from other websites, so a web page can't change
  your books through it.

## 1.14.1 — 25 November 2026

A bug-fix release: a second, eight-part bug hunt across picture books, game
books, Send to print, the cover designer, the manuscript, the rich editor, the
app's routes and upgrades. Nothing new to learn, but a lot that now does what
it says.

### Fixed

**Printing and Send to print**

- IngramSpark hardcovers and dust jackets are built to IngramSpark's own
  measurements (a 5.75" case was 13.75" plus the spine; it is 13.38"). KDP and
  generic wraps are unchanged.
- A package for IngramSpark flags an RGB cover, as it already did an RGB
  interior.
- An odd page count is bound with a blank leaf, so the spine is worked out
  from the even count. The Page count row uses KDP's range for the paper and
  trim you picked (Standard colour starts at 72 pages).
- A cover picture cut off part way through is refused, rather than printing
  as nothing and becoming a blank ebook cover.
- After a trim change, the ebook cover and listing JPG follow the new trim.
  They no longer change with the interior's bleed, and a square or landscape
  cover stays under Apple Books' size limit.
- A back-cover photo is measured for dpi at the size it prints.
- A book titled like a Windows device name (Con, Aux, LPT1) publishes its
  ebook.
- Transparent PNGs print transparent in page designs and wraps, Customised
  ones included.
- A colour CMYK picture in a black-and-white book is reported.

**Game books**

- A book that opens on a designed page numbers its pages from it.
- A footnote that runs on carries past a spread instead of vanishing.
- A drop cap that moves to the next page takes its index entries and link
  targets with it.
- A chapter that opens on a spread links to the spread, not the blank before
  it.
- A heading over a column-tall figure no longer fails the build.
- A repeated table header no longer adds index entries on every page.
- Two full-page figures in a row no longer leave an empty page between them.
- A full-bleed figure's caption too long for its page is reported, not cut
  off.
- A page reference to an anchor inside a page fence no longer stops the build.
- A narrow table set to centre or right sits that way in two columns.
- Scores pasted as `Str 14 +2 +2 Dex 8 -1 -1` fill the score table.
- An index entry in a stat block's section heading reaches the index.
- `cr="0.5"` gets its own group in the challenge list.
- Index entries starting with a sign or a digit come first, under no letter.
- If page numbers in the text or index were still moving when the build
  finished, preflight says so.

**Picture books and the page-by-page ebook**

- The ebook paints the style's page background, so white words on a design
  with no ground of their own show.
- A caption-less figure and the Book settings pages are listed as left out of
  the ebook, and a missing design keeps its page, so the pages after it stay
  on their side.
- Each half of a spread holds only its own words, and justified words keep
  their spaces when a reader searches or reads aloud.
- A thick rule over words is flagged as drawn over them.
- The page plan stops numbering when a dedication or similar page comes
  first, and a page fence left open at the end no longer swallows another.
- A `~~~ page` fence with no design named prints its words, as before 1.8.

**Cover designer and Cover Studio**

- A phone photo taken sideways prints upright, a cleared line spacing prints
  as the canvas shows it, and jacket fills stop at the flap folds.
- A classic-frame title too long for the frame shrinks, then breaks, instead
  of crossing it. Words too long for a box and flap copy too long for a flap
  are flagged.
- Save waits for the chosen book to load, and switching books asks before
  dropping unsaved changes. Cover Studio clears the last book's blurb, flaps
  and imprint when the next book leaves them blank.
- Customise keeps art above the drawn ground, the title's size and position,
  and a one-line title on its side. Unticking "Use as this book's cover"
  restores the old cover.
- Fillable boxes: a checkbox and text field never share a field by accident,
  a new box never reuses a name, and a box across a spread's fold stays on
  its page.

**The manuscript and the rich editor**

- Titles, the title page and the copyright page print `<` and `&` as written,
  so an author named `Lovelace & <B>` no longer stops the build.
- A heading straight after an endnote starts its chapter. A telegram with `&`
  and stray control characters no longer break the EPUB, and Word table
  cells with the same text are both kept.
- The rich editor keeps poems, tables, notes in stat blocks, attributes with
  quotes, and italic next to bold exactly as written. Replace All, paste and
  Enter over selected verse behave, and the outline jumps to the chapter.

**The app**

- Edits, deletes, saves and uploads can no longer overwrite or lose another
  book's files, or a Word manuscript that couldn't be read.
- One damaged wrap design no longer takes down Projects, and a failed
  ebook-only rebuild keeps the last download.
- Upgrading keeps a 1.13 picture book of text and figures as a flowing ebook.
- Without WebView2, the app opens in your browser instead of an old engine.
- The update check copes with long feeds, a read-only settings file and
  network failures, and stays quiet once you turn it off.
- The cover editor offers Standard colour paper, and an `epubcheck.jar`
  placed beside the installed app is found.

---

## 1.14.0 — 13 November 2026

Picture books, last step: a picture book's ebook now keeps its pages. Every
designed page shows as it does in print, with the words as real text a reader
can enlarge.

### New

- **Page-by-page ebooks for picture books.** A picture book's ebook is now a
  fixed-layout EPUB: every designed page keeps the size and layout it has in
  print, two pages side by side when the reader is turned sideways, with a
  spread across both. The words are real text set over the art in the page's
  own fonts, line for line where the printed page has them. Shops ask for this
  in a children's ebook: KDP wants words a reader can enlarge, not words baked
  into a picture. The file carries the settings Apple Books, Kobo and Kindle
  each look for.
- **Ebook layout**, on a book's settings: *Automatic* (page by page for a
  picture book, flowing text for anything else), *Page by page* or *Flowing
  text*, so any book with designed pages can choose.
- **Ebook checks for a page-by-page book:** the fixed-layout settings, a size
  on every page and every typeface in the file. Two more rows name anything
  that won't look as it does in print. Text typed between pages has no place
  on a page, so it is left out and quoted. A shape or picture drawn over words
  is flagged, because the ebook always sets the words on top.

---

## 1.13.0 — 13 November 2026

Picture books, second step: a page plan to lay the whole book out in order,
a one-click way to start a picture book, and checks for its page count and
for pictures across the fold.

### New

- **Page plan.** A storyboard of a book's designed pages in printed order, two
  to an opening as a reader sees them, with page numbers. Drag a page to move
  it, click one to open it in the page designer, and add a new page or
  two-page spread with one click. It shows where a blank page will go (a
  spread always opens on a left-hand page) and keeps any typed text where it
  is. A page taken out of the plan keeps its design in a "Not in the plan"
  tray, ready to drag back. Open it from the book's settings, the manuscript
  editor or the page designer. The order is saved in the manuscript, so
  everything else follows it.
- **New picture book**, on the Projects page: a book set up for a picture book
  in one click. You get the Picture Book style, full bleed, no generated front
  matter, press-ready colour, and title, copyright and dedication pages
  already filled in with the book's details. It opens on its page plan.
- **Picture-book checks.** Tick "This is a picture book" in a book's settings
  (a new picture book already has it). The build then checks the page count:
  at least 24 (KDP's minimum), no more than about 48, in fours as printers
  fold them. It also warns when a picture runs across the fold of a spread
  in a paperback, where the binding hides the middle.

### Fixed

- A book that opens with a designed page and no chapter heading no longer
  gets an empty page in front of it.
- Renaming a page in the page designer now renames it in the manuscript too,
  so it stays where it was placed rather than printing as "missing".

---

## 1.12.0 — 13 November 2026

Picture books, first step: colour interiors for print, square and landscape
picture-book sizes, and a Picture Book style.

### New

- **Colour interiors.** Under Send to print, the Paper list now has **Standard
  colour** and **Premium colour**. On either one, the press-ready interior
  keeps its colour: designed pages, coloured boxes and pictures print as you
  made them, where before they came out grey. Black text and rules still print
  in black ink only, so small type stays sharp. The press check, the package
  page and the spec sheet all say it is a colour interior. A book that already
  chose "Color" is now on Premium colour, with the same spine width.
- **Picture-book page sizes.** New trims: 8×8 square, and landscape 8.25×6
  (KDP), 10×8 and 11×8.5 (IngramSpark). They join the 8.25 and 8.5 squares.
  Every one builds with or without bleed, and the cover wrap is sized for it.
- **Picture Book (8.5×8.5)**, a new style for books laid out page by page in
  the page designer: square, no running heads or page numbers, and Andika for
  any typed pages. Pair it with full-bleed pages and no generated front matter
  in the book's settings.

---

## 1.11.0 — 12 November 2026

Children's books, first step: two styles for early readers and chapter books,
set in a typeface made for new readers, plus paragraph settings any style can
use and square trims.

### New

- **Early readers and chapter books.** Two new styles for children's books.
  **Early Reader (6×9)**, for children learning to read (about 5-7), sets the
  text at 18pt with space between short paragraphs. No paragraph is broken by a
  page turn, so nobody turns over mid-sentence. **Chapter Book (5.5×8.5)**, for
  readers of about 7-10, sets it at 14pt with open leading and roomy chapter
  openings that have space for chapter art. Both use **Andika**, a typeface made
  for new readers: its *a* and *g* are the shapes children learn to write, and
  *I*, *l* and *1* are easy to tell apart. Both are ragged right with no
  hyphens.
- **Space between paragraphs** and **Keep each paragraph on one page**, two new
  Body text settings any style can use. The ebook follows the first: its
  paragraphs have no indent and a gap between them.
- **Square trims**: 8.25×8.25 and 8.5×8.5, the sizes children's books are
  printed at.

---

## 1.10.0 — 12 November 2026

Fillable character sheets. A designed page can carry boxes a reader types
into or ticks in the PDF, and a page can be saved alone as a fillable
handout.

### New

- **Fillable character sheets.** **+ Fillable box** in the Page designer adds a
  box a reader can type into or tick: a text line, a text area over several
  lines, or a checkbox, printed as an underline, a box or nothing. In the
  screen PDF and the print PDF they are real form fields; boxes with the same
  name are one field, so a name typed once shows everywhere it appears. The
  press-ready PDF prints only their line or box (the print standard forbids
  form fields). **Fillable sheet** saves a designed page alone at trim size,
  fields ready, as a handout to give away. Typed text uses Helvetica, Times or
  Courier, the fonts every PDF viewer has.

---

## 1.9.0 — 12 November 2026

Two-page spreads. A designed page can now run across two facing pages, for a
map or a chapter title, with the fold and its gutter shown in the Page designer.

### New

- **Two-page spreads.** A designed page can now run across two facing pages,
  for a map or a chapter title: set **Layout** to **Two-page spread** in the
  Page designer. Pictures and colour may cross the fold; a shaded gutter
  each side of it shows where the binding can swallow words, and the checks
  name any text sitting there. An existing page becomes the right or left
  half of the spread, and a spread can go back to one page. Placed with the
  same `~~~ page src="…"`, a spread always opens on a left-hand page (a blank
  page goes before it when needed) and fills the right one beside it. In the
  ebook it is one wide picture. The writing editor's picker marks spreads.

---

## 1.8.0 — 12 November 2026

Designed pages. Lay out a whole page of the book by hand in the new Page
designer (a handout, a map, a character sheet), save it to the book and
place it anywhere in the text, on a right-hand or left-hand page if you like.

### New

- **Designed pages.** Lay out a page of the book by hand (a handout, a map, a
  character sheet, an advert) in the new **Page designer**: the wrap designer
  on one page at the book's trim, opened from the book's Edit page. Name the
  page and save it to the book, then place it with `~~~ page src="handout-1"`;
  add `side="right"` or `side="left"` to choose the page it lands on (a blank
  page goes before it when needed). It fills its page out to the paper's edge
  with no page number or running head, and runs past the trim in a book with
  bleed. The writing editor's **Designed page** button lists the book's pages
  to insert. In the ebook it is a picture on a screen of its own, with the
  design's words as its description. The press-ready PDF prints its colours
  as greys; the screen PDF keeps them. The result page names a page the book
  has no design for, and one that reaches the edge in a book without bleed.

---

## 1.7.0 — 12 November 2026

Full-bleed pages. A book can now print to the edge of the paper: tick its
bleed switch, and pictures marked `full="bleed"` and the style's page
background run out past the trim, with every page marked for the printer.

### New

- **Pages that print to the edge (bleed).** Tick "Pages print to the edge
  (bleed)" on a book's page and its print PDF is built with every page 0.125"
  bigger on its outer edge, top and bottom, which is what KDP and IngramSpark
  ask for when anything reaches the edge of the paper. The text, margins and
  page numbers stay exactly where they were, and each page tells the printer
  where to cut. The print package's spec sheet says to choose "bleed" when
  you upload. Off unless you tick it, so no book changes by itself.
- **Pictures to the edge of the paper.** `~~~ figure src="map.png"
  full="bleed"` gives a picture a page of its own and fills that page out to
  the edge, with no page number or running head; a caption sits on a band at
  the foot. In a book without bleed it gets a page inside the margins, as
  `full="yes"` does, and the result page says so. The screen PDF and the
  ebook give it a page of its own too.
- **Page backgrounds in print.** A style's page background, such as the
  parchment of the light game styles, now prints in a book with bleed, out to
  the edge. Before, it was on the screen PDF only.

---

## 1.6.0 — 12 November 2026

Page references. A link to another place in the book now prints the page it
goes to, `{page: name}` prints just the number, and any heading or a place you
name with `{#name}` can be linked to. The numbers are always right, in one
column or two.

### New

- **Page references.** A link to another place in the book now prints the
  page it goes to: "see the Guard Room (page 42)". Write `{page: name}` to
  print just the number, in a sentence of your own: "see page 42". A link can
  now go to any heading by its words (`#the-guard-room`), or to a place you
  name yourself with `{#name}`, which prints nothing. The numbers are always
  right: the book is set again until each one matches where its place landed,
  with or without a contents page, in two columns, and with footnotes. Each
  number links to its page. In the ebook, which has no page numbers, a link
  stays a link and `{page: name}` becomes a link reading the place's name.
  In the manuscript editor's rich view both show as small tags.
- **A switch for it.** "Print the page after a link inside the book" is on
  the book's page and on unless you untick it, so a book that already links
  between its chapters shows the pages when it is rebuilt. Untick it to keep
  links as they were; `{page: name}` prints its number either way.
- A `{page: name}` that names nothing prints `??` and the build lists it
  with the other links that go nowhere.

---

## 1.5.0 — 12 November 2026

An index. Mark a word with `{index: Term}` and the book gets an Index as its
last page, in print with page numbers and in the ebook with chapter links. A
book's stat blocks are listed in it by name, with a list by challenge rating
after it, so a bestiary needs no markers at all.

### New

- **An index.** Put `{index: Owlbear}` beside the words an entry should point
  at. It prints nothing there, and the book gets an **Index** as its last
  page: two columns, grouped by letter, each entry with its page numbers, and
  pages in a row merged into a range. `{index: Monsters > Owlbear}` files an
  entry under a main one. In the PDF each number links to its page; in the
  ebook, which has no page numbers, an entry links to each chapter it is
  marked in. In the manuscript editor's rich view a marker shows as a small
  tag, and typing its closing `}` makes one.
- **Stat blocks in the index.** A book with stat blocks lists each one in the
  index by its name, no marker needed, and adds a list of them by challenge
  rating after the index, lowest rating first. A bestiary gets its index from
  these alone. Both are on for every book, so a book with stat blocks now
  gains an Index page when rebuilt; untick **List every stat block in the
  index** or **Add a list of the stat blocks by challenge rating** on the
  book's page to leave them out.

### Changed

- **`{index: …}` is now read as an index marker.** A manuscript that should
  print those braces as text needs a backslash in front: `\{index: …}`. The
  Word importer adds it for you.

## 1.4.0 — 12 November 2026

Two columns. A style can now set a book's text in two columns, with figures
and tables that run across both, and two new game-book styles are set that
way. The title of a sidebar, a read-aloud box or a stat block no longer ends
a page on its own, which can change where a rebuilt book breaks its pages.

### New

- **Two columns.** A style can set a book's text in two columns, the way
  rulebooks and reference books are set. The style editor has a new
  **Columns** section: one column or two, the gap between them, an optional
  hairline rule down the gap, and whether the two columns are evened out where
  a chapter ends. Chapter titles run across the whole page, footnotes are set
  across the foot of it, and every block (stat blocks, sidebars, read-aloud
  boxes, tables, lists, poems, figures) is set at the column's width. Columns
  are for the print and screen PDFs; the ebook is always one column, and the
  manuscript editor stays a one-column writing view.
- **Across both columns.** A figure or a table can break out of the columns
  and run the full width of the page: add `span="yes"` to its first line, or
  press **across both columns** on its label in the rich view. The text above
  it is evened out and carries on in two columns below. In a one-column book
  it changes nothing.
- **Two two-column styles.** *Game Book — Two-Column Rulebook* (US Letter,
  Crimson Pro and Cinzel, deep red titles, parchment on screen) and *Game
  Book — Two-Column Dark* (US Letter, Garamond and Cinzel, a near-black screen
  page). The existing game-book styles are unchanged and stay one column.

### Changed

- **A box's title stays with its text.** The title bar of a sidebar or a
  read-aloud box, a stat block's name, and a stat block's section headings
  ("Actions", "Reactions") could be the last line on a page, with what they
  head on the next. They now move over with it. This applies in one column
  too, so a book with these blocks can break its pages differently when you
  rebuild it: check a rebuilt book's page count before sending it to print.

## 1.3.4 — 12 November 2026

Four fixes to the printed page, and nothing new. Left-hand pages now mirror
their margins, the contents page lists each chapter under the number printed
on its page, and the first chapter no longer shares a page with the contents.
A book's text or page count can change when you rebuild it: read the entries
below before sending a rebuilt book to print.

### Fixed

- **Left-hand pages mirror their margins.** The text on every left-hand page
  sat where it does on a right-hand page, with the wider inside margin on the
  outer edge instead of at the spine, while the running head, page number and
  footnotes were already in the right place. The text now sits under them, so
  the wider margin is at the spine on both pages of a spread. A style whose
  inside and outside margins are equal is unchanged.
- **The contents page gives the right page numbers.** Every number on a
  contents page was too high by the number of pages the contents took: one
  too high in most books, so a chapter on page 3 was listed as page 4. A book
  with footnotes at the foot of the page could be further out, because the
  room the notes take was not counted. Each chapter is now listed with the
  number printed on its page.
- **The first chapter no longer starts on the contents page.** In a style
  whose chapters start on any page (the three game-book styles), the first
  part divider or the first chapter was set on the contents page itself, or
  on the dedication or epigraph page. It now starts on a page of its own. The
  same happened in any style with right-hand starts turned off.
- **No blank page before the contents.** With right-hand starts turned off, a
  blank page was left before the contents page and before a dedication, and a
  book with no title page opened on a blank one.

## 1.3.3 — 12 November 2026

Tabletop RPG books. Read-aloud boxes, sidebars and stat blocks, with stat
blocks read in every common format and found by the Word import; sections and
sub-sections, a deeper contents page, PDF bookmarks and running heads by
chapter or section; US Letter, A4 and A5 pages; and a colour screen PDF for
selling downloads, with a display font, page backgrounds, page furniture and
three game-book styles. Word files also import with their bold and italic
intact.

### New

- **Game blocks for tabletop RPG books.** Three new blocks, each with a
  toolbar button in the manuscript editor and its own settings in the style
  editor:
  - **Read aloud** (`~~~ readaloud`): boxed text for the game master to read
    to the players, with an optional title.
  - **Sidebar** (`~~~ sidebar title="…"`): a callout box with a title bar.
    `style="note"` makes it a light labelled note, for things like pacing.
  - **Stat block** (`~~~ statblock`): a creature's statistics, set as a stat
    block with its name, type line, rules, ability scores, sections and named
    entries. Paste a stat block as it comes: bold labels from Word or Google
    Docs, plain text copied out of a PDF, the Homebrewery's formats (old and
    new), `Label: value` lines, the 2024 layout with its save column, or an
    old-school one-line stat line. They all print in your style's one look.
    Missing ability modifiers are worked out for you, `cr="…"` puts the
    challenge on the name line, and `count="2"` adds "× 2". Long stat blocks
    split across pages without losing a line, and the manuscript keeps every
    line exactly as you typed it.
- **Word import finds game blocks.** A stat block written in Word the usual
  way (a bold name, an italic type line, bold labels, a one-row table of
  ability scores, bold "Actions" headings) comes in as a stat block, ending
  before the creature's "Lore". A "Read Aloud" heading boxes the paragraphs
  under it, and a "Pacing" heading becomes a note.
- **Homebrewery stat blocks paste as stat blocks.** Pasting one into the
  manuscript editor without a fence around it wraps it in one.
- **Sections for reference books.** `### Section` and `#### Sub-section` add
  two heading levels under `## Subhead`, for room keys like `### A3. Guard
  Room` and rules broken into parts. The manuscript editor has **Section** and
  **Sub-section** buttons, and the style editor sets each level's weight,
  alignment and size. Before this, those lines printed as typed; no book
  written so far uses them, so none changes.
- **A tagline under a chapter title.** `#> Where the bells still ring below
  the water.` on the line after `# Title` sets an italic line under the title,
  in the PDF and the ebook.
- **Contents with sections.** The style editor's new **Headings & contents**
  settings choose how deep the contents page goes: chapters only (as before),
  or down to subheads, sections or sub-sections, each with its page number. The
  ebook's contents nest the same way.
- **PDF bookmarks.** Every PDF now carries bookmarks for its parts, chapters,
  subheads and sections, so a reader can jump around a long book from the
  viewer's sidebar. DriveThruRPG asks for them.
- **Running heads by chapter or section.** Running heads can show the book
  title and the chapter, or the chapter and the current subhead, instead of
  the author and the book title. Notes and back matter pages show their own
  name.
- **US Letter, A4 and A5 trims** in the style editor's list of standard sizes
  (A5 is IngramSpark's; KDP doesn't print it). The size that list called
  "Letter" was 8.25 × 11, and is now named "Large workbook".
- **Word headings come in by level.** Heading 2, 3 and 4 import as `##`,
  `###` and `####` rather than all as subheads. A document with no Heading 1
  takes its chapters from the highest level it uses, and a lone heading above
  them all comes in as the book's title on an unnumbered opening page, so an
  adventure written in Heading 2 to 4 imports with its encounters as chapters.
  Its "Read Aloud" and "Pacing" headings are boxed at any level.

- **A colour screen PDF for selling downloads.** Tick **Also make a colour
  screen PDF** on a book's Edit page and every build also writes `…-screen.pdf`:
  the same pages, set in the style's new **Screen PDF colours** (a page colour,
  a text colour, and colours for titles and headings), with the game blocks in
  their screen colours. Every grey in the book follows the palette, so a dark
  page needs nothing else, and text in a box follows the box's fill. The printed
  book is unchanged: a dark screen style still prints black on white.
- **A display face for titles and headings.** A style's new **Display** font
  sets chapter titles, part pages, subheads, sections and running heads. Cinzel
  and Cinzel Decorative ship with the app for it.
- **A new style, Game Book — Dark Screen**: US Letter, Garamond text, Cinzel
  headings, a near-black screen page with gold headings and teal accents, and
  game blocks set off to match.
- **The game blocks' screen colours can be edited** in the style editor (the
  **Screen** fields beside the printed ones).
- **Page backgrounds for the screen PDF.** A style's **Page background** lays a
  picture from the figure library under every page of the screen PDF, at a
  strength you choose over the page colour. The app makes its own parchment
  texture for it (`parchment.jpg` in your figures). The printed book never has
  one: without bleed it would print with a white edge.
- **Page furniture.** A header bar under the running head, a footer band above
  the page number and a piece in each corner, chosen in the style editor's new
  **Page furniture** section from three of each. They print in grey; the screen
  PDF draws them in a colour of your choice.
- **Two more game styles: Game Book — Light Rulebook** (US Letter, Crimson Pro
  and Cinzel, deep red titles; parchment, a tapered bar and a footer band on
  screen) and **Game Zine — A5** (compact Spectral, one-line stat blocks, black
  and white with a red spot colour, wedge corners).

### Fixed

- **A chapter listed under a part fits its line in the contents.** Its dot
  leaders ignored the part's indent, so a long title wrapped its page number
  onto a line of its own.
- **Block settings pasted from a word processor are read.** A setting in
  curly quotes, like `src=“map.png”` on a figure, was silently ignored, so the
  picture never appeared. Curly quotes now work, and the editor writes them
  back as straight ones.

- **Word files import with their bold and italic intact.** A bold or italic
  phrase whose run ended in a space, which is how Word usually stores a name
  like "***Keen Smell.***" before the text after it, came in with its
  closing marks in the wrong place, and the book printed stray asterisks: two
  for every trait and action in a stat block. An italic phrase Word had split
  into pieces did the same. Both now come in as the emphasis they were.
- **A Word file with no "Normal" style imports.** Documents made by some
  tools rather than by Word itself don't define one, and importing them
  stopped with an error. Their unstyled paragraphs now import as body text.

## 1.3.2 — 7 October 2026

A small fix for print covers: a designed cover’s art, colour and bands now run
right out to the edge of the print wrap, so nothing from underneath can show at
the edge of the finished book when the cut wanders.

### Fixed

- **A designed cover's art runs to the edge of the print wrap.** On a print
  wrap, a cover template's background picture, vignette and overlay, and the
  flat colour and bands of the geometric, stripe and postcard designs, stopped
  at the trim. The eighth-inch bleed round the front cover, and a hardcover's
  turn-in, showed the plain gradient underneath, so a sliver of it could appear
  at the edge of the finished book when the cut wandered. They now run out to
  the edge of the sheet, as uploaded cover art already did. The front cover
  looks the same once trimmed.

## 1.3.1 — 6 October 2026

A release of fixes from a bug hunt through the whole app, page by page. Work saved
by older versions opens as it was meant; long books save, and the same book open in
two tabs no longer loses words; uploads, deletes and a damaged data folder are
handled with care and say what they did; large print, the ebook and the style editor
do what they show; the continuity check reads the whole book and only asks Claude
when you do; and the wrap designer’s edges - locked boxes, small barcodes, undo -
behave.

### Fixed

- **Wrap designs made before 1.3.0 keep their barcode box.** A design saved
  in 1.2.5–1.2.9 opened in 1.3.0 saying "No barcode area", its box couldn't
  take an ISBN, and "+ Barcode" stacked a second box on top. The old box is
  now recognised and becomes the barcode box when the design opens - from a
  book or from the designer's own working copy - and prints just as it did.
- **Books from the first releases have their covers back.** A book made
  before cover choices existed (1.0) kept its uploaded cover art, but from
  1.2.3 it was treated as having no cover, and saving it on the Edit page
  made that permanent. It is page 1 again.
- **Right-hand chapter starts stay on** when an older book is saved on the
  Edit page. A book that had never set them was built with them on but shown
  with the box unticked, so saving it switched them off.
- **Cover templates damaged by the old cover editor get their look back.**
  Before 1.3.0, saving a geometric, typographic, vintage, minimal, stripe or
  postcard cover in the editor dropped that design's own settings, so it
  quietly fell back to plain defaults. A bundled template, or a copy of one
  still named "… (copy)", now has what it lost restored from the original -
  only what was missing, never anything you changed. (A vintage cover's
  accent colour, which the old editor switched to gold, is left as it is.)
- **Long books save.** The writing page couldn't save a manuscript past about
  100,000 words: every save was refused, and the page only said "Save
  failed". Books of any length save now.
- **The same book open in two tabs no longer loses work.** The tab that saved
  last silently wrote over the other's changes. Now a tab that is behind stops
  saving and says so, keeps what it has in History, and lets you choose: open
  the saved version, or keep this one (the other then goes to History). The
  same happens if the manuscript is replaced on the Edit page while the
  writing page is open.
- **Nothing typed is lost on leaving the writing page.** Leaving within half a
  second of typing in rich mode, or straight after an edit to a book longer
  than a few chapters, could lose the edit. Typeset, Book settings and
  Projects now save before they go; any other way out saves too or, when a
  book is too long to send while closing, asks first.
- **Typeset builds what is on the page**, including the sentence just typed;
  it used to build the last autosave.
- **A save that fails is tried again**, and the page says why, instead of
  showing "Save failed" once and giving up.
- **Going back to an earlier version keeps unsaved typing** in History rather
  than dropping it.
- **Typing in a long book in Markdown mode is about twice as quick:** the
  word count and chapter list wait for a pause, and only the changed lines are
  repainted.
- **Smaller fixes on the writing page:** the Table button works in Markdown
  mode; Ctrl+F in rich mode finds what was just typed (it searched the text
  from before the last edits); and the word count counts words in Cyrillic,
  Greek and other scripts while you type (it showed none until the page was
  reloaded).
- **Saving a book's settings no longer changes what you didn't touch.** If a
  book's style or cover template had been deleted, the Edit page quietly
  switched it to the first style, or to no designed cover; it now keeps it
  and says it's missing. The same for a printer, paper, format or other
  choice the page doesn't list.
- **Text files in other encodings read as written.** A manuscript saved as
  Windows "ANSI" lost its accents and curly quotes, a "Unicode" (UTF-16) one
  came out as noise, and a UTF-8 file with a byte-order mark lost its first
  chapter heading. All three now read correctly, in every place a
  manuscript is opened - including books already saved that way.
- **Files named in other scripts upload.** A Word file called "Роман.docx"
  lost its extension on the way in and was read as plain text; a cover,
  figure or font with such a name was refused. All of them now upload.
- **The Edit page checks what you upload, and says when it won't take it:**
  a manuscript that isn't a .docx, .md or .txt file (or is empty, or a Word
  file that won't open), and a cover or back-cover image that isn't a real
  .jpg or .png picture. Everything else on the page still saves.
- **Customise, Write and the Wrap designer links save your changes first.**
  They used to leave the Edit page and lose them; leaving any other way with
  unsaved changes now asks first (Cancel still discards).
- **The back-cover image's width and position** can no longer be saved as
  nonsense (letters, "nan", negative) - a value that isn't a number keeps the
  old one, and out-of-range values are brought into range.
- **A book's settings are saved all at once**, so an interrupted save can no
  longer leave a half-written file that no page can open.
- **Saving a Set-a-book result as a project keeps the right manuscript.**
  Uploads were stored under their own file names, so setting a second
  "book.docx" before saving the first result gave the first project the
  second book's text. Each upload now keeps a file of its own.
- **Set a book and its previews check what you give them:** a file that isn't
  a manuscript (a PDF, say), an empty one, a Word file that won't open or has
  no words, and cover art that isn't a real .jpg or .png are refused with a
  message saying which, instead of building nonsense or failing halfway. A
  cover file left in the picker is ignored when the book uses a designed
  cover.
- **Books titled in other scripts get sensible names.** A book called "Война
  и мир" was saved as a project named "style" and built as
  "style-….pdf"; it is now "book", and a draft "draft". Accented titles keep
  their letters ("Été" is "ete", not "t"). The same fix names cover and wrap
  downloads.
- **Typesetting a book whose style is missing says so** - a draft made before
  any style existed, or a book whose style was deleted - instead of showing a
  bare "Not Found" page. Send to print says the same.
- **Save as project only takes files from Set a book's own uploads.** It
  copied whatever file the page named.
- **Fonts change when you change them.** The app held on to the first font
  it had used under a name until it was restarted: a cover template given
  new fonts kept the faces of the first cover drawn that session, a style
  whose fonts were changed but whose family name stayed kept its old ones, and
  a font file replaced in the library was still printed (and measured in the
  Wrap designer) as the old one. Each font is now its own file, as it is now.
- **Covers and books drawn at the same time keep their own fonts** - the
  cover gallery draws many at once, and could print one cover in another's
  faces. Two ebooks exported at once kept their own in-book links too; one
  could point into the other's chapters.
- **A save made while a book builds is kept.** Typeset and Send to print
  wrote the book back as it was when they started, so settings saved or the
  first writing-page save of a Word book made meanwhile in another tab were
  undone (the book then showed its old text). A book deleted while it built
  no longer comes back.
- **Two builds of a book in the same second write two files**, rather than
  both writing one; a build that fails leaves no empty file behind.
- **Snapshots taken at the same moment each keep their own text** in History.
- **A broken font uploaded under a name a good font once had** is refused, as
  any broken font is.
- **Uploading to the Fonts or Figures page never loses what is there.** A
  broken file uploaded under the name of a good one deleted the good one, and
  a different picture or font under a name already in use replaced it - in
  every book that used it. A different file now goes in beside it ("map-2.png",
  and the page says so); the same file again is simply the one already there.
- **Removing a font or figure that something uses asks first, and says
  what:** the styles, cover templates, wrap designs and books that name it.
- **What went missing is in the checks.** A book whose figures or cover
  fonts have left the library says which, on Typeset and in Send to print -
  a missing figure printed only as a grey box. A wrap design's text whose font
  is gone isn't printed at all, title included; the Wrap designer and the
  print package now say so, and the designer's font picker shows the missing
  font instead of the first one in the list. Pictures gone from a wrap design
  are named too.
- **A picture too big to print** (hundreds of megapixels) is refused with
  that reason, not as "not a readable image".
- **Fonts and figures with spaces or quotes in their names** (put in the
  folder by hand) can be shown and removed; a quote in a font's name no
  longer let Remove skip its "are you sure?".
- **Large print is large throughout.** A large-print style set the body at
  16pt, but the title page, the copyright page (8.5pt), the epigraph and the
  letters, telegrams and newspaper cuttings kept their own smaller sizes. Now
  nothing to read is set under 16pt (running heads and page numbers keep
  their own), and the copyright page, now larger, still fits on its page. The
  style editor shows this as **Smallest text**, under Body text, so it can be
  changed - and it is no longer lost when a large-print style is saved.
- **Letters, journals, telegrams, newspaper cuttings and redacted files with
  "&" or "<" in their headers** (`from="A & B"`) print as typed. The PDF
  dropped anything in angle brackets, and the ebook's chapter came out
  malformed - a store would reject the file.
- **Two chapters with the same title can each be linked to.** They shared
  one link name, so the second couldn't be reached, and the PDF and the ebook
  disagreed about which chapter a link went to. The first keeps its name
  (`#1984`); the next is `#1984-2`.
- **Delete always asks first.** A book, style or cover template with an
  apostrophe or quote in its name ("O'Brien's Road") was deleted at once,
  without the "are you sure?" - and a deleted book can't be brought back.
- **Deleting a book takes everything that was only its own** - its History,
  back-cover image, wrap front and thumbnail too, not just the manuscript and
  cover. A new book later given the same name used to inherit the old one's
  History, where Restore offered the deleted book's text. Files another book
  also uses are kept, and so are the PDFs and packages it built.
- **Deleting a style or cover template that books use says which books, and
  asks.** Afterwards those books say what's missing: a book whose cover
  template was deleted used to build with no cover and no word about it.
- **Cover gallery tiles stay current**: they are redrawn when a font they use
  leaves the library or after an update that draws covers differently, not
  only when the template is edited.
- **A new book, style or template never takes the name of a file that is
  there but damaged**, which it would have saved over.
- **A damaged file no longer breaks the app.** One cover template that
  couldn't be read made nearly every page fail ("Internal Server Error"), and
  one odd book took the whole Projects page down. Now each page opens. A
  damaged book, style or cover is named on its list page, and opening it shows
  which file is wrong and how (cut short by a crash, empty, edited by hand…).
- **Repair**, offered beside a damaged file, keeps every setting that can
  still be read, sets the rest to their defaults, and keeps the damaged file
  next to it. A book's manuscript is a separate file and stays safe; the
  repaired book uses it again.
- **Files saved from Notepad read as written**: a byte-order mark or Windows
  accents in a settings file no longer make it unreadable.
- **A full disk or a read-only file says so**, naming the file, instead of
  failing with a bare error page. The writing page shows the reason and keeps
  trying.
- **Styles and cover templates save all at once**, as books already did, so a
  crash mid-save can't leave an empty file.
- **Pictures that won't open are reported**: a figure, cover art, an uploaded
  cover or a wrap-designer picture that is damaged or isn't an image now shows
  in the checks (an uploaded cover that has gone missing too). A wrap with such
  a picture couldn't be sent to print at all; it now goes without the picture
  and says so.
- **Books with very long names can be made.** A long title gave file names
  past Windows' limit, and the book couldn't be created; file names are now
  cut short at a word, and the book keeps its whole name.
- **Deleting a style or cover template that came with the app sticks.** It
  used to come back the next time the app started. The Styles and Covers pages
  now list the ones you deleted, with a **Restore defaults** button that brings
  them back (it doesn't touch the ones you've edited).
- **Three of the bundled styles couldn't be saved.** Mass market, Modern clean
  and Science fiction & fantasy opened in the style editor, but Save did
  nothing except point at a field ("enter 0.34 or 0.36"). Neither did any style
  after picking one of five standard trims from the list (6.14 × 9.21 and
  others). Save now always saves, and each number is kept to a sensible range
  instead: a body size typed as 0 no longer makes a book of invisible text.
- **The standard-size list shows the trim a style has.** 5 × 8, 6 × 9, 7 × 10,
  8 × 10 and 8.25 × 11 reset the list to "Choose a trim…".
- **Clicking a scene-break ornament uses it.** On a style whose scene breaks
  were a text glyph, picking an ornament tile changed nothing in the book until
  the Type list was changed too. The tile now sets it, as does picking a picture.
- **A scene break can be your own picture from the Figures page.** The field
  wanted a file in the fonts folder, where the app had no way to put one.
  Styles that already use a picture there keep it. A missing scene-break
  picture is now in the checks (scene breaks print the glyph instead), and
  deleting a picture a style uses says so first.
- **The style editor says what's missing.** A font or chapter-art file that's
  no longer in its library is marked "(not in your … library)" in its list, and
  Preview names what it drew without, where it used to fall back to Times in
  silence.
- **The continuity check finds misspelt names anywhere in the book.** It only
  ever compared the first couple of hundred capitalised words, so in a novel a
  name spelt differently after the first few chapters was never noticed.
- **The continuity check's Claude analysis runs only when you ask.** With an
  Anthropic API key set, it used to send the start of every chapter to
  Anthropic each time you opened the report. Now there's an "Ask Claude as
  well" button, which says what will be sent.
- **Pages no longer wait on the update check.** With update checks on, a page
  could take several seconds to open while the app asked for the latest
  version - and while offline, every page did. The check now runs in the
  background, and after a failed one it waits an hour before trying again.
- **A style that can't fit its page says so in words**: "A space on page 2
  doesn't fit in the room a page has for text…", not a message about
  `Flowable <Spacer at 0x…>`.
- **Wrap designer: a locked element can't be resized by accident.** Locking
  stopped a drag but not the orange resize corner, so the locked barcode box
  could still be pulled out of shape.
- **Wrap designer: a barcode box made too small says so.** Shrunk with an ISBN
  in it, the bars came out upside down over the digits. Now a box too small for
  bars says how big to make it, and one small enough that the barcode may not
  scan is flagged in the checks.
- **Wrap designer: each action is its own undo.** Typing and then adding a
  preset, or adding something and nudging it straight away, made one undo step,
  so Undo took both back. Deleting several things at once still undoes in one.
- **Wrap designer: Save says why a very large design was refused.** Past 400
  elements it said "That design could not be read"; it now says how many it
  has, and the checks say so before you save.
- **Wrap designer: the Pages arrows step by 2**, not by 10 from 24 (24, 34 …
  324).

## 1.3.0 — 3 October 2026

The Wrap designer is finished: a real ISBN barcode on the back cover, review
quotes, ellipses and rules, layers you can lock, hide and group, snapping and
zoom. And a round of fixes from a bug hunt in the cover editor, the worst of
which quietly changed some cover templates whenever they were saved.

### Added

- **A real ISBN barcode in the Wrap designer.** Every design has a barcode
  box in the lower right of the back cover, where printers expect it, locked
  so it isn't moved by accident. Type the book's ISBN (13 digits, or an old
  10-digit one) and an optional five-digit price code, and the box prints the
  barcode itself - which IngramSpark expects on your cover. On KDP you can
  leave it empty and KDP prints its own there. A mistyped ISBN is caught as
  you type, and anything laid over the box is flagged.
- **Review quotes.** Add a review quote, or a "Praise for…" heading with
  three quotes, to the back cover in your design's own faces, ready for your
  reviews' words.
- **More to draw with:** ellipses and rules alongside boxes, outlines on any
  of them (or an outline alone, with no fill), and pictures you can turn by
  quarters.
- **Layers you can lock, hide and group.** Locked things can't be moved on
  the cover by accident; hidden ones leave the screen and the printed file;
  grouped ones are picked up together with a click.
- **Snapping.** Things you drag catch on the folds, the trim, the safe lines,
  the middle of each panel and the edges and middles of everything else, with
  a guide line to show it. Hold Alt to drag freely.
- **Zoom** in on the cover for fine work.
- **More checks as you work:** a picture or shape that reaches the edge but
  stops short of the bleed, and a picture too small for the size it is placed
  at.

### Fixed

- **Saving a cover template no longer changes it.** The cover editor rebuilt
  a template from its own fields on every save, so each design family's own
  settings were thrown away: the geometric and typographic covers looked
  different after a save with nothing changed, and the minimal, postcard,
  stripe and vintage covers lost settings that only happened to match the
  defaults. The editor's live preview showed the same wrong cover. Saves now
  keep everything the editor has no field for.
- **The vintage covers keep their spine author colour when saved**, and any
  colour or font a dropdown doesn't list is kept rather than replaced by the
  first one in the list.
- **"From a book" in the cover editor's print wrap now takes the book's
  printer, paper and binding,** as well as its back-cover and flap copy. It
  used to fill only the trim and page count, so the wrap could be worked out
  for KDP on white paper when the book was set for IngramSpark on cream, with
  a spine the wrong width.
- **A wrap downloaded from a cover named without Latin letters** (Тайга) is
  now called "cover-wrap.pdf" rather than "-wrap.pdf".

---

## 1.2.9 — 3 October 2026

The Wrap designer gains justified text, a way to select several things and
line them up or space them evenly, and one-click jacket flaps filled from
the book's own copy.

### Added

- **Justified text in the Wrap designer.** Set a text box to Justified and
  every line but the last of each paragraph runs the full width of the box,
  on screen and in the printed PDF alike.
- **Select several things at once, and line them up.** Shift+click on the
  cover (or in the layers list) to pick more than one; drag them, nudge them
  with the arrow keys or delete them together. **Line them up** by their left,
  right, top or bottom edges or their centres, and space three or more evenly
  across or down the cover. With one thing selected, the same buttons line it
  up with its panel: centre a title on the front cover in one click.
- **Ready-made jacket flaps.** On a dust jacket, the Wrap designer fills a
  flap in one click: the title over the jacket copy on the front flap, and
  "About the author" with the author photo and bio on the back, set in your
  design's own faces and colours and taken from the book's Send to print
  settings.

---

## 1.2.8 — 2 October 2026

A fix for long titles on every cover template: a title that wraps onto four
or more lines now makes room for itself instead of running into the epigraph,
the author line or the edge of the cover.

### Fixed

- **Long titles no longer run into the rest of the cover.** On every cover
  template, a title long enough to wrap onto four or more lines used to grow
  down through whatever sat below it: through the epigraph on the classic
  frames, out of the colour band on the geometric ones, over the tagline on
  vintage, into the author or imprint line, or off the bottom of the cover. A
  long title now shrinks (or, on photographic covers, moves up) just enough to
  keep clear. Titles that already fitted are unchanged.

---

## 1.2.7 — 2 October 2026

Any cover template can now be opened in the Wrap designer and made your own:
Customise turns the whole wrap into layers you can move, edit and recolour,
starting from exactly what the template prints. Three template layout bugs
are fixed along the way: spine text, the barcode label, and long titles on
photographic covers.

### Added

- **Customise any cover template in the Wrap designer.** Every template now
  has a **Customise** button (on the Covers page and in a book's template
  picker), and the Wrap designer has a **Start from a cover** menu that also
  offers the book's own cover, uploaded art included. The whole wrap opens as
  layers you can edit: the title, author line and blurb as text boxes that
  re-flow when you change them, the pictures as pictures, and the frames,
  ornaments, bands and shading as shapes you can move, stretch and recolour.
  It starts out exactly as the template prints, for all 24 templates in every
  binding, and one Undo takes you back to the design you had.

### Fixed

- **Shape opacity in the Wrap designer now reaches the PDF.** A
  see-through band showed as see-through on screen but printed solid.
- **Spine text stays inside the spine.** The title and author on a template
  wrap's spine are now sized and centred to keep 1/16" clear of each fold, as
  printers ask; on a spine too thin to hold type inside that margin they're
  left off, and Send to print says why.
- **The barcode label stays in its box.** On a dust jacket, or any back cover
  without a blurb, "ISBN / barcode area" was letter-spaced like the series line
  and ran out past the white box.
- **Long titles on photographic covers keep the author on the page.** A title
  that wrapped to three lines pushed the author line off the bottom of the
  cover; the title and author now move up together to clear the imprint line.

---

## 1.2.6 — 2 October 2026

The Wrap designer can now make your book's actual cover: save a design to a
book and Send to print builds the wrap from it. It also gains undo and redo,
and pictures you can crop and zoom.

### Added

- **A wrap design is now your book's cover.** Pick a book in the Wrap
  designer and it opens with that book's trim, page count, printer and paper,
  and a starting layout that fits it. **Save to book** keeps the design with
  the book and makes it the cover: its front becomes page 1 and the ebook
  cover, and Send to print and Send to publish build the whole wrap from it,
  sized to the book's real page count, with a resolution check for every
  picture on it.
- **Undo and redo in the Wrap designer** (Ctrl+Z, Ctrl+Y), for every change:
  moves, edits, deleted layers, even Start over.
- **Crop and zoom pictures in the Wrap designer.** Zoom into a picture and
  choose which part of it shows; the printed cover crops it exactly as the
  screen does, and the resolution check accounts for the zoom.

---

## 1.2.5 — 2 October 2026

A long footnote no longer stops a book from building: it runs on to the next
page, as it would in print. And there is a first look at the wrap designer,
for laying out your whole printed cover yourself.

### Added

- **Wrap designer (beta).** A new tab for laying out the whole printed cover
  yourself: back, spine and front, at the exact size your printer needs for
  your page count, paper and binding. Drag text, colour blocks and pictures
  where you want them; blurbs wrap exactly as they will in print; and the
  checks warn you about text outside the safe zone or a spine too thin for
  text. **Proof** builds the real PDF to download. It is a first version for
  trying out: designs are kept in your browser and are not yet saved with a
  project or used by Send to print.

### Fixed

- **`run.bat` works while the installed app is open.** Running Typeset Studio
  from its folder used to fail if the installed app was already running, and
  the browser opened the installed one instead. It now takes the next free
  port (5051, 5052…) and says so in its window.
- **A long footnote runs on to the next page.** A footnote too long for the
  space at the foot of its page used to stop the whole PDF from building. Now
  it starts on the page of its reference and continues at the foot of the next
  page, under a full-width rule, the way a printed book sets a continued note.
  Notes also stay in number order when one runs on.

---

## 1.2.4 — 2 October 2026

Rich mode is safe to write in again: it no longer drops your scene breaks, and
pasting, Enter and the heading buttons now do what you expect. The Projects
page can rebuild every book in one go, and notes that cite other notes keep
their numbers.

### Added

- **Rebuild all.** The Projects page has a button that builds every book again
  with its current style and settings, one after another, showing each one as
  it finishes with its PDF and EPUB links and anything its checks found. Filter
  the page first and it rebuilds only the books you can see.

### Fixed

- **Rich mode edits safely.** A round of fixes from testing the rich editor
  the way you use it:
  - Clicking Chapter or Subhead with the cursor inside a letter, poem or
    figure no longer replaces the whole block with a heading.
  - Turning a paragraph into a subhead keeps its italics, bold, links and notes.
  - Shift+Enter no longer glues the last word of one line to the next.
  - Pasting from Word, Google Docs or a web page keeps paragraphs and list
    items apart and keeps italics, without turning a whole Google Docs paste
    bold. A copied word keeps the space after it.
  - A space typed after a note or a link is an ordinary space, not a
    non-breaking one. Non-breaking spaces already in your manuscript stay.
  - Enter at the end of a subhead starts a normal paragraph.
  - Backspace after a scene break removes just the break.
  - Enter on an empty last line leaves a letter, list or caption; in a poem,
    Enter twice starts a new stanza and a third time leaves the poem.
- **Rich mode no longer deletes your scene breaks.** Editing a book in rich
  mode saved it without any of its `* * *` breaks, and turned a `#* Prologue`
  into a numbered chapter. Both now come through. If a book lost its breaks
  this way, the History panel has the versions from before.
- **A note that cites another note keeps its number.** A note reading "See
  also [^b]" printed as "See also for more", with the number missing. The
  number now prints, and in the ebook it links to the note it names.
- **Note labels with an underscore work.** A label like `[^my_note]` could
  break the paragraph around it when that paragraph also had italics written
  with underscores.
- **A typed `\[^label]` stays literal.** Switching to rich mode turned it into
  a real endnote with an entry on the Notes page. Typing `[^label]` in rich
  mode still makes a note; it now shows as a small superscript that deletes in
  one keystroke.
- **No dead links on the ebook's Notes page.** A note the text never cites
  linked back to a spot that doesn't exist, which the ebook check flagged as
  a broken link.

---

## 1.2.3 — 22 September 2026

Your book goes out the door from here: Send to print packs the paperback for a
printer, Send to publish adds the ebook, and your own commissioned cover art now
works with both.

### Added

- **Send to print — the paperback, packed for the printer.** A printer wants the
  interior and the cover as two files, and the width of the spine depends on how
  many pages the interior turns out to have. Send to print builds them in that
  order: a press-ready interior without the cover, then a cover wrap sized to
  that interior's real page count. The zip also has a front-cover image for your
  shop listing and a `PRINT-SPEC.txt` with every check and the upload steps for
  the printer you picked. Print settings are saved with the project.
- **Cover specs for designing your own wrap.** If you're designing a cover
  outside the app, you need the wrap's exact size before you start. Every style
  now has a Cover specs page. Put in your page count, paper, binding and printer,
  and it gives you the measurements in inches, millimetres and pixels, a
  to-scale diagram, guide positions to copy into your design app, and a blank
  full-size template PDF with the bleed, spine, safe areas and barcode space
  marked. They're the same measurements the app's own designed wraps are built
  to.
- **Send to print now takes your own cover art.** A book whose cover is an
  image you uploaded — commissioned art, a designer's front — used to be turned
  away at Send to print and Send to publish, which wanted one of the built-in
  cover templates. Your art is now the front of the wrap: it runs out into the
  bleed so nothing white can show at the edge, the title overlay (if you use one)
  sits where it does in the book, and the back and spine are painted in a quiet
  colour taken from the art itself, with your blurb, imprint and the barcode
  space where they always were. The package also measures the art against the
  panel it has to fill and tells you the pixels and the dpi — the one thing about
  a commissioned cover that only shows up once it is printed — so a file that
  looked crisp on screen doesn't reach a printed proof soft. The only cover Send
  to print still refuses is no cover at all.

- **Send to publish — the whole book, both editions, in one download.** Send to
  print hands a printer the interior and the cover wrap. Send to publish, the
  button beside it, adds the ebook: the same manuscript comes out as a press-ready
  paperback in a `print/` folder and an EPUB in an `ebook/` folder, with one cover
  image that is both the picture on your shop listing and the cover readers see
  when they open the file. Because both editions are built in the same pass, the
  Kindle edition can no longer be a draft behind the paperback. `PUBLISH-SPEC.txt`
  in the package walks through both uploads — the print one and the ebook one —
  for whichever shop you picked, and the ebook’s own checks travel with it, so a
  file a shop would reject is something you hear about before you get there. If
  the ebook can’t be built for some reason, the print files still ship and the
  page says which half failed.

### Fixed

- **Photos taken on a phone print the right way up.** A phone often saves a
  photo on its side, with a note in the file saying which way is up. The app
  followed the note and showed the picture upright, but the PDF ignored it. An
  illustration, a chapter-opening picture or a picture used as a scene break
  could look fine on screen and then print on its side, stretched to the wrong
  shape. It now prints the way you see it. The ebook was never affected.
- **Grammarly and similar tools no longer write into your manuscript.**
  Grammarly, LanguageTool and ProWritingAid put their underlines and suggestion
  cards inside the text you're editing. The rich editor read some of that as
  part of your book, and autosave wrote it to the draft. It now skips anything
  those tools add. Markdown mode and the desktop window were never affected.
- **An "&" in a title no longer breaks the ebook.** A chapter called "Salt & Ash",
  a book called "Sense & Sensibility", two authors credited as "Lovelace &
  Babbage" — any ampersand (or `<`, `>`) in a title, subtitle, author, publisher,
  part title or Also By entry made most of the EPUB's pages malformed: the
  contents, the navigation, the chapter itself and the book's own metadata. Shops
  reject a file like that, and a strict reader won't open it. Body text was never
  affected, and neither was the PDF.
- **A link on a front-matter page can no longer cost you the whole book.** An
  "Also by this author" page (or a dedication, acknowledgements, contributors
  note — any matter page) that linked to a chapter which had since been renamed
  or removed stopped the PDF from building at all, with an error that named
  neither the page nor the link. The link now quietly becomes plain text and the
  broken target is listed in the build report, exactly as it already was for a
  link inside a chapter.
- **Bold italic on a front-matter page no longer breaks the ebook.** Writing
  `***like this***` in a dedication or an Also By list produced an EPUB that
  strict readers and the validator refuse — the page was malformed. `___like
  this___` had a second problem: it printed its underscores instead of setting
  the words bold italic. Both now match what the PDF has always done.
- **A book of verse is no longer told every chapter is empty.** The continuity
  check called any chapter "Empty" unless it had loose paragraphs, so a poem, a
  letter, a table or a quotation standing as the whole chapter counted for
  nothing — and a poetry collection was flagged from end to end. A chapter with
  genuinely nothing in it is still reported.
- **The continuity check reads verse and tables properly.** It was running the
  words either side of a line break or a cell divider together, so "Ada |
  Lovelace" was read as "AdaLovelace" — which could then be offered as a
  misspelled character name, and was what got sent for the deeper analysis.

---

## 1.2.2 — 31 July 2026

A repair release, mostly for Word import: a manuscript arriving from Word now
looks like the manuscript you wrote. The desktop window also gets its right-click
menu back.

### Fixed

- **Right-click works again in the desktop app.** The window had no context menu at
  all, so a misspelled word couldn't be corrected from the spell checker's
  suggestions — and cut, copy and paste were missing from it too. (The app in a
  browser tab was never affected.)
- **Your Word paragraphs stay your Word paragraphs.** Text that merely *looked* like
  the app's own markup was being read as markup: a line beginning `~~~` opened a block
  and pulled the rest of the document into it, a line beginning `# ` became a chapter
  you never wrote, a literal `*hello*` came back italic, and `file_name_here` came back
  with the middle in italics. Imported text is now treated as words.
- **A bold chapter heading no longer prints its asterisks.** A Word Heading 1 with bold
  applied gave a chapter titled `**Chapter One**`, asterisks and all, on the printed
  page.
- **Bold *and* italic survives the import.** A Word phrase marked both came through as
  bold only.
- **A table inside a table is no longer lost.** A Word table with another nested inside
  it was dropped whole and without a word about it — not even a line in the import
  summary. Its contents now come through.

---

## 1.2.1 — 30 July 2026

- **Your words are kept.** Saves in the manuscript editor are now all-or-nothing, so an
  interrupted save can't leave an empty file, and every few minutes of writing is copied
  into the project's history. A **History** panel lists the versions; restoring one keeps
  what you have first, so going back is itself undoable.
- **An About page**, with the version you're running and an optional check for new
  releases — **off by default**, because this app talks to nobody unless you ask it to.
  It never installs anything itself; it tells you, and you download when you choose.

### Fixed

- **`***bold italic***` no longer stops the build.** Writing a word in bold *and* italic
  produced a PDF that refused to build at all, and an EPUB shops would reject. It sets
  correctly now, in print and ebook alike — as does `___bold italic___`.
- **A stray asterisk is just an asterisk.** A lone `*` earlier in a paragraph — a
  multiplication, a footnote mark typed by hand — could pair up with the emphasis later
  in the same paragraph and take the whole build down with it. It stays literal now.
- **Bold *and* italic survives a save in the editor.** Marking a phrase both bold and
  italic in the manuscript editor quietly lost the italic the next time the file was
  opened. Both are kept.
- **A mistyped in-book link no longer costs you the book.** `[see](#chapter-12)` in a
  ten-chapter book — or a link made from a chapter title you later renamed — used to
  stop the PDF with an error that named neither the link nor the chapter. The book now
  builds, the words stay put, and the preflight panel lists every link that points
  nowhere so you can fix it.
- **Every line of a `~~~` block is typeset.** In a quote, poem or table, only the last
  line to need rewriting kept the change — notes and links on the lines above it were
  dropped.
- **Re-opening a manuscript no longer nudges the text.** Certain runs of asterisks and
  underscores were re-saved slightly differently each time the editor round-tripped
  them. What you wrote is what comes back.

---

## 1.2.0 — 28 July 2026

The release that finished the book. Everything a manuscript can contain now has a
way to be written, imported, typeset and exported: illustrations, tables, lists,
quotations, links, notes at either end of the book, verse, and the pages around the
text. Hardcovers and jackets joined the paperback wrap, and interiors can now be
built for a printing press rather than a screen.

### Writing

- **Illustrations.** `~~~ figure src="map.png"` places a picture with a caption,
  inline or on a page of its own. Upload images on the new **Figures** page, or
  straight from the manuscript editor. A missing picture prints a labelled box in
  the proof rather than vanishing.
- **Tables.** `~~~ table` — one row per line, cells split on `|`. The header row
  repeats at the top of every page a long table runs onto. Columns are measured
  against the face each cell is actually set in, so no column is ever narrower than
  its longest word.
- **Lists, block quotations and aligned passages.** `~~~ list` (bulleted or
  numbered), `~~~ quote source="…"`, and `~~~ center` / `right` / `left`.
- **Links.** `[text](https://…)`, `mailto:`, or `#an-anchor` inside the book —
  clickable in both the PDF and the ebook, and print-safe by default.
- **Notes, at either end.** `[^label]` writes a note; the *style* decides whether
  notes print on a **Notes page** at the back or as **footnotes at the foot of the
  page they belong to**. The same manuscript makes either book.
- **Six more sections** — foreword, preface, introduction, afterword, bibliography
  and blurbs — plus `#* Prologue` for a chapter that shouldn't be numbered.

### Word import

Word files come across whole now. Images become figures, tables become tables,
lists and quotations keep their shape, hyperlinks keep their addresses, footnotes
and endnotes become notes at the point in the sentence where they belong, Verse and
Poem styles become poems, and manual line breaks stop being silently joined. Every
import ends with a plain summary of what came across and what didn't.

### Type and design

- **Six more bundled book faces** — EB Garamond, Vollkorn, Alegreya, Crimson Pro,
  Lora and Spectral — so every genre style now has a typeface chosen for it rather
  than sharing one, with sizes re-set for each. Seven faces ship in total.
- **Twelve scene-break ornaments**, drawn as vectors rather than bundled as
  pictures, so they stay sharp at any size and print identically in the PDF and the
  ebook. Pick one from a tile grid in the style editor.
- **Chapter-opening art** — one illustration at the head of every chapter, above the
  number or below the title.
- **Large-print editions.** A *Large print* action on any style card derives a new
  style following the RNIB/NAVH rules. **Thirteen standard trim sizes** in the style
  editor, all accepted by KDP and IngramSpark.

### Ebooks

- **Designed covers reach the EPUB** — the cover you built in the Cover Studio is
  now the ebook's cover too.
- **EPUB preflight**: eleven structural checks run against the file that was just
  written, accessibility metadata in the package, and real `epubcheck` when you have
  a copy installed.
- **Device preview**: the built ebook's own pages and stylesheet, reflowed at phone,
  e-reader and tablet widths.

### Print

- **Hardcover case wrap** and **dust jackets** join the paperback print wrap — the
  turn-in and hinges a case needs, or board-sized panels with folded flaps and their
  own copy. Every allowance is editable, and the preview warns when a book falls
  outside a retailer's programme.
- **Press-ready interiors.** One tick sets every black and grey as a *single ink*
  instead of RGB — the difference between crisp body type and the four-ink black
  that comes back mis-registered — declares the trim box, and leaves out links and
  the cover page. The result page then reports how the finished file measures up.

### Fixes

- **Raised-initial chapter openings** drew about a line lower than the space
  reserved for them and overprinted the paragraph beneath. They now measure what
  they draw. This was visible in a shipped style (Romance).
- **Manuscript editor autosave** added a carriage return to every line ending, and
  the damage compounded on each save. Fixed, and an affected project was repaired.
- **Word lists immediately before a table** were emitted after it.

---

## 1.1.0 — 24 July 2026

- **A rich manuscript editor.** A hide-the-markup writing mode beside the Markdown
  one, built without a bundled framework, over a lossless round-trip layer — what
  you type is stored as plain Markdown either way.
- **Poetry collections and anthologies.** Line-preserving `~~~ poem` blocks with
  stanza spacing and a hanging runover indent; a per-piece byline (`# Title |
  Author`) and a Contributors page for collections.
- **Covers that look different, not just recoloured.** Design families — classic
  frame, photographic, typographic, geometric, vintage and more — chosen from a
  gallery of rendered thumbnails, plus background art, vignettes, title panels and
  emblem slots.
- **A pass over first impressions:** a favicon and share cards, a preview of your
  *actual* manuscript on the compose page, section navigation down the long compose
  form, project thumbnails with a filter box, and first-run guidance on the pages a
  new user meets empty.

Earlier releases predate this file; `ROADMAP.md` carries the full record.
