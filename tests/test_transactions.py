import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from tests.testmodels import CharPkModel, Event, Team, Tournament
from tortoise import connections
from tortoise.backends.base.client import ConnectionWrapper, TransactionContextPooled
from tortoise.contrib.test import requireCapability
from tortoise.exceptions import OperationalError, TransactionManagementError
from tortoise.transactions import atomic, in_transaction


class SomeException(Exception):
    """
    A very specific exception so as to not accidentally catch another exception.
    """


@atomic()
async def atomic_decorated_func():
    tournament = Tournament(name="Test")
    await tournament.save()
    return tournament


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transactions(db_isolated):
    """Test basic transaction rollback on exception."""
    with pytest.raises(SomeException):
        async with in_transaction():
            tournament = Tournament(name="Test")
            await tournament.save()
            await Tournament.filter(id=tournament.id).update(name="Updated name")
            saved_event = await Tournament.filter(name="Updated name").first()
            assert saved_event is not None
            assert saved_event.id == tournament.id
            raise SomeException("Some error")

    saved_event = await Tournament.filter(name="Updated name").first()
    assert saved_event is None


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_get_or_create_transaction_using_db(db_isolated):
    """Test get_or_create with explicit connection rollback."""
    async with in_transaction() as connection:
        obj = await CharPkModel.get_or_create(id="FooMip", using_db=connection)
        assert obj is not None
        await connection.rollback()

    obj2 = await CharPkModel.filter(id="FooMip").first()
    assert obj2 is None


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_consequent_nested_transactions(db_isolated):
    """Test consequent nested transactions."""
    async with in_transaction():
        await Tournament.create(name="Test")
        async with in_transaction():
            await Tournament.create(name="Nested 1")
        await Tournament.create(name="Test 2")
        async with in_transaction():
            await Tournament.create(name="Nested 2")

    assert set(await Tournament.all().values_list("name", flat=True)) == {
        "Test",
        "Nested 1",
        "Test 2",
        "Nested 2",
    }


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_caught_exception_in_nested_transaction(db_isolated):
    """Test that caught exception in nested transaction only rolls back inner."""
    async with in_transaction():
        tournament = await Tournament.create(name="Test")
        await Tournament.filter(id=tournament.id).update(name="Updated name")
        saved_event = await Tournament.filter(name="Updated name").first()
        assert saved_event is not None
        assert saved_event.id == tournament.id
        with pytest.raises(SomeException):
            async with in_transaction():
                tournament = await Tournament.create(name="Nested")
                saved_tournament = await Tournament.filter(name="Nested").first()
                assert saved_tournament is not None
                assert tournament.id == saved_tournament.id
                raise SomeException("Some error")

    saved_event = await Tournament.filter(name="Updated name").first()
    assert saved_event is not None
    not_saved_event = await Tournament.filter(name="Nested").first()
    assert not_saved_event is None


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_nested_tx_do_not_commit(db_isolated):
    """Test that nested transactions don't commit if outer fails."""
    with pytest.raises(SomeException):
        async with in_transaction():
            tournament = await Tournament.create(name="Test")
            async with in_transaction():
                tournament.name = "Nested"
                await tournament.save()

            raise SomeException("Some error")

    assert await Tournament.filter(id=tournament.id).count() == 0


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_nested_rollback_does_not_enable_autocommit(db_isolated):
    """Test that nested rollback doesn't enable autocommit."""
    with pytest.raises(SomeException, match="Error 2"):
        async with in_transaction():
            await Tournament.create(name="Test1")
            with pytest.raises(SomeException, match="Error 1"):
                async with in_transaction():
                    await Tournament.create(name="Test2")
                    raise SomeException("Error 1")

            await Tournament.create(name="Test3")
            raise SomeException("Error 2")

    assert await Tournament.all().count() == 0


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_nested_savepoint_rollbacks(db_isolated):
    """Test nested savepoint rollbacks."""
    async with in_transaction():
        await Tournament.create(name="Outer Transaction 1")

        with pytest.raises(SomeException, match="Inner 1"):
            async with in_transaction():
                await Tournament.create(name="Inner 1")
                raise SomeException("Inner 1")

        await Tournament.create(name="Outer Transaction 2")

        with pytest.raises(SomeException, match="Inner 2"):
            async with in_transaction():
                await Tournament.create(name="Inner 2")
                raise SomeException("Inner 2")

        await Tournament.create(name="Outer Transaction 3")

    assert await Tournament.all().values_list("name", flat=True) == [
        "Outer Transaction 1",
        "Outer Transaction 2",
        "Outer Transaction 3",
    ]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_nested_savepoint_rollback_but_other_succeed(db_isolated):
    """Test nested savepoint rollback while other nested transactions succeed."""
    async with in_transaction():
        await Tournament.create(name="Outer Transaction 1")

        with pytest.raises(SomeException, match="Inner 1"):
            async with in_transaction():
                await Tournament.create(name="Inner 1")
                raise SomeException("Inner 1")

        await Tournament.create(name="Outer Transaction 2")

        async with in_transaction():
            await Tournament.create(name="Inner 2")

        await Tournament.create(name="Outer Transaction 3")

    assert await Tournament.all().values_list("name", flat=True) == [
        "Outer Transaction 1",
        "Outer Transaction 2",
        "Inner 2",
        "Outer Transaction 3",
    ]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_three_nested_transactions(db_isolated):
    """Test three levels of nested transactions."""
    async with in_transaction():
        tournament1 = await Tournament.create(name="Test")
        async with in_transaction():
            tournament2 = await Tournament.create(name="Nested")
            async with in_transaction():
                tournament3 = await Tournament.create(name="Nested2")

    assert (
        await Tournament.filter(id__in=[tournament1.id, tournament2.id, tournament3.id]).count()
        == 3
    )


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transaction_decorator(db_isolated):
    """Test @atomic decorator with successful transaction."""

    @atomic()
    async def bound_to_succeed():
        tournament = Tournament(name="Test")
        await tournament.save()
        await Tournament.filter(id=tournament.id).update(name="Updated name")
        saved_event = await Tournament.filter(name="Updated name").first()
        assert saved_event is not None
        assert saved_event.id == tournament.id
        return tournament

    tournament = await bound_to_succeed()
    saved_event = await Tournament.filter(name="Updated name").first()
    assert saved_event is not None
    assert saved_event.id == tournament.id


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transaction_decorator_defined_before_init(db_isolated):
    """Test @atomic decorator defined before Tortoise init."""
    tournament = await atomic_decorated_func()
    saved_event = await Tournament.filter(name="Test").first()
    assert saved_event is not None
    assert saved_event.id == tournament.id


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transaction_decorator_fail(db_isolated):
    """Test @atomic decorator with failing transaction."""
    tournament = await Tournament.create(name="Test")

    @atomic()
    async def bound_to_fall():
        saved_event = await Tournament.filter(name="Test").first()
        assert saved_event is not None
        assert saved_event.id == tournament.id
        await Tournament.filter(id=tournament.id).update(name="Updated name")
        saved_event = await Tournament.filter(name="Updated name").first()
        assert saved_event is not None
        assert saved_event.id == tournament.id
        raise OperationalError()

    with pytest.raises(OperationalError):
        await bound_to_fall()
    saved_event = await Tournament.filter(name="Test").first()
    assert saved_event is not None
    assert saved_event.id == tournament.id
    saved_event = await Tournament.filter(name="Updated name").first()
    assert saved_event is None


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transaction_with_m2m_relations(db_isolated):
    """Test transaction with M2M relations."""
    async with in_transaction():
        tournament = await Tournament.create(name="Test")
        event = await Event.create(name="Test event", tournament=tournament)
        team = await Team.create(name="Test team")
        await event.participants.add(team)


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transaction_exception_1(db_isolated):
    """Test double rollback raises TransactionManagementError."""
    with pytest.raises(TransactionManagementError):
        async with in_transaction() as connection:
            await connection.rollback()
            await connection.rollback()


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_transaction_exception_2(db_isolated):
    """Test double commit raises TransactionManagementError."""
    with pytest.raises(TransactionManagementError):
        async with in_transaction() as connection:
            await connection.commit()
            await connection.commit()


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_insert_await_across_transaction_fail(db_isolated):
    """Test insert await across transaction that fails."""
    tournament = Tournament(name="Test")
    query = tournament.save()  # pylint: disable=E1111

    try:
        async with in_transaction():
            await query
            raise KeyError("moo")
    except KeyError:
        pass

    assert await Tournament.all() == []


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_insert_await_across_transaction_success(db_isolated):
    """Test insert await across transaction that succeeds."""
    tournament = Tournament(name="Test")
    query = tournament.save()  # pylint: disable=E1111

    async with in_transaction():
        await query

    assert await Tournament.all() == [tournament]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_update_await_across_transaction_fail(db_isolated):
    """Test update await across transaction that fails."""
    obj = await Tournament.create(name="Test1")

    query = Tournament.filter(id=obj.id).update(name="Test2")
    try:
        async with in_transaction():
            await query
            raise KeyError("moo")
    except KeyError:
        pass

    assert await Tournament.all().values("id", "name") == [{"id": obj.id, "name": "Test1"}]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_update_await_across_transaction_success(db_isolated):
    """Test update await across transaction that succeeds."""
    obj = await Tournament.create(name="Test1")

    query = Tournament.filter(id=obj.id).update(name="Test2")
    async with in_transaction():
        await query

    assert await Tournament.all().values("id", "name") == [{"id": obj.id, "name": "Test2"}]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_delete_await_across_transaction_fail(db_isolated):
    """Test delete await across transaction that fails."""
    obj = await Tournament.create(name="Test1")

    query = Tournament.filter(id=obj.id).delete()
    try:
        async with in_transaction():
            await query
            raise KeyError("moo")
    except KeyError:
        pass

    assert await Tournament.all().values("id", "name") == [{"id": obj.id, "name": "Test1"}]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_delete_await_across_transaction_success(db_isolated):
    """Test delete await across transaction that succeeds."""
    obj = await Tournament.create(name="Test1")

    query = Tournament.filter(id=obj.id).delete()
    async with in_transaction():
        await query

    assert await Tournament.all() == []


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_select_await_across_transaction_fail(db_isolated):
    """Test select await across transaction that fails."""
    try:
        async with in_transaction():
            query = Tournament.all().values("name")
            await Tournament.create(name="Test1")
            result = await query
            raise KeyError("moo")
    except KeyError:
        pass

    assert result == [{"name": "Test1"}]
    assert await Tournament.all() == []


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_select_await_across_transaction_success(db_isolated):
    """Test select await across transaction that succeeds."""
    async with in_transaction():
        query = Tournament.all().values("id", "name")
        obj = await Tournament.create(name="Test1")
        result = await query

    assert result == [{"id": obj.id, "name": "Test1"}]
    assert await Tournament.all().values("id", "name") == [{"id": obj.id, "name": "Test1"}]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_rollback_raising_exception(db_isolated):
    """Tests that if a rollback raises an exception, the connection context is restored."""
    conn = connections.get("models")
    with pytest.raises(ValueError, match="rollback"):
        async with conn._in_transaction() as tx_conn:
            tx_conn.rollback = Mock(side_effect=ValueError("rollback"))
            raise ValueError("initial exception")

    assert connections.get("models") == conn


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_commit_raising_exception(db_isolated):
    """Tests that if a commit raises an exception, the connection context is restored."""
    conn = connections.get("models")
    with pytest.raises(ValueError, match="commit"):
        async with conn._in_transaction() as tx_conn:
            tx_conn.commit = Mock(side_effect=ValueError("commit"))

    assert connections.get("models") == conn


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_mode", ["asyncio", "anyio", "error"])
async def test_pooled_transaction_releases_connection_when_begin_interrupted(
    db_isolated, cancel_mode
):
    """Ensure TransactionContextPooled releases the connection and resets context on begin failure/cancel."""
    original_conn = connections.get("models")

    class SingleConnPool:
        def __init__(self) -> None:
            self.idle = [object()]
            self.released = 0

        async def acquire(self):
            assert self.idle, "pool exhausted (connection leaked)"
            return self.idle.pop()

        async def release(self, conn) -> None:
            await asyncio.sleep(0)
            self.released += 1
            self.idle.append(conn)

    pool = SingleConnPool()
    parent = Mock()
    parent._pool = pool

    def make_tx_client(begin_impl):
        tx_client = Mock()
        tx_client.connection_name = "models"
        tx_client._parent = parent
        tx_client._connection = None
        tx_client._finalized = False
        tx_client.begin = begin_impl
        tx_client.commit = AsyncMock()
        tx_client.rollback = AsyncMock()
        return tx_client

    begin_started = asyncio.Event()

    async def slow_begin():
        begin_started.set()
        await asyncio.sleep(10)

    async def failing_begin():
        raise OperationalError("begin failed")

    if cancel_mode == "asyncio":
        tx_client = make_tx_client(slow_begin)

        async def enter_tx():
            async with TransactionContextPooled(tx_client, asyncio.Lock()):
                pass

        task = asyncio.create_task(enter_tx())
        await begin_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    elif cancel_mode == "anyio":
        anyio = pytest.importorskip("anyio")
        tx_client = make_tx_client(slow_begin)
        with anyio.move_on_after(0.01) as scope:
            async with TransactionContextPooled(tx_client, asyncio.Lock()):
                pass
        assert scope.cancelled_caught
    else:
        tx_client = make_tx_client(failing_begin)
        with pytest.raises(OperationalError, match="begin failed"):
            async with TransactionContextPooled(tx_client, asyncio.Lock()):
                pass

    assert pool.released == 1
    assert len(pool.idle) == 1
    assert tx_client._connection is None
    assert connections.get("models") is original_conn

    # Subsequent transaction acquires and releases from the same 1-connection pool without hanging.
    follow_up_client = make_tx_client(AsyncMock())
    async with TransactionContextPooled(follow_up_client, asyncio.Lock()):
        assert connections.get("models") is follow_up_client
    assert pool.released == 2
    assert len(pool.idle) == 1
    assert connections.get("models") is original_conn


