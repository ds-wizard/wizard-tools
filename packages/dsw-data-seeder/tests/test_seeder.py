import types

import pytest

from dsw.data_seeder.context import Context
from dsw.data_seeder.seeder import DataSeeder
from dsw.database.model import PersistentCommand


TENANT = '00000000-0000-0000-0000-0000000000aa'


@pytest.fixture
def seeder(monkeypatch):
    monkeypatch.setattr(Context, 'get', lambda: types.SimpleNamespace(update_trace_id=str))
    instance = DataSeeder.__new__(DataSeeder)
    instance._default_recipe_name = 'default'
    instance.recipe = types.SimpleNamespace(init_wait=0)
    instance.seeded = []
    monkeypatch.setattr(instance, '_prepare_recipe', lambda recipe_name: None)
    monkeypatch.setattr(instance, '_execute', lambda tenant_uuid: instance.seeded.append(tenant_uuid))
    return instance


def command(tenant_uuid: str) -> PersistentCommand:
    return PersistentCommand(
        uuid='cmd-1', state='New', component='data_seeder', function='seed',
        body={'tenantUuid': tenant_uuid}, last_error_message=None, attempts=0, max_attempts=3,
        tenant_uuid=TENANT, created_by=None, created_at=None, updated_at=None,
    )


def test_seeds_the_tenant_of_the_command(seeder):
    seeder.work(command(TENANT))
    assert seeder.seeded == [TENANT]


def test_another_tenant_is_refused(seeder):
    with pytest.raises(ValueError, match='not the tenant of the command'):
        seeder.work(command('00000000-0000-0000-0000-0000000000bb'))
    assert seeder.seeded == []


def test_tenant_is_a_uuid(seeder):
    with pytest.raises(ValueError):
        seeder.seed(tenant_uuid='tenant', recipe_name='default')
    assert seeder.seeded == []
