# cspell:ignore Passwort vergessen Kein
import datetime
import gettext
import io
import pathlib
import types
import zipfile

import polib
import pytest

from dsw.command_queue import CommandPostponedError
from dsw.database.model import PersistentCommand
from dsw.mailer.config import LimitsConfig, MailerConfigParser, merge_mail_configs
from dsw.mailer.context import Context
from dsw.mailer.mailer import Mailer, MailerCommand
from dsw.mailer.templates import (
    TemplateRegistry,
    remove_markdown,
    render_markdown,
)

from conftest import NOW, TEMPLATES_DIR, TENANT, mail_locale, po_bytes, ui_locale


def config(**limits):
    return types.SimpleNamespace(limits=LimitsConfig(**limits))


def command(recipients: list[dict], **body) -> PersistentCommand:
    return PersistentCommand(
        uuid='cmd-1', state='NewPersistentCommandState', component='mailer',
        function='sendMail', body={
            'mode': 'wizard', 'template': 'resetPassword', 'recipients': recipients,
            'parameters': {'clientUrl': 'https://wizard.example.org', 'userFirstName': 'Jane',
                           'userUuid': 'u', 'hash': 'h'},
            **body,
        }, last_error_message=None, attempts=0, max_attempts=3, tenant_uuid=TENANT,
        created_by=None, created_at=None, updated_at=None,
    )


def mailer(tmp_path: pathlib.Path) -> Mailer:
    instance = Mailer.__new__(Mailer)
    instance.cache_dir = tmp_path / 'cache'
    return instance


def requests_for(tmp_path, cmd: PersistentCommand):
    return mailer(tmp_path)._get_msg_requests(MailerCommand.load(cmd))  # noqa: SLF001


@pytest.fixture
def tenant(fake_db, context):
    de, cs = ui_locale('de'), ui_locale('cs')
    fake_db.ui_locales += [de, cs, ui_locale('fr', enabled=False)]
    fake_db.mail_locales += [mail_locale('de'), mail_locale('cs'),
                             mail_locale('en', default=True)]
    fake_db.add_user('user-de', de)
    fake_db.add_user('user-cs', cs)
    fake_db.add_user('user-fr', fake_db.ui_locales[2])
    fake_db.add_user('user-none', None)
    return fake_db


def recipient(uuid: str | None) -> dict:
    return {'uuid': uuid, 'email': f'{uuid}@example.org'}


def test_one_mail_per_recipient_in_their_language(tmp_path, tenant):
    requests = requests_for(tmp_path, command([recipient('user-de'), recipient('user-cs')]))
    assert [(r.recipients[0].uuid, r.locale_uuid) for r in requests] == [
        ('user-de', 'uuid-mail_template_locale-de'),
        ('user-cs', 'uuid-mail_template_locale-cs'),
    ]
    assert [len(r.recipients) for r in requests] == [1, 1]
    # each request renders its own copy of the context
    assert requests[0].ctx is not requests[1].ctx
    assert requests[0].ctx['_meta']['recipients'] == requests[0].recipients


@pytest.mark.parametrize('uuid', ['user-fr', 'user-none', 'not-a-user', None])
def test_default_mail_locale(tmp_path, tenant, uuid):
    # disabled UI locale, no UI locale, unknown user, not a user yet
    requests = requests_for(tmp_path, command([recipient(uuid)]))
    assert [r.locale_uuid for r in requests] == ['uuid-mail_template_locale-en']


def test_send_as_one_in_english(tmp_path, tenant):
    requests = requests_for(tmp_path, command([recipient('user-de'), recipient('user-cs')],
                                              sendAsOne=True))
    assert len(requests) == 1
    assert requests[0].locale_uuid is None
    assert [r.uuid for r in requests[0].recipients] == ['user-de', 'user-cs']


