import logging
from typing import TYPE_CHECKING, cast

import pytest

from tests.testmodels import Event, Team, Tournament
from tortoise.query_utils import Prefetch


@pytest.mark.asyncio
async def test_prefetch_related_accumulates_across_calls(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team)

    fetched = (
        await Event.filter(pk=event.pk)
        .prefetch_related("tournament")
        .prefetch_related("participants")
        .get()
    )
    assert fetched.tournament == tournament
    assert list(fetched.participants) == [team]


@pytest.mark.asyncio
async def test_prefetch_related_accumulates_strings_and_prefetches(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team)

    fetched = (
        await Event.filter(pk=event.pk)
        .prefetch_related(Prefetch("participants", Team.all(), to_attr="teams"))
        .prefetch_related("tournament")
        .get()
    )
    if TYPE_CHECKING:
        from tortoise.fields import ManyToManyRelation

        class ToAttrPrefetchEvent(Event):
            teams: ManyToManyRelation[Team]

        fetched = cast(ToAttrPrefetchEvent, fetched)

    assert fetched.tournament == tournament
    assert list(fetched.teams) == [team]


@pytest.mark.asyncio
async def test_prefetch_related_does_not_share_state_with_source_queryset(db):
    tournament = await Tournament.create(name="tournament")
    team = await Team.create(name="1")
    event = await Event.create(name="First", tournament=tournament)
    await event.participants.add(team)

    source = Event.filter(pk=event.pk).prefetch_related("tournament")
    derived = source.prefetch_related("participants")

    from_source = await source.get()
    assert from_source.tournament == tournament
    assert not isinstance(from_source.participants, list)

    from_derived = await derived.get()
    assert from_derived.tournament == tournament
    assert list(from_derived.participants) == [team]


async def _await_and_count_selects(queryset, caplog):
    caplog.clear()
    result = await queryset
    selects = sum(
        record.name == "tortoise.db_client"
        and record.getMessage().lstrip().upper().startswith("SELECT")
        for record in caplog.records
    )
    return result, selects


@pytest.mark.asyncio
async def test_prefetch_related_reawait_mixed_lookups_runs_same_queries(db, caplog):
    tournament = await Tournament.create(name="tournament")
    team_a = await Team.create(name="A")
    team_b = await Team.create(name="B")
    event_1 = await Event.create(name="1", tournament=tournament)
    event_2 = await Event.create(name="2", tournament=tournament)
    await event_1.participants.add(team_a, team_b)
    await event_2.participants.add(team_b)

    queryset = (
        Event.filter(tournament=tournament)
        .order_by("name")
        .prefetch_related(
            Prefetch("participants", Team.filter(name="A"), to_attr="team_a"),
            Prefetch("participants", Team.filter(name="B"), to_attr="team_b"),
            "tournament",
        )
    )
    caplog.set_level(logging.DEBUG, logger="tortoise.db_client")
    counts = []
    for _ in range(3):
        events, selects = await _await_and_count_selects(queryset, caplog)
        counts.append(selects)
        assert [event.name for event in events] == ["1", "2"]
        assert [list(getattr(event, "team_a")) for event in events] == [[team_a], []]
        assert [list(getattr(event, "team_b")) for event in events] == [[team_b], [team_b]]
        assert [event.tournament for event in events] == [tournament, tournament]

    # The main query plus at least one query per prefetch lookup must have been captured.
    assert counts[0] >= 4
    assert counts == [counts[0]] * 3


@pytest.mark.asyncio
async def test_prefetch_related_reawait_nested_lookup_runs_same_queries(db, caplog):
    tournament = await Tournament.create(name="tournament")
    team_a = await Team.create(name="A")
    team_b = await Team.create(name="B")
    event = await Event.create(name="1", tournament=tournament)
    await event.participants.add(team_a, team_b)

    queryset = Event.filter(pk=event.pk).prefetch_related(
        Prefetch("participants", Team.all().order_by("name")),
        "participants__events",
    )
    caplog.set_level(logging.DEBUG, logger="tortoise.db_client")
    counts = []
    for _ in range(3):
        events, selects = await _await_and_count_selects(queryset, caplog)
        counts.append(selects)
        assert [event.name for event in events] == ["1"]
        assert [team.name for team in events[0].participants] == ["A", "B"]

    assert counts[0] >= 3
    assert counts == [counts[0]] * 3
