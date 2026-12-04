"""The `svg` global: a small builder for custom figures with exact placement.

Every text and attribute value is escaped here, only known attributes are accepted, and the
result still passes through the sanitizer like every other figure.
"""
from __future__ import annotations

import functools
import math
import numbers
import re
import typing
from xml.sax.saxutils import escape, quoteattr

from .base import FigureError, plain_text


if typing.TYPE_CHECKING:
    import pathlib

    from ..settings import FigureLimits
    from .base import Figure
    from .service import Figures


SVG_NS = 'http://www.w3.org/2000/svg'
FONT_FAMILY = 'Noto Sans, sans-serif'
LINE_HEIGHT = 1.2
ELLIPSIS = '…'
#: average advance of a character in em, when the font cannot be read
AVERAGE_WIDTH = {'normal': 0.55, 'bold': 0.6}
FONT_FILES = {'normal': 'NotoSans-Regular.ttf', 'bold': 'NotoSans-Bold.ttf'}

#: style attributes every shape takes, as keyword arguments with `_` for `-`
STYLE_ATTRIBUTES = frozenset({
    'fill', 'stroke', 'stroke_width', 'stroke_dasharray', 'stroke_linecap', 'stroke_linejoin',
    'opacity', 'fill_opacity', 'stroke_opacity',
})
IMAGE_TYPES = ('image/png', 'image/jpeg', 'image/gif')
_PATH_DATA = re.compile(r'^[MmLlHhVvCcSsQqTtAaZz0-9eE.,+\-\s]*$')


def _fail(message: str) -> typing.NoReturn:
    raise FigureError('svg', message)


def _number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real) \
            or not math.isfinite(value):
        _fail(f'"{name}" must be a finite number, not {value!r}')
    return float(value)


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f'{value:.3f}'.rstrip('0')


def _attributes(attributes: dict[str, typing.Any]) -> str:
    return ''.join(f' {name}={quoteattr(str(value))}' for name, value in attributes.items()
                   if value is not None)


def _style(style: dict[str, typing.Any]) -> dict[str, typing.Any]:
    result = {}
    for name, value in style.items():
        if name not in STYLE_ATTRIBUTES:
            _fail(f'Unknown attribute "{name}"')
        if isinstance(value, bool) or not isinstance(value, str | numbers.Real):
            _fail(f'"{name}" must be a string or a number')
        if isinstance(value, numbers.Real):
            value = _fmt(_number(value, name))
        result[name.replace('_', '-')] = value
    return result


class _State:
    """What a canvas and its groups share; templates cannot reach it behind `_state`."""

    def __init__(self, limits: FigureLimits, font_dir: pathlib.Path | None):
        self.limits = limits
        self.font_dir = font_dir
        self.elements = 0
        self.markers: dict[tuple[str, bool], str] = {}

    def count(self):
        self.elements += 1
        if self.elements > self.limits.max_elements:
            _fail(f'More than {self.limits.max_elements} elements on one canvas '
                  f'(limit max_elements)')

    def marker(self, color: str, *, start: bool) -> str:
        key = (color, start)
        if key not in self.markers:
            self.markers[key] = f'arrow{len(self.markers)}'
        return self.markers[key]


