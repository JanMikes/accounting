"""SPAYD 1.0 — Short Payment Descriptor, the Czech "QR Platba" standard.

Spec: https://qr-platba.cz/pro-vyvojare/specifikace-formatu/
Example: ``SPD*1.0*ACC:CZ65...+GIBACZPX*AM:1000.00*CC:CZK*X-VS:20260001*X-KS:0308*MSG:Faktura 20260001``
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from accounting.domain.errors import ValidationError
from accounting.domain.shared.bank import is_valid_iban, normalize_iban
from accounting.domain.shared.money import round_money

MAX_MESSAGE_LENGTH = 60
MAX_SYMBOL_LENGTH = 10


def _escape(value: str) -> str:
    # '*' separates fields; the spec requires it percent-encoded inside values.
    return value.replace("*", "%2A")


@dataclass(frozen=True, slots=True)
class PaymentRequest:
    iban: str
    amount: Decimal
    currency: str
    variable_symbol: str | None = None
    constant_symbol: str | None = None
    message: str | None = None
    swift: str | None = None


def build_spayd(request: PaymentRequest) -> str:
    """Render a SPAYD string. Field order mirrors the original prototype for byte-identical QR codes."""
    if not is_valid_iban(request.iban):
        raise ValidationError("SPAYD requires a valid IBAN")
    if request.amount <= 0:
        raise ValidationError("SPAYD amount must be positive")
    for label, symbol in (("VS", request.variable_symbol), ("KS", request.constant_symbol)):
        if symbol and (not symbol.isdigit() or len(symbol) > MAX_SYMBOL_LENGTH):
            raise ValidationError(f"{label} must be up to {MAX_SYMBOL_LENGTH} digits: {symbol}")

    account = normalize_iban(request.iban)
    if request.swift:
        account = f"{account}+{request.swift.strip().upper()}"

    parts = [
        "SPD*1.0",
        f"ACC:{account}",
        f"AM:{round_money(request.amount):.2f}",
        f"CC:{request.currency.upper()}",
    ]
    if request.variable_symbol:
        parts.append(f"X-VS:{request.variable_symbol}")
    if request.constant_symbol:
        parts.append(f"X-KS:{request.constant_symbol}")
    if request.message:
        parts.append(f"MSG:{_escape(request.message[:MAX_MESSAGE_LENGTH])}")
    return "*".join(parts)
