from __future__ import annotations

import types
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Collection, Generator, Iterable, Sequence
from copy import copy
from typing import TYPE_CHECKING, Any, Generic, Literal, Protocol, TypeVar, cast, overload

from pypika_tortoise import JoinType, Order, Table
from pypika_tortoise.analytics import Count
from pypika_tortoise.functions import Cast
from pypika_tortoise.functions import Count as DistinctCount
from pypika_tortoise.queries import QueryBuilder, _SetOperation
from pypika_tortoise.terms import Case, Field, Function, Star, Term, Tuple, ValueWrapper

from tortoise.backends.base.client import BaseDBAsyncClient, Capabilities
from tortoise.exceptions import (
    DoesNotExist,
    FieldError,
    IntegrityError,
    MultipleObjectsReturned,
    OperationalError,
    ParamsError,
    UnSupportedError,
)
from tortoise.expressions import (
    Aggregate,
    Expression,
    Q,
    RawSQL,
    ResolveContext,
    ResolveResult,
    Value,
)
from tortoise.fields.base import DatabaseDefault
from tortoise.fields.relational import (
    ForeignKeyFieldInstance,
    OneToOneFieldInstance,
    RelationalField,
)
from tortoise.query_utils import (
    MAX_IDENTIFIER_BYTES,
    Prefetch,
    QueryModifier,
    TableCriterionTuple,
    expand_lookup_expression,
    get_joins_for_related_field,
    truncate_identifier,
)
from tortoise.router import router
from tortoise.utils import chunk

# Empty placeholder - Should never be edited.

QUERY: QueryBuilder = QueryBuilder()

if TYPE_CHECKING:  # pragma: nocoverage
    # TypeVar defaults (PEP 696) are only needed by type checkers, so
    # ``ValuesListQuery[X]`` keeps meaning a query that is not flat.
    from typing_extensions import TypeVar as _TypeVarWithDefault

    from .backends.base.executor import BaseExecutor
    from .filters import FilterInfoDict
    from .models import Model

    FLAT = _TypeVarWithDefault("FLAT", bound=bool, default=Literal[False])
else:
    FLAT = TypeVar("FLAT", bound=bool)

MODEL = TypeVar("MODEL", bound="Model")
PRIMARY_KEY = TypeVar("PRIMARY_KEY")
T_co = TypeVar("T_co", covariant=True)
SINGLE = TypeVar("SINGLE", bound=bool)

# SQLite and MySQL need a LIMIT before OFFSET, so this stands for "all rows" there.
# It is the largest value that both accept.
NO_LIMIT = 2**63 - 1


class QuerySetSingle(Protocol[T_co]):
    """
    Awaiting on this will resolve a single instance of the Model object, and not a sequence.
    """

    # pylint: disable=W0104
    def __await__(self) -> Generator[Any, None, T_co]: ...  # pragma: nocoverage

    def sql(self, params_inline: bool = False) -> str: ...  # pragma: nocoverage

    def prefetch_related(
        self, *args: str | Prefetch
    ) -> QuerySetSingle[T_co]: ...  # pragma: nocoverage

    def select_related(self, *args: str) -> QuerySetSingle[T_co]: ...  # pragma: nocoverage

    def annotate(
        self, **kwargs: Expression | Term
    ) -> QuerySetSingle[T_co]: ...  # pragma: nocoverage

    def only(self, *fields_for_select: str) -> QuerySetSingle[T_co]: ...  # pragma: nocoverage

    @overload
    def values_list(
        self, *fields_: str, flat: Literal[False] = False
    ) -> ValuesListQuery[Literal[True], Literal[False]]: ...

    @overload
    def values_list(
        self, *fields_: str, flat: Literal[True]
    ) -> ValuesListQuery[Literal[True], Literal[True]]: ...

    @overload
    def values_list(self, *fields_: str, flat: bool) -> ValuesListQuery[Literal[True], bool]: ...

    def values_list(
        self, *fields_: str, flat: bool = False
    ) -> ValuesListQuery[Literal[True], Any]: ...  # pragma: nocoverage

    def values(
        self, *args: str, **kwargs: str
    ) -> ValuesQuery[Literal[True]]: ...  # pragma: nocoverage


class _ChooseDBMixin(Generic[MODEL]):
    _db: BaseDBAsyncClient | None
    model: type[MODEL]

    def _choose_db(self, for_write: bool = False) -> BaseDBAsyncClient:
        """
        Return the connection that will be used if this query is executed now.

        :return: BaseDBAsyncClient:
        """
        if self._db:
            return self._db
        db = router.db_for_write(self.model) if for_write else router.db_for_read(self.model)
        return db or self.model._meta.db

    def _choose_db_if_not_chosen(self, for_write: bool = False) -> None:
        if self._db is None:
            self._db = self._choose_db(for_write)


class AwaitableQuery(_ChooseDBMixin[MODEL], Generic[MODEL]):
    __slots__ = (
        "_annotations",
        "_capabilities",
        "_custom_filters",
        "_db",
        "_joined_tables",
        "_q_objects",
        "model",
        "query",
    )

    def __init__(self, model: type[MODEL]) -> None:
        self._joined_tables: list[Table] = []
        self.model: type[MODEL] = model
        self.query: QueryBuilder = QUERY
        self._db: BaseDBAsyncClient = None  # type: ignore
        self._capabilities: Capabilities | None = None
        self._annotations: dict[str, Expression | Term] = {}
        self._custom_filters: dict[str, FilterInfoDict] = {}
        self._q_objects: list[Q] = []

    @property
    def capabilities(self) -> Capabilities:
        if self._capabilities is None:
            self._capabilities = self.model._meta.db.capabilities
        return self._capabilities

    @capabilities.setter
    def capabilities(self, value: Capabilities) -> None:
        self._capabilities = value

    def resolve_filters(self, fields_for_select: Collection[str] | None = None) -> None:
        """Builds the common filters for a QuerySet."""
        has_aggregate = self._resolve_annotate(fields_for_select)

        modifier = QueryModifier()
        for node in self._q_objects:
            modifier &= node.resolve(
                ResolveContext(
                    model=self.model,
                    table=self.model._meta.basetable,
                    annotations=self._annotations,
                    custom_filters=self._custom_filters,
                )
            )

        for join in modifier.joins:
            if join[0] not in self._joined_tables:
                self.query = self.query.join(join[0], how=JoinType.left_outer).on(join[1])
                self._joined_tables.append(join[0])

        self.query._havings = modifier.having_criterion
        self.query._wheres = modifier.where_criterion

        if has_aggregate and (self._joined_tables or self.query._havings or self.query._orderbys):
            self.query = self.query.groupby(
                *[self.model._meta.basetable[field] for field in self.model._meta.db_fields]
            )

    def _pk_in_subquery(self, table: Table) -> Term:
        """Build ``pk IN (SELECT "_t".pk FROM (SELECT pk ...) AS "_t")`` from the current
        filter-resolved select query.

        Filters on related fields add JOINs to the query, but most backends do not allow
        JOINs in DELETE/UPDATE statements, so the target rows are selected by primary key
        in a subquery instead.
        """
        pk_cols = [
            table[self.model._meta.fields_db_projection[name]]
            for name, field in self.model._meta.fields_map.items()
            if field.pk
        ]
        inner = copy(self.query)
        inner._selects = list(pk_cols)
        alias = "_t"
        wrapped = self.model._meta.db.query_class.from_(inner.as_(alias)).select(
            *[Table(alias)[col.name] for col in pk_cols]
        )
        if len(pk_cols) == 1:
            return pk_cols[0].isin(wrapped)
        return Tuple(*pk_cols).isin(wrapped)

    def _join_table_by_field(
        self, table: Table, related_field_name: str, related_field: RelationalField
    ) -> Table:
        joins = get_joins_for_related_field(table, related_field, related_field_name)
        for join in joins:
            self._join_table(join)
        return joins[-1][0]

    def _join_table(self, table_criterio_tuple: TableCriterionTuple) -> None:
        if table_criterio_tuple[0] not in self._joined_tables:
            self.query = self.query.join(table_criterio_tuple[0], how=JoinType.left_outer).on(
                table_criterio_tuple[1]
            )
            self._joined_tables.append(table_criterio_tuple[0])

    @staticmethod
    def _resolve_ordering_string(ordering: str, reverse: bool = False) -> tuple[str, Order]:
        order_type = Order.asc
        if ordering[0] == "-":
            field_name = ordering[1:]
            order_type = Order.desc
        else:
            field_name = ordering

        if reverse:
            order_type = Order.desc if order_type == Order.asc else Order.asc

        return field_name, order_type

    def resolve_ordering(
        self,
        model: type[Model],
        table: Table,
        orderings: Collection[tuple[str, str | Order]],
        annotations: dict[str, Term | Expression],
        fields_for_select: Collection[str] | None = None,
    ) -> None:
        """
        Applies standard ordering to QuerySet.

        :param model: The Model this queryset is based on.
        :param table: ``pypika_tortoise.Table`` to keep track of the virtual SQL table
            (to allow self referential joins)
        :param orderings: What columns/order to order by
        :param annotations:  Annotations that may be ordered on
        :param fields_for_select: Contains fields that are selected in the SELECT clause if
            .only(), .values() or .values_list() are used.

        :raises FieldError: If a field provided does not exist in model.
        """
        # Do not apply default ordering for annotated queries to not mess them up
        if not orderings and self.model._meta.ordering and not annotations:
            orderings = self.model._meta.ordering

        for ordering in orderings:
            field_name = ordering[0]
            if field_name in model._meta.fetch_fields:
                raise FieldError(
                    "Filtering by relation is not possible. Filter by nested field of related model"
                )

            related_field_name, __, forwarded = field_name.partition("__")
            if related_field_name in model._meta.fetch_fields:
                related_field = cast(RelationalField, model._meta.fields_map[related_field_name])
                related_table = self._join_table_by_field(table, related_field_name, related_field)
                self.resolve_ordering(
                    related_field.related_model,
                    related_table,
                    [(forwarded, ordering[1])],
                    {},
                )
            elif field_name in annotations:
                term: Term
                if not fields_for_select or field_name in fields_for_select:
                    # The annotation is `SELECT`ed, we can just reference it in the following cases:
                    # - Empty fields_for_select means that all columns and annotations are selected,
                    #   hence we can reference the annotation.
                    # - The annotation is in fields_for_select, hence we can reference it.
                    term = Field(field_name)
                else:
                    # The annotation is not in SELECT, resolve it
                    annotation = annotations[field_name]
                    if isinstance(annotation, Term):
                        term = annotation
                    else:
                        term = annotation.resolve(
                            ResolveContext(
                                model=self.model,
                                table=table,
                                annotations=annotations,
                                custom_filters={},
                            )
                        ).term
                self.query = self.query.orderby(term, order=ordering[1])
            else:
                field_object = model._meta.fields_map.get(field_name)

                if not field_object:
                    raise FieldError(f"Unknown field {field_name} for model {model.__name__}")
                field_name = field_object.source_field or field_name
                field = table[field_name]

                func = field_object.get_for_dialect(
                    model._meta.db.capabilities.dialect, "function_cast"
                )
                if func:
                    field = func(field_object, field)

                self.query = self.query.orderby(field, order=ordering[1])

    def _resolve_annotate(self, fields_for_select: Collection[str] | None = None) -> bool:
        if not self._annotations:
            return False

        annotation_info: dict[str, ResolveResult] = {}
        for key, annotation in self._annotations.items():
            if isinstance(annotation, Term):
                annotation_info[key] = ResolveResult(term=annotation)
            else:
                annotation_info[key] = annotation.resolve(
                    ResolveContext(
                        model=self.model,
                        table=self.model._meta.basetable,
                        annotations=self._annotations,
                        custom_filters=self._custom_filters,
                    )
                )

        for key, info in annotation_info.items():
            for join in info.joins:
                self._join_table(join)
            if key in self._annotations and (fields_for_select is None or key in fields_for_select):
                self.query._select_other(info.term.as_(key))  # type:ignore[arg-type]

        return any(info.term.is_aggregate for info in annotation_info.values())

    def sql(self, params_inline: bool = False) -> str:
        """
        Returns the SQL query that will be executed. By default, it will return the query with
        placeholders, but if you set `params_inline=True`, it will inline the parameters.

        :param params_inline: Whether to inline the parameters
        """
        self._choose_db_if_not_chosen()

        self._make_query()
        if params_inline:
            sql = self.query.get_sql()
        else:
            sql, _ = self.query.get_parameterized_sql()
        return sql

    def _make_query(self) -> None:
        raise NotImplementedError()  # pragma: nocoverage

    async def _execute(self) -> Any:
        raise NotImplementedError()  # pragma: nocoverage


