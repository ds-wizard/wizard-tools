import json
import logging
import pathlib

import pytest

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
