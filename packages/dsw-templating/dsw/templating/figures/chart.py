"""Charts from a small declarative JSON spec, rendered with matplotlib.

An invalid spec fails; missing data does not. A ``null`` value is a gap (never 0), a timeline
task without dates is left out and listed under the chart, and no data at all gives an empty
figure showing ``emptyText``.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import functools
import io
import json
import math
import numbers
import pathlib
import re
import typing

import jinja2

from ..exceptions import require
from .base import FigureError, plain_text


if typing.TYPE_CHECKING:
    from ..settings import FigureLimits


FORMATS = ('svg', 'png', 'pdf')

SERIES_TYPES = ('bar', 'barh', 'stacked-bar', 'line', 'scatter')
PIE_TYPES = ('pie', 'donut')
TYPES = (*SERIES_TYPES, *PIE_TYPES, 'timeline')

COMMON_KEYS = frozenset({'type', 'title', 'xLabel', 'yLabel', 'legend', 'size', 'colors',
                         'valueLabels', 'referenceLines', 'emptyText'})
TYPE_KEYS = {
    **dict.fromkeys(SERIES_TYPES, frozenset({'labels', 'series'})),
    'pie': frozenset({'labels', 'series'}),
    'donut': frozenset({'labels', 'series', 'centerText'}),
    'timeline': frozenset({'tasks', 'milestones'}),
}
REQUIRED_KEYS = {
    **dict.fromkeys((*SERIES_TYPES, *PIE_TYPES), ('labels', 'series')),
    'timeline': ('tasks',),
}
PERCENT_TYPES = ('pie', 'donut', 'stacked-bar')
SIZE_UNITS = {'px': 1 / 100, 'in': 1, 'cm': 1 / 2.54, 'mm': 1 / 25.4, 'pt': 1 / 72}
DPI = 100
#: longer labels, series names and task labels end with an ellipsis
MAX_LABEL_LENGTH = 40
DEFAULT_SIZE = (6.4, 4.0)
DEFAULT_EMPTY_TEXT = 'No data'
FONT_FAMILY = ['Noto Sans', 'DejaVu Sans']

_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _fail(message: str) -> typing.NoReturn:
    raise FigureError('chart', message)


@dataclasses.dataclass
class Series:
    name: str
    values: list[float | None]


@dataclasses.dataclass
class Task:
    label: str
    start: dt.date | None
    end: dt.date | None
    group: str | None


@dataclasses.dataclass
class ReferenceLine:
    axis: str
    value: float | dt.date
    label: str | None


@dataclasses.dataclass
class ChartSpec:
    type: str
    title: str | None = None
    x_label: str | None = None
    y_label: str | None = None
    legend: bool | None = None
    size: tuple[float, float] = DEFAULT_SIZE
    colors: list[str] | None = None
    value_labels: bool | str = False
    reference_lines: list[ReferenceLine] = dataclasses.field(default_factory=list)
    empty_text: str = DEFAULT_EMPTY_TEXT
    labels: list = dataclasses.field(default_factory=list)
    series: list[Series] = dataclasses.field(default_factory=list)
    center_text: str | None = None
    tasks: list[Task] = dataclasses.field(default_factory=list)
    milestones: list[tuple[str, dt.date]] = dataclasses.field(default_factory=list)

    @property
    def date_labels(self) -> bool:
        return bool(self.labels) and all(isinstance(x, dt.date) for x in self.labels)

    @property
    def numeric_labels(self) -> bool:
        return bool(self.labels) and all(isinstance(x, float) for x in self.labels)


# Parsing and validation

def parse_spec(spec: typing.Any, limits: FigureLimits) -> ChartSpec:
    spec = _load(spec, limits)
    chart_type = spec.get('type')
    if chart_type not in TYPES:
        _fail(f'Unknown type "{chart_type}", use one of: {", ".join(TYPES)}')
    for key in spec:
        if key not in COMMON_KEYS and key not in TYPE_KEYS[chart_type]:
            _fail(f'Unknown key "{key}" for type "{chart_type}"')
    for key in REQUIRED_KEYS[chart_type]:
        if key not in spec:
            _fail(f'Missing key "{key}"')
    result = ChartSpec(type=chart_type)
    result.title = _optional_str(spec, 'title')
    result.x_label = _optional_str(spec, 'xLabel')
    result.y_label = _optional_str(spec, 'yLabel')
    result.legend = _optional_bool(spec, 'legend')
    result.size = _size(spec.get('size'), limits)
    result.colors = _colors(spec.get('colors'))
    result.value_labels = _value_labels(spec.get('valueLabels', False), chart_type)
    result.empty_text = _optional_str(spec, 'emptyText') or DEFAULT_EMPTY_TEXT
    if chart_type == 'timeline':
        result.tasks = _tasks(spec['tasks'])
        result.milestones = _milestones(spec.get('milestones', []))
        points = len(result.tasks) + len(result.milestones)
    else:
        points = _parse_series_data(spec, result, limits)
    if points > limits.max_chart_points:
        _fail(f'More than {limits.max_chart_points} points (limit max_chart_points)')
    result.reference_lines = _reference_lines(spec.get('referenceLines', []), result)
    return result


def _load(spec: typing.Any, limits: FigureLimits) -> dict:
    spec = _plain(spec)
    if isinstance(spec, str):
        if len(spec.encode()) > limits.max_chart_spec_bytes:
            _spec_too_large(limits)
        try:
            spec = json.loads(spec, parse_constant=_reject_constant)
        except ValueError as e:
            _fail(f'Invalid JSON: {e}')
    if not isinstance(spec, dict):
        _fail('The spec must be an object (a dict)')
    if len(json.dumps(spec, default=str).encode()) > limits.max_chart_spec_bytes:
        _spec_too_large(limits)
    return spec


def _plain(value: typing.Any) -> typing.Any:
    """The spec with every Markup (HTML, such as a macro's output) as the text it shows."""
    if isinstance(value, str):
        return plain_text(value)
    if isinstance(value, dict):
        return {_plain(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


def _short(text: str) -> str:
    """A label that leaves room for the plot; the full text belongs in the document."""
    return text if len(text) <= MAX_LABEL_LENGTH else text[:MAX_LABEL_LENGTH - 1].rstrip() + '…'


def _parse_series_data(spec: dict, result: ChartSpec, limits: FigureLimits) -> int:
    result.labels = _labels(spec['labels'], result.type)
    result.series = _series(spec['series'], len(result.labels), result.type)
    result.center_text = _optional_str(spec, 'centerText')
    if len(result.labels) > limits.max_chart_labels:
        _fail(f'More than {limits.max_chart_labels} labels (limit max_chart_labels)')
    if len(result.series) > limits.max_chart_series:
        _fail(f'More than {limits.max_chart_series} series (limit max_chart_series)')
    return sum(len(s.values) for s in result.series)


def _spec_too_large(limits: FigureLimits) -> typing.NoReturn:
    _fail(f'The spec has more than {limits.max_chart_spec_bytes} bytes '
          f'(limit max_chart_spec_bytes)')


def _reject_constant(name: str):
    _fail(f'{name} is not allowed')


def _is_missing(value) -> bool:
    return value is None or isinstance(value, jinja2.Undefined)


def _optional_str(spec: dict, key: str) -> str | None:
    value = spec.get(key)
    if _is_missing(value):
        return None
    if not isinstance(value, str):
        _fail(f'"{key}" must be a string')
    return value


def _optional_bool(spec: dict, key: str) -> bool | None:
    value = spec.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        _fail(f'"{key}" must be true or false')
    return value


def _number(value, where: str) -> float | None:
    if _is_missing(value):
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        _fail(f'{where} must be a number or null, not {type(value).__name__}')
    result = float(value)
    if not math.isfinite(result):
        _fail(f'{where} is {value}, NaN and Infinity are not allowed')
    return result


def _date(value, where: str) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not _DATE.match(value):
        _fail(f'{where} must be a date as YYYY-MM-DD, not "{value}"')
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        _fail(f'{where} is not a valid date: "{value}"')


def _list(value, key: str) -> list:
    if not isinstance(value, list | tuple):
        _fail(f'"{key}" must be a list')
    return list(value)


def _size(value, limits: FigureLimits) -> tuple[float, float]:
    if value is None:
        return DEFAULT_SIZE
    if not isinstance(value, dict):
        _fail('"size" must be an object with "width" and "height"')
    for key in value:
        if key not in ('width', 'height', 'unit'):
            _fail(f'Unknown key "{key}" in "size"')
    unit = value.get('unit', 'px')
    if unit not in SIZE_UNITS:
        _fail(f'Unknown size unit "{unit}", use one of: {", ".join(SIZE_UNITS)}')
    width = _number(value.get('width'), '"size.width"')
    height = _number(value.get('height'), '"size.height"')
    if width is None or height is None or width <= 0 or height <= 0:
        _fail('"size" needs a positive "width" and "height"')
    inches = (width * SIZE_UNITS[unit], height * SIZE_UNITS[unit])
    if max(inches) * DPI > limits.max_size_px:
        _fail(f'The chart is larger than {limits.max_size_px} px (limit max_size_px)')
    return inches


def _colors(value) -> list[str] | None:
    if value is None:
        return None
    colors = _list(value, 'colors')
    for index, color in enumerate(colors):
        if not isinstance(color, str):
            _fail(f'Color {index} must be a string')
    return colors


def _value_labels(value, chart_type: str) -> bool | str:
    if isinstance(value, bool):
        return value
    if value == 'percent':
        if chart_type not in PERCENT_TYPES:
            _fail(f'"valueLabels": "percent" is only for {", ".join(PERCENT_TYPES)}')
        return value
    _fail('"valueLabels" must be true, false or "percent"')


def _labels(value, chart_type: str) -> list:
    labels = _list(value, 'labels')
    result = []
    for index, label in enumerate(labels):
        if isinstance(label, bool) or not isinstance(label, str | numbers.Real):
            _fail(f'Label {index} must be a string or a number')
        result.append(label)
    if chart_type in ('line', 'scatter'):
        if result and all(isinstance(x, numbers.Real) for x in result):
            return [_number(x, f'Label {i}') for i, x in enumerate(result)]
        if any(isinstance(x, str) and _DATE.match(x) for x in result):
            return [_date(x, f'Label {i}') for i, x in enumerate(result)]
    return [_short(str(x)) for x in result]


def _series(value, size: int, chart_type: str) -> list[Series]:
    result = [_one_series(index, item, size, chart_type)
              for index, item in enumerate(_list(value, 'series'))]
    if chart_type in PIE_TYPES and len(result) != 1:
        _fail(f'A {chart_type} chart takes exactly one series')
    return result


def _one_series(index: int, item, size: int, chart_type: str) -> Series:
    if not isinstance(item, dict):
        _fail(f'Series {index} must be an object with "name" and "values"')
    for key in item:
        if key not in ('name', 'values'):
            _fail(f'Unknown key "{key}" in series {index}')
    name = item.get('name')
    name = f'Series {index + 1}' if _is_missing(name) else _short(str(name))
    if 'values' not in item:
        _fail(f'Series "{name}" has no "values"')
    values = _list(item['values'], f'series "{name}" values')
    if len(values) != size:
        _fail(f'Series "{name}" has {len(values)} values for {size} labels')
    result = [_number(v, f'Series "{name}" value {i}') for i, v in enumerate(values)]
    if chart_type in PIE_TYPES:
        for i, number in enumerate(result):
            if number is not None and number < 0:
                _fail(f'Series "{name}" value {i} is negative, not allowed in {chart_type}')
    return Series(name, result)


def _tasks(value) -> list[Task]:
    result = []
    for index, item in enumerate(_list(value, 'tasks')):
        if not isinstance(item, dict):
            _fail(f'Task {index} must be an object')
        label = item.get('label')
        if not isinstance(label, str):
            _fail(f'Task {index} needs a "label" string')
        for key in item:
            if key not in ('label', 'start', 'end', 'group'):
                _fail(f'Unknown key "{key}" in task "{label}"')
        start = None if _is_missing(item.get('start')) \
            else _date(item['start'], f'Task "{label}" start')
        end = None if _is_missing(item.get('end')) \
            else _date(item['end'], f'Task "{label}" end')
        if start is not None and end is not None and end < start:
            _fail(f'Task "{label}" ends before it starts')
        group = item.get('group')
        result.append(Task(_short(label), start, end,
                           None if _is_missing(group) else _short(str(group))))
    return result


def _milestones(value) -> list[tuple[str, dt.date]]:
    result = []
    for index, item in enumerate(_list(value, 'milestones')):
        if not isinstance(item, dict) or not isinstance(item.get('label'), str):
            _fail(f'Milestone {index} must be an object with "label" and "date"')
        for key in item:
            if key not in ('label', 'date'):
                _fail(f'Unknown key "{key}" in milestone "{item["label"]}"')
        result.append((_short(item['label']),
                       _date(item.get('date'), f'Milestone "{item["label"]}" date')))
    return result


def _reference_lines(value, spec: ChartSpec) -> list[ReferenceLine]:
    result = []
    for index, item in enumerate(_list(value, 'referenceLines')):
        if not isinstance(item, dict):
            _fail(f'Reference line {index} must be an object')
        for key in item:
            if key not in ('axis', 'value', 'label'):
                _fail(f'Unknown key "{key}" in reference line {index}')
        axis = item.get('axis', 'y')
        if axis not in ('x', 'y'):
            _fail(f'Reference line {index}: "axis" must be "x" or "y"')
        where = f'Reference line {index} value'
        if spec.type == 'timeline' or (axis == 'x' and spec.date_labels):
            line_value: float | dt.date = _date(item.get('value'), where)
        else:
            number = _number(item.get('value'), where)
            if number is None:
                _fail(f'{where} is missing')
            line_value = number
        label = item.get('label')
        result.append(ReferenceLine(axis, line_value, None if _is_missing(label) else str(label)))
    return result


# Rendering

def render(spec: typing.Any, fmt: str, *, limits: FigureLimits,
           font_dir: pathlib.Path | None) -> bytes:
    matplotlib = require('matplotlib', 'charts')
    chart = parse_spec(spec, limits)
    from matplotlib.figure import Figure  # noqa: PLC0415 (optional dependency)
    families = _register_fonts(str(font_dir)) if font_dir else []
    rc = {
        'svg.fonttype': 'path',
        'svg.hashsalt': 'dsw-chart',
        'axes.spines.top': False,
        'axes.spines.right': False,
        'font.family': [*families, 'DejaVu Sans'],
    }
    if chart.colors:
        try:
            rc['axes.prop_cycle'] = matplotlib.cycler(color=chart.colors)
        except ValueError as e:
            _fail(f'Invalid "colors": {e}')
    with matplotlib.rc_context(rc):
        figure = Figure(figsize=chart.size, dpi=DPI, layout='constrained')
        ax = figure.add_subplot()
        note = None
        if _is_empty(chart):
            _draw_empty(ax, chart)
        else:
            note = _DRAWERS[chart.type](ax, chart)
            _draw_reference_lines(ax, chart)
            if chart.x_label:
                ax.set_xlabel(chart.x_label)
            if chart.y_label:
                ax.set_ylabel(chart.y_label)
        if chart.title:
            # room for the labels of vertical reference lines, printed above the plot
            labelled = any(line.label and line.axis != 'y' for line in chart.reference_lines)
            ax.set_title(chart.title, pad=18 if labelled else 6)
        if note:
            figure.supxlabel(note, fontsize='small', color='#555555')
        output = io.BytesIO()
        figure.savefig(output, format=fmt, dpi=DPI, metadata=_METADATA[fmt])
    return output.getvalue()


_METADATA: dict[str, dict] = {
    'svg': {'Date': None, 'Creator': None},
    'png': {'Software': None},
    'pdf': {'CreationDate': None, 'Creator': None, 'Producer': None},
}


@functools.cache
def _register_fonts(font_dir: str) -> list[str]:
    from matplotlib import font_manager  # noqa: PLC0415 (optional dependency)
    families = []
    for path in sorted(pathlib.Path(font_dir).glob('*.[ot]tf')):
        if 'emoji' in path.name.lower():
            continue  # colour bitmap fonts cannot be drawn
        font_manager.fontManager.addfont(str(path))
        name = font_manager.FontProperties(fname=str(path)).get_name()
        if name not in families:
            families.append(name)
    # sans-serif first, as for the rest of the document
    return sorted(families, key=lambda name: (name not in FONT_FAMILY, name))


def _is_empty(chart: ChartSpec) -> bool:
    if chart.type == 'timeline':
        return not any(t.start and t.end for t in chart.tasks) and not chart.milestones
    if not chart.labels or all(v is None for s in chart.series for v in s.values):
        return True
    if chart.type in PIE_TYPES:
        return sum(v or 0 for v in chart.series[0].values) == 0
    return False


def _draw_empty(ax, chart: ChartSpec):
    ax.set_axis_off()
    ax.text(0.5, 0.5, chart.empty_text, ha='center', va='center',
            transform=ax.transAxes, color='#777777', fontsize='large')


def _format(value: float) -> str:
    return str(int(value)) if value.is_integer() else f'{value:g}'


def _nan(values: list[float | None]) -> list[float]:
    return [math.nan if v is None else v for v in values]


def _color(chart: ChartSpec, index: int):
    return chart.colors[index % len(chart.colors)] if chart.colors else f'C{index % 10}'


def _show_legend(chart: ChartSpec, default: bool) -> bool:
    return default if chart.legend is None else chart.legend


def _legend_below(figure):
    """A legend under the plot, where it covers no bars, in as many columns as fit."""
    legend = figure.legend(loc='outside lower center')
    columns = int(figure.bbox.width // legend.get_window_extent().width)
    if columns > 1:
        legend.remove()
        figure.legend(loc='outside lower center', ncols=columns)


def _draw_bars(ax, chart: ChartSpec):
    horizontal = chart.type == 'barh'
    stacked = chart.type == 'stacked-bar'
    positions = list(range(len(chart.labels)))
    width = 0.8 if stacked else 0.8 / len(chart.series)
    bottoms = [0.0] * len(positions)
    totals = [sum(s.values[i] or 0 for s in chart.series) for i in positions]
    for index, series in enumerate(chart.series):
        values = _nan(series.values)
        if stacked:
            where = positions
            offset = {'bottom': list(bottoms)}
        else:
            where = [p - 0.4 + width * (index + 0.5) for p in positions]
            offset = {}
        draw = ax.barh if horizontal else ax.bar
        if horizontal:
            offset = {'left': offset['bottom']} if offset else {}
        bars = draw(where, values, width, label=series.name, color=_color(chart, index), **offset)
        if stacked:
            bottoms = [b + (v or 0) for b, v in zip(bottoms, series.values, strict=True)]
        if chart.value_labels:
            ax.bar_label(bars, labels=_bar_texts(chart, series, totals),
                         label_type='center' if stacked else 'edge')
    # a gap has no bar to make room for its label; before the ticks, which fix the limits
    ends = [(-0.4, -0.4), (positions[-1] + 0.4, positions[-1] + 0.4)]
    ax.update_datalim(ends, updatex=not horizontal, updatey=horizontal)
    if horizontal:
        ax.set_yticks(positions, chart.labels)
        ax.invert_yaxis()
    else:
        ax.set_xticks(positions, chart.labels)
    if _show_legend(chart, len(chart.series) > 1):
        _legend_below(ax.figure)


def _bar_texts(chart: ChartSpec, series: Series, totals: list[float]) -> list[str]:
    texts = []
    for value, total in zip(series.values, totals, strict=True):
        if value is None or (value == 0 and chart.type == 'stacked-bar'):
            texts.append('')  # a gap has no value to print, an empty segment no room
        elif chart.value_labels == 'percent':
            texts.append(f'{value / total * 100:.0f}%' if total else '')
        else:
            texts.append(_format(value))
    return texts


def _x_values(chart: ChartSpec) -> list:
    if chart.date_labels or chart.numeric_labels:
        return chart.labels
    return list(range(len(chart.labels)))


def _draw_points(ax, chart: ChartSpec):
    xs = _x_values(chart)
    for index, series in enumerate(chart.series):
        color = _color(chart, index)
        if chart.type == 'line':
            ax.plot(xs, _nan(series.values), marker='o', label=series.name, color=color)
        else:
            points = [(x, v) for x, v in zip(xs, series.values, strict=True) if v is not None]
            ax.scatter([p[0] for p in points], [p[1] for p in points], label=series.name,
                       color=color)
        if chart.value_labels:
            for x, value in zip(xs, series.values, strict=True):
                if value is not None:
                    ax.annotate(_format(value), (x, value), textcoords='offset points',
                                xytext=(0, 5), ha='center', fontsize='small')
    if not (chart.date_labels or chart.numeric_labels):
        ax.set_xticks(xs, chart.labels)
    if chart.date_labels:
        _date_axis(ax)
    if _show_legend(chart, len(chart.series) > 1):
        ax.legend()


def _draw_pie(ax, chart: ChartSpec):
    pairs = [(label, value) for label, value in zip(chart.labels, chart.series[0].values,
                                                    strict=True) if value]
    labels = [p[0] for p in pairs]
    values = [p[1] for p in pairs]
    total = sum(values)
    legend = _show_legend(chart, False)
    autopct = None
    if chart.value_labels == 'percent':
        autopct = '%1.0f%%'
    elif chart.value_labels:
        def autopct(pct):
            return _format(round(pct * total / 100, 6))
    colors = [_color(chart, i) for i in range(len(values))]
    result = ax.pie(values, labels=None if legend else labels, colors=colors, autopct=autopct,
                    startangle=90, counterclock=False,
                    wedgeprops={'width': 0.4} if chart.type == 'donut' else None,
                    pctdistance=0.8 if chart.type == 'donut' else 0.6)
    if chart.type == 'donut' and chart.center_text:
        ax.text(0, 0, chart.center_text, ha='center', va='center', fontsize='x-large')
    ax.set_aspect('equal')
    if legend:
        # a legend of the figure, as the layout makes room for it
        ax.figure.legend(result[0], labels, loc='outside right center')


def _draw_timeline(ax, chart: ChartSpec) -> str | None:
    dates = require('matplotlib.dates', 'charts')
    shown = [t for t in chart.tasks if t.start and t.end]
    left_out = [t.label for t in chart.tasks if not (t.start and t.end)]
    groups: dict[str | None, int] = {}
    for task in shown:
        groups.setdefault(task.group, len(groups))
    labelled = set()
    for row, task in enumerate(shown):
        start = dates.date2num(task.start)
        days = (typing.cast('dt.date', task.end)
                - typing.cast('dt.date', task.start)).days
        group = groups[task.group]
        label = task.group if task.group is not None and task.group not in labelled else None
        labelled.add(task.group)
        # the end date is included
        ax.barh(row, days + 1, left=start, height=0.6, color=_color(chart, group), label=label)
    for label, date in chart.milestones:
        x = dates.date2num(date)
        ax.axvline(x, color='#444444', linestyle=':', linewidth=1)
        ax.plot([x], [-0.7], marker='D', color='#444444', clip_on=False)
        ax.annotate(label, (x, -0.7), textcoords='offset points', xytext=(6, 0), va='center',
                    fontsize='small', annotation_clip=False)
    ax.set_yticks(range(len(shown)), [t.label for t in shown])
    ax.set_ylim(len(shown) - 0.5, -1)
    _date_axis(ax)
    if _show_legend(chart, any(g is not None for g in groups)):
        ax.legend()
    if left_out:
        return f'Without start or end: {", ".join(left_out)}'
    return None


def _date_axis(ax):
    dates = require('matplotlib.dates', 'charts')
    locator = dates.AutoDateLocator()
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(dates.ConciseDateFormatter(locator))


def _draw_reference_lines(ax, chart: ChartSpec):
    dates = require('matplotlib.dates', 'charts')
    for line in chart.reference_lines:
        value = dates.date2num(line.value) if isinstance(line.value, dt.date) else line.value
        if line.axis == 'y':
            ax.axhline(value, color='#555555', linestyle='--', linewidth=1)
            if line.label:
                ax.text(1, value, line.label, transform=ax.get_yaxis_transform(), ha='right',
                        va='bottom', fontsize='small', color='#555555')
        else:
            ax.axvline(value, color='#555555', linestyle='--', linewidth=1)
            if line.label:
                ax.text(value, 1, line.label, transform=ax.get_xaxis_transform(), ha='center',
                        va='bottom', fontsize='small', color='#555555')


_DRAWERS: dict[str, typing.Callable] = {
    'bar': _draw_bars,
    'barh': _draw_bars,
    'stacked-bar': _draw_bars,
    'line': _draw_points,
    'scatter': _draw_points,
    'pie': _draw_pie,
    'donut': _draw_pie,
    'timeline': _draw_timeline,
}
