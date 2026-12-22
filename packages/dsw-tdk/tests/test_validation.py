import pytest

from dsw.tdk.model import Step
from dsw.tdk.validation import StepValidator


def _content_type_errors(content_type: str):
    step = Step(name='jinja', options={
        'template': 'src/template.j2',
        'content-type': content_type,
        'extension': 'txt',
    })
    return StepValidator.collect_errors(step)


@pytest.mark.parametrize('content_type', [
    'text/html', 'application/ld+json', 'application/rdf+xml', 'image/svg+xml',
])
def test_valid_content_type(content_type):
    assert _content_type_errors(content_type) == []


@pytest.mark.parametrize('content_type', ['html', 'text/', '/html', 'text/html/x', 'text/ht ml'])
def test_invalid_content_type(content_type):
    errors = _content_type_errors(content_type)
    assert [e.message for e in errors] == ['Content type should be valid IANA media type']
