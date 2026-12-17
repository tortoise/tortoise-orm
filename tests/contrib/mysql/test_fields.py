import uuid

import pytest

from tests import testmodels_mysql
from tortoise.contrib import test
from tortoise.contrib.mysql.fields import UUIDField


@pytest.mark.parametrize("binary_compression", [True, False])
def test_mysql_uuid_field_none(binary_compression):
    field = UUIDField(binary_compression=binary_compression, null=True)
    assert field.to_db_value(None, None) is None


def test_mysql_uuid_field_binary_value():
    value = uuid.uuid4()
    field = UUIDField(null=True)
    assert field.to_db_value(value, None) == value.bytes


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_mysql_uuid_field_nullable_round_trip(db_mysql_models):
    obj = await testmodels_mysql.UUIDNullableFields.create(data=uuid.uuid4(), data_null=None)
    fetched = await testmodels_mysql.UUIDNullableFields.get(id=obj.id)
    assert fetched.data_null is None


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_mysql_uuid_field_non_nullable_rejects_none(db_mysql_models):
    with pytest.raises(ValueError, match="data is non nullable field, but null was passed"):
        await testmodels_mysql.UUIDNullableFields.create(data=None, data_null=None)
