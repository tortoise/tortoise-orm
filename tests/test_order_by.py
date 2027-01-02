import pytest

from tests.testmodels import (
    DefaultOrdered,
    DefaultOrderedDesc,
    DefaultOrderedInvalid,
    Event,
    FKToDefaultOrdered,
    IntFields,
    Tournament,
)
from tortoise.contrib import test
from tortoise.contrib.test import requireCapability
from tortoise.contrib.test.condition import NotEQ
from tortoise.exceptions import ConfigurationError, FieldError, ParamsError
from tortoise.expressions import Case, F, Q, When
from tortoise.functions import Count, Lower, Sum

# ============================================================================
# TestOrderBy tests
# ============================================================================


@pytest.mark.asyncio
async def test_order_by(db):
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = await Tournament.all().order_by("name")
    assert [t.name for t in tournaments] == ["1", "2"]


@pytest.mark.asyncio
async def test_order_by_reversed(db):
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = await Tournament.all().order_by("-name")
    assert [t.name for t in tournaments] == ["2", "1"]


@pytest.mark.asyncio
async def test_order_by_related(db):
    tournament_first = await Tournament.create(name="1")
    tournament_second = await Tournament.create(name="2")
    await Event.create(name="b", tournament=tournament_first)
    await Event.create(name="a", tournament=tournament_second)

    tournaments = await Tournament.all().order_by("events__name")
    assert [t.name for t in tournaments] == ["2", "1"]


@pytest.mark.asyncio
async def test_order_by_ambiguous_field_name(db):
    tournament_first = await Tournament.create(name="Tournament 1", desc="d1")
    tournament_second = await Tournament.create(name="Tournament 2", desc="d2")

    event_third = await Event.create(name="3", tournament=tournament_second)
    event_second = await Event.create(name="2", tournament=tournament_first)
    event_first = await Event.create(name="1", tournament=tournament_first)

    res = await Event.all().order_by("tournament__name", "name")
    assert res == [event_first, event_second, event_third]


@pytest.mark.asyncio
async def test_order_by_related_reversed(db):
    tournament_first = await Tournament.create(name="1")
    tournament_second = await Tournament.create(name="2")
    await Event.create(name="b", tournament=tournament_first)
    await Event.create(name="a", tournament=tournament_second)

    tournaments = await Tournament.all().order_by("-events__name")
    assert [t.name for t in tournaments] == ["1", "2"]


@pytest.mark.asyncio
async def test_order_by_relation(db):
    with pytest.raises(FieldError):
        tournament_first = await Tournament.create(name="1")
        await Event.create(name="b", tournament=tournament_first)

        await Tournament.all().order_by("events")


@pytest.mark.asyncio
async def test_order_by_unknown_field(db):
    with pytest.raises(FieldError):
        tournament_first = await Tournament.create(name="1")
        await Event.create(name="b", tournament=tournament_first)

        await Tournament.all().order_by("something_else")


@pytest.mark.asyncio
async def test_order_by_aggregation(db):
    tournament_first = await Tournament.create(name="1")
    tournament_second = await Tournament.create(name="2")
    await Event.create(name="b", tournament=tournament_first)
    await Event.create(name="c", tournament=tournament_first)
    await Event.create(name="a", tournament=tournament_second)

    tournaments = await Tournament.annotate(events_count=Count("events")).order_by("events_count")
    assert [t.name for t in tournaments] == ["2", "1"]


@pytest.mark.asyncio
async def test_order_by_aggregation_reversed(db):
    tournament_first = await Tournament.create(name="1")
    tournament_second = await Tournament.create(name="2")
    await Event.create(name="b", tournament=tournament_first)
    await Event.create(name="c", tournament=tournament_first)
    await Event.create(name="a", tournament=tournament_second)

    tournaments = await Tournament.annotate(events_count=Count("events")).order_by("-events_count")
    assert [t.name for t in tournaments] == ["1", "2"]


