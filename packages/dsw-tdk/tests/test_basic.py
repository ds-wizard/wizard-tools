import runpy
import sys

import pytest

from click.testing import CliRunner

from dsw.tdk import main


def test_base_version_works():
    runner = CliRunner()
    result = runner.invoke(main, ['--version'])
    assert result.exit_code == 0


def test_run_as_module_works(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['dsw-tdk', '--version'])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module('dsw.tdk', run_name='__main__')
    assert exc_info.value.code == 0


def test_base_help_works():
    runner = CliRunner()
    result = runner.invoke(main, ['--help'])
    assert result.exit_code == 0


@pytest.mark.parametrize(
    'cmd', ['new', 'list', 'get', 'put', 'verify', 'package', 'unpackage']
)
def test_command_help_works(cmd):
    runner = CliRunner()
    result = runner.invoke(main, [cmd, '--help'])
    assert result.exit_code == 0
