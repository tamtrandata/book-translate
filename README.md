# booktrans

Translate PDF books (with a text layer, or English scans on macOS) keeping the page layout, and export a full translation,
a print edition (each original page followed by its translation, no added blank page) or a
landscape side-by-side PDF. Layout core: BabelDOC 0.8.2 (AGPL-3.0) behind `booktrans.engine`, patched on
macOS with Apple Silicon (see "The patched BabelDOC").

## Install and run

Prerequisites:

- [uv](https://docs.astral.sh/uv/), which installs the project's Python (3.12) and its dependencies.
- An API key for DeepSeek or OpenRouter. Not needed if you only use `claude:` models.
- For `claude:` models: the official `claude` program, installed and signed in to your plan.

Install from a clone of the repository:

    git clone https://github.com/tamtrandata/book-translate.git
    cd book-translate
    uv sync

`uv sync` creates `.venv/` in the project. Run `booktrans` through uv, as in `uv run booktrans --help`,
or activate the environment once with `source .venv/bin/activate` and then use `booktrans` directly.

Store an API key (the prompt hides what you type; the key goes to `keys.json` in
`~/Library/Application Support/booktrans` on macOS or `~/.config/booktrans` elsewhere, owner-only).
The `DEEPSEEK_API_KEY` or `OPENROUTER_API_KEY` environment variable, when set, is used instead of the stored key:

    uv run booktrans keys set deepseek
    uv run booktrans keys set openrouter

Start the web app, which opens http://127.0.0.1:8765 in your browser (`--port` changes the port,
`--no-browser` skips opening it):

    uv run booktrans serve

Or translate from the command line. Each command below is run as `uv run booktrans ...`:

    booktrans prepare book.pdf --pair en-vi
    booktrans glossary extract book.pdf --model deepseek:deepseek-flash   # review work/<book>/glossary.json
    booktrans glossary approve book.pdf
    booktrans quote book.pdf --model deepseek:deepseek-flash
    booktrans translate book.pdf --model claude:sonnet --max-usd 3 --formats full,print,side-by-side
    booktrans trial book.pdf --models deepseek:deepseek-flash,claude:sonnet --pages 5-7

`quote` and `translate` take `--ocr` to include the words inside pictures; see "Words inside pictures".

## Web app

    booktrans serve            # opens http://127.0.0.1:8765 in your browser; reachable from this computer only

Open a PDF with selectable text (or an English scanned book, see "Scanned books"), type the source and target languages by Vietnamese name, English name or two-letter
ISO code, choose a full translation or bilingual pages (print edition, or two pages side by side), pick a provider and
model, read the quote against the ceiling for the whole book, and start: "Bắt đầu dịch" runs the whole book right away.
A sample is optional: "Dịch mẫu" translates the first 5 pages (or the whole book when it has fewer pages; you can change
that page count) so you can view, edit and download them before spending on the rest. The sample uses the book's
cache and ceiling, so a full run after it does not pay for those paragraphs again (a sentence split across the sample's last page
may be sent once more). The language catalog holds only Vietnamese,
Latin-script languages, Chinese (Han), Japanese and Korean; anything else is refused before a book is saved or a model
is called. The original pairs Anh → Việt, Trung → Việt and Nhật → Việt stay one-click choices. Any other allowed pair
opens as limited with the general checks; the length-ratio warning runs only for pairs with a stored ratio (such as
Việt → Anh), and a Chinese, Japanese or Korean target opens only after its one-page print check. The command line
`--pair` takes the same names and codes, for example `--pair fr-vi` or `--pair Pháp-Việt`. The page
shows progress with pause ("Tạm dừng") and stop ("Dừng hẳn") buttons, compares 2-4 models on a few pages, edits the names, terms and forms of address
table, and enters API keys (stored outside the project, never shown again) with a Test button per provider.
The review screen puts the original page beside the translated page, marks the paragraphs the checks flagged,
lets you edit one paragraph and rebuilds only that page into the finished PDF and the bilingual file. Books live in
`~/Library/Application Support/booktrans/library` (`BOOKTRANS_HOME` moves it). Several books can be read and translated at
the same time, one job per book; the book list shows what each is doing. BabelDOC needs about 1.5 GB per book, so only a
few books read or build their PDF at once: one with 8 GB of memory, two with 16 GB, three with 24 GB or more. The others
wait their turn ("Chờ lượt dựng PDF"). DeepSeek and OpenRouter keep four requests in flight per book; all books on the
Claude plan share four.
While a book is read or translated, section "4. Dịch" shows a scrolling log ("Nhật ký") of the steps: translation
milestones and flagged paragraphs, each BabelDOC build with a live count of its current sub-step, the line-end checks
and the exported files. The log of the last translation is saved as `work/run-log.txt` in the book's folder, so it is
still shown after the server restarts; the next translation replaces it.
"Tạm dừng" works at every step of a translation: no new paragraph is sent, the paragraphs already sent are waited for,
and a BabelDOC build is frozen where it is (it keeps its memory, about 1.5 GB). "Tiếp tục" goes on with the settings and
glossary the run started with. A paused run is saved as `work/run-state.json` and is still paused after the server
restarts (a build then starts over, at no translation cost). Until it is continued or stopped no other job can run on that
book; other books are not affected. A build frozen by a pause keeps its turn. Reading a book, a trial and a one-page rebuild have the same two
buttons; unlike a translation, one of them paused when the server exits is not kept and has to be started again.
"Dừng hẳn" ends the run: paragraphs already translated stay in the cache and the previous PDFs stay as they were.
On macOS, "Xoá" moves the selected book's whole library folder to Trash after confirmation. Exported PDFs inside
that folder go with it; files saved elsewhere do not. A running or paused book must finish or be stopped first.
Opening the same PDF again creates a fresh book; restore the old folder from Trash first to keep its work and costs.
The app does not empty Trash, and it reports an error rather than permanently deleting when Trash is unavailable.
On other operating systems this action is not yet supported.
The page and its Vietnamese labels are static files in `src/booktrans/web`; the server uses only the standard library.

