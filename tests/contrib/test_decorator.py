import os
import sys
from unittest.mock import AsyncMock, patch

import anyio
import pytest

from tortoise.contrib.test import init_memory_sqlite, requireCapability


@pytest.mark.asyncio
@requireCapability(dialect="sqlite")
async def test_basic_example_script(db) -> None:
    """Test that the basic example script runs successfully."""
    # Set PYTHONPATH to use local source instead of installed package
    env = os.environ.copy()
    env["PYTHONPATH"] = os.getcwd()
    r = await anyio.run_process(  # nosec
        [sys.executable, "examples/basic.py"], env=env
    )
    assert r.returncode == 0, f"Script failed (rc={r.returncode}): {r.stderr.decode()}"
    output = r.stdout.decode()
    s = "[{'id': 1, 'name': 'Updated name'}, {'id': 2, 'name': 'Test 2'}]"
    assert s in output


@pytest.mark.asyncio
@requireCapability(dialect="sqlite")
@patch("tortoise.Tortoise.init")
@patch("tortoise.Tortoise.generate_schemas")
async def test_init_memory_sqlite_decorator(
    mocked_generate: AsyncMock,
    mocked_init: AsyncMock,
    db,
) -> None:
    """Test init_memory_sqlite as decorator without parentheses."""

    @init_memory_sqlite
    async def run():
        return "result"

    result = await run()
    assert result == "result"
    mocked_init.assert_awaited_once_with(
        db_url="sqlite://:memory:", modules={"models": ["__main__"]}
    )
    mocked_generate.assert_awaited_once()


@pytest.mark.asyncio
@requireCapability(dialect="sqlite")
@patch("tortoise.Tortoise.init")
@patch("tortoise.Tortoise.generate_schemas")
async def test_init_memory_sqlite_decorator_with_models_list(
    mocked_generate: AsyncMock,
    mocked_init: AsyncMock,
    db,
) -> None:
    """Test init_memory_sqlite as decorator with models list."""

    @init_memory_sqlite(["app.models"])
    async def run():
        return "result"

    result = await run()
    assert result == "result"
    mocked_init.assert_awaited_once_with(
        db_url="sqlite://:memory:", modules={"models": ["app.models"]}
    )
    mocked_generate.assert_awaited_once()


@pytest.mark.asyncio
@requireCapability(dialect="sqlite")
@patch("tortoise.Tortoise.init")
@patch("tortoise.Tortoise.generate_schemas")
async def test_init_memory_sqlite_decorator_with_models_string(
    mocked_generate: AsyncMock,
    mocked_init: AsyncMock,
    db,
) -> None:
    """Test init_memory_sqlite as decorator with models string."""

    @init_memory_sqlite("app.models")
    async def run():
        return "result"

    result = await run()
    assert result == "result"
    mocked_init.assert_awaited_once_with(
        db_url="sqlite://:memory:", modules={"models": ["app.models"]}
    )
    mocked_generate.assert_awaited_once()
