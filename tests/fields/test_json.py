from decimal import Decimal

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from typing_extensions import TypedDict, assert_type

from tests import testmodels
from tortoise import Model
from tortoise.contrib.test import requireCapability
from tortoise.contrib.test.condition import In
from tortoise.exceptions import (
    ConfigurationError,
    DoesNotExist,
    FieldError,
    IntegrityError,
)
from tortoise.fields import JSONField
from tortoise.indexes import Index


@pytest.mark.asyncio
async def test_empty(db):
    """Test that creating without required JSON field raises IntegrityError."""
    with pytest.raises(IntegrityError):
        await testmodels.JSONFields.create()


class MyPydanticModel(BaseModel):
    name: str
    idx: Index
    model_config = dict(arbitrary_types_allowed=True)


@pytest.mark.asyncio
async def test_generic_json_model(db):
    user_data = {"foo": 2, "bar": "example"}
    obj = await testmodels.JSONFields.create(data={}, data_pydantic=user_data)
    expected = testmodels.TestSchemaForJSONField(**user_data)
    assert obj.data_pydantic == expected
    assert (await testmodels.JSONFields.get(pk=obj.pk)).data_pydantic == expected


def test_generic_json_containers():
    item = testmodels.TestSchemaForJSONField(foo=1, bar="a")
    field = JSONField[dict[str, list[testmodels.TestSchemaForJSONField]] | None](null=True)
    value = {"items": [item]}

    encoded = field.to_db_value(value, testmodels.JSONFields)
    assert field.to_python_value(encoded) == value
    assert field.to_python_value({"items": [item.model_dump()]}) == value
    assert field.to_python_value(None) is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (JSONField[dict](validate=False), []),
        (JSONField[list](validate=False), {}),
        (JSONField[testmodels.TestSchemaForJSONField](validate=False), {"old": True}),
        (JSONField[dict[str, int]](validate=False), {"x": "2", "y": "many"}),
        (JSONField[list[testmodels.TestSchemaForJSONField]](validate=False), [{"foo": 1}]),
    ],
)
def test_json_validation_opt_out(field, value):
    encoded = field.to_db_value(value, None)
    assert field.to_python_value(encoded) == value
    assert field.to_python_value(value) == value


def test_json_opt_out_keeps_codecs_and_validators() -> None:
    validated: list[dict] = []
    field = JSONField[dict[str, int]](
        validate=False,
        validators=[validated.append],
        encoder=lambda obj: obj["count"],
        decoder=lambda raw: {"count": raw},
    )
    assert field.to_db_value({"count": "many"}, None) == "many"
    assert validated == [{"count": "many"}]
    assert field.to_python_value("many") == {"count": "many"}

    legacy = JSONField[dict](validate=False)
    with pytest.raises(FieldError):
        legacy.to_db_value('{"missing":', None)
    with pytest.raises(FieldError):
        legacy.to_python_value('{"missing":')


@pytest.mark.parametrize(
    ("field", "value", "invalid"),
    [
        (JSONField[dict](), {"a": [1, True]}, []),
        (JSONField[list](), [{"a": 1}, None], {}),
    ],
)
def test_plain_json_containers(field, value, invalid):
    assert field.to_python_value(field.to_db_value(value, None)) == value
    with pytest.raises(ValidationError):
        field.to_db_value(invalid, None)
    with pytest.raises(ValidationError):
        field.to_python_value(invalid)


def test_plain_json_nested_model() -> None:
    field = JSONField[dict]()
    item = testmodels.TestSchemaForJSONField(foo=1, bar="a")
    encoded = field.to_db_value({"items": [item]}, None)
    assert field.to_python_value(encoded) == {"items": [{"foo": 1, "bar": "a"}]}


def test_plain_json_validators() -> None:
    validated: list[dict] = []
    field = JSONField[dict](validators=[validated.append])
    field.to_db_value({"count": 3}, None)
    assert validated == [{"count": 3}]


def test_plain_json_subclass_validation() -> None:
    class NonEmptyJSONField(JSONField):
        def validate(self, value: object) -> None:
            super().validate(value)
            if not value:
                raise ValueError("Expected a non-empty object")

    field = NonEmptyJSONField(field_type=dict)
    with pytest.raises(ValueError, match="Expected a non-empty object"):
        field.to_db_value({}, None)


def test_plain_json_custom_codec() -> None:
    field = JSONField[dict](
        encoder=lambda obj: str(obj["count"]),
        decoder=lambda raw: {"count": int(raw)},
    )
    assert field.to_db_value({"count": 3}, None) == "3"
    assert field.to_python_value("3") == {"count": 3}


