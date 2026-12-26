from __future__ import annotations

import datetime
import json
import logging
import re
import typing

import dateutil.parser
import jinja2
import jinja2.sandbox
import markdown
import markdown.preprocessors
import markupsafe

from . import consts
from .locales import MailTranslations
from .model import (
    MailAttachment,
    MailMessage,
    MessageRequest,
    TemplateDescriptor,
    TemplateDescriptorPart,
)


if typing.TYPE_CHECKING:
    import gettext
    import pathlib

    from .config import MailConfig, MailerConfig


LOG = logging.getLogger(__name__)


def _render_part(template: jinja2.Template, ctx: dict, max_length: int) -> str:
    parts: list[str] = []
    length = 0
    for part in template.generate(ctx=ctx):
        length += len(part)
        if length > max_length:
            raise RuntimeError(f'Mail is too long (over {max_length} characters)')
        parts.append(part)
    return ''.join(parts)


class MailTemplate:

    def __init__(self, *, name: str, descriptor: TemplateDescriptor,
                 subject_template: jinja2.Template,
                 html_template: jinja2.Template | None,
                 plain_template: jinja2.Template | None):
        self.name = name
        self.descriptor = descriptor
        self.html_template = html_template
        self.plain_template = plain_template
        self.subject_template = subject_template
        self.attachments: list[MailAttachment] = []
        self.html_images: list[MailAttachment] = []

    def render(self, rq: MessageRequest, mail_name: str | None, mail_from: str,
               max_length: int) -> MailMessage:
        ctx = rq.ctx
        msg = MailMessage()
        msg.recipients = [r.email for r in rq.recipients]

        subject = _render_part(self.subject_template, ctx, max_length)

        if self.descriptor.use_subject_prefix:
            subject_prefix = ctx.get('appTitle', None) or mail_name
            if subject_prefix is None:
                subject_prefix = self.descriptor.default_sender_name
            ctx['appTitle'] = subject_prefix
            msg.subject = f'{subject_prefix}: {subject}'
        else:
            msg.subject = subject
        msg.msg_id = rq.id
        msg.msg_domain = rq.domain
        msg.language = self.descriptor.language
        msg.importance = self.descriptor.importance
        msg.priority = self.descriptor.priority
        ctx = self._enhance_context(ctx, msg)
        msg.from_mail = mail_from
        msg.from_name = mail_name or self.descriptor.default_sender_name
        if self.html_template is not None:
            msg.html_body = _render_part(self.html_template, ctx, max_length)
        if self.plain_template is not None:
            msg.plain_body = _render_part(self.plain_template, ctx, max_length)
        msg.attachments = self.attachments
        msg.html_images = self.html_images
        return msg

    @staticmethod
    def _enhance_context(ctx: dict, msg: MailMessage) -> dict:
        if '_meta' not in ctx:
            ctx['_meta'] = {}
        ctx['_meta']['subject'] = msg.subject
        if 'clientUrl' in ctx:
            # Remove trailing slash if any
            ctx['clientUrl'] = ctx['clientUrl'].rstrip('/')
        return ctx


