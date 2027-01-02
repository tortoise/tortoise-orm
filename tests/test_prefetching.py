import logging
import re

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


def _count_selects(records: list[logging.LogRecord], table: str) -> int:
    pattern = re.compile(
        rf'\bFROM\s+(?:["`\[]?\w+["`\]]?\.)?["`\[]?{re.escape(table)}["`\]]?(?:\s|:|$)',
        re.IGNORECASE,
    )
    return sum(
        1
        for rec in records
        if rec.getMessage().lstrip().upper().startswith("SELECT")
        and pattern.search(rec.getMessage())
    )


@pytest.mark.asyncio
async def test_prefetch_forwarded_applies_to_all_entries_for_same_relation(db):
    tournament = await Tournament.create(name="tournament")
    first = await Event.create(name="First", tournament=tournament)
    second = await Event.create(name="Second", tournament=tournament)
    team_1 = await Team.create(name="1")
    team_2 = await Team.create(name="2")
    await first.participants.add(team_1)
    await second.participants.add(team_2)

    fetched = (
        await Tournament.all()
        .prefetch_related(
            Prefetch("events", queryset=Event.filter(name="First"), to_attr="first_events"),
            Prefetch("events", queryset=Event.filter(name="Second"), to_attr="second_events"),
            Prefetch("events__participants", queryset=Team.all(), to_attr="loaded_teams"),
        )
        .first()
    )

    assert list(fetched.first_events[0].loaded_teams) == [team_1]
    assert list(fetched.second_events[0].loaded_teams) == [team_2]


@pytest.mark.asyncio
async def test_prefetch_nested_does_not_duplicate_queries_across_awaits(db, caplog):
    tournament = await Tournament.create(name="tournament")
    first = await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)
    team_1 = await Team.create(name="1")
    team_2 = await Team.create(name="2")
    await first.participants.add(team_1, team_2)

    qs = Tournament.all().prefetch_related(
        Prefetch("events", queryset=Event.filter(name="First"), to_attr="first_events"),
        Prefetch("events__participants", queryset=Team.filter(name="1")),
    )

    for _ in range(2):
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger="tortoise.db_client"):
            fetched = await qs
        assert _count_selects(caplog.records, Event._meta.db_table) == 1
        assert _count_selects(caplog.records, Team._meta.db_table) == 1
        assert list(fetched[0].first_events[0].participants) == [team_1]


@pytest.mark.asyncio
async def test_prefetch_object_and_string_does_not_duplicate_query(db, caplog):
    tournament = await Tournament.create(name="tournament")
    first = await Event.create(name="First", tournament=tournament)
    await Event.create(name="Second", tournament=tournament)

    with caplog.at_level(logging.DEBUG, logger="tortoise.db_client"):
        fetched = (
            await Tournament.all()
            .prefetch_related(
                Prefetch("events", queryset=Event.filter(name="First"), to_attr="first_events"),
                "events",
            )
            .first()
        )

    assert _count_selects(caplog.records, Event._meta.db_table) == 1
    assert list(fetched.first_events) == [first]


@pytest.mark.asyncio
async def test_prefetch_forwarded_clones_queryset_with_related_ordering(db):
    tournament = await Tournament.create(name="tournament")
    first = await Event.create(name="First", tournament=tournament)
    second = await Event.create(name="Second", tournament=tournament)
    team_1 = await Team.create(name="1")
    team_2 = await Team.create(name="2")
    await first.participants.add(team_1)
    await second.participants.add(team_2)

    qs = Tournament.all().prefetch_related(
        Prefetch("events", queryset=Event.filter(name="First"), to_attr="first_events"),
        Prefetch("events", queryset=Event.filter(name="Second"), to_attr="second_events"),
        Prefetch(
            "events__participants",
            queryset=Team.all().order_by("events__name"),
            to_attr="ordered_teams",
        ),
    )

    for _ in range(2):
        fetched = await qs
        assert list(fetched[0].first_events[0].ordered_teams) == [team_1]
        assert list(fetched[0].second_events[0].ordered_teams) == [team_2]
