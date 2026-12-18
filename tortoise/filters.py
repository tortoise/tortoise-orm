from __future__ import annotations

import operator
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any, TypedDict

from pypika_tortoise import SqlContext, Table
from pypika_tortoise.enums import DatePart, Dialects, Matching, SqlTypes
from pypika_tortoise.functions import Cast, Extract, Upper
from pypika_tortoise.terms import Array, BasicCriterion, Equality, Function, Term, ValueWrapper

from tortoise.contrib.postgres.fields import ArrayField, TSVectorField
from tortoise.fields import Field, JSONField
from tortoise.fields.relational import BackwardFKRelation, ManyToManyFieldInstance

if TYPE_CHECKING:  # pragma: nocoverage
    import sys

    if sys.version_info >= (3, 11):
        from typing import NotRequired
    else:
        from typing_extensions import NotRequired

    from pypika_tortoise.terms import Criterion, Term

    from tortoise.models import Model

    class CommonRelationFilter(TypedDict):
        field: str
        backward_key: NotRequired[str]
        table: NotRequired[Table]

    class FilterInfoDict(TypedDict):
        field: str
        backward_key: NotRequired[str]
        table: NotRequired[Table]
        operator: Callable
        value_encoder: NotRequired[Callable]
        source_field: NotRequired[str]
        is_tsvector: NotRequired[bool]


##############################################################################


class Like(BasicCriterion):
    """
    A Like that supports an ESCAPE clause

    :param left: The left side of the LIKE expression (field/term).
    :param right: The right side of the LIKE expression (pattern/value).
    :param alias: Optional alias for the column.
    :param escape: The escape clause to use. Defaults to " ESCAPE '\\'".
    """

    def __init__(self, left, right, alias=None, escape=" ESCAPE '\\'") -> None:
        super().__init__(Matching.like, left, right, alias=alias)
        self.escape = escape

    def get_sql(self, ctx: SqlContext):
        sql = super().get_sql(ctx.copy(with_alias=False)) + str(self.escape)
        if ctx.with_alias and self.alias:  # pragma: nocoverage
            return f'{sql} "{self.alias}"'
        return sql


def escape_like(val: str) -> str:
    return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


##############################################################################
# Encoders
# Should be type: (Any, instance: "Model", field: Field) -> type:
##############################################################################


def list_encoder(values: Iterable[Any], instance: Model, field: Field) -> list:
    """Encodes an iterable of a given field into a database-compatible format."""
    return [field.to_db_value(element, instance) for element in values]


def related_list_encoder(values: Iterable[Any], instance: Model, field: Field) -> list:
    return [
        field.to_db_value(element.pk if hasattr(element, "pk") else element, instance)
        for element in values
    ]


def bool_encoder(value: Any, instance: Model, field: Field) -> bool:
    return bool(value)


def string_encoder(value: Any, instance: Model, field: Field) -> str:
    return str(value)


def int_encoder(value: Any, instance: Model, field: Field) -> int:
    return int(value)


def json_encoder(value: Any, instance: Model, field: Field) -> dict:
    return value


def array_encoder(value: Any | Sequence[Any], instance: Model, field: Field) -> Any:
    # Casting to the exact type of the field to avoid issues with psycopg that tries
    # to use the smallest possible type which can lead to errors,
    # e.g. {1,2} will be casted to smallint[] instead of integer[].
    return Cast(Array(*value), field.get_db_field_type())


##############################################################################
# Operators
# Should be type: (field: Term, value: Any) -> Criterion:
##############################################################################


def is_in(field: Term, value: Any) -> Criterion:
    if value:
        return field.isin(value)
    # SQL has no False, so we return 1=0
    return BasicCriterion(
        Equality.eq,
        ValueWrapper(1, allow_parametrize=False),
        ValueWrapper(0, allow_parametrize=False),
    )


def not_in(field: Term, value: Any) -> Criterion:
    if value:
        return field.notin(value) | field.isnull()
    # SQL has no True, so we return 1=1
    return BasicCriterion(
        Equality.eq,
        ValueWrapper(1, allow_parametrize=False),
        ValueWrapper(1, allow_parametrize=False),
    )


