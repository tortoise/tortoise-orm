from __future__ import annotations

import asyncio
import os
import sqlite3
from collections import Counter
from collections.abc import Callable, Coroutine, Sequence
from functools import wraps
from itertools import count
from typing import TYPE_CHECKING, Any, TypeVar, cast

import aiosqlite
from pypika_tortoise import SQLLiteQuery

from tortoise.backends.base.client import (
    BaseDBAsyncClient,
    Capabilities,
    ConnectionWrapper,
    NestedTransactionContext,
    TransactionalDBClient,
    TransactionContext,
    shield_call,
)
from tortoise.backends.sqlite.executor import SqliteExecutor
from tortoise.backends.sqlite.schema_generator import SqliteSchemaGenerator
from tortoise.connection import get_connections
from tortoise.contrib.sqlite.regex import (
    install_regexp_functions as install_regexp_functions_to_db,
)
from tortoise.exceptions import (
    IntegrityError,
    OperationalError,
    TransactionManagementError,
)

if TYPE_CHECKING:
    from types import TracebackType

T = TypeVar("T")
FuncType = Callable[..., Coroutine[None, None, T]]


def translate_exceptions(func: FuncType) -> FuncType:
    @wraps(func)
    async def translate_exceptions_(self, query, *args) -> T:
        try:
            return await func(self, query, *args)
        except sqlite3.OperationalError as exc:
            raise OperationalError(exc) from exc
        except sqlite3.IntegrityError as exc:
            raise IntegrityError(exc) from exc

    return translate_exceptions_


