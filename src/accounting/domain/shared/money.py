"""Money handling. Amounts are always `Decimal`, never float (see docs/decisions/0005)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from accounting.domain.errors import ValidationError

CENT = Decimal("0.01")


def to_decimal(value: str | int | float | Decimal) -> Decimal:
    """Parse user/storage input into a Decimal. Floats go through `str` to avoid binary noise."""
    if isinstance(value, Decimal):
        return value
    try:
        text = str(value).strip().replace(" ", "").replace(",", ".")
        return Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"Not a valid amount: {value!r}") from exc


def round_money(value: Decimal) -> Decimal:
    """Round to cents using commercial rounding (half up)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def money_str(value: Decimal) -> str:
    """Canonical storage form: '1234.50'."""
    return str(round_money(value))