def between_and(field: Term, value: tuple[Any, Any]) -> Criterion:
    return field.between(value[0], value[1])


def not_equal(field: Term, value: Any) -> Criterion:
    if value is None:
        return field.notnull()
    return field.ne(value) | field.isnull()


def is_null(field: Term, value: Any) -> Criterion:
    if value:
        return field.isnull()
    return field.notnull()


def not_null(field: Term, value: Any) -> Criterion:
    if value:
        return field.notnull()
    return field.isnull()


class _ConcatStrings(Function):
    """Concatenate strings using syntax supported by each database dialect."""

    def __init__(self, *terms: Any) -> None:
        super().__init__("CONCAT", *terms)

    def get_function_sql(self, ctx: SqlContext) -> str:
        args = [self.get_arg_sql(arg, ctx) for arg in self.args]
        dialect = ctx.dialect
        if dialect == Dialects.MYSQL:
            return f"CONCAT({','.join(args)})"
        if dialect == Dialects.MSSQL:
            return "(" + "+".join(args) + ")"
        if dialect == Dialects.POSTGRESQL:
            # Cast so that bound parameters have a known text type
            args = [f"{arg}::text" for arg in args]
        return "(" + "||".join(args) + ")"


def _like_pattern(value: Any, prefix: str = "", suffix: str = "") -> Any:
    if isinstance(value, Term):
        # Comparing against another column/expression, build the pattern in SQL.
        # Wildcards inside the referenced value are not escaped here.
        parts: list[Any] = []
        if prefix:
            parts.append(prefix)
        parts.append(Cast(value, SqlTypes.VARCHAR))
        if suffix:
            parts.append(suffix)
        return _ConcatStrings(*parts)
    return f"{prefix}{escape_like(value)}{suffix}"


def _like(field: Term, pattern: Any) -> Criterion:
    return Like(Cast(field, SqlTypes.VARCHAR), field.wrap_constant(pattern))


def _upper_like(field: Term, pattern: Any) -> Criterion:
    return Like(Upper(Cast(field, SqlTypes.VARCHAR)), field.wrap_constant(Upper(pattern)))


def contains(field: Term, value: str) -> Criterion:
    return _like(field, _like_pattern(value, "%", "%"))


def search(field: Term, value: str) -> Any:
    # will be override in each executor
    pass


def posix_regex(field: Term, value: str) -> Criterion:
    # Will be overridden in each executor
    raise NotImplementedError(
        "The posix_regex filter operator is not supported by your database backend"
    )


def insensitive_posix_regex(field: Term, value: str) -> Criterion:
    # Will be overridden in each executor
    raise NotImplementedError(
        "The insensitive_posix_regex filter operator is not supported by your database backend"
    )


def starts_with(field: Term, value: str) -> Criterion:
    return _like(field, _like_pattern(value, suffix="%"))


def ends_with(field: Term, value: str) -> Criterion:
    return _like(field, _like_pattern(value, prefix="%"))


def insensitive_exact(field: Term, value: str) -> Criterion:
    return Upper(Cast(field, SqlTypes.VARCHAR)).eq(Upper(str(value)))


def insensitive_contains(field: Term, value: str) -> Criterion:
    return _upper_like(field, _like_pattern(value, "%", "%"))


def insensitive_starts_with(field: Term, value: str) -> Criterion:
    return _upper_like(field, _like_pattern(value, suffix="%"))


def insensitive_ends_with(field: Term, value: str) -> Criterion:
    return _upper_like(field, _like_pattern(value, prefix="%"))


def extract_year_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.year, field).eq(value)


def extract_quarter_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.quarter, field).eq(value)


def extract_month_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.month, field).eq(value)


def extract_week_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.week, field).eq(value)


def extract_day_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.day, field).eq(value)


def extract_hour_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.hour, field).eq(value)


def extract_minute_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.minute, field).eq(value)


