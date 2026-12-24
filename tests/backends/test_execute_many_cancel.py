import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import anyio
import pytest

from tortoise.backends.base.client import _asyncio_shield_call
from tortoise.backends.sqlite.client import SqliteClient


class _AsyncContextManager:
    def __init__(self, value):
        self._value = value

    async def __aenter__(self):
        return self._value

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_asyncio_shield_call_waits_for_cleanup_after_cancellation():
    cleanup_started = asyncio.Event()
    finish_cleanup = asyncio.Event()
    cleanup_completed = False

    async def cleanup():
        nonlocal cleanup_completed
        cleanup_started.set()
        await finish_cleanup.wait()
        cleanup_completed = True

    task = asyncio.create_task(_asyncio_shield_call(cleanup))
    await cleanup_started.wait()
    task.cancel()
    await asyncio.sleep(0)

    assert not task.done()
    finish_cleanup.set()
    await task
    assert cleanup_completed is True


@pytest.mark.asyncio
async def test_sqlite_execute_many_rolls_back_on_cancelled_error():
    client = SqliteClient(":memory:", connection_name="default")
    await client.create_connection(with_db=True)
    try:
        await client.execute_script("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        orig_executemany = client._connection.executemany

        async def cancelling_executemany(sql, parameters):
            await client._connection.execute(sql, parameters[0])
            raise asyncio.CancelledError("simulated cancellation")

        client._connection.executemany = cancelling_executemany
        with pytest.raises(asyncio.CancelledError):
            await client.execute_many(
                "INSERT INTO items (id, name) VALUES (?, ?)",
                [[1, "a"], [2, "b"]],
            )

        assert client._connection._conn.in_transaction is False
        assert await client.execute_query_dict("SELECT id, name FROM items") == []

        client._connection.executemany = orig_executemany
        await client.execute_many(
            "INSERT INTO items (id, name) VALUES (?, ?)",
            [[3, "c"]],
        )
        assert await client.execute_query_dict("SELECT id, name FROM items") == [
            {"id": 3, "name": "c"}
        ]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_sqlite_execute_many_shields_rollback_in_cancelled_anyio_scope():
    client = SqliteClient(":memory:", connection_name="default")
    await client.create_connection(with_db=True)
    try:
        await client.execute_script("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        orig_rollback = client._connection.rollback
        rollback_completed = False

        async def yielding_rollback():
            nonlocal rollback_completed
            await anyio.lowlevel.checkpoint()
            await orig_rollback()
            rollback_completed = True

        client._connection.rollback = yielding_rollback

        with anyio.CancelScope() as scope:

            async def cancelling_executemany(sql, parameters):
                await client._connection.execute(sql, parameters[0])
                scope.cancel()
                await anyio.lowlevel.checkpoint()

            client._connection.executemany = cancelling_executemany
            await client.execute_many(
                "INSERT INTO items (id, name) VALUES (?, ?)",
                [[1, "a"], [2, "b"]],
            )

        assert scope.cancelled_caught is True
        assert rollback_completed is True
        assert client._connection._conn.in_transaction is False
        assert await client.execute_query_dict("SELECT id, name FROM items") == []
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_asyncpg_execute_many_rolls_back_on_cancelled_error():
    asyncpg_client_mod = pytest.importorskip("tortoise.backends.asyncpg.client")

    transaction = MagicMock()
    transaction.start = AsyncMock()
    transaction.rollback = AsyncMock()
    transaction.commit = AsyncMock()

    connection = MagicMock()
    connection.transaction.return_value = transaction
    connection.executemany = AsyncMock(side_effect=asyncio.CancelledError("cancelled"))

    client = object.__new__(asyncpg_client_mod.AsyncpgDBClient)
    client.log = MagicMock()
    client.acquire_connection = MagicMock(return_value=_AsyncContextManager(connection))

    with pytest.raises(asyncio.CancelledError):
        await client.execute_many("INSERT INTO t (a) VALUES ($1)", [[1]])

    transaction.start.assert_awaited_once()
    transaction.rollback.assert_awaited_once()
    transaction.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_mysql_execute_many_rolls_back_on_cancelled_error():
    mysql_client_mod = pytest.importorskip("tortoise.backends.mysql.client")

    cursor = MagicMock()
    cursor.executemany = AsyncMock(side_effect=asyncio.CancelledError("cancelled"))

    connection = MagicMock()
    connection.cursor.return_value = _AsyncContextManager(cursor)
    connection.begin = AsyncMock()
    connection.rollback = AsyncMock()
    connection.commit = AsyncMock()

    client = object.__new__(mysql_client_mod.MySQLClient)
    client.log = MagicMock()
    client.capabilities = MagicMock(supports_transactions=True)
    client.acquire_connection = MagicMock(return_value=_AsyncContextManager(connection))

    with pytest.raises(asyncio.CancelledError):
        await client.execute_many("INSERT INTO t (a) VALUES (%s)", [[1]])

    connection.begin.assert_awaited_once()
    connection.rollback.assert_awaited_once()
    connection.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_odbc_execute_many_rolls_back_on_cancelled_error():
    odbc_client_mod = pytest.importorskip("tortoise.backends.odbc.client")

    cursor = MagicMock()
    cursor.executemany = AsyncMock(side_effect=asyncio.CancelledError("cancelled"))
    cursor.rollback = AsyncMock()
    cursor.commit = AsyncMock()

    connection = MagicMock()
    connection.cursor.return_value = _AsyncContextManager(cursor)

    client = object.__new__(odbc_client_mod.ODBCClient)
    client.log = MagicMock()
    client.acquire_connection = MagicMock(return_value=_AsyncContextManager(connection))

    with (
        patch.object(odbc_client_mod, "translate_exceptions", lambda fn: fn),
        pytest.raises(asyncio.CancelledError),
    ):
        await client.execute_many("INSERT INTO t (a) VALUES (?)", [[1]])

    cursor.rollback.assert_awaited_once()
    cursor.commit.assert_not_awaited()
