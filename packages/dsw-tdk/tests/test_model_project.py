import asyncio
import json
import logging
import pathlib

import pytest

from dsw.tdk import consts
from dsw.tdk.core import TDKCore
from dsw.tdk.model import TemplateProject


WARNING = 'No _tdk section in template.json, using the default _tdk.files'


@pytest.mark.parametrize(('tdk_section', 'warnings'), [
    ({}, [WARNING]),
    ({'_tdk': {}}, []),
])
def test_default_files_without_tdk_config(tmp_path: pathlib.Path, caplog, tdk_section, warnings):
    descriptor = {'id': 'test', 'version': '1.0.0', **tdk_section}
    (tmp_path / 'template.json').write_text(json.dumps(descriptor))
    (tmp_path / 'README.md').write_text('# Test')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'template.j2').write_text('Test')

    project = TemplateProject(tmp_path, logging.getLogger('test'))
    project.load()

    assert list(project.safe_template.files) == ['src/template.j2']
    assert caplog.messages == warnings


@pytest.fixture
def project(tmp_path: pathlib.Path) -> TemplateProject:
    template_dir = tmp_path / 'demo'
    (template_dir / 'src').mkdir(parents=True)
    (tmp_path / 'other').mkdir()
    (tmp_path / 'other' / 'notes.txt').write_text('mine')
    (template_dir / 'README.md').write_text('# Demo')
    (template_dir / 'src' / 'a.j2').write_text('a')
    (template_dir / 'template.json').write_text(json.dumps({'id': 'demo', 'version': '1.0.0'}))
    return TemplateProject(template_dir, logging.getLogger('test'))


def test_links_within_the_project_are_files(project: TemplateProject):
    (project.template_dir / 'src' / 'b.j2').symlink_to(project.template_dir / 'src' / 'a.j2')
    project.load()
    assert project.safe_template.files['src/b.j2'].content == b'a'


def test_default_files_without_contexts_and_documents(project: TemplateProject):
    for name in ('context.json', 'src/plan.context.json', 'contexts/1.json', 'output/plan.html',
                 'src/output/part.j2'):
        path = project.template_dir / name
        path.parent.mkdir(exist_ok=True)
        path.write_text('{}')
    project.load()
    assert sorted(project.safe_template.files) == ['src/a.j2', 'src/output/part.j2']


def test_files_are_listed_before_upload(project: TemplateProject, caplog, monkeypatch):
    core = TDKCore()
    core.project = project
    core.remote_version, core.remote_metamodel_version = '5.2.0', consts.METAMODEL_VERSION
    project.load()
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError, match='DSW API client'):
        asyncio.run(core.store_remote(force=False))  # stops at the first request
    assert 'Template file to upload: src/a.j2' in caplog.text
