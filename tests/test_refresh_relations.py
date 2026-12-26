import pytest

from tests.testmodels import Event, SourceFields, StraightFields, Tournament

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("db")]


async def test_refresh_drops_outdated_related_object() -> None:
    first = await Tournament.create(name="first")
    second = await Tournament.create(name="second")
    event = await Event.create(name="event", tournament=first)
    await Event.filter(pk=event.pk).update(tournament_id=second.pk)

    await event.refresh_from_db()

    assert event.tournament_id == second.pk
    assert await event.tournament == second


async def test_refresh_selected_key_drops_outdated_related_object() -> None:
    first = await Tournament.create(name="first")
    second = await Tournament.create(name="second")
    event = await Event.create(name="event", tournament=first)
    await Event.filter(pk=event.pk).update(tournament_id=second.pk)

    await event.refresh_from_db(fields=["name"])
    assert event.tournament is first

    await event.refresh_from_db(fields=["tournament_id"])
    assert await event.tournament == second


async def test_refresh_drops_related_object_set_to_null() -> None:
    parent = await StraightFields.create(chars="parent")
    child = await StraightFields.create(chars="child", fk=parent)
    await StraightFields.filter(pk=child.pk).update(fk_id=None)

    await child.refresh_from_db()

    assert child.fk_id is None  # type: ignore[attr-defined]
    assert await child.fk is None  # type: ignore[misc]


async def test_refresh_drops_cached_null_relation() -> None:
    parent = await StraightFields.create(chars="parent")
    child = await StraightFields.create(chars="child", fk=None)
    await StraightFields.filter(pk=child.pk).update(fk_id=parent.pk)

    await child.refresh_from_db()

    assert await child.fk == parent  # type: ignore[misc]


@pytest.mark.parametrize("model", [StraightFields, SourceFields])
async def test_refresh_drops_outdated_one_to_one(model) -> None:
    first = await model.create(chars="first")
    second = await model.create(chars="second")
    child = await model.create(chars="child", o2o=first)
    await model.filter(pk=child.pk).update(o2o_id=second.pk)

    await child.refresh_from_db()

    assert await child.o2o == second


async def test_refresh_keeps_matching_related_object() -> None:
    tournament = await Tournament.create(name="first")
    event = await Event.create(name="event", tournament=tournament)
    await Event.filter(pk=event.pk).update(name="renamed")

    await event.refresh_from_db()

    assert event.name == "renamed"
    assert event.tournament is tournament


async def test_refresh_other_field_keeps_assigned_object() -> None:
    event = await Event.create(name="event", tournament=await Tournament.create(name="first"))
    unsaved = Tournament(name="unsaved")
    event.tournament = unsaved
    await unsaved.save()

    await event.refresh_from_db(fields=["name"])

    assert event.tournament is unsaved
