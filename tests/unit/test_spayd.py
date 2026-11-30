from __future__ import annotations

from decimal import Decimal

import pytest

from accounting.domain.errors import ValidationError
from accounting.domain.payments.spayd import PaymentRequest, build_spayd
from tests.conftest import SUPPLIER_IBAN


def request(**overrides: object) -> PaymentRequest:
    base: dict[str, object] = {
        "iban": SUPPLIER_IBAN,
        "swift": "GIBACZPX",
        "amount": Decimal("1234"),
        "currency": "CZK",
        "variable_symbol": "20260003",
        "constant_symbol": "0308",
        "message": "Faktura 20260003",
    }
    base.update(overrides)
    return PaymentRequest(**base)  # type: ignore[arg-type]


def test_full_spayd_string_is_exact() -> None:
    assert build_spayd(request()) == (
        "SPD*1.0*ACC:CZ6508000000192000145399+GIBACZPX*AM:1234.00*CC:CZK"
        "*X-VS:20260003*X-KS:0308*MSG:Faktura 20260003"
    )


def test_without_swift_and_constant_symbol() -> None:
    assert build_spayd(request(swift=None, constant_symbol=None)) == (
        "SPD*1.0*ACC:CZ6508000000192000145399*AM:1234.00*CC:CZK*X-VS:20260003*MSG:Faktura 20260003"
    )


def test_amount_is_rounded_to_cents() -> None:
    assert "*AM:10.01*" in build_spayd(request(amount=Decimal("10.005")))


def test_asterisk_in_message_is_escaped_and_message_truncated() -> None:
    result = build_spayd(request(message="a*b" + "x" * 100))
    message = result.split("MSG:")[1]
    assert message.startswith("a%2Ab")
    assert "*" not in message


@pytest.mark.parametrize(
    "overrides",
    [
        {"iban": "CZ0000000000000000000000"},
        {"amount": Decimal(0)},
        {"variable_symbol": "12345678901"},
        {"constant_symbol": "03a8"},
    ],
)
def test_invalid_requests_are_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        build_spayd(request(**overrides))
