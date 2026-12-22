"""The one gate for SVG output: an allow-list of elements, attributes and references.

Every SVG a figure produces (Graphviz, d2, charts, the `svg` helper) passes through
`sanitize_svg` before it is printed or stored. Anything not allowed is dropped. Every
``id`` gets a per-figure prefix and every ``<style>`` is scoped to the figure's root, so
several figures in one document do not collide.
"""
from __future__ import annotations

import re

# no external entities, and entity declarations are refused before parsing
import xml.etree.ElementTree as ET  # noqa: S405
from xml.sax.saxutils import escape, quoteattr

import tinycss2
import tinycss2.ast

from .. import consts
from .base import FigureError


SVG_NS = 'http://www.w3.org/2000/svg'
XLINK_NS = 'http://www.w3.org/1999/xlink'
XML_NS = 'http://www.w3.org/XML/1998/namespace'

#: no ``mask``: WeasyPrint draws d2's masks over the whole figure (see `_masks_to_clip_paths`)
ELEMENTS = frozenset({
    'svg', 'g', 'defs', 'symbol', 'use', 'title', 'desc', 'style',
    'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon',
    'text', 'tspan', 'textPath', 'image',
    'marker', 'clipPath', 'pattern', 'linearGradient', 'radialGradient', 'stop',
    'filter', 'feGaussianBlur', 'feOffset', 'feBlend', 'feFlood', 'feComposite',
    'feMerge', 'feMergeNode', 'feColorMatrix', 'feDropShadow',
})
#: dropped, but their children are kept (links of Graphviz and d2)
UNWRAPPED = frozenset({'a', 'switch'})

ATTRIBUTES = frozenset({
    'id', 'class', 'style', 'transform', 'role', 'aria-label', 'aria-hidden',
    'viewBox', 'preserveAspectRatio', 'width', 'height', 'x', 'y', 'dx', 'dy',
    'x1', 'y1', 'x2', 'y2', 'cx', 'cy', 'r', 'rx', 'ry', 'fx', 'fy', 'd', 'points',
    'rotate', 'textLength', 'lengthAdjust', 'startOffset', 'pathLength',
    'fill', 'fill-opacity', 'fill-rule', 'stroke', 'stroke-width', 'stroke-opacity',
    'stroke-dasharray', 'stroke-dashoffset', 'stroke-linecap', 'stroke-linejoin',
    'stroke-miterlimit', 'opacity', 'color', 'visibility', 'display', 'overflow',
    'font-family', 'font-size', 'font-weight', 'font-style', 'font-variant',
    'text-anchor', 'dominant-baseline', 'alignment-baseline', 'baseline-shift',
    'letter-spacing', 'word-spacing', 'text-decoration', 'writing-mode',
    'clip-path', 'clip-rule', 'clipPathUnits',
    'marker-start', 'marker-mid', 'marker-end', 'markerWidth', 'markerHeight',
    'markerUnits', 'refX', 'refY', 'orient',
    'gradientUnits', 'gradientTransform', 'spreadMethod', 'offset', 'stop-color',
    'stop-opacity', 'patternUnits', 'patternContentUnits', 'patternTransform',
    'filter', 'filterUnits', 'primitiveUnits', 'stdDeviation', 'in', 'in2', 'result',
    'mode', 'operator', 'k1', 'k2', 'k3', 'k4', 'values', 'type',
    'flood-color', 'flood-opacity', 'shape-rendering', 'text-rendering',
    'image-rendering', 'color-interpolation-filters', 'vector-effect', 'paint-order',
    'href', 'space',
})

_URL_REF = re.compile(r'url\(\s*([\'"]?)#([^)\'"\s]+)\1\s*\)')
_IMAGE_DATA = re.compile(r'^data:image/(png|jpeg|gif);base64,[A-Za-z0-9+/=\s]*$')
_FONT_DATA = re.compile(r'^data:(font/[\w-]+|application/(x-)?font-[\w-]+);base64,')
_DISALLOWED_FUNCTIONS = frozenset({'image', 'image-set', '-webkit-image-set', 'element',
                                   'expression', 'src', 'cross-fade'})


