from __future__ import annotations

import types
import typing

import jinja2.sandbox


#: RDFLib methods that may open files or URLs
_RDFLIB_IO = frozenset({'load', 'open', 'parse', 'query', 'serialize', 'update'})

_BYTE_SIZES = ['B', 'kB', 'MB', 'GB', 'TB', 'PB', 'EB', 'ZB']


def _round_size(num: float) -> str:
    return str(round(num * 100) / 100)


def byte_size_format(num: float):
    for unit in _BYTE_SIZES:
        if abs(num) < 1000.0:
            return f'{_round_size(num)} {unit}'
        num /= 1000.0
    return f'{_round_size(num)} YB'


class JinjaEnvironment(jinja2.sandbox.SandboxedEnvironment):

    def is_safe_attribute(self, obj: typing.Any, attr: str, value: typing.Any) -> bool:
        if attr in ['os', 'subprocess', 'eval', 'exec', 'popen', 'system']:
            return False
        # its imports lead to `sys.modules`
        if isinstance(obj, types.ModuleType) or isinstance(value, types.ModuleType):
            return False
        # the graphs in `safe_rdflib` have their own, checked ones
        owner = obj if isinstance(obj, type) else type(obj)
        if attr in _RDFLIB_IO and callable(value) and owner.__module__.startswith('rdflib.'):
            return False
        if attr == '__setitem__' and isinstance(obj, dict):
            return True
        return super().is_safe_attribute(obj, attr, value)
