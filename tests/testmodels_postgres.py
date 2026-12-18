from enum import Enum, IntEnum

from tortoise import Model, fields
from tortoise.contrib.postgres.fields import ArrayField, EnumArrayField


class Permission(IntEnum):
    READ = 1
    WRITE = 2
    ADMIN = 3


class Color(str, Enum):
    RED = "red"
    GREEN = "green"
    BLUE = "blue"


class ArrayFields(Model):
    id = fields.IntField(primary_key=True)
    array = ArrayField()
    array_null = ArrayField(null=True)
    array_str = ArrayField(element_type="varchar(1)", null=True)
    array_smallint = ArrayField(element_type="smallint", null=True)


class EnumArrayFields(Model):
    id = fields.IntField(primary_key=True)
    permissions = EnumArrayField(Permission)
    colors = EnumArrayField(Color, null=True)
    colors_default = EnumArrayField(Color, default=[Color.RED])
