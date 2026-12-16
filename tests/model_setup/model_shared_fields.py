from tortoise import fields
from tortoise.models import Model


class Owner(Model):
    id = fields.IntField(primary_key=True)


class FkMixin:
    id_owner: fields.ForeignKeyRelation[Owner] = fields.ForeignKeyField(
        "models.Owner", db_constraint=False, source_field="id_owner", related_name=False
    )
    name = fields.CharField(max_length=10, default="x")


class MixinOne(FkMixin, Model):
    id = fields.IntField(primary_key=True)


class MixinTwo(FkMixin, Model):
    id = fields.IntField(primary_key=True)


class AbstractFk(Model):
    id = fields.IntField(primary_key=True)
    own: fields.ForeignKeyRelation[Owner] = fields.ForeignKeyField(
        "models.Owner", source_field="own_col", related_name=False
    )

    class Meta:
        abstract = True


class AbstractOne(AbstractFk):
    pass


class AbstractTwo(AbstractFk):
    pass
