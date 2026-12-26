"""A failed command is handed back to the backend only when it will be tried again."""
import datetime

import pytest

from dsw.command_queue.command_queue import (
    CommandJobError,
    CommandJobTimeoutError,
    CommandPostponedError,
    CommandQueue,
    CommandWorker,
    FatalCommandQueueError,
    ProcessResult,
)
from dsw.command_queue.query import CommandQueries
from dsw.database.model import PersistentCommand


class FailingWorker(CommandWorker):

    def __init__(self, error: Exception | None):
        self.error = error

    def work(self, command: PersistentCommand):
        if self.error is not None:
            raise self.error


class FakeDatabase:

    def __init__(self):
        self.queries: list[str] = []

    def execute_query(self, query: str, **kwargs):
        self.queries.append(query)


def make_command(attempts: int, max_attempts: int = 3) -> PersistentCommand:
    return PersistentCommand(
        uuid='cmd-1', state='NewPersistentCommandState', component='mailer',
        function='sendMail', body={}, last_error_message=None, attempts=attempts,
        max_attempts=max_attempts, tenant_uuid='tenant', created_by=None,
        created_at=None, updated_at=None,
    )


def process(monkeypatch, error: Exception | None, attempts: int) -> tuple[list[str], object]:
    queue = CommandQueue.__new__(CommandQueue)
    queue.worker = FailingWorker(error)
    queue.db = FakeDatabase()
    queue.queries = CommandQueries(channel='mailer')
    queue.work_timeout = 10
    monkeypatch.setattr(queue, '_start_command', lambda **_: True)
    monkeypatch.setattr(queue, '_commit', lambda: None)
    monkeypatch.setattr(queue, '_rollback_work', lambda: None)
    monkeypatch.setattr(queue, '_abandon_connection', lambda: None)
    if isinstance(error, CommandJobTimeoutError):
        def time_out(_):
            raise error
        monkeypatch.setattr(queue, '_do_work', time_out)
        with pytest.raises(FatalCommandQueueError):
            queue._process(make_command(attempts=attempts))
        return queue.db.queries, None
    result = queue._process(make_command(attempts=attempts))
    return queue.db.queries, result


ERRORS = [
    ValueError('boom'),
    CommandJobError(job_id='cmd-1', message='boom', try_again=True),
    CommandJobTimeoutError(timeout=10),
]


@pytest.mark.parametrize('error', ERRORS, ids=lambda e: type(e).__name__)
def test_failure_with_attempts_left_clears_lambda_invoked(monkeypatch, error):
    queries, _ = process(monkeypatch, error, attempts=0)
    assert queries == [CommandQueries('mailer').query_command_error()]
    assert 'lambda_invoked = FALSE' in queries[0]


@pytest.mark.parametrize('error', ERRORS, ids=lambda e: type(e).__name__)
def test_failure_of_last_attempt_keeps_lambda_invoked(monkeypatch, error):
    queries, _ = process(monkeypatch, error, attempts=2)
    assert queries == [CommandQueries.query_command_error_stop()]
    assert 'lambda_invoked' not in queries[0]


def test_failure_without_retry_keeps_lambda_invoked(monkeypatch):
    error = CommandJobError(job_id='cmd-1', message='boom', try_again=False)
    queries, _ = process(monkeypatch, error, attempts=0)
    assert queries == [CommandQueries.query_command_error_stop()]


def test_success_keeps_lambda_invoked(monkeypatch):
    queries, result = process(monkeypatch, None, attempts=0)
    assert result is ProcessResult.DONE
    assert queries == [CommandQueries.query_command_done()]
    assert 'lambda_invoked' not in queries[0]


@pytest.mark.parametrize(('attempts', 'pause'), [(0, 0), (2, 3)])  # minutes
def test_postponed_command_keeps_its_attempts(monkeypatch, attempts, pause):
    until = datetime.datetime(2026, 12, 26, 12, 0, tzinfo=datetime.UTC)
    stored, reported = [], []
    monkeypatch.setattr(FakeDatabase, 'execute_query',
                        lambda self, query, **kwargs: stored.append((query, kwargs)))
    monkeypatch.setattr(FailingWorker, 'process_exception', lambda self, e: reported.append(e))
    _, result = process(monkeypatch, CommandPostponedError(until, 'too early'), attempts=attempts)
    assert result is ProcessResult.POSTPONED
    [(query, values)] = stored
    assert query == CommandQueries('mailer').query_command_error()
    assert values['attempts'] == attempts
    # it is fetched after the pause, see query_get_command
    assert values['updated_at'] + datetime.timedelta(minutes=pause) == until
    assert values['error_message'] == 'Postponed until 2026-12-26T12:00:00+00:00: too early'
    assert reported == []


@pytest.mark.parametrize('body', ['{', '', '{"a": 1,}'])
def test_unreadable_command_is_failed_and_the_queue_goes_on(monkeypatch, body):
    rows = [dict(vars(make_command(attempts=1)), uuid='broken', body=body),
            dict(vars(make_command(attempts=0)), uuid='good', body='{}'), None]
    stored, reported, processed = [], [], []
    queue = CommandQueue.__new__(CommandQueue)
    queue.worker = FailingWorker(None)
    queue.queries = CommandQueries(channel='mailer')
    queue._interrupted = False
    monkeypatch.setattr('dsw.command_queue.command_queue.FAILED_COMMAND_DELAY', 0)
    monkeypatch.setattr(queue.worker, 'process_exception', reported.append)
    monkeypatch.setattr(queue, '_fetch_row', lambda: rows.pop(0))
    monkeypatch.setattr(queue, '_store_result', lambda **kwargs: stored.append(kwargs))
    monkeypatch.setattr(queue, '_process', lambda c: processed.append(c) or ProcessResult.DONE)
    queue._fetch_and_process_queued()
    assert [command.uuid for command in processed] == ['good']
    [result] = stored
    assert result['uuid'] == 'broken'
    assert result['attempts'] == 2
    assert result['query'] == CommandQueries.query_command_error_stop()
    assert 'Cannot read the command' in result['message']
    assert len(reported) == 1


@pytest.mark.parametrize('column', [{'lambda_invoked': True}, {}], ids=['column', 'no column'])
def test_failure_is_stored_without_lambda_invoked_column(monkeypatch, column):
    row = dict(vars(make_command(attempts=0)), body='{}', **column)
    queue = CommandQueue.__new__(CommandQueue)
    queue.worker = FailingWorker(ValueError('boom'))
    queue.db = FakeDatabase()
    queue.queries = CommandQueries(channel='mailer')
    queue.work_timeout = 10
    monkeypatch.setattr('dsw.command_queue.command_queue.FAILED_COMMAND_DELAY', 0)
    monkeypatch.setattr(queue, '_fetch_row', lambda: row)
    monkeypatch.setattr(queue, '_start_command', lambda **_: True)
    monkeypatch.setattr(queue, '_commit', lambda: None)
    monkeypatch.setattr(queue, '_rollback_work', lambda: None)
    queue.fetch_and_process()
    [query] = queue.db.queries
    assert "state = 'ErrorPersistentCommandState'" in query
    assert ('lambda_invoked = FALSE' in query) is bool(column)
