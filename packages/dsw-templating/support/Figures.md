# Figures

![](https://img.shields.io/badge/metamodel%20version-%E2%89%A5%2019.1-blue)

A template can turn project data into a figure in four ways:

| Figure | For | Rendered by |
|---|---|---|
| [`graphviz`](#graphviz-and-d2) | graphs | Graphviz (`dot`) |
| [`d2`](#graphviz-and-d2) | diagrams, also UML-like | d2 |
| [`chart`](#charts) | charts from a small JSON spec | matplotlib (`dsw-templating[charts]`) |
| [`svg`](#the-svg-helper) | custom infographics with exact placement | the template itself |

`graphviz`, `d2` and `chart` are [filters](./JinjaFilters.md#figures) for a figure inside a document,
and also [steps](./steps/graphviz.md) for a format whose result is the figure itself. `svg` is a
global of the `jinja` step. A template using any of them declares metamodel 19.1.

## Printing a figure

Every filter and the `svg` canvas give a *figure*:

* printed directly (`{{ ... }}`), it is inline `<svg>` markup; with `format="png"`, it is an
  `<img>` with a `data:` URL (for a canvas, `{{ c.png(scale=2) }}`);
* `.svg`, `.data`, `.data_url` and `.content_type` give it for other places, such as `enrich-docx`.

| Figure | HTML | PDF (`weasyprint`) | Word (`pandoc` to `docx`) | Standalone file (step) |
|---|---|---|---|---|
| `graphviz` | SVG or PNG | SVG or PNG | PNG | SVG, PNG, PDF |
| `d2` | SVG or PNG | SVG or PNG | PNG | SVG, PNG |
| `chart` | SVG or PNG | SVG or PNG | PNG | SVG, PNG, PDF |
| `svg` helper | SVG or PNG | SVG or PNG | PNG | SVG (`jinja` step) |

Use PNG in Word documents: their HTML goes through Pandoc.

A figure that does not render (a syntax error, an invalid chart spec, a limit) fails the document
with a message naming the filter, for example
`graphviz: Failed to execute (exit code: 1): Error: <stdin>: syntax error in line 1 near '}'`.

**Accessibility.** Every filter and `svg.canvas` take `alt` (a short text alternative), `title` and
`desc`. In SVG they become `role="img"`, `aria-label`, `<title>` and `<desc>`; in PNG, the `alt` of
the `<img>`. Put a table or a text summary of the same data next to a chart the reader needs.

## Graphviz and d2

Write the source in Jinja and pipe it through the filter. **Pass every reply through `dot_escape`
or `d2_escape`, inside double quotes**, so it stays literal text and cannot change the graph:

```jinja
{% set src %}
digraph dmp {
  {% for ds in datasets %}"{{ ds.title|dot_escape }}" -> "{{ ds.repository|dot_escape }}";{% endfor %}
}
{% endset %}
<figure>{{ src|graphviz(alt="Datasets and their repositories") }}</figure>
```

* `graphviz`: `engine` (`dot`, `neato`, `fdp`, `circo` or `twopi`; `dot` by default).
* `d2`: `layout` (for example `dagre` or `elk`) and `theme` (a theme ID or name).

Sources may not read files or fetch anything. These are refused before the tool runs:

* Graphviz: the attributes `_background`, `image`, `shapefile`, `imagepath`, `fontpath`,
  `fontnames` and `stylesheet`, a `fontname` that is a path, and `<IMG>` in HTML-like labels;
* d2: imports (`@file`, `...@file`), icons (`icon:`) and images (`shape: image`).

d2 also runs with local files disallowed and without bundling images.

## Charts

Build the spec as a dict, so replies stay values, and pipe it through `chart`. A JSON string works
too.

```jinja
{% set spec = {
  "type": "bar",
  "title": "Expected dataset sizes",
  "labels": datasets|map(attribute="title")|list,
  "series": [{"name": "Size (GB)", "values": datasets|map(attribute="sizeGb")|list}],
  "yLabel": "GB"
} %}
<figure>{{ spec|chart(alt="Expected dataset sizes") }}</figure>
```

| `type` | Data | Notes |
|---|---|---|
| `bar`, `barh` | `labels` and `series` | several series are grouped bars |
| `stacked-bar` | `labels` and `series` | series stacked on each label |
| `line`, `scatter` | `labels` and `series` | `labels` may be numbers or `YYYY-MM-DD` dates (a date axis) |
| `pie`, `donut` | `labels` and one series | `donut` takes `centerText`, for example the total |
| `timeline` | `tasks`, optional `milestones` | bars on a date axis, for data management phases |

* A series is `{"name": ..., "values": [...]}`.
* A timeline task is `{"label", "start", "end", "group"}` with `YYYY-MM-DD` dates, the end date
  included; `group` sets the colour and the legend. A milestone is `{"label", "date"}`.
* Optional for every type: `title`, `xLabel`, `yLabel`, `legend` (`true` or `false`), `size`
  (`{"width", "height", "unit"}` with `px` (default), `in`, `cm`, `mm` or `pt`), `colors` (a list),
  `valueLabels` (`true`, `false`, or `"percent"` for `pie`, `donut` and `stacked-bar`),
  `referenceLines` (`[{"axis": "y", "value": 500, "label": "Storage quota"}]`, a date on a
  `timeline`) and `emptyText`.
* The legend of bar charts is below the plot and that of `pie` and `donut` on its right, so it covers
  no data; a long one leaves less room for the plot.
* Labels, series names and task labels longer than 40 characters end with an ellipsis, so the
  plot keeps its room; give the full text in the document.

**Invalid spec or missing data.** Project data is often incomplete, and a chart does not hide it:

| Case | Examples | Result |
|---|---|---|
| Invalid spec | an unknown key, a value of the wrong type, `labels` and `values` of different lengths, `NaN` or `Infinity`, a negative `pie` or `donut` value, an invalid date, a task ending before its start | the document fails with a message naming the key, series, index or task |
| Missing value | `null` (or an undefined attribute) in `values`, a task without `start` or `end` | a gap: no bar, a break in the line, the task left out and listed in a note under the chart. **Never 0.** |
| No data | empty `labels` or `tasks`, every value `null`, a `pie` or `donut` summing to 0 | an empty figure showing `emptyText` (`No data` by default) |

A number given as text (`"12"`) is a value of the wrong type. Convert values that come from replies
stored as text, with `none` for what is not a number, such as an unanswered question:

```jinja
{% set sizes = ["12", "", "3.5"] %}
{% set spec = {"type": "bar", "labels": ["A", "B", "C"],
               "series": [{"name": "Size (GB)", "values": sizes|map("float", none)|list}]} %}
```

Do not use `reply_int_value` or `reply_float_value` for a question that may be unanswered: they give
0, not a gap.

To fail on missing data instead, check it in Jinja before calling `chart`.

## The `svg` helper

When no tool can lay out what you need, draw it:

```jinja
{% set c = svg.canvas(width=600, height=30 * datasets|length, alt="Dataset sizes") %}
{% set x = svg.scale(domain=[0, 100], range=[150, 590]) %}
{% for ds in datasets %}
  {% set y = 30 * loop.index0 %}
  {% do c.text(ds.title, x=0, y=y + 16, max_width=145, size=12) %}
  {% do c.rect(x=x(0), y=y + 4, width=x(ds.sizeGb) - x(0), height=20, fill='#1f77b4', rx=3) %}
{% endfor %}
<figure>{{ c }}</figure>
```

* `svg.canvas(width, height, background=None, alt=None, title=None, desc=None)`.
* Shapes: `rect(x, y, width, height, rx, ry)`, `circle(cx, cy, r)`, `ellipse(cx, cy, rx, ry)`,
  `line(x1, y1, x2, y2, arrow_start=False, arrow_end=False)`, `polyline(points)`,
  `polygon(points)` (points as `[[x, y], ...]`) and `path(d)`. Each takes `fill`, `stroke`,
  `stroke_width`, `stroke_dasharray`, `stroke_linecap`, `stroke_linejoin`, `opacity`,
  `fill_opacity` and `stroke_opacity`; any other attribute is an error.
* `text(content, x, y, size=12, weight="normal", anchor="start", color="#000000", max_width=None,
  max_lines=None)`: `weight` is `normal` or `bold`, `anchor` is `start`, `middle` or `end`. With
  `max_width` the text wraps using the metrics of the bundled Noto Sans fonts (an estimate where
  they are missing, as in the TDK without `--font-dir`); past `max_lines` it ends with an ellipsis.
* `group(translate=[x, y], rotate=None, scale=None)` gives a sub-drawing with the same methods.
* `image(source, x, y, width, height)` takes a PNG, JPEG or GIF from `assets(...)` only.
* `svg.scale(domain, range)` maps a number linearly, `x(42)`. `svg.band(labels, range,
  padding=0.1)` maps a label to the start of its band, `b("A")`, with `b.bandwidth`.

All text and attribute values are escaped, so replies can be passed in directly.

Figures draw text, not HTML: a value that is already markup, such as the output of a macro, is
taken as the text it shows (`&amp;` becomes `&`), in `chart` specs, the `svg` helper,
`dot_escape` and `d2_escape`.

## Limits

The worker limits figures, so one document cannot exhaust it (`figures.limits` in its
configuration, the defaults below). Exceeding a limit fails the document with a message naming it.

| Limit | Default |
|---|---|
| `maxFigures`, `maxRenderSeconds` | 200 figures and 120 s per document |
| `maxSourceBytes` | 1 MiB of Graphviz or d2 source |
| `maxOutputBytes` | 20 MiB of output of a tool, and of the SVG of a figure |
| `maxChartSpecBytes`, `maxChartLabels`, `maxChartSeries`, `maxChartPoints` | 1 MiB, 1000, 50, 20,000 |
| `maxSizePx` | 5000 px wide or high, for a chart or a canvas |
| `maxElements`, `maxPathLength`, `maxTextLength` | 100,000 elements per canvas, 100,000 characters of path data, 10,000 of text |

Every tool (`dot`, `d2`, `rsvg-convert`) also has a timeout, 30 s by default
(`externals.graphviz.timeout`, `externals.d2.timeout`, `externals.rsvg.timeout`).
