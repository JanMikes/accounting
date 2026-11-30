"""Recurring (monthly) billing: which month to bill next."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from accounting.domain.invoicing.invoice import Invoice
from accounting.domain.shared.periods import YearMonth


def next_service_period(client_invoices: Iterable[Invoice], today: date) -> YearMonth:
    """The month after the latest billed period for this client; the current month if none yet."""
    periods = [inv.service_period for inv in client_invoices if inv.service_period is not None]
    if not periods:
        return YearMonth.of(today)
    return max(periods).next()
