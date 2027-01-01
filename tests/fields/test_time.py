import contextlib
import os
import time as stdlib_time
from asyncio import sleep
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfoNotFoundError

import pytest
from iso8601 import ParseError

from tests import testmodels
from tortoise import fields, timezone
from tortoise.contrib import test
from tortoise.contrib.test.condition import In, NotIn
from tortoise.exceptions import (
    ConfigurationError,
    IntegrityError,
    OperationalError,
    ValidationError,
)
from tortoise.expressions import F, Q
from tortoise.timezone import UTC, ZoneInfo, get_default_timezone, parse_timezone

# ============================================================================
# TestEmpty -> test_empty_*
# ============================================================================


@pytest.mark.asyncio
async def test_empty_datetime_fields(db):
    """Test that creating DatetimeFields without required field raises IntegrityError."""
    with pytest.raises(IntegrityError):
        await testmodels.DatetimeFields.create()


# ============================================================================
# TestDatetimeFields -> test_datetime_*
# ============================================================================


@pytest.fixture(autouse=True)
def reset_timezone_cache():
    """Reset timezone cache before and after each test."""
    timezone._reset_timezone_cache()
    yield
    timezone._reset_timezone_cache()


@pytest.fixture
def tz_env():
    """Fixture that restores USE_TZ and TIMEZONE env vars after test.

    Tests that mutate os.environ["USE_TZ"] or os.environ["TIMEZONE"]
    should use this fixture to guarantee cleanup even if the test fails.
    """
    old_use_tz = os.environ.get("USE_TZ")
    old_tz = os.environ.get("TIMEZONE")
    yield
    if old_use_tz is not None:
        os.environ["USE_TZ"] = old_use_tz
    else:
        os.environ.pop("USE_TZ", None)
    if old_tz is not None:
        os.environ["TIMEZONE"] = old_tz
    else:
        os.environ.pop("TIMEZONE", None)
    timezone._reset_timezone_cache()


@pytest.fixture
def enable_tz(tz_env) -> Callable[[str | None], str]:
    def _enable_tz(zone: str | None = None) -> str:
        os.environ["USE_TZ"] = "True"
        if zone is not None:
            os.environ["TIMEZONE"] = zone
        timezone._reset_timezone_cache()
        return zone or "UTC"

    return _enable_tz


def test_datetime_both_auto_bad():
    """Test that setting both auto_now and auto_now_add raises ConfigurationError."""
    with pytest.raises(
        ConfigurationError, match="You can choose only 'auto_now' or 'auto_now_add'"
    ):
        fields.DatetimeField(auto_now=True, auto_now_add=True)


@pytest.mark.asyncio
async def test_datetime_create(db):
    """Test creating datetime fields and auto_now/auto_now_add behavior."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    obj0 = await model.create(datetime=now)
    obj = await model.get(id=obj0.id)
    assert obj.datetime == now
    assert obj.datetime_null is None
    assert obj.datetime_auto - now < timedelta(seconds=1)
    assert obj.datetime_add - now < timedelta(seconds=1)
    datetime_auto = obj.datetime_auto
    await sleep(0.012)
    await obj.save()
    obj2 = await model.get(id=obj.id)
    assert obj2.datetime == now
    assert obj2.datetime_null is None
    assert obj2.datetime_auto == obj.datetime_auto
    assert obj2.datetime_auto != datetime_auto
    assert obj2.datetime_auto - now > timedelta(microseconds=10000)
    assert obj2.datetime_auto - now < timedelta(seconds=1)
    assert obj2.datetime_add == obj.datetime_add


@pytest.mark.asyncio
@pytest.mark.parametrize("field_name", ["datetime_auto", "datetime_add"])
async def test_datetime_auto_validates_generated_value(db, field_name):
    field = testmodels.DatetimeFields._meta.fields_map[field_name]
    validator = Mock()

    with patch.object(field, "validators", [validator]):
        obj = await testmodels.DatetimeFields.create(datetime=timezone.now())

    validator.assert_called_once_with(getattr(obj, field_name))


@pytest.mark.asyncio
async def test_datetime_update(db, enable_tz):
    """Test updating datetime fields via filter().update() with use_tz=True."""
    model = testmodels.DatetimeFields
    enable_tz()

    obj0 = await model.create(datetime=datetime(2019, 9, 1, 0, 0, 0, tzinfo=get_default_timezone()))
    await model.filter(id=obj0.id).update(
        datetime=datetime(2019, 9, 1, 6, 0, 8, tzinfo=get_default_timezone())
    )
    obj = await model.get(id=obj0.id)
    assert obj.datetime == datetime(2019, 9, 1, 6, 0, 8, tzinfo=get_default_timezone())
    assert obj.datetime_null is None


@pytest.mark.asyncio
async def test_datetime_filter(db):
    """Test filtering by datetime field."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    obj = await model.create(datetime=now)
    assert await model.filter(datetime=now).first() == obj
    assert await model.annotate(d=F("datetime")).filter(d=now).first() == obj


@pytest.mark.asyncio
async def test_datetime_cast(db):
    """Test datetime field accepts ISO format string."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    obj0 = await model.create(datetime=now.isoformat())
    obj = await model.get(id=obj0.id)
    assert obj.datetime == now


@pytest.mark.asyncio
async def test_datetime_values(db):
    """Test datetime field in values() query."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    obj0 = await model.create(datetime=now)
    values = await model.get(id=obj0.id).values("datetime")
    assert values["datetime"] == now