def test_registry_mode_is_unchanged(tmp_path, tenant):
    requests = requests_for(tmp_path, command([recipient('user-de')], mode='registry'))
    assert [r.locale_uuid for r in requests] == [None]


@pytest.mark.parametrize(('template', 'path', 'subject'), [
    ('registrationConfirmation', 'signup', 'Registration Confirmation'),
    ('resetPassword', 'forgotten-password', 'Reset Password'),
])
def test_render_registry_template(tmp_path, tenant, context, template, path, subject):
    # the parameters are those of the backend's registry mailer
    templates = TemplateRegistry(cfg=config(), workdir=context.app.workdir)
    rq = requests_for(tmp_path, command(
        [recipient(None)], mode='registry', template=template,
        parameters={'userUuid': 'user-1', 'userFirstName': 'Jane', 'userLastName': 'Doe',
                    'userEmail': 'jane@example.org', 'hash': 'abc',
                    'clientUrl': 'https://registry.example.org'},
    ))[0]
    cfg = types.SimpleNamespace(name='Registry', email='registry@example.org')
    message = templates.render(rq, cfg, gettext.NullTranslations())
    link = f'https://registry.example.org/{path}/user-1/abc'
    assert link in message.plain_body
    assert f'href="{link}"' in message.html_body
    assert 'Hello Jane' in message.plain_body
    assert 'Hello Jane' in message.html_body
    assert subject in message.subject


@pytest.mark.parametrize(('days', 'expiry'), [(1, 'in 1 day.'), (14, 'in 14 days.')])
def test_render_project_email_invitation(tmp_path, tenant, context, days, expiry):
    # the parameters are those of the backend's mailer
    templates = TemplateRegistry(cfg=config(), workdir=context.app.workdir)
    rq = requests_for(tmp_path, command(
        [{'uuid': None, 'email': 'john@example.org'}], template='projectEmailInvitation',
        parameters={'clientUrl': 'https://wizard.example.org', 'appTitle': None,
                    'projectUuid': 'project-1', 'projectName': '<a href="x">P</a>',
                    'ownerFirstName': 'Jane', 'ownerLastName': '<b>Doe</b>',
                    'roleName': 'Editor', 'invitationHash': 'abc', 'expirationDays': days},
    ))[0]
    cfg = types.SimpleNamespace(name='Wizard', email='wizard@example.org')
    message = templates.render(rq, cfg, gettext.NullTranslations())
    link = 'https://wizard.example.org/project-invitations/abc'
    assert message.subject == 'Wizard: Project Invitation'
    assert link in message.plain_body
    assert f'href="{link}"' in message.html_body
    assert 'to the project "<a href="x">P</a>" with the role "Editor"' in message.plain_body
    # what users enter is escaped in HTML
    assert 'Jane &lt;b&gt;Doe&lt;/b&gt; has invited you' in message.html_body
    assert '<strong>"&lt;a href=&#34;x&#34;&gt;P&lt;/a&gt;"</strong>' in message.html_body
    assert '<strong>"Editor"</strong>' in message.html_body
    for body in (message.plain_body, message.html_body):
        assert f'The invitation expires {expiry}' in body
        assert 'john@example.org' not in body


ENTERED = '<i>R&D</i>'