class _Drawing:
    """Shapes shared by the canvas and its groups."""

    def __init__(self, state: _State):
        self._state = state
        self._children: list[str | _Drawing] = []

    def _add(self, tag: str, attributes: dict, style: dict, content: str | None = None):
        self._state.count()
        attributes = {**attributes, **_style(style)}
        if content is None:
            self._children.append(f'<{tag}{_attributes(attributes)}/>')
        else:
            self._children.append(f'<{tag}{_attributes(attributes)}>{content}</{tag}>')

    def rect(self, x, y, width, height, rx=None, ry=None, **style):
        self._add('rect', {
            'x': _fmt(_number(x, 'x')), 'y': _fmt(_number(y, 'y')),
            'width': _fmt(max(0.0, _number(width, 'width'))),
            'height': _fmt(max(0.0, _number(height, 'height'))),
            'rx': None if rx is None else _fmt(_number(rx, 'rx')),
            'ry': None if ry is None else _fmt(_number(ry, 'ry')),
        }, style)

    def circle(self, cx, cy, r, **style):
        self._add('circle', {'cx': _fmt(_number(cx, 'cx')), 'cy': _fmt(_number(cy, 'cy')),
                             'r': _fmt(max(0.0, _number(r, 'r')))}, style)

    def ellipse(self, cx, cy, rx, ry, **style):
        self._add('ellipse', {'cx': _fmt(_number(cx, 'cx')), 'cy': _fmt(_number(cy, 'cy')),
                              'rx': _fmt(max(0.0, _number(rx, 'rx'))),
                              'ry': _fmt(max(0.0, _number(ry, 'ry')))}, style)

    def line(self, x1, y1, x2, y2, arrow_start=False, arrow_end=False, **style):
        style = {'stroke': '#000000', **style}
        attributes = {name: _fmt(_number(value, name))
                      for name, value in (('x1', x1), ('y1', y1), ('x2', x2), ('y2', y2))}
        color = str(style['stroke'])
        if arrow_start:
            attributes['marker-start'] = f'url(#{self._state.marker(color, start=True)})'
        if arrow_end:
            attributes['marker-end'] = f'url(#{self._state.marker(color, start=False)})'
        self._add('line', attributes, style)

    def polyline(self, points, **style):
        self._add('polyline', {'points': self._points(points)},
                  {'fill': 'none', 'stroke': '#000000', **style})

    def polygon(self, points, **style):
        self._add('polygon', {'points': self._points(points)}, style)

    def path(self, d, **style):
        if not isinstance(d, str) or not _PATH_DATA.match(d):
            _fail('"d" must be SVG path data')
        if len(d) > self._state.limits.max_path_length:
            _fail(f'Path data longer than {self._state.limits.max_path_length} characters '
                  f'(limit max_path_length)')
        self._add('path', {'d': d}, style)

    def text(self, content, x, y, size=12, weight='normal', anchor='start', color='#000000',
             max_width=None, max_lines=None):
        text = '' if content is None else plain_text(content)
        limit = self._state.limits.max_text_length
        if len(text) > limit:
            _fail(f'Text longer than {limit} characters (limit max_text_length)')
        if weight not in AVERAGE_WIDTH:
            _fail('"weight" must be "normal" or "bold"')
        if anchor not in ('start', 'middle', 'end'):
            _fail('"anchor" must be "start", "middle" or "end"')
        size = _number(size, 'size')
        x = _fmt(_number(x, 'x'))
        if max_width is None:
            lines = text.splitlines() or ['']
        else:
            lines = wrap(text, _number(max_width, 'max_width'), size, weight,
                         self._state.font_dir)
        if max_lines is not None:
            lines = truncate(lines, int(_number(max_lines, 'max_lines')), size, weight,
                             None if max_width is None else _number(max_width, 'max_width'),
                             self._state.font_dir)
        spans = ''.join(
            f'<tspan x={quoteattr(x)} dy="{_fmt(0 if i == 0 else size * LINE_HEIGHT)}">'
            f'{escape(line)}</tspan>'
            for i, line in enumerate(lines)
        )
        self._add('text', {
            'x': x, 'y': _fmt(_number(y, 'y')), 'font-family': FONT_FAMILY,
            'font-size': _fmt(size), 'font-weight': weight, 'text-anchor': anchor,
            'fill': str(color),
        }, {}, spans)

    def image(self, source, x, y, width, height):
        content_type = getattr(source, 'content_type', None)
        data_url = getattr(source, 'data_url', None)
        if content_type not in IMAGE_TYPES or not isinstance(data_url, str):
            _fail(f'"image" takes a PNG, JPEG or GIF from assets(...), not {source!r}')
        self._add('image', {
            'x': _fmt(_number(x, 'x')), 'y': _fmt(_number(y, 'y')),
            'width': _fmt(_number(width, 'width')), 'height': _fmt(_number(height, 'height')),
            'href': data_url,
        }, {})

    def group(self, translate=None, rotate=None, scale=None) -> Group:
        transforms = []
        if translate is not None:
            tx, ty = self._pair(translate, 'translate')
            transforms.append(f'translate({_fmt(tx)} {_fmt(ty)})')
        if rotate is not None:
            transforms.append(f'rotate({_fmt(_number(rotate, "rotate"))})')
        if scale is not None:
            transforms.append(f'scale({_fmt(_number(scale, "scale"))})')
        self._state.count()
        group = Group(self._state, ' '.join(transforms) or None)
        self._children.append(group)
        return group

    @staticmethod
    def _pair(value, name: str) -> tuple[float, float]:
        if not isinstance(value, list | tuple) or len(value) != 2:
            _fail(f'"{name}" must be a pair [x, y]')
        return _number(value[0], name), _number(value[1], name)

    def _points(self, points) -> str:
        if not isinstance(points, list | tuple):
            _fail('"points" must be a list of [x, y] pairs')
        pairs = [self._pair(point, 'points') for point in points]
        return ' '.join(f'{_fmt(x)},{_fmt(y)}' for x, y in pairs)

    def _markup(self) -> str:
        return ''.join(child if isinstance(child, str) else child._markup()  # noqa: SLF001
                       for child in self._children)


