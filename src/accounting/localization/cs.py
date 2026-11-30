"""Czech formatting helpers (numbers, dates, month names).

A leaf module with no dependencies so every layer may use it.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

MONTH_NAMES: tuple[str, ...] = (
    "Leden",
    "Únor",
    "Březen",
    "Duben",
    "Květen",
    "Červen",
    "Červenec",
    "Srpen",
    "Září",
    "Říjen",
    "Listopad",
    "Prosinec",
)

CURRENCY_SYMBOLS: dict[str, str] = {"CZK": "Kč", "EUR": "€", "USD": "$"}


def month_name(month: int) -> str:
    """1 → 'Leden' (nominative, capitalised — as used on invoices)."""
    return MONTH_NAMES[month - 1]


def month_from_name(name: str) -> int | None:
    """'říjen' → 10; case-insensitive. None when not a Czech month name."""
    lowered = name.strip().lower()
    for index, candidate in enumerate(MONTH_NAMES, start=1):
        if candidate.lower() == lowered:
            return index
    return None


def format_number(value: Decimal, decimals: int = 2) -> str:
    """Czech number format: thin groups by space, decimal comma. 1234.5 → '1 234,50'."""
    formatted = f"{value:,.{decimals}f}"
    return formatted.replace(",", " ").replace(".", ",")


def format_date(value: date) -> str:
    """2026-03-10 → '10.03.2026' (the format the invoice PDF has always used)."""
    return f"{value.day:02d}.{value.month:02d}.{value.year}"


def currency_symbol(currency: str) -> str:
    return CURRENCY_SYMBOLS.get(currency, currency)


def format_money(value: Decimal, currency: str) -> str:
    return f"{format_number(value)} {currency_symbol(currency)}"
