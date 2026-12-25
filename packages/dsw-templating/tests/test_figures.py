import importlib.util
import io
import json
import pathlib
import re
import shutil
import sys
import zipfile

import markupsafe
import pytest

from dsw.templating import (
    DocumentFile,
    FigureLimits,
    FigureSettings,
    FileFormats,
    MissingExtraError,
    RenderSettings,
    ToolSettings,
)
from dsw.templating.figures import FigureError, Figures, d2_escape, dot_escape
from dsw.templating.figures import d2 as d2_module
from dsw.templating.figures import graphviz as graphviz_module
from dsw.templating.figures.chart import _bar_texts, parse_spec
from dsw.templating.figures.sanitize import sanitize_svg
from dsw.templating.figures.svg import wrap
from dsw.templating.process import ProcessError, run_process
from dsw.templating.steps import FormatStepError
from dsw.templating.steps.figures import ChartStep, GraphvizStep


FONTS = pathlib.Path(__file__).parents[2] / 'dsw-document-worker' / 'resources' / 'fonts'

needs_dot = pytest.mark.skipif(shutil.which('dot') is None, reason='Graphviz is not installed')
needs_d2 = pytest.mark.skipif(shutil.which('d2') is None, reason='d2 is not installed')
needs_rsvg = pytest.mark.skipif(shutil.which('rsvg-convert') is None,
                                reason='rsvg-convert is not installed')
needs_pandoc = pytest.mark.skipif(shutil.which('pandoc') is None, reason='Pandoc is not installed')
needs_matplotlib = pytest.mark.skipif(importlib.util.find_spec('matplotlib') is None,
                                      reason='matplotlib is not installed')


@pytest.fixture
def figures() -> Figures:
    return Figures(FigureSettings(font_dir=FONTS))


@pytest.fixture
def render(make_template, tmp_path):
    """Render a Jinja source with the given steps after it, return the document."""
    def make(source: str, *steps: dict, settings: RenderSettings | None = None) -> DocumentFile:
        (tmp_path / 'root.j2').write_text(source, encoding='utf-8')
        format_ = {
            'uuid': 'f', 'name': 'F',
            'steps': [{'name': 'jinja', 'options': {'template': 'root.j2'}}, *steps],
        }
        kwargs = {'settings': settings} if settings else {}
        return make_template(tmp_path, formats=[format_], **kwargs).render('f', {})
    return make


def _html(document: DocumentFile) -> str:
    return document.content.decode('utf-8')


# Subprocess helper

def test_process_output_cap_stops_the_process(tmp_path):
    script = 'import sys\nwhile True: sys.stdout.write("x" * 65536)'
    with pytest.raises(ProcessError, match='more than 100000 bytes of output'):
        run_process([sys.executable, '-c', script], workdir=str(tmp_path), input_data=b'',
                    timeout=30, max_output=100_000)


def test_process_that_never_reads_stdin_still_times_out(tmp_path):
    with pytest.raises(ProcessError, match='time limit of 1 seconds'):
        run_process([sys.executable, '-c', 'import time; time.sleep(60)'],
                    workdir=str(tmp_path), input_data=b'x' * 10_000_000, timeout=1)


def test_missing_renderer_is_named(tmp_path):
    figures = Figures(FigureSettings(graphviz=ToolSettings([str(tmp_path / 'no-dot')])))
    with pytest.raises(FigureError, match='graphviz: Executable ".*no-dot" not found'):
        figures.graphviz('digraph { a }')


@pytest.mark.skipif(sys.platform == 'win32', reason='a shell script as the renderer')
def test_renderer_timeout_names_the_tool_and_removes_its_directory(tmp_path, figures):
    script = tmp_path / 'slow-dot'
    marker = tmp_path / 'workdir'
    script.write_text(f'#!/bin/sh\npwd > {marker}\nsleep 60\n', encoding='utf-8')
    script.chmod(0o755)
    figures.settings.graphviz.command = [str(script)]
    figures.settings.graphviz.timeout = 1
    with pytest.raises(FigureError, match='graphviz: Exceeded the time limit of 1 seconds'):
        figures.graphviz('digraph { a }')
    assert not pathlib.Path(marker.read_text().strip()).exists()