def test_json_field_type_declarations() -> None:
    class Document(Model):
        payload = JSONField[testmodels.TestSchemaForJSONField]()
        history = JSONField[list[int]](null=True)
        legacy = JSONField(field_type=testmodels.TestSchemaForJSONField, null=True)
        unchecked = JSONField[dict[str, int]](null=True, validate=False)

    doc = Document()
    assert_type(doc.payload, testmodels.TestSchemaForJSONField)
    assert_type(doc.history, list[int] | None)
    assert_type(doc.legacy, testmodels.TestSchemaForJSONField | None)
    assert_type(doc.unchecked, dict[str, int] | None)
    assert doc.history is None and doc.legacy is None

    field = JSONField[testmodels.TestSchemaForJSONField](
        field_type=testmodels.TestSchemaForJSONField
    )
    assert field.to_python_value('{"foo":1,"bar":"x"}') == testmodels.TestSchemaForJSONField(
        foo=1, bar="x"
    )
    with pytest.raises(ConfigurationError, match="conflicts with field_type"):
        JSONField[dict](field_type=testmodels.TestSchemaForJSONField)  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["create", "save", "update", "bulk_create", "bulk_update"])
async def test_invalid_json_write(db, method):
    model = testmodels.JSONFields
    invalid = {"foo": "not an integer", "bar": "x"}
    obj = model(data={})
    if method not in ("create", "bulk_create"):
        await obj.save()
    obj.data_pydantic = invalid
    with pytest.raises(ValidationError):
        if method == "create":
            await model.create(data={}, data_pydantic=invalid)
        elif method == "save":
            await obj.save()
        elif method == "update":
            await model.filter(pk=obj.pk).update(data_pydantic=invalid)
        elif method == "bulk_create":
            await model.bulk_create([obj])
        else:
            await model.bulk_update([obj], fields=["data_pydantic"])

    if method in ("create", "bulk_create"):
        assert await model.all().count() == 0
    else:
        assert (await model.get(pk=obj.pk)).data_pydantic == testmodels.json_pydantic_default


@pytest.mark.asyncio
async def test_json_write_normalizes_and_revalidates(db):
    obj = await testmodels.JSONFields.create(data={})
    obj.data_pydantic = {"foo": "2", "bar": "x"}
    await obj.save()
    assert obj.data_pydantic == testmodels.TestSchemaForJSONField(foo=2, bar="x")

    obj.data_pydantic.foo = "invalid"
    with pytest.raises(ValidationError):
        await obj.save()
    with pytest.raises(ValidationError):
        await testmodels.JSONFields.filter(pk=obj.pk).update(data_pydantic=b'{"foo":1}')
    assert (await testmodels.JSONFields.get(pk=obj.pk)).data_pydantic.foo == 2


def test_json_generic_validation() -> None:
    class Entry(TypedDict):
        count: int

    Entry.__pydantic_config__ = ConfigDict(extra="forbid")  # type: ignore[attr-defined]
    counts = JSONField[dict[str, int]]()
    assert counts.to_python_value('{"x": "2"}') == {"x": 2}
    with pytest.raises(ValidationError):
        counts.to_db_value({"x": "invalid"}, None)
    with pytest.raises(ValidationError):
        counts.to_python_value(b'{"x":"invalid"}')

    entries = JSONField[list[Entry] | dict[str, Entry]]()
    assert entries.to_python_value('[{"count": "3"}]') == [{"count": 3}]
    with pytest.raises(ValidationError):
        entries.to_db_value({"first": {}}, None)
    with pytest.raises(ValidationError):
        entries.to_db_value([{"count": 2, "extra": 1}], None)


@pytest.mark.parametrize("lookup", ["contains", "contained_by"])
def test_typed_json_containment_fragment(db_simple, lookup):
    model = testmodels.JSONFields
    field = model._meta.fields_map["data_pydantic"]
    encoder = model._meta.get_filter(f"data_pydantic__{lookup}")["value_encoder"]
    assert encoder({"foo": 1}, model, field) == '{"foo":1}'


@pytest.mark.asyncio
async def test_create(db):
    """Test JSON field creation and retrieval."""
    obj0 = await testmodels.JSONFields.create(data={"some": ["text", 3]})
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data == {"some": ["text", 3]}
    assert obj.data_null is None
    await obj.save()
    obj2 = await testmodels.JSONFields.get(id=obj.id)
    assert obj == obj2
    obj3 = await testmodels.JSONFields.create(data="{}", data_decimal=Decimal(0))
    obj3 = await testmodels.JSONFields.get(id=obj3.id)
    assert str(obj3.data_decimal) == "0"
    pyd_model = MyPydanticModel(name="", idx=Index(fields=["data"]))
    obj4 = await testmodels.JSONFields.create(data="{}", data_index=pyd_model)
    obj4 = await testmodels.JSONFields.get(id=obj4.id)
    assert obj4.data_index == {
        "idx": {"expressions": [], "extra": "", "fields": ["data"], "name": None, "type": ""},
        "name": "",
    }


