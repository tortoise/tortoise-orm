from __future__ import annotations

import os
import re
import uuid
from contextlib import contextmanager
from typing import Any

import pytest
import pytest_asyncio

from tortoise import fields
from tortoise.context import tortoise_test_context
from tortoise.models import Model
from tortoise.query_utils import MAX_IDENTIFIER_BYTES, truncate_identifier


class LongAliasAuthor(Model):
    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    name = fields.CharField(max_length=50)
    this_is_some_long_column_name = fields.CharField(max_length=100)

    class Meta:
        table = "long_alias_author"


class LongAliasBook(Model):
    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    title = fields.CharField(max_length=50)
    author_model_relation_with_long_name: fields.ForeignKeyRelation[LongAliasAuthor] = (
        fields.ForeignKeyField("models.LongAliasAuthor", related_name="books")
    )
    author_model_relation_with_long_name_id: int

    class Meta:
        table = "long_alias_book"


class LongAliasChapter(Model):
    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    title = fields.CharField(max_length=50)
    book_model_relation_with_long_name: fields.ForeignKeyRelation[LongAliasBook] = (
        fields.ForeignKeyField("models.LongAliasBook", related_name="chapters")
    )

    class Meta:
        table = "long_alias_chapter"


class LongColumnParent(Model):
    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=50)
    this_is_some_long_column_name = fields.CharField(max_length=100)

    class Meta:
        table = "long_alias_parent"


class LongTableOneToOneChild(Model):
    id = fields.IntField(primary_key=True)
    parent: fields.OneToOneRelation[LongColumnParent] = fields.OneToOneField(
        "models.LongColumnParent", related_name="child"
    )

    class Meta:
        table = "excessively_long_one_to_one_child_model_name"


class PrefixJoinTarget(Model):
    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=50)

    class Meta:
        table = "long_prefix_target"


class PrefixJoinHolder(Model):
    id = fields.IntField(primary_key=True)
    shared_long_association_prefix_exceeding_limit_one: fields.ForeignKeyRelation[
        PrefixJoinTarget
    ] = fields.ForeignKeyField("models.PrefixJoinTarget", related_name="holders_one")
    shared_long_association_prefix_exceeding_limit_two: fields.ForeignKeyRelation[
        PrefixJoinTarget
    ] = fields.ForeignKeyField(
        "models.PrefixJoinTarget", related_name="holders_two", on_delete=fields.NO_ACTION
    )

    class Meta:
        table = "long_prefix_holder"


@pytest_asyncio.fixture
async def long_alias_db():
    db_url = os.getenv("TORTOISE_TEST_DB", "sqlite://:memory:")
    async with tortoise_test_context(modules=[__name__], db_url=db_url) as ctx:
        yield ctx


@contextmanager
def _simulate_postgres_identifier_truncation(db: Any):
    """Simulate PostgreSQL's 63-byte NAMEDATALEN truncation on returned column keys.

    63 bytes is PostgreSQL's compiled-in default (``NAMEDATALEN - 1``) and is not
    configurable at runtime, so tests use ``MAX_IDENTIFIER_BYTES`` directly instead of
    querying it dynamically.
    """
    original_execute_query = db.execute_query

    async def truncated_execute_query(query: str, values: list | None = None):
        count, rows = await original_execute_query(query, values)
        truncated_rows = [
            {
                k.encode("utf-8")[:MAX_IDENTIFIER_BYTES].decode("utf-8", errors="ignore"): v
                for k, v in dict(row).items()
            }
            for row in rows
        ]
        return count, truncated_rows

    db.execute_query = truncated_execute_query
    try:
        yield
    finally:
        db.execute_query = original_execute_query


