"""Invoice number series: ``YYYYNNNN`` (year + 4-digit sequence), restarting every year.

Rules (docs/domain.md#numbering):
- The year comes from the invoice's *issue date*, not from today.
- Next number = highest number already used in that year + 1; the first invoice of a year is ``YYYY0001``.
- Numbers used outside the app (external stubs) count as used — they are never reissued.
- You cannot issue into a year that is older than an already-used year (series must not go backwards).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from accounting.domain.errors import ValidationError

MAX_SEQUENCE = 9999


@dataclass(frozen=True, slots=True, order=True)
class InvoiceNumber:
    year: int
    sequence: int

    def __post_init__(self) -> None:
        if not 1 <= self.sequence <= MAX_SEQUENCE:
            raise ValidationError(f"Invoice sequence out of range: {self.sequence}")
        if not 1000 <= self.year <= 9999:
            raise ValidationError(f"Invoice year out of range: {self.year}")

    @classmethod
    def parse(cls, text: str | int) -> InvoiceNumber:
        value = str(text).strip()
        if not re.fullmatch(r"\d{8}", value):
            raise ValidationError(f"Invoice number must be 8 digits YYYYNNNN, got {value!r}")
        return cls(int(value[:4]), int(value[4:]))

    def __str__(self) -> str:
        return f"{self.year:04d}{self.sequence:04d}"


def next_invoice_number(used: Iterable[InvoiceNumber], issue_date: date) -> InvoiceNumber:
    used_numbers = list(used)
    year = issue_date.year
    if used_numbers:
        latest_year = max(n.year for n in used_numbers)
        if year < latest_year:
            raise ValidationError(
                f"Cannot issue an invoice dated {issue_date.isoformat()}: "
                f"the series already continues in {latest_year}."
            )
    in_year = [n.sequence for n in used_numbers if n.year == year]
    sequence = max(in_year, default=0) + 1
    if sequence > MAX_SEQUENCE:
        raise ValidationError(f"Invoice series for {year} is exhausted")
    return InvoiceNumber(year, sequence)