class SqliteClient(BaseDBAsyncClient):
    executor_class = SqliteExecutor
    query_class = SQLLiteQuery
    schema_generator = SqliteSchemaGenerator
    capabilities = Capabilities(
        "sqlite",
        daemon=False,
        requires_limit=True,
        inline_comment=True,
        support_for_update=False,
        support_update_limit_order_by=False,
        can_rollback_ddl=True,
        support_returning=True,
    )

    def __init__(self, file_path: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.filename = file_path

        self.pragmas = kwargs.copy()
        self.pragmas.pop("connection_name", None)
        self.pragmas.pop("fetch_inserted", None)
        self.pragmas.setdefault("journal_mode", "WAL")
        self.pragmas.setdefault("journal_size_limit", 16384)
        self.pragmas.setdefault("foreign_keys", "ON")

        self._connection: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def create_connection(self, with_db: bool) -> None:
        if not self._connection:  # pragma: no branch
            self._connection = await aiosqlite.connect(self.filename, isolation_level=None)
            self._connection._conn.row_factory = sqlite3.Row
            for pragma, val in self.pragmas.items():
                cursor = await self._connection.execute(f"PRAGMA {pragma}={val}")
                await cursor.close()
            await self._post_connect()
            self.log.debug(
                "Created connection %s with params: filename=%s %s",
                self._connection,
                self.filename,
                " ".join(f"{k}={v}" for k, v in self.pragmas.items()),
            )

    async def close(self) -> None:
        if self._connection:
            await self._connection.close()
            self.log.debug(
                "Closed connection %s with params: filename=%s %s",
                self._connection,
                self.filename,
                " ".join(f"{k}={v}" for k, v in self.pragmas.items()),
            )

            self._connection = None

    async def db_create(self) -> None:
        # DB's are automatically created once accessed
        pass

    async def db_delete(self) -> None:
        await self.close()
        try:
            os.remove(self.filename)
        except FileNotFoundError:  # pragma: nocoverage
            pass
        except OSError as e:
            if e.errno != 22:  # fix: "sqlite://:memory:" in Windows
                raise e

    def acquire_connection(self) -> ConnectionWrapper:
        return ConnectionWrapper(self._lock, self)

    def _in_transaction(self) -> TransactionContext:
        return SqliteTransactionContext(SqliteTransactionWrapper(self), self._lock)

    def _in_table_rebuild_transaction(self) -> TransactionContext:
        return SqliteTableRebuildContext(SqliteTransactionWrapper(self), self._lock)

    @translate_exceptions
    async def execute_insert(self, query: str, values: list) -> int:
        async with self.acquire_connection() as connection:
            self.log.debug("%s: %s", query, values)
            return (await connection.execute_insert(query, values))[0]

    @translate_exceptions
    async def execute_many(self, query: str, values: list[list]) -> None:
        async with self.acquire_connection() as connection:
            self.log.debug("%s: %s", query, values)
            # This code is only ever called in AUTOCOMMIT mode
            await connection.execute("BEGIN")
            try:
                await connection.executemany(query, values)
                await connection.commit()
            except BaseException:
                await shield_call(connection.rollback)
                raise

    @translate_exceptions
    async def execute_query(
        self, query: str, values: list | None = None
    ) -> tuple[int, Sequence[dict]]:
        query = query.replace("\x00", "'||CHAR(0)||'")
        async with self.acquire_connection() as connection:
            self.log.debug("%s: %s", query, values)
            start = connection.total_changes
            rows = await connection.execute_fetchall(query, values)
            return (connection.total_changes - start) or len(rows), rows

    @translate_exceptions
    async def execute_query_dict(self, query: str, values: list | None = None) -> list[dict]:
        query = query.replace("\x00", "'||CHAR(0)||'")
        async with self.acquire_connection() as connection:
            self.log.debug("%s: %s", query, values)
            return list(map(dict, await connection.execute_fetchall(query, values)))

    @translate_exceptions
    async def execute_script(self, query: str) -> None:
        async with self.acquire_connection() as connection:
            self.log.debug(query)
            await connection.executescript(query)


class SqliteTransactionContext(TransactionContext):
    """A SQLite-specific transaction context.

    SQLite uses a single connection, meaning that transactions need to
    acquire an exclusive lock on the connection to prevent other operations
    from interfering with the transaction. This is done by acquiring a lock
    on the connection object itself.
    """

    __slots__ = ("connection", "connection_name", "token", "_trxlock")

    def __init__(self, connection: Any, trxlock: asyncio.Lock) -> None:
        self.connection = connection
        self.connection_name = connection.connection_name
        self._trxlock = trxlock

    async def ensure_connection(self) -> None:
        if not self.connection._connection:
            await self.connection._parent.create_connection(with_db=True)
            self.connection._connection = self.connection._parent._connection

    async def __aenter__(self) -> TransactionalDBClient:
        await self._trxlock.acquire()
        await self.ensure_connection()
        self.token = get_connections().set(self.connection_name, self.connection)
        await self.connection.begin()
        return self.connection

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        try:
            if not self.connection._finalized:
                if exc_type:
                    # Can't rollback a transaction that already failed.
                    if exc_type is not TransactionManagementError:
                        await shield_call(self.connection.rollback)
                else:
                    try:
                        await self.connection.commit()
                    except BaseException:
                        # SQLite can keep the transaction open when COMMIT fails.
                        await shield_call(self.connection.rollback)
                        raise
        finally:
            get_connections().reset(self.token)
            self._trxlock.release()


class SqliteTableRebuildContext(SqliteTransactionContext):
    """A transaction in which tables can be dropped and recreated without losing rows.

    With ``foreign_keys`` on, ``DROP TABLE`` deletes the rows first, which runs the
    ``ON DELETE`` actions of the tables referencing it. SQLite ignores the pragma inside
    a transaction, so it is switched off before ``BEGIN`` and restored afterwards, both
    while holding the connection lock. The transaction is rolled back if it adds foreign
    key violations. See https://sqlite.org/lang_altertable.html#otheralter
    """

    __slots__ = ("_foreign_keys", "_violations")

    async def __aenter__(self) -> TransactionalDBClient:
        await self._trxlock.acquire()
        self._foreign_keys = False
        try:
            await self.ensure_connection()
            rows = await self._fetch("PRAGMA foreign_keys")
            self._foreign_keys = bool(rows[0][0])
            if self._foreign_keys:
                await self._fetch("PRAGMA foreign_keys=OFF")
            # Take the write lock now. The check below reads first, and SQLite does not wait
            # to upgrade a read transaction if another connection wrote in the meantime
            await self._fetch("BEGIN IMMEDIATE")
            if self._foreign_keys:
                self._violations = await self._foreign_key_violations()
        except BaseException:
            try:
                await self._restore()
            finally:
                self._trxlock.release()
            raise
        self.token = get_connections().set(self.connection_name, self.connection)
        return self.connection

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if not exc_type and not self.connection._finalized:
                if self._foreign_keys:
                    await self._check_new_violations()
                await self.connection.commit()
        finally:
            try:
                await self._restore()
            finally:
                get_connections().reset(self.token)
                self._trxlock.release()

    async def _fetch(self, query: str) -> list:
        _, rows = await self.connection.execute_query(query)
        return list(rows)

    async def _restore(self) -> None:
        """Roll back anything still open, then turn ``foreign_keys`` back on."""
        if not self.connection._connection:
            return
        db = self.connection._connection
        foreign_keys = self._foreign_keys

        def restore() -> None:
            db._conn.rollback()
            if foreign_keys:
                db._conn.execute("PRAGMA foreign_keys=ON").close()

        # A single call, so that a cancellation cannot separate the two statements
        await db._execute(restore)

    async def _foreign_key_violations(self) -> Counter[tuple[str, str]]:
        """Count the broken foreign keys per (table, referenced table).

        Rows are not identified by rowid, which changes when a table is rebuilt.
        """
        try:
            rows = await self._fetch("PRAGMA foreign_key_check")
        except OperationalError:
            # "foreign key mismatch" aborts the whole check, so go table by table
            violations: Counter[tuple[str, str]] = Counter()
            for (table,) in await self._fetch("SELECT name FROM sqlite_master WHERE type='table'"):
                quoted = table.replace('"', '""')
                try:
                    rows = await self._fetch(f'PRAGMA foreign_key_check("{quoted}")')
                except OperationalError:
                    violations[table, "(foreign key mismatch)"] += 1
                else:
                    violations.update((row[0], row[2]) for row in rows)
            return violations
        return Counter((row[0], row[2]) for row in rows)

    async def _check_new_violations(self) -> None:
        violations = await self._foreign_key_violations()
        new = violations - self._violations
        if not new:
            return
        query = "SELECT name FROM sqlite_master WHERE type='table'"
        tables = {row[0] for row in await self._fetch(query)}
        # Violations which were already there move to another pair on a table rename
        renamed = sum(
            count
            for (table, parent), count in (self._violations - violations).items()
            if table not in tables or parent not in tables
        )
        if sum(new.values()) > renamed:
            details = ", ".join(
                f"{count} in {table!r} referencing {parent!r}"
                for (table, parent), count in sorted(new.items())
            )
            raise IntegrityError(f"Rolled back, the changes would break foreign keys: {details}")


class SqliteTransactionWrapper(SqliteClient, TransactionalDBClient):
    def __init__(self, connection: SqliteClient) -> None:
        self.capabilities = connection.capabilities
        self.connection_name = connection.connection_name
        self._connection: aiosqlite.Connection = cast(aiosqlite.Connection, connection._connection)
        self._lock = asyncio.Lock()
        self._savepoint: str | None = None
        self.log = connection.log
        self._finalized = False
        self.fetch_inserted = connection.fetch_inserted
        self._parent = connection

    def _in_transaction(self) -> TransactionContext:
        return NestedTransactionContext(SqliteTransactionWrapper(self))

    @translate_exceptions
    async def execute_many(self, query: str, values: list[list]) -> None:
        async with self.acquire_connection() as connection:
            self.log.debug("%s: %s", query, values)
            # Already within transaction, so ideal for performance
            await connection.executemany(query, values)

    async def begin(self) -> None:
        try:
            await self._connection.commit()
            await self._connection.execute("BEGIN")
        except sqlite3.OperationalError as exc:  # pragma: nocoverage
            raise TransactionManagementError(exc) from exc

    async def rollback(self) -> None:
        if self._finalized:
            raise TransactionManagementError("Transaction already finalised")
        await self._connection.rollback()
        self._finalized = True

    async def commit(self) -> None:
        if self._finalized:
            raise TransactionManagementError("Transaction already finalised")
        await self._connection.commit()
        self._finalized = True

    async def savepoint(self) -> None:
        self._savepoint = _gen_savepoint_name()
        await self._connection.execute(f"SAVEPOINT {self._savepoint}")

    async def savepoint_rollback(self) -> None:
        if self._finalized:
            raise TransactionManagementError("Transaction already finalised")
        if self._savepoint is None:
            raise TransactionManagementError("No savepoint to rollback to")
        await self._connection.execute(f"ROLLBACK TO {self._savepoint}")
        self._savepoint = None

    async def release_savepoint(self) -> None:
        if self._finalized:
            raise TransactionManagementError("Transaction already finalised")
        if self._savepoint is None:
            raise TransactionManagementError("No savepoint to rollback to")
        await self._connection.execute(f"RELEASE {self._savepoint}")


# Shared across calls so savepoint names stay unique.
_savepoint_counter = count()


def _gen_savepoint_name() -> str:
    return f"tortoise_savepoint_{next(_savepoint_counter)}"


class SqliteClientWithRegexpSupport(SqliteClient):
    capabilities = Capabilities(
        "sqlite",
        daemon=False,
        requires_limit=True,
        inline_comment=True,
        support_for_update=False,
        support_update_limit_order_by=False,
        support_for_posix_regex_queries=True,
        can_rollback_ddl=True,
        support_returning=True,
    )

    async def create_connection(self, with_db: bool) -> None:
        await super().create_connection(with_db)
        if self._connection:
            await install_regexp_functions_to_db(self._connection)
