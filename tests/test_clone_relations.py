from typing import TYPE_CHECKING, cast

import pytest

from tests.testmodels import Address, Event, Team, Tournament


@pytest.mark.asyncio
async def test_clone_adds_many_to_many_to_itself(db):
    tournament = await Tournament.create(name="Cup")
    event = await Event.create(name="Final", tournament=tournament)
    red = await Team.create(name="red")
    blue = await Team.create(name="blue")
    await event.participants.add(red)

    cloned = event.clone()
    await cloned.save()
    await cloned.participants.add(blue)

    assert await Team.filter(events=event.pk).values_list("name", flat=True) == ["red"]
    assert await Team.filter(events=cloned.pk).values_list("name", flat=True) == ["blue"]


@pytest.mark.parametrize("method", ["clear", "remove"])
@pytest.mark.asyncio
async def test_clone_keeps_many_to_many_of_original(db, method):
    tournament = await Tournament.create(name="Cup")
    event = await Event.create(name="Final", tournament=tournament)
    red = await Team.create(name="red")
    await event.participants.add(red)
    await event.fetch_related("participants")

    cloned = event.clone()
    await cloned.save()
    if method == "clear":
        await cloned.participants.clear()
    else:
        await cloned.participants.remove(red)

    assert await Team.filter(events=event.pk).values_list("name", flat=True) == ["red"]
    assert [team.name for team in event.participants] == ["red"]


@pytest.mark.asyncio
async def test_clone_has_its_own_reverse_foreign_key(db):
    tournament = await Tournament.create(name="Cup")
    await tournament.events.create(name="Semifinal")

    cloned = tournament.clone()
    await cloned.save()
    assert await cloned.events.all().count() == 0
    created = await cloned.events.create(name="Final")

    assert created.tournament_id == cloned.pk
    assert await tournament.events.all().values_list("name", flat=True) == ["Semifinal"]


@pytest.mark.asyncio
async def test_clone_has_its_own_reverse_one_to_one(db):
    tournament = await Tournament.create(name="Cup")
    event = await Event.create(name="Final", tournament=tournament)
    if TYPE_CHECKING:
        from tortoise import fields

        class EventWithAddress(Event):
            address: fields.BackwardOneToOneRelation["Address"]

        event = cast(EventWithAddress, event)

    await Address.create(city="Kochi", street="MG Road", event=event)
    await event.fetch_related("address")

    cloned = event.clone()
    await cloned.save()

    assert await cloned.address is None
    assert event.address.city == "Kochi"


@pytest.mark.asyncio
async def test_clone_keeps_fetched_foreign_key(db):
    tournament = await Tournament.create(name="Cup")
    event = await Event.create(name="Final", tournament=tournament)

    cloned = event.clone()

    assert cloned.tournament is tournament
    assert cloned.tournament_id == tournament.pk
