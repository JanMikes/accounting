"""Ports — interfaces the application needs from the outside world.

Infrastructure provides adapters (JSON files, WeasyPrint, system clock); tests provide fakes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from accounting.domain.invoicing.client import Client
from accounting.domain.invoicing.invoice import ExternalNumber, Invoice
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.invoicing.supplier import Supplier
from accounting.domain.shared.party import Address


class Clock(Protocol):
    def today(self) -> date: ...
    def now(self) -> datetime: ...


class SupplierRepository(Protocol):
    def get(self) -> Supplier: ...
    def exists(self) -> bool: ...
    def save(self, supplier: Supplier) -> None: ...


class ClientRepository(Protocol):
    def all(self) -> list[Client]: ...
    def get(self, client_id: str) -> Client | None: ...
    def add(self, client: Client) -> None: ...


class InvoiceRepository(Protocol):
    def all(self) -> list[Invoice]: ...
    def get(self, number: InvoiceNumber) -> Invoice | None: ...
    def external_numbers(self) -> list[ExternalNumber]: ...
    def add(self, invoice: Invoice) -> None:
        """Persist a new invoice. Must fail if the number is already used."""
        ...

    def replace(self, invoice: Invoice) -> None:
        """Persist an amended invoice (same number). Only the amend use case calls this."""
        ...

    def add_external(self, external: ExternalNumber) -> None:
        """Register a number used outside the app. Must fail if the number is already used."""
        ...

    def replace_external(self, invoice: Invoice) -> None:
        """Replace an external-number stub by the full invoice (details found later)."""
        ...


class InvoiceRenderer(Protocol):
    def render_html(self, invoice: Invoice) -> str: ...
    def render_pdf(self, invoice: Invoice) -> bytes: ...


class DocumentStore(Protocol):
    """Where rendered documents (PDFs) live."""

    def save_invoice_pdf(self, number: InvoiceNumber, pdf: bytes) -> Path: ...
    def invoice_pdf_path(self, number: InvoiceNumber) -> Path | None: ...


@dataclass(frozen=True, slots=True)
class CompanyRecord:
    """A company as found in a public business registry."""

    company_id: str
    name: str
    address: Address
    vat_id: str | None = None


class CompanyRegistry(Protocol):
    def lookup(self, company_id: str) -> CompanyRecord | None: ...
