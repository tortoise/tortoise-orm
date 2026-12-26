import datetime
from typing import TYPE_CHECKING, cast

import pytest

from tests.testmodels import (
    DateFields,
    DatetimeFields,
    Drink,
    Event,
    Flavor,
    IntFields,
    Reporter,
    Team,
    Tournament,
)
from tortoise.contrib import test
from tortoise.contrib.test.condition import In, NotEQ
from tortoise.exceptions import FieldError
from tortoise.expressions import Case, F, Q, When
from tortoise.functions import (
    Coalesce,
    Count,
    Length,
    Lower,
    LTrim,
    Max,
    Replace,
    RTrim,
    Trim,
    Upper,
)


@pytest.mark.asyncio
async def test_filtering(db):
    tournament = Tournament(name="Tournament")
    await tournament.save()

    second_tournament = Tournament(name="Tournament 2")
    await second_tournament.save()

    event_first = Event(name="1", tournament=tournament)
    await event_first.save()
    event_second = Event(name="2", tournament=second_tournament)
    await event_second.save()
    event_third = Event(name="3", tournament=tournament)
    await event_third.save()
    event_forth = Event(name="4", tournament=second_tournament)
    await event_forth.save()

    team_first = Team(name="First")
    await team_first.save()
    team_second = Team(name="Second")
    await team_second.save()

    await team_first.events.add(event_first)
    await event_second.participants.add(team_second)

    found_events = (
        await Event.filter(Q(pk__in=[event_first.pk, event_second.pk]) | Q(name="3"))
        .filter(participants__not=team_second.id)
        .order_by("name", "tournament_id")
        .distinct()
    )
    assert len(found_events) == 2
    assert found_events[0].pk == event_first.pk
    assert found_events[1].pk == event_third.pk
    await Team.filter(events__tournament_id=tournament.id).order_by("-events__name")
    await Tournament.filter(events__name__in=["1", "3"]).distinct()

    teams = await Team.filter(name__icontains="CON")
    assert len(teams) == 1
    assert teams[0].name == "Second"

    teams = await Team.filter(name__iexact="SeCoNd")
    assert len(teams) == 1
    assert teams[0].name == "Second"

    tournaments = await Tournament.filter(events__participants__name__startswith="Fir")
    assert len(tournaments) == 1
    assert tournaments[0] == tournament


@pytest.mark.asyncio
async def test_q_object_backward_related_query(db):
    await Tournament.create(name="0")
    tournament = await Tournament.create(name="Tournament")
    event = await Event.create(name="1", tournament=tournament)
    fetched_tournament = await Tournament.filter(events=event.event_id).first()
    assert fetched_tournament is not None
    assert fetched_tournament.id == tournament.id

    fetched_tournament = await Tournament.filter(Q(events=event.event_id)).first()
    assert fetched_tournament is not None
    assert fetched_tournament.id == tournament.id


@pytest.mark.asyncio
async def test_q_object_related_query(db):
    tournament_first = await Tournament.create(name="0")
    tournament_second = await Tournament.create(name="1")
    event = await Event.create(name="1", tournament=tournament_second)
    await Event.create(name="1", tournament=tournament_first)

    fetched_event = await Event.filter(tournament=tournament_second).first()
    assert fetched_event is not None
    assert fetched_event.pk == event.pk

    fetched_event = await Event.filter(Q(tournament=tournament_second)).first()
    assert fetched_event is not None
    assert fetched_event.pk == event.pk

    fetched_event = await Event.filter(Q(tournament=tournament_second.id)).first()
    assert fetched_event is not None
    assert fetched_event.pk == event.pk


@pytest.mark.asyncio
async def test_null_filter(db):
    tournament = await Tournament.create(name="Tournament")
    reporter = await Reporter.create(name="John")
    await Event.create(name="2", tournament=tournament, reporter=reporter)
    event = await Event.create(name="1", tournament=tournament)
    fetched_events = await Event.filter(reporter=None)
    assert len(fetched_events) == 1
    assert fetched_events[0].pk == event.pk