class QuerySet(AwaitableQuery[MODEL]):
    __slots__ = (
        "_db",
        "_distinct",
        "_fields_for_select",
        "_filter_kwargs",
        "_force_indexes",
        "_group_bys",
        "_having",
        "_limit",
        "_offset",
        "_orderings",
        "_prefetch_map",
        "_prefetch_queries",
        "_raise_does_not_exist",
        "_related_alias_map",
        "_select_for_update",
        "_select_for_update_no_key",
        "_select_for_update_nowait",
        "_select_for_update_of",
        "_select_for_update_skip_locked",
        "_select_related",
        "_select_related_idx",
        "_single",
        "_use_indexes",
        "fields",
    )

    def __init__(self, model: type[MODEL]) -> None:
        super().__init__(model)
        self.fields: set[str] = model._meta.db_fields
        self._prefetch_map: dict[str, set[str | Prefetch]] = {}
        self._prefetch_queries: dict[str, list[tuple[str | None, QuerySet]]] = {}
        self._single: bool = False
        self._raise_does_not_exist: bool = False
        self._limit: int | None = None
        self._offset: int | None = None
        self._filter_kwargs: dict[str, Any] = {}
        self._orderings: list[tuple[str, Any]] = []
        self._distinct: bool = False
        self._having: dict[str, Any] = {}
        self._fields_for_select: tuple[str, ...] = ()
        self._group_bys: tuple[str, ...] = ()
        self._select_for_update: bool = False
        self._select_for_update_nowait: bool = False
        self._select_for_update_skip_locked: bool = False
        self._select_for_update_of: set[str] = set()
        self._select_for_update_no_key: bool = False
        self._select_related: set[str] = set()
        self._select_related_idx: list[
            tuple[type[Model], int, Table | str, type[Model], Iterable[str | None]]
        ] = []  # format with: model,idx,model_name,parent_model
        self._related_alias_map: dict[str, str] = {}
        self._force_indexes: set[str] = set()
        self._use_indexes: set[str] = set()

    def _clone(self) -> QuerySet[MODEL]:
        cls = self.__class__
        queryset = cls.__new__(cls)
        queryset.fields = self.fields
        queryset.model = self.model
        queryset.query = self.query
        queryset.capabilities = self.capabilities
        queryset._prefetch_map = copy(self._prefetch_map)
        queryset._prefetch_queries = {
            field: list(queries) for field, queries in self._prefetch_queries.items()
        }
        queryset._single = self._single
        queryset._raise_does_not_exist = self._raise_does_not_exist
        queryset._db = self._db
        queryset._limit = self._limit
        queryset._offset = self._offset
        queryset._fields_for_select = self._fields_for_select
        queryset._filter_kwargs = copy(self._filter_kwargs)
        queryset._orderings = copy(self._orderings)
        queryset._joined_tables = copy(self._joined_tables)
        queryset._q_objects = copy(self._q_objects)
        queryset._distinct = self._distinct
        queryset._annotations = copy(self._annotations)
        queryset._having = copy(self._having)
        queryset._custom_filters = copy(self._custom_filters)
        queryset._group_bys = copy(self._group_bys)
        queryset._select_for_update = self._select_for_update
        queryset._select_for_update_nowait = self._select_for_update_nowait
        queryset._select_for_update_skip_locked = self._select_for_update_skip_locked
        queryset._select_for_update_of = self._select_for_update_of
        queryset._select_for_update_no_key = self._select_for_update_no_key
        queryset._select_related = self._select_related
        queryset._select_related_idx = self._select_related_idx
        queryset._related_alias_map = copy(self._related_alias_map)
        queryset._force_indexes = self._force_indexes
        queryset._use_indexes = self._use_indexes
        return queryset

    def _filter_or_exclude(self, *args: Q, negate: bool, **kwargs: Any) -> QuerySet[MODEL]:
        queryset = self._clone()
        for arg in args:
            if not isinstance(arg, Q):
                raise TypeError("expected Q objects as args")
            queryset._q_objects.append(~arg if negate else arg)

        for key, value in kwargs.items():
            q = Q(**{key: value})
            queryset._q_objects.append(~q if negate else q)

        return queryset

    def filter(self, *args: Q, **kwargs: Any) -> QuerySet[MODEL]:
        """
        Filters QuerySet by given kwargs. You can filter by related objects like this:

        .. code-block:: python3

            Team.filter(events__tournament__name='Test')

        You can also pass Q objects to filters as args.
        """
        return self._filter_or_exclude(*args, negate=False, **kwargs)

    def exclude(self, *args: Q, **kwargs: Any) -> QuerySet[MODEL]:
        """
        Same as .filter(), but with appends all args with NOT
        """
        return self._filter_or_exclude(*args, negate=True, **kwargs)

    def _parse_orderings(
        self, orderings: tuple[str, ...], reverse=False
    ) -> list[tuple[str, Order]]:
        """
        Convert ordering from strings to standard items for queryset.

        :param orderings: What columns/order to order by
        :param reverse:  Whether reverse order
        :return: standard ordering for QuerySet.
        """
        new_ordering = []
        for ordering in orderings:
            field_name, order_type = self._resolve_ordering_string(ordering, reverse=reverse)

            if not (
                field_name.split("__")[0] in self.model._meta.fields
                or field_name in self._annotations
            ):
                raise FieldError(f"Unknown field {field_name} for model {self.model.__name__}")
            new_ordering.append((field_name, order_type))
        return new_ordering

    def order_by(self, *orderings: str) -> QuerySet[MODEL]:
        """
        Accept args to filter by in format like this:

        .. code-block:: python3

            .order_by('name', '-tournament__name')

        Supports ordering by related models too.
        A '-' before the name will result in descending sort order, default is ascending.

        :raises FieldError: If unknown field has been provided.
        """
        queryset = self._clone()
        queryset._orderings = self._parse_orderings(orderings)
        return queryset

    def _as_single(self) -> QuerySetSingle[MODEL | None]:
        self._single = True
        self._limit = 1
        return cast(QuerySetSingle[MODEL | None], self)

    def latest(self, *orderings: str) -> QuerySetSingle[MODEL | None]:
        """
        Returns the most recent object by ordering descending on the providers fields.

        :params orderings: Fields to order by.

        :raises FieldError: If unknown or no fields has been provided.
        """
        if not orderings:
            raise FieldError("No fields passed")
        queryset = self._clone()
        queryset._orderings = self._parse_orderings(orderings, reverse=True)
        return queryset._as_single()

    def earliest(self, *orderings: str) -> QuerySetSingle[MODEL | None]:
        """
        Returns the earliest object by ordering ascending on the specified field.

        :params orderings: Fields to order by.

        :raises FieldError: If unknown or no fields has been provided.
        """
        if not orderings:
            raise FieldError("No fields passed")
        queryset = self._clone()
        queryset._orderings = self._parse_orderings(orderings)
        return queryset._as_single()

    def limit(self, limit: int) -> QuerySet[MODEL]:
        """
        Limits QuerySet to given length.

        :raises ParamsError: Limit should be non-negative number.
        """
        if limit < 0:
            raise ParamsError("Limit should be non-negative number")

        queryset = self._clone()
        queryset._limit = limit
        return queryset

    def offset(self, offset: int) -> QuerySet[MODEL]:
        """
        Query offset for QuerySet.

        :raises ParamsError: Offset should be non-negative number.
        """
        if offset < 0:
            raise ParamsError("Offset should be non-negative number")

        queryset = self._clone()
        queryset._offset = offset
        if self.capabilities.requires_limit and queryset._limit is None:
            queryset._limit = NO_LIMIT
        return queryset

    def __getitem__(self, key: slice) -> QuerySet[MODEL]:
        """
        Query offset and limit for Queryset.

        :raises ParamsError: QuerySet indices must be slices.

        :raises ParamsError: Slice steps should be 1 or None.

        :raises ParamsError: Slice start should be non-negative number or None.

        :raises ParamsError: Slice stop should be non-negative number greater that slice start,
        or None.
        """
        if not isinstance(key, slice):
            if isinstance(key, int):  # type: ignore[unreachable]
                raise ParamsError(
                    "QuerySet indices must be slices, not integers. "
                    "QuerySets are lazy and do not support random access. "
                    "Use await queryset.first(), await queryset.offset(n).first(), "
                    "or await queryset.all() and index the returned list."
                )
            raise ParamsError("QuerySet indices must be slices.")

        if not (key.step is None or (isinstance(key.step, int) and key.step == 1)):
            raise ParamsError("Slice steps should be 1 or None.")

        start = key.start if key.start is not None else 0

        if not isinstance(start, int) or start < 0:
            raise ParamsError("Slice start should be non-negative number or None.")
        if key.stop is not None and (not isinstance(key.stop, int) or key.stop <= start):
            raise ParamsError(
                "Slice stop should be non-negative number greater that slice start, or None.",
            )

        queryset = self.offset(start)
        if key.stop:
            queryset = queryset.limit(key.stop - start)
        return queryset

    def distinct(self) -> QuerySet[MODEL]:
        """
        Make QuerySet distinct.

        Only makes sense in combination with a ``.values()`` or ``.values_list()`` as it
        precedes all the fetched fields with a distinct.
        """
        queryset = self._clone()
        queryset._distinct = True
        return queryset

    def union(self, *other_qs: QuerySet[Any], all: bool = False) -> UnionQuery[MODEL]:
        """
        Return the union of QuerySets.

        :param other_qs: Another QuerySet(s) to union with.
        :return: A new UnionQuery representing the union of both QuerySets.
        """
        return UnionQuery(self.model, self._db, self, *other_qs, all=all)  # type: ignore[arg-type]

    def select_for_update(
        self,
        nowait: bool = False,
        skip_locked: bool = False,
        of: tuple[str, ...] = (),
        no_key: bool = False,
    ) -> QuerySet[MODEL]:
        """
        Make QuerySet select for update.

        Returns a queryset that will lock rows until the end of the transaction,
        generating a SELECT ... FOR UPDATE SQL statement on supported databases.

        :param nowait:
            If `True`, raise an error if the lock cannot be obtained immediately.
        :param skip_locked:
            If `True`, skip rows that are already locked by other transactions instead of waiting.
        :param of:
            Specify the tables to lock when dealing with multiple related tables, e.g. when using `select_related`.
            Provide a tuple of table names to indicate which tables' rows should be locked. By default, all fetched
            rows are locked.
        :param no_key:
            If `True`, use the lower SELECT ... FOR NO KEY UPDATE lock strength on PostgreSQL to allow creating or
            deleting rows in other tables that reference the locked rows via foreign keys. The parameter is ignored
            on other backends.
        """
        if self.capabilities.support_for_update:
            queryset = self._clone()
            queryset._select_for_update = True
            queryset._select_for_update_nowait = nowait
            queryset._select_for_update_skip_locked = skip_locked
            queryset._select_for_update_of = set(of)
            queryset._select_for_update_no_key = (
                no_key and self.capabilities.support_for_no_key_update
            )
            return queryset
        return self

    def annotate(self, **kwargs: Expression | Term) -> QuerySet[MODEL]:
        """
        Annotate result with aggregation or function result.

        :raises TypeError: Value of kwarg is expected to be a ``Function`` instance.
        """
        from tortoise.models import get_filters_for_field

        queryset = self._clone()
        for key, annotation in kwargs.items():
            # if not isinstance(annotation, (Function, Term)):
            #     raise TypeError("value is expected to be Function/Term instance")
            queryset._annotations[key] = annotation
            queryset._custom_filters.update(get_filters_for_field(key, None, key))
        return queryset

    def group_by(self, *fields: str) -> QuerySet[MODEL]:
        """
        Make QuerySet returns list of dict or tuple with group by.

        Must call before .values() or .values_list()
        """
        queryset = self._clone()
        queryset._group_bys = fields
        return queryset

    @overload
    def values_list(
        self, *fields_: str, flat: Literal[False] = False
    ) -> ValuesListQuery[Literal[False], Literal[False]]: ...

    @overload
    def values_list(
        self, *fields_: str, flat: Literal[True]
    ) -> ValuesListQuery[Literal[False], Literal[True]]: ...

    @overload
    def values_list(self, *fields_: str, flat: bool) -> ValuesListQuery[Literal[False], bool]: ...

    def values_list(
        self, *fields_: str, flat: bool = False
    ) -> ValuesListQuery[Literal[False], Any]:
        """
        Make QuerySet returns list of tuples for given args instead of objects.

        If call after `.get()`, `.get_or_none()` or `.first()` return tuples for given args instead of object.

        If ```flat=True`` and only one arg is passed can return flat list or just scalar.

        If no arguments are passed it will default to a tuple containing all fields
        in order of declaration.
        """
        if self._fields_for_select:
            raise ValueError(".values_list() cannot be used with .only()")

        fields_for_select_list = fields_ or [
            field
            for field in self.model._meta.fields_map
            if field in self.model._meta.fields_db_projection
        ] + list(self._annotations.keys())
        return ValuesListQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            single=self._single,
            raise_does_not_exist=self._raise_does_not_exist,
            flat=flat,
            fields_for_select_list=fields_for_select_list,
            distinct=self._distinct,
            limit=self._limit,
            offset=self._offset,
            orderings=self._orderings,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            group_bys=self._group_bys,
            force_indexes=self._force_indexes,
            use_indexes=self._use_indexes,
        )

    def values(self, *args: str, **kwargs: str) -> ValuesQuery[Literal[False]]:
        """
        Make QuerySet return dicts instead of objects.

        If called after `.get()`, `.get_or_none()` or `.first()`, returns a dict instead of an object.

        You can specify which fields to include by:
        - Passing field names as positional arguments
        - Using kwargs in the format `field_name='name_in_dict'` to customize the keys in the resulting dict

        If no arguments are passed, it will default to a dict containing all fields.

        :raises FieldError: If duplicate key has been provided.
        """
        if self._fields_for_select:
            raise ValueError(".values() cannot be used with .only()")

        if args or kwargs:
            fields_for_select: dict[str, str] = {}
            for field in args:
                if field in fields_for_select:
                    raise FieldError(f"Duplicate key {field}")
                fields_for_select[field] = field

            for return_as, field in kwargs.items():
                if return_as in fields_for_select:
                    raise FieldError(f"Duplicate key {return_as}")
                fields_for_select[return_as] = field
        else:
            _fields = [
                field
                for field in self.model._meta.fields_map
                if field in self.model._meta.fields_db_projection
            ] + list(self._annotations.keys())

            fields_for_select = {field: field for field in _fields}

        return ValuesQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            single=self._single,
            raise_does_not_exist=self._raise_does_not_exist,
            fields_for_select=fields_for_select,
            distinct=self._distinct,
            limit=self._limit,
            offset=self._offset,
            orderings=self._orderings,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            group_bys=self._group_bys,
            force_indexes=self._force_indexes,
            use_indexes=self._use_indexes,
        )

    def delete(self) -> DeleteQuery:
        """
        Delete all objects in QuerySet.
        """
        return DeleteQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            limit=self._limit,
            orderings=self._orderings,
        )

    def update(self, **kwargs: Any) -> UpdateQuery:
        """
        Update all objects in QuerySet with given kwargs.

        .. admonition: Example:

            .. code-block:: py3

                await Employee.filter(occupation='developer').update(salary=5000)

        Will instead of returning a resultset, update the data in the DB itself.
        """
        return UpdateQuery(
            db=self._db,
            model=self.model,
            update_kwargs=kwargs,
            q_objects=self._q_objects,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            limit=self._limit,
            orderings=self._orderings,
        )

    def count(self) -> CountQuery:
        """
        Return count of objects in queryset instead of objects.
        """
        return CountQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            limit=self._limit,
            offset=self._offset,
            force_indexes=self._force_indexes,
            use_indexes=self._use_indexes,
            distinct=self._distinct,
        )

    def exists(self) -> ExistsQuery:
        """
        Return True/False whether queryset exists.
        """
        return ExistsQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            force_indexes=self._force_indexes,
            use_indexes=self._use_indexes,
            limit=self._limit,
            offset=self._offset,
        )

    def contains(self, obj: MODEL) -> ContainsQuery:
        """
        Check if the QuerySet contains the given instance.

        :param obj: The model instance to check for.
        :return: True if the QuerySet contains the instance, False otherwise.
        """

        if not isinstance(obj, self.model):
            raise ParamsError("The given object is not an instance of the queryset's model.")

        if not obj.pk:
            raise ParamsError("The given object does not have a primary key.")

        return ContainsQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            force_indexes=self._force_indexes,
            use_indexes=self._use_indexes,
            limit=self._limit,
            offset=self._offset,
            orderings=self._orderings,
            distinct=self._distinct,
            obj=obj,
        )

    def all(self) -> QuerySet[MODEL]:
        """
        Return the whole QuerySet.
        Essentially a no-op except as the only operation.
        """
        return self._clone()

    def raw(self, sql: str) -> RawSQLQuery:
        """
        Return the QuerySet from raw SQL
        """
        return RawSQLQuery(model=self.model, db=self._db, sql=sql)

    def first(self) -> QuerySetSingle[MODEL | None]:
        """
        Limit queryset to one object and return one object instead of list.
        """
        queryset = self._clone()
        return queryset._as_single()

    def last(self) -> QuerySetSingle[MODEL | None]:
        """
        Limit queryset to one object and return the last object instead of list.
        """
        queryset = self._clone()

        orderings = queryset._orderings
        if not orderings and not queryset._annotations:
            orderings = list(self.model._meta.ordering)

        if orderings:
            new_ordering = [
                (field, Order.desc if order_type == Order.asc else Order.asc)
                for field, order_type in orderings
            ]
        elif pk := self.model._meta.pk:
            new_ordering = [(pk.model_field_name, Order.desc)]
        else:
            raise FieldError(
                f"QuerySet has no ordering and model {self.model.__name__} has no pk defined"
            )
        queryset._orderings = new_ordering
        return queryset._as_single()

    def get(self, *args: Q, **kwargs: Any) -> QuerySetSingle[MODEL]:
        """
        Fetch exactly one object matching the parameters.
        """
        queryset = self.filter(*args, **kwargs)
        queryset._limit = 2
        queryset._single = True
        queryset._raise_does_not_exist = True
        return queryset  # type: ignore

    async def in_bulk(
        self, id_list: Iterable[PRIMARY_KEY], field_name: str
    ) -> dict[PRIMARY_KEY, MODEL]:
        """
        Return a dictionary mapping matching field values to their objects.
        Values with no match are omitted. An empty iterable returns an empty dictionary.

        :param id_list: An iterable of field values to look up
        :param field_name: Must be a unique field
        """
        objs = await self.filter(**{f"{field_name}__in": id_list})
        return {getattr(obj, field_name): obj for obj in objs}

    @overload
    def bulk_create(
        self,
        objects: Iterable[MODEL],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        *,
        return_objects: Literal[False] = False,
    ) -> BulkCreateQuery[MODEL]: ...

    @overload
    def bulk_create(
        self,
        objects: Iterable[MODEL],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        *,
        return_objects: Literal[True],
    ) -> BulkCreateReturningQuery[MODEL]: ...

    @overload
    def bulk_create(
        self,
        objects: Iterable[MODEL],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        *,
        return_objects: bool,
    ) -> BulkCreateQuery[MODEL] | BulkCreateReturningQuery[MODEL]: ...

    def bulk_create(
        self,
        objects: Iterable[MODEL],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
        *,
        return_objects: bool = False,
    ) -> BulkCreateQuery[MODEL] | BulkCreateReturningQuery[MODEL]:
        """
        This method inserts the provided list of objects into the database in an efficient manner
        (generally only 1 query, no matter how many objects there are).

        Fields with ``db_default`` that are not explicitly set will use the database
        DEFAULT.  Within a single call, each ``db_default`` field must be treated
        consistently: either **all** instances supply a value or **none** do.

        :param on_conflict: On conflict index name
        :param update_fields: Update fields when conflicts
        :param ignore_conflicts: Ignore conflicts when inserting
        :param objects: List of objects to bulk create
        :param batch_size: How many objects are created in a single query
        :param return_objects: Return the list of saved objects, in the order they were passed,
            with their database-generated values (generated primary key, ``db_default`` fields)
            filled in. Only for databases that support ``INSERT ... RETURNING``
            (PostgreSQL and SQLite). By default nothing is returned and no values are read back.

            With ``ignore_conflicts``, objects skipped because of a conflict are not part of the
            returned list, and get no values from the database. With ``update_fields``, objects
            that updated an existing row are returned with the primary key of that row, and with
            its values for the ``db_default`` fields that were left unset. Other fields that are
            not in ``update_fields`` keep the value they have on the object. Both need a statement
            per object, so they are slower than a plain insert.

        :raises ValueError: If params do not meet specifications
        :raises OperationalError: If a ``db_default`` field has mixed usage across
            instances (some provide a value, others rely on the database default).
        :raises UnSupportedError: If ``return_objects`` is used on a database without support
            for ``INSERT ... RETURNING``.
        """
        if ignore_conflicts:
            if update_fields:
                raise ValueError("ignore_conflicts and update_fields are mutually exclusive.")
        elif (update_fields and not on_conflict) or (on_conflict and not update_fields):
            raise ValueError("update_fields and on_conflict need set in same time.")
        if return_objects:
            return BulkCreateReturningQuery(
                db=self._db,
                model=self.model,
                objects=objects,
                batch_size=batch_size,
                ignore_conflicts=ignore_conflicts,
                update_fields=update_fields,
                on_conflict=on_conflict,
            )
        return BulkCreateQuery(
            db=self._db,
            model=self.model,
            objects=objects,
            batch_size=batch_size,
            ignore_conflicts=ignore_conflicts,
            update_fields=update_fields,
            on_conflict=on_conflict,
        )

    def bulk_update(
        self,
        objects: Iterable[MODEL],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> BulkUpdateQuery[MODEL]:
        """
        Update the given fields in each of the given objects in the database.

        :param objects: List of objects to bulk create
        :param fields: The fields to update
        :param batch_size: How many objects are created in a single query

        :raises ValueError: If objects have no primary key set
        """
        objects = tuple(objects)
        if any(obj.pk is None for obj in objects):
            raise ValueError("All bulk_update() objects must have a primary key set.")
        return BulkUpdateQuery(
            db=self._db,
            model=self.model,
            q_objects=self._q_objects,
            annotations=self._annotations,
            custom_filters=self._custom_filters,
            limit=self._limit,
            orderings=self._orderings,
            objects=objects,
            fields=tuple(fields),
            batch_size=batch_size,
        )

    def get_or_none(self, *args: Q, **kwargs: Any) -> QuerySetSingle[MODEL | None]:
        """
        Fetch exactly one object matching the parameters.
        """
        queryset = self.filter(*args, **kwargs)
        queryset._limit = 2
        queryset._single = True
        return queryset  # type: ignore

    def only(self, *fields_for_select: str) -> QuerySet[MODEL]:
        """
        Fetch ONLY the specified fields to create a partial model.

        Persisting changes on the model is allowed only when:

        * All the fields you want to update is specified in ``<model>.save(update_fields=[...])``
        * You included the Model primary key in the `.only(...)``

        To protect against common mistakes we ensure that errors get raised:

        * If you access a field that is not specified, you will get an ``AttributeError``.
        * If you do a ``<model>.save()`` a ``IncompleteInstanceError`` will be raised as the model is, as requested, incomplete.
        * If you do a ``<model>.save(update_fields=[...])`` and you didn't include the primary key in the ``.only(...)``,
          then ``IncompleteInstanceError`` will be raised indicating that updates can't be done without the primary key being known.
        * If you do a ``<model>.save(update_fields=[...])`` and one of the fields in ``update_fields`` was not in the ``.only(...)``,
          then ``IncompleteInstanceError`` as that field is not available to be updated.
        """
        if not fields_for_select:
            raise ValueError(".only() requires at least one field")
        queryset = self._clone()
        queryset._fields_for_select = fields_for_select
        return queryset

    def select_related(self, *fields: str) -> QuerySet[MODEL]:
        """
        Return a new QuerySet instance that will select related objects.

        If fields are specified, they must be ForeignKey fields and only those
        related objects are included in the selection.
        """

        queryset = self._clone()
        for field in fields:
            queryset._select_related.add(field)
        return queryset

    def force_index(self, *index_names: str) -> QuerySet[MODEL]:
        """
        The FORCE INDEX hint acts like USE INDEX (index_list),
        with the addition that a table scan is assumed to be very expensive.
        """
        if self.capabilities.support_index_hint:
            queryset = self._clone()
            for index_name in index_names:
                queryset._force_indexes.add(index_name)
            return queryset
        return self

    def use_index(self, *index_names: str) -> QuerySet[MODEL]:
        """
        The USE INDEX (index_list) hint tells MySQL to use only one of the named indexes to find rows in the table.
        """
        if self.capabilities.support_index_hint:
            queryset = self._clone()
            for index_name in index_names:
                queryset._use_indexes.add(index_name)
            return queryset
        return self

    def prefetch_related(self, *args: str | Prefetch) -> QuerySet[MODEL]:
        """
        Like ``.fetch_related()`` on instance, but works on all objects in QuerySet.

        :raises FieldError: If the field to prefetch on is not a relation, or not found.
        """
        queryset = self._clone()
        queryset._prefetch_map = {
            field: set(relations) for field, relations in self._prefetch_map.items()
        }

        for relation in args:
            if isinstance(relation, Prefetch):
                relation.resolve_for_queryset(queryset)
                continue

            first_level_field, __, forwarded_prefetch = relation.partition("__")
            if first_level_field not in self.model._meta.fetch_fields:
                if first_level_field in self.model._meta.fields:
                    raise FieldError(
                        f"Field {first_level_field} on {self.model._meta.full_name} is not a relation"
                    )
                raise FieldError(
                    f"Relation {first_level_field} for {self.model._meta.full_name} not found"
                )
            if first_level_field not in queryset._prefetch_map:
                queryset._prefetch_map[first_level_field] = set()
            if forwarded_prefetch:
                queryset._prefetch_map[first_level_field].add(forwarded_prefetch)
        return queryset

    async def explain(self, output_fmt: str | None = None, **options: bool) -> Any:
        """Fetch and return information about the query execution plan.

        This is done by executing an ``EXPLAIN`` query whose exact prefix depends
        on the database backend, as documented below.

        :param output_fmt: The output format for the EXPLAIN result.
            - PostgreSQL: ``text``, ``json``, ``xml``, ``yaml`` (default: ``json``)
            - MySQL: ``json``, ``traditional``, ``tree`` (default: ``json``)
            - SQLite, MSSQL, Oracle: Not supported (raises UnSupportedError)
        :param options: Additional options for EXPLAIN (database-specific).
            - PostgreSQL: ``analyze``, ``buffers``, ``costs``, ``memory``, ``settings``, ``summary``, ``timing``, ``verbose``, ``wal``, ``generic_plan``, ``serialize`` (if not provided default is ``verbose``)
            - MySQL: ``analyze``
            - SQLite, MSSQL, Oracle: Not supported (raises UnSupportedError)

        .. note::
            This is only meant to be used in an interactive environment for debugging
            and query optimization.
            **The output format may (and will) vary greatly depending on the database backend.**

        :raises UnSupportedError: If the database does not support the requested format or options.
        """
        self._choose_db_if_not_chosen()
        self._make_query()
        return await self._db.executor_class(model=self.model, db=self._db).execute_explain(
            self.query.get_sql(), output_fmt, **options
        )

    def using_db(self, _db: BaseDBAsyncClient | None) -> QuerySet[MODEL]:
        """
        Executes query in provided db client.
        Useful for transactions workaround.
        """
        queryset = self._clone()
        queryset._db = _db if _db else queryset._db
        return queryset

    def _make_related_column_alias(self, table: Table, field_name: str) -> str:
        table_name = table.get_table_name()
        alias = f"{table_name}.{field_name}"
        if len(alias.encode("utf-8")) <= MAX_IDENTIFIER_BYTES:
            return alias
        # Keep "." in the shortened alias so it stays distinct from base column names.
        short_alias = truncate_identifier(alias, separator=".")
        counter = 0
        while short_alias in self._related_alias_map:
            counter += 1
            short_alias = truncate_identifier(f"{alias}#{counter}", separator=".")
        self._related_alias_map[short_alias] = field_name
        return short_alias

    def _join_select_related(self, lookup_expression: str) -> tuple[type[Model], Table]:
        fields = expand_lookup_expression(self.model, lookup_expression)
        model = self.model
        table = self.model._meta.basetable
        path: tuple[str | None, ...] = (None,)
        for field in fields:
            field = cast(RelationalField, field)
            path = path + (field.model_field_name,)
            table = self._join_table_by_field(table, field.model_field_name, field)

            # do not select related fields if we are only selecting a subset of fields
            if self._fields_for_select:
                continue

            related_fields = field.related_model._meta.db_fields
            append_item = (
                field.related_model,
                len(related_fields),
                field.model_field_name,
                model,
                path,
            )
            model = field.related_model
            if append_item not in self._select_related_idx:
                self._select_related_idx.append(append_item)
                self.query = self.query.select(
                    *[
                        table[related_field].as_(
                            self._make_related_column_alias(table, related_field)
                        )
                        for related_field in related_fields
                    ]
                )
        return model, table

    def _resolve_only(self, only_lookup_expressions: tuple[str, ...]) -> None:
        # Group fields by fetch fields, e.g. ["a__b", "a__c"] -> {"a": ["b", "c"]}.
        # The direct fields of the model are the ones that would have the key "".
        fetch_to_fields = defaultdict(list)
        # the order is important here, we need to process the shallowest fields first
        # because we want to populate _select_related_idx with actual items that need to be
        # selected, not "filler" items than just tell the executor that an empty instance has
        # to be created
        for expression in sorted(only_lookup_expressions, key=lambda x: x.count("__")):
            fetch_fields_lookup, __, field_name = expression.rpartition("__")
            fetch_to_fields[fetch_fields_lookup].append(field_name)

        # select direct model fields which would have the key "": {"": ["a", "b"]}
        data_fields = fetch_to_fields.pop("", None)
        if data_fields:
            table = self.model._meta.basetable
            model_fields = [field for field in data_fields if field not in self._annotations]
            self._select_related_idx.append(
                (
                    self.model,
                    len(model_fields),
                    table,
                    self.model,
                    (None,),
                )
            )
            try:
                self.query = self.query.select(
                    *[
                        table[self.model._meta.fields_db_projection[field]].as_(field)
                        for field in model_fields
                    ]
                )
            except KeyError as e:
                raise FieldError(f"Unknown field {e} for model {self.model.__name__!r}") from e

        else:
            # even though no data fields are selected, we need to let the executor know
            # that an empty instance of the model has to be created
            self._select_related_idx.append(
                (
                    self.model,
                    0,
                    self.model._meta.basetable,
                    self.model,
                    (None,),
                )
            )

        # Select fields of related models, e.g. {"a": ["b", "c"]}
        added_paths = set()
        for fetch_fields_lookup, data_fields in fetch_to_fields.items():
            fetch_fields = expand_lookup_expression(self.model, fetch_fields_lookup)
            referring_model = model = self.model
            table = self.model._meta.basetable
            path: tuple[str | None, ...] = (None,)
            for i, fetch_field in enumerate(fetch_fields):
                field = cast(RelationalField, fetch_field)
                path = path + (field.model_field_name,)
                table = self._join_table_by_field(table, field.model_field_name, field)
                referring_model = model
                model = field.related_model

                if path in added_paths:
                    continue

                self._select_related_idx.append(
                    (
                        model,
                        # we need 0 items for letting know the executor that instances need to
                        # be created even though no their fields are selected, e.g.
                        # .only("a__b__field")
                        len(data_fields) if i == len(fetch_fields) - 1 else 0,
                        table,
                        referring_model,
                        path,
                    )
                )
                added_paths.add(path)
            try:
                columns = [model._meta.fields_db_projection[field] for field in data_fields]
            except KeyError as e:
                raise FieldError(f"Unknown field {e} for model {model.__name__!r}") from e
            self.query = self.query.select(
                *[
                    table[column].as_(self._make_related_column_alias(table, field))
                    for field, column in zip(data_fields, columns, strict=True)
                ]
            )

    def _make_query(self) -> None:
        # clean tmp records first
        self._select_related_idx = []
        self._related_alias_map = {}
        self._joined_tables = []
        table = self.model._meta.basetable
        if self._fields_for_select:
            # select .only() fields
            self.query = self.model._meta.basequery.select()
            self._resolve_only(self._fields_for_select)
        else:
            # select all fields
            self.query = copy(self.model._meta.basequery_all_fields)  # type:ignore[assignment]
            append_item = (
                self.model,
                len(self.model._meta.db_fields) + len(self._annotations),
                table,
                self.model,
                (None,),
            )
            self._select_related_idx.append(append_item)
        self.resolve_ordering(
            self.model,
            self.model._meta.basetable,
            self._orderings,
            self._annotations,
            self._fields_for_select,
        )
        self.resolve_filters()
        if self._limit is not None:
            self.query._limit = self.query._wrapper_cls(self._limit)
        if self._offset is not None:
            self.query._offset = self.query._wrapper_cls(self._offset)
        if self._distinct:
            self.query._distinct = True
        if self._select_for_update:
            self.query = self.query.for_update(
                self._select_for_update_nowait,
                self._select_for_update_skip_locked,
                self._select_for_update_of,
                self._select_for_update_no_key,
            )
        if self._select_related:
            for select_related in self._select_related:
                self._join_select_related(select_related)
        if self._force_indexes:
            self.query._force_indexes = []
            self.query = self.query.force_index(*self._force_indexes)
        if self._use_indexes:
            self.query._use_indexes = []
            self.query = self.query.use_index(*self._use_indexes)

    def __await__(self) -> Generator[Any, None, list[MODEL]]:
        if self._db is None:
            self._db = self._choose_db(self._select_for_update)  # type: ignore[unreachable]
        self._make_query()
        return self._execute().__await__()

    async def __aiter__(self) -> AsyncIterator[MODEL]:
        for val in await self:
            yield val

    async def _execute(self) -> list[MODEL]:
        instance_list = await self._db.executor_class(
            model=self.model,
            db=self._db,
            prefetch_map=self._prefetch_map,
            prefetch_queries=self._prefetch_queries,
            select_related_idx=self._select_related_idx,  # type: ignore
            related_alias_map=self._related_alias_map,
        ).execute_select(
            *self.query.get_parameterized_sql(),
            custom_fields=list(self._annotations.keys()),
        )
        if self._single:
            if len(instance_list) == 1:
                return instance_list[0]
            if not instance_list:
                if self._raise_does_not_exist:
                    raise DoesNotExist(self.model)
                return None  # type: ignore
            raise MultipleObjectsReturned(self.model)
        return instance_list


class UpdateQuery(AwaitableQuery):
    __slots__ = (
        "_limit",
        "_orderings",
        "update_kwargs",
        "values",
    )

    def __init__(
        self,
        model: type[MODEL],
        update_kwargs: dict[str, Any],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        limit: int | None,
        orderings: list[tuple[str, str]],
    ) -> None:
        super().__init__(model)
        self.update_kwargs = update_kwargs
        self._q_objects = q_objects
        self._annotations = annotations
        self._custom_filters = custom_filters
        self._db = db
        self._limit = limit
        self._orderings = orderings

    def _make_query(self) -> None:
        self._joined_tables = []
        table = self.model._meta.basetable
        # Resolve filters on a SELECT-shaped query first: filters on related fields add
        # JOINs, which are not valid in UPDATE statements on most backends, so the target
        # rows are selected by primary key through a subquery instead (see _pk_in_subquery).
        self.query = copy(self.model._meta.basequery)
        if self.capabilities.support_update_limit_order_by and self._limit:
            self.query._limit = self.query._wrapper_cls(self._limit)
            self.resolve_ordering(self.model, table, self._orderings, self._annotations)

        self.resolve_filters()
        update_query = self._db.query_class.update(table)
        if self.query._joins:
            self.query = update_query.where(self._pk_in_subquery(table))
        else:
            update_query._wheres = self.query._wheres
            update_query._havings = self.query._havings
            update_query._orderbys = self.query._orderbys
            update_query._limit = self.query._limit
            self.query = update_query
        for key, value in self.update_kwargs.items():
            field_object = self.model._meta.fields_map.get(key)
            if not field_object:
                raise FieldError(f"Unknown keyword argument {key} for model {self.model}")
            if field_object.pk:
                raise IntegrityError(f"Field {key} is PK and can not be updated")
            if field_object.generated:
                raise IntegrityError(f"Field {key} is generated and can not be updated")
            if isinstance(field_object, (ForeignKeyFieldInstance, OneToOneFieldInstance)):
                self.model._validate_relation_type(key, value)
                fk_field: str = field_object.source_field  # type: ignore[assignment]
                db_field = self.model._meta.fields_map[fk_field].source_field
                value = self.model._meta.fields_map[fk_field].to_db_value(
                    getattr(value, field_object.to_field_instance.model_field_name),
                    None,
                )
            else:
                try:
                    db_field = self.model._meta.fields_db_projection[key]
                except KeyError as e:
                    raise FieldError(f"Field {key} is virtual and can not be updated") from e

                if isinstance(value, Expression):
                    value = value.resolve(
                        ResolveContext(
                            model=self.model,
                            table=table,
                            annotations=self._annotations,
                            custom_filters=self._custom_filters,
                        )
                    ).term
                else:
                    value = self.model._meta.fields_map[key].to_db_value(value, None)

            self.query = self.query.set(db_field, value)

    def __await__(self) -> Generator[Any, None, int]:
        self._choose_db_if_not_chosen(True)
        self._make_query()
        return self._execute().__await__()

    async def _execute(self) -> int:
        return (await self._db.execute_query(*self.query.get_parameterized_sql()))[0]


class DeleteQuery(AwaitableQuery):
    __slots__ = (
        "_annotations",
        "_custom_filters",
        "_limit",
        "_orderings",
    )

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        limit: int | None,
        orderings: list[tuple[str, str]],
    ) -> None:
        super().__init__(model)
        self._q_objects = q_objects
        self._annotations = annotations
        self._custom_filters = custom_filters
        self._db = db
        self._limit = limit
        self._orderings = orderings

    def _make_query(self) -> None:
        self._joined_tables = []
        table = self.model._meta.basetable
        self.query = copy(self.model._meta.basequery)
        if self.capabilities.support_update_limit_order_by and self._limit:
            self.query._limit = self.query._wrapper_cls(self._limit)
            self.resolve_ordering(
                model=self.model,
                table=table,
                orderings=self._orderings,
                annotations=self._annotations,
            )
        self.resolve_filters()
        if self.query._joins:
            self.query = self.model._meta.db.query_class.from_(table).where(
                self._pk_in_subquery(table)
            )
        self.query._delete_from = True

    def __await__(self) -> Generator[Any, None, int]:
        self._choose_db_if_not_chosen(True)
        self._make_query()
        return self._execute().__await__()

    async def _execute(self) -> int:
        return (await self._db.execute_query(*self.query.get_parameterized_sql()))[0]


