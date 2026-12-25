# Step: `rdflib-convert`

![](https://img.shields.io/badge/status-stable-green)
![](https://img.shields.io/badge/metamodel%20version-%E2%89%A5%201-blue)

Transformation step that converts between RDF formats.

## Input

Gets an RDF file from the previous step of one of the following formats: `rdf` (XML), `nt`, `n3`, `ttl`, `trig`, or `json-ld` (specified using `from` option).

## Output

Results in an RDF document of one of the following formats: `rdf` (XML), `nt`, `n3`, `ttl`, `trig`, or `json-ld` (specified using `from` option).

## Options

* `from` = specification of the input format (`rdf`, `nt`, `n3`, `ttl`, `trig`, `json-ld`)
* `to` = specification of the output format (`rdf`, `nt`, `n3`, `ttl`, `trig`, `json-ld`)

## Notes

* A JSON-LD `@context` has to be embedded in the document. One referenced by a URL or a path is refused, as it would be loaded by the worker.

## Example

```json
{
  "name" : "rdflib-convert",
  "options" : {
    "from" : "ttl",
    "to" : "rdf"
  }
}
```
