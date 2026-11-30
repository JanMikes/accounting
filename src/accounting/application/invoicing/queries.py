"""Read-side queries over invoices (filtering, sorting)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from accounting.domain.invoicing.invoice import Invoice


@dataclass(frozen=True, slots=True)
class InvoiceFilter:
    client_id: str | None = None
    year: int | None = None
    month: int | None = None
    text: str | None = None  # substring in number, client name or item descriptions

    def matches(self, invoice: Invoice) -> bool:
        if self.client_id and invoice.client_id != self.client_id:
            return False
        if self.year and invoice.issue_date.year != self.year:
            return False
        if self.month and invoice.issue_date.month != self.month:
            return False
        if self.text:
            needle = self.text.casefold()
            haystack = " ".join(
                [str(invoice.number), invoice.client.name, *(i.description for i in invoice.items)]
            ).casefold()
            if needle not in haystack:
                return False
        return True


def filter_invoices(invoices: Iterable[Invoice], criteria: InvoiceFilter) -> list[Invoice]:
    """Matching invoices, newest first (by number — numbers follow issue dates)."""
    return sorted(
        (i for i in invoices if criteria.matches(i)), key=lambda i: i.number, reverse=True
    )