@pytest.mark.parametrize(('mode', 'template'), [
    (path.parent.parent.name, path.parent.name)
    for path in sorted(TEMPLATES_DIR.glob('*/*/message.json'))
])
def test_html_escapes_what_users_enter(tmp_path, tenant, context, mode, template):
    templates = TemplateRegistry(cfg=config(), workdir=context.app.workdir)
    entered = dict.fromkeys(
        ('userFirstName', 'inviteeFirstName', 'ownerFirstName', 'ownerLastName', 'projectName',
         'roleName', 'tokenName', 'appTitle', 'supportEmail'), ENTERED)
    notification = {
        'projectUuid': 'p', 'projectName': ENTERED, 'path': ENTERED, 'commentThreadUuid': 't',
        'questionTitle': ENTERED, 'text': 'R&D <img src=x onerror=alert(1) ',
        'assignedBy': {'firstName': ENTERED, 'lastName': ENTERED},
        'resolved': False, 'private': False,
    }
    rq = requests_for(tmp_path, command(
        [recipient(None)], mode=mode, template=template,
        parameters={**entered, 'clientUrl': 'https://wizard.example.org', 'expirationDays': 14,
                    'tokenExpiresAt': '2026-12-03T12:00:00Z', 'notifications': [notification]},
    ))[0]
    cfg = types.SimpleNamespace(name='Wizard', email='wizard@example.org')
    message = templates.render(rq, cfg, gettext.NullTranslations())
    assert '&lt;i&gt;R&amp;D&lt;/i&gt;' in message.html_body
    assert '<i>R' not in message.html_body
    assert '<img src=x' not in message.html_body
    assert '&amp;amp;' not in message.html_body
    assert '&amp;lt;' not in message.html_body


def test_long_markdown():
    text = '**a**\n' + 'x' * 10_000
    assert remove_markdown(text).startswith('a\nx')
    assert len(remove_markdown(text)) < len(text) / 4  # only the beginning
    assert render_markdown(text, 10_000).startswith('<p>**a**<br>\nx')
    assert render_markdown('**a**', 10_000) == '<p><strong>a</strong></p>'


@pytest.mark.parametrize(('content', 'timeout'), [
    ('{}', 300), ('experimental: {jobTimeout: 5}', 5), ('experimental: {jobTimeout: null}', None),
])
def test_job_timeout(content, timeout):
    parser = MailerConfigParser()
    parser.read_string(content)
    assert parser.experimental.job_timeout == timeout


def done_command(age: int, recipients: int = 1, **body) -> PersistentCommand:
    """A command done some seconds ago."""
    cmd = command([recipient(None)] * recipients, **body)
    cmd.updated_at = NOW - datetime.timedelta(seconds=age)
    return cmd


@pytest.fixture
def work(tmp_path, tenant, monkeypatch):
    """Process a command with a limit of mails, get the mails sent."""
    def run(cmd: PersistentCommand, done: list[PersistentCommand], limit: str) -> list:
        def fetch_done_commands(component, tenant_uuid, since):
            assert (component, tenant_uuid) == ('mailer', TENANT)
            return [x for x in done if x.updated_at > since]

        parser = MailerConfigParser()
        parser.read_string(f'{{mail: {{rateLimit: {limit}}}}}')
        instance = mailer(tmp_path)
        instance.cfg = Context.get().app.cfg = types.SimpleNamespace(mail=parser.mail,
                                                                     aws=parser.aws)
        sent = []
        monkeypatch.setattr(instance, 'send', lambda rq, cfg: sent.append(rq))
        monkeypatch.setattr(Context.get(), 'update_trace_id', lambda _: None, raising=False)
        monkeypatch.setattr(tenant, 'fetch_done_commands', fetch_done_commands, raising=False)
        monkeypatch.setattr(MailerCommand, 'load', load_at_now)
        instance.work(cmd)
        return sent

    load = MailerCommand.load

    def load_at_now(cmd: PersistentCommand) -> MailerCommand:
        mc = load(cmd)
        mc.now = NOW
        return mc

    return run


LIMIT = '{window: 300, count: 3}'


@pytest.mark.parametrize(('done', 'wait'), [
    # the oldest one that counts leaves the window first
    ([done_command(200), done_command(100), done_command(10)], 100),
    ([done_command(290, recipients=2), done_command(200), done_command(100)], 10),
    ([done_command(290), done_command(200), done_command(100, recipients=2)], 100),
    ([done_command(100, recipients=5)], 200),
])
def test_mail_over_the_limit_is_postponed(work, done, wait):
    with pytest.raises(CommandPostponedError, match='limit of 3 mails in 300 seconds') as e:
        work(command([recipient('user-de')]), done, LIMIT)
    assert e.value.until == NOW + datetime.timedelta(seconds=wait)