class Group(_Drawing):

    def __init__(self, state: _State, transform: str | None):
        super().__init__(state)
        self._transform = transform

    def _markup(self) -> str:
        return f'<g{_attributes({"transform": self._transform})}>{super()._markup()}</g>'


class Canvas(_Drawing):

    def __init__(self, figures: Figures, width, height, background=None, alt=None, title=None,
                 desc=None):
        limits = figures.settings.limits
        self._figures = figures
        self._width = _number(width, 'width')
        self._height = _number(height, 'height')
        if not (0 < self._width <= limits.max_size_px and 0 < self._height <= limits.max_size_px):
            _fail(f'The canvas must be larger than 0 and at most {limits.max_size_px} px '
                  f'(limit max_size_px)')
        self._background = None if background is None else str(background)
        self._alt, self._title, self._desc = alt, title, desc
        super().__init__(_State(limits, figures.settings.font_dir))

    def _defs(self) -> str:
        markers = []
        for (color, start), marker_id in self._state.markers.items():
            path = 'M10,0 L0,5 L10,10 z' if start else 'M0,0 L10,5 L0,10 z'
            markers.append(
                f'<marker id="{marker_id}" viewBox="0 0 10 10" refX="{0 if start else 10}" '
                f'refY="5" markerWidth="6" markerHeight="6" orient="auto">'
                f'<path d="{path}" fill={quoteattr(color)}/></marker>')
        return f'<defs>{"".join(markers)}</defs>' if markers else ''

    def _source(self) -> bytes:
        width, height = _fmt(self._width), _fmt(self._height)
        background = '' if self._background is None else \
            f'<rect width="100%" height="100%" fill={quoteattr(self._background)}/>'
        return (f'<svg xmlns="{SVG_NS}" width="{width}" height="{height}" '
                f'viewBox="0 0 {width} {height}">{self._defs()}{background}{self._markup()}'
                f'</svg>').encode()

    def _figure(self) -> Figure:
        return self._figures.svg_figure(self._source(), alt=self._alt, title=self._title,
                                        desc=self._desc)

    def png(self, scale=1) -> Figure:
        return self._figures.svg_to_png(self._source(), _number(scale, 'scale'), alt=self._alt,
                                        title=self._title, desc=self._desc)

    @property
    def svg(self) -> str:
        return self._figure().svg

    @property
    def data(self) -> bytes:
        return self._figure().data

    @property
    def data_url(self) -> str:
        return self._figure().data_url

    @property
    def content_type(self) -> str:
        return self._figure().content_type

    def __html__(self) -> str:
        return self._figure().__html__()

    def __str__(self) -> str:
        return self.__html__()