# Graphviz

@needs_dot
def test_graphviz_filter_prints_accessible_inline_svg(render):
    html = _html(render('<figure>{{ "digraph { a -> b }"|graphviz(alt="A to B", title="T") }}'
                        '</figure>'))
    assert html.startswith('<figure><svg ')
    assert 'role="img"' in html and 'aria-label="A to B"' in html and '<title>T</title>' in html


@needs_dot
def test_graphviz_png_is_an_img_with_alt(render):
    html = _html(render('{{ "digraph { a }"|graphviz(format="png", alt="One node") }}'))
    assert re.fullmatch(r'<img src="data:image/png;base64,[^"]+" alt="One node">', html)


@needs_dot
def test_graphviz_syntax_error_fails_with_the_tool_message(render):
    with pytest.raises(FormatStepError, match=r'FigureError\n- graphviz: Failed to execute.*syntax'):
        render('{{ "digraph { a -> }"|graphviz }}')


@needs_dot
def test_dot_escape_keeps_replies_literal(render):
    reply = 'x" -> "evil"; y [label="<&>{\nnew line\\'
    html = _html(render(f'{{% set r = {json.dumps(reply)} %}}'
                        '{% set src %}digraph { "{{ r|dot_escape }}" }{% endset %}{{ src|graphviz }}'))
    assert html.count('class="node"') == 1
    assert '&lt;&amp;&gt;{' in html


def test_dot_escape():
    assert dot_escape('a"b\\c\nd') == 'a\\"b\\\\c\\nd'


def test_escapes_take_the_text_of_markup():
    # a macro's output is Markup, its replies already HTML-escaped
    html = markupsafe.Markup('&lt;/div&gt; &amp; "q"')
    assert dot_escape(html) == '</div> & \\"q\\"'
    assert d2_escape(html) == '</div> & \\"q\\"'


@pytest.mark.parametrize('source', [
    'digraph { a [image="/etc/hosts"] }',
    'digraph { a [image="../../secret.png"] }',
    'digraph { a ["image"="https://example.com/x.png"] }',
    'digraph { a [shape=epsf, shapefile="/etc/hosts"] }',
    'digraph { imagepath="/etc"; a }',
    'digraph { fontpath="/etc"; a }',
    'digraph { graph [fontnames=svg] }',
    'digraph { stylesheet="https://example.com/x.css" }',
    'digraph { a [fontname="/etc/hosts"] }',
    'digraph { a [label=<<TABLE><TR><TD><IMG SRC="/etc/hosts"/></TD></TR></TABLE>>] }',
    'digraph { _background="I 0 0 9 9 10 -/etc/hosts" }',
    # other ways to write the name of the attribute
    'digraph { a ["i" + /* c */ "ma" + "ge"="/etc/hosts"] }',
    'digraph { a ["im\\\nage"="/etc/hosts"] }',
    'digraph { a ["im\\\r\nage"="/etc/hosts"] }',
    'digraph { a [<image>="/etc/hosts"] }',
    'digraph { a ["image\0"="/etc/hosts"] }',
    'digraph { a [\n# comment\rimage="/etc/hosts"\n] }',
])
def test_graphviz_file_references_are_refused_before_the_tool_runs(source, figures, monkeypatch):
    monkeypatch.setattr('dsw.templating.figures.service.run_tool', pytest.fail)
    with pytest.raises(FigureError, match='graphviz: .*not allowed'):
        figures.graphviz(source)


@pytest.mark.parametrize('source', [
    'digraph { a [label="image=/etc/hosts"] }',
    '// image="/etc/hosts"\ndigraph { a }',
    'digraph { a [label=<<B>image</B>>] }',
    'digraph { a [label="ima" + "ge"] }',
])
def test_graphviz_mentions_in_text_are_allowed(source):
    graphviz_module.check_source(source)


def test_graphviz_unknown_engine(figures):
    with pytest.raises(FigureError, match='Unknown engine "sh"'):
        figures.graphviz('digraph { a }', engine='sh')


