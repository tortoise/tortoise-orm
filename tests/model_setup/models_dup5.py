"""
This is the testing Models — An explicit through table equal to another field's default one
"""

from tortoise import fields
from tortoise.models import Model


class User(Model):
    id = fields.IntField(primary_key=True)


class MergeRequest(Model):
    id = fields.IntField(primary_key=True)
    assignees: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="assigned", through="mergerequest_user"
    )
    reviewers: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="reviewing"
    )
