# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `prefill` of questions and `provenance` of replies in the document context (metamodel 19.1)
- Figures (metamodel 19.1, see `support/Figures.md`): the `graphviz`, `d2` and `chart` filters and
  steps, `dot_escape` and `d2_escape`, and the `svg` global for custom figures; every SVG passes an
  allow-list sanitizer and gets its own `id` prefix, and figures have `alt`, `title` and `desc`
- `charts` extra (matplotlib), part of `all`
- `FigureSettings` (renderer commands and timeouts, `FigureLimits`, fonts) in `RenderSettings`;
  a document fails when it exceeds a limit
- Support for Python 3.15
- `args` of the `pandoc` step accept `--lua-filter` with a file of the template when `PandocSettings`
  has the SHA-256 of its content

### Changed

- `tinycss2` is a dependency
- External tools run through one helper: Pandoc and the figure renderers are stopped with
  everything they started on a timeout, and the figure renderers also when they write more than
  `max_output_bytes`

### Fixed

- Images in HTML are embedded before the `pandoc` step converts it, under the same `security` configuration as in the `weasyprint` step
- `args`, `filters` and `template` of the `pandoc` step accept only what `support/steps/pandoc.md` lists
- `json`, `datetime`, `zoneinfo` and `rdflib` in Jinja offer only what `support/steps/jinja.md` lists, and `assets(...).path` is just a path
- `requests` in Jinja no longer supports `stream`, nor `raw` and `connection` of a response
- Files named in the `excel` and `enrich-docx` steps have to be in the template, and the `tmpdir` workbook option is ignored
- `ProjectFileResolver` gets the name of a project file without folders
- External tools given by a name are searched only in absolute folders of `PATH`
- The `@context` of JSON-LD has to be embedded in the document, in Jinja and in the `rdflib-convert` step
- `repr` of `TemplateSettings` leaves out `secrets`
- Project files are in the template directory only while their document is rendered, in
  `.project-files`, and are not templates that `include` or `import` can load
- Values starting with `=` in the `excel` step are written as text; use the `formula` subtype, or the
  workbook option `strings_to_formulas`, for formulas
- A cell with the `formula` subtype without `result` in the `excel` step has a valid value
- `inputFileDst` of the `archive` step has to be a path within the archive
- An IPv6 address with an IPv4 address in it is allowed only if the IPv4 address is

## [5.1.0]

Released for version consistency with other Wizard tools.

## [5.0.0]

### Added

- `ctx|to_context_obj` serves document context metamodel 19.0 (see `support/DocumentContext.md`, which has a migration table from 18.x)
- `enrich_context_config` no longer adds `appTitleShort` and `illustrationsColor`, which Wizard 5.0 removed from the document context; `ContextDefaults` loses `default_app_title_short` and `default_illustrations_color`
- `extract_replies` version `2` (`{'version': '2'}`): every annotated question is present also
  when unanswered or under an unselected answer, `json.value` is converted only for `true`, `false`
  and plain integers, number questions give numbers, and every object has `_value`; list items
  have their own `_path` and a `_label`
- `extract_replies` logs a warning when two questions write the same key into one object and when
  a list question without a key leaves out annotated item questions
- `extract_replies` is documented in `support/JinjaFilters.md`

### Fixed

- `extract_replies` applies the configuration it is given: the defaults no longer overwrite it,
  and neither the caller's dictionary nor `DEFAULT_CONFIG` is modified
- `include_reply_objects` no longer fails on list and multi-choice questions; the reply is on
  each item and each choice object instead

## [4.35.0]

### Added

- Rendering engine of document templates extracted from `dsw-document-worker`: formats, steps,
  Jinja filters and tests, document context helpers, conversions (Pandoc, WeasyPrint, RDFLib,
  Excel), URL policy, HTTP requests from templates and POT file extraction
- `Template` built from a template directory and its format metadata (`Template.from_directory`
  reads `template.json`), rendered with explicit `RenderSettings`, `RenderContext` and
  `ProjectFileResolver` instead of the worker's configuration and services
- Optional extras `pdf`, `rdf`, `excel`, `docx`, `http` and `all`; a step whose extra is missing
  fails with `MissingExtraError` when it is used
- Pandoc filters shipped as package data (`settings.bundled_pandoc_filters`)
- `enrich_context_config` and `ContextDefaults`: the service information and branding fallbacks the document worker adds to `ctx.config`
- Plugins use the `dsw-templating` pluggy project and the `dsw_templating_plugins` entry point
- The `pandoc-docx-pagebreakpy` Pandoc filter is a command of this package (`docx` extra) instead of a separate addon installed only in the document worker image

[Unreleased]: /../../compare/v5.1.0...main
[4.35.0]: /../../tree/v4.35.0
[5.0.0]: /../../tree/v5.0.0
[5.1.0]: /../../tree/v5.1.0