def test_graphviz_filter_refuses_pdf(figures):
    with pytest.raises(FigureError, match='Unknown format "pdf"'):
        figures.graphviz('digraph { a }', fmt='pdf')


# d2

@needs_d2
def test_d2_filter_renders_svg_and_png(figures):
    assert '<svg ' in figures.d2('a -> b').svg
    assert figures.d2('a -> b', fmt='png').data.startswith(b'\x89PNG')


@needs_d2
def test_d2_escape_keeps_replies_literal(figures):
    reply = 'q "b" ${x} back\\slash -> {z} #h'
    figure = figures.d2(f'vars: {{x: SUBST}}\n"{d2_escape(reply)}"')
    assert 'SUBST' not in figure.svg
    assert figure.svg.count('class="shape"') == 1


def test_d2_escape():
    assert d2_escape('a"b\\c$d\ne') == 'a\\"b\\\\c\\$d\\ne'


@pytest.mark.parametrize('source', [
    '...@/etc/hosts',
    'a: @../secret',
    'a: {icon: /etc/hosts}',
    'a: {icon: https://example.com/x.svg}',
    'a.icon: ../x.png',
    'a: {"icon": https://example.com/x.svg}',
    'a: {shape: image; icon: x.png}',
])
def test_d2_file_and_url_references_are_refused_before_the_tool_runs(source, figures,
                                                                      monkeypatch):
    monkeypatch.setattr('dsw.templating.figures.service.run_tool', pytest.fail)
    with pytest.raises(FigureError, match='d2: .*not allowed'):
        figures.d2(source)


def test_d2_mentions_in_strings_are_allowed():
    d2_module.check_source('"icon: x" -> "a: @b"')


def test_d2_options_are_validated(figures):
    with pytest.raises(FigureError, match='Invalid layout'):
        figures.d2('a', layout='--allow-local-files=true')


# Charts

MINIMAL_SPECS = [
    {'type': t, 'labels': ['a', 'b'], 'series': [{'name': 's', 'values': [1, 2]}]}
    for t in ('bar', 'barh', 'stacked-bar', 'line', 'scatter', 'pie', 'donut')
] + [{'type': 'timeline', 'tasks': [{'label': 't', 'start': '2025-01-01', 'end': '2025-02-01'}]}]


@needs_matplotlib
@pytest.mark.parametrize('spec', MINIMAL_SPECS, ids=lambda s: s['type'])
def test_every_chart_type_renders_from_a_minimal_spec(spec, figures):
    assert figures.chart(spec).svg.startswith('<svg ')
    assert figures.chart(spec, fmt='png').data.startswith(b'\x89PNG')


@needs_matplotlib
def test_chart_filter_takes_a_dict_and_a_json_string(render):
    html = _html(render(
        '{% set spec = {"type": "bar", "labels": ["a"], "series": [{"values": [1]}]} %}'
        '{{ spec|chart(alt="Sizes") }}{{ spec|tojson|chart }}'))
    assert html.count('<svg ') == 2 and 'aria-label="Sizes"' in html


@needs_matplotlib
@pytest.mark.parametrize(('spec', 'message'), [
    ({'type': 'bar', 'labels': ['a'], 'series': [], 'colour': 'red'}, 'Unknown key "colour"'),
    ({'type': 'bar', 'labels': ['a'], 'series': [{'name': 's', 'values': [1, 2]}]},
     'Series "s" has 2 values for 1 labels'),
    ({'type': 'line', 'labels': ['2025-13-01'], 'series': [{'values': [1]}]},
     'Label 0 is not a valid date'),
    ('{"type": "bar", "labels": ["a"], "series": [{"values": [NaN]}]}', 'NaN is not allowed'),
    ({'type': 'bar', 'labels': ['a'], 'series': [{'name': 's', 'values': [float('inf')]}]},
     'Series "s" value 0 is inf'),
    ({'type': 'pie', 'labels': ['a'], 'series': [{'name': 's', 'values': [-1]}]},
     'Series "s" value 0 is negative'),
    ({'type': 'timeline', 'tasks': [{'label': 'T', 'start': '2025-02-01', 'end': '2025-01-01'}]},
     'Task "T" ends before it starts'),
    ({'type': 'timeline', 'tasks': [{'label': 'T', 'start': '1/2/2025'}]},
     'Task "T" start must be a date'),
    ({'type': 'bar', 'labels': ['a'], 'series': [{'values': ['1']}]}, 'must be a number'),
    ({'type': 'bar', 'labels': ['a'], 'series': [], 'valueLabels': 'percent'},
     '"percent" is only for'),
    ({'type': 'pie', 'labels': ['a'], 'series': []}, 'exactly one series'),
    ({'type': 'radar'}, 'Unknown type "radar"'),
])
def test_invalid_chart_spec_fails_naming_the_problem(spec, message, figures):
    with pytest.raises(FigureError, match=f'chart: .*{re.escape(message)}'):
        figures.chart(spec)


