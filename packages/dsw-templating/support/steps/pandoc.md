# Step: `pandoc`

![](https://img.shields.io/badge/status-stable-green)
![](https://img.shields.io/badge/metamodel%20version-%E2%89%A5%201-blue)

Transformation step that converts Pandoc-compatible document formats.

## Input

Gets a file from the previous step (otherwise it fails), format needs to be specified using `from` option.

## Output

Results in a document in desired format specified using `to` option.

## Options

* `from` = specification of the input format (passed to Pandoc via `--from`, see [docs](https://pandoc.org/MANUAL.html#general-options))
* `to` = specification of the output format (passed to Pandoc via `--to`, see [docs](https://pandoc.org/MANUAL.html#general-options))
* (optional) `args` = additional command line options of [pandoc](https://pandoc.org/MANUAL.html), only those listed in Notes
* (optional, experimental) `filters` = additional [Pandoc filters](https://pandoc.org/MANUAL.html#general-options) to be used, comma separated; the filters shipped with `dsw-templating` (`docx-landscape.lua`, `docx-pagebreak.lua`, `docx-toc.lua`) are always available, others need to be located in a directory configured by the runner (the Document Worker uses `/pandoc/filters`, or other set by `PANDOC_FILTERS` environment variable)
* (optional, experimental) `template` = [Pandoc template](https://pandoc.org/MANUAL.html#general-options) to be used, need to be located under `/pandoc/templates` directory (or other set by `PANDOC_TEMPLATES` environment variable)

## Notes

* Pandoc always runs with [`--sandbox`](https://pandoc.org/MANUAL.html#option--sandbox), so it opens no files or URLs named by the document (e.g. an image in a reply).
* With `from` set to `html` and `to` to `docx`, `odt`, `epub` or `rtf`, images of the template and from the web are embedded in the document before the conversion under the same rules as in the `weasyprint` step (the `security` configuration). An image that is refused or not available is replaced by its alternative text. Images from the web need `dsw-templating[pdf]`.
* Allowed in `args`, in their full form: `--ascii`, `--columns`, `--dpi`, `--eol`, `--epub-chapter-level`, `--html-q-tags`, `--id-prefix`, `--incremental` (`-i`), `--list-tables`, `--markdown-headings`, `--metadata` (`-M`), `--number-offset`, `--number-sections` (`-N`), `--preserve-tabs` (`-p`), `--reference-links`, `--reference-location`, `--section-divs`, `--shift-heading-level-by`, `--slide-level`, `--split-level`, `--standalone` (`-s`), `--strip-comments`, `--tab-stop`, `--table-of-contents` (`--toc`), `--toc-depth`, `--top-level-division`, `--variable` (`-V`), `--wrap`, `--reference-doc` with a file of the template, `--lua-filter` with an approved file of the template (see below), and `--filter=pandoc-docx-pagebreakpy`. The document fails with any other.
* A Lua filter of the template (`--lua-filter=src/filter.lua` in `args`) runs only when the runner has approved its content by the SHA-256 of the file (the Document Worker in `security.allowedLuaFilters`); after any change it has to be approved again. It has to be a single file that loads no other. The filters shipped with `dsw-templating` and those of the runner need no approval and belong to `filters`.
* Pandoc filter `pandoc-docx-pagebreakpy` is installed as a command with `dsw-templating[docx]` (see [docx_pagebreak](../../dsw/templating/docx_pagebreak.py)).
* Pandoc filter `pandoc-docx-pagebreakpy` will be removed with the next template metamodel version, use `docx-pagebreak.lua` for the `filters` option instead.

## Example

```json
{
  "name" : "pandoc",
  "options" : {
    "from" : "html",
    "to" : "docx",
    "args": "--filter=pandoc-docx-pagebreakpy --reference-doc=src/reference.docx",
    "filters": "docx-pagebreak.lua, docx-toc.lua"
  }
}
```