@pytest.mark.asyncio
async def test_datetime_values_list(db):
    """Test datetime field in values_list() query."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    obj0 = await model.create(datetime=now)
    values = await model.get(id=obj0.id).values_list("datetime", flat=True)
    assert values == now


@pytest.mark.asyncio
async def test_datetime_get_utcnow(db, enable_tz):
    """Test getting datetime using UTC now with use_tz=True."""
    model = testmodels.DatetimeFields
    enable_tz()

    now = datetime.now(dt_timezone.utc).replace(tzinfo=get_default_timezone())
    await model.create(datetime=now)
    obj = await model.get(datetime=now)
    assert obj.datetime == now


@pytest.mark.asyncio
async def test_datetime_get_now(db):
    """Test getting datetime using timezone.now()."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    await model.create(datetime=now)
    obj = await model.get(datetime=now)
    assert obj.datetime == now


@pytest.mark.asyncio
async def test_datetime_count(db):
    """Test count queries with datetime fields."""
    model = testmodels.DatetimeFields
    now = timezone.now()
    obj = await model.create(datetime=now)
    assert await model.filter(datetime=obj.datetime).count() == 1
    assert await model.filter(datetime_auto=obj.datetime_auto).count() == 1
    assert await model.filter(datetime_add=obj.datetime_add).count() == 1


@pytest.mark.asyncio
async def test_datetime_default_timezone(db, enable_tz):
    """Test default timezone is UTC when use_tz=True."""
    model = testmodels.DatetimeFields
    enable_tz()

    now = timezone.now()
    obj = await model.create(datetime=now)
    assert isinstance(obj.datetime.tzinfo, ZoneInfo)
    assert obj.datetime.tzinfo.zone == "UTC"

    obj_get = await model.get(pk=obj.pk)
    assert isinstance(obj_get.datetime.tzinfo, ZoneInfo)
    assert obj_get.datetime.tzinfo.zone == "UTC"
    assert obj_get.datetime == now


@pytest.mark.asyncio
async def test_datetime_set_timezone(db, enable_tz):
    """Test setting a custom timezone via environment variable with use_tz=True."""
    model = testmodels.DatetimeFields
    tz = enable_tz("Asia/Shanghai")

    now = datetime.now(parse_timezone(tz))
    obj = await model.create(datetime=now)
    assert isinstance(obj.datetime.tzinfo, ZoneInfo)
    assert obj.datetime.tzinfo.zone == tz

    obj_get = await model.get(pk=obj.pk)
    assert isinstance(obj_get.datetime.tzinfo, ZoneInfo)
    assert obj_get.datetime.tzinfo.zone == tz
    assert obj_get.datetime == now


@pytest.mark.asyncio
async def test_datetime_timezone(db, enable_tz):
    """Test timezone handling with USE_TZ enabled."""
    model = testmodels.DatetimeFields
    tz = enable_tz("Asia/Shanghai")

    now = datetime.now(parse_timezone(tz))
    obj = await model.create(datetime=now)
    assert isinstance(obj.datetime.tzinfo, ZoneInfo)
    assert obj.datetime.tzinfo.zone == tz
    obj_get = await model.get(pk=obj.pk)
    assert isinstance(obj.datetime.tzinfo, ZoneInfo)
    assert obj.datetime.tzinfo.zone == tz
    assert obj_get.datetime == now


def test_timezone_now_returns_naive_when_use_tz_false(tz_env):
    """Test timezone.now() returns naive datetime when use_tz=False."""
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    now = timezone.now()
    assert timezone.is_naive(now), f"Expected naive datetime, got {now} with tzinfo={now.tzinfo}"
    assert now.tzinfo is None


def test_timezone_now_returns_aware_when_use_tz_true(tz_env):
    """Test timezone.now() returns aware datetime in UTC when use_tz=True."""
    os.environ["USE_TZ"] = "True"
    timezone._reset_timezone_cache()

    now = timezone.now()
    assert timezone.is_aware(now), f"Expected aware datetime, got {now} with tzinfo={now.tzinfo}"
    assert now.tzinfo == UTC


