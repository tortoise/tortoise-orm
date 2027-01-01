import sys
from datetime import timedelta

import pytest

from tortoise.converters import escape_float, escape_timedelta


@pytest.mark.parametrize("value", [1.0000000000000002, sys.float_info.max])
def test_escape_float_preserves_precision(value: float) -> None:
    assert float(escape_float(value)) == value


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (timedelta(0), "'00:00:00'"),
        (timedelta(hours=1, minutes=2, seconds=3), "'01:02:03'"),
        (timedelta(days=1, hours=1), "'25:00:00'"),
        (timedelta(seconds=1, microseconds=500), "'00:00:01.000500'"),
        (timedelta(seconds=-1), "'-00:00:01'"),
        (timedelta(minutes=-30), "'-00:30:00'"),
        (timedelta(hours=-1, minutes=-2, seconds=-3), "'-01:02:03'"),
        (timedelta(days=-1, seconds=1), "'-23:59:59'"),
        (timedelta(days=-2, hours=-1), "'-49:00:00'"),
        (timedelta(microseconds=-1), "'-00:00:00.000001'"),
    ],
)
def test_escape_timedelta(value: timedelta, expected: str) -> None:
    assert escape_timedelta(value) == expected