class ExistsQuery(AwaitableQuery):
    __slots__ = (
        "_force_indexes",
        "_limit",
        "_offset",
        "_use_indexes",
    )

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        force_indexes: set[str],
        use_indexes: set[str],
        limit: int | None = None,
        offset: int | None = None,
    ) -> None:
        super().__init__(model)
        self._q_objects = q_objects
        self._db = db
        self._annotations = annotations
        self._custom_filters = custom_filters
        self._force_indexes = force_indexes
        self._use_indexes = use_indexes
        self._limit = limit
        self._offset = offset

    def _make_query(self) -> None:
        self._joined_tables = []
        self.query = copy(self.model._meta.basequery)
        self.resolve_filters()
        self.query._limit = self.query._wrapper_cls(1)
        if self._offset:
            self.query._offset = self.query._wrapper_cls(self._offset)
        self.query._select_other(ValueWrapper(1, allow_parametrize=False))  # type:ignore[arg-type]
        self._apply_index_hints()

    def _apply_index_hints(self) -> None:
        if self._force_indexes:
            self.query._force_indexes = []
            self.query = self.query.force_index(*self._force_indexes)
        if self._use_indexes:
            self.query._use_indexes = []
            self.query = self.query.use_index(*self._use_indexes)

    def __await__(self) -> Generator[Any, None, bool]:
        self._choose_db_if_not_chosen()
        self._make_query()
        return self._execute().__await__()

    async def _execute(self) -> bool:
        if self._limit == 0:
            return False
        result, _ = await self._db.execute_query(*self.query.get_parameterized_sql())
        return bool(result)