@pytest.mark.parametrize(('done', 'limit'), [
    ([done_command(200), done_command(100)], LIMIT),
    ([done_command(301), done_command(200), done_command(100)], LIMIT),
    ([done_command(100, recipients=9, sendAsOne=True)], LIMIT),
    ([done_command(100)] * 9, '{window: 0, count: 3}'),
    ([done_command(100)] * 9, '{window: 300, count: 0}'),
    ([done_command(100)] * 9, '{}'),
])
def test_mail_within_the_limit_is_sent(work, done, limit):
    # all mails of a command, even those over the limit
    assert len(work(command([recipient('user-de')] * 4), done, limit)) == 4


def test_registry_mails_have_the_limit(work):
    # they are always sent as one
    done = [done_command(100, recipients=9, mode='registry')]
    cmd = command([recipient(None)] * 2, mode='registry')
    assert len(work(cmd, done * 2, LIMIT)) == 1
    with pytest.raises(CommandPostponedError):
        work(cmd, done * 3, LIMIT)


@pytest.mark.parametrize(('window', 'count', 'expected'), [(60, 5, (60, 5)), (None, None, (300, 3))])
def test_limit_of_the_tenant_has_precedence(window, count, expected):
    parser = MailerConfigParser()
    parser.read_string(f'{{mail: {{rateLimit: {LIMIT}}}}}')
    db_cfg = types.SimpleNamespace(
        provider='smtp', smtp_host='smtp.example.org', smtp_port=25, smtp_security='none',
        smtp_username=None, smtp_password=None, timeout=None, sender_name='Tenant',
        sender_email=None, rate_limit_window=window, rate_limit_count=count)
    cfg = merge_mail_configs(types.SimpleNamespace(mail=parser.mail, aws=parser.aws), db_cfg)
    assert (cfg.rate_limit_window, cfg.rate_limit_count) == expected


def test_no_recipients(tmp_path, tenant):
    with pytest.raises(RuntimeError, match='No recipients'):
        requests_for(tmp_path, command([]))


def test_translations_fall_back_to_english(tmp_path, tenant, fake_s3):
    instance = mailer(tmp_path)
    rq = requests_for(tmp_path, command([recipient('user-de')]))[0]
    # the PO is missing in S3
    assert type(instance._translations(rq)) is gettext.NullTranslations  # noqa: SLF001
    fake_s3.objects[('uuid-mail_template_locale-de', 'mail.po')] = po_bytes({'x': 'y'})
    assert isinstance(instance._translations(rq), gettext.GNUTranslations)  # noqa: SLF001
    tenant.mail_locales[0].enabled = False
    assert type(instance._translations(rq)) is gettext.NullTranslations  # noqa: SLF001


def test_render_translated_builtin_template(tmp_path, tenant, context):
    templates = TemplateRegistry(cfg=config(), workdir=context.app.workdir)
    rq = requests_for(tmp_path, command([recipient('user-de')]))[0]
    po = polib.pofile(po_bytes({
        'Forgot your password? No problem, that happens to the best of us!':
            'Passwort vergessen? Kein Problem! <b>',
    }).decode())
    mo_path = tmp_path / 'de.mo'
    po.save_as_mofile(str(mo_path))
    with mo_path.open('rb') as fp:
        translations = gettext.GNUTranslations(fp)
    cfg = types.SimpleNamespace(name='Wizard', email='wizard@example.org')
    message = templates.render(rq, cfg, translations)
    assert 'Passwort vergessen? Kein Problem! <b>' in message.plain_body
    assert 'Passwort vergessen? Kein Problem! &lt;b&gt;' in message.html_body
    assert message.recipients == ['user-de@example.org']
    # English again with null translations, on the same environment
    rq = requests_for(tmp_path, command([recipient('user-de')]))[0]
    message = templates.render(rq, cfg, gettext.NullTranslations())
    assert 'Forgot your password? No problem' in message.plain_body


