from __future__ import annotations

import base64
import functools
import html
import logging
import mimetypes
import pathlib
import re
import typing
import urllib.parse
import urllib.request

from .. import consts
from ..conversions import Pandoc, RdfLibConvert
from ..documents import DocumentFile, FileFormats
from ..exceptions import require
from ..urls import UrlNotAllowedError, UrlPolicy
from .base import Step, register_step


LOG = logging.getLogger(__name__)


def _is_true(value: str) -> bool:
    return value.lower() == 'true'


@functools.cache
def restricted_url_fetcher_class() -> type:
    """The fetcher class, built on first use as WeasyPrint is an optional dependency."""
    weasyprint_urls = require('weasyprint.urls', 'pdf')

    class RestrictedURLFetcher(weasyprint_urls.URLFetcher):
        """URL fetcher that only retrieves resources allowed by the policy.

        Without it, WeasyPrint resolves any reference in the rendered HTML,
        including ``file://`` URLs (local file disclosure) and internal http(s)
        addresses such as cloud metadata endpoints (SSRF). Note that redirects
        are checked as well, since they are dispatched back through ``fetch``.
        """

        def __init__(self, *, policy: UrlPolicy, base_dir: pathlib.Path, **kwargs):
            super().__init__(allow_redirects=policy.max_redirects > 0, **kwargs)
            self.policy = policy
            self.base_dir = base_dir.expanduser().resolve()

        def fetch(self, url, headers=None):
            try:
                self.policy.check_resource_url(url, base_dir=self.base_dir)
            except UrlNotAllowedError as e:
                LOG.warning('Blocked resource while rendering document: %s', e)
                raise
            return super().fetch(url, headers)

    return RestrictedURLFetcher


class WeasyPrintStep(Step):
    NAME = 'weasyprint'
    INPUT_FORMAT = FileFormats.HTML
    OUTPUT_FORMAT = FileFormats.PDF

    def __init__(self, template, options: dict):
        super().__init__(template, options)
        self.weasyprint = require('weasyprint', 'pdf')
        # PDF options
        self.wp_options: typing.MutableMapping[str, typing.Any] = \
            self.weasyprint.DEFAULT_OPTIONS.copy()
        self.wp_update_options(options)
        self.wp_zoom = float(options.get('pdf.zoom', '1'))

    @staticmethod
    def initialize_step():
        # mute weasyprint logger
        logging.getLogger('weasyprint').setLevel(logging.WARNING)
        # mute fontTools loggers
        for logger_name in logging.root.manager.loggerDict:
            if logger_name.startswith('fontTools'):
                logging.getLogger(logger_name).setLevel(logging.WARNING)

    def wp_update_options(self, options: dict):
        optimize_size = tuple(options.get('render.optimize_size', 'fonts').split(','))
        self.wp_options.update({
            'pdf_identifier': options.get('pdf.identifier'),
            'pdf_variant': options.get('pdf.variant'),
            'pdf_version': options.get('pdf.version'),
            'pdf_forms': _is_true(options.get('render.forms', 'false')),
            'uncompressed_pdf': _is_true(options.get('pdf.uncompressed', 'false')),
            'custom_metadata': _is_true(options.get('pdf.custom_metadata', 'false')),
            'presentational_hints': _is_true(options.get('render.presentational_hints', 'false')),
            'optimize_images': 'images' in optimize_size,
            'jpeg_quality': int(options.get('render.jpeg_quality', '95')),
            'dpi': int(options.get('render.dpi', '96')),
        })

    def execute_first(self, context: dict) -> DocumentFile:
        return self.raise_exc(f'Step "{self.NAME}" cannot be first')

    def execute_follow(self, document: DocumentFile, context: dict) -> DocumentFile:
        if document.file_format != FileFormats.HTML:
            self.raise_exc(f'WeasyPrint does not support {document.file_format.name}'
                           f' format as input')
        file_uri = self.template.template_dir / '_file.html'
        wp_html = self.weasyprint.HTML(
            string=document.content.decode(consts.DEFAULT_ENCODING),
            media_type='print',
            base_url=file_uri.as_uri(),
            url_fetcher=restricted_url_fetcher_class()(
                policy=UrlPolicy(self.template.settings.security),
                base_dir=self.template.template_dir,
            ),
        )
        data = wp_html.write_pdf(
            zoom=self.wp_zoom,
            font_config=None,  # not used now (should be in CSS)
            counter_style=None,  # not used now (should be in CSS)
            **self.wp_options,
        )
        return DocumentFile(
            file_format=self.OUTPUT_FORMAT,
            content=data,
        )