@pytest.mark.asyncio
async def test_exclude(db):
    await Tournament.create(name="0")
    tournament = await Tournament.create(name="1")

    tournaments = await Tournament.exclude(name="0")
    assert len(tournaments) == 1
    assert tournaments[0].name == tournament.name


@pytest.mark.asyncio
async def test_exclude_with_filter(db):
    await Tournament.create(name="0")
    tournament = await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = await Tournament.exclude(name="0").filter(id=tournament.id)
    assert len(tournaments) == 1
    assert tournaments[0].name == tournament.name


@pytest.mark.asyncio
async def test_filter_null_on_related(db):
    tournament = await Tournament.create(name="Tournament")
    reporter = await Reporter.create(name="John")
    event_first = await Event.create(name="1", tournament=tournament, reporter=reporter)
    event_second = await Event.create(name="2", tournament=tournament)

    team_first = await Team.create(name="1")
    team_second = await Team.create(name="2")
    await event_first.participants.add(team_first)
    await event_second.participants.add(team_second)

    fetched_teams = await Team.filter(events__reporter=None)
    assert len(fetched_teams) == 1
    assert fetched_teams[0].id == team_second.id


@pytest.mark.asyncio
async def test_filter_or(db):
    await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = await Tournament.filter(Q(name="1") | Q(name="2"))
    assert len(tournaments) == 2
    assert {t.name for t in tournaments} == {"1", "2"}


@pytest.mark.asyncio
async def test_filter_not(db):
    await Tournament.create(name="0")
    await Tournament.create(name="1")

    tournaments = await Tournament.filter(~Q(name="1"))
    assert len(tournaments) == 1
    assert tournaments[0].name == "0"


@pytest.mark.asyncio
async def test_filter_double_negation(db):
    await Tournament.create(name="0")
    await Tournament.create(name="1")

    tournaments = await Tournament.filter(~~Q(name="1"))
    assert [t.name for t in tournaments] == ["1"]

    tournaments = await Tournament.exclude(~Q(name="1"))
    assert [t.name for t in tournaments] == ["1"]


@pytest.mark.asyncio
async def test_filter_with_f_expression(db):
    await IntFields.create(intnum=1, intnum_null=1)
    await IntFields.create(intnum=2, intnum_null=1)
    assert await IntFields.filter(intnum=F("intnum_null")).count() == 1
    assert await IntFields.filter(intnum__gte=F("intnum_null")).count() == 2
    assert await IntFields.filter(intnum=F("intnum_null") + F("intnum_null")).count() == 1


@pytest.mark.asyncio
async def test_filter_not_with_or(db):
    await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")

    tournaments = await Tournament.filter(Q(name="1") | ~Q(name="2"))
    assert len(tournaments) == 2
    assert {t.name for t in tournaments} == {"0", "1"}


