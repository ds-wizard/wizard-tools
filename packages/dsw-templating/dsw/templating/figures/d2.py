"""d2 diagrams, rendered by the ``d2`` binary."""
from __future__ import annotations

import re

import markupsafe

from .base import FigureError, plain_text


FORMATS = ('svg', 'png')

_STRING = re.compile(r'"(?:\\.|[^"\\])*"|\'[^\'\n]*\'')
#: quoted keys still count, `"icon": ...` is an icon
_KEYWORDS = frozenset({'icon', 'shape', 'image'})
_REJECTED = (
    (re.compile(r'(^|[\s{;.])icon\s*:'), 'Icons are not allowed'),
    (re.compile(r'(^|[\s{;.])shape\s*:\s*image\b'), 'Images ("shape: image") are not allowed'),
    (re.compile(r'(:|\.\.\.)\s*@'), 'Imports are not allowed'),
)
_OPTION = re.compile(r'^[\w][\w -]*$')


def d2_escape(value) -> markupsafe.Markup:
    """Make a text safe inside a double-quoted d2 key or label."""
    text = plain_text(value)
    text = text.replace('\\', '\\\\').replace('"', '\\"').replace('$', '\\$')
    text = text.replace('\r\n', '\\n').replace('\n', '\\n').replace('\r', '\\n')
    return markupsafe.Markup(text)  # noqa: S704 (escaped for the figure source above)


def check_source(source: str):
    """Refuse imports, icons and images, which read files or fetch URLs, before d2 runs.

    d2 also runs with local files disallowed and without bundling images, so nothing is read
    or fetched even when this check misses something.
    """
    def keep_keyword(match: re.Match) -> str:
        content = match.group()[1:-1]
        return content if content in _KEYWORDS else '""'

    code = _STRING.sub(keep_keyword, source)
    for pattern, message in _REJECTED:
        if pattern.search(code):
            raise FigureError('d2', message)


def args(layout: str | None, theme: str | int | None, fmt: str) -> list[str]:
    result = ['--bundle=false', '--allow-local-files=false', '--stdout-format', fmt]
    for name, value in (('layout', layout), ('theme', theme)):
        if value is None:
            continue
        if not _OPTION.match(str(value)):
            raise FigureError('d2', f'Invalid {name} "{value}"')
        result.append(f'--{name}={value}')
    return [*result, '-', '-']
