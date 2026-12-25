from __future__ import annotations

from datetime import datetime, time


def format_datetime(val: datetime) -> str:
    # e.g.: '2026-12-09 00:00:00.000000+00:00'
    return val.isoformat(" ", "microseconds")


def format_time(val: time) -> str:
    return val.isoformat("microseconds")


SQLITE_ENCODERS = {
    datetime: format_datetime,
    time: format_time,
}
