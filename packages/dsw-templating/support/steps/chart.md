# Step: `chart`

![](https://img.shields.io/badge/status-experimental-orange)
![](https://img.shields.io/badge/metamodel%20version-%E2%89%A5%2019.1-blue)

Renders the chart spec of the previous step as a figure, for a format whose result is the chart
itself. For a chart inside a document, use the [`chart` filter](../JinjaFilters.md#chart) instead.

## Input

A chart spec as JSON from the previous step, usually a `jinja` step with `content-type`
`application/json` and `extension` `json` that builds the spec as a dict and prints it with
`{{ spec|tojson }}`. It cannot be the first step. The spec is described in
[Figures](../Figures.md#charts).

## Output

The chart as SVG (`image/svg+xml`), PNG or PDF.

## Options

* (optional) `format` = `svg` (default), `png` or `pdf`
* (optional) `alt`, `title`, `desc` = accessibility of an SVG (see [Figures](../Figures.md))

## Notes

* Needs `dsw-templating[charts]` (matplotlib).

## Example

```json
[
  {
    "name": "jinja",
    "options": {"template": "src/sizes.json.j2", "content-type": "application/json", "extension": "json"}
  },
  {
    "name": "chart",
    "options": {"format": "pdf"}
  }
]
```
