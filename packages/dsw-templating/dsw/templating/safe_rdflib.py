"""RDFLib for templates: graphs in memory that neither open files nor fetch URLs."""
from __future__ import annotations

import functools
import json
import types
import typing
from collections.abc import Iterable

from . import consts
from .safe_globals import check_jsonld


#: parts of a SPARQL query that fetch a URL or open a file
_SPARQL_LOADING = frozenset({'ServiceGraphPattern', 'DatasetClause'})


def _loads_data(node: typing.Any) -> bool:
    if getattr(node, 'name', None) in _SPARQL_LOADING or getattr(node, 'datasetClause', None):
        return True
    if isinstance(node, dict):
        return any(_loads_data(value) for value in node.values())
    return (isinstance(node, Iterable) and not isinstance(node, (str, bytes))
            and any(_loads_data(value) for value in node))


#: any, as the class it is mixed into is not known here
_Base = typing.cast('typing.Any', object)


class _SafeGraphMixin(_Base):
    """Goes before a graph class of RDFLib."""

    def __init__(self, *, store='default', **kwargs):
        # an instance is the store of another graph
        if isinstance(store, str) and store not in ('default', 'Memory'):
            raise ValueError(f'RDF store "{store}" is not allowed in templates')
        super().__init__(store=store, **kwargs)

    def parse(self, *, data, format=None, publicID=None):  # noqa: A002, N803
        if isinstance(data, bytes):
            data = data.decode(consts.DEFAULT_ENCODING)
        check_jsonld(data)
        return super().parse(data=data, format=format, publicID=publicID)

    def serialize(self, *, format='turtle', base=None, encoding=None, **kwargs):  # noqa: A002
        if 'destination' in kwargs:
            raise ValueError('Writing RDF to a file is not allowed in templates')
        check_jsonld(json.dumps({'@context': kwargs.get('context')}))
        return super().serialize(format=format, base=base, encoding=encoding, **kwargs)

    def query(self, query, *, initNs=None, initBindings=None):  # noqa: N803
        from rdflib.plugins.sparql import prepareQuery

        # parsed, as keywords in the text may be escaped
        prepared = prepareQuery(query, initNs=initNs or dict(self.namespaces()))
        if _loads_data(prepared.algebra):
            raise ValueError('SPARQL queries with SERVICE or FROM are not allowed in templates')
        result = super().query(prepared, initBindings=initBindings)
        if result.graph is not None:
            result.graph = _safe_view(result.graph)
        return result

    def _refuse(self, *_args, **_kwargs):
        raise ValueError('This RDF graph operation is not allowed in templates')

    update = open = _refuse


def _safe_view(graph):
    """The same graph, with only what a template may do with it."""
    return safe_rdflib().Graph(store=graph.store, identifier=graph.identifier,
                               namespace_manager=graph.namespace_manager, base=graph.base)


@functools.cache
def safe_rdflib() -> types.SimpleNamespace:
    """The `rdflib` global, built on first use as RDFLib is an optional dependency."""
    import rdflib
    from rdflib.namespace import DefinedNamespace

    class SafeGraph(_SafeGraphMixin, rdflib.Graph):  # ty: ignore[incompatible-method-override]
        pass

    class SafeDataset(_SafeGraphMixin, rdflib.Dataset):  # ty: ignore[incompatible-method-override]

        def graph(self, *args, **kwargs):
            return _safe_view(super().graph(*args, **kwargs))

    names = {name: getattr(rdflib, name)
             for name in ('BNode', 'Literal', 'Namespace', 'URIRef', 'Variable')}
    names |= {name: value for name, value in vars(rdflib).items()
              if isinstance(value, type) and issubclass(value, DefinedNamespace)}
    return types.SimpleNamespace(
        Graph=SafeGraph,
        Dataset=SafeDataset,
        ConjunctiveGraph=functools.partial(SafeDataset, default_union=True),
        namespace=types.SimpleNamespace(**names),
        **names,
    )
