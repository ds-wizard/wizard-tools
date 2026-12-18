import types
import urllib.parse

import boto3
import pytest

from dsw.config.model import AWSConfig
from dsw.database.model import DBInstanceConfigMail
from dsw.mailer.config import (
    MailAmazonSESConfig,
    MailConfig,
    MailSMTPConfig,
    merge_mail_configs,
)
from dsw.mailer.model import MailMessage
from dsw.mailer.sender import amazon_ses


SES_RESPONSE = (b'<SendRawEmailResponse><SendRawEmailResult><MessageId>1</MessageId>'
                b'</SendRawEmailResult></SendRawEmailResponse>')


@pytest.fixture(autouse=True)
def _chain_credentials(monkeypatch, tmp_path):
    """Credentials for the AWS credential chain to find in the environment."""
    monkeypatch.setenv('AWS_ACCESS_KEY_ID', 'chain-key')
    monkeypatch.setenv('AWS_SECRET_ACCESS_KEY', 'chain-secret')
    monkeypatch.setenv('AWS_SESSION_TOKEN', 'chain-token')
    monkeypatch.setenv('AWS_CONFIG_FILE', str(tmp_path / 'config'))
    monkeypatch.setenv('AWS_SHARED_CREDENTIALS_FILE', str(tmp_path / 'credentials'))
    monkeypatch.delenv('AWS_PROFILE', raising=False)


@pytest.fixture
def sent(monkeypatch) -> list:
    requests = []
    real_client = boto3.client

    def respond(request, **_):
        requests.append(request)
        return types.SimpleNamespace(status_code=200, headers={}, content=SES_RESPONSE)

    def client(*args, **kwargs):
        ses = real_client(*args, **kwargs)
        ses.meta.events.register('before-send.ses.SendRawEmail', respond)
        return ses

    monkeypatch.setattr(amazon_ses.boto3, 'client', client)
    return requests


def ses_config(access_key_id: str | None = None, secret_access_key: str | None = None,
               region: str | None = 'eu-central-1') -> MailConfig:
    return MailConfig(
        enabled=True, name='Wizard', email='wizard@example.org', provider='amazonSes',
        smtp=MailSMTPConfig(),
        amazon_ses=MailAmazonSESConfig(access_key_id=access_key_id,
                                       secret_access_key=secret_access_key, region=region),
        rate_limit_window=0, rate_limit_count=0,
    )


def tenant_config(access_key_id: str | None, secret_access_key: str | None,
                  region: str | None) -> DBInstanceConfigMail:
    return DBInstanceConfigMail(
        uuid='tenant', enabled=True, provider='amazonSes', sender_name=None, sender_email=None,
        smtp_host=None, smtp_port=None, smtp_security=None, smtp_username=None,
        smtp_password=None, aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key, aws_region=region,
        rate_limit_window=None, rate_limit_count=None, timeout=None,
    )


def send(cfg: MailConfig):
    sender = amazon_ses.AmazonSESSender()
    sender.prepare(cfg)
    sender.send(MailMessage(from_mail='wizard@example.org', recipients=['user@example.org'],
                            subject='Hello', plain_body='Hello'))


def signed_by(request) -> tuple[str, str | None]:
    """The access key that signed the request and its session token."""
    headers = {key.lower(): value.decode() if isinstance(value, bytes) else value
               for key, value in request.headers.items()}
    access_key = headers['authorization'].split('Credential=')[1].split('/')[0]
    return access_key, headers.get('x-amz-security-token')


def test_configured_keys(sent):
    send(ses_config('KEY', 'secret'))
    assert signed_by(sent[0]) == ('KEY', None)


@pytest.mark.parametrize('key', [None, ''])
def test_without_keys_uses_the_credential_chain(sent, key):
    send(ses_config(key, key))
    assert signed_by(sent[0]) == ('chain-key', 'chain-token')


def test_aws_section_fills_in_keys_and_region(sent):
    cfg = ses_config(region=None)
    cfg.update_aws(AWSConfig(access_key_id='aws-key', secret_access_key='secret',
                             region='eu-west-1'))
    send(cfg)
    assert signed_by(sent[0]) == ('aws-key', None)
    assert urllib.parse.urlsplit(sent[0].url).hostname == 'email.eu-west-1.amazonaws.com'


@pytest.mark.parametrize('key', [None, ''])
def test_empty_aws_section_uses_the_credential_chain(sent, key):
    cfg = ses_config()
    cfg.update_aws(AWSConfig(access_key_id=key, secret_access_key=key, region='eu-central-1'))
    send(cfg)
    assert signed_by(sent[0]) == ('chain-key', 'chain-token')


@pytest.mark.parametrize('aws_key', [None, 'aws-key'])
def test_tenant_keys_take_precedence(sent, aws_key):
    cfg = types.SimpleNamespace(
        mail=ses_config(),
        aws=AWSConfig(access_key_id=aws_key, secret_access_key=aws_key, region='eu-central-1'),
    )
    send(merge_mail_configs(cfg, tenant_config('tenant-key', 'secret', 'eu-west-1')))
    assert signed_by(sent[0]) == ('tenant-key', None)
    assert urllib.parse.urlsplit(sent[0].url).hostname == 'email.eu-west-1.amazonaws.com'


def test_tenant_without_keys_uses_the_credential_chain(sent):
    cfg = types.SimpleNamespace(
        mail=ses_config(),
        aws=AWSConfig(access_key_id=None, secret_access_key=None, region='eu-central-1'),
    )
    send(merge_mail_configs(cfg, tenant_config(None, None, None)))
    assert signed_by(sent[0]) == ('chain-key', 'chain-token')


@pytest.mark.parametrize('aws_key', [None, 'aws-key'])
@pytest.mark.parametrize(('key', 'secret'), [('tenant-key', None), ('', 'secret')])
def test_incomplete_tenant_keys_are_rejected(aws_key, key, secret):
    cfg = types.SimpleNamespace(
        mail=ses_config(),
        aws=AWSConfig(access_key_id=aws_key, secret_access_key=aws_key, region='eu-central-1'),
    )
    with pytest.raises(ValueError, match='Incomplete credentials'):
        send(merge_mail_configs(cfg, tenant_config(key, secret, 'eu-west-1')))


@pytest.mark.parametrize(('key', 'secret'), [('KEY', None), ('', 'secret')])
def test_incomplete_keys_are_rejected(key, secret):
    with pytest.raises(ValueError, match='Incomplete credentials'):
        amazon_ses.AmazonSESSender().prepare(ses_config(key, secret))


def test_missing_region_is_rejected():
    with pytest.raises(ValueError, match='Missing region'):
        amazon_ses.AmazonSESSender().prepare(ses_config(region=None))