Models: `deepseek:deepseek-flash`, `deepseek:deepseek-v4-pro` (DeepSeek charges half outside 8-11h and 13-17h Vietnam time on weekdays and all weekend; `--offpeak` waits until the full-price window ends), `openrouter:<id>` (`booktrans models openrouter`), `claude:sonnet` / `claude:opus` through the
signed-in official `claude -p`. Every `ANTHROPIC_*` and `CLAUDE_CODE_USE_*` variable is removed from the environment `claude` is
started with, so those cannot move it off the plan. An `apiKeyHelper` in your own Claude settings still takes priority over the
sign-in; remove it if you want the plan used.

Both DeepSeek models think before answering and DeepSeek bills the thinking as output, so a quote
for them allows for it: up to 4x the plain estimate for `deepseek-flash`, measured on a real page, and
24x for `deepseek-v4-pro`, worked out from short paragraphs only. An OpenRouter model whose entry in
the model list says it thinks by default gets the 4x allowance too, unmeasured for that model. The
quote line says when it holds such an allowance, and every run prints the billed cost next to it.

`--max-usd` is the ceiling for the whole book: money billed by earlier runs of the same work folder counts
toward it, so to continue a stopped run set it above the total printed, not above the extra.

You may sell a translation only of books out of copyright, under a licence that allows it, or whose
translation rights you hold. This tool cannot check that for you.

Hand edits from the review screen are kept in `edits.json` of the work folder and win over the model's text in every later render.
In a Chinese book an edit belongs to the one paragraph it was typed for (page, number and words), so a running title
printed on forty pages is edited one page at a time. In a book of another language an edit is kept by the paragraph's
words and changes every paragraph with those words, because its translations are matched by words too. An edit file
from before this keeps working: its entry for some words is read as one edit for each paragraph with those words, and
the next edit saved writes them out by place.

Tests: `uv run pytest` (fast); `uv run pytest -m e2e` runs BabelDOC on real PDFs (about 1.5 GB RAM per book; one test builds two books at once).

## Words inside pictures

Off unless you turn it on: tick "Dịch cả chữ trong hình (OCR)" in section "1. Kiểu dịch" of a book, or pass `--ocr` to
`quote` and `translate`. It needs macOS, because the reading is done by Apple Vision on your computer; elsewhere the
checkbox is greyed out with the reason. It is offered only when the source is English, Chinese or Japanese and the
target is not Chinese, Japanese or Korean; other pairs show why and refuse `--ocr` before the book is read. With it
off, no picture is read and Apple Vision is not loaded.