@pytest.mark.asyncio
async def test_error(db):
    """Test that invalid JSON raises FieldError."""
    with pytest.raises(FieldError):
        await testmodels.JSONFields.create(data='{"some": ')

    obj = await testmodels.JSONFields.create(data='{"some": ["text", 3]}')
    with pytest.raises(FieldError):
        await testmodels.JSONFields.filter(pk=obj.pk).update(data='{"some": ')

    with pytest.raises(FieldError):
        obj.data = "error json"
        await obj.save()

    with pytest.raises(TypeError):
        await testmodels.JSONFields.create(data=Decimal(0))

    with pytest.raises(TypeError):
        await testmodels.JSONFields.create(data_decimal=Index(fields=["data"]))


@pytest.mark.asyncio
async def test_update(db):
    """Update both untyped and typed JSON without a model instance."""
    obj0 = await testmodels.JSONFields.create(data={"some": ["text", 3]})
    await testmodels.JSONFields.filter(id=obj0.id).update(
        data={"other": ["text", 5]}, data_pydantic={"foo": "2", "bar": "updated"}
    )
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data == {"other": ["text", 5]}
    assert obj.data_pydantic == testmodels.TestSchemaForJSONField(foo=2, bar="updated")
    assert obj.data_null is None


@pytest.mark.asyncio
async def test_dict_str(db):
    """Test JSON field with dict from string."""
    obj0 = await testmodels.JSONFields.create(data={"some": ["text", 3]})

    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data == {"some": ["text", 3]}

    await testmodels.JSONFields.filter(id=obj0.id).update(data='{"other": ["text", 5]}')
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data == {"other": ["text", 5]}


@pytest.mark.asyncio
async def test_list_str(db):
    """Test JSON field with list from string."""
    obj = await testmodels.JSONFields.create(data='["text", 3]')
    obj0 = await testmodels.JSONFields.get(id=obj.id)
    assert obj0.data == ["text", 3]

    await testmodels.JSONFields.filter(id=obj.id).update(data='["text", 5]')
    obj0 = await testmodels.JSONFields.get(id=obj.id)
    assert obj0.data == ["text", 5]


@pytest.mark.asyncio
async def test_list(db):
    """Test JSON field with list data."""
    obj0 = await testmodels.JSONFields.create(data=["text", 3])
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data == ["text", 3]
    assert obj.data_null is None
    await obj.save()
    obj2 = await testmodels.JSONFields.get(id=obj.id)
    assert obj == obj2


@requireCapability(dialect=In("mysql", "postgres"))
@pytest.mark.asyncio
async def test_list_contains(db):
    """Test JSON contains filter on list."""
    await testmodels.JSONFields.create(data=["text", 3, {"msg": "msg2"}])
    obj = await testmodels.JSONFields.filter(data__contains=[{"msg": "msg2"}]).first()
    assert obj is not None
    assert obj.data == ["text", 3, {"msg": "msg2"}]
    await obj.save()
    obj2 = await testmodels.JSONFields.get(id=obj.id)
    assert obj == obj2


@requireCapability(dialect=In("mysql", "postgres"))
@pytest.mark.asyncio
async def test_list_contained_by(db):
    """Test JSON contained_by filter on list."""
    obj0 = await testmodels.JSONFields.create(data=["text"])
    obj1 = await testmodels.JSONFields.create(data=["tortoise", "msg"])
    obj2 = await testmodels.JSONFields.create(data=["tortoise"])
    obj3 = await testmodels.JSONFields.create(data=["new_message", "some_message"])
    objs = set(await testmodels.JSONFields.filter(data__contained_by=["text", "tortoise", "msg"]))
    created_objs = {obj0, obj1, obj2}
    assert created_objs == objs
    assert obj3 not in objs


