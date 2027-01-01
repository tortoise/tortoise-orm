from decimal import Decimal

import pytest

from tests.testmodels import ValidatorModel
from tortoise.exceptions import ValidationError
from tortoise.validators import (
    DomainNameValidator,
    EmailValidator,
    InvalidDomainName,
    InvalidEmailAddress,
    InvalidScheme,
    InvalidURL,
    MaxValueValidator,
    MinValueValidator,
    URLValidator,
    validate_domain_name,
    validate_email,
    validate_url,
)


@pytest.mark.asyncio
async def test_validator_regex(db):
    with pytest.raises(ValidationError):
        await ValidatorModel.create(regex="ccc")
    await ValidatorModel.create(regex="abcd")


@pytest.mark.asyncio
async def test_validator_max_length(db):
    with pytest.raises(ValidationError):
        await ValidatorModel.create(max_length="aaaaaa")
    await ValidatorModel.create(max_length="aaaaa")


@pytest.mark.asyncio
async def test_validator_min_length(db):
    with pytest.raises(ValidationError, match="Length of 'aa' 2 < 3"):
        await ValidatorModel.create(min_length="aa")
    await ValidatorModel.create(min_length="aaaa")


@pytest.mark.asyncio
async def test_validator_min_value(db):
    # min value is 10
    with pytest.raises(ValidationError):
        await ValidatorModel.create(min_value=9)
    await ValidatorModel.create(min_value=10)

    # min value is Decimal("1.0")
    with pytest.raises(ValidationError):
        await ValidatorModel.create(min_value_decimal=Decimal("0.9"))
    await ValidatorModel.create(min_value_decimal=Decimal("1.0"))


@pytest.mark.asyncio
async def test_validator_max_value(db):
    # max value is 20
    with pytest.raises(ValidationError):
        await ValidatorModel.create(max_value=21)
    await ValidatorModel.create(max_value=20)

    # max value is Decimal("2.0")
    with pytest.raises(ValidationError):
        await ValidatorModel.create(max_value_decimal=Decimal("3.0"))
    await ValidatorModel.create(max_value_decimal=Decimal("2.0"))


@pytest.mark.asyncio
async def test_validator_ipv4(db):
    with pytest.raises(ValidationError):
        await ValidatorModel.create(ipv4="aaaaaa")
    await ValidatorModel.create(ipv4="8.8.8.8")


@pytest.mark.asyncio
async def test_validator_ipv6(db):
    with pytest.raises(ValidationError):
        await ValidatorModel.create(ipv6="aaaaaa")
    await ValidatorModel.create(ipv6="::")


@pytest.mark.asyncio
async def test_validator_ipv46(db):
    with pytest.raises(ValidationError, match="'aaaaaa' is not a valid IPv4 or IPv6 address."):
        await ValidatorModel.create(ipv46="aaaaaa")
    await ValidatorModel.create(ipv46="::")
    await ValidatorModel.create(ipv46="8.8.8.8")


@pytest.mark.asyncio
async def test_validator_comma_separated_integer_list(db):
    with pytest.raises(ValidationError):
        await ValidatorModel.create(comma_separated_integer_list="aaaaaa")
    await ValidatorModel.create(comma_separated_integer_list="1,2,3")


@pytest.mark.asyncio
async def test_prevent_saving(db):
    with pytest.raises(ValidationError):
        await ValidatorModel.create(min_value_decimal=Decimal("0.9"))

    assert await ValidatorModel.all().count() == 0


@pytest.mark.asyncio
async def test_save(db):
    with pytest.raises(ValidationError):
        record = ValidatorModel(min_value_decimal=Decimal("0.9"))
        await record.save()

    record.min_value_decimal = Decimal("1.5")
    await record.save()


@pytest.mark.asyncio
async def test_save_with_update_fields(db):
    record = await ValidatorModel.create(min_value_decimal=Decimal(2))

    record.min_value_decimal = Decimal("0.9")
    with pytest.raises(ValidationError):
        await record.save(update_fields=["min_value_decimal"])


@pytest.mark.asyncio
async def test_update(db):
    record = await ValidatorModel.create(min_value_decimal=Decimal(2))

    record.min_value_decimal = Decimal("0.9")
    with pytest.raises(ValidationError):
        await record.save()


@pytest.mark.parametrize(
    "value",
    [
        "example.com",
        "sub.example.com",
        "example.co.uk",
        "münchen.de",
        "sub1.sub2.example.org",
        "UPPER-CASE.is.ok.net",
        "tortoise.github.io",
        "example.space",
        "❤️.website",
    ],
)
def test_domain_name_validator_valid(value) -> None:
    validate_domain_name(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "---.com",
        "example-.com",
        "under_line.com",
        "💻.tech",
        "example.com\n",
    ],
)
def test_domain_name_validator_invalid(value) -> None:
    with pytest.raises(InvalidDomainName):
        validate_domain_name(value)


@pytest.mark.parametrize("accept_idna", [True, False])
def test_domain_name_validator_trailing_newline(accept_idna: bool) -> None:
    validator = DomainNameValidator(accept_idna=accept_idna)
    with pytest.raises(InvalidDomainName):
        validator("example.com\n")
    validator("example.com")
    validator("example.com.")


def test_domain_name_validator_invalid_idn_disabled() -> None:
    validator = DomainNameValidator(accept_idna=False)
    with pytest.raises(InvalidDomainName):
        validator("münchen.de")


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com",
        "https://www.example.com/path?query=1",
        "ftp://ftp.example.com/file.txt",
        "http://localhost:8080",
        "http://192.168.1.1",
        "http://8.8.8.8:8080",
        "https://[::1]",
        "https://[2001:db8::1]:443",
        "http://user:pass@example.com",
        "http://example.com#fragment",
    ],
)
def test_url_validator_valid(value) -> None:
    validate_url(value)


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com",
        "https://example.com",
    ],
)
def test_url_validator_valid_custom_schemes(value) -> None:
    validator = URLValidator(allowed_schemes=["http", "https"])
    validator(value)