class TemplateRegistry:

    DESCRIPTOR_FILENAME = 'message.json'
    DESCRIPTOR_PATTERN = f'./**/{DESCRIPTOR_FILENAME}'

    def __init__(self, cfg: MailerConfig, workdir: pathlib.Path):
        self.cfg = cfg
        self.workdir = workdir
        # translated texts are escaped only in HTML
        self.j2_env = self._create_env()
        self.j2_html_env = self._create_env()
        self.templates: dict[str, MailTemplate] = {}
        self._load_templates()

    def _create_env(self) -> jinja2.Environment:
        env = jinja2.sandbox.SandboxedEnvironment(
            loader=jinja2.FileSystemLoader(searchpath=self.workdir),
            extensions=[
                'jinja2.ext.do',
                'jinja2.ext.i18n',
            ],
        )
        env.filters.update({
            'datetime_format': datetime_format,
            'markdown': self._render_markdown,
            'no_markdown': remove_markdown,
        })
        return env

    def _render_markdown(self, md_text: str):
        # no parameter for the limit, custom templates could change it
        return render_markdown(md_text, self.cfg.limits.max_markdown_length)

    def _load_jinja2(self, file_path: pathlib.Path,
                     env: jinja2.Environment) -> jinja2.Template | None:
        if file_path.exists() and file_path.is_file():
            return env.get_template(
                name=str(file_path.relative_to(self.workdir).as_posix()),
            )
        return None

    def _make_str_jinja2(self, str_template: str) -> jinja2.Template:
        return self.j2_env.from_string(str_template)

    def _load_attachment(self, template_path: pathlib.Path,
                         part: TemplateDescriptorPart) -> MailAttachment | None:
        file_path = (template_path / part.file).resolve()
        if not file_path.is_relative_to(self.workdir.resolve()):
            LOG.warning('Attachment "%s" is not in the folder of templates, leaving it out',
                        part.file)
            return None
        if file_path.exists() and file_path.is_file():
            binary_data = file_path.read_bytes()
            return MailAttachment(
                name=part.name,
                content_type=part.content_type,
                data=binary_data,
            )
        return None

    @staticmethod
    def _load_descriptor(path: pathlib.Path) -> TemplateDescriptor | None:
        if not path.exists() or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding=consts.DEFAULT_ENCODING))
            return TemplateDescriptor.load_from_file(data)
        except Exception as e:
            LOG.warning('Cannot load template descriptor at %s: %s',
                        path.as_posix(), str(e))
            return None

    def _load_template(self, path: pathlib.Path,
                       descriptor: TemplateDescriptor) -> MailTemplate | None:
        html_template = None
        plain_template = None
        subject_template = self._make_str_jinja2(
            str_template=descriptor.subject_template,
        )
        attachments = []
        html_images = []
        for part in descriptor.parts:
            if part.type == 'html':
                html_template = self._load_jinja2(path / part.file, self.j2_html_env)
            elif part.type == 'plain':
                plain_template = self._load_jinja2(path / part.file, self.j2_env)
            elif part.type == 'attachment':
                attachments.append(self._load_attachment(path, part))
            elif part.type == 'html_image':
                html_images.append(self._load_attachment(path, part))
        if html_template is None and plain_template is None:
            LOG.warning('Template "%s" from %s has no HTML nor Plain part - skipping',
                        descriptor.id, path.as_posix())
            return None
        template = MailTemplate(
            name=path.name,
            html_template=html_template,
            plain_template=plain_template,
            subject_template=subject_template,
            descriptor=descriptor,
        )
        template.attachments = [a for a in attachments if a is not None]
        template.html_images = [a for a in html_images if a is not None]
        return template

    def _load_templates(self):
        for descriptor_filename in self.workdir.glob(self.DESCRIPTOR_PATTERN):
            path = descriptor_filename.parent
            descriptor = self._load_descriptor(descriptor_filename)
            if descriptor is None:
                continue
            template = self._load_template(path, descriptor)
            if template is None:
                continue
            LOG.info('Loaded template "%s" from %s',
                     descriptor.id, path.as_posix())
            self.templates[descriptor.id] = template

    def _install_translations(self, translations: gettext.NullTranslations):
        for env, html in ((self.j2_env, False), (self.j2_html_env, True)):
            fn = getattr(env, 'install_gettext_translations', None)
            if callable(fn):
                fn(MailTranslations(translations, html=html,
                                    max_length=self.cfg.limits.max_translation_length))

    def has_template_for(self, rq: MessageRequest) -> bool:
        return rq.template_name in self.templates

    def render(self, rq: MessageRequest, cfg: MailConfig,
               translations: gettext.NullTranslations) -> MailMessage:
        used_cfg = cfg or self.cfg.mail
        self._install_translations(translations)
        return self.templates[rq.template_name].render(
            rq=rq,
            mail_name=used_cfg.name,
            mail_from=used_cfg.email,
            max_length=self.cfg.limits.max_part_length,
        )


def datetime_format(iso_timestamp: None | datetime.datetime | str, fmt: str):
    if iso_timestamp is None:
        return ''
    if not isinstance(iso_timestamp, datetime.datetime):
        iso_timestamp = dateutil.parser.isoparse(iso_timestamp)
    return iso_timestamp.strftime(fmt)


class DSWMarkdownExt(markdown.extensions.Extension):

    @typing.override
    def extendMarkdown(self, md):
        md.preprocessors.register(DSWMarkdownProcessor(md), 'dsw_markdown', 27)
        md.registerExtension(self)


class DSWMarkdownProcessor(markdown.preprocessors.Preprocessor):

    LI_RE = re.compile(r'^[ ]*((\d+\.)|[*+-])[ ]+.*')

    def __init__(self, md):
        super().__init__(md)

    def run(self, lines):
        prev_li = False
        new_lines = []

        for line in lines:
            # Add line break before the first list item
            if self.LI_RE.match(line):
                if not prev_li:
                    new_lines.append('')
                prev_li = True
            elif line == '':
                prev_li = False

            # Replace trailing un-escaped backslash with (supported) two spaces
            _line = line.rstrip('\\')
            if line[-1:] == '\\' and (len(line) - len(_line)) % 2 == 1:
                new_lines.append(f'{line[:-1]}  ')
                continue

            new_lines.append(line)

        return new_lines


#: mails show only the beginning of a text without Markdown, e.g. 140 characters of a comment
MAX_EXCERPT_LENGTH = 2_000


def render_markdown(md_text: str, max_length: int):
    if md_text is None:
        return ''
    if len(md_text) > max_length:
        lines = markupsafe.escape(md_text).splitlines()
        return markupsafe.Markup('<p>%s</p>') % markupsafe.Markup('<br>\n').join(lines)
    return markupsafe.Markup(markdown.markdown(
        text=md_text,
        extensions=[
            DSWMarkdownExt(),
        ],
    ))


def remove_markdown(md_text: str):
    if md_text is None:
        return ''
    return re.sub(r'<[^>]*>', '', markdown.markdown(
        text=md_text[:MAX_EXCERPT_LENGTH],
        extensions=[
            DSWMarkdownExt(),
        ],
    ))
