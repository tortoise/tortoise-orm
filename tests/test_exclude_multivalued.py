import pytest

from tests.testmodels import Event, Team, Tournament
from tortoise.expressions import Q


async def _setup() -> None:
    cup = await Tournament.create(name="cup")
    league = await Tournament.create(name="league")
    await Tournament.create(name="empty")

    final = await Event.create(name="final", tournament=cup)
    await Event.create(name="semi", tournament=cup)
    await Event.create(name="opener", tournament=league)

    reds = await Team.create(name="reds")
    blues = await Team.create(name="blues")
    await final.participants.add(reds, blues)
    opener = await Event.get(name="opener")
    await opener.participants.add(blues)


async def _names(queryset) -> list[str]:
    return sorted(await queryset.values_list("name", flat=True))


@pytest.mark.asyncio
async def test_exclude_reverse_relation(db):
    await _setup()
    # "cup" has an event that doesn't match, but it also has "final", so it is excluded.
    assert await _names(Tournament.exclude(events__name="final")) == ["empty", "league"]


@pytest.mark.asyncio
async def test_exclude_reverse_relation_keeps_rows_without_related_rows(db):
    await _setup()
    assert await _names(Tournament.exclude(events__name="missing")) == ["cup", "empty", "league"]
    assert await Tournament.exclude(events__name="final").count() == 2


@pytest.mark.asyncio
async def test_filter_negated_q_reverse_relation(db):
    await _setup()
    assert await _names(Tournament.filter(~Q(events__name="final"))) == ["empty", "league"]
    assert await _names(Tournament.filter(Q(name="cup") | ~Q(events__name="semi"))) == [
        "cup",
        "empty",
        "league",
    ]


@pytest.mark.asyncio
async def test_exclude_many_to_many(db):
    await _setup()
    # "final" has "blues" among its participants, so it is excluded even though it also has "reds".
    assert await _names(Event.exclude(participants__name="blues")) == ["semi"]
    assert await _names(Event.exclude(participants__name="reds")) == ["opener", "semi"]


@pytest.mark.asyncio
async def test_exclude_across_two_relations(db):
    await _setup()
    assert await _names(Tournament.exclude(events__participants__name="reds")) == [
        "empty",
        "league",
    ]


@pytest.mark.asyncio
async def test_exclude_multivalued_combined_with_local_condition(db):
    await _setup()
    assert await _names(Tournament.exclude(Q(events__name="final") & Q(name="league"))) == [
        "cup",
        "empty",
        "league",
    ]


@pytest.mark.asyncio
async def test_exclude_multivalued_on_update_and_delete(db):
    await _setup()
    assert await Tournament.exclude(events__name="final").update(desc="kept") == 2
    assert await _names(Tournament.filter(desc="kept")) == ["empty", "league"]

    assert await Event.exclude(participants__name="blues").delete() == 1
    assert await _names(Event.all()) == ["final", "opener"]
