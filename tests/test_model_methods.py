import os
from typing import Any
from unittest.mock import ANY as MockANY
from uuid import uuid4

import pytest
import pytest_asyncio

from tests.testmodels import (
    CharPkModel,
    Dest_null,
    Event,
    IntFields,
    Node,
    NoID,
    O2O_null,
    RequiredPKModel,
    Team,
    Tournament,
    UniqueNameRequired,
    UUIDFkRelatedNullModel,
)
from tortoise.contrib.test import requireCapability
from tortoise.contrib.test.condition import NotEQ
from tortoise.exceptions import (
    ConfigurationError,
    DoesNotExist,
    IncompleteInstanceError,
    IntegrityError,
    MultipleObjectsReturned,
    ObjectDoesNotExistError,
    OperationalError,
    ParamsError,
    ValidationError,
)
from tortoise.expressions import F, Q
from tortoise.models import NoneAwaitable
from tortoise.signals import Signals

# ============================================================================
# TestModelCreate
# ============================================================================


@pytest.mark.asyncio
async def test_save_generated(db):
    mdl = await Tournament.create(name="Test")
    mdl2 = await Tournament.get(id=mdl.id)
    assert mdl == mdl2


@pytest.mark.asyncio
async def test_save_non_generated(db):
    mdl = await UUIDFkRelatedNullModel.create(name="Test")
    mdl2 = await UUIDFkRelatedNullModel.get(id=mdl.id)
    assert mdl == mdl2


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_save_generated_custom_id(db):
    cid = 12345
    mdl = await Tournament.create(id=cid, name="Test")
    assert mdl.id == cid
    mdl2 = await Tournament.get(id=cid)
    assert mdl == mdl2


@pytest.mark.asyncio
async def test_save_non_generated_custom_id(db):
    cid = uuid4()
    mdl = await UUIDFkRelatedNullModel.create(id=cid, name="Test")
    assert mdl.id == cid
    mdl2 = await UUIDFkRelatedNullModel.get(id=cid)
    assert mdl == mdl2


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_save_generated_duplicate_custom_id(db):
    cid = 12345
    await Tournament.create(id=cid, name="TestOriginal")
    with pytest.raises(IntegrityError):
        await Tournament.create(id=cid, name="Test")


@pytest.mark.asyncio
async def test_save_non_generated_duplicate_custom_id(db):
    cid = uuid4()
    await UUIDFkRelatedNullModel.create(id=cid, name="TestOriginal")
    with pytest.raises(IntegrityError):
        await UUIDFkRelatedNullModel.create(id=cid, name="Test")


@pytest.mark.asyncio
async def test_create_with_pk_raises(db):
    with pytest.raises(TypeError, match=r"pass id=\.\.\. instead"):
        Tournament(pk=12345, name="Test")
    with pytest.raises(TypeError, match=r"pass id=\.\.\. instead"):
        await Tournament.create(pk=12345, name="Test")
    with pytest.raises(TypeError, match=r"pass id=\.\.\. instead"):
        await RequiredPKModel.create(pk="A", name="name_a")
    assert await Tournament.all().count() == 0
    assert await RequiredPKModel.all().count() == 0


@pytest.mark.asyncio
async def test_get_or_create_and_update_or_create_with_pk(db):
    with pytest.raises(TypeError, match=r"pass id=\.\.\. instead"):
        await Tournament.get_or_create(pk=12345, defaults={"name": "Test"})
    with pytest.raises(TypeError, match=r"pass id=\.\.\. instead"):
        await Tournament.update_or_create(pk=12345, defaults={"name": "Test"})
    assert await Tournament.all().count() == 0
    # Looking up an existing row by pk still works.
    tournament = await Tournament.create(name="Test")
    mdl, created = await Tournament.get_or_create(pk=tournament.pk, defaults={"name": "Other"})
    assert created is False
    assert mdl == tournament
    mdl, created = await Tournament.update_or_create(pk=tournament.pk, defaults={"name": "New"})
    assert created is False
    assert await Tournament.all().values_list("id", "name") == [(tournament.pk, "New")]


@pytest.mark.asyncio
async def test_related_create_with_pk_of_other_name(db):
    tournament = await Tournament.create(name="Test")
    with pytest.raises(TypeError, match=r"pass event_id=\.\.\. instead"):
        await tournament.events.create(pk=12345, name="Event")
    assert await Event.all().count() == 0


@pytest.mark.asyncio
async def test_create_with_pk_none_generates_pk(db):
    mdl = await Tournament.create(pk=None, name="Test")
    assert mdl.id is not None
    mdl2, created = await Tournament.update_or_create(pk=None, defaults={"name": "Test2"})
    assert created is True
    assert mdl2.id not in (None, mdl.id)