@pytest.mark.asyncio
async def test_order_by_reserved_word_annotation(db):
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    reserved_words = ["order", "group", "limit", "offset", "where"]

    for word in reserved_words:
        tournaments = await Tournament.annotate(**{word: Lower("name")}).order_by(word)
        assert [t.name for t in tournaments] == ["1", "2"]


@pytest.mark.asyncio
async def test_distinct_values_with_annotation(db):
    await Tournament.create(name="3")
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = (
        await Tournament.annotate(
            name_orderable=Case(
                When(Q(name="1"), then="1"),
                When(Q(name="2"), then="2"),
                When(Q(name="3"), then="3"),
                default="-1",
            ),
        )
        .distinct()
        .order_by("name_orderable", "-created")
        .values("name", "name_orderable", "created")
    )
    assert [t["name"] for t in tournaments] == ["1", "2", "3"]


@pytest.mark.asyncio
async def test_distinct_all_with_annotation(db):
    await Tournament.create(name="3")
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = (
        await Tournament.annotate(
            name_orderable=Case(
                When(Q(name="1"), then="1"),
                When(Q(name="2"), then="2"),
                When(Q(name="3"), then="3"),
                default="-1",
            ),
        )
        .distinct()
        .order_by("name_orderable", "-created")
    )
    assert [t.name for t in tournaments] == ["1", "2", "3"]


# ============================================================================
# TestDefaultOrdering tests
# ============================================================================


@pytest.mark.asyncio
@test.requireCapability(dialect=NotEQ("oracle"))
async def test_default_order(db):
    await DefaultOrdered.create(one="2", second=1)
    await DefaultOrdered.create(one="1", second=1)

    instance_list = await DefaultOrdered.all()
    assert [i.one for i in instance_list] == ["1", "2"]


@pytest.mark.asyncio
@test.requireCapability(dialect=NotEQ("oracle"))
async def test_default_order_desc(db):
    await DefaultOrderedDesc.create(one="1", second=1)
    await DefaultOrderedDesc.create(one="2", second=1)

    instance_list = await DefaultOrderedDesc.all()
    assert [i.one for i in instance_list] == ["2", "1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "expected"), [(DefaultOrdered, ("Zebra", 2)), (DefaultOrderedDesc, ("Ant", 1))]
)
@test.requireCapability(dialect=NotEQ("oracle"))
async def test_last_with_default_ordering(db, model, expected):
    assert await model.last() is None
    first_inserted = await model.create(one="Zebra", second=1)
    await model.create(one="Ant", second=1)
    biggest = await model.create(one="Zebra", second=2)
    last_inserted = await model.create(one="Mouse", second=1)

    last = await model.all().last()
    assert (last.one, last.second) == expected
    assert await model.last() == last
    assert await model.annotate(rank=F("second")).last() == last_inserted

    # Ensure explicit ordering still works
    assert await model.all().order_by("-id").last() == first_inserted
    assert await model.annotate(rank=F("second")).order_by("rank").last() == biggest


@pytest.mark.asyncio
async def test_default_order_invalid(db):
    await DefaultOrderedInvalid.create(one="1", second=1)
    await DefaultOrderedInvalid.create(one="2", second=1)

    with pytest.raises(ConfigurationError):
        await DefaultOrderedInvalid.all()


@pytest.mark.asyncio
async def test_default_order_annotated_query(db):
    instance = await DefaultOrdered.create(one="2", second=1)
    await FKToDefaultOrdered.create(link=instance, value=10)
    await DefaultOrdered.create(one="1", second=1)

    queryset = DefaultOrdered.all().annotate(res=Sum("related__value"))
    queryset._make_query()
    query = queryset.query.get_sql()
    assert "order by" not in query.lower()


