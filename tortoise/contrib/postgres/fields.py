from __future__ import annotations

from collections.abc import Sequence
from enum import Enum, IntEnum
from typing import TYPE_CHECKING, Any

from tortoise.exceptions import ConfigurationError, ValidationError
from tortoise.fields import Field

if TYPE_CHECKING:  # pragma: nocoverage
    from tortoise.models import Model


class TSVectorField(Field[str]):
    SQL_TYPE = "TSVECTOR"
    field_type = str
    allows_generated = True

    def __init__(
        self,
        source_fields: Sequence[str] | str | None = None,
        config: str | None = None,
        weights: Sequence[str] | None = None,
        stored: bool = True,
        **kwargs: Any,
    ) -> None:
        if isinstance(source_fields, str):
            source_fields = (source_fields,)
        self.source_fields = tuple(source_fields or ())
        if not self.source_fields and stored:
            stored = False
        if "generated" in kwargs and kwargs["generated"] != stored:
            raise ConfigurationError("TSVectorField 'generated' must match 'stored' when provided.")
        generated = kwargs.pop("generated", stored)
        if generated and not self.source_fields:
            raise ConfigurationError("TSVectorField generated columns require source_fields.")
        super().__init__(generated=generated, **kwargs)
        self.config = config
        self.weights = tuple(weights) if weights is not None else None
        self.stored = stored

        if self.weights and not self.source_fields:
            raise ConfigurationError("TSVectorField weights require source_fields.")
        if self.weights and len(self.weights) != len(self.source_fields):
            raise ConfigurationError("TSVectorField weights must match source_fields length.")

    def _quote_sql_literal(self, value: str) -> str:
        escaped = value.replace("'", "''")
        return f"'{escaped}'"

    def _to_tsvector_sql(self, db_field: str) -> str:
        field_sql = f"COALESCE(\"{db_field}\", '')"
        if self.config is not None:
            return f"TO_TSVECTOR({self._quote_sql_literal(self.config)},{field_sql})"
        return f"TO_TSVECTOR({field_sql})"

    def _get_generated_sql(self) -> str | None:
        if not self.stored:
            return None
        parts: list[str] = []
        for idx, field_name in enumerate(self.source_fields):
            field = self.model._meta.fields_map.get(field_name)
            if field is None:
                raise ConfigurationError(f"Unknown source field '{field_name}'.")
            if not field.has_db_field:
                raise ConfigurationError(
                    f"Source field '{field_name}' does not map to a database column."
                )
            db_field = field.source_field or field.model_field_name
            vector_sql = self._to_tsvector_sql(db_field)
            if self.weights is not None:
                weight = self._quote_sql_literal(self.weights[idx])
                vector_sql = f"SETWEIGHT({vector_sql},{weight})"
            parts.append(vector_sql)
        expression = " || ".join(parts)
        return f"GENERATED ALWAYS AS ({expression}) STORED"

    def describe(self, serializable: bool) -> dict:
        desc = super().describe(serializable)
        desc["source_fields"] = list(self.source_fields) if serializable else self.source_fields
        desc["config"] = self.config
        if self.weights is None:
            desc["weights"] = None
        else:
            desc["weights"] = list(self.weights) if serializable else self.weights
        desc["stored"] = self.stored
        return desc

    class _db_postgres:
        def __init__(self, field: TSVectorField) -> None:
            self.field = field

        @property
        def GENERATED_SQL(self) -> str | None:
            return self.field._get_generated_sql()


class ArrayField(Field, list):  # type:ignore[misc]
    def __init__(self, element_type: str = "int", **kwargs: Any):
        super().__init__(**kwargs)
        self.element_type = element_type.upper()

    @property
    def SQL_TYPE(self) -> str:  # type:ignore
        return f"{self.element_type}[]"


class EnumArrayField(ArrayField):
    """
    Enum Array Field (PostgreSQL only)

    A field representing an array of enum values.

    Values are stored using the same column types as ``IntEnumField`` and ``CharEnumField``:

    * an ``IntEnum`` subclass is stored as ``SMALLINT[]``,
    * any other ``Enum`` is stored as ``VARCHAR(max_length)[]``.

    No native PostgreSQL ``ENUM`` type is created, so adding enum members does not require
    ``ALTER TYPE`` statements. Values are validated against ``enum_type`` when written.

    **Warning**: If ``max_length`` is not specified or equals to zero, the size of the
    ``VARCHAR`` elements is automatically detected. So if later you update the enum, you need to
    update your table schema as well (e.g. by generating a migration).

    ``enum_type``:
        The enum class.
    ``description``:
        The description of the field. It is set automatically if not specified to a multiline list
        of "name: value" pairs.
    ``max_length``:
        The length of the ``VARCHAR`` elements for non-integer enums. If it is zero it is
        automatically detected from ``enum_type``. Ignored for ``IntEnum`` subclasses.
    """

    def __init__(
        self,
        enum_type: type[Enum],
        description: str | None = None,
        max_length: int = 0,
        **kwargs: Any,
    ) -> None:
        kwargs.pop("element_type", None)
        if not (isinstance(enum_type, type) and issubclass(enum_type, Enum)):
            raise ConfigurationError("EnumArrayField enum_type must be an Enum subclass!")
        is_int = issubclass(enum_type, IntEnum)
        if is_int:
            for item in enum_type:
                if not -32768 <= int(item.value) < 32768:
                    raise ConfigurationError(
                        "The valid range of EnumArrayField's IntEnum values is -32768..32767!"
                    )
            element_type = "SMALLINT"
            if description is None:
                description = "\n".join(f"{e.name}: {int(e.value)}" for e in enum_type)[:2048]
        else:
            if max_length == 0:
                max_length = max((len(str(i.value)) for i in enum_type), default=0)
            if max_length < 1:
                raise ConfigurationError("'max_length' must be >= 1")
            element_type = f"VARCHAR({max_length})"
            if description is None:
                description = "\n".join(f"{e.name}: {e.value!s}" for e in enum_type)[:2048]
            self.max_length = max_length

        super().__init__(element_type=element_type, description=description, **kwargs)
        self.enum_type = enum_type
        self._is_int_enum = is_int

    def _to_db_element(self, value: Any) -> int | str:
        try:
            member = value if isinstance(value, self.enum_type) else self.enum_type(value)
        except ValueError as e:
            raise ValidationError(
                f"{self.model_field_name}: {value!r} is not a valid {self.enum_type.__name__}"
            ) from e
        if self._is_int_enum:
            return int(member.value)
        return str(member.value)

    def to_db_value(
        self, value: Sequence[Enum | int | str] | None, instance: type[Model] | Model
    ) -> list[int | str] | None:
        if value is None:
            self.validate(value)
            return None
        db_value = [self._to_db_element(v) for v in value]
        self.validate(db_value)
        return db_value

    def to_python_value(self, value: Sequence[Any] | None) -> list[Enum] | None:
        if value is None:
            return None
        return [v if isinstance(v, self.enum_type) else self.enum_type(v) for v in value]
