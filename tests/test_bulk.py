from uuid import UUID, uuid4

import pytest

from tests.testmodels import (
    DefaultModel,
    M2MOne,
    M2MTwo,
    ManagerModel,
    NoID,
    School,
    SourceFieldPk,
    SqlDefaultModel,
    StatusQuerySet,
    UniqueName,
    UUIDPkModel,
)
from tortoise.backends.base.client import Capabilities
from tortoise.connection import get_connection
from tortoise.contrib.test import requireCapability
from tortoise.contrib.test.condition import NotEQ
from tortoise.exceptions import IntegrityError, UnSupportedError
from tortoise.fields.base import DatabaseDefault
from tortoise.queryset import BulkCreateReturningQuery, QuerySet
from tortoise.transactions import in_transaction


def assert_list_sort_equal(actual, expected, sorted_key="id"):
    """Assert two lists are equal after sorting by the given key."""
    assert sorted(actual, key=lambda x: x[sorted_key]) == sorted(
        expected, key=lambda x: x[sorted_key]
    )


@pytest.mark.asyncio
async def test_bulk_create(db_truncate):
    """Test basic bulk create operation."""
    await UniqueName.bulk_create([UniqueName() for _ in range(1000)])
    all_ = await UniqueName.all().values("id", "name")
    inc = all_[0]["id"]
    assert_list_sort_equal(
        all_,
        [{"id": val + inc, "name": None} for val in range(1000)],
        sorted_key="id",
    )


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_update_fields(db_truncate):
    """Test bulk create with update_fields on conflict."""
    await UniqueName.bulk_create([UniqueName(name="name")])
    await UniqueName.bulk_create(
        [UniqueName(name="name", optional="optional")],
        update_fields=["optional"],
        on_conflict=["name"],
    )
    all_ = await UniqueName.all().values("name", "optional")
    assert all_ == [{"name": "name", "optional": "optional"}]


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_more_that_one_update_fields(db_truncate):
    """Test bulk create with multiple update_fields on conflict."""
    await UniqueName.bulk_create([UniqueName(name="name")])
    await UniqueName.bulk_create(
        [UniqueName(name="name", optional="optional", other_optional="other_optional")],
        update_fields=["optional", "other_optional"],
        on_conflict=["name"],
    )
    all_ = await UniqueName.all().values("name", "optional", "other_optional")
    assert all_ == [
        {
            "name": "name",
            "optional": "optional",
            "other_optional": "other_optional",
        }
    ]


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_with_batch_size(db_truncate):
    """Test bulk create with batch_size parameter."""
    await UniqueName.bulk_create([UniqueName(id=id_ + 1) for id_ in range(1000)], batch_size=100)
    all_ = await UniqueName.all().values("id", "name")
    assert_list_sort_equal(
        all_,
        [{"id": val + 1, "name": None} for val in range(1000)],
        sorted_key="id",
    )


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_with_specified(db_truncate):
    """Test bulk create with specified IDs."""
    await UniqueName.bulk_create([UniqueName(id=id_) for id_ in range(1000, 2000)])
    all_ = await UniqueName.all().values("id", "name")
    assert_list_sort_equal(
        all_,
        [{"id": id_, "name": None} for id_ in range(1000, 2000)],
        sorted_key="id",
    )


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_mix_specified(db_truncate):
    """Test bulk create with mix of specified and auto-generated IDs."""
    predefined_start = 40000
    predefined_end = 40150
    undefined_count = 100

    await UniqueName.bulk_create(
        [UniqueName(id=id_) for id_ in range(predefined_start, predefined_end)]
        + [UniqueName() for _ in range(undefined_count)]
    )

    all_ = await UniqueName.all().order_by("id").values("id", "name")
    predefined_count = predefined_end - predefined_start
    assert len(all_) == (predefined_count + undefined_count)

    if all_[0]["id"] == predefined_start:
        assert sorted(all_[:predefined_count], key=lambda x: x["id"]) == [
            {"id": id_, "name": None} for id_ in range(predefined_start, predefined_end)
        ]
        inc = all_[predefined_count]["id"]
        assert sorted(all_[predefined_count:], key=lambda x: x["id"]) == [
            {"id": val + inc, "name": None} for val in range(undefined_count)
        ]
    else:
        inc = all_[0]["id"]
        assert sorted(all_[:undefined_count], key=lambda x: x["id"]) == [
            {"id": val + inc, "name": None} for val in range(undefined_count)
        ]
        assert sorted(all_[undefined_count:], key=lambda x: x["id"]) == [
            {"id": id_, "name": None} for id_ in range(predefined_start, predefined_end)
        ]


