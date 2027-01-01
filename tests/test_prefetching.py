import pytest

from tests.testmodels import (
    Address,
    Event,
    Principal,
    School,
    SourceFields,
    Student,
    Team,
    Tournament,
)
from tortoise.exceptions import FieldError, OperationalError
from tortoise.functions import Count
from tortoise.query_utils import Prefetch


@pytest.mark.asyncio
async def test_prefetch(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)
    team = await Team.create(name="1")
    team_second = await Team.create(name="2")
    await event.participants.add(team, team_second)
    tournament = await Tournament.all().prefetch_related("events__participants").first()
    assert len(tournament.events[0].participants) == 2
    assert len(tournament.events[1].participants) == 0


@pytest.mark.asyncio
async def test_prefetch_object(db):
    tournament = await Tournament.create(name="tournament")
    await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)
    tournament_with_filtered = (
        await Tournament.all()
        .prefetch_related(Prefetch("events", queryset=Event.filter(name="First")))
        .first()
    )
    tournament = await Tournament.first().prefetch_related("events")
    assert len(tournament_with_filtered.events) == 1
    assert len(tournament.events) == 2


@pytest.mark.asyncio
async def test_prefetch_unknown_field(db):
    with pytest.raises(OperationalError):
        tournament = await Tournament.create(name="tournament")
        await Event.create(name="First", tournament=tournament)
        await Event.create(name="Second", tournament=tournament)
        await (
            Tournament.all()
            .prefetch_related(Prefetch("events1", queryset=Event.filter(name="First")))
            .first()
        )


