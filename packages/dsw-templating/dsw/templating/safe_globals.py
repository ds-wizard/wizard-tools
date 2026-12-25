"""What Jinja templates get of Python modules.

Never a module itself: through its imports a template reaches `sys.modules`,
and from there anything the process may do.
"""
from __future__ import annotations

import datetime
import json
import types
import zoneinfo

from .exceptions import MissingModule, optional


JSON = types.SimpleNamespace(dumps=json.dumps, loads=json.loads)
DATETIME = types.SimpleNamespace(**{name: getattr(datetime, name) for name in datetime.__all__})
ZONEINFO = types.SimpleNamespace(
    ZoneInfo=zoneinfo.ZoneInfo,
    available_timezones=zoneinfo.available_timezones,
)


def check_jsonld(data: str):
    """Refuse JSON-LD with a context by reference: RDFLib would open that file or URL."""
    try:
        stack = [json.loads(data)]
    except ValueError:
        return  # not JSON, so not JSON-LD either
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            contexts = node.get('@context')
            contexts = contexts if isinstance(contexts, list) else [contexts]
            if '@import' in node or any(isinstance(context, str) for context in contexts):
                raise ValueError('JSON-LD contexts have to be embedded, not referenced by URL')
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def rdflib_global() -> types.SimpleNamespace | MissingModule:
    rdflib = optional('rdflib', 'rdf')
    if isinstance(rdflib, MissingModule):
        return rdflib
    from .safe_rdflib import safe_rdflib
    return safe_rdflib()
