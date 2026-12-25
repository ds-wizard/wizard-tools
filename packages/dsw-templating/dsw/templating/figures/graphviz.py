"""Graphviz figures, rendered by the ``dot`` binary."""
from __future__ import annotations

import re

import markupsafe

from .base import FigureError, plain_text


ENGINES = ('dot', 'neato', 'fdp', 'circo', 'twopi')
FORMATS = ('svg', 'png', 'pdf')

#: attributes that make Graphviz read a file (or write a reference to one into the output)
FILE_ATTRIBUTES = frozenset({'_background', 'image', 'shapefile', 'imagepath', 'fontpath',
                             'fontnames', 'stylesheet'})

_IMG_TAG = re.compile(r'<\s*img\b', re.IGNORECASE)
_ID_START = re.compile(r'[A-Za-z_\u0080-\U0010ffff]')
_ID = re.compile(r'[\w\u0080-\U0010ffff]*')
_NUMERAL = re.compile(r'-?(\.\d+|\d+(\.\d*)?)')


def dot_escape(value) -> markupsafe.Markup:
    """Make a text safe inside a double-quoted Graphviz name or label."""
    text = plain_text(value)
    text = text.replace('\\', '\\\\').replace('"', '\\"')
    text = text.replace('\r\n', '\\n').replace('\n', '\\n').replace('\r', '\\n')
    # Markup, so autoescape does not turn the source into HTML entities
    return markupsafe.Markup(text)  # noqa: S704 (escaped for the figure source above)


def normalize_source(source: str) -> str:
    """Leave out what Graphviz could read in another way than `check_source`."""
    if '\0' in source:
        raise FigureError('graphviz', 'A null character is not allowed')
    return source.replace('\r\n', '\n').replace('\r', '\n')


def check_source(source: str):
    """Refuse a source that references files, before Graphviz runs."""
    tokens = _join_strings(_tokens(source))
    for index, (kind, value) in enumerate(tokens):
        if kind == 'html' and _IMG_TAG.search(value):
            raise FigureError('graphviz', '<IMG> in an HTML-like label is not allowed')
        if kind == 'op' or index + 1 >= len(tokens) \
                or tokens[index + 1] != ('op', '='):
            continue
        name = value.lower()
        if name in FILE_ATTRIBUTES:
            raise FigureError('graphviz', f'The "{value}" attribute is not allowed')
        if name == 'fontname' and index + 2 < len(tokens) \
                and re.search(r'[/\\]', tokens[index + 2][1]):
            raise FigureError('graphviz', 'A file path as "fontname" is not allowed')


def _join_strings(tokens: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Join `"a" + "b"`, which is one string for Graphviz."""
    joined: list[tuple[str, str]] = []
    for kind, value in tokens:
        if kind == 'string' and len(joined) > 1 and joined[-1] == ('op', '+') \
                and joined[-2][0] == 'string':
            joined.pop()
            value = joined.pop()[1] + value
        joined.append((kind, value))
    return joined


def _tokens(source: str) -> list[tuple[str, str]]:  # noqa: C901, PLR0912
    """Split DOT source into identifiers, strings, HTML strings and operators."""
    tokens: list[tuple[str, str]] = []
    pos, size = 0, len(source)
    line_start = True
    while pos < size:
        char = source[pos]
        if char.isspace():
            line_start = line_start or char == '\n'
            pos += 1
            continue
        if char == '#' and line_start or source.startswith('//', pos):
            end = source.find('\n', pos)
            pos = size if end < 0 else end
            continue
        line_start = False
        if source.startswith('/*', pos):
            end = source.find('*/', pos + 2)
            pos = size if end < 0 else end + 2
        elif char == '"':
            pos += 1
            value = []
            while pos < size and source[pos] != '"':
                if source.startswith('\\\n', pos):  # the string continues on the next line
                    pos += 2
                elif source[pos] == '\\' and pos + 1 < size:
                    value.append(source[pos:pos + 2])
                    pos += 2
                else:
                    value.append(source[pos])
                    pos += 1
            pos += 1
            tokens.append(('string', ''.join(value).replace('\\"', '"')))
        elif char == '<':
            depth, start = 0, pos
            while pos < size:
                if source[pos] == '<':
                    depth += 1
                elif source[pos] == '>':
                    depth -= 1
                    if depth == 0:
                        break
                pos += 1
            tokens.append(('html', source[start + 1:pos]))
            pos += 1
        elif _ID_START.match(char):
            match = _ID.match(source, pos)
            end = match.end() if match else pos + 1
            tokens.append(('id', source[pos:end]))
            pos = max(end, pos + 1)
        elif match := _NUMERAL.match(source, pos):
            tokens.append(('id', match.group()))
            pos = match.end()
        else:
            tokens.append(('op', char))
            pos += 1
    return tokens


def args(engine: str, fmt: str) -> list[str]:
    if engine not in ENGINES:
        raise FigureError('graphviz',
                          f'Unknown engine "{engine}", use one of: {", ".join(ENGINES)}')
    return [f'-K{engine}', f'-T{fmt}']
