import pytest

from tests.testmodels import CharFields
from tortoise.expressions import F


@pytest.mark.asyncio
async def test_string_lookups_with_f_expression(db):
    await CharFields.create(char="hello world", char_null="lo wo")
    await CharFields.create(char="say hello", char_null="hello")
    await CharFields.create(char="goodbye", char_null="bye")
    await CharFields.create(char="nothing", char_null=None)
    await CharFields.create(char="bye bye", char_null="bye")

    res = await CharFields.filter(char__contains=F("char_null")).order_by("id")
    assert [o.char for o in res] == ["hello world", "say hello", "goodbye", "bye bye"]

    res = await CharFields.filter(char__icontains=F("char_null")).order_by("id")
    assert [o.char for o in res] == ["hello world", "say hello", "goodbye", "bye bye"]

    res = await CharFields.filter(char__startswith=F("char_null")).order_by("id")
    assert [o.char for o in res] == ["bye bye"]

    res = await CharFields.filter(char__istartswith=F("char_null")).order_by("id")
    assert [o.char for o in res] == ["bye bye"]

    res = await CharFields.filter(char_null__startswith=F("char")).order_by("id")
    assert [o.char for o in res] == []

    res = await CharFields.filter(char__endswith=F("char_null")).order_by("id")
    assert [o.char for o in res] == ["say hello", "goodbye", "bye bye"]

    res = await CharFields.filter(char__iendswith=F("char_null")).order_by("id")
    assert [o.char for o in res] == ["say hello", "goodbye", "bye bye"]


@pytest.mark.asyncio
async def test_string_lookups_with_literal_still_escape_wildcards(db):
    await CharFields.create(char="50%")
    await CharFields.create(char="50x")
    await CharFields.create(char="a_b")
    await CharFields.create(char="axb")

    assert [o.char for o in await CharFields.filter(char__contains="0%")] == ["50%"]
    assert [o.char for o in await CharFields.filter(char__contains="_")] == ["a_b"]
    assert [o.char for o in await CharFields.filter(char__startswith="5")] == ["50%", "50x"]
