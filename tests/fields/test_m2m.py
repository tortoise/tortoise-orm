import pytest

from tests import testmodels
from tortoise.exceptions import ConfigurationError, FieldError, OperationalError
from tortoise.fields import ManyToManyField


@pytest.mark.asyncio
async def test_empty(db):
    """Test creating M2M model without relations."""
    await testmodels.M2MOne.create()


@pytest.mark.asyncio
async def test__add(db):
    """Test adding a related object via M2M relation."""
    one = await testmodels.M2MOne.create(name="One")
    two = await testmodels.M2MTwo.create(name="Two")
    await one.two.add(two)
    assert await one.two == [two]
    assert await two.one == [one]


@pytest.mark.asyncio
async def test__add__nothing(db):
    """Test adding nothing to M2M relation."""
    one = await testmodels.M2MOne.create(name="One")
    await one.two.add()


@pytest.mark.asyncio
async def test__add__reverse(db):
    """Test adding via reverse M2M relation."""
    one = await testmodels.M2MOne.create(name="One")
    two = await testmodels.M2MTwo.create(name="Two")
    await two.one.add(one)
    assert await one.two == [two]
    assert await two.one == [one]


@pytest.mark.asyncio
async def test__add__many(db):
    """Test adding same object multiple times (should be idempotent)."""
    one = await testmodels.M2MOne.create(name="One")
    two = await testmodels.M2MTwo.create(name="Two")
    await one.two.add(two)
    await one.two.add(two)
    await two.one.add(one)
    assert await one.two == [two]
    assert await two.one == [one]


@pytest.mark.asyncio
async def test__add__two(db):
    """Test adding multiple related objects at once."""
    one = await testmodels.M2MOne.create(name="One")
    two1 = await testmodels.M2MTwo.create(name="Two")
    two2 = await testmodels.M2MTwo.create(name="Two")
    await one.two.add(two1, two2)
    assert await one.two == [two1, two2]
    assert await two1.one == [one]
    assert await two2.one == [one]


@pytest.mark.asyncio
async def test__remove(db):
    """Test removing one related object from M2M relation."""
    one = await testmodels.M2MOne.create(name="One")
    two1 = await testmodels.M2MTwo.create(name="Two")
    two2 = await testmodels.M2MTwo.create(name="Two")
    await one.two.add(two1, two2)
    await one.two.remove(two1)
    assert await one.two == [two2]
    assert await two1.one == []
    assert await two2.one == [one]


@pytest.mark.asyncio
async def test__remove__many(db):
    """Test removing multiple related objects at once."""
    one = await testmodels.M2MOne.create(name="One")
    two1 = await testmodels.M2MTwo.create(name="Two1")
    two2 = await testmodels.M2MTwo.create(name="Two2")
    two3 = await testmodels.M2MTwo.create(name="Two3")
    await one.two.add(two1, two2, two3)
    await one.two.remove(two1, two2)
    assert await one.two == [two3]
    assert await two1.one == []
    assert await two2.one == []
    assert await two3.one == [one]


@pytest.mark.asyncio
async def test__remove__blank(db):
    """Test that removing nothing raises OperationalError."""
    one = await testmodels.M2MOne.create(name="One")
    with pytest.raises(OperationalError, match=r"remove\(\) called on no instances"):
        await one.two.remove()


@pytest.mark.asyncio
async def test__clear(db):
    """Test clearing all related objects from M2M relation."""
    one = await testmodels.M2MOne.create(name="One")
    two1 = await testmodels.M2MTwo.create(name="Two")
    two2 = await testmodels.M2MTwo.create(name="Two")
    await one.two.add(two1, two2)
    await one.two.clear()
    assert await one.two == []
    assert await two1.one == []
    assert await two2.one == []


@pytest.mark.asyncio
async def test__uninstantiated_add(db):
    """Test that adding to unsaved model raises OperationalError."""
    one = testmodels.M2MOne(name="One")
    two = await testmodels.M2MTwo.create(name="Two")
    with pytest.raises(OperationalError, match=r"You should first call .save\(\) on <M2MOne>"):
        await one.two.add(two)


