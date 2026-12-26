import pytest

from tests.testmodels import Event, JSONFields, SourceFields, Tournament
from tortoise.contrib.test import requireCapability
from tortoise.expressions import Case, Connector, F, ResolveContext, When
from tortoise.functions import Coalesce, Sum


def test_arithmetic():
    """Test F expression arithmetic operations."""
    f = F("name")

    negated = -f
    assert negated.connector == Connector.mul
    assert negated.right.value == -1

    added = f + 1
    assert added.connector == Connector.add
    assert added.right.value == 1

    radded = 1 + f
    assert radded.connector == Connector.add
    assert radded.left.value == 1
    assert radded.right == f

    subbed = f - 1
    assert subbed.connector == Connector.sub
    assert subbed.right.value == 1

    rsubbed = 1 - f
    assert rsubbed.connector == Connector.sub
    assert rsubbed.left.value == 1

    mulled = f * 2
    assert mulled.connector == Connector.mul
    assert mulled.right.value == 2

    rmulled = 2 * f
    assert rmulled.connector == Connector.mul
    assert rmulled.left.value == 2

    divved = f / 2
    assert divved.connector == Connector.div
    assert divved.right.value == 2

    rdivved = 2 / f
    assert rdivved.connector == Connector.div
    assert rdivved.left.value == 2

    powed = f**2
    assert powed.connector == Connector.pow
    assert powed.right.value == 2

    rpowed = 2**f
    assert rpowed.connector == Connector.pow
    assert rpowed.left.value == 2

    modded = f % 2
    assert modded.connector == Connector.mod
    assert modded.right.value == 2

    rmodded = 2 % f
    assert rmodded.connector == Connector.mod
    assert rmodded.left.value == 2


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_values_with_json_field_attribute(db):
    """Test F expression with JSON field attribute."""
    await JSONFields.create(data='{"attribute": 1}')
    res = await JSONFields.annotate(attribute=F("data__attribute")).first()
    assert int(res.attribute) == 1


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_values_with_json_field_attribute_of_attribute(db):
    """Test F expression with nested JSON field attribute."""
    await JSONFields.create(data='{"attribute": {"subattribute": "value"}}')
    res = await JSONFields.annotate(subattribute=F("data__attribute__subattribute")).first()
    assert res.subattribute == "value"


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_values_with_json_field_str_array_element(db):
    """Test F expression with JSON field string array element."""
    await JSONFields.create(data='["a", "b", "c"]')
    res = await JSONFields.annotate(array_element=F("data__0")).first()
    assert res.array_element == "a"
    res = await JSONFields.annotate(array_element=F("data__1")).first()
    assert res.array_element == "b"
    res = await JSONFields.annotate(array_element=F("data__2")).first()
    assert res.array_element == "c"
    res = await JSONFields.annotate(array_element=F("data__3")).first()
    assert res.array_element is None


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_values_with_json_field_array_attribute(db):
    """Test F expression with JSON field array attribute."""
    await JSONFields.create(data='{"array": ["a", "b", "c"]}')
    res = await JSONFields.annotate(array_attribute=F("data__array__0")).first()
    assert res.array_attribute == "a"
    res = await JSONFields.annotate(array_attribute=F("data__array__1")).first()
    assert res.array_attribute == "b"
    res = await JSONFields.annotate(array_attribute=F("data__array__2")).first()
    assert res.array_attribute == "c"


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_values_with_json_field_int_array_element(db):
    """
    Test F expression with JSON field integer array element.

    Among the supported dialects, only SQLite will return the correct type.
    """
    await JSONFields.create(data="[1, 2, 3]")
    res = await JSONFields.annotate(array_element=F("data__0")).first()
    assert int(res.array_element) == 1
    res = await JSONFields.annotate(array_element=F("data__1")).first()
    assert int(res.array_element) == 2
    res = await JSONFields.annotate(array_element=F("data__2")).first()
    assert int(res.array_element) == 3
    res = await JSONFields.annotate(array_element=F("data__3")).first()
    assert res.array_element is None


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_filter_with_json_field_attribute(db):
    """Test F expression filter with JSON field attribute."""
    exp = await JSONFields.create(data='{"attribute": "a"}')
    res = await JSONFields.annotate(attribute=F("data__attribute")).filter(attribute="a").first()
    assert res.id == exp.id
    res = await JSONFields.annotate(attribute=F("data__attribute")).filter(attribute="b").first()
    assert res is None


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_filter_with_json_field_attribute_of_attribute(db):
    """Test F expression filter with nested JSON field attribute."""
    exp = await JSONFields.create(data='{"attribute": {"subattribute": "value"}}')
    res = (
        await JSONFields.annotate(subattribute=F("data__attribute__subattribute"))
        .filter(subattribute="value")
        .first()
    )
    assert res.id == exp.id


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_filter_with_json_field_str_array_element(db):
    """Test F expression filter with JSON field string array element."""
    exp = await JSONFields.create(data='["a", "b", "c"]')
    res = await JSONFields.annotate(array_element=F("data__0")).filter(array_element="a").first()
    assert res.id == exp.id
    res = await JSONFields.annotate(array_element=F("data__1")).filter(array_element="b").first()
    assert res.id == exp.id