class PandocStep(Step):
    NAME = 'pandoc'

    INPUT_FORMATS = frozenset([
        FileFormats.DOCX,
        FileFormats.EPUB,
        FileFormats.HTML,
        FileFormats.LaTeX,
        FileFormats.Markdown,
        FileFormats.ODT,
        FileFormats.RST,
    ])
    OUTPUT_FORMATS = frozenset([
        FileFormats.ADoc,
        FileFormats.DocBook4,
        FileFormats.DocBook5,
        FileFormats.DOCX,
        FileFormats.EPUB,
        FileFormats.HTML,
        FileFormats.LaTeX,
        FileFormats.Markdown,
        FileFormats.ODT,
        FileFormats.RST,
        FileFormats.RTF,
    ])
    #: the others keep just the reference to an image
    OUTPUT_FORMATS_WITH_IMAGES = frozenset([
        FileFormats.DOCX,
        FileFormats.EPUB,
        FileFormats.ODT,
        FileFormats.RTF,
    ])
    OUTPUT_ENCODINGS = {
        FileFormats.ADoc: consts.DEFAULT_ENCODING,
        FileFormats.DocBook4: None,
        FileFormats.DocBook5: None,
        FileFormats.DOCX: None,
        FileFormats.EPUB: None,
        FileFormats.HTML: consts.DEFAULT_ENCODING,
        FileFormats.LaTeX: consts.DEFAULT_ENCODING,
        FileFormats.Markdown: consts.DEFAULT_ENCODING,
        FileFormats.ODT: None,
        FileFormats.RST: consts.DEFAULT_ENCODING,
        FileFormats.RTF: None,
    }

    IMG_SRC = re.compile(
        r"""(<img\b(?:[^<>"']|"[^"]*"|'[^']*')*?\ssrc\s*=\s*)("[^"]*"|'[^']*'|[^\s<>"']+)""",
        re.IGNORECASE,
    )

    OPTION_FROM = 'from'
    OPTION_TO = 'to'
    OPTION_FILTERS = 'filters'
    OPTION_TEMPLATE = 'template'

    def __init__(self, template, options: dict):
        super().__init__(template, options)
        self.input_format = FileFormats.get(options[self.OPTION_FROM])
        self.output_format = FileFormats.get(options[self.OPTION_TO])
        if self.input_format not in self.INPUT_FORMATS:
            self.raise_exc(f'Unknown input format "{self.input_format.name}"')
        if self.output_format not in self.OUTPUT_FORMATS:
            self.raise_exc(f'Unknown output format "{self.output_format.name}"')
        self.pandoc = Pandoc(
            settings=self.template.settings.pandoc,
            filter_names=self._extract_filter_names(
                filters=options.get(self.OPTION_FILTERS, ''),
            ),
            template_name=options.get(self.OPTION_TEMPLATE),
        )

    @staticmethod
    def _extract_filter_names(filters: str) -> list[str]:
        names: list[str] = []
        for name in filters.split(','):
            name = name.strip()
            if name:
                names.append(name)
        return names

    def execute_first(self, context: dict) -> DocumentFile:
        return self.raise_exc(f'Step "{self.NAME}" cannot be first')

    def _fetch(self, url: str) -> tuple[bytes, str]:
        policy = UrlPolicy(self.template.settings.security)
        template_dir = self.template.template_dir
        if url.startswith('file:'):  # needs no WeasyPrint
            policy.check_file_url(url, base_dir=template_dir)
            path = pathlib.Path(urllib.request.url2pathname(urllib.parse.urlsplit(url).path))
            return path.read_bytes(), mimetypes.guess_type(path.name)[0] or ''
        response = restricted_url_fetcher_class()(policy=policy, base_dir=template_dir).fetch(url)
        try:
            return response.read(), response.content_type
        finally:
            response.close()

    def _embed_images(self, content: bytes) -> bytes:
        """Embed images the URL policy allows, as Pandoc runs without access to files and URLs."""
        base_url = (self.template.template_dir / '_file.html').absolute().as_uri()
        fetch = functools.cache(self._fetch)

        def embed(match: re.Match) -> str:
            url = urllib.parse.urljoin(base_url, html.unescape(match[2].strip('"\'')).strip())
            if url.startswith('data:'):
                return match[0]
            try:
                data, content_type = fetch(url)
            except Exception as e:
                LOG.warning('Image not embedded in the document: %s', e)
                return match[0]
            if not content_type.startswith('image/'):
                LOG.warning('Image not embedded, it is %s: %s', content_type, url)
                return match[0]
            return f'{match[1]}"data:{content_type};base64,{base64.b64encode(data).decode()}"'

        text = content.decode(consts.DEFAULT_ENCODING)
        return self.IMG_SRC.sub(embed, text).encode(consts.DEFAULT_ENCODING)

    def execute_follow(self, document: DocumentFile, context: dict) -> DocumentFile:
        if document.file_format != self.input_format:
            self.raise_exc(f'Unexpected input {document.file_format.name} as input for pandoc')
        content = document.content
        if self.input_format == FileFormats.HTML \
                and self.output_format in self.OUTPUT_FORMATS_WITH_IMAGES:
            content = self._embed_images(content)
        data = self.pandoc(
            source_format=self.input_format,
            target_format=self.output_format,
            data=content,
            metadata=self.options,
            workdir=str(self.template.template_dir),
        )
        return DocumentFile(
            file_format=self.output_format,
            content=data,
            encoding=self.OUTPUT_ENCODINGS[self.output_format],
        )


