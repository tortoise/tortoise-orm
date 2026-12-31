import pytest

from tests.testmodels import Address, Event, Team, Tournament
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


async def _create_tournaments_with_events():
    """Create three tournaments with 3, 1 and 0 events."""
    first = await Tournament.create(name="first")
    second = await Tournament.create(name="second")
    await Tournament.create(name="third")
    for name, tournament in (("a", first), ("b", second), ("c", first), ("d", first)):
        await Event.create(name=name, tournament=tournament)


async def _create_teams_with_events():
    """Create two teams, of which one is in the events a, b and c and the other in b."""
    tournament = await Tournament.create(name="tournament")
    first = await Team.create(name="first")
    second = await Team.create(name="second")
    for name, teams in (("a", [first]), ("b", [first, second]), ("c", [first])):
        event = await Event.create(name=name, tournament=tournament)
        await event.participants.add(*teams)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "limit,offset,expected",
    [
        (1, 0, [["d"], ["b"], []]),
        (2, 0, [["d", "c"], ["b"], []]),
        (1, 1, [["c"], [], []]),
        (None, 1, [["c", "a"], [], []]),
        (0, 0, [[], [], []]),
    ],
)
async def test_prefetch_limit_applies_to_each_object(db, limit, offset, expected):
    await _create_tournaments_with_events()
    events = Event.all().order_by("-name")
    if limit is not None:
        events = events.limit(limit)
    if offset:
        events = events.offset(offset)
    tournaments = await Tournament.all().order_by("id").prefetch_related(Prefetch("events", events))
    assert [[event.name for event in t.events] for t in tournaments] == expected


@pytest.mark.asyncio
async def test_prefetch_limit_with_filter_and_to_attr(db):
    await _create_tournaments_with_events()
    events = Event.filter(name__not="d").order_by("-tournament__name", "-name")[:1]
    tournaments = (
        await Tournament.all()
        .order_by("id")
        .prefetch_related(Prefetch("events", events, to_attr="latest"))
    )
    assert [[event.name for event in t.latest] for t in tournaments] == [["c"], ["b"], []]


@pytest.mark.asyncio
async def test_prefetch_limit_with_order_by_annotation(db):
    await _create_tournaments_with_events()
    event = await Event.get(name="c")
    await event.participants.add(await Team.create(name="team"))
    events = Event.annotate(teams=Count("participants")).order_by("-teams", "name").limit(2)
    tournaments = await Tournament.all().order_by("id").prefetch_related(Prefetch("events", events))
    assert [[(event.name, event.teams) for event in t.events] for t in tournaments] == [
        [("c", 1), ("a", 0)],
        [("b", 0)],
        [],
    ]


@pytest.mark.asyncio
async def test_prefetch_m2m_limit_applies_to_each_object(db):
    await _create_teams_with_events()
    events = Event.all().order_by("-name").limit(2)
    teams = await Team.all().order_by("id").prefetch_related(Prefetch("events", events))
    assert [[event.name for event in t.events] for t in teams] == [["c", "b"], ["b"]]

    events = Event.all().order_by("-name").limit(1).offset(1)
    teams = await Team.all().order_by("id").prefetch_related(Prefetch("events", events))
    assert [[event.name for event in t.events] for t in teams] == [["b"], []]


@pytest.mark.asyncio
async def test_prefetch_limit_with_duplicate_rows(db):
    await _create_tournaments_with_events()
    for event in await Event.all():
        await event.participants.add(await Team.create(name="x"), await Team.create(name="x"))
    events = Event.filter(participants__name="x").order_by("name")
    for queryset, expected in (
        (events.limit(3), [["a", "a", "c"], ["b", "b"], []]),
        (events.distinct().limit(2), [["a", "c"], ["b"], []]),
    ):
        tournaments = (
            await Tournament.all().order_by("id").prefetch_related(Prefetch("events", queryset))
        )
        assert [[event.name for event in t.events] for t in tournaments] == expected