@pytest.mark.parametrize(('count', 'size', 'accepted'), [(2, 10, True), (3, 1, False),
                                                         (1, 21, False)])
def test_limits_of_custom_templates(tmp_path, count, size, accepted):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        for number in range(count):
            archive.writestr(f'{number}.txt', 'x' * size)
    instance = mailer(tmp_path)
    instance.cfg = config(max_template_files=2, max_template_size=20)
    instance.ctx = types.SimpleNamespace(app=types.SimpleNamespace(s3=types.SimpleNamespace(
        download_mail_templates=lambda tenant_uuid, target_path:
            target_path.write_bytes(data.getvalue()),
    )))
    if accepted:
        instance._prepare_custom_templates(TENANT, tmp_path / 'unpacked')  # noqa: SLF001
        assert len(list((tmp_path / 'unpacked').iterdir())) == count
    else:
        with pytest.raises(RuntimeError, match='Custom mail templates have over'):
            instance._prepare_custom_templates(TENANT, tmp_path / 'unpacked')  # noqa: SLF001
        assert not (tmp_path / 'unpacked' / '0.txt').exists()


@pytest.mark.parametrize('available', [True, False])
def test_mail_config_of_the_tenant(tmp_path, tenant, context, available):
    asked = []
    db_cfg = types.SimpleNamespace(
        provider='smtp', smtp_host='smtp.example.org', smtp_port=25, smtp_security='none',
        smtp_username=None, smtp_password=None, timeout=None, sender_name='Tenant',
        sender_email=None, rate_limit_window=None, rate_limit_count=None)
    parser = MailerConfigParser()
    parser.read_string('{mail: {name: Default}}')
    context.app.cfg = types.SimpleNamespace(mail=parser.mail, aws=parser.aws)

    def get_mail_config(**kwargs):
        asked.append(kwargs)
        return db_cfg if available else None

    tenant.get_mail_config = get_mail_config
    instance = mailer(tmp_path)
    instance.cfg = context.app.cfg
    cmd = command([recipient('user-de')], parameters={'mailConfigUuid': 'config-1'})
    assert instance._get_mail_config(cmd).name == ('Tenant' if available else 'Default')  # noqa: SLF001
    assert asked == [{'mail_config_uuid': 'config-1', 'tenant_uuid': TENANT}]


def test_limits_from_the_configuration(tmp_path, monkeypatch):
    parser = MailerConfigParser()
    parser.read_string('{limits: {maxMarkdownLength: 5, maxTemplateFiles: 7}}')
    monkeypatch.setenv('LIMITS_MAX_PART_LENGTH', '9')
    assert parser.limits == LimitsConfig(max_markdown_length=5, max_template_files=7,
                                         max_part_length=9)
    parser.read_string('{}')
    monkeypatch.delenv('LIMITS_MAX_PART_LENGTH')
    assert parser.limits == LimitsConfig()
    templates = TemplateRegistry(cfg=config(max_markdown_length=5), workdir=tmp_path)
    markdown = templates.j2_html_env.from_string('{{ text|markdown }}')
    assert markdown.render(text='**a**') == '<p><strong>a</strong></p>'
    assert markdown.render(text='**ab**') == '<p>**ab**</p>'


def test_long_mail_is_refused(tmp_path, tenant, context):
    templates = TemplateRegistry(cfg=config(max_part_length=1_000), workdir=context.app.workdir)
    rq = requests_for(tmp_path, command([recipient('user-de')]))[0]
    cfg = types.SimpleNamespace(name='Wizard', email='wizard@example.org')
    with pytest.raises(RuntimeError, match='too long'):
        templates.render(rq, cfg, gettext.NullTranslations())