@pytest.mark.asyncio
async def test_datetime_naive_roundtrip_with_use_tz_false(db, tz_env):
    """Test naive datetime survives round-trip with use_tz=False."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    naive_dt = datetime(2021, 2, 2, 12, 30, 0)
    assert timezone.is_naive(naive_dt)

    obj = await model.create(datetime=naive_dt)
    assert timezone.is_naive(obj.datetime), f"Expected naive after create, got {obj.datetime}"
    assert obj.datetime == naive_dt

    obj_get = await model.get(pk=obj.pk)
    assert timezone.is_naive(obj_get.datetime), (
        f"Expected naive after retrieve, got {obj_get.datetime}"
    )
    assert obj_get.datetime == naive_dt


@pytest.mark.asyncio
async def test_datetime_two_fields_naive_no_comparison_error(db, tz_env):
    """Test two DatetimeFields with naive datetimes (issue #631 reproduction)."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    dt1 = datetime(2021, 1, 1, 10, 0, 0)
    dt2 = datetime(2021, 2, 2, 14, 0, 0)

    # Create with first datetime
    obj = await model.create(datetime=dt1)
    assert timezone.is_naive(obj.datetime)

    # Update with second datetime - this should not cause "can't compare aware and naive" error
    obj.datetime = dt2
    await obj.save()

    # Verify both are naive and correct
    obj_get = await model.get(pk=obj.pk)
    assert timezone.is_naive(obj_get.datetime)
    assert obj_get.datetime == dt2


@pytest.mark.asyncio
@pytest.mark.parametrize("use_tz", ["True", "False"])
@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo"])
@pytest.mark.parametrize("ts", [1_700_000_000, 1_700_000_000.5])
async def test_datetime_from_timestamp(db, tz_env, use_tz, zone, ts):
    """Test a numeric timestamp is read like timezone.now() in each use_tz mode.

    With use_tz=True it is the aware UTC instant, shown in TIMEZONE; with
    use_tz=False it is host local naive wall time, like timezone.now().
    """
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = use_tz
    os.environ["TIMEZONE"] = zone
    timezone._reset_timezone_cache()

    dt = datetime.fromtimestamp(ts, tz=timezone.UTC).astimezone(get_default_timezone())
    expected = dt if use_tz == "True" else dt.replace(tzinfo=None)

    obj = await model.create(datetime=ts)
    assert obj.datetime == expected
    assert obj.datetime.tzinfo == expected.tzinfo

    if use_tz == "True":
        # A naive datetime only survives a round trip when the database
        # session and the host share a zone, so the stored value is checked
        # for the aware case alone.
        obj_get = await model.get(pk=obj.pk)
        assert obj_get.datetime == expected
        assert obj_get.datetime.tzinfo == expected.tzinfo


@pytest.mark.asyncio
async def test_datetime_from_timestamp_matches_now_with_use_tz_false(db, tz_env):
    """Test a current timestamp reads as timezone.now() and auto_now_add with use_tz=False."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    obj = await model.create(datetime=int(stdlib_time.time()))
    assert abs(obj.datetime - timezone.now()) < timedelta(seconds=5)
    assert abs(obj.datetime - obj.datetime_add) < timedelta(seconds=5)


@pytest.mark.asyncio
async def test_datetime_aware_behavior_unchanged_with_use_tz_true(db, enable_tz):
    """Test aware datetime behavior is unchanged with use_tz=True."""
    model = testmodels.DatetimeFields
    enable_tz("UTC")

    aware_dt = timezone.now()
    assert timezone.is_aware(aware_dt)

    obj = await model.create(datetime=aware_dt)
    assert timezone.is_aware(obj.datetime)

    obj_get = await model.get(pk=obj.pk)
    assert timezone.is_aware(obj_get.datetime)
    assert obj_get.datetime == aware_dt


@pytest.mark.asyncio
async def test_datetime_auto_now_add_naive_with_use_tz_false(db, tz_env):
    """Test auto_now_add produces naive datetime with use_tz=False."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    # Create object with auto_now_add field
    obj = await model.create(datetime=datetime(2021, 1, 1))

    # Check that auto_now_add field is naive
    assert timezone.is_naive(obj.datetime_add), (
        f"Expected naive auto_now_add, got {obj.datetime_add}"
    )

    # Retrieve and verify still naive
    obj_get = await model.get(pk=obj.pk)
    assert timezone.is_naive(obj_get.datetime_add)


@pytest.mark.asyncio
async def test_datetime_auto_now_naive_with_use_tz_false(db, tz_env):
    """Test auto_now produces naive datetime with use_tz=False."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    # Create and save object
    obj = await model.create(datetime=datetime(2021, 1, 1))
    original_auto_now = obj.datetime_auto

    # Update object to trigger auto_now
    await sleep(0.01)  # Ensure time difference
    obj.datetime = datetime(2021, 2, 2)
    await obj.save()

    # Check that auto_now field is naive
    assert timezone.is_naive(obj.datetime_auto), f"Expected naive auto_now, got {obj.datetime_auto}"
    assert obj.datetime_auto > original_auto_now

    # Retrieve and verify still naive
    obj_get = await model.get(pk=obj.pk)
    assert timezone.is_naive(obj_get.datetime_auto)


@pytest.mark.asyncio
@test.requireCapability(dialect=NotIn("mssql", "mysql"))
async def test_datetime_auto_now_add_matches_db_on_create(db, enable_tz):
    """Test auto_now_add value on instance after create() matches what DB returns.

    Note: MSSQL (DATETIME2) and MySQL (DATETIME) use timezone-naive columns.
    Python drivers strip timezone info before sending, causing UTC wall-clock time
    to be stored and misinterpreted as local time on read with custom timezones.
    """
    model = testmodels.DatetimeFields
    enable_tz("Asia/Shanghai")

    obj = await model.create(datetime=datetime(2021, 1, 1, tzinfo=get_default_timezone()))
    obj_get = await model.get(pk=obj.pk)

    # Instance from create() should match instance from get() — no refresh needed
    assert obj.datetime_add == obj_get.datetime_add
    assert obj.datetime_add.tzinfo is not None
    assert isinstance(obj.datetime_add.tzinfo, ZoneInfo)
    assert obj.datetime_add.tzinfo.key == "Asia/Shanghai"


@pytest.mark.asyncio
@test.requireCapability(dialect=NotIn("mssql", "mysql"))
async def test_datetime_auto_now_matches_db_on_save(db, enable_tz):
    """Test auto_now value on instance after save() matches what DB returns.

    Note: MSSQL (DATETIME2) and MySQL (DATETIME) use timezone-naive columns.
    Python drivers strip timezone info before sending, causing UTC wall-clock time
    to be stored and misinterpreted as local time on read with custom timezones.
    """
    model = testmodels.DatetimeFields
    enable_tz("Asia/Shanghai")

    obj = await model.create(datetime=datetime(2021, 1, 1, tzinfo=get_default_timezone()))
    await sleep(0.01)
    obj.datetime = datetime(2021, 2, 2, tzinfo=get_default_timezone())
    await obj.save()
    obj_get = await model.get(pk=obj.pk)

    # Instance from save() should match instance from get() — no refresh needed
    assert obj.datetime_auto == obj_get.datetime_auto
    assert obj.datetime_auto.tzinfo is not None
    assert isinstance(obj.datetime_auto.tzinfo, ZoneInfo)
    assert obj.datetime_auto.tzinfo.key == "Asia/Shanghai"


@pytest.mark.asyncio
async def test_datetime_auto_fields_match_db_with_use_tz_false(db, tz_env):
    """Test auto_now/auto_now_add on instance match DB when use_tz=False."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    obj = await model.create(datetime=datetime(2021, 1, 1))
    obj_get = await model.get(pk=obj.pk)

    assert obj.datetime_add == obj_get.datetime_add
    assert timezone.is_naive(obj.datetime_add)

    await sleep(0.01)
    obj.datetime = datetime(2021, 2, 2)
    await obj.save()
    obj_get = await model.get(pk=obj.pk)

    assert obj.datetime_auto == obj_get.datetime_auto
    assert timezone.is_naive(obj.datetime_auto)


@pytest.mark.asyncio
@test.requireCapability(dialect=NotIn("sqlite", "mssql"))
async def test_datetime_filter_by_year_month_day(db):
    """Test filtering datetime by year, month, and day."""
    model = testmodels.DatetimeFields
    with patch.dict(os.environ, {"USE_TZ": "True"}):
        obj = await model.create(datetime=datetime(2024, 1, 2))
        same_year_objs = await model.filter(datetime__year=2024)
        filtered_obj = await model.filter(
            datetime__year=2024, datetime__month=1, datetime__day=2
        ).first()
        assert obj == filtered_obj
        assert obj.id in [i.id for i in same_year_objs]


# ============================================================================
# TestTimeFields (postgres) -> test_time_*
# ============================================================================


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
async def test_time_create(db):
    """Test creating time fields (sqlite/postgres)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    obj0 = await model.create(time=now)
    obj1 = await model.get(id=obj0.id)
    assert obj1.time == now
    assert await model.filter(time=now).first() == obj0


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
@pytest.mark.parametrize("value", ["21:00+00:00", "23:59:59+08:00", "01:23:45.123456+03:30"])
async def test_time_cast(db, value: str):
    """Test time field accepts ISO format string (sqlite/postgres)."""
    model = testmodels.TimeFields
    obj0 = await model.create(time=value)
    obj1 = await model.get(id=obj0.id)
    assert obj1.time == time.fromisoformat(value)
    await model.create(time=obj1.time.replace(second=(obj1.time.second + 1) % 60))
    obj2 = await model.filter(time=value).get()
    assert obj2 == obj1


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
@pytest.mark.parametrize("value", ["00:00:00", "23:59:59.999999"])
async def test_time_create_native_str(db, enable_tz, value: str):
    """Test filtering time fields (sqlite/postgres)."""
    enable_tz()
    model = testmodels.TimeFields
    obj0 = await model.create(time=value)
    obj1 = await model.get(id=obj0.id)
    assert obj1.time == time.fromisoformat(value + "+00:00")
    await model.create(time=obj1.time.replace(second=(obj1.time.second + 1) % 60))
    with pytest.warns(RuntimeWarning, match="TimeField time received a naive time"):
        obj2 = await model.filter(time=value).first()
    assert obj2 == obj1


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
@pytest.mark.parametrize("zone", ["UTC", "Asia/Shanghai"])
async def test_time_auto_now_keeps_utc_offset(db, enable_tz, zone: str):
    """Test auto_now/auto_now_add TimeFields store the current UTC time with its offset."""
    enable_tz(zone)
    before = timezone.now()
    obj = await testmodels.TimeAutoFields.create()
    after = timezone.now()
    fetched = await testmodels.TimeAutoFields.get(id=obj.id)
    for value in (obj.time_auto, obj.time_add, fetched.time_auto, fetched.time_add):
        assert value.utcoffset() == timedelta(0)
        instant = datetime.combine(before.date(), value)
        if before.date() == after.date():
            assert before - timedelta(seconds=1) <= instant <= after + timedelta(seconds=1)
    await obj.save()
    assert await testmodels.TimeAutoFields.filter(time_add=obj.time_add).count() == 1


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
async def test_time_values(db):
    """Test time field in values() query (sqlite/postgres)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    obj0 = await model.create(time=now)
    values = await model.get(id=obj0.id).values("time")
    assert values["time"] == now


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
async def test_time_values_list(db):
    """Test time field in values_list() query (sqlite/postgres)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    obj0 = await model.create(time=now)
    values = await model.get(id=obj0.id).values_list("time", flat=True)
    assert values == now


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
async def test_time_get(db):
    """Test getting by time field (sqlite/postgres)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    await model.create(time=now)
    obj = await model.get(time=now)
    assert obj.time == now


@pytest.mark.asyncio
@test.requireCapability(dialect=In("sqlite", "postgres"))
async def test_time_filter(db):
    """Test filtering by time field (sqlite/postgres)."""
    model = testmodels.TimeFields
    dt = timezone.now()
    now = dt.timetz()
    obj = await model.create(time=now)
    # You can use startswith/contains/endswith
    hour_str = f"{dt:%H}"
    assert await model.filter(time__startswith=hour_str + ":").get() == obj
    minute_str = f"{dt:%M}"
    assert await model.filter(time__contains=":" + minute_str + ":").get() == obj
    second_str = f"{dt:%S}"
    assert (
        await model.filter(
            (Q(time__endswith=":" + second_str) & ~Q(time__contains="+") & ~Q(time__contains="-"))
            | Q(time__contains=":" + second_str + ".")
            | Q(time__contains=":" + second_str + "+")
            | Q(time__contains=":" + second_str + "-")
        ).get()
        == obj
    )


@pytest.mark.asyncio
@test.requireCapability(dialect="postgres")
async def test_time_filter_pg(db):
    """Test filtering by time field (postgres)."""
    # Support filter with __hour/__minute/__second
    model = testmodels.TimeFields
    dt = timezone.now().replace(microsecond=0)
    now = dt.timetz()
    obj = await model.create(time=now)
    assert await model.filter(time__hour=dt.hour).first() == obj
    assert await model.filter(time__minute=dt.minute).first() == obj
    assert await model.filter(time__second=dt.second).first() == obj


@pytest.mark.asyncio
@test.requireCapability(dialect="sqlite")
async def test_time_filter_sqlite(db):
    """Test filtering by time field (sqlite)."""
    # SQLite does not support filter with __hour/__minute/__second
    # The error comes from SQLite rejecting the generated SQL, so no
    # rows need to exist for this to fail.
    model = testmodels.TimeFields
    dt = timezone.now()
    with pytest.raises(OperationalError):
        await model.filter(time__hour=dt.hour)
    with pytest.raises(OperationalError):
        await model.filter(time__minute=dt.minute)
    with pytest.raises(OperationalError):
        await model.filter(time__second=dt.second)


# ============================================================================
# TestTimeFieldsMySQL -> test_time_mysql_*
# ============================================================================


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_time_mysql_create(db):
    """Test creating time fields (mysql returns timedelta)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    obj0 = await model.create(time=now)
    obj1 = await model.get(id=obj0.id)
    assert obj1.time == timedelta(
        hours=now.hour,
        minutes=now.minute,
        seconds=now.second,
        microseconds=now.microsecond,
    )


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_time_mysql_cast(db):
    """Test time field accepts ISO format string (mysql returns timedelta)."""
    model = testmodels.TimeFields
    obj0 = await model.create(time="21:00+00:00")
    obj1 = await model.get(id=obj0.id)
    t = time.fromisoformat("21:00+00:00")
    assert obj1.time == timedelta(
        hours=t.hour,
        minutes=t.minute,
        seconds=t.second,
        microseconds=t.microsecond,
    )


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_time_mysql_values(db):
    """Test time field in values() query (mysql returns timedelta)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    obj0 = await model.create(time=now)
    values = await model.get(id=obj0.id).values("time")
    assert values["time"] == timedelta(
        hours=now.hour,
        minutes=now.minute,
        seconds=now.second,
        microseconds=now.microsecond,
    )


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_time_mysql_values_list(db):
    """Test time field in values_list() query (mysql returns timedelta)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    obj0 = await model.create(time=now)
    values = await model.get(id=obj0.id).values_list("time", flat=True)
    assert values == timedelta(
        hours=now.hour,
        minutes=now.minute,
        seconds=now.second,
        microseconds=now.microsecond,
    )


@pytest.mark.asyncio
@test.requireCapability(dialect="mysql")
async def test_time_mysql_get(db):
    """Test getting by time field (mysql returns timedelta)."""
    model = testmodels.TimeFields
    now = timezone.now().timetz()
    await model.create(time=now)
    obj = await model.get(time=now)
    assert obj.time == timedelta(
        hours=now.hour,
        minutes=now.minute,
        seconds=now.second,
        microseconds=now.microsecond,
    )


# ============================================================================
# TestDateFields -> test_date_*
# ============================================================================


@pytest.mark.asyncio
async def test_empty_date_fields(db):
    """Test that creating DateFields without required field raises IntegrityError."""
    with pytest.raises(IntegrityError):
        await testmodels.DateFields.create()


@pytest.mark.asyncio
async def test_date_create(db):
    """Test creating date fields."""
    model = testmodels.DateFields
    today = date.today()
    obj0 = await model.create(date=today)
    obj = await model.get(id=obj0.id)
    assert obj.date == today
    assert obj.date_null is None
    await obj.save()
    obj2 = await model.get(id=obj.id)
    assert obj == obj2


@pytest.mark.asyncio
async def test_date_cast(db):
    """Test date field accepts ISO format string."""
    model = testmodels.DateFields
    today = date.today()
    obj0 = await model.create(date=today.isoformat())
    obj = await model.get(id=obj0.id)
    assert obj.date == today


@pytest.mark.asyncio
async def test_date_values(db):
    """Test date field in values() query."""
    model = testmodels.DateFields
    today = date.today()
    obj0 = await model.create(date=today)
    values = await model.get(id=obj0.id).values("date")
    assert values["date"] == today


@pytest.mark.asyncio
async def test_date_values_list(db):
    """Test date field in values_list() query."""
    model = testmodels.DateFields
    today = date.today()
    obj0 = await model.create(date=today)
    values = await model.get(id=obj0.id).values_list("date", flat=True)
    assert values == today


@pytest.mark.asyncio
async def test_date_get(db):
    """Test getting by date field."""
    model = testmodels.DateFields
    today = date.today()
    await model.create(date=today)
    obj = await model.get(date=today)
    assert obj.date == today


@pytest.mark.asyncio
async def test_date_str(db):
    """Test date field with string input and filtering/updating."""
    model = testmodels.DateFields
    obj0 = await model.create(date="2020-08-17")
    obj1 = await model.get(date="2020-08-17")
    assert obj0.date == obj1.date
    with pytest.raises((ParseError, ValueError)):
        await model.create(date="2020-08-xx")
    await model.filter(date="2020-08-17").update(date="2020-08-18")
    obj2 = await model.get(date="2020-08-18")
    assert obj2.date == date(year=2020, month=8, day=18)


# ============================================================================
# TestTimeDeltaFields -> test_timedelta_*
# ============================================================================


@pytest.mark.asyncio
async def test_empty_timedelta_fields(db):
    """Test that creating TimeDeltaFields without required field raises IntegrityError."""
    with pytest.raises(IntegrityError):
        await testmodels.TimeDeltaFields.create()


@pytest.mark.asyncio
async def test_timedelta_create(db):
    """Test creating timedelta fields."""
    model = testmodels.TimeDeltaFields
    obj0 = await model.create(timedelta=timedelta(days=35, seconds=8, microseconds=1))
    obj = await model.get(id=obj0.id)
    assert obj.timedelta == timedelta(days=35, seconds=8, microseconds=1)
    assert obj.timedelta_null is None
    await obj.save()
    obj2 = await model.get(id=obj.id)
    assert obj == obj2


@pytest.mark.asyncio
async def test_timedelta_values(db):
    """Test timedelta field in values() query."""
    model = testmodels.TimeDeltaFields
    obj0 = await model.create(timedelta=timedelta(days=35, seconds=8, microseconds=1))
    values = await model.get(id=obj0.id).values("timedelta")
    assert values["timedelta"] == timedelta(days=35, seconds=8, microseconds=1)


@pytest.mark.asyncio
async def test_timedelta_values_list(db):
    """Test timedelta field in values_list() query."""
    model = testmodels.TimeDeltaFields
    obj0 = await model.create(timedelta=timedelta(days=35, seconds=8, microseconds=1))
    values = await model.get(id=obj0.id).values_list("timedelta", flat=True)
    assert values == timedelta(days=35, seconds=8, microseconds=1)


@pytest.mark.asyncio
async def test_timedelta_get(db):
    """Test getting by timedelta field."""
    model = testmodels.TimeDeltaFields
    delta = timedelta(days=35, seconds=8, microseconds=2)
    await model.create(timedelta=delta)
    obj = await model.get(timedelta=delta)
    assert obj.timedelta == delta


def test_zoneinfo():
    tz = parse_timezone("Asia/Shanghai")
    tz2 = parse_timezone("asia/shanghai")
    tz3 = parse_timezone("asia/ShangHai")
    now = datetime.now()
    assert now.replace(tzinfo=tz) == now.replace(tzinfo=tz2) == now.replace(tzinfo=tz3)
    tz = parse_timezone("US/central")
    tz2 = parse_timezone("US/Central")
    assert now.replace(tzinfo=tz) == now.replace(tzinfo=tz2)
    tz_utc = parse_timezone("UTC")
    tz_utc2 = parse_timezone("utc")
    tz_utc3 = parse_timezone("Utc")
    assert isinstance(tz_utc, ZoneInfo)
    assert isinstance(tz_utc2, ZoneInfo)
    assert tz_utc.key == tz_utc2.zone == "UTC"
    assert (
        now.replace(tzinfo=UTC)
        == now.replace(tzinfo=tz_utc)
        == now.replace(tzinfo=tz_utc2)
        == now.replace(tzinfo=tz_utc3)
    )
    with pytest.raises(ZoneInfoNotFoundError):
        parse_timezone("invalid-zone-name")
    with pytest.raises(ZoneInfoNotFoundError):
        parse_timezone("Invalid/Zonename")


def test_timezone(tz_env):
    os.environ["USE_TZ"] = "True"
    timezone._reset_timezone_cache()

    # test localtime
    assert timezone.localtime() <= timezone.now() <= timezone.localtime()
    utcnow = datetime.now(UTC)
    tz_shanghai = ZoneInfo("Asia/Shanghai")
    assert timezone.localtime(utcnow).utcoffset() == timezone.now().utcoffset()
    localtime_shanghai = timezone.localtime(utcnow, tz_shanghai.key)
    assert timezone.localtime(utcnow, tz_shanghai) == localtime_shanghai
    assert localtime_shanghai.utcoffset() != timezone.localtime(utcnow, "UTC").utcoffset()
    naive_dt = datetime.now()
    with pytest.raises(ValueError):
        timezone.localtime(naive_dt)
    # test make_naive
    assert timezone.make_naive(timezone.now()).tzinfo is None
    with pytest.raises(ValueError):
        timezone.make_naive(naive_dt)
    tz_shanghai = ZoneInfo("Asia/Shanghai")
    now_shanghai = datetime.now(tz_shanghai)
    offset = now_shanghai.utcoffset()
    naive_now = timezone.make_naive(utcnow, tz_shanghai.key)
    assert offset is not None
    assert (utcnow + offset).isoformat().split("+")[0] == naive_now.isoformat()
    # test make_aware
    with pytest.raises(ValueError):
        timezone.make_aware(utcnow)
    aware_now = timezone.make_aware(naive_now, tz_shanghai.key)
    assert aware_now.utcoffset() == now_shanghai.utcoffset()
    assert "+" in timezone.make_aware(naive_now).isoformat()
    # test compatible with pytz
    with contextlib.suppress(ImportError):
        import pytz

        aware_now = timezone.make_aware(naive_now, pytz.timezone(tz_shanghai.key))
        assert aware_now.utcoffset() == now_shanghai.utcoffset()
        pytz_shanghai = pytz.timezone(tz_shanghai.key)
        assert pytz_shanghai.zone == tz_shanghai.zone == tz_shanghai.key
        assert localtime_shanghai == timezone.localtime(utcnow, pytz_shanghai)
        assert (
            localtime_shanghai.utcoffset() == timezone.localtime(timezone=pytz_shanghai).utcoffset()
        )


@pytest.mark.asyncio
async def test_datetime_naive_input_with_custom_timezone(db, enable_tz):
    """Test naive input honors TIMEZONE instead of hardcoded UTC when use_tz=True."""
    tz = enable_tz("Asia/Shanghai")

    model = testmodels.DatetimeFields
    naive_dt = datetime(2026, 9, 7, 9, 0)
    obj = await model.create(datetime=naive_dt)

    # When we create with a naive dt, the timezone module now assumes
    # it belongs to the configured timezone (Asia/Shanghai)
    # So 09:00 naive becomes 09:00+08:00
    # Reload from DB
    obj_get = await model.get(id=obj.id)

    # It should still be 09:00+08:00 because it correctly roundtripped
    expected_dt = timezone.make_aware(naive_dt, tz)
    assert obj_get.datetime == expected_dt, f"Expected {expected_dt}, got {obj_get.datetime}"


@pytest.mark.asyncio
async def test_datetime_naive_input_with_custom_timezone_update(db, enable_tz):
    """Test naive input honors TIMEZONE during update."""
    tz = enable_tz("Asia/Shanghai")

    model = testmodels.DatetimeFields
    naive_dt = datetime(2026, 9, 7, 9, 0)
    expected_dt = timezone.make_aware(naive_dt, tz)

    obj = await model.create(datetime=naive_dt)
    assert obj.datetime == expected_dt, f"Expected {expected_dt}, got {obj.datetime}"

    with pytest.warns(RuntimeWarning, match="received a naive datetime"):
        await model.filter(id=obj.id).update(datetime_null=naive_dt)
    obj_get = await model.get(id=obj.id)
    assert obj_get.datetime_null == expected_dt, (
        f"Expected {expected_dt}, got {obj_get.datetime_null}"
    )

    started_at = timezone.localtime()
    await sleep(0.01)
    obj.datetime = started_at.replace(tzinfo=None)
    with pytest.warns(RuntimeWarning, match="received a naive datetime"):
        await obj.save()
    await sleep(0.01)
    now = timezone.localtime()
    obj = await model.get(id=obj.id)
    assert obj.datetime == started_at, f"Expected {started_at}, got {obj.datetime}"
    assert obj.datetime_add < started_at, f"Expected: {obj.datetime_add} < {started_at}"
    assert now > obj.datetime_auto > started_at, (
        f"Expected: {now} > {obj.datetime_auto} > {started_at}"
    )


@pytest.mark.asyncio
async def test_datetime_auto_now_with_custom_timezone_sqlite_filters(db, enable_tz):
    """Test auto_now/auto_now_add with custom timezone allows correct SQLite time filters (#2412)."""
    model = testmodels.DatetimeFields
    for tz_name in ("UTC", "Asia/Kolkata", "America/New_York", "Asia/Shanghai"):
        enable_tz(tz_name)
        obj = await model.create(datetime=datetime(2021, 1, 1, tzinfo=get_default_timezone()))
        now = timezone.now()

        # The row was just created, so created <= now and created > now - 1h
        count_lte = await model.filter(id=obj.id, datetime_add__lte=now).count()
        count_gt = await model.filter(id=obj.id, datetime_add__gt=now - timedelta(hours=1)).count()
        assert count_lte == 1, f"Expected datetime_add__lte=now for {tz_name}, got {count_lte}"
        assert count_gt == 1, f"Expected datetime_add__gt=now-1h for {tz_name}, got {count_gt}"

        # Fetch from DB and check instance matches
        obj_db = await model.get(id=obj.id)
        assert obj.datetime_add == obj_db.datetime_add
        assert isinstance(obj.datetime_add.tzinfo, ZoneInfo)
        assert obj.datetime_add.tzinfo.key == tz_name or str(obj.datetime_add.tzinfo) == tz_name


class TestDatetimeAwareness:
    model = testmodels.DatetimeFields
    field_name = "datetime"

    @property
    def field(self) -> fields.DatetimeField:
        field_object = self.model._meta.fields_map[self.field_name]
        return cast(fields.DatetimeField, field_object)

    @pytest.mark.asyncio
    @test.requireCapability(dialect=NotIn("mssql", "mysql"))
    async def test_is_aware(self, db_simple):
        assert self.field.is_aware_db_type() is True

    @pytest.mark.asyncio
    @test.requireCapability(dialect=In("mssql", "mysql"))
    async def test_is_naive(self, db_simple):
        assert self.field.is_aware_db_type() is False


class TestTimeFieldAwareness:
    model = testmodels.TimeFields
    field_name = "time"

    @property
    def field(self) -> fields.TimeField:
        field_object = self.model._meta.fields_map[self.field_name]
        return cast(fields.TimeField, field_object)

    @pytest.mark.asyncio
    @test.requireCapability(dialect=In("postgres", "sqlite"))
    async def test_is_aware(self, db_simple):
        assert self.field.is_aware_db_type() is True

    @pytest.mark.asyncio
    @test.requireCapability(dialect=NotIn("postgres", "sqlite"))
    async def test_is_naive(self, db_simple):
        assert self.field.is_aware_db_type() is False


@pytest.mark.asyncio
async def test_date_create_normalizes_datetime(db):
    """A datetime passed to a DateField is stored on the instance as a plain date."""
    obj = await testmodels.DateFields.create(date=datetime(2026, 12, 13, 14, 30))
    assert type(obj.date) is date
    assert obj.date == date(2026, 12, 13)
    assert obj.date < date(2026, 12, 14)
    reloaded = await testmodels.DateFields.get(id=obj.id)
    assert reloaded.date == obj.date


def test_date_to_db_value_normalizes_datetime():
    """Writes and filters get a plain date when a datetime is passed to a DateField."""
    field = fields.DateField()
    value = field.to_db_value(datetime(2026, 12, 13, 14, 30), testmodels.DateFields)
    assert type(value) is date
    assert value == date(2026, 12, 13)


def test_date_aware_datetime_uses_configured_timezone(enable_tz):
    """An aware datetime is converted to the configured timezone before taking its date."""
    enable_tz("Asia/Ho_Chi_Minh")
    field = fields.DateField()
    value = datetime(2026, 12, 13, 23, 30, tzinfo=dt_timezone.utc)
    assert field.to_python_value(value) == date(2026, 12, 14)
    assert field.to_db_value(value, testmodels.DateFields) == date(2026, 12, 14)


@pytest.mark.asyncio
async def test_datetime_create_accepts_date(db, enable_tz):
    """A date passed to a DatetimeField becomes midnight of that day in the configured timezone."""
    model = testmodels.DatetimeFields
    midnight = datetime(2026, 12, 13, tzinfo=ZoneInfo(enable_tz("Asia/Tokyo")))

    assert model(datetime=date(2026, 12, 13)).datetime == midnight
    obj = await model.create(datetime=date(2026, 12, 13))
    assert type(obj.datetime) is datetime
    assert obj.datetime == midnight
    assert (await model.get(id=obj.id)).datetime == midnight


@pytest.mark.asyncio
async def test_datetime_create_accepts_date_with_use_tz_false(db, tz_env):
    """With use_tz=False a date becomes a naive datetime at midnight of that day."""
    model = testmodels.DatetimeFields
    os.environ["USE_TZ"] = "False"
    timezone._reset_timezone_cache()

    obj = await model.create(datetime=date(2026, 12, 13))
    assert obj.datetime == datetime(2026, 12, 13)
    assert timezone.is_naive(obj.datetime)
    assert (await model.get(id=obj.id)).datetime == datetime(2026, 12, 13)


@pytest.mark.asyncio
async def test_datetime_date_is_written_and_filtered_as_midnight(db, enable_tz):
    """Saving, updating and filtering with a date all use midnight of that day."""
    model = testmodels.DatetimeFields
    tz = ZoneInfo(enable_tz("Asia/Tokyo"))
    obj = await model.create(datetime=datetime(2026, 12, 13, tzinfo=tz))
    assert await model.filter(datetime=date(2026, 12, 13)).count() == 1
    assert await model.filter(datetime__in=[date(2026, 12, 13)]).count() == 1
    day_range = (date(2026, 12, 13), date(2026, 12, 14))
    assert await model.filter(datetime__range=day_range).count() == 1
    assert await model.filter(datetime__lt=date(2026, 12, 13)).count() == 0

    obj.datetime = date(2026, 12, 14)  # ty:ignore[invalid-assignment]
    await obj.save()
    assert (await model.get(id=obj.id)).datetime == datetime(2026, 12, 14, tzinfo=tz)

    await model.filter(id=obj.id).update(datetime=date(2026, 12, 15))
    assert (await model.get(id=obj.id)).datetime == datetime(2026, 12, 15, tzinfo=tz)


@pytest.mark.parametrize(
    ("use_tz", "expected"),
    [
        ("True", datetime(2026, 12, 12, 15, tzinfo=dt_timezone.utc)),
        ("False", datetime(2026, 12, 13, tzinfo=ZoneInfo("Asia/Tokyo"))),
    ],
)
def test_datetime_to_db_value_accepts_date(tz_env, recwarn, use_tz, expected):
    """A date is written like midnight in the configured timezone, without a naive datetime warning."""
    os.environ["USE_TZ"] = use_tz
    os.environ["TIMEZONE"] = "Asia/Tokyo"
    timezone._reset_timezone_cache()
    field = fields.DatetimeField()

    value = field.to_db_value(date(2026, 12, 13), testmodels.DatetimeFields)  # ty:ignore[invalid-argument-type]
    assert type(value) is datetime
    assert value == expected
    assert value.utcoffset() == expected.utcoffset()
    assert not recwarn.list


class TestDatetimeFieldValidateAutoValue:
    field_cls: type[fields.DatetimeField | fields.TimeField] = fields.DatetimeField

    @pytest.mark.parametrize("kwargs", [{"auto_now": True}, {"auto_now_add": True}])
    def test_auto_now_validators_run_before_assignment(self, kwargs):
        def reject(value):
            raise ValidationError("rejected")

        field = self.field_cls(validators=[reject], **kwargs)
        field.model_field_name = "created"
        instance = SimpleNamespace(_saved_in_db=False, created=None)
        with pytest.raises(ValidationError, match="rejected"):
            field.to_db_value(None, instance)  # ty:ignore[invalid-argument-type]
        assert instance.created is None


class TestTimeFieldValidateAutoValue(TestDatetimeFieldValidateAutoValue):
    field_cls = fields.TimeField


@pytest.mark.asyncio
@pytest.mark.parametrize("field_name", ["datetime_auto", "datetime_add"])
async def test_datetime_auto_rejects_invalid_timestamp(db, field_name):
    obj = testmodels.DatetimeFields(datetime=timezone.now())
    field = obj._meta.fields_map[field_name]
    validator = Mock(side_effect=ValidationError("timestamp rejected"))

    with (
        patch.object(field, "validators", [validator]),
        pytest.raises(ValidationError, match="timestamp rejected"),
    ):
        await obj.save()

    validator.assert_called_once()
    assert getattr(obj, field_name) is None
    assert not await testmodels.DatetimeFields.exists()


# ============================================================================
# ISO strings as values of a DatetimeField
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    ["2026-12-13T10:30:00+00:00", "2026-12-13T10:30:00Z", "2026-12-13 12:30:00+02:00"],
)
async def test_datetime_filter_by_string(db, value):
    model = testmodels.DatetimeFields
    obj = await model.create(datetime=datetime(2026, 12, 13, 10, 30, tzinfo=UTC))

    for lookup in ("", "__gte", "__lte"):
        assert await model.filter(**{f"datetime{lookup}": value}).get_or_none() == obj
    for lookup in ("__gt", "__lt", "__not"):
        assert await model.filter(**{f"datetime{lookup}": value}).count() == 0
    assert await model.filter(datetime__in=[value]).count() == 1
    assert await model.filter(datetime__range=(value, "2026-12-14")).count() == 1


@pytest.mark.asyncio
async def test_datetime_write_string(db):
    """Strings with an offset are stored like the same datetime, so they still compare correctly."""
    model = testmodels.DatetimeFields
    expected = datetime(2026, 12, 13, 10, 30, tzinfo=UTC)
    obj = await model.create(datetime=datetime(2020, 1, 1, tzinfo=UTC))

    await model.filter(id=obj.id).update(datetime="2026-12-13T12:30:00+02:00")
    assert await model.filter(datetime=expected).count() == 1

    obj.datetime = "2026-12-13T13:30:00+03:00"  # ty:ignore[invalid-assignment]
    await obj.save()
    assert await model.filter(datetime=expected).count() == 1


@pytest.mark.parametrize("value", ["2026", "2026.0", "12", "not a datetime"])
def test_datetime_to_db_value_keeps_other_strings(value):
    """Lookups like ``__year`` pass their value through the field."""
    field = testmodels.DatetimeFields._meta.fields_map["datetime"]
    assert field.to_db_value(value, testmodels.DatetimeFields) == value
