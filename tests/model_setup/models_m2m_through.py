"""
This is the testing Models — M2M fields between the same models that name their through tables
"""

from __future__ import annotations

from tortoise import fields
from tortoise.models import Model


class User(Model):
    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=20)
    friends: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="friend_of"
    )
    friend_of: fields.ManyToManyRelation[User]


class MergeRequest(Model):
    id = fields.IntField(primary_key=True)
    title = fields.CharField(max_length=20)
    assignees: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="assigned"
    )
    reviewers: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="reviewing", through="mergerequest_reviewer"
    )
    approvers: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="approved", through="shared_table"
    )
    mergers: fields.ManyToManyRelation[User] = fields.ManyToManyField(
        "models.User", related_name="merged", through="shared_table"
    )