class ContainsQuery(ExistsQuery):
    def __init__(
        self,
        obj: MODEL,
        orderings: list[tuple[str, Any]],
        distinct: bool = False,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._obj = obj
        self._orderings = orderings
        self._distinct = distinct

    def _make_query(self) -> None:
        pk_column = self.model._meta.db_pk_column
        pk_value = self.model._meta.pk.to_db_value(self._obj.pk, self._obj)
        if self._limit is None and not self._offset:
            super()._make_query()
            pk_field: Field = self.model._meta.basetable[pk_column]
            self.query = self.query.where(pk_field.eq(pk_value))
            return

        # LIMIT/OFFSET must be applied before looking for the object, so select the same
        # rows as the queryset in a subquery and search in them.
        self._joined_tables = []
        self.query = copy(self.model._meta.basequery_all_fields)
        self.resolve_ordering(
            self.model, self.model._meta.basetable, self._orderings, self._annotations
        )
        self.resolve_filters()
        if self._limit is not None:
            self.query._limit = self.query._wrapper_cls(self._limit)
        if self._offset:
            self.query._offset = self.query._wrapper_cls(self._offset)
        self.query._distinct = self._distinct
        self._apply_index_hints()
        alias = "_t"
        self.query = (
            self._db.query_class.from_(self.query.as_(alias))
            .select(ValueWrapper(1, allow_parametrize=False))
            .where(Table(alias)[pk_column].eq(pk_value))
        )


class CountQuery(AwaitableQuery):
    __slots__ = (
        "_distinct",
        "_force_indexes",
        "_limit",
        "_offset",
        "_use_indexes",
    )

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        limit: int | None,
        offset: int | None,
        force_indexes: set[str],
        use_indexes: set[str],
        distinct: bool = False,
    ) -> None:
        super().__init__(model)
        self._q_objects = q_objects
        self._annotations = annotations
        self._custom_filters = custom_filters
        self._limit = limit
        self._offset = offset or 0
        self._db = db
        self._force_indexes = force_indexes
        self._use_indexes = use_indexes
        self._distinct = distinct

    def _make_query(self) -> None:
        self._joined_tables = []
        self.query = copy(self.model._meta.basequery)
        self.resolve_filters()
        count_term: Function
        if self._distinct and not self.query._groupbys:
            # ``DISTINCT`` on the outer SELECT does not apply to ``COUNT(*)``,
            # so rows duplicated by a join would still be counted. Count the
            # distinct primary keys instead.
            pk_field: Field = self.model._meta.basetable[self.model._meta.db_pk_column]
            count_term = DistinctCount(pk_field).distinct()
        else:
            count_term = Count(Star())
            if self.query._groupbys:
                count_term = count_term.over()

        # remove annotations
        self.query._selects = []
        self.query._select_other(count_term)

        if self._force_indexes:
            self.query._force_indexes = []
            self.query = self.query.force_index(*self._force_indexes)
        if self._use_indexes:
            self.query._use_indexes = []
            self.query = self.query.use_index(*self._use_indexes)

    def __await__(self) -> Generator[Any, None, int]:
        self._choose_db_if_not_chosen()
        self._make_query()
        return self._execute().__await__()

    async def _execute(self) -> int:
        _, result = await self._db.execute_query(*self.query.get_parameterized_sql())
        if not result:
            return 0
        # COUNT(*) ignores LIMIT/OFFSET, so the offset is applied here. Clamp at
        # 0: when the offset is past the total, SQL would return 0 rows, not a
        # negative count.
        count = max(0, next(iter(dict(result[0]).values())) - self._offset)
        # Use ``is not None`` so an explicit ``limit(0)`` clamps to 0 instead of
        # being treated as "no limit" by a truthiness check.
        if self._limit is not None and count > self._limit:
            return self._limit
        return count