@requireCapability(dialect=In("mysql", "postgres"))
@pytest.mark.asyncio
async def test_filter(db):
    """Test JSON filter with nested data."""
    obj0 = await testmodels.JSONFields.create(
        data={
            "breed": "labrador",
            "owner": {
                "name": "Bob",
                "last": None,
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )
    obj1 = await testmodels.JSONFields.create(
        data={
            "breed": "husky",
            "owner": {
                "name": "Goldast",
                "last": None,
                "other_pets": [
                    {
                        "name": None,
                    }
                ],
            },
        }
    )
    obj = await testmodels.JSONFields.get(data__filter={"breed": "labrador"})
    obj2 = await testmodels.JSONFields.get(data__filter={"owner__name": "Goldast"})
    obj3 = await testmodels.JSONFields.get(data__filter={"owner__other_pets__0__name": "Fishy"})

    assert obj0 == obj
    assert obj1 == obj2
    assert obj0 == obj3

    with pytest.raises(DoesNotExist):
        await testmodels.JSONFields.get(data__filter={"breed": "NotFound"})
    with pytest.raises(DoesNotExist):
        await testmodels.JSONFields.get(data__filter={"owner__other_pets__0__name": "NotFound"})


@requireCapability(dialect=In("mysql", "postgres"))
@pytest.mark.asyncio
async def test_filter_not_condition(db):
    """Test JSON filter with not condition."""
    obj0 = await testmodels.JSONFields.create(
        data={
            "breed": "labrador",
            "owner": {
                "name": "Bob",
                "last": None,
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )
    obj1 = await testmodels.JSONFields.create(
        data={
            "breed": "husky",
            "owner": {
                "name": "Goldast",
                "last": None,
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )

    obj2 = await testmodels.JSONFields.get(data__filter={"breed__not": "husky"})
    obj3 = await testmodels.JSONFields.get(data__filter={"breed__not": "labrador"})
    assert obj0 == obj2
    assert obj1 == obj3


@requireCapability(dialect=In("mysql", "postgres"))
@pytest.mark.asyncio
async def test_filter_is_null_condition(db):
    """Test JSON filter with isnull condition."""
    obj0 = await testmodels.JSONFields.create(
        data={
            "breed": "labrador",
            "owner": {
                "name": "Boby",
                "last": "Cloud",
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )

    obj1 = await testmodels.JSONFields.create(
        data={
            "breed": "labrador",
            "owner": {
                "name": None,
                "last": "Cloud",
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )

    obj2 = await testmodels.JSONFields.get(data__filter={"owner__name__isnull": False})
    obj3 = await testmodels.JSONFields.get(data__filter={"owner__name__isnull": True})
    assert obj0 == obj2
    assert obj1 == obj3


@requireCapability(dialect=In("mysql", "postgres"))
@pytest.mark.asyncio
async def test_filter_not_is_null_condition(db):
    """Test JSON filter with not_isnull condition."""
    obj0 = await testmodels.JSONFields.create(
        data={
            "breed": "labrador",
            "owner": {
                "name": "Boby",
                "last": "Cloud",
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )

    obj1 = await testmodels.JSONFields.create(
        data={
            "breed": "labrador",
            "owner": {
                "name": None,
                "last": "Cloud",
                "other_pets": [
                    {
                        "name": "Fishy",
                    }
                ],
            },
        }
    )

    obj2 = await testmodels.JSONFields.get(data__filter={"owner__name__not_isnull": True})
    obj3 = await testmodels.JSONFields.get(data__filter={"owner__name__not_isnull": False})
    assert obj0 == obj2
    assert obj1 == obj3


@pytest.mark.asyncio
async def test_values(db):
    """Test JSON field in values()."""
    obj0 = await testmodels.JSONFields.create(data={"some": ["text", 3]})
    values = await testmodels.JSONFields.filter(id=obj0.id).values("data")
    assert values[0]["data"] == {"some": ["text", 3]}


@pytest.mark.asyncio
async def test_values_list(db):
    """Test JSON field in values_list()."""
    obj0 = await testmodels.JSONFields.create(data={"some": ["text", 3]})
    values = await testmodels.JSONFields.filter(id=obj0.id).values_list("data", flat=True)
    assert values[0] == {"some": ["text", 3]}


def test_unique_fail():
    """Test that JSONField cannot be unique."""
    with pytest.raises(ConfigurationError, match="can't be indexed"):
        JSONField(unique=True)


def test_index_fail():
    """Test that JSONField cannot be indexed."""
    with (
        pytest.raises(ConfigurationError, match="can't be indexed"),
        pytest.warns(
            DeprecationWarning, match="`index` is deprecated, please use `db_index` instead"
        ),
    ):
        JSONField(index=True)
    with pytest.raises(ConfigurationError, match="can't be indexed"):
        JSONField(db_index=True)


@pytest.mark.asyncio
async def test_validate_str(db):
    """Test JSON field with validate from string."""
    obj0 = await testmodels.JSONFields.create(data=[], data_validate='["text", 5]')
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data_validate == ["text", 5]


@pytest.mark.asyncio
async def test_validate_dict(db):
    """Test JSON field with validate from dict."""
    obj0 = await testmodels.JSONFields.create(data=[], data_validate={"some": ["text", 3]})
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data_validate == {"some": ["text", 3]}


@pytest.mark.asyncio
async def test_validate_list(db):
    """Test JSON field with validate from list."""
    obj0 = await testmodels.JSONFields.create(data=[], data_validate=["text", 3])
    obj = await testmodels.JSONFields.get(id=obj0.id)
    assert obj.data_validate == ["text", 3]