@pytest.mark.asyncio
async def test_bulk_create_uuidpk(db_truncate):
    """Test bulk create with UUID primary key model."""
    await UUIDPkModel.bulk_create([UUIDPkModel() for _ in range(1000)])
    res = await UUIDPkModel.all().values_list("id", flat=True)
    assert len(res) == 1000
    assert isinstance(res[0], UUID)


@requireCapability(supports_transactions=True)
@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_in_transaction(db_truncate):
    """Test bulk create inside transaction."""
    async with in_transaction():
        await UniqueName.bulk_create([UniqueName() for _ in range(1000)])
    all_ = await UniqueName.all().order_by("id").values("id", "name")
    inc = all_[0]["id"]
    assert all_ == [{"id": val + inc, "name": None} for val in range(1000)]


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_bulk_create_uuidpk_in_transaction(db_truncate):
    """Test bulk create with UUID PK inside transaction."""
    async with in_transaction():
        await UUIDPkModel.bulk_create([UUIDPkModel() for _ in range(1000)])
    res = await UUIDPkModel.all().values_list("id", flat=True)
    assert len(res) == 1000
    assert isinstance(res[0], UUID)


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_fail(db_truncate):
    """Test bulk create fails with duplicate names."""
    with pytest.raises(IntegrityError):
        await UniqueName.bulk_create(
            [UniqueName(name=str(i)) for i in range(10)]
            + [UniqueName(name=str(i)) for i in range(10)]
        )


@pytest.mark.asyncio
async def test_bulk_create_uuidpk_fail(db_truncate):
    """Test bulk create fails with duplicate UUID PKs."""
    val = uuid4()
    with pytest.raises(IntegrityError):
        await UUIDPkModel.bulk_create([UUIDPkModel(id=val) for _ in range(10)])


