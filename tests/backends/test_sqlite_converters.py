import sqlite3
from datetime import datetime, time, timezone

from tortoise.backends.sqlite import (
    schema_generator as sqlite_schema_generator,
)
from tortoise.backends.sqlite.converters import (
    SQLITE_ENCODERS,
    format_datetime,
    format_time,
    quote_datetime,
    quote_time,
)
from tortoise.backends.sqlite.schema_generator import (
    SqliteSchemaGenerator,
)


def test_format_datetime_naive():
    assert format_datetime(datetime(2026, 12, 9, 0, 0, 0)) == "2026-12-09 00:00:00.000000"


def test_format_datetime_with_microseconds():
    assert (
        format_datetime(datetime(2026, 12, 9, 13, 45, 56, 123456)) == "2026-12-09 13:45:56.123456"
    )


def test_format_datetime_aware():
    value = datetime(2026, 12, 9, 0, 0, 0, tzinfo=timezone.utc)
    assert format_datetime(value) == "2026-12-09 00:00:00.000000+00:00"


def test_format_time():
    assert format_time(time(12, 34, 56)) == "12:34:56.000000"
    assert format_time(time(12, 34, 56, 789012)) == "12:34:56.789012"
    assert format_time(time(1, 2)) == "01:02:00.000000"


def test_sqlite_encoders_mapping():
    assert SQLITE_ENCODERS[datetime] is quote_datetime
    assert SQLITE_ENCODERS[time] is quote_time


def test_schema_generator_uses_shared_encoders():
    # schema_generator merges SQLITE_ENCODERS on top of tortoise.converters.encoders
    assert sqlite_schema_generator.encoders[datetime] is quote_datetime
    assert sqlite_schema_generator.encoders[time] is quote_time


def test_sqlite3_adapters_registered():
    # importing executor registers the sqlite3 adapters at import time
    import tortoise.backends.sqlite.executor  # noqa: F401

    now = datetime(2026, 12, 9, 0, 0, 0)
    t = time(12, 34, 56)

    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE t (d TEXT, tm TEXT)")
        conn.execute("INSERT INTO t (d, tm) VALUES (?, ?)", (now, t))
        row = conn.execute("SELECT d, tm FROM t").fetchone()
    finally:
        conn.close()

    assert row == ("2026-12-09 00:00:00.000000", "12:34:56.000000")


def test_sqlite_encoders_return_quoted_literals():
    assert SQLITE_ENCODERS[datetime](datetime(2026, 12, 9)) == "'2026-12-09 00:00:00.000000'"
    assert SQLITE_ENCODERS[time](time(12, 34, 56)) == "'12:34:56.000000'"


def test_escape_default_value_quoted():
    gen = SqliteSchemaGenerator.__new__(SqliteSchemaGenerator)
    assert gen._escape_default_value(datetime(2026, 12, 9)) == "'2026-12-09 00:00:00.000000'"
    assert gen._escape_default_value(time(12, 34, 56)) == "'12:34:56.000000'"