def sanitize_svg(data: bytes, *, prefix: str, alt: str | None = None, title: str | None = None,
                 desc: str | None = None, max_bytes: int | None = None) -> bytes:
    """Clean an SVG document and return it, with `prefix` on every ``id``."""
    if b'<!ENTITY' in data:
        raise FigureError('svg', 'SVG with entity declarations is not allowed')
    try:
        root = ET.fromstring(data)  # noqa: S314 (see the import)
    except ET.ParseError as e:
        raise FigureError('svg', f'Invalid SVG: {e}') from e
    if root.tag != f'{{{SVG_NS}}}svg':
        raise FigureError('svg', 'The result is not an SVG document')
    _flatten_nested_svg(root)
    _masks_to_clip_paths(root)
    ids = {}
    for element in root.iter():
        if element_id := element.get('id'):
            ids[element_id] = f'{prefix}{element_id}'
    root_id = f'{prefix}svg'
    cleaner = _Cleaner(ids, root_id)
    cleaner.clean_children(root)
    cleaner.clean_attributes(root)
    root.set('id', root_id)
    _add_accessibility(root, alt, title, desc)
    result = _serialize(root, root=True).encode(consts.DEFAULT_ENCODING)
    if max_bytes is not None and len(result) > max_bytes:
        raise FigureError('svg', f'The figure has more than {max_bytes} bytes of SVG '
                                 f'(limit max_output_bytes)')
    return result


def _flatten_nested_svg(root: ET.Element):
    """Turn the only child ``<svg>`` (d2 draws in one) into a ``<g>``, its size the root's.

    WeasyPrint ignores the ``viewBox`` of a nested ``<svg>`` and draws its content huge.
    Only when that ``viewBox`` maps one to one, so the content needs no transform.
    """
    children = [child for child in root if isinstance(child.tag, str)]
    if len(children) != 1 or children[0].tag != f'{{{SVG_NS}}}svg':
        return
    inner = children[0]
    try:
        view_box = [float(n) for n in inner.get('viewBox', '').replace(',', ' ').split()]
        width, height = float(inner.get('width', '')), float(inner.get('height', ''))
    except ValueError:
        return
    if len(view_box) != 4 or view_box[2:] != [width, height]:
        return
    for name in ('x', 'y', 'width', 'height', 'viewBox', 'preserveAspectRatio'):
        inner.attrib.pop(name, None)
    inner.tag = f'{{{SVG_NS}}}g'
    root.set('viewBox', ' '.join(f'{n:g}' for n in view_box))
    root.set('width', f'{width:g}')
    root.set('height', f'{height:g}')


def _masks_to_clip_paths(root: ET.Element):
    """Turn d2's masks, which cut the gaps behind edge labels, into clip paths.

    Such a mask is a white ``<rect>`` with others as holes in it. Any other is dropped later.

    shortcut: where two holes overlap the line shows, cut each on its own if labels ever do.
    """
    converted = set()
    for mask in list(root.iter(f'{{{SVG_NS}}}mask')):
        rects = list(mask)
        if not rects or any(r.tag != f'{{{SVG_NS}}}rect' for r in rects) \
                or [r.get('fill') == 'white' for r in rects] != [True] + [False] * len(rects[1:]):
            continue
        try:
            boxes = [[float(r.get(name, '')) for name in ('x', 'y', 'width', 'height')]
                     for r in rects]
        except ValueError:
            continue
        # the holes are drawn in the opposite direction, so they are outside of the path
        x, y, width, height = boxes[0]
        d = f'M{x:g} {y:g}h{width:g}v{height:g}h{-width:g}z'
        d += ''.join(f'M{x:g} {y:g}v{height:g}h{width:g}v{-height:g}z'
                     for x, y, width, height in boxes[1:])
        for rect in rects:
            mask.remove(rect)
        mask_id = mask.get('id')
        mask.attrib.clear()
        mask.set('id', mask_id or '')
        mask.tag = f'{{{SVG_NS}}}clipPath'
        ET.SubElement(mask, f'{{{SVG_NS}}}path', {'d': d})
        converted.add(f'url(#{mask_id})')
    for element in root.iter():
        if element.get('mask') in converted and element.get('clip-path') is None:
            element.set('clip-path', element.attrib.pop('mask'))


