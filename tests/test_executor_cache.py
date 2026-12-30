from __future__ import annotations

import gc
import weakref
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pypika_tortoise import PostgreSQLQuery, SQLLiteQuery

from tests.testmodels import Tournament
from tortoise.backends.base_postgres.executor import BasePostgresExecutor
from tortoise.backends.sqlite.executor import SqliteExecutor
from tortoise.fields.data import CharField, IntField
from tortoise.migrations.operations import CreateModel
from tortoise.migrations.schema_generator.state import State, StateApps


@pytest.mark.asyncio
async def test_backends_with_same_connection_name_do_not_share_sql(db_simple):
    sqlite = cast(Any, SimpleNamespace(connection_name="shared", query_class=SQLLiteQuery))
    postgres = cast(Any, SimpleNamespace(connection_name="shared", query_class=PostgreSQLQuery))

    sqlite_executor = SqliteExecutor(Tournament, sqlite)
    postgres_executor = BasePostgresExecutor(Tournament, postgres)

    assert "VALUES (?" in sqlite_executor.insert_query
    assert "VALUES ($1" in postgres_executor.insert_query
    assert sqlite_executor.delete_query == 'DELETE FROM "tournament" WHERE "id"=?'
    assert postgres_executor.delete_query == 'DELETE FROM "tournament" WHERE "id"=$1'


@pytest.mark.asyncio
async def test_cache_does_not_keep_historical_models_alive(db_simple):
    apps = StateApps({"models": "models"}, connections=db_simple.connections)
    state = State(models={}, apps=apps)
    CreateModel(
        name="Historical",
        fields=[("id", IntField(primary_key=True)), ("name", CharField(max_length=10))],
    ).state_forward("models", state)

    model = state.apps.get_model("models.Historical")
    model._meta.db.executor_class(model, model._meta.db)
    model_ref = weakref.ref(model)
    del apps, state, model
    gc.collect()

    assert model_ref() is None
