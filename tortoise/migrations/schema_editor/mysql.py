from __future__ import annotations

from copy import copy

from tortoise.exceptions import BaseORMException
from tortoise.fields.base import CASCADE, DB_DEFAULT_NOT_SET, Field
from tortoise.fields.relational import ForeignKeyFieldInstance, ManyToManyFieldInstance
from tortoise.migrations.schema_editor.base import BaseSchemaEditor
from tortoise.models import Model
from tortoise.schema_quoting import MySQLQuotingMixin


class MySQLSchemaEditor(MySQLQuotingMixin, BaseSchemaEditor):
    DIALECT = "mysql"
    TABLE_CREATE_TEMPLATE = "CREATE TABLE {table_name} ({fields}){extra}{comment};"
    FIELD_TEMPLATE = "`{name}` {type} {nullable} {unique}{primary}{comment}"
    INDEX_CREATE_TEMPLATE = "{index_type}KEY `{index_name}` ({fields}){extra}"
    UNIQUE_CONSTRAINT_CREATE_TEMPLATE = "UNIQUE KEY `{index_name}` ({fields})"
    CHECK_CONSTRAINT_CREATE_TEMPLATE = "CONSTRAINT `{name}` CHECK ({check})"
    GENERATED_PK_TEMPLATE = "`{field_name}` {generated_sql}{comment}"
    FK_TEMPLATE = (
        "{constraint}FOREIGN KEY (`{db_column}`)"
        " REFERENCES {table} (`{field}`) ON DELETE {on_delete}"
    )
    M2M_TABLE_TEMPLATE = (
        "CREATE TABLE {table_name} (\n"
        "    `{backward_key}` {backward_type} NOT NULL,\n"
        "    `{forward_key}` {forward_type} NOT NULL,\n"
        "    {backward_fk},\n"
        "    {forward_fk}\n"
        "){extra}{comment};"
    )
    M2M_TABLE_NO_CONSTRAINT_TEMPLATE = (
        "CREATE TABLE {table_name} (\n"
        "    `{backward_key}` {backward_type} NOT NULL,\n"
        "    `{forward_key}` {forward_type} NOT NULL\n"
        "){extra}{comment};"
    )
    RENAME_TABLE_TEMPLATE = "RENAME TABLE {old_table} TO {new_table}"
    DELETE_TABLE_TEMPLATE = "DROP TABLE {table}"
    ADD_FIELD_TEMPLATE = "ALTER TABLE {table} ADD COLUMN {definition}"
    ALTER_FIELD_TEMPLATE = "ALTER TABLE {table} {changes}"
    ALTER_FIELD_SET_DEFAULT_TEMPLATE = "ALTER COLUMN `{column}` SET DEFAULT ({default})"
    ALTER_FIELD_DROP_DEFAULT_TEMPLATE = "ALTER COLUMN `{column}` DROP DEFAULT"
    RENAME_FIELD_TEMPLATE = "ALTER TABLE {table} RENAME COLUMN `{old_column}` TO `{new_column}`"
    DELETE_FIELD_TEMPLATE = "ALTER TABLE {table} DROP COLUMN `{column}`"
    DROP_INDEX_TEMPLATE = "DROP INDEX `{name}` ON {table}"
    RENAME_INDEX_TEMPLATE = "ALTER TABLE {table} RENAME INDEX `{old_name}` TO `{new_name}`"
    RENAME_CONSTRAINT_TEMPLATE = RENAME_INDEX_TEMPLATE

    def __init__(self, connection, atomic: bool = True, collect_sql: bool = False) -> None:
        super().__init__(connection, atomic, collect_sql=collect_sql)
        self._field_indexes: list[str] = []
        self._foreign_keys: list[str] = []

    def _table_generate_extra(self, table: str) -> str:
        charset = getattr(self.client, "charset", None)
        return f" CHARACTER SET {charset}" if charset else ""

    def _get_table_comment_sql(self, table: str, comment: str) -> str:
        return f" COMMENT='{self._escape_comment(comment)}'"

    def _get_column_comment_sql(self, table: str, column: str, comment: str) -> str:
        return f" COMMENT '{self._escape_comment(comment)}'"

    def _get_fk_reference_string(
        self,
        constraint_name: str,
        db_field: str,
        table: str,
        field: str,
        on_delete: str,
        comment: str,
    ) -> str:
        constraint = f"CONSTRAINT `{constraint_name}` " if constraint_name else ""
        fk = self.FK_TEMPLATE.format(
            constraint=constraint,
            db_column=db_field,
            table=table,
            field=field,
            on_delete=on_delete,
        )
        if constraint_name:
            self._foreign_keys.append(fk)
            return ""
        return fk

    def _get_inner_statements(self) -> list[str]:
        extra = self._foreign_keys + list(dict.fromkeys(self._field_indexes))
        self._field_indexes.clear()
        self._foreign_keys.clear()
        return extra

    def _get_index_sql(
        self,
        model: type[Model],
        field_names: list[str],
        safe: bool = False,
        index_name: str | None = None,
        index_type: str | None = None,
        extra: str | None = None,
    ) -> str:
        _ = safe
        index_sql = self.INDEX_CREATE_TEMPLATE.format(
            index_name=index_name or self._generate_index_name("idx", model, field_names),
            fields=", ".join([self.quote(f) for f in field_names]),
            index_type=f"{index_type} " if index_type else "",
            extra=f"{extra}" if extra else "",
        )
        self._field_indexes.append(index_sql)
        return ""

    def _format_m2m_fk(self, table: str, column: str, target_table: str, target_field: str) -> str:
        return self.FK_TEMPLATE.format(
            constraint="",
            db_column=column,
            table=target_table,
            field=target_field,
            on_delete=CASCADE,
        )

    def _get_unique_index_sql(
        self, table_name: str, field_names: list[str], schema: str | None = None
    ) -> str:
        return self.UNIQUE_CONSTRAINT_CREATE_TEMPLATE.format(
            index_name=self._generate_index_name_for_table("uidx", table_name, field_names),
            fields=", ".join([self.quote(f) for f in field_names]),
        )

    def _get_m2m_table_definition(
        self, model: type[Model], field: ManyToManyFieldInstance
    ) -> str | None:
        if field._generated:
            return None
        related_model = field.related_model
        if not related_model:
            return None
        m2m_schema = model._meta.schema
        backward_fk = self._format_m2m_fk(
            field.through,
            field.backward_key,
            self._qualify_table_name(model._meta.db_table, model._meta.schema),
            model._meta.db_pk_column,
        )
        forward_fk = self._format_m2m_fk(
            field.through,
            field.forward_key,
            self._qualify_table_name(related_model._meta.db_table, related_model._meta.schema),
            related_model._meta.db_pk_column,
        )
        template = self._m2m_table_template(field)
        m2m_create_string = template.format(
            table_name=self._qualify_table_name(field.through, m2m_schema),
            backward_table=self._qualify_table_name(model._meta.db_table, model._meta.schema),
            forward_table=self._qualify_table_name(
                related_model._meta.db_table, related_model._meta.schema
            ),
            backward_field=model._meta.db_pk_column,
            forward_field=related_model._meta.db_pk_column,
            backward_key=field.backward_key,
            backward_type=model._meta.pk.get_for_dialect(self.DIALECT, "SQL_TYPE"),
            forward_key=field.forward_key,
            forward_type=related_model._meta.pk.get_for_dialect(self.DIALECT, "SQL_TYPE"),
            backward_fk=backward_fk,
            forward_fk=forward_fk,
            extra=self._table_generate_extra(table=field.through),
            comment=self._get_table_comment_sql(table=field.through, comment=field.description)
            if field.description
            else "",
        )
        m2m_create_string += self._post_table_hook()
        if field.unique:
            unique_index_sql = self._get_unique_index_sql(
                field.through, [field.backward_key, field.forward_key], schema=m2m_schema
            )
            if unique_index_sql.endswith(";"):
                m2m_create_string += "\n" + unique_index_sql
            else:
                lines = m2m_create_string.splitlines()
                if len(lines) > 1:
                    lines[-2] += ","
                    indent = "    "
                    lines.insert(-1, indent + unique_index_sql)
                    m2m_create_string = "\n".join(lines)
        return m2m_create_string

    async def add_field(self, model, field_name) -> None:
        """Override to work around MySQL error 1674.

        MySQL rejects ``ALTER TABLE ADD COLUMN ... DEFAULT (expr)`` when
        the expression is non-deterministic (e.g. ``RANDOM_BYTES``).
        We split the operation into two statements: ADD COLUMN without the
        default, then ALTER COLUMN SET DEFAULT.
        """
        from copy import copy

        from tortoise.fields.db_defaults import SqlDefault

        field = model._meta.fields_map[field_name]
        if field.has_db_default() and isinstance(field.db_default, SqlDefault):
            default_sql = field.db_default.get_sql(dialect=self.DIALECT)
            # Swap in a copy without db_default so the base add_field skips it,
            # avoiding temporary mutation of the shared field object.
            temp_field = copy(field)
            temp_field.db_default = DB_DEFAULT_NOT_SET
            model._meta.fields_map[field_name] = temp_field
            try:
                await super().add_field(model, field_name)
            finally:
                model._meta.fields_map[field_name] = field
            # Now set the expression default separately
            db_field = field.source_field or field_name
            table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
            await self._run_sql(
                self.ALTER_FIELD_TEMPLATE.format(
                    table=table,
                    changes=self.ALTER_FIELD_SET_DEFAULT_TEMPLATE.format(
                        column=db_field, default=default_sql
                    ),
                )
            )
            return
        await super().add_field(model, field_name)

    def _get_add_field_sql(self, table: str, definition: str) -> str:
        # The foreign key of the new column is a separate clause, add it in the same statement
        return super()._get_add_field_sql(
            table, ", ADD ".join([definition, *self._get_inner_statements()])
        )

    async def _get_fk_names(
        self, model: type[Model], field: ForeignKeyFieldInstance, column: str
    ) -> list[str]:
        """Names of the foreign keys on a column, from the database if possible."""
        if not self.collect_sql:
            try:
                _, rows = await self.client.execute_query(
                    "SELECT DISTINCT CONSTRAINT_NAME AS fk_name "
                    "FROM information_schema.key_column_usage "
                    "WHERE TABLE_SCHEMA = COALESCE(%s, DATABASE()) "
                    "AND TABLE_NAME = %s AND COLUMN_NAME = %s "
                    "AND REFERENCED_TABLE_NAME IS NOT NULL",
                    [model._meta.schema, model._meta.db_table, column],
                )
                return [row["fk_name"] for row in rows]
            except (BaseORMException, NotImplementedError):
                # Introspection unavailable, fall back to the generated name
                pass
        if not field.db_constraint:
            return []
        to_field = field.to_field_instance
        return [
            self._generate_fk_name(
                model._meta.db_table,
                column,
                field.related_model._meta.db_table,
                to_field.source_field or to_field.model_field_name,
            )
        ]

    async def remove_field(self, model: type[Model], field: Field) -> None:
        # MySQL refuses to drop a column that is used by a foreign key (error 1828)
        if isinstance(field, ForeignKeyFieldInstance):
            key_field = model._meta.fields_map[field.source_field or field.model_field_name]
            column = key_field.source_field or key_field.model_field_name
            table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
            for name in await self._get_fk_names(model, field, column):
                await self._run_sql(f"ALTER TABLE {table} DROP FOREIGN KEY {self.quote(name)}")
        await super().remove_field(model, field)

    async def add_index(self, model, index) -> None:
        # MySQL's _get_index_sql stores SQL in _field_indexes for inline CREATE TABLE
        # and returns "".  For standalone ADD INDEX we need an explicit CREATE INDEX.
        index.resolve_expressions(model)
        index_name = self._index_name_for_model(model, index)
        table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
        fields_sql = ", ".join([self.quote(f) for f in index.field_names])
        index_type = f"{index.INDEX_TYPE} " if index.INDEX_TYPE else ""
        await self._run_sql(f"CREATE {index_type}INDEX `{index_name}` ON {table} ({fields_sql});")

    async def _create_missing_fk_index(self, model: type[Model], field_names: list[str]) -> None:
        """Create a simple index on a FK column if dropping the only index that covers it.

        MySQL requires at least one index whose leading column matches a FK column.
        When a composite index (e.g. (category_id, is_active)) is the only index
        covering the FK column and we need to drop it, MySQL refuses with error 1553.
        Following Django's approach, we create a simple replacement index first.
        """
        if not field_names:
            return
        # Ensure we're working with DB column names, not model field names
        resolved = self._resolve_fields_to_columns(model, field_names)
        first_col = resolved[0]
        # Check if first_col corresponds to a FK field on the model
        is_fk = False
        for field_obj in model._meta.fields_map.values():
            if isinstance(field_obj, ForeignKeyFieldInstance):
                fk_col = field_obj.source_field or field_obj.model_field_name
                if fk_col == first_col:
                    is_fk = True
                    break
        if not is_fk:
            return
        # Count indexes whose first column is this FK column
        table_name = model._meta.db_table
        query = (
            "SELECT INDEX_NAME FROM information_schema.statistics "
            f"WHERE TABLE_NAME = '{table_name}' "  # nosec B608
            "AND TABLE_SCHEMA = DATABASE() "
            f"AND COLUMN_NAME = '{first_col}' "  # nosec B608
            "AND SEQ_IN_INDEX = 1"
        )
        _, rows = await self.client.execute_query(query)
        if len(rows) <= 1:
            # The only covering index is the one being dropped; create a replacement.
            # Use "_fk_idx" prefix to avoid name collision with the index being dropped.
            table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
            idx_name = self._generate_index_name_for_table("fkidx", table_name, [first_col])
            await self._run_sql(f"CREATE INDEX `{idx_name}` ON {table} ({self.quote(first_col)});")

    async def remove_index(self, model, index) -> None:
        index.resolve_expressions(model)
        await self._create_missing_fk_index(model, index.field_names)
        await super().remove_index(model, index)

    async def remove_constraint(self, model, constraint) -> None:
        from tortoise.migrations.constraints import CheckConstraint, UniqueConstraint

        if isinstance(constraint, CheckConstraint):
            table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
            await self._run_sql(f"ALTER TABLE {table} DROP CHECK `{constraint.name}`")
            return
        if isinstance(constraint, UniqueConstraint) and constraint.fields:
            resolved_fields = self._resolve_fields_to_columns(model, constraint.fields)
            await self._create_missing_fk_index(model, resolved_fields)
        constraint_name = await self._resolve_constraint_name(model, constraint)
        await self._run_sql(
            self.DROP_INDEX_TEMPLATE.format(
                table=self._qualify_table_name(model._meta.db_table, model._meta.schema),
                name=constraint_name,
            )
        )

    def _build_modify_column_sql(
        self, model: type[Model], field: Field, qualified_table: str
    ) -> str:
        """Build a complete MODIFY COLUMN clause including DEFAULT and COMMENT."""
        db_field = field.source_field or field.model_field_name
        sql_type = field.get_for_dialect(self.DIALECT, "SQL_TYPE")
        nullable = "NULL" if field.null else "NOT NULL"
        default = ""
        if field.has_db_default():
            db_default = field.db_default
            if hasattr(db_default, "get_sql"):
                default_sql = db_default.get_sql(dialect=self.DIALECT)  # ty:ignore[not-callable]
            else:
                db_val = field.to_db_value(db_default, model)
                default_sql = self._escape_default_value(db_val)
            default = f" DEFAULT {default_sql}"
        comment = ""
        if field.description:
            comment = f" COMMENT '{self._escape_comment(field.description)}'"
        return (
            f"ALTER TABLE {qualified_table} MODIFY COLUMN"
            f" {self.quote(db_field)} {sql_type} {nullable}{default}{comment}"
        )

    async def _alter_field(self, model: type[Model], old_field: Field, new_field: Field) -> None:
        # MySQL does not support ALTER COLUMN ... SET/DROP NOT NULL or ALTER COLUMN ... TYPE.
        # It requires MODIFY COLUMN with the full column type specification.
        # MODIFY COLUMN resets the entire column definition, so we must include
        # all attributes (type, nullability, DEFAULT, COMMENT) in a single statement.
        old_sql_type = old_field.get_for_dialect(self.DIALECT, "SQL_TYPE")
        new_sql_type = new_field.get_for_dialect(self.DIALECT, "SQL_TYPE")
        null_changed = old_field.null != new_field.null
        type_changed = old_sql_type != new_sql_type

        if null_changed or type_changed:
            qualified_table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
            await self._run_sql(self._build_modify_column_sql(model, new_field, qualified_table))
            # Patch old_field copy so base skips changes already handled by MODIFY
            old_field = copy(old_field)
            old_field.null = new_field.null
            old_field.db_default = new_field.db_default
            old_field.description = new_field.description
            for attr in ("max_length", "max_digits", "decimal_places"):
                if hasattr(new_field, attr):
                    setattr(old_field, attr, getattr(new_field, attr))

        await super()._alter_field(model, old_field, new_field)

    async def _alter_column_comment(
        self, model: type[Model], old_field: Field, new_field: Field
    ) -> None:
        """Emit MODIFY COLUMN with full column definition for MySQL.

        MySQL has no standalone COMMENT ON COLUMN statement, so changing the
        comment requires re-issuing MODIFY COLUMN with all attributes.
        """
        qualified_table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
        await self._run_sql(self._build_modify_column_sql(model, new_field, qualified_table))

    async def add_constraint(self, model, constraint) -> None:
        from tortoise.migrations.constraints import CheckConstraint

        if isinstance(constraint, CheckConstraint):
            table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
            constraint_sql = self.CHECK_CONSTRAINT_CREATE_TEMPLATE.format(
                name=constraint.name,
                check=constraint.check,
            )
            await self._run_sql(
                self.ADD_CONSTRAINT_TEMPLATE.format(table=table, constraint=constraint_sql)
            )
            return
        if hasattr(constraint, "condition") and constraint.condition:
            raise NotImplementedError(
                f"Partial unique indexes (condition) are not supported on {self.DIALECT}. "
                "Use PostgreSQL for conditional unique constraints."
            )
        resolved_fields = self._resolve_fields_to_columns(model, constraint.fields)
        table = self._qualify_table_name(model._meta.db_table, model._meta.schema)
        index_name = constraint.name or self._generate_index_name_for_table(
            "uidx", model._meta.db_table, resolved_fields
        )
        columns = ", ".join([self.quote(f) for f in resolved_fields])
        await self._run_sql(f"ALTER TABLE {table} ADD UNIQUE KEY `{index_name}` ({columns})")

    async def _get_unique_constraint_names_from_db(
        self, table_name: str, column_names: list[str], schema: str | None = None
    ) -> list[str]:
        """Query information_schema for unique constraint names matching exact column set."""
        col_count = len(column_names)
        col_list = ",".join(f"'{c}'" for c in column_names)
        query = (
            "SELECT tc.CONSTRAINT_NAME "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME "
            "AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA "
            "AND tc.TABLE_NAME = kcu.TABLE_NAME "
            f"WHERE tc.TABLE_NAME = '{table_name}' "  # nosec B608
            "AND tc.TABLE_SCHEMA = DATABASE() "
            "AND tc.CONSTRAINT_TYPE = 'UNIQUE' "
            f"AND kcu.COLUMN_NAME IN ({col_list}) "
            "GROUP BY tc.CONSTRAINT_NAME "
            f"HAVING COUNT(DISTINCT kcu.COLUMN_NAME) = {col_count} "
            "AND COUNT(DISTINCT kcu.COLUMN_NAME) = ("
            "  SELECT COUNT(*) FROM information_schema.key_column_usage kcu2 "
            "  WHERE kcu2.CONSTRAINT_NAME = tc.CONSTRAINT_NAME "
            "  AND kcu2.TABLE_SCHEMA = tc.TABLE_SCHEMA "
            "  AND kcu2.TABLE_NAME = tc.TABLE_NAME"
            ")"
        )
        _, rows = await self.client.execute_query(query)
        return [row["CONSTRAINT_NAME"] for row in rows]
