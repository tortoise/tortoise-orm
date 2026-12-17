import uuid

import pytest

from tortoise.contrib.mysql.fields import UUIDField
from tortoise.models import Model


@pytest.mark.parametrize("binary_compression", [True, False])
def test_mysql_uuid_field_none(binary_compression):
    field = UUIDField(binary_compression=binary_compression, null=True)
    assert field.to_db_value(None, Model) is None


def test_mysql_uuid_field_binary_value():
    value = uuid.uuid4()
    field = UUIDField(null=True)
    assert field.to_db_value(value, Model) == value.bytes