class LinearScale:

    def __init__(self, domain, range):  # noqa: A002 (the name templates use)
        self.domain = _pair_of_numbers(domain, 'domain')
        self.range = _pair_of_numbers(range, 'range')
        if self.domain[0] == self.domain[1]:
            _fail('"domain" must have two different values')

    def __call__(self, value) -> float:
        (d0, d1), (r0, r1) = self.domain, self.range
        return r0 + (_number(value, 'value') - d0) / (d1 - d0) * (r1 - r0)


class BandScale:

    def __init__(self, labels, range, padding=0.1):  # noqa: A002 (the name templates use)
        if not isinstance(labels, list | tuple):
            _fail('"labels" must be a list')
        self.labels = list(labels)
        start, end = _pair_of_numbers(range, 'range')
        padding = _number(padding, 'padding')
        step = (end - start) / max(len(self.labels), 1)
        self.step = step
        self.bandwidth = step * (1 - padding)
        self._start = start + step * padding / 2

    def __call__(self, label) -> float:
        try:
            index = self.labels.index(label)
        except ValueError:
            _fail(f'Unknown label {label!r}')
        return self._start + index * self.step


def _pair_of_numbers(value, name: str) -> tuple[float, float]:
    if not isinstance(value, list | tuple) or len(value) != 2:
        _fail(f'"{name}" must be a pair [from, to]')
    return _number(value[0], name), _number(value[1], name)


class SvgHelper:
    """The `svg` global of Jinja templates."""

    def __init__(self, figures: Figures):
        self._figures = figures

    def canvas(self, width, height, background=None, alt=None, title=None, desc=None) -> Canvas:
        return Canvas(self._figures, width, height, background=background, alt=alt, title=title,
                      desc=desc)

    def scale(self, domain, range) -> LinearScale:  # noqa: A002 (the name templates use)
        return LinearScale(domain, range)

    def band(self, labels, range, padding=0.1) -> BandScale:  # noqa: A002
        return BandScale(labels, range, padding)


# Text measuring

@functools.cache
def _font(path: str):
    try:
        from fontTools.ttLib import TTFont  # noqa: PLC0415 (optional, comes with WeasyPrint)
    except ImportError:
        return None
    try:
        font = TTFont(path, lazy=True)
        # fontTools builds the table classes at run time
        return font.getBestCmap(), font['hmtx'].metrics, getattr(font['head'], 'unitsPerEm')  # noqa: B009
    except OSError:
        return None


def text_width(text: str, size: float, weight: str, font_dir: pathlib.Path | None) -> float:
    metrics = _font(str(font_dir / FONT_FILES[weight])) if font_dir else None
    if metrics is None:
        return len(text) * AVERAGE_WIDTH[weight] * size
    cmap, advances, units = metrics
    average = AVERAGE_WIDTH[weight] * units
    total = 0.0
    for char in text:
        glyph = cmap.get(ord(char))
        total += advances[glyph][0] if glyph in advances else average
    return total * size / units


def wrap(text: str, max_width: float, size: float, weight: str,
         font_dir: pathlib.Path | None) -> list[str]:
    def width(value: str) -> float:
        return text_width(value, size, weight, font_dir)

    lines: list[str] = []
    for paragraph in text.splitlines() or ['']:
        line = ''
        for word in paragraph.split():
            candidate = f'{line} {word}' if line else word
            if width(candidate) <= max_width:
                line = candidate
                continue
            if line:
                lines.append(line)
            # a word longer than the line is broken by characters
            while width(word) > max_width and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and width(word[:cut]) > max_width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    return lines


def truncate(lines: list[str], max_lines: int, size: float, weight: str,
             max_width: float | None, font_dir: pathlib.Path | None) -> list[str]:
    if max_lines < 1:
        _fail('"max_lines" must be at least 1')
    if len(lines) <= max_lines:
        return lines
    last = lines[max_lines - 1].rstrip()
    while last and max_width is not None \
            and text_width(last + ELLIPSIS, size, weight, font_dir) > max_width:
        last = last[:-1].rstrip()
    return [*lines[:max_lines - 1], last + ELLIPSIS]
