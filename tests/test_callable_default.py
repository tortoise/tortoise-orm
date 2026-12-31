from itertools import count

import pytest

from tests import testmodels
from tortoise.contrib.test import requireCapability
from tortoise.contrib.test.condition import NotEQ


@pytest.mark.asyncio
async def test_default_create(db):
    model = await testmodels.CallableDefault.create()
    assert model.callable_default == "callable_default"
    assert model.async_default == "async_callable_default"


@pytest.mark.asyncio
async def test_default_by_save(db):
    saved_model = testmodels.CallableDefault()
    await saved_model.save()
    assert saved_model.callable_default == "callable_default"
    assert saved_model.async_default == "async_callable_default"


@pytest.mark.asyncio
async def test_async_default_change(db):
    default_change = testmodels.CallableDefault()
    default_change.async_default = "changed"
    await default_change.save()
    assert default_change.async_default == "changed"


def patch_async_counter(monkeypatch, model, field_name):
    counter = count(1)

    async def default():
        return f"value_{next(counter)}"

    monkeypatch.setattr(model._meta.fields_map[field_name], "default", default)


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.parametrize("options", [{}, {"batch_size": 2}, {"ignore_conflicts": True}])
@pytest.mark.asyncio
async def test_async_default_bulk_create(db, monkeypatch, options):
    patch_async_counter(monkeypatch, testmodels.CallableDefault, "async_default")
    objects = [testmodels.CallableDefault() for _ in range(3)]
    objects.append(testmodels.CallableDefault(async_default="explicit"))
    await testmodels.CallableDefault.bulk_create(objects, **options)
    expected = ["value_1", "value_2", "value_3", "explicit"]
    assert [obj.async_default for obj in objects] == expected
    rows = await testmodels.CallableDefault.all().values_list("async_default", flat=True)
    assert sorted(rows) == sorted(expected)


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_async_default_bulk_create_update_fields(db, monkeypatch):
    existing = await testmodels.CallableDefault.create()
    patch_async_counter(monkeypatch, testmodels.CallableDefault, "async_default")
    await testmodels.CallableDefault.bulk_create(
        [testmodels.CallableDefault(id=existing.id)],
        update_fields=["async_default"],
        on_conflict=["id"],
    )
    assert (await testmodels.CallableDefault.get(id=existing.id)).async_default == "value_1"


@pytest.mark.asyncio
async def test_async_default_bulk_create_overrides_db_default(db, monkeypatch):
    patch_async_counter(monkeypatch, testmodels.DefaultModel, "char_default")
    await testmodels.DefaultModel.bulk_create([testmodels.DefaultModel()])
    assert (await testmodels.DefaultModel.get()).char_default == "value_1"


@pytest.mark.asyncio
async def test_async_default_bulk_create_error_inserts_nothing(db, monkeypatch):
    values = iter(["first"])

    async def default():
        if value := next(values, None):
            return value
        raise ValueError("default failed")

    field = testmodels.CallableDefault._meta.fields_map["async_default"]
    monkeypatch.setattr(field, "default", default)
    objects = [testmodels.CallableDefault() for _ in range(2)]
    with pytest.raises(ValueError):
        await testmodels.CallableDefault.bulk_create(objects, batch_size=1)
    assert await testmodels.CallableDefault.all().count() == 0