def test_url_validator_rejects_all_schemes_when_allowlist_is_empty() -> None:
    validator = URLValidator(allowed_schemes=[])
    with pytest.raises(InvalidScheme):
        validator("https://example.com")


def test_url_validator_invalid_scheme() -> None:
    validator = URLValidator(allowed_schemes=["http", "https"])
    with pytest.raises(InvalidScheme):
        validator("ftp://example.com")


def test_url_validator_rejects_out_of_range_port():
    validator = URLValidator()
    with pytest.raises(InvalidURL):
        validator("http://example.com:65536")
    validator("http://example.com:65535")


@pytest.mark.parametrize("port", [0, "65536", "abc"])
def test_url_validator_preserves_scheme_error(port):
    validator = URLValidator(allowed_schemes=["http"])
    with pytest.raises(InvalidScheme):
        validator(f"ftp://example.com:{port}")


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-url",
        "http://",
        "http:// space.com",
        "http://[::gggg]",
        "http://256.1.1.1",
        "http://" + "a" * 254 + ".com",
    ],
)
def test_url_validator_invalid(value) -> None:
    with pytest.raises(InvalidURL):
        validate_url(value)


def test_url_validator_max_length() -> None:
    long_url = "http://example.com/" + "a" * 2100
    with pytest.raises(InvalidURL):
        validate_url(long_url)


class TestEmailValidator:
    @pytest.mark.parametrize(
        "value",
        [
            "user@example.com",
            "user.name@example.com",
            "user+tag@example.co.uk",
            "user@sub.domain.com",
            "user@[192.168.1.1]",
            "user@[::1]",
            "user@[IPv6:2001:db8::1]",
            "user@[ipv6:::1]",
            "user@[IPv6:::ffff:192.0.2.1]",
            "a+b@example.com",
            "a-b@example.com",
            "a_b@example.com",
            "test@test.co.uk",
        ],
    )
    def test_email_validator_valid(self, value) -> None:
        validate_email(value)

    def test_email_validator_valid_allowed_domains(self) -> None:
        validator = EmailValidator(allowed_domains=["example.com", "test.com"])
        validator("user@example.com")
        validator("user@test.com")

    @pytest.mark.parametrize(
        "allowed_domain,email",
        [
            ("example.com", "User@EXAMPLE.COM"),
            ("EXAMPLE.COM", "User@example.com"),
            ("LocalHost", "User@LOCALHOST"),
        ],
    )
    def test_email_validator_allowed_domains_ignore_case(self, allowed_domain, email) -> None:
        validator = EmailValidator(allowed_domains=[allowed_domain])
        validator(email)
        with pytest.raises(InvalidEmailAddress):
            validator("User@other.example.com")

    def test_email_validator_invalid_allowed_domains(self) -> None:
        validator = EmailValidator(allowed_domains=["example.com"])
        validator("user@example.com")
        with pytest.raises(InvalidEmailAddress):
            validator("user@")
        with pytest.raises(InvalidEmailAddress):
            validator("user@invalid..com")

    def test_email_validator_rejects_domain_outside_allowed_domains(self) -> None:
        # a well-formed address whose domain is not allowlisted must be rejected
        validator = EmailValidator(allowed_domains=["example.com"])
        with pytest.raises(InvalidEmailAddress):
            validator("attacker@evil.com")
        with pytest.raises(InvalidEmailAddress):
            validator("user@totally-unrelated.co.uk")

    @pytest.mark.parametrize(
        "validator",
        [
            EmailValidator(),
            EmailValidator(None),
            EmailValidator(allowed_domains=None),
        ],
    )
    def test_email_validator_default_domains(self, validator) -> None:
        validator("allow@any.domain")
        with pytest.raises(InvalidEmailAddress):
            validator("not-allow@invalid-domain")
        with pytest.raises(InvalidEmailAddress):
            validator("not-allow-invalid-user-part@@example.com")

    @pytest.mark.parametrize(
        "validator",
        [
            EmailValidator([]),
            EmailValidator(allowed_domains=[]),
        ],
    )
    def test_email_validator_rejects_all_domains_when_allowlist_is_empty(self, validator) -> None:
        with pytest.raises(InvalidEmailAddress):
            validator("user@example.com")

    def test_email_validator_allowed_domains_bypass_domain_syntax(self) -> None:
        # an allowlisted domain is accepted even if it is not a valid public domain
        validator = EmailValidator(allowed_domains=["localhost"])
        validator("user@localhost")

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "not-an-email",
            "user@",
            "@example.com",
            "user@.com",
            "user@com.",
            "user@com..com",
            "user@[IPv6:192.0.2.1]",
            "user@[IPv6:abcd:::123]",
            "user@[IPv6:]",
            "a" * 330 + "@example.com",
        ],
    )
    def test_email_validator_invalid(self, value) -> None:
        with pytest.raises(InvalidEmailAddress):
            validate_email(value)


@pytest.mark.parametrize("validator_class", [MinValueValidator, MaxValueValidator])
@pytest.mark.parametrize("value", [float("nan"), Decimal("NaN"), Decimal("sNaN")])
class TestRejectsNan:
    def test_range_validator_rejects_nan_values(self, validator_class, value):
        with pytest.raises(ValidationError):
            validator_class(0)(value)

    def test_range_validator_rejects_nan_bounds(self, validator_class, value):
        with pytest.raises(ValidationError):
            validator_class(value)
