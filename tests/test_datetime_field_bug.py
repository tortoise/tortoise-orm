"""Test coverage for DatetimeField auto_now and auto_now_add bug fix."""

import datetime

import pytest

from tortoise import Model, fields, timezone
from tortoise.exceptions import ConfigurationError
from tortoise.timezone import ZoneInfo, _get_or_parse_timezone


def test_datetimefield_auto_now_only():
    """Test DatetimeField with only auto_now=True."""
    field = fields.DatetimeField(auto_now=True)
    assert field.auto_now is True
    assert field.auto_now_add is False

    desc = field.describe(serializable=True)
    assert desc["auto_now"] is True
    assert desc["auto_now_add"] is False


def test_datetimefield_auto_now_add_only():
    """Test DatetimeField with only auto_now_add=True."""
    field = fields.DatetimeField(auto_now_add=True)
    assert field.auto_now is False
    assert field.auto_now_add is True

    desc = field.describe(serializable=True)
    assert desc["auto_now"] is False
    assert desc["auto_now_add"] is True


def test_datetimefield_both_flags_raises():
    """Test DatetimeField raises when both auto_now and auto_now_add are True."""
    with pytest.raises(
        ConfigurationError, match="You can choose only 'auto_now' or 'auto_now_add'"
    ):
        fields.DatetimeField(auto_now=True, auto_now_add=True)


def test_datetimefield_neither_flag():
    """Test DatetimeField with neither flag set."""
    field = fields.DatetimeField()
    assert field.auto_now is False
    assert field.auto_now_add is False

    desc = field.describe(serializable=True)
    assert desc["auto_now"] is False
    assert desc["auto_now_add"] is False


def test_datetimefield_constraints_auto_now():
    """Test that auto_now sets readOnly constraint."""
    field = fields.DatetimeField(auto_now=True)
    constraints = field.constraints
    assert constraints.get("readOnly") is True


def test_datetimefield_constraints_auto_now_add():
    """Test that auto_now_add sets readOnly constraint."""
    field = fields.DatetimeField(auto_now_add=True)
    constraints = field.constraints
    assert constraints.get("readOnly") is True


def test_datetimefield_constraints_neither():
    """Test that neither flag sets no readOnly constraint."""
    field = fields.DatetimeField()
    constraints = field.constraints
    assert "readOnly" not in constraints


def test_timefield_auto_now_only():
    """Test TimeField with only auto_now=True."""
    field = fields.TimeField(auto_now=True)
    assert field.auto_now is True
    assert field.auto_now_add is False


def test_timefield_auto_now_add_only():
    """Test TimeField with only auto_now_add=True."""
    field = fields.TimeField(auto_now_add=True)
    assert field.auto_now is False
    assert field.auto_now_add is True


def test_timefield_both_flags_raises():
    """Test TimeField raises when both auto_now and auto_now_add are True."""
    with pytest.raises(
        ConfigurationError, match="You can choose only 'auto_now' or 'auto_now_add'"
    ):
        fields.TimeField(auto_now=True, auto_now_add=True)


@pytest.mark.parametrize("flag", ["auto_now", "auto_now_add"])
def test_datetimefield_auto_value_without_use_tz(db, monkeypatch, flag: str):
    # With use_tz=False:
    #   - aware DB types: to_db_value() returns timezone.localtime() (aware);
    #     to_python_value() then converts it back to naive local time on the instance.
    #   - naive DB types: to_db_value() returns timezone.now() as-is (already naive).
    naive_now = datetime.datetime(2026, 10, 18, 20, 23, 13)
    monkeypatch.setenv("USE_TZ", "False")
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    timezone._reset_timezone_cache()
    monkeypatch.setattr(timezone, "now", lambda: naive_now)
    monkeypatch.setattr(
        timezone,
        "localtime",
        lambda x=None, tz=None: (
            timezone.make_aware(naive_now)
            if x is None
            else x.astimezone(_get_or_parse_timezone(tz))
        ),
    )

    field = (
        fields.DatetimeField(auto_now=True)
        if flag == "auto_now"
        else fields.DatetimeField(auto_now_add=True)
    )
    field.model_field_name = "stamp"
    dialect = db.db().schema_generator.DIALECT
    if db_override := getattr(field, f"_db_{dialect}", None):
        field.SQL_TYPE = db_override.SQL_TYPE

    class Instance(Model):
        _saved_in_db = False
        stamp = None

    instance = Instance()
    expected = (
        naive_now.replace(tzinfo=ZoneInfo("Asia/Tokyo")) if field.is_aware_db_type() else naive_now
    )

    assert field.to_db_value(None, instance) == expected
    assert instance.stamp is not None
    assert instance.stamp == naive_now
    assert instance.stamp.tzinfo is None