class FieldSelectQuery(AwaitableQuery):
    # pylint: disable=W0223

    def __init__(self, model: type[MODEL], annotations: dict[str, Any]) -> None:
        super().__init__(model)
        self._annotations = annotations

    def _join_table_with_forwarded_fields(
        self, model: type[MODEL], table: Table, field: str, forwarded_fields: str
    ) -> tuple[Table, str]:
        if field in model._meta.fields_db_projection and not forwarded_fields:
            return table, model._meta.fields_db_projection[field]

        if field in model._meta.fields_db_projection and forwarded_fields:
            raise FieldError(f'Field "{field}" for model "{model.__name__}" is not relation')

        if field in self.model._meta.fetch_fields and not forwarded_fields:
            raise ValueError(
                f'Selecting relation "{field}" is not possible, select concrete '
                "field on related model"
            )

        field_object = cast(RelationalField, model._meta.fields_map.get(field))
        if not field_object:
            raise FieldError(f'Unknown field "{field}" for model "{model.__name__}"')

        table = self._join_table_by_field(table, field, field_object)
        field, __, forwarded_fields_ = forwarded_fields.partition("__")

        return self._join_table_with_forwarded_fields(
            model=field_object.related_model,
            table=table,
            field=field,
            forwarded_fields=forwarded_fields_,
        )

    def add_field_to_select_query(self, field: str, return_as: str) -> None:
        table = self.model._meta.basetable

        if field in self._annotations:
            self._annotations[return_as] = self._annotations[field]
            return

        if field in self.model._meta.fields_db_projection:
            db_field = self.model._meta.fields_db_projection[field]
            self.query._select_field(table[db_field].as_(return_as))
            return

        if field in self.model._meta.fetch_fields:
            raise ValueError(
                f'Selecting relation "{field}" is not possible, select '
                "concrete field on related model"
            )

        field_, __, forwarded_fields = field.partition("__")
        if field_ in self.model._meta.fetch_fields:
            related_table, related_db_field = self._join_table_with_forwarded_fields(
                model=self.model,
                table=table,
                field=field_,
                forwarded_fields=forwarded_fields,
            )
            self.query._select_field(related_table[related_db_field].as_(return_as))
            return

        raise FieldError(f'Unknown field "{field}" for model "{self.model.__name__}"')

    def resolve_to_python_value(self, model: type[MODEL], field: str) -> Callable:
        if field in model._meta.fetch_fields:
            # return as is to get whole model objects
            return lambda x: x

        if field in (x[1] for x in model._meta.db_native_fields):
            return lambda x: x

        if field in self._annotations:
            annotation = self._annotations[field]
            field_object = getattr(annotation, "field_object", None)
            if field_object:
                if isinstance(annotation, Aggregate):
                    return annotation.to_python_value
                return field_object.to_python_value
            return lambda x: x

        if field in model._meta.fields_map:
            return model._meta.fields_map[field].to_python_value

        field_, __, forwarded_fields = field.partition("__")
        if field_ in model._meta.fetch_fields:
            new_model = model._meta.fields_map[field_].related_model  # type: ignore
            return self.resolve_to_python_value(new_model, forwarded_fields)

        raise FieldError(f'Unknown field "{field}" for model "{model}"')

    def _resolve_group_bys(self, *field_names: str) -> list:
        group_bys = []
        for field_name in field_names:
            if field_name in self._annotations:
                group_bys.append(Term(field_name))
                continue
            field, __, forwarded_fields = field_name.partition("__")
            related_table, related_db_field = self._join_table_with_forwarded_fields(
                model=self.model,
                table=self.model._meta.basetable,
                field=field,
                forwarded_fields=forwarded_fields,
            )
            field = related_table[related_db_field].as_(
                f"{related_table.get_table_name()}__{field_name}"
            )
            group_bys.append(field)
        return group_bys


