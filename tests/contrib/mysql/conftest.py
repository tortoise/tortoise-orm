"""Fixtures for MySQL contrib tests that need the MySQL test models."""

import os

import pytest
import pytest_asyncio

from tortoise.context import tortoise_test_context


@pytest_asyncio.fixture(scope="function")
async def db_mysql_models():
    db_url = os.getenv("TORTOISE_TEST_DB", "sqlite://:memory:")
    if "mysql" not in db_url:
        pytest.skip("MySQL contrib models require MySQL")
    async with tortoise_test_context(
        modules=["tests.testmodels_mysql"],
        db_url=db_url,
        app_label="models",
        connection_label="models",
    ) as ctx:
        yield ctx