@pytest.mark.asyncio
async def test_pooled_transaction_resets_context_when_release_fails(db_isolated):
    """Context variable is still reset if releasing the pooled connection raises."""
    original_conn = connections.get("models")
    pool = Mock()
    pool.acquire = AsyncMock(return_value=object())
    pool.release = AsyncMock(side_effect=RuntimeError("release failed"))

    parent = Mock()
    parent._pool = pool

    tx_client = Mock()
    tx_client.connection_name = "models"
    tx_client._parent = parent
    tx_client._connection = None
    tx_client._finalized = False
    tx_client.begin = AsyncMock(side_effect=OperationalError("begin failed"))

    with pytest.raises(RuntimeError, match="release failed"):
        async with TransactionContextPooled(tx_client, asyncio.Lock()):
            pass

    assert connections.get("models") is original_conn


@requireCapability(dialect="sqlite")
@pytest.mark.asyncio
async def test_sqlite_transaction_releases_lock_when_begin_interrupted(db_isolated):
    """Ensure SQLite transaction context releases _trxlock and resets context if begin() fails."""
    conn = connections.get("models")
    ctx = conn._in_transaction()
    ctx.connection.begin = AsyncMock(side_effect=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        async with ctx:
            pass

    assert connections.get("models") is conn

    # A subsequent transaction must not deadlock on _trxlock.
    async def run_follow_up() -> None:
        async with conn._in_transaction():
            await Tournament.create(name="After Cancel")

    await asyncio.wait_for(run_follow_up(), timeout=2)

    assert await Tournament.filter(name="After Cancel").count() == 1


@pytest.mark.asyncio
async def test_connection_wrapper_releases_lock_when_ensure_connection_fails():
    """Ensure ConnectionWrapper releases its lock if ensure_connection() fails."""
    lock = asyncio.Lock()
    client = Mock()
    client._connection = None
    client.create_connection = AsyncMock(side_effect=RuntimeError("connect failed"))

    wrapper = ConnectionWrapper(lock, client)
    with pytest.raises(RuntimeError, match="connect failed"):
        async with wrapper:
            pass

    assert not lock.locked()