def _serialize(element: ET.Element, root: bool = False) -> str:
    """SVG markup without prefixes.

    Not ET.tostring: its prefixes come from the global ET.register_namespace, and WeasyPrint
    takes the empty prefix when it is imported, which would print ``<ns0:svg>``.
    """
    _, tag = _local(element.tag)
    attributes = ''.join(
        f' {"xml:" if name.startswith("{") else ""}{_local(name)[1]}={quoteattr(value)}'
        for name, value in element.attrib.items()
    )
    if root:
        attributes = f' xmlns="{SVG_NS}"{attributes}'
    content = escape(element.text or '') + ''.join(_serialize(child) for child in element)
    markup = f'<{tag}{attributes}>{content}</{tag}>' if content else f'<{tag}{attributes}/>'
    return markup if root else markup + escape(element.tail or '')


def _local(name: str) -> tuple[str | None, str]:
    if name.startswith('{'):
        ns, local = name[1:].split('}', 1)
        return ns, local
    return None, name


class _Cleaner:

    def __init__(self, ids: dict[str, str], root_id: str):
        self.ids = ids
        self.root_id = root_id

    def clean_children(self, parent: ET.Element):
        children = list(parent)
        for child in children:
            parent.remove(child)
        index = 0
        for child in children:
            for kept in self._clean(child):
                parent.insert(index, kept)
                index += 1

    def _clean(self, element: ET.Element) -> list[ET.Element]:
        if not isinstance(element.tag, str):  # a comment or a processing instruction
            return []
        ns, local = _local(element.tag)
        if ns != SVG_NS:
            return []
        if local in UNWRAPPED:
            # the children take the place of the link; its text is not drawn anyway
            self.clean_children(element)
            return list(element)
        if local not in ELEMENTS:
            return []
        self.clean_attributes(element)
        if local == 'style':
            element.text = self.clean_stylesheet(element.text or '')
            for child in list(element):
                element.remove(child)
            return [element]
        if local == 'use' and element.get('href') is None:
            return []
        self.clean_children(element)
        return [element]

    def clean_attributes(self, element: ET.Element):
        _, tag = _local(element.tag)
        attributes = dict(element.attrib)
        element.attrib.clear()
        for name, value in attributes.items():
            ns, local = _local(name)
            if ns not in (None, XLINK_NS, XML_NS) or local not in ATTRIBUTES:
                continue
            if local == 'href':
                value = self._clean_href(tag, value)
            elif local == 'space':
                if ns != XML_NS:
                    continue
                element.set(name, value)
                continue
            elif local == 'id':
                value = self.ids.get(value)
            elif local == 'style':
                value = self.clean_declarations(value) or None
            else:
                value = self._clean_value(value)
            if value is not None:
                element.set(local, value)

    def _clean_href(self, tag: str, value: str) -> str | None:
        value = value.strip()
        if value.startswith('#'):
            return f'#{self.ids[value[1:]]}' if value[1:] in self.ids else None
        if tag == 'image' and _IMAGE_DATA.match(value):
            return value
        return None

    def _clean_value(self, value: str) -> str | None:
        if 'url(' not in value.lower():
            return value
        unknown = False

        def replace(match: re.Match) -> str:
            nonlocal unknown
            if match.group(2) not in self.ids:
                unknown = True
                return ''
            return f'url(#{self.ids[match.group(2)]})'

        result = _URL_REF.sub(replace, value)
        if unknown or 'url(' in _URL_REF.sub('', result).lower():
            return None
        return result

    # CSS

    def clean_stylesheet(self, css: str) -> str:
        rules = tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True)
        return ''.join(self._clean_rule(rule) for rule in rules)

    def _clean_rule(self, rule) -> str:
        if isinstance(rule, tinycss2.ast.QualifiedRule):
            selectors = self._scoped_selectors(rule.prelude)
            if not selectors:
                return ''
            return f'{selectors}{{{self.clean_declarations(rule.content)}}}'
        if isinstance(rule, tinycss2.ast.AtRule) and rule.content is not None:
            if rule.lower_at_keyword == 'font-face':
                return f'@font-face{{{self.clean_declarations(rule.content, fonts=True)}}}'
            if rule.lower_at_keyword == 'media':
                inner = tinycss2.parse_rule_list(rule.content, skip_comments=True,
                                                 skip_whitespace=True)
                prelude = tinycss2.serialize(rule.prelude).strip()
                return f'@media {prelude}{{{"".join(self._clean_rule(r) for r in inner)}}}'
        return ''  # @import and every other at-rule

    def _scoped_selectors(self, prelude: list) -> str:
        selectors: list[list] = [[]]
        for token in prelude:
            if isinstance(token, tinycss2.ast.LiteralToken) and token.value == ',':
                selectors.append([])
                continue
            if isinstance(token, tinycss2.ast.HashToken) and token.value in self.ids:
                token = tinycss2.ast.HashToken(token.source_line, token.source_column,
                                               self.ids[token.value], token.is_identifier)
            selectors[-1].append(token)
        result = []
        for selector in selectors:
            text = tinycss2.serialize(selector).strip()
            if text:
                result.append(f'#{self.root_id} {text}')
        return ','.join(result)

    def clean_declarations(self, content: str | list, fonts: bool = False) -> str:
        declarations = tinycss2.parse_blocks_contents(content, skip_comments=True,
                                                      skip_whitespace=True)
        result = []
        for declaration in declarations:
            if not isinstance(declaration, tinycss2.ast.Declaration):
                continue
            value = self._clean_tokens(declaration.value, fonts)
            if value is None:
                continue
            important = ' !important' if declaration.important else ''
            result.append(f'{declaration.name}:{tinycss2.serialize(value).strip()}{important}')
        return ';'.join(result)

    def _clean_tokens(self, tokens: list, fonts: bool) -> list | None:
        result = []
        for token in tokens:
            if isinstance(token, tinycss2.ast.FunctionBlock):
                if token.lower_name in _DISALLOWED_FUNCTIONS:
                    return None
                if token.lower_name != 'url' and self._clean_tokens(token.arguments, fonts) is None:
                    return None
            url = _url_of(token)
            if url is not None:
                url = url.strip()
                if url.startswith('#') and url[1:] in self.ids:
                    ref = f'#{self.ids[url[1:]]}'
                    token = tinycss2.ast.URLToken(token.source_line, token.source_column,
                                                  ref, f'url({ref})')
                elif not (fonts and _FONT_DATA.match(url)):
                    return None
            result.append(token)
        return result


def _url_of(token) -> str | None:
    """The URL of a ``url(...)`` token, an empty string for one that cannot be read."""
    if isinstance(token, tinycss2.ast.URLToken):
        return token.value
    if isinstance(token, tinycss2.ast.FunctionBlock) and token.lower_name == 'url':
        strings = [t for t in token.arguments if isinstance(t, tinycss2.ast.StringToken)]
        return strings[0].value if len(strings) == 1 else ''
    return None


def _add_accessibility(root: ET.Element, alt: str | None, title: str | None,
                       desc: str | None):
    root.set('role', 'img')
    if alt:
        root.set('aria-label', alt)
    # inserted in reverse, so <title> ends up first
    for tag, text in (('desc', desc), ('title', title)):
        if text:
            element = ET.Element(f'{{{SVG_NS}}}{tag}')
            element.text = text
            root.insert(0, element)
