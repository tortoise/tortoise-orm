import pytest

from tortoise.context import TortoiseContext


@pytest.mark.asyncio
async def test_inherited_fields_are_not_shared_between_subclasses():
    """Fields from mixins and abstract models are copied per concrete model (#1248)."""
    async with TortoiseContext() as ctx:
        await ctx.init(
            db_url="sqlite://:memory:",
            modules={"models": ["tests.model_setup.model_shared_fields"]},
        )
        from tests.model_setup.model_shared_fields import (
            AbstractOne,
            AbstractTwo,
            MixinOne,
            MixinTwo,
        )

        for first, second, name, key, column in (
            (MixinOne, MixinTwo, "id_owner", "id_owner_id", "id_owner"),
            (AbstractOne, AbstractTwo, "own", "own_id", "own_col"),
        ):
            assert first._meta.fields_map[name] is not second._meta.fields_map[name]
            assert first._meta.fields_map[key] is not second._meta.fields_map[key]
            assert first._meta.fields_db_projection[key] == column
            assert second._meta.fields_db_projection[key] == column

        assert MixinOne._meta.fields_map["name"] is not MixinTwo._meta.fields_map["name"]