# ============================================================================
# Position of NULL values
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ordering,expected",
    [
        (F("intnum_null").asc(nulls_first=True), [None, 1, 2]),
        (F("intnum_null").asc(nulls_last=True), [1, 2, None]),
        (F("intnum_null").desc(nulls_first=True), [None, 2, 1]),
        (F("intnum_null").desc(nulls_last=True), [2, 1, None]),
    ],
)
async def test_order_by_nulls(db, ordering, expected):
    for value in (1, None, 2):
        await IntFields.create(intnum=0, intnum_null=value)
    objects = IntFields.all().order_by(ordering)
    assert [obj.intnum_null for obj in await objects] == expected
    assert await objects.values_list("intnum_null", flat=True) == expected
    assert (await objects.first()).intnum_null == expected[0]
    assert (await objects.last()).intnum_null == expected[-1]
    assert [obj.intnum_null for obj in await objects.limit(2)] == expected[:2]


@pytest.mark.asyncio
async def test_order_by_expression_without_nulls_option(db):
    for name in ("b", "a", "c"):
        await Tournament.create(name=name)
    tournaments = await Tournament.all().order_by(F("name").asc())
    assert [t.name for t in tournaments] == ["a", "b", "c"]
    tournaments = await Tournament.all().order_by(F("name").desc())
    assert [t.name for t in tournaments] == ["c", "b", "a"]


@pytest.mark.asyncio
async def test_order_by_nulls_related_field(db):
    for name, desc in (("a", None), ("b", "x"), ("c", "y")):
        tournament = await Tournament.create(name=name, desc=desc)
        await Event.create(name=name, tournament=tournament)
    events = Event.all()
    descending = events.order_by(F("tournament__desc").desc(nulls_last=True))
    assert [event.name for event in await descending] == ["c", "b", "a"]
    ascending = events.order_by(F("tournament__desc").asc(nulls_last=True))
    assert [event.name for event in await ascending] == ["b", "c", "a"]


@pytest.mark.asyncio
async def test_order_by_nulls_annotation(db):
    for name, ids in (("a", []), ("b", [1]), ("c", [1, 2])):
        tournament = await Tournament.create(name=name)
        for event_id in ids:
            await Event.create(name=f"{name}{event_id}", tournament=tournament)
    tournaments = Tournament.annotate(total=Sum("events__event_id"))
    for order, expected in (
        (F("total").desc(nulls_last=True), ["c", "b", "a"]),
        (F("total").asc(nulls_last=True), ["b", "c", "a"]),
        (F("total").desc(nulls_first=True), ["a", "c", "b"]),
    ):
        assert [t.name for t in await tournaments.order_by(order)] == expected
        assert await tournaments.order_by(order).values_list("name", flat=True) == expected


@pytest.mark.asyncio
async def test_order_by_nulls_reverse_relation(db):
    tournament = await Tournament.create(name="tournament")
    for name, alias in (("a", None), ("b", 1), ("c", 2)):
        await Event.create(name=name, alias=alias, tournament=tournament)
    events = await tournament.events.order_by(F("alias").desc(nulls_last=True))
    assert [event.name for event in events] == ["c", "b", "a"]


@pytest.mark.asyncio
@requireCapability(support_nulls_ordering=True)
async def test_order_by_nulls_union(db):
    await IntFields.create(intnum=1, intnum_null=None)
    await IntFields.create(intnum=2, intnum_null=5)
    first = IntFields.filter(intnum=1).only("intnum", "intnum_null")
    second = IntFields.filter(intnum=2).only("intnum", "intnum_null")
    objects = await first.union(second).order_by(F("intnum_null").asc(nulls_last=True))
    assert [obj.intnum_null for obj in objects] == [5, None]


def test_order_by_nulls_first_and_last():
    with pytest.raises(ParamsError):
        F("name").asc(nulls_first=True, nulls_last=True)


@pytest.mark.asyncio
async def test_order_by_nulls_unknown_field(db):
    with pytest.raises(FieldError):
        await Tournament.all().order_by(F("unknown").desc(nulls_last=True))