@pytest.mark.asyncio
async def test_clone_pk_required_error(db):
    mdl = await RequiredPKModel.create(id="A", name="name_a")
    with pytest.raises(ParamsError):
        mdl.clone()


@pytest.mark.asyncio
async def test_clone_pk_required(db):
    mdl = await RequiredPKModel.create(id="A", name="name_a")
    mdl2 = mdl.clone(pk="B")
    await mdl2.save()
    mdls = list(await RequiredPKModel.all())
    assert len(mdls) == 2


@pytest.mark.asyncio
async def test_implicit_clone_pk_required_none(db):
    mdl = await RequiredPKModel.create(id="A", name="name_a")
    mdl.pk = None
    with pytest.raises(ValidationError):
        await mdl.save()


# ============================================================================
# TestModelMethods fixtures and tests
# ============================================================================


@pytest_asyncio.fixture
async def tournament_model(db):
    """Fixture that provides a saved Tournament model instance."""
    return await Tournament.create(name="Test")


@pytest_asyncio.fixture
async def tournament_model_unsaved(db):
    """Fixture that provides an unsaved Tournament model instance."""
    return Tournament(name="Test")


@pytest.mark.asyncio
async def test_save(tournament_model):
    mdl = tournament_model
    oldid = mdl.id
    await mdl.save()
    assert mdl.id == oldid


@pytest.mark.asyncio
async def test_save_f_expression(db):
    int_field = await IntFields.create(intnum=1)
    int_field.intnum = F("intnum") + 1  # ty:ignore[invalid-assignment]
    await int_field.save(update_fields=["intnum"])
    n_int = await IntFields.get(pk=int_field.pk)
    assert n_int.intnum == 2


@pytest.mark.asyncio
async def test_save_full(tournament_model):
    tournament_model.name = "TestS"
    tournament_model.desc = "Something"
    await tournament_model.save()
    n_mdl = await Tournament.get(id=tournament_model.id)
    assert n_mdl.name == "TestS"
    assert n_mdl.desc == "Something"


@pytest.mark.asyncio
async def test_save_partial(tournament_model):
    tournament_model.name = "TestS"
    tournament_model.desc = "Something"
    await tournament_model.save(update_fields=["desc"])
    n_mdl = await Tournament.get(id=tournament_model.id)
    assert n_mdl.name == "Test"
    assert n_mdl.desc == "Something"


@pytest.mark.asyncio
@pytest.mark.parametrize("force_update", [False, True])
async def test_save_partial_field_iterator(tournament_model, force_update):
    partial = await Tournament.get(pk=tournament_model.pk).only("id", "name", "desc")
    partial.name = "Updated"
    partial.desc = "Local only"

    await partial.save(update_fields=(field for field in ["name"]), force_update=force_update)

    saved = await Tournament.get(pk=partial.pk)
    assert saved.name == "Updated"
    assert saved.desc is None


@pytest.mark.asyncio
async def test_save_partial_empty_field_iterator(tournament_model):
    partial = await Tournament.get(pk=tournament_model.pk).only("id", "name")
    with pytest.raises(IncompleteInstanceError, match="is a partial model"):
        await partial.save(update_fields=iter(()))


@pytest.mark.asyncio
async def test_save_field_iterator_with_signals(tournament_model, monkeypatch):
    seen = []

    async def before_save(sender, instance, using_db, update_fields):
        seen.append(tuple(update_fields))

    async def after_save(sender, instance, created, using_db, update_fields):
        seen.append(tuple(update_fields))

    monkeypatch.setitem(Tournament._listeners[Signals.pre_save], Tournament, [before_save])
    monkeypatch.setitem(Tournament._listeners[Signals.post_save], Tournament, [after_save])
    tournament_model.name = "Updated"
    await tournament_model.save(update_fields=iter(["name"]))

    assert (await Tournament.get(pk=tournament_model.pk)).name == "Updated"
    assert seen == [("name",), ("name",)]


@pytest.mark.asyncio
async def test_save_partial_with_pk_update(tournament_model):
    # Not allow to update pk field only
    with pytest.raises(OperationalError, match="Can't update pk field"):
        await tournament_model.save(update_fields=["id"])
    # So does update pk field with others
    with pytest.raises(OperationalError, match=f"use `{Tournament.__name__}.create` instead"):
        await tournament_model.save(update_fields=["id", "desc"])


@pytest.mark.asyncio
async def test_create(db):
    mdl = Tournament(name="Test2")
    assert mdl.id is None
    await mdl.save()
    assert mdl.id is not None