@test.requireCapability(dialect=In("postgres", "mysql"))
@pytest.mark.asyncio
async def test_filter_exact(db):
    obj = await DatetimeFields.create(
        datetime=datetime.datetime(
            year=2020, month=5, day=20, hour=0, minute=0, second=0, microsecond=0
        )
    )
    assert await DatetimeFields.filter(datetime__year=2020).count() == 1
    assert await DatetimeFields.filter(datetime__quarter=2).count() == 1
    assert await DatetimeFields.filter(datetime__month=5).count() == 1
    assert await DatetimeFields.filter(datetime__day=20).count() == 1
    if db.db().capabilities.dialect == "mysql":
        assert await DatetimeFields.filter(datetime__week=20).count() == 1
        assert await DatetimeFields.filter(datetime__hour=0).count() == 1
    else:
        # PostgreSQL stores timestamptz and EXTRACT uses the session timezone.
        # Refresh from DB to get the tz-aware datetime that the driver returns,
        # then convert to the PG session timezone so the expected values match.
        obj = await DatetimeFields.get(id=obj.id)
        tz_rows = await db.db().execute_query_dict("SHOW timezone")
        import zoneinfo

        server_tz = zoneinfo.ZoneInfo(tz_rows[0]["TimeZone"])
        dt = obj.datetime.astimezone(server_tz)
        week = dt.isocalendar()[1]
        assert await DatetimeFields.filter(datetime__week=week).count() == 1
        assert await DatetimeFields.filter(datetime__hour=dt.hour).count() == 1
    assert await DatetimeFields.filter(datetime__minute=0).count() == 1
    assert await DatetimeFields.filter(datetime__second=0).count() == 1
    assert await DatetimeFields.filter(datetime__microsecond=0).count() == 1

    await DateFields.create(date=datetime.date(year=2021, month=6, day=21))
    assert await DateFields.filter(date__year=-2021).count() == 0
    assert await DateFields.filter(date__year=2021).count() == 1
    assert await DateFields.filter(date__month=6).count() == 1
    assert await DateFields.filter(date__day=21).count() == 1
    assert await DateFields.filter(date__year="2021").count() == 1
    assert await DateFields.filter(date__year=2021.0).count() == 1
    assert await DateFields.filter(date="20210621").count() == 1
    assert await DateFields.filter(date="2021-06-21").count() == 1
    assert await DateFields.filter(date=datetime.date(year=2021, month=6, day=21)).count() == 1


@pytest.mark.asyncio
async def test_filter_by_aggregation_field(db):
    tournament = await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Event.create(name="2", tournament=tournament)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(events_count=1)
    assert len(tournaments) == 1
    assert tournaments[0].id == tournament.id


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_and(db):
    tournament = await Tournament.create(name="0")
    tournament_second = await Tournament.create(name="1")
    await Event.create(name="1", tournament=tournament)
    await Event.create(name="2", tournament=tournament_second)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        events_count=1, name="0"
    )
    assert len(tournaments) == 1
    assert tournaments[0].id == tournament.id


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_and_as_one_node(db):
    tournament = await Tournament.create(name="0")
    tournament_second = await Tournament.create(name="1")
    await Event.create(name="1", tournament=tournament)
    await Event.create(name="2", tournament=tournament_second)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        Q(events_count=1, name="0")
    )
    assert len(tournaments) == 1
    assert tournaments[0].id == tournament.id


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_and_as_two_nodes(db):
    tournament = await Tournament.create(name="0")
    tournament_second = await Tournament.create(name="1")
    await Event.create(name="1", tournament=tournament)
    await Event.create(name="2", tournament=tournament_second)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        Q(events_count=1) & Q(name="0")
    )
    assert len(tournaments) == 1
    assert tournaments[0].id == tournament.id


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_or(db):
    tournament = await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")
    await Event.create(name="1", tournament=tournament)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        Q(events_count=1) | Q(name="2")
    )
    assert len(tournaments) == 2
    assert {t.name for t in tournaments} == {"0", "2"}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_or_reversed(db):
    tournament = await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")
    await Event.create(name="1", tournament=tournament)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        Q(name="2") | Q(events_count=1)
    )
    assert len(tournaments) == 2
    assert {t.name for t in tournaments} == {"0", "2"}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_or_as_one_node(db):
    tournament = await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")
    await Event.create(name="1", tournament=tournament)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        Q(events_count=1, name="2", join_type=Q.OR)
    )
    assert len(tournaments) == 2
    assert {t.name for t in tournaments} == {"0", "2"}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_not(db):
    tournament = await Tournament.create(name="0")
    tournament_second = await Tournament.create(name="1")
    await Event.create(name="1", tournament=tournament)
    await Event.create(name="2", tournament=tournament_second)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        ~Q(events_count=1, name="0")
    )
    assert len(tournaments) == 1
    assert tournaments[0].id == tournament_second.id


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_or_not(db):
    tournament = await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")
    await Event.create(name="1", tournament=tournament)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        ~(Q(events_count=1) | Q(name="2"))
    )
    assert len(tournaments) == 1
    assert {t.name for t in tournaments} == {"1"}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_with_or_not_reversed(db):
    tournament = await Tournament.create(name="0")
    await Tournament.create(name="1")
    await Tournament.create(name="2")
    await Event.create(name="1", tournament=tournament)

    tournaments = await Tournament.annotate(events_count=Count("events")).filter(
        ~(Q(name="2") | Q(events_count=1))
    )
    assert len(tournaments) == 1
    assert {t.name for t in tournaments} == {"1"}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_trim(db):
    await Tournament.create(name="  1 ")
    await Tournament.create(name="2  ")

    tournaments = await Tournament.annotate(trimmed_name=Trim("name")).filter(trimmed_name="1")
    if TYPE_CHECKING:

        class AnnotatedTournament(Tournament):
            trimmed_name: str

        tournaments = cast(list[AnnotatedTournament], tournaments)

    assert len(tournaments) == 1
    assert {(t.name, t.trimmed_name) for t in tournaments} == {("  1 ", "1")}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ["name", "trim_chars", "trimmed_name"],
    [
        ("xxxhellox", "x", "hello"),
        ("ababhelloab", "ab", "hello"),
    ],
)
async def test_filter_by_trim_with_chars(db, name, trim_chars, trimmed_name):
    await Tournament.create(name=name)
    tournaments = await Tournament.annotate(trimmed_name=Trim("name", trim_chars)).filter(
        trimmed_name=trimmed_name
    )

    assert len(tournaments) == 1
    assert {(t.name, t.trimmed_name) for t in tournaments} == {(name, trimmed_name)}


