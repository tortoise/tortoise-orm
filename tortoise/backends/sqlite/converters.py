from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Any


def format_datetime(val: datetime) -> str:
    # e.g.: '2026-12-09 00:00:00.000000+00:00'
    return val.isoformat(" ", "microseconds")


def format_time(val: time) -> str:
    return val.isoformat("microseconds")


def quote_datetime(val: datetime) -> str:
    return f"'{format_datetime(val)}'"


def quote_time(val: time) -> str:
    return f"'{format_time(val)}'"


SQLITE_ENCODERS: dict[type, Callable[[Any], str]] = {
    datetime: quote_datetime,
    time: quote_time,
}
