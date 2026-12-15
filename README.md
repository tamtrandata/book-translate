# booktrans

Translate PDF books (with a text layer) keeping the page layout, and export a full translation,
a print edition (blank first page, original on even/left pages, translation on the right) or a
landscape side-by-side PDF. Layout core: BabelDOC 0.8.2 (AGPL-3.0) behind `booktrans.engine`.

    uv sync
    booktrans keys set deepseek            # key is stored outside the project, owner-only
    booktrans prepare book.pdf --pair en-vi
    booktrans glossary extract book.pdf --model deepseek:deepseek-flash   # review work/<book>/glossary.json
    booktrans glossary approve book.pdf
    booktrans quote book.pdf --model deepseek:deepseek-flash
    booktrans translate book.pdf --model claude:sonnet --max-usd 3 --formats full,print,side-by-side
    booktrans trial book.pdf --models deepseek:deepseek-flash,claude:sonnet --pages 5-7

Models: `deepseek:deepseek-flash`, `deepseek:deepseek-v4-pro` (DeepSeek charges half outside 8-11h and 13-17h Vietnam time on weekdays and all weekend; `--offpeak` waits until the full-price window ends), `openrouter:<id>` (`booktrans models openrouter`), `claude:sonnet` / `claude:opus` through the
signed-in official `claude -p`. Every `ANTHROPIC_*` and `CLAUDE_CODE_USE_*` variable is removed from the environment `claude` is
started with, so those cannot move it off the plan. An `apiKeyHelper` in your own Claude settings still takes priority over the
sign-in; remove it if you want the plan used.

`--max-usd` is the ceiling for the whole book: money billed by earlier runs of the same work folder counts
toward it, so to continue a stopped run set it above the total printed, not above the extra.

You may sell a translation only of books out of copyright, under a licence that allows it, or whose
translation rights you hold. This tool cannot check that for you.

Tests: `uv run pytest` (fast); `uv run pytest -m e2e` runs BabelDOC on a real PDF (about 1.5 GB RAM).

## Text that does not fit

BabelDOC chooses type sizes in its compiled typesetter, so booktrans cannot cap shrinking at 15%.
It measures after rendering instead: `layout-report.json` in the work folder lists every block set
more than 15% smaller than the original, text over text, text cut off, source-language lines left,
and lone letters erased because they look like a drop cap elsewhere. Review that list; nothing is
cut from the meaning.

BabelDOC also splits Vietnamese words across line ends without a hyphen. After rendering, booktrans
finds those lines, puts a forced line break before each cut word in a copy of the translations and
renders again, at most twice, with no new translation request. `broken_words` in `layout-report.json`
lists what is still cut; a fragment that ends in a vowel is not detected.
