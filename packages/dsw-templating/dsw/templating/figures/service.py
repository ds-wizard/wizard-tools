from __future__ import annotations

import hashlib
import typing

from . import chart, d2, graphviz
from .base import PNG, SVG, Figure, FigureBudget, FigureError, check_format
from .sanitize import sanitize_svg
from .svg import SvgHelper
from .tools import check_source_size, run_tool


if typing.TYPE_CHECKING:
    from ..settings import FigureSettings


#: filters print into a document; PDF is for the steps only
FILTER_FORMATS = (SVG, PNG)


class Figures:
    """The renderers with their settings and the budget of the document being rendered."""

    def __init__(self, settings: FigureSettings):
        self.settings = settings
        self.limits = settings.limits
        self.budget = FigureBudget(settings.limits)
        self.svg = SvgHelper(self)
        self._count = 0

    def reset(self):
        """Start a new document."""
        self.budget.reset()

    def graphviz(self, source, *, engine: str = 'dot', fmt: str = SVG,
                 formats: tuple[str, ...] = FILTER_FORMATS, **accessibility) -> Figure:
        fmt = check_format('graphviz', fmt, (f for f in graphviz.FORMATS if f in formats))
        text = graphviz.normalize_source(str(source))
        data = text.encode()
        check_source_size('graphviz', data, self.limits)
        graphviz.check_source(text)
        args = graphviz.args(engine, fmt)
        with self.budget.track('graphviz'):
            output = run_tool('graphviz', self.settings.graphviz, args, data,
                              limits=self.limits, budget=self.budget)
        return self._finish(output, fmt, **accessibility)

    def d2(self, source, *, layout: str | None = None, theme: str | int | None = None,
           fmt: str = SVG, formats: tuple[str, ...] = FILTER_FORMATS,
           **accessibility) -> Figure:
        fmt = check_format('d2', fmt, (f for f in d2.FORMATS if f in formats))
        text = str(source)
        data = text.encode()
        check_source_size('d2', data, self.limits)
        d2.check_source(text)
        args = d2.args(layout, theme, fmt)
        with self.budget.track('d2'):
            output = run_tool('d2', self.settings.d2, args, data,
                              limits=self.limits, budget=self.budget)
        return self._finish(output, fmt, **accessibility)

    def chart(self, spec, *, fmt: str = SVG, formats: tuple[str, ...] = FILTER_FORMATS,
              **accessibility) -> Figure:
        fmt = check_format('chart', fmt, (f for f in chart.FORMATS if f in formats))
        with self.budget.track('chart'):
            output = chart.render(spec, fmt, limits=self.limits,
                                  font_dir=self.settings.font_dir)
        return self._finish(output, fmt, **accessibility)

    def svg_figure(self, source: bytes, **accessibility) -> Figure:
        """A figure of the `svg` helper."""
        with self.budget.track('svg'):
            return self._finish(source, SVG, **accessibility)

    def svg_to_png(self, source: bytes, scale: float, **accessibility) -> Figure:
        """A PNG figure of the `svg` helper, rasterized from the sanitized SVG."""
        if not 0 < scale <= 10:
            raise FigureError('svg', '"scale" must be larger than 0 and at most 10')
        with self.budget.track('svg'):
            figure = self._finish(source, SVG, **accessibility)
            output = run_tool('svg', self.settings.rsvg, ['-f', 'png', '-z', str(scale)],
                              figure.data, limits=self.limits, budget=self.budget)
        return Figure(output, PNG, alt=figure.alt)

    def _finish(self, data: bytes, fmt: str, *, alt=None, title=None, desc=None) -> Figure:
        alt, title, desc = (None if v is None else str(v) for v in (alt, title, desc))
        if fmt == SVG:
            self._count += 1
            # unique in the document also for two copies of one figure
            prefix = f'f{self._count}{hashlib.sha1(data).hexdigest()[:6]}-'  # noqa: S324
            data = sanitize_svg(data, prefix=prefix, alt=alt, title=title, desc=desc,
                                max_bytes=self.limits.max_output_bytes)
        return Figure(data, fmt, alt=alt)

    def filters(self) -> dict[str, typing.Callable]:
        def graphviz_filter(source, engine='dot', format=SVG, alt=None, title=None, desc=None):  # noqa: A002
            return self.graphviz(source, engine=engine, fmt=format, alt=alt, title=title,
                                 desc=desc)

        def d2_filter(source, layout=None, theme=None, format=SVG, alt=None, title=None,  # noqa: A002
                      desc=None):
            return self.d2(source, layout=layout, theme=theme, fmt=format, alt=alt, title=title,
                           desc=desc)

        def chart_filter(spec, format=SVG, alt=None, title=None, desc=None):  # noqa: A002
            return self.chart(spec, fmt=format, alt=alt, title=title, desc=desc)

        return {'graphviz': graphviz_filter, 'd2': d2_filter, 'chart': chart_filter}
