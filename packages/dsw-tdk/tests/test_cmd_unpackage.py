import json
import pathlib
import zipfile

import click.testing
import pytest

from dsw.tdk import main


def test_unpackage_ok(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    runner = click.testing.CliRunner()
    zip_file = fixtures_path / 'my-template.zip'
    with runner.isolated_filesystem(temp_dir=tmp_path) as isolated_dir:
        root_dir = pathlib.Path(isolated_dir)
        template_dir = root_dir / 'extracted'

        result = runner.invoke(main, args=['unpackage', zip_file.as_posix(), '-o', template_dir.as_posix()])
        assert result.exit_code == 0
        assert (template_dir / 'template.json').exists()
        assert (template_dir / 'README.md').exists()


def test_unpackage_without_force(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    runner = click.testing.CliRunner()
    zip_file = fixtures_path / 'my-template.zip'
    with runner.isolated_filesystem(temp_dir=tmp_path) as isolated_dir:
        root_dir = pathlib.Path(isolated_dir)
        template_dir = root_dir / 'extracted'
        template_dir.mkdir()

        result = runner.invoke(main, args=['unpackage', zip_file.as_posix(), '-o', template_dir.as_posix()])
        assert result.exit_code == 1
        assert not (template_dir / 'template.json').exists()
        assert not (template_dir / 'README.md').exists()


def test_unpackage_with_force(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    runner = click.testing.CliRunner()
    zip_file = fixtures_path / 'my-template.zip'
    with runner.isolated_filesystem(temp_dir=tmp_path) as isolated_dir:
        root_dir = pathlib.Path(isolated_dir)
        template_dir = root_dir / 'extracted'
        template_dir.mkdir()

        result = runner.invoke(main, args=['unpackage', zip_file.as_posix(), '-f', '-o', template_dir.as_posix()])
        assert result.exit_code == 0
        assert (template_dir / 'template.json').exists()
        assert (template_dir / 'README.md').exists()


def test_unpackage_with_faulty(fixtures_path: pathlib.Path, tmp_path: pathlib.Path):
    runner = click.testing.CliRunner()
    zip_file = fixtures_path / 'my-template-faulty.zip'
    with runner.isolated_filesystem(temp_dir=tmp_path) as isolated_dir:
        root_dir = pathlib.Path(isolated_dir)
        template_dir = root_dir / 'extracted'

        result = runner.invoke(main, args=['unpackage', zip_file.as_posix(), '-o', template_dir.as_posix()])
        assert result.exit_code == 1


def make_package(path: pathlib.Path, *, files: dict[str, str] | None = None,
                 assets: dict[str, bytes] | None = None, **descriptor) -> pathlib.Path:
    with zipfile.ZipFile(path, 'w') as pkg:
        pkg.writestr('template/template.json', json.dumps({
            'id': 'demo', 'version': '1.0.0', 'readme': '# Demo',
            'files': [{'fileName': name, 'content': content}
                      for name, content in (files or {}).items()],
            **descriptor,
        }))
        for name, content in (assets or {}).items():
            pkg.writestr(f'template/assets/{name}', content)
    return path


def unpackage(*args: str):
    return click.testing.CliRunner().invoke(main, args=['unpackage', *args])


@pytest.fixture
def workdir(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    path = tmp_path / 'work'
    path.mkdir()
    monkeypatch.chdir(path)
    return path


def test_unpackage_files_and_assets(workdir: pathlib.Path):
    package = make_package(workdir / 'p.zip', files={'src/index.html.j2': 'text'},
                           assets={'src/logo.png': b'png'})
    result = unpackage(package.as_posix())
    assert result.exit_code == 0, result.output
    assert (workdir / 'demo/src/index.html.j2').read_text(encoding='utf-8') == 'text'
    assert (workdir / 'demo/src/logo.png').read_bytes() == b'png'


def test_unpackage_replaces_only_template_projects(workdir: pathlib.Path):
    package = make_package(workdir / 'p.zip')
    (workdir / 'demo').mkdir()
    (workdir / 'demo/notes.txt').write_text('mine', encoding='utf-8')
    result = unpackage('--force', package.as_posix())
    assert result.exit_code == 1
    assert 'not a template project' in result.output
    assert (workdir / 'demo/notes.txt').exists()

    (workdir / 'demo/template.json').write_text('{}', encoding='utf-8')
    result = unpackage('--force', package.as_posix())
    assert result.exit_code == 0, result.output
    assert not (workdir / 'demo/notes.txt').exists()


@pytest.mark.parametrize(('option', 'refused'), [('files', 2), ('size', 1000)])
def test_unpackage_limits(workdir: pathlib.Path, option: str, refused: int):
    package = make_package(workdir / 'p.zip', assets={'a.png': b'a' * 500, 'b.png': b'b' * 500})
    runner = click.testing.CliRunner()
    args = [f'--max-unpacked-{option}', str(refused), 'unpackage', package.as_posix()]
    result = runner.invoke(main, args=args)
    assert result.exit_code == 1
    assert 'more than' in result.output
    assert not (workdir / 'demo').exists()
    # without the option, the limit is read from the environment, but not from a .env file
    name = f'DSW_MAX_UNPACKED_{option.upper()}'
    assert runner.invoke(main, args=args[2:], env={name: str(refused)}).exit_code == 1
    (workdir / '.env').write_text(f'{name}={refused}', encoding='utf-8')
    result = runner.invoke(main, args=args[2:])
    assert result.exit_code == 0, result.output
