import sqlite3

import pytest

from tortoise.context import TortoiseContext
from tortoise.exceptions import OperationalError

INSERT = "INSERT INTO item (name) VALUES (?)"


async def _bulk_insert(conn) -> None:
    await conn.execute_many(INSERT, [["a"], ["b"]])


async def _insert_in_transaction(conn) -> None:
    async with conn._in_transaction() as tx_conn:
        await tx_conn.execute_insert(INSERT, ["a"])


@pytest.mark.asyncio
@pytest.mark.parametrize("write", [_bulk_insert, _insert_in_transaction])
async def test_failed_commit_is_rolled_back(tmp_path, write):
    """A COMMIT that fails because of a reader must not leave the transaction open."""
    path = tmp_path / "test.sqlite"
    async with TortoiseContext() as ctx:
        await ctx.connections._init(
            {"models": f"sqlite://{path}?journal_mode=DELETE&busy_timeout=0"}, False
        )
        conn = ctx.connections.get("models")
        await conn.execute_script("CREATE TABLE item (name TEXT)")

        reader = sqlite3.connect(path, isolation_level=None)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM item").fetchall()
            with pytest.raises((OperationalError, sqlite3.OperationalError), match="locked"):
                await write(conn)
            reader.execute("COMMIT")

            assert await conn.execute_query_dict("SELECT name FROM item") == []
            await conn.execute_insert(INSERT, ["later"])
            await write(conn)
            # The other connection only sees rows that are really committed
            assert ("later",) in reader.execute("SELECT name FROM item").fetchall()
        finally:
            reader.close()