@pytest.mark.asyncio
async def test_filter_by_ltrim(db):
    await Tournament.create(name="  hello ")
    tournaments = await Tournament.annotate(trimmed_name=LTrim("name")).filter(
        trimmed_name="hello "
    )

    assert len(tournaments) == 1
    assert {(t.name, t.trimmed_name) for t in tournaments} == {("  hello ", "hello ")}


@pytest.mark.asyncio
async def test_filter_by_rtrim(db):
    await Tournament.create(name="  hello ")
    tournaments = await Tournament.annotate(trimmed_name=RTrim("name")).filter(
        trimmed_name="  hello"
    )

    assert len(tournaments) == 1
    assert {(t.name, t.trimmed_name) for t in tournaments} == {("  hello ", "  hello")}


@pytest.mark.asyncio
async def test_replace(db):
    await Tournament.create(name="Tournament A")
    await Tournament.create(name="Tournament B")
    tournaments = await Tournament.annotate(replaced_name=Replace("name", "Tournament", "Contest"))
    result = {t.replaced_name for t in tournaments}
    assert result == {"Contest A", "Contest B"}


@pytest.mark.asyncio
async def test_filter_by_replace(db):
    await Tournament.create(name="1st Tournament")
    await Tournament.create(name="2nd Tournament")
    await Tournament.create(name="3rd Place")

    tournaments = await Tournament.annotate(
        replaced_name=Replace("name", "Tournament", "Contest")
    ).filter(replaced_name="1st Contest")
    assert len(tournaments) == 1
    assert {(t.name, t.replaced_name) for t in tournaments} == {("1st Tournament", "1st Contest")}


@test.requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_filter_by_aggregation_field_length(db):
    await Tournament.create(name="12345")
    await Tournament.create(name="123")
    await Tournament.create(name="1234")

    tournaments = await Tournament.annotate(name_len=Length("name")).filter(name_len__gte=4)
    assert len(tournaments) == 2
    assert {t.name for t in tournaments} == {"1234", "12345"}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_coalesce(db):
    await Tournament.create(name="1", desc="demo")
    await Tournament.create(name="2")

    tournaments = await Tournament.annotate(clean_desc=Coalesce("desc", "demo")).filter(
        clean_desc="demo"
    )
    if TYPE_CHECKING:

        class AnnotatedTournament(Tournament):
            clean_desc: str

        tournaments = cast(list[AnnotatedTournament], tournaments)

    assert len(tournaments) == 2
    assert {(t.name, t.clean_desc) for t in tournaments} == {("1", "demo"), ("2", "demo")}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_coalesce_numeric(db):
    await IntFields.create(intnum=1, intnum_null=10)
    await IntFields.create(intnum=4)

    ints = await IntFields.annotate(clean_intnum_null=Coalesce("intnum_null", 0)).filter(
        clean_intnum_null__in=(0, 10)
    )
    if TYPE_CHECKING:

        class AnnotatedIntFields(IntFields):
            clean_intnum_null: int

        ints = cast(list[AnnotatedIntFields], ints)

    assert len(ints) == 2
    assert {(i.intnum_null, i.clean_intnum_null) for i in ints} == {(None, 0), (10, 10)}


