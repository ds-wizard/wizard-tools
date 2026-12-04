from __future__ import annotations

import os
import tempfile
import typing

from ..process import ProcessError, run_process
from .base import FigureError


if typing.TYPE_CHECKING:
    from ..settings import FigureLimits, ToolSettings
    from .base import FigureBudget


def run_tool(renderer: str, tool: ToolSettings, args: list[str], data: bytes, *,
             limits: FigureLimits, budget: FigureBudget | None = None) -> bytes:
    """Run a renderer in an empty temporary directory, removed afterwards whatever happens."""
    timeout = tool.timeout
    if budget is not None:
        timeout = min(timeout, budget.remaining_seconds())
    with tempfile.TemporaryDirectory(prefix='dsw-figure-') as workdir:
        env = {
            # Graphviz 13+ refuses to run with its old GV_FILE_PATH sandbox set
            **{k: v for k, v in os.environ.items() if k != 'GV_FILE_PATH'},
            # nothing to write to or read from but the empty directory
            'HOME': workdir,
            'TMPDIR': workdir,
            'XDG_CACHE_HOME': workdir,
        }
        try:
            return run_process([*tool.command, *args], workdir=workdir, input_data=data,
                               timeout=timeout, max_output=limits.max_output_bytes, env=env)
        except ProcessError as e:
            raise FigureError(renderer, e.message) from e


def check_source_size(renderer: str, source: bytes, limits: FigureLimits):
    if len(source) > limits.max_source_bytes:
        raise FigureError(renderer, f'The source has more than {limits.max_source_bytes} bytes '
                                    f'(limit max_source_bytes)')
