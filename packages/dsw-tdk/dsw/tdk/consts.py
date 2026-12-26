from __future__ import annotations

import pathlib
import re
from importlib.metadata import PackageNotFoundError, version

import pathspec

from dsw.models.versions import DOCUMENT_TEMPLATE_METAMODEL_VERSION


APP = 'dsw-tdk'
PACKAGE_NAME = 'dsw-tdk'

METAMODEL_VERSION_MAJOR = DOCUMENT_TEMPLATE_METAMODEL_VERSION.major
METAMODEL_VERSION_MINOR = DOCUMENT_TEMPLATE_METAMODEL_VERSION.minor
METAMODEL_VERSION = str(DOCUMENT_TEMPLATE_METAMODEL_VERSION)

try:
    __version__ = version(PACKAGE_NAME)
except PackageNotFoundError:
    __version__ = '0.0.0'
VERSION = __version__

REGEX_SEMVER = re.compile(r'^[0-9]+\.[0-9]+\.[0-9]+$')
REGEX_WIZARD_ID = re.compile(r'^[a-zA-Z0-9-_.]+$')
REGEX_MIME_TYPE = re.compile(r'^(?![-])(?!.*[-]$)[-\w.]+/[-\w.+]+$')

#: default limits of a template package or a knowledge model bundle once unpacked
MAX_UNPACKED_FILES = 10_000
MAX_UNPACKED_SIZE = 200 * 1024 * 1024

DEFAULT_LIST_FORMAT = '{template.coordinates:<50} {template.name:<30} [{template.uuid}]'
DEFAULT_ENCODING = 'utf-8'
DEFAULT_LANGUAGE = 'en'
DEFAULT_README = pathlib.Path('README.md')

POT_FILE_DEFAULT = 'template.pot'

TEMPLATE_FILE = 'template.json'
PathspecFactory = pathspec.patterns.GitWildMatchPattern
