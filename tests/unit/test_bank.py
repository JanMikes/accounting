from __future__ import annotations

import pytest

from accounting.domain.errors import ValidationError
from accounting.domain.shared.bank import (
    BankAccount,
    czech_iban,
    format_iban,
    is_valid_iban,
    parse_czech_account,
)
from tests.conftest import PREFERRED_ACCOUNT, PREFERRED_IBAN, SUPPLIER_ACCOUNT, SUPPLIER_IBAN


@pytest.mark.parametrize(
    ("account", "iban"),
    [(SUPPLIER_ACCOUNT, SUPPLIER_IBAN), (PREFERRED_ACCOUNT, PREFERRED_IBAN)],
)
def test_czech_iban_matches_published_examples(account: str, iban: str) -> None:
    assert czech_iban(account) == iban
    assert is_valid_iban(iban)


def test_iban_mod97_rejects_single_digit_typo() -> None:
    assert not is_valid_iban(SUPPLIER_IBAN[:-1] + "8")


def test_iban_validation_ignores_spaces_and_case() -> None:
    assert is_valid_iban(format_iban(SUPPLIER_IBAN).lower())


def test_format_iban_groups_by_four() -> None:
    assert format_iban(SUPPLIER_IBAN) == "CZ65 0800 0000 1920 0014 5399"


def test_parse_czech_account_with_and_without_prefix() -> None:
    assert parse_czech_account("19-2000145399/0800") == ("19", "2000145399", "0800")
    assert parse_czech_account("1234567899/0800") == ("0", "1234567899", "0800")


@pytest.mark.parametrize("bad", ["123456789/0100", "12-1234567899/0800", "abc/0800", "1234567899"])
def test_parse_czech_account_rejects_invalid(bad: str) -> None:
    with pytest.raises(ValidationError):
        parse_czech_account(bad)


def test_bank_account_rejects_invalid_iban() -> None:
    with pytest.raises(ValidationError):
        BankAccount(number=SUPPLIER_ACCOUNT, iban="CZ0000000000000000000000")


def test_bank_account_normalises_iban() -> None:
    account = BankAccount(number=SUPPLIER_ACCOUNT, iban=format_iban(SUPPLIER_IBAN))
    assert account.iban == SUPPLIER_IBAN
    assert account.iban_formatted == "CZ65 0800 0000 1920 0014 5399"