def test_truncate_identifier_respects_byte_limit():
    short = "book__author.name"
    assert truncate_identifier(short) == short

    exact = "a" * MAX_IDENTIFIER_BYTES
    assert truncate_identifier(exact) == exact

    long_a = "x" * 70 + "_first"
    long_b = "x" * 70 + "_second"
    trunc_a = truncate_identifier(long_a)
    trunc_b = truncate_identifier(long_b)
    assert len(trunc_a.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
    assert len(trunc_b.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
    assert trunc_a != trunc_b

    # Multi-byte UTF-8 boundary handling
    utf8_long = "é" * 40
    trunc_utf8 = truncate_identifier(utf8_long)
    assert len(trunc_utf8.encode("utf-8")) <= MAX_IDENTIFIER_BYTES
    assert trunc_utf8.encode("utf-8").decode("utf-8") == trunc_utf8


@pytest.mark.asyncio
async def test_select_related_nested_long_aliases(long_alias_db):
    author = await LongAliasAuthor.create(
        name="Ada", this_is_some_long_column_name="analytical_engine"
    )
    book = await LongAliasBook.create(title="Notes", author_model_relation_with_long_name=author)
    chapter = await LongAliasChapter.create(title="Intro", book_model_relation_with_long_name=book)

    qs = LongAliasChapter.filter(id=chapter.id).select_related(
        "book_model_relation_with_long_name",
        "book_model_relation_with_long_name__author_model_relation_with_long_name",
    )

    sql = qs.sql()
    quoted_identifiers = re.findall(r'[`"]([^`"]+)[`"]', sql)
    assert all(
        len(ident.encode("utf-8")) <= MAX_IDENTIFIER_BYTES for ident in quoted_identifiers
    ), f"Identifier exceeded {MAX_IDENTIFIER_BYTES} bytes in SQL: {sql}"

    with _simulate_postgres_identifier_truncation(long_alias_db.db()):
        fetched = await qs.first()

    assert fetched is not None
    assert fetched.id == chapter.id
    fetched_book = fetched.book_model_relation_with_long_name
    assert fetched_book.id == book.id
    assert fetched_book.title == "Notes"
    assert fetched_book.author_model_relation_with_long_name_id == author.id
    fetched_author = fetched_book.author_model_relation_with_long_name
    assert fetched_author.id == author.id
    assert fetched_author.name == "Ada"
    assert fetched_author.this_is_some_long_column_name == "analytical_engine"


@pytest.mark.asyncio
async def test_select_related_long_column_name_on_related_model(long_alias_db):
    parent = await LongColumnParent.create(
        name="Parent", this_is_some_long_column_name="preserved_value"
    )
    child = await LongTableOneToOneChild.create(parent=parent)

    qs = LongTableOneToOneChild.filter(id=child.id).select_related("parent")
    with _simulate_postgres_identifier_truncation(long_alias_db.db()):
        fetched = await qs.first()

    assert fetched is not None
    assert fetched.parent.id == parent.id
    assert fetched.parent.name == "Parent"
    assert fetched.parent.this_is_some_long_column_name == "preserved_value"


@pytest.mark.asyncio
async def test_select_related_two_long_joins_sharing_prefix(long_alias_db):
    target_one = await PrefixJoinTarget.create(name="First")
    target_two = await PrefixJoinTarget.create(name="Second")
    holder = await PrefixJoinHolder.create(
        shared_long_association_prefix_exceeding_limit_one=target_one,
        shared_long_association_prefix_exceeding_limit_two=target_two,
    )

    qs = PrefixJoinHolder.filter(
        shared_long_association_prefix_exceeding_limit_one__name="First",
        shared_long_association_prefix_exceeding_limit_two__name="Second",
    ).select_related(
        "shared_long_association_prefix_exceeding_limit_one",
        "shared_long_association_prefix_exceeding_limit_two",
    )

    with _simulate_postgres_identifier_truncation(long_alias_db.db()):
        fetched = await qs.get(id=holder.id)

    assert fetched.shared_long_association_prefix_exceeding_limit_one.name == "First"
    assert fetched.shared_long_association_prefix_exceeding_limit_two.name == "Second"


@pytest.mark.asyncio
async def test_only_with_long_relation_and_column_aliases(long_alias_db):
    author = await LongAliasAuthor.create(
        name="Grace", this_is_some_long_column_name="compiler_notes"
    )
    book = await LongAliasBook.create(title="Cobol", author_model_relation_with_long_name=author)
    chapter = await LongAliasChapter.create(
        title="Chapter 1", book_model_relation_with_long_name=book
    )

    qs = LongAliasChapter.filter(id=chapter.id).only(
        "title",
        "book_model_relation_with_long_name__author_model_relation_with_long_name__this_is_some_long_column_name",
    )

    with _simulate_postgres_identifier_truncation(long_alias_db.db()):
        fetched = await qs.first()

    assert fetched is not None
    assert fetched.title == "Chapter 1"
    assert (
        fetched.book_model_relation_with_long_name.author_model_relation_with_long_name.this_is_some_long_column_name
        == "compiler_notes"
    )


@pytest.mark.asyncio
async def test_select_related_branching_no_duplicate_selects(long_alias_db):
    author = await LongAliasAuthor.create(name="A", this_is_some_long_column_name="val")
    book = await LongAliasBook.create(title="B", author_model_relation_with_long_name=author)
    chapter = await LongAliasChapter.create(title="C", book_model_relation_with_long_name=book)

    qs = LongAliasChapter.filter(id=chapter.id).select_related(
        "book_model_relation_with_long_name",
        "book_model_relation_with_long_name__author_model_relation_with_long_name",
    )
    sql = qs.sql().replace("`", '"')
    # book_model_relation_with_long_name should only be selected once even though
    # it appears as both a direct select_related and a prefix of a nested one.
    assert sql.count('"long_alias_chapter__book_model_relation_with_long_name"."title"') == 1