class RdfLibConvertStep(Step):
    NAME = 'rdflib-convert'

    INPUT_FORMATS = [
        FileFormats.RDF_XML,
        FileFormats.N3,
        FileFormats.NTRIPLES,
        FileFormats.TURTLE,
        FileFormats.TRIG,
        FileFormats.JSONLD,
    ]

    OUTPUT_FORMATS = INPUT_FORMATS

    OPTION_FROM = 'from'
    OPTION_TO = 'to'

    def __init__(self, template, options: dict):
        super().__init__(template, options)
        self.rdflib_convert = RdfLibConvert()
        self.input_format = FileFormats.get(options[self.OPTION_FROM])
        self.output_format = FileFormats.get(options[self.OPTION_TO])
        if self.input_format not in self.INPUT_FORMATS:
            self.raise_exc(f'Unknown input format "{self.input_format.name}"')
        if self.output_format not in self.OUTPUT_FORMATS:
            self.raise_exc(f'Unknown output format "{self.output_format.name}"')

    def execute_first(self, context: dict) -> DocumentFile:
        return self.raise_exc(f'Step "{self.NAME}" cannot be first')

    def execute_follow(self, document: DocumentFile, context: dict) -> DocumentFile:
        if document.file_format != self.input_format:
            self.raise_exc(f'Unexpected input {document.file_format.name} '
                           f'as input for rdflib-convert '
                           f'(expecting {self.input_format.name})')
        data = self.rdflib_convert(
            source_format=self.input_format,
            target_format=self.output_format,
            data=document.content,
            metadata=self.options,
        )
        return DocumentFile(
            file_format=self.output_format,
            content=data,
            encoding=consts.DEFAULT_ENCODING,
        )


register_step(PandocStep.NAME, PandocStep)
register_step(RdfLibConvertStep.NAME, RdfLibConvertStep)
register_step(WeasyPrintStep.NAME, WeasyPrintStep)
