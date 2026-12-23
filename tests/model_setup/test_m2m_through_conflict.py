import pytest

from tortoise.context import TortoiseContext
from tortoise.exceptions import ConfigurationError


@pytest.mark.asyncio
@pytest.mark.parametrize("module", ["models_dup4", "models_dup5"])
async def test_default_through_table_conflict(module):
    """Two M2M fields can't silently share a defaulted through table (#753, #1323)."""
    async with TortoiseContext() as ctx:
        with pytest.raises(
            ConfigurationError,
            match='"assignees" and "reviewers" of model MergeRequest .* "mergerequest_user"',
        ):
            await ctx.init(
                db_url="sqlite://:memory:",
                modules={"models": [f"tests.model_setup.{module}"]},
            )


@pytest.mark.asyncio
async def test_explicit_through_tables():
    """Naming the through table keeps relations apart, or shares it on purpose."""
    async with TortoiseContext() as ctx:
        await ctx.init(
            db_url="sqlite://:memory:",
            modules={"models": ["tests.model_setup.models_m2m_through"]},
        )
        await ctx.generate_schemas()
        from tests.model_setup.models_m2m_through import MergeRequest, User

        assignee = await User.create(name="assignee")
        reviewer = await User.create(name="reviewer")
        merge_request = await MergeRequest.create(title="title")
        await merge_request.assignees.add(assignee)
        await merge_request.reviewers.add(reviewer)
        await merge_request.approvers.add(reviewer)
        await assignee.friends.add(reviewer)

        assert await merge_request.assignees.all() == [assignee]
        assert await merge_request.reviewers.all() == [reviewer]
        assert await merge_request.mergers.all() == [reviewer]
        assert await reviewer.friend_of.all() == [assignee]
