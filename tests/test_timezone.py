"""Unit tests for the pure helpers in tortoise.timezone."""

from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone

import pytest

from tortoise import timezone
from tortoise.timezone import UTC, ZoneInfo

TOKYO = ZoneInfo("Asia/Tokyo")  # UTC+9, no DST
NEW_YORK = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def clean_tz_env(monkeypatch):
    """Isolate every test from the host environment and from the lru caches."""
    monkeypatch.delenv("USE_TZ", raising=False)
    monkeypatch.delenv("TIMEZONE", raising=False)
    timezone._reset_timezone_cache()
    yield
    timezone._reset_timezone_cache()


def test_zone_property_matches_key():
    assert TOKYO.zone == "Asia/Tokyo"


def test_parse_timezone_utc_is_case_insensitive():
    for name in ("UTC", "utc", "Utc"):
        assert timezone.parse_timezone(name).key == "UTC"


def test_parse_timezone_named_zone():
    assert timezone.parse_timezone("Europe/Moscow").key == "Europe/Moscow"


def test_parse_timezone_unknown_zone_raises():
    with pytest.raises(Exception) as exc:
        timezone.parse_timezone("Nowhere/Land")
    assert type(exc.value).__name__ == "ZoneInfoNotFoundError"


def test_use_tz_defaults_to_true():
    assert timezone.get_use_tz() is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("True", True),
        ("1", True),
        ("yes", True),
        ("false", False),
        ("FALSE", False),
        ("0", False),
        ("", False),
    ],
)
def test_get_use_tz_env(monkeypatch, raw, expected):
    monkeypatch.setenv("USE_TZ", raw)
    assert timezone.get_use_tz() is expected


def test_get_timezone_defaults_to_utc():
    assert timezone.get_timezone() == "UTC"
    assert timezone.get_default_timezone().key == "UTC"


def test_get_timezone_env(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    assert timezone.get_timezone() == "Asia/Tokyo"
    assert timezone.get_default_timezone().key == "Asia/Tokyo"


def test_reset_timezone_cache(monkeypatch):
    assert timezone.get_timezone() == "UTC"
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    assert timezone.get_timezone() == "UTC"  # still cached
    timezone._reset_timezone_cache()
    assert timezone.get_timezone() == "Asia/Tokyo"


def test_now_aware_utc_when_use_tz_true():
    before = datetime.now(UTC)
    value = timezone.now()
    after = datetime.now(UTC)
    assert timezone.is_aware(value)
    assert value.utcoffset() == timedelta(0)
    assert before <= value <= after


def test_now_naive_in_configured_timezone_when_use_tz_false(monkeypatch):
    monkeypatch.setenv("USE_TZ", "false")
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    timezone._reset_timezone_cache()
    before = datetime.now(TOKYO).replace(tzinfo=None)
    value = timezone.now()
    after = datetime.now(TOKYO).replace(tzinfo=None)
    assert timezone.is_naive(value)
    assert before <= value <= after


def test_is_aware_and_is_naive_datetime():
    assert timezone.is_aware(datetime(2024, 1, 1, tzinfo=UTC))
    assert not timezone.is_naive(datetime(2024, 1, 1, tzinfo=UTC))
    assert timezone.is_naive(datetime(2024, 1, 1))
    assert not timezone.is_aware(datetime(2024, 1, 1))


def test_is_aware_and_is_naive_time():
    assert timezone.is_aware(time(12, 0, tzinfo=UTC))
    assert timezone.is_naive(time(12, 0))


def test_localtime_converts_to_given_timezone():
    value = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    result = timezone.localtime(value, TOKYO)
    assert result == value  # same instant
    assert result.hour == 21
    assert result.utcoffset() == timedelta(hours=9)


def test_localtime_accepts_timezone_name():
    value = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    assert timezone.localtime(value, "Asia/Tokyo").hour == 21


def test_localtime_uses_default_timezone(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    value = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    assert timezone.localtime(value).hour == 21


def test_localtime_respects_dst():
    summer = timezone.localtime(datetime(2024, 7, 1, 12, 0, tzinfo=UTC), NEW_YORK)
    winter = timezone.localtime(datetime(2024, 1, 1, 12, 0, tzinfo=UTC), NEW_YORK)
    assert summer.utcoffset() == timedelta(hours=-4)
    assert winter.utcoffset() == timedelta(hours=-5)


def test_localtime_defaults_to_now():
    before = datetime.now(UTC)
    result = timezone.localtime(timezone=TOKYO)
    after = datetime.now(UTC)
    assert result.tzinfo is TOKYO
    assert before <= result <= after


def test_localtime_rejects_naive():
    with pytest.raises(ValueError, match="naive"):
        timezone.localtime(datetime(2024, 1, 1))


def test_make_aware_attaches_timezone_without_shifting():
    result = timezone.make_aware(datetime(2024, 1, 1, 12, 0), TOKYO)
    assert result.tzinfo is TOKYO
    assert (result.hour, result.utcoffset()) == (12, timedelta(hours=9))


def test_make_aware_accepts_timezone_name():
    result = timezone.make_aware(datetime(2024, 1, 1, 12, 0), "Asia/Tokyo")
    assert result.utcoffset() == timedelta(hours=9)


def test_make_aware_uses_default_timezone(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    result = timezone.make_aware(datetime(2024, 1, 1, 12, 0))
    assert result.utcoffset() == timedelta(hours=9)


def test_make_aware_rejects_aware_value():
    with pytest.raises(ValueError, match="naive"):
        timezone.make_aware(datetime(2024, 1, 1, tzinfo=UTC), TOKYO)


def test_make_naive_converts_then_drops_tzinfo():
    value = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    result = timezone.make_naive(value, TOKYO)
    assert result == datetime(2024, 1, 1, 21, 0)
    assert result.tzinfo is None


def test_make_naive_accepts_timezone_name_and_other_offsets():
    value = datetime(2024, 1, 1, 12, 0, tzinfo=dt_timezone(timedelta(hours=2)))
    assert timezone.make_naive(value, "UTC") == datetime(2024, 1, 1, 10, 0)


def test_make_naive_uses_default_timezone(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Asia/Tokyo")
    value = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    assert timezone.make_naive(value) == datetime(2024, 1, 1, 21, 0)


def test_make_naive_rejects_naive_value():
    with pytest.raises(ValueError, match="naive"):
        timezone.make_naive(datetime(2024, 1, 1), TOKYO)


def test_make_aware_make_naive_roundtrip():
    naive = datetime(2024, 6, 15, 8, 30)
    assert timezone.make_naive(timezone.make_aware(naive, NEW_YORK), NEW_YORK) == naive
