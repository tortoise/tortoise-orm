from __future__ import annotations

import asyncio
import datetime
import decimal
from collections.abc import Callable, Iterable, Sequence
from copy import copy
from typing import TYPE_CHECKING, Any, cast

from pypika_tortoise.queries import QueryBuilder, Table
from pypika_tortoise.terms import Parameter

from tortoise.exceptions import OperationalError, UnSupportedError
from tortoise.expressions import Expression, ResolveContext
from tortoise.fields.base import DatabaseDefault
from tortoise.fields.relational import RelationalField

if TYPE_CHECKING:  # pragma: nocoverage
    from tortoise.backends.base.client import BaseDBAsyncClient
    from tortoise.fields.relational import (
        BackwardFKRelation,
        BackwardOneToOneRelation,
        ManyToManyFieldInstance,
    )
    from tortoise.filters import FilterInfoDict
    from tortoise.models import MODEL, Model
    from tortoise.query_utils import Prefetch
    from tortoise.queryset import QuerySet

EXECUTOR_CACHE: dict[
    tuple[str, str | None, str],
    tuple[list, str, list, str, str, dict[str, str]],
] = {}

CHUNK_SIZE = 2000


class BaseExecutor:
    FILTER_FUNC_OVERRIDE: dict[Callable, Callable] = {}
    EXPLAIN_PREFIX: str = "EXPLAIN"
    DB_NATIVE = {bytes, str, int, float, decimal.Decimal, datetime.datetime, datetime.date}

    def __init__(
        self,
        model: type[Model],
        db: BaseDBAsyncClient,
        prefetch_map: dict[str, set[str | Prefetch]] | None = None,
        prefetch_queries: dict[str, list[tuple[str | None, QuerySet]]] | None = None,
        select_related_idx: (
            list[tuple[type[Model], int, str, type[Model], Iterable[str | None]]] | None
        ) = None,
        related_alias_map: dict[str, str] | None = None,
    ) -> None:
        self.model = model
        self.db: BaseDBAsyncClient = db
        self.prefetch_map = prefetch_map or {}
        self._prefetch_queries = prefetch_queries or {}
        self.select_related_idx = select_related_idx
        # Per-query contract: related_alias_map must be passed fresh on every
        # execute_select() call and never reused across queries (or stored in
        # EXECUTOR_CACHE), as different queries can truncate distinct aliases
        # into the same hash/counter keys.
        self.related_alias_map = related_alias_map
        key = (self.db.connection_name, self.model._meta.schema, self.model._meta.db_table)
        if key not in EXECUTOR_CACHE:
            self.regular_columns, columns = self._prepare_insert_columns()
            self.insert_query = str(self._prepare_insert_statement(columns))
            self.regular_columns_all = self.regular_columns
            self.insert_query_all = self.insert_query
            if self.model._meta.generated_db_fields:
                self.regular_columns_all, columns_all = self._prepare_insert_columns(
                    include_generated=True
                )
                self.insert_query_all = str(
                    self._prepare_insert_statement(columns_all, has_generated=False)
                )

            table = self.model._meta.basetable
            basequery = cast(QueryBuilder, self.model._meta.basequery)
            self.delete_query = str(
                basequery.where(table[self.model._meta.db_pk_column] == self.parameter(0)).delete()
            )
            self.update_cache: dict[str, str] = {}

            EXECUTOR_CACHE[key] = (
                self.regular_columns,
                self.insert_query,
                self.regular_columns_all,
                self.insert_query_all,
                self.delete_query,
                self.update_cache,
            )

        else:
            (
                self.regular_columns,
                self.insert_query,
                self.regular_columns_all,
                self.insert_query_all,
                self.delete_query,
                self.update_cache,
            ) = EXECUTOR_CACHE[key]

    async def execute_explain(
        self, sql: str, output_fmt: str | None = None, **options: bool
    ) -> Any:
        if output_fmt:
            raise UnSupportedError("This database does not support different explain formats")

        if options:
            raise UnSupportedError("This database does not support explain options")

        sql = " ".join((self.EXPLAIN_PREFIX, sql))
        return (await self.db.execute_query(sql))[1]

    async def execute_select(
        self,
        sql: str,
        values: list | None = None,
        custom_fields: list | None = None,
    ) -> list:
        _, raw_results = await self.db.execute_query(sql, values)
        instance_list = []
        _split_cache: dict[str, str] = {}
        if self.select_related_idx and self.related_alias_map:
            _split_cache = dict(self.related_alias_map)
        for row_idx, row in enumerate(raw_results):
            if row_idx != 0 and row_idx % CHUNK_SIZE == 0:
                # Forcibly yield to the event loop to avoid blocking the event loop
                # when selecting a large number of rows
                await asyncio.sleep(0)

            if self.select_related_idx:
                _, current_idx, _, _, path = self.select_related_idx[0]
                row_items = list(dict(row).items())
                instance: Model = self.model._init_from_db(**dict(row_items[:current_idx]))
                instances: dict[Any, Any] = {path: instance}
                for model, index, *__, full_path in self.select_related_idx[1:]:
                    (*path, attr) = full_path
                    related_items = row_items[current_idx : current_idx + index]
                    if any(v is not None for _, v in related_items):
                        related_kwargs = {}
                        for k, v in related_items:
                            fname = _split_cache.get(k)
                            if fname is None:
                                fname = _split_cache[k] = k.split(".", 1)[1]
                            related_kwargs[fname] = v
                        obj = model._init_from_db(**related_kwargs)
                    elif index == 0:
                        # 0 signals that an empty "filler" object should be created in the case
                        # where a field of related model is selected but model itself isn't,
                        # e.g. .only("relatedmodel__field")
                        obj = model._init_from_db()
                    else:
                        obj = None
                    target = instances.get(tuple(path))
                    if target is not None:
                        object.__setattr__(target, f"_{attr}", obj)
                    if obj is not None:
                        instances[(*path, attr)] = obj
                    current_idx += index
            else:
                instance = self.model._init_from_db(**row)
            if custom_fields:
                for field in custom_fields:
                    object.__setattr__(instance, field, row[field])
            instance_list.append(instance)
        await self._execute_prefetch_queries(instance_list)
        return instance_list

    async def execute_union(
        self, sql: str, app_field: str, model_field: str, models: set[type[Model]]
    ) -> list:
        _, raw_results = await self.db.execute_query(sql)
        instance_list = []

        for row_idx, row in enumerate(raw_results):
            if row_idx != 0 and row_idx % CHUNK_SIZE == 0:
                # Forcibly yield to the event loop to avoid blocking the event loop
                # when selecting a large number of rows
                await asyncio.sleep(0)

            for model in models:
                if (
                    model._meta.app == row[app_field]
                    and model._meta._model.__name__ == row[model_field]
                ):
                    fields = row.keys()  # row is sqlite3.Row or dict
                    row = {
                        field: row[field]
                        for field in fields
                        if field not in (model_field, app_field)
                    }
                    instance_list.append(model._init_from_db(**row))
                    break

        return instance_list

    def _prepare_insert_columns(
        self, include_generated: bool = False
    ) -> tuple[list[str], list[str]]:
        regular_columns = []
        for column in self.model._meta.fields_db_projection:
            field_object = self.model._meta.fields_map[column]
            if include_generated or not field_object.generated:
                regular_columns.append(column)
        result_columns = [self.model._meta.fields_db_projection[c] for c in regular_columns]
        return regular_columns, result_columns

    def _prepare_insert_statement(
        self, columns: Sequence[str], has_generated: bool = True, ignore_conflicts: bool = False
    ) -> QueryBuilder:
        # Insert should implement returning new id to saved object
        # Each db has its own methods for it, so each implementation should
        # go to descendant executors
        query = (
            self.db.query_class.into(self.model._meta.basetable)
            .columns(*columns)
            .insert(*[self.parameter(i) for i in range(len(columns))])
        )
        if ignore_conflicts:
            query = query.on_conflict().do_nothing()
        return query

    async def _process_insert_result(self, instance: Model, results: Any) -> None:
        raise NotImplementedError()  # pragma: nocoverage

    def parameter(self, pos: int) -> Parameter:
        return Parameter(idx=pos + 1)

    def _has_db_default_values(self, instance: Model, columns: list[str]) -> bool:
        """Check whether any column on the instance still holds a DatabaseDefault sentinel."""

        if not self.model._meta.db_default_db_columns:
            return False
        for field_name in columns:
            if isinstance(getattr(instance, field_name, None), DatabaseDefault):
                return True
        return False

    def _build_insert_with_defaults(
        self,
        instance: Model,
        columns: list[str] | None = None,
        has_generated: bool = True,
        ignore_conflicts: bool = False,
    ) -> tuple[str, list[Any], list[str]]:
        """Build an INSERT query where DatabaseDefault fields are omitted.

        Returns ``(sql_string, values_list, db_default_columns)`` where:
        - *values_list* only contains bind values for non-DatabaseDefault fields.
        - *db_default_columns* lists the DB column names that were omitted from
          the INSERT (they will use the DB-level DEFAULT).
        """

        if columns is None:
            columns = self.regular_columns

        active_db_columns: list[str] = []
        values: list[Any] = []
        db_default_columns: list[str] = []

        for field_name in columns:
            field_object = self.model._meta.fields_map[field_name]
            value = getattr(instance, field_name)
            db_col = self.model._meta.fields_db_projection[field_name]
            if isinstance(value, DatabaseDefault):
                db_default_columns.append(db_col)
            else:
                active_db_columns.append(db_col)
                values.append(field_object.to_db_value(value, instance))

        table = self.model._meta.basetable

        if active_db_columns:
            insert_terms = [self.parameter(i) for i in range(len(active_db_columns))]
            query = (
                self.db.query_class.into(table).columns(*active_db_columns).insert(*insert_terms)
            )
        else:
            query = self.db.query_class.into(table).default_values()

        query = self._add_returning_to_insert(query, has_generated, db_default_columns)
        if ignore_conflicts:
            query = query.on_conflict().do_nothing()
        return str(query), values, db_default_columns

    def _get_returning_fields(
        self,
        has_generated: bool,
        db_default_columns: list[str],
    ) -> list[str]:
        """Compute the list of column names for a RETURNING clause.

        Combines generated fields (when *has_generated* is True) with
        *db_default_columns*, deduplicating in order.
        """
        returning_fields: list[str] = []
        if has_generated and (generated_fields := self.model._meta.generated_db_fields):
            returning_fields.extend(generated_fields)
        for col in db_default_columns:
            if col not in returning_fields:
                returning_fields.append(col)
        return returning_fields

    def _add_returning_to_insert(
        self,
        query: QueryBuilder,
        has_generated: bool,
        db_default_columns: list[str],
    ) -> QueryBuilder:
        """Hook for backends to add RETURNING clause.

        Base implementation does nothing (backends without RETURNING support).
        Override in PostgreSQL and SQLite executors.
        """
        return query

    async def _execute_insert_dynamic(
        self,
        instance: Model,
        columns: list[str],
        has_generated: bool,
    ) -> Any:
        """Execute a dynamic INSERT (with DEFAULT keywords) and return the raw result.

        Calls ``_build_insert_with_defaults`` to produce the SQL, then
        executes it via the DB client.
        """
        query, values, _db_default_columns = self._build_insert_with_defaults(
            instance, columns=columns, has_generated=has_generated
        )
        return await self.db.execute_insert(query, values)

    async def execute_insert(self, instance: Model) -> None:
        if not instance._custom_generated_pk:
            has_db_defaults = self._has_db_default_values(instance, self.regular_columns)

            if has_db_defaults:
                insert_result = await self._execute_insert_dynamic(
                    instance, self.regular_columns, has_generated=True
                )
            else:
                values = [
                    self.model._meta.fields_map[field_name].to_db_value(
                        getattr(instance, field_name), instance
                    )
                    for field_name in self.regular_columns
                ]
                insert_result = await self.db.execute_insert(self.insert_query, values)
            await self._process_insert_result(instance, insert_result)

        else:
            has_db_defaults = self._has_db_default_values(instance, self.regular_columns_all)

            if has_db_defaults:
                insert_result = await self._execute_insert_dynamic(
                    instance, self.regular_columns_all, has_generated=False
                )
                await self._process_insert_result(instance, insert_result)
            else:
                values = [
                    self.model._meta.fields_map[field_name].to_db_value(
                        getattr(instance, field_name), instance
                    )
                    for field_name in self.regular_columns_all
                ]
                await self.db.execute_insert(self.insert_query_all, values)

    async def _fetch_db_defaults_after_insert(self, instance: Model) -> None:
        """Fetch DB-applied default values via SELECT after INSERT.

        Called only for non-RETURNING backends when db_default fields
        were set to DEFAULT in the INSERT.
        Guarded by Meta.fetch_db_defaults.
        """

        if not self.model._meta.fetch_db_defaults:
            return

        db_default_db_columns = self.model._meta.db_default_db_columns
        if not db_default_db_columns:
            return

        # Determine which fields still have DatabaseDefault (not populated by RETURNING)
        fields_to_fetch = []
        db_projection_reverse = self.model._meta.fields_db_projection_reverse
        for db_col in db_default_db_columns:
            model_field = db_projection_reverse.get(db_col, db_col)
            if isinstance(getattr(instance, model_field, None), DatabaseDefault):
                fields_to_fetch.append(db_col)

        if not fields_to_fetch:
            return

        # Need PK to SELECT
        if instance.pk is None:
            return

        # Build SELECT via pypika for proper quoting
        table = self.model._meta.basetable
        pk_col = self.model._meta.db_pk_column
        query = (
            self.db.query_class.from_(table)
            .select(*fields_to_fetch)
            .where(table[pk_col] == self.parameter(0))
        )
        pk_value = self.model._meta.pk.to_db_value(instance.pk, instance)
        _, rows = await self.db.execute_query(str(query), [pk_value])

        if rows:
            row = rows[0]
            for db_col in fields_to_fetch:
                model_field = db_projection_reverse.get(db_col, db_col)
                field_object = self.model._meta.fields_map[model_field]
                raw_value = row.get(db_col)
                setattr(instance, model_field, field_object.to_python_value(raw_value))

    def get_update_sql(
        self,
        update_fields: Iterable[str] | None,
        expressions: dict[str, Expression] | None,
    ) -> str:
        """
        Generates the SQL for updating a model depending on provided update_fields.
        Result is cached for performance.
        """
        key = ",".join(update_fields) if update_fields else ""
        if not expressions and key in self.update_cache:
            return self.update_cache[key]
        expressions = expressions or {}
        table = self.model._meta.basetable
        query = self.db.query_class.update(table)
        parameter_idx = 0
        for field in update_fields or self.model._meta.fields_db_projection.keys():
            db_column = self.model._meta.fields_db_projection[field]
            field_object = self.model._meta.fields_map[field]
            if field_object.generated:
                if update_fields:
                    raise OperationalError(f"Can't update generated field {field}")
                continue
            if not field_object.pk:
                if field not in expressions:
                    query = query.set(db_column, self.parameter(parameter_idx))
                    parameter_idx += 1
                else:
                    value = (
                        expressions[field]
                        .resolve(
                            ResolveContext(
                                model=self.model,
                                table=table,
                                annotations={},
                                custom_filters={},
                            )
                        )
                        .term
                    )
                    query = query.set(db_column, value)

        query = query.where(table[self.model._meta.db_pk_column] == self.parameter(parameter_idx))

        sql = query.get_sql()
        if not expressions:
            self.update_cache[key] = sql
        return sql

    async def execute_update(
        self, instance: type[Model] | Model, update_fields: Iterable[str] | None
    ) -> int:

        user_specified = update_fields is not None
        source_fields: list[str] = (
            list(update_fields)
            if update_fields is not None
            else list(self.model._meta.fields_db_projection.keys())
        )

        effective_fields: list[str] = []
        for field in source_fields:
            field_obj = self.model._meta.fields_map[field]
            if field_obj.pk:
                if user_specified:
                    raise OperationalError(
                        f"Can't update pk field, use `{self.model.__name__}.create` instead."
                    )
                continue
            if field_obj.generated:
                if user_specified:
                    raise OperationalError(f"Can't update generated field {field}")
                continue
            instance_field = getattr(instance, field)
            if isinstance(instance_field, DatabaseDefault):
                continue
            effective_fields.append(field)

        if not effective_fields:
            return 0

        values = []
        expressions = {}
        for field in effective_fields:
            instance_field = getattr(instance, field)
            if isinstance(instance_field, Expression):
                expressions[field] = instance_field
            else:
                field_obj = self.model._meta.fields_map[field]
                values.append(field_obj.to_db_value(instance_field, instance))

        values.append(self.model._meta.pk.to_db_value(instance.pk, instance))
        return (
            await self.db.execute_query(self.get_update_sql(effective_fields, expressions), values)
        )[0]

    async def execute_delete(self, instance: type[Model] | Model) -> int:
        return (
            await self.db.execute_query(
                self.delete_query, [self.model._meta.pk.to_db_value(instance.pk, instance)]
            )
        )[0]

    async def _prefetch_reverse_relation(
        self,
        instance_list: Iterable[Model],
        field: str,
        related_query: tuple[str | None, QuerySet],
    ) -> Iterable[Model]:
        to_attr, related_queryset = related_query
        related_objects_for_fetch: dict[str, list] = {}
        related_field: BackwardFKRelation = self.model._meta.fields_map[field]  # type: ignore
        related_field_name = related_field.to_field_instance.model_field_name
        relation_field = related_field.relation_field

        for instance in instance_list:
            if relation_field not in related_objects_for_fetch:
                related_objects_for_fetch[relation_field] = []
            related_objects_for_fetch[relation_field].append(
                instance._meta.fields_map[related_field_name].to_db_value(
                    getattr(instance, related_field_name), instance
                )
            )

        related_queryset.resolve_ordering(
            related_queryset.model, related_queryset.model._meta.basetable, [], {}
        )
        related_queryset = related_queryset.filter(
            **{f"{k}__in": v for k, v in related_objects_for_fetch.items()}
        )
        # A limit or offset applies to the related objects of each instance
        limit = related_queryset._limit
        sliced = (
            related_queryset._is_sliced()
            and len(set(related_objects_for_fetch[relation_field])) > 1
        )
        if sliced:
            related_object_list = await related_queryset._fetch_sliced_per_group(relation_field)
        else:
            related_object_list = await related_queryset

        related_object_map: dict[str, list] = {}
        for entry in related_object_list:
            object_id = getattr(entry, relation_field)
            if object_id in related_object_map:
                related_object_map[object_id].append(entry)
            else:
                related_object_map[object_id] = [entry]
        for instance in instance_list:
            relation_container = getattr(instance, field)
            relation_container._set_result_for_query(
                related_object_map.get(getattr(instance, related_field_name), [])[:limit],
                to_attr,
            )
        return instance_list

    async def _prefetch_reverse_o2o_relation(
        self,
        instance_list: Iterable[Model],
        field: str,
        related_query: tuple[str | None, QuerySet],
    ) -> Iterable[Model]:
        to_attr, related_queryset = related_query
        related_objects_for_fetch: dict[str, list] = {}
        related_field: BackwardOneToOneRelation = self.model._meta.fields_map[field]  # type: ignore
        related_field_name = related_field.to_field_instance.model_field_name
        relation_field = related_field.relation_field

        for instance in instance_list:
            if relation_field not in related_objects_for_fetch:
                related_objects_for_fetch[relation_field] = []
            related_objects_for_fetch[relation_field].append(
                instance._meta.fields_map[related_field_name].to_db_value(
                    getattr(instance, related_field_name), instance
                )
            )

        related_object_list = await related_queryset.filter(
            **{f"{k}__in": v for k, v in related_objects_for_fetch.items()}
        )

        related_object_map = {}
        for entry in related_object_list:
            object_id = getattr(entry, relation_field)
            related_object_map[object_id] = entry

        for instance in instance_list:
            obj = related_object_map.get(getattr(instance, related_field_name))
            setattr(
                instance,
                f"_{field}",
                obj,
            )
            if to_attr:
                setattr(instance, to_attr, obj)
        return instance_list

    async def _prefetch_m2m_relation(
        self,
        instance_list: Iterable[MODEL],
        field: str,
        related_query: tuple[str | None, QuerySet],
    ) -> Iterable[MODEL]:
        to_attr, related_queryset = related_query
        pk_field = self.model._meta.pk
        instance_id_set: set = {
            pk_field.to_db_value(instance.pk, instance) for instance in instance_list
        }

        field_object: ManyToManyFieldInstance = self.model._meta.fields_map[field]  # type: ignore

        related_pk_field = related_queryset.model._meta.pk
        related_pk_field_name = related_pk_field.model_field_name
        fields_for_select = related_queryset._fields_for_select
        if fields_for_select and related_pk_field_name not in fields_for_select:
            related_queryset = related_queryset.only(
                *related_queryset._fields_for_select, related_pk_field_name
            )
        through_table = Table(field_object.through, schema=field_object.through_schema)
        backward_key = field_object.backward_key
        forward_key = field_object.forward_key
        backward_field = through_table[backward_key]
        forward_field = through_table[forward_key]
        subquery = (
            self.db.query_class.from_(through_table)
            .select(backward_field, forward_field)
            .where(backward_field.isin(instance_id_set))
        )
        # A limit or offset applies to the related objects of each instance
        limit = related_queryset._limit
        if related_queryset._is_sliced() and len(instance_id_set) > 1:
            subquery = self._slice_through_rows(related_queryset, field_object, subquery)
            related_queryset = related_queryset._without_slice()
        _, through_rows = await self.db.execute_query(*subquery.get_parameterized_sql())
        if not through_rows:
            for instance in instance_list:
                getattr(instance, field)._set_result_for_query([], to_attr)
            return instance_list

        reverse_map: dict = {}
        for row in through_rows:
            forward_key_value = related_pk_field.to_python_value(row[forward_key])
            backward_key_value = pk_field.to_python_value(row[backward_key])
            reverse_map.setdefault(forward_key_value, []).append(backward_key_value)
        related_objects = await related_queryset.filter(pk__in=list(reverse_map))
        relation_map: dict = {}
        for related_object in related_objects:
            for instance_pk in reverse_map.get(related_object.pk, []):
                relation_map.setdefault(instance_pk, []).append(related_object)

        for instance in instance_list:
            relation_container = getattr(instance, field)
            relation_container._set_result_for_query(
                relation_map.get(instance.pk, [])[:limit], to_attr
            )
        return instance_list

    def _slice_through_rows(
        self,
        related_queryset: QuerySet,
        field: ManyToManyFieldInstance,
        through_query: QueryBuilder,
    ) -> QueryBuilder:
        """
        Restrict the rows of a through table to the ones that are within the limit and offset
        of ``related_queryset`` for their instance.
        """
        related_meta = related_queryset.model._meta
        through = through_query.as_("_through")
        backward, forward = through[field.backward_key], through[field.forward_key]
        keys_query, orders = related_queryset._clone()._make_keys_query()
        keys = keys_query.where(
            related_meta.basetable[related_meta.db_pk_column].isin(
                self.db.query_class.from_(through).select(forward)
            )
        ).as_("_keys")
        numbered = (
            self.db.query_class.from_(through)
            .join(keys)
            .on(forward == keys["_pk"])  # type:ignore[arg-type]
            .select(
                backward,
                forward,
                related_queryset._number_rows(backward, keys, orders).as_("_row"),
            )
            .as_("_numbered")
        )
        return (
            self.db.query_class.from_(numbered)
            .select(numbered[field.backward_key], numbered[field.forward_key])
            .distinct()
            .where(related_queryset._in_slice(numbered["_row"]))
        )

    async def _prefetch_direct_relation(
        self,
        instance_list: Iterable[Model],
        field: str,
        related_query: tuple[str | None, QuerySet],
    ) -> Iterable[Model]:
        to_attr, related_queryset = related_query
        related_objects_for_fetch: dict[str, list] = {}
        relation_key_field = f"{field}_id"
        model_to_field: dict[type[Model], str] = {}
        for instance in instance_list:
            if (value := getattr(instance, relation_key_field)) is not None:
                if (model_cls := instance.__class__) in model_to_field:
                    key = model_to_field[model_cls]
                else:
                    related_field = cast(RelationalField, instance._meta.fields_map[field])
                    model_to_field[model_cls] = key = related_field.to_field
                    if key not in related_objects_for_fetch:
                        related_objects_for_fetch[key] = []
                if value not in (values := related_objects_for_fetch[key]):
                    values.append(value)
            else:
                setattr(instance, field, None)
                if to_attr:
                    setattr(instance, to_attr, None)

        if related_objects_for_fetch:
            conditions: dict[str, Any] = {}
            for k, v in related_objects_for_fetch.items():
                if len(v) == 1:
                    v = v[0]
                else:
                    k += "__in"
                conditions[k] = v
            related_object_list = await related_queryset.filter(**conditions)
            if len(model_to_field) > 1:
                related_object_map = {
                    getattr(obj, model_to_field[obj.__class__]): obj for obj in related_object_list
                }
            else:
                related_object_map = {getattr(obj, key): obj for obj in related_object_list}
            for instance in instance_list:
                obj = related_object_map.get(getattr(instance, relation_key_field))
                setattr(instance, field, obj)
                if to_attr:
                    setattr(instance, to_attr, obj)
        return instance_list

    def _make_prefetch_queries(self) -> None:
        for field_name, forwarded_prefetches in self.prefetch_map.items():
            to_attr = None
            if field_name in self._prefetch_queries:
                to_attr, related_query = self._prefetch_queries[field_name][0]
            else:
                relation_field = self.model._meta.fields_map[field_name]
                related_model: type[Model] = relation_field.related_model  # type: ignore
                related_query = related_model.all().using_db(self.db)
                related_query.query = copy(related_query.model._meta.basequery)  # type:ignore[assignment]
            if forwarded_prefetches:
                related_query = related_query.prefetch_related(*forwarded_prefetches)
            self._prefetch_queries.setdefault(field_name, []).append((to_attr, related_query))

    async def _do_prefetch(
        self,
        instance_id_list: Iterable[Model],
        field: str,
        related_query: tuple[str | None, QuerySet],
    ) -> Iterable[Model]:
        if field in self.model._meta.backward_fk_fields:
            return await self._prefetch_reverse_relation(instance_id_list, field, related_query)

        if field in self.model._meta.backward_o2o_fields:
            return await self._prefetch_reverse_o2o_relation(instance_id_list, field, related_query)

        if field in self.model._meta.m2m_fields:
            return await self._prefetch_m2m_relation(instance_id_list, field, related_query)
        return await self._prefetch_direct_relation(instance_id_list, field, related_query)

    async def _execute_prefetch_queries(self, instance_list: Iterable[Model]) -> Iterable[Model]:
        if instance_list and (self.prefetch_map or self._prefetch_queries):
            self._make_prefetch_queries()
            prefetch_tasks = []
            for field, related_queries in self._prefetch_queries.items():
                for related_query in related_queries:
                    prefetch_tasks.append(self._do_prefetch(instance_list, field, related_query))
            await asyncio.gather(*prefetch_tasks)

        return instance_list

    async def fetch_for_list(self, instance_list: Iterable[Model], *args: str) -> Iterable[Model]:
        self.prefetch_map = {}
        for relation in args:
            first_level_field, __, forwarded_prefetch = relation.partition("__")
            if first_level_field not in self.model._meta.fetch_fields:
                raise OperationalError(
                    f"relation {first_level_field} for {self.model._meta.db_table} not found"
                )

            if first_level_field not in self.prefetch_map:
                self.prefetch_map[first_level_field] = set()

            if forwarded_prefetch:
                self.prefetch_map[first_level_field].add(forwarded_prefetch)

        await self._execute_prefetch_queries(instance_list)
        return instance_list

    @classmethod
    def get_overridden_filter_func(
        cls, filter_func: Callable, filter_info: FilterInfoDict | None = None
    ) -> Callable | None:
        return cls.FILTER_FUNC_OVERRIDE.get(filter_func)