Pictures that cover at least 2% of a page are read in the book's source language, and what was read is kept in
`work/ocr.json`. Each picture's labels go to the model in one request, so they are in the quote, count against the
ceiling and are cached like paragraphs. After the page is typeset, each translated label is printed over the original
words. A label that would have to shrink below 70% of its size stays in the source language and is listed under
`figure_text` in `layout-report.json`. The review screen lists a page's labels, and an edited label is printed again
when the page is rebuilt.

Words drawn as vector graphics are not read, and OCR can misread a label.

## Scanned books

A PDF whose pages are only pictures can be translated when the source language is English, on macOS. It is labelled
"sách scan", and the words on its pages are read with Apple Vision before anything else, on this computer and at no
cost. The words go as invisible text onto a copy, `work/readable.pdf`, which the layout engine reads; your PDF is not
changed. Each page's words are saved in `work/scan.json` as they are read, so a paused or stopped run goes on from
there. The translation covers the original words with a box, which shows on a page with a grey or uneven background.
A misread word is translated as misread. Handwriting and curved photos of pages are not supported. A book is treated
as a scan when its pages hold almost no text: a few picture pages inside a book with selectable text are not read.

## The patched BabelDOC

Released BabelDOC 0.8.2 prints Vietnamese in Noto Serif, about a fifth wider than usual book faces, and shrinks a
paragraph to 70% before it makes the box any larger, so body text comes out in many sizes. `vendor/babeldoc/booktrans.patch`
accepts fonts BabelDOC does not ship, widens a box to the column edge before shrinking (and no longer grows boxes
downwards), lets a paragraph whose source shows one line (a footer, a short fragment) also grow to the left, as far as
its text needs, and sets each paragraph's line pitch from the same paragraph in the source page (falling back to 1.2 for Latin
and 1.5 for CJK when the source paragraph has fewer than two lines). When a paragraph with several source lines does not fit
at full size, the patch moves its lines closer together before it shrinks the text, from the source's pitch down to the usual
one for the size, taking the widest spacing that lets the text fit. Without that, a paragraph that the source spread over a
small box (three lines 18 pt apart in a box 55 pt high) was held to those three lines and printed at 6 pt. It also supplies
source positions to booktrans so Chinese fragments can be matched safely when rendering.

The layout model sometimes ends a region in the middle of a printed line, and BabelDOC then makes the rest of that line a
paragraph of its own, with a box lying over the line above. The patch rejoins such a rest with the paragraph it continues
when it starts on that paragraph's last printed line, no more than one line height after the last character there (a
slight overlap is allowed, as two fonts meet), and its box lies mostly inside the other box (a left and a right footer on
one line only touch, so they stay apart). The end of the line is read from its characters, because which printed lines
BabelDOC puts in one line varies with the other pages read in the same run. Without that, the first box was cut at the
overlap and the whole translation was squeezed into the height of one line (12 pt text printed at 4.8 pt). Paragraph
numbers change where this joins, so a Chinese book read by an earlier build shows as not read and is read again. A
joined paragraph and the three after it (each request carries the three paragraphs before it) are asked again; every other
translation already paid for stays in the cache. A hand edit is carried to the paragraph that sits where it was typed:
it follows the new numbers, and an edit of a joined line's longer piece becomes the edit of the joined paragraph (the run
log says how many of these now cover more words than the edit was made for, and how many edits found no paragraph at their
place and stay unused in `edits.json`). The edit of a small piece joined to a larger one is not carried, as it would
replace the whole joined paragraph. A book in another language keeps its stored read, as its translations are matched
by text.

The released typesetter also cuts a word in two at the end of a line when a wide letter follows a narrow one. It asks
whether the rest of the word still fits once for every letter of the word and counts the letter it stands on twice, so the
answer changes along the word: "tục" at a line end passed at "t", failed at the wider "ụ" and printed as "t" and "ục" with
room to spare. Accents play no part (the line-break pattern treats every Vietnamese letter as part of a word); any word
whose letters differ in width can be cut. The patch asks once, where a word starts, counts its width once and does not
ask again inside the word, so a word is printed whole or moved whole to the next line. A word wider than a whole line is
not helped by this and is handled as before.

booktrans prints Vietnamese serif text in Crimson Pro (OFL, in
`src/booktrans/fonts/crimson-pro`).