@pytest.mark.asyncio
async def test_annotation_with_column_shared_with_joined_table(db):
    """F() refers to the queryset's model when a joined table has a column of the same name."""
    tournament = await Tournament.create(name="cup")
    await Event.create(name="final", tournament=tournament)
    events = Event.annotate(label=F("name"))

    assert await events.filter(tournament__name="cup").values_list("label", flat=True) == ["final"]
    assert await events.order_by("tournament__name").values_list("label", flat=True) == ["final"]
    assert await events.values("label", "tournament__name") == [
        {"label": "final", "tournament__name": "cup"}
    ]
    event = await events.select_related("tournament").get()
    assert (event.label, event.tournament.name) == ("final", "cup")


@pytest.mark.asyncio
async def test_filter_value_with_column_shared_with_joined_table(db):
    """An F() filter value is a column of the queryset's model, also for a related-field lookup."""
    tournament = await Tournament.create(name="cup")
    same_name = await Event.create(name="cup", tournament=tournament)
    other_name = await Event.create(name="final", tournament=tournament)

    assert await Event.filter(tournament__name=F("name")) == [same_name]
    assert await Event.exclude(tournament__name=F("name")) == [other_name]
    assert await Event.filter(tournament__name=F("name")).count() == 1

    assert await Event.filter(tournament__name=F("name")).update(name="renamed") == 1
    assert await Event.all().order_by("name").values_list("name", flat=True) == ["final", "renamed"]


@pytest.mark.asyncio
async def test_expressions_with_column_shared_with_joined_table(db):
    """Expressions that contain F() work together with a join."""
    first = await Tournament.create(name="cup")
    second = await Tournament.create(name="league", desc="long")
    await Event.create(name="final", tournament=first)
    await Event.create(name="semi", tournament=first)
    joined = Tournament.filter(events__name="final")

    assert await joined.annotate(next_id=F("id") + 1).values_list("next_id", flat=True) == [
        first.id + 1
    ]
    assert await joined.annotate(label=Coalesce("desc", F("name"))).values_list(
        "label", flat=True
    ) == ["cup"]

    label = Case(When(events__name="final", then=F("name")), default="other")
    assert sorted(await Tournament.annotate(label=label).values_list("label", flat=True)) == [
        "cup",
        "other",
        "other",
    ]

    # The events join yields one row for each event of the tournament.
    totals = Tournament.annotate(total=Sum(F("id") + F("events__tournament_id"))).order_by("id")
    assert await totals.values_list("id", "total") == [(first.id, 4 * first.id), (second.id, None)]


@pytest.mark.asyncio
async def test_source_field_shared_with_joined_table(db):
    """The database column name is qualified for a field with a source_field."""
    parent = await SourceFields.create(chars="parent")
    await SourceFields.create(chars="child", fk=parent)

    query = SourceFields.annotate(label=F("chars")).filter(fk__chars="parent")
    assert await query.values_list("label", flat=True) == ["child"]


@requireCapability(support_json_attributes=True)
@pytest.mark.asyncio
async def test_json_field_attribute_keeps_table(db):
    """The column of a JSON path is qualified when the query has joins."""
    table = JSONFields._meta.basetable
    term = (
        F("data__attribute")
        .resolve(ResolveContext(JSONFields, table, annotations={}, custom_filters={}))
        .term
    )
    context = JSONFields._meta.db.query_class.SQL_CONTEXT
    assert "jsonfields" not in term.get_sql(context)
    assert "jsonfields" in term.get_sql(context.copy(with_namespace=True))