@requireCapability(supports_transactions=True, dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_in_transaction_fail(db_truncate):
    """Test bulk create fails inside transaction with duplicates."""
    with pytest.raises(IntegrityError):
        async with in_transaction():
            await UniqueName.bulk_create(
                [UniqueName(name=str(i)) for i in range(10)]
                + [UniqueName(name=str(i)) for i in range(10)]
            )


@requireCapability(supports_transactions=True)
@pytest.mark.asyncio
async def test_bulk_create_uuidpk_in_transaction_fail(db_truncate):
    """Test bulk create with UUID PK fails in transaction with duplicates."""
    val = uuid4()
    with pytest.raises(IntegrityError):
        async with in_transaction():
            await UUIDPkModel.bulk_create([UUIDPkModel(id=val) for _ in range(10)])


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_bulk_create_ignore_conflicts(db_truncate):
    """Test bulk create with ignore_conflicts option."""
    name1 = UniqueName(name="name1")
    name2 = UniqueName(name="name2")
    await UniqueName.bulk_create([name1, name2])
    await UniqueName.bulk_create([name1, name2], ignore_conflicts=True)
    with pytest.raises(IntegrityError):
        await UniqueName.bulk_create([name1, name2])


@pytest.mark.asyncio
async def test_bulk_create_default_returns_nothing(db_truncate):
    """Without return_objects nothing is returned and no values are read back."""
    obj = UniqueName(name="a")
    result = await UniqueName.bulk_create([obj])
    assert result is None
    assert obj.pk is None
    assert obj._saved_in_db is False


@pytest.mark.asyncio
async def test_bulk_create_default_custom_queryset(db_truncate, monkeypatch):
    """A custom queryset whose bulk_create() doesn't know return_objects keeps working."""

    def bulk_create(
        self,
        objects,
        batch_size=None,
        ignore_conflicts=False,
        update_fields=None,
        on_conflict=None,
    ):
        return QuerySet.bulk_create(
            self, objects, batch_size, ignore_conflicts, update_fields, on_conflict
        )

    monkeypatch.setattr(StatusQuerySet, "bulk_create", bulk_create)
    await ManagerModel.bulk_create([ManagerModel(status=1)])
    assert await ManagerModel.all().count() == 1


@pytest.mark.asyncio
async def test_bulk_create_return_objects_unsupported(db_truncate, monkeypatch):
    """return_objects is refused, before inserting, on databases without RETURNING."""
    connection = get_connection("models")
    with monkeypatch.context() as patch:
        if connection.capabilities.support_returning:
            patch.setattr(connection, "capabilities", Capabilities("no_returning"))
        with pytest.raises(UnSupportedError, match="return_objects"):
            await UniqueName.bulk_create([UniqueName(name="a")], return_objects=True)
    assert await UniqueName.all().count() == 0


@requireCapability(support_returning=True)
@pytest.mark.asyncio
@pytest.mark.parametrize("batch_size", [None, 3, 100])
async def test_bulk_create_return_objects(db_truncate, batch_size):
    """The same objects are returned in order, each one with the pk of its own row."""
    objects = [UniqueName(name=f"n{i}") for i in range(10)]
    result = await UniqueName.bulk_create(
        (obj for obj in objects), batch_size=batch_size, return_objects=True
    )
    assert len(result) == 10
    assert all(actual is expected for actual, expected in zip(result, objects, strict=True))
    stored = dict(await UniqueName.all().values_list("name", "id"))
    assert {obj.name: obj.id for obj in result} == stored


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_empty(db_truncate):
    assert await UniqueName.bulk_create([], return_objects=True) == []


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_queryset(db_truncate):
    """QuerySet.bulk_create supports return_objects as Model.bulk_create does."""
    (obj,) = await UniqueName.all().bulk_create([UniqueName(name="a")], return_objects=True)
    assert obj.pk == (await UniqueName.get(name="a")).pk


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_are_saved(db_truncate):
    """Returned objects can be used in relations, updated and deleted."""
    one = await M2MOne.create(name="one")
    twos = await M2MTwo.bulk_create([M2MTwo(name="a"), M2MTwo(name="b")], return_objects=True)
    await one.two.add(*twos)
    assert await one.two.all().order_by("name").values_list("name", flat=True) == ["a", "b"]

    twos[0].name = "c"
    await twos[0].save()
    await twos[1].delete()
    assert await M2MTwo.all().values_list("id", "name") == [(twos[0].id, "c")]


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_mix_specified(db_truncate):
    """Input order is kept when only some of the objects have an explicit pk."""
    objects = [
        UniqueName(id=40000 + i, name=f"n{i}") if i % 2 else UniqueName(name=f"n{i}")
        for i in range(10)
    ]
    result = await UniqueName.bulk_create(objects, return_objects=True)
    assert [obj.name for obj in result] == [f"n{i}" for i in range(10)]
    assert [obj.id for obj in result[1::2]] == [40000 + i for i in range(1, 10, 2)]
    stored = dict(await UniqueName.all().values_list("name", "id"))
    assert {obj.name: obj.id for obj in result} == stored


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_non_generated_pk(db_truncate):
    objects = [UUIDPkModel() for _ in range(5)]
    ids = [obj.id for obj in objects]
    result = await UUIDPkModel.bulk_create(objects, return_objects=True)
    assert [obj.id for obj in result] == ids
    assert all(obj._saved_in_db for obj in result)


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_source_field_pk(db_truncate):
    """A pk stored in a column with another name is filled in too."""
    result = await SourceFieldPk.bulk_create(
        [SourceFieldPk(name="a"), SourceFieldPk(name="b")], return_objects=True
    )
    assert {obj.name: obj.id for obj in result} == dict(
        await SourceFieldPk.all().values_list("name", "id")
    )


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_db_default(db_truncate):
    """Fields left to the database default get the value stored in their own row."""
    result = await SqlDefaultModel.bulk_create(
        [SqlDefaultModel(name=f"n{i}", counter=i) for i in range(5)], return_objects=True
    )
    assert [obj.counter for obj in result] == list(range(5))
    for obj in result:
        stored = await SqlDefaultModel.get(name=obj.name)
        assert (obj.id, obj.created_at, obj.tracking_id) == (
            stored.id,
            stored.created_at,
            stored.tracking_id,
        )


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_all_defaults(db_truncate):
    """Objects without a single value to insert (INSERT ... DEFAULT VALUES) are filled in."""
    result = await DefaultModel.bulk_create([DefaultModel() for _ in range(3)], return_objects=True)
    assert len({obj.id for obj in result}) == 3
    for obj in result:
        assert dict(obj) == dict(await DefaultModel.get(id=obj.id))
        assert obj.char_default == "tortoise"


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_more_than_one_statement(db_truncate, monkeypatch):
    """Objects are split when they need more bind parameters than a statement accepts."""
    monkeypatch.setattr(BulkCreateReturningQuery, "_MAX_PARAMETERS", 7)
    objects = [UniqueName(name=f"n{i}") for i in range(9)]
    result = await UniqueName.bulk_create(objects, return_objects=True)
    assert {obj.name: obj.id for obj in result} == dict(
        await UniqueName.all().values_list("name", "id")
    )

    # All the statements of a batch are a unit
    failing = [UniqueName(name=f"m{i}") for i in range(8)] + [UniqueName(name="n0")]
    with pytest.raises(IntegrityError):
        await UniqueName.bulk_create(failing, return_objects=True)
    assert await UniqueName.all().count() == 9
    assert all(obj.pk is None and not obj._saved_in_db for obj in failing)


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_large(db_truncate):
    """More bind parameters than a statement accepts, with the real limit of the database."""
    result = await NoID.bulk_create([NoID(name=str(i)) for i in range(17000)], return_objects=True)
    assert {obj.name: obj.id for obj in result} == dict(await NoID.all().values_list("name", "id"))


@requireCapability(support_returning=True, supports_transactions=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_in_transaction(db_truncate):
    async with in_transaction() as connection:
        (first,) = await UniqueName.bulk_create([UniqueName(name="a")], return_objects=True)
        with pytest.raises(IntegrityError):
            await UniqueName.bulk_create(
                [UniqueName(name="b"), UniqueName(name="a")],
                using_db=connection,
                return_objects=True,
            )
        # The failed call doesn't break the surrounding transaction
        (last,) = await UniqueName.bulk_create(
            [UniqueName(name="c")], using_db=connection, return_objects=True
        )
    assert await UniqueName.all().order_by("name").values_list("name", "id") == [
        ("a", first.id),
        ("c", last.id),
    ]


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_ignore_conflicts(db_truncate):
    """Skipped objects are neither returned nor filled in, the others get their own pk."""
    await UniqueName.create(name="b")
    objects = [UniqueName(name=name) for name in ("a", "b", "c", "a", "d")]
    result = await UniqueName.bulk_create(objects, ignore_conflicts=True, return_objects=True)
    assert [obj.name for obj in result] == ["a", "c", "d"]
    assert result[0] is objects[0]
    for obj in result:
        assert obj.id == (await UniqueName.get(name=obj.name)).id
    for skipped in (objects[1], objects[3]):
        assert skipped.pk is None
        assert skipped._saved_in_db is False


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_ignore_conflicts_non_generated_pk(db_truncate):
    """Skipped objects are recognised when the pk doesn't come from the database."""
    existing = await UUIDPkModel.create()
    new = UUIDPkModel()
    result = await UUIDPkModel.bulk_create(
        [UUIDPkModel(id=existing.id), new], ignore_conflicts=True, return_objects=True
    )
    assert len(result) == 1
    assert result[0] is new


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_update_fields(db_truncate):
    """Objects that update a row get the pk of that row, even with an explicit pk."""
    first = await UniqueName.create(name="a", optional="old", other_optional="kept")
    second = await UniqueName.create(name="b", optional="old")
    result = await UniqueName.bulk_create(
        [
            UniqueName(name="new", optional="1"),
            UniqueName(name="a", optional="2"),
            UniqueName(id=40000, name="b", optional="3"),
            UniqueName(name="a", optional="4"),
        ],
        update_fields=(field for field in ["optional"]),
        on_conflict=(field for field in ["name"]),
        return_objects=True,
    )
    new = await UniqueName.get(name="new")
    assert [obj.id for obj in result] == [new.id, first.id, second.id, first.id]
    # Only database-generated values are read back
    assert [obj.optional for obj in result] == ["1", "2", "3", "4"]
    assert result[1].other_optional is None
    assert await UniqueName.all().order_by("name").values_list(
        "name", "optional", "other_optional"
    ) == [("a", "4", "kept"), ("b", "3", None), ("new", "1", None)]


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_update_fields_non_generated_pk(db_truncate):
    """An upsert replaces the pk generated in Python with the one of the updated row."""
    existing = await School.create(id=1, name="old")
    (obj,) = await School.bulk_create(
        [School(id=1, name="new")],
        update_fields=["name"],
        on_conflict=["id"],
        return_objects=True,
    )
    assert obj.pk == existing.pk
    assert (await School.get(id=1)).name == "new"


@requireCapability(support_returning=True)
@pytest.mark.asyncio
async def test_bulk_create_return_objects_update_fields_db_default(db_truncate):
    """Omitted db_default fields get the value of the updated row, not a new default."""
    existing = await SqlDefaultModel.create(name="old", counter=7)
    obj = SqlDefaultModel(id=existing.id, name="new")
    assert isinstance(obj.counter, DatabaseDefault)
    await SqlDefaultModel.bulk_create(
        [obj], update_fields=["name"], on_conflict=["id"], return_objects=True
    )
    assert (obj.id, obj.counter) == (existing.id, 7)
    assert (await SqlDefaultModel.get(id=existing.id)).name == "new"
