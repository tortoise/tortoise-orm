from __future__ import annotations

from typing import Any

from pypika_tortoise.terms import Term

from tortoise.exceptions import ConfigurationError
from tortoise.expressions import Expression
from tortoise.indexes import PartialIndex


class PostgreSQLIndex(PartialIndex):
    """
    :param unique: Create a unique index. PostgreSQL has these only for the default type, B-tree.
    :param nulls_not_distinct: Treat NULLs in a unique index as equal. Needs PostgreSQL 15 or later.
    """

    def __init__(
        self,
        *expressions: Term | Expression,
        fields: tuple[str, ...] | list[str] | None = None,
        name: str | None = None,
        condition: dict | None = None,
        unique: bool = False,
        nulls_not_distinct: bool = False,
    ) -> None:
        super().__init__(*expressions, fields=fields, name=name, condition=condition)
        self.unique = unique
        self.nulls_not_distinct = nulls_not_distinct
        if nulls_not_distinct and not unique:
            raise ConfigurationError("nulls_not_distinct requires unique=True.")
        if unique:
            if self.INDEX_TYPE:
                raise ConfigurationError(f"{type(self).__name__} cannot be unique.")
            self.INDEX_TYPE = "UNIQUE"
        if nulls_not_distinct:
            self.extra = " NULLS NOT DISTINCT" + self.extra

    def deconstruct(self) -> tuple[str, list[Any], dict[str, Any]]:
        path, args, kwargs = super().deconstruct()
        if self.unique:
            kwargs["unique"] = True
        if self.nulls_not_distinct:
            kwargs["nulls_not_distinct"] = True
        return path, args, kwargs


class BloomIndex(PostgreSQLIndex):
    INDEX_TYPE = "BLOOM"


class BrinIndex(PostgreSQLIndex):
    INDEX_TYPE = "BRIN"


class GinIndex(PostgreSQLIndex):
    INDEX_TYPE = "GIN"


class GistIndex(PostgreSQLIndex):
    INDEX_TYPE = "GIST"


class HashIndex(PostgreSQLIndex):
    INDEX_TYPE = "HASH"


class SpGistIndex(PostgreSQLIndex):
    INDEX_TYPE = "SPGIST"
