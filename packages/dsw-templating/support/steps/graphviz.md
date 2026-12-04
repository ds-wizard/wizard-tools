# Step: `graphviz`

![](https://img.shields.io/badge/status-experimental-orange)
![](https://img.shields.io/badge/metamodel%20version-%E2%89%A5%2019.1-blue)

Renders the Graphviz source of the previous step as a figure, for a format whose result is the
figure itself. For a figure inside a document, use the [`graphviz` filter](../JinjaFilters.md#graphviz)
instead.

## Input

Graphviz source from the previous step, usually a `jinja` step with `content-type` `text/plain`
and `extension` `dot`. It cannot be the first step.

## Output

The figure as SVG (`image/svg+xml`), PNG or PDF.

## Options

* (optional) `engine` = `dot` (default), `neato`, `fdp`, `circo` or `twopi`
* (optional) `format` = `svg` (default), `png` or `pdf`
* (optional) `alt`, `title`, `desc` = accessibility of an SVG (see [Figures](../Figures.md))

## Notes

* Pass every reply through `dot_escape`, inside double quotes.
* Sources that reference files are refused (see [Figures](../Figures.md#graphviz-and-d2)).
* Needs the `dot` binary of [Graphviz](https://graphviz.org).

## Example

```json
[
  {
    "name": "jinja",
    "options": {"template": "src/overview.dot.j2", "content-type": "text/plain", "extension": "dot"}
  },
  {
    "name": "graphviz",
    "options": {"format": "svg", "alt": "Overview of the data management plan"}
  }
]
```
