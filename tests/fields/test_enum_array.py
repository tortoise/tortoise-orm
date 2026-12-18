from enum import Enum, IntEnum

import pytest

from tests import testmodels_postgres as testmodels
from tests.testmodels_postgres import Color, Permission
from tortoise.contrib.postgres.fields import EnumArrayField
from tortoise.contrib.test import requireCapability
from tortoise.exceptions import ConfigurationError, IntegrityError, ValidationError

_Model = testmodels.EnumArrayFields


def test_sql_types() -> None:
    fields_map = testmodels.EnumArrayFields._meta.fields_map
    assert fields_map["permissions"].SQL_TYPE == "SMALLINT[]"
    assert fields_map["colors"].SQL_TYPE == "VARCHAR(5)[]"
    assert EnumArrayField(Color, max_length=32).SQL_TYPE == "VARCHAR(32)[]"


def test_auto_description() -> None:
    assert EnumArrayField(Permission).description == "READ: 1\nWRITE: 2\nADMIN: 3"
    assert EnumArrayField(Color).description == "RED: red\nGREEN: green\nBLUE: blue"
    assert EnumArrayField(Color, description="custom").description == "custom"


def test_int_enum_out_of_range() -> None:
    class Big(IntEnum):
        HUGE = 40000

    with pytest.raises(ConfigurationError):
        EnumArrayField(Big)


def test_not_an_enum() -> None:
    with pytest.raises(ConfigurationError):
        EnumArrayField(int)  # type: ignore[arg-type]


def test_empty_char_enum() -> None:
    class Empty(Enum):
        pass

    with pytest.raises(ConfigurationError):
        EnumArrayField(Empty)


def test_to_db_value_and_back() -> None:
    field = EnumArrayField(Permission)
    assert field.to_db_value([Permission.READ, 2], _Model) == [1, 2]
    assert field.to_python_value([1, 3]) == [Permission.READ, Permission.ADMIN]

    char_field = EnumArrayField(Color, null=True)
    assert char_field.to_db_value([Color.RED, "blue"], _Model) == ["red", "blue"]
    assert char_field.to_python_value(["green"]) == [Color.GREEN]
    assert char_field.to_db_value(None, _Model) is None
    assert char_field.to_python_value(None) is None


def test_to_db_value_invalid() -> None:
    with pytest.raises(ValidationError):
        EnumArrayField(Permission).to_db_value([99], _Model)
    with pytest.raises(ValidationError):
        EnumArrayField(Color).to_db_value(["purple"], _Model)


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_empty(db_array_fields):
    with pytest.raises(IntegrityError):
        await testmodels.EnumArrayFields.create()


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_create(db_array_fields):
    obj0 = await testmodels.EnumArrayFields.create(
        permissions=[Permission.READ, Permission.WRITE], colors=["red", Color.BLUE]
    )
    obj = await testmodels.EnumArrayFields.get(id=obj0.id)
    assert obj.permissions == [Permission.READ, Permission.WRITE]
    assert all(isinstance(p, Permission) for p in obj.permissions)
    assert obj.colors == [Color.RED, Color.BLUE]
    assert all(isinstance(c, Color) for c in obj.colors)
    assert obj.colors_default == [Color.RED]
    await obj.save()
    obj2 = await testmodels.EnumArrayFields.get(id=obj.id)
    assert obj == obj2


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_null_and_empty(db_array_fields):
    obj0 = await testmodels.EnumArrayFields.create(permissions=[])
    obj = await testmodels.EnumArrayFields.get(id=obj0.id)
    assert obj.permissions == []
    assert obj.colors is None


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_invalid_value(db_array_fields):
    with pytest.raises(ValueError):
        await testmodels.EnumArrayFields.create(permissions=[42])
    with pytest.raises(ValueError):
        await testmodels.EnumArrayFields.create(permissions=[1], colors=["purple"])
    obj = await testmodels.EnumArrayFields.create(permissions=[1])
    with pytest.raises(ValidationError):
        await testmodels.EnumArrayFields.filter(id=obj.id).update(colors=["purple"])


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_update(db_array_fields):
    obj0 = await testmodels.EnumArrayFields.create(permissions=[Permission.READ])
    await testmodels.EnumArrayFields.filter(id=obj0.id).update(
        permissions=[Permission.ADMIN], colors=[Color.GREEN]
    )
    obj = await testmodels.EnumArrayFields.get(id=obj0.id)
    assert obj.permissions == [Permission.ADMIN]
    assert obj.colors == [Color.GREEN]


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_values(db_array_fields):
    obj0 = await testmodels.EnumArrayFields.create(
        permissions=[Permission.READ], colors=[Color.RED]
    )
    values = await testmodels.EnumArrayFields.get(id=obj0.id).values("permissions", "colors")
    assert values == {"permissions": [Permission.READ], "colors": [Color.RED]}
    flat = await testmodels.EnumArrayFields.get(id=obj0.id).values_list("colors", flat=True)
    assert flat == [Color.RED]


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_eq_filter(db_array_fields):
    obj1 = await testmodels.EnumArrayFields.create(permissions=[Permission.READ, Permission.WRITE])
    await testmodels.EnumArrayFields.create(permissions=[Permission.READ])

    found = await testmodels.EnumArrayFields.filter(permissions=[Permission.READ, Permission.WRITE])
    assert found == [obj1]
    found = await testmodels.EnumArrayFields.filter(permissions=[1, 2])
    assert found == [obj1]


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_contains(db_array_fields):
    obj1 = await testmodels.EnumArrayFields.create(
        permissions=[Permission.READ, Permission.WRITE], colors=[Color.RED, Color.GREEN]
    )
    obj2 = await testmodels.EnumArrayFields.create(
        permissions=[Permission.ADMIN], colors=[Color.BLUE]
    )

    assert await testmodels.EnumArrayFields.filter(permissions__contains=[Permission.WRITE]) == [
        obj1
    ]
    assert await testmodels.EnumArrayFields.filter(colors__contains=["blue"]) == [obj2]
    assert await testmodels.EnumArrayFields.filter(colors__contains=[Color.RED, Color.BLUE]) == []


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_contained_by_and_overlap(db_array_fields):
    obj1 = await testmodels.EnumArrayFields.create(
        permissions=[Permission.READ], colors=[Color.RED, Color.GREEN]
    )
    obj2 = await testmodels.EnumArrayFields.create(
        permissions=[Permission.ADMIN], colors=[Color.BLUE]
    )

    found = await testmodels.EnumArrayFields.filter(
        colors__contained_by=[Color.RED, Color.GREEN, Color.BLUE]
    ).order_by("id")
    assert found == [obj1, obj2]
    found = await testmodels.EnumArrayFields.filter(
        permissions__contained_by=[Permission.READ, Permission.WRITE]
    )
    assert found == [obj1]
    found = await testmodels.EnumArrayFields.filter(colors__overlap=[Color.BLUE, "green"]).order_by(
        "id"
    )
    assert found == [obj1, obj2]
    assert await testmodels.EnumArrayFields.filter(permissions__overlap=[Permission.WRITE]) == []


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_len(db_array_fields):
    obj1 = await testmodels.EnumArrayFields.create(permissions=[Permission.READ, Permission.WRITE])
    await testmodels.EnumArrayFields.create(permissions=[Permission.READ])
    assert await testmodels.EnumArrayFields.filter(permissions__len=2) == [obj1]


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_filter_invalid_value(db_array_fields):
    with pytest.raises(ValidationError):
        await testmodels.EnumArrayFields.filter(colors__contains=["purple"])
