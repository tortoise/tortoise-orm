"""Rebuilding a SQLite table must not run ``ON DELETE`` on the rows referencing it."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tests.utils.multiline import multiline_code
from tests.utils.purge import purge_app_modules
from tortoise.context import TortoiseContext
from tortoise.exceptions import IntegrityError, OperationalError
from tortoise.migrations.executor import MigrationExecutor, MigrationTarget
from tortoise.transactions import in_transaction

APP = "rebuild"

INITIAL = """
    ops.CreateModel(name="Tag", fields=[("id", fields.IntField(primary_key=True))]),
    ops.CreateModel(
        name="A",
        fields=[
            ("id", fields.IntField(primary_key=True)),
            ("name", fields.CharField(max_length=10)),
            ("parent", fields.ForeignKeyField("rebuild.A", null=True, related_name="kids")),
            ("tags", fields.ManyToManyField("rebuild.Tag", related_name="owners")),
        ],
    ),
    ops.CreateModel(
        name="Cascading",
        fields=[
            ("id", fields.IntField(primary_key=True)),
            ("a", fields.ForeignKeyField("rebuild.A", related_name="cascading")),
        ],
    ),
    ops.CreateModel(
        name="Nulling",
        fields=[
            ("id", fields.IntField(primary_key=True)),
            ("a", fields.ForeignKeyField(
                "rebuild.A", null=True, on_delete=fields.SET_NULL, related_name="nulling"
            )),
        ],
    ),
    ops.CreateModel(
        name="Restricting",
        fields=[
            ("id", fields.IntField(primary_key=True)),
            ("a", fields.ForeignKeyField(
                "rebuild.A", on_delete=fields.RESTRICT, related_name="restricting"
            )),
        ],
    ),