class ValuesListQuery(FieldSelectQuery, Generic[SINGLE, FLAT]):
    __slots__ = (
        "_distinct",
        "_fields_for_select_list",
        "_fields_to_select_sql",
        "_flat",
        "_force_indexes",
        "_group_bys",
        "_limit",
        "_offset",
        "_orderings",
        "_raise_does_not_exist",
        "_single",
        "_use_indexes",
        "fields",
    )

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        single: bool,
        raise_does_not_exist: bool,
        fields_for_select_list: tuple[str, ...] | list[str],
        limit: int | None,
        offset: int | None,
        distinct: bool,
        orderings: list[tuple[str, str]],
        flat: bool,
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        group_bys: tuple[str, ...],
        force_indexes: set[str],
        use_indexes: set[str],
    ) -> None:
        super().__init__(model, annotations)
        if flat and (len(fields_for_select_list) != 1):
            raise TypeError("You can flat value_list only if contains one field")

        fields_for_select = {str(i): field for i, field in enumerate(fields_for_select_list)}
        self.fields = fields_for_select
        self._limit = limit
        self._offset = offset
        self._distinct = distinct
        self._orderings = orderings
        self._custom_filters = custom_filters
        self._q_objects = q_objects
        self._single = single
        self._raise_does_not_exist = raise_does_not_exist
        self._fields_for_select_list = fields_for_select_list
        self._flat = flat
        self._db = db
        self._group_bys = group_bys
        self._force_indexes = force_indexes
        self._use_indexes = use_indexes
        self._fields_to_select_sql = {
            *self._fields_for_select_list,
            *(key for key, value in self.fields.items() if value in self._fields_for_select_list),
        }

    def _make_query(self) -> None:
        self._joined_tables = []

        self.query = copy(self.model._meta.basequery)
        for positional_number, field in self.fields.items():
            self.add_field_to_select_query(field, positional_number)

        self.resolve_ordering(
            model=self.model,
            table=self.model._meta.basetable,
            orderings=self._orderings,
            annotations=self._annotations,
            fields_for_select=self._fields_for_select_list,
        )
        self.resolve_filters(self._fields_to_select_sql)
        if self._limit is not None:
            self.query._limit = self.query._wrapper_cls(self._limit)
        if self._offset:
            self.query._offset = self.query._wrapper_cls(self._offset)
        if self._distinct:
            self.query._distinct = True
        if self._group_bys:
            self.query._groupbys = self._resolve_group_bys(*self._group_bys)

        if self._force_indexes:
            self.query._force_indexes = []
            self.query = self.query.force_index(*self._force_indexes)
        if self._use_indexes:
            self.query._use_indexes = []
            self.query = self.query.use_index(*self._use_indexes)

    @overload
    def __await__(
        self: ValuesListQuery[Literal[False], Literal[False]],
    ) -> Generator[Any, None, list[tuple[Any, ...]]]: ...

    @overload
    def __await__(
        self: ValuesListQuery[Literal[True], Literal[False]],
    ) -> Generator[Any, None, tuple[Any, ...]]: ...

    @overload
    def __await__(
        self: ValuesListQuery[Literal[False], Literal[True]],
    ) -> Generator[Any, None, list[Any]]: ...

    @overload
    def __await__(
        self: ValuesListQuery[Literal[True], Literal[True]],
    ) -> Generator[Any, None, Any]: ...

    @overload
    def __await__(
        self: ValuesListQuery[Literal[False], bool],
    ) -> Generator[Any, None, list[Any]]: ...

    @overload
    def __await__(self: ValuesListQuery[Literal[True], bool]) -> Generator[Any, None, Any]: ...

    def __await__(self) -> Generator[Any, None, list[Any] | tuple[Any, ...]]:
        self._choose_db_if_not_chosen()
        self._make_query()
        return self._execute().__await__()  # pylint: disable=E1101

    async def __aiter__(self: ValuesListQuery[Any, Any]) -> AsyncIterator[Any]:
        for val in await self:
            yield val

    async def _execute(self) -> list[Any] | tuple:
        _, result = await self._db.execute_query(*self.query.get_parameterized_sql())
        columns = [
            (key, self.resolve_to_python_value(self.model, name))
            for key, name in self.fields.items()
        ]
        if self._flat:
            func = columns[0][1]
            lst_values = [func(entry["0"]) for entry in result]
        else:
            lst_values = [
                tuple(func(entry[column]) for column, func in columns) for entry in result
            ]

        if self._single:
            if len(lst_values) == 1:
                return lst_values[0]
            if not lst_values:
                if self._raise_does_not_exist:
                    raise DoesNotExist(self.model)
                return None  # type: ignore
            raise MultipleObjectsReturned(self.model)
        return lst_values


class ValuesQuery(FieldSelectQuery, Generic[SINGLE]):
    __slots__ = (
        "_distinct",
        "_fields_for_select",
        "_force_indexes",
        "_group_bys",
        "_limit",
        "_offset",
        "_orderings",
        "_raise_does_not_exist",
        "_single",
        "_use_indexes",
    )

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        single: bool,
        raise_does_not_exist: bool,
        fields_for_select: dict[str, str],
        limit: int | None,
        offset: int | None,
        distinct: bool,
        orderings: list[tuple[str, str]],
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        group_bys: tuple[str, ...],
        force_indexes: set[str],
        use_indexes: set[str],
    ) -> None:
        super().__init__(model, annotations)
        self._fields_for_select = fields_for_select
        self._limit = limit
        self._offset = offset
        self._distinct = distinct
        self._orderings = orderings
        self._custom_filters = custom_filters
        self._q_objects = q_objects
        self._single = single
        self._raise_does_not_exist = raise_does_not_exist
        self._db = db
        self._group_bys = group_bys
        self._force_indexes = force_indexes
        self._use_indexes = use_indexes

    def _make_query(self) -> None:
        self._joined_tables = []

        self.query = copy(self.model._meta.basequery)
        for return_as, field in self._fields_for_select.items():
            self.add_field_to_select_query(field, return_as)

        self.resolve_ordering(
            model=self.model,
            table=self.model._meta.basetable,
            orderings=self._orderings,
            annotations=self._annotations,
            fields_for_select=self._fields_for_select.keys(),
        )
        self.resolve_filters()

        # remove annotations that are not in fields_for_select
        self.query._selects = [
            select for select in self.query._selects if select.alias in self._fields_for_select
        ]

        if self._limit is not None:
            self.query._limit = self.query._wrapper_cls(self._limit)
        if self._offset:
            self.query._offset = self.query._wrapper_cls(self._offset)
        if self._distinct:
            self.query._distinct = True
        if self._group_bys:
            self.query._groupbys = self._resolve_group_bys(*self._group_bys)

        if self._force_indexes:
            self.query._force_indexes = []
            self.query = self.query.force_index(*self._force_indexes)
        if self._use_indexes:
            self.query._use_indexes = []
            self.query = self.query.use_index(*self._use_indexes)

    @overload
    def __await__(
        self: ValuesQuery[Literal[False]],
    ) -> Generator[Any, None, list[dict[str, Any]]]: ...

    @overload
    def __await__(
        self: ValuesQuery[Literal[True]],
    ) -> Generator[Any, None, dict[str, Any]]: ...

    def __await__(
        self,
    ) -> Generator[Any, None, list[dict[str, Any]] | dict[str, Any]]:
        self._choose_db_if_not_chosen()
        self._make_query()
        return self._execute().__await__()  # pylint: disable=E1101

    async def __aiter__(self: ValuesQuery[Any]) -> AsyncIterator[dict[str, Any]]:
        for val in await self:
            yield val

    async def _execute(self) -> list[dict] | dict:
        result = await self._db.execute_query_dict(*self.query.get_parameterized_sql())
        columns = [
            val
            for val in [
                (alias, self.resolve_to_python_value(self.model, field_name))
                for alias, field_name in self._fields_for_select.items()
            ]
            if not isinstance(val[1], types.LambdaType)
        ]

        if columns:
            for row in result:
                for col, func in columns:
                    row[col] = func(row[col])

        if self._single:
            if len(result) == 1:
                return result[0]
            if not result:
                if self._raise_does_not_exist:
                    raise DoesNotExist(self.model)
                return None  # type: ignore
            raise MultipleObjectsReturned(self.model)
        return result