The patched build is committed as a wheel in `vendor/babeldoc` and pinned by hash in `uv.lock`, so `uv sync` needs no Rust.
It exists for macOS 11+ on Apple Silicon only; on other machines `uv sync` installs BabelDOC 0.8.2 from PyPI and pages are
typeset as before, in Noto Serif. Chinese-source books require the patched wheel and are refused without it rather than
being rendered with uncertain positions. To change the patch, edit `booktrans.patch`, raise the `+booktrans.N` version in it, run
`vendor/babeldoc/build.sh` (needs Rust), point `[tool.uv.sources]` at the new wheel and run `uv lock`.

## Text that does not fit

BabelDOC chooses type sizes in its compiled typesetter. The patched one first widens a paragraph's box to the
right edge of the text column (it stops short of a picture beside the box), then (for a paragraph whose source shows
several lines) tries its lines closer together, and only then shrinks the text, and never grows a box downwards. A footer or a short
fragment, whose source shows one line, may also grow to the left up to its nearest neighbour or the column edge,
and a symbol lying inside its box does not stop it growing to the right. A Vietnamese footer can run two to three
times longer than the Chinese one; with a box as wide as the source it was printed at 3 to 5 pt. The patch sets no
floor under the size, because text that fits at no size is printed in the source language, so it gives the footer room
instead. Every paragraph is also held to the common size of the book, so room gives a footer the size of the body
text, not more. BabelDOC takes that size from how many characters the book sets at each size step (a step is 0.05 of the
source size above 0.6, 0.1 below it) and picked the one step with the most, so when two steps held nearly the same number, a few characters added
to a few paragraphs moved every page by a whole step (body text from 8.4 to 7.2 pt, footers from 7.0 to 6.0 pt). The patch
weighs each step by (its characters / the most characters) to the 16th power and takes the weighted mean, rounded to
0.005: a book with one clear size keeps it, and a book with two near-equal sizes is held between them, moving by a few
hundredths of a step for a few characters more.

A footer may also hold a symbol from a dingbat font, such as the pencil of a Wingdings glyph in front of a title. The
layout model draws it as a region of its own that is no text, so BabelDOC does not send it to the translator and
prints it again where it was, and the longer translation runs through it. The symbol has no words to translate, so it
is the part given up: after the render booktrans takes out each glyph of a font whose name holds Wingdings, Webdings
or Dingbats that the middle of a printed letter now lies in, unless the source page had a letter over it too. A symbol
that nothing prints over stays.
booktrans then measures the result: `layout-report.json` in the work folder lists every block set
more than 15% smaller than the original, text over text, text cut off, source-language lines left,
and lone letters erased because they look like a drop cap elsewhere. Review that list; nothing is
cut from the meaning.

The layout model also cuts the first few characters of a paragraph's first printed line (the 林海 of 林海音原名…) into
a small box of its own, while the paragraph's box still spans the whole line. Translated apart, the fragment was either
left in Chinese (a short one is never sent to the model) or printed as a name over the paragraph's first line.
booktrans therefore reads a short Chinese box that lies at the very start of another box on the same page (its left
edge within a few points of the other's, its top within a few points of the other's, and no wider than a third of it)
as the start of that paragraph. The model receives both as one paragraph, the paragraph carries the fragment's words,
and the fragment is printed as nothing, the way a drop cap is. Numbers and glossary names in the fragment are checked
against the joined translation. A paragraph that gains a fragment and the three after it are asked again; every other
translation stays in the cache.
The review screen lists no row for such a fragment, since it prints nothing and has no translation to read; the paragraph it
starts keeps its row. A fragment that already has a hand edit stays listed, because that edit would still print.

It can likewise cut a heading's number from its title (the 一、 of 一、必讀理由) into a box beside it, ending a few points
before the title's box on the same line. The number is too short to send to the model, so it stayed in Chinese next to the
translated title. A box holding only a Chinese section number (up to three of 一二三四五六七八九十 followed by 、, as in
十二、) that ends within 12 pt of another box's left edge, on the same line, is now treated as the start of that box's
paragraph, as above: the model translates the number with the title ("I. Lý do nhất định phải đọc") and the number's own
box is printed as nothing. A book translated earlier asks for that heading again the next time it is translated; every
other paragraph stays in the cache.

