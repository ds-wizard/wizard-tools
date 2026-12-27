import hashlib
import importlib.util
import pathlib
import shutil

import click.testing
import pytest

from dsw.tdk import main
from dsw.tdk.render import render_settings
from dsw.templating import RenderSettings


def render(fixtures_path: pathlib.Path, output: pathlib.Path, *args: str):
    template_path = fixtures_path / 'test_render02'
    return click.testing.CliRunner().invoke(main, args=[
        '--no-config', '--no-dot-env',
        'render', template_path.as_posix(),
        '--context', (template_path / 'context.json').as_posix(),
        '-o', output.as_posix(), '--force',
        *args,
    ])


def test_no_globals_by_default(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    output = tmp_path / 'out.txt'
    result = render(fixtures_path, output, '-F', 'Globals')
    assert result.exit_code == 0, result.output
    assert output.read_text(encoding='utf-8').strip() == 'no secrets|no requests'


def test_secrets_and_requests(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    output = tmp_path / 'out.txt'
    result = render(fixtures_path, output, '-F', 'Globals',
                    '--secret', 'token=abc=123', '--allow-requests')
    if importlib.util.find_spec('requests') is None:  # without dsw-tdk[all]
        assert result.exit_code == 1
        assert 'install dsw-templating[http]' in result.output
        return
    assert result.exit_code == 0, result.output
    assert output.read_text(encoding='utf-8').strip() == 'abc=123|requests'


def test_secret_without_requests(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    output = tmp_path / 'out.txt'
    result = render(fixtures_path, output, '-F', 'Globals', '-s', 'token=x')
    assert result.exit_code == 0, result.output
    assert output.read_text(encoding='utf-8').strip() == 'x|no requests'


def test_invalid_secret(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    result = render(fixtures_path, tmp_path / 'out.txt', '-F', 'Globals', '-s', 'token')
    assert result.exit_code == 2
    assert '"token" is not NAME=VALUE' in result.output


def test_font_dir(fixtures_path: pathlib.Path, tmp_path: pathlib.Path, monkeypatch):
    used = []
    monkeypatch.setattr('dsw.tdk.cli.render_settings',
                        lambda **kwargs: used.append(kwargs['font_dir']) or RenderSettings())
    render(fixtures_path, tmp_path / 'out.txt', '-F', 'Globals', '--font-dir', str(tmp_path))
    monkeypatch.setenv('FIGURES_FONT_DIR', str(tmp_path))
    render(fixtures_path, tmp_path / 'out.txt', '-F', 'Globals')
    assert used == [tmp_path.resolve()] * 2
    assert render_settings(font_dir=tmp_path).figures.font_dir == tmp_path


def test_pandoc_needs_templates_and_filters(fixtures_path: pathlib.Path, tmp_path: pathlib.Path,
                                            monkeypatch):
    monkeypatch.delenv('PANDOC_TEMPLATES', raising=False)
    monkeypatch.delenv('PANDOC_FILTERS', raising=False)
    result = render(fixtures_path, tmp_path / 'out.docx', '-F', 'Word')
    assert result.exit_code == 1
    assert 'Pandoc filter "mine.lua" not found' in result.output


def test_pandoc_with_templates_and_filters(fixtures_path: pathlib.Path, tmp_path: pathlib.Path,
                                           monkeypatch):
    monkeypatch.setenv('PATH', str(tmp_path))  # no pandoc, whatever is installed
    template_path = fixtures_path / 'test_render02'
    monkeypatch.setenv('PANDOC_TEMPLATES', (template_path / 'pandoc-templates').as_posix())
    result = render(fixtures_path, tmp_path / 'out.docx', '-F', 'Word',
                    '--pandoc-filters', (template_path / 'pandoc-filters').as_posix())
    assert result.exit_code == 1
    # templates and filters were found, it got as far as running pandoc
    assert 'Executable "pandoc" not found, is it installed?' in result.output


def test_pandoc_template_missing(fixtures_path: pathlib.Path, tmp_path: pathlib.Path,
                                 monkeypatch):
    template_path = fixtures_path / 'test_render02'
    monkeypatch.delenv('PANDOC_TEMPLATES', raising=False)
    result = render(fixtures_path, tmp_path / 'out.docx', '-F', 'Word',
                    '--pandoc-filters', (template_path / 'pandoc-filters').as_posix())
    assert result.exit_code == 1
    assert 'Pandoc template "custom.docx" not found' in result.output


def own_filter_sha256(fixtures_path: pathlib.Path) -> str:
    content = (fixtures_path / 'test_render02' / 'src' / 'own.lua').read_bytes()
    return hashlib.sha256(content).hexdigest()


def test_lua_filter_of_template_needs_option(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    expected = f'Lua filter "src/own.lua" of the template was not run ' \
               f'(SHA-256: {own_filter_sha256(fixtures_path)}). Use --allow-lua-filters'
    result = render(fixtures_path, tmp_path / 'out.md', '-F', 'Own filter')
    assert result.exit_code == 1
    assert expected in result.output
    result = render(fixtures_path, tmp_path / 'batch', '-F', 'Own filter', '-F', 'Globals')
    assert result.exit_code == 1
    assert expected in result.output
    assert '1 of 2 documents rendered' in result.output


@pytest.mark.skipif(shutil.which('pandoc') is None, reason='Pandoc is not installed')
def test_lua_filter_of_template_allowed(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    output = tmp_path / 'out.md'
    result = render(fixtures_path, output, '-F', 'Own filter', '--allow-lua-filters')
    assert result.exit_code == 0, result.output
    assert output.read_text(encoding='utf-8').strip() == 'Changed by the filter'
    assert 'Lua filter "src/own.lua" runs without approval, the server has to approve it ' \
           f'(SHA-256: {own_filter_sha256(fixtures_path)})' in result.output
