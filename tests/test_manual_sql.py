import pytest

from tortoise import connections
from tortoise.contrib.test import requireCapability
from tortoise.transactions import in_transaction


@pytest.mark.asyncio
async def test_simple_insert(db_truncate):
    """Test simple INSERT via raw SQL."""
    conn = connections.get("models")
    await conn.execute_query("INSERT INTO author (name) VALUES ('Foo')")
    assert await conn.execute_query_dict("SELECT name FROM author") == [{"name": "Foo"}]


@pytest.mark.asyncio
async def test_in_transaction(db_truncate):
    """Test INSERT inside transaction context manager."""
    async with in_transaction() as conn:
        await conn.execute_query("INSERT INTO author (name) VALUES ('Foo')")

    conn = connections.get("models")
    assert await conn.execute_query_dict("SELECT name FROM author") == [{"name": "Foo"}]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_in_transaction_exception(db_truncate):
    """Test that transaction rolls back on exception."""
    try:
        async with in_transaction() as conn:
            await conn.execute_query("INSERT INTO author (name) VALUES ('Foo')")
            raise ValueError("oops")
    except ValueError:
        pass

    conn = connections.get("models")
    assert await conn.execute_query_dict("SELECT name FROM author") == []


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_in_transaction_rollback(db_truncate):
    """Test explicit rollback inside transaction."""
    async with in_transaction() as conn:
        await conn.execute_query("INSERT INTO author (name) VALUES ('Foo')")
        await conn.rollback()

    conn = connections.get("models")
    assert await conn.execute_query_dict("SELECT name FROM author") == []


@pytest.mark.asyncio
async def test_in_transaction_commit(db_truncate):
    """Test explicit commit inside transaction persists data even on exception."""
    try:
        async with in_transaction() as conn:
            await conn.execute_query("INSERT INTO author (name) VALUES ('Foo')")
            await conn.commit()
            raise ValueError("oops")
    except ValueError:
        pass

    conn = connections.get("models")
    assert await conn.execute_query_dict("SELECT name FROM author") == [{"name": "Foo"}]


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_with_clause_row_count(db_truncate):
    """Test that statements starting with WITH return the number of affected rows."""
    conn = connections.get("models")
    names = "WITH names AS (SELECT unnest(ARRAY['Foo', 'Bar', 'Baz']) AS name) "

    count, rows = await conn.execute_query(
        f"{names} INSERT INTO author (name) SELECT name FROM names"
    )
    assert (count, list(rows)) == (3, [])

    count, rows = await conn.execute_query(
        "WITH a AS (SELECT id FROM author WHERE name <> 'Foo') "
        "UPDATE author SET name = 'Qux' WHERE id IN (SELECT id FROM a)"
    )
    assert (count, list(rows)) == (2, [])

    count, rows = await conn.execute_query(
        "WITH a AS (SELECT id FROM author WHERE name = 'Foo') "
        "DELETE FROM author WHERE id IN (SELECT id FROM a) RETURNING name"
    )
    assert (count, [dict(row) for row in rows]) == (1, [{"name": "Foo"}])

    count, rows = await conn.execute_query(f"{names} SELECT name FROM names")
    assert (count, len(rows)) == (3, 3)


@requireCapability(dialect="postgres")
@pytest.mark.asyncio
async def test_with_clause_row_count_with_values(db_truncate):
    """Test the row count of WITH statements that have parameters, in a transaction."""
    async with in_transaction() as conn:
        await conn.execute_query("INSERT INTO author (name) VALUES ('Foo'), ('Bar')")
        placeholder = "%s" if "psycopg" in type(conn).__module__ else "$1"
        count, _ = await conn.execute_query(
            f"WITH a AS (SELECT id FROM author WHERE name = {placeholder}) "
            "UPDATE author SET name = 'Baz' WHERE id IN (SELECT id FROM a)",
            ["Foo"],
        )
    assert count == 1