@pytest.mark.parametrize(('limit', 'spec'), [
    ('max_chart_labels', {'type': 'bar', 'labels': list('abc'), 'series': []}),
    ('max_chart_series', {'type': 'bar', 'labels': ['a'],
                          'series': [{'values': [1]}] * 3}),
    ('max_chart_points', {'type': 'bar', 'labels': ['a', 'b'],
                          'series': [{'values': [1, 2]}] * 2}),
    ('max_size_px', {'type': 'bar', 'labels': [], 'series': [],
                     'size': {'width': 30, 'height': 1, 'unit': 'in'}}),
    ('max_chart_spec_bytes', {'type': 'bar', 'labels': ['x' * 1000], 'series': []}),
])
def test_chart_limits(limit, spec):
    limits = FigureLimits(max_chart_labels=2, max_chart_series=2, max_chart_points=3,
                          max_size_px=1000, max_chart_spec_bytes=500)
    with pytest.raises(FigureError, match=f'limit {limit}'):
        parse_spec(spec, limits)


def test_null_is_a_gap_never_zero():
    spec = parse_spec({'type': 'bar', 'labels': ['a', 'b'],
                       'series': [{'values': [None, 2]}]}, FigureLimits())
    assert spec.series[0].values == [None, 2.0]


def test_chart_takes_the_text_of_markup():
    spec = parse_spec({'type': 'bar', 'labels': [markupsafe.Markup('&lt;/div&gt; &amp; co')],
                       'series': [{'values': [1]}]}, FigureLimits())
    assert spec.labels == ['</div> & co']


def test_svg_text_of_a_macro_is_escaped_once(render):
    html = _html(render('{% macro name() %}</div> & co{% endmacro %}'
                        '{% set c = svg.canvas(100, 20) %}{% do c.text(name(), x=0, y=10) %}{{ c }}'))
    assert '>&lt;/div&gt; &amp; co</tspan>' in html


def test_long_chart_labels_end_with_an_ellipsis():
    long = 'x' * 60
    spec = parse_spec({'type': 'bar', 'labels': [long, 'short'],
                       'series': [{'name': long, 'values': [1, 2]}]}, FigureLimits())
    assert spec.labels == ['x' * 39 + '\u2026', 'short']
    assert spec.series[0].name == 'x' * 39 + '\u2026'


def test_empty_stacked_segment_has_no_label():
    spec = parse_spec({'type': 'stacked-bar', 'labels': ['a', 'b'], 'valueLabels': 'percent',
                       'series': [{'values': [0, 1]}, {'values': [3, 3]}]}, FigureLimits())
    totals = [3.0, 4.0]
    assert _bar_texts(spec, spec.series[0], totals) == ['', '25%']
    assert _bar_texts(spec, spec.series[1], totals) == ['100%', '75%']


@needs_matplotlib
@pytest.mark.parametrize('spec', [
    {'type': 'bar', 'labels': [], 'series': []},
    {'type': 'line', 'labels': ['a'], 'series': [{'values': [None]}]},
    {'type': 'pie', 'labels': ['a', 'b'], 'series': [{'values': [0, 0]}]},
    {'type': 'timeline', 'tasks': []},
    {'type': 'timeline', 'tasks': [{'label': 'no dates'}]},
], ids=['no-labels', 'all-null', 'pie-zero', 'no-tasks', 'no-dated-tasks'])
def test_no_data_renders_an_empty_figure(spec, figures):
    assert '<svg ' in figures.chart({**spec, 'emptyText': 'Nothing yet'}).svg


