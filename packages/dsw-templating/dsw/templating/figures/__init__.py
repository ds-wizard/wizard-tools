"""Figures in documents: Graphviz, d2, charts and the `svg` helper."""
from .base import Figure, FigureError
from .d2 import d2_escape
from .graphviz import dot_escape
from .service import Figures


__all__ = ['Figure', 'FigureError', 'Figures', 'd2_escape', 'dot_escape']