class RawSQLQuery(AwaitableQuery):
    __slots__ = ("_db", "_sql")

    def __init__(self, model: type[MODEL], db: BaseDBAsyncClient, sql: str) -> None:
        super().__init__(model)
        self._sql = sql
        self._db = db

    async def _execute(self) -> Any:
        instance_list = await self._db.executor_class(
            model=self.model,
            db=self._db,
        ).execute_select(RawSQL(self._sql).get_sql(self._db.query_class.SQL_CONTEXT), [])
        return instance_list

    def __await__(self) -> Generator[Any, None, list[MODEL]]:
        self._choose_db_if_not_chosen()
        return self._execute().__await__()


class BulkUpdateQuery(UpdateQuery, Generic[MODEL]):
    __slots__ = ("_batch_size", "_objects", "_queries", "fields")

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        q_objects: list[Q],
        annotations: dict[str, Any],
        custom_filters: dict[str, FilterInfoDict],
        limit: int | None,
        orderings: list[tuple[str, str]],
        objects: Iterable[MODEL],
        fields: Iterable[str],
        batch_size: int | None = None,
    ):
        super().__init__(
            model,
            update_kwargs={},
            db=db,
            q_objects=q_objects,
            annotations=annotations,
            custom_filters=custom_filters,
            limit=limit,
            orderings=orderings,
        )
        self.fields = fields
        self._objects = objects
        self._batch_size = batch_size
        self._queries: list[QueryBuilder] = []

    def _make_queries(self, *, params_inline: bool = False) -> list[tuple[str, list[Any]]]:
        if not self._objects or not self.fields:
            return []
        self._queries = []
        # Reuse the filtered UPDATE, including the primary key subquery for joins.
        super()._make_query()
        pk_attr = self.model._meta.pk_attr
        model_pk_field = self.model._meta.fields_map[pk_attr]
        source_pk_attr = model_pk_field.source_field or pk_attr
        pk = Field(source_pk_attr)
        for objects_item in chunk(self._objects, self._batch_size):
            query = copy(self.query)
            pk_list = [model_pk_field.to_db_value(obj.pk, None) for obj in objects_item]
            for field in self.fields:
                case = Case()
                for obj, pk_value in zip(objects_item, pk_list, strict=False):
                    field_obj = obj._meta.fields_map[field]
                    field_value = field_obj.to_db_value(getattr(obj, field), obj)
                    case.when(
                        pk == pk_value,
                        (
                            Cast(
                                self.query._wrapper_cls(field_value),
                                field_obj.get_for_dialect(
                                    self._db.schema_generator.DIALECT, "SQL_TYPE"
                                ),
                            )
                            if self._db.schema_generator.DIALECT == "postgres"
                            else self.query._wrapper_cls(field_value)
                        ),
                    )
                query = query.set(field, case)
            query = query.where(pk.isin(pk_list))
            self._queries.append(query)
        if params_inline:
            return [(query.get_sql(), []) for query in self._queries]
        return [query.get_parameterized_sql() for query in self._queries]

    async def _execute_many(self, queries_with_params: list[tuple[str, list[Any]]]) -> int:
        count = 0
        for sql, values in queries_with_params:
            count += (await self._db.execute_query(sql, values))[0]
        return count

    def __await__(self) -> Generator[Any, Any, int]:
        self._choose_db_if_not_chosen(True)
        queries = self._make_queries()
        return self._execute_many(queries).__await__()

    def sql(self, params_inline: bool = False) -> str:
        self._choose_db_if_not_chosen()
        queries = self._make_queries(params_inline=params_inline)
        return ";".join(sql for sql, _ in queries)


class _BulkInsertQuery(AwaitableQuery, Generic[MODEL]):
    """Parameters and column handling shared by the ``bulk_create`` queries."""

    __slots__ = (
        "_batch_size",
        "_db",
        "_executor",
        "_ignore_conflicts",
        "_objects",
        "_on_conflict",
        "_update_fields",
    )

    _executor: BaseExecutor

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        objects: Iterable[MODEL],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_fields: Iterable[str] | None = None,
        on_conflict: Iterable[str] | None = None,
    ):
        super().__init__(model)
        self._objects = objects
        self._ignore_conflicts = ignore_conflicts
        self._batch_size = batch_size
        self._db = db
        self._update_fields = update_fields
        self._on_conflict = on_conflict

    def _analyze_db_default_fields(self, columns: list[str]) -> set[str]:
        """Classify each db_default field across all instances.

        Returns a set of field names to omit from the INSERT (all instances
        use DatabaseDefault for that field). Raises OperationalError if a
        field has mixed usage (some instances provide a value, others don't).
        """

        fields_map = self.model._meta.fields_map
        db_default_field_names = [fn for fn in columns if fields_map[fn].has_db_default()]
        if not db_default_field_names:
            return set()

        omit_fields: set[str] = set()
        for field_name in db_default_field_names:
            has_default = False
            has_value = False
            for instance in self._objects:
                if isinstance(getattr(instance, field_name), DatabaseDefault):
                    has_default = True
                else:
                    has_value = True
                if has_default and has_value:
                    raise OperationalError(
                        f"Cannot use bulk_create() when field '{field_name}' has "
                        f"db_default and some instances provide explicit values while "
                        f"others rely on the database default. Either: "
                        f"(a) set the value explicitly on ALL instances, "
                        f"(b) omit it from ALL instances to use the database default, or "
                        f"(c) split into separate bulk_create() calls."
                    )
            if has_default and not has_value:
                omit_fields.add(field_name)

        return omit_fields

    def _build_default_values_sql(self) -> str:
        """Build INSERT SQL for when all columns are omitted."""
        table = self.model._meta.basetable
        return str(self._db.query_class.into(table).default_values())

    def _filter_columns(self, omit_fields: set[str], include_generated: bool = False) -> list[str]:
        """Prepare INSERT columns, filtering out omitted db_default fields."""
        _, columns = self._executor._prepare_insert_columns(include_generated=include_generated)
        if not omit_fields:
            return columns
        field_names = (
            self._executor.regular_columns_all
            if include_generated
            else self._executor.regular_columns
        )
        return [c for fn, c in zip(field_names, columns, strict=False) if fn not in omit_fields]

    def _apply_on_conflict(
        self,
        insert_query: QueryBuilder,
        insert_query_all: QueryBuilder,
        update_fields: Iterable[str],
        omit_fields: set[str],
    ) -> tuple[QueryBuilder, QueryBuilder]:
        """Apply ON CONFLICT ... DO UPDATE to both query variants."""
        effective_update_fields = (
            [f for f in update_fields if f not in omit_fields]
            if omit_fields
            else list(update_fields)
        )
        alias = f"new_{self.model._meta.db_table}"
        insert_query = insert_query.as_(alias).on_conflict(*(self._on_conflict or []))
        insert_query_all = insert_query_all.as_(alias).on_conflict(*(self._on_conflict or []))
        for update_field in effective_update_fields:
            insert_query = insert_query.do_update(update_field)
            insert_query_all = insert_query_all.do_update(update_field)
        return insert_query, insert_query_all


class BulkCreateQuery(_BulkInsertQuery[MODEL]):
    __slots__ = ()

    def _make_queries(self, omit_fields: set[str] | None = None) -> tuple[str, str]:
        if omit_fields is None:
            omit_fields = set()

        if not (self._ignore_conflicts or self._update_fields) and not omit_fields:
            return self._executor.insert_query, self._executor.insert_query_all

        default_sql = self._build_default_values_sql()

        columns = self._filter_columns(omit_fields)
        if not columns:
            return default_sql, default_sql
        insert_query = self._executor._prepare_insert_statement(
            columns, ignore_conflicts=self._ignore_conflicts
        )

        insert_query_all = insert_query
        if self.model._meta.generated_db_fields:
            columns_all = self._filter_columns(omit_fields, include_generated=True)
            if not columns_all:
                return default_sql, default_sql
            insert_query_all = self._executor._prepare_insert_statement(
                columns_all,
                has_generated=False,
                ignore_conflicts=self._ignore_conflicts,
            )

        if self._update_fields:
            insert_query, insert_query_all = self._apply_on_conflict(
                insert_query, insert_query_all, self._update_fields, omit_fields
            )

        return insert_query.get_sql(), insert_query_all.get_sql()

    async def _execute_many(
        self,
        insert_sql: str,
        insert_sql_all: str,
        effective_columns: list[str],
        effective_columns_all: list[str],
    ) -> None:
        fields_map = self.model._meta.fields_map
        for instance_chunk in chunk(self._objects, self._batch_size):
            values_lists_all = []
            values_lists = []
            count_default_all = 0
            count_default = 0
            for instance in instance_chunk:
                if instance._custom_generated_pk:
                    if effective_columns_all:
                        values_lists_all.append(
                            [
                                fields_map[field_name].to_db_value(
                                    getattr(instance, field_name), instance
                                )
                                for field_name in effective_columns_all
                            ]
                        )
                    else:
                        count_default_all += 1
                else:
                    if effective_columns:
                        values_lists.append(
                            [
                                fields_map[field_name].to_db_value(
                                    getattr(instance, field_name), instance
                                )
                                for field_name in effective_columns
                            ]
                        )
                    else:
                        count_default += 1
            if values_lists_all:
                await self._db.execute_many(insert_sql_all, values_lists_all)
            if values_lists:
                await self._db.execute_many(insert_sql, values_lists)
            # When all columns are omitted, execute DEFAULT VALUES individually
            for _ in range(count_default_all):
                await self._db.execute_insert(insert_sql_all, [])
            for _ in range(count_default):
                await self._db.execute_insert(insert_sql, [])

    def __await__(self) -> Generator[Any, None, None]:
        self._choose_db_if_not_chosen(True)
        self._executor = self._db.executor_class(model=self.model, db=self._db)
        self._objects = list(self._objects)  # materialize for multi-pass

        omit_fields = self._analyze_db_default_fields(self._executor.regular_columns)

        insert_sql, insert_sql_all = self._make_queries(omit_fields)
        effective_columns = [c for c in self._executor.regular_columns if c not in omit_fields]
        effective_columns_all = [
            c for c in self._executor.regular_columns_all if c not in omit_fields
        ]
        return self._execute_many(
            insert_sql, insert_sql_all, effective_columns, effective_columns_all
        ).__await__()

    def sql(self, params_inline: bool = False) -> str:
        self._choose_db_if_not_chosen()
        self._executor = self._db.executor_class(model=self.model, db=self._db)
        self._objects = list(self._objects)

        omit_fields = self._analyze_db_default_fields(self._executor.regular_columns)
        insert_sql, insert_sql_all = self._make_queries(omit_fields)

        if all(o._custom_generated_pk for o in self._objects):
            return insert_sql_all

        if all(not o._custom_generated_pk for o in self._objects):
            return insert_sql

        return insert_sql + ";" + insert_sql_all