@needs_matplotlib
def test_chart_annotations_render(figures):
    figures.chart({'type': 'stacked-bar', 'labels': ['a', 'b'], 'valueLabels': 'percent',
                   'series': [{'values': [1, None]}, {'values': [3, 4]}],
                   'referenceLines': [{'axis': 'y', 'value': 5, 'label': 'Quota'}]})
    figures.chart({'type': 'donut', 'labels': ['a', 'b'], 'series': [{'values': [1, 3]}],
                   'centerText': '4 TB', 'valueLabels': True, 'colors': ['#123456', 'red']})
    figures.chart({'type': 'timeline', 'tasks': [
        {'label': 'Collect', 'start': '2025-01-01', 'end': '2025-03-31', 'group': 'Data'},
        {'label': 'Share', 'start': '2025-04-01', 'end': '2025-05-01', 'group': 'Publish'},
        {'label': 'Archive', 'end': '2025-06-01'},
    ], 'milestones': [{'label': 'DMP', 'date': '2025-03-15'}],
        'referenceLines': [{'axis': 'x', 'value': '2025-02-01'}]})


def _drawn(monkeypatch, figures, spec):
    """The matplotlib figure of a chart, laid out as it was saved."""
    from matplotlib.figure import Figure
    drawn = []
    savefig = Figure.savefig
    monkeypatch.setattr(Figure, 'savefig', lambda self, *args, **kwargs: (
        drawn.append(self), savefig(self, *args, **kwargs)))
    figures.chart(spec)
    return drawn[0]


@needs_matplotlib
@pytest.mark.parametrize('chart_type', ['bar', 'barh', 'stacked-bar'])
@pytest.mark.parametrize('values', [[3, 4, None], [None, 4, 3], [None, 4, None]])
def test_missing_first_or_last_bar_keeps_its_room(chart_type, values, figures, monkeypatch):
    def limits(numbers):
        ax = _drawn(monkeypatch, figures, {'type': chart_type, 'labels': ['a', 'b', 'c'],
                                           'series': [{'values': numbers}]}).axes[0]
        return ax.get_ylim() if chart_type == 'barh' else ax.get_xlim()

    assert limits(values) == pytest.approx(limits([3, 4, 5]))


@needs_matplotlib
@pytest.mark.parametrize('spec', [
    {'type': 'pie', 'labels': ['Open', 'Embargoed', 'Closed'], 'series': [{'values': [5, 2, 1]}],
     'legend': True, 'size': {'width': 480, 'height': 300}},
    {'type': 'stacked-bar', 'labels': ['2026', '2027'], 'size': {'width': 480, 'height': 340},
     'series': [{'name': name, 'values': [20, 30]}
                for name in ('Staff', 'Storage and hardware', 'Services')]},
])
def test_legend_is_inside_the_figure_and_outside_the_plot(spec, figures, monkeypatch):
    figure = _drawn(monkeypatch, figures, spec)
    legend = figure.legends[0].get_window_extent()
    assert legend.x0 >= 0 and legend.y0 >= 0
    assert legend.x1 <= figure.bbox.x1 and legend.y1 <= figure.bbox.y1
    assert not legend.overlaps(figure.axes[0].get_window_extent())


@needs_matplotlib
def test_text_replies_as_chart_values(render):
    # the example of support/Figures.md
    assert '<svg ' in _html(render(
        '{{ {"type": "bar", "labels": ["A", "B", "C"], "series": [{"values": '
        '["12", "", none]|map("float", none)|list}]}|chart }}'))


@needs_matplotlib
def test_invalid_colour_fails(figures):
    with pytest.raises(FigureError, match='Invalid "colors"'):
        figures.chart({'type': 'bar', 'labels': ['a'], 'series': [{'values': [1]}],
                       'colors': ['not-a-colour']})


# The `svg` helper

