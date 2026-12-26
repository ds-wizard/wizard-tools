import asyncio
import os
import pathlib
import stat
import sys

import click.testing
import pytest

from dsw.tdk import main
from dsw.tdk.api_client import WizardAPIClient
from dsw.tdk.config import CONFIG
from dsw.tdk.core import TDKCore
from dsw.tdk.model import TemplateFile


HOME_CONFIG = """
[default]
env = staging
[env:staging]
api_url = https://staging.example.com
api_key = staging-key
[env:production]
api_url = https://production.example.com
api_key = production-key
"""


@pytest.fixture
def connections(monkeypatch) -> list[tuple[str, str]]:
    """Servers and keys that commands would connect with."""
    used = []

    async def init_client(self, api_url: str, api_key: str, **kwargs):
        used.append((api_url, api_key))
        raise RuntimeError('No connection in tests')

    monkeypatch.setattr(TDKCore, 'init_client', init_client)
    return used


@pytest.fixture
def run_list(tmp_path: pathlib.Path, monkeypatch, connections):
    monkeypatch.chdir(tmp_path)
    for name in ('DSW_API_URL', 'DSW_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    home_config = tmp_path / 'config.cfg'
    home_config.write_text(HOME_CONFIG, encoding='utf-8')
    monkeypatch.setattr(CONFIG, 'HOME_CONFIG', home_config, raising=False)

    def run(*args: str, dot_env: str, env: dict[str, str] | None = None, **kwargs):
        (tmp_path / '.env').write_text(dot_env, encoding='utf-8')
        return click.testing.CliRunner().invoke(main, args=[*args, 'list'], env=env, **kwargs)

    return run


PAIR = 'DSW_API_URL=https://local.example.com/api/\nDSW_API_KEY=local-key\n'


def test_dot_env_has_precedence_over_the_default_environment(run_list, connections):
    run_list(dot_env=PAIR)
    assert connections == [('https://local.example.com/api', 'local-key')]


def test_chosen_environment_has_precedence_over_dot_env(run_list, connections):
    run_list('-e', 'production', dot_env=PAIR)
    assert connections == [('https://production.example.com', 'production-key')]


def test_server_is_shown_when_asking_for_the_key(run_list, connections):
    result = run_list(dot_env='DSW_API_URL=https://local.example.com', input='typed-key\n')
    assert 'API Key for https://local.example.com' in result.output
    assert connections == [('https://local.example.com', 'typed-key')]


def test_dot_env_values_are_plain_and_not_exported(run_list, connections):
    before = dict(os.environ)
    run_list(dot_env='DSW_API_URL=https://local.example.com/${HOME}\nDSW_API_KEY=local-key\n'
                     'PANDOC_FILTERS=filters\nEDITOR=nano\n')
    assert connections == [('https://local.example.com/${HOME}', 'local-key')]
    assert dict(os.environ) == before


@pytest.fixture
def requests(monkeypatch) -> list[dict]:
    """Requests of the client, all answered with an API version."""
    sent = []

    class Response:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        async def json(self):
            return {'version': '5.2.0', 'url': 'https://storage.example.com/bundle',
                    'firstName': 'Ann', 'lastName': 'Smith', 'email': 'ann@example.com'}

        @property
        def content(self):
            return self

        async def read(self):
            return b'bundle'

    def request(self, url, **kwargs):
        sent.append({'url': url, 'ssl': self.connector._ssl, 'session': dict(self.headers),
                     'headers': kwargs.get('headers') or {}})
        return Response()

    for method in ('get', 'put'):
        monkeypatch.setattr(f'aiohttp.ClientSession.{method}', request)
    return sent


@pytest.mark.parametrize(('args', 'checked'), [([], True), (['--insecure'], False)])
def test_certificates_are_checked_unless_insecure(requests, tmp_path, monkeypatch, args, checked):
    monkeypatch.chdir(tmp_path)
    result = click.testing.CliRunner().invoke(main, args=[
        '--no-config', *args, 'get-context', '--project', '7ab4a5a7-0d9f-4c0c-8a80-02a5e4a0dd51',
        '-u', 'https://example.com/api', '-k', 'key',
    ])
    assert {request['ssl'] for request in requests} == {checked}
    assert ('certificate of the server is not checked' in result.output) is not checked


@pytest.mark.parametrize(('api_url', 'warned'), [
    ('http://example.com/api', True),
    ('http://192.0.2.1/api', True),
    ('https://example.com/api', False),
    ('http://localhost:3000/api', False),
    ('http://single.wizard.localhost:3000/api', False),
    ('http://127.0.0.1:3000/api', False),
    ('http://[::1]:3000/api', False),
])
def test_unencrypted_connection_is_reported(requests, caplog, api_url, warned):
    async def connect():
        core = TDKCore()
        await core.init_client(api_url=api_url, api_key='key')
        await core.close()

    asyncio.run(connect())
    assert ('not encrypted' in caplog.text) is warned


def test_key_is_only_in_the_header_for_the_server(requests):
    async def download():
        client = WizardAPIClient(api_url='https://example.com/api', api_key='key')
        await client.put_template_draft_file_content('t', TemplateFile(
            filename=pathlib.Path('a.txt'), remote_id='f', content=b''))
        await client.get_template_bundle('t')
        await client.close()

    asyncio.run(download())
    assert [request['url'] for request in requests] == [
        'https://example.com/api/document-template-drafts/t/files/f/content',
        'https://example.com/api/document-templates/t/bundle',
        'https://storage.example.com/bundle',
    ]
    assert [request['headers'].get('Authorization') for request in requests] == \
        ['Bearer key', 'Bearer key', None]
    assert all('Authorization' not in request['session'] for request in requests)


@pytest.mark.skipif(sys.platform == 'win32', reason='No POSIX file modes on Windows')
def test_files_with_keys_are_private(tmp_path: pathlib.Path, monkeypatch):
    home_config = tmp_path / '.dsw-tdk' / 'config.cfg'
    monkeypatch.setattr(CONFIG, 'HOME_CONFIG', home_config, raising=False)
    runner = click.testing.CliRunner()
    dot_env = tmp_path / '.env'
    dot_env.write_text('', encoding='utf-8')
    dot_env.chmod(0o644)
    result = runner.invoke(main, args=[
        '--no-config', 'config', 'dot-env', '--force', tmp_path.as_posix(),
        '-u', 'https://example.com', '-k', 'key',
    ])
    assert result.exit_code == 0, result.output
    CONFIG.add_shared_env(name='production', api_url='https://example.com', api_key='key')
    CONFIG.persist(force=False)
    assert 'api_key = key' in home_config.read_text(encoding='utf-8')
    assert [stat.S_IMODE(path.stat().st_mode)
            for path in (dot_env, home_config, home_config.parent)] == [0o600, 0o600, 0o700]
