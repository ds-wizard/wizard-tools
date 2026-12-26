# cspell:ignore Passwort vergessen Kein
import gettext
import io
import pathlib
import types
import zipfile

import polib
import pytest

from dsw.database.model import PersistentCommand
from dsw.mailer.config import LimitsConfig, MailerConfigParser
from dsw.mailer.mailer import Mailer, MailerCommand
from dsw.mailer.templates import (
    TemplateRegistry,
    remove_markdown,
    render_markdown,
)

from conftest import TEMPLATES_DIR, TENANT, mail_locale, po_bytes, ui_locale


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


ENTERED = '<i>R&D</i>'


@pytest.mark.parametrize(('mode', 'template'), [
    (path.parent.parent.name, path.parent.name)
    for path in sorted(TEMPLATES_DIR.glob('*/*/message.json'))
])
def test_html_escapes_what_users_enter(tmp_path, tenant, context, mode, template):
    templates = TemplateRegistry(cfg=config(), workdir=context.app.workdir)
    entered = dict.fromkeys(
        ('userFirstName', 'inviteeFirstName', 'ownerFirstName', 'ownerLastName', 'projectName',
         'tokenName', 'appTitle', 'supportEmail'), ENTERED)
    notification = {
        'projectUuid': 'p', 'projectName': ENTERED, 'path': ENTERED, 'commentThreadUuid': 't',
        'questionTitle': ENTERED, 'text': 'R&D <i title=x ',
        'assignedBy': {'firstName': ENTERED, 'lastName': ENTERED},
        'resolved': False, 'private': False,
    }
    rq = requests_for(tmp_path, command(
        [recipient(None)], mode=mode, template=template,
        parameters={**entered, 'clientUrl': 'https://wizard.example.org',
                    'tokenExpiresAt': '2026-12-03T12:00:00Z', 'notifications': [notification]},
    ))[0]
    cfg = types.SimpleNamespace(name='Wizard', email='wizard@example.org')
    message = templates.render(rq, cfg, gettext.NullTranslations())
    assert '&lt;i&gt;R&amp;D&lt;/i&gt;' in message.html_body
    assert '<i>R' not in message.html_body
    assert '<i title=x' not in message.html_body
    assert '&amp;amp;' not in message.html_body
    assert '&amp;lt;' not in message.html_body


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
