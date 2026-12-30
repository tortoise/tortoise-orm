import pytest
import pytest_asyncio

from tests.testmodels import Employee, Event, Tournament
from tortoise.exceptions import FieldError
from tortoise.expressions import Case, F, OuterRef, Q, Subquery, When
from tortoise.functions import Coalesce, Count, Max


@pytest_asyncio.fixture
async def tournaments(db):
    """Create tournaments a, b and c with 3, 1 and 0 events."""
    created = [await Tournament.create(name=name) for name in "abc"]
    for name, alias, tournament in (
        ("a1", 5, created[0]),
        ("a2", 9, created[0]),
        ("b1", 7, created[1]),
        ("a3", 9, created[0]),
    ):
        await Event.create(name=name, alias=alias, tournament=tournament)
    return created


def last_event():
    return Subquery(
        Event.filter(tournament_id=OuterRef("id")).order_by("-event_id").limit(1).values("name")
    )


@pytest.mark.asyncio
async def test_outer_ref_annotate(tournaments):
    queryset = Tournament.annotate(last=last_event()).order_by("id")
    assert await queryset.values_list("name", "last") == [("a", "a3"), ("b", "b1"), ("c", None)]
    assert [tournament.last for tournament in await queryset] == ["a3", "b1", None]


@pytest.mark.asyncio
async def test_outer_ref_pk_and_relation(tournaments):
    events = Event.filter(tournament=OuterRef("pk")).annotate(count=Count("event_id"))
    queryset = Tournament.annotate(events_count=Subquery(events.values("count")))
    assert await queryset.order_by("id").values_list("events_count", flat=True) == [3, 1, 0]
    assert await queryset.filter(events_count__gt=0).order_by("id").values_list(
        "name", flat=True
    ) == ["a", "b"]
    assert await queryset.order_by("events_count").values_list("name", flat=True) == ["c", "b", "a"]


@pytest.mark.asyncio
async def test_outer_ref_filter(tournaments):
    events = Event.filter(tournament_id=OuterRef("id"), alias__gt=8)
    queryset = Tournament.filter(id__in=Subquery(events.values("tournament_id")))
    assert await queryset.values_list("name", flat=True) == ["a"]
    assert await queryset.count() == 1


@pytest.mark.asyncio
async def test_outer_ref_same_model(tournaments):
    best = (
        Event.filter(tournament_id=OuterRef("tournament_id"))
        .annotate(best=Max("alias"))
        .values("best")
    )
    events = await Event.filter(alias=Subquery(best)).order_by("name")
    assert [event.name for event in events] == ["a2", "a3", "b1"]


@pytest.mark.asyncio
async def test_outer_ref_inner_query_joins_outer_model(tournaments):
    events_of_tournament = (
        Tournament.filter(id=OuterRef("tournament_id"), events__alias__lt=OuterRef("alias"))
        .annotate(count=Count("events"))
        .values("count")
    )
    lower = Coalesce(Subquery(events_of_tournament), 0)
    events = await Event.annotate(lower=lower).order_by("name").values_list("name", "lower")
    assert events == [("a1", 0), ("a2", 1), ("a3", 1), ("b1", 0)]


@pytest.mark.asyncio
async def test_outer_ref_nested(db):
    boss = await Employee.create(name="boss")
    first = await Employee.create(name="first", manager=boss)
    await Employee.create(name="second", manager=boss)
    await Employee.create(name="third", manager=first)
    # For every employee, count the direct reports who have reports themselves
    managers = Employee.filter(manager_id=OuterRef("id"))
    managers = Employee.filter(
        manager_id=OuterRef("id"), id__in=Subquery(managers.values("manager_id"))
    )
    count = Subquery(managers.annotate(count=Count("id")).values("count"))
    employees = Employee.annotate(count=count).order_by("id")
    assert await employees.values_list("name", "count") == [
        ("boss", 1),
        ("first", 0),
        ("second", 0),
        ("third", 0),
    ]


@pytest.mark.asyncio
async def test_outer_ref_in_expressions(tournaments):
    first, second, _ = tournaments
    earlier = Tournament.filter(Q(id=OuterRef("id") - 1) | Q(id__lt=OuterRef("id")))
    count = Subquery(earlier.annotate(count=Count("id")).values("count"))
    queryset = Tournament.annotate(
        count=count,
        last=Case(When(id__gt=first.id, then=last_event()), default="-"),
        same=Subquery(
            Tournament.annotate(diff=F("id") - OuterRef("id")).filter(diff=0).values("name")
        ),
    ).order_by("id")
    assert await queryset.values_list("count", "last", "same") == [
        (0, "-", "a"),
        (1, "b1", "b"),
        (2, None, "c"),
    ]


@pytest.mark.asyncio
async def test_outer_ref_subquery_reused_for_another_model(tournaments):
    subquery = Subquery(Tournament.filter(id=OuterRef("id")).values("name"))
    assert await Tournament.annotate(x=subquery).order_by("id").values_list("x", flat=True) == [
        "a",
        "b",
        "c",
    ]
    employee = await Employee.create(id=tournaments[1].id, name="employee")
    assert await Employee.filter(id=employee.id).annotate(x=subquery).values_list(
        "x", flat=True
    ) == ["b"]


@pytest.mark.asyncio
async def test_outer_ref_errors(db):
    with pytest.raises(FieldError, match="can only be used in a Subquery"):
        await Event.filter(tournament_id=OuterRef("id"))
    with pytest.raises(FieldError, match="no non-virtual field unknown on Model Tournament"):
        await Tournament.annotate(
            x=Subquery(Event.filter(tournament_id=OuterRef("unknown")).values("name"))
        )


@pytest.mark.asyncio
async def test_order_by_subquery_that_is_not_selected(tournaments):
    queryset = Tournament.annotate(x=Subquery(Event.all().limit(1).values("name")))
    assert len(await queryset.order_by("x").values_list("id")) == 3