@pytest.mark.asyncio
async def test__add_uninstantiated(db):
    """Test that adding unsaved model raises OperationalError."""
    one = testmodels.M2MOne(name="One")
    two = await testmodels.M2MTwo.create(name="Two")
    with pytest.raises(OperationalError, match=r"You should first call .save\(\) on <M2MOne>"):
        await two.one.add(one)


@pytest.mark.asyncio
async def test__add__through_defaults(db):
    """Test setting the other fields of the through model."""
    club = await testmodels.Club.create(name="Chess")
    anna, ben, cara = [
        await testmodels.ClubMember.create(name=name) for name in ("Anna", "Ben", "Cara")
    ]
    await club.members.add(
        anna,
        ben,
        through_defaults={"role": "player", "settings": {"news": True}, "invited_by": cara},
    )

    assert set(await club.members) == {anna, ben}
    memberships = await testmodels.ClubMembership.all()
    assert {membership.member_id for membership in memberships} == {anna.pk, ben.pk}
    for membership in memberships:
        assert membership.club_id == club.pk
        assert membership.role == "player"
        assert membership.settings == {"news": True}
        assert membership.invited_by_id == cara.pk
        assert membership.joined_at is not None


@pytest.mark.asyncio
async def test__add__through_defaults__reverse(db):
    """Test through_defaults on the reverse side of the relation."""
    club = await testmodels.Club.create(name="Chess")
    anna = await testmodels.ClubMember.create(name="Anna")
    await anna.clubs.add(club, through_defaults={"role": "coach"})

    membership = await testmodels.ClubMembership.get(club=club, member=anna)
    assert membership.role == "coach"


@pytest.mark.asyncio
async def test__add__through_defaults__existing(db):
    """Test that relations that already exist are not changed."""
    club = await testmodels.Club.create(name="Chess")
    anna = await testmodels.ClubMember.create(name="Anna")
    ben = await testmodels.ClubMember.create(name="Ben")
    await club.members.add(anna, through_defaults={"role": "coach"})
    await club.members.add(anna, ben, ben, through_defaults={"role": "player"})

    roles = await testmodels.ClubMembership.all().values_list("member__name", "role")
    assert sorted(roles) == [("Anna", "coach"), ("Ben", "player")]


@pytest.mark.parametrize("key", ["unknown", "club", "club_id", "member", "member_id", "clubs"])
@pytest.mark.asyncio
async def test__add__through_defaults__invalid_key(db, key):
    """Test that unknown fields and the keys of the relation are rejected."""
    club = await testmodels.Club.create(name="Chess")
    anna = await testmodels.ClubMember.create(name="Anna")
    with pytest.raises(FieldError, match=f"Invalid through_defaults for .*: {key}$"):
        await club.members.add(anna, through_defaults={"role": "player", key: 1})
    assert await club.members == []


@pytest.mark.asyncio
async def test__add__through_defaults__no_model(db):
    """Test that through_defaults needs a model for the through table."""
    one = await testmodels.M2MOne.create(name="One")
    two = await testmodels.M2MTwo.create(name="Two")
    with pytest.raises(ConfigurationError, match="through_defaults needs a model"):
        await one.two.add(two, through_defaults={"role": "player"})


@pytest.mark.asyncio
async def test_create_unique_index(db):
    """Test deprecated create_unique_index parameter behavior."""
    message = "Parameter `create_unique_index` is deprecated! Use `unique` instead."
    with pytest.warns(DeprecationWarning, match=message):
        field = ManyToManyField("models.Foo", create_unique_index=False)
    assert field.unique is False
    with pytest.warns(DeprecationWarning, match=message):
        field = ManyToManyField("models.Foo", create_unique_index=False, unique=True)
    assert field.unique is False
    with pytest.warns(DeprecationWarning, match=message):
        field = ManyToManyField("models.Foo", create_unique_index=True)
    assert field.unique is True
    with pytest.warns(DeprecationWarning, match=message):
        field = ManyToManyField("models.Foo", create_unique_index=True, unique=False)
    assert field.unique is True
    field = ManyToManyField(
        "models.Group",
    )
    assert field.unique is True
    field = ManyToManyField(
        "models.Group",
        "user_group",
        "user_id",
        "group_id",
        "users",
        "CASCADE",
        True,
        False,
    )
    assert field.unique is False