SVG_EXAMPLE = '''\
{% set datasets = [{"title": "Survey <script>&\\"", "sizeGb": 40},
                   {"title": "A dataset with a really long title that wraps", "sizeGb": 90}] %}
{% set c = svg.canvas(width=600, height=30 * datasets | length, alt="Dataset sizes") %}
{% set x = svg.scale(domain=[0, 100], range=[150, 590]) %}
{% for ds in datasets %}
  {% set y = 30 * loop.index0 %}
  {% do c.text(ds.title, x=0, y=y + 16, max_width=145, max_lines=1, size=12) %}
  {% do c.rect(x=x(0), y=y + 4, width=x(ds.sizeGb) - x(0), height=20, fill='#1f77b4', rx=3) %}
{% endfor %}
<figure>{{ c }}</figure>'''


def test_svg_helper_example_renders(render):
    html = _html(render(SVG_EXAMPLE))
    assert html.count('<rect ') == 2
    assert 'Survey &lt;script&gt;&amp;"' in html and '<script' not in html
    assert '…' in html and 'aria-label="Dataset sizes"' in html


def test_svg_helper_shapes_groups_and_scales(figures):
    c = figures.svg.canvas(200, 100, background='white')
    g = c.group(translate=[10, 10], rotate=5, scale=2)
    g.circle(5, 5, 4, fill='red')
    g.ellipse(5, 5, 4, 2)
    c.line(0, 0, 10, 10, arrow_end=True, stroke='blue')
    c.polyline([[0, 0], [1, 1]])
    c.polygon([[0, 0], [1, 1], [0, 1]])
    c.path('M0 0 L10 10 Z', stroke_width=2)
    band = figures.svg.band(['a', 'b'], [0, 100])
    assert band('b') == pytest.approx(52.5) and band.bandwidth == pytest.approx(45)
    svg = c.svg
    assert 'marker-end="url(#f' in svg and '<g transform="translate(10 10)' in svg


def test_svg_helper_refuses_unknown_attributes_and_bad_values(figures):
    c = figures.svg.canvas(100, 100)
    with pytest.raises(FigureError, match='Unknown attribute "onclick"'):
        c.rect(0, 0, 1, 1, onclick='x()')
    with pytest.raises(FigureError, match='"d" must be SVG path data'):
        c.path('M0 0 url(#x)')
    with pytest.raises(FigureError, match='"image" takes a PNG'):
        c.image('https://example.com/x.png', 0, 0, 1, 1)
    with pytest.raises(FigureError, match='limit max_size_px'):
        figures.svg.canvas(100_000, 100)


def test_svg_helper_limits():
    figures = Figures(FigureSettings(limits=FigureLimits(max_elements=2, max_text_length=5,
                                                         max_path_length=5)))
    c = figures.svg.canvas(10, 10)
    with pytest.raises(FigureError, match='limit max_text_length'):
        c.text('too long', 0, 0)
    with pytest.raises(FigureError, match='limit max_path_length'):
        c.path('M0 0 L1 1')
    c.rect(0, 0, 1, 1)
    c.rect(0, 0, 1, 1)
    with pytest.raises(FigureError, match='limit max_elements'):
        c.rect(0, 0, 1, 1)


def test_svg_figure_size_limit():
    figures = Figures(FigureSettings(limits=FigureLimits(max_output_bytes=200)))
    c = figures.svg.canvas(10, 10)
    for _ in range(10):
        c.rect(0, 0, 1, 1)
    with pytest.raises(FigureError, match='limit max_output_bytes'):
        str(c)


@pytest.mark.parametrize('font_dir', [FONTS, None], ids=['metrics', 'estimate'])
def test_text_wraps_within_the_width(font_dir):
    from dsw.templating.figures.svg import text_width  # noqa: PLC0415
    text = 'A dataset with a really long title, and ' + 'x' * 40
    lines = wrap(text, 100, 12, 'normal', font_dir)
    assert len(lines) > 2
    assert all(text_width(line, 12, 'normal', font_dir) <= 100 for line in lines)


