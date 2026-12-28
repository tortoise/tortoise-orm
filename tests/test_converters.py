from datetime import timedelta

import pytest

from tortoise.converters import escape_sequence, escape_timedelta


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


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (["a", "b"], '\'{"a","b"}\''),
        ([1, 2], "'{1,2}'"),
        (["O'Brien"], '\'{"O\'\'Brien"}\''),
        (['a"b'], '\'{"a\\"b"}\''),
        (["a\\b"], '\'{"a\\\\b"}\''),
        (["a,b", "NULL", ""], '\'{"a,b","NULL",""}\''),
    ],
)
def test_escape_sequence(value, expected) -> None:
    assert escape_sequence(value) == expected
