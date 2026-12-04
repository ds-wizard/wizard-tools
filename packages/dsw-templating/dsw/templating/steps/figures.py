"""Steps whose result is the figure itself: the source comes from the previous step."""
from __future__ import annotations

from .. import consts
from ..documents import DocumentFile, FileFormats
from ..figures import Figure, FigureError, Figures, chart, d2, graphviz
from ..figures.base import PDF, PNG, SVG
from .base import Step, register_step


FILE_FORMATS = {SVG: FileFormats.SVG, PNG: FileFormats.PNG, PDF: FileFormats.PDF}
STEP_FORMATS = (SVG, PNG, PDF)


class _FigureStep(Step):
    FORMATS: tuple[str, ...] = ()
    OPTION_FORMAT = 'format'
    ACCESSIBILITY_OPTIONS = ('alt', 'title', 'desc')

    def __init__(self, template, options: dict):
        super().__init__(template, options)
        self.figures = Figures(template.settings.figures)
        self.format = options.get(self.OPTION_FORMAT, SVG)
        if self.format not in self.FORMATS:
            self.raise_exc(f'Unknown format "{self.format}", use one of: {", ".join(self.FORMATS)}')
        self.accessibility = {name: options.get(name) for name in self.ACCESSIBILITY_OPTIONS}

    def before_render(self, render_ctx) -> None:
        super().before_render(render_ctx)
        self.figures.reset()

    def execute_first(self, context: dict) -> DocumentFile:
        return self.raise_exc(f'Step "{self.NAME}" cannot be first, it renders the source '
                              f'from the previous step')

    def execute_follow(self, document: DocumentFile, context: dict) -> DocumentFile:
        source = document.content.decode(document.safe_encoding)
        try:
            figure = self.render(source)
        except FigureError as e:
            return self.raise_exc(str(e))
        return DocumentFile(
            file_format=FILE_FORMATS[figure.format],
            content=figure.data,
            encoding=consts.DEFAULT_ENCODING if figure.format == SVG else None,
        )

    def render(self, source: str) -> Figure:
        raise NotImplementedError


class GraphvizStep(_FigureStep):
    FORMATS = graphviz.FORMATS
    NAME = 'graphviz'

    def render(self, source: str) -> Figure:
        return self.figures.graphviz(source, engine=self.options.get('engine', 'dot'),
                                     fmt=self.format, formats=STEP_FORMATS, **self.accessibility)


class D2Step(_FigureStep):
    FORMATS = d2.FORMATS
    NAME = 'd2'

    def render(self, source: str) -> Figure:
        return self.figures.d2(source, layout=self.options.get('layout'),
                               theme=self.options.get('theme'), fmt=self.format,
                               formats=STEP_FORMATS, **self.accessibility)


class ChartStep(_FigureStep):
    FORMATS = chart.FORMATS
    NAME = 'chart'

    def render(self, source: str) -> Figure:
        return self.figures.chart(source, fmt=self.format, formats=STEP_FORMATS,
                                  **self.accessibility)


register_step(GraphvizStep.NAME, GraphvizStep)
register_step(D2Step.NAME, D2Step)
register_step(ChartStep.NAME, ChartStep)
