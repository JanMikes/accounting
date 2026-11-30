"""Use case: correct an already-issued invoice — only on the user's explicit instruction.

The original values are kept in the invoice's `amendments` log; the PDF is re-rendered.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from accounting.application.ports import Clock, DocumentStore, InvoiceRenderer, InvoiceRepository
from accounting.domain.errors import NotFoundError
from accounting.domain.invoicing.invoice import Invoice, LineItem
from accounting.domain.invoicing.numbering import InvoiceNumber


@dataclass(frozen=True, slots=True)
class AmendInvoiceCommand:
    number: InvoiceNumber
    reason: str
    due_date: date | None = None
    items: tuple[LineItem, ...] | None = None
    note: str | None = None


class AmendInvoice:
    def __init__(
        self,
        invoices: InvoiceRepository,
        renderer: InvoiceRenderer,
        documents: DocumentStore,
        clock: Clock,
    ) -> None:
        self._invoices = invoices
        self._renderer = renderer
        self._documents = documents
        self._clock = clock

    def preview(self, command: AmendInvoiceCommand) -> tuple[Invoice, Invoice]:
        """(original, amended) — nothing is persisted."""
        original = self._invoices.get(command.number)
        if original is None:
            raise NotFoundError(f"Invoice {command.number} not found")
        amended = original.amend(
            at=self._clock.now(),
            reason=command.reason,
            due_date=command.due_date,
            items=command.items,
            note=command.note,
        )
        return original, amended

    def apply(self, amended: Invoice) -> Path:
        pdf = self._renderer.render_pdf(amended)
        self._invoices.replace(amended)
        return self._documents.save_invoice_pdf(amended.number, pdf)


class RegenerateInvoicePdf:
    """Re-render the PDF of an existing invoice from its stored record (no data changes)."""

    def __init__(
        self, invoices: InvoiceRepository, renderer: InvoiceRenderer, documents: DocumentStore
    ) -> None:
        self._invoices = invoices
        self._renderer = renderer
        self._documents = documents

    def __call__(self, number: InvoiceNumber) -> Path:
        invoice = self._invoices.get(number)
        if invoice is None:
            raise NotFoundError(f"Invoice {number} not found")
        return self._documents.save_invoice_pdf(number, self._renderer.render_pdf(invoice))
