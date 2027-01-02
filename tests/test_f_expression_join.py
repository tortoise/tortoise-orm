import pytest

from tortoise import fields
from tortoise.contrib.postgres.search import SearchVector
from tortoise.contrib.test import tortoise_test_context
from tortoise.expressions import Expression, F
from tortoise.functions import Coalesce, Sum
from tortoise.models import Model


class Folder(Model):
    id = fields.IntField(primary_key=True)
    meta: fields.JSONField[dict] = fields.JSONField()
    parent: fields.ForeignKeyNullableRelation["Folder"] = fields.ForeignKeyField(
        "models.Folder", null=True, related_name="children"
    )


@pytest.mark.asyncio
async def test_f_expression_json_path_column_name_in_joined_table():
    async with tortoise_test_context([__name__]):
        # both sides of the self join have a "meta" column
        query = Folder.filter(children__id__gt=0).annotate(color=F("meta__color"))

        # only the SQL is checked, older SQLite versions cannot run JSON path queries
        assert '"folder"."meta"->>' in query.sql().replace(" ", "")


# Each join depends on the one before it. The order used to come from a set, which Python orders
# differently in each process, so the path is long enough to not pass by chance.
ANCESTOR_ID = "parent__parent__parent__parent__parent__parent__id"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "expression, expected",
    [
        (F(ANCESTOR_ID) + F("id"), 8),
        (F("id") - F(ANCESTOR_ID), 6),
        (Sum(F(ANCESTOR_ID) * 10), 10),
        (Coalesce("parent_id", F(ANCESTOR_ID)), 6),
    ],
)
async def test_expression_keeps_order_of_nested_joins(expression: Expression, expected: int):
    async with tortoise_test_context([__name__]):
        parent = None
        for pk in range(1, 8):
            parent = await Folder.create(id=pk, meta={}, parent=parent)

        query = Folder.filter(id=7).annotate(value=expression)
        assert await query.values_list("value", flat=True) == [expected]


@pytest.mark.asyncio
async def test_search_vector_keeps_order_of_nested_joins():
    async with tortoise_test_context([__name__]):
        # only the SQL is checked, full text search needs PostgreSQL
        sql = Folder.annotate(search=SearchVector(ANCESTOR_ID)).values("search").sql()
    assert sql.count(" JOIN ") == 6
