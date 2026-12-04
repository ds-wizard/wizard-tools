from __future__ import annotations

import base64
import contextlib
import html
import time
import typing

import jinja2.exceptions
import markupsafe

from .. import consts


if typing.TYPE_CHECKING:
    from ..settings import FigureLimits


SVG = 'svg'
PNG = 'png'
PDF = 'pdf'

CONTENT_TYPES = {
    SVG: 'image/svg+xml',
    PNG: 'image/png',
    PDF: 'application/pdf',
}


def plain_text(value: typing.Any) -> str:
    """The text of a value; Markup is HTML (a macro's output, say), so its entities are decoded."""
    if isinstance(value, markupsafe.Markup):
        return value.unescape()
    return str(value)


class FigureError(jinja2.exceptions.TemplateRuntimeError):
    """A figure that cannot be rendered; fails the document."""

    def __init__(self, renderer: str, message: str):
        self.renderer = renderer
        # `message` is Jinja's own property, the whole text
        super().__init__(f'{renderer}: {message}')


class Figure:
    """A rendered figure; printed as inline SVG, or as an ``<img>`` for PNG."""

    def __init__(self, data: bytes, fmt: str, *, alt: str | None = None):
        self.data = data
        self.format = fmt
        self.alt = alt

    @property
    def content_type(self) -> str:
        return CONTENT_TYPES[self.format]

    @property
    def svg(self) -> str:
        if self.format != SVG:
            raise FigureError('figure', f'A {self.format} figure has no SVG markup')
        return self.data.decode(consts.DEFAULT_ENCODING)

    @property
    def data_url(self) -> str:
        return f'data:{self.content_type};base64,{base64.b64encode(self.data).decode("ascii")}'

    def __html__(self) -> str:
        if self.format == SVG:
            return self.svg
        if self.format == PNG:
            return f'<img src="{self.data_url}" alt="{html.escape(self.alt or "")}">'
        raise FigureError('figure', f'A {self.format} figure cannot be printed into a document')

    def __str__(self) -> str:
        return markupsafe.Markup(self.__html__())  # noqa: S704 (sanitized SVG or an escaped <img>)


def check_format(renderer: str, fmt: str, allowed: typing.Iterable[str]) -> str:
    allowed = tuple(allowed)
    if fmt not in allowed:
        raise FigureError(renderer, f'Unknown format "{fmt}", use one of: {", ".join(allowed)}')
    return fmt


class FigureBudget:
    """Number of figures and total render time of one document."""

    def __init__(self, limits: FigureLimits):
        self.limits = limits
        self.count = 0
        self.seconds = 0.0

    def reset(self):
        self.count = 0
        self.seconds = 0.0

    def remaining_seconds(self) -> float:
        return max(0.0, self.limits.max_render_seconds - self.seconds)

    @contextlib.contextmanager
    def track(self, renderer: str):
        if self.count >= self.limits.max_figures:
            raise FigureError(renderer, f'More than {self.limits.max_figures} figures '
                                        f'in one document (limit max_figures)')
        if self.remaining_seconds() <= 0:
            raise _time_exceeded(renderer, self.limits.max_render_seconds)
        self.count += 1
        start = time.monotonic()
        try:
            yield
        finally:
            self.seconds += time.monotonic() - start
        if self.seconds > self.limits.max_render_seconds:
            raise _time_exceeded(renderer, self.limits.max_render_seconds)


def _time_exceeded(renderer: str, limit: float) -> FigureError:
    return FigureError(renderer, f'Figures of one document took more than {limit} seconds '
                                 f'to render (limit max_render_seconds)')