@needs_rsvg
def test_svg_helper_png(figures):
    c = figures.svg.canvas(100, 50, alt='Bar')
    c.rect(0, 0, 50, 50, fill='red')
    png = c.png(scale=2)
    assert png.data.startswith(b'\x89PNG') and 'alt="Bar"' in str(png)


# Output, budget and steps

HOSTILE_SVG = b'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
  onload="x()"><script>alert(1)</script><foreignObject><div/></foreignObject>
<style>@import url(https://example.com/x.css); .a{fill:url(https://example.com/p.png);stroke:red}
.b{background:u\\72l(https://example.com)} #g{fill:url(#g)}</style>
<linearGradient id="g"/><rect fill="url(#g)" onclick="y" style="fill:url(file:///etc/passwd)"/>
<image href="file:///etc/passwd"/><image xlink:href="data:image/png;base64,AAAA"/>
<use href="https://example.com/#x"/><use href="#g"/>
<a href="javascript:alert(1)"><text>hi</text></a></svg>'''


def test_sanitizer_drops_everything_not_allowed():
    svg = sanitize_svg(HOSTILE_SVG, prefix='p-').decode()
    for forbidden in ('script', 'foreignObject', 'onload', 'onclick', '@import', 'example.com',
                      'file:', 'javascript', '<a '):
        assert forbidden not in svg
    assert '<rect fill="url(#p-g)"/>' in svg
    assert '#p-svg #p-g{fill:url(#p-g)}' in svg
    assert 'href="data:image/png;base64,AAAA"' in svg and 'href="#p-g"' in svg
    assert '<text>hi</text>' in svg


def test_svg_markup_does_not_depend_on_registered_namespaces(figures, monkeypatch):
    # WeasyPrint registers the empty prefix when it is imported, after dsw.templating
    import xml.etree.ElementTree as ET  # noqa: PLC0415, S405
    monkeypatch.setattr(ET, '_namespace_map', {**ET._namespace_map})
    ET.register_namespace('', '')
    svg = figures.svg.canvas(10, 10).svg
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg"') and 'ns0' not in svg


def test_sanitizer_flattens_a_nested_svg_and_drops_masks():
    # the shape of d2's output, which WeasyPrint drew as one black dot
    svg = sanitize_svg(
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 30 20">'
        b'<svg class="d2" width="30" height="20" viewBox="-5 -5 30 20">'
        b'<mask id="m"><rect fill="white"/></mask><g mask="url(#m)"><rect/></g></svg></svg>',
        prefix='p-').decode()
    assert svg == ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-5 -5 30 20" width="30" '
                   'height="20" id="p-svg" role="img"><g class="d2"><g><rect/></g></g></svg>')


def test_sanitizer_turns_label_gaps_into_a_clip_path():
    svg = sanitize_svg(
        b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0" mask="url(#m)"/>'
        b'<mask id="m"><rect x="-5" y="-5" width="30" height="20" fill="white"/>'
        b'<rect x="1" y="2" width="3" height="4" fill="black"/></mask></svg>',
        prefix='p-').decode()
    assert '<path d="M0 0" clip-path="url(#p-m)"/>' in svg
    assert ('<clipPath id="p-m"><path d="M-5 -5h30v20h-30zM1 2v4h3v-4z"/></clipPath>') in svg


@needs_d2
def test_d2_line_leaves_a_gap_for_its_label(figures):
    svg = figures.d2('a -> b: label').svg
    assert '<clipPath ' in svg and 'clip-path="url(#' in svg


def test_sanitizer_keeps_a_nested_svg_that_scales():
    svg = sanitize_svg(b'<svg xmlns="http://www.w3.org/2000/svg"><svg width="10" height="10" '
                       b'viewBox="0 0 20 20"><rect/></svg></svg>', prefix='p-').decode()
    assert '<svg width="10" height="10" viewBox="0 0 20 20"><rect/></svg>' in svg


def test_sanitizer_refuses_entities():
    with pytest.raises(FigureError, match='entity'):
        sanitize_svg(b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"/>',
                     prefix='p-')


@needs_dot
def test_two_copies_of_one_figure_do_not_share_ids(render):
    html = _html(render('{% set f = "digraph { a }" %}{{ f|graphviz }}{{ f|graphviz }}'))
    ids = re.findall(r' id="([^"]+)"', html)
    assert len(ids) == len(set(ids)) > 2


def test_figure_budget_per_document(render):
    settings = RenderSettings(figures=FigureSettings(limits=FigureLimits(max_figures=2)))
    source = '{% for i in range(N) %}{{ svg.canvas(10, 10) }}{% endfor %}'
    assert _html(render(source.replace('N', '2'), settings=settings)).count('<svg ') == 2
    with pytest.raises(FormatStepError, match='limit max_figures'):
        render(source.replace('N', '3'), settings=settings)


@needs_matplotlib
def test_figure_properties(figures):
    figure = figures.chart({'type': 'bar', 'labels': ['a'], 'series': [{'values': [1]}]})
    assert figure.content_type == 'image/svg+xml'
    assert figure.data_url.startswith('data:image/svg+xml;base64,')
    assert figure.svg == figure.data.decode()


@needs_dot
def test_graphviz_step_stores_an_svg_document(render):
    document = render('digraph { a -> b }', {'name': 'graphviz', 'options': {'format': 'svg'}})
    assert document.file_format == FileFormats.SVG
    assert document.filename('x') == 'x.svg' and document.content_type == 'image/svg+xml'
    assert document.content.startswith(b'<svg ')


@needs_matplotlib
def test_chart_step_takes_json_from_the_previous_step(render):
    document = render('{"type": "pie", "labels": ["a"], "series": [{"values": [1]}]}',
                      {'name': 'chart', 'options': {'format': 'pdf'}})
    assert document.file_format == FileFormats.PDF and document.content.startswith(b'%PDF')


def test_figure_step_cannot_be_first(make_template, tmp_path):
    step = ChartStep(make_template(tmp_path), {})
    with pytest.raises(FormatStepError, match='cannot be first'):
        step.execute_first({})


def test_figure_step_unknown_format(make_template, tmp_path):
    with pytest.raises(FormatStepError, match='Unknown format "gif"'):
        GraphvizStep(make_template(tmp_path), {'format': 'gif'})


# End to end

@needs_matplotlib
@needs_dot
@needs_d2
def test_figures_in_a_pdf(render):
    try:
        import weasyprint  # noqa: PLC0415
    except (ImportError, OSError):  # OSError: Pango is missing
        pytest.skip('WeasyPrint cannot be loaded')
    source = ('<html><body>{{ "digraph { a -> b }"|graphviz }}{{ "x -> y"|d2 }}'
              '{{ {"type": "bar", "labels": ["a"], "series": [{"values": [1]}]}|chart }}'
              '{{ svg.canvas(10, 10) }}</body></html>')
    document = render(source, {'name': 'weasyprint', 'options': {}})
    assert document.content.startswith(b'%PDF')
    # every figure is drawn as SVG, not left as unknown HTML elements
    pages = weasyprint.HTML(string=_html(render(source))).render().pages
    replaced = [box for page in pages for box in page._page_box.descendants()  # noqa: SLF001
                if type(box).__name__ == 'InlineReplacedBox']
    assert len(replaced) == 4


@needs_dot
@needs_pandoc
@needs_rsvg
def test_png_figures_in_a_word_document(render):
    document = render(
        '<html><body><p>{{ "digraph { a -> b }"|graphviz(format="png", alt="Graph") }}</p>'
        '{% set c = svg.canvas(100, 20) %}{% do c.text("Label", 0, 15) %}'
        '<p>{{ c.png(scale=2) }}</p></body></html>',
        {'name': 'pandoc', 'options': {'from': 'html', 'to': 'docx'}})
    with zipfile.ZipFile(io.BytesIO(document.content)) as docx:
        media = [name for name in docx.namelist() if name.startswith('word/media/')]
    assert len(media) == 2


def test_chart_without_extra_fails_clearly(monkeypatch, figures):
    monkeypatch.setitem(sys.modules, 'matplotlib', None)
    with pytest.raises(MissingExtraError, match=r'install dsw-templating\[charts\]'):
        figures.chart({'type': 'bar', 'labels': [], 'series': []})
