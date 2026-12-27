import pytest

from tests.testmodels import ManagerModel, ManagerModelExtra, StatusManager, StatusQuerySet
from tortoise.manager import Manager
from tortoise.models import Model


@pytest.mark.asyncio
async def test_manager(db):
    """Test custom manager functionality with active status filtering."""
    m1 = await ManagerModel.create()
    m2 = await ManagerModel.create(status=1)

    assert await ManagerModel.all().active().count() == 1
    assert await ManagerModel.all_objects.count() == 2

    assert await ManagerModel.all().active().get_or_none(pk=m1.pk) is None
    assert await ManagerModel.all_objects.get_or_none(pk=m1.pk) is not None
    assert await ManagerModel.get_or_none(pk=m2.pk) is not None

    await ManagerModelExtra.create(extra="extra")
    assert await ManagerModelExtra.all_objects.count() == 1
    assert await ManagerModelExtra.all().count() == 1


def test_abstract_meta_manager_is_inherited():
    class Base(Model):
        class Meta:
            abstract = True
            manager = StatusManager(queryset_cls=StatusQuerySet)

    class First(Base):
        pass

    class Second(Base):
        class Meta:
            table = "second_table"

    class InheritsMeta(Base):
        class Meta(Base.Meta):
            abstract = False

    class OtherOptions:
        manager = Manager()

    class InheritsOptions(Base):
        class Meta(OtherOptions):
            pass

    class Override(Base):
        class Meta:
            manager = Manager()

    for model in (First, Second, InheritsMeta, Base):
        queryset = model._meta.manager.get_queryset()
        assert isinstance(queryset, StatusQuerySet)
        assert queryset.model is model
    assert type(Override._meta.manager) is Manager
    assert type(InheritsOptions._meta.manager) is Manager
    assert InheritsOptions._meta.manager is not OtherOptions.manager
