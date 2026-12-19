"""
``fetch_related()`` accepts ``Prefetch`` objects, so related objects hidden by a
default manager can be loaded through another manager or queryset (#2234).
"""

from __future__ import annotations

import pytest
import pytest_asyncio

from tortoise import fields
from tortoise.context import tortoise_test_context
from tortoise.exceptions import OperationalError
from tortoise.manager import Manager
from tortoise.models import Model
from tortoise.query_utils import Prefetch


class GroupOneManager(Manager):
    def get_queryset(self):
        return super().get_queryset().filter(group="one")


class GroupedUser(Model):
    id = fields.IntField(primary_key=True)
    group = fields.CharField(max_length=16)

    all_objects = Manager()

    controls: fields.ReverseRelation[Control]

    class Meta:
        manager = GroupOneManager()


class Control(Model):
    id = fields.IntField(primary_key=True)
    user: fields.ForeignKeyRelation[GroupedUser] = fields.ForeignKeyField(
        "models.GroupedUser", related_name="controls"
    )
    name = fields.CharField(max_length=16, default="")


@pytest_asyncio.fixture
async def fetch_db():
    async with tortoise_test_context(modules=[__name__]) as ctx:
        yield ctx


@pytest.mark.asyncio
async def test_fetch_related_uses_default_manager(fetch_db) -> None:
    user = await GroupedUser.create(group="two")
    await Control.create(user=user)

    control = await Control.first()
    assert control is not None
    await control.fetch_related("user")
    assert control.user is None


@pytest.mark.asyncio
async def test_fetch_related_prefetch_with_other_manager(fetch_db) -> None:
    user = await GroupedUser.create(group="two")
    await Control.create(user=user)

    control = await Control.first()
    assert control is not None
    await control.fetch_related(Prefetch("user", queryset=GroupedUser.all_objects.all()))
    assert control.user is not None
    assert control.user.pk == user.pk


@pytest.mark.asyncio
async def test_fetch_related_prefetch_to_attr(fetch_db) -> None:
    user = await GroupedUser.create(group="two")
    await Control.create(user=user)

    control = await Control.first()
    assert control is not None
    await control.fetch_related(
        Prefetch("user", queryset=GroupedUser.all_objects.all(), to_attr="any_user")
    )
    assert getattr(control, "any_user").pk == user.pk


@pytest.mark.asyncio
async def test_fetch_related_prefetch_reverse_filtered(fetch_db) -> None:
    user = await GroupedUser.create(group="one")
    await Control.create(user=user, name="a")
    await Control.create(user=user, name="b")

    await user.fetch_related(Prefetch("controls", queryset=Control.filter(name="a")))
    assert [c.name for c in user.controls] == ["a"]


@pytest.mark.asyncio
async def test_fetch_related_mixes_strings_and_prefetch(fetch_db) -> None:
    user = await GroupedUser.create(group="two")
    control = await Control.create(user=user, name="a")

    await user.fetch_related(
        "controls",
        Prefetch("controls__user", queryset=GroupedUser.all_objects.all()),
    )
    assert [c.pk for c in user.controls] == [control.pk]
    assert user.controls[0].user.pk == user.pk


@pytest.mark.asyncio
async def test_fetch_for_list_prefetch(fetch_db) -> None:
    user = await GroupedUser.create(group="two")
    await Control.create(user=user)
    await Control.create(user=user)

    controls = await Control.all()
    await Control.fetch_for_list(controls, Prefetch("user", queryset=GroupedUser.all_objects.all()))
    assert [c.user.pk for c in controls] == [user.pk, user.pk]


@pytest.mark.asyncio
async def test_fetch_related_prefetch_unknown_relation(fetch_db) -> None:
    control = await Control.create(user=await GroupedUser.create(group="one"))
    with pytest.raises(OperationalError):
        await control.fetch_related(Prefetch("nope", queryset=GroupedUser.all_objects.all()))


@pytest.mark.asyncio
async def test_prefetch_related_with_other_manager(fetch_db) -> None:
    user = await GroupedUser.create(group="two")
    await Control.create(user=user)

    control = await Control.all().prefetch_related("user").first()
    assert control is not None
    assert control.user is None

    control = (
        await Control.all()
        .prefetch_related(Prefetch("user", queryset=GroupedUser.all_objects.all()))
        .first()
    )
    assert control is not None
    assert control.user.pk == user.pk
