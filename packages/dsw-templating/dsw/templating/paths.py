from __future__ import annotations

import os
import pathlib


def inside(base: pathlib.Path, name: str) -> pathlib.Path:
    """Path of a file named by a template, which may not lead out of the directory."""
    root = os.path.normpath(base)
    path = pathlib.Path(os.path.normpath(pathlib.Path(root, name)))
    if not path.is_relative_to(root):
        raise ValueError(f'Path outside of the allowed directory: {name}')
    return path


def resolved_inside(base: pathlib.Path, name: str | pathlib.Path) -> pathlib.Path:
    """Like `inside`, for a directory with symbolic links: both paths are resolved first."""
    root = base.resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f'Path outside of the allowed directory: {name}')
    return path