@pytest.mark.asyncio
async def test_filter_by_aggregation_field_comparison_coalesce_numeric(db):
    await IntFields.create(intnum=3, intnum_null=10)
    await IntFields.create(intnum=1, intnum_null=4)
    await IntFields.create(intnum=2)

    ints = await IntFields.annotate(clean_intnum_null=Coalesce("intnum_null", 0)).filter(
        clean_intnum_null__gt=0
    )
    if TYPE_CHECKING:

        class AnnotatedIntFields(IntFields):
            clean_intnum_null: int

        ints = cast(list[AnnotatedIntFields], ints)

    assert len(ints) == 2
    assert {i.clean_intnum_null for i in ints} == {10, 4}


@test.requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_filter_by_aggregation_field_comparison_length(db):
    t1 = await Tournament.create(name="Tournament")
    await Event.create(name="event1", tournament=t1)
    await Event.create(name="event2", tournament=t1)
    t2 = await Tournament.create(name="contest")
    await Event.create(name="event3", tournament=t2)
    await Tournament.create(name="Championship")
    t4 = await Tournament.create(name="local")
    await Event.create(name="event4", tournament=t4)
    await Event.create(name="event5", tournament=t4)
    tournaments = await Tournament.annotate(
        name_len=Length("name"), event_count=Count("events")
    ).filter(name_len__gt=5, event_count=2)
    assert len(tournaments) == 1
    assert {t.name for t in tournaments} == {"Tournament"}


@pytest.mark.asyncio
async def test_filter_by_annotation_lower(db):
    await Tournament.create(name="Tournament")
    await Tournament.create(name="NEW Tournament")
    tournaments = await Tournament.annotate(name_lower=Lower("name"))
    if TYPE_CHECKING:

        class AnnotatedTournament(Tournament):
            name_lower: str

        tournaments = cast(list[AnnotatedTournament], tournaments)

    assert len(tournaments) == 2
    assert {t.name_lower for t in tournaments} == {"tournament", "new tournament"}


@pytest.mark.asyncio
async def test_filter_by_annotation_upper(db):
    await Tournament.create(name="ToUrnAmEnT")
    await Tournament.create(name="new TOURnament")
    tournaments = await Tournament.annotate(name_upper=Upper("name"))
    if TYPE_CHECKING:

        class AnnotatedTournament(Tournament):
            name_upper: str

        tournaments = cast(list[AnnotatedTournament], tournaments)

    assert len(tournaments) == 2
    assert {t.name_upper for t in tournaments} == {"TOURNAMENT", "NEW TOURNAMENT"}


@pytest.mark.asyncio
async def test_order_by_annotation(db):
    t1 = await Tournament.create(name="Tournament")
    await Event.create(name="event1", tournament=t1)
    await Event.create(name="event2", tournament=t1)

    res = await Event.filter(tournament=t1).annotate(max_id=Max("event_id")).order_by("-event_id")
    if TYPE_CHECKING:

        class AnnotatedEvent(Event):
            max_id: int

        res = cast(list[AnnotatedEvent], res)

    assert len(res) == 2
    assert res[0].event_id > res[1].event_id
    assert res[0].max_id == res[0].event_id
    assert res[1].max_id == res[1].event_id