@pytest.mark.asyncio
async def test_delete(tournament_model, tournament_model_unsaved):
    fetched_mdl = await Tournament.get(name="Test")
    assert tournament_model.id == fetched_mdl.id

    await tournament_model.delete()

    with pytest.raises(DoesNotExist):
        await Tournament.get(name="Test")

    with pytest.raises(OperationalError):
        await tournament_model_unsaved.delete()


@pytest.mark.asyncio
async def test_str(tournament_model):
    mdl = tournament_model
    assert str(mdl) == "Test"


@pytest.mark.asyncio
async def test_repr(tournament_model, tournament_model_unsaved):
    assert repr(tournament_model) == f"<Tournament: {tournament_model.id}>"
    assert repr(tournament_model_unsaved) == "<Tournament>"


@pytest.mark.asyncio
async def test_hash(tournament_model, tournament_model_unsaved):
    assert hash(tournament_model) == tournament_model.id
    with pytest.raises(TypeError):
        hash(tournament_model_unsaved)


@pytest.mark.parametrize(
    "model", [IntFields(id=0, intnum=1), RequiredPKModel(id="", name="example")]
)
def test_model_with_falsey_primary_key_is_hashable(model):
    assert hash(model) == hash(model.pk)


@pytest.mark.asyncio
async def test_eq(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.get(name="Test")
    assert mdl == fetched_mdl


def test_unsaved_instances_are_not_equal():
    first = IntFields(intnum=1)
    second = IntFields(intnum=2)
    assert first.pk is None and second.pk is None
    assert first != second
    alias = first
    assert first == alias
    assert alias in [first]
    assert second not in [first]
    pending = [first, second]
    pending.remove(second)
    assert pending == [first]


def test_saved_pk_instances_with_equal_pk_are_equal():
    assert IntFields(id=1, intnum=1) == IntFields(id=1, intnum=2)
    assert IntFields(id=0, intnum=1) == IntFields(id=0, intnum=0)
    assert IntFields(id=1, intnum=1) != IntFields(id=2, intnum=1)
    assert IntFields(id=0, intnum=1) != IntFields(id=1, intnum=1)
    assert IntFields(id=1, intnum=1) != IntFields(id=0, intnum=1)


def test_instances_with_default_pk_are_equal_only_by_pk():
    first = UUIDFkRelatedNullModel(name="a")
    second = UUIDFkRelatedNullModel(name="b")
    assert first.pk is not None
    assert first != second
    assert first == UUIDFkRelatedNullModel(id=first.pk, name="c")


def test_custom_pk_instances_are_equal_by_pk():
    assert RequiredPKModel(id="x", name="a") == RequiredPKModel(id="x", name="b")
    assert RequiredPKModel(id="x", name="a") != RequiredPKModel(id="y", name="a")
    assert CharPkModel(id="") == CharPkModel(id="")
    assert CharPkModel(id="") != CharPkModel()
    assert CharPkModel() != CharPkModel()


def test_eq_with_another_type_defers_to_it():
    instance = IntFields(id=1, intnum=1)
    assert instance != 1
    assert instance != RequiredPKModel(id="x", name="a")
    assert instance == MockANY

    class SubClass(IntFields):
        pass

    assert instance != SubClass(id=1, intnum=1)

    class CustomEqual(IntFields):
        def __eq__(self, other) -> bool:
            return self is other or (
                isinstance(other, IntFields)
                and self.pk is not None
                and self.pk == other.pk
                and self.intnum == other.intnum
            )

    # Right operand is a strict subclass, so Python calls CustomEqual.__eq__
    # first; the parent's `type(other) is not self_type: return False` branch
    # is not reached here. The SubClass test above covers that branch instead.
    assert instance == CustomEqual(id=1, intnum=1)
    assert instance != CustomEqual(intnum=1)
    assert instance != CustomEqual(id=1, intnum=2)
    assert instance != CustomEqual(id=0, intnum=1)

    class Unrelated:
        def __eq__(self, other) -> bool:
            return bool(getattr(other, "pk", None))

    assert instance == Unrelated()
    assert IntFields(intnum=1) != Unrelated()


@pytest.mark.asyncio
async def test_get_or_create(tournament_model):
    # regression test for #1634: instance fields are silently dropped by the
    # classmethod, so this must raise instead of creating an all-None row
    with pytest.raises(ParamsError, match="You must provide filter kwargs or specify `defaults`"):
        await Tournament(name="Test").get_or_create()
    # No filter kwargs + defaults={} is only meaningful when the table is empty or
    # has exactly one row. With a non-empty table having multiple rows it raises
    # MultipleObjectsReturned (covered at the end of this test).
    obj, created = await Tournament.get_or_create({})
    assert created is False
    assert obj.name == "Test"

    mdl = tournament_model
    fetched_mdl, created = await Tournament.get_or_create(name="Test")
    assert created is False
    assert mdl == fetched_mdl
    new_mdl, created = await Tournament.get_or_create(name="Test2")
    assert created is True
    assert mdl != new_mdl
    mdl2 = await Tournament.get(name="Test2")
    assert new_mdl == mdl2

    # now the table has two rows, the same call raises MultipleObjectsReturned
    with pytest.raises(MultipleObjectsReturned):
        await Tournament.get_or_create({})


@pytest.mark.asyncio
async def test_update_or_create(tournament_model):
    with pytest.raises(ParamsError, match="You must provide filter kwargs or specify `defaults`"):
        await Tournament(name="Test").update_or_create()
    # No filter kwargs + defaults={} is only meaningful when the table is empty or
    # has exactly one row. With a non-empty table having multiple rows it raises
    # MultipleObjectsReturned (covered at the end of this test).
    obj, created = await Tournament.update_or_create({})
    assert created is False
    assert obj.name == "Test"

    mdl = tournament_model
    fetched_mdl, created = await Tournament.update_or_create(name="Test")
    assert created is False
    assert mdl == fetched_mdl
    new_mdl, created = await Tournament.update_or_create(name="Test2")
    assert created is True
    assert mdl != new_mdl
    mdl2 = await Tournament.get(name="Test2")
    assert new_mdl == mdl2

    # now the table has two rows, the same call raises MultipleObjectsReturned
    with pytest.raises(MultipleObjectsReturned):
        await Tournament.update_or_create({})


@pytest.mark.asyncio
async def test_update_or_create_with_defaults(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.get(name=mdl.name)
    mdl_dict = dict(fetched_mdl)
    oldid = fetched_mdl.id
    fetched_mdl.id = 135
    with pytest.raises(ParamsError, match="Conflict value with key='id':"):
        # Missing query: check conflict with kwargs and defaults before create
        await Tournament.update_or_create(id=fetched_mdl.id, defaults=mdl_dict)
    desc = str(uuid4())
    # If there is no conflict with defaults and kwargs, it will be success to update or create
    defaults = dict(mdl_dict, desc=desc)
    kwargs: dict[str, Any] = {"id": defaults["id"], "name": defaults["name"]}
    updated_mdl, created = await Tournament.update_or_create(defaults, **kwargs)
    assert created is False
    assert defaults["desc"] == updated_mdl.desc
    assert mdl.desc != updated_mdl.desc
    # Hint query: use defaults to update without checking conflict
    mdl2, created = await Tournament.update_or_create(
        id=oldid, desc=desc, defaults=dict(mdl_dict, desc="new desc")
    )
    assert created is False
    assert dict(updated_mdl) != dict(mdl2)
    # Missing query: success to create if no conflict
    not_exist_name = str(uuid4())
    no_conflict_defaults = {"name": not_exist_name, "desc": desc}
    no_conflict_kwargs: dict[str, Any] = {"name": not_exist_name}
    created_mdl, created = await Tournament.update_or_create(
        no_conflict_defaults, **no_conflict_kwargs
    )
    assert created is True
    assert not_exist_name == created_mdl.name


@pytest.mark.asyncio
async def test_update_or_create_falsy_existing_instance(db, monkeypatch):
    instance = await UniqueNameRequired.create(name="existing", optional="old")
    monkeypatch.setattr(UniqueNameRequired, "__bool__", lambda self: False, raising=False)
    updated, created = await UniqueNameRequired.update_or_create(
        name="existing", defaults={"optional": "updated"}
    )
    assert created is False
    assert updated.pk == instance.pk
    assert updated.optional == "updated"
    assert (await UniqueNameRequired.get(pk=instance.pk)).optional == "updated"


@pytest.mark.asyncio
async def test_update_or_create_propagates_unrelated_integrity_error(db):
    instance = await UniqueNameRequired.create(name="existing", optional="original")
    with pytest.raises(IntegrityError):
        await UniqueNameRequired.update_or_create(optional="missing", defaults={"name": "existing"})
    assert await UniqueNameRequired.all().count() == 1
    assert (await UniqueNameRequired.get(pk=instance.pk)).optional == "original"


@pytest.mark.asyncio
async def test_first(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.first()
    assert fetched_mdl is not None
    assert mdl.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_last(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.last()
    assert fetched_mdl is not None
    assert mdl.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_latest(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.latest("name")
    assert fetched_mdl is not None
    assert mdl.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_earliest(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.earliest("name")
    assert fetched_mdl is not None
    assert mdl.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_filter(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.filter(name="Test").first()
    assert fetched_mdl is not None
    assert mdl.id == fetched_mdl.id
    fetched_mdl = await Tournament.filter(name="Test2").first()
    assert fetched_mdl is None


@pytest.mark.asyncio
async def test_all(tournament_model):
    mdl = tournament_model
    mdls = list(await Tournament.all())
    assert len(mdls) == 1
    assert mdls == [mdl]


@pytest.mark.asyncio
async def test_get(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.get(name="Test")
    assert mdl.id == fetched_mdl.id

    with pytest.raises(DoesNotExist):
        await Tournament.get(name="Test2")

    await Tournament.create(name="Test")

    with pytest.raises(MultipleObjectsReturned):
        await Tournament.get(name="Test")


@pytest.mark.asyncio
async def test_exists(db):
    await Tournament.create(name="Test")
    ret = await Tournament.exists(name="Test")
    assert ret is True

    ret = await Tournament.exists(name="XXX")
    assert ret is False

    ret = await Tournament.exists(Q(name="XXX") & Q(name="Test"))
    assert ret is False


@pytest.mark.asyncio
async def test_get_or_none(tournament_model):
    mdl = tournament_model
    fetched_mdl = await Tournament.get_or_none(name="Test")
    assert fetched_mdl is not None
    assert mdl.id == fetched_mdl.id

    fetched_mdl = await Tournament.get_or_none(name="Test2")
    assert fetched_mdl is None

    await Tournament.create(name="Test")

    with pytest.raises(MultipleObjectsReturned):
        await Tournament.get_or_none(name="Test")


@pytest.mark.skipif(os.name == "nt", reason="timestamp issue on Windows")
@pytest.mark.asyncio
async def test_update_from_dict(db):
    evt1 = await Event.create(name="a", tournament=await Tournament.create(name="a"))
    orig_modified = evt1.modified
    await evt1.update_from_dict({"alias": "8", "name": "b", "bad_name": "foo"}).save()
    assert evt1.alias == 8
    assert evt1.name == "b"

    with pytest.raises(AttributeError):
        _ = evt1.bad_name  # ty:ignore[missing-attribute]

    evt2 = await Event.get(name="b")
    assert evt1.pk == evt2.pk
    assert evt1.modified == evt2.modified
    assert orig_modified != evt1.modified

    with pytest.raises(ConfigurationError):
        await evt2.update_from_dict({"participants": []})

    with pytest.raises(ValueError):
        await evt2.update_from_dict({"alias": "foo"})


@pytest.mark.asyncio
async def test_index_access(tournament_model):
    obj = await Tournament[tournament_model.pk]
    assert obj == tournament_model


@pytest.mark.asyncio
async def test_index_badval(db):
    with pytest.raises(ObjectDoesNotExistError) as exc_info:
        await Tournament[32767]
    the_exception = exc_info.value
    # For compatibility reasons this should be an instance of KeyError
    assert isinstance(the_exception, KeyError)
    assert the_exception.model is Tournament
    assert the_exception.pk_name == "id"
    assert the_exception.pk_val == 32767
    assert str(the_exception) == f"{Tournament.__name__} has no object with id=32767"


@pytest.mark.asyncio
async def test_index_badtype(db):
    with pytest.raises(ObjectDoesNotExistError) as exc_info:
        await Tournament["asdf"]
    the_exception = exc_info.value
    # For compatibility reasons this should be an instance of KeyError
    assert isinstance(the_exception, KeyError)
    assert the_exception.model is Tournament
    assert the_exception.pk_name == "id"
    assert the_exception.pk_val == "asdf"
    assert str(the_exception) == f"{Tournament.__name__} has no object with id=asdf"


@pytest.mark.asyncio
async def test_clone(tournament_model):
    mdl = tournament_model
    mdl2 = mdl.clone()
    assert mdl2.pk is None
    await mdl2.save()
    assert mdl2.pk != mdl.pk
    mdls = list(await Tournament.all())
    assert len(mdls) == 2


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
class TestCloneWithPk:
    async def test_clone_with_pk(self, tournament_model):
        mdl = tournament_model
        mdl2 = mdl.clone(pk=8888)
        assert mdl2.pk == 8888
        await mdl2.save()
        assert mdl2.pk == 8888
        await mdl2.save()
        mdls = list(await Tournament.all())
        assert len(mdls) == 2

    async def test_clone_generated_int_pk(self, db):
        original = await IntFields.create(intnum=42)
        explicit = original.clone(pk=50)
        await explicit.save()
        assert explicit.pk == 50
        assert (await IntFields.get(pk=50)).intnum == original.intnum

        generated = explicit.clone()
        assert generated.pk is None
        await generated.save()
        assert generated.pk is not None
        assert generated.pk not in (original.pk, explicit.pk)
        assert await IntFields.exists(pk=generated.pk)

    @pytest.mark.parametrize("from_db", [False, True])
    async def test_clone_with_pk_saves_given_pk(self, tournament_model, from_db):
        mdl = await Tournament.get(pk=tournament_model.pk) if from_db else tournament_model
        mdl2 = mdl.clone(pk=50)
        await mdl2.save()
        assert mdl2.pk == 50
        assert set(await Tournament.all().values_list("id", flat=True)) == {mdl.pk, 50}

    @pytest.mark.parametrize("kwargs", [{}, {"pk": None}])
    async def test_clone_custom_id_generates_pk(self, db, kwargs):
        mdl = await Tournament.create(id=50, name="Test")
        mdl2 = mdl.clone(**kwargs)
        await mdl2.save()
        assert mdl2.pk is not None
        assert set(await Tournament.all().values_list("id", flat=True)) == {50, mdl2.pk}

    async def test_bulk_create_clones(self, tournament_model):
        await Tournament.bulk_create([tournament_model.clone(), tournament_model.clone(pk=50)])
        ids = set(await Tournament.all().values_list("id", flat=True))
        assert len(ids) == 3
        assert {tournament_model.pk, 50} < ids


@pytest.mark.asyncio
async def test_clone_from_db(tournament_model):
    mdl = tournament_model
    mdl2 = await Tournament.get(pk=mdl.pk)
    mdl3 = mdl2.clone()
    mdl3.pk = None
    await mdl3.save()
    assert mdl3.pk != mdl2.pk
    mdls = list(await Tournament.all())
    assert len(mdls) == 2


@pytest.mark.asyncio
async def test_implicit_clone(tournament_model):
    mdl = tournament_model
    mdl.pk = None
    await mdl.save()
    mdls = list(await Tournament.all())
    assert len(mdls) == 2


@pytest.mark.asyncio
async def test_force_create(tournament_model):
    obj = Tournament(name="Test", id=tournament_model.id)
    with pytest.raises(IntegrityError):
        await obj.save(force_create=True)


@pytest.mark.asyncio
async def test_force_update(tournament_model):
    obj = Tournament(name="Test3", id=tournament_model.id)
    await obj.save(force_update=True)


@pytest.mark.asyncio
async def test_force_update_raise(tournament_model):
    obj = Tournament(name="Test3", id=tournament_model.id + 100)
    with pytest.raises(IntegrityError):
        await obj.save(force_update=True)


@pytest.mark.asyncio
async def test_raw(db):
    await Node.create(name="TestRaw")
    ret = await Node.raw("select * from node where name='TestRaw'")
    assert len(ret) == 1
    ret = await Node.raw("select * from node where name='111'")
    assert len(ret) == 0


# ============================================================================
# TestModelMethodsNoID fixtures and tests
# ============================================================================


@pytest_asyncio.fixture
async def noid_model(db):
    """Fixture that provides a saved NoID model instance."""
    return await NoID.create(name="Test")


@pytest_asyncio.fixture
async def noid_model_unsaved(db):
    """Fixture that provides an unsaved NoID model instance."""
    return NoID(name="Test")


@pytest.mark.asyncio
async def test_noid_save(noid_model):
    oldid = noid_model.id
    await noid_model.save()
    assert noid_model.id == oldid


@pytest.mark.asyncio
async def test_noid_save_f_expression(db):
    int_field = await IntFields.create(intnum=1)
    int_field.intnum = F("intnum") + 1  # ty:ignore[invalid-assignment]
    await int_field.save(update_fields=["intnum"])
    n_int = await IntFields.get(pk=int_field.pk)
    assert n_int.intnum == 2


@pytest.mark.asyncio
async def test_noid_save_full(noid_model):
    noid_model.name = "TestS"
    await noid_model.save()
    n_mdl = await NoID.get(id=noid_model.id)
    assert n_mdl.name == "TestS"


@pytest.mark.asyncio
async def test_noid_save_partial(noid_model):
    noid_model.name = "TestS"
    noid_model.desc = "Something"
    await noid_model.save(update_fields=["desc"])
    n_mdl = await NoID.get(id=noid_model.id)
    assert n_mdl.name == "Test"  # name should not be updated
    assert n_mdl.desc == "Something"  # desc should be updated


@pytest.mark.asyncio
async def test_noid_save_partial_with_pk_update(noid_model):
    # Not allow to update pk field only
    with pytest.raises(OperationalError, match="Can't update pk field"):
        await noid_model.save(update_fields=["id"])
    # So does update pk field with others
    with pytest.raises(OperationalError, match=f"use `{NoID.__name__}.create` instead"):
        await noid_model.save(update_fields=["id", "name"])


@pytest.mark.asyncio
async def test_noid_create(db):
    mdl = NoID(name="Test2")
    assert mdl.id is None
    await mdl.save()
    assert mdl.id is not None


@pytest.mark.asyncio
async def test_noid_delete(noid_model, noid_model_unsaved):
    fetched_mdl = await NoID.get(name="Test")
    assert noid_model.id == fetched_mdl.id

    await noid_model.delete()

    with pytest.raises(DoesNotExist):
        await NoID.get(name="Test")

    with pytest.raises(OperationalError):
        await noid_model_unsaved.delete()


@pytest.mark.asyncio
async def test_noid_str(noid_model):
    assert str(noid_model) == "<NoID>"


@pytest.mark.asyncio
async def test_noid_repr(noid_model, noid_model_unsaved):
    assert repr(noid_model) == f"<NoID: {noid_model.id}>"
    assert repr(noid_model_unsaved) == "<NoID>"


@pytest.mark.asyncio
async def test_noid_hash(noid_model, noid_model_unsaved):
    assert hash(noid_model) == noid_model.id
    with pytest.raises(TypeError):
        hash(noid_model_unsaved)


@pytest.mark.asyncio
async def test_noid_eq(noid_model):
    fetched_mdl = await NoID.get(name="Test")
    assert noid_model == fetched_mdl


@pytest.mark.asyncio
async def test_noid_get_or_create(noid_model):
    fetched_mdl, created = await NoID.get_or_create(name="Test")
    assert created is False
    assert noid_model == fetched_mdl
    new_mdl, created = await NoID.get_or_create(name="Test2")
    assert created is True
    assert noid_model != new_mdl
    mdl2 = await NoID.get(name="Test2")
    assert new_mdl == mdl2


@pytest.mark.asyncio
async def test_noid_update_or_create(noid_model):
    fetched_mdl, created = await NoID.update_or_create(name="Test")
    assert created is False
    assert noid_model == fetched_mdl
    new_mdl, created = await NoID.update_or_create(name="Test2")
    assert created is True
    assert noid_model != new_mdl
    mdl2 = await NoID.get(name="Test2")
    assert new_mdl == mdl2


@pytest.mark.asyncio
async def test_noid_first(noid_model):
    fetched_mdl = await NoID.first()
    assert fetched_mdl is not None
    assert noid_model.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_noid_last(noid_model):
    fetched_mdl = await NoID.last()
    assert fetched_mdl is not None
    assert noid_model.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_noid_latest(noid_model):
    fetched_mdl = await NoID.latest("name")
    assert fetched_mdl is not None
    assert noid_model.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_noid_earliest(noid_model):
    fetched_mdl = await NoID.earliest("name")
    assert fetched_mdl is not None
    assert noid_model.id == fetched_mdl.id


@pytest.mark.asyncio
async def test_noid_filter(noid_model):
    fetched_mdl = await NoID.filter(name="Test").first()
    assert fetched_mdl is not None
    assert noid_model.id == fetched_mdl.id
    fetched_mdl = await NoID.filter(name="Test2").first()
    assert fetched_mdl is None


@pytest.mark.asyncio
async def test_noid_all(noid_model):
    mdls = list(await NoID.all())
    assert len(mdls) == 1
    assert mdls == [noid_model]


@pytest.mark.asyncio
async def test_noid_get(noid_model):
    fetched_mdl = await NoID.get(name="Test")
    assert noid_model.id == fetched_mdl.id

    with pytest.raises(DoesNotExist):
        await NoID.get(name="Test2")

    await NoID.create(name="Test")

    with pytest.raises(MultipleObjectsReturned):
        await NoID.get(name="Test")


@pytest.mark.asyncio
async def test_noid_exists(noid_model):
    await NoID.create(name="Test")
    ret = await NoID.exists(name="Test")
    assert ret is True

    ret = await NoID.exists(name="XXX")
    assert ret is False

    ret = await NoID.exists(Q(name="XXX") & Q(name="Test"))
    assert ret is False


@pytest.mark.asyncio
async def test_noid_get_or_none(noid_model):
    fetched_mdl = await NoID.get_or_none(name="Test")
    assert fetched_mdl is not None
    assert noid_model.id == fetched_mdl.id

    fetched_mdl = await NoID.get_or_none(name="Test2")
    assert fetched_mdl is None

    await NoID.create(name="Test")

    with pytest.raises(MultipleObjectsReturned):
        await NoID.get_or_none(name="Test")


@pytest.mark.asyncio
async def test_noid_index_access(noid_model):
    obj = await NoID[noid_model.pk]
    assert obj == noid_model


@pytest.mark.asyncio
async def test_noid_index_badval(db):
    with pytest.raises(ObjectDoesNotExistError) as exc_info:
        await NoID[32767]
    the_exception = exc_info.value
    # For compatibility reasons this should be an instance of KeyError
    assert isinstance(the_exception, KeyError)
    assert the_exception.model is NoID
    assert the_exception.pk_name == "id"
    assert the_exception.pk_val == 32767
    assert str(the_exception) == f"{NoID.__name__} has no object with id=32767"


@pytest.mark.asyncio
async def test_noid_index_badtype(db):
    with pytest.raises(ObjectDoesNotExistError) as exc_info:
        await NoID["asdf"]
    the_exception = exc_info.value
    # For compatibility reasons this should be an instance of KeyError
    assert isinstance(the_exception, KeyError)
    assert the_exception.model is NoID
    assert the_exception.pk_name == "id"
    assert the_exception.pk_val == "asdf"
    assert str(the_exception) == f"{NoID.__name__} has no object with id=asdf"


@pytest.mark.asyncio
async def test_noid_clone(noid_model):
    mdl2 = noid_model.clone()
    assert mdl2.pk is None
    await mdl2.save()
    assert mdl2.pk != noid_model.pk
    mdls = list(await NoID.all())
    assert len(mdls) == 2


@requireCapability(dialect=NotEQ("mssql"))
@pytest.mark.asyncio
async def test_noid_clone_with_pk(noid_model):
    mdl2 = noid_model.clone(pk=8888)
    assert mdl2.pk == 8888
    await mdl2.save()
    assert mdl2.pk != noid_model.pk
    await mdl2.save()
    mdls = list(await NoID.all())
    assert len(mdls) == 2


@pytest.mark.asyncio
async def test_noid_clone_from_db(noid_model):
    mdl2 = await NoID.get(pk=noid_model.pk)
    mdl3 = mdl2.clone()
    mdl3.pk = None
    await mdl3.save()
    assert mdl3.pk != mdl2.pk
    mdls = list(await NoID.all())
    assert len(mdls) == 2


@pytest.mark.asyncio
async def test_noid_implicit_clone(noid_model):
    noid_model.pk = None
    await noid_model.save()
    mdls = list(await NoID.all())
    assert len(mdls) == 2


@pytest.mark.asyncio
async def test_noid_force_create(noid_model):
    obj = NoID(name="Test", id=noid_model.id)
    with pytest.raises(IntegrityError):
        await obj.save(force_create=True)


@pytest.mark.asyncio
async def test_noid_force_update(noid_model):
    obj = NoID(name="Test3", id=noid_model.id)
    await obj.save(force_update=True)


@pytest.mark.asyncio
async def test_noid_force_update_raise(noid_model):
    obj = NoID(name="Test3", id=noid_model.id + 100)
    with pytest.raises(IntegrityError):
        await obj.save(force_update=True)


# ============================================================================
# TestModelConstructor
# ============================================================================


def test_null_in_nonnull_field():
    with pytest.raises(ValueError, match="name is non nullable field, but null was passed"):
        Event(name=None)


def test_rev_fk():
    with pytest.raises(
        ConfigurationError,
        match="You can't set backward relations through init, change related model instead",
    ):
        Tournament(name="a", events=[])


def test_m2m():
    with pytest.raises(
        ConfigurationError,
        match="You can't set m2m relations through init, use m2m_manager instead",
    ):
        Event(name="a", participants=[])


def test_rev_m2m():
    with pytest.raises(
        ConfigurationError,
        match="You can't set m2m relations through init, use m2m_manager instead",
    ):
        Team(name="a", events=[])


@pytest.mark.asyncio
async def test_rev_o2o(db):
    with pytest.raises(
        ConfigurationError,
        match="You can't set backward one to one relations through init, "
        "change related model instead",
    ):
        address = await O2O_null.create(name="Ocean")
        await Dest_null(name="a", address_null=address)


def test_fk_unsaved():
    with pytest.raises(OperationalError, match="You should first call .save()"):
        Event(name="a", tournament=Tournament(name="a"))


@pytest.mark.asyncio
async def test_fk_saved(db):
    await Event.create(name="a", tournament=await Tournament.create(name="a"))


@pytest.mark.asyncio
async def test_noneawaitable(db):
    assert not NoneAwaitable
    assert await NoneAwaitable is None
    assert not NoneAwaitable
    assert await NoneAwaitable is None