def extract_second_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.second, field).eq(value)


def extract_microsecond_equal(field: Term, value: int) -> Criterion:
    return Extract(DatePart.microsecond, field).eq(value)


def json_contains(field: Term, value: str) -> Criterion:
    raise NotImplementedError("must be overridden in each executor")


def json_contained_by(field: Term, value: str) -> Criterion:
    raise NotImplementedError("must be overridden in each executor")


def json_filter(field: Term, value: dict) -> Criterion:
    raise NotImplementedError("must be overridden in each xecutor")


def array_contains(field: Term, value: Any | Sequence[Any]) -> Criterion:
    raise NotImplementedError("must be overridden in each executor")


def array_contained_by(field: Term, value: Any | Sequence[Any]) -> Criterion:
    raise NotImplementedError("must be overridden in each executor")


def array_overlap(field: Term, value: Any | Sequence[Any]) -> Criterion:
    raise NotImplementedError("must be overridden in each executor")


def array_length(field: Term, value: int) -> Criterion:
    raise NotImplementedError("must be overridden in each executor")


##############################################################################
# Filter resolvers
##############################################################################


def get_m2m_filters(field_name: str, field: ManyToManyFieldInstance) -> dict[str, FilterInfoDict]:
    target_table_pk = field.related_model._meta.pk
    common_kwargs: CommonRelationFilter = {
        "field": field.forward_key,
        "backward_key": field.backward_key,
        "table": Table(field.through, schema=field.through_schema),
    }
    return {
        field_name: {
            **common_kwargs,
            "operator": operator.eq,
            "value_encoder": target_table_pk.to_db_value,
        },
        f"{field_name}__not": {
            **common_kwargs,
            "operator": not_equal,
            "value_encoder": target_table_pk.to_db_value,
        },
        f"{field_name}__in": {
            **common_kwargs,
            "operator": is_in,
            "value_encoder": partial(related_list_encoder, field=target_table_pk),
        },
        f"{field_name}__not_in": {
            **common_kwargs,
            "operator": not_in,
            "value_encoder": partial(related_list_encoder, field=target_table_pk),
        },
    }


def get_backward_fk_filters(
    field_name: str, field: BackwardFKRelation
) -> dict[str, FilterInfoDict]:
    target_table_pk = field.related_model._meta.pk
    common_kwargs: CommonRelationFilter = {
        "field": field.related_model._meta.db_pk_column,
        "backward_key": field.relation_source_field,
        "table": Table(field.related_model._meta.db_table),
    }
    return {
        field_name: {
            **common_kwargs,
            "operator": operator.eq,
            "value_encoder": target_table_pk.to_db_value,
        },
        f"{field_name}__not": {
            **common_kwargs,
            "operator": not_equal,
            "value_encoder": target_table_pk.to_db_value,
        },
        f"{field_name}__in": {
            **common_kwargs,
            "operator": is_in,
            "value_encoder": partial(related_list_encoder, field=target_table_pk),
        },
        f"{field_name}__not_in": {
            **common_kwargs,
            "operator": not_in,
            "value_encoder": partial(related_list_encoder, field=target_table_pk),
        },
        f"{field_name}__isnull": {
            **common_kwargs,
            "operator": is_null,
        },
        f"{field_name}__not_isnull": {
            **common_kwargs,
            "operator": not_null,
        },
    }


def get_json_filter(field_name: str, source_field: str) -> dict[str, FilterInfoDict]:
    return {
        field_name: {
            "field": field_name,
            "source_field": source_field,
            "operator": operator.eq,
        },
        f"{field_name}__not": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_equal,
        },
        f"{field_name}__isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__contains": {
            "field": field_name,
            "source_field": source_field,
            "operator": json_contains,
        },
        f"{field_name}__contained_by": {
            "field": field_name,
            "source_field": source_field,
            "operator": json_contained_by,
        },
        f"{field_name}__filter": {
            "field": field_name,
            "source_field": source_field,
            "operator": json_filter,
            "value_encoder": json_encoder,
        },
    }