A printed line can also be cut into several boxes, and the reader may match none of the glyphs to a box: the layout model
draws it a few points off the glyphs (the box of 智 in 人類的智慧 lies 2 pt below them) or ends it exactly on the edge of its
last glyph (the box of 在「快樂」). Such a box could not join the boxes beside it, so it stood alone; spaced as the reader
spaces Chinese characters ("在 「 快 樂 」"), it also passed for a few lone letters, and it was printed in Chinese. Now two
neighbouring boxes of which at least one has no glyphs of its own join when the second starts between 3 pt before and
8 pt after the first one's right edge and at least 45% of its height lies in the band the unit's boxes cover on the page.
The usual joining checks still apply, except that a closing 」 or 』 does not end the sentence for such a join, as a
quoted word ends before the line does. The model then translates the whole line, and the answer is cut in the order of
the boxes. Spaced Chinese characters are no longer counted as lone letters, so a box that cannot join is sent to the
model; a single Chinese character on its own is still not. A book translated earlier asks again for the units that
changed; every other paragraph stays in the cache.

Released BabelDOC splits Vietnamese words across line ends without a hyphen; the patched build keeps them
whole (see above), but pages typeset by the released one, and the rare word wider than a line, still need this. After
rendering, booktrans compares the printed lines with the translations to find cut words and two words printed as one. One
translated paragraph can print as several text blocks, because BabelDOC keeps as much of the source's
line pitch as the text allows, so a line is compared with the next block's first line when that block
carries on from it (below it, starting left of where the line ends). A line that ends after a full-width
closing mark or stop (】 」 ） 。 ，) is never a cut, even though the translation runs the next word on after
the mark ("dung】Đây"); a line that ends on an opening mark (【) still is. For each cut word it widens the
gap before the word in a copy of the translations and renders again, at most twice, with no new
translation request (BabelDOC drops a forced line break and glues the words,
so none is used). A gap goes in only where the printed words around the cut match exactly one place
in the translations; a full stop or closing mark that starts a line gets none. A gap that did not
cure its cut is taken out again on the next render. A gap can still print as a hole inside a line:
when it was placed on the last render and did not cure its cut, or when its word is no longer cut
but the line reflowed around it. A re-render is kept only if it has fewer defects, or as many with
fewer gaps, and no more glued words. The `broken_words`, `glued_words` and `wide_gaps` (holes of
two or more spaces inside a line) of the final render are in `layout-report.json` and counted in the
`layout:` line.

## Contents pages

BabelDOC takes a contents page whose dot leaders are spaced (". . . .") for one justified paragraph, and prints
the whole list as one block. booktrans therefore keeps these rows away from it. A page with at least three rows
of the form *title, dot leader, page number* is a contents page: its rows are removed from the copy BabelDOC
reads, each title is translated as a paragraph of its own (so the glossary, the cache and hand edits work as
everywhere else), and after the render each row is printed where it stood, with the leader and the page number in
their columns. A title too long for its row is set smaller. A link on a row is put back. A link to another page
of the book is put back only when the whole book is rendered. A book with a contents page read by an earlier version
shows as not read and is read again.

Not covered: entries without a dot leader, a title that wraps onto a second line, contents set in two columns,
rotated pages, Chinese source books and Chinese, Japanese or Korean output. These are typeset by BabelDOC as before.

## Formulas

Some PDFs (O'Reilly books, for example) draw the brackets and bars of a formula such as p(A|B) as
vector strokes, not as letters, so a text reader sees only "p A B". booktrans reads those strokes
inside each paragraph and puts them back into the text the model receives, and the model is told to
copy each formula exactly as printed. The check `formulas` in `flags.json` flags a translation that
lost or changed one (it asks once more before flagging). When a paragraph is translated, the strokes
inside it are erased from a copy of the PDF given to BabelDOC, so they do not print over the new
text; a formula on a line of its own keeps its strokes and is returned unchanged without a model
request (table cells with words are translated as before). A code block is sent as any paragraph is.
A sentence cut in two by a standalone formula or code block is sent with a `{cutN}` marker at that
spot and the translation is cut exactly there. When BabelDOC hides part of a formula in a
placeholder (a subscript, an equals sign), the bracket cannot go back in its place: that paragraph
gets a `formulas` warning naming its formulas, to check by hand. `strokes_over_text` in
`layout-report.json` counts strokes left over printed text.
