import pytest

from tortoise import fields
from tortoise.contrib.test import tortoise_test_context
from tortoise.expressions import F
from tortoise.models import Model


class Folder(Model):
    id = fields.IntField(primary_key=True)
    meta = fields.JSONField()
    parent: fields.ForeignKeyNullableRelation["Folder"] = fields.ForeignKeyField(
        "models.Folder", null=True, related_name="children"
    )


@pytest.mark.asyncio
async def test_f_expression_json_path_column_name_in_joined_table():
    async with tortoise_test_context([__name__]):
        parent = await Folder.create(meta={"color": "red"})
        await Folder.create(meta={"color": "blue"}, parent=parent)

        # both sides of the self join have a "meta" column
        query = Folder.filter(children__id__gt=0).annotate(color=F("meta__color"))
        assert await query.values_list("color", flat=True) == ["red"]