def get_array_filter(
    field_name: str, source_field: str, field: ArrayField
) -> dict[str, FilterInfoDict]:
    return {
        field_name: {
            "field": field_name,
            "source_field": source_field,
            "operator": operator.eq,
            "value_encoder": array_encoder,
        },
        f"{field_name}__not": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_equal,
            "value_encoder": array_encoder,
        },
        f"{field_name}__isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__contains": {
            "field": field_name,
            "source_field": source_field,
            "operator": array_contains,
            "value_encoder": array_encoder,
        },
        f"{field_name}__contained_by": {
            "field": field_name,
            "source_field": source_field,
            "operator": array_contained_by,
            "value_encoder": array_encoder,
        },
        f"{field_name}__overlap": {
            "field": field_name,
            "source_field": source_field,
            "operator": array_overlap,
            "value_encoder": array_encoder,
        },
        f"{field_name}__len": {
            "field": field_name,
            "source_field": source_field,
            "operator": array_length,
            "value_encoder": int_encoder,
        },
    }


def get_filters_for_field(
    field_name: str, field: Field | None, source_field: str
) -> dict[str, FilterInfoDict]:
    if field is not None:
        if isinstance(field, ManyToManyFieldInstance):
            return get_m2m_filters(field_name, field)
        if isinstance(field, BackwardFKRelation):
            return get_backward_fk_filters(field_name, field)
        if isinstance(field, JSONField):
            return get_json_filter(field_name, source_field)
        if isinstance(field, ArrayField):
            return get_array_filter(field_name, source_field, field)

    actual_field_name = field_name
    if field_name == "pk" and field:
        actual_field_name = field.model_field_name
    return {
        field_name: {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": operator.eq,
        },
        f"{field_name}__not": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": not_equal,
        },
        f"{field_name}__in": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": is_in,
            "value_encoder": list_encoder,
        },
        f"{field_name}__not_in": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": not_in,
            "value_encoder": list_encoder,
        },
        f"{field_name}__isnull": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__gte": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": operator.ge,
        },
        f"{field_name}__lte": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": operator.le,
        },
        f"{field_name}__gt": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": operator.gt,
        },
        f"{field_name}__lt": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": operator.lt,
        },
        f"{field_name}__range": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": between_and,
            "value_encoder": list_encoder,
        },
        f"{field_name}__contains": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": contains,
            "value_encoder": string_encoder,
        },
        f"{field_name}__startswith": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": starts_with,
            "value_encoder": string_encoder,
        },
        f"{field_name}__search": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": search,
            "value_encoder": string_encoder,
            "is_tsvector": isinstance(field, TSVectorField) if field else False,
        },
        f"{field_name}__endswith": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": ends_with,
            "value_encoder": string_encoder,
        },
        f"{field_name}__iexact": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": insensitive_exact,
            "value_encoder": string_encoder,
        },
        f"{field_name}__icontains": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": insensitive_contains,
            "value_encoder": string_encoder,
        },
        f"{field_name}__istartswith": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": insensitive_starts_with,
            "value_encoder": string_encoder,
        },
        f"{field_name}__iendswith": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": insensitive_ends_with,
            "value_encoder": string_encoder,
        },
        f"{field_name}__posix_regex": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": posix_regex,
            "value_encoder": string_encoder,
        },
        f"{field_name}__iposix_regex": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": insensitive_posix_regex,
            "value_encoder": string_encoder,
        },
        f"{field_name}__year": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_year_equal,
        },
        f"{field_name}__quarter": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_quarter_equal,
        },
        f"{field_name}__month": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_month_equal,
        },
        f"{field_name}__week": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_week_equal,
        },
        f"{field_name}__day": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_day_equal,
        },
        f"{field_name}__hour": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_hour_equal,
        },
        f"{field_name}__minute": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_minute_equal,
        },
        f"{field_name}__second": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_second_equal,
        },
        f"{field_name}__microsecond": {
            "field": actual_field_name,
            "source_field": source_field,
            "operator": extract_microsecond_equal,
        },
    }
