from __future__ import annotations

import operator
from collections.abc import Callable, Sequence
from typing import Any

from pypika_tortoise.functions import Cast
from pypika_tortoise.terms import Criterion, Term, ValueWrapper
from pypika_tortoise.terms import Function as PypikaFunction

from tortoise.fields.data import JSON_DUMPS
from tortoise.filters import not_equal
from tortoise.query_utils import get_json_filter_operator


class JSONContains(PypikaFunction):
    def __init__(self, target: Term, candidate: Term, path: Term | None = None) -> None:
        if path is not None:
            super().__init__("JSON_CONTAINS", target, candidate, path)
        else:
            super().__init__("JSON_CONTAINS", target, candidate)


class JSONExtract(PypikaFunction):
    def __init__(self, column_name: Term, query_list: Sequence[int | str | Term]) -> None:
        query = self.make_query(query_list)
        super().__init__("JSON_EXTRACT", column_name, query)

    @classmethod
    def serialize_value(cls, value: Any) -> str:
        if isinstance(value, int):
            return f"[{value}]"
        if isinstance(value, str):
            return "." + JSON_DUMPS(value)
        return str(value)

    def make_query(self, query_list: Sequence[int | str | Term]) -> str:
        return "$" + "".join(self.serialize_value(v) for v in query_list)


def mysql_json_equal(field: Term, value: Any) -> Criterion:
    if isinstance(value, Term):
        return field.eq(value)
    # MySQL compares a JSON column with a string as a JSON string, so the value has to be parsed.
    # MariaDB has no CAST(... AS JSON), and its JSON_EXTRACT() returns reformatted text.
    return JSONExtract(field, []).eq(JSONExtract(ValueWrapper(value), []))


def mysql_json_not_equal(field: Term, value: Any) -> Criterion:
    if value is None or isinstance(value, Term):
        return not_equal(field, value)
    return not_equal(JSONExtract(field, []), JSONExtract(ValueWrapper(value), []))


def mysql_json_contains(field: Term, value: str) -> Criterion:
    return JSONContains(field, ValueWrapper(value))


def mysql_json_contained_by(field: Term, value: str) -> Criterion:
    return JSONContains(ValueWrapper(value), field)


def _mysql_json_is_null(left: Term, is_null: bool) -> Criterion:
    if is_null:
        return operator.eq(left, Cast("null", "JSON"))
    else:
        return not_equal(left, Cast("null", "JSON"))


def _mysql_json_not_is_null(left: Term, is_null: bool) -> Criterion:
    return _mysql_json_is_null(left, not is_null)


operator_keywords: dict[str, Callable[..., Criterion]] = {
    "not": not_equal,
    "isnull": _mysql_json_is_null,
    "not_isnull": _mysql_json_not_is_null,
}


def mysql_json_filter(field: Term, value: dict) -> Criterion:
    key_parts, filter_value, op = get_json_filter_operator(value, operator_keywords)
    return op(JSONExtract(field, key_parts), filter_value)
