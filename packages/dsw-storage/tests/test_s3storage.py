import pathlib
import types

import pytest
from botocore.stub import ANY, Stubber

from dsw.config.model import S3Config
from dsw.storage import ObjectInfo, S3Storage


TENANT = '11111111-0000-0000-0000-000000000001'
LOCALE = '22222222-0000-0000-0000-000000000001'


def make_storage(*, multi_tenant: bool, url: str = 'http://s3.example.org') -> S3Storage:
    return S3Storage(cfg=S3Config(url=url, username='key', password='secret',
                                  bucket='wizard', region='eu-central-1'),
                     multi_tenant=multi_tenant)


@pytest.fixture
def storage() -> S3Storage:
    return make_storage(multi_tenant=True)


def test_store_mail_template_locale_is_tenant_prefixed(storage: S3Storage):
    with Stubber(storage.client) as stub:
        stub.add_response('put_object', {}, {
            'Bucket': 'wizard', 'Key': f'{TENANT}/mail-template-locales/{LOCALE}/mail.mo',
            'Body': b'mo', 'ContentType': 'application/octet-stream',
        })
        storage.store_mail_template_locale(tenant_uuid=TENANT, locale_uuid=LOCALE,
                                           file_name='mail.mo',
                                           content_type='application/octet-stream', data=b'mo')
        stub.assert_no_pending_responses()


def test_download_missing_mail_template_locale(storage: S3Storage, tmp_path: pathlib.Path):
    with Stubber(storage.client) as stub:
        stub.add_client_error('get_object', service_error_code='NoSuchKey', http_status_code=404,
                              expected_params={
                                  'Bucket': 'wizard',
                                  'Key': f'{TENANT}/mail-template-locales/{LOCALE}/mail.mo',
                                  'Range': ANY,
                              })
        assert not storage.download_mail_template_locale(
            tenant_uuid=TENANT, locale_uuid=LOCALE, file_name='mail.mo',
            target_path=tmp_path / 'mail.mo')


@pytest.mark.parametrize('multi_tenant', [True, False])
def test_instance_objects_are_never_prefixed(multi_tenant: bool):
    storage = make_storage(multi_tenant=multi_tenant)
    with Stubber(storage.client) as stub:
        stub.add_response('head_object', {'ETag': '"abc123"', 'Metadata': {'version': '5.0.0'}},
                          {'Bucket': 'wizard', 'Key': 'mail-templates/mail.pot'})
        stub.add_response('put_object', {}, {
            'Bucket': 'wizard', 'Key': 'mail-templates/mail.pot', 'Body': b'pot',
            'ContentType': 'text/x-gettext-translation', 'Metadata': {'version': '5.0.1'},
        })
        assert storage.head_instance_object(object_name='mail-templates/mail.pot') == \
            ObjectInfo(metadata={'version': '5.0.0'}, etag='abc123')
        storage.store_instance_object(object_name='mail-templates/mail.pot',
                                      content_type='text/x-gettext-translation', data=b'pot',
                                      metadata={'version': '5.0.1'})
        stub.assert_no_pending_responses()


def test_head_missing_instance_object(storage: S3Storage):
    with Stubber(storage.client) as stub:
        stub.add_client_error('head_object', service_error_code='404', http_status_code=404,
                              expected_params={'Bucket': 'wizard', 'Key': ANY})
        assert storage.head_instance_object(object_name='mail-templates/mail.pot') is None


@pytest.mark.parametrize('url', ['http://s3.example.org', 'https://s3.example.org'])
def test_upload_has_content_length_and_no_checksum(url: str):
    storage = make_storage(multi_tenant=True, url=url)
    sent = []

    def respond(request, **_):
        sent.append(request)
        return types.SimpleNamespace(status_code=200, headers={}, content=b'')

    storage.client.meta.events.register('before-send.s3.PutObject', respond)
    storage.store_document(tenant_uuid=TENANT, file_name='doc', content_type='text/plain',
                           data=b'data')
    headers = {key.lower(): value for key, value in sent[0].headers.items()}
    assert headers['content-length'] in ('4', b'4')
    assert 'transfer-encoding' not in headers
    assert not [key for key in headers if key.startswith(('x-amz-checksum', 'x-amz-trailer'))]


@pytest.fixture
def chain_credentials(monkeypatch, tmp_path):
    """Credentials for the AWS credential chain to find in the environment."""
    monkeypatch.setenv('AWS_ACCESS_KEY_ID', 'chain-key')
    monkeypatch.setenv('AWS_SECRET_ACCESS_KEY', 'chain-secret')
    monkeypatch.setenv('AWS_SESSION_TOKEN', 'chain-token')
    monkeypatch.setenv('AWS_CONFIG_FILE', str(tmp_path / 'config'))
    monkeypatch.setenv('AWS_SHARED_CREDENTIALS_FILE', str(tmp_path / 'credentials'))
    monkeypatch.delenv('AWS_PROFILE', raising=False)


def signed_by(storage: S3Storage) -> tuple[str, str | None]:
    """The access key that signs an upload and its session token."""
    sent = []

    def respond(request, **_):
        sent.append(request)
        return types.SimpleNamespace(status_code=200, headers={}, content=b'')

    storage.client.meta.events.register('before-send.s3.PutObject', respond)
    storage.store_instance_object(object_name='file', content_type='text/plain', data=b'data')
    headers = {key.lower(): value.decode() if isinstance(value, bytes) else value
               for key, value in sent[0].headers.items()}
    access_key = headers['authorization'].split('Credential=')[1].split('/')[0]
    return access_key, headers.get('x-amz-security-token')


def test_configured_keys_sign_requests(chain_credentials):
    assert signed_by(make_storage(multi_tenant=False)) == ('key', None)


@pytest.mark.parametrize('password', ['', 'ignored'])
def test_without_username_uses_the_credential_chain(chain_credentials, password: str):
    storage = S3Storage(cfg=S3Config(url='https://s3.eu-central-1.amazonaws.com', username='',
                                     password=password, bucket='wizard',
                                     region='eu-central-1'),
                        multi_tenant=False)
    assert signed_by(storage) == ('chain-key', 'chain-token')
