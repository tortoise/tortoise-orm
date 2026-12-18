.. _contrib_postgre:

========
Postgres
========

Indexes
=======

Postgres specific indexes.

.. autoclass:: tortoise.contrib.postgres.indexes.BloomIndex
.. autoclass:: tortoise.contrib.postgres.indexes.BrinIndex
.. autoclass:: tortoise.contrib.postgres.indexes.GinIndex
.. autoclass:: tortoise.contrib.postgres.indexes.GistIndex
.. autoclass:: tortoise.contrib.postgres.indexes.HashIndex
.. autoclass:: tortoise.contrib.postgres.indexes.SpGistIndex

Fields
======

Postgres specific fields.

.. autoclass:: tortoise.contrib.postgres.fields.ArrayField
.. autoclass:: tortoise.contrib.postgres.fields.EnumArrayField
.. autoclass:: tortoise.contrib.postgres.fields.TSVectorField

``EnumArrayField`` stores a list of enum members. ``IntEnum`` subclasses are stored as
``SMALLINT[]`` and other enums as ``VARCHAR(n)[]`` (the same column types used by
``IntEnumField`` and ``CharEnumField``), so no native PostgreSQL ``ENUM`` type is created.

.. code-block:: python3

    from enum import Enum, IntEnum

    from tortoise import fields, models
    from tortoise.contrib.postgres.fields import EnumArrayField

    class Permission(IntEnum):
        READ = 1
        WRITE = 2

    class Color(str, Enum):
        RED = "red"
        BLUE = "blue"

    class Palette(models.Model):
        id = fields.IntField(primary_key=True)
        permissions = EnumArrayField(Permission)  # SMALLINT[]
        colors = EnumArrayField(Color, null=True)  # VARCHAR(4)[]

    await Palette.create(permissions=[Permission.READ], colors=["red", Color.BLUE])
    await Palette.filter(colors__contains=[Color.RED])

Values are returned as enum members and validated against the enum when written. When the
enum gains a longer value, the auto-detected ``VARCHAR`` length changes and
``tortoise makemigrations`` generates an ``AlterField`` operation for the column.


Functions
=========

.. autoclass:: tortoise.contrib.postgres.functions.ToTsVector
.. autoclass:: tortoise.contrib.postgres.functions.ToTsQuery
.. autoclass:: tortoise.contrib.postgres.functions.PlainToTsQuery

Search
======

Postgres full text search.

Full text search uses ``TSVECTOR`` data and PostgreSQL search functions. Tortoise provides
field support, expression helpers, and ranking/headline utilities similar to Django.

Generated TSVECTOR columns require PostgreSQL 12+.

.. code-block:: python3

    from tortoise import fields, models
    from tortoise.contrib.postgres.fields import TSVectorField
    from tortoise.contrib.postgres.search import SearchQuery, SearchRank, SearchVector

    class Article(models.Model):
        title = fields.CharField(max_length=200)
        body = fields.TextField()
        search = TSVectorField(
            source_fields=("title", "body"),
            config="english",
            weights=("A", "B"),
            stored=True,
        )

    query = SearchQuery("postgres", search_type="websearch", config="english")
    vector = SearchVector("title", "body", config="english")
    rank = SearchRank(vector, query, normalization=32)
    results = (
        await Article.annotate(rank=rank)
        .filter(search__search=query)
        .order_by("-rank")
    )

.. code-block:: python3

    from tortoise.contrib.postgres.search import SearchHeadline

    results = await Article.annotate(
        snippet=SearchHeadline("body", query, start_sel="<b>", stop_sel="</b>")
    )

.. autoclass:: tortoise.contrib.postgres.search.SearchVector
.. autoclass:: tortoise.contrib.postgres.search.SearchQuery
.. autoclass:: tortoise.contrib.postgres.search.SearchRank
.. autoclass:: tortoise.contrib.postgres.search.SearchHeadline
.. autoclass:: tortoise.contrib.postgres.search.Lexeme
.. autoclass:: tortoise.contrib.postgres.search.SearchCriterion