@pytest.mark.asyncio
async def test_prefetch_m2m(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    team = await Team.create(name="1")
    team_second = await Team.create(name="2")
    await event.participants.add(team, team_second)
    fetched_events = (
        await Event.all()
        .prefetch_related(Prefetch("participants", queryset=Team.filter(name="1")))
        .first()
    )
    assert len(fetched_events.participants) == 1


@pytest.mark.asyncio
async def test_prefetch_o2o(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    await Address.create(city="Santa Monica", street="Ocean", event=event)

    fetched_events = await Event.all().prefetch_related("address").first()

    assert fetched_events.address.city == "Santa Monica"


@pytest.mark.asyncio
async def test_prefetch_nested(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)
    team = await Team.create(name="1")
    team_second = await Team.create(name="2")
    await event.participants.add(team, team_second)
    fetched_tournaments = (
        await Tournament.all()
        .prefetch_related(
            Prefetch("events", queryset=Event.filter(name="First")),
            Prefetch("events__participants", queryset=Team.filter(name="1")),
        )
        .first()
    )
    assert len(fetched_tournaments.events[0].participants) == 1


@pytest.mark.asyncio
async def test_prefetch_nested_with_aggregation(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)
    team = await Team.create(name="1")
    team_second = await Team.create(name="2")
    await event.participants.add(team, team_second)
    fetched_tournaments = (
        await Tournament.all()
        .prefetch_related(
            Prefetch("events", queryset=Event.annotate(teams=Count("participants")).filter(teams=2))
        )
        .first()
    )
    assert len(fetched_tournaments.events) == 1
    assert fetched_tournaments.events[0].pk == event.pk


@pytest.mark.asyncio
async def test_prefetch_direct_relation(db):
    tournament = await Tournament.create(name="tournament")
    await Event.create(name="First", tournament=tournament)
    event = await Event.first().prefetch_related("tournament")
    assert event.tournament.id == tournament.id


@pytest.mark.asyncio
async def test_prefetch_bad_key(db):
    tournament = await Tournament.create(name="tournament")
    await Event.create(name="First", tournament=tournament)
    with pytest.raises(FieldError, match="Relation tour1nament for models.Event not found"):
        await Event.first().prefetch_related("tour1nament")


@pytest.mark.asyncio
async def test_prefetch_m2m_filter(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    team_second = await Team.create(name="2")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team, team_second)
    event = await Event.first().prefetch_related(Prefetch("participants", Team.filter(name="2")))
    assert len(event.participants) == 1
    assert list(event.participants) == [team_second]


@pytest.mark.asyncio
async def test_prefetch_m2m_to_attr(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    team_second = await Team.create(name="2")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team, team_second)
    event = await Event.first().prefetch_related(
        Prefetch("participants", Team.filter(name="1"), to_attr="to_attr_participants_1"),
        Prefetch("participants", Team.filter(name="2"), to_attr="to_attr_participants_2"),
    )
    assert list(event.to_attr_participants_1) == [team]
    assert list(event.to_attr_participants_2) == [team_second]


@pytest.mark.asyncio
async def test_prefetch_m2m_annotate(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team)
    event = await Event.first().prefetch_related(
        Prefetch("participants", Team.annotate(count_events=Count("events")))
    )
    for team in event.participants:
        assert team.count_events == 1
    second_event = await Event.create(name="Second", tournament=tournament)
    await team.events.add(second_event)
    event = await Event.get(pk=second_event.pk).prefetch_related(
        Prefetch("participants", Team.annotate(count_events=Count("events")))
    )
    assert event.participants[0].count_events == 2


@pytest.mark.asyncio
async def test_prefetch_m2m_select_related(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    event = await Event.create(name="First", tournament=tournament)
    await team.events.add(event)
    team = await Team.first().prefetch_related(
        Prefetch("events", Event.all().select_related("tournament"))
    )
    for event in team.events:
        assert event.tournament == tournament


@pytest.mark.asyncio
async def test_prefetch_m2m_order_by(db):
    tournament = await Tournament.create(name="tournament")
    team_1 = await Team.create(name="1")
    team_2 = await Team.create(name="2")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team_1, team_2)
    event_1 = await Event.first().prefetch_related(
        Prefetch("participants", Team.all().order_by("name"))
    )
    event_2 = await Event.first().prefetch_related(
        Prefetch("participants", Team.all().order_by("-name"))
    )
    assert [team.name for team in event_1.participants] == ["1", "2"]
    assert [team.name for team in event_2.participants] == ["2", "1"]


@pytest.mark.asyncio
async def test_prefetch_m2m_only(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    event = await Event.create(name="First", tournament=tournament)
    await team.events.add(event)
    team = await Team.first().prefetch_related(Prefetch("events", Event.all().only("name")))
    assert len(team.events) == 1
    for event in team.events:
        assert bool(event.pk)


@pytest.mark.asyncio
async def test_prefetch_reverse_fk_only(db):
    first = await Tournament.create(name="first")
    second = await Tournament.create(name="second")
    await Event.create(name="a", tournament=first)
    await Event.create(name="b", tournament=second)
    await Event.create(name="c", tournament=first)

    tournaments = (
        await Tournament.all()
        .order_by("id")
        .prefetch_related(Prefetch("events", Event.all().order_by("name").only("name")))
    )

    assert [[e.name for e in t.events] for t in tournaments] == [["a", "c"], ["b"]]
    with pytest.raises(AttributeError):
        _ = tournaments[0].events[0].modified


@pytest.mark.asyncio
async def test_prefetch_reverse_o2o_only(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)
    await Address.create(city="Santa Monica", street="Ocean", event=event)

    events = (
        await Event.all()
        .order_by("name")
        .prefetch_related(Prefetch("address", Address.all().only("city"), to_attr="to_address"))
    )

    assert events[0].address.city == events[0].to_address.city == "Santa Monica"
    assert events[1].address is None
    with pytest.raises(AttributeError):
        _ = events[0].address.street


@pytest.mark.asyncio
async def test_prefetch_direct_relation_only(db):
    first = await Tournament.create(name="first", desc="desc")
    second = await Tournament.create(name="second")
    await Event.create(name="a", tournament=first)
    await Event.create(name="b", tournament=second)

    events = (
        await Event.all()
        .order_by("name")
        .prefetch_related(Prefetch("tournament", Tournament.all().only("name")))
    )

    assert [e.tournament.name for e in events] == ["first", "second"]
    with pytest.raises(AttributeError):
        _ = events[0].tournament.desc


@pytest.mark.asyncio
async def test_prefetch_only_with_to_field(db):
    school = await School.create(id=1024, name="School1")
    await Student.create(name="Sang-Heon Jeon", school=school)
    await Principal.create(name="Sang-Heon Jeon2", school=school)

    school = await School.get(name="School1").prefetch_related(
        Prefetch("students", Student.all().only("name")),
        Prefetch("principal", Principal.all().only("name")),
    )
    student = await Student.first().prefetch_related(Prefetch("school", School.all().only("name")))

    assert [s.name for s in school.students] == ["Sang-Heon Jeon"]
    assert school.principal.name == "Sang-Heon Jeon2"
    assert student.school.name == "School1"


@pytest.mark.asyncio
async def test_prefetch_only_with_source_field(db):
    parent = await SourceFields.create(chars="parent")
    await SourceFields.create(chars="child", fk=parent, o2o=parent)

    parent = await SourceFields.get(chars="parent").prefetch_related(
        Prefetch("fkrev", SourceFields.all().only("chars")),
        Prefetch("o2o_rev", SourceFields.all().only("chars")),
    )
    child = await SourceFields.get(chars="child").prefetch_related(
        Prefetch("fk", SourceFields.all().only("chars"))
    )

    assert [c.chars for c in parent.fkrev] == ["child"]
    assert parent.o2o_rev.chars == "child"
    assert child.fk.chars == "parent"


@pytest.mark.asyncio
@pytest.mark.parametrize("nested", [False, True])
async def test_only_with_prefetch_related(db, nested):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(await Team.create(name="1"), await Team.create(name="2"))
    await Address.create(city="Santa Monica", street="Ocean", event=event)

    events = (
        Event.all().only("name").prefetch_related("participants", "address", "tournament__events")
    )
    if nested:
        tournament = await Tournament.first().prefetch_related(Prefetch("events", events))
        event = tournament.events[0]
    else:
        event = await events.first()

    assert sorted(team.name for team in event.participants) == ["1", "2"]
    assert event.address.city == "Santa Monica"
    assert [e.name for e in event.tournament.events] == ["First"]
    with pytest.raises(AttributeError):
        _ = event.modified


@pytest.mark.asyncio
async def test_only_with_prefetch_related_to_field(db):
    school = await School.create(id=1024, name="School1")
    await Student.create(name="Sang-Heon Jeon", school=school)

    school = await School.first().only("name").prefetch_related("students__school")

    assert [s.name for s in school.students] == ["Sang-Heon Jeon"]
    assert school.students[0].school.name == "School1"


@pytest.mark.asyncio
async def test_prefetch_o2o_to_attr(db):
    tournament = await Tournament.create(name="tournament")
    event = await Event.create(name="First", tournament=tournament)
    address = await Address.create(city="Santa Monica", street="Ocean", event=event)
    event = await Event.get(pk=event.pk).prefetch_related(
        Prefetch("address", to_attr="to_address", queryset=Address.all())
    )
    assert address.pk == event.to_address.pk


@pytest.mark.asyncio
async def test_prefetch_direct_relation_to_attr(db):
    tournament = await Tournament.create(name="tournament")
    await Event.create(name="First", tournament=tournament)
    event = await Event.first().prefetch_related(
        Prefetch("tournament", queryset=Tournament.all(), to_attr="to_attr_tournament")
    )
    assert event.to_attr_tournament.id == tournament.id