@pytest.mark.asyncio
async def test_values_select_relation(db):
    with pytest.raises(ValueError):
        tournament = await Tournament.create(name="New Tournament")
        await Event.create(name="Test", tournament_id=tournament.id)
        await Event.all().values("tournament")


@pytest.mark.asyncio
async def test_values_select_relation_field(db):
    tournament = await Tournament.create(name="New Tournament")
    await Event.create(name="Test", tournament_id=tournament.id)
    event_tournaments = await Event.all().values("tournament__name")
    assert event_tournaments[0]["tournament__name"] == tournament.name


@pytest.mark.asyncio
async def test_values_select_relation_field_name_override(db):
    tournament = await Tournament.create(name="New Tournament")
    await Event.create(name="Test", tournament_id=tournament.id)
    event_tournaments = await Event.all().values(tour="tournament__name")
    assert event_tournaments[0]["tour"] == tournament.name


@pytest.mark.asyncio
async def test_values_list_select_relation_field(db):
    tournament = await Tournament.create(name="New Tournament")
    await Event.create(name="Test", tournament_id=tournament.id)
    event_tournaments = await Event.all().values_list("tournament__name")
    assert event_tournaments[0][0] == tournament.name


@pytest.mark.asyncio
async def test_annotation_in_case_when(db):
    await Tournament.create(name="Tournament")
    await Tournament.create(name="NEW Tournament")
    tournaments = (
        await Tournament.annotate(name_lower=Lower("name"))
        .annotate(is_tournament=Case(When(Q(name_lower="tournament"), then="yes"), default="no"))
        .filter(is_tournament="yes")
    )
    if TYPE_CHECKING:

        class AnnotatedTournament(Tournament):
            name_lower: str
            is_tournament: str

        tournaments = cast(list[AnnotatedTournament], tournaments)

    assert len(tournaments) == 1
    assert tournaments[0].name == "Tournament"
    assert tournaments[0].name_lower == "tournament"
    assert tournaments[0].is_tournament == "yes"


@pytest.mark.asyncio
async def test_f_annotation_filter(db):
    event = await IntFields.create(intnum=1)

    ret_events = await IntFields.annotate(intnum_plus_1=F("intnum") + 1).filter(intnum_plus_1=2)
    assert ret_events == [event]


@pytest.mark.asyncio
async def test_f_annotation_custom_filter(db):
    event = await IntFields.create(intnum=1)

    base_query = IntFields.annotate(intnum_plus_1=F("intnum") + 1)

    ret_events = await base_query.filter(intnum_plus_1__gt=1)
    assert ret_events == [event]

    ret_events = await base_query.filter(intnum_plus_1__lt=3)
    assert ret_events == [event]

    ret_events = await base_query.filter(Q(intnum_plus_1__gt=1) & Q(intnum_plus_1__lt=3))
    assert ret_events == [event]

    ret_events = await base_query.filter(intnum_plus_1__isnull=True)
    assert ret_events == []


@pytest.mark.asyncio
async def test_f_annotation_join(db):
    tournament_a = await Tournament.create(name="A")
    tournament_b = await Tournament.create(name="B")
    await Tournament.create(name="C")
    event_a = await Event.create(name="A", tournament=tournament_a)
    await Event.create(name="B", tournament=tournament_b)

    events = (
        await Event.all()
        .annotate(tournament_name=F("tournament__name"))
        .filter(tournament_name="A")
    )
    assert events == [event_a]


@pytest.mark.asyncio
async def test_f_annotation_custom_filter_requiring_join(db):
    tournament_a = await Tournament.create(name="A")
    tournament_b = await Tournament.create(name="B")
    await Tournament.create(name="C")
    await Event.create(name="A", tournament=tournament_a)
    event_b = await Event.create(name="B", tournament=tournament_b)

    events = (
        await Event.all()
        .annotate(tournament_name=F("tournament__name"))
        .filter(tournament_name__gt="A")
    )
    assert events == [event_b]


