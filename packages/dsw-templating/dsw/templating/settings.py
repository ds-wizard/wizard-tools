"""Everything a rendering needs to know about its environment.

The caller (e.g. the document worker) maps its own configuration onto these;
the library never reads configuration files or environment variables itself.
"""
from __future__ import annotations

import dataclasses
import importlib.resources
import pathlib

from .paths import inside


def bundled_pandoc_filters() -> pathlib.Path:
    """Directory with the Pandoc filters shipped with this package."""
    resource = importlib.resources.files('dsw.templating') / 'resources' / 'pandoc' / 'filters'
    return pathlib.Path(str(resource))


@dataclasses.dataclass
class SecuritySettings:
    """Which URLs may be fetched while rendering (see `UrlPolicy`)."""
    allow_external_resources: bool = True
    allow_private_network: bool = False
    allowed_hosts: list[str] = dataclasses.field(default_factory=list)
    allowed_paths: list[str] = dataclasses.field(default_factory=list)
    max_redirects: int = 3


@dataclasses.dataclass
class PandocSettings:
    command: list[str] = dataclasses.field(default_factory=lambda: ['pandoc', '--standalone'])
    timeout: float | None = None
    #: searched in order for a filter name, the first directory having it wins
    filter_dirs: list[pathlib.Path] = dataclasses.field(
        default_factory=lambda: [bundled_pandoc_filters()],
    )
    templates_dir: pathlib.Path | None = None
    #: SHA-256 (lowercase) of the Lua filters that templates may bring with them
    approved_lua_filters: frozenset[str] = frozenset()
    #: runs them without approval, only for templates trusted by the person rendering them
    allow_any_lua_filter: bool = False
    lua_filter_refusal: str = (
        'Lua filter "{name}" is not approved on this server. '
        'Ask the server administrator to review it (SHA-256: {sha256}).'
    )

    def filter_path(self, name: str) -> pathlib.Path | None:
        for filter_dir in self.filter_dirs:
            path = inside(filter_dir, name)
            if path.is_file():
                return path
        return None

    def template_path(self, name: str) -> pathlib.Path | None:
        if self.templates_dir is None:
            return None
        path = inside(self.templates_dir, name)
        return path if path.is_file() else None


@dataclasses.dataclass
class RequestsSettings:
    """HTTP requests from Jinja templates (the `requests` global)."""
    enabled: bool = False
    limit: int = 100
    timeout: int = 1


@dataclasses.dataclass
class TemplateSettings:
    """Per-template settings; templates without them get no `secrets` global."""
    secrets: dict[str, str] = dataclasses.field(default_factory=dict, repr=False)
    requests: RequestsSettings = dataclasses.field(default_factory=RequestsSettings)


@dataclasses.dataclass
class ToolSettings:
    """An external figure renderer; unlike Pandoc, its timeout is never unlimited."""
    command: list[str]
    timeout: float = 30


@dataclasses.dataclass
class FigureLimits:
    #: stdout or stderr of a renderer, and the serialized SVG of a figure
    max_output_bytes: int = 20 * 1024 * 1024
    #: Graphviz or d2 source
    max_source_bytes: int = 1024 * 1024
    #: per rendered document
    max_figures: int = 200
    max_render_seconds: float = 120
    #: chart spec
    max_chart_spec_bytes: int = 1024 * 1024
    max_chart_labels: int = 1000
    max_chart_series: int = 50
    max_chart_points: int = 20_000
    #: chart and canvas width or height
    max_size_px: int = 5000
    #: `svg` helper
    max_elements: int = 100_000
    max_path_length: int = 100_000
    max_text_length: int = 10_000


@dataclasses.dataclass
class FigureSettings:
    graphviz: ToolSettings = dataclasses.field(default_factory=lambda: ToolSettings(['dot']))
    d2: ToolSettings = dataclasses.field(default_factory=lambda: ToolSettings(['d2']))
    rsvg: ToolSettings = dataclasses.field(default_factory=lambda: ToolSettings(['rsvg-convert']))
    limits: FigureLimits = dataclasses.field(default_factory=FigureLimits)
    #: fonts for charts and for measuring text of the `svg` helper (estimated without them)
    font_dir: pathlib.Path | None = None


@dataclasses.dataclass
class RenderSettings:
    security: SecuritySettings = dataclasses.field(default_factory=SecuritySettings)
    pandoc: PandocSettings = dataclasses.field(default_factory=PandocSettings)
    figures: FigureSettings = dataclasses.field(default_factory=FigureSettings)
    template: TemplateSettings | None = None
