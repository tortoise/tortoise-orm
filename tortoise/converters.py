from __future__ import annotations

import datetime
import time
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

_escape_table = [chr(x) for x in range(128)]
_escape_table[0] = "\\0"
_escape_table[ord("\\")] = "\\\\"
_escape_table[ord("\n")] = "\\n"
_escape_table[ord("\r")] = "\\r"
_escape_table[ord("\032")] = "\\Z"
_escape_table[ord('"')] = '\\"'
_escape_table[ord("'")] = "\\'"


def _escape_unicode(value: str, mapping=None) -> str:
    """escapes *value* without adding quote.

    Value should be unicode
    """
    return value.translate(_escape_table)


escape_string = _escape_unicode


def escape_item(val: Any, mapping=None) -> str:
    if isinstance(val, str):
        # String items are rendered as double-quoted elements of an array
        # literal inside a single-quoted SQL string (see escape_sequence),
        # so two escaping layers apply, in this order:
        # 1. backslashes and double quotes are backslash-escaped for the
        #    PostgreSQL array parser, which treats them specially inside
        #    double-quoted elements;
        # 2. single quotes are doubled for the surrounding SQL string
        #    literal.
        # See https://www.postgresql.org/docs/current/arrays.html#ARRAYS-INPUT
        escaped = val.translate(str.maketrans({"\\": "\\\\", '"': '\\"', "'": "''"}))
        return f'"{escaped}"'

    if mapping is None:
        mapping = encoders

    encoder = mapping.get(type(val))

    # Fallback to default when no encoder found
    if not encoder:
        try:
            encoder = mapping[str]
        except KeyError as exc:
            raise TypeError("no default type converter defined") from exc

    val = encoder(val, mapping)  # type:ignore[operator]
    # escape_dict is registered for dict, but dict values are serialized by
    # JSONField before reaching SQL literal generation. Preserve the str contract.
    return cast(str, val)


def escape_dict(val: dict, mapping=None) -> dict:
    n = {}
    for k, v in val.items():
        quoted = escape_item(v, mapping)
        n[k] = quoted
    return n


def escape_sequence(val: Sequence, mapping=None) -> str:
    n = []
    for item in val:
        quoted = escape_item(item, mapping)
        n.append(quoted)
    return "'{" + ",".join(n) + "}'"


def escape_set(val: set, mapping=None) -> str:
    return ",".join([escape_item(x, mapping) for x in val])


def escape_bool(value: bool, mapping=None) -> str:
    return str(int(value))


def escape_object(value: Any, mapping=None) -> str:
    return str(value)


def escape_int(value: int, mapping=None) -> str:
    return str(value)


def escape_float(value: float, mapping=None) -> str:
    return f"{value:.15g}"


def escape_unicode(value: str, mapping=None) -> str:
    return f"'{_escape_unicode(value)}'"


def escape_str(value: str, mapping=None) -> str:
    return f"'{escape_string(str(value), mapping)}'"


def escape_None(value: None, mapping=None) -> str:
    return "NULL"


def _format_quotes(value: Any, *, quote: str = "'") -> str:
    return f"{quote}{value}{quote}"


def _format_timedelta(obj: timedelta) -> str:
    minutes, seconds = divmod(obj.seconds, 60)
    hours, minutes = divmod(minutes, 60)
    hours += obj.days * 24
    value = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    if ms := obj.microseconds:
        value += f".{ms:06d}"
    return value


def escape_timedelta(obj: timedelta, mapping=None) -> str:
    # A negative timedelta keeps its sign in ``days`` only (seconds and
    # microseconds are always non-negative), so format the absolute value
    # and prepend the sign instead of splitting the normalized fields.
    sign = ""
    if obj < timedelta(0):
        sign = "-"
        obj = -obj
    value = sign + _format_timedelta(obj)
    return _format_quotes(value)


def escape_time(obj: datetime.time | datetime.datetime, mapping=None) -> str:
    value = f"{obj.hour:02}:{obj.minute:02}:{obj.second:02}"
    if ms := obj.microsecond:
        value += f".{ms:06d}"
    return _format_quotes(value)


def escape_datetime(obj: datetime.datetime, mapping=None) -> str:
    return f"'{obj.isoformat()}'"


def escape_date(obj: datetime.date, mapping=None) -> str:
    fmt = "'{0.year:04}-{0.month:02}-{0.day:02}'"
    return fmt.format(obj)


def escape_struct_time(obj: time.struct_time, mapping=None) -> str:
    return escape_datetime(datetime.datetime(*obj[:6]))


encoders = {
    bool: escape_bool,
    int: escape_int,
    float: escape_float,
    str: escape_str,
    tuple: escape_sequence,
    list: escape_sequence,
    set: escape_sequence,
    frozenset: escape_sequence,
    dict: escape_dict,
    type(None): escape_None,
    datetime.date: escape_date,
    datetime.datetime: escape_datetime,
    datetime.timedelta: escape_timedelta,
    datetime.time: escape_time,
    time.struct_time: escape_struct_time,
    Decimal: escape_object,
}