"""

ALTER = 'ops.AlterField(model_name="A", name="name", field=fields.CharField(max_length=20)),'

SEED = (
    "INSERT INTO tag (id) VALUES (1)",
    "INSERT INTO a (id, name, parent_id) VALUES (1, 'x', NULL), (2, 'y', 1)",
    "INSERT INTO a_tag (a_id, tag_id) VALUES (1, 1)",
    "INSERT INTO cascading (id, a_id) VALUES (1, 1)",
    "INSERT INTO nulling (id, a_id) VALUES (1, 1)",
    "INSERT INTO restricting (id, a_id) VALUES (1, 1)",
)

TABLES = ("a", "a_tag", "cascading", "nulling", "restricting")


def _write_migrations(tmp_path: Path, second: str, *, atomic: bool = True) -> str:
    purge_app_modules(APP)
    migrations_dir = tmp_path / APP / "migrations"
    migrations_dir.mkdir(parents=True)
    (tmp_path / APP / "__init__.py").write_text("", encoding="ascii")
    (migrations_dir / "__init__.py").write_text("", encoding="ascii")
    for name, dependencies, operations in (
        ("0001_initial", [], INITIAL),
        ("0002_change", [(APP, "0001_initial")], second),
    ):
        text = multiline_code(
            """
            from tortoise import fields, migrations
            from tortoise.migrations import operations as ops


            async def delete_tag(apps, schema_editor):
                await schema_editor.client.execute_query("DELETE FROM tag")


            async def add_orphan(apps, schema_editor):
                await schema_editor.client.execute_query("INSERT INTO cascading VALUES (9, 99)")


            class Migration(migrations.Migration):
            """
        )
        text += f"\n    dependencies = {dependencies!r}\n    atomic = {atomic}\n"
        text += f"    operations = [{operations}]\n"
        (migrations_dir / f"{name}.py").write_text(text, encoding="ascii")
    return f"{APP}.migrations"


@pytest.fixture(params=["file", "memory"])
def file_path(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    return str(tmp_path / "db.sqlite3") if request.param == "file" else ":memory:"


@pytest.fixture
def context(tmp_path: Path, file_path: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(tmp_path))

    async def setup(
        second: str = ALTER, *, atomic: bool = True, pragmas: dict | None = None
    ) -> AsyncIterator[MigrationExecutor]:
        module = _write_migrations(tmp_path, second, atomic=atomic)
        async with TortoiseContext() as ctx:
            ctx.connections._init_config(
                {
                    "default": {
                        "engine": "tortoise.backends.sqlite",
                        "credentials": {"file_path": file_path, **(pragmas or {})},
                    }
                }
            )
            connection = ctx.connections.get("default")
            executor = MigrationExecutor(
                connection,
                {APP: {"models": [], "default_connection": "default", "migrations": module}},
            )
            await executor.migrate([MigrationTarget(APP, "0001_initial")])
            for statement in SEED:
                await connection.execute_query(statement)
            try:
                yield executor
            finally:
                await connection.close()

    return setup


async def _rows(executor: MigrationExecutor) -> dict[str, list[tuple]]:
    return {
        table: [
            tuple(row.values())
            for row in await executor.connection.execute_query_dict(
                f"SELECT * FROM {table} ORDER BY 1, 2"  # nosec B608
            )
        ]
        for table in TABLES
    }


async def _foreign_keys(executor: MigrationExecutor) -> int:
    rows = await executor.connection.execute_query_dict("PRAGMA foreign_keys")
    return rows[0]["foreign_keys"]


async def _latest(executor: MigrationExecutor) -> None:
    await executor.migrate([MigrationTarget(APP, "__latest__")])


@pytest.mark.parametrize("restricting", [True, False])
@pytest.mark.parametrize("atomic", [True, False])
@pytest.mark.asyncio
async def test_rebuild_keeps_referencing_rows(context, atomic: bool, restricting: bool) -> None:
    async for executor in context(atomic=atomic):
        if not restricting:
            # A RESTRICT row makes DROP TABLE fail before anything else is lost
            await executor.connection.execute_query("DELETE FROM restricting")
        before = await _rows(executor)

        await _latest(executor)
        assert await _rows(executor) == before

        await executor.migrate([MigrationTarget(APP, "0001_initial")])
        assert await _rows(executor) == before
        assert await _foreign_keys(executor) == 1


@pytest.mark.asyncio
async def test_rebuild_leaves_disabled_foreign_keys_off(context) -> None:
    async for executor in context(pragmas={"foreign_keys": "OFF"}):
        await _latest(executor)

        assert await _foreign_keys(executor) == 0


@pytest.mark.parametrize(
    "code, message",
    [
        ("add_orphan", "1 in 'cascading' referencing 'a'"),
        # ON DELETE does not run while a table may be rebuilt, so this leaves an orphan
        ("delete_tag", "1 in 'a_tag' referencing 'tag'"),
    ],
)
@pytest.mark.asyncio
async def test_rebuild_rolls_back_new_violations(context, code: str, message: str) -> None:
    async for executor in context(ALTER + f"ops.RunPython({code}),"):
        before = await _rows(executor)

        with pytest.raises(IntegrityError, match=message):
            await _latest(executor)

        assert await _rows(executor) == before
        assert await _foreign_keys(executor) == 1


@pytest.mark.parametrize("mismatch", [False, True])
@pytest.mark.asyncio
async def test_rebuild_accepts_existing_violations(context, mismatch: bool) -> None:
    rename = 'ops.RunSQL("ALTER TABLE cascading RENAME TO renamed"),'
    async for executor in context(ALTER + rename):
        for statement in (
            "PRAGMA foreign_keys=OFF",
            "INSERT INTO a (id, name, parent_id) VALUES (3, 'z', 99)",
            "INSERT INTO cascading (id, a_id) VALUES (2, 99)",
            "PRAGMA foreign_keys=ON",
            # A reference to a column which is not unique makes the whole check fail
            *(["CREATE TABLE odd (x INT REFERENCES tag (odd))"] if mismatch else []),
        ):
            await executor.connection.execute_query(statement)

        await _latest(executor)

        rows = await executor.connection.execute_query_dict("SELECT id FROM renamed ORDER BY id")
        assert [row["id"] for row in rows] == [1, 2]


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
@pytest.mark.asyncio
async def test_rebuild_restores_foreign_keys_on_failure(context, error) -> None:
    async for executor in context():
        before = await _rows(executor)
        client = executor.connection

        with pytest.raises(error):
            async with client._in_table_rebuild_transaction() as transaction:
                await transaction.execute_query("DELETE FROM a")
                raise error()

        assert await _rows(executor) == before
        assert await _foreign_keys(executor) == 1


@pytest.mark.asyncio
async def test_rebuild_restores_foreign_keys_on_cancellation(context) -> None:
    async for executor in context():
        before = await _rows(executor)
        # Cancel at every point of the migration
        for steps in range(200):
            task = asyncio.ensure_future(_latest(executor))
            for _ in range(steps):
                if task.done():
                    break
                await asyncio.sleep(0.0005)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            assert await _foreign_keys(executor) == 1
            assert await _rows(executor) == before
            if not task.cancelled():
                break


@pytest.mark.asyncio
async def test_rebuild_refuses_to_cascade_inside_a_transaction(context) -> None:
    async for executor in context():
        before = await _rows(executor)

        with pytest.raises(OperationalError, match="Cannot rebuild table 'a'"):
            async with in_transaction("default") as transaction:
                inside = MigrationExecutor(transaction, executor.loader.apps_config)
                await inside.migrate([MigrationTarget(APP, "__latest__")])

        assert await _rows(executor) == before


@pytest.mark.asyncio
async def test_rebuild_inside_a_transaction_without_referencing_rows(context) -> None:
    async for executor in context():
        for table in ("a_tag", "cascading", "nulling", "restricting"):
            await executor.connection.execute_query(f"DELETE FROM {table}")  # nosec B608
        await executor.connection.execute_query("UPDATE a SET parent_id = NULL")
        before = await _rows(executor)

        async with in_transaction("default") as transaction:
            inside = MigrationExecutor(transaction, executor.loader.apps_config)
            await inside.migrate([MigrationTarget(APP, "__latest__")])

        assert await _rows(executor) == before


@pytest.mark.asyncio
async def test_rebuild_takes_the_write_lock_first(context, file_path: str) -> None:
    if file_path == ":memory:":
        pytest.skip("Needs a second connection")
    async for executor in context():
        other = sqlite3.connect(file_path, isolation_level=None, timeout=0)
        try:
            async with executor.connection._in_table_rebuild_transaction() as transaction:
                # Otherwise this write makes the next one fail with "database is locked"
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    other.execute("INSERT INTO tag (id) VALUES (2)")
                await transaction.execute_query("INSERT INTO tag (id) VALUES (3)")
        finally:
            other.close()


@pytest.mark.parametrize("backward", [False, True])
@pytest.mark.asyncio
async def test_rebuild_collected_sql_keeps_rows(context, file_path: str, backward: bool) -> None:
    if file_path == ":memory:":
        pytest.skip("The SQL is run through a second connection")
    async for executor in context():
        if backward:
            await _latest(executor)
        before = await _rows(executor)

        sql = await executor.collect_sql(APP, "0002_change", backward=backward)
        script = "".join(f"{line}\n" if line.startswith("--") else f"{line};\n" for line in sql)
        connection = sqlite3.connect(file_path, isolation_level=None)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.executescript(script)
        finally:
            connection.close()

        assert await _rows(executor) == before