class BulkCreateReturningQuery(_BulkInsertQuery[MODEL]):
    """
    ``bulk_create(..., return_objects=True)``: awaiting it resolves to the list of saved objects,
    with their database-generated values read back by ``INSERT ... RETURNING``.
    """

    __slots__ = ()

    # asyncpg accepts up to 32767 bind parameters per statement, SQLite up to 32766.
    _MAX_PARAMETERS = 32766

    def _prepare(self) -> set[str]:
        """Resolve the executor and the objects, and return the fields to omit."""
        self._choose_db_if_not_chosen(True)
        if not self._db.capabilities.support_returning:
            raise UnSupportedError(
                "bulk_create() with return_objects=True needs a database that supports"
                f" INSERT ... RETURNING, {self._db.capabilities.dialect} does not"
            )
        self._executor = self._db.executor_class(model=self.model, db=self._db)
        # Materialize everything that is read more than once
        self._objects = list(self._objects)
        self._update_fields = list(self._update_fields or ())
        self._on_conflict = list(self._on_conflict or ())
        return self._analyze_db_default_fields(self._executor.regular_columns)

    def _insert_fields(self, custom_pk: bool, omit_fields: set[str]) -> list[str]:
        """Names of the fields inserted for objects with (or without) an explicit generated pk."""
        executor = self._executor
        field_names = executor.regular_columns_all if custom_pk else executor.regular_columns
        return [name for name in field_names if name not in omit_fields]

    def _make_insert_sql(
        self, field_names: list[str], omit_fields: set[str], row_count: int = 1
    ) -> str:
        meta = self.model._meta
        query = self._db.query_class.into(meta.basetable)
        if field_names:
            width = len(field_names)
            query = query.columns(*[meta.fields_db_projection[name] for name in field_names])
            query = query.insert(
                *[
                    tuple(self._executor.parameter(row * width + i) for i in range(width))
                    for row in range(row_count)
                ]
            )
            if self._ignore_conflicts:
                query = query.on_conflict().do_nothing()
            elif self._update_fields:
                query, _ = self._apply_on_conflict(query, query, self._update_fields, omit_fields)
        else:
            query = query.default_values()

        # The pk is always read back: an upsert may resolve to a row whose pk differs from
        # the one on the object, and a returned row is what tells that an object was saved.
        db_default_columns = [
            column
            for name, column in meta.fields_db_projection.items()
            if name in omit_fields and column != meta.db_pk_column
        ]
        query = self._executor._add_returning_to_insert(
            query, has_generated=True, db_default_columns=[meta.db_pk_column, *db_default_columns]
        )
        return query.get_sql()

    async def _insert(
        self,
        connection: BaseDBAsyncClient,
        objects: list[MODEL],
        field_names: list[str],
        omit_fields: set[str],
    ) -> list[dict | None]:
        """Insert the objects, and return the row of each one, ``None`` if it was skipped."""
        may_skip_rows = bool(self._ignore_conflicts or self._update_fields)
        if may_skip_rows or not field_names:
            # A skipped row is simply missing from the RETURNING rows, and one statement can't
            # upsert the same row twice, so on conflict handling needs a statement per object.
            # DEFAULT VALUES inserts a single row by definition.
            rows_per_statement = 1
        else:
            rows_per_statement = max(self._MAX_PARAMETERS // len(field_names), 1)

        fields_map = self.model._meta.fields_map
        fields = [(name, fields_map[name]) for name in field_names]
        statements: dict[int, str] = {}
        result: list[dict | None] = []
        for start in range(0, len(objects), rows_per_statement):
            instances = objects[start : start + rows_per_statement]
            row_count = len(instances)
            if row_count not in statements:
                statements[row_count] = self._make_insert_sql(field_names, omit_fields, row_count)
            values = [
                field.to_db_value(getattr(instance, name), instance)
                for instance in instances
                for name, field in fields
            ]
            rows = await connection.execute_query_dict(statements[row_count], values)
            if len(rows) == row_count:
                # Rows are matched by position. Neither PostgreSQL nor SQLite guarantees the order
                # of RETURNING rows, but both emit them in the order of VALUES for a plain insert.
                result.extend(rows)
            elif may_skip_rows:
                result.append(None)
            else:
                raise OperationalError(
                    f"bulk_create() inserted {row_count} {self.model.__name__} objects, but the"
                    f" database returned {len(rows)} rows, can't match them with the objects"
                )
        return result

    async def _insert_all(self, omit_fields: set[str]) -> list[MODEL]:
        saved: list[MODEL] = []
        if not self._objects:
            return saved
        for instance_chunk in chunk(self._objects, self._batch_size):
            batch: list[MODEL] = list(instance_chunk)
            rows: dict[int, dict | None] = {}
            async with self._db._in_transaction() as connection:
                for custom_pk in (True, False):
                    positions = [
                        i for i, obj in enumerate(batch) if obj._custom_generated_pk is custom_pk
                    ]
                    group_rows = await self._insert(
                        connection,
                        [batch[i] for i in positions],
                        self._insert_fields(custom_pk, omit_fields),
                        omit_fields,
                    )
                    rows.update(zip(positions, group_rows, strict=True))
            # Only fill in the objects once the whole batch is stored
            for i, instance in enumerate(batch):
                row = rows[i]
                if row is not None:
                    await self._executor._process_insert_result(instance, row)
                    instance._saved_in_db = True
                    saved.append(instance)
        return saved

    def __await__(self) -> Generator[Any, None, list[MODEL]]:
        return self._insert_all(self._prepare()).__await__()

    def sql(self, params_inline=False) -> str:
        """Return the statement(s) used, as they are for a single object."""
        omit_fields = self._prepare()
        return ";".join(
            self._make_insert_sql(self._insert_fields(custom_pk, omit_fields), omit_fields)
            for custom_pk in sorted({obj._custom_generated_pk for obj in self._objects})
        )


class UnionCountQuery(AwaitableQuery):
    __slots__ = ("_db", "_union_query")

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        union_query: UnionQuery[MODEL],
    ) -> None:
        super().__init__(model)
        self._union_query = union_query
        self._db = db

    def _make_query(self) -> None:
        self._union_query._make_query()
        self.query = self.query.QUERY_CLS.from_(self._union_query._union_query).select(  # type:ignore[arg-type]
            Count(Star())
        )

    def __await__(self) -> Generator[Any, None, int]:
        self._choose_db_if_not_chosen()
        self._make_query()
        return self._execute().__await__()

    async def _execute(self) -> int:
        _, result = await self._db.execute_query(self.query.get_sql())
        if not result:
            return 0
        return next(iter(dict(result[0]).values()))


class UnionQuery(_ChooseDBMixin[MODEL], Generic[MODEL]):
    __slots__ = (
        "_all",
        "_db",
        "_limit",
        "_models",
        "_offset",
        "_orderings",
        "_qs",
        "_selects",
        "_union_query",
        "model",
        "query",
    )

    TORTOISE_APP_FIELD = "tortoise_app"
    TORTOISE_MODEL_FIELD = "tortoise_model"

    def __init__(
        self,
        model: type[MODEL],
        db: BaseDBAsyncClient,
        *querysets: QuerySet[Model],
        all: bool = False,
    ):
        self.model = model
        self.query = QUERY
        self._models: set[type[Model]] = {model, *(qs.model for qs in querysets)}
        self._union_query: QueryBuilder | _SetOperation | None = None
        self._selects: list[str] = []
        self._db = db
        self._qs = querysets
        self._all = all
        self._orderings: list[tuple[str, Order]] | None = None
        self._limit: int | None = None
        self._offset: int | None = None

    @classmethod
    def _get_selects(cls, qs: QuerySet[Model] | UnionQuery[Model]) -> list[str]:
        return [
            select.name
            for select in qs.query._selects
            if select.alias not in [cls.TORTOISE_APP_FIELD, cls.TORTOISE_MODEL_FIELD]
        ]

    def _make_query(self) -> None:
        self._union_query = None
        for qs in self._qs:
            if qs._annotations:
                raise ParamsError("Union queries do not support annotations")
            model_annotations = {
                self.TORTOISE_APP_FIELD: Value(qs.model._meta.app),
                self.TORTOISE_MODEL_FIELD: Value(qs.model._meta._model.__name__),
            }
            qs = qs.annotate(**model_annotations)
            qs._make_query()
            qs.query.wrap_set_operation_queries = False
            if not self._union_query:
                self._union_query = qs.query
                self._selects = self._get_selects(qs)
            else:
                if self._get_selects(qs) != self._selects:
                    raise ParamsError("Union queries must have the same select fields")
                self._union_query = (
                    self._union_query.union_all(qs.query)
                    if self._all
                    else self._union_query.union(qs.query)
                )

        if self._union_query is None:
            return

        if self._orderings:
            for field_name, order in self._orderings:
                if field_name not in self._selects:
                    raise ParamsError("Order by field must be in the select list for union queries")

                self._union_query = self._union_query.orderby(field_name, order=order)

        if self._limit is not None:
            self._union_query = self._union_query.limit(self._limit)

        if self._offset is not None:
            # SQLite and MySQL need a LIMIT for OFFSET to be valid, same as QuerySet.offset()
            if self._limit is None and self._choose_db().capabilities.requires_limit:
                self._union_query = self._union_query.limit(NO_LIMIT)
            self._union_query = self._union_query.offset(self._offset)

    def __await__(self) -> Generator[Any, None, Sequence[MODEL]]:
        self._choose_db_if_not_chosen()
        self._make_query()
        return self._execute().__await__()

    async def __aiter__(self: UnionQuery[Any]) -> AsyncIterator[Any]:
        for val in await self:
            yield val

    async def _execute(self) -> Sequence[MODEL]:
        if self._union_query is None:
            return []

        sql = self._union_query.get_sql(self._qs[0].query.QUERY_CLS.SQL_CONTEXT)
        instance_list = await self._db.executor_class(  # type: ignore[union-attr]
            model=self.model,
            db=self._db,  # type: ignore[arg-type]
        ).execute_union(sql, self.TORTOISE_APP_FIELD, self.TORTOISE_MODEL_FIELD, self._models)
        return instance_list

    def _clone(self) -> UnionQuery[MODEL]:
        cls = self.__class__
        union = cls.__new__(cls)
        union.model = self.model
        union._models = self._models
        union._union_query = None
        union._selects = self._selects
        union._db = self._db
        union._qs = self._qs
        union._all = self._all
        union._orderings = self._orderings
        union._limit = self._limit
        union._offset = self._offset
        return union

    @classmethod
    def _parse_orderings(cls, orderings: tuple[str, ...]) -> list[tuple[str, Order]]:
        new_ordering = []
        for ordering in orderings:
            new_ordering.append(QuerySet._resolve_ordering_string(ordering))
        return new_ordering

    def union(self, *other_qs: QuerySet[Any], all: bool = False) -> UnionQuery[MODEL]:
        """
        Return the union of QuerySets.

        :param other_qs: Another QuerySet(s) to union with.
        :return: A new UnionQuery representing the union of all QuerySets.
        """
        union = self._clone()
        union._models = {*union._models, *(qs.model for qs in other_qs)}
        union._qs = union._qs + other_qs
        union._all = union._all or all
        return union

    def order_by(self, *orderings: str) -> UnionQuery[MODEL]:
        """
        Accept args to filter by in format like this:

        .. code-block:: python3

            .order_by('name', '-id')

        A '-' before the name will result in descending sort order, default is ascending.

        :raises FieldError: If unknown field has been provided.
        """
        union = self._clone()
        union._orderings = self._parse_orderings(orderings)
        return union

    def limit(self, limit: int) -> UnionQuery[MODEL]:
        """
        Limits UnionQuery to given length.

        :raises ParamsError: Limit should be non-negative number.
        """
        if limit < 0:
            raise ParamsError("Limit should be non-negative number")

        union = self._clone()
        union._limit = limit
        return union

    def offset(self, offset: int) -> UnionQuery[MODEL]:
        """
        Query offset for UnionQuery.

        :raises ParamsError: Offset should be non-negative number.
        """
        if offset < 0:
            raise ParamsError("Offset should be non-negative number")

        union = self._clone()
        union._offset = offset
        return union

    def count(self) -> UnionCountQuery:
        """
        Return count of objects in union query.
        """
        self._choose_db_if_not_chosen()
        union_query_clone = self._clone()

        return UnionCountQuery(
            model=self.model,
            db=self._db,  # type: ignore[arg-type]
            union_query=union_query_clone,
        )
