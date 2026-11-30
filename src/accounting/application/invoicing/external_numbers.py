"""Use case: register a number of the series that was used outside this app (ADR 0004).

Typical when an issuer starts using the app mid-year: registering the last number issued
elsewhere makes the app continue the series after it. External numbers block reuse but are
not invoices and never appear in statistics.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from accounting.application.ports import InvoiceRepository
from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.invoice import ExternalNumber
from accounting.domain.invoicing.numbering import InvoiceNumber, next_invoice_number


@dataclass(frozen=True, slots=True)
class ExternalNumberDraft:
    external: ExternalNumber
    next_number_after: InvoiceNumber  # what the next invoice in that year will get


class RegisterExternalNumber:
    def __init__(self, invoices: InvoiceRepository) -> None:
        self._invoices = invoices

    def _used(self) -> list[InvoiceNumber]:
        return [i.number for i in self._invoices.all()] + [
            e.number for e in self._invoices.external_numbers()
        ]

    def prepare(self, number: InvoiceNumber, note: str | None) -> ExternalNumberDraft:
        used = self._used()
        if number in used:
            raise ValidationError(f"Number {number} is already used")
        external = ExternalNumber(number=number, note=note)
        after = next_invoice_number([*used, number], date(number.year, 12, 31))
        return ExternalNumberDraft(external=external, next_number_after=after)

    def register(self, draft: ExternalNumberDraft) -> None:
        self._invoices.add_external(draft.external)
