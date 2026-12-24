from __future__ import annotations

from typing import cast

import pytest

from tortoise import Model, fields
from tortoise.fields.relational import RelationalField
from tortoise.migrations.operations import CreateModel, RenameModel
from tortoise.migrations.schema_generator.state import State
from tortoise.migrations.schema_generator.state_apps import StateApps


def test_rename_model_unregisters_old_state() -> None:
    state = State(models={}, apps=StateApps())
    create = CreateModel(
        name="Author",
        fields=[("id", fields.IntField(pk=True))],
        options={"app": "blog", "table": "author", "pk_attr": "id"},
        bases=["Model"],
    )
    create.state_forward("blog", state)
    assert ("blog", "Author") in state.models
    assert "Author" in state.apps.apps.get("blog", {})

    rename = RenameModel(old_name="Author", new_name="Writer")
    rename.state_forward("blog", state)

    assert ("blog", "Author") not in state.models
    assert "Author" not in state.apps.apps.get("blog", {})
    assert ("blog", "Writer") in state.models
    assert "Writer" in state.apps.apps.get("blog", {})


def _related_model(model: type[Model], field_name: str) -> type[Model]:
    return cast(RelationalField, model._meta.fields_map[field_name]).related_model


@pytest.mark.parametrize(
    "relation_field",
    [fields.ForeignKeyField, fields.OneToOneField, fields.ManyToManyField],
)
def test_rename_model_with_relation_reloads_related_model(relation_field) -> None:
    state = State(models={}, apps=StateApps())
    CreateModel(
        name="Author",
        fields=[("id", fields.IntField(primary_key=True))],
    ).state_forward("blog", state)
    CreateModel(
        name="Book",
        fields=[
            ("id", fields.IntField(primary_key=True)),
            ("author", relation_field("blog.Author", related_name="books")),
        ],
    ).state_forward("blog", state)

    RenameModel(old_name="Book", new_name="Novel").state_forward("blog", state)

    novel = state.apps.get_model("blog.Novel")
    author = state.apps.get_model("blog.Author")
    assert _related_model(author, "books") is novel

    RenameModel(old_name="Author", new_name="Writer").state_forward("blog", state)

    novel = state.apps.get_model("blog.Novel")
    writer = state.apps.get_model("blog.Writer")
    assert _related_model(novel, "author") is writer
    assert _related_model(writer, "books") is novel
