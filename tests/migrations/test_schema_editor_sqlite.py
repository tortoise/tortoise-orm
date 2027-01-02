from __future__ import annotations

import pytest

from tests.utils.fake_client import FakeClient
from tortoise import fields
from tortoise.context import TortoiseContext
from tortoise.migrations.constraints import UniqueConstraint
from tortoise.migrations.operations import AlterField, CreateModel, RemoveField
from tortoise.migrations.schema_editor.sqlite import SqliteSchemaEditor
from tortoise.migrations.schema_generator.state import State, StateApps
from tortoise.models import Model


class Widget(Model):
    id = fields.IntField(pk=True)
    slug = fields.CharField(max_length=50, unique=True)

    class Meta:
        table = "widget"
        app = "models"


@pytest.mark.asyncio
async def test_sqlite_add_field_unique_uses_index() -> None:
    client = FakeClient("sqlite")
    editor = SqliteSchemaEditor(client)

    await editor.add_field(Widget, "slug")

    assert len(client.executed) == 2
    add_column_sql = client.executed[0]
    unique_index_sql = client.executed[1]
    assert 'ALTER TABLE "widget" ADD COLUMN' in add_column_sql
    assert "UNIQUE" not in add_column_sql
    assert "CREATE UNIQUE INDEX" in unique_index_sql
    assert '"slug"' in unique_index_sql


@pytest.mark.asyncio
async def test_sqlite_constraint_name_used_for_drop() -> None:
    client = FakeClient("sqlite")
    editor = SqliteSchemaEditor(client)

    constraint = UniqueConstraint(fields=("slug",))
    constraint_name = editor._constraint_name_for_model(Widget, constraint)

    await editor.add_constraint(Widget, constraint)
    await editor.remove_constraint(Widget, constraint)

    assert constraint_name in client.executed[0]
    assert f'DROP INDEX "{constraint_name}"' in client.executed[1]


@pytest.mark.parametrize(
    "field_class, source_field",
    [
        (fields.ForeignKeyField, None),
        (fields.ForeignKeyField, "writer"),
        (fields.OneToOneField, None),
    ],
)
@pytest.mark.asyncio
async def test_sqlite_table_rebuild_with_relation(field_class, source_field) -> None:
    """A rebuild keeps the one column of a relation, and RemoveField drops it."""
    column = source_field or "author_id"
    async with TortoiseContext() as ctx:
        ctx.connections._init_config(
            {
                "default": {
                    "engine": "tortoise.backends.sqlite",
                    "credentials": {"file_path": ":memory:"},
                }
            }
        )
        client = ctx.connections.get("default")
        editor = SqliteSchemaEditor(client)
        state = State(models={}, apps=StateApps())

        async def run(*operations) -> None:
            for operation in operations:
                await operation.run("models", state, dry_run=False, state_editor=editor)

        await run(
            CreateModel("Author", [("id", fields.IntField(primary_key=True))]),
            CreateModel(
                "Book",
                [
                    ("id", fields.IntField(primary_key=True)),
                    ("title", fields.CharField(max_length=10)),
                    ("author", field_class("models.Author", source_field=source_field)),
                ],
            ),
        )
        await client.execute_script(
            "INSERT INTO author (id) VALUES (1);"
            f"INSERT INTO book (title, {column}) VALUES ('Dune', 1);"
        )

        await run(AlterField("Book", "title", fields.CharField(max_length=20)))
        rows = await client.execute_query_dict("SELECT * FROM book")
        assert rows == [{"id": 1, "title": "Dune", column: 1}]

        await run(RemoveField("Book", "author"))
        rows = await client.execute_query_dict("SELECT * FROM book")
        assert rows == [{"id": 1, "title": "Dune"}]
