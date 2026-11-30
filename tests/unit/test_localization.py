from __future__ import annotations

from datetime import date
from decimal import Decimal

from accounting.localization.cs import format_date, format_money, format_number, month_from_name


def test_czech_number_format() -> None:
    assert format_number(Decimal("1234567.5")) == "1 234 567,50"
    assert format_number(Decimal(1000)) == "1 000,00"


def test_czech_date_format_is_zero_padded() -> None:
    assert format_date(date(2026, 3, 1)) == "01.03.2026"


def test_money_symbol() -> None:
    assert format_money(Decimal(1000), "CZK") == "1 000,00 Kč"
    assert format_money(Decimal(5), "GBP") == "5,00 GBP"


def test_month_names_roundtrip() -> None:
    assert month_from_name("říjen") == 10
    assert month_from_name("Prosinec") == 12
    assert month_from_name("October") is None