@pytest.mark.asyncio
async def test_f_annotation_custom_filter_requiring_nested_joins(db):
    tournament = await Tournament.create(name="Tournament")

    second_tournament = await Tournament.create(name="Tournament 2")

    event_first = await Event.create(name="1", tournament=tournament)
    event_second = await Event.create(name="2", tournament=second_tournament)
    await Event.create(name="3", tournament=tournament)
    await Event.create(name="4", tournament=second_tournament)

    team_first = await Team.create(name="First")
    team_second = await Team.create(name="Second")

    await team_first.events.add(event_first)
    await event_second.participants.add(team_second)

    res = await Tournament.annotate(pname=F("events__participants__name")).filter(
        pname__startswith="Fir"
    )
    assert res == [tournament]


@pytest.mark.asyncio
async def test_m2m_filter_multiple_relations_to_same_table(db):
    """Two M2M relations from same model to same target should produce correct results."""
    vanilla = await Flavor.create(name="vanilla")
    chocolate = await Flavor.create(name="chocolate")
    mint = await Flavor.create(name="mint")

    latte = await Drink.create(name="Latte")
    await latte.flavors.add(vanilla, chocolate)
    await latte.toppings.add(mint)

    mocha = await Drink.create(name="Mocha")
    await mocha.flavors.add(chocolate)
    await mocha.toppings.add(chocolate, vanilla)

    # Filter on both M2M relations — different values
    result = await Drink.filter(flavors__name="vanilla", toppings__name="mint")
    assert len(result) == 1
    assert result[0].name == "Latte"

    # Filter on both M2M relations — same value through different relations
    result = await Drink.filter(flavors__name="chocolate", toppings__name="chocolate")
    assert len(result) == 1
    assert result[0].name == "Mocha"

    # Filter that should return no results
    result = await Drink.filter(flavors__name="mint", toppings__name="vanilla")
    assert len(result) == 0


@pytest.mark.asyncio
async def test_annotation_does_not_replace_related_field_in_filter(db):
    """`tournament__desc` is the tournament's field, even if the events have a `desc` annotation."""
    first = await Tournament.create(name="First", desc="FINAL")
    second = await Tournament.create(name="Final", desc="other")
    event_first = await Event.create(name="1", tournament=first)
    event_second = await Event.create(name="2", tournament=second)

    events = Event.annotate(desc=Upper("name"))
    assert await events.filter(tournament__desc="FINAL") == [event_first]
    assert await events.exclude(tournament__desc="FINAL") == [event_second]
    assert await events.filter(tournament__desc="FINAL").count() == 1
    # The annotation itself can still be combined with the related field
    assert await events.filter(desc="1", tournament__desc="FINAL") == [event_first]
    assert await events.filter(desc="2", tournament__desc="FINAL") == []


@pytest.mark.asyncio
async def test_annotation_does_not_replace_backward_related_field_in_filter(db):
    first = await Tournament.create(name="First")
    second = await Tournament.create(name="Second")
    await Event.create(name="b", token="A", tournament=first)
    await Event.create(name="a", token="B", tournament=second)

    tournaments = Tournament.annotate(token=Upper("name"))
    assert await tournaments.filter(events__token="A") == [first]
    assert await tournaments.filter(events__token__startswith="B") == [second]


@pytest.mark.asyncio
async def test_annotation_does_not_replace_related_field_in_delete_and_update(db):
    first = await Tournament.create(name="First", desc="FINAL")
    second = await Tournament.create(name="Final", desc="other")
    event_first = await Event.create(name="1", tournament=first)
    event_second = await Event.create(name="2", tournament=second)

    query = Event.annotate(desc=Upper("name")).filter(tournament__desc="FINAL")
    assert await query.update(alias=7) == 1
    assert await Event.filter(alias=7) == [event_first]
    assert await query.delete() == 1
    assert await Event.all() == [event_second]


@pytest.mark.asyncio
async def test_annotation_is_not_available_through_relation(db):
    with pytest.raises(FieldError, match="Unknown filter param 'name_upper'"):
        await Event.annotate(name_upper=Upper("name")).filter(tournament__name_upper="FINAL")
