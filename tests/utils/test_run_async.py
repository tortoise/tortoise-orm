"""Tests for run_async function.

These tests verify that run_async properly cleans up Tortoise state after execution.
Since run_async is designed to run a coroutine and clean up all Tortoise state afterwards,
we need to verify this cleanup behavior works correctly.

Note: These tests require no active TortoiseContext when they start. If run after tests
that use the session-scoped `db` fixture, they will be skipped.
"""

import os

import pytest

from tortoise import Tortoise, run_async
from tortoise.context import get_current_context


@pytest.mark.skipif(os.name == "nt", reason="stuck with Windows")
class TestRunAsync:
    """Verify run_async cleans up Tortoise state after execution."""

    @pytest.fixture
    def holder(self):
        return {"value": 1}

    @pytest.fixture(autouse=True)
    def _requires_no_context(self):
        """Skip the whole class if there's already an active TortoiseContext."""
        pytest.importorskip("anyio")
        if get_current_context() is not None:
            pytest.skip("Test requires no active TortoiseContext - run in isolation")

    @staticmethod
    async def _init_and_check(holder):
        """Initialize Tortoise and verify context is set up."""
        await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["tests.testmodels"]})
        holder["value"] = 2
        ctx = get_current_context()
        assert ctx is not None
        assert ctx.connections._get_storage() != {}

    @staticmethod
    async def _init_and_raise(holder):
        """Initialize Tortoise and raise an exception."""
        await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["tests.testmodels"]})
        holder["value"] = 3
        ctx = get_current_context()
        assert ctx is not None
        assert ctx.connections._get_storage() != {}
        raise Exception("Some exception")

    def test_success(self, holder):
        """Context is cleaned up after successful execution."""
        assert get_current_context() is None
        assert holder["value"] == 1

        run_async(self._init_and_check(holder))

        assert get_current_context() is None
        assert holder["value"] == 2

    def test_exception(self, holder):
        """Context is cleaned up even when an exception escapes."""
        assert get_current_context() is None
        assert holder["value"] == 1

        with pytest.raises(Exception, match="Some exception"):
            run_async(self._init_and_raise(holder))

        assert get_current_context() is None
        assert holder["value"] == 3
