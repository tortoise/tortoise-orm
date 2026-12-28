from __future__ import annotations

import functools
import os
import sys
from datetime import datetime, time, tzinfo
from typing import Annotated, TypeAlias
from zoneinfo import ZoneInfo as _ZoneInfo
from zoneinfo import TZPATH, ZoneInfoNotFoundError, available_timezones

if sys.version_info >= (3, 11):
    from datetime import UTC
else:
    from datetime import timezone

    UTC = timezone.utc

try:
    from ciso8601 import parse_datetime
except ImportError:  # pragma: nocoverage

    def parse_datetime(datetime_string: str) -> datetime:
        try:
            return datetime.fromisoformat(datetime_string)
        except ValueError as e:
            try:
                # Fallback chain (fastest first):
                #   1. ciso8601      (C, fastest)             — used above if available
                #   2. fromisoformat (C-accelerated on 3.11+) — used here
                #   3. iso8601       (pure Python, slow)      — last resort only
                # iso8601 is optional: it is unnecessary when all datetime strings are
                # already ISO-formatted, or when ciso8601 is installed.
                from iso8601 import parse_date as _fallback_parse

                return _fallback_parse(datetime_string, default_timezone=None)
            except ImportError as err:
                raise e from err


AwareDateTime: TypeAlias = Annotated[datetime, "Aware datetime, e.g.: datetime.now(UTC)"]
NaiveDateTime: TypeAlias = Annotated[datetime, "Naive datetime, e.g.: datetime.now(tz=None)"]


class ZoneInfo(_ZoneInfo):
    @property
    def zone(self) -> str:
        # Compatible with pytz:
        # >>> ZoneInfo('UTC').key == pytz.timezone('UTC').zone == 'UTC'
        return self.key


@functools.cache
def _timezone_keys_by_lower() -> dict[str, str]:
    keys = set(available_timezones())
    # available_timezones() omits link names such as US/Central, so also
    # collect the keys installed under TZPATH.
    for base in TZPATH:
        for root, _dirs, files in os.walk(base):
            for name in files:
                key = os.path.relpath(os.path.join(root, name), base).replace(os.sep, "/")
                if not key.startswith(("posix/", "right/")):
                    keys.add(key)
    return {key.lower(): key for key in keys}


def parse_timezone(zone: str) -> tzinfo:
    if zone.upper() == "UTC":
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(zone)
    except ZoneInfoNotFoundError:
        # Compatible with `pytz.timezone`, which accepts names case-insensitively:
        #   us/central -> US/Central
        #   america/port-au-prince -> America/Port-au-Prince
        #   etc/gmt+12 -> Etc/GMT+12
        # Title-casing each component is not enough for these, so look the
        # name up among the known zone keys instead.
        if key := _timezone_keys_by_lower().get(zone.lower()):
            try:
                return ZoneInfo(key)
            except (ZoneInfoNotFoundError, ValueError):
                pass
        raise


@functools.cache
def get_use_tz() -> bool:
    """
    Get use_tz from env set in Tortoise config.
    """
    return os.environ.get("USE_TZ", "True").lower() not in ("false", "0", "")


@functools.cache
def get_timezone() -> str:
    """
    Get timezone from env set in Tortoise config.
    """
    return os.environ.get("TIMEZONE") or "UTC"


def now() -> AwareDateTime | NaiveDateTime:
    """
    Return a datetime.datetime, aware or naive depending on use_tz setting.

    When use_tz=True, returns an aware datetime in UTC.
    When use_tz=False, returns a naive datetime in configured TIMEZONE.
    """
    if get_use_tz():
        return datetime.now(UTC)
    return datetime.now(get_default_timezone()).replace(tzinfo=None)


@functools.cache
def get_default_timezone() -> tzinfo:
    """
    Return the default time zone as a tzinfo instance.

    This is the time zone defined by Tortoise config.
    """
    return parse_timezone(get_timezone())


def _reset_timezone_cache() -> None:
    """Reset timezone cache. For internal use only."""
    get_default_timezone.cache_clear()
    get_use_tz.cache_clear()
    get_timezone.cache_clear()


def _get_or_parse_timezone(timezone: tzinfo | str | None = None) -> tzinfo:
    """
    If timezone is None return get_default_timezone()
    else if timezone is tzinfo object, return it;
    else parse string to ZoneInfo instance.
    """
    if timezone is None:
        return get_default_timezone()
    return parse_timezone(timezone) if isinstance(timezone, str) else timezone


def localtime(value: datetime | None = None, timezone: tzinfo | str | None = None) -> AwareDateTime:
    """
    Convert an aware datetime.datetime to local time.

    Only aware datetime are allowed. When value is omitted, it defaults to
    now().

    Local time is defined by the current time zone, unless another time zone
    is specified.

    :raises ValueError: when value is naive datetime
    """
    if value is None:
        value = datetime.now(UTC)
    elif is_naive(value):
        raise ValueError("localtime() cannot be applied to a naive datetime")
    tz = _get_or_parse_timezone(timezone)
    return value.astimezone(tz)


def is_aware(value: datetime | time) -> bool:
    """
    Determine if a given datetime.datetime or datetime.time is aware.

    The concept is defined in Python's docs:
    https://docs.python.org/library/datetime.html#datetime.tzinfo

    Assuming value.tzinfo is either None or a proper datetime.tzinfo,
    value.utcoffset() implements the appropriate logic.
    """
    return value.utcoffset() is not None


def is_naive(value: datetime | time) -> bool:
    """
    Determine if a given datetime.datetime or datetime.time is naive.

    The concept is defined in Python's docs:
    https://docs.python.org/library/datetime.html#datetime.tzinfo

    Assuming value.tzinfo is either None or a proper datetime.tzinfo,
    value.utcoffset() implements the appropriate logic.
    """
    return value.utcoffset() is None


def make_aware(
    value: datetime, timezone: tzinfo | str | None = None, is_dst: bool | None = None
) -> AwareDateTime:
    """
    Make a naive datetime.datetime in a given time zone aware.

    :raises ValueError: when value is not naive datetime
    """
    tz = _get_or_parse_timezone(timezone)
    if hasattr(tz, "localize"):
        return tz.localize(value, is_dst=is_dst)  # ty:ignore[not-callable]
    if is_aware(value):
        raise ValueError(f"make_aware expects a naive datetime, got {value}")
    # This may be wrong around DST changes!
    return value.replace(tzinfo=tz)


def make_naive(value: datetime, timezone: tzinfo | str | None = None) -> NaiveDateTime:
    """
    Make an aware datetime.datetime naive in a given time zone.

    :raises ValueError: when value is naive datetime
    """
    tz = _get_or_parse_timezone(timezone)
    if is_naive(value):
        raise ValueError("make_naive() cannot be applied to a naive datetime")
    return value.astimezone(tz).replace(tzinfo=None)
