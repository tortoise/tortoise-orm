from __future__ import annotations

from pypika_tortoise.enums import SqlTypes
from pypika_tortoise.functions import Cast
from pypika_tortoise.terms import Case, Criterion, Term, ValueWrapper
from pypika_tortoise.terms import Function as PypikaFunction


def _function(name: str, *args: Term | str | int) -> Term:
    return PypikaFunction(
        name,
        *(
            arg if isinstance(arg, Term) else ValueWrapper(arg, allow_parametrize=False)
            for arg in args
        ),
    )


def _strftime(format_: str, value: Term) -> Term:
    return Cast(_function("STRFTIME", format_, value), SqlTypes.INTEGER)


def _date(field: Term) -> Term:
    return _function("SUBSTR", field, 1, len("YYYY-MM-DD"))


def _length_without_fraction(field: Term) -> Term:
    is_time = _function("SUBSTR", field, 3, 1).eq(":")
    return Case().when(is_time, len("HH:MM:SS")).else_(len("YYYY-MM-DD HH:MM:SS"))


def _without_offset(field: Term) -> Term:
    # SQLite would convert the value to UTC if it had an offset.
    return _function("SUBSTR", field, 1, _length_without_fraction(field))


def sqlite_extract_year_equal(field: Term, value: int) -> Criterion:
    return _strftime("%Y", _date(field)).eq(value)


def sqlite_extract_quarter_equal(field: Term, value: int) -> Criterion:
    return ((_strftime("%m", _date(field)) + 2) / 3).eq(value)


def sqlite_extract_month_equal(field: Term, value: int) -> Criterion:
    return _strftime("%m", _date(field)).eq(value)


def sqlite_extract_week_equal(field: Term, value: int) -> Criterion:
    # The ISO week number depends on the day of the year of the Thursday in the same week.
    # "%V" would return it directly, but needs SQLite 3.46.
    thursday = _function("DATE", _date(field), "-3 days", "weekday 4")
    return ((_strftime("%j", thursday) - 1) / 7 + 1).eq(value)


def sqlite_extract_day_equal(field: Term, value: int) -> Criterion:
    return _strftime("%d", _date(field)).eq(value)


def sqlite_extract_hour_equal(field: Term, value: int) -> Criterion:
    return _strftime("%H", _without_offset(field)).eq(value)


def sqlite_extract_minute_equal(field: Term, value: int) -> Criterion:
    return _strftime("%M", _without_offset(field)).eq(value)


def sqlite_extract_second_equal(field: Term, value: int) -> Criterion:
    return _strftime("%S", _without_offset(field)).eq(value)


def sqlite_extract_microsecond_equal(field: Term, value: int) -> Criterion:
    # strftime() only supports milliseconds.
    length = _length_without_fraction(field)
    has_microsecond = _function("SUBSTR", field, length + 1, 1).eq(".")
    microsecond = Cast(_function("SUBSTR", field, length + 2, 6), SqlTypes.INTEGER)
    return Case().when(has_microsecond, microsecond).when(field.notnull(), 0).eq(value)
